#!/usr/bin/env python3
"""Run the firmware in QEMU with the graphics done by openvg.py, and write pictures of the LCD. No camera involved.

  work/venv/bin/python tools/qemugui.py --qemu DIR --link FILE [--nor FILE] [--card IMAGE] [--edits RECIPE.json] [--seconds N] [--shots S,S,...] [-o FILE.png]

  --qemu     the directory given to qemu/build.sh
  --link     block 0's messages, made by krlink.py
  --card     a raw image of an SD card, a power of two in size; the firmware can write to it
  --seconds  how long to run (default 10)
  --shots    seconds after the start at which to write a picture as FILE-S.png, besides the one at the end
  --log      list every OpenVG call
  --nor      the settings flash, kept between runs (created erased if missing)
  --edits    a patch recipe, applied in the machine's memory only
  --iolog    log the first use of each register and every message of the link

Needs NumPy and a QEMU built with qemu/build.sh. work/loader.bin, the boot loader read from your own camera, is used if present; the
firmware starts without it.

QEMU's RAM is a shared file in /dev/shm, and the replaced OpenVG functions trap to this process (vg= in qemu/d5300.c). The picture is what
the LCD controller is set to fetch. Pictures contain Nikon's artwork, so do not commit or share them."""
import collections
import mmap
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import types

import numpy as np

import guiemu
from fwlib import ROOT, Image as Firmware, take_option, usage

RAM, SIZE = 0x10000000, 0x20000000
# in a window surface: size, buffer to draw into, addresses of both, order of the channels (0 sRGBA_8888 .. 3 sABGR_8888, the LCD: bytes R, G, B, A)
W, H, INDEX, BUFFERS, ORDER = 0x1C, 0x20, 0x54, 0x58, 0x8C


class Machine:
    """What guiemu.Graphics needs of a machine, on QEMU's RAM and one call's registers."""

    def __init__(self, path):
        with open(path, 'r+b') as f:
            self.map = mmap.mmap(f.fileno(), SIZE)
        self.fw, self.entries = Firmware(), {}
        self.ram = b''                                  # nothing was drawn before this process started
        nothing = lambda *a, **k: None
        self.uc = types.SimpleNamespace(UC_HOOK_CODE=0, UC_HOOK_BLOCK=0)
        self.u = types.SimpleNamespace(hook_add=nothing, mem_write=self.write)

    def write(self, a, data):
        self.map[a - RAM:a - RAM + len(data)] = bytes(data)

    def mem(self, a, n):
        return self.map[a - RAM:a - RAM + n] if RAM <= a < RAM + SIZE else self.fw.bytes(a, n)

    def r32(self, a):
        return struct.unpack('<I', self.mem(a, 4))[0]

    def w32(self, a, v):
        self.write(a, struct.pack('<I', v & 0xFFFFFFFF))

    def reg(self, name, value=None):
        n = {'SP': 13, 'LR': 14, 'PC': 15}.get(name) or int(name[1:])
        if value is not None:
            self.regs[n] = value & 0xFFFFFFFF
        return self.regs[n]

    def s(self, n, value=None):
        if value is not None:
            self.vfp[n] = struct.unpack('<I', struct.pack('<f', value))[0]
        return struct.unpack('<f', struct.pack('<I', self.vfp[n]))[0]

    arg = guiemu.Machine.arg

    def replace(self, a, fn):
        self.entries[a] = fn


class Graphics(guiemu.Graphics):
    """From a cold start every object is made here, except the display and the window surfaces, which the firmware's own code makes."""

    def __init__(self, m, log=False):
        super().__init__(m, log)
        self.obj.clear()
        self.surface = self.context = self.display = 0

    def at_100bcb48_eglMakeCurrent(self):
        surface, context = self.m.arg(1), self.m.arg(3)
        self.store()
        if context and not isinstance(self.obj.get(context), guiemu.vg.Context):
            self.obj[context] = guiemu.vg.Context()
        if surface and not isinstance(self.obj.get(surface), guiemu.vg.Surface):
            o = self.obj[surface] = guiemu.vg.Surface(None)
            o.buffers = [guiemu.vg.Image(self.order(surface), self.m.r32(surface + W), self.m.r32(surface + H)) for _ in range(2)]
            o.image = o.buffers[self.m.r32(surface + INDEX)]
        self.display, self.surface, self.context = self.m.arg(0), surface, context
        return 1

    def order(self, surface):
        return (self.m.r32(surface + ORDER) & 3) << 6 | 1         # the firmware sets it after it makes the surface (0x9026CAD8)

    def store(self):
        """Put the picture of the current window surface into its memory, because the firmware also uses such memory as an image."""
        o = self.obj.get(self.surface)
        if hasattr(o, 'buffers') and (address := self.m.r32(self.surface + BUFFERS + 4 * self.m.r32(self.surface + INDEX))):
            self.m.write(address, guiemu.vg.pack(o.image.px[::-1], self.order(self.surface)).tobytes())

    def at_10099d18_vgFlush(self):
        self.store()

    def at_1009a128_vgFinish(self):
        self.store()

    # this and eglGetError have public entries of one branch
    def at_100be08c_eglGetCurrentContext(self):
        return self.context

    def at_100abb08_eglSwapBuffers(self):
        """Show the buffer just drawn, and change over to the other, as the replaced code does."""
        surface = self.m.arg(1)
        o, index = self.obj[surface], self.m.r32(surface + INDEX)
        now, self.surface = self.surface, surface
        self.store()
        self.surface = now
        self.m.w32(surface + INDEX, index ^ 1)
        o.image = o.buffers[index ^ 1]
        self.frames += 1
        return 1


