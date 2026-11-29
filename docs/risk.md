# Could the patch stop a camera from starting?

How each fact is known: **(cam)** the test camera or its owner's report, **(emulated)** Nikon's code run in Unicorn or QEMU, **(inferred)**; no tag means read from the code. Addresses are in [firmware.md](firmware.md) and the patch is in [patch.md](patch.md).

## Short answer

No path was found by which d5300-patch stops the camera from starting or from reaching Setup > Firmware version, and it has started normally on the test camera **(cam)**. The risk is **not zero and cannot be put at zero**, because the emulators only model the hardware and block 0, and code reading misses reads through computed addresses. **If the main firmware starts but crashes before its menus work, no recovery that an owner can perform is known.** The flash itself (power loss, a bad card) is a risk with every update.

## What a brick would need

An update replaces block 0 (the second processor) and block 1 (the main firmware). A permanent failure needs the main firmware to fail before its menus work **and** no way to reflash. So two questions matter: does an edit run or get read before the menus work, and can a saved value stop the next start? The loader decides what happens after a failure.

## The loader

- A separate loader, "DSC BootROM Ver 0.05", occupies flash `0x90000000`–`0x9001FFFF`, the 128 KB below the main image **(cam: read over USB)**. The update file contains no block for it, so no update changes it. While the main firmware runs, its page tables mark `0x90000000`–`0x91FFFFFF` read-only.
- At reset (`0x90000048`) it starts the main firmware at once if **both** hold **(emulated)**: bit 2 of `[0xA340A010]` is set (GPIO port 9, pin 2), and the first word of the main firmware (`0x90020000`) is neither 0 nor 0xFFFFFFFF. **It checks nothing else: no checksum, no version.**
- Otherwise (`FUN_90000450`) it mounts the SD card (SDXC over 32 GB is refused), looks for a file named `SAPP????.BIN` (12 characters, upper case) **(emulated)**, loads it to RAM at `0x10000000` and runs it from `0x3C`. No signature or checksum test and no flash erase or program code were found in that path. Without such a file, the main firmware starts if its first word is not blank; if it is blank, the loader stops in an endless loop.

| Failure | What the loader does |
|---|---|
| Main firmware starts but crashes | starts it again; nothing on the card is looked at unless the pin reads low |
| Update interrupted with the first word erased | looks for `SAPP????.BIN`; without one, endless loop |
| A wrong byte elsewhere | not noticed; the main firmware runs |

The pin is most likely a factory or service contact **(inferred)**, because the main firmware's own pin-read routine (`FUN_9003e012`) is called for port 9 pins 0, 1 and 6, never 2. Other ways of reading it were not excluded. **No `SAPP` file is available to owners**, and writing one has not been attempted. Nikon's advice for a failed update is service; no public recovery procedure for this model was found. For comparison, the D5100's loader (also 128 KB) has an SD-card driver, FAT, file search and flash programming routines in NikonHacker's annotations.

## Why the patch's edits are considered low risk

