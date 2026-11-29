#!/usr/bin/env python3
"""Say which in-camera steps a D5300 NEF has been through, step by step, and whether that is what the firmware should show.

  rawcheck.py [--flash A.bin] [--expect stock|patch] [--no-rings] FILE.NEF [...]

      14-bit lossless or uncompressed files; needs rawpy, NumPy (work/venv) and exiftool.
      A.bin is your own camera's settings flash, read over USB: ptpread.py dump 0x91CA0000 0x360000 work/flash.bin --service
      (docs/emulation.md). It holds the serial number, so keep it in work/. With it the tool knows the camera's pixel lists and its own red
      and blue factors; the decoded firmware (work/D5300/block1_b930_103.bin, or $D5300_BLOCK) gives the aperture gains.
  --expect stock   stock firmware, or d5300-patch with its switch c1 "Bypass RAW corrections" Off
  --expect patch   d5300-patch with its switch On: star eater, mapped pixels and front-end pixel list off, floor 372, colour-shading
                   curves neutral, aperture gains 1; the ISO gain and the camera's red and blue gains stay

Each test prints its numbers, its state, and with --expect a verdict: PASS, FAIL or NOT TESTABLE with the reason. Nothing reads as a
pass by default: a test that the photo cannot answer says NOT TESTABLE.

  floor   smallest value; pile-up = more than 3x the count the next two codes predict there, and over 0.01 % of pixels. Cut share: the
          upper half mirrored (darks only). Stock floor 592 below ISO 6400, 584, 572, 544 from 6400, 12800, 25600; patch: 372.
          No pile-up and no value below the stock floor: "not reached" (NOT TESTABLE); use ISO 12800/25600 or 240 s darks.
  gain    per site R, G1, G2, B, fitted below the top 600 rows: one rounding, half up about black 600, of a Q12 gain n/4096; the number
          of codes the model gets wrong (0 expected, over 0.5 % = model does not fit). From ISO 6400 the sensor itself gives every second
          code: reported as "sensor step 2" apart from the front-end gain (odd rows of the top band "seen", or "mixed" where the blue
          curve flips parity). Stock: R and B scaled (and, with --flash and the firmware file, R/G and B/G as the table predicts, within
          0.1 %). A gain within 1.2 % of an integer is a ring source (level bias): one code every 1/d codes of level, d its distance from
          the integer. patch: R and B are the camera's own factors and green is 1.0000 below ISO 2500 (no level bias there); from ISO
          2500 the ratios to green. A short run of codes may fit several gains: they are printed, and a table value among them counts
          as a match.
  stars   per colour, per million pixels whose neighbours are not at the floor: above 2M - m and below 2m - M (M, m = largest and
          smallest same-colour neighbour: 8 at distance 2, for green also the 4 diagonal); colours with fewer than 20,000 such pixels
          are left out. On: green above < 20 and red, blue above < 150 (~40 remain, 1-5 codes over the limit); off: green above > 100
          or red, blue above > 500. Stock runs it from 1/4 s and above ISO 12800; patch: never.
  mapped  with --flash: for each of the camera's four front-end lists (it picks one per photo), the share of listed pixels that equal
          the mean of their left and right same-colour neighbours; the best of lists 0 and 1 counts (2 and 3 have 20 and 71 pixels).
          Against the same share at 40,000 random positions (chance, ~6 % in a dark). On: >= 40 % and chance + 20 %; off: <= chance
          + 2 %. In darks also the listed pixels above median + 60 ("hot") and their median offset. patch: off. Note: in one series of
          darks at 1/4 s and 2 s, taken a second apart, 6 of 10 had no list applied (photo), so judge this on several 1/30 s darks.
  greens  G1 against G2, expected equal with every firmware: mean level in 96 blocks (limit 5 codes or 5 % of the level above black;
          not judged when over 5 % of a green is at the floor), share at the floor (limit 25 % apart), noise (differences of
          neighbours in the colour plane, ratio within 0.8-1.25), and how much of the red or blue pixel to the left and right
          in the same row is found in each green (limit 0.1 between left and right;
          judged in darks and flats only, where the two greens' differences correlate below 0.1).
          A faulty earlier build of the patch, switch On, at f/5.6 and wider failed all of it: G2 = G2 - 4 x (blue to its right - black).
  rings   colours R, G1, B, codes before the gain (exact inverse); ISO 6400 and up NOT TESTABLE (sensor step 2). Exact counts of how
          many pixels sit d codes from code = K / u, d = -9..8, over all K (steps of 1e-4): a rounded multiplier doubles (dims) or
          empties (brightens) one code per line. Radial u = r^2 about (3007.5, 2007.5): model K_j = A (j - 0.4835), line j in bin -j,
          z of lines 1-6 summed / sqrt 6, FOUND at >= 12; model-free (largest |z| anywhere): FOUND at >= 10. Non-radial: u = |y - yc|,
          |x - xc| per half, model-free, FOUND at >= 10. Null maxima seen: model 6-8.5, model-free 4-5.5. Each scan repeats on the
          same pixels with an injected rounded multiplier (0.1, 0.3, 1 % at the corner or top edge) and states the smallest one seen at
          z >= 20; none: NOT TESTABLE. Model-free and non-radial scans need a flat (block means within 5 % of a smooth surface); in a
          scene only the radial model runs. Levels: median 100-1000 codes above black before the gain in blue, 100-4000 in red and
          green (above ~400 the camera's own lines are only partly doubled: the control, a perfect rounding, overstates the
          sensitivity there, and the output says so). Expected with stock: CPU lens, exit-pupil code 20-33 at f/2-f/5.6: blue
          A = 1.907e9; code 34 and up at f/2-f/5.6, and every CPU lens from f/5.7: 9.535e8 (+-2 %); otherwise (no CPU lens, or code < 20
          below f/5.7) none; wider than f/2: not known. Red and green never. patch: none anywhere. The verdict needs all three colours.

Reproduces (photos of one camera, stock image processing): floors 592/592/584/572/544 at ISO 2500-25600; R 1.14624, B 1.19360, ISO
2500/3200 green 1.05835/1.33081, 0 codes wrong; star eater off at 1/30 and 1/5 s, on from 1/4 s and at ISO 25600; listed pixels 78-91 %
against chance 6 %; blue A 9.53e8 (f/8 flats), 1.91e9 (f/3.5)."""
import os
import subprocess
import sys

