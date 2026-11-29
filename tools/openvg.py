"""A small OpenVG 1.1 software renderer in numpy: the part of the API that the D5300's user interface uses.

Written from the public OpenVG 1.1 specification; it holds no firmware code. Colours are kept premultiplied as float32
RGBA. Row 0 of every surface and image is the bottom row, as in OpenVG. guiemu.py connects it to the emulated firmware."""
import math

import numpy as np

# matrix modes
PATH, IMAGE, FILL_PAINT, STROKE_PAINT, GLYPH = 0x1400, 0x1401, 0x1402, 0x1403, 0x1404
MATRIX_MODE, FILL_RULE, BLEND_MODE, IMAGE_MODE, SCISSOR_RECTS = 0x1100, 0x1101, 0x1104, 0x1105, 0x1106
LINE_WIDTH, CAP, JOIN, MITER, DASH = 0x1110, 0x1111, 0x1112, 0x1113, 0x1114
CLEAR_COLOR, GLYPH_ORIGIN, SCISSORING, COLOR_TRANSFORM, COLOR_VALUES = 0x1121, 0x1122, 0x1131, 0x1170, 0x1171
EVEN_ODD, STROKE, FILL = 0x1900, 1, 2
IDENTITY = np.eye(3)


def unpack(raw, fmt, w, h, stride):
    """Convert pixels in memory to premultiplied float RGBA, shape (h, w, 4). Unknown formats give None."""
    kind, order = fmt & 0x3F, fmt >> 6 & 3
    rows = lambda size: np.lib.stride_tricks.as_strided(
        np.frombuffer(raw, np.uint8), (h, w * size), (stride, 1)).copy()
    out = np.ones((h, w, 4), np.float32)
    if kind in (0, 1, 2, 7, 8, 9):
        # names give the channels from the top byte down; memory is little-endian
        channels = {0: 'RGBA', 1: 'ARGB', 2: 'BGRA', 3: 'ABGR'}[order][::-1]
        px = rows(4).reshape(h, w, 4).astype(np.float32) / 255
        for i, c in enumerate(channels):
            out[..., 'RGBA'.index(c)] = px[..., i]
        if kind in (0, 7):
            out[..., 3] = 1
        if kind not in (2, 9):
            out[..., :3] *= out[..., 3:]
        return out
    if kind in (3, 4, 5):
        v = rows(2).view('<u2').reshape(h, w)
        bits = {3: (5, 6, 5, 0), 4: (5, 5, 5, 1), 5: (4, 4, 4, 4)}[kind]
        order = {0: 'RGBA', 1: 'ARGB', 2: 'BGRA', 3: 'ABGR'}[order]
        pos = 16
        for c in order:
            n = bits['RGBA'.index(c)]
            if n:
                pos -= n
                out[..., 'RGBA'.index(c)] = ((v >> pos) & ((1 << n) - 1)) / float((1 << n) - 1)
        out[..., :3] *= out[..., 3:]
        return out
    if kind in (6, 10):
        out[..., :3] = rows(1)[..., None] / 255.0
        return out
    if kind == 11:
        out[...] = rows(1)[..., None] / 255.0
        return out
    if kind in (12, 13):
        v = np.lib.stride_tricks.as_strided(np.frombuffer(raw, np.uint8), (h, (w + 7) // 8), (stride, 1))
        bit = np.unpackbits(v.copy(), axis=1, bitorder='little')[:, :w].astype(np.float32)
        if kind == 12:
            out[..., :3] = bit[..., None]
        else:
            out[...] = bit[..., None]
        return out
    if kind == 14:
        v = np.lib.stride_tricks.as_strided(np.frombuffer(raw, np.uint8), (h, (w + 1) // 2), (stride, 1))
        out[...] = (np.stack([v & 15, v >> 4], -1).reshape(h, -1)[:, :w] / 15.0)[..., None]
        return out
    return None


def pack(px, fmt):
    """Convert premultiplied float RGBA to bytes per row for the 32-bit, L_8 and A_8 formats, else return None."""
    kind, order = fmt & 0x3F, fmt >> 6 & 3
    p = px.copy()
    if kind in (0, 1, 2, 7, 8, 9):
        if kind in (0, 1, 7, 8):
            p[..., :3] /= np.maximum(p[..., 3:], 1 / 255)
        if kind in (0, 7):
            p[..., 3] = 1
        channels = {0: 'RGBA', 1: 'ARGB', 2: 'BGRA', 3: 'ABGR'}[order][::-1]
        return (np.stack([p[..., 'RGBA'.index(c)] for c in channels], -1).clip(0, 1) * 255 + 0.5).astype(np.uint8).reshape(px.shape[0], -1)
    if kind in (6, 10):
        return ((p[..., :3] @ [0.2126, 0.7152, 0.0722]).clip(0, 1) * 255 + 0.5).astype(np.uint8)
    if kind == 11:
        return (p[..., 3].clip(0, 1) * 255 + 0.5).astype(np.uint8)
    return None


class Path:
    def __init__(self, datatype=3, scale=1.0, bias=0.0):
        self.datatype, self.scale, self.bias = datatype, scale, bias
        self.segments, self.coords = [], []

    COUNT = {0: 0, 2: 2, 4: 2, 6: 1, 8: 1, 10: 4, 12: 6, 14: 2, 16: 4, 18: 5, 20: 5, 22: 5, 24: 5}

    def append(self, segments, data):
        self.segments += list(segments)
        self.coords += [v * self.scale + self.bias for v in data]

    def flatten(self, curve=16):
        """Closed or open polylines: list of (points, closed)."""
        out, cur, pen, start, ctrl, i, n = [], [], (0.0, 0.0), (0.0, 0.0), (0.0, 0.0), 0, self.coords

        def line(p):
            nonlocal pen, cur
            if not cur:
                cur = [pen]
            cur.append(p)
            pen = p

        def finish(closed):
            nonlocal cur
            if len(cur) > 1:
                out.append((cur, closed))
            cur = []

        for seg in self.segments:
            cmd, rel = seg & 0x1E, seg & 1
            k = self.COUNT[cmd]
            c = n[i:i + k]
            i += k
            ox, oy = pen if rel else (0.0, 0.0)
            if cmd == 0:
                finish(True)
                pen = ctrl = start
            elif cmd == 2:
                finish(False)
                pen = start = ctrl = (c[0] + ox, c[1] + oy)
            elif cmd in (4, 6, 8):
                p = (c[0] + ox, c[1] + oy) if cmd == 4 else (c[0] + ox, pen[1]) if cmd == 6 else (pen[0], c[0] + oy)
                line(p)
                ctrl = p
            elif cmd in (10, 14):
                p0 = pen
                if cmd == 10:
                    p1, p2 = (c[0] + ox, c[1] + oy), (c[2] + ox, c[3] + oy)
                else:
                    p1, p2 = (2 * pen[0] - ctrl[0], 2 * pen[1] - ctrl[1]), (c[0] + ox, c[1] + oy)
                for t in np.linspace(0, 1, curve + 1)[1:]:
                    a, b, d = (1 - t) ** 2, 2 * t * (1 - t), t * t
                    line((a * p0[0] + b * p1[0] + d * p2[0], a * p0[1] + b * p1[1] + d * p2[1]))
                ctrl = p1
            elif cmd in (12, 16):
                p0 = pen
                if cmd == 12:
                    p1, p2, p3 = (c[0] + ox, c[1] + oy), (c[2] + ox, c[3] + oy), (c[4] + ox, c[5] + oy)
                else:
                    p1, p2, p3 = (2 * pen[0] - ctrl[0], 2 * pen[1] - ctrl[1]), (c[0] + ox, c[1] + oy), (c[2] + ox, c[3] + oy)
                for t in np.linspace(0, 1, curve + 1)[1:]:
                    a, b, d, f = (1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t * t * (1 - t), t ** 3
                    line((a * p0[0] + b * p1[0] + d * p2[0] + f * p3[0], a * p0[1] + b * p1[1] + d * p2[1] + f * p3[1]))
                ctrl = p2
            else:
                end = (c[3] + ox, c[4] + oy)
                for p in arc(pen, end, c[0], c[1], c[2], cmd):
                    line(p)
                ctrl = end
        finish(False)
        return out

    def bounds(self, matrix):
        pts = [p for poly, _ in self.flatten() for p in poly]
        if not pts:
            return 0.0, 0.0, -1.0, -1.0
        a = np.array(apply(matrix, pts))
        lo, hi = a.min(0), a.max(0)
        return float(lo[0]), float(lo[1]), float(hi[0] - lo[0]), float(hi[1] - lo[1])


def arc(p0, p1, rh, rv, rot, cmd, steps=32):
    """Points of an elliptical arc. cmd: 18 small counter-clockwise, 20 small clockwise, 22 large ccw, 24 large cw."""
    rh, rv = abs(rh), abs(rv)
    if not rh or not rv or p0 == p1:
        return [p1]
    phi = math.radians(rot)
    cs, sn = math.cos(phi), math.sin(phi)
    unit = lambda p: ((p[0] * cs + p[1] * sn) / rh, (-p[0] * sn + p[1] * cs) / rv)
    a, b = unit(p0), unit(p1)
    dx, dy = b[0] - a[0], b[1] - a[1]
    d2 = dx * dx + dy * dy
    mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
    h = math.sqrt(max(0.0, 1 / d2 - 0.25))
    ccw, large = cmd in (18, 22), cmd in (22, 24)
    sign = 1 if ccw != large else -1
    cx, cy = mx - sign * h * dy, my + sign * h * dx
    if d2 > 4:                                   # radii too small: scale up so that the points are a diameter
        cx, cy = mx, my
    t0, t1 = math.atan2(a[1] - cy, a[0] - cx), math.atan2(b[1] - cy, b[0] - cx)
    if ccw and t1 < t0:
        t1 += 2 * math.pi
    if not ccw and t1 > t0:
        t1 -= 2 * math.pi
    r = math.hypot(a[0] - cx, a[1] - cy)
    out = []
    for k in range(1, steps + 1):
        t = t0 + (t1 - t0) * k / steps
        x, y = (cx + r * math.cos(t)) * rh, (cy + r * math.sin(t)) * rv
        out.append((x * cs - y * sn, x * sn + y * cs))
    out[-1] = p1
    return out


class Yuv:
    """Pixels of a 4:2:2 image in memory (bytes Y Cb Y Cr), converted when they are read, because such images are photos of 24 million pixels."""

    def __init__(self, raw, w, h, stride, x=0, y=0):
        self.rows = np.lib.stride_tricks.as_strided(raw, (h, stride), (stride, 1)) if raw.ndim == 1 else raw
        self.shape, self.x, self.y = (h, w, 4), x, y

    def __getitem__(self, key):
        v, u = key
        if isinstance(v, slice):
            y, h, _ = v.indices(self.shape[0])
            x, w, _ = u.indices(self.shape[1])
            return Yuv(self.rows, w - x, h - y, 0, self.x + x, self.y + y)
        v, u = v + self.y, u + self.x
        luma, cb, cr = (self.rows[v, c].astype(np.float32) for c in (2 * u, 4 * (u // 2) + 1, 4 * (u // 2) + 3))
        cb, cr = cb - 128, cr - 128
        out = np.stack([luma + 1.402 * cr, luma - 0.344 * cb - 0.714 * cr, luma + 1.772 * cb, np.full(luma.shape, 255, np.float32)], -1)
        return out.clip(0, 255) / 255


class Image:
    def __init__(self, fmt, w, h, px=None):
        self.fmt, self.w, self.h = fmt, w, h
        self.px = px if px is not None else np.zeros((h, w, 4), np.float32)
        self.unknown = False                     # pixels were in memory that the dump does not hold


class Paint:
    def __init__(self):
        self.kind, self.color, self.pattern, self.tiling = 0x1B00, (0.0, 0.0, 0.0, 1.0), None, 0x1D00


class Surface:
    def __init__(self, image):
        self.image = image


class Context:
    def __init__(self):
        self.matrix = {m: IDENTITY.copy() for m in (PATH, IMAGE, FILL_PAINT, STROKE_PAINT, GLYPH)}
        self.v = {MATRIX_MODE: PATH, FILL_RULE: EVEN_ODD, BLEND_MODE: 0x2001, IMAGE_MODE: 0x1F00, SCISSORING: 0, LINE_WIDTH: 1.0,
                  CAP: 0x1700, JOIN: 0x1800, MITER: 4.0, DASH: [], SCISSOR_RECTS: [], CLEAR_COLOR: [0.0] * 4, GLYPH_ORIGIN: [0.0, 0.0],
                  COLOR_TRANSFORM: 0, COLOR_VALUES: [1.0] * 4 + [0.0] * 4, 0x1165: 4096, 0x1166: 4096, 0x1167: 1 << 24, 0x1168: 1 << 26}
        self.paint = {FILL: None, STROKE: None}

    def mat(self):
        return self.matrix[self.v[MATRIX_MODE]]

    def mul(self, m):
        mode = self.v[MATRIX_MODE]
        self.matrix[mode] = self.matrix[mode] @ np.array(m, float)


def coverage(polys, w, h, even_odd):
    """Anti-aliased coverage of closed polygons in device space: (x0, y0, array), or None."""
    edges = []
    for p in polys:
        for (xa, ya), (xb, yb) in zip(p, p[1:] + p[:1]):
            if ya != yb:
                edges.append((xa, ya, xb, yb))
    if not edges:
        return None
    e = np.array(edges)
    x0, x1 = max(0, math.floor(min(e[:, 0].min(), e[:, 2].min()))), min(w, math.ceil(max(e[:, 0].max(), e[:, 2].max())))
    y0, y1 = max(0, math.floor(min(e[:, 1].min(), e[:, 3].min()))), min(h, math.ceil(max(e[:, 1].max(), e[:, 3].max())))
    if x1 <= x0 or y1 <= y0:
        return None
    sub, n = 4, x1 - x0
    out = np.zeros((y1 - y0, n + 1), np.float32)
    for row in range(y1 - y0):
        acc = out[row]
        for s in range(sub):
            y = y0 + row + (s + 0.5) / sub
            hit = ((e[:, 1] <= y) & (e[:, 3] > y)) | ((e[:, 3] <= y) & (e[:, 1] > y))
            if not hit.any():
                continue
            g = e[hit]
            xs = g[:, 0] + (y - g[:, 1]) * (g[:, 2] - g[:, 0]) / (g[:, 3] - g[:, 1]) - x0
            wind = np.where(g[:, 3] > g[:, 1], 1, -1)
            order = np.argsort(xs, kind='stable')
            count, begin = 0, 0.0
            for k in order:
                before = count
                count += 1 if even_odd else int(wind[k])
                a, b = (before % 2, count % 2) if even_odd else (before, count)
                if not a and b:
                    begin = xs[k]
                elif a and not b:
                    span(acc, begin, xs[k], n, 1 / sub)
    return x0, y0, np.clip(out[:, :n], 0, 1)


def span(acc, a, b, n, weight):
    a, b = min(max(a, 0.0), n), min(max(b, 0.0), n)
    if b <= a:
        return
    ia, ib = int(a), int(b)
    if ia == ib:
        acc[ia] += (b - a) * weight
        return
    acc[ia] += (ia + 1 - a) * weight
    acc[ia + 1:ib] += weight
    acc[ib] += (b - ib) * weight


def apply(m, pts):
    a = np.array(pts, float)
    q = a @ m[:2, :2].T + m[:2, 2]
    return [(float(x), float(y)) for x, y in q]


class Renderer:
    """Draws with the state of a Context into an Image."""

    def __init__(self, log=print):
        self.log = log

    def clip(self, ctx, target, x0, y0, shape):
        """Coverage factor from the scissor rectangles, or None when nothing is clipped."""
        if not ctx.v[SCISSORING]:
            return None
        mask = np.zeros(shape, np.float32)
        r = ctx.v[SCISSOR_RECTS]
        for x, y, w, h in zip(r[0::4], r[1::4], r[2::4], r[3::4]):
            mask[max(0, y - y0):max(0, y + h - y0), max(0, x - x0):max(0, x + w - x0)] = 1
        return mask

    def colour(self, ctx, px):
        if not ctx.v[COLOR_TRANSFORM]:
            return px
        v = np.array(ctx.v[COLOR_VALUES], np.float32)
        straight = px.copy()
        straight[..., :3] /= np.maximum(px[..., 3:], 1e-6)
        straight = np.clip(straight * v[:4] + v[4:], 0, 1)
        straight[..., :3] *= straight[..., 3:]
        return straight

    def blend(self, ctx, target, x0, y0, src, cov):
        """src: premultiplied (h, w, 4); cov: (h, w) or None."""
        h, w = src.shape[:2]
        if x0 < 0 or y0 < 0 or x0 + w > target.w or y0 + h > target.h:
            ax, ay = max(0, -x0), max(0, -y0)
            bx, by = min(w, target.w - x0), min(h, target.h - y0)
            if bx <= ax or by <= ay:
                return
            src = src[ay:by, ax:bx]
            cov = None if cov is None else cov[ay:by, ax:bx]
            x0, y0 = x0 + ax, y0 + ay
            h, w = src.shape[:2]
        mask = self.clip(ctx, target, x0, y0, (h, w))
        cov = mask if cov is None else cov if mask is None else cov * mask
        dst = target.px[y0:y0 + h, x0:x0 + w]
        sa, da, mode = src[..., 3:], dst[..., 3:], ctx.v[BLEND_MODE]
        if mode == 0x2000:
            res = src
        elif mode == 0x2002:
            res = dst + src * (1 - da)
        elif mode == 0x2003:
            res = src * da
        elif mode == 0x2004:
            res = dst * sa
        elif mode == 0x2005:
            res = src * (1 - da) + dst * (1 - sa) + src * dst
        elif mode == 0x2006:
            res = src + dst - src * dst
        elif mode == 0x2009:
            res = np.minimum(1, src + dst)
        else:
            if mode != 0x2001:
                self.log(f'blend mode {mode:#x} drawn as source over')
            res = src + dst * (1 - sa)
        if cov is not None:
            res = dst + (res - dst) * cov[..., None]
        dst[...] = res

    def paint_pixels(self, ctx, which, x0, y0, w, h):
        p = ctx.paint[which] or Paint()
        if p.kind == 0x1B03 and p.pattern is not None:
            m = ctx.matrix[PATH] @ ctx.matrix[FILL_PAINT if which == FILL else STROKE_PAINT]
            return self.sample(p.pattern, m, x0, y0, w, h, repeat=p.tiling in (0x1D02, 0x1D03))[0]
        if p.kind not in (0x1B00, 0x1B03):
            self.log(f'paint type {p.kind:#x} drawn as its colour')
        out = np.empty((h, w, 4), np.float32)
        r, g, b, a = p.color
        out[...] = (r * a, g * a, b * a, a)
        return out

    def sample(self, img, m, x0, y0, w, h, repeat=False):
        """Pixels of an image under matrix m, for a device rectangle: (premultiplied, inside mask)."""
        inv = np.linalg.inv(m)
        yy, xx = np.mgrid[y0:y0 + h, x0:x0 + w]
        pts = np.stack([xx + 0.5, yy + 0.5, np.ones_like(xx)], -1) @ inv.T
        u, v = pts[..., 0] / pts[..., 2], pts[..., 1] / pts[..., 2]
        inside = (u >= 0) & (u < img.w) & (v >= 0) & (v < img.h)
        whole = all(abs(t - round(t)) < 1e-3 for t in (*m[:2, 2], *(np.abs(m[:2, :2]).ravel()))) and \
            abs(abs(np.linalg.det(m[:2, :2])) - 1) < 1e-3
        wrap = (lambda i, n: i % n) if repeat else (lambda i, n: np.clip(i, 0, n - 1))
        if whole:
            return img.px[wrap(np.floor(v).astype(int), img.h), wrap(np.floor(u).astype(int), img.w)], inside
        u, v = u - 0.5, v - 0.5
        iu, iv = np.floor(u).astype(int), np.floor(v).astype(int)
        fu, fv = (u - iu)[..., None].astype(np.float32), (v - iv)[..., None].astype(np.float32)
        at = lambda a, b: img.px[wrap(b, img.h), wrap(a, img.w)]
        top = at(iu, iv) * (1 - fu) + at(iu + 1, iv) * fu
        low = at(iu, iv + 1) * (1 - fu) + at(iu + 1, iv + 1) * fu
        return top * (1 - fv) + low * fv, inside

    def fill(self, ctx, target, polys, which, even_odd):
        c = coverage(polys, target.w, target.h, even_odd)
        if c is None:
            return
        x0, y0, cov = c
        src = self.colour(ctx, self.paint_pixels(ctx, which, x0, y0, cov.shape[1], cov.shape[0]))
        self.blend(ctx, target, x0, y0, src, cov)

    def draw_path(self, ctx, target, path, modes, matrix=None):
        m = ctx.matrix[PATH] if matrix is None else matrix
        flat = path.flatten()
        if modes & FILL:
            polys = [apply(m, p) for p, _ in flat]
            self.fill(ctx, target, polys, FILL, ctx.v[FILL_RULE] == EVEN_ODD)
        if modes & STROKE:
            polys = []
            half = max(ctx.v[LINE_WIDTH], 1e-3) / 2
            if any(ctx.v[DASH]):
                self.log('dashes drawn solid')
            for pts, closed in flat:
                ring = pts + pts[:1] if closed else pts
                for (xa, ya), (xb, yb) in zip(ring, ring[1:]):
                    d = math.hypot(xb - xa, yb - ya)
                    if d < 1e-9:
                        continue
                    ux, uy = (xb - xa) / d * half, (yb - ya) / d * half
                    # segments of a closed outline are lengthened to fill the corners
                    ex, ey = (ux, uy) if closed or ctx.v[CAP] == 0x1702 else (0, 0)
                    quad = apply(m, [(xa - ex - uy, ya - ey + ux), (xb + ex - uy, yb + ey + ux),
                                     (xb + ex + uy, yb + ey - ux), (xa - ex + uy, ya - ey - ux)])
                    area = sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(quad, quad[1:] + quad[:1]))
                    polys.append(quad if area > 0 else quad[::-1])
            self.fill(ctx, target, polys, STROKE, False)

    def draw_image(self, ctx, target, img):
        m = ctx.matrix[IMAGE]
        corners = np.array(apply(m, [(0, 0), (img.w, 0), (img.w, img.h), (0, img.h)]))
        x0, y0 = np.floor(corners.min(0) + 1e-4).astype(int).clip(0)
        x1, y1 = np.minimum(np.ceil(corners.max(0) - 1e-4).astype(int), (target.w, target.h))
        if x1 <= x0 or y1 <= y0 or abs(np.linalg.det(m[:2, :2])) < 1e-9:
            return
        px, inside = self.sample(img, m, x0, y0, x1 - x0, y1 - y0)
        mode = ctx.v[IMAGE_MODE]
        if mode == 0x1F00:
            src = self.colour(ctx, px)
        else:
            paint = self.paint_pixels(ctx, FILL, x0, y0, x1 - x0, y1 - y0)
            src = self.colour(ctx, paint * px if mode == 0x1F01 else paint * px[..., 3:])
        self.blend(ctx, target, x0, y0, src, inside.astype(np.float32))

    def clear(self, ctx, target, x, y, w, h):
        x0, y0, x1, y1 = max(0, x), max(0, y), min(target.w, x + w), min(target.h, y + h)
        if x1 <= x0 or y1 <= y0:
            return
        r, g, b, a = ctx.v[CLEAR_COLOR]
        mask = self.clip(ctx, target, x0, y0, (y1 - y0, x1 - x0))
        dst = target.px[y0:y1, x0:x1]
        colour = np.array((r * a, g * a, b * a, a), np.float32)
        dst[...] = colour if mask is None else np.where(mask[..., None] > 0, colour, dst)


if __name__ == '__main__':
    import sys
    sys.exit(__doc__.strip())
