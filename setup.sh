#!/bin/bash
# From a clone to a decoded firmware. Safe to run again. It installs nothing and downloads nothing: where something is
# missing it prints the command that would get it.
#
#   ./setup.sh [FIRMWARE]           check FIRMWARE (default firmware/D5300_0103.bin), decode it into work/D5300, build the helpers
#   ./setup.sh --ghidra [FIRMWARE]  also import it into Ghidra (needs GHIDRA_HOME; about 10 minutes, about 8 GB of memory)
#
# FIRMWARE is your own copy of Nikon's D5300 firmware C 1.03, downloaded from Nikon's download centre (the .bin inside Nikon's
# .exe or .dmg). Nikon's firmware is not in this repository. Everything generated goes into work/, which git ignores.
set -euo pipefail
cd "$(dirname "$0")"
SHA256=59c893dfb15e79a8fd10507ac2aa84ffde6c6f0fea51d6a12d12e588c3d7ecff
KEYS="${NIKON_KEYS:-third_party/expeed-firmware-tool/key_all.json}"
VENV=work/venv/bin/python

ghidra=0; fw=firmware/D5300_0103.bin
for arg in "$@"; do
  case "$arg" in
    --ghidra) ghidra=1 ;;
    -h|--help) sed -n '2,9s/^# \{0,1\}//p' "$0"; exit 0 ;;
    -*) echo "unknown option $arg"; exit 1 ;;
    *) fw="$arg" ;;
  esac
done

command -v python3 >/dev/null || { echo "missing: python3 (3.8 or newer)"; exit 1; }
python3 -c 'import sys; sys.exit(sys.version_info < (3, 8))' || { echo "Python 3.8 or newer is required"; exit 1; }

if [ ! -f "$fw" ]; then
  cat <<EOF
Firmware not found: $fw
Download Nikon's D5300 firmware C 1.03 from Nikon's download centre, take D5300_0103.bin out of Nikon's .exe or .dmg, and
run ./setup.sh /path/to/D5300_0103.bin (or put it at firmware/D5300_0103.bin). Expected SHA-256:
  $SHA256
EOF
  exit 1
fi
have="$(python3 -c 'import hashlib, sys; print(hashlib.sha256(open(sys.argv[1], "rb").read()).hexdigest())' "$fw")"
if [ "$have" != "$SHA256" ]; then
  echo "$fw is not D5300 firmware C 1.03:"; echo "  expected SHA-256 $SHA256"; echo "  found            $have"
  echo "Every address in this repository is for that exact file."; exit 1
fi
echo "firmware: $fw, SHA-256 ok (D5300 C 1.03)"

if [ ! -f "$KEYS" ]; then
  cat <<EOF

Decoding needs the cipher tables of the project Nikon-Expeed-4-and-5-firmware-tool (see THIRD_PARTY.md). Fetch them with
  git submodule update --init third_party/expeed-firmware-tool
or set NIKON_KEYS to a key_all.json, then run this again.
EOF
  exit 1
fi
export NIKON_KEYS="$KEYS"

mkdir -p work/bin work/D5300
if [ -f work/D5300/block1_b930_103.bin ] && [ -f work/D5300/ramcode.bin ]; then
  echo "decoded blocks already in work/D5300"
else
  python3 tools/nikon_pkg.py info "$fw"
  python3 tools/nikon_pkg.py decode "$fw" work/D5300
  python3 tools/build_ram_image.py
fi
if command -v gcc >/dev/null; then
  [ -x work/bin/nefdec ] || { gcc -O2 -o work/bin/nefdec tools/nefdec.c && echo "built work/bin/nefdec"; }
fi

echo
echo "Optional pieces:"
missing=0
opt() { if command -v "$1" >/dev/null; then echo "  ok       $1"; else echo "  missing  $1: $2"; missing=1; fi; }
opt gcc "builds work/bin/nefdec for nefcheck.py and capcheck.py encode"
opt exiftool "rawcheck.py, capcheck.py encode"
opt dcraw "nefstats.py on compressed files"
opt mcopy "shoot.py -o (package mtools); sfdisk and mkfs.fat make the card image"
opt java "Ghidra 12.2 needs JDK 25"
if [ -x "$VENV" ]; then
  for m in numpy rawpy unicorn capstone usb; do
    if "$VENV" -c "import $m" 2>/dev/null; then echo "  ok       $m in work/venv"; else echo "  missing  $m in work/venv"; missing=1; fi
  done
else
  echo "  missing  work/venv: the Python packages for the NEF checks and the emulators. Make it with"
  echo "             python3 -m venv work/venv && work/venv/bin/pip install -r requirements.txt"
  missing=1
fi
if [ -n "${GHIDRA_HOME:-}" ] && [ -x "$GHIDRA_HOME/support/analyzeHeadless" ]; then echo "  ok       Ghidra at $GHIDRA_HOME"
else echo "  missing  Ghidra 12.2: set GHIDRA_HOME to its folder (https://github.com/NationalSecurityAgency/ghidra/releases)"; missing=1; fi
if [ -n "${QEMU_DIR:-}" ] && [ -x "$QEMU_DIR/build/qemu-system-arm" ]; then echo "  ok       QEMU with the D5300 machine at $QEMU_DIR"
else echo "  missing  QEMU with the D5300 machine: see docs/emulation.md, then set QEMU_DIR to the folder given to qemu/build.sh"; missing=1; fi
echo "  not here camera dumps (RAM, settings flash) of your own camera: read them with tools/ptpread.py, see docs/emulation.md"
[ $missing = 0 ] || echo "(nothing above is needed to decode or patch the firmware)"

if [ $ghidra = 1 ]; then
  for p in D5300 RAMCODE; do
    if [ -e "${GHIDRA_PROJECTS:-work/ghidra}/$p.gpr" ]; then echo "Ghidra project $p already there"; else ghidra/import.sh "$p"; fi
  done
fi

cat <<EOF

Ready. Decoded blocks are in work/D5300. Next:
  build the patched file:  python3 patcher/patch.py $fw work/out/D5300_0103.bin
     or, from the recipe:  python3 tools/nikon_pkg.py apply patch/d5300-patch.json $fw work/out/D5300_0103.bin
  read docs/patch.md and docs/risk.md before flashing anything.
EOF
