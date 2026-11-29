#!/usr/bin/env python3
"""Build the D5300 1.03 start-of-RAM image (0x10000000-0x101369AC) from the decrypted firmware, without a camera.

  build_ram_image.py [OUT.bin]        default: work/D5300/ramcode.bin

At start-up the firmware copies code and initial data from flash to RAM. This repeats those copies, so the RAM code
(including the GUI runtime around 0x1008xxxx) can be disassembled at its real address. Bytes not covered are zero.
Values that the camera changes while running are the initial ones.
"""
import os, sys
from fwlib import Image, ROOT, usage

RAM = 0x10000000
COPIES = [  # (flash, ram, length)
    (0x91498E24, 0x10000000, 0x3B5B4),   # code
    (0x914D43D8, 0x1003B5B4, 0x1834),
    (0x914D5C20, 0x1003CE00, 0xDCA40),   # code, including the GUI runtime
    (0x915B2688, 0x10119868, 0x4),
    (0x915B26A0, 0x10119C60, 0x1CD4C),   # initialised data
]

if __name__ == '__main__':
    if len(sys.argv) > 2 or '-h' in sys.argv or '--help' in sys.argv:
        usage(__doc__)
    img = Image()
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, 'work', 'D5300', 'ramcode.bin')
    buf = bytearray(max(r + n for _, r, n in COPIES) - RAM)
    for flash, ram, n in COPIES:
        buf[ram - RAM: ram - RAM + n] = img.bytes(flash, n)
    with open(out, 'wb') as f:
        f.write(buf)
    print(f'wrote {out} ({len(buf):#x} bytes, load at {RAM:#x})')
