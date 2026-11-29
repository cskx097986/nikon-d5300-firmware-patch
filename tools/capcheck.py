#!/usr/bin/env python3
"""Compare the emulated capture with a real camera (docs/emulation.md).

  capcheck.py log RAM.bin [...]        the sensor task's own log: every step of the last photos, with the milliseconds between them
  capcheck.py diff QEMU.bin CAMERA.bin the front end's parameters, the photo's record and the picture buffers in two dumps made after a photo
  capcheck.py trace A.log B.log        what the firmware told the image units in two photos of the machine (shoot.py --log), up to the compressed frame
  capcheck.py encode FILE.NEF [...]    decode a compressed NEF and compress it again by the rules of the machine's RAW compressor: the bits must be the
                                       file's (not for files with a split). Needs work/bin/nefdec (setup.sh), NumPy and exiftool

RAM.bin and CAMERA.bin are camera RAM dumps from 0x10000000 (ptpread.py); QEMU.bin is the same range saved with pmemsave in QEMU. Camera dumps hold the camera's serial number, so never share them."""
import itertools
import os
import re
import struct
import subprocess
import sys
import tempfile

from fwlib import need, need_dump, usage
from hufftables import TABLES, canonical

RAM, LOG, PARAM, RECORD = 0x10000000, 0x102FED48, 0x1011B2A4, 0x11FE7988
STEPS = {'D31': 'start line', 'D30': 'end', 'M42': 'answer line', 'V44': 'readout starts', 'D46': 'a frame is over', 'C52': 'buffer given', 'C44': 'result reported'}
BUFFERS = {'frame': 0x15075200, 'RAW output': 0x26580800, '4:2:2 picture': 0x2376B700, 'calibration': 0x2DAB9F10, 'pixel list': 0x2DB397C0, 'reduced copy': 0x2A5F9C00}


def log(path):
    ram = open(need_dump(path), 'rb').read()
    at, size = (struct.unpack_from('<H', ram, PARAM + o - RAM)[0] for o in (0x1A, 0x16))
    ring = ram[LOG - RAM:LOG - RAM + size + 1]
    ring = ring[at:] + ring[:at]
    last = None
    print(path)
    for i in range(0, size + 1, 4):
        a, b, ms = ring[i], ring[i + 1], ring[i + 2] << 8 | ring[i + 3]
        if a or b or ms:
            step = (chr(a) if 32 < a < 127 else f'{a:02x}.') + f'{b:02x}'
            print(f'  {"" if last is None else f"+{(ms - last) & 0xFFFF}":>7} ms  {step:5} {STEPS.get(step, "")}')
            last = ms


def diff(one, two):
    a, b = (open(need_dump(p), 'rb').read() for p in (one, two))
    for name, at, size in ('front end parameters', PARAM, 0x500), ('photo record', RECORD, 0x8A0), ('StillRAW object', 0x1046C148, 0x200):
        p = at - RAM
        bad = [o for o in range(0, size, 4) if a[p + o:p + o + 4] != b[p + o:p + o + 4]]
        print(f'{name} {at:#x}: {size // 4 - len(bad)} of {size // 4} words equal; differ at', ' '.join(f'+{o:x}' for o in bad))
    for name, v in BUFFERS.items():
        places = []
        for ram in (a, b):
            p, found, i = struct.pack('<I', v), set(), -1
            while (i := ram.find(p, i + 1)) >= 0:
                if i % 4 == 0:
                    found.add(i + RAM)
            places.append(found)
        print(f'{name} {v:#x}: {len(places[0])} and {len(places[1])} pointers, {len(places[0] & places[1])} at the same address')


UNITS = (('sensor timing', 0xA0000000, 0x1000), ('front end', 0xA0080000, 0x10000), ('DSP control', 0xA1300000, 0x200000), ('filter', 0xA0600000, 0x10000),
         ('RAW compressor', 0xA0E00000, 0x1000), ('memory copy', 0xA0700000, 0x10000), ('faces', 0xA0500000, 0x10000), ('development', 0xA0100000, 0x10000),
         ('Sflt', 0xA4200000, 0x10000))
RAW_PATH = ('sensor', 'sensor timing', 'front end', 'DSP', 'DSP control', 'star eater', 'RAW compressor', 'memory copy', 'events')


def trace(path):
    """{unit: the writes and events of the first photo, in order}, up to the compressed or copied frame"""
    units, job, chip, on = {}, [], [], False
    add = lambda unit, x: units.setdefault(unit, []).append(x)
    with open(path, errors='replace') as f:
        for line in f:
            w = line.split()
            on = on or line.startswith('LINK from block 0 1a')
            if not on or not w:
                continue
            if w[0] == 'W' and len(w) == 5:
                at = int(w[1], 16)
                unit = next((n for n, base, size in UNITS if base <= at < base + size), None)
                if unit == 'filter':
                    job.append(' '.join(w[1:3]))                # belongs to the star eater or to something else: known when the job starts
                elif unit:
                    add(unit, ' '.join(w[1:3]))
            elif w[0] == 'STAR':
                for x in job:
                    add('star eater', x)
                job = []
                add('events', re.sub(r': \d+ pixels changed', '', line.strip()))
            elif w[0] == 'COLOUR:':
                job = []
            elif w[0] == 'DSP':
                add('DSP', line.strip())
            elif w[0] == 'SERIAL' and w[1] == '0':              # 02, register, value
                chip.append(w[2])
                if len(chip) == 3:
                    add('sensor', f'{chip[1]} {chip[2]}')
                    chip = []
            elif w[0] in ('FRAME', 'GAIN', 'RAW', 'COPY'):
                add('events', line.strip())
            if line.startswith(('RAW data sum', 'COPY')):
                break
    return units


