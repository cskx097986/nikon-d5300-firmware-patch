# d5300-patch

**Disclaimer. Everything in this download and in the full repository was done by AI, by the models Claude Opus 5.5 and Claude Fable 5.2.**

A firmware patch for the Nikon D5300, firmware C 1.03. This download holds only what you need to patch your own firmware file. The research, the emulators and the other tools are in the full repository.

**Unofficial and unsupported by Nikon. Flashing modified firmware can permanently disable a camera, and no recovery is known for a D5300 that does not start.** The patch has been tested on one camera. Read `docs/risk.txt` and `docs/patch.txt` first.

## What the patch adds

| In the camera | What you get |
|---|---|
| Shooting menu > NEF (RAW) recording > RIGHT | a choice of **Lossy compressed, Lossless or Uncompressed**. Stock offers lossy only |
| Custom Setting menu > c1 **Bypass RAW corrections** | **Off**: stock processing. **On**: the camera stops altering RAW data in the ways that `docs/patch.txt` lists |

## What is in this download

| File | Purpose |
|---|---|
| `patcher/index.html` | the patcher as a web page. It needs nothing installed |
| `patcher/patch.py` | the patcher as a script. It needs only Python 3 |
| `patcher/d5300-patch.delta.json` | the patch, which `patch.py` reads. The page has its own copy built in |
| `docs/patch.txt` | every byte the patch changes, why each is safe, the camera tests and the known limits |
| `docs/risk.txt` | what could go wrong, and the rules while the patch is installed |
| `LICENSE.txt` | the licence |

Some links in the two documents point to files that are only in the full repository.

## Patch your own firmware

This download contains no Nikon firmware. You supply your own copy of `D5300_0103.bin` (C 1.03) from Nikon's support site. The patcher checks that it is genuine, changes it, and checks the result. The genuine file has SHA-256 `59c893dfb15e79a8fd10507ac2aa84ffde6c6f0fea51d6a12d12e588c3d7ecff`.

**In a browser.** Open `patcher/index.html`. It works on Windows, macOS and Linux, and the file never leaves your computer.

**From a terminal.** Run this in the folder of this README:

```bash
python3 patcher/patch.py D5300_0103.bin
```

The script writes `patched/D5300_0103.bin`, and the page saves through the browser. Both give a file with SHA-256 `9c6840230bba97f44607d11ae2cc324d65778ba08084652d60c3724787e9233a`. Keep the patched file apart from your original, because both have the same name.

## Install

Copy the patched file to the top folder of a card formatted in the camera and use Setup menu > Firmware version > Update, with a fully charged battery. Do not interrupt the update. The file on the card must be named exactly `D5300_0103.bin`. If your browser saved it as `D5300_0103 (1).bin`, rename it. Keep the stock file and a charged battery at hand.

After the first start, follow the checks in `docs/patch.txt`, section 3. If the shooting display does not appear or Setup > Firmware version does not open, flash the stock file at once.

## Rules while the patch is installed

- Set c1 Off and the compression to Lossy before any service, service software, pixel mapping or return to stock.
- Keep long-exposure noise reduction off for night-sky frames. With it the star eater runs even with the switch On.
- Take darks and flats with the same switch position as the lights.

`docs/patch.txt`, section 3, gives the reason for each rule.

## Revert

Set c1 Off and the compression to Lossy, then flash the stock file the same way. If you no longer have the stock file, both patchers can turn a patched file back into it:

```bash
python3 patcher/patch.py --revert patched/D5300_0103.bin
```

The script writes `stock/D5300_0103.bin`.
