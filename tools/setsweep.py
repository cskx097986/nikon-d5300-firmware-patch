#!/usr/bin/env python3
"""Try settings in the emulated capture: a photo in QEMU for each other value, and what changes in the RAW path (docs/emulation.md).

  setsweep.py --qemu DIR --card CARD.img [options] [ID ...]        each other value of these settings; without any, of the 157 in a photo's record
  setsweep.py --qemu DIR --card CARD.img [options] --message 1a    each bit of a message that block 0 sends: 1a, 1b or one of --start's

Options as for shoot.py: --shutter, --iso, --aperture, --bits, --sensor, --start, --edits, --lists, --set. --seconds is the longest a photo may take (30).
Settings of more than eight values: the smallest, the middle and the largest; without a range, two made-up ones. Texts and big tables are left out.
A value is written to the setting's place in memory, not set in a menu. About 9 s a photo. Two photos without a change are equal in every write to the
units of the RAW path; in 1 of about 200 one passing value differs, which is not reported."""
import os
import struct
import sys
import tempfile

from capcheck import RAW_PATH, RECORD, compare, trace
from fwlib import Image, take_option, usage
from shoot import DEFAULTS, ELEMENT, SETTINGS, check_machine, descriptor, lists, photo, script

RECORDS, COUNT = 0x91297D9C, 157                                # {setting, size, place in the working copy}
TEXT, LIVE = 1, 0x103BA7B0


def others(image, number, now):
    """(address, bytes) of other values"""
    at, _, kind, count, low, high = descriptor(image, number)
    size = ELEMENT.get(kind, 4)
    if kind == TEXT or size * max(count, 1) > 24:
        return
    if count <= 1 and high > low > -0x80000000:
        values = range(low, high + 1) if high - low <= 8 else (low, (low + high) // 2, high)
    else:
        values = 1, 64
    for v in values:
        data = (v & 0xFFFFFFFF).to_bytes(4, 'little')[:size] * max(count, 1)
        if data != now[at - LIVE:at - LIVE + len(data)]:
            yield at, v, data


def main(a):
    made, message, sets = '--lists' in a, take_option(a, '--message'), []
    a = [x for x in a if x != '--lists']
    if '-h' in sys.argv or '--help' in sys.argv:
        usage(__doc__)
    image = Image()
    while '--set' in a:
        number, value = take_option(a, '--set').split('=')
        at, _, kind, _, _, _ = descriptor(image, int(number, 0))
        sets.append((at, (int(value, 0) & 0xFFFFFFFF).to_bytes(4, 'little')[:ELEMENT.get(kind, 4)]))
    opt = {k: take_option(a, '--' + k, '30' if k == 'seconds' else d) for k, d in DEFAULTS.items()}
    if not opt['qemu'] or not opt['card'] or any(x.startswith('-') for x in a):
        usage(__doc__)
    check_machine(opt['qemu'], opt['card'])
    numbers = [int(x, 16) for x in a] or [image.u32(RECORDS + 12 * n) for n in range(COUNT)]
    with tempfile.TemporaryDirectory() as tmp:
        link, log, card, nor, rec, now = (os.path.join(tmp, n) for n in ('link.txt', 'io.txt', 'card.img', 'nor.bin', 'record', 'settings'))
        if made:
            lists(nor)

        def take(pokes=(), change=None):
            with open(link, 'w') as f:
                f.writelines(script(opt, False, list(sets) + list(pokes), change))
            if os.path.exists(log):
                os.remove(log)
            ok = photo(opt, link, log, card, nor if made else '', ('RAW data sum', 'COPY'),
                       ((rec, RECORD, 0x5E40), (now, LIVE, 0x3278)))
            with open(rec, 'rb') as f:
                return ok, trace(log), f.read()

        ok, base, record = take()
        if not ok:
            sys.exit('no photo without changes')
        with open(now, 'rb') as f:
            values = f.read()

        def report(what, result):
            ok, units, r = result
            differ = compare(base, units)
            bad = [d[0] for d in differ if d[0] in RAW_PATH and (d[3] or d[1] != d[2])]
            changed = sorted({o // 4 * 4 for o in range(len(r)) if r[o] != record[o]})
            print(f'{what}: {"" if ok else "NO RAW; "}RAW path {"differs: " + ", ".join(bad) if bad else "the same"}; other units: '
                  f'{", ".join(d[0] for d in differ if d[0] not in RAW_PATH) or "the same"}; record {" ".join(f"+{o:x}" for o in changed[:8]) or "the same"}', flush=True)

        if message:
            cmd = int(message, 16)
            first = next(line.split() for line in script(opt) if cmd in (int(x, 16) for x in line.split()[1:2] if line.startswith('start')) or f' {cmd:02x} ' in line)
            for n in range(len(first[-1]) // 2 * 8):
                report(f'message {cmd:02x} byte {n // 8} bit {n % 8}', take(change={cmd: bytes(n // 8) + bytes([1 << n % 8])}))
            return
        for number in numbers:
            for at, v, data in others(image, number, values) if number < SETTINGS else ():
                report(f'setting {number:#x} = {v}', take([(at, data)]))


if __name__ == '__main__':
    main(sys.argv[1:])
