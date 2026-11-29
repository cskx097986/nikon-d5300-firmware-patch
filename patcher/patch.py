#!/usr/bin/env python3
"""Apply d5300-patch to your own copy of the Nikon D5300 firmware C 1.03.

  python3 patch.py D5300_0103.bin [patched/D5300_0103.bin]
  python3 patch.py --revert patched/D5300_0103.bin [stock/D5300_0103.bin]

Needs only Python 3. No key and no Nikon data is used, because the firmware package is encrypted with a fixed XOR stream, so the patch
is stored as "these bytes of the file change by this much" (d5300-patch.delta.json, next to this script). The input must be
the genuine file (its SHA-256 is checked) and the result is checked against the known SHA-256 before anything is written.
The camera loads a file named D5300_0103.bin from the root of the memory card, so the output goes into a folder of its own.
Read ../docs/patch.md and ../docs/risk.md before flashing, because no recovery is known for a camera that does not start."""
import hashlib
import json
import os
import sys


def main(args):
    revert = '--revert' in args
    args = [a for a in args if a != '--revert']
    if not args or args[0] in ('-h', '--help'):
        sys.exit(__doc__)
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, 'd5300-patch.delta.json')) as f:
        d = json.load(f)
    want_in, want_out = (d['result_sha256'], d['base_sha256']) if revert else (d['base_sha256'], d['result_sha256'])
    src = args[0]
    dst = args[1] if len(args) > 1 else os.path.join('stock' if revert else 'patched', 'D5300_0103.bin')
    with open(src, 'rb') as f:
        data = bytearray(f.read())
    have = hashlib.sha256(data).hexdigest()
    if len(data) != d['size'] or have != want_in:
        what = 'the file patched with ' + d['name'] if revert else d['firmware']
        sys.exit(f'{src} is not {what}.\n  expected SHA-256 {want_in}\n  found             {have}\nNothing written.')
    for start, xor in d['runs']:
        for i, v in enumerate(bytes.fromhex(xor)):
            data[start + i] ^= v
    got = hashlib.sha256(data).hexdigest()
    if got != want_out:
        sys.exit('internal error: the result does not match the expected SHA-256. Nothing written.')
    if os.path.exists(dst):
        sys.exit(f'{dst} already exists; not overwriting.')
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    with open(dst, 'wb') as f:
        f.write(data)
    print(f'wrote {dst}\nSHA-256 {got}\n' + ('This is the stock firmware again.' if revert else
          f'This is {d["name"]}: compression menu and the RAW-correction switch (Custom Setting c1).'))


if __name__ == '__main__':
    main(sys.argv[1:])