from fwlib import D5300_BLOCK, take_option, usage

try:
    import numpy as np
    import rawpy
    import rawtests as rt
except ImportError:
    if '-h' in sys.argv or '--help' in sys.argv:
        usage(__doc__)
    sys.exit('needs rawpy and NumPy: run it with work/venv/bin/python')

# Steps in the order a bypass builds up; each includes the ones before. Only stock and patch can be chosen with --expect.
BUILDS = ('stock', 'filter', 'defects', 'floor', 'curves', 'patch', 'gains')
CHOICES = ('stock', 'patch')
NT, PASS, FAIL = 'NOT TESTABLE', 'PASS', 'FAIL'


def tags(f):
    names = ['ISO', 'ExposureTime', 'FNumber', 'ExitPupilPosition', 'BitsPerSample', 'NEFCompression']
    p = subprocess.run(['exiftool', '-T', '-n'] + ['-' + n for n in names] + [f], capture_output=True, text=True).stdout.strip().split('\t')
    out = {}
    for n, v in zip(names, p + [''] * len(names)):
        try:
            out[n] = float(v)
        except ValueError:
            out[n] = 0.0
    out['EP'] = round(2048 / out['ExitPupilPosition']) if out['ExitPupilPosition'] > 0 else 0
    return out


def after(build, step):
    return build is not None and BUILDS.index(build) >= BUILDS.index(step)


def stock_floor(iso):
    return 592 if iso < 6400 else 584 if iso < 12800 else 572 if iso < 25600 else 544


