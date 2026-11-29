# Emulation

The firmware was run on a PC at three levels: single functions in Unicorn, the menus from a RAM image in Unicorn, and the whole
firmware in a QEMU machine that starts, shows its menus and takes a photo. This page says what each needs, how to run it, and what
it can and cannot show. Evidence tags: **(emulated)** a result of these tools, **(cam)** read from a camera's memory, **(photo)**
measured in photos; untagged statements come from reading the code.

| Level | Tool | Needs, besides the decoded firmware from `./setup.sh` |
|---|---|---|
| 1. One function | `tools/emu.py` | Unicorn and Capstone |
| 2. Menus and settings logic from a RAM image | `tools/guiemu.py`, `tools/emu_checks.py`, `tools/ic_checks.py` | Unicorn, NumPy, and **RAM dumps of your own camera**, except `emu_checks.py stock labels recipes` |
| 3. The whole firmware | `qemu/`, `tools/qemugui.py`, `tools/shoot.py`, `tools/setsweep.py` | QEMU 9.1.0 built with `qemu/build.sh`; NumPy for pictures. **No camera data**; a dump only makes it more like your camera |

The Python packages are in [requirements.txt](../requirements.txt) (`python3 -m venv work/venv && work/venv/bin/pip install -r requirements.txt`).
Everything below was run from the repository root on x86-64 Linux; outputs go to `work/`, which git ignores.

## 1. One function in Unicorn
`tools/emu.py` maps block 1 read-only at `0x90020000` and RAM at `0x10000000` with the copies start-up makes (`work/D5300/ramcode.bin`),
puts up to four arguments in r0–r3 and runs to the return. An odd address runs as Thumb.

```bash
work/venv/bin/python tools/emu.py 0x90220aaf 2
```
```
returned: r0=0x8799 (34713), r1=0x0, 6 instructions
```
That is the TIFF compression of a compressed NEF; argument 0 returns 1 (uncompressed). `--trace` lists each instruction, `--mem` and
`--reg` set inputs, `--show` prints memory, `--file` runs a patched block. Peripherals, the operating system and live RAM are absent, so
a stop on an unmapped address usually means missing state, not a fault in the function.

## 2. Menus and settings from a RAM image
The firmware's own GUI code runs in Unicorn on a RAM dump; `tools/openvg.py`, written from the public OpenVG 1.1 specification,
draws what the code asks for. Locks, mailboxes and alarms of the T-Kernel operating system are emulated well enough for the menu
controller and the GUI task to take turns, so `--keys` presses buttons through the real application.

