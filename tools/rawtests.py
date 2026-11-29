"""Measurements behind rawcheck.py, on 14-bit D5300 NEF pixel arrays (black 600). Each function returns numbers; rawcheck.py words them.
The methods and the evidence for each model are in docs/pipeline.md, and the numbers they reproduce in rawcheck.py -h."""
import math
import struct
import numpy as np
from numpy.lib.stride_tricks import sliding_window_view as windows
from nefcorr import neighbours

BLACK, W, H = 600, 6016, 4016
XC, YC = 3007.5, 2007.5                    # centre of the blue curve, measured within 2 pixels
RC2 = 3008.0 ** 2 + 2008.0 ** 2            # radius^2 of the corner
PHASE = 0.4835                             # rounding lines of the blue curve at K_j = A (j - PHASE), measured
CHANNELS = {'R': ((0, 0),), 'G1': ((0, 1),), 'G2': ((1, 0),), 'B': ((1, 1),)}   # the four sites: the black clamp treats them apart


def channel(a, name, sites=CHANNELS):
    """values and full-mosaic coordinates (x, y) of one colour"""
    v, x, y = [], [], []
    for oy, ox in sites[name]:
        p = a[oy::2, ox::2]
        yy, xx = np.mgrid[oy:a.shape[0]:2, ox:a.shape[1]:2]
        v.append(p.ravel()); x.append(xx.ravel()); y.append(yy.ravel())
    return np.concatenate(v), np.concatenate(x).astype(float), np.concatenate(y).astype(float)


# ---------------------------------------------------------------- floor
def floor(a, step=1):
    """smallest value, share there, share the next two codes predict there, and per channel the share a mirror image of the
    upper half puts below it (only meaningful for darks). With the sensor's step 2 (ISO 6400 on) codes alternate between full and
    nearly empty, so the next two well-filled codes are used"""
    h = np.bincount(a.ravel(), minlength=16384).astype(float)
    n, low = h.sum(), int(np.nonzero(h)[0][0])
    nxt = np.arange(low + 1, low + 3)
    if step > 1:
        near = np.arange(low + 1, low + 41)
        nxt = near[h[near] >= 0.25 * h[near].max()][:2]
    h1, h2 = h[nxt[0]], h[nxt[1]]
    natural = h1 * h1 / h2 if h2 > 0 else h1
    cut = {}
    for c in CHANNELS:
        v = channel(a, c)[0]
        med = int(np.median(v))
        hc = np.bincount(v, minlength=16384)
        cut[c] = hc[2 * med - low + 1:].sum() / len(v) if med < low + 200 else None
    return dict(low=low, share=h[low] / n, natural=natural / n, pileup=h[low] > 3 * max(natural, 1) and h[low] > 1e-4 * n, cut=cut)


# ---------------------------------------------------------------- gains
def forward(n, x):
    """the front end's gain stage: one rounding, half up about black, of the Q12 gain n/4096"""
    return BLACK + np.floor_divide(n * (x - BLACK) + 2048, 4096)


