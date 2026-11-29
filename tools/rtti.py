#!/usr/bin/env python3
"""Find a C++ class by its RTTI name: name string, typeinfo, vtables and the first virtual functions.

  rtti.py [--file F] [-n COUNT] MANGLED_NAME [...]
  rtti.py [--file F] --list [TEXT]          list RTTI-style names containing TEXT

Names are stored in their mangled form: length then name, for example 17CCIPPProcStillRAW."""
import re, struct, sys
from fwlib import Image, take_option, usage


def main(a):
    if '-h' in sys.argv or '--help' in sys.argv:
        usage(__doc__)
    img = Image(take_option(a, '--file'))
    count = int(take_option(a, '-n', '16'))
    if not a or '-h' in a or '--help' in a:
        usage(__doc__)
    d, B = img.data, img.base

    def refs(value):
        p, i, out = struct.pack('<I', value), -1, []
        while (i := d.find(p, i + 1)) != -1:
            if i % 4 == 0:
                out.append(i)
        return out

    if a[0] == '--list':
        text = (a[1] if len(a) > 1 else '').lower()
        seen = set()
        for m in re.finditer(rb'(?<=\0)(\d{1,2})([A-Za-z_]\w+)(?=\0)', d):
            name = m.group(2).decode()
            if len(name) == int(m.group(1)) and text in name.lower() and name not in seen:
                seen.add(name)
                print(m.group(1).decode() + name)
        return
    for name in a:
        s = d.find(b'\0' + name.encode() + b'\0')
        if s < 0:
            print(f'{name}: not found')
            continue
        for t in refs(B + s + 1):
            vts = [B + v + 4 for v in refs(B + t - 4)]
            print(f'{name}: string {B + s + 1:#x} typeinfo {B + t - 4:#x} vtables {[hex(v) for v in vts]}')
            for v in vts:
                n = min(count, (len(d) - (v - B)) // 4)
                print(f'  {v:#x}: ' + ' '.join(f'{f:#x}' for f in struct.unpack_from(f'<{n}I', d, v - B)))


if __name__ == '__main__':
    main(sys.argv[1:])