# ------------------------------------------------------------------ tests: each returns (text lines, state, verdict or None)
def floor_test(a, t, build):
    f = rt.floor(a, 2 if t['ISO'] >= 6400 else 1)
    sf = stock_floor(t['ISO'])
    cut = [v for v in f['cut'].values() if v is not None]
    text = f"{f['low']}: {100 * f['share']:.3f} % of pixels there, {100 * f['natural']:.3f} % expected from the next two codes -> " + \
           ('pile-up (a clamp)' if f['pileup'] else 'no pile-up') + (f"; est. {100 * max(cut):.3f} % cut" if f['pileup'] and cut else '')
    state = f"on at {f['low']}" if f['pileup'] else 'not reached' if f['low'] >= sf else f"none above {f['low']}"
    if build is None:
        return [text], state, None
    want = 372 if after(build, 'floor') else sf
    if f['pileup']:
        v = (PASS, f'pile-up at {want}') if f['low'] == want else (FAIL, f"pile-up at {f['low']}, expected {want}")
    elif f['low'] < sf:
        v = (PASS, f"values down to {f['low']}, below the stock floor {sf}") if after(build, 'floor') else \
            (FAIL, f"values down to {f['low']} below the stock floor {sf}")
    else:
        v = (NT, f"not reached: smallest value {f['low']}, no pile-up (take darks at ISO 12800/25600 or 240 s)")
    return [text], state, v


