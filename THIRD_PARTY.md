# Third-party material

| What | How it is used here | Licence |
|---|---|---|
| [Nikon-Expeed-4-and-5-firmware-tool](https://github.com/LuoStickmin/Nikon-Expeed-4-and-5-firmware-tool) | Submodule at `third_party/expeed-firmware-tool`, needed only to decode or re-encode the firmware file. `tools/nikon_pkg.py` reads its cipher tables (`key_all.json`). The tables are not copied into this repository. `patcher/` does not need them. | GPL-3.0 |
| [dcraw](https://www.dechifro.org/dcraw/) by Dave Coffin | `tools/nefdec.c` and `tools/hufftables.py` contain the NEF Huffman tables published in dcraw, and `nefdec.c` follows its difference decoding. The `dcraw` command is an optional dependency of `tools/nefstats.py`. | Free to use and redistribute under the terms in dcraw.c |
| [QEMU](https://www.qemu.org/) 9.1.0 | Dependency, not included. `qemu/build.sh` copies the files in `qemu/` into its source tree and builds them there; they use QEMU's own device models. | GPL-2.0, most files "or later"; the files in `qemu/` are GPL-2.0-or-later |
| [Ghidra](https://github.com/NationalSecurityAgency/ghidra) 12.2 | Dependency, not included. `ghidra/` holds scripts and names for it. | Apache-2.0 |
| [Unicorn](https://www.unicorn-engine.org/) | Python dependency, not included: `tools/emu.py`, `emu_checks.py`, `ic_checks.py`, `guiemu.py` | GPL-2.0 |
| [Capstone](https://www.capstone-engine.org/) | Python dependency, not included: `tools/emu.py` | BSD-3-Clause |
| [rawpy](https://github.com/letmaik/rawpy) with [LibRaw](https://www.libraw.org/) | Python dependency, not included: `tools/rawcheck.py`, `nefcorr.py`, `nefrings.py` | rawpy MIT; LibRaw LGPL-2.1 or CDDL-1.0 |
| [NumPy](https://numpy.org/), [PyUSB](https://github.com/pyusb/pyusb) | Python dependencies, not included | BSD-3-Clause |
| [OpenVG 1.1 specification](https://registry.khronos.org/OpenVG/) (Khronos) | `tools/openvg.py` implements the part the firmware uses, written from the public text. | No code copied |
| [nikon-firmware-tools](https://github.com/simeonpilgrim/nikon-firmware-tools) (NikonHacker) | Linked only: the community D5100 patches and firmware notes that started this work, and its disassembler for the older Fujitsu FR and TX19A processors. Nothing here depends on it. | No project licence stated. Ask its authors before reusing its code |
| [Mark Shelley's pages on Nikon's concentric rings](https://www.markshelley.co.uk/Astronomy/NikonConcentricRings/nikon_hardcoded_correction.html) | Linked only: the analysis of the rings from photos that `docs/pipeline.md` builds on. | - |
| [nikon-z-astro-firmware](https://github.com/sedirk/nikon-z-astro-firmware) | Linked only: an earlier attempt at the same goal on the Nikon Z6. None of its code is used. | - |
| [qemu-expeed](https://github.com/abaeyens/qemu-expeed) | Linked only: its structure (one model per device, a scripted link to the second processor) was the model for `qemu/`. None of its code is in this repository. | GPL-2.0-or-later |

`tools/nikon_pkg.py` was written for this project. An earlier version was a port of NikonHacker's `Package.cs`, so its author had
read that code; this version shares the file format facts, not the code.

Nikon's firmware, and anything decoded or decompiled from it, is Nikon's and is not distributed here. Patch recipes contain only the
few bytes that change, with the stock bytes they replace so that a wrong file is refused. Nikon, EXPEED and camera names are
trademarks of their owners; this project is not affiliated with Nikon.
