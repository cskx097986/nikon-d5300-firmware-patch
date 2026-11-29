#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Build QEMU with the D5300 research machine. Downloads nothing and installs nothing.
#
#   qemu/build.sh DIR
#
# The machine is written against upstream QEMU 9.1.0: the release tarball qemu-9.1.0.tar.xz from https://download.qemu.org/
# (git tag v9.1.0, commit fd1952d814da738ed107e05583b3e02ac11e88ff). Other versions are untested.
#   DIR/src/qemu-9.1.0   the unpacked QEMU source; the files in qemu/ are copied into its hw/arm/
#   DIR/tools            optional: a Python environment with meson and ninja (used before the system's)
#   DIR/sysroot          optional: glib, zlib and libfdt development headers unpacked from distribution packages
# The result is DIR/build/qemu-system-arm. See docs/emulation.md.
set -euo pipefail
if [ $# -ne 1 ] || [ "$1" = -h ] || [ "$1" = --help ]; then sed -n '3,12s/^# \{0,1\}//p' "$0"; exit 1; fi
here="$(cd "$(dirname "$0")" && pwd)"
dir="$(cd "$1" && pwd)"
src="$dir/src/qemu-9.1.0"
[ -f "$src/configure" ] || { echo "$src/configure not found: unpack qemu-9.1.0.tar.xz into $dir/src first" >&2; exit 1; }
cp "$here/d5300.c" "$here/d5300-jpeg.c.inc" "$here/d5300-capture.c.inc" "$src/hw/arm/"
grep -q CONFIG_D5300 "$src/hw/arm/meson.build" ||
  sed -i "0,/^arm_ss.add/s//arm_ss.add(when: 'CONFIG_D5300', if_true: files('d5300.c'))\n&/" "$src/hw/arm/meson.build"
sed -i '/^config D5300$/,$d' "$src/hw/arm/Kconfig"          # ours is the last entry: write it again in case it changed
printf 'config D5300\n    bool\n    default y\n    depends on TCG && ARM\n    select A9MPCORE\n    select PL061\n    select PL022\n    select SDHCI\n    select PL330\n    select OR_IRQ\n' >> "$src/hw/arm/Kconfig"
printf 'CONFIG_D5300=y\n' > "$src/configs/devices/arm-softmmu/d5300.mak"
export PATH="$dir/tools/bin:$PATH"
arch="$(gcc -print-multiarch)"                             # such as x86_64-linux-gnu; empty where distributions do not use it
lib="$dir/sysroot/usr/lib/$arch"
inc="$dir/sysroot/usr/include"
flags=()
if [ -d "$lib" ]; then
  export PKG_CONFIG_PATH="$lib/pkgconfig" PKG_CONFIG_SYSROOT_DIR="$dir/sysroot"
  flags=(--extra-cflags="-I$inc -I$inc/$arch" --extra-ldflags="-L$lib")
fi
mkdir -p "$dir/build" && cd "$dir/build"
[ -e build.ninja ] || "$src/configure" --target-list=arm-softmmu --without-default-features --without-default-devices \
  --with-devices-arm=d5300 --enable-tcg --enable-fdt=system --disable-docs --disable-werror --python=python3 ${flags[@]+"${flags[@]}"}
ninja qemu-system-arm
