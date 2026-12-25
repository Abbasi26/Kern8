#!/usr/bin/env python3
"""Pack locally built Kern8 UEFI files into a new GPT disk image, never a device."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess as sp
import tempfile

MIB=1024*1024
SECTOR=512

def run(*args, **kw):
    return sp.run([str(x) for x in args],check=True,**kw)


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def verify_inputs(boot, required):
    expected = {}
    for line in (boot/'SHA256SUMS').read_text(encoding='ascii').splitlines():
        checksum, sep, name = line.partition('  ')
        if name in required:
            if not sep or name in expected or len(checksum) != 64:
                raise ValueError('invalid or duplicate UEFI input checksum')
            expected[name] = checksum
    if set(expected) != set(required):
        raise ValueError('missing UEFI input checksums')
    for name in required:
        if digest(boot/name) != expected[name]:
            raise ValueError(f'UEFI input checksum mismatch: {name}')
    return expected


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('boot',type=Path); p.add_argument('image',type=Path)
    p.add_argument('--size-mib',type=int,default=128,help='FAT ESP size, 64 to 4096 MiB')
    p.add_argument('--selftest',action='store_true',help='Test image: auto-run embedded fixture and power off')
    a=p.parse_args()
    if not 64<=a.size_mib<=4096: p.error('invalid ESP size')
    required=['vmlinuz','initrd.gz','EFI/BOOT/BOOTX64.EFI','loader/loader.conf','loader/entries/kern8.conf']
    if any(not (a.boot/f).is_file() for f in required): p.error('build UEFI files with os/build.py --efi first')
    if a.image.exists() or a.image.is_symlink(): p.error('image must not exist')
    try:
        expected = verify_inputs(a.boot, required)
    except (OSError, ValueError) as error:
        p.error(str(error))
    start=2048; count=a.size_mib*MIB//SECTOR
    # An exclusively created ordinary file; no privileged/device writes.
    with tempfile.TemporaryDirectory(prefix='kern8esp-') as name:
        work=Path(name); esp=work/'esp.img'; disk=work/'disk.img'
        with esp.open('xb') as f: f.truncate(count*SECTOR)
        run('mkfs.fat','-F','32','--invariant','-n','KERN8',esp)
        for path in ('EFI','EFI/BOOT','loader','loader/entries'):
            run('mmd','-i',esp,'::/'+path)
        for rel in required:
            src=a.boot/rel
            if a.selftest and rel.startswith('loader/'):
                src=work/Path(rel).name
                raw=(a.boot/rel).read_bytes()
                if hashlib.sha256(raw).hexdigest() != expected[rel]:
                    p.error(f'UEFI input changed: {rel}')
                content=raw.decode('ascii')
                if rel.endswith('kern8.conf'): content=content.replace('options ','options quiet kern8.selftest=1 ')
                else: content=content.replace('timeout 3','timeout 0')
                src.write_text(content, encoding='ascii')
                expected[rel] = digest(src)
            run('mcopy','-i',esp,src,'::/'+rel)
            # Read back from FAT; verify what will actually be booted.
            copied=work/'copied'
            run('mcopy','-o','-i',esp,'::/'+rel,copied)
            if digest(copied) != expected[rel]:
                p.error(f'UEFI copied checksum mismatch: {rel}')
        with disk.open('xb') as f: f.truncate((start+count+2048)*SECTOR)
        table=(f'label: gpt\nlabel-id: 27b947ea-fecd-441d-98ff-aa9354a89169\nunit: sectors\n'
               f'start={start}, size={count}, type=U, uuid=d3728648-cc76-422f-bb2c-94c7988c9843, name="Kern8 ESP"\n')
        run('sfdisk','--no-reread','--no-tell-kernel',disk,input=table,text=True)
        with disk.open('r+b') as out, esp.open('rb') as src:
            out.seek(start*SECTOR); shutil.copyfileobj(src,out)
        # Never replace an existing file, even if created concurrently.
        with a.image.open('xb') as out, disk.open('rb') as src: shutil.copyfileobj(src,out)
    print(f'Created {a.image} ({a.image.stat().st_size} bytes), UEFI x86_64; never written to a disk device')

if __name__=='__main__': main()
