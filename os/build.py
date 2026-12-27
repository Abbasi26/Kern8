#!/usr/bin/env python3
"""Build a RAM-only x86_64 Kern8 appliance from trusted local inputs, without root."""
import argparse
import gzip
import hashlib
import os
from pathlib import Path
import shutil
import stat
import struct
import subprocess as sp
import tempfile
import lzma

ROOT = Path(__file__).resolve().parent.parent
HERE = ROOT / 'os'
FIXTURE_SHA = '047bf46455a544931cff6fef14d7910154c56afbc23ab1c5e56a72e69912c04b'
MODULES = 'xhci_pci ehci_pci usb_storage uas ahci nvme virtio_pci virtio_blk sd_mod crc32c_generic ext4 exfat vfat nls_cp437 nls_ascii nls_iso8859_1'.split()
APPLETS = 'sh awk cat grep mount umount modprobe sha256sum sed printf sync poweroff reboot ls sleep uname dmesg free cp stat readlink mkdir rmdir mktemp rm head'.split()


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def cmd(*args, **kw):
    return sp.run([str(x) for x in args], check=True, **kw)


def check_busybox(path):
    """The guest has neither a dynamic loader nor external applets."""
    with path.open('rb') as binary:
        header = binary.read(64)
        if (len(header) != 64 or header[:6] != b'\x7fELF\x02\x01' or
                struct.unpack_from('<H', header, 18)[0] != 62):
            raise ValueError('Expected a Linux x86-64 ELF BusyBox')
        offset, = struct.unpack_from('<Q', header, 32)
        size, count = struct.unpack_from('<HH', header, 54)
        if size != 56 or not 1 <= count <= 1024:
            raise ValueError('Invalid BusyBox program header table')
        binary.seek(offset)
        for _ in range(count):
            entry = binary.read(size)
            if len(entry) != size or struct.unpack_from('<I', entry)[0] == 3:
                raise ValueError('Static BusyBox required, no ELF interpreter in guest')
    names = cmd(path.resolve(), '--list', capture_output=True, text=True).stdout.splitlines()
    missing = sorted(set(APPLETS).difference(names))
    if missing:
        raise ValueError('Missing BusyBox applets: ' + ', '.join(missing))


def add_modules(src, root, modinfo, depmod):
    """Use distro metadata, include only explicitly selected storage/fs drivers and deps."""
    version = src.name
    out = root / 'lib/modules' / version
    out.mkdir(parents=True)
    files = {p.name.split('.ko', 1)[0].replace('-', '_'):p for p in src.rglob('*.ko*') if p.is_file()}
    builtin = {Path(p).stem.replace('-', '_') for p in (src/'modules.builtin').read_text().splitlines()}
    selected = set()
    def use(name):
        name = name.replace('-', '_')
        if name in builtin or name in selected:
            return
        srcfile = files.get(name)
        if srcfile is None:
            raise ValueError(f'Required kernel module unavailable: {name}')
        selected.add(name)
        deps = cmd(modinfo, '-F', 'depends', srcfile, capture_output=True, text=True).stdout.strip()
        for dep in filter(None, deps.split(',')):
            use(dep)
        rel = srcfile.relative_to(src)
        target = out / (str(rel).split('.ko', 1)[0] + '.ko')
        target.parent.mkdir(parents=True, exist_ok=True)
        if srcfile.suffix == '.xz':
            with lzma.open(srcfile) as i, target.open('wb') as o:
                shutil.copyfileobj(i,o)
        elif srcfile.suffix == '.ko':
            shutil.copyfile(srcfile,target)
        else:
            raise ValueError(f'Unsupported module compression: {srcfile}')
    for module in MODULES:
        use(module)
    for name in ('modules.builtin','modules.builtin.modinfo'):
        shutil.copyfile(src/name,out/name)
    (out/'modules.order').write_text(''.join(f'{p.relative_to(out)}\n' for p in sorted(out.rglob('*.ko'))))
    cmd(depmod,'-b',root,version)


