#!/usr/bin/env python3
"""Take a photo with the firmware in QEMU, and show what happens to the RAW frame on the way to the card (docs/emulation.md).

  shoot.py --qemu DIR --card CARD.img [options] [-o OUT.NEF]

  --qemu DIR       the folder given to qemu/build.sh
  --card FILE      a card image (docs/emulation.md says how to make one); a copy is used
  --shutter 1/80   exposure time in seconds; longer than 2 s is cut to 2 s in the machine, but the firmware is told the real one
  --iso 200, --aperture 4.5, --bits 14
  --nr             long-exposure noise reduction, with a dark frame
  --sensor FILE    the picture: 6016 x 4016 words of 16 bits, around 600; without it a pattern. The dark frame is the same picture
  --start FILE     a link script from krlink.py RAM.bin --script, for a real camera's settings; without it uncompressed RAW and no camera data
  --set ID=VALUE   a setting, such as 0xA9=3 (docs/firmware.md), written to its place in memory just before the photo; may be repeated
  --lists          a flash with made-up lists of bad pixels, which make the firmware run the DSP jobs that need them
  --edits FILE     a patch recipe, in memory only
  --seconds 45     how long the machine runs
  --log FILE       keep the machine's log, with every write to the image units (for capcheck.py trace)

Needs mcopy (mtools) for -o. The picture is not that of a camera: what the sensor's front end and the star eater do to a pixel is a model of what photos
show, the DSP's jobs change nothing, and the JPEG inside the NEF is grey, because the unit that develops it is not modelled."""
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from fractions import Fraction

from fwlib import D5300_BLOCK, Image, take_option, usage
from krlink import MINIMAL

RELEASE, SHOWN = 4500, ('FRAME', 'GAIN', 'DSP 0', 'DSP 1', 'STAR', 'COPY', 'RAW', 'JPEG', 'POKE')
DESCRIPTORS, SETTINGS = 0x912B7EF8, 1312                        # 0x14 bytes a setting: address, area, type, count, smallest, largest, default
ELEMENT = {1: 1, 2: 1, 3: 1, 4: 2, 5: 2}                        # bytes by type; 4 for the rest
DEFAULTS = {'qemu': '', 'card': '', 'shutter': '1/80', 'iso': '200', 'aperture': '4.5', 'bits': '14', 'sensor': '', 'start': '', 'edits': '', 'seconds': '45',
            'log': ''}


def descriptor(image, number):
    """address, area, type, count, smallest, largest"""
    return struct.unpack('<IBBHii', image.bytes(DESCRIPTORS + 0x14 * number, 16))


def message_1a(opt, nr):
    m = bytearray(23)                                           # BeforeReleaseInfo
    m[0] = 0x80 if nr else 0
    m[1] = round(12 * math.log2(float(opt['iso']) / 3.125))
    m[2] = round(-6 * math.log2(Fraction(opt['shutter']))) & 0xFF
    m[3] = round(12 * math.log2(float(opt['aperture'])))
    m[21] = 0x80 if opt['bits'] == '14' else 0
    m[22] = 8
    return m


def script(opt, nr=False, pokes=(), change=None):
    """The link script of one photo. pokes: (address, bytes), written just before it. change: {message: byte array to exclusive-or}"""
    change, seen = change or {}, round(1000 * min(float(Fraction(opt['shutter'])), 2))
    x = lambda cmd, data: bytes(a ^ b for a, b in zip(data, change[cmd] + bytes(len(data)))) if cmd in change else bytes(data)
    if opt['start']:
        with open(opt['start']) as f:
            for line in f:
                w = line.split()
                yield f'start {w[1]} {x(int(w[1], 16), bytes.fromhex(w[2])).hex()}\n' if len(w) == 3 and w[0] == 'start' else line
    else:
        for k, v in list(MINIMAL.items()) + [(8, b'\0\3' + bytes(28))]:                                    # 8, byte 1: RAW alone
            yield f'start {k:02x} {x(k, v).hex()}\n'
    for at, data in pokes:
        yield f'poke {RELEASE - 500} {at:x} {data.hex()}\n'
    after = 3000 + seen
    yield f'at {RELEASE} 1a {x(0x1A, message_1a(opt, nr)).hex()}\n'
    yield f'at {RELEASE + 1000 + seen} 1b {x(0x1B, bytes(25)).hex()}\n'
    if nr:
        after += 2000 + seen
        yield f'at {RELEASE + after - 500} 1c 0000\n'
    yield f'at {RELEASE + after} 1d\n'


