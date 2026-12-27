#!/usr/bin/env python3
"""Create a new private ext4 Home image file. Never format a supplied path."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import tempfile


def create(output, label, mib=64):
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,32}', label):
        raise ValueError('ID must contain 1..32 ASCII letters, digits, _ or -')
    if not 32 <= mib <= 4096:
        raise ValueError('size must be in 32..4096 MiB')
    if os.path.lexists(output):
        raise FileExistsError('Refusing to overwrite an existing path')
    with tempfile.TemporaryDirectory(prefix='.kern8-', dir=output.parent.resolve()) as tmp:
        base = Path(tmp)
        files = base/'root'
        files.mkdir()
        (files/'workspaces').mkdir()
        (files/'workspaces').chmod(0o700)
        (files/'.kern8-home').write_bytes(f'KERN8-HOME-1 {label}\n'.encode('ascii'))
        image = base/'home.img'
        with image.open('xb') as f:
            os.fchmod(f.fileno(), 0o600)
            f.truncate(mib * 1024 * 1024)
        subprocess.run(['mkfs.ext4', '-q', '-d', str(files), str(image)],
                       check=True, stdin=subprocess.DEVNULL)
        # Exclusive publication on the same filesystem, including for races.
        os.link(image, output)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('id')
    parser.add_argument('--size-mib', type=int, default=64)
    args = parser.parse_args()
    try:
        create(args.output, args.id, args.size_mib)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
    print(f'Created {args.output} for Home store {args.id}')
