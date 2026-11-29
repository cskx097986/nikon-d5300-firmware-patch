#!/usr/bin/env python3
"""Find code that takes the address of, or stores to, a structure field at a given offset.

  fieldscan.py [--file F] OFFSET          e.g. fieldscan.py 0x818

Looks for Thumb-2 `add(w) rD,rN,#K` followed within 60 bytes by a store at [rD,#OFFSET-K], or K == OFFSET itself.
Not covered: direct `str [rN,#OFFSET]` (use findpat or Ghidra), ARM-mode code, register offsets, and block copies such
as memcpy. The last one matters, because on the D5300 the capture compression field is filled by a memcpy."""
import struct, sys
from fwlib import Image, take_option, usage


def modimm(i, imm3, imm8):
    v = (i << 11) | (imm3 << 8) | imm8
    if (v >> 10) == 0:
        return [imm8, imm8 | (imm8 << 16), (imm8 << 8) | (imm8 << 24), imm8 * 0x01010101][(v >> 8) & 3]
    rot, un = v >> 7, 0x80 | (imm8 & 0x7F)
    return ((un >> rot) | (un << (32 - rot))) & 0xFFFFFFFF


def main(a):
    if '-h' in sys.argv or '--help' in sys.argv:
        usage(__doc__)
    img = Image(take_option(a, '--file'))
    if len(a) != 1 or '-h' in a or '--help' in a:
        usage(__doc__)
    target, d, B = int(a[0], 16), img.data, img.base
    H = lambda i: struct.unpack_from('<H', d, i)[0]

    def stores(i, rd):
        x = H(i)
        if (x & 0xF800) in (0x6000, 0x7000, 0x8000) and ((x >> 3) & 7) == rd:
            yield ((x >> 6) & 0x1F) * {0x6000: 4, 0x7000: 1, 0x8000: 2}[x & 0xF800]
        if (x & 0xFFF0) in (0xF8C0, 0xF880, 0xF8A0) and (x & 0xF) == rd:
            yield H(i + 2) & 0xFFF

    for i in range(0, len(d) - 72, 2):
        h1, h2 = H(i), H(i + 2)
        if (h1 & 0xFBF0) == 0xF200 and not h2 & 0x8000:
            k = (((h1 >> 10) & 1) << 11) | (((h2 >> 12) & 7) << 8) | (h2 & 0xFF)
        elif (h1 & 0xFBE0) == 0xF100 and not h2 & 0x8000:
            k = modimm((h1 >> 10) & 1, (h2 >> 12) & 7, h2 & 0xFF)
        else:
            continue
        rd, rn = (h2 >> 8) & 0xF, h1 & 0xF
        if not min(0x400, target) <= k <= target:
            continue
        if k == target:
            print(f'{B + i:#x}  r{rd} = r{rn} + {k:#x}   (address of the field)')
            continue
        for j in range(4, 64, 2):
            if target - k in stores(i + j, rd):
                print(f'{B + i:#x}  r{rd} = r{rn} + {k:#x}   store at {B + i + j:#x}')
                break


if __name__ == '__main__':
    main(sys.argv[1:])
