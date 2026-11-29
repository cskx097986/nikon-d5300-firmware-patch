#!/usr/bin/env python3
"""Find byte patterns.   findpat.py [--file F] [--base ADDR] [--max N] HEX [HEX ...]

Default file: the decrypted D5300 main block at 0x90020000."""
import sys
from fwlib import Image, take_option, usage

if __name__ == '__main__':
    a = sys.argv[1:]
    if '-h' in sys.argv or '--help' in sys.argv:
        usage(__doc__)
    img = Image(take_option(a, '--file'), int(take_option(a, '--base', '0x90020000'), 0))
    limit = int(take_option(a, '--max', '12'))
    if not a or '-h' in a or '--help' in a:
        usage(__doc__)
    for h in a:
        p, i, n = bytes.fromhex(h), -1, 0
        while n < limit and (i := img.data.find(p, i + 1)) != -1:
            print(f'{h} @ {img.base + i:#x}   ...{img.data[max(0, i - 8):i].hex()} [{p.hex()}] {img.data[i + len(p):i + len(p) + 8].hex()}...')
            n += 1
        if not n:
            print(f'{h}: not found')
