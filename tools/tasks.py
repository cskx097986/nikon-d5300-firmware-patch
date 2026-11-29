#!/usr/bin/env python3
"""List the T-Kernel tasks in a RAM dump from QEMU or a camera, and compare two dumps.

  tasks.py RAM.bin              name, entry point and what each task waits for
  tasks.py RAM.bin OTHER.bin    only the tasks that differ, or exist in one dump only

A dump starts at 0x10000000: ptpread.py for a camera, "pmemsave 0x10000000 0x3d80000 FILE" in the QEMU monitor.
The task table is 200 blocks of 0x128 bytes at 0x1260E808. Camera dumps hold the serial number, so never share them. A QEMU dump
needs no camera."""
import struct
import sys

from fwlib import Image, need_dump, usage

TABLE, SIZE, COUNT, RAM = 0x1260E808, 0x128, 200, 0x10000000
WAITS = {0x1: 'sleep', 0x2: 'delay', 0x4: 'semaphore', 0x8: 'event flag', 0x40: 'mailbox', 0x80: 'mutex',
         0x100: 'send buffer', 0x200: 'receive buffer', 0x2000: 'fixed pool', 0x4000: 'memory pool'}


def tasks(path, fw):
    with open(need_dump(path), 'rb') as f:
        ram = f.read()
    word = lambda a: struct.unpack_from('<I', ram, a - RAM)[0] if RAM <= a <= RAM + len(ram) - 4 else 0
    out = {}
    for t in range(COUNT):
        b = TABLE + t * SIZE
        entry = word(b + 0x24)
        if not (entry in fw or RAM < entry < RAM + 0x120000):            # an unused slot holds zero or a fill pattern
            continue
        name = struct.pack('<2I', word(b + 0x1C), word(b + 0x20)).split(b'\0')[0].decode('latin1')
        spec, obj = word(b + 0x40), word(b + 0x4C)
        kind = fw.u32(spec) & 0xFFFF if spec in fw else 0
        out[t + 1] = name, word(b + 0x24), WAITS.get(kind, f'{kind:#x}'), word(obj + 8) if kind > 2 else 0
    return out


def show(t, x):
    return f'{t:3} {x[0]:8} {x[1]:08x} {x[2]}{f" {x[3]:#x}" if x[3] else ""}' if x else f'{t:3} -'


def main(a):
    if not 1 <= len(a) <= 2 or any(x.startswith('-') for x in a):
        usage(__doc__)
    fw = Image()
    first = tasks(a[0], fw)
    if len(a) == 1:
        for t, x in first.items():
            print(show(t, x))
        return
    second = tasks(a[1], fw)
    both = first.keys() & second.keys()
    for t in sorted(first.keys() | second.keys()):
        if first.get(t) != second.get(t):
            print(f'{show(t, first.get(t)):48} | {show(t, second.get(t))}')
    print(f'{len(first)} and {len(second)} tasks; {sum(first[t] == second[t] for t in both)} of {len(both)} in both are the same')


if __name__ == '__main__':
    main(sys.argv[1:])