def compare(a, b):
    """units that differ, with the differences in the last values. None there: a value on the way, or the order, as in 1 run of 200 without a change"""
    out = []
    for unit in sorted(set(a) | set(b), key=lambda u: (u not in RAW_PATH, u)):
        one, two = a.get(unit, []), b.get(unit, [])
        if one != two:
            last = [dict(x.split(' ', 1) for x in y) for y in (one, two)] if unit not in ('events', 'DSP') else None
            what = [f'{k} {last[0].get(k, "-")}>{last[1].get(k, "-")}' for k in sorted(set(last[0]) | set(last[1])) if last[0].get(k) != last[1].get(k)] if last else \
                   [f'{x} > {y}' for x, y in itertools.zip_longest(one, two) if x != y]
            out.append((unit, len(one), len(two), what))
    return out


def show_trace(one, two):
    a, b = trace(one), trace(two)
    differ = compare(a, b)
    for unit, n, m, what in differ:
        print(f'{unit}: {n} and {m} entries' + ('' if unit in RAW_PATH else ' (not in the RAW path)'))
        for x in what[:12]:
            print('   ', x)
    print('equal:', ', '.join(f'{u} ({len(v)})' for u, v in a.items() if u not in [d[0] for d in differ]) or 'nothing')


def encode(path):
    import numpy as np
    from nefcheck import NEFDEC
    from nefinfo import raw_layout
    need(NEFDEC, 'Build it: gcc -O2 -o work/bin/nefdec tools/nefdec.c (setup.sh does this when gcc is there).')
    with open(path, 'rb') as f:
        data = f.read()
    r = raw_layout(data)
    strip = np.frombuffer(data, np.uint8)[r['offsets'][0]:r['offsets'][0] + sum(r['counts'])]
    table = subprocess.run(['exiftool', '-s3', '-b', '-NEFLinearizationTable', path], capture_output=True).stdout
    lossy, bits = table[0] == 0x44, 14 if r['vpred'][0] in (2048, 1312) else 12
    if lossy and struct.unpack_from('<H', table, 562)[0]:
        return print(path, 'has a split: not done')
    rows = 4018
    with tempfile.NamedTemporaryFile() as t:
        subprocess.run([str(x) for x in (NEFDEC, path, r['offsets'][0], len(strip), r['width'], rows, {(12, 1): 0, (12, 0): 2, (14, 1): 3, (14, 0): 5}[bits, lossy],
                                         *r['vpred'], 0, t.name)], capture_output=True, check=True)
        raw = open(t.name, 'rb').read()
    v = np.frombuffer(raw[raw.index(b'65535\n') + 6:], '>u2').reshape(rows, r['width']).astype(np.int64)
    before = np.empty_like(v)
    before[:, 2:], before[2:, :2], before[:2, :2] = v[:, :-2], v[:-2, :2], np.array(r['vpred']).reshape(2, 2)
    d = (v - before).ravel()
    size = np.zeros_like(d)
    for k in range(15):
        size += np.abs(d) >> k > 0
    codes = canonical(TABLES[f'{bits}-bit {"lossy" if lossy else "lossless"}'])
    length, code = (np.array([codes[i][k] for i in range(len(codes))], np.int64) for k in (0, 1))
    n = length[size] + size
    value = code[size] << size | np.where(d < 0, (d - 1) & ((1 << size) - 1), d)
    start = np.cumsum(n) - n
    total = int(n.sum())
    out = np.zeros(total, np.uint8)
    for k in range(int(n.max())):
        s = n > k
        out[start[s] + k] = value[s] >> (n[s] - 1 - k) & 1
    real = np.unpackbits(strip)
    same = len(real) >= total and bool((real[:total] == out).all())
    print(f'{path}: {bits}-bit {"lossy" if lossy else "lossless"}, {total} bits, {"all equal to the file" if same else "NOT equal to the file"}; '
          f'filled up with {"".join(map(str, real[total:total + 16]))}; the last two rows are {"0" if not v[4016:].any() else "not 0"}')


if __name__ == '__main__':
    a = sys.argv[1:]
    if len(a) < 2 or a[0] not in ('log', 'diff', 'trace', 'encode') or a[0] in ('diff', 'trace') and len(a) != 3:
        usage(__doc__)
    if a[0] in ('diff', 'trace'):
        (diff if a[0] == 'diff' else show_trace)(*a[1:])
    else:
        for p in a[1:]:
            (log if a[0] == 'log' else encode)(os.path.normpath(p))