def comb_codes(v):
    """populated codes (up to 4000 of them) and which of them are 'major' (normally filled) or 'present' (any pixel at all).
    The envelope is a running maximum over a little more than two comb periods, so that it neither misses a coarse comb nor
    flattens the tails of a narrow histogram."""
    h = np.bincount(v, minlength=16384)[:16384].astype(float)
    lo, hi = np.percentile(v, [1, 99])
    core = h[int(lo):int(hi) + 1]
    period = 1 / max(1 - np.mean(core == 0), 0.05)
    w = 2 * int(math.ceil(period)) + 3
    env = np.median(windows(np.pad(np.max(windows(np.pad(h, w // 2, mode='edge'), w), axis=1), w, mode='edge'), 2 * w + 1), axis=1)
    use = env > 150
    use[:BLACK + 1] = use[16000:] = False
    codes = np.nonzero(use)[0][:4000]
    return codes, h[codes] >= 0.25 * env[codes], h[codes] > 0, h


def reachable(n, step=1, phase=0):
    """codes the gain stage can give when its input moves in steps of `step` (phase: offset of the input from black)"""
    out = forward(n, np.arange(BLACK + phase - 8000 * step, 16384, step))
    reach = np.zeros(16384, bool)
    reach[out[(out >= 0) & (out < 16384)]] = True
    return reach


def fit_q12(codes, filled, step=1):
    """best Q12 gain n (and input phase) for the filled/empty pattern of the codes, and its number of wrong codes"""
    f = 1 - filled.mean()
    n0 = 4096 / max(1 - f, 0.02) / step
    cand = set(range(int(n0 * 0.985) - 2, int(n0 * 1.015) + 3)) | {4096}
    if f * step < 0.02 or step == 2:
        cand |= set(range(4096, 4096 + 260))          # gains just above 1 leave few empty codes (x1.0015: one in 683)
    best, score = None, {}
    for n in sorted(c for c in cand if c >= 4096):
        for phase in range(step):
            wrong = int((reachable(n, step, phase)[codes] != filled).sum())
            score[n] = min(score.get(n, wrong), wrong)
            if best is None or wrong < best[1]:
                best = (n, wrong, phase)
    ties = [n for n, w in score.items() if w == best[1]]   # a short run of codes may fit several gains equally well
    return best + (min(ties), max(ties))


TOP_BAND = 600      # image rows above this may carry a row-by-row black offset (the clamp's reference window)


def gain(v, y, iso):
    """front-end gain per site (Q12 n) and its wrong codes, fitted below the top band. From ISO 6400 the sensor gives every second code
    (step 2), with a black offset of either parity per site and frame; 'seen' = the top band's rows fill in the other parity"""
    body = y >= TOP_BAND
    codes, major, present, h = comb_codes(v[body])
    if len(codes) < 60:
        return None
    step = 2 if iso >= 6400 else 1
    n, wrong, phase, lo, hi = fit_q12(codes, major, step)
    seen = False
    if step == 2 and wrong > 0.005 * len(codes):
        # both parities everywhere: a rounding between the sensor and the gain (the blue curve: odd rings flip the parity)
        n1, w1, _, lo1, hi1 = fit_q12(codes, present)
        if w1 < wrong:
            return dict(n=n1, wrong=w1, codes=len(codes), step=2, seen='mixed', empty=int((~present).sum()), ties=(lo1, hi1))
    if step == 2:
        top = v[~body]
        top = top[(top > codes[0]) & (top < codes[-1])]
        seen = len(top) > 1000 and np.mean(~reachable(n, 2, phase)[top]) > 0.02
    return dict(n=n, wrong=wrong, codes=len(codes), step=step, seen=seen, empty=int((~major).sum()), ties=(lo, hi))


def level_bias(g):
    """a rounded gain within ~1 % of an integer is not dithered by noise: a step of one code every 1/d codes of level"""
    d = abs(g - round(g))
    return None if d == 0 or d > 0.012 else 1 / d


def pre_gain(v, n):
    """exact inverse of the gain stage: codes before the gain (None where the code cannot come out of it)"""
    x = np.arange(-4000, 16384 + 4000)
    out = forward(n, x)
    lut = np.full(16384, -1 << 20, np.int64)
    ok = (out >= 0) & (out < 16384)
    lut[out[ok]] = x[ok]
    k = lut[v] - BLACK
    return k, lut[v] != -1 << 20


# ---------------------------------------------------------------- rounding lines (rings)
def flatness(a):
    """rms of 64x64-pixel block means of one green site around a 2D polynomial of degree 4, relative to the mean: a flat is < 0.03"""
    g = a[0::2, 1::2].astype(float)
    b = g[:g.shape[0] // 32 * 32, :g.shape[1] // 32 * 32].reshape(g.shape[0] // 32, 32, g.shape[1] // 32, 32).mean((1, 3)) - BLACK
    yy, xx = np.mgrid[0:b.shape[0], 0:b.shape[1]]
    xx, yy = xx / b.shape[1] - 0.5, yy / b.shape[0] - 0.5
    A = np.array([xx.ravel() ** i * yy.ravel() ** j for i in range(5) for j in range(5 - i)]).T
    coef, *_ = np.linalg.lstsq(A, b.ravel(), rcond=None)
    return float(np.std(b.ravel() - A @ coef) / max(np.mean(b), 1))



class Lines:
    """Where a smooth multiplier m = 1 -/+ d(u) is applied to integer codes k (above black) and rounded, along code x u = K_j one code
    holds two inputs (dimming: bin -j of d = k - K/u) or none (brightening). Counts per bin j are exact: a pixel is in bin j at K iff
    (k-j-1) u < K <= (k-j) u, so N_j(K) = #((k-j) u < K) from a cumulative histogram of log((k-j) u) on a grid of 1e-4."""
    STEP, BINS = 1e-4, range(-9, 9)

    def __init__(self, k, u, kmin=30, kmax=4000, umin=None):
        s = (k >= kmin) & (k <= kmax) & (u >= (umin if umin is not None else 0))
        self.k, self.u = k[s].astype(float), u[s]
        self.lo = math.log(kmin * max(self.u.min(), 1.0)) if len(self.u) else 0
        hi = math.log(kmax * self.u.max() + 1) if len(self.u) else 1
        self.n = int((hi - self.lo) / self.STEP) + 2
        N = {}
        for m in range(self.BINS.start, self.BINS.stop + 1):
            q = (self.k - m) * self.u
            q = q[q > 0]
            i = np.clip(((np.log(q) - self.lo) / self.STEP).astype(np.int64) + 1, 0, self.n)
            N[m] = np.cumsum(np.bincount(i, minlength=self.n + 1))[:self.n]
        self.c = np.array([N[j + 1] - N[j] for j in self.BINS], float)      # rows: bins -8..7, columns: K grid
        # background of bin j: the bins 2 and 3 codes away on both sides (a smooth slope of the histogram cancels)
        self.z = np.zeros_like(self.c)
        for r in range(3, len(self.BINS) - 3):
            bg = (self.c[r - 3] + self.c[r - 2] + self.c[r + 2] + self.c[r + 3]) / 4
            self.z[r] = np.where(bg >= 30, (self.c[r] - bg) / np.sqrt(np.maximum(bg, 1)), 0)

    def K(self, i):
        return math.exp(self.lo + (i - 0.5) * self.STEP)

    def index(self, K):
        return np.clip(((np.log(K) - self.lo) / self.STEP).astype(np.int64) + 1, 0, self.n - 1)

    def free(self, bins=range(-6, 2)):
        """model-free: largest excess and largest deficit over all K and the bins where lines can sit"""
        rows = [self.BINS.index(b) for b in bins]
        z = self.z[rows]
        i, j = np.unravel_index(np.argmax(z), z.shape)
        p, q = np.unravel_index(np.argmin(z), z.shape)
        return (z[i, j], self.K(j), bins[i]), (z[p, q], self.K(q), bins[p])

    def model(self, sign=-1, lines=6, Agrid=None):
        """rounded radial multiplier 1 + sign u/A: z summed over lines 1..6 at K_j = A (j - phase), dimming in bin -j, brightening
        (empty code) in bin 1-j; best A. Lines are sharp, so the z of each bin is first maxed over +-0.3 % in K."""
        Agrid = Agrid if Agrid is not None else np.exp(np.arange(math.log(1e8), math.log(4e10), 1e-3))
        pad = 30
        tot, used = np.zeros(len(Agrid)), np.zeros(len(Agrid))
        per = []
        for j in range(1, lines + 1):
            b = -j if sign < 0 else 1 - j
            if b not in self.BINS or not 3 <= self.BINS.index(b) < len(self.BINS) - 3:
                break
            z = sign * -1 * self.z[self.BINS.index(b)] if sign > 0 else self.z[self.BINS.index(b)]
            zm = np.max(windows(np.pad(z, pad), 2 * pad + 1), axis=1)
            idx = self.index(Agrid * (j - (PHASE if sign < 0 else 0.5)))
            v = zm[idx]
            tot += v; used += v != 0
            per.append(v)
        score = tot / math.sqrt(lines)                   # all six lines count, so that one strong line cannot be taken for line 1
        i = int(np.argmax(score))
        return score[i], Agrid[i], [round(float(p[i]), 1) for p in per]


def inject(k, u, pct, sign=-1, scale=RC2):
    """a rounded multiplier 1 + sign pct% u/scale applied to the codes, rounded with the camera's phase: the control"""
    return np.floor(k * (1 + sign * pct / 100 * u / scale) + 1 - PHASE).astype(np.int64)


Z_MODEL, Z_FREE, Z_CONTROL = 12.0, 10.0, 20.0      # found (model) / found (model-free) / a control counts as seen; null: 6-8.5, 4-5.5
CONTROLS = (0.1, 0.3, 1.0)                          # injected percent at the corner (radial) or at the top edge (linear)


def ring_scan(k, x, y, ok, flat=True, max_median=1000):
    """radial (u = r^2) scan of one colour with the rounded-multiplier model and, in flats only, the model-free and non-radial
    (u = |y - yc|, |x - xc| per half) scans; each with an injected control. A dict, or the reason why the colour cannot be tested."""
    k, x, y = k[ok], x[ok], y[ok]
    inside = (k >= 30) & (k <= 4000)
    med = float(np.median(k))
    if inside.sum() < 2e6:
        return f'only {int(inside.sum())} pixels at 30-4000 codes above black'
    if med < 100:
        return f'too dark: median {med:.0f} codes above black before the gain, the scans need 100-1000'
    if med > max_median:
        return f"too bright: median {med:.0f} before the gain; above ~400 the camera's own lines are only partly doubled, use 100-{max_median}"
    r2 = (x - XC) ** 2 + (y - YC) ** 2
    L = Lines(k, r2, umin=300 ** 2)
    out = {'median': med, 'dim': L.model(-1), 'bright': L.model(+1), 'free': L.free() if flat else None}
    for pct in CONTROLS:
        Li = Lines(inject(k, r2, pct), r2, umin=300 ** 2)
        out['control'] = (pct, Li.model(-1, Agrid=np.exp(math.log(RC2 / (pct / 100)) + np.arange(-0.01, 0.0101, 1e-3)))[0])
        if out['control'][1] >= Z_CONTROL:
            break
    out['linear'] = out['linear_control'] = None
    if flat:                                         # a term linear in y (or x) dims one half and brightens the other
        out['linear'] = []
        for name, d in (('y', y - YC), ('x', x - XC)):
            for side in (-1, 1):
                s = np.sign(d) == side
                out['linear'].append((name + ('<' if side < 0 else '>') + 'c', Lines(k[s], np.abs(d[s]), umin=30).free()))
        s = (y - YC) < 0
        for pct in CONTROLS:
            Lt = Lines(inject(k, y - YC, pct, -1, scale=2008.0)[s], np.abs(y - YC)[s], umin=30)
            out['linear_control'] = (pct, Lt.free()[0][0])
            if out['linear_control'][1] >= Z_CONTROL:
                break
    return out


# ---------------------------------------------------------------- star eater
def stars(a, green, low):
    """per million: pixels above 2M - m and below 2m - M, per colour, leaving out pixels whose neighbours touch the floor"""
    hi, lo = neighbours(a, green)
    inner = np.zeros(a.shape, bool)
    inner[6:-6, 6:-6] = True
    yy, xx = np.indices(a.shape)
    masks = {'R': (yy % 2 == 0) & (xx % 2 == 0), 'G': green, 'B': (yy % 2 == 1) & (xx % 2 == 1)}
    out = {}
    for c, m in masks.items():
        s = inner & m & (lo > low)
        n = int(s.sum())
        out[c] = (n, 1e6 * (a > 2 * hi - lo)[s].sum() / max(n, 1), 1e6 * (a < 2 * lo - hi)[s].sum() / max(n, 1))
    return out


# ---------------------------------------------------------------- the two greens
def greens(a, low, top=15000):
    """G1 (red rows) against G2 (blue rows): level in 12 x 8 blocks, noise, and how much of the left and right neighbour in the
    same row (red for G1, blue for G2) is in each green, from differences of pixels next to each other in the colour plane.
    'detail' is the correlation of those differences between the greens: near 0 in a dark or a flat; in a scene the neighbour
    coefficients measure the picture and mean nothing. A front end that works per colour gives equal greens and no neighbour in them"""
    r, g1, g2, b = (a[oy::2, ox::2].astype(float) for oy, ox in ((0, 0), (0, 1), (1, 0), (1, 1)))
    h, w = g1.shape
    by, bx = h // 8, w // 12
    m = lambda p: p[:by * 8, :bx * 12].reshape(8, by, 12, bx).mean((1, 3))
    m1, m2 = m(g1), m(g2)
    level = np.abs(m2 - m1) / np.maximum(5.0, 0.05 * np.abs(m1 - BLACK))        # 1 = at the limit: 5 codes or 5 %
    out = {'level': float(np.median(m2 - m1)), 'level_worst': float(level.max()), 'at_floor': (float((g1 <= low).mean()),
                                                                                             float((g2 <= low).mean()))}

    def mad(d):
        return 1.4826 * float(np.median(np.abs(d - np.median(d))))

    ok = lambda p: (p > low + 2) & (p < top)
    d1, d2 = g1[:, 1:] - g1[:, :-1], g2[:, 1:] - g2[:, :-1]
    k1, k2 = ok(g1[:, 1:]) & ok(g1[:, :-1]), ok(g2[:, 1:]) & ok(g2[:, :-1])
    out['noise'] = (mad(d1[k1]) if k1.sum() > 10000 else None, mad(d2[k2]) if k2.sum() > 10000 else None)
    kk = k1 & k2                    # picture detail shows in both greens at once, noise does not
    out['detail'] = float(np.corrcoef(d1[kk], d2[kk])[0, 1]) if kk.sum() > 10000 else None

    def leak(g, n, left):
        """coefficients of the left and the right neighbour's difference in the green's difference. n = the other colour of the
        row; left = index in n of the left neighbour of g[j], minus j (G1: red R[j], 0; G2: blue B[j - 1], -1); the right is one on"""
        k = np.arange(0, g.shape[1] - 3)
        ga, gb = g[:, k + 1], g[:, k + 2]
        la, lb, ra, rb = n[:, k + 1 + left], n[:, k + 2 + left], n[:, k + 2 + left], n[:, k + 3 + left]
        keep = ok(ga) & ok(gb) & (la < top) & (lb < top) & (rb < top)
        if keep.sum() < 100000:
            return None
        x = np.stack([(lb - la)[keep], (rb - ra)[keep]], 1)
        x -= x.mean(0)
        y = (gb - ga)[keep]
        y = y - y.mean()
        co = np.linalg.solve(x.T @ x, x.T @ y)
        return float(co[0]), float(co[1]), int(keep.sum())

    out['g1_red'] = leak(g1, r, 0)
    out['g2_blue'] = leak(g2, b, -1)
    return out


# ---------------------------------------------------------------- listed pixels
FLASH_LISTS = 0x91E40000 - 0x91CA0000                       # front-end lists in the USB read 0x91CA0000, 0x360000
LIST_AT = ((0, 0x738C4), (0x7D24, 0x738C8), (0x14868, 0x738CC), (0x2AFEC, 0x738D0))   # (offset, count word) of lists 0-3
OFFSET = (-62, -60)                                         # row, column of the list in the picture


def pixel_list(path, which=0):
    """front-end list: 16-bit words, 0xE000 + row, then the columns in that row; sensor coordinates"""
    off, cnt = LIST_AT[which]
    with open(path, 'rb') as f:
        d = f.read()
    n = struct.unpack_from('<I', d, FLASH_LISTS + cnt)[0]
    row, out = None, []
    for v in struct.unpack_from(f'<{n}H', d, FLASH_LISTS + off):
        if v >= 0xE000:
            row = v & 0x1FFF
        elif row is not None:
            out.append((row + OFFSET[0], v + OFFSET[1]))
    p = np.array(out)
    return p[(p[:, 0] >= 0) & (p[:, 0] < H) & (p[:, 1] >= 2) & (p[:, 1] < W - 2)]


def mapped(a, lists, seed=1):
    """for each of the camera's lists (it picks one by ISO, shutter and temperature): share of listed pixels equal to the mean of
    their left and right same-colour neighbours, and listed pixels hot (median + 60, darks only); the same share at random positions"""
    def share(y, x):
        return float(np.mean(np.abs(a[y, x] - (a[y, x - 2] + a[y, x + 2]) / 2) < 0.6))
    rng = np.random.default_rng(seed)
    ry, rx = rng.integers(0, H, 40000), rng.integers(2, W - 2, 40000)
    med = float(np.median(a[::5, ::5]))
    per = [(share(p[:, 0], p[:, 1]), int((a[p[:, 0], p[:, 1]] > med + 60).sum()) if med < 700 else None, len(p),
            float(np.median(a[p[:, 0], p[:, 1]]) - med) if med < 700 else None) for p in lists]
    return per, share(ry, rx)


# ---------------------------------------------------------------- tables (read from the firmware file and the camera's flash)
DEFAULT_TABLE = 0x9138D0DC - 0x90020000                     # file offset of the default calibration table in block 1


def aperture_code(fnumber):
    """the record's aperture code, 24 a stop; 0x78 (f/5.6) without a CPU lens (deduced from photos)"""
    return 0x78 if not fnumber else 4 * round(12 * math.log2(fnumber))


def aperture_gains(block, code):
    """R, G, B of the gain loader's row for an aperture code (FUN_901ef67c: 17 rows of 4 words at +0x6000)"""
    limits = (0x20, 0x24, 0x28, 0x30, 0x38, 0x3C, 0x40, 0x48, 0x50, 0x54, 0x58, 0x60, 0x68, 0x6C, 0x70, 0x78)
    row = sum(code >= t for t in limits)
    r, g, b, _ = struct.unpack_from('<4I', block, DEFAULT_TABLE + 0x6000 + 16 * row)
    return r, g, b


def camera_factors(block, flash):
    """the camera's own red and blue factors (1C94, 1C98 = table +0xE6D0): the camera's table is found by its curve block"""
    key = block[DEFAULT_TABLE + 0x7E00:DEFAULT_TABLE + 0x7F00]
    i = flash.find(key)
    if i < 0:
        return None
    return struct.unpack_from('<2I', flash, i - 0x7E00 + 0xE6D0)


if __name__ == '__main__':
    import sys
    sys.exit(__doc__.strip())
