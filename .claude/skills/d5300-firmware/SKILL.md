---
name: d5300-firmware
description: How to work in the d5300-firmware-patch repository - reverse engineering, querying, emulating, patching and verifying Nikon D5300 firmware C 1.03 and its NEF (RAW) files. Use this for any question or task about this firmware or repository, including d5300-patch (the compression menu and the c1 switch that bypasses the RAW corrections), decompiling an address, finding callers or a setting ID, RTTI class names, menu pages or GUI text, NEF compression and Huffman tables, the star eater, floor, gains and colour-shading rings, reading camera RAM over USB (PTP), designing or building a patch, checking a NEF, the Unicorn and QEMU emulators, importing block 0 or the DSP program, or adding findings to the docs. Use it even when the request only mentions an address such as 0x902a287a, a setting such as 0x4B9 or 0x2A2, "the patch", or "the firmware", and prefer it over generic Ghidra or reverse-engineering skills here.
---

# D5300 firmware work

The target is one exact file: D5300 firmware C 1.03, `D5300_0103.bin`, SHA-256
`59c893dfb15e79a8fd10507ac2aa84ffde6c6f0fea51d6a12d12e588c3d7ecff`. Every address in this repository is for that file. Mistakes can
permanently disable a real camera, and the project's value is its evidence, so most of this skill is about not fooling yourself.

## State
- **d5300-patch** (`patch/d5300-patch.json`, result SHA-256 `9c6840230bba97f44607d11ae2cc324d65778ba08084652d60c3724787e9233a`) is
  flashed and tested on one camera, and it works. It adds the NEF compression choice (setting 0xBE, NEF (RAW) recording > RIGHT) and the
  switch c1 "Bypass RAW corrections" (setting 0x2A2; On means exactly 1). Camera results are in `docs/patch.md` section 7.
- A faulty earlier build corrupted one green site with its switch On, because it left the sign bit of a colour-shading curve's constant set.
  Emulation had passed it. See `docs/pipeline.md`, "A lesson: the sign bit".
- `patch/d5300_103_lossless.json` and `patch/d5300_103_uncompressed.json` are the earlier single-purpose recipes.

## Before anything else
Read what the task touches. The docs hold hard-won detail and list what already failed.

| Task | Read |
|---|---|
| Any address, setting, table, class, menu page or USB operation | `docs/firmware.md` |
| The patch: its edits, groups, build, rules, camera tests, limits | `docs/patch.md` |
| What happens to a RAW frame between sensor and file; rings, star eater, floor, gains | `docs/pipeline.md` |
| Could a change stop the camera from starting; the loader; recovery | `docs/risk.md` |
| How the work was approached, mistakes, dead ends, open questions | `docs/method.md` |
| Unicorn, the GUI emulator, the QEMU machine, reading a camera | `docs/emulation.md` |

Check the setup once per task; `setup.sh` is safe to repeat, installs nothing and prints what is missing:

```bash
./setup.sh /path/to/D5300_0103.bin
```

It needs the submodule `third_party/expeed-firmware-tool` (or `NIKON_KEYS`) to decode. `GHIDRA_HOME` must point at Ghidra 12.2 (JDK 25).
The Python packages go in `work/venv` (`python3 -m venv work/venv && work/venv/bin/pip install -r requirements.txt`). Ask the user
before installing anything or creating the venv.

## Find things
Run any tool with `-h` for help.

