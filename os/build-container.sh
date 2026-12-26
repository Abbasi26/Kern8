#!/bin/sh
# Run only in a disposable Debian trixie container. Source read-only, output
# mounted separately. No host devices, privileged mounts or host package install.
set -eu
[ -f /src/os/home.c ] && [ -d /out ] && [ -f /etc/debian_version ] ||
  { echo 'Expected /src and /out inside a Debian build container' >&2; exit 2; }
[ ! -e /out/Kern8-OS ] || { echo 'Output already exists' >&2; exit 2; }
cd "$(mktemp -d)"
apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
  build-essential python3 busybox-static kmod systemd-boot-efi dosfstools mtools fdisk
pkg=$(apt-cache depends linux-image-amd64 | awk '/Depends: linux-image-[0-9]/{print $2;exit}')
test -n "$pkg"
apt-get download "$pkg"
dpkg-deb -x linux-image-*.deb kernel
python3 /src/os/build.py --kernel kernel/boot/vmlinuz-* --modules kernel/usr/lib/modules/* \
  --busybox /usr/bin/busybox --efi /usr/lib/systemd/boot/efi/systemd-bootx64.efi --out bootfiles
python3 /src/os/uefi-image.py bootfiles kern8.img --size-mib 64
mkdir /out/Kern8-OS
cp -R bootfiles kern8.img /out/Kern8-OS/
cd /out/Kern8-OS
(cd bootfiles && sha256sum -c SHA256SUMS)
sha256sum kern8.img > image.sha256
