#!/bin/bash
# Import decoded firmware into a headless Ghidra project.
#
#   ghidra/import.sh D5300      main block at 0x90020000, ARMv7, full analysis (about 10 minutes, about 8 GB), names applied
#   ghidra/import.sh RAMCODE    start-of-RAM code at 0x10000000 (tools/build_ram_image.py), no auto-analysis
#   ghidra/import.sh A930       block 0, the second processor: big-endian MIPS with MIPS16e at 0xBFC00000, reset code at 0xBFC00500
#   ghidra/import.sh DSP0       the DSP program in block 1 (0x9127C200, 0xDD38 bytes): Xtensa, little-endian, at 0xC0FFF400
#   ghidra/import.sh NAME FILE BASE [analyze]     anything else (ARMv7 little-endian)
#
# Projects go to work/ghidra (or $GHIDRA_PROJECTS). An existing project is never overwritten.
set -euo pipefail
. "$(dirname "$0")/env.sh"
name="${1:-}"
processor=ARM:LE:32:v7
extra=()
case "$name" in
  D5300)   file="$REPO/work/D5300/block1_b930_103.bin"; base=0x90020000
           extra=(-scriptPath "$REPO/ghidra/scripts" -postScript ApplySymbols.java "$REPO/ghidra/symbols/d5300_103.csv") ;;
  RAMCODE) file="$REPO/work/D5300/ramcode.bin"; base=0x10000000; extra=(-noanalysis) ;;
  A930)    file="$REPO/work/D5300/block0_a930_010103.bin"; base=0xbfc00000; processor=MIPS:BE:32:default
           extra=(-scriptPath "$REPO/ghidra/scripts" -preScript Block0Entry.java) ;;
  DSP0)    block="$REPO/work/D5300/block1_b930_103.bin"; file="$REPO/work/D5300/dsp0.bin"; base=0xc0fff400; processor=Xtensa:LE:32:default
           extra=(-scriptPath "$REPO/ghidra/scripts" -preScript DspEntry.java)
           if [ -f "$block" ] && [ ! -f "$file" ]; then tail -c +$((0x125C200 + 1)) "$block" | head -c $((0xDD38)) > "$file"; fi ;;
  ""|-h|--help) sed -n '2,10s/^# \{0,1\}//p' "$0"; exit 1 ;;
  *)       file="${2:?file}"; base="${3:?base address}"; [ "${4:-}" = analyze ] || extra=(-noanalysis) ;;
esac
[ -f "$file" ] || { echo "$file not found. It is decoded from your own copy of D5300_0103.bin: run ./setup.sh first." >&2; exit 1; }
[ -e "$PROJECTS/$name.gpr" ] && { echo "$PROJECTS/$name.gpr already exists; delete it and $name.rep to import again." >&2; exit 1; }
mkdir -p "$PROJECTS"
log="$PROJECTS/import_$name.log"
links="$(mktemp -d)"
trap 'rm -f "$links"/*; rmdir "$links"' EXIT
projects="$(dotfree "$PROJECTS" "$links" projects)"
args=()
for x in ${extra[@]+"${extra[@]}"}; do
  case "$x" in "$REPO/ghidra/scripts") args+=("$(dotfree "$x" "$links" scripts)") ;; *) args+=("$x") ;; esac
done
echo "Importing $name (log: $log) ..."
"$HEADLESS" "$projects" "$name" -import "$file" -processor "$processor" -loader BinaryLoader -loader-baseAddr "$base" \
  -analysisTimeoutPerFile 10800 ${args[@]+"${args[@]}"} > "$log" 2>&1 || { tail -5 "$log" >&2; exit 1; }
grep -E "SYMBOL|BLOCK0|Import succeeded" "$log" | sed -E 's/ +\((GhidraScript|HeadlessAnalyzer)\).*//' || { tail -5 "$log" >&2; exit 1; }
