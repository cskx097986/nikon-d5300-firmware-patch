#!/usr/bin/env python3
"""Look for a radius-dependent correction that was rounded to whole numbers, in D5300 NEFs of any subject.

  nefrings.py [--inject PERCENT] FILE.NEF [...]      lossless or uncompressed 14-bit files; needs rawpy and NumPy (work/venv)

Where such a correction changes by one, a code becomes double (values come together) or empty. For a correction that grows with code x radius^2, that
happens along code = K / radius^2 (codes above black, red and blue before their gain). For each colour the tool scans K and prints the best one, its
significance z, and the counts near the line relative to the background (1.5-1.7 in the middle = complete doubling; 1 = nothing).
Then the next lines of a multiplier 1 - e x (radius/corner)^2, rounded: a true multiplier must show line 2 and 3 as well.
--inject applies such a multiplier (PERCENT at the corner) to the data first, as a control that shows what the tool can see.
Noise gives z up to about 5."""
import sys
try:
    import numpy as np, rawpy
    from nefcorr import gain
except (ImportError, SystemExit):
    sys.exit(__doc__ if '-h' in sys.argv or '--help' in sys.argv else 'needs rawpy and NumPy: run it with work/venv/bin/python')

CORNER2 = 3616.0 ** 2


def exact_gain(v, g0):
    h = np.bincount(v[v > 0], minlength=4000)[:4000]
    codes = np.arange(30, 2500)
    use, empty, best = h[codes - 1] + h[codes + 1] > 20, h[codes] == 0, (1 << 30, g0)
    for g in np.arange(g0 - 0.0006, g0 + 0.0006, 0.00001):
        o = np.zeros(2600, bool)
        t = np.floor(g * np.arange(1, 2500) + 0.5).astype(int)
        o[t[t < 2600]] = True
        best = min(best, (int((o[codes] == empty)[use].sum()), g))
    return best[1]


def pixels(f):
    """{colour: (codes above black, before the red or blue gain; radius squared)}"""
    with rawpy.imread(f) as r:
        a, c = r.raw_image.astype(np.int32) - 600, r.raw_colors.copy()
    h, w = a.shape
    for n, s, guess in (('R', c == 0, 1.15), ('G', (c == 1) | (c == 3), 1.0), ('B', c == 2, 1.19)):
        y, x = np.nonzero(s)
        v = a[y, x]
        g = gain(v + 600, guess)
        if g and g[0] > 1.01:
            e = exact_gain(v, g[0])
            k = np.rint(v / e)
            ok = (np.floor(e * k + 0.5) == v) & (k > 10)
        else:
            k, ok = v.astype(float), v > 10
        yield n, k[ok], (x[ok] - (w - 1) / 2) ** 2. + (y[ok] - (h - 1) / 2) ** 2


def ratios(k, r2, line):
    o = (k - line)[(line > 55) & (line < 400)]
    h = np.histogram(o, np.arange(-6.5, 6.6))[0]
    b = np.r_[h[:4], h[-4:]].mean()
    return 'too few pixels' if b < 80 else f'{(h[4:-4] / b).round(2).tolist()} +-{1 / np.sqrt(b):.2f}'


def best(k, r2):
    """Stack in (radius, code) along code = K / r^2."""
    hi, dr, n = 420, 6, 605
    s = k < hi + 4
    h = np.bincount((np.sqrt(r2[s]) / dr).astype(int) * (hi + 4) + k[s].astype(int), minlength=n * (hi + 4))[:n * (hi + 4)].reshape(n, hi + 4).astype(float)
    p = np.zeros_like(h)
    p[:, 2:-2] = (4 * (h[:, 1:-3] + h[:, 3:-1]) - (h[:, :-4] + h[:, 4:])) / 6
    r, out = np.arange(n) * dr + dr / 2, (0, 0)
    for kk in np.geomspace(1e8, 5e9, 2600):
        c = np.rint(kk / r ** 2).astype(int)
        i = np.nonzero((c >= 50) & (c < 320) & (r > 700))[0]
        e, d = p[i, c[i]], h[i, c[i]] - p[i, c[i]]
        if e.sum() > 300:
            out = max(out, (d.sum() / np.sqrt(1.94 * e.sum()), kk))
    return out


def main(args):
    inject, files = None, args
    if '--inject' in args:
        i = args.index('--inject')
        inject, files = float(args[i + 1]) / 100, args[:i] + args[i + 2:]
    if not files or '-h' in args or '--help' in args:
        print(__doc__)
        return
    for f in files:
        print(f + (f'   with an injected multiplier of {100 * inject} % at the corner' if inject else ''))
        for n, k, r2 in pixels(f):
            if inject:
                k = np.floor(k * (1 - inject * r2 / CORNER2) + 0.5)
            z, kk = best(k, r2)
            print(f'  {n}: best K {kk:.3e}, z {z:.1f}' + ('' if z < 6 else f', counts at -2..+2: {ratios(k, r2, kk / r2)}'))
            for j in (2, 3) if z >= 6 else ():
                print(f'     line {j} of a rounded multiplier ({50 * CORNER2 / kk:.2f} % at the corner): {ratios(k, r2, (2 * j - 1) * kk / r2 - (j - 1))}')


if __name__ == '__main__':
    main(sys.argv[1:])