def pack(root, dest):
    """Unprivileged deterministic Linux newc initramfs; all archive entries root-owned."""
    with dest.open('wb') as raw, gzip.GzipFile(filename='', fileobj=raw, mode='wb', mtime=0) as out:
        offset = 0
        def write(data):
            nonlocal offset
            out.write(data); offset += len(data)
        def pad(): write(b'\0' * (-offset % 4))
        def entry(number, name, mode, size, payload):
            n = name.encode('utf-8') + b'\0'
            fields=(number,mode,0,0,2 if stat.S_ISDIR(mode) else 1,0,size,0,0,0,0,len(n),0)
            write(b'070701'+''.join(f'{v:08x}' for v in fields).encode('ascii'))
            write(n); pad(); write(payload); pad()
        for index,path in enumerate(sorted(root.rglob('*')),1):
            # The guest's modes are a build property, not the host umask.
            # Preserve the executable role, never inherit host permission bits.
            mode=path.lstat().st_mode
            if stat.S_ISLNK(mode):
                mode=stat.S_IFLNK | 0o777
                payload=os.readlink(path).encode()
            elif stat.S_ISDIR(mode):
                mode=stat.S_IFDIR | 0o755
                payload=b''
            elif stat.S_ISREG(mode):
                mode=stat.S_IFREG | (0o755 if mode & stat.S_IXUSR else 0o644)
                payload=path.read_bytes()
            else:
                raise ValueError(f'Unsupported initramfs entry type: {path}')
            entry(index,path.relative_to(root).as_posix(),mode,len(payload),payload)
        entry(index+1,'TRAILER!!!',0,0,b'')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('kernel','modules','busybox','out'):
        p.add_argument('--'+name,type=Path,required=True)
    p.add_argument('--fixture',type=Path,help='Optional exact tiny fixture; never embed arbitrary large models')
    p.add_argument('--efi',type=Path,help='Optional locally provided systemd-bootx64.efi; makes UEFI boot files')
    p.add_argument('--cc',default=os.environ.get('CC','cc'))
    p.add_argument('--modinfo',default='modinfo'); p.add_argument('--depmod',default='depmod')
    a=p.parse_args()
    if a.fixture and digest(a.fixture) != FIXTURE_SHA:
        p.error('fixture SHA256 mismatch')
    if any(not x.is_file() for x in (a.kernel,a.busybox)) or not a.modules.is_dir():
        p.error('kernel, modules and busybox must be valid local files/directory')
    if a.kernel.name != 'vmlinuz-'+a.modules.name:
        p.error('kernel and module version names must match')
    check_busybox(a.busybox)
    a.out.mkdir(parents=True,exist_ok=False)
    with tempfile.TemporaryDirectory(prefix='kern8os-') as name:
        root=Path(name)
        for d in ('bin','dev','proc','sys','run','tmp','models','fixture','ram-model','store'):
            (root/d).mkdir(mode=0o755)
        shutil.copyfile(a.busybox,root/'bin/busybox'); (root/'bin/busybox').chmod(0o755)
        for app in APPLETS: (root/'bin'/app).symlink_to('busybox')
        for name in ('init','kern8-run','kern8-mount','kern8-drivers','kern8-selftest','kern8-stage','kern8-home','kern8-vault','kern8-store','kern8-location'):
            dest = root/name if name=='init' else root/'bin'/name
            shutil.copyfile(HERE/name,dest); dest.chmod(0o755)
        lite_sources=['cli.c','core.c','lite.c','gguf.c','spm.c','math.c','workers.c']
        cmd(a.cc,'-O2','-std=c17','-Wall','-Wextra','-Wpedantic','-static','-I'+str(ROOT/'include'),
            *(ROOT/'native'/s for s in lite_sources),'-pthread','-lm','-o',root/'bin/k8lite')
        (root/'bin/k8lite').chmod(0o755)
        cmd(a.cc,'-O2','-std=c17','-Wall','-Wextra','-Wpedantic','-Werror','-static',
            '-I'+str(ROOT/'include'), HERE/'home.c',
            *(ROOT/'native'/s for s in lite_sources[1:]),'-pthread','-lm','-o',root/'bin/k8home')
        (root/'bin/k8home').chmod(0o755)
        add_modules(a.modules,root,a.modinfo,a.depmod)
        if a.fixture: shutil.copyfile(a.fixture,root/'fixture/tiny.gguf')
        pack(root,a.out/'initrd.gz')
    shutil.copyfile(a.kernel,a.out/'vmlinuz')
    if a.efi:
        for d in ('EFI/BOOT','loader/entries'):
            (a.out/d).mkdir(parents=True)
        shutil.copyfile(a.efi,a.out/'EFI/BOOT/BOOTX64.EFI')
        (a.out/'loader/loader.conf').write_text('default kern8.conf\ntimeout 3\neditor no\n')
        (a.out/'loader/entries/kern8.conf').write_text('title Kern8 OS (CPU preview)\nlinux /vmlinuz\ninitrd /initrd.gz\noptions ro console=tty0 console=ttyS0,115200\n')
    files=sorted(p for p in a.out.rglob('*') if p.is_file())
    (a.out/'SHA256SUMS').write_text(''.join(f'{digest(f)}  {f.relative_to(a.out)}\n' for f in files))
    print(f'Kern8 OS built: {a.out}; initrd { (a.out/"initrd.gz").stat().st_size } bytes')

if __name__=='__main__': main()
