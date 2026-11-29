#!/usr/bin/env python3
"""Build the downloadable release: only the files needed to patch a firmware file.

  python3 release/build.py [VERSION]

Writes out/d5300-patch-VERSION.zip and out/d5300-patch-VERSION.zip.sha256. VERSION defaults to the date of the patch, 2026-11-28.
The readme, the licence and the two documents are stored as .txt. Needs only Python 3. The same sources give the same zip byte for byte, because the order and the time stamps of the entries are fixed.
The folder out/ is ignored by git. Nothing is uploaded."""
import hashlib
import json
import os
import re
import sys
import zipfile

# path in the zip, path in the repository
FILES = [
    ('README.txt', 'release/README.md'),
    ('LICENSE.txt', 'LICENSE'),
    ('patcher/index.html', 'patcher/index.html'),
    ('patcher/patch.py', 'patcher/patch.py'),
    ('patcher/d5300-patch.delta.json', 'patcher/d5300-patch.delta.json'),
    ('docs/patch.txt', 'docs/patch.md'),
    ('docs/risk.txt', 'docs/risk.md'),
]
# The documents a person reads go into the zip as .txt, so that they open with a double click on any computer.
# These files name the two documents, and their copies in the zip must name the .txt copies.
RENAMED_IN = ('patcher/index.html', 'patcher/patch.py', 'docs/patch.txt', 'docs/risk.txt')
STAMP = (2026, 11, 28, 0, 0, 0)


def main(args):
    if args and args[0] in ('-h', '--help'):
        sys.exit(__doc__)
    version = args[0] if args else '2026-11-28'
    if not re.fullmatch(r'[0-9A-Za-z._-]+', version):
        sys.exit('VERSION may hold only letters, digits, dot, underscore and hyphen.')
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    read = lambda p: open(os.path.join(root, p), 'rb').read()

    # The page carries its own copy of the patch. Refuse to package the two patchers if they would give different files.
    delta = json.loads(read('patcher/d5300-patch.delta.json'))
    m = re.search(rb'^const DELTA = (\{.*\});\s*$', read('patcher/index.html'), re.M)
    if not m or json.loads(m.group(1)) != delta:
        sys.exit('patcher/index.html and patcher/d5300-patch.delta.json do not hold the same patch. Nothing written.')

    name = f'd5300-patch-{version}'
    out = os.path.join(root, 'out')
    os.makedirs(out, exist_ok=True)
    path = os.path.join(out, name + '.zip')
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for arc, src in FILES:
            info = zipfile.ZipInfo(f'{name}/{arc}', STAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = (0o755 if arc.endswith('.py') else 0o644) << 16
            data = read(src)
            if arc in RENAMED_IN:
                data = re.sub(rb'(?<![\w-])(patch|risk)\.md', rb'\1.txt', data)
            z.writestr(info, data)
    digest = hashlib.sha256(open(path, 'rb').read()).hexdigest()
    with open(path + '.sha256', 'w') as f:
        f.write(f'{digest}  {name}.zip\n')
    print(f'wrote {path}\n{os.path.getsize(path)} bytes, {len(FILES)} files\nSHA-256 {digest}')


if __name__ == '__main__':
    main(sys.argv[1:])