# the first two are too short for a stub, and the query needs what the firmware's own code keeps about a window surface
for name in ('at_100bccd8_eglGetCurrentContext', 'at_100bcdac_eglGetError', 'at_100bd68c_eglQuerySurface'):
    delattr(guiemu.Graphics, name)


def serve(sock, m, g):
    entries = sorted(m.entries)
    sock.sendall(struct.pack(f'<{1 + len(entries)}I', len(entries), *entries))
    want = 33 * 4
    while True:
        msg = b''
        while len(msg) < want:
            part = sock.recv(want - len(msg))
            if not part:
                return
            msg += part
        n, *rest = struct.unpack('<33I', msg)
        m.regs, m.vfp = rest[:16], rest[16:]
        try:
            r = m.entries[entries[n]]()
        except Exception as e:                           # the firmware has to go on
            g.notes[f'{type(e).__name__} in the function at {entries[n]:#x}: {e}'] += 1
            r = 0
        sock.sendall(struct.pack('<2I', (m.regs[0] if r is None else int(r)) & 0xFFFFFFFF, m.vfp[0]))


def picture(m, screen, path):
    """What the LCD controller is set to fetch."""
    with open(screen) as f:
        address, stride = (int(x, 16) for x in (f.read().split() + ['0', '0'])[:2])
    if not address:
        return print('the LCD shows nothing yet')
    px = np.frombuffer(m.mem(address, stride * guiemu.HEIGHT), np.uint8).reshape(guiemu.HEIGHT, stride // 4, 4)
    guiemu.png(path, px[:, :guiemu.WIDTH, :3])
    print(f'wrote {path} from {address:#x}, window {m.r32(guiemu.CTX + 4):#x} state {m.r32(guiemu.CTX + 0xC):#x}')


def main(argv):
    qemu, link, nor, card, edits = (take_option(argv, f'--{n}') for n in ('qemu', 'link', 'nor', 'card', 'edits'))
    seconds, shots = float(take_option(argv, '--seconds', '10')), take_option(argv, '--shots', '')
    out, iolog = take_option(argv, '-o', os.path.join(ROOT, 'work', 'qemu.png')), take_option(argv, '--iolog')
    log = '--log' in argv and not argv.remove('--log')
    if argv or not qemu or not link:
        usage(__doc__)
    binary = os.path.join(qemu, 'build', 'qemu-system-arm')
    if not os.access(binary, os.X_OK):
        sys.exit(f'{binary} not found. Build QEMU with the D5300 machine first: qemu/build.sh {qemu} (see docs/emulation.md)')
    if not os.path.exists(link):
        sys.exit(f'{link} not found. Make one: python3 tools/krlink.py none --script > {link}')
    ram = f'/dev/shm/d5300-{os.getpid()}.ram'
    folder = tempfile.mkdtemp()
    path, screen = os.path.join(folder, 'vg'), os.path.join(folder, 'screen')
    with open(ram, 'wb') as f:
        f.truncate(SIZE)
    listener = socket.socket(socket.AF_UNIX)
    listener.bind(path)
    listener.listen(1)
    m = Machine(ram)
    g = Graphics(m, log)
    options = {'main': Firmware().path, 'loader': os.path.join(ROOT, 'work', 'loader.bin'), 'link': link, 'nor': nor, 'edits': edits,
               'iolog': iolog, 'vg': path, 'screen': screen, 'memory-backend': 'ram0'}
    if not os.path.exists(options['loader']):
        del options['loader']
    process = subprocess.Popen(
        [binary, '-M', 'd5300,' + ','.join(f'{k}={v}' for k, v in options.items() if v),
         '-object', f'memory-backend-file,id=ram0,size={SIZE >> 20}M,mem-path={ram},share=on', '-display', 'none', '-serial', 'none',
         '-monitor', 'none'] + (['-drive', f'if=sd,format=raw,file={card}'] if card else []))
    try:
        listener.settimeout(20)
        sock = listener.accept()[0]
        sock.settimeout(None)
        threading.Thread(target=serve, args=(sock, m, g), daemon=True).start()
        start, todo = time.time(), sorted(float(x) for x in shots.split(',') if x)
        while time.time() - start < seconds and process.poll() is None:
            time.sleep(0.02)
            if todo and time.time() - start >= todo[0]:
                picture(m, screen, f'{os.path.splitext(out)[0]}-{todo.pop(0):g}.png')
        picture(m, screen, out)
    finally:
        process.kill()
        process.wait()
        os.unlink(ram)
        shutil.rmtree(folder)
    print(sum(g.calls.values()), 'graphics calls,', g.frames, 'buffer swaps')
    print('  ' + ', '.join(f'{k} {v}' for k, v in g.calls.most_common(60)))
    for k, v in g.notes.most_common(20):
        print(f'  note: {k} ({v})')


if __name__ == '__main__':
    main(sys.argv[1:])
