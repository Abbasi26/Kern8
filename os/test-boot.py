#!/usr/bin/env python3
"""Boot the actual Linux initramfs in QEMU and assert results, not just VM exit."""
import argparse
import hashlib
import os
import selectors
import time
import tempfile
from pathlib import Path
import shutil
import subprocess as sp

PASS='KERN8 OS SELFTEST PASS'
TOKENS='432 383 286 261 376 298 315 421 395 317 426 338 401 396 267 337 410 408 419 292'

def check(args):
    p=sp.run(args,stdin=sp.DEVNULL,stdout=sp.PIPE,stderr=sp.STDOUT,timeout=120)
    log=p.stdout.decode('utf-8','replace')
    print(log)
    for value in ('KERN8 OS CPU PREVIEW READY', PASS, TOKENS, 'Model SHA256 mismatch', 'KERN8 OS RAM BUDGET REFUSED'):
        if value not in log: raise AssertionError(f'Boot did not report {value!r}')
    if p.returncode or 'KERN8 OS SELFTEST FAIL' in log:
        raise AssertionError(f'Guest failed, QEMU exit={p.returncode}')


def media_digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def check_media(direct, boot, fixture):
    """Test the real offline console with a writable virtual disk; require ro mount."""
    digest = '047bf46455a544931cff6fef14d7910154c56afbc23ab1c5e56a72e69912c04b'
    if media_digest(fixture) != digest:
        raise ValueError('incorrect media fixture SHA256')
    with tempfile.TemporaryDirectory(prefix='kern8-test-media-') as name:
        image = Path(name) / 'media.img'
        with image.open('xb') as f:
            f.truncate(32 * 1024 * 1024)
        sp.run(['mkfs.fat', '-F', '16', '-n', 'K8MODEL', str(image)], check=True)
        sp.run(['mcopy', '-i', str(image), str(fixture), '::/tiny.gguf'], check=True)
        before = media_digest(image)
        args = direct + ['-kernel', str(boot/'vmlinuz'), '-initrd', str(boot/'initrd.gz'),
                         '-append', 'quiet console=ttyS0,115200', '-drive',
                         f'if=virtio,format=raw,file={image}']
        guest = sp.Popen(args, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT)
        output = bytearray()
        with selectors.DefaultSelector() as selector:
            selector.register(guest.stdout, selectors.EVENT_READ)
            def wait(marker):
                deadline = time.monotonic() + 30
                while marker not in output:
                    if time.monotonic() > deadline:
                        raise AssertionError(f'Guest did not report {marker!r}')
                    if selector.select(0.2):
                        chunk = os.read(guest.stdout.fileno(), 4096)
                        if not chunk:
                            raise AssertionError('Guest ended prematurely')
                        output.extend(chunk)
            try:
                wait(b'Offline local console;')
                guest.stdin.write(
                    (f'kern8-drivers; kern8-mount /dev/vda && grep " /models " /proc/mounts && '
                     f'kern8-run /models/tiny.gguf {digest} --ctx 128 --threads 1 --tokens 20 --ids '
                     '"Once upon a time" && echo STORAGE_TEST_OK; poweroff -f\n').encode())
                guest.stdin.flush()
                wait(b'Power down')
                guest.wait(timeout=10)
            finally:
                if guest.poll() is None:
                    guest.kill()
                    guest.wait()
                guest.stdin.close()
                guest.stdout.close()
                log = output.decode('utf-8', 'replace')
                print(log)
        lines = log.splitlines()
        if (guest.returncode or 'STORAGE_TEST_OK' not in lines or
            not any(line.startswith('/dev/vda /models vfat ro,') for line in lines) or
            TOKENS not in log):
            raise AssertionError('External media inference did not complete as expected')
        if media_digest(image) != before:
            raise AssertionError('External model media was modified')
        print('Read-only external FAT media inference passed; SHA256 unchanged')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('boot',type=Path); p.add_argument('--qemu',default='qemu-system-x86_64')
    p.add_argument('--share',type=Path,help='Optional QEMU data directory')
    p.add_argument('--bios',type=Path,help='SeaBIOS binary for direct boot if not auto-discovered')
    p.add_argument('--uefi-image',type=Path,help='Optional image created with --selftest')
    p.add_argument('--media-fixture', type=Path, help='Test external writable FAT image with pinned fixture, mounted read-only in guest')
    p.add_argument('--ovmf-code',type=Path); p.add_argument('--ovmf-vars',type=Path)
    a=p.parse_args()
    base=[a.qemu,'-m','256','-smp','2','-display','none','-vga','none','-serial','stdio','-monitor','none','-nic','none','-no-reboot']
    if a.share: base+=['-L',str(a.share)]
    direct=base+['-machine','accel=tcg']
    if a.bios: direct+=['-bios',str(a.bios)]
    check(direct+['-kernel',str(a.boot/'vmlinuz'),'-initrd',str(a.boot/'initrd.gz'),'-append','quiet console=ttyS0,115200 kern8.selftest=1'])
    if a.uefi_image:
        if not (a.ovmf_code and a.ovmf_vars): p.error('--uefi-image requires matching --ovmf-code and --ovmf-vars')
        with tempfile.TemporaryDirectory() as d:
            var=Path(d)/'vars.fd'; shutil.copyfile(a.ovmf_vars,var)
            check(base+['-machine','q35,accel=tcg','-drive',f'if=pflash,format=raw,readonly=on,file={a.ovmf_code}',
                   '-drive',f'if=pflash,format=raw,file={var}','-drive',f'if=virtio,format=raw,readonly=on,file={a.uefi_image}'])
    if a.media_fixture:
        check_media(direct, a.boot, a.media_fixture)
    print('Kern8 OS boot integration passed (CPU only)')

if __name__=='__main__': main()