| Edit group ([patch.md](patch.md#4-the-edits)) | Read or run | When | If it were wrong |
|---|---|---|---|
| Compression menu: capture copy record `0x91298438` | one getter, for the group object built in `FUN_902084dc` | when a photo's record is made; that function had not run in a dump of the idle camera **(cam)** | fault when taking a photo |
| Compression menu: event operand, list binding, key and navigation rows, title, strings | the menu code for page 89 and the two bit-depth rows | when those are shown or pressed | fault in that page, wrong text |
| RAW+FINE guard: call at `0x902087E4`, code at `0x9032A000` | the end of `FUN_902084dc` | when a photo's record is made; not during start-up or at the idle display **(emulated, breakpoints from reset)** | fault or wrong quality at the photo |
| RAW+FINE guard: condition at `0x9032A040`, its pointer and three row flags | the condition runner, for rows that carry condition 0x61 | when a quality chooser is drawn **(emulated)** | fault in the Image quality menu or the information display |
| Switch: c1 operand, list binding, title | c1's page | when shown or pressed | fault in that page |
| Switch: continuation at `0x9032A070`, stub at `0x9032A100`, hook at `0x901F16D0` | the end of the record builder; `FUN_901f16aa` before each still exposure | at a photo only | Err or a frozen release, wrong pixels |

- Each data edit replaces a valid value with another of the same kind; nothing is moved, resized or pointed elsewhere except the two calls and the condition pointer.
- **The code sits in zero padding** (`0x9032A000`–`0x9032A193`) between the reset code (`0x90327C04`) and the page tables (`0x9032C000`). It was zero in stock and nothing branches or points into it. The two stock calls it takes over went to an empty routine (`0x900E4EA6`, `bx lr`) and to the front-end hand-over (`0x90030E9C`); the new code ends by jumping to the same targets and keeps every register the callers use **(emulated)**.
- **Three edits lie in data that start-up copies to RAM** (the condition pointer `0x915BA320` and the flags `0x91590C5B`, `0x91597E3B`). The copy is a plain block copy; menus are the only readers found **(emulated)**.
- All 0x563 menu elements and 28 keys (38,612 combinations) were run through the real key dispatcher, and only RIGHT on the two bit-depth rows differs from stock. The screens that lead to the firmware update are among the rest **(emulated)**.
- Cold starts in QEMU of the built image, on an erased flash and on a copy of the test camera's settings flash, reached the idle display every time; no new routine ran during boot, idle, playback, the information display or the menus **(emulated)**.
- On the test camera the patch and an earlier build with the same menu and guard edits installed and started normally **(cam)**.

### Saved values

The patch writes two saved settings, which survive reflashing. This is the one new kind of risk compared with patches that save nothing.

- **0xBE (compression)**: the page can store only 0, 1 or 2, and the setter refuses other values **(emulated)**. Changing it runs no instruction that changing the bit depth does not **(emulated)**. Its readers outside photos, the burst and remaining-shots estimates, ran without failure for every mode, depth, quality and size **(emulated)**.
- **0x2A2 (switch)**: its descriptor allows 0–2, and it has no observers. Only the value 1 enables the bypass; the patch reads it only at a photo.
- Saved values are not range-checked when loaded: 3, 0xFF, 0xFFFFFFFF and 0x80000000 in 0xBE, and 2, 3, 0xFFFFFFFF, 0x80000001, 0x101 in 0x2A2, were loaded as they are, and the firmware still started **(emulated)**.
- Stock firmware on a settings flash saved by the patch (switch On, lossless) boots and takes a normal photo **(emulated)**. Stock ignores 0xBE for capture but not for its burst and remaining-shots estimates and Image overlay, hence the rule below.
- The record is written at block 0's shutdown request to two flash copies (`0x91CA0000`, `0x91CC0000`). Pulling the battery instead of switching off probably loses the latest choice **(inferred)**.

### Service functions

With the switch On, a pixel-mapping exposure (record `+0x1A`) is ignored by the PixelDefects stage: no measurement, no write to the calibration flash, and no "done" message, so a service run would probably hang **(inferred)**. Because both parts of the bypass follow one setting, no state exists in which the measurement runs on a changed front end and stores the result. What makes block 0 request a pixel-mapping exposure is not known; nothing suggests that normal use does.

## Rules

- **Set c1 Off and the compression to Lossy before any service, service software, pixel mapping or return to stock.**
- **Keep long-exposure noise reduction off** for night-sky frames. With it the star eater runs even with the switch On.
- **Darks must match the lights**: the same switch position, exposure time, ISO and temperature. With the switch On, dark current stays in the file from 1/4 s.
- Flash with a full battery, from a good card, without interruption. Keep the stock file at hand. Flash stock at once if the shooting display does not appear or Setup > Firmware version does not open.
- Do not send USB operations other than the documented read sequence ([firmware.md](firmware.md#13-usb-ptp)).

## Not covered

- Whether an interrupted update leaves the first word blank. The order in which the updater erases and writes was not traced, and neither was whether a corrupt file is refused before writing.
- The boot was emulated only with modelled hardware and a scripted block 0. Emulated operating-system calls always succeed.
- One camera, one firmware version, one language (English).
