#!/usr/bin/env python3
"""Build twice with identical inputs and different umasks; compare all boot files."""
import argparse
from pathlib import Path
import subprocess as sp
import sys
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('kernel', 'modules', 'busybox'):
        parser.add_argument('--' + name, type=Path, required=True)
    for name in ('fixture', 'efi'):
        parser.add_argument('--' + name, type=Path)
    for name in ('cc', 'modinfo', 'depmod'):
        parser.add_argument('--' + name)
    args = parser.parse_args()
    command = [sys.executable, str(Path(__file__).with_name('build.py'))]
    for name, value in vars(args).items():
        if value is not None:
            command.extend(('--' + name, str(value)))
    with tempfile.TemporaryDirectory(prefix='kern8-reproducible-') as name:
        first, second = (Path(name) / n for n in ('public-mode', 'private-mode'))
        for dest, mask in ((first, 0o022), (second, 0o077)):
            sp.run(command + ['--out', str(dest)], check=True, umask=mask)
        files = sorted(p.relative_to(first) for p in first.rglob('*') if p.is_file())
        other = sorted(p.relative_to(second) for p in second.rglob('*') if p.is_file())
        if files != other:
            raise AssertionError('Build file lists differ')
        for rel in files:
            if (first / rel).read_bytes() != (second / rel).read_bytes():
                raise AssertionError(f'Build bytes differ: {rel}')
        print(f'Identical build bytes across host umasks 022 and 077: {len(files)} files')
        print((first / 'SHA256SUMS').read_text(), end='')


if __name__ == '__main__':
    main()