def gain_test(a, t, build, block, cam):
    res, text, bias = {}, [], []
    for c in ('R', 'G1', 'G2', 'B'):
        v, x, y = rt.channel(a, c)
        g = rt.gain(v, y, t['ISO'])
        res[c] = g
        if g is None:
            text.append(f'{c} ?')
            continue
        lo, hi = g['ties']
        text.append(f"{c} {g['n'] / 4096:.5f} ({g['wrong']} of {g['codes']} codes wrong" +
                    (f'; {lo / 4096:.5f}-{hi / 4096:.5f} fit as well)' if hi > lo else ')'))
        period = rt.level_bias(g['n'] * g['step'] / 4096)
        if period:
            first = period / 2
            bias.append(f"{c} x{g['n'] * g['step'] / 4096:.5f}: a one-code step every {period:.0f} codes of level (first at {first:.0f} codes above "
                        f"black, {100 / (first * g['n'] * g['step'] / 4096):.2f} % of the signal there)")
    lines = ['  '.join(text)]
    steps = {g['step'] for g in res.values() if g}
    if 2 in steps:
        how = {str(g['seen']) for g in res.values() if g and g['step'] == 2}
        lines.append('sensor step 2 (from ISO 6400 the sensor gives every second code; odd codes ' +
                     ('seen in the top band' if 'True' in how else 'mixed by a rounding before the gain' if 'mixed' in how else 'not seen: assumed') + ')')
    pred = None
    if block and res.get('G1') and res.get('R') and res.get('B'):
        ar, ag, ab = stock_ap = rt.aperture_gains(block, rt.aperture_code(t['FNumber']))
        if build == 'patch':                        # the stub writes 0x1000 to all four aperture gains
            ar = ag = ab = 4096
        cr, cb = cam if cam else (None, None)
        if cr and t['ISO'] < 2500:                 # no ISO gain yet: the table predicts the Q12 words themselves
            pred = {'R': round(ar * cr / 4096), 'B': round(ab * cb / 4096)}
            lines.append(f"table: R {pred['R'] / 4096:.5f} B {pred['B'] / 4096:.5f} G {ag / 4096:.5f} (aperture code "
                         f"{rt.aperture_code(t['FNumber']):#x}; camera {cr:#x}, {cb:#x})" +
                         ('' if ag == 4096 or res['G1']['codes'] > 4096 / (ag - 4096) else '; the green comb is longer than the populated codes'))
        elif cr:                                    # with the ISO gain: compare the ratios to green
            pred = {'R': ar * cr / (ag * 4096), 'B': ab * cb / (ag * 4096)}
            meas = {c: res[c]['n'] / res['G1']['n'] for c in 'RB'}
            lines.append(f"table: R/G {pred['R']:.5f} B/G {pred['B']:.5f} (aperture code {rt.aperture_code(t['FNumber']):#x}); "
                         f"measured {meas['R']:.5f}, {meas['B']:.5f}")
    lines += ['level bias: ' + b for b in bias]
    ok = [g for g in res.values() if g]
    fits = all(g['wrong'] <= 0.005 * g['codes'] for g in ok) and len(ok) == 4
    unity = fits and all(g['ties'][0] == 4096 for g in ok)
    can_be = lambda c, n: res[c]['ties'][0] - 1 <= n <= res[c]['ties'][1] + 1      # n is among the equally good fits
    state = '?' if not fits else 'off (front-end gain 1)' if unity else 'on'
    if build is None:
        return lines, state, None, bias, res
    if len(ok) < 4:
        return lines, state, (NT, 'fewer than 60 populated codes in a site (a short dark at low ISO)'), bias, res
    if not fits:
        return lines, state, (NT, 'the one-rounding model leaves over 0.5 % of codes wrong'), bias, res
    if after(build, 'gains'):
        v = (PASS, 'front-end gain 1.0000 in R, G1, G2, B') if unity else (FAIL, 'a site is still scaled')
    elif unity or res['R']['n'] == 4096 or res['B']['n'] == 4096:
        v = (FAIL, 'R or B not scaled')
    elif build == 'patch' and t['ISO'] < 2500 and not (can_be('G1', 4096) and can_be('G2', 4096)):
        v = (FAIL, 'green is scaled below ISO 2500: the aperture gain is not 1')
    elif pred and t['ISO'] < 2500 and not all(can_be(c, pred[c]) for c in 'RB'):
        v = (FAIL, 'R or B differ from the table by more than 1/4096')
    elif pred and t['ISO'] >= 2500 and any(abs(res[c]['n'] / res['G1']['n'] / pred[c] - 1) > 0.001 for c in 'RB'):
        v = (FAIL, 'R/G or B/G differ from the table by more than 0.1 %')
    else:
        what = 'stock gains' if build != 'patch' else "the camera's red and blue gains, aperture gains 1"
        if build == 'patch' and pred and stock_ap[1] != 4096 and t['ISO'] < 2500 and can_be('G1', stock_ap[1]):
            what += f' (green: too few codes to tell 1 from the stock x{stock_ap[1] / 4096:.5f})'
        v = (PASS, what + (', as the table predicts' if pred else ' (no --flash: not compared with the table)'))
    return lines, state, v, bias, res


def stars_test(a, t, build):
    green = np.zeros(a.shape, bool)
    green[0::2, 1::2] = green[1::2, 0::2] = True
    s = rt.stars(a, green, int(a.min()))
    text = 'per million above 2M-m / below 2m-M: ' + ', '.join(f'{c} {up:.1f} / {lo:.1f}' for c, (n, up, lo) in s.items())
    use = {c: v for c, v in s.items() if v[0] >= 20000}           # colours with enough pixels whose neighbours are above the floor
    text += '; usable pixels ' + ', '.join(f'{c} {n}' for c, (n, _, _) in s.items())
    if not use:
        return [text], '?', (NT, 'fewer than 20,000 pixels per colour with neighbours above the floor') if build else None
    g = use['G'][1] if 'G' in use else None
    rb = max([use[c][1] for c in 'RB' if c in use], default=None)
    on = (g is None or g < 20) and (rb is None or rb < 150)
    off = (g is not None and g > 100) or (rb is not None and rb > 500)
    state = 'on' if on else 'off' if off else '?'
    if build is None:
        return [text], state, None
    runs = not after(build, 'filter') and (t['ExposureTime'] >= 0.25 or t['ISO'] > 12800)
    want = 'on' if runs else 'off'
    if state == '?':
        return [text], state, (NT, 'above-limit rates between the on (G < 20, RB < 150) and off (G > 100 or RB > 500) levels')
    return [text], state, (PASS, f'{want}, as {build} at {t["ExposureTime"]:g} s, ISO {t["ISO"]:g}') if state == want else \
        (FAIL, f'{state}, expected {want}')


