#!/usr/bin/env python3
"""Stage trusted local BIOS PXELINUX boot files; never start a network service."""
import argparse
import hashlib
from pathlib import Path
import shutil


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def stage(boot, pxelinux, ldlinux, out, selftest=False):
    """Verify built kernel/initrd, stage only named inputs into a new directory."""
    expected = {}
    for line in (boot/'SHA256SUMS').read_text().splitlines():
        checksum, sep, name = line.partition('  ')
        if name in ('vmlinuz', 'initrd.gz'):
            if not sep or name in expected or len(checksum) != 64:
                raise ValueError('invalid or duplicate boot checksum')
            expected[name] = checksum
    if set(expected) != {'vmlinuz', 'initrd.gz'}:
        raise ValueError('missing kernel/initrd checksums')
    for name, checksum in expected.items():
        if digest(boot/name) != checksum:
            raise ValueError(f'boot checksum mismatch: {name}')
    if not pxelinux.is_file() or not ldlinux.is_file():
        raise ValueError('locally supplied PXELINUX and ldlinux.c32 required')
    out.mkdir(parents=True, exist_ok=False)
    for name, src in [('vmlinuz', boot/'vmlinuz'), ('initrd.gz', boot/'initrd.gz'),
                      ('pxelinux.0', pxelinux), ('ldlinux.c32', ldlinux)]:
        shutil.copyfile(src, out/name)
    for name, checksum in expected.items():
        if digest(out/name) != checksum:
            raise ValueError(f'copied boot checksum mismatch: {name}')
    (out/'pxelinux.cfg').mkdir()
    options = 'quiet console=tty0 console=ttyS0,115200'
    if selftest:
        options += ' kern8.selftest=1'
    (out/'pxelinux.cfg/default').write_text(
        'SERIAL 0 115200\nDEFAULT kern8\nPROMPT 0\nTIMEOUT 1\n'
        'LABEL kern8\n  KERNEL vmlinuz\n'
        f'  APPEND initrd=initrd.gz ro {options}\n', encoding='ascii')
    files = sorted(p for p in out.rglob('*') if p.is_file())
    (out/'SHA256SUMS').write_text(''.join(f'{digest(f)}  {f.relative_to(out)}\n' for f in files))
    print(f'BIOS PXE staging complete: {out}; no server started')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('boot', type=Path)
    p.add_argument('out', type=Path)
    p.add_argument('--pxelinux', type=Path, required=True, help='Trusted distro pxelinux.0')
    p.add_argument('--ldlinux', type=Path, required=True, help='Matching distro BIOS ldlinux.c32')
    p.add_argument('--selftest', action='store_true', help='Only for fixture-based isolated QEMU test')
    a = p.parse_args()
    stage(a.boot, a.pxelinux, a.ldlinux, a.out, a.selftest)


if __name__ == '__main__':
    main()
