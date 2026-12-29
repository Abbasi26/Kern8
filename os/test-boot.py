#!/usr/bin/env python3
"""Boot the actual Linux initramfs in QEMU and assert results, not just VM exit."""
import argparse
import hashlib
import os
import re
import selectors
import time
import tempfile
from pathlib import Path
import shutil
import subprocess as sp
import sys

PASS='KERN8 OS SELFTEST PASS'
TOKENS='432 383 286 261 376 298 315 421 395 317 426 338 401 396 267 337 410 408 419 292'

def check(args, extra=()):
    p=sp.run(args,stdin=sp.DEVNULL,stdout=sp.PIPE,stderr=sp.STDOUT,timeout=120)
    log=p.stdout.decode('utf-8','replace')
    print(log)
    for value in ('KERN8 HOME DOCUMENT CATALOG PASS', 'KERN8 HOME TASK BATCH PASS', 'KERN8 SOURCE SCOPE PASS', 'KERN8 SOURCE RECALL PASS', 'KERN8 SNAPSHOT RESCUE PASS', 'KERN8 HOME ORGANIZATION PASS', 'KERN8 HOME MULTI SOURCE PASS', 'KERN8 HOME CONTEXT PASS', 'KERN8 HOME BROWSE PASS', 'KERN8 HOME REFRESH PASS', 'KERN8 HOME Q4 DOCUMENT PASS', 'KERN8 HOME SMALL CONTEXT PASS', 'KERN8 VAULT TRANSFER PASS', 'KERN8 HOME SESSION PASS', 'KERN8 HOME UPDATE PASS', 'KERN8 OS CPU PREVIEW READY', PASS, TOKENS, 'Model SHA256 mismatch', 'KERN8 OS RAM BUDGET REFUSED', 'KERN8 OS RAM OVERRIDE GUARDED', 'KERN8 OS STDIN FRAMING GUARDED', *extra):
        if value not in log: raise AssertionError(f'Boot did not report {value!r}')
    if p.returncode or 'KERN8 OS SELFTEST FAIL' in log:
        raise AssertionError(f'Guest failed, QEMU exit={p.returncode}')


def media_digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def prepare_exfat(direct, boot, image):
    """Populate only the test's disposable virtual image in an isolated VM."""
    sp.run(['mkfs.exfat', str(image)], check=True)
    args = direct + ['-kernel', str(boot/'vmlinuz'), '-initrd', str(boot/'initrd.gz'),
                     '-append', 'quiet console=ttyS0,115200', '-drive',
                     f'if=virtio,format=raw,file={image}']
    guest = sp.Popen(args, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT)
    output = bytearray()
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(guest.stdout, selectors.EVENT_READ)
            def wait(marker):
                deadline = time.monotonic() + 30
                while marker not in output:
                    if time.monotonic() > deadline:
                        raise AssertionError(f'ExFAT preparation did not report {marker!r}')
                    if selector.select(0.2):
                        chunk = os.read(guest.stdout.fileno(), 4096)
                        if not chunk:
                            raise AssertionError('ExFAT preparation guest ended prematurely')
                        output.extend(chunk)
            wait(b'Offline local console;')
            # Deliberately separate from the appliance's read-only user path.
            # Only a newly-created throwaway disk is attached to this VM.
            guest.stdin.write(b'kern8-drivers; modprobe exfat && mount -t exfat /dev/vda /models && cp /fixture/tiny.gguf /models/tiny.gguf && umount /models && echo K8_EXFAT_PREPARED; poweroff -f\n')
            guest.stdin.flush()
            wait(b'Power down')
            guest.wait(timeout=10)
        if guest.returncode or b'K8_EXFAT_PREPARED' not in output.splitlines():
            raise AssertionError('ExFAT fixture could not be written to test image')
    finally:
        if guest.poll() is None:
            guest.kill()
            guest.wait()
        guest.stdin.close()
        guest.stdout.close()
        print(output.decode('utf-8', 'replace'))


