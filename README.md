# d5300-patch

**Disclaimer. Everything in this repository was done by AI, by the models Claude Opus 5.5 and Claude Fable 5.2.**

A firmware patch for the Nikon D5300 (firmware C 1.03) for astrophotography and anyone who wants RAW files closer to what the sensor measured, together with a record of what was decoded from the firmware and how.

**Unofficial and unsupported by Nikon. Flashing modified firmware can permanently disable a camera, and no recovery is known for a D5300 that does not start.** The patch has been tested on one camera. Read [docs/risk.md](docs/risk.md) first.

## What the patch does

| In the camera | What you get |
|---|---|
| Shooting menu > NEF (RAW) recording > RIGHT | a choice of **Lossy compressed, Lossless or Uncompressed**. Stock offers lossy only |
| Custom Setting menu > c1 **Bypass RAW corrections** | **Off**: stock processing. **On**: the camera stops altering RAW data in the ways below |

With the switch On:

| Stock behaviour | With the patch |
|---|---|
| Star eater: from 1/4 s, pixels that stand out from their neighbours are pulled back | off |
| About 2,000 listed bad pixels are overwritten with neighbours | untouched |
| Nothing below code 592 is recorded, with black at 600 | the floor moves to 372; the test darks hold values down to 382 |
| Colour-shading correction and near-unity gains are rounded to whole numbers, which makes concentric rings in stacked images | neutral, with no rings found in the test flats (f/8, f/3.5, and a lens without contacts) |
| Dark level held at 600 for long exposures | dark current stays in the file, as with the "True Dark Current" patches for older bodies |

The same flat frame from the test camera, switch Off and On:

![Rings with the switch off, none with it on](docs/img/rings-patch.png)

The patch changes 359 bytes of the firmware. It adds 264 bytes of new code and otherwise selects code and values that Nikon left in the firmware. [docs/patch.md](docs/patch.md) lists every byte, why it is safe, the camera test results and the known limits.

## Patch your own firmware

The repository contains no Nikon firmware. You supply your own copy of `D5300_0103.bin` (C 1.03) from Nikon's support site; the patcher checks that it is genuine, changes it, and checks the result.

The [latest release](https://github.com/cskx097986/nikon-d5300-firmware-patch/releases/latest) is one zip with only the patcher and the two documents to read first. The same files are in this repository.

**In a browser.** Open [`patcher/index.html`](patcher/index.html) from a download of this repository. It works on Windows, macOS and Linux, needs nothing installed, and the file never leaves your computer.

**From a terminal.** This needs only Python 3:

```bash
python3 patcher/patch.py D5300_0103.bin
```

The script writes `patched/D5300_0103.bin`; the page saves through the browser. Both give a file with SHA-256 `9c6840230bba97f44607d11ae2cc324d65778ba08084652d60c3724787e9233a`, and both can turn a patched file back into the stock one. Copy the file to the top folder of a card formatted in the camera and use Setup menu > Firmware version > Update, with a fully charged battery. The file on the card must be named exactly `D5300_0103.bin`. If your browser saved it as `D5300_0103 (1).bin`, rename it. Flashing the original file returns the camera to stock.

While the patch is installed, set c1 Off and the compression to Lossy before any service or before going back to stock. Keep long-exposure noise reduction off for astro frames, and take dark and flat frames with the same switch position as the lights.

## What is documented here

| Document | Content |
|---|---|
| [docs/pipeline.md](docs/pipeline.md) | **start here**: every step the camera applies to a RAW frame, with formulas and figures from real frames, and how to look for the same steps in other cameras |
| [docs/patch.md](docs/patch.md) | the patch byte by byte against stock, its design, the evidence and the camera tests |
| [docs/firmware.md](docs/firmware.md) | what was decoded: file format, memory map, settings, menus, the capture path, the image hardware's settings, the calibration table, the DSP program |
| [docs/method.md](docs/method.md) | how it was found, the mistakes, and the dead ends |
| [docs/emulation.md](docs/emulation.md) | running Nikon's code on a PC: single functions, the menus, and the whole firmware taking a photo in QEMU |
| [docs/risk.md](docs/risk.md) | what could go wrong, and the rules while the patch is installed |

## Tools

| Folder | Content |
|---|---|
| `patcher/` | the patcher: a web page and a script. It needs no key, because the patch is stored as byte differences of the encrypted file |
| `patch/` | the patch as a readable recipe of decrypted bytes (`d5300-patch.json`, `BYTES.txt`), and two earlier single-purpose recipes |
| `tools/` | decode, patch and compare firmware packages; check NEF files (`rawcheck.py`, `nefcheck.py`); search the firmware; drive the emulators. Each prints help with `-h` |
| `qemu/` | a QEMU machine for the D5300 |
| `ghidra/` | import and query scripts, and names for known addresses |
| `.claude/skills/` | guidance for AI coding agents working in this repository |

To work with the firmware itself, put your `D5300_0103.bin` in `firmware/` and run:

```bash
git submodule update --init
```

```bash
./setup.sh
```

`setup.sh` checks the file, decodes it into the ignored `work/` folder, and reports which optional pieces are missing. It installs nothing. The decryption key comes from a third-party project ([THIRD_PARTY.md](THIRD_PARTY.md)), which the submodule fetches; without git, download that project and set `NIKON_KEYS=/path/to/key_all.json`. The patcher does not need it.

To check your own photos against what the patch should produce (14-bit lossless or uncompressed files):

```bash
python3 -m venv work/venv && work/venv/bin/pip install -r requirements.txt
```

```bash
work/venv/bin/python tools/rawcheck.py --expect patch FILE.NEF
```

This needs `exiftool`.

## Scope and limits

- Firmware C 1.03 only. Every address here is for that file.
- Tested on one camera at ISO 200 and 800, with one zoom lens and with a lens without contacts. Not tested: ISO 2500 and above, lenses faster than f/2, interval timer, bracketing, HDR, multiple exposure, in-camera RAW processing and image overlay.
- The camera's own red and blue gains are left in on purpose, because they make no rings and can be undone exactly.
- The menu labels are English only, and the original function of c1 (shutter-release button AE-L) can no longer be changed while the patch is installed.

## Credits and licence

This project builds on the work of others: Mark Shelley's analysis of Nikon's concentric rings, the NikonHacker project, the Expeed firmware tool, and the Z6 astro firmware project. See [THIRD_PARTY.md](THIRD_PARTY.md). Code in this repository is under the GPL-3.0 ([LICENSE](LICENSE)), except the files in `qemu/`, which are GPL-2.0-or-later like QEMU itself. Nikon and D5300 are trademarks of Nikon Corporation; this project is not affiliated with Nikon.