| Question | Command |
|---|---|
| What does this function do? | `ghidra/gq d:902a287a` |
| Who references this address? | `ghidra/gq r:90289bbe`, then `tools/callers.py 0x90289bbe` |
| Code Ghidra did not analyse | `ghidra/gq t:902aea4a` (Thumb) or `a:` (ARM) |
| Which functions use these constants? | `GSCRIPT=Imm.java ghidra/gq 0x818 0x3dc` |
| Where is a setting ID passed to a call? | `GSCRIPT=IdCall.java ghidra/gq 0x4b9` |
| Listing with bytes | `GSCRIPT=Asm.java ghidra/gq 0x902a2900 0x902a2960` |
| GUI runtime (`0x1008xxxx`-`0x100Dxxxx`) | `PROG=RAMCODE ghidra/gq t:10084610` |
| Byte pattern, structure field | `tools/findpat.py HEX`, `tools/fieldscan.py 0x818` |
| C++ class | `tools/rtti.py --list StillRAW`, then `tools/rtti.py 17CCIPPProcStillRAW` |
| Screen text, menu page | `tools/strbank.py 1 --grep 12-bit`, `tools/guilists.py page 900` |

Projects come from `ghidra/import.sh D5300` (also `RAMCODE`, `A930` for block 0, `DSP0` for the Xtensa DSP program).

Traps that have cost time here:
- **"No references" in Ghidra is not proof.** Its analysis misses Thumb code reached only through tables. Cross-check with `callers.py`
  and `findpat.py`.
- **A search for store instructions misses `memcpy`.** The compression mode is written with one, so such searches missed its source for a long time.
- **Check the class name before patching.** `FUN_9031afe2` looked right and belongs to Retouch, not capture.
- RTTI names include their length: `17CCIPPProcStillRAW` works, `CCIPPProcStillRAW` does not.
- `findpat.py` takes bytes in file order. `movw r0,#0x8799` is `48f29970`.
- Thumb addresses are odd in vtables and pointers, and even in `gq`.
- An edit in data that start-up copies to RAM must be made in a RAM dump's copy too (`build_ram_image.py` lists the copies).

Useful names belong in `ghidra/symbols/d5300_103.csv`, which is applied at import.

## Run code on the PC
Running code is stronger evidence than reading decompiler output. `tools/emu.py` runs one function in Unicorn:

```bash
work/venv/bin/python tools/emu.py 0x90220aaf 2 --trace
```

An odd address means Thumb. That example must return `0x8799` for arguments 1 and 2 and 1 for 0. Use it as a self-test. `--file` runs a
patched block, `--mem` and `--reg` set inputs, `--show` prints memory. Peripherals, the RTOS and live RAM do not exist there, so a stop on
an unmapped address usually means missing state, not a broken function.

For code that needs live state, `tools/emu_checks.py` and `tools/ic_checks.py` load RAM dumps of the user's camera and replace locks
and notifications; copy their approach, and prefer running the real function over a stand-in. `tools/guiemu.py` draws menus from a
dump and presses buttons through the real application; `--edits` tries a recipe in emulated memory only. The QEMU machine (`qemu/`,
`tools/qemugui.py`, `tools/shoot.py`) starts the whole firmware and takes photos without any camera data. See `docs/emulation.md`.

**Emulation cannot show what the hardware does with a value.** The image front end in QEMU is a model written from the project's
own reading of the registers; it showed what the firmware writes and could not catch the sign-bit fault. Say so whenever an emulated
result is used to argue that a picture will be right.

## Block 0 and the DSP
Block 0 (`block0_a930_010103.bin`) is not ARM. It is big-endian MIPS with MIPS16e at `0xBFC00000`, reset code at `0xBFC00500`; the TX19A
family is inferred from its first bytes, which equal the D5100's. `ghidra/import.sh A930` imports it (about 536 functions is normal).
Ghidra's MIPS32 lacks some TX19A instructions, so "Pcode error" lines and "Bad instruction" in decompiled output are expected there;
NikonHacker's TX disassembler (linked in `THIRD_PARTY.md`) knows the processor. The DSP program (Xtensa) imports with
`ghidra/import.sh DSP0`. No patch so far touches block 0.

## Patches
The user decides whether a firmware image gets built. Before building one, show the design, the exact bytes (address, block offset,
stock, new), why each is safe and what could go wrong, and wait for a yes. Approval for one build does not cover the next.