def check_media(direct, boot, fixture, fs):
    """Test the real offline console with a writable virtual disk; require ro mount."""
    digest = '047bf46455a544931cff6fef14d7910154c56afbc23ab1c5e56a72e69912c04b'
    if media_digest(fixture) != digest:
        raise ValueError('incorrect media fixture SHA256')
    with tempfile.TemporaryDirectory(prefix='kern8-test-media-') as name:
        image = Path(name) / 'media.img'
        with image.open('xb') as f:
            f.truncate(32 * 1024 * 1024)
        if fs == 'vfat':
            sp.run(['mkfs.fat', '-F', '16', '-n', 'K8MODEL', str(image)], check=True)
            sp.run(['mcopy', '-i', str(image), str(fixture), '::/tiny.gguf'], check=True)
        elif fs == 'ext4':
            files = Path(name) / 'files'
            files.mkdir()
            shutil.copyfile(fixture, files/'tiny.gguf')
            sp.run(['mkfs.ext4', '-q', '-F', '-d', str(files), str(image)], check=True)
            # Force needs_recovery on an otherwise consistent test filesystem.
            # A normal read-only mount can replay the journal/clear this flag.
            sp.run(['debugfs', '-w', '-R', 'feature needs_recovery', str(image)], check=True)
        elif fs == 'exfat':
            prepare_exfat(direct, boot, image)
        else:
            raise ValueError('unsupported test filesystem')
        before = media_digest(image)
        args = direct + ['-kernel', str(boot/'vmlinuz'), '-initrd', str(boot/'initrd.gz'),
                         '-append', 'quiet console=ttyS0,115200', '-drive',
                         f'if=virtio,format=raw,file={image}']
        guest = sp.Popen(args, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT)
        output = bytearray()
        with selectors.DefaultSelector() as selector:
            selector.register(guest.stdout, selectors.EVENT_READ)
            def wait(marker, exact=False):
                deadline = time.monotonic() + 30
                def seen():
                    return marker in output.splitlines() if exact else marker in output
                while not seen():
                    if time.monotonic() > deadline:
                        raise AssertionError(f'Guest did not report {marker!r}')
                    if selector.select(0.2):
                        chunk = os.read(guest.stdout.fileno(), 4096)
                        if not chunk:
                            raise AssertionError('Guest ended prematurely')
                        output.extend(chunk)
            sequence = 0
            def command(line):
                # BusyBox ash has a finite interactive line buffer. Send bounded
                # commands individually, waiting for a full output line (not echo).
                nonlocal sequence
                sequence += 1
                marker = f'KERN8_TEST_COMMAND_{sequence}'
                guest.stdin.write(f'{line}; echo {marker}\n'.encode())
                guest.stdin.flush()
                wait(marker.encode(), exact=True)
            try:
                wait(b'Offline local console;')
                mount = 'kern8-mount /dev/vda' if fs == 'vfat' else f'kern8-mount --type {fs} /dev/vda'
                wrong = 'ext4' if fs == 'vfat' else 'vfat'
                command('kern8-drivers; '
                        'if kern8-mount --type unknown /dev/vda; then echo INVALID_TYPE_ACCEPTED; '
                        'else echo INVALID_TYPE_REFUSED; fi; '
                        f'if kern8-mount --type {wrong} /dev/vda; then echo WRONG_TYPE_ACCEPTED; '
                        'else echo WRONG_TYPE_REFUSED; fi; '
                        'if grep -q " /models " /proc/mounts; then echo UNEXPECTED_MOUNT; poweroff -f; fi')
                command(f'if kern8-stage /models/tiny.gguf {digest}; then echo STAGE_UNMOUNTED_ACCEPTED; '
                        'elif [ "$?" -eq 2 ]; then echo STAGE_UNMOUNTED_REFUSED; fi')
                command(f'{mount} && grep " /models " /proc/mounts && '
                        f'kern8-run /models/tiny.gguf {digest} --ctx 128 --threads 1 --tokens 20 --ids '
                        '"Once upon a time" && echo STORAGE_TEST_OK; '
                        f'if {mount}; then echo STACKED_MOUNT_ACCEPTED; else echo STACKED_MOUNT_REFUSED; fi')
                command(f'if kern8-stage /models/../fixture/tiny.gguf {digest}; then echo STAGE_ESCAPE_ACCEPTED; '
                        'elif [ "$?" -eq 2 ]; then echo STAGE_ESCAPE_REFUSED; fi; '
                        f'if kern8-stage --max-mib 0 /models/tiny.gguf {digest}; then echo STAGE_ZERO_ACCEPTED; '
                        'elif [ "$?" -eq 2 ]; then echo STAGE_ZERO_REFUSED; fi')
                command(f'if kern8-stage --max-mib 1 /models/tiny.gguf {digest}; then echo STAGE_CAP_ACCEPTED; '
                        'elif [ "$?" -eq 6 ]; then echo STAGE_CAP_REFUSED; fi; '
                        f'if kern8-stage /models/tiny.gguf {"0"*64}; then echo STAGE_HASH_ACCEPTED; '
                        'elif [ "$?" -eq 3 ]; then echo STAGE_HASH_REFUSED; fi; '
                        'if grep -q " /ram-model " /proc/mounts; then echo STAGE_PARTIAL_MOUNT; poweroff -f; fi')
                stage = 'kern8-stage --max-mib 2' if fs == 'vfat' else 'kern8-stage'
                command(f'{stage} /models/tiny.gguf {digest} && grep " /ram-model " /proc/mounts && echo STAGE_OK; '
                        f'if kern8-stage /models/tiny.gguf {digest}; then echo STAGE_REPLACED; '
                        'elif [ "$?" -eq 2 ]; then echo STAGE_REPLACE_REFUSED; fi')
                command('umount /models && ! grep -q " /models " /proc/mounts && echo SOURCE_UNMOUNTED; '
                        'if echo invalid >> /ram-model/model.gguf; then echo STAGE_WRITABLE; '
                        'else echo STAGE_READ_ONLY; fi; '
                        f'kern8-run /ram-model/model.gguf {digest} --ctx 128 --threads 1 --tokens 20 --ids '
                        '"Once upon a time" && echo RAM_INFERENCE_OK; '
                        'umount /ram-model && ! grep -q " /ram-model " /proc/mounts && echo STAGE_UNMOUNTED')
                guest.stdin.write(b'poweroff -f\n')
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
        mounts = [line.split()[3].split(',') for line in lines
                  if line.startswith(f'/dev/vda /models {fs} ')]
        if (guest.returncode or not {'STORAGE_TEST_OK', 'INVALID_TYPE_REFUSED',
            'WRONG_TYPE_REFUSED', 'STACKED_MOUNT_REFUSED'} <= set(lines) or
            {'INVALID_TYPE_ACCEPTED', 'WRONG_TYPE_ACCEPTED', 'UNEXPECTED_MOUNT',
             'STACKED_MOUNT_ACCEPTED'} & set(lines) or len(mounts) != 1 or
            not {'ro', 'nosuid', 'nodev', 'noexec'} <= set(mounts[0]) or
            (fs == 'ext4' and not {'noload', 'norecovery'} & set(mounts[0])) or TOKENS not in log):
            raise AssertionError('External media inference did not complete as expected')
        if media_digest(image) != before:
            raise AssertionError('External model media was modified')
        ram_mounts = [line.split()[3].split(',') for line in lines
                      if line.startswith('tmpfs /ram-model tmpfs ')]
        # Linux rounds the byte cap to a whole page. Confirm the tmpfs ceiling
        # remains the fixture size rounded up to 4 KiB (x86-64 guest).
        cap_kib = (fixture.stat().st_size + 4095) // 4096 * 4
        if (not {'STAGE_UNMOUNTED_REFUSED', 'STAGE_ESCAPE_REFUSED', 'STAGE_ZERO_REFUSED',
                 'STAGE_CAP_REFUSED', 'STAGE_HASH_REFUSED', 'STAGE_OK',
                 'STAGE_REPLACE_REFUSED', 'SOURCE_UNMOUNTED', 'STAGE_READ_ONLY',
                 'RAM_INFERENCE_OK', 'STAGE_UNMOUNTED'} <= set(lines) or
                {'STAGE_UNMOUNTED_ACCEPTED', 'STAGE_ESCAPE_ACCEPTED', 'STAGE_ZERO_ACCEPTED',
                 'STAGE_CAP_ACCEPTED', 'STAGE_HASH_ACCEPTED', 'STAGE_PARTIAL_MOUNT',
                 'STAGE_REPLACED', 'STAGE_WRITABLE'} & set(lines) or
                len(ram_mounts) != 1 or
                not {'ro', 'nosuid', 'nodev', 'noexec', f'size={cap_kib}k'} <= set(ram_mounts[0]) or
                sum(line.strip() == TOKENS for line in lines) != 2):
            raise AssertionError('RAM staging or offline inference did not complete as expected')
        print(f'Read-only external {fs} media and detached RAM inference passed; SHA256 unchanged')


