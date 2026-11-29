#!/usr/bin/env python3
"""Read, unpack, patch and compare Nikon "package A" firmware files (D5100, D5300, D7000, D7200 ...).

  nikon_pkg.py info   FW.bin                     list blocks and check their CRCs
  nikon_pkg.py decode FW.bin OUTDIR              write decoded.bin and one file per block
  nikon_pkg.py diff   A.bin B.bin                list the changed byte ranges, per block
  nikon_pkg.py apply  RECIPE.json FW.bin OUT.bin apply a patch recipe (checks SHA-256 before and after)
  nikon_pkg.py patch  FW.bin OUT.bin B:OFF:OLD:NEW ...
                                                 ad-hoc patch: block number, hex offset in the block, hex bytes

Patching refuses to continue if the bytes being replaced are not the expected ones, then repairs every block CRC
and re-encrypts. It does not handle "wrapper B" files (D3400, D5600, D7500 ...); the third-party tool in
third_party/expeed-firmware-tool decrypts those.

Format
  Cipher   byte at position p is XORed with T1[p & 0xFF] ^ T2[(p >> 8) & 0xFF] ^ T3[(p >> 16) & 0xFF].
           The tables are read from third_party/expeed-firmware-tool/key_all.json (a submodule), or from $NIKON_KEYS.
  Header   at 0x20: big-endian u32 block count, u32 header length. From 0x30: 32-byte records
           {char name[16]; be32 start; be32 length; 8 bytes unused}.
  Checksum the last two bytes of a block hold CRC-16/CCITT (poly 0x1021, initial value 0) of the rest, big-endian.
"""
import binascii, hashlib, json, os, struct, sys
from fwlib import ROOT, usage

CHUNK = 0x10000


KEY_HELP = ('The cipher tables come from the project Nikon-Expeed-4-and-5-firmware-tool (see THIRD_PARTY.md). Fetch it with\n'
            '  git submodule update --init third_party/expeed-firmware-tool\n'
            'or set NIKON_KEYS to its key_all.json.')


def key_file():
    """NIKON_KEYS, else the submodule's key_all.json."""
    return os.environ.get('NIKON_KEYS') or os.path.join(ROOT, 'third_party', 'expeed-firmware-tool', 'key_all.json')


KEYS = key_file()


def keystream_parts():
    try:
        with open(KEYS) as f:
            k = json.load(f)
    except FileNotFoundError:
        sys.exit(f'{KEYS} not found.\n{KEY_HELP}')
    t1, t2, t3 = (bytes.fromhex(k[n]) for n in ('T1', 'T2', 'T3'))
    if not len(t1) == len(t2) == len(t3) == 256:
        sys.exit('unexpected key table size')
    # One 64 KiB pattern covers T1 and T2. T3 is constant inside each 64 KiB chunk.
    pattern = b''.join(t1.translate(bytes(x ^ c for x in range(256))) for c in t2)
    return pattern, t3


def crypt(data):
    """Decrypt or encrypt (the operation is its own inverse)."""
    pattern, t3 = keystream_parts()
    out = bytearray()
    for n, pos in enumerate(range(0, len(data), CHUNK)):
        part = data[pos:pos + CHUNK]
        c = t3[n & 0xFF]
        key = pattern[:len(part)].translate(bytes(x ^ c for x in range(256)))
        out += (int.from_bytes(part, 'big') ^ int.from_bytes(key, 'big')).to_bytes(len(part), 'big')
    return out


def load(path):
    if not os.path.exists(path):
        sys.exit(f'{path} not found. Nikon\'s firmware is not in this repository: download D5300_0103.bin from Nikon\'s download centre.')
    with open(path, 'rb') as f:
        plain = crypt(f.read())
    blocks = block_table(plain)
    if not blocks:
        sys.exit(f'{path}: not a package A file (or the wrong key)')
    return plain, blocks


def block_table(plain):
    count, hlen = struct.unpack_from('>II', plain, 0x20)
    if not 0 < count < 16 or hlen > len(plain) or 0x30 + 32 * count > len(plain):
        return None
    blocks = []
    for i in range(count):
        name, start, length = struct.unpack_from('>16sII', plain, 0x30 + 32 * i)
        if start + length > len(plain) or length < 2:
            return None
        blocks.append((name.split(b'\0')[0].decode('latin1'), start, length))
    return blocks


def crc16(data):
    return binascii.crc_hqx(bytes(data), 0)


def crc_ok(plain, start, length):
    return crc16(plain[start:start + length - 2]) == int.from_bytes(plain[start + length - 2:start + length], 'big')