With a dump read while the NEF (RAW) recording page was open (`work/ram/ram_nefmenu.bin`, see [below](#reading-your-own-camera)):
```bash
work/venv/bin/python tools/guiemu.py --dump ram_nefmenu --edits patch/d5300-patch.json --keys right,up,ok --settings 0xBD,0xBE --steps -o work/gui.png
```
```
right: CMENUSharedView, window 0x59, page 91 0xbd=1 0xbe=2
up: CMENUSharedView, window 0x59, page 91 0xbd=1 0xbe=2
ok: CMENUSharedView, window 0x34e, page 862 0xbd=1 0xbe=1
```
RIGHT opens the compression page (an existing page that the patch reuses), UP and OK choose Lossless (setting 0xBE = 1), and the view returns to the NEF
page; `--steps` writes a picture after each key. `--edits` applies a recipe in emulated memory only, after checking its stock bytes; an
edit in data that start-up copies to RAM is made in the dump's copy too. `--window 0x34E` opens a window directly; `--survey` opens a
range. Of the 1,012 windows, 689 drew pictures or text when opened from a menu dump **(emulated)**. They were **not compared** pixel by
pixel with the camera's screen.

`tools/emu_checks.py` runs the checks of the compression menu (the edits are in `tools/edits/`). Three of them need no dump:

```bash
work/venv/bin/python tools/emu_checks.py stock labels recipes
```
```
... ok   d5300-patch: bytes of these edits that it does not change the same way: ['0x9032a026', '0x9032a027', '0x9032a028', '0x9032a029']
       d5300-patch changes 359 bytes; 201 belong to its switch for the RAW corrections
all passed
```
The other checks (`fill`, `group7`, `event`, `keys`, `cost`, `pool`, `guard`, `grey` and more) run the firmware's functions on
`work/ram/ram_idle.bin` and `ram_nefmenu.bin`. `tools/ic_checks.py` checks the RAW corrections (the filter gate, the front-end loaders,
the default calibration table) on `ram_shot1.bin`. `--ram DIR` points elsewhere; without the dumps they stop and say which one is missing.

## 3. The whole firmware in QEMU
`qemu/d5300.c` is a QEMU machine: two Cortex-A9 cores with their interrupt controller at `0xAE000000`, 512 MB of RAM, NOR flash,
timers, GPIO (PL061), serial ports (PL022), the SD host, a DMA controller (PL330), display timing, the JPEG, warp and colour units as
far as playback uses them, the sensor's front end, the RAW compressor, and the serial link to block 0, the second processor, which is a
script. The graphics processor only reports its jobs as done; with `tools/qemugui.py` the OpenVG calls are trapped and drawn by
`openvg.py`. Every other register is plain storage. The machine holds no firmware.

**Build.** The machine is written against upstream QEMU **9.1.0** (release tarball `qemu-9.1.0.tar.xz` from
[download.qemu.org](https://download.qemu.org/), git tag `v9.1.0`, commit `fd1952d814da738ed107e05583b3e02ac11e88ff`); other versions
are untested. It needs gcc, meson, ninja, Python 3, and the glib, zlib and libfdt development headers.
```bash
mkdir -p $QEMU_DIR/src && tar -xJf qemu-9.1.0.tar.xz -C $QEMU_DIR/src && qemu/build.sh $QEMU_DIR
```
The result is `$QEMU_DIR/build/qemu-system-arm`. Headers unpacked from distribution packages into `$QEMU_DIR/sysroot` and meson in
`$QEMU_DIR/tools` are used if present, so nothing has to be installed system-wide. A run uses 512 MB in `/dev/shm`.

**Start and menus**, with block 0's minimal messages (`none` needs no camera) and four key presses:
```bash
python3 tools/krlink.py none --script > work/link.txt
python3 tools/krlink.py none --keys menu,down,play,in 6000 3000 >> work/link.txt
work/venv/bin/python tools/qemugui.py --qemu $QEMU_DIR --link work/link.txt --shots 8,11,14 --seconds 17 -o work/qemu.png
```
```
wrote work/qemu-8.png from 0x2fa62c00, window 0x68 state 0x20001
...
13902 graphics calls, 12 buffer swaps
```
`work/qemu-8.png` shows the Playback menu. T-Kernel starts on both cores and creates the 174 tasks of an idle camera; `tools/tasks.py`
compares a `pmemsave 0x10000000 0x3d80000 FILE` of QEMU with a camera dump: 172 match **(emulated, live)**. Settings survive a restart with
`nor=FILE`; the SD card mounts, formats and plays back photos.

**A photo.** Make a card image once, then let the firmware take a photo; `tools/shoot.py` plays block 0's part of the shutter release
and prints what touches the RAW frame:
```bash
truncate -s 1G work/card.img && echo '8192,,6' | sfdisk -q work/card.img && mkfs.fat -F 16 --offset 8192 work/card.img 1044480
python3 tools/shoot.py --qemu $QEMU_DIR --card work/card.img --shutter 1/4 --iso 800 -o work/photo.NEF
python3 tools/shoot.py --qemu $QEMU_DIR --card work/card.img --shutter 1/4 --iso 800 --edits patch/d5300-patch.json --set 0x2A2=1 --set 0xBE=1 -o work/photo-patch.NEF
```
Stock (about 45 s each) prints `GAIN 100c 1000 ff3 1000 ... floor 1ffe`, then the star eater's 28 slices (`STAR`), then an uncompressed
copy. With d5300-patch, switch On (setting 0x2A2 = 1) and Lossless chosen (0xBE = 1): `GAIN 1000 1000 1000 1000 ... floor 1fc7`, no star
eater job, `RAW input is the frame, unchanged`, and a lossless NEF that `tools/nefcheck.py` decodes with the 14-bit lossless table and
no value out of range **(emulated)**. Without `--start` (a script from a camera dump) the picture is a pattern, RAW is uncompressed on
stock, and the file's shooting data are not the photo's. Use the NEFs for their structure, not with `rawcheck.py`.

`--sensor FILE` supplies the picture (6016 × 4016 words of 16 bits), `--nr` adds long-exposure noise reduction, `--lists` a flash with
made-up lists of bad pixels, `--log` keeps every write to the image units for `tools/capcheck.py trace`, and `tools/setsweep.py` takes one
photo for each value of each setting and reports what changes in the RAW path.

### What the image front end models, and what it does not
The firmware programs the sensor's front end for every photo; the machine stores those registers and applies a **model** to the
frame: the per-colour gains, then the floor, then the black level, and the star eater by the rule measured in photos (with M and m the largest
and smallest same-colour neighbours, a pixel above 2M − m becomes M, and one below 2m − M becomes m). The model was written from the project's
reading of the registers and from photos. The RAW compressor is exact: seven camera NEFs, decoded and compressed again by its rules, come
out bit for bit (`tools/capcheck.py encode`) **(photo)**.

Not in the model: the six colour-shading curves and their shift words (`0xA0081B88`–`C8C`), the black clamp (`0xA0081810`–`870`), the block at `0xA008189C`, the enable word, the DSP's own program
(its jobs report done and change nothing), the JPEG's development (the embedded JPEGs are grey), exposure, white balance, live view and movies.

**The lesson.** The emulator shows what the firmware writes, in what order, and that it does not crash; it cannot show what the
hardware does with a value that its model does not cover. A faulty earlier build of the patch passed every emulated check and still
corrupted one green site on the camera. It left a bit of a colour-shading curve's register set, and that bit turned out to be the sign
of a constant. The model did not include that bit. Only photos found it. Treat emulated results as evidence about the code, never about the image.

## Reading your own camera
Levels 2 and 3 can use memory read from your own camera over USB with `tools/ptpread.py` (pyusb; on Linux stop gvfs or anything else that
claims the camera). It sends OpenSession, `0xFC01` (enter Nikon's service mode), `0xFE34` (read memory) and `0xFC02` (leave), and
nothing that writes memory or settings. Service mode is undocumented and changes the camera's state in RAM until it is left or the
camera is switched off.

```bash
mkdir -p work/ram && python3 tools/ptpread.py dump 0x10000000 0x3d80000 work/ram/ram_menu.bin --service
python3 tools/ptpread.py dump 0x91CA0000 0x360000 work/flash.bin --service
python3 tools/ptpread.py dump 0x90000000 0x20000 work/loader.bin --service
```
The first, with a menu open, is `ram_menu.bin` for `guiemu.py`; read it again with the NEF (RAW) recording page open (`ram_nefmenu`), when
idle (`ram_idle`), and right after a photo (`ram_shot1`) for the checks. The second is the settings flash for `rawcheck.py --flash`, and,
put at offset `0x1CA0000` of a 32 MB file of `0xFF` bytes, a `nor=` flash with your camera's settings and calibration. The third is the
boot loader, which `qemugui.py` uses from `work/loader.bin` if present. `krlink.py RAM.bin --script` turns a dump into block 0's real messages.

> **Warning.** Use only read operations. Never send another service operation to a camera. Several are known from the code only (for
> example `0xFC46`, which changes the compression setting) and none of them has been tried. Do not read the register ranges
> `0xA0000000`–`0xB0000000`, because a read of a unit without a clock can stop the camera. Dumps hold the camera's serial number and
> pictures, so keep them in `work/` and never commit or share them.

## Related work
These projects were read in November 2026 through their pages. Nothing was run, so these are their authors' claims.
- [qemu-expeed](https://github.com/abaeyens/qemu-expeed) (Z6II, EXPEED 6, QEMU 9.1.0): menus, live view, playback, cards; the template this machine followed.
- [z7-qemu](https://github.com/WonderLantern/z7-qemu) (Z7, EXPEED 6, QEMU 10.2.4): menus, live view.
- [D750-QEMU](https://github.com/LuoStickmin/D750-QEMU) (D750, EXPEED 4): stops early in start-up.
- [NikonHacker nikon-firmware-tools](https://github.com/simeonpilgrim/nikon-firmware-tools): an emulator for the older Fujitsu FR and TX19A cameras.

Z-series addresses, interrupt numbers and command formats do not carry over to the D5300.
