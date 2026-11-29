#!/usr/bin/env python3
"""Block 0 messages (the KRRC classes) in a camera RAM dump, as a script for the QEMU machine's link to block 0.

  krlink.py RAM.bin                 all commands: class, length, whether the dump holds a received message
  krlink.py RAM.bin --script        lines "start CMD HEX" for -M d5300,link=FILE, newest message of each received command,
                             without those about a photo or the position
  krlink.py RAM.bin --keys menu,down,right,ok,off [FIRST STEP]     lines "at MS 11 HEX" that press buttons, for the same file: the first
                             FIRST ms after the link starts (default 4500), then every STEP ms (default 1200); off is
                             the shutdown request, after which the firmware saves its settings
  krlink.py RAM.bin --ring          the last 30 transfers of the driver, oldest slot first

With none in place of RAM.bin, --script and --keys need no dump: --script gives the four messages that start-up and the display need, all
zero but for two bits, found by trying, without which the LCD stays off. The shooting information is then not that of a real camera.

A dump starts at 0x10000000. Messages describe the camera's state and can hold its serial number or position, so keep the output in work/."""
import struct
import sys

from fwlib import Image, need_dump, usage

RAM, TX_TABLE, RX_TABLE, COUNT = 0x10000000, 0x912BEC80, 0x912BEE1C, 0x67
KEYS = {'right': (0, 0x80), 'left': (0, 0x40), 'up': (0, 0x20), 'down': (0, 0x10), 'ok': (6, 0x01),
        'play': (6, 0x02), 'out': (6, 0x04), 'in': (6, 0x08), 'i': (7, 0x10), 'menu': (7, 0x80)}   # byte and bit of message 0x11; in, out: zoom
IDLE = bytes([0, 2]) + bytes(16)                                             # message 0x11 without a key; without the 2 the LCD stays off
MINIMAL = {0x03: bytes(15), 0x11: IDLE, 0x18: bytes(4), 0x2D: bytes(25) + b'\2' + bytes(24)}    # without that 2 the LCD stays off with a card
HOLD = 150
RING, SLOT, SLOTS = 0x10302820, 0x254, 30
SKIP = {0x1A, 0x1B, 0x1C, 0x1D, 0x22, 0x27, 0x5C, 0x5D}                        # about a photo just taken, and 0x27 the position


def press(keys, idle, at, step):
    for k in keys:
        if k == 'off':
            print(f'at {at} 32 800000')
        else:
            pressed = bytearray(idle)
            pressed[KEYS[k][0]] |= KEYS[k][1]
            print(f'at {at} 11 {pressed.hex()}\nat {at + HOLD} 11 {idle.hex()}')
        at += step


def main(a):
    keys = a[1:2] == ['--keys'] and len(a) in (3, 5) and a[2].split(',')
    if not a or a[0].startswith('-') or not keys and a[1:] not in ([], ['--script'], ['--ring']) or keys and not all(k in KEYS or k == 'off' for k in keys):
        usage(__doc__)
    when = [int(x) for x in a[3:] or (4500, 1200)]
    if a[0] == 'none':
        if keys:
            return press(keys, IDLE, *when)
        if a[1:] != ['--script']:
            usage(__doc__)
        return print('\n'.join(f'start {k:02x} {v.hex()}' for k, v in MINIMAL.items()))
    fw, mode = Image(), a[1:]
    with open(need_dump(a[0]), 'rb') as f:
        ram = f.read()
    get = lambda p, n: ram[p - RAM:p - RAM + n]
    word = lambda p: struct.unpack_from('<I', ram, p - RAM)[0] if RAM <= p <= RAM + len(ram) - 4 else 0

    def name(obj):
        try:
            return fw.bytes(fw.u32(fw.u32(word(obj) - 4) + 4), 64).split(b'\0')[0].decode()
        except (struct.error, UnicodeDecodeError):
            return '?'

    def newest(obj, size):
        """Data follows the header in buffers, then a ring of nodes (next, previous, used, data), then the write and read pointers."""
        for p in range(obj + 8, obj + 0x2400, 4):
            if word(p + 12) == obj + 8 and obj < word(p) < obj + 0x2400 and obj < word(p + 4) < obj + 0x2400:
                ring = [p]
                while word(ring[-1]) not in ring and len(ring) < 64:
                    ring.append(word(ring[-1]))
                at = word(max(ring) + 16)
                if at not in ring:
                    return None
                data = get(word(at + 12), size)
                return data if any(data) or at != max(ring) else None       # the write pointer starts at the last node
        return None

    if mode == ['--ring']:
        for i in range(SLOTS):
            b = get(RING + i * SLOT, SLOT)
            print(f'{i:2} to block 0: {b[0]:02x} {b[2:2 + b[1]].hex()}  from block 0: {b[0x102]:02x} {b[0x104:0x104 + b[0x103]].hex()}')
        return
    if keys:
        return press(keys, newest(fw.u32(RX_TABLE + 4 * 0x11), 0x12), *when)
    for i in range(COUNT):
        for table, way in (TX_TABLE, 'to block 0'), (RX_TABLE, 'from block 0'):
            obj = fw.u32(table + 4 * i)
            if not obj or obj == 0xFFFFFFFF:
                continue
            size = get(obj + 5, 1)[0]
            data = newest(obj, size) if table == RX_TABLE else None
            if mode == ['--script']:
                if data is not None and i not in SKIP:
                    print(f'start {i:02x} {data.hex()}')
            else:
                print(f'{i:02x} {size:02x} {way:12} {name(obj):32} {"received" if data is not None else ""}')


if __name__ == '__main__':
    main(sys.argv[1:])
