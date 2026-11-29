# d5300-patch

A patch for the Nikon D5300 firmware C 1.03. It adds two things to the camera's menus:

1. a choice of **lossy, lossless or uncompressed** NEF (the stock camera records only lossy);
2. a switch, **c1 Bypass RAW corrections**, that keeps the star eater, the bad-pixel replacement, the floor at 592, the colour-shading curves and the aperture gains out of the RAW file.

| | |
|---|---|
| State | **flashed and tested on one camera on 2026-11-28: works** ([results](#7-camera-tests)) |
| Recipe | [`patch/d5300-patch.json`](../patch/d5300-patch.json), 29 edits, block 1 only; every byte in [`patch/BYTES.txt`](../patch/BYTES.txt) |
| Stock file SHA-256 | `59c893dfb15e79a8fd10507ac2aa84ffde6c6f0fea51d6a12d12e588c3d7ecff` |
| Result SHA-256 | `9c6840230bba97f44607d11ae2cc324d65778ba08084652d60c3724787e9233a` |
| Differs from stock | 359 bytes and the 2-byte block checksum (`af3b` → `3cb5`) |
| New code | 264 bytes in four routines, in zero padding at `0x9032A000`–`0x9032A193` |

> **Risk.** Flashing modified firmware can permanently disable a camera and will probably void its warranty. No way is known to recover a D5300 whose main firmware does not start ([risk.md](risk.md)). This patch has been tested on one camera. Use it only on a camera you own, at your own risk.

How each fact is known: **(photo)** measured in NEFs, **(cam)** read from the test camera's memory or reported by its owner, **(emulated)** Nikon's code run in Unicorn or QEMU, **(table)** read from the default calibration table in the firmware file, **(inferred)** an interpretation; no tag means read from the code or the bytes. Addresses are explained in [firmware.md](firmware.md); what each correction does to a picture is in [pipeline.md](pipeline.md).

Contents: [use](#1-what-it-does) · [build](#2-build-and-check) · [install and revert](#3-install-revert-and-rules) · [the edits](#4-the-edits) · [groups](#5-how-the-groups-depend-on-each-other) · [emulator checks](#6-emulator-checks) · [camera tests](#7-camera-tests) · [limits](#8-known-limits-and-untested-cases) · [earlier recipes](#9-the-two-single-purpose-recipes)

## 1. What it does

| Where | What |
|---|---|
| Shooting menu > NEF (RAW) recording > **RIGHT** on 12-bit or 14-bit | opens a page with **Uncompressed**, **Lossless**, **Lossy compressed**. OK still sets the bit depth. Lossy until something else is chosen. The choice is saved |
| Image quality | with 14-bit and lossless or uncompressed, RAW+FINE is greyed (sizes M and S too, though they would fit). If RAW+FINE size L was set before, the photo is recorded as RAW+NORMAL |
| Custom Setting menu > c Timers/AE lock > **c1 Bypass RAW corrections** | **Off** (default): stock processing. **On**: the corrections below are skipped |

The compression and the switch are independent. With the switch On, each photo:

| Stock step | Switch On | How |
|---|---|---|
| Star eater (DSP job 9, from 1/4 s and above ISO 12800) | off; it still runs with long-exposure noise reduction | record `+0x81C` = 2 |
| Mapped pixels (DSP jobs 0, 1, 4) and the front end's pixel list | off | record `+0x824` = 0 |
| Floor at 592 (14-bit) | at 372, 228 codes below black | `0xA0081CC4` = `0x1FC7` |
| Six colour-shading curves (the blue one makes rings) | neutral: multipliers 1, cross terms 0 | `0xA0081B88`–`0xA0081C8C` |
| Block `0xA008189C`–`18A8` (stock: 0 below 1/4 s, 1.0 from 1/4 s) | 0 always | |
| Aperture gains (green × 1.00146 at f/3.5 makes rings) | 1 | `0xA0081C9C`–`1CA8` = `0x1000` |
| ISO gain | **unchanged**: 1 up to ISO 2000 **(table, cam, photo)** | |
| The camera's own red and blue gains (× 1.14624, × 1.19360 on the test camera) | **unchanged**: they make no rings and keep colour and white balance as stock | |
| Black clamp (`0xA0081810`–`1870`) | **unchanged** | |

So the patch is meant for ISO 2000 and below. From ISO 2500 Nikon's digital ISO gain applies as on stock.

Other changes:
- c1's own function, "Shutter-release button AE-L", can no longer be changed; it keeps its saved value.
- Print date > Date counter > Display options no longer exists as such. Its page is the compression page now. Print date keeps the saved number format.
- The new labels are English only. Other languages show the old texts. The "?" help of c1 still describes the old function.

## 2. Build and check

You need Nikon's file `D5300_0103.bin` (SHA-256 above). There are two ways to apply the patch:

- **The simple way.** The patcher in [`patcher/`](../patcher/) applies the same edits; see its own instructions.
- **The transparent way.** `tools/nikon_pkg.py` applies the recipe, as shown below. It needs the key tables ([firmware.md](firmware.md#1-package-file)).

Both must give the result SHA-256 above.

```bash
mkdir -p out && python3 tools/nikon_pkg.py apply patch/d5300-patch.json firmware/D5300_0103.bin out/D5300_0103.bin
```

The tool checks the stock file before and the result after against the hashes in the recipe, refuses to replace bytes that are not the expected stock bytes, recomputes the block checksum and encrypts again. It writes nothing on a mismatch. To see every change:

```bash
python3 tools/nikon_pkg.py diff firmware/D5300_0103.bin out/D5300_0103.bin
```

It must list only the ranges of [`BYTES.txt`](../patch/BYTES.txt) (it merges ranges that are close together), then `af3b -> 3cb5 (CRC)` and `361 bytes differ` (359 and the checksum).

## 3. Install, revert and rules

**Install** it as a Nikon update. Put the file, named `D5300_0103.bin`, in the root folder of a memory card, use Setup menu > Firmware version > Update with a full battery, and do not interrupt it. Keep the stock file and a charged battery at hand.

After the first start:
1. If the shooting display does not appear or Setup > Firmware version does not open, flash the stock file at once.
2. In Custom Setting menu > c, c1 must read "Bypass RAW corrections" with **OFF**. The switch is setting `0x2A2`, which stock used for Print date > Date counter > Display options; a camera that once chose that page's second row starts with the switch On. Set it Off if it shows On or no value.
3. Take one photo with the switch Off and one with it On. Check them with `tools/rawcheck.py --flash A.bin --expect stock` (switch Off) and `--expect patch` (switch On), run with the Python environment of [emulation.md](emulation.md). `A.bin` is your camera's own flash, read over USB as [emulation.md](emulation.md#reading-your-own-camera) explains. It holds the serial number, so do not share it.

**Stop**, set c1 Off and flash stock on Err, a freeze at the release, a missing file, a violet picture, or a black level far from 600.

**Rules while the patch is installed:**
- **Set c1 Off and the compression to Lossy before any service, service software, pixel mapping or return to stock.** With the switch On the bad-pixel measurement and its write to the calibration are skipped, and never reported as done. Stock ignores the saved compression for capture, but its burst and remaining-shots estimates and Image overlay read it.
- **Keep long-exposure noise reduction off** for night-sky frames. With it the star eater runs even with the switch On.
- **Take darks and flats with the same switch position as the lights.** With the switch On, dark current stays in the file from 1/4 s ([section 7](#dark-current)), so darks must also match the lights in exposure time, ISO and temperature.
- The switch is saved with the other settings and survives a firmware update in both directions **(emulated)**. "Reset custom settings" turns it Off. "Reset shooting menu" changes neither the switch nor the compression **(emulated)**.

**Revert.** Set c1 Off and the compression to Lossy, then flash the stock file the same way.

## 4. The edits

All edits are in block 1. Address = block offset + `0x90020000`; file offset = block offset + `0x100072`. Numbers # are those of `BYTES.txt`, which also gives file offsets and full byte strings.

They fall into three groups:

| Group | Edits | Bytes that differ | Purpose |
|---|---|---|---|
| **M. Compression menu** | 2, 15, 16, 17, 19, 20, 22, 23, 24, 25, 26 | 69 | capture follows saved setting `0xBE`; page 89 stores it; RIGHT on the RAW page opens page 89; labels |
| **G. RAW+FINE guard** | 5, 7, 21, 27, 28, 29 | 82 | 14-bit RAW+FINE size L does not fit in memory when not lossy: record it as RAW+NORMAL and grey the row |
| **S. Switch and RAW bypass** | 1, 3, 6, 8, 9–13, 14, 18 | 204 | c1 stores setting `0x2A2`; two places read it once per photo |
| shared by G and S | 4 | 4 | the call at the end of the per-photo record goes to the guard, whose last jump goes on to S |

How they depend on each other is in [section 5](#5-how-the-groups-depend-on-each-other).

### A. Compression menu

**Design.** For each photo, the firmware copies a group of settings into the per-photo record with a table of `{setting ID, size, RAM address}` records (`0x91297D9C`). The record at `0x91298438` makes setting `0x4B9` the source of the record's `+0x818`, the compression mode that capture reads (`0x902A291E`). `0x4B9` is not saved, and block 0 sends 2 (lossy) at every start. Edit 24 makes setting **`0xBE`** the source instead. `0xBE` has the same values (0 uncompressed, 1 lossless, 2 lossy), is saved, defaults to 2, and already feeds Retouch and the burst and remaining-shots estimates, which therefore agree with capture.

Page 89 (stock: Print date > Date counter > Display options) has three rows; all send event `0x112`, whose handler stores 0, 1 or 2 from the highlighted row in setting `0x2A2`. Edit 2 changes that operand to `0xBE`, and edit 19 binds the page's list `0x60` to `0xBE` so that the cursor shows the current choice. Edits 22, 23, 25 and 26 make RIGHT on the two bit-depth rows (elements `0x14F`, `0x150`) open screen `0xBF`, which is page 89. Edits 15–17 and 20 overwrite the labels in place.

| # | Address | Block offset | Stock | New | Purpose |
|---|---|---|---|---|---|
| 2 | `0x901DDFCE` | `0x1BDFCE` | `40f2a221` | `40f2be01` | event `0x112`: `movw r1,#0x2a2` → `movw r1,#0xbe` |
| 15 | `0x9061AD49` | `0x5FAD49` | `45090b160802040317040a121905` | `80d1010d030b0f02080505080a04` | English string `0x295` → "Uncompressed" |
| 16 | `0x9061AD57` | `0x5FAD57` | `817d081202050412010a040a121905` | `550305050608050504040404040404` | string `0x296` → "Lossless" |
| 17 | `0x9061AD66` | `0x5FAD66` | `817d0812…0a121905` (24 bytes) | `55030505…04040404` (24 bytes) | string `0x297` → "Lossy compressed" |
| 19 | `0x908ABF20` | `0x88BF20` | `a2020000` | `be000000` | list `0x60` bound to `0xBE` |
| 20 | `0x91174230` | `0x1154230` | `ba03` | `4901` | page 89 title → string `0x149` "NEF (RAW) recording" |
| 22 | `0x9121CAE0` | `0x11FCAE0` | `3b000000` | `02000000` | key table, element `0x14F`, RIGHT: event `0x3B` → generic action 2 (open forward screen) |
| 23 | `0x9121CBC0` | `0x11FCBC0` | `3c000000` | `02000000` | the same for element `0x150` (stock event `0x3C`) |
| 24 | `0x91298438` | `0x1278438` | `b904` | `be00` | capture copy record: source `0x4B9` → `0xBE` |
| 25 | `0x9129AE14` | `0x127AE14` | `ff000000ffffffff` | `00000000bf000000` | navigation table, element `0x14F`: forward screen `0xBF` |
| 26 | `0x9129AE2C` | `0x127AE2C` | `ff000000ffffffff` | `00000000bf000000` | the same for element `0x150` |

**Why it is safe.** No code is added, nothing moves or grows, and each edit replaces a valid value with another of the same kind. `0xBE` accepts only 0–2 **(emulated)**; changing it runs no instruction that changing the bit depth does not (869 of 921 with real notifications) **(emulated)**. The copy record is read only when a photo's record is made, which had not happened in a dump of the idle test camera **(cam)**. Run through the real key dispatcher, all 0x563 elements and 28 keys (38,612 combinations) differ from stock only in RIGHT on the two bit-depth rows **(emulated)**. With the menu edits alone, 118 screens drawn in QEMU are identical to stock **(emulated)**. Saved values 0, 1 and 2 were read back in 18 of 18 restarts, patched and stock **(emulated)**.

Side effects: the Fpc job (DSP job 4) that copies the two edge columns runs only for lossy, and capture now sees the real mode from the start of the photo, so lossless and uncompressed files keep their true edge columns. Nothing else changes in the picture **(photo)**. The lossless and uncompressed buffers are larger, so the remaining-shots number drops by about a third (14-bit) or a quarter (12-bit) **(emulated)**.

### G. RAW+FINE guard

**Why it is needed.** In RAW+JPEG the RAW step (`0x902A287A`) takes the buffers for both files before it compresses anything, each with an unlimited wait, from one pool of 0x2EA blocks of 0x16200 bytes. For 14-bit RAW+FINE size L that needs 571 blocks with lossy but 758 with lossless or uncompressed. The allocator refuses the last one and both steps wait for ever **(emulated)**. On the test camera, with an earlier build without the guard, the camera froze until INFO or MENU was pressed; after that photos could be taken but nothing more was written to the card until the battery was taken out **(cam)**. All other combinations of mode, depth, JPEG size and quality fit **(emulated)**.

**Design.** Edit 4 redirects the call that ends the per-photo record (`FUN_902084dc`; stock `bl 0x900E4EA6`, an empty routine) to `0x9032A000`. Patch code (not Nikon's):

```
0x9032a000  ldr.w r1,[r4,#0x3ac] ; cmp r1,#3 ; bne 0x9032a026   ; quality RAW+FINE
            ldr.w r1,[r4,#0x3a8] ; cmp r1,#2 ; bne 0x9032a026   ; size L
            ldr.w r1,[r4,#0x3d8] ; cmp r1,#1 ; bne 0x9032a026   ; 14-bit (setting 0xBD)
            ldr.w r1,[r4,#0x818] ; cmp r1,#2 ; beq 0x9032a026   ; not lossy
            movs r1,#4 ; str.w r1,[r4,#0x3ac]                    ; -> RAW+NORMAL
0x9032a026  b.w 0x9032a070                                       ; on to group S (edit 6)
```

`+0x3AC` is the only field from which the job kind and JPEG quality come (`0x902C8292`), so this covers the menus, the information display, the Fn button's "+NEF" (setting `0x3B6`) and USB. A second routine greys the row. Condition `0x61` of the condition table (0x77 entries `{function, flags}` from `0x915BA018`; its pointer is at `0x915BA320`) is used by no row in stock. Edit 29 points it at `0x9032A040`, which returns 1 when setting `0xBD` is 1 (14-bit) and `0xBE` is not 2, using the firmware's own setting getter (`0x9022EFD4`). Edits 21, 27 and 28 give the RAW+FINE row (element `0x145`, row 14 of the second and third availability tables) that condition.

| # | Address | Block offset | Stock | New | Purpose |
|---|---|---|---|---|---|
| 4 | `0x902087E4` | `0x1E87E4` | `dcf65ffb` | `21f10cfc` | `bl 0x900e4ea6` → `bl 0x9032a000` (shared with S) |
| 5 | `0x9032A000` | `0x30A000` | 38 × `00` | `d4f8ac13 … c4f8ac13` | the guard above, without its last jump |
| 7 | `0x9032A040` | `0x30A040` | 44 × `00` | `38b50023 … 012038bd` | condition: 14-bit and not lossy |
| 21 | `0x911DF81D` | `0x11BF81D` | `00` | `01` | menus: RAW+FINE row carries condition `0x61` |
| 27 | `0x91590C5B` | `0x1570C5B` | `00` | `01` | second availability table, row 14 |
| 28 | `0x91597E3B` | `0x1577E3B` | `00` | `01` | information display's table, row 14 |
| 29 | `0x915BA320` | `0x159A320` | `f3142390` | `41a03290` | condition `0x61` → `0x9032A041` (stock `0x902314F3`, used by no row) |

**Why it is safe.** The guard changes only `r1` and the flags; the rest of `FUN_902084dc` gives the same record and return value. Over 126 combinations of quality, size, depth and mode, and over the whole record builder on a camera's RAM dump for 252 settings, only `+0x3AC` changes, from 3 to 4, and only for the two bad combinations **(emulated)**. Neither routine runs during start-up, at the idle display or when the information display opens and closes; the condition runs when a quality chooser opens **(emulated, breakpoints from reset)**. Edits 27, 28 and 29 lie in data that start-up copies to RAM as a plain block copy; after a start the RAM held the new values **(emulated)**.

The guard tests the bit-depth *setting* (`+0x3D8`), while the RAW step sizes its buffer by the record byte `+0x24`, which block 0 sends with each photo. The two agreed in every dump of the test camera after a 14-bit photo **(cam)**. If they ever differ (12-bit set, 14-bit frame, RAW+FINE, not lossy) recording stops as without the guard **(emulated)**. No such case is known.

### S. Switch and RAW bypass

**The switch is setting `0x2A2`**, a saved 32-bit setting (live word at RAM `0x103BC400`; descriptor `0x912BB3A0`: minimum 0, maximum 2, default 0, saved at offset 0x1C50 of the settings record, in no group that block 0 sends). Its only menu writer in stock is page 89, which group A rebinds to `0xBE`, so it is free. **The bypass is on only when the word is exactly 1**; 0, 2 and any other value mean stock.

**The menu row is c1**, whose rows On and Off (events `0xDA`, `0xDB`) already store 1 and 0 through the generic setter, in stock into setting `0x28C`. Edit 1 changes the handler's operand, edit 18 the binding of c1's list `0x59`, edit 14 the English title. No page, list, row or menu code is added.

**Two places read the switch**, each once per photo, after the shutter is pressed and before the readout **(emulated)**:

1. **The guard's continuation** (edits 6, 8), run when the per-photo record is finished:
   ```
   0x9032a070  movw r1,#0xc400 ; movt r1,#0x103b ; ldr r1,[r1]   ; setting 0x2A2
               cmp r1,#1 ; bne 0x9032a08a
               movs r1,#2 ; str.w r1,[r4,#0x81c]                  ; FilterNr = 2: star eater only with long-exposure NR
               movs r1,#0 ; str.w r1,[r4,#0x824]                  ; mapped-pixel option off
   0x9032a08a  b.w 0x900e4ea6                                     ; the stock target (bx lr)
   ```
   `+0x81C` and `+0x824` are the record's copies of settings `0x4BF` (`FilterNr`) and `0x4BD`. 2 and 0 are values that Nikon's own code handles. The value 2 means "only with long-exposure NR", and 0 makes PixelDefects queue no jobs 0, 1, 4 and the front end get no list **(emulated)**.
2. **The front-end stub** (edits 3, 9–13). `FUN_901f16aa` programs the image registers for the last time before each still exposure and then calls `0x90030E9C`, which hands them to the hardware. Edit 3 sends that call to `0x9032A100`:
   ```
   0x9032a100  movw r0,#0xc400 ; movt r0,#0x103b ; ldr r0,[r0] ; cmp r0,#1 ; beq 0x9032a112
   0x9032a10e  b.w 0x90030e9c                     ; Off: Nikon's function, nothing written
   0x9032a112  push {r4,r5,r6,lr} ; r0 = 0xA0081800
               189C, 18A0, 18A4, 18A8 = 0
               for curves k = 0..5 at 1B88 + 0x2C*k: nine coefficients = 0;
                   constant = 0x4000 (curves 0, 1, 3, 4) or 0 (curves 2, 5)
               shift words: 1BB0 = 0x0050; 1BDC, 1C08, 1C60, 1C8C = 0x2050; 1C34 = 0x1840
               1C9C, 1CA0, 1CA4, 1CA8 = 0x1000 (aperture gains 1)
               1CC4 = 0x1FC7 (floor 372)
   0x9032a18c  pop.w {r4,r5,r6,lr} ; b.w 0x90030e9c
   ```
   The stub makes 75 register writes. The full listing follows from the bytes; `BYTES.txt` has them.

| # | Address | Block offset | Stock | New | Purpose |
|---|---|---|---|---|---|
| 1 | `0x901DD7BE` | `0x1BD7BE` | `4ff42371` | `40f2a221` | c1 rows: `mov.w r1,#0x28c` → `movw r1,#0x2a2` |
| 3 | `0x901F16D0` | `0x1D16D0` | `3ff6e4fb` | `38f116fd` | `bl 0x90030e9c` → `bl 0x9032a100` |
| 6 | `0x9032A026` | `0x30A026` | `00000000` | `00f023b8` | guard's last jump: `b.w 0x9032a070` |
| 8 | `0x9032A070` | `0x30A070` | 30 × `00` | `4cf20041 c1f23b01 09680129 05d10221 c4f81c18 0021c4f8 2418baf5 0cbf` | continuation (listing 1) |
| 9–13 | `0x9032A100` | `0x30A100` | 148 × `00` | 148 bytes, `4cf20040 … 06f584be` | front-end stub (listing 2) |
| 14 | `0x9061A4A1` | `0x5FA4A1` | `2e110900…342a55` (27 bytes) | `79190f12…05040404` (27 bytes) | English string `0x1E3` "Shutter-release button AE-L" → "Bypass RAW corrections" and spaces |
| 18 | `0x908ABE94` | `0x88BE94` | `8c020000` | `a2020000` | list `0x59` (c1 rows) bound to `0x2A2` |

The block checksum at block offset `0x15BF4A0` (file `0x16BF512`) goes from `af3b` to `3cb5`; `nikon_pkg.py` computes it.

**Why the values are neutral.** Each one is a state that Nikon's own code loads in the same register:

| Register | Value | Where Nikon uses it |
|---|---|---|
| `189C`–`18A8` | 0 | every still shorter than 1/4 s **(table)** |
| curves and their shift words | coefficients 0, constants `0x4000`/0, shift words as above | the state Nikon loads from f/5.7 in all exit-pupil groups, in the default table and in the test camera's **(table, cam)**; it takes normal pictures **(photo)** |
| `1C9C`–`1CA8` | `0x1000` | aperture rows from f/5.7 and without a CPU lens **(table)**; the RAW-develop pass **(emulated)** |
| `1CC4` | `0x1FC7` (−57 in units of 4 = −228: floor 372) | the last entry of the floor table, which stock never selects **(table)** |

**Why it is safe.** With the switch Off a photo runs two extra loads of the setting and two compares; nothing else **(emulated: the same register writes in the same order as stock in 497,280 cases)**. The hand-over function takes no argument, its caller ignores its result, and r0–r3 and the flags are dead after the call; the stub saves r4–r6 and lr and ends in a tail jump. `FUN_901f16aa` has one caller, the routine that exposes each still (`0x901F1774`); each burst frame and the dark frame of long-exposure NR pass it, live view and movie do not. Between the stub and the end of the readout nothing writes `0xA0081800`–`0xA0081CFF` **(emulated)**. Nothing here runs at start-up, and the only saved value is the switch itself. Both parts follow one word, so no setting can give the dangerous case, in which the front end is changed while the bad-pixel measurement runs and writes the calibration. One still path does not pass the hook: the factory replay (`FUN_901f0160`), whose switch bytes are 0 in the default table and in the test camera's **(table, cam)**.

## 5. How the groups depend on each other

The patch is offered only as a whole. The groups are not independent:

| Group | Relies on | Why |
|---|---|---|
| A | nothing | |
| G | A | only a lossless or uncompressed mode, which A makes possible, needs the guard |
| S | edits 2 and 19 of A; edit 4 | the switch is setting `0x2A2`, which stock page 89 also writes until A rebinds that page to `0xBE`; S's continuation is entered from the guard's last jump (edit 6), which edit 4 calls |

## 6. Emulator checks

All **(emulated)** or read from the bytes. The emulators model the sensor, the front end, the DSP and block 0, so they show what the firmware writes and in what order, **not what the hardware does with the values**.

| Check | Result |
|---|---|
| Image = stock + recipe; header, block 0 and trailer unchanged; both block checksums valid | yes |
| The padding at `0x9032A000`–`0x9032A193` was zero in stock; nothing branches or points into it | yes; the value `0x9032A134` at `0x90B0BDB9` is unaligned data |
| Stub alone, 4,000 entries with random registers, flags and switch values | switch ≠ 1: no register read or written. Switch = 1: 75 writes. Exit, lr, sp, r4–r11 right |
| Whole `FUN_901f16aa`, 497,280 cases: aperture codes 0–255 × exit-pupil bytes 0–255, both tables, ISO below 100 to 51200, 13 shutter speeds, pixel list, temperature | switch ≠ 1: as stock. Switch = 1: the 75 registers hold one constant set in every case; every other register as stock; nothing the stub wrote is written again before the readout |
| Guard and continuation on the record builder with a camera's RAM dump | switch = 1: only `+0x81C` = 2 and `+0x824` = 0 differ; other values: no difference; the guard unchanged |
| QEMU: cold boots, menus, c1 by key presses, photos at f/1.4–f/8 and 30 s in all modes, two in a row, Off → On → Off, long-exposure NR, stale switch values (2, 3, `0xFFFFFFFF`, `0x80000001`, `0x101` act as Off) | every photo written, no assert; no new routine runs in boot, idle, playback or menus |
| QEMU: stock firmware on a settings flash saved with the switch On and lossless | boots, takes a normal photo |
| QEMU: pixel-mapping bit set with the switch On | no flash write |

## 7. Camera tests

### The first build and its fault

The first build was this patch without six shift-word writes (the released patch differs from it in 65 bytes, all in `0x9032A152`–`0x9032A193`, and the checksum). It was flashed on 2026-11-26. Menus, saving, RAW+FINE with 14-bit lossless and the switch Off worked. With the switch On the star eater, the pixel list and the floor were off as designed, but at f/5.6 and wider **every file had G2 = G2 − 4 × (the blue pixel to its right − black)** **(photo)**. Half of the green was gone and the picture was violet. At f/8 the pictures were normal **(cam)**.

**The cause was that the sign bit of a curve constant is in the next register.** Each curve is ten words and a shift word. The constant is a 17-bit number (16384 = 1) whose sign bit (bit 16) is **bit 0 of the following shift word**. In the default table and in the camera's own, over all aperture rows, exit-pupil groups and curves, bit 0 is set exactly where the constant is negative **(table, cam)**. That is only in curve 5 (constants −22, −24, −39) at apertures wider than f/5.7, with shift word `0x2051`; from f/5.7 the constant is 0 and the word `0x2050`. The first build wrote the constant `0xA0081C88` = 0 and left `0xA0081C8C` as loaded, so wider than f/5.7 the hardware read `0x10000` = −4.0. Curve 5 is not an offset but a cross term: G2 += k × (blue to its right − black); curve 2 is the same from red into G1 **(photo)**.

The emulator could not catch this, because its front end was written from the same wrong reading. Two rules follow:
- a constant and bit 0 of the following shift word are one number;
- a "neutral" value is safe only if it is a whole state that Nikon's code also loads. The released patch writes all six shift words with the f/5.7 values, so every lens and aperture gets the register state that already took normal pictures at f/8. Of the registers that depend on aperture or exit pupil, it writes every one **(emulated)**.

### The released patch (2026-11-28)

The owner flashed the released patch and took 66 NEFs, 30 with the switch Off and the rest On, judged with `tools/rawcheck.py` and the ring profile of [pipeline.md](pipeline.md). All **(photo)**.

| Claim | Frames | Result |
|---|---|---|
| The first build's fault is gone | every On frame, f/3.5 to f/8, ISO 200 and 800, and without lens contacts | the two-greens test passes in all; in darks nothing of blue is found in G2 |
| Switch Off is stock | 30 Off frames | floor 592, gains as the table, star eater from 1/4 s, pixel list applied |
| Star eater | darks 1/4 s, 30 s, 240 s | on with Off, **off with On** |
| Listed and mapped pixels | all | replaced with Off, **untouched with On** |
| Floor | darks | 592 with Off; with On values down to 382 at ISO 800 and 543 at ISO 200 |
| Aperture gains | flats at f/3.5 | green × 1.00146 with Off, **exactly 1 with On** |
| **Blue rings, f/8** | the same flat Off and On, blue 170 to 240 above black | Off: line found, *A* = 9.535 × 10⁸, z = 47, steps at 1,461 and 2,691 pixels, sawtooth correlation +0.84. **On: no line (z 6.8), correlation +0.06** |
| Blue rings, f/3.5 | the same, blue 170 to 310 | Off: correlation +0.61 for *A* = 1.907 × 10⁹; On: −0.04 (too few pixels on one line for the line test either way) |
| No lens contacts | flats and darks, Off and On | no ring in either; gains 1; greens pass |
| 130 mm (exit pupil code 19), Off | flats | f/5.6: no ring; f/8: ring with *A* = 9.535 × 10⁸, as the table says |
| Lossy, uncompressed, 12-bit, RAW + JPEG, live view, burst | On | files written; the 14-bit lossless and uncompressed ones pass as On |
| Long-exposure NR with On | 30 s | completes; the star eater runs, as designed; black 600 |

### Dark current

With the switch On, dark current stays in the file:

| Dark frame | Off, median | On, median (R / G / B) |
|---|---|---|
| 1/30 s and 1/4 s, ISO 200 and 800 | 601 to 603 | the same |
| 30 s, ISO 200 | 600 to 601 | 608 / 606 / 607 |
| 30 s, ISO 800 | 600 to 603 | 628 / 624 / 627 |
| 240 s, ISO 800 | 592 (on the floor) | 1,172 / 1,097 / 1,194 |

The level is even over the frame, grows with time and ISO, and red and blue carry it multiplied by their gains (572 and 594 against 497 above black), so it enters before the gains. The only exposure-dependent difference between stock and the bypass is the block `189C`–`18A8`. Stock sets it to 0 below 1/4 s and to `0x4000` (1.0) from 1/4 s, and the stub sets it to 0 always. So that block is most likely the weight of a dark-level subtraction for long exposures **(inferred)**, and with the switch On the camera behaves like the "True Dark Current" patches of the D5100 and D7000 from 1/4 s. The 240 s value is 2.6 times what the 30 s value predicts; warming or stray light could explain it, and it is one frame.

Consequences: darks must match the lights in exposure time, ISO and temperature, and a long exposure loses that much headroom (about 500 of 16,383 codes at 240 s, ISO 800).

### Other findings

- **Cross terms.** With a blue screen at f/3.5, G2 − G1 is +0.06 % of blue with Off and +0.44 % with On; at f/8 +0.40 % in both. With a red screen at f/3.5, +0.07 % of red with Off and +0.33 % with On. So stock's cross terms cancel a real difference of about 0.3–0.4 % between the two greens at f/3.5; with the switch On it stays in the file. Raw converters balance the greens anyway. The table's constants alone (−0.13 to −0.24 %, +0.20 %) are smaller than the measured terms, which is not explained.
- One Off frame at 1/4 s with blue near 10,000 above black shows the star eater acting on red and green but not on blue. This is stock behaviour and is not explained.
- One frame carries f/1 in its EXIF although the camera applied the f/3.5 gains.

## 8. Known limits and untested cases

| Item | State |
|---|---|
| ISO 2500 and above with the switch On | not shot; Nikon's ISO gain applies |
| Lenses faster than f/2; daylight JPEG colour with the switch On | not shot |
| Multiple exposure, HDR, interval timer, bracketing, My Menu with the retitled c1, in-camera RAW processing, Image overlay | not tried |
| Lossy with the switch On | works, but lossy compression quantises bright values and makes its own rings from code 973 (public reports, consistent with the photos here); use lossless or uncompressed |
| 12-bit uncompressed | dcraw fails and LibRaw 0.22.2 decodes it wrongly without an error; 12-bit lossless holds the same data |
| A setting value other than 0 or 1 in `0x2A2` | the bypass is off, the c list shows no value, and the c1 page opens with the cursor on On |
| Print date > Date counter | still reads `0x2A2` for its number format (`0x90044158`, `0x901DA676`): with the switch On and Print date set to Date counter, JPEG imprints use the second format **(inferred)** |
| A second reader of `+0x824` (`FUN_902481b4`) | never ran in stills, idle, playback or menus; probably live view or movie **(inferred)** |
| Black clamp (True Dark Current proper) | not changed; drafted only |
| A bit-depth record byte that differs from the setting | would stop recording in 14-bit RAW+FINE as stock does ([group G](#g-rawfine-guard)); no case known |
| Other cameras | this file is for D5300 C 1.03 only; one camera tested |

## 9. The two single-purpose recipes

Two older recipes force one compression mode for every photo. They have no menu and no bypass, they change no saved setting, and they cannot be combined with each other or with d5300-patch (all three use `0x9032A000`).

| Recipe | Result SHA-256 | State |
|---|---|---|
| [`patch/d5300_103_lossless.json`](../patch/d5300_103_lossless.json) | `ae44369e1ca92063abc56125c498ca9ad26cbfcadb07c293ce5cdb69c622e170` | works on the test camera: live view, JPEG, 12- and 14-bit RAW, Retouch, burst estimate **(cam)** |
| [`patch/d5300_103_uncompressed.json`](../patch/d5300_103_uncompressed.json) | `3db6a791bf94d5af5b5a68e0f9fe274adde6ae6e4b40a15538ec6dbab741cca8` | works on the test camera; 12-bit files fail in dcraw and LibRaw |

| Address | Block offset | Stock | Lossless | Uncompressed | Purpose |
|---|---|---|---|---|---|
| `0x902A291E` | `0x28291E` | `d9f81808` | `87f06ffb` | same | capture: `ldr.w r0,[r9,#0x818]` → `bl 0x9032a000` |
| `0x9032A000` | `0x30A000` | 8 × `00` | `0120c9f818087047` | `0020c9f818087047` | `movs r0,#1` (or `#0`); `str.w r0,[r9,#0x818]`; `bx lr` |
| `0x900DF6A0` | `0xBF6A0` | `20b1` | `06e0` | `04e0` | burst estimate: lossless (row 3) or uncompressed (row 1) |
| `0x9031B17A` | `0x2FB17A` | `34d0` | `34e0` | same | NEF made from an existing still: lossless branch; not needed for shooting |
| `0x915DF4A0` | `0x15BF4A0` | `af3b` | `2a5e` | `018f` | block checksum |

The stub writes the value back because the same function reads `+0x818` again to size the buffer and choose the file template. It changes only r0 and the flags, neither needed afterwards. The pixel-defect stage reads `+0x818` before the hook, so the Fpc job still runs on these files (two edge columns). Files were checked by their data, not by their tags: only the matching Huffman table decodes them, no brightness level is missing, and `nefdec`, dcraw and LibRaw agree on every pixel of the lossless files **(photo)**. **14-bit RAW+FINE size L is expected to stop recording** with either recipe, for the reason in [group G](#g-rawfine-guard) **(emulated; not tried)**.
