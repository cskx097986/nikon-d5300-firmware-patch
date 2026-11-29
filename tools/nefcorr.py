#!/usr/bin/env python3
"""Measure in-camera corrections in D5300 NEFs: the star eater, the red and blue gain, the floor and the copied edge columns.

  nefcorr.py FILE.NEF [...]             needs lossless or uncompressed files; needs rawpy and NumPy (work/venv)
  nefcorr.py --window FILE.NEF [...]    darks only: what the star eater leaves in the two columns that it cannot see (docs/pipeline.md)

Star eater: M and m are the largest and smallest of the same-colour neighbours: the 8 nearest at distance 2 for red and blue, these and the 4
diagonal ones for green. A filtered photo has no green pixel above 2M - m or below 2m - M, whatever the subject; an unfiltered one has many.
Gain: the digital gain of a channel, from its empty codes (none = not scaled). Model: 600 + gain x (code - 600), rounded; 14-bit files only.
Floor: share of pixels at the smallest value in the picture.
Edges: the DSP's Fpc job, run in lossy mode only, copies column 2 to column 0 and column W-3 to W-1 (12-bit files: only the second)."""
import sys
try:
    import numpy as np, rawpy
except ImportError:
    if '-h' in sys.argv or '--help' in sys.argv:
        sys.exit(print(__doc__))
    sys.exit('needs rawpy and NumPy: run it with work/venv/bin/python')

NEAR = [(y, x) for y in (-2, 0, 2) for x in (-2, 0, 2) if y or x]
DIAGONAL = [(-1, -1), (-1, 1), (1, -1), (1, 1)]
BLACK, ZERO = 600, 592
BINS = [-25, 0, 25, 50, 100, 400, 20000]


def extremes(a, offsets):
    hi, lo = np.zeros_like(a), np.full_like(a, 1 << 20)
    for o in offsets:
        n = np.roll(a, o, (0, 1))
        hi, lo = np.maximum(hi, n), np.minimum(lo, n)
    return hi, lo


def neighbours(a, green):
    hi, lo = extremes(a, NEAR)
    hd, ld = extremes(a, DIAGONAL)
    return np.where(green, np.maximum(hi, hd), hi), np.where(green, np.minimum(lo, ld), lo)


def column(a, green, col, skip):
    """Distance of one column's pixels from 2M - m, leaving out the neighbours at column offset skip."""
    hi, lo = np.zeros(len(a), int), np.full(len(a), 1 << 20)
    for y, x in NEAR + DIAGONAL:
        if x != skip:
            n, use = np.roll(a[:, col + x], -y), green[:, col] | ((y, x) in NEAR)
            hi, lo = np.where(use, np.maximum(hi, n), hi), np.where(use, np.minimum(lo, n), lo)
    return (a[:, col] - (2 * hi - lo))[6:-6]


def gain(values, guess):
    """Best gain near the guess and how many codes it predicts wrongly, or None without enough empty codes."""
    h = np.bincount(values, minlength=16384)
    smooth = np.convolve(h, np.ones(15) / 15, 'same')
    hi = int(np.percentile(values, 99.5))
    codes = np.array([i for i in range(ZERO + 2, hi) if smooth[i] > 200], dtype=int)
    if len(codes) < 60:
        return None
    empty = h[codes] < 0.02 * smooth[codes]
    if empty.mean() < 0.05:
        return 1.0, int(empty.sum()), len(codes)
    best = None
    for g in np.arange(guess - 0.02, guess + 0.02, 0.00002):
        c = (g * (ZERO - BLACK) + 0.5 + (BLACK - ZERO)) % g
        m = codes - ZERO
        wrong = int(((np.floor(g * np.ceil((m - c) / g) + c) == m) != ~empty).sum())
        if best is None or wrong < best[0]:
            best = wrong, g
    return best[1], best[0], len(codes)


def load(f):
    with rawpy.imread(f) as r:
        a, c = r.raw_image.astype(np.int32), r.raw_colors.copy()
    return a, c, (c == 1) | (c == 3)


def report(f):
    a, c, green = load(f)
    hi, lo = neighbours(a, green)
    inner = np.zeros(a.shape, bool)
    inner[6:-6, 6:-6] = True
    print(f"{f}: floor {a.min()}: " + ', '.join(f'{n} {100 * np.mean(a[s] == a.min()):.1f}%' for n, s in (('R', c == 0), ('G', green), ('B', c == 2))))
    for n, s in (('green', green), ('red and blue', ~green)):
        k = inner & s & (lo > a.min())                   # neighbours not cut off at the floor
        d, e = (a - 2 * hi + lo)[k], (2 * lo - hi - a)[k]
        print(f"  star eater, {n}: of {k.sum()} pixels {(d > 0).sum()} above 2M-m ({(d == 0).sum()} on it), {(e > 0).sum()} below 2m-M ({(e == 0).sum()} on it)")
    print(f"  edges: column 0 = column 2 in {100 * np.mean(a[:, 0] == a[:, 2]):.1f}% of rows, last = third from last in {100 * np.mean(a[:, -1] == a[:, -3]):.1f}%")
    for n, s, guess in (('R', c == 0, 1.15), ('G', green, 1.0), ('B', c == 2, 1.19)) if a.max() > 4095 else ():
        g = gain(a[s], guess)
        print(f"  gain {n}: " + ('not enough codes' if g is None else f'{g[0]:.5f} ({g[1]} of {g[2]} codes wrong)' if g[0] != 1 else f'none ({g[1]} of {g[2]} codes empty)'))


def window(files):
    edge, other = np.zeros(len(BINS) - 1), np.zeros(len(BINS) - 1)
    for f in files:
        a, _, green = load(f)
        w = a.shape[1]
        for col, skip in (2, -2), (w - 3, 2):
            edge += np.histogram(column(a, green, col, skip), BINS)[0]
        for k in range(4, 40, 2):
            for col, skip in (k, -2), (w - 1 - k, 2):
                other += np.histogram(column(a, green, col, skip), BINS)[0] / 18
    print(f'{len(files)} files; distance above 2M-m, without the neighbours on the side of the picture edge; bins {BINS}')
    print('  columns 2 and W-3        ', edge.astype(int).tolist())
    print('  other columns, per pair  ', other.round(1).tolist())


def main(args):
    files = [x for x in args if x != '--window']
    if not files or '-h' in args or '--help' in args:
        print(__doc__)
    elif '--window' in args:
        window(files)
    else:
        for f in files:
            report(f)


if __name__ == '__main__':
    main(sys.argv[1:])