def mapped_test(a, listed, build):
    if listed is None:
        return ['(no --flash)'], '?', (NT, 'needs --flash A.bin for the list') if build else None
    per, chance = rt.mapped(a, listed)
    i = max(range(len(per)), key=lambda j: per[j][0] if per[j][2] >= 500 else -1)     # the list the camera used (lists 2, 3 are tiny)
    share, hot, n, warm = per[i]
    text = f'list {i}: {100 * share:.1f} % of {n} listed pixels are the mean of left and right (lists 0-3: ' + \
           ', '.join(f'{100 * s:.0f} %' for s, _, _, _ in per) + f'); chance here {100 * chance:.1f} %; ' + \
           (f'{hot} of list {i} hot, their median {warm:+.0f} codes from the frame\'s' if hot is not None else 'not a dark: hot not counted')
    state = 'on' if share >= max(0.4, chance + 0.2) else 'off' if share <= chance + 0.02 else '?'
    if build is None:
        return [text], state, None
    want = 'off' if after(build, 'defects') else 'on'
    if state == '?':
        return [text], state, (NT, 'between chance + 2 % and the on level')
    return [text], state, (PASS, want) if state == want else (FAIL, f'{state}, expected {want}')


def greens_test(a, build):
    g = rt.greens(a, int(a.min()))
    n1, n2 = g['noise']
    text = [f"G2 - G1 in 96 blocks: median {g['level']:+.2f} codes, worst block {g['level_worst']:.2f} of the limit (5 codes or 5 %); "
            f"at the floor: G1 {100 * g['at_floor'][0]:.1f} %, G2 {100 * g['at_floor'][1]:.1f} %; noise of neighbour differences: " +
            (f'G1 {n1:.2f}, G2 {n2:.2f}' if n1 and n2 else 'too few pixels above the floor')]
    leaks = []
    plain = g['detail'] is not None and g['detail'] < 0.1
    for name, key in (('red in G1', 'g1_red'), ('blue in G2', 'g2_blue')):
        if g[key] and plain:
            text.append(f'{name}: left {g[key][0]:+.3f}, right {g[key][1]:+.3f} per code of the neighbour ({g[key][2]} pixels)')
            leaks.append(g[key][1] - g[key][0])
        elif g[key] and g['detail'] is not None:
            text.append(f"{name}: not judged, the frame has picture detail (greens correlate at {g['detail']:.2f}); use a dark or a flat")
        else:
            text.append(f'{name}: too few pixels above the floor')
    bad = []
    clipped = max(g['at_floor']) > 0.05                     # a floor that cuts into the noise shifts the two means unequally
    if g['level_worst'] > 1 and not clipped:
        bad.append('levels differ')
    if abs(g['at_floor'][0] - g['at_floor'][1]) > 0.25:
        bad.append('one green sits at the floor')
    if n1 and n2 and not 0.8 < n2 / n1 < 1.25:
        bad.append(f'noise ratio G2/G1 {n2 / n1:.2f}')
    if any(abs(x) > 0.1 for x in leaks):
        bad.append('a neighbour leaks into a green')
    tested = bool(n1 and n2) or bool(bad)
    state = 'differ' if bad else 'equal' if tested else '?'
    if build is None:
        return text, state, None
    if state == '?':
        return text, state, (NT, 'too few green pixels above the floor')
    return text, state, (PASS, 'equal' + (', no neighbour in them' if leaks else '')) if not bad else (FAIL, '; '.join(bad))


