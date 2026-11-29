#!/usr/bin/env python3
"""Show how a Nikon NEF stores its RAW image: TIFF compression, strips, and makernote tags 0x93 / 0x96.

  nefinfo.py FILE.NEF [...]

Importable: raw_layout(bytes) returns the same facts as a dict. Serial number and other personal tags are not shown."""
import struct, sys
from fwlib import usage

SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 13: 4}
NEF_COMPRESSION = {1: 'lossy type 1', 2: 'uncompressed', 3: 'lossless', 4: 'lossy type 2', 6: '12-bit packed, uncompressed'}


class Tiff:
    def __init__(self, data, base=0):
        self.d, self.base = data, base
        self.e = '<' if data[base:base + 2] == b'II' else '>'
        self.first = struct.unpack_from(self.e + 'I', data, base + 4)[0]

    def ifd(self, off):
        p = self.base + off
        out = {}
        for i in range(struct.unpack_from(self.e + 'H', self.d, p)[0]):
            q = p + 2 + 12 * i
            tag, typ, cnt = struct.unpack_from(self.e + 'HHI', self.d, q)
            big = SIZES.get(typ, 1) * cnt > 4
            out[tag] = (typ, cnt, self.base + struct.unpack_from(self.e + 'I', self.d, q + 8)[0] if big else q + 8)
        return out

    def val(self, entry):
        typ, cnt, p = entry
        fmt = {3: 'H', 4: 'I', 13: 'I'}.get(typ)
        return struct.unpack_from(f'{self.e}{cnt}{fmt}', self.d, p) if fmt else self.d[p:p + SIZES.get(typ, 1) * cnt]


def raw_layout(d):
    t = Tiff(d)
    i0 = t.ifd(t.first)
    out = {'endian': t.e}
    for off in t.val(i0[0x14A]):
        s = t.ifd(off)
        if 0xFE in s and t.val(s[0xFE])[0] == 0:
            out.update(width=t.val(s[0x100])[0], height=t.val(s[0x101])[0], bits=t.val(s[0x102])[0],
                       compression=t.val(s[0x103])[0], offsets=t.val(s[0x111]), counts=t.val(s[0x117]),
                       rows_per_strip=t.val(s[0x116])[0] if 0x116 in s else None)
    exif = t.ifd(t.val(i0[0x8769])[0])
    p = exif[0x927C][2]
    if d[p:p + 6] != b'Nikon\0':
        raise ValueError('no Nikon makernote')
    m = Tiff(d, p + 10)
    mn = m.ifd(m.first)
    out['tag93'] = m.val(mn[0x93])[0] if 0x93 in mn else None
    out['tag96'] = bytes(m.val(mn[0x96])) if 0x96 in mn else None
    if out['tag96']:
        out['vpred'] = struct.unpack_from(m.e + '4H', out['tag96'], 2)
    return out


if __name__ == '__main__':
    if len(sys.argv) < 2 or sys.argv[1] in ('-h', '--help'):
        usage(__doc__)
    for path in sys.argv[1:]:
        with open(path, 'rb') as f:
            r = raw_layout(f.read())
        total = sum(r['counts'])
        contiguous = all(o + c == n for o, c, n in zip(r['offsets'], r['counts'], r['offsets'][1:]))
        print(path)
        print(f"  {r['width']}x{r['height']}, {r['bits']} bits, TIFF compression {r['compression']}")
        print(f"  {len(r['offsets'])} strip(s), {r['rows_per_strip']} rows each, starts at {r['offsets'][0]}, "
              f"{total} bytes total, contiguous: {contiguous}")
        print(f"  {total / (r['width'] * r['height']):.3f} bytes per pixel")
        print(f"  tag 0x93: {r['tag93']} ({NEF_COMPRESSION.get(r['tag93'], 'absent' if r['tag93'] is None else '?')})")
        print('  tag 0x96: ' + (f"{len(r['tag96'])} bytes, starts {r['tag96'][:2].hex(' ')}, predictors {r['vpred']}" if r['tag96'] else 'absent'))
