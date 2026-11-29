#!/usr/bin/env python3
"""Find direct BL/BLX calls to an address, by scanning every position (no disassembler needed).

  callers.py [--file F] ADDR [ADDR ...]

Covers Thumb-2 BL/BLX and ARM BL/BLX(imm). It is useful because Ghidra's auto-analysis misses some Thumb code in this image.
Expect a few false positives from data. Calls through registers and vtables are not found."""
import struct, sys
from fwlib import Image, take_option, usage

if __name__ == '__main__':
    a = sys.argv[1:]
    if '-h' in sys.argv or '--help' in sys.argv:
        usage(__doc__)
    img = Image(take_option(a, '--file'))
    if not a or '-h' in a or '--help' in a:
        usage(__doc__)
    d, B = img.data, img.base
    T = {int(x, 16) & ~1 for x in a}
    H = lambda i: struct.unpack_from('<H', d, i)[0]
    for i in range(0, len(d) - 4, 2):
        h1, h2 = H(i), H(i + 2)
        if (h1 & 0xF800) == 0xF000 and (h2 & 0xD000) in (0xD000, 0xC000):
            s, j1, j2 = (h1 >> 10) & 1, (h2 >> 13) & 1, (h2 >> 11) & 1
            off = (s << 24) | ((1 - (j1 ^ s)) << 23) | ((1 - (j2 ^ s)) << 22) | ((h1 & 0x3FF) << 12) | ((h2 & 0x7FF) << 1)
            if s:
                off -= 1 << 25
            t, blx = B + i + 4 + off, (h2 & 0xD000) == 0xC000
            if blx:
                t &= ~3
            if t in T:
                print(f'thumb {"blx" if blx else "bl"} at {B + i:#x} -> {t:#x}')
        if i % 4 == 0:
            w = struct.unpack_from('<I', d, i)[0]
            if (w >> 24) & 0xF == 0xB or (w >> 25) == 0x7D:
                imm = w & 0xFFFFFF
                if imm & 0x800000:
                    imm -= 1 << 24
                t = B + i + 8 + imm * 4
                if (w >> 25) == 0x7D:
                    t += ((w >> 24) & 1) * 2
                if t in T:
                    print(f'arm bl at {B + i:#x} -> {t:#x}')