def sha256(path):
    with open(path, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


def cmd_info(fw):
    plain, blocks = load(fw)
    print(f'{fw}: {len(plain)} bytes, sha256 {sha256(fw)}')
    for i, (name, start, length) in enumerate(blocks):
        print(f'block {i}: {name:18} start 0x{start:x} length 0x{length:x} CRC {"ok" if crc_ok(plain, start, length) else "BAD"}')


def cmd_decode(fw, outdir):
    plain, blocks = load(fw)
    os.makedirs(outdir, exist_ok=True)
    with open(os.path.join(outdir, 'decoded.bin'), 'wb') as f:
        f.write(plain)
    for i, (name, start, length) in enumerate(blocks):
        safe = ''.join(c if c.isalnum() or c in '._-' else '_' for c in name) or 'noname'
        if safe.endswith('.bin'):
            safe = safe[:-4]
        path = os.path.join(outdir, f'block{i}_{safe}.bin')
        with open(path, 'wb') as f:
            f.write(plain[start:start + length])
        print(path)


def cmd_diff(a, b):
    pa, blocks = load(a)
    pb, other = load(b)
    if blocks != other:
        sys.exit('the two files have different block tables')
    total = 0
    for i, (name, start, length) in enumerate(blocks):
        x, y = pa[start:start + length], pb[start:start + length]
        diffs = [p for p in range(length) if x[p] != y[p]] if x != y else []
        total += len(diffs)
        runs = []
        for p in diffs:
            if runs and p - runs[-1][1] <= 2:
                runs[-1][1] = p
            else:
                runs.append([p, p])
        for s, e in runs:
            tag = '  (CRC)' if s >= length - 2 else ''
            print(f'block {i} +0x{s:x} file 0x{start + s:x}: {x[s:e + 1].hex()} -> {y[s:e + 1].hex()}{tag}')
    print(f'{total} bytes differ')


def patch(fw, out, edits):
    plain, blocks = load(fw)
    for block, off, old, new in edits:
        if len(old) != len(new):
            sys.exit(f'block {block} +0x{off:x}: old and new lengths differ')
        name, start, length = blocks[block]
        if off + len(old) > length - 2:
            sys.exit(f'block {block} +0x{off:x}: outside the block')
        have = plain[start + off:start + off + len(old)]
        if have != old:
            sys.exit(f'block {block} +0x{off:x}: expected {old.hex()}, found {have.hex()}. Nothing written.')
        plain[start + off:start + off + len(new)] = new
    for name, start, length in blocks:
        plain[start + length - 2:start + length] = crc16(plain[start:start + length - 2]).to_bytes(2, 'big')
    return bytes(crypt(plain))


def write_new(out, data):
    if os.path.exists(out):
        sys.exit(f'{out} already exists; not overwriting')
    with open(out, 'wb') as f:
        f.write(data)
    print(f'wrote {out}\nsha256 {hashlib.sha256(data).hexdigest()}')


def cmd_apply(recipe, fw, out):
    if not os.path.exists(recipe):
        sys.exit(f'{recipe} not found')
    with open(recipe) as f:
        r = json.load(f)
    have = sha256(fw)
    if have != r['base_sha256']:
        sys.exit(f'{fw} is not {r["base"]}\n  expected {r["base_sha256"]}\n  found    {have}')
    edits = [(e['block'], int(e['offset'], 16), bytes.fromhex(e['old']), bytes.fromhex(e['new'])) for e in r['edits']]
    data = patch(fw, out, edits)
    got = hashlib.sha256(data).hexdigest()
    if got != r['result_sha256']:
        sys.exit(f'result does not match the recipe\n  expected {r["result_sha256"]}\n  got      {got}. Nothing written.')
    print(f'{r["name"]}: result matches the recipe')
    write_new(out, data)


def cmd_patch(fw, out, *specs):
    edits = []
    for s in specs:
        b, off, old, new = s.split(':')
        edits.append((int(b), int(off, 16), bytes.fromhex(old), bytes.fromhex(new)))
    write_new(out, patch(fw, out, edits))


def main(a):
    nargs = {'info': 1, 'decode': 2, 'diff': 2, 'apply': 3}
    if a and a[0] in nargs and len(a) == nargs[a[0]] + 1:
        globals()['cmd_' + a[0]](*a[1:])
    elif len(a) > 3 and a[0] == 'patch':
        cmd_patch(*a[1:])
    else:
        usage(__doc__)


if __name__ == '__main__':
    main(sys.argv[1:])