def check_cold_home(direct, boot, fixture):
    """Export on one VM, power down, restore verified bytes on a fresh VM."""
    model_sha = media_digest(fixture)
    with tempfile.TemporaryDirectory(prefix='kern8-test-home-') as name:
        work = Path(name)
        model, backup = work/'model.img', work/'backup.img'
        for image, label in ((model, 'K8MODEL'), (backup, 'K8HOME')):
            with image.open('xb') as f:
                f.truncate(32 * 1024 * 1024)
            sp.run(['mkfs.fat', '-F', '16', '-n', label, str(image)], check=True)
        sp.run(['mcopy', '-i', str(model), str(fixture), '::/tiny.gguf'], check=True)
        model_before = media_digest(model)
        backup_before = media_digest(backup)
        def session(commands, readonly, data_disk=backup, crash=False):
            args = direct + ['-kernel', str(boot/'vmlinuz'), '-initrd', str(boot/'initrd.gz'),
                             '-append', 'quiet console=ttyS0,115200', '-drive',
                             f'if=virtio,format=raw,readonly=on,file={model}', '-drive',
                             f'if=virtio,format=raw,readonly={readonly},file={data_disk}']
            guest = sp.Popen(args, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT)
            output = bytearray()
            try:
                with selectors.DefaultSelector() as selector:
                    selector.register(guest.stdout, selectors.EVENT_READ)
                    def wait(marker, exact=False):
                        deadline = time.monotonic() + 30
                        while not (marker in output.splitlines() if exact else marker in output):
                            if time.monotonic() > deadline or b"K8_COLD_ERROR" in output.splitlines():
                                raise AssertionError(f'Cold Home guest did not report {marker!r}')
                            if selector.select(0.2):
                                chunk = os.read(guest.stdout.fileno(), 4096)
                                if not chunk:
                                    raise AssertionError('Cold Home guest ended prematurely')
                                output.extend(chunk)
                    wait(b'Offline local console;')
                    for i, line in enumerate(commands):
                        marker = f'K8_COLD_STEP_{i}'
                        # Split both sentinels in the shell input. Even a wrapped
                        # serial echo must never look like the command result.
                        wire = f'{{ {line}; }} && echo K8_COLD_""STEP_{i} || echo K8_COLD_""ERROR\n'
                        guest.stdin.write(wire.encode())
                        guest.stdin.flush()
                        wait(marker.encode(), exact=True)
                    if crash:
                        # The guest has acknowledged the command but never gets
                        # an opportunity to sync, detach or power down cleanly.
                        guest.kill()
                        guest.wait(timeout=10)
                    else:
                        guest.stdin.write(b'poweroff -f\n')
                        guest.stdin.flush()
                        wait(b'Power down')
                        guest.wait(timeout=10)
                if (crash and guest.returncode != -9) or (not crash and guest.returncode):
                    raise AssertionError('Cold Home guest poweroff failed')
            finally:
                if guest.poll() is None:
                    guest.kill()
                    guest.wait()
                guest.stdin.close()
                guest.stdout.close()
                print(output.decode('utf-8', 'replace'))
            return output.decode('utf-8', 'replace').splitlines()

        # Only the fresh backup image is writable during export. The model
        # image is also protected by QEMU independently of the guest mount.
        mount = 'kern8-drivers; kern8-mount /dev/vda && mkdir /backup'
        export_log = session([
            mount + ' && mount -t vfat -o rw,nosuid,nodev,noexec /dev/vdb /backup',
            "printf 'note device PC17\\npin site Bonn\\ntask audit Inspect\\ndone audit\\nquit\\n' | kern8-home cold",
            "printf '\\357\\273\\277Site PC17 is Bonn.' > /tmp/guide.txt && kern8-vault plan-ingest cold /tmp/guide.txt guide && kern8-vault ingest cold /tmp/guide.txt guide",
            "printf 'rename-source guide manual\\ndocuments 0\\ndocument manual 0\\ndocument-around manual_1 2\\ncapacity\\nprogress\\nbrowse tasks 0\\nrecall-page 0 site pc17\\nrecall-source-page manual 0 site pc17\\nrecall-source-page guide 0 site pc17\\nquit\\n' | kern8-home cold",
            "printf 'quit\\n' | kern8-home batch",
            "printf '\\357\\273\\277verify Inspect logs\\r\\nreview Check patch' > /tmp/tasks.txt && kern8-vault plan-tasks batch /tmp/tasks.txt && kern8-vault ingest-tasks batch /tmp/tasks.txt",
            '! kern8-vault ingest-tasks batch /tmp/tasks.txt',
            "printf 'done verify\\nquit\\n' | kern8-home batch",
            "kern8-vault export-tasks batch /tmp/open.txt && cat /tmp/open.txt",
            "! kern8-vault export-tasks batch /tmp/open.txt",
            "printf 'quit\\n' | kern8-home batchcopy",
            "kern8-vault ingest-tasks batchcopy /tmp/open.txt",
            "printf 'progress\\nquit\\n' | kern8-home batchcopy",
            "printf 'open verify\\nquit\\n' | kern8-home batch",

            "printf 'progress\\nquit\\n' | kern8-home batch",
            "kern8-vault ingest cold /tmp/guide.txt discard",
            "printf 'remove-source discard\\nrecall-source discard site\\nquit\\n' | kern8-home cold",
            'kern8-vault export cold /backup/work.k8',
            '! kern8-vault export cold /backup/work.k8',
            'sync && umount /backup && umount /models'], 'off')
        hashes = [m.group(1) for line in export_log
                  if (m := re.fullmatch(r'([0-9a-f]{64})  /backup/work\.k8', line))]
        if (len(hashes) != 1 or media_digest(backup) == backup_before or
                'INGEST PLAN mode=new remove=0 add=1 used=4 limit=128 free=124' not in export_log or
                'TASK PLAN add=2 used=2 limit=128 free=126' not in export_log or
                'Imported 2 open tasks' not in export_log or
                'review Check patch' not in export_log or
                'Imported 1 open tasks' not in export_log or
                'PROGRESS total=1 open=1 done=0 percent=0' not in export_log or
                'PROGRESS total=2 open=2 done=0 percent=0' not in export_log or
                'DOCUMENT [manual] lines=1 first=1 last=1' not in export_log or
                'DOCUMENT AROUND [manual_1] first=1 last=3 shown=1' not in export_log or
                'PROGRESS total=1 open=0 done=1 percent=100' not in export_log or
                'CAPACITY used=4 limit=128 free=124 notes=1 pins=1 open=0 done=1 source_lines=1' not in export_log or
                'SOURCE [manual_1] Site PC17 is Bonn.' not in export_log or 'UNKNOWN' not in export_log or
                export_log.count('MATCH PAGE offset=0 shown=1 total=1 next=end') != 2 or
                'MATCH PAGE offset=0 shown=0 total=0 next=end' not in export_log):
            raise AssertionError('Cold Home export not confirmed')
        # Separate trusted receipt: read the actual file from the powered-off
        # disk outside either guest, then verify the reported digest.
        receipt = work/'workspace.k8'
        sp.run(['mcopy', '-i', str(backup), '::/work.k8', str(receipt)], check=True)
        digest = media_digest(receipt)
        if digest != hashes[0]:
            raise AssertionError('Cold Home export checksum mismatch')
        print(f'Cold Home independent export SHA256: {digest}')
        backup_saved = media_digest(backup)
        restore_log = session([
            mount + ' && mount -t vfat -o ro,nosuid,nodev,noexec /dev/vdb /backup',
            'test ! -e /run/home/cold && echo K8_COLD_EMPTY_RAM',
            f'! kern8-vault audit /backup/work.k8 {"0"*64}',
            'test ! -e /run/home/cold',
            f'kern8-vault audit /backup/work.k8 {digest}',
            f'! kern8-vault import cold /backup/work.k8 {"0"*64}',
            'test ! -e /run/home/cold',
            f'kern8-vault import cold /backup/work.k8 {digest}',
            f'! kern8-vault import cold /backup/work.k8 {digest}',
            f'! kern8-vault compare cold /backup/work.k8 {"0"*64}',
            f'kern8-vault compare cold /backup/work.k8 {digest}',
            f"printf 'list\\ncapacity\\nstatus\\nraw Once upon a time\\nquit\\n' | kern8-home --q4 cold /models/tiny.gguf {model_sha}",
            'umount /backup && umount /models'], 'on')
        expected = {'K8_COLD_EMPTY_RAM',
                    'BACKUP used=4 limit=128 free=124 notes=1 pins=1 open=0 done=1 source_lines=1',
                    'BACKUP COMPARE current=4 backup=4 added=0 removed=0 changed=0 identical=4',
                    'N device PC17 | P site Bonn | D audit Inspect | R manual_1 Site PC17 is Bonn.'}
        if (not expected <= set(restore_log) or
                not any(line.startswith('HOME used=4/128 model=loaded ') for line in restore_log) or
                not any(line.startswith('USAGE prompt=5 reused=0 generated=8 ') for line in restore_log) or
                media_digest(backup) != backup_saved or media_digest(model) != model_before):
            raise AssertionError('Cold Home restore did not preserve verified workspace')
        print(f'Cold Home model image unchanged SHA256: {model_before}')
        print(f'Cold Home backup image unchanged on restore SHA256: {backup_saved}')
        print('Cold Home recovery passed: two isolated guests, verified export/import, unchanged media on restore')

        # Test the user-facing builder and guest workflow together. A rejected
        # ID gets its own boot so the host can compare every byte of the image.
        script = str(Path(__file__).with_name('store-image.py'))
        store = work/'home.img'
        build = [sys.executable, script, str(store), 'desk_7', '--size-mib', '32']
        for invalid in ('', '../bad', 'two words', 'a'*33):
            if sp.run(build[:3]+[invalid], capture_output=True).returncode == 0 or store.exists():
                raise AssertionError('Invalid volume ID accepted')
        sp.run(build, check=True)
        clean = media_digest(store)
        if (sp.run(build, capture_output=True).returncode == 0 or
                media_digest(store) != clean or store.stat().st_mode & 0o077):
            raise AssertionError('Private store creation or overwrite guard failed')
        rejected = session([
            'kern8-drivers; ! kern8-store attach /dev/vdb wrong',
            '! grep -q " /store " /proc/mounts',
            '! kern8-home --store desk_7 desk </dev/null',
            '! kern8-vault --store desk_7 export desk /tmp/missing.k8',
            'test ! -e /run/home/desk'], 'off', store)
        if 'Home store: volume ID mismatch' not in rejected or media_digest(store) != clean:
            raise AssertionError('Foreign store modified or wrong rejection')
        print('Home store mismatch refused, image unchanged:', clean)

        attach = 'kern8-drivers; kern8-mount /dev/vda && kern8-store attach /dev/vdb desk_7'
        saved = session([
            attach,
            'kern8-store check desk_7 && grep " /store " /proc/mounts',
            '! kern8-store attach /dev/vdb desk_7',
            '! kern8-home --store wrong desk </dev/null',
            '! kern8-store detach wrong',
            '(cd /store/workspaces && ! kern8-store detach desk_7)',
            "printf 'note device PC17\\npin site Bonn\\ntask todo Verify\\nsnapshot\\ndone todo\\nquit\\n' | kern8-home --store desk_7 desk",
            "printf '\\357\\273\\277Site PC17 is Bonn.' > /tmp/guide.txt && kern8-vault --store desk_7 plan-ingest desk /tmp/guide.txt guide && kern8-vault --store desk_7 ingest desk /tmp/guide.txt guide",
            "printf 'rename-source guide manual\\ndocuments 0\\ndocument manual 0\\ndocument-around manual_1 2\\ncapacity\\nprogress\\nbrowse tasks 0\\nrecall-page 0 site pc17\\nrecall-source-page manual 0 site pc17\\nrecall-source-page guide 0 site pc17\\nquit\\n' | kern8-home --store desk_7 desk",
            "kern8-vault --store desk_7 ingest desk /tmp/guide.txt discard",
            "printf 'remove-source discard\\nrecall-source discard site\\nquit\\n' | kern8-home --store desk_7 desk",
            '! kern8-vault --store desk_7 export desk /store/workspaces/bad.k8',
            'kern8-vault --store desk_7 export desk /tmp/ok.k8',
            "printf 'note device RAM_ONLY\\nquit\\n' | kern8-home desk",
            'kern8-store detach desk_7 && umount /models',
            '! kern8-home --store desk_7 desk </dev/null'], 'off', store)
        if (media_digest(store) == clean or 'Home store detached: desk_7' not in saved or
                'Imported 1 source lines' not in saved or
                'INGEST PLAN mode=new remove=0 add=1 used=4 limit=128 free=124' not in saved or
                'DOCUMENT [manual] lines=1 first=1 last=1' not in saved or
                'DOCUMENT AROUND [manual_1] first=1 last=3 shown=1' not in saved or
                'PROGRESS total=1 open=0 done=1 percent=100' not in saved or
                'CAPACITY used=4 limit=128 free=124 notes=1 pins=1 open=0 done=1 source_lines=1' not in saved or
                'SOURCE [manual_1] Site PC17 is Bonn.' not in saved or 'UNKNOWN' not in saved or
                saved.count('MATCH PAGE offset=0 shown=1 total=1 next=end') != 2 or
                'MATCH PAGE offset=0 shown=0 total=0 next=end' not in saved or
                not any(line.startswith('/dev/vdb /store ext4 ') and
                        {'rw','nodev','nosuid','noexec'} <= set(line.split()[3].split(','))
                        for line in saved)):
            raise AssertionError('Private store write and detach failed')
        interrupted = session([
            attach,
            "printf 'task check First\\nsnapshot\\ndone check\\nquit\\n' | kern8-home --store desk_7 interrupted"
        ], 'off', store, crash=True)
        if interrupted.count('OK saved') != 2 or 'OK snapshot' not in interrupted:
            raise AssertionError('Unconfirmed writes before simulated guest loss')
        reopened = session([
            'test ! -e /run/home/desk && ! grep -q " /store " /proc/mounts',
            attach,
            "printf 'tasks\\nrestore\\ntasks\\nquit\\n' | kern8-home --store desk_7 interrupted",
            f'! kern8-home --store desk_7 --q4 desk /models/tiny.gguf {"0"*64} </dev/null',
            f"printf 'list\\ncapacity\\nstatus\\nraw Once upon a time\\nrestore\\ntasks\\nquit\\n' | kern8-home --store desk_7 --q4 desk /models/tiny.gguf {model_sha}",
            'test ! -e /run/home/desk && kern8-store detach desk_7 && umount /models'], 'off', store)
        if (not {'N device PC17 | P site Bonn | D todo Verify | R manual_1 Site PC17 is Bonn.',
                 'T todo Verify', 'Model SHA256 mismatch', 'Home store detached: desk_7',
                 'D check First', 'T check First',
                 'CAPACITY used=4 limit=128 free=124 notes=1 pins=1 open=0 done=1 source_lines=1'} <= set(reopened)
                or not any(line.startswith('HOME used=4/128 model=loaded ') and ' kv=3 ' in line for line in reopened)
                or not any(line.startswith('USAGE prompt=5 reused=0 generated=8 ') for line in reopened)
                or media_digest(model) != model_before):
            raise AssertionError('Cold private store recovery failed')
        sp.run(['e2fsck', '-fn', str(store)], check=True)
        print('Persistent Home passed: fresh guests, independent RAM, Q4, SIGKILL recovery, snapshot, clean ext4, unchanged model')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('boot',type=Path); p.add_argument('--qemu',default='qemu-system-x86_64')
    p.add_argument('--share',type=Path,help='Optional QEMU data directory')
    p.add_argument('--bios',type=Path,help='SeaBIOS binary for direct boot if not auto-discovered')
    p.add_argument('--uefi-image',type=Path,help='Optional image created with --selftest')
    p.add_argument('--media-fixture', type=Path, help='Test external writable FAT and ext4 images with pinned fixture, mounted read-only in guest; requires mkfs.fat, mcopy, mkfs.ext4 and debugfs')
    p.add_argument('--exfat', action='store_true', help='Also test a disposable exFAT model image; requires mkfs.exfat and embedded fixture')
    p.add_argument('--pxelinux', type=Path, help='Optional BIOS PXE test with trusted distro pxelinux.0')
    p.add_argument('--ldlinux', type=Path, help='Matching BIOS ldlinux.c32')
    p.add_argument('--ovmf-code',type=Path); p.add_argument('--ovmf-vars',type=Path)
    a=p.parse_args()
    base=[a.qemu,'-m','256','-smp','2','-display','none','-vga','none','-serial','stdio','-monitor','none','-nic','none','-no-reboot']
    if a.share: base+=['-L',str(a.share)]
    direct=base+['-machine','accel=tcg']
    if a.bios: direct+=['-bios',str(a.bios)]
    check(direct+['-kernel',str(a.boot/'vmlinuz'),'-initrd',str(a.boot/'initrd.gz'),'-append','quiet console=ttyS0,115200 kern8.selftest=1'])
    if a.uefi_image:
        # A corrupt built input must fail before an image is created.
        with tempfile.TemporaryDirectory(prefix='kern8-test-uefi-') as name:
            corrupt = Path(name)/'corrupt'
            shutil.copytree(a.boot, corrupt)
            script = str(Path(__file__).with_name('uefi-image.py'))
            for rel in ('initrd.gz', 'loader/entries/kern8.conf'):
                bad = Path(name)/'bad.img'
                original = (corrupt/rel).read_bytes()
                (corrupt/rel).write_bytes(original+b'corrupt')
                failed = sp.run([sys.executable, script, str(corrupt), str(bad),
                                 '--size-mib', '64', '--selftest'], capture_output=True)
                if not failed.returncode or bad.exists() or b'UEFI input checksum mismatch' not in failed.stderr:
                    raise AssertionError(f'Corrupt UEFI input accepted: {rel}')
                (corrupt/rel).write_bytes(original)
            print('UEFI staging checks passed (corrupt initrd and loader refused)')
        if not (a.ovmf_code and a.ovmf_vars): p.error('--uefi-image requires matching --ovmf-code and --ovmf-vars')
        with tempfile.TemporaryDirectory() as d:
            var=Path(d)/'vars.fd'; shutil.copyfile(a.ovmf_vars,var)
            check(base+['-machine','q35,accel=tcg','-drive',f'if=pflash,format=raw,readonly=on,file={a.ovmf_code}',
                   '-drive',f'if=pflash,format=raw,file={var}','-drive',f'if=virtio,format=raw,readonly=on,file={a.uefi_image}'])
    if a.exfat and not a.media_fixture: p.error('--exfat requires --media-fixture')
    if a.media_fixture:
        for fs in ('vfat', 'ext4') + (('exfat',) if a.exfat else ()):
            check_media(direct, a.boot, a.media_fixture, fs)
        check_cold_home(direct, a.boot, a.media_fixture)
    if a.pxelinux or a.ldlinux:
        if not (a.pxelinux and a.ldlinux):
            p.error('--pxelinux requires matching --ldlinux')
        with tempfile.TemporaryDirectory(prefix='kern8-test-pxe-') as name:
            staging = Path(name)/'tftp'
            script = str(Path(__file__).with_name('pxe-pack.py'))
            flags = ['--pxelinux', str(a.pxelinux), '--ldlinux', str(a.ldlinux)]
            # Verify corrupt build inputs are refused before staging and that
            # regular packaging doesn't accidentally enable the fixture mode.
            corrupt = Path(name)/'corrupt'
            corrupt.mkdir()
            shutil.copyfile(a.boot/'SHA256SUMS', corrupt/'SHA256SUMS')
            shutil.copyfile(a.boot/'vmlinuz', corrupt/'vmlinuz')
            (corrupt/'initrd.gz').write_bytes(b'wrong')
            bad = Path(name)/'bad'
            failed = sp.run([sys.executable, script, str(corrupt), str(bad), *flags],
                            capture_output=True)
            if not failed.returncode or bad.exists() or b'boot checksum mismatch' not in failed.stderr:
                raise AssertionError('Corrupt boot input was not rejected')
            normal = Path(name)/'normal'
            sp.run([sys.executable, script, str(a.boot), str(normal), *flags], check=True)
            if 'kern8.selftest' in (normal/'pxelinux.cfg/default').read_text():
                raise AssertionError('Normal PXE staging enables selftest')
            before = media_digest(normal/'SHA256SUMS')
            failed = sp.run([sys.executable, script, str(a.boot), str(normal), *flags],
                            capture_output=True)
            if not failed.returncode or media_digest(normal/'SHA256SUMS') != before:
                raise AssertionError('Existing PXE staging was overwritten')
            print('PXE staging checks passed (corrupt input and existing directory refused)')
            sp.run([sys.executable, str(Path(__file__).with_name('pxe-pack.py')),
                    str(a.boot), str(staging), '--pxelinux', str(a.pxelinux),
                    '--ldlinux', str(a.ldlinux), '--selftest'], check=True)
            # No disk, no host-facing listener or bridge, no outside access.
            check(direct+['-boot', 'order=n', '-netdev',
                          f'user,id=pxe,restrict=on,tftp={staging},bootfile=pxelinux.0',
                          '-device', 'e1000,netdev=pxe'], extra=('PXELINUX',))
            print('Isolated BIOS PXE diskless inference passed')
    print('Kern8 OS boot integration passed (CPU only)')

if __name__=='__main__': main()
