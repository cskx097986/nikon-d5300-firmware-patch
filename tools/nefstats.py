#!/usr/bin/env python3
"""Decode NEFs and look for missing brightness levels, which lossy compression leaves.

  nefstats.py FILE.NEF [...]               decode compressed files with dcraw
  nefstats.py --unpack FILE.NEF [...]      unpack uncompressed files directly (14-bit words, or packed 12-bit)

Uses NumPy; dcraw is needed only without --unpack."""
import subprocess, sys
import numpy as np
from fwlib import usage
from nefinfo import raw_layout


def dcraw(path):
    p = subprocess.run(['dcraw', '-D', '-4', '-c', path], capture_output=True)
    if not p.stdout:
        sys.exit(f'{path}: dcraw failed: {p.stderr.decode().strip()}')
    _, size, _, pix = p.stdout.split(b'\n', 3)
    w, h = map(int, size.split())
    return np.frombuffer(pix, dtype='>u2').reshape(h, w), p.stderr.decode().strip()


def unpack(path):
    with open(path, 'rb') as f:
        d = f.read()
    r = raw_layout(d)
    w, h = r['width'], r['height']
    data = b''.join(d[o:o + c] for o, c in zip(r['offsets'], r['counts']))
    if len(data) == w * h * 2:
        return np.frombuffer(data, dtype=r['endian'] + 'u2').reshape(h, w), 'unpacked as 16-bit words'
    if len(data) == w * h * 3 // 2:
        b = np.frombuffer(data, dtype=np.uint8).reshape(-1, 3).astype(np.uint16)
        a = np.empty((len(b), 2), np.uint16)
        a[:, 0] = b[:, 0] | (b[:, 1] & 0xF) << 8
        a[:, 1] = b[:, 1] >> 4 | b[:, 2] << 4
        return a.reshape(h, w), 'unpacked as little-endian packed 12-bit'
    sys.exit(f'{path}: {len(data)} bytes is neither 2 nor 1.5 bytes per pixel; not an uncompressed NEF')


def report(path, a, note):
    hist = np.bincount(a.ravel())
    used = np.nonzero(hist)[0]
    cs = np.cumsum(hist)
    lo, hi = np.searchsorted(cs, cs[-1] * 0.25), np.searchsorted(cs, cs[-1] * 0.995)
    band = hist[lo:hi + 1]
    print(f'{path}: {a.shape[1]}x{a.shape[0]}, values {used[0]}-{used[-1]}, {len(used)} of {used[-1] - used[0] + 1} levels used')
    print(f'  25th-99.5th percentile: {(band == 0).sum()} of {len(band)} levels missing' + (f'   [{note}]' if note else ''))


if __name__ == '__main__':
    a = sys.argv[1:]
    direct = '--unpack' in a
    a = [x for x in a if x != '--unpack']
    if not a or a[0] in ('-h', '--help'):
        usage(__doc__)
    for path in a:
        report(path, *(unpack(path) if direct else dcraw(path)))
