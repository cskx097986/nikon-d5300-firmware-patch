# How it was found

A short account of the method, for readers who want to do the same on another camera. What was found is in [firmware.md](firmware.md); what the patch changes is in [patch.md](patch.md).

How each statement in this repository is known is marked where it matters: **(photo)** measured in NEF files, **(cam)** read from the test camera's memory or reported by its owner, **(emulated)** Nikon's code run on a PC, **(table)** the calibration table inside the firmware file, **(inferred)**. No mark means it was read from the code or the bytes.

## Principles that held up

1. **Start from a known success.** The community patches for the D5100 showed that lossless code can sit unused in a body that only offers lossy.
2. **Select code Nikon left in before writing new code.** The lossless and uncompressed writers, the unused floor value 372 and the "do nothing" settings of the image hardware were all already there.
3. **Follow evidence that is hard to fake.** A table of fixed numbers is evidence; a function's name or position is a hint.
4. **Compare with a related camera.** The D7200 offers lossless in its menu, so its code shows what the values mean.
5. **Change as little as possible, one thing per test,** and compare the result with stock byte by byte.
6. **Treat the camera and the photos as the final test.** Twice a change that was right on paper was wrong on the camera.
7. **Check files without trusting their labels.** A tag says what the firmware meant to write.

## The steps

| Step | What was done | Tool |
|---|---|---|
| Open the package | The file is XOR-scrambled and each block ends in a CRC-16. The decoder was trusted once it rebuilt both community-patched D5100 files byte for byte | `tools/nikon_pkg.py` |
| Load it | Block 1 is ARM Thumb-2 at `0x90020000`; block 0 is MIPS. Automatic analysis misses code reached only through tables, so byte-level searches are the cross-check | `ghidra/`, `tools/callers.py`, `tools/findpat.py`, `tools/fieldscan.py` |
| Find the RAW encoder | Nikon's Huffman tables are public through dcraw. The firmware stores them as code lengths, so they were searched for in that form. The code that uses them is the encoder | `tools/hufftables.py` |
| Find who chooses the mode | C++ class names left by the compiler lead from the encoder to the capture step and to one read of a per-photo record | `tools/rtti.py` |
| Find where the record gets its value | No instruction stores it. A block copy fills it from a camera setting. Searches for single stores had missed it | emulation, `tools/emu_checks.py` |
| Read the menus | Menu text is a bank of character indices; pages and lists are tables | `tools/strbank.py`, `tools/guilists.py`, `tools/guiemu.py` |
| Measure what the camera does to pixels | Darks, flats and ordinary frames: empty codes give gains, the lowest code gives the floor, outlier counts give the star eater, doubled codes along curves give the rings | `tools/rawcheck.py`, `tools/nefrings.py` |
| Find those steps in the firmware | The routine that programs the image hardware before each exposure was run on a PC with a table whose entries hold their own offsets, which shows which table row feeds which hardware setting | emulation, `tools/ic_checks.py` |
| Check a change before flashing | Nikon's own functions run with the patched bytes, then the whole firmware takes a photo in QEMU | [emulation.md](emulation.md) |
| Check on the camera | Pairs of frames with the switch off and on | `tools/rawcheck.py --expect stock`, `--expect patch` |

## Mistakes worth knowing

**The right-looking function in the wrong class.** One function contained exactly "if the setting is 1, lossless, else lossy". Patching it changed nothing, and photos stayed lossy. Its class makes a new picture from an existing one in the Retouch menu. Check the class name before patching, not after.

**A patch that passed every emulated test and failed on the camera.** The first build with the RAW switch set each colour-shading constant to a neutral value and left the neighbouring setting alone. On the camera, pictures at f/5.6 and wider came out violet. The constant is a 17-bit signed number and its sign bit is stored in that neighbouring setting; Nikon's value there is negative at wide apertures, so "0" was read as −4. The emulator could not show it, because its model of the image hardware had been written from the same misreading. Two rules follow:

- A neutral value is only safe if it is a state the manufacturer's own code also loads.
- Emulation shows what the firmware writes. Only a photograph shows what the hardware does with it.

**Editing a pass the camera repeats.** An earlier project for the Nikon Z6 changed a set-up pass that the camera programs again before read-out, and its rings were unchanged in independent tests. Before changing a hardware setting, prove that the place you edit is the last one to write it. On the D5300 that is the set-up routine just before the exposure; read-out writes none of the image settings **(emulated)**.

**Converters agreeing with each other.** dcraw, LibRaw and the decoder here share ancestry, so their agreement is weaker evidence than it looks. LibRaw opens 12-bit uncompressed files from this camera without an error and returns wrong pixels.

## Dead ends

- Huffman tables as published, tone curves and frame sizes as search keys: none is stored in that form.
- Menu text as ASCII, UTF-16 or compressed data.
- A hidden compression menu: there is none. The icon that suggests one belongs to the playback screen.
- A single hidden switch that turns off all RAW processing: none was found. The camera's in-camera RAW development comes closest, and works only on data from memory.
- Moving a menu page's tables to free space to add rows: the camera froze when the page was opened. The released patch adds no menu page and moves no table.
- Searching only for single store instructions: it misses block copies.

## What is still open

See the end of [firmware.md](firmware.md) and of [pipeline.md](pipeline.md): the two extra mode bits of stills, the exact meaning of some fields of the colour-shading settings, why the measured colour cross terms are larger than the table's constants, and everything on hardware above ISO 2000 with the patch.
