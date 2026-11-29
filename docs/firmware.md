# D5300 firmware C 1.03: what was decoded

Everything here is for one exact file, Nikon's `D5300_0103.bin` with SHA-256 `59c893dfb15e79a8fd10507ac2aa84ffde6c6f0fea51d6a12d12e588c3d7ecff`. Addresses are not valid for any other version. Names such as `FUN_902a287a` are Ghidra's default names; class names come from the firmware's own C++ type information (RTTI).

How each fact is known: **(photo)** measured in NEFs, **(cam)** read from the memory of the test camera over USB, **(emulated)** Nikon's code run in Unicorn or QEMU, **(table)** read from the default calibration table in the firmware file, **(inferred)** an interpretation; no tag means read from the disassembled or decompiled code. Emulation shows what the firmware does; it does not show what the image hardware does with the values.

The patch built on these findings is in [patch.md](patch.md), and what the corrections do to a picture, with figures, is in [pipeline.md](pipeline.md).

Contents: [package](#1-package-file) · [blocks](#2-blocks-and-processors) · [memory](#3-memory-map) · [code](#4-the-code-base) · [settings](#5-settings) · [menus](#6-menus) · [still capture](#7-the-still-capture-path) · [record](#8-the-per-photo-record) · [compression](#9-nef-compression) · [front end](#10-the-front-end) · [calibration](#11-the-calibration-table) · [DSP and back end](#12-the-dsp-program-and-the-back-end) · [USB](#13-usb-ptp) · [packets](#14-packets-between-the-processors) · [sensor](#15-the-sensor) · [other cameras](#16-other-cameras) · [not known](#17-not-known)

## 1. Package file

The file uses Nikon's "package A" format, shared with the D5100, D7000, D7200 and others. `tools/nikon_pkg.py` reads, decodes, compares and patches it.

| Part | Format |
|---|---|
| Cipher | the whole file is XORed with a key stream: the byte at file position p is XORed with `T1[p & 0xFF] ^ T2[(p >> 8) & 0xFF] ^ T3[(p >> 16) & 0xFF]`. Encryption and decryption are the same operation |
| Header (after decryption) | big-endian u32 block count at 0x20, u32 header length at 0x24; from 0x30, one 32-byte record per block: 16-byte name, big-endian start, big-endian length, 8 unused bytes |
| Checksum | the last two bytes of each block are CRC-16/CCITT (polynomial 0x1021, initial value 0, stored big-endian) over the rest of the block |
| Trailer | 16 bytes after the last block, unchanged by all patches |

The three 256-byte tables T1, T2, T3 are not in this repository. They come from the third-party [Nikon Expeed 4 and 5 firmware tool](https://github.com/LuoStickmin/Nikon-Expeed-4-and-5-firmware-tool). `nikon_pkg.py` reads its `key_all.json` from the submodule `third_party/expeed-firmware-tool`, or from the path in `NIKON_KEYS`. The same project decrypts the different "wrapper B" container of the D5600 and D7500, which `nikon_pkg.py` does not handle. No signature check was found in the code that was read; how the updater checks a file before writing it was not traced.

| Block | Name | File start | Length | Content |
|---|---|---|---|---|
| 0 | `a930_010103.bin` | 0x70 | 0x100002 | firmware of the second processor |
| 1 | `b930_103.bin` | 0x100072 | 0x15BF4A2 | main firmware, loaded at `0x90020000` |

The file is 23,852,324 bytes long. For block 1: **address = block offset + 0x90020000; file offset = block offset + 0x100072.** Its checksum is at block offset `0x15BF4A0`, file offset `0x16BF512` (stock `af3b`).

```bash
python3 tools/nikon_pkg.py info firmware/D5300_0103.bin
python3 tools/nikon_pkg.py decode firmware/D5300_0103.bin work/D5300
```

## 2. Blocks and processors

| Block | Processor | Load address | Notes |
|---|---|---|---|
| 0 | big-endian **MIPS with MIPS16e** | `0xBFC00000`, reset code at `0xBFC00500` | its first bytes equal the D5100's block 0; a Toshiba TX19A-family processor is inferred from that. Ghidra's MIPS32 lacks some TX19A instructions; NikonHacker's TX disassembler knows them. About 536 functions. Not otherwise studied; no patch changes it |
| 1 | ARMv7, little-endian, mostly **Thumb-2** with some ARM | `0x90020000` | C++ with RTTI. The main processor: menus, settings, capture, file writing, USB |
| (in block 1) | **Xtensa**, little-endian | see [section 12](#12-the-dsp-program-and-the-back-end) | the DSP program for the pixel-defect jobs |

Block 0 runs the exposure and reads the camera's switches; block 1 receives its decisions in packets ([section 14](#14-packets-between-the-processors)). An update replaces both blocks; the second processor fetches its own firmware from block 1 in 128-byte pieces (`CKRRCMainFirmDataReq`).

## 3. Memory map

**Regions copied to RAM at start-up** (a plain block copy):

| Flash | RAM | Length | Content |
|---|---|---|---|
| `0x91498E24` | `0x10000000` | 0x3B5B4 | code |
| `0x914D43D8` | `0x1003B5B4` | 0x1834 | |
| `0x914D5C20` | `0x1003CE00` | 0xDCA40 | code, including the GUI runtime (`0x1008xxxx`–`0x100Dxxxx`), and tables such as the second and third availability tables |
| `0x915B2688` | `0x10119868` | 4 | |
| `0x915B26A0` | `0x10119C60` | 0x1CD4C | initialised data, including the menu condition table |

The three code ranges match a dump of the running camera except one byte **(cam)**. The firmware reads tables in these ranges from RAM, so an edit there must also be made in the RAM copy of any dump used for emulation.

| Item | Address | Notes |
|---|---|---|
| Loader | flash `0x90000000`–`0x9001FFFF` | "DSC BootROM Ver 0.05" **(cam)**; not in the update file; see [risk.md](risk.md#the-loader) |
| Loader version | `0x90000020` | copied to setting 0x3A4 at start (`FUN_900dfaa6`); main version is setting 0x3A0 |
| Main firmware reset vectors | `0x90020000` | |
| Reset code | `0x90327C04` | |
| Page tables | `0x9032C000` | map `0x90000000`–`0x91FFFFFF` (32 MB) read-only |
| **Free space** | `0x90329578`–`0x9032BFFF` (10,888 bytes) | zero, not referenced (two words elsewhere, `0x90329907` and `0x9032B068`, fall in the range and are coincidences), not copied to RAM, executable. All patches here put their code at `0x9032A000` |
| Not free | `0x915CF3D8` | looks empty but is inside the RAM data copy |
| Other zero runs | `0x9139DF62` (60 KB), `0x911FA4B0` (15 KB) | not checked |
| Settings flash | `0x91CA0000`, `0x91CC0000` | two copies of the saved settings record (0x2580 bytes); calibration and pixel lists nearby. `0x91CA0000`, 0x360000 bytes, holds the camera's own settings, calibration and bad-pixel lists **(cam)** |
| RAM readable over USB | `0x10000000`–`0x13D80000` | **(cam)** |

## 4. The code base

- Class prefixes: `CCIPPProc…` capture processing, `CPEIPProc…` playback and edit processing, `CSIFO…` file writing, `CSITIIFD…` TIFF tags, `CPTPC…` USB commands, `CMENU…`/`CGUI…` user interface, `CSTGC…` still sequencing, `CINFO…` settings, `CKRRC…`/`CKRTC…` packets received from and sent to block 0. Classes whose method returns `0xDCxx` are MTP object properties, not settings.
- **Ghidra's automatic analysis misses Thumb code reached only through tables** (for example `0x902AEA4A`, `0x902AA714`, `0x9012D508`). "No references" in Ghidra is not proof; search the raw bytes as well.
- Values are often written by block copies, not by store instructions. A search for stores missed the source of the compression mode for a long time.
- The front-end driver names its source file in its error messages (`PreProcessDriver.cpp`); the RAW encoder names `RawDriver.cpp`.

## 5. Settings

`CINFOManager` (vtable `0x9142DA74`, object `0x103A601C` **(cam)**): get = slot 0 `FUN_90144a78(mgr, id, size, &out)`, set = slot 1 `FUN_90144ab6`; obtained with `FUN_901448e0`. `FUN_90237806(mgr, id, &value, notify)` sets and notifies; `FUN_9010eefc` is the notification queue, not a save. Every read of a setting passes `0x90147E6A`; a group is read with slot 4, `FUN_90144b86` **(emulated)**. In a photo 492 of the 1,312 settings are read **(emulated)**.

**Descriptors**: table `0x912B7EF8`, 0x14 bytes per ID: live pointer, area, type, count, minimum, maximum, pointer to the default.

| Area | Live range | Contents | Saved? |
|---|---|---|---|
| 0 | `0x103BA7B0`, 0x2580 bytes | 674 IDs, including 0xBD, 0xBE, 0x87–0x89, 0x2A2 | yes, at shutdown, to the two copies at `0x91CA0000` and `0x91CC0000` (write `FUN_90104fb4`, read `FUN_90105048`) **(emulated)**; values are not range-checked when loaded **(emulated)** |
| 0xFF | `0x103BCD30`, 0xCF8 bytes | 638 IDs, including the maker options 0x4B6–0x4E0 | probably not **(inferred)** |

| ID | Meaning | Notes |
|---|---|---|
| 0x4B9 | compression that capture uses: 0 uncompressed, 1 lossless, 2 lossy | live `0x103BD8BC`, working copy `0x103C25FC`. Default in flash 0, yet 2 after power-on: block 0's packet 04 sets it ([section 14](#14-packets-between-the-processors)). Not covered by the settings reset `FUN_900dfcde` |
| 0xBE | compression for Retouch and the burst and remaining-shots estimates; same values | live `0x103BA954`, working copy `0x103C22A8`; range 0–2, other values refused **(emulated)**; default 2; saved (offset 0x1A4 of the record) **(emulated)**. Stock capture does not read it. "Reset shooting menu" does not restore it; `FUN_900dfcde` does **(emulated)** |
| 0xBD | NEF bit depth: 0 = 12, 1 = 14 | live `0x103BA950`, working copy `0x103C22A4`; USB property 0xD149 |
| 0x87, 0x88, 0x89 | image quality, image size, white balance | |
| 0x4B7 | `RawOb`: RAW with the masked border | record `+0x82C` |
| 0x4BF | `FilterNr`: star eater 0 automatic, 1 always, 2 only with long-exposure NR **(emulated)** | record `+0x81C` |
| 0x4BD | mapped-pixel correction on | record `+0x824` |
| 0x2A2 | Print date > Date counter > Display options (number format, 0–2) | live `0x103BC400`; descriptor `0x912BB3A0`: minimum 0, maximum 2, default 0, saved (offset 0x1C50), in no group that block 0 sends; copied to record `+0x4FC`. Also read by Print date code (`0x90044158`, `0x901DA676`). Cleared by "Reset custom settings", not by "Reset shooting menu" **(emulated)**. It has no observers. The switch of [patch.md](patch.md) |
| 0x28C | Custom Setting c1, Shutter-release button AE-L: 1 On, 0 Off | |
| 0x4B4 | frames left | held 5 right after power-on, before any photo **(cam)**: the burst estimate runs at start |

**Remaining-shots estimate**: `CSTMARecordCostInfo::FUN_901519e2` (object `0x104C98D0`, bytes per RAW at `+0x60`) maps 0xBE 0 to 2, 1 to 1 and anything else to 0 (`0x901519C4`) **(emulated)**. RAW sizes it uses (bytes):

| | Lossy | Lossless | Uncompressed |
|---|---|---|---|
| 12-bit | 30,348,426 | 41,225,956 | 41,244,004 |
| 14-bit | 36,391,498 | 53,312,100 | 53,288,036 |

**Burst estimate**: `FUN_900df516` (`CICBMBufferCounter`, called from `0x900DF878`, `0x900DF8B2`, `0x900DF8E0`) reads 0x4B9 (0 selects the uncompressed row), otherwise 0xBE. It runs outside shooting too.

## 6. Menus

**Text.** `CGUICText` (object `0x10347BBC`, vtable `0x9145DE50`): `FUN_90144374(ctx, id, language …)`, decoder `FUN_90144190`. A string is a list of indexes into a UTF-16 character map; English is language 1 (1,495 strings). There is no bounds check and other per-ID tables (`0x9014447C`–`0x90144488`) have the same size, so **new string IDs are unsafe**; existing strings can be overwritten in place at the same length. Useful IDs: 0x149 "NEF (RAW) recording", 0x2C7 "12-bit", 0x2C8 "14-bit", 0x1E3 "Shutter-release button AE-L" (English at `0x9061A4A1`, 27 bytes), 0x295–0x297 the Display options rows (`0x9061AD49`, `0x9061AD57`, `0x9061AD66`). No compression labels exist in stock.

**GUI directory** (RAM `0x103664B0`; the flash copy at `0x9002160C` is shifted by one slot):

| Slot | Address | Content |
|---|---|---|
| 0 | `0x908AB79C` | choice lists, 20 bytes each: `{0x10000, bound setting, -1, parent*, object*}`; object = `{items*, 0, values*, count}`. A list whose second u16 has bit 0 set is bound to the setting at +4 (`0x10099034`); its values are at object +8 (`0x10099060`) |
| 2 | `0x9119E590` | per page: pointer to 12-byte text records `{u16 string, u16 string2, u32 type, u32 ptr}`, one per child in order |
| 5 | `0x90894390` | 2,892 action lists of (op, argument), ending at op 1 |
| 6, 7 | `0x90899DF0`, `0x908970C0` | element to record index; records |
| 15 | `0x91156EDC` | per page: `{ptr, count}` of 8-byte child records `{child ID, 0xFFFFFFFF}` |
| 16 | `0x9119F574` | dynamic-content callbacks `{0, id, ARM code, 0}` |

Labels belong to a page and position, not to an element.

**Keys.** Action table `0x9120A5C0`: 0x563 rows (one per element) of 56 words, one per key class: **column 0 is RIGHT**, 1 LEFT, 2 and 3 up and down, **9 OK**. Rows are indexed by the low 27 bits of an element ID, so `0x0800014F` and `0x8000014F` share a row. `FUN_900e516a(view, key)` dispatches: −1 nothing, 0–10 generic actions (2 opens the forward screen), anything else is an event passed to the view's vtable `+0xF8`; for `CMENUSharedView` (vtable `0x9143243C`) that is `FUN_901dc2fc(view, event)`. Element indexes from 0x563 are rejected and the table cannot grow in place.

**Screens and availability** (read in place from flash unless noted):

| Table | Content |
|---|---|
| `0x91298EA4` | per element, 0x18 bytes: back type and target, **forward type and screen** (+8, +0xC), two more words. Type 0xFF = none |
| `0x91298BEE` | per screen, u16: window. Screen 0x4A (NEF (RAW) recording) → window 846; 0xBF → 89 |
| `0x911D60A9` | per element, 0x77 bytes: 1 = this condition disables it (`FUN_90236dcc`; conditions run by `FUN_9022e8c2`) |
| `0x91590578`, `0x91597758` | the same test for two other models, 244 rows of 0x77 bytes from 0x20000000, read from RAM copies `0x100F7758` and `0x100FE938`: `CSTBLModelFacade` (`FUN_90233d20`, possibly live view **(inferred)**) and `CINFSModelFacade` (`FUN_900d2050`, the information display's choosers). Row 14 is the RAW+FINE row (element 0x145) |
| `0x915BA018` | 0x77 conditions `{function, flags}`, read from RAM `0x101215D8`; `FUN_90236e14` (`CMENUModelFacade` slot `+0x2C`) asks for one by number. Condition 0x61 (`0x902314F2`, true while setting 0x464 is 0) is used by no row in stock |

Window numbers equal page numbers for the older pages; window 846 shows page 900. The view class is chosen from the screen number alone (`CMENUViewCreator`, `FUN_90033212`). Posting (type 3, screen) to the menu controller opens a screen; (0, n) goes back n levels.

| Events | Effect |
|---|---|
| 0x112 | setting 0x2A2 = 0, 1 or 2 from the highlighted row (page 89, elements 0x3A6–0x3A8); operand at `0x901DDFCE` |
| 0xDA, 0xDB | setting 0x28C = 1, 0 (c1 rows On, Off); operand at `0x901DD7BE` |
| 0x31–0x37 | setting 0x87, image quality |
| 0x38–0x3A | setting 0x88, image size |
| 0x3B, 0x3C | setting 0xBD = 0, 1 |
| 0x3D–0x44 | setting 0x89, white balance |

| Page | Content |
|---|---|
| 900, NEF (RAW) recording | children `0x80000106` (title), `0x0800014F` (12-bit), `0x08000150` (14-bit); text records at `0x9119A54C`; list 0x3E7 bound to 0xBD with values {0, 1} (entry `0x908B05A8`, object `0x908AA3EC`); parent: Shooting menu list 0x70, item `0x8000063`; row titles from `FUN_903ce994` (ARM). **There is no hidden compression menu**, unlike on the D5100 |
| 89, Print date > Date counter > Display options | three rows, all event 0x112; list 0x60 bound to 0x2A2 (binding at `0x908ABF20`); title string at `0x91174230` |
| 81, Custom Setting c1 | screen 0xAB, element `0x800000B7`; list 0x59 bound to 0x28C (binding at `0x908ABE94`) |

Elements referenced nowhere: 0x4B3, 0x552, 0x557, 0x559 (OK = generic action 1), 0x54B, 0x54E (OK = events 0x208, 0x209). GUI code reads values through GUI variables (`0x10084610(ctx, 0x7800xxxx, &out)`), not setting IDs.

## 7. The still-capture path

1. `CSTGCStillImageSequencer::FUN_9018aa6c` allocates the per-photo record (0x5E40 bytes; allocator `FUN_9018a9c4`). It lives at RAM `0x11FE7988` (pool 0x3D, 0x8000 bytes) and is rebuilt for every photo **(cam)**.
2. It calls `CSTGCInformationManagerImpl` (vtable `0x91456D74`) slot 9, `FUN_90208a50`, with a list of groups. Group 0 copies 0x28 bytes from the manager's `+0x6C` (block 0's message 1A) to the start of the record.
3. Group 7, `FUN_902084dc`, builds a group object (`FUN_900e4e90` clears the working copy), has the settings manager fill it (slot 4) from **157 records `{setting ID, size, RAM address}` at `0x91297D9C`**, then copies 0x38 bytes from `0x103C25FC` to `+0x818` and 0x230 bytes from `0x103C2274` to `+0x3A8`. **The record at `0x91298438` makes 0x4B9 the source of `+0x818` (emulated).** Its last call, at `0x902087E4`, goes to an empty routine (`0x900E4EA6`, `bx lr`). `FUN_902084dc` has two callers, the still sequence and `FUN_9020b3e8` (one group, code 7); neither had run in a dump of the idle camera **(cam)**.
4. The image stages run in an order fixed by a table of static objects at flash `0x912B4234`–`0x912B4620` **(emulated)**: `stage = {flag, object}`, `group = {task priority, 0, count, stages}`, `flow = {number, count, groups}`. Normal still flow 0 (`0x912B446C`):

| # | Group | Changes the frame? |
|---|---|---|
| 1 | `StillPre` (`CCIPPProcStillPre`, `FUN_90268642`): hands the frame buffer to the front end (`FUN_901f29ce`), starts four statistics units, waits for the shutter, records black for the NEF, reads the optical-black sums, sets item `+0xD5` (long-exposure NR) and `+0xD6` (star eater). `FUN_90267aae` passes exposure, ISO, aperture, exit pupil, temperature and the service flags to the front end | no |
| 2 | face detection, `PixelDefects` (`CCIPPProcStillPixelDefects`, `FUN_90266b4c`) | yes, DSP jobs |
| 3 | `ImageActiveDLighting`, `ImageSelectColor`, `AwbCalc`, `ImageCalc`, the `Sflt` sub-flow (on a reduced copy, for the JPEG), `StageRepeat` | no |
| 4 | `FtfoReduction` (`FUN_90166cf4`) | yes: star eater, long-exposure NR |
| 5 | RAW sub-flow 0xB: `StillRAW`, `CheckSubRAW`; then `MIPU` and the JPEG steps | `StillRAW` compresses |

Flow 4 (multiple exposure) and flow 9 (HDR) have `FtfoMultipleExpouse` or `Hdr` instead. Active D-Lighting, white balance, Picture Control, colour space, high-ISO NR, vignette and distortion control change nothing in the RAW path **(emulated, 1,095 photos with one setting changed at a time)**. The RAW path changes with ISO, shutter speed, aperture, the lens's exit pupil, temperature, image quality (whether there is a RAW), bit depth, long-exposure NR, and seven factory options (0x4B7, 0x4B8, 0x4B9, 0x4BD, 0x4BF, 0x4C5, 0x4D3) **(emulated)**.

**The still task** is `FUN_901f1e6a`. For each photo it runs `FUN_901f0ef6` (prepare, which loads the front end once), `FUN_901f1b84`, then `FUN_901f1752`, which runs all loaders again, waits for the shutter and calls `FUN_901f12ea` (readout). For long-exposure NR it repeats the last step with mode byte `0x1011B2B7` = 1 for the dark frame. The sensor task keeps a log, a ring of 4-byte entries at `0x102FED48` (letter, number, milliseconds); the emulated capture gives the same 24 entries in the same order as the camera **(cam, emulated)**.

## 8. The per-photo record

Fields at offsets from the record start (`0x11FE7988` in the test camera).

| Offset | Content | Source |
|---|---|---|
| `+0`, `+1`, `+2`, `+3`, `+5` | message 1A byte 0 bits 7, 6, 5, 4, 0; bit 7 = long-exposure NR; 6 and 4 (dust-off) give no RAW | block 0 |
| `+6`, `+7`, `+8` | ISO (12 a stop), shutter (6 a stop), aperture (6 a stop) | block 0 |
| `+0x16`, `+0x17` | 1: a capture without a frame; no RAW came out | block 0 |
| **`+0x1A`** | **1: a pixel-mapping exposure** (message 1A byte 13 bit 0, parsed in `FUN_90174622`): measures bad pixels and writes new lists to flash from inside `PixelDefects` (`FUN_902670e2` → `FUN_90266f64`), only when `FUN_902670c0` returns 1 (mapped-pixel option on, RawOb off). What makes block 0 set it is not known | block 0 |
| **`+0x24`** | bit depth that the RAW step uses (`0x902A2860`, buffer size): message 1A byte 21 bit 7 | block 0 |
| `+0x3A8` | image size (setting 0x88: 2 L, 1 M, 0 S) | settings |
| `+0x3AC` | image quality (0x87: 3 RAW+FINE, 4 RAW+NORMAL, 5 RAW+BASIC, 6 RAW, 1, 0, 2 JPEG fine, normal, basic); the only field from which job kind and JPEG quality come (`0x902C8292`). Group 7 changes it afterwards for the Fn button's "+NEF" (setting 0x3B6) **(emulated)** | settings |
| `+0x3D8` | bit-depth setting 0xBD | settings |
| `+0x3DC` | setting 0xBE | settings |
| `+0x4FC` | setting 0x2A2 | settings |
| `+0x634` | exit pupil code of the lens (2048 / exit pupil in mm; 0 without a CPU lens) **(cam, photo)** | |
| `+0xBCC`, `+0xBD4` | temperature (tenths of a degree and raw value **(inferred)**) | |
| `+0x818`–`+0x84C` | fourteen options from the 0x4B7–0x4DE range, table below | settings |

| Field | Setting | Value in the test camera **(cam)** | Meaning |
|---|---|---|---|
| `+0x818` | 0x4B9 | 2 | compression |
| `+0x81C` | 0x4BF | 0 | `FilterNr`: star eater 0 automatic, 1 always, 2 only with long-exposure NR |
| `+0x820` | 0x4BE | 1 | no reader found in the capture stages |
| `+0x824` | 0x4BD | 1 | mapped-pixel correction on; 0 = no DSP jobs 0, 1, 4 and no front-end list **(emulated)** |
| `+0x828` | 0x4C8 | 1 | keeps the result of DSP job 2 |
| `+0x82C` | 0x4B7 | 0 | `RawOb`: 6088 × 4082 uncompressed with the masked border, no defect jobs, no list; keeps the star eater, gains, curves and floor **(emulated)** |
| `+0x830`, `+0x834`, `+0x844` | 0x4B8, 0x4C5, 0x4D3 | 0 | flags to the front end: 0x4B8 adds a flush readout, 0x4C5 a line-time list, 0x4D3 reports black 0 |
| `+0x848` | 0x4BB | 0 | `WbGain` (with 0x4BC), JPEG only |

The makernote record is pool 0x3F at `0x11FFE988` (2 × 0x19000); its `+0x13284` holds the makernote 0x93 value **(cam)**.

## 9. NEF compression

| | Uncompressed | Lossless | Lossy |
|---|---|---|---|
| mode (record `+0x818`) | 0 | 1 | 2 |
| item flag `+0xCC` and descriptor kind | 0 | 2 | 1 |
| encoder mode | 0 | 0 | 1 |
| TIFF compression | 1 (14-bit), 34713 (12-bit) | 34713 | 34713 |
| makernote 0x93 | absent (14-bit), 6 (12-bit) | 3 | 4 |
| makernote 0x96 | absent | 46 bytes, `46 30` | 624 bytes, `44 20` |

All rows but the two internal ones are confirmed by files **(photo)**.

1. **`CCIPPProcStillRAW::FUN_902a287a`** (object `0x1046C148`) reads `+0x818` at `0x902A291E` and derives everything from it: `+0xCC`, encoder parameters at item+8 (`params[0]` = lossy, byte 4 = bit depth), the buffer size (`FUN_902a2808`), the 0x96 template (`FUN_9028a43a` lossless, `FUN_9028a430` lossy) and the descriptor's kind byte (`0x902A2D0E`–`0x902A2D22`, `0x902A2D98`). Value 0 branches at `0x902A292C`, as does `+0x82C` = 1. Uncompressed is a DMA copy of the frame, 2 bytes a pixel at 14 bits, 1.5 at 12.
2. **Encoder** (`RawDriver.cpp`): `FUN_9025bc6e` calls `FUN_9025bc3c`, which calls `FUN_90289bbe(params)`. Mode 0 uses the lossless Huffman tables and no curve; mode 1 the lossy tables and a 257-entry curve copied by `FUN_9028a566`. Seven NEFs decoded and compressed again with a model of the encoder equal their files bit for bit **(photo)**.
3. **File writer**: TIFF compression comes from `FUN_90220aae(kind)`; for 12-bit kind 0 the code at `0x902AFFE8`–`0x902AFFFC` changes 1 to 34713. Makernote handlers are a table at `0x915C9708` (`{check, tag, parse, write, prepare}`): `FUN_902acc62` prepares 0x93, `FUN_902accde` 0x96; they are serialised by `FUN_902a8dce` and `FUN_902aa714`. The 0x93 import handler at `0x902AEA4A` also writes `+0x818`. It writes 1 when the tag's value is 3, 2 when it is 4, and 0 otherwise.

| Data | Address |
|---|---|
| Huffman code lengths (u16): 12-bit lossless, 14-bit lossless, 14-bit lossy | `0x911A2460`, `0x911A247E`, `0x911A24BA` (block from `0x911A23E8`); the same in the D7200, D5600, D7500 and D5100 |
| 0x96 templates: lossless 12/14-bit, lossy 12/14-bit | `0x911A1EAC`, `0x911A1EDA`, `0x911A1F08`, `0x911A2178` |
| TIFF 34713 (`movw #0x8799`) | `0x90220ABE`, `0x902AFFF8` |

**Other readers of the mode**: `FUN_90266b4c` (PixelDefects) queues DSP job 4 (Fpc) only when it is 2 and `+0x82C` is not 1 (`0x90266DC6`); `FUN_90220dac` reads it but nothing refers to that function; `0x9012D508` is not a reader (one step of an unrolled copy). `FUN_9031afe2` (`CPEIPProcRecStillImageFromStill`, a new NEF from an existing still) uses 0xBE: 1 means lossless, anything else lossy. `FUN_90321012` (`CPEIPProcEncodeJpegBase`) sets a one-sample RAW descriptor's kind to 2 if 0xBE is 1, else 1. Two more groups mirror 0x4B9 and 0xBE: 21 records from `0x91296E10` (to `0x103C1F28` and `0x103C1F6C`; all zero in four dumps **(cam)**) and `0x104A6CC8`.

**Memory for RAW+JPEG.** The RAW step takes the buffers for both files before it compresses, each with an unlimited wait; the JPEG step polls every 10 ms for the flag that they were taken (`+0xDA`, `0x902C99D2`). They come from one pool of 0x2EA blocks of 0x16200 bytes (67.6 MB; buffer kinds 3, 0xA, 0xD, 0xE, 0x10; allocator `0x900F6C40`). 14-bit RAW+FINE at size L needs 571 blocks lossy, 758 lossless or uncompressed; only those two of 54 combinations are refused **(emulated)**. Stock never meets this because it records only lossy.

## 10. The front end

The image hardware at `0xA0080000` processes the data while they are read from the sensor. The registers that matter are `0xA0081800`–`0xA0081CFF` (132 are written per photo **(emulated)**). **`FUN_901f16aa` programs them for the last time before each still exposure**, then calls `0x90030E9C`, which hands them to the hardware; at readout only timing and DMA registers are written (`0xA0000000`, `0xA0080000`, `0xA0081000`, `0xA0089000`) **(emulated)**. `FUN_901f16aa` has one caller, `FUN_901f1752` (at `0x901F1774`); burst frames and the NR dark frame pass it, live view and movie do not. The factory replay (`FUN_901f0160`) does not pass it. The hand-over `0x90030E9C` takes no argument, does not read the enable word, and its callers ignore its result. `FUN_901f0cdc` runs the same loaders earlier, for live view's start. The driver's parameters are at `0x1011B2A4`; byte 1 (`0x1011B2A5`, written by `FUN_901f267c`) makes several loaders return early.

All values come from the calibration table ([section 11](#11-the-calibration-table)):

| Registers | Table offset | Loader | Changes with |
|---|---|---|---|
| `1800` enable word (ORed with 0x801 when there is a pixel list), `1804`–`180C`, `1884`–`1890`, `1B80`, `1CCC`–`1CD4` | `+0x4540`; `+0x46CC` from ISO 6400 | `FUN_901ef822` | ISO 6400, RawOb, 12-bit |
| `1810`–`1870`, `1898`: black clamp (26 words) | `+0x10AE0`, rows of 0x68; row number at `+0x10980` or `+0x10992` by temperature | `FUN_901ef2dc` | 1/4 s, 1 s; ISO 800–12800; temperature |
| `189C`–`18A8` | `+0x6880` | `FUN_901f0c6a` | 1/4 s, 8 s; ISO 800, 6400, 12800 |
| `1B88`–`1C8C`: six curves | `+0x7E00`, `+0x80D0`, `+0x83A0` | `FUN_901f0a8e` | aperture (wider than f/2, f/2–f/5.6, from f/5.7), exit pupil code (34 and up, 20–33, below 20) |
| shift words `1BB0`, `1BDC`, `1C08`, `1C34`, `1C60`, `1C8C` | `+0x7180` | `FUN_901f09a6` | aperture (11 rows), exit pupil code (6 groups) |
| `1C9C`–`1CA8`: aperture gains R, G, B, G **(inferred order)** | `+0x6000`, 17 rows of 4 | `FUN_901ef67c` | aperture code × 4 (record byte `+8`) |
| `1CAC`–`1CB8`: ISO gains | `+0xE9C0` (to ISO 200), `+0xE9E0` | `FUN_901ef4d4` | ISO below 200, 200, above; from ISO 800 every 1/12 stop |
| `1CBC`: push | `+0x6220` | `FUN_901ef67c` | each stop from ISO 1600 |
| `1CC4`–`1CC8`: floor | `+0x6E80` | `FUN_901ef2dc` | each stop from ISO 6400 |
| `1C90`, `1C94`, `1C98`, `1CC0` | `+0x6248`, `+0xF580`, `+0x6244` | - | nothing |

ISO here is `0x180 + 0x10 × code`, 0x60 a stop, 0x1E0 = ISO 100.

| Item | Format and values |
|---|---|
| **Enable word `1800`** | stills 0x1E8F (bits 0–3, 7, 9–12), live view and movie 0x1E07, in-camera RAW develop 0x1205, the flush before a photo 0x1000. Of the mode records (stride 0x18C from `+0x4540`) 4 hold 0x1E8F, 10 hold 0x1E07, 2 hold 0x1005, 1 holds 0x1205 **(table, cam)**. Bits 3 and 7 are the only ones stills have and live view has not, and they never occur apart: most likely the curves and the `189C` block, but which is which is unknown **(inferred)**. Bits 0 and 11: memory reader and pixel list (every still record already has both). `FUN_90030df4` writes 1 in each photo's preparation; nothing compares the register. The D7200 uses the same three mode values |
| **Curves** | six curves of 11 words at `0x1B88 + 0x2C × k`: nine coefficients of a polynomial in the pixel position, a constant (16384 = 1), and a shift word. **Bit 0 of the shift word is the sign bit (bit 16) of the constant**; the other fields scale the polynomial **(inferred)**. Curves 0, 1, 3, 4 are multipliers (constant 1 + polynomial); curves 2 and 5 are cross terms: G1 += k × (red neighbour − black), G2 += k × (blue to its right − black) **(photo)**. Nikon loads shift words 0x0050, 0x2050, 0x2050, 0x1840, 0x2050, 0x2050 from f/5.7; at f/5.6 and wider curve 5's is `0x2051` (constants −22, −24, −39) and curve 3's `0x1840`, `0x0040` or `0x0C40` **(table)**. Curve 3 is the blue multiplier `1 − r²/A`, rounded by itself before the gains: *A* = 1.907 × 10⁹ at f/2–f/5.6 with exit pupil 20–33, 9.535 × 10⁸ from f/5.7, where the table's coefficient is `0xD000` instead of `0xE800` **(photo, table)** |
| `1B80`, `1B84` | the centre: 0x3404, 0x37EA, that is −3068 and −2070 in 14 bits **(table)** |
| **Gains** | Q12, 0x1000 = 1. The aperture, ISO and camera gains act as one multiplication with one rounding half up about black 600 **(photo)**. The camera's own red and blue factors are `1C94` = 0x1257 and `1C98` = 0x1319 in the test camera's table (default 0x1000) **(cam)**: × 1.14624 and × 1.19360 **(photo)** |
| **Floor `1CC4`** | a small negative number in units of 4: −2 (−8: 600 − 8 = 592; 12-bit 148), −4 from ISO 6400, −7 from 12800, −14 and −28 above **(table)**; the photos show 592, 584, 572, 544 **(photo)**. The table's last entry, −57 (`0x1FC7`, floor 372), is never selected. That the register is the floor is inferred from its values and place |
| `189C`–`18A8` | 0 below 1/4 s, 0x4000 (1.0) from 1/4 s **(table)**; nothing changes at 8 s with the default table. With 0 from 1/4 s, dark current stays in the file **(photo)**: most likely the weight of a dark-level subtraction **(inferred)** |
| Black clamp `1810`–`1870`, `1898` | subtracts a reference from the masked columns and adds a constant: `183C` control word (0x700 in stills), `1854`–`1860` the constant, `1864`–`1870` the factor on the reference **(table; form inferred)**. In the top 400–470 rows black moves by ±1 code in runs of rows **(photo)**. The D5100 and D7000 "True Dark Current" patch changes the counterpart of `183C` |
| Black for the frame writer | DMA channel `0xA0081000`, register `+0x40` = 600 in this camera; it is told width, height and 12 or 14 bits. A second DMA writes a reduced copy with half the black. Setting 0x4D3 (record `+0x844` → `0x1011B2B4`) makes `FUN_901efcd2` report black 0 |

**Nikon's own neutral modes.** In-camera RAW development (`FUN_901f2aba`) sends saved data through the same front end with enable word 0x1205, all eight gains 0x1000, black subtracted as a constant, `1CBC` from 13 entries 0x20–0x200 (−2 to +2 EV), no curves, no `189C`, no floor register **(emulated)**. A factory replay in the still task (`FUN_901f2fba`, `FUN_901f2f44`, `FUN_901f1752`) loads `A:\SIG_%04d.RAW` from the card instead of the sensor and writes `A:\RAW_%04d.RAW` when a byte of the table (`+0x1B`–`+0x21`) is set; they are 0 in the default and in the test camera **(table, cam)**. This was not tried.

## 11. The calibration table

Store 1 is described by a record at `0x912BF920`: `{flash area 4, offset 0x750, id 1, RAM 0x2DAB9F10, size 0x1F8AC, default 0x9138D0DC}`. **The default copy is in the firmware file** at `0x9138D0DC`. Each camera has its own copy in flash; the default predicts the test camera's photos closely **(photo)**, apart from the camera's own red and blue factors and its ISO gains (1.06, 1.33, 2.10 at ISO 2500, 3200, 5000 against the default's 1.12, 1.41, 2.24) **(cam)**. No curve of the test camera differs from the default **(cam)**. Stores 0–4 are listed at `0x912BF8A8`; stores 2, 3 and 4 (cluster list, mapped-pixel and front-end pixel lists) are closed by `ENDM` (records at `0x912BF8C0`).

| Offset | Default content |
|---|---|
| `+0x15` | black level by ISO |
| `+0x1B`–`+0x21` | factory replay switch bytes, 0 |
| `+0x4540` | enable word and mode records (stride 0x18C) |
| `+0x6000` | aperture gains, 17 rows of 4: at f/3.5 red × 1.0071, green 0x1006 (× 1.00146), blue × 0.9944; green 1 from f/4.5; all 1 from f/5.7 and without a CPU lens. At f/1.4 green 1.214 |
| `+0x6220` | push: 0x80 to ISO 6400, 0x100 at 12800, 0x200 at 25600 |
| `+0x6880` | `189C` block |
| `+0x6E80` | floor values |
| `+0x7180` | curve shift words |
| `+0x7E00`, `+0x80D0`, `+0x83A0` | the three curve tables (by aperture range), rows by exit pupil group; the two unused rows of the third table are zero |
| `+0xE9C0`, `+0xE9E0` | ISO gains: 1 to row 18 (ISO 2260), then up in 1/12 stops: 1.12 at ISO 2500, 1.41 at 3200, 2.24 at 5000; 1.41 again at 6400, 12800, 25600 |
| `+0x10980`, `+0x10992`, `+0x10AE0` | black clamp rows |

## 12. The DSP program and the back end

The pixel-defect jobs run on a DSP. **Its program is in block 1 at `0x9127C200`** (block offset `0x125C200`), 0xDD38 bytes, loaded by `FUN_900fef1e`. **It is Xtensa, little-endian, with windowed calls**, and Ghidra decompiles it with processor `Xtensa:LE:32:default` and base address `0xC0FFF400` (offset 0xC00 of the program is `0xC1000000`). The main loop is at `0xC1000EB8`, and the command byte is the job number plus 1, except 9 for job 4 (`0x90259178`) **(emulated)**.

```bash
python3 -c "d=open('work/D5300/block1_b930_103.bin','rb').read(); open('work/D5300/dsp0.bin','wb').write(d[0x125C200:0x125C200+0xDD38])"
```

| Job | Message | Code | What it does |
|---|---|---|---|
| 0 Pdc | 1 | `0xC1003BE0` | two lists of positions: pixel = the pixel 2 to the left (first list) or 2 to the right (second); at the edge the other side. No averaging |
| 1 Mcr | 2 | `0xC1001278` | at most 10 clusters: a 12×12 patch around each, directions compared, interpolated; limits by ISO. Inner functions use custom instructions, not read |
| 2 | 3 | `0xC10042D0` | floating-point test of the optical-black sums; no access to the frame |
| 3 Tm | 4 | `0xC10046F8` | template matching, not for stills |
| 4 Fpc | 9 | job 0's code | the last column copied from column W−3 and, at 14 bits, the first from column 2. **Lossy only** |

The DSP also gets message 4 (a 64 × 42 picture, statistics **(inferred)**). Lists: job 0 takes a first list (store 4, `+0x50944`) below ISO 800, cool and shorter than about 30 s, otherwise a second (`+0x518EC`), and from 1/4 s a third (`+0x46CFC`) as well (`FUN_90266a82`); the cluster list is store 2 at `+0x54AAA`. The front end's own pixel list is one of four in store 4 (`+0`, `+0x7D24`, `+0x14868`, `+0x2AFEC`; counts at `+0x738C4`–`+0x738D0`), chosen by ISO, shutter and temperature in `FUN_9026752e`, at RAM `0x1011B2EC` with DMA `0xA0088600`; 1,973 entries in one dump **(cam)**. A listed pixel becomes the mean of its left and right same-colour neighbours (78–91 % of the list, chance 6 %) **(photo)**.

**FtfoReduction** (`FUN_90166cf4`): with long-exposure NR, job 14 (frame minus dark frame, with black handled, then the same filter as job 9); else with item `+0xD6`, **job 9, the star eater** (`FUN_901666ac` → `FUN_9021ad9a`), from the frame into an extra buffer that replaces it; else the frame passes unchanged. `FUN_90267eae` sets `+0xD6`: with `FilterNr` 0, from 1/4 s (shutter code 12) and above ISO 12800 (code 146) at any speed; with 2, only with long-exposure NR; never for pixel mapping **(emulated)**. Job 9 works in vertical slices overlapping by 4 pixels and gets only limits 0 and 0x7FF and three factors 0x100. Its rule **(photo, 240 million pixels of darks)**: with M and m the largest and smallest same-colour neighbour (8 for red and blue, 12 for green), **a pixel above M + (M − m) becomes M, one below m − (M − m) becomes m**. It runs after the DSP stage. The evidence is that hot pixels in column 2 survive where Fpc has copied column 2 into column 0 **(photo)**.

## 13. USB (PTP)

These are findings from code. The camera does not advertise these operations. **Only the read sequence below has been sent to a camera.** Sending any other one may change settings, calibration or flash in ways that are not known.

**Reading memory (cam):** OpenSession, then `0xFC01(0,0,0)` to enter service mode (`CPTPCSystemRegulationIn`), then `0xFE34(address, length, 0)` (`CPTPCGetRamRead`, exactly three parameters), then `0xFC02(0,0,0)` to leave, then CloseSession. Without service mode 0xFE34 returns 0x2005. `0xFE34` copies byte by byte with the processor and checks no address (`0x90246062`); it reads about 7 MB/s. `0xFC01` suspends two subsystems and sets a state in RAM until `0xFC02` or power-off; its code writes no stored setting. If every command times out, keep the desktop's photo services (for example gvfs) off and power-cycle the camera with its battery out. Do not read the register range `0xA0000000`–`0xB0000000`. A read of a unit without a clock can hang the camera, and reading can clear status bits. Memory dumps contain the camera's serial number and pictures; do not share them.

| Opcode | Class | Function | State |
|---|---|---|---|
| `0xFC46` | `CPTPCRawCompType` (vtable `0x9143528C`, `FUN_9011fe18`) | sets 0x4B9: parameter 0 → 2 lossy, 1 → 0 uncompressed, 2 → 1 lossless; service mode. The D5100 has the same command | **never sent** |
| `0xFC44` | `CPTPCRawOb` | sets 0x4B7 | never sent |
| `0xFC45` | `CPTPCWbGain` | 0x4BB/0x4BC | never sent |
| `0xFC4F` | `CPTPCFilterNr` | sets 0x4BF to 0, 1 or 2 | never sent |
| `0xFC73` | `CPTPCDefectTblDevelopment` | rebuilds the pixel lists in RAM from stores 2 and 3 (`FUN_9026637a`); whether it writes flash is open | never sent |
| `0xFEC1` | `CPTPCGetSysFixAdj` | reads adjustment data | never sent |
| `0xFDC1`, `0xFCC1`, `0xFD34` | | set and save adjustment data; write memory | **must never be sent** |
| `0xD149` | | property: bit depth | standard |

Opcodes are from the live command map **(emulated)**. There is no property 0xD016 (NEF compression) on the D5300. PTP also has `CPTPCGetLoaderVersion` (setting 0x3A4). Standard capture (`0x100E`) and Nikon's `0x90C0`, `0x9207` take a photo over USB.

Useful live objects **(cam)**: `CINFOManager` `0x103A601C`, `CCIPPProcStillRAW` `0x1046C148`, `CCIPPProcStillPixelDefects` `0x1046C288` (Fpc parameters at `0x1046C3A8`), `CIENURawTask` `0x103B8C44`, `CSIFONefOperation` `0x10347548`, `CSIRCImageRecorder` `0x103A3BD8`, makernote IFD operators `0x1047D174`, GUI directory `0x103664B0`; frame buffer pointer `0x1011B320`, compressor input and output `0x1046C158`, `0x1046C160`; calibration and DSP parameter blocks from `0x2DAB9000`.

## 14. Packets between the processors

Each `CKRRC…` (received) or `CKRTC…` (sent) object starts with its vtable, then byte +4 = packet number, +5 = length, data from +8 **(cam)**. Numbers: 01 RiscVersion (sent), 02 CameraVersion, 03 PowerInfo, **04 MakerOptionInfo** (29 bytes, object `0x104786A8`), 05 CustomFunction (sent), 06 CustomFunctionAck, 07/08 CaptureMenu, 0A RtcInfo, 0B RiscStatus (sent), 0C CameraStatus, 0D/0E firmware update info, 0F MainFirmDataReq, 11 CameraSwitchInfo, 13 CameraSettingChange (sent), 14 CameraSettingInfo, 15 CameraControlInfo, 1A BeforeRelease, 1B AfterRelease, 1D ReleaseEnd, 31/32 ShutDown response and request, 49 MainFirmDataRes.

**Packet 04** carries 38 maker options (settings 0x4B6–0x4E0). `CKRRCMakerOptionInfo::FUN_90179f0a` (vtable `0x9143EB60`, slot 7) unpacks it into `0x104A6CB8` and sets the group of settings from it (0x4B9 via record `0x91403F88`). In word `+0x14`, bit 0x10 sets 0x4B9 to 0, else bit 0x08 sets it to 1, else it is 2 **(emulated)** (the D5100's two bits, at the same offset from its settings record); bit 5 → RawOb (and quality RAW); bit 26 turns the mapped-pixel option off. Bits 15–14 of word `+0x18` hold `FilterNr`. It arrives at start-up **(inferred)**, so 0x4B9 is 2 on a stock camera.

**Message 1A** before each photo is parsed by `FUN_90174622` into the record's first 0x28 bytes ([section 8](#8-the-per-photo-record)). Its byte 22 sets the sensor's line time (1, 8, 9, 11: 0x4AC; 2: 0x4DD; others 0x477; meaning unknown) **(emulated)**.

**Pixel mapping handshake.** The link controller implements `ISTGCPixelDefectSender` (two messages to block 0, events 0x61A8F and 0x61A95), used only by `CSTGCShootingCommonGroup` (`FUN_90189558`) on events 0x29, 0x2A and 0x55; 0x29 is posted when byte 13 bit 7 of message 0x11 changes (`FUN_90175b82`). Read as: block 0 raises that bit, block 1 asks for the exposure, block 0 sends message 1A with `+0x1A` set **(inferred)**. What makes block 0 raise it is not known.

## 15. The sensor

Registers go through PL022 port 0 (`0xA3203000`) as three bytes (02, register, value); 76 registers are sent twice a photo **(emulated)**. Analogue gain: registers 09 and 08 hold a 12-bit n, gain = 4096 / (4096 − n) **(inferred)**, from 1 at ISO 100 to 22.5 at ISO 2263 (n = 3914), then constant. Three modes: A (14-bit below ISO 6400, line time 0x4AC), B (12-bit below ISO 6400, 0x37C), C (ISO 6400 and up, 12 and 14 bits alike, 0x37C) **(emulated)**; 12 bits are made by running the sensor differently, not by dropping two bits. From ISO 6400 the sensor delivers only every second code **(photo)**. The ISO 6400 limit is in code (`0x901EFE20`).

## 16. Other cameras

| Camera | Processor | Package | Notes |
|---|---|---|---|
| D7200 1.04 | ARM, block 2 at `0x90020000` | A | offers lossless and lossy in a menu: setting 0xE308 (0/1/2 as above), USB 0xD016 (table `0x9103FBFC`), copied by `FUN_901925c8` to the per-photo `+0x1EB`; menu items `0x9016477A` (→ 1), `0x90164784` (→ 2); NEF header `FUN_90104d60`. No lossy-only correction job found. Flat C, no RTTI |
| D7500 1.12, D5600 1.20 | ARM | B | same code family as the D7200; the D5600 has no 0xD016 |
| D5100 1.02 | Fujitsu FR, big-endian, block 1 at `0x40000` | A | compression byte `0x8F8515B1`: bit 0x10 uncompressed, 0x08 lossless, neither lossy; `0xFC46` at `0x128EBE`; Huffman lengths `0x26A3F2`, `0x26A3D4`, `0x26A398` (same values). Its community patches set the bit (lossless) or force 24 branches (uncompressed) |
| D7000 1.05 | Fujitsu FR | A | shares the D5100's code; its True Dark Current patch is the counterpart of `183C` |

The D5300's capture follows the same design as the D7200 (a setting copied into the photo's record, from which buffer, encoder and header follow); only the source setting differs. No address or table of the D7200 or the Nikon Z6 carries over.

## 17. Not known

- What bits 3 and 7 of the enable word gate, and which is which; what `189C` does exactly and what changes at 8 s.
- Which curve belongs to which green site; the meaning of the shift words' other fields; why the measured cross terms exceed the table's constants.
- The inner functions of Mcr and the statistics units; the sensor's own processing.
- What makes block 0 start a pixel-mapping exposure; which flash areas that write reaches.
- The order in which the updater erases and writes; whether a corrupt file is refused before writing.
- Block 0 beyond its start and its message buffers (1A at `0xFFFF5FD8`, 0x11 at `0xFFFF5F4C`, command table at `0xBFCC0028`).
- Readers of a computed address or through block copies cannot be ruled out by reading code; that is how the source of the compression mode was missed for a long time.
