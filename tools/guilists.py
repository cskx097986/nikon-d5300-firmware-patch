#!/usr/bin/env python3
"""Dump D5300 1.03 GUI data: choice lists, menu pages and action scripts. See docs/firmware.md.

  guilists.py lists [ID ...]        choice lists (registry 0x908AB79C)
  guilists.py page N                children and text records of a page, e.g. page 900 = NEF (RAW) recording
  guilists.py keys ELEMENT          what each key does on an element (action table 0x9120A5C0)
  guilists.py script N [...]        action list N
  guilists.py find-script OP ARG    action lists containing (OP, ARG); ARG may be *"""
import sys
from fwlib import Image, usage

REGISTRY, LIST_COUNT = 0x908AB79C, 0x456
SCRIPTS, SCRIPT_COUNT = 0x90894390, 2892
PAGE_CHILDREN, PAGE_TEXT = 0x91156EDC, 0x9119E590
KEY_TABLE, KEY_ROWS, KEY_COLUMNS = 0x9120A5C0, 0x563, 56


def choice_list(img, n):
    entry = REGISTRY + 20 * n
    flag, setting, _, parent, obj = (img.u32(entry + 4 * k) for k in range(5))
    if obj not in img:
        return None
    items, values, count = img.u32(obj), img.u32(obj + 8), img.u32(obj + 12) & 0xFFFF
    if items not in img or not 0 < count <= 1000:
        return None
    ids = [img.u32(items + 4 * k) for k in range(count)]
    vals = [img.u32(values + 4 * k) for k in range(count)] if values in img else None
    return entry, setting, parent, obj, ids, vals


def script(img, n):
    p, out = img.u32(SCRIPTS + 4 * n), []
    while p in img and len(out) < 200:
        out.append((img.u32(p), img.u32(p + 4)))
        p += 8
        if out[-1][0] == 1:
            break
    return out


def main(a):
    if not a or a[0] not in ('lists', 'page', 'keys', 'script', 'find-script'):
        usage(__doc__)
    img = Image()
    cmd, args = a[0], a[1:]
    if cmd == 'lists':
        for n in [int(x, 0) for x in args] or range(LIST_COUNT):
            r = choice_list(img, n)
            if r:
                entry, setting, parent, obj, ids, vals = r
                print(f'list {n:#x} entry {entry:#x} obj {obj:#x} setting {setting:#x} parent {parent:#x} '
                      f'items {[hex(i) for i in ids]} values {vals}')
            elif args:
                print(f'list {n:#x}: empty')
    elif cmd == 'page' and args:
        n = int(args[0], 0)
        ptr, count = img.u32(PAGE_CHILDREN + 8 * n), img.u32(PAGE_CHILDREN + 8 * n + 4)
        text = img.u32(PAGE_TEXT + 4 * n)
        print(f'page {n}: children @ {PAGE_CHILDREN + 8 * n:#x} -> {ptr:#x} x{count}, text records @ {text:#x}')
        for k in range(count if count < 1000 else 0):
            t = text + 12 * k
            print(f'  child {img.u32(ptr + 8 * k):#010x} / {img.u32(ptr + 8 * k + 4):#x}  text {img.u16(t):#x}/{img.u16(t + 2):#x} '
                  f'type {img.u32(t + 4)} ptr {img.u32(t + 8):#x}')
    elif cmd == 'keys' and args:
        n = int(args[0], 0) & 0x7FFFFFF
        if n >= KEY_ROWS:
            sys.exit(f'element index must be below {KEY_ROWS:#x}')
        print(' '.join(f'{img.u32(KEY_TABLE + n * 4 * KEY_COLUMNS + 4 * k):#x}' for k in range(KEY_COLUMNS)))
    elif cmd == 'script' and args:
        for x in args:
            print(x, hex(img.u32(SCRIPTS + 4 * int(x, 0))), ' '.join(f'({o:#x},{g:#x})' for o, g in script(img, int(x, 0))))
    elif cmd == 'find-script' and len(args) == 2:
        op, arg = int(args[0], 0), None if args[1] == '*' else int(args[1], 0)
        for n in range(SCRIPT_COUNT):
            s = script(img, n)
            if any(o == op and (arg is None or g == arg) for o, g in s):
                print(n, ' '.join(f'({o:#x},{g:#x})' for o, g in s))
    else:
        usage(__doc__)


if __name__ == '__main__':
    main(sys.argv[1:])
