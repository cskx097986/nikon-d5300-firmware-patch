#!/usr/bin/env python3
"""Decode the D5300 1.03 on-screen text (class CGUICText, lookup FUN_90144374, decoder FUN_90144190).

  strbank.py [LANG|all] [--grep TEXT]      LANG 1 = English; default: all languages

Each string is a list of character indexes: a byte below 0x80 is an index; otherwise ((b & 0x7F) << 8) | next byte.
The index selects a UTF-16 value from a character map."""
import struct, sys
from fwlib import Image, take_option, usage


class Bank:
    def __init__(self):
        self.img = img = Image()
        self.charmap, self.offtab, self.datatab = img.u32(0x9014445C), img.u32(0x90144474), img.u32(0x90144478)

    def languages(self):
        for n in range(64):
            off, data = self.img.u32(self.offtab + 4 * n), self.img.u32(self.datatab + 4 * n)
            if off not in self.img or data not in self.img:
                return
            yield n, off, data

    def count(self, off):
        n = 0
        while 0 <= self.img.u32(off + 4 * n + 4) - self.img.u32(off + 4 * n) <= 4096:
            n += 1
        return n

    def text(self, off, data, sid):
        s, e = self.img.u32(off + 4 * sid), self.img.u32(off + 4 * sid + 4)
        raw, out = iter(self.img.bytes(data + s, e - s)), []
        for b in raw:
            if b & 0x80:
                b = ((b & 0x7F) << 8) | next(raw)
            out.append(chr(self.img.u16(self.charmap + 2 * b)))
        return ''.join(out)


if __name__ == '__main__':
    a = sys.argv[1:]
    if '-h' in a or '--help' in a:
        usage(__doc__)
    grep = take_option(a, '--grep', '').lower()
    want = None if not a or a[0] == 'all' else int(a[0])
    bank = Bank()
    for lang, off, data in bank.languages():
        if want is not None and lang != want:
            continue
        for sid in range(bank.count(off)):
            t = bank.text(off, data, sid)
            if grep in t.lower():
                print(f'lang {lang:2d} id {sid:#05x}: {t!r}')