def expected_ring(t, build):
    """(A, why) for the blue curve this photo should show, None for none, 'unknown' where the table has other terms"""
    if after(build, 'curves'):
        return None, 'curves neutral'
    code = rt.aperture_code(t['FNumber'])          # no CPU lens: 0x78
    if code >= 0x79:
        return 9.535e8, 'f/5.7 and up: one set of curves for every exit pupil'
    if t['EP'] < 20:
        return None, 'no CPU lens or exit-pupil code below 20: no radial term in the table'
    if code >= 0x30:
        return (1.907e9 if t['EP'] < 34 else 9.535e8), 'f/2-f/5.6'
    return 'unknown', 'wider than f/2'


def rings_test(a, t, gains, build):
    if t['ISO'] >= 6400:
        return ['ISO 6400 and up: the sensor step 2 hides single-code doubling'], '?', (NT, 'ISO 6400 and up') if build else None
    flat = rt.flatness(a) < 0.05
    lines, verdicts, found_any = [], [], False
    want, why = expected_ring(t, build) if build else (None, '')
    for c in ('R', 'G1', 'B'):
        g = gains.get(c)
        if not g or g['wrong'] > 0.005 * g['codes']:
            why = 'too few populated codes for the gain fit: a dark?' if not g else 'the gain model does not fit, no exact pre-gain codes'
            lines.append(f'{c}: NOT TESTABLE ({why})'); verdicts.append(NT); continue
        v, x, y = rt.channel(a, c)
        k, ok = rt.pre_gain(v, g['n'])
        r = rt.ring_scan(k, x, y, ok, flat, 1000 if c == 'B' else 4000)
        if isinstance(r, str):
            lines.append(f'{c}: NOT TESTABLE ({r})'); verdicts.append(NT); continue
        (zd, Ad, per), (zb, Ab, _) = r['dim'], r['bright']
        free = max(abs(r['free'][0][0]), abs(r['free'][1][0])) if r['free'] else None
        pc, zc = r['control']
        sens = zc >= rt.Z_CONTROL
        found = zd >= rt.Z_MODEL or zb >= rt.Z_MODEL or (free is not None and free >= rt.Z_FREE)
        found_any |= found
        if zd >= rt.Z_MODEL and zd >= zb:
            what = f'FOUND rounded dimming multiplier, A = {Ad:.4g} ({100 * rt.RC2 / Ad:.2f} % at the corner), z {zd:.1f}, lines 1-6 z {per}'
        elif zb >= rt.Z_MODEL:
            what = f'FOUND rounded brightening multiplier, A = {Ab:.4g}, z {zb:.1f}'
        elif found:
            what = f'FOUND a rounding line outside the radial model (model-free |z| {free:.1f})'
        else:
            what = f"none (model z {max(zd, zb):.1f}" + (f', model-free |z| {free:.1f}' if free is not None else '') + ')'
        what += f'; control {pc:g} % at the corner ' + (f'seen at z {zc:.0f}' if sens else f'only z {zc:.0f}: insensitive')
        if r['linear'] is not None:
            zl = max(max(abs(f[0][0]), abs(f[1][0])) for _, f in r['linear'])
            lpc, lzc = r['linear_control']
            what += f"; non-radial {'FOUND' if zl >= rt.Z_FREE else 'none'} (|z| {zl:.1f}, control {lpc:g} % at the edge z {lzc:.0f})"
            found_any |= zl >= rt.Z_FREE
        else:
            what += '; non-radial NOT TESTABLE (a scene, not a flat)'
        lines.append(f'{c}: {what}  [median {r["median"]:.0f} before the gain' +
                     (': above 400 the control overstates the sensitivity to the camera-like partial rounding]' if r['median'] > 400 else ']'))
        if not build:
            continue
        expect_ring = c == 'B' and want not in (None,)
        if c == 'B' and want == 'unknown':
            verdicts.append(PASS if sens or found else NT)
        elif expect_ring:
            ok_A = zd >= rt.Z_MODEL and abs(Ad / want - 1) < 0.02
            verdicts.append(PASS if ok_A else FAIL if sens else NT)
        else:
            lin_found = r['linear'] is not None and max(max(abs(f[0][0]), abs(f[1][0])) for _, f in r['linear']) >= rt.Z_FREE
            verdicts.append(FAIL if (found or lin_found) else PASS if sens else NT)
    state = 'on' if found_any else 'off' if lines and all('none' in l for l in lines) else '?'
    if not build:
        return lines, state, None
    if FAIL in verdicts:
        v = (FAIL, f'blue expected {want:.4g} ({why})' if isinstance(want, float) else f'a rounding line where none is expected ({why})')
    elif all(x == PASS for x in verdicts) and len(verdicts) == 3:
        v = (PASS, (f'blue A {want:.4g} found ({why})' if isinstance(want, float) else f'no lines in R, G, B ({why})') +
             ('' if flat else '; radial only, the non-radial scan needs a flat'))
    else:
        v = (NT, 'a colour could not be tested (see above)')
    return lines, state, v


