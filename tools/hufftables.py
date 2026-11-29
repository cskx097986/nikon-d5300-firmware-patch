#!/usr/bin/env python3
"""Search decrypted firmware for Nikon's NEF Huffman tables, in several likely layouts.

  hufftables.py [--base ADDR] [FILE ...]     default: the D5300 main block

The published tables list code counts and symbols. Firmware stores derived data instead, so the canonical code lengths
are computed and searched for. A hit means the encoder for that mode is probably present. Tables: see dcraw (THIRD_PARTY.md)."""
import struct, sys
from fwlib import D5300_BLOCK, Image, take_option, usage

TABLES = {
    '12-bit lossy': [0,1,5,1,1,1,1,1,1,2,0,0,0,0,0,0, 5,4,3,6,2,7,1,0,8,9,11,10,12],
    '12-bit lossy (after split)': [0,1,5,1,1,1,1,1,1,2,0,0,0,0,0,0, 0x39,0x5a,0x38,0x27,0x16,5,4,3,2,1,0,11,12,12],
    '12-bit lossless': [0,1,4,2,3,1,2,0,0,0,0,0,0,0,0,0, 5,4,6,3,7,2,8,1,9,0,10,11,12],
    '14-bit lossy': [0,1,4,3,1,1,1,1,1,2,0,0,0,0,0,0, 5,6,4,7,8,3,9,2,1,0,10,11,12,13,14],
    '14-bit lossy (after split)': [0,1,5,1,1,1,1,1,1,1,2,0,0,0,0,0, 8,0x5c,0x4b,0x3a,0x29,7,6,5,4,3,2,1,0,13,14],
    '14-bit lossless': [0,1,4,2,2,3,1,2,0,0,0,0,0,0,0,0, 7,6,8,5,9,4,10,3,11,12,2,0,1,13,14],
}


def canonical(t):
    code, k, out = 0, 0, {}
    for length in range(1, 17):
        for _ in range(t[length - 1]):
            if 16 + k < len(t):
                out[t[16 + k]] = (length, code)
            k, code = k + 1, code + 1
        code <<= 1
    return out


def layouts(t):
    c = canonical(t)
    n = max(c) + 1
    L = [c.get(s, (0, 0))[0] for s in range(n)]
    C = [c.get(s, (0, 0))[1] for s in range(n)]
    pk = lambda f, *cols: b''.join(struct.pack(f, *row) for row in zip(*cols))
    yield 'lengths u8', bytes(L)
    yield 'lengths u16', pk('<H', L)
    yield 'lengths u32', pk('<I', L)
    yield 'codes u16', pk('<H', C)
    yield 'codes u32', pk('<I', C)
    yield '(length, code) u16', pk('<HH', L, C)
    yield '(code, length) u16', pk('<HH', C, L)
    yield 'length<<16 | code', pk('<I', [l << 16 | x for l, x in zip(L, C)])
    yield 'code<<8 | length', pk('<I', [x << 8 | l for l, x in zip(L, C)])


if __name__ == '__main__':
    a = sys.argv[1:]
    if '-h' in a or '--help' in a:
        usage(__doc__)
    base = int(take_option(a, '--base', '0x90020000'), 0)
    for path in a or [D5300_BLOCK]:
        img = Image(path, base)
        print(path)
        for name, t in TABLES.items():
            hits = []
            for lname, p in layouts(t):
                i = img.data.find(p)
                if i != -1:
                    hits.append(f'{lname} @ {base + i:#x}')
            print(f'  {name:28} {"; ".join(hits) or "-"}')