def lists(path):
    """A flash with nothing but lists of bad pixels: stores 2, 3 and 4 (docs/emulation.md). The places are invented"""
    flash, marker = bytearray(b'\xff' * (32 << 20)), b'ENDM'
    clusters, third, pixels = bytearray(0x54FFC), bytearray(0xAFFC), bytearray(0xBFFFC)
    struct.pack_into('<6H', clusters, 0x54AAA, 1, 0, 100, 100, 102, 102)
    for n, (at, count) in enumerate(((0, 0x738C4), (0x7D24, 0x738C8), (0x14868, 0x738CC), (0x2AFEC, 0x738D0))):     # the front end's
        struct.pack_into('<16I', pixels, at, *(0x00640064 + 0x00100010 * (k + n) for k in range(16)))
        struct.pack_into('<I', pixels, count, 16)
    for at in 0x518EC, 0x50944, 0x46CFC:                                                                            # the DSP's
        struct.pack_into('<12H', pixels, at, 1, 0, 0, 0, *range(200, 216, 2))
    for at, data in (0x1DC0000, clusters), (0x1E20000, third), (0x1E40000, pixels):
        flash[at:at + len(data) + 4] = data + marker
    with open(path, 'wb') as f:
        f.write(flash)


def photo(opt, link, log, card, nor='', until=(), dump=()):
    """Runs the machine; ends it 0.2 s after a line of the log begins with one of until. dump: (file, address, length) at the end"""
    subprocess.run(['cp', '--sparse=always', opt['card'], card], check=True)
    machine = f'd5300,main={D5300_BLOCK},link={link},iolog={log},trace=on' + (f',nor={nor}' if nor else '')
    machine += ''.join(f',{k}={opt[k]}' for k in ('sensor', 'edits') if opt[k])
    p = subprocess.Popen([os.path.join(opt['qemu'], 'build/qemu-system-arm'), '-M', machine, '-drive', f'if=sd,format=raw,file={card}',
                          '-display', 'none', '-monitor', 'stdio', '-serial', 'none'], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL if until else None, text=True)
    end, at, found = time.time() + float(opt['seconds']), 0, False
    try:
        while time.time() < end and not found and p.poll() is None:
            time.sleep(0.2)
            if until and os.path.exists(log):
                with open(log, errors='replace') as f:
                    f.seek(at)
                    text = f.read()
                    found = any('\n' + u in text for u in until)
                    at = max(0, f.tell() - 200)
        time.sleep(0.2)
        p.communicate('stop\n' + ''.join(f'pmemsave {a:#x} {n:#x} "{f}"\n' for f, a, n in dump) + 'quit\n', timeout=20)
    finally:
        p.kill()                                                # nothing is left running, whatever happened
    return found


def check_machine(qemu, card, out=''):
    """Clear messages for what a photo needs."""
    binary = os.path.join(qemu, 'build', 'qemu-system-arm')
    if not os.access(binary, os.X_OK):
        sys.exit(f'{binary} not found. Build QEMU with the D5300 machine first: qemu/build.sh {qemu} (see docs/emulation.md)')
    if not os.path.exists(card):
        sys.exit(f'{card} not found. Make a card image as docs/emulation.md shows (truncate, sfdisk, mkfs.fat).')
    if out and not shutil.which('mcopy'):
        sys.exit('mcopy (mtools) is needed to copy the NEF off the card image with -o')


def main(a):
    nr, made = '--nr' in a, '--lists' in a
    a = [x for x in a if x not in ('--nr', '--lists')]
    if '-h' in sys.argv or '--help' in sys.argv:
        usage(__doc__)
    image, pokes = Image(), []
    while '--set' in a:
        number, value = take_option(a, '--set').split('=')
        at, _, kind, _, _, _ = descriptor(image, int(number, 0))
        pokes.append((at, (int(value, 0) & 0xFFFFFFFF).to_bytes(4, 'little')[:ELEMENT.get(kind, 4)]))
    opt = {k: take_option(a, '--' + k, d) for k, d in DEFAULTS.items()}
    out = take_option(a, '-o', '')
    if a or not opt['qemu'] or not opt['card'] or opt['bits'] not in ('12', '14'):
        usage(__doc__)
    check_machine(opt['qemu'], opt['card'], out)
    with tempfile.TemporaryDirectory() as tmp:
        link, log, card, nor = (os.path.join(tmp, n) for n in ('link.txt', 'io.txt', 'card.img', 'nor.bin'))
        with open(link, 'w') as f:
            f.writelines(script(opt, nr, pokes))
        if made:
            lists(nor)
        photo(opt, link, log, card, nor if made else '')
        stars = changed = 0
        with open(log) as f:
            for line in f:
                if line.startswith('STAR from'):
                    stars, changed = stars + 1, changed + int(line.split()[-3])
                if line.startswith('STAR') and stars > 1:
                    continue
                if line.startswith(SHOWN):
                    print(line.rstrip())
        if stars:
            print(f'STAR {stars} slices in all, {changed} pixels changed')
        if opt['log']:
            shutil.copy(log, opt['log'])
        if out:
            subprocess.run(['mcopy', '-n', '-s', '-i', card + '@@4M', '::/DCIM', tmp], check=True)
            new = [os.path.join(d, n) for d, _, names in os.walk(os.path.join(tmp, 'DCIM')) for n in names]
            if not new:
                sys.exit('no picture on the card')
            shutil.copy(max(new, key=os.path.getmtime), out)
            print('wrote', out, os.path.getsize(out), 'bytes')


if __name__ == '__main__':
    main(sys.argv[1:])