1. Prefer selecting code Nikon left in over writing new code. Change as few bytes as possible.
2. One change per test. A build that changed several tables at once froze the camera and still has no proven cause.
3. Confirm the function is reached in the situation you care about: class name, callers, and a live observation if possible.
4. Put stubs only in space shown to be unused: `0x90329578`-`0x9032BFFF`, minus `0x9032A000`-`0x9032A193`, which d5300-patch uses.
   `0x915CF3D8` looks free and is not.
5. Check the hook: which registers and flags the stub changes, whether `lr` is live, and whether later code rereads the value. Run
   the stub in `tools/emu.py`.
6. Know every bit of a register you write. A bit you do not understand may be a sign, an enable or a mode.
7. Write a recipe in `patch/` with the stock bytes and both SHA-256 hashes. Then build into `work/`, and diff against stock:

```bash
mkdir -p work/out && python3 tools/nikon_pkg.py apply patch/d5300-patch.json /path/to/D5300_0103.bin work/out/D5300_0103.bin
```
```bash
python3 tools/nikon_pkg.py diff /path/to/D5300_0103.bin work/out/D5300_0103.bin
```

The diff must contain only the intended bytes and the block CRC. `patcher/` applies d5300-patch without the key tables; do not edit
its delta by hand. **Flashing is always done by the user**, with the stock file at hand. No recovery method is known for a camera that
does not start (`docs/risk.md`), so say so when it matters. Prefer edits that are not read at start-up, save no setting, and replace a
valid value with another of the same kind.

## Camera over USB
`tools/ptpread.py` and `tools/ramsession.py` only read memory: GetDeviceInfo, OpenSession, `0xFC01`/`0xFC02` (enter and leave
service mode), `0xFE34` (read). Use `ramsession.py` for several reads, because it always leaves service mode. **Never send any other service
operation**, and ask before sending anything not listed here. `0xFC46` in particular was found in code only and has never been sent.
Do not read the register ranges `0xA0000000`-`0xB0000000`. The user connects the camera; do not assume it is there.

## Check a NEF
Tags only say what the firmware meant to write; check the data itself:

| Check | Command |
|---|---|
| Which in-camera steps it went through, against stock or the patch | `work/venv/bin/python tools/rawcheck.py --expect stock` or `--expect patch FILE.NEF` (`--flash` with the user's flash read) |
| Which Huffman table really decodes it | `tools/nefcheck.py FILE.NEF` |
| Missing brightness levels | `tools/nefstats.py FILE.NEF`, or `--unpack` if uncompressed |
| Declared layout | `tools/nefinfo.py FILE.NEF` |
| Star eater, gains, floor, rings in detail | `tools/nefcorr.py`, `tools/nefrings.py` |

`rawcheck.py` says NOT TESTABLE when a photo cannot answer a test; that is not a pass. A converter opening a file without an error does
not mean it decoded it correctly: LibRaw opens 12-bit uncompressed files from this camera and returns wrong pixels. dcraw, LibRaw and
`nefdec` share ancestry; their agreement is weaker evidence than it looks.

## Report and record
Say how each statement is known: read from code (default), **(cam)** camera memory, **(photo)**, **(emulated)**, or **(inferred)**.
Record failures and dead ends too, since they save the most time. When a finding contradicts the docs, correct the docs rather than
adding a second version.

Never commit firmware, decoded or decompiled code, memory dumps or photos, because they hold Nikon's copyrighted material or the camera's
serial number. Generated files go in `work/`, which git ignores. Keep them out of issues, pastes and anything published.

## Other tools, if installed
- **pyghidra-mcp** keeps a project open between queries. It can rename and delete, so point it at a copy of `work/ghidra/D5300.gpr`,
  never the original; copy useful names to `ghidra/symbols/d5300_103.csv`. Only one process can hold a project. It misses the same code that
  Ghidra misses.
- **REA** cannot open a saved Ghidra project of a raw image; open the decoded block as `raw-binary`, `arm`, entry `0x90020000`.
- Generic Ghidra skills often assume 64-bit pointers and AArch64; use `tools/rtti.py` for this 32-bit image.