def report(f, listed, build, block, cam, rings=True, a=None, t=None):
    """a, t: a pixel array and its tags instead of reading f (for synthetic controls)"""
    if a is None:
        t = tags(f)
        with rawpy.imread(f) as raw:
            a = raw.raw_image.astype(np.int64)
    print(f"{os.path.basename(f)}  ISO {t['ISO']:g}  {t['ExposureTime']:g} s  f/{t['FNumber']:g}  exit-pupil code {t['EP']}  black: " +
          ', '.join(f'{c} {rt.channel(a, c)[0].mean():.2f}' for c in ('R', 'G1', 'G2', 'B')))
    if t['BitsPerSample'] != 14 or t['NEFCompression'] in (1, 4):
        why = '12-bit file' if t['BitsPerSample'] != 14 else 'lossy file'
        print(f'  {why}: not supported (the tests need 14-bit lossless or uncompressed data)')
        print('  summary  ' + ' | '.join(f'{n} {NT} ({why})' for n in ('floor', 'gain', 'stars', 'mapped', 'greens', 'rings')))
        return
    out = []
    lines, state, v = floor_test(a, t, build); out.append(('floor', lines, state, v))
    lines, state, v, bias, gains = gain_test(a, t, build, block, cam); out.append(('gain', lines, state, v))
    lines, state, v = stars_test(a, t, build); out.append(('stars', lines, state, v))
    lines, state, v = mapped_test(a, listed, build); out.append(('mapped', lines, state, v))
    lines, state, v = greens_test(a, build); out.append(('greens', lines, state, v))
    if rings:
        lines, state, v = rings_test(a, t, gains, build); out.append(('rings', lines, state, v))
    for name, lines, state, v in out:
        print(f'  {name:7} ' + lines[0] + f' -> {state}')
        for l in lines[1:]:
            print(f'          {l}')
    summary = [f'{n} {v[0]} ({v[1]})' if v else f'{n} {s}' for n, _, s, v in out]
    no_bias = after(build, 'gains') or (build == 'patch' and t['ISO'] < 2500)
    lb = 'level bias ' + ((FAIL if no_bias else 'present') if bias else (PASS if build else 'none'))
    print('  summary  ' + ' | '.join(summary + [lb]))


if __name__ == '__main__':
    args = sys.argv[1:]
    flash = take_option(args, '--flash', '')
    build = take_option(args, '--expect', None)
    rings = '--no-rings' not in args
    args = [x for x in args if x != '--no-rings']
    if not args or '-h' in args or '--help' in args or (build and build not in CHOICES):
        usage(__doc__)
    block = open(D5300_BLOCK, 'rb').read() if os.path.exists(D5300_BLOCK) else None
    for name in [flash] * bool(flash) + args:
        if not os.path.exists(name):
            sys.exit(f'{name} not found' + (' (the --flash file is read from your own camera: see -h)' if name == flash else ''))
    listed = [rt.pixel_list(flash, i) for i in range(4)] if flash else None
    cam = rt.camera_factors(block, open(flash, 'rb').read()) if flash and block else None
    for name in args:
        report(name, listed, build, block, cam, rings)
