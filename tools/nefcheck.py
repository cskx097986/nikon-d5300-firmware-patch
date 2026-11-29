#!/usr/bin/env python3
"""Try all six Nikon Huffman tables on a compressed NEF, ignoring its compression tags.

  nefcheck.py FILE.NEF [...]          needs work/bin/nefdec (built by setup.sh)

Exactly one table should give (almost) no out-of-range values. Lossy files decode to curve indexes."""
import os, subprocess, sys
from fwlib import ROOT, usage
from nefinfo import raw_layout

NEFDEC = os.path.join(ROOT, 'work', 'bin', 'nefdec')
NAMES = ['12-bit lossy', '12-bit lossy after split', '12-bit lossless', '14-bit lossy', '14-bit lossy after split', '14-bit lossless']

if __name__ == '__main__':
    if len(sys.argv) < 2 or sys.argv[1] in ('-h', '--help'):
        usage(__doc__)
    if not os.path.exists(NEFDEC):
        sys.exit(f'{NEFDEC} not found. Build it: gcc -O2 -o work/bin/nefdec tools/nefdec.c (setup.sh does this when gcc is there)')
    for path in sys.argv[1:]:
        with open(path, 'rb') as f:
            r = raw_layout(f.read())
        print(path)
        if not r['tag96'] or len(r['offsets']) != 1:
            print('  not a single-strip compressed NEF; try nefstats.py --unpack')
            continue
        for n, name in enumerate(NAMES):
            args = [NEFDEC, path, r['offsets'][0], r['counts'][0], r['width'], r['height'], n, *r['vpred']]
            p = subprocess.run([str(x) for x in args], capture_output=True, text=True)
            print(f'  {name:26} {p.stdout.strip() or p.stderr.strip()}')
