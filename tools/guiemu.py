#!/usr/bin/env python3
"""Draw the D5300's menus on the PC: the firmware's own GUI code in Unicorn, with OpenVG done in software. No camera involved.

  work/venv/bin/python tools/guiemu.py [--ram DIR] [--dump NAME] [--window N] [--keys K,K,...] [--steps] [--edits RECIPE.json] [-o FILE.png]
  work/venv/bin/python tools/guiemu.py [--ram DIR] [--dump NAME] --survey FIRST,LAST

  --ram     folder of the dumps (default work/ram)
  --dump    RAM dump of your own camera to start from (default ram_menu, the file DIR/ram_menu.bin): 0x10000000 onwards, read with
            ptpread.py while a menu is open, or saved from QEMU with pmemsave
  --window  window to open, such as 0x68 for the Shooting menu or 0x34E for NEF (RAW) recording (default: the dump's own)
  --keys    buttons to press through the application: up, down, left, right, ok, or a key number. Not with --window, because the
            application must be on the same screen as the window
  --settings IDS   print these settings after each key, such as 0xBD,0xBE
  --steps   also write a picture after each key, as FILE-1.png and so on
  --trace   print the messages between the menu and GUI tasks
  --events  window events to send directly, without the application: 4 repaint, 5 up, 6 down
  --edits   patch recipe to try, in emulated memory only; no firmware image is written. Edits in data that start-up copies to RAM are
            made in the dump's copy too
  --file    another decoded block 1. The dump's RAM copies stay as they are, so a patched block's edits in copied data have no effect
  --survey  open every window in a range and report what each one draws; writes no picture
  -o        picture to write (default work/gui.png)
  --log     list every OpenVG call

The window's own state machine runs: it loads pictures, lays out text and draws. Every OpenVG and EGL entry point used by the GUI is
replaced by tools/openvg.py. With --keys the menu controller and the GUI task run too, exchanging messages through emulated
T-Kernel mailboxes; other operating-system calls return success and messages to other tasks are dropped. Objects made before the dump was taken are unknown,
so a window is opened afresh. Pictures contain Nikon's artwork and dumps the camera's serial number, so do not commit or share them."""
import collections
import json
import multiprocessing
import os
import struct
import sys
import zlib

import numpy as np

import openvg as vg
from build_ram_image import COPIES
from fwlib import ROOT, Image as Firmware, need_dump, take_option, usage

CTX, STOP, STACK = 0x105B45C4, 0x7FFF0000, 0x70180000
EVENT, OPEN, CLOSE, RESET, FOCUS = 0x100A7E3C, 0x100A8110, 0x100A8150, 0x90107C19, 0x9028B8E5
SETTINGS = 0x912B7EF8                            # descriptor table; the first word of each points to the live value
HANDLES = 0x2FD00000                             # made-up handles; inside emulated RAM, never holding anything
WIDTH, HEIGHT = 720, 480


def png(path, rgb):
    h, w, _ = rgb.shape
    raw = b''.join(b'\0' + rgb[y].tobytes() for y in range(h))
    part = lambda tag, d: struct.pack('>I', len(d)) + tag + d + struct.pack('>I', zlib.crc32(tag + d))
    with open(path, 'wb') as f:
        f.write(b'\x89PNG\r\n\x1a\n' + part(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)) +
                part(b'IDAT', zlib.compress(raw)) + part(b'IEND', b''))


class Machine:
    """CPU, flash, RAM dump, and a table of functions that Python answers."""

    def __init__(self, dump, block=None):
        import unicorn
        from unicorn import arm_const
        self.uc, self.arm = unicorn, arm_const
        u = self.u = unicorn.Uc(unicorn.UC_ARCH_ARM, unicorn.UC_MODE_ARM)
        u.ctl_set_cpu_model(arm_const.UC_CPU_ARM_CORTEX_A9)
        fw = Firmware(block)
        u.mem_map(0x90000000, 0x2000000)
        u.mem_write(fw.base, fw.data)
        u.mem_map(0x10000000, 0x20000000)
        with open(dump, 'rb') as f:
            self.ram = f.read()
        u.mem_write(0x10000000, self.ram)
        u.mem_map(0x70000000, 0x200000)
        u.mem_map(STOP, 0x1000)
        u.reg_write(arm_const.UC_ARM_REG_C1_C0_2, u.reg_read(arm_const.UC_ARM_REG_C1_C0_2) | 0xF << 20)
        u.reg_write(arm_const.UC_ARM_REG_FPEXC, 1 << 30)
        self.svcs, self.mmio, self.fault = collections.Counter(), collections.Counter(), None
        u.hook_add(unicorn.UC_HOOK_INTR, self._intr)
        u.hook_add(unicorn.UC_HOOK_MEM_INVALID, self._bad)

    def reg(self, name, value=None):
        r = getattr(self.arm, 'UC_ARM_REG_' + name)
        if value is None:
            return self.u.reg_read(r)
        self.u.reg_write(r, value & 0xFFFFFFFF)

    def s(self, n, value=None):
        if value is None:
            return struct.unpack('<f', struct.pack('<I', self.reg(f'S{n}')))[0]
        self.reg(f'S{n}', struct.unpack('<I', struct.pack('<f', value))[0])

    def arg(self, n):
        return self.reg(f'R{n}') if n < 4 else self.r32(self.reg('SP') + 4 * (n - 4))

    def mem(self, a, n):
        return bytes(self.u.mem_read(a, n))

    def r32(self, a):
        return struct.unpack('<I', self.u.mem_read(a, 4))[0]

    def w32(self, a, v):
        self.u.mem_write(a, struct.pack('<I', v & 0xFFFFFFFF))

    def _intr(self, u, number, _):
        self.svcs[number, self.reg('PC'), self.reg('LR')] += 1
        if number == 2:
            self.reg('R0', 0)
        else:
            self.fault = f'exception {number} at {self.reg("PC"):#x}'
            u.emu_stop()

    def _bad(self, u, kind, a, size, value, _):
        if 0xA0000000 <= a < 0xC0000000 and kind != self.uc.UC_MEM_FETCH_UNMAPPED:
            self.mmio[a, self.reg('PC')] += 1
            u.mem_map(a & ~0xFFF, 0x1000)
            return True
        self.fault = f'access to {a:#x} at {self.reg("PC"):#x}, lr {self.reg("LR"):#x}'
        return False

    def replace(self, a, fn):
        """Answer a function in Python: fn() may return a value for r0."""
        def hook(u, addr, size, _):
            r = fn()
            if r is not None:
                self.reg('R0', r)
            self.reg('PC', self.reg('LR'))
        self.u.hook_add(self.uc.UC_HOOK_CODE, hook, begin=a, end=a)

    def call(self, f, *args, limit=0, seconds=20):
        for i, v in enumerate(args):
            self.reg(f'R{i}', v)
        self.reg('SP', STACK)
        self.reg('LR', STOP)
        self.fault = None
        try:
            self.u.emu_start(f, STOP, timeout=seconds * 1000000, count=limit)
        except self.uc.UcError as e:
            self.fault = self.fault or str(e)
        if self.reg('PC') & ~1 == STOP:
            return True
        self.fault = self.fault or f'still running at {self.reg("PC"):#x}, lr {self.reg("LR"):#x}'
        return False


class Graphics:
    """The OpenVG and EGL entry points of the firmware, answered by openvg.py."""

    def __init__(self, m, log=False):
        self.m, self.log = m, log
        self.obj, self.next, self.notes = {}, HANDLES, collections.Counter()
        self.calls = collections.Counter()
        self.draw = vg.Renderer(lambda t: self.notes.update([t]))
        self.screen = vg.Image(0xC1, WIDTH, HEIGHT)
        self.frames = 0
        self.display, self.surface, self.context = 0x10132B20, 0x11D4E4A0, 0x11D4F500   # seen in the dumps' eglMakeCurrent
        self.window_surface = self.surface
        self.obj[self.surface] = vg.Surface(self.screen)
        self.obj[self.context] = vg.Context()
        for name in dir(self):
            if name[:3] == 'at_':
                self.install(int(name.split('_')[1], 16), name)
        m.u.hook_add(m.uc.UC_HOOK_CODE, self._glyph_found, begin=0x10044BD0, end=0x10044BD0)
        m.u.hook_add(m.uc.UC_HOOK_BLOCK, self._other, begin=0x10099C00, end=0x1009E720)
        self.known = {int(n.split('_')[1], 16) for n in dir(self) if n[:3] == 'at_'}

    def install(self, a, name):
        fn, short = getattr(self, name), name.split('_', 2)[2]

        def run():
            self.calls[short] += 1
            if self.log:
                print(f"{short}({', '.join(f'{self.m.arg(i):#x}' for i in range(4))}; "
                      f"{', '.join(f'{self.m.s(i):.4g}' for i in range(4))}) from {self.m.reg('LR'):#x}")
            return fn()
        self.m.replace(a, run)

    def _glyph_found(self, u, a, size, _):
        """The text code just looked a glyph up in its cache. One made before the dump is unknown here: have it made again."""
        entry, font, glyph = self.m.reg('R0'), self.m.reg('R6'), self.m.r32(self.m.reg('SP') + 0x50)
        if glyph not in self.font(self.m.r32(font + 0x30)):
            self.m.w32(entry, 0xFFFFFFFF)

    def _other(self, u, a, size, _):
        if a not in self.known:
            self.notes[f'graphics code at {a:#x} ran natively, from {self.m.reg("LR"):#x}'] += 1

    # --- objects
    def add(self, o):
        self.next += 0x10
        self.obj[self.next] = o
        return self.next

    def ctx(self):
        return self.obj[self.context]

    def target(self):
        s = self.obj.get(self.surface)
        return s.image if s else self.screen

    def path(self, h):
        if not isinstance(self.obj.get(h), vg.Path):
            self.obj[h] = vg.Path()
            self.old_rectangle(h, self.obj[h])
        return self.obj[h]

    def old_rectangle(self, h, path):
        """The toolkit keeps a rectangle path (+0x48) and only rebuilds it when the size (+0x40, +0x44) changes. Make it again."""
        ram, word, i = self.m.ram, struct.pack('<I', h), -1
        while (i := ram.find(word, i + 1)) != -1:
            if i % 4 == 0 and i >= 8:
                w, hh = struct.unpack_from('<2I', ram, i - 8)
                if 0 < w <= 4096 and 0 < hh <= 4096:
                    path.append([2, 4, 4, 4, 0], [-w / 2, -hh / 2, w / 2, -hh / 2, w / 2, hh / 2, -w / 2, hh / 2])
                    return

    def paint(self, h):
        if not h:
            return None
        if not isinstance(self.obj.get(h), vg.Paint):
            self.obj[h] = o = vg.Paint()
            # text code keeps the colour it set last (+0x7C0) and does not set it again
            ram, word, i = self.m.ram, struct.pack('<I', h), -1
            while (i := ram.find(word, i + 1)) != -1:
                if i % 4 == 0 and i + 0x7C4 <= len(ram) and (v := struct.unpack_from('<I', ram, i + 0x7C0)[0]) & 0xFF:
                    o.color = tuple((v >> s & 255) / 255 for s in (24, 16, 8, 0))
                    break
        return self.obj[h]

    def image(self, h):
        if not isinstance(self.obj.get(h), vg.Image):
            w, hh, fmt = (self.m.r32(h + o) for o in (0xC, 0x10, 0x14))
            if not (0 < w <= 4096 and 0 < hh <= 4096):
                w = hh = 1
            self.obj[h] = vg.Image(fmt, w, hh)
            self.obj[h].unknown = True
        return self.obj[h]

    def floats(self, a, n):
        return list(struct.unpack(f'<{n}f', self.m.mem(a, 4 * n))) if n > 0 else []

    def ints(self, a, n):
        return list(struct.unpack(f'<{n}i', self.m.mem(a, 4 * n))) if n > 0 else []

    # --- state
    def at_1009a0fc_vgGetError(self): return 0
    def at_10099d18_vgFlush(self): return None
    def at_1009a128_vgFinish(self): return None

    def at_1009a13c_vgSetf(self):
        self.ctx().v[self.m.arg(0)] = self.m.s(0)

    def at_1009a194_vgSeti(self):
        self.ctx().v[self.m.arg(0)] = self.m.arg(1)

    def at_1009a23c_vgSetfv(self):
        self.ctx().v[self.m.arg(0)] = self.floats(self.m.arg(2), self.m.arg(1))

    def at_1009a2b8_vgSetiv(self):
        self.ctx().v[self.m.arg(0)] = self.ints(self.m.arg(2), self.m.arg(1))

    def at_1009a3b0_vgGetf(self):
        self.m.s(0, float(self.ctx().v.get(self.m.arg(0), 0)))

    def at_1009a408_vgGeti(self):
        return int(self.ctx().v.get(self.m.arg(0), 0))

    def at_1009a4b8_vgGetfv(self):
        v = self.ctx().v.get(self.m.arg(0), [])
        for i in range(self.m.arg(1)):
            self.m.u.mem_write(self.m.arg(2) + 4 * i, struct.pack('<f', v[i] if i < len(v) else 0.0))

    # --- object parameters
    def at_1009a7d0_vgSetParameteri(self):
        o, p, v = self.paint(self.m.arg(0)), self.m.arg(1), self.m.arg(2)
        if p == 0x1A00:
            o.kind = v
        elif p == 0x1A06:
            o.tiling = v
        else:
            self.notes[f'vgSetParameteri {p:#x} ignored'] += 1

    def at_1009aec0_vgGetParameteri(self):
        h, p = self.m.arg(0), self.m.arg(1)
        if 0x1600 <= p <= 0x1605:
            o = self.path(h)
            return {0x1600: 0, 0x1601: o.datatype, 0x1604: len(o.segments), 0x1605: len(o.coords)}.get(p, 0)
        if 0x1E00 <= p <= 0x1E02:
            o = self.image(h)
            return (o.fmt, o.w, o.h)[p - 0x1E00]
        return 0

    def at_1009ad5c_vgGetParameterf(self):
        o, p = self.path(self.m.arg(0)), self.m.arg(1)
        self.m.s(0, {0x1602: o.scale, 0x1603: o.bias}.get(p, 0.0))

    # --- matrices
    def at_1009b5a0_vgLoadIdentity(self):
        c = self.ctx()
        c.matrix[c.v[vg.MATRIX_MODE]] = vg.IDENTITY.copy()

    def at_1009b5c0_vgLoadMatrix(self):
        c = self.ctx()
        c.matrix[c.v[vg.MATRIX_MODE]] = np.array(self.floats(self.m.arg(0), 9)).reshape(3, 3).T

    def at_1009b72c_vgGetMatrix(self):
        self.m.u.mem_write(self.m.arg(0), struct.pack('<9f', *self.ctx().mat().T.ravel()))

    def at_1009ba78_vgTranslate(self):
        self.ctx().mul([[1, 0, self.m.s(0)], [0, 1, self.m.s(1)], [0, 0, 1]])

    def at_1009bafc_vgScale(self):
        self.ctx().mul([[self.m.s(0), 0, 0], [0, self.m.s(1), 0], [0, 0, 1]])

    def at_1009bc04_vgRotate(self):
        t = np.radians(self.m.s(0))
        self.ctx().mul([[np.cos(t), -np.sin(t), 0], [np.sin(t), np.cos(t), 0], [0, 0, 1]])

    # --- paths
    def at_1009bddc_vgCreatePath(self):
        return self.add(vg.Path(self.m.arg(1), self.m.s(0), self.m.s(1)))

    def at_1009bea4_vgClearPath(self):
        o = self.path(self.m.arg(0))
        o.segments, o.coords = [], []

    def at_1009bf04_vgDestroyPath(self): return None

    def at_1009c0dc_vgAppendPathData(self):
        o, n = self.path(self.m.arg(0)), self.m.arg(1)
        seg = self.m.mem(self.m.arg(2), n)
        k = sum(vg.Path.COUNT[s & 0x1E] for s in seg)
        size, code = ((1, 'b'), (2, 'h'), (4, 'i'), (4, 'f'))[o.datatype]
        o.append(seg, struct.unpack(f'<{k}{code}', self.m.mem(self.m.arg(3), k * size)))

    def at_1009c654_vgPathTransformedBounds(self):
        for i, v in enumerate(self.path(self.m.arg(0)).bounds(self.ctx().matrix[vg.PATH])):
            self.m.u.mem_write(self.m.arg(1 + i), struct.pack('<f', v))

    def at_1009c718_vgDrawPath(self):
        self.draw.draw_path(self.ctx(), self.target(), self.path(self.m.arg(0)), self.m.arg(1))

    # --- paints
    def at_1009c794_vgCreatePaint(self): return self.add(vg.Paint())
    def at_1009c7f0_vgDestroyPaint(self): return None

    def at_1009c858_vgSetPaint(self):
        for mode in (vg.FILL, vg.STROKE):
            if self.m.arg(1) & mode:
                self.ctx().paint[mode] = self.paint(self.m.arg(0))
                self.ctx().v['paint', mode] = self.m.arg(0)

    def at_1009c8fc_vgGetPaint(self):
        return self.ctx().v.get(('paint', self.m.arg(0)), 0)

    def at_1009c950_vgSetColor(self):
        v, o = self.m.arg(1), self.paint(self.m.arg(0))
        o.color = tuple((v >> s & 255) / 255 for s in (24, 16, 8, 0))

    def at_1009ca0c_vgPaintPattern(self):
        o, h = self.paint(self.m.arg(0)), self.m.arg(1)
        o.pattern = self.image(h) if h else None
        o.kind = 0x1B03

    # --- images
    def at_1009caa0_vgCreateImage(self):
        fmt, w, h = (self.m.arg(i) for i in range(3))
        return self.add(vg.Image(fmt, w, h))

    def at_1009cbbc_vgDestroyImage(self):
        return None

    def at_1009e59c_vgCreateImageFromMemory(self):
        fmt, w, h, _, ptr, stride = (self.m.arg(i) for i in range(6))
        if fmt == 0x40000000:                                   # the maker's own: photos, as the JPEG unit writes them
            px = vg.Yuv(np.frombuffer(self.m.mem(ptr, stride * h), np.uint8), w, h, stride)
        else:
            px = None if fmt & ~0xFF else vg.unpack(self.m.mem(ptr, stride * h), fmt, w, h, stride)
        if px is None:
            self.notes[f'image format {fmt:#x} not supported'] += 1
        return self.add(vg.Image(fmt, w, h, px))

    def at_1009ccd0_vgImageSubData(self):
        h, data, stride, fmt, x, y, w, hh = (self.m.arg(i) for i in range(8))
        stride, o = stride - (stride >> 31 << 32), self.image(h)
        base = data + stride * (hh - 1) if stride < 0 else data
        px = vg.unpack(self.m.mem(base, abs(stride) * hh), fmt, w, hh, abs(stride))
        if px is None:
            self.notes[f'pixel format {fmt:#x} not supported'] += 1
            return
        x, y = x - (x >> 31 << 32), y - (y >> 31 << 32)
        px = px[::-1] if stride < 0 else px
        cw, ch = min(w, o.w - x), min(hh, o.h - y)
        if x >= 0 and y >= 0 and cw > 0 and ch > 0:
            o.px[y:y + ch, x:x + cw] = px[:ch, :cw]

    def at_1009cc24_vgClearImage(self):
        o, (x, y, w, h) = self.image(self.m.arg(0)), (self.m.arg(i) for i in range(1, 5))
        self.draw.clear(self.ctx(), o, x, y, w, h)

    def at_1009ceb8_vgChildImage(self):
        o, (x, y, w, h) = self.image(self.m.arg(0)), (self.m.arg(i) for i in range(1, 5))
        child = vg.Image(o.fmt, w, h, o.px[y:y + h, x:x + w])          # shares the parent's pixels
        child.unknown = o.unknown
        return self.add(child)

    def at_1009db00_vgLookupSingle(self):
        d, s = self.image(self.m.arg(0)), self.image(self.m.arg(1))
        table = vg.unpack(self.m.mem(self.m.arg(2), 1024), 0x02 if self.m.arg(5) else 0x01, 256, 1, 1024)[0]
        channel = {8: 0, 4: 1, 2: 2, 1: 3}[self.m.arg(3)]
        w, h = min(d.w, s.w), min(d.h, s.h)
        d.px[:h, :w] = table[(s.px[:h, :w, channel].clip(0, 1) * 255 + 0.5).astype(int)]
        d.unknown = s.unknown

    def at_1009d3e0_vgReadPixels(self):
        data, stride, fmt, x, y, w, h = (self.m.arg(i) for i in range(7))
        stride, t = stride - (stride >> 31 << 32), self.target()
        rows = vg.pack(t.px[y:y + h, x:x + w], fmt)
        if rows is None:
            self.notes[f'reading pixels as {fmt:#x} not supported'] += 1
            return
        for j, row in enumerate(rows):
            self.m.u.mem_write((data + stride * j) & 0xFFFFFFFF, row.tobytes())

    def at_1009d120_vgDrawImage(self):
        o = self.image(self.m.arg(0))
        if o.unknown:
            self.notes['images drawn whose pixels are not in the dump'] += 1
        self.draw.draw_image(self.ctx(), self.target(), o)

    def at_1009bd88_vgClear(self):
        a = [self.m.arg(i) for i in range(4)]
        self.draw.clear(self.ctx(), self.target(), *(v - (v >> 31 << 32) for v in a))

    # --- fonts
    def at_1009dcb8_vgCreateFont(self): return self.add({})

    def at_1009dd30_vgDestroyFont(self): return None

    def font(self, h):
        if not isinstance(self.obj.get(h), dict):
            self.obj[h] = {}
        return self.obj[h]

    def at_1009dd98_vgSetGlyphToPath(self):
        f, i, p = self.m.arg(0), self.m.arg(1), self.m.arg(2)
        copy = None
        if p:
            o = self.path(p)
            copy = vg.Path()
            copy.segments, copy.coords = list(o.segments), list(o.coords)
        self.font(f)[i] = copy, self.floats(self.m.arg(4), 2), self.floats(self.m.arg(5), 2)

    def at_1009df9c_vgClearGlyph(self):
        self.font(self.m.arg(0)).pop(self.m.arg(1), None)

    def at_1009e014_vgDrawGlyph(self):
        glyph, c = self.font(self.m.arg(0)).get(self.m.arg(1)), self.ctx()
        if glyph is None:
            self.notes['glyphs drawn that the dump does not hold'] += 1
            return
        path, origin, escape = glyph
        x, y = c.v[vg.GLYPH_ORIGIN]
        if path and self.m.arg(2):
            shift = np.array([[1, 0, x - origin[0]], [0, 1, y - origin[1]], [0, 0, 1]])
            self.draw.draw_path(c, self.target(), path, self.m.arg(2), c.matrix[vg.GLYPH] @ shift)
        c.v[vg.GLYPH_ORIGIN] = [x + escape[0], y + escape[1]]

    # --- EGL
    def at_100bcb48_eglMakeCurrent(self):
        surface, context = self.m.arg(1), self.m.arg(3)
        if context and not isinstance(self.obj.get(context), vg.Context):
            self.obj[context] = vg.Context()
        if surface and surface not in self.obj:
            self.notes[f'unknown surface {surface:#x} drawn to the screen'] += 1
            self.obj[surface] = vg.Surface(self.screen)
        if context:
            self.surface, self.context = surface, context
        return 1

    def at_100bcd08_eglGetCurrentDisplay(self): return self.display
    def at_100bccd8_eglGetCurrentContext(self): return self.context
    def at_100bccdc_eglGetCurrentSurface(self): return self.surface
    def at_100bcdac_eglGetError(self): return 0x3000
    def at_100bc9f0_eglCreateContext(self): return self.add(vg.Context())
    def at_100bcae4_eglDestroyContext(self): return 1
    def at_100bd594_eglDestroySurface(self): return 1

    def at_100bd1f0_eglCreatePbufferFromClientBuffer(self):
        return self.add(vg.Surface(self.image(self.m.arg(2))))

    def at_100bd68c_eglQuerySurface(self): return 1

    def at_100abb08_eglSwapBuffers(self):
        self.frames += 1
        return 1

    def picture(self):
        px = self.screen.px[::-1, :, :3].clip(0, 1)
        return (px * 255 + 0.5).astype(np.uint8)


def apply_edits(m, recipe):
    """Change the flash, and for an edit in a section that start-up copies to RAM, the dump's copy too: the firmware reads that one."""
    with open(recipe) as f:
        edits = json.load(f)['edits']
    for e in edits:
        a, old, new = int(e['address'], 16), bytes.fromhex(e['old']), bytes.fromhex(e['new'])
        if e['block'] != 1 or m.mem(a, len(old)) != old or len(old) != len(new):
            sys.exit(f'{recipe}: stock bytes at {a:#x} do not match')
        m.u.mem_write(a, new)
        for flash, ram, n in COPIES:
            if flash <= a < flash + n:
                if m.mem(ram + a - flash, len(old)) != old:
                    sys.exit(f'{recipe}: the RAM copy of {a:#x} in this dump does not hold the stock bytes')
                m.u.mem_write(ram + a - flash, new)


def open_window(m, window):
    """Close the window in the dump and open another, as FUN_90107b46 and FUN_90107d10 do."""
    message, setup = m.mem(CTX + 0x18, 0x40), m.mem(CTX + 0x80, 0x50)
    extra, ident = m.r32(CTX + 0xFC), m.r32(CTX + 0x64)
    if not m.call(CLOSE, CTX):
        return False
    spare = STACK + 0x1000
    m.u.mem_write(spare, bytes(len(message)))
    m.u.mem_write(spare + 0x100, setup)
    m.w32(STACK, ident)                          # fifth argument
    if not m.call(RESET, CTX, spare, spare + 0x100, extra):
        return False
    m.call(FOCUS, m.r32(CTX + 0x10C0), CTX + 0x10C4)
    return m.call(OPEN, CTX, window)


class App:
    """The menu controller and the GUI task, taking turns. A mailbox wait in one runs the other."""
    CONTROLLER, GUI_BOX, MENU_BOX = 0x102FD78C, 0x90, 0xBE
    GUI_HANDLER, MENU_HANDLER, KEY_HANDLER, EXECUTE = 0x900D39BD, 0x90032BC9, 0x900328C9, 0x90032C93
    CURRENT_VIEW, NEW_EVENT, FREE_MESSAGE, RECEIVE, TRAP = 0x9003FAD9, 0x900D5933, 0x9024ECE5, 0x10039E70, STOP + 0x800
    TIMER_QUEUE, TIMER_TASK = 0x9002C794, 0x9002C8F9     # CJAFFTimerMessageGenerator: an alarm queues, its task sends
    KEYS = {'right': 1, 'left': 2, 'up': 3, 'down': 4, 'ok': 10}

    def __init__(self, m, trace=False):
        self.m, self.trace, self.notes = m, trace, collections.Counter()
        self.box = collections.defaultdict(collections.deque)
        self.waiting, self.next_id, self.faults = [], 0x700, []
        self.generator = None
        self.now, self.alarms = 0, {}                    # milliseconds; id: [handler, argument, due time or None]
        self.task = 0x10000000 + m.ram.find(struct.pack('<I', 0x9145DE28))       # the only CGUICTask
        m.replace(0x10039E08, self.create)                                       # tk_cre_mbx
        m.replace(0x10039E28, lambda: 0)                                         # tk_del_mbx
        m.replace(0x10039E48, self.send)                                         # tk_snd_mbx
        m.replace(0x1003A3E0, self.create_alarm)                                 # tk_cre_alm
        m.replace(0x1003A400, lambda: self.alarms.pop(m.reg('R0'), None) and 0 or 0)     # tk_del_alm
        m.replace(0x1003A420, self.start_alarm)                                  # tk_sta_alm
        m.replace(0x1003A448, self.stop_alarm)                                   # tk_stp_alm
        for a, f in ((self.RECEIVE, self.receive), (self.TRAP, self.returned), (self.TIMER_QUEUE, self.queued)):  # tk_rcv_mbx first
            m.u.hook_add(m.uc.UC_HOOK_CODE, f, begin=a, end=a)

    def create(self):
        self.next_id += 1
        return self.next_id

    def create_alarm(self):
        self.next_id += 1
        self.alarms[self.next_id] = [self.m.r32(self.m.reg('R0') + 8), self.m.r32(self.m.reg('R0')), None]
        return self.next_id

    def start_alarm(self):
        if self.m.reg('R0') in self.alarms:
            self.alarms[self.m.reg('R0')][2] = self.now + self.m.reg('R1')
        return 0

    def stop_alarm(self):
        if self.m.reg('R0') in self.alarms:
            self.alarms[self.m.reg('R0')][2] = None
        return 0

    def next_alarm(self, horizon):
        """The next alarm to go off, advancing the clock to it, if it is due by then."""
        due = [(a[2], i) for i, a in self.alarms.items() if a[2] is not None and a[2] <= horizon]
        if not due:
            return None
        self.now, i = min(due)
        self.alarms[i][2] = None
        self.notes['alarms'] += 1
        return self.alarms[i]

    def send(self):
        self.box[self.m.reg('R0')].append(self.m.reg('R1'))
        return 0

    def show(self, box, message):
        if self.trace:
            w = [self.m.r32(message + 12 + 4 * i) for i in range(7)]
            print(f"  {'  ' * len(self.waiting)}message {w[0]:#x} to {box:#x}: " + ' '.join(f'{v:#x}' for v in w[4:]))

    def receive(self, u, addr, size, _):
        box, out = self.m.reg('R0'), self.m.reg('R1')
        if self.box[box]:
            self.m.w32(out, self.box[box].popleft())
            self.m.reg('R0', 0)
        elif self.box[self.GUI_BOX]:                     # run the GUI task, then come back to this instruction
            message = self.box[self.GUI_BOX].popleft()
            self.show(self.GUI_BOX, message)
            return self.nest(u, self.GUI_HANDLER, (self.task, message + 12), lambda: (self.FREE_MESSAGE, (0, message + 12)))
        else:                                            # everything waits: let time pass
            limit = self.m.reg('R2')
            alarm = self.next_alarm(self.now + min(limit, 10000))
            if alarm:
                return self.nest(u, alarm[0], (alarm[1],), self.finish_alarm)
            self.now += min(limit, 10000)
            self.notes['waits that timed out'] += 1
            if self.notes['waits that timed out'] > 2000:
                return u.emu_stop()
            self.m.reg('R0', -0x320000)                  # E_TMOUT
        self.m.reg('PC', self.m.reg('LR'))

    def queued(self, u, addr, size, _):
        self.generator = self.m.reg('R0')

    def finish_alarm(self):
        if self.generator is None:
            return None
        f = self.TIMER_TASK, (self.generator, 1)
        self.generator = None
        return f

    def nest(self, u, f, args, after):
        """Run f in place of the waiting call, then call after(), which returns (function, arguments) or None, then retry the call."""
        self.waiting.append((u.context_save(), after))
        self.m.reg('SP', STACK - 0x20000 * len(self.waiting))
        self.jump(f, args)

    def jump(self, f, args):
        for i, v in enumerate(args):
            self.m.reg(f'R{i}', v)
        self.m.reg('LR', self.TRAP)
        self.m.reg('PC', f)

    def returned(self, u, addr, size, _):
        saved, after = self.waiting[-1]
        step = after and after()
        if step:
            self.waiting[-1] = saved, None
            return self.jump(*step)
        self.waiting.pop()
        u.context_restore(saved)
        self.m.reg('PC', self.RECEIVE)

    def run(self, f, *args):
        ok = self.m.call(f, *args)
        if not ok:
            self.faults.append(f'{self.m.fault} (in {f:#x})')
            self.waiting.clear()
        return self.m.reg('R0') if ok else 0

    def settle(self, limit=200):
        """Deliver messages until nothing is left to do."""
        c, horizon = self.CONTROLLER, self.now + 1000    # animations end within a second; a blinking cursor never does
        for _ in range(limit):
            kind, argument = self.m.r32(c + 0x20), self.m.r32(c + 0x24)
            if kind != 0xFFFFFFFF:                       # a view asked for another screen
                self.m.w32(c + 0x20, 0xFFFFFFFF)
                self.m.w32(c + 0x24, 0)
                self.run(self.EXECUTE, c, kind, argument)
                continue
            box = next((b for b in (self.GUI_BOX, self.MENU_BOX) if self.box[b]), None)
            if box is None:
                alarm = self.next_alarm(horizon)
                if not alarm:
                    break
                self.run(alarm[0], alarm[1])
                step = self.finish_alarm()
                if step:
                    self.run(step[0], *step[1])
                continue
            message = self.box[box].popleft()
            self.show(box, message)
            if box == self.GUI_BOX:
                self.run(self.GUI_HANDLER, self.task, message + 12)
            else:
                self.run(self.MENU_HANDLER, c, message + 12)
            self.run(self.FREE_MESSAGE, 0, message + 12)
        for box, messages in self.box.items():
            if box not in (self.GUI_BOX, self.MENU_BOX):
                while messages:
                    self.notes[f'messages to mailbox {box:#x} dropped'] += 1
                    self.run(self.FREE_MESSAGE, 0, messages.popleft() + 12)

    def press(self, key):
        event = self.run(self.NEW_EVENT)
        if not event:
            return self.faults.append('no event object left')
        for down in (1, 0):
            self.m.w32(event + 12, down)
            self.run(self.KEY_HANDLER, self.CONTROLLER, key, event)
            self.settle()
        self.run(self.m.r32(self.m.r32(event)), event)

    def view(self):
        o = self.run(self.CURRENT_VIEW, self.m.r32(self.CONTROLLER + 0x18))
        try:
            text = self.m.mem(self.m.r32(self.m.r32(self.m.r32(o) - 4) + 4), 40).split(b'\0')[0].decode()
            return text.lstrip('0123456789')
        except (self.m.uc.UcError, UnicodeDecodeError):
            return 'no view'


def survey_one(w):
    m, g, _, ok = survey_start(w)
    drew = g.calls['vgDrawImage'] + g.calls['vgDrawPath'] + g.calls['vgDrawGlyph']
    lit = int((g.picture().max(2) > 16).sum())
    kind = 'fault' if not ok else 'drawn' if lit else 'blank' if drew else 'nothing drawn'
    return kind, (f"{w:#x} page {m.r32(CTX + 0x27C) & 0xFFFF}: {kind}, {g.calls['vgDrawImage']} images, "
                  f"{g.calls['vgDrawGlyph']} glyphs, {lit} lit pixels{'' if ok else '; ' + m.fault}")


def main(argv):
    if '-h' in argv or '--help' in argv:
        usage(__doc__)
    ram = take_option(argv, '--ram', os.path.join(ROOT, 'work', 'ram'))
    dump = os.path.join(ram, take_option(argv, '--dump', 'ram_menu') + '.bin')
    need_dump(dump)
    out = take_option(argv, '-o', os.path.join(ROOT, 'work', 'gui.png'))
    window, events, keys = take_option(argv, '--window'), take_option(argv, '--events', ''), take_option(argv, '--keys', '')
    ids = [int(v, 0) for v in filter(None, take_option(argv, '--settings', '').split(','))]
    if window and keys:
        usage('--keys needs the window the application is on: leave --window out')
    block, recipe, survey = take_option(argv, '--file'), take_option(argv, '--edits'), take_option(argv, '--survey')

    def start(window, log=False):
        m = Machine(dump, block)
        if recipe:
            apply_edits(m, recipe)
        g = Graphics(m, log)
        app = App(m, '--trace' in argv)
        ok = open_window(m, window if window is not None else m.r32(CTX + 4))
        app.settle()
        return m, g, app, ok

    if survey:
        first, last = (int(v, 0) for v in survey.split(','))
        totals = collections.Counter()
        # one short-lived process per window, which gives its emulator's memory back at once
        with multiprocessing.get_context('fork').Pool(2, initializer=globals().update, initargs=({'survey_start': start},),
                                                      maxtasksperchild=1) as pool:
            for kind, line in pool.imap(survey_one, range(first, last + 1)):
                totals[kind] += 1
                print(line, flush=True)
        print(dict(totals))
        return 0

    m, g, app, ok = start(int(window, 0) if window else None, '--log' in argv)
    for e in filter(None, events.split(',')):
        ok = ok and m.call(EVENT, CTX, int(e, 0))
    for i, key in enumerate(filter(None, keys.split(',')), 1):
        app.press(App.KEYS[key] if key in App.KEYS else int(key, 0))
        print(f"{key}: {app.view()}, window {m.r32(CTX + 4):#x}, page {m.r32(CTX + 0x27C) & 0xFFFF}",
              *(f'{v:#x}={m.r32(m.r32(SETTINGS + 0x14 * v))}' for v in ids))
        if '--steps' in argv:
            png(f'{os.path.splitext(out)[0]}-{i}.png', g.picture())
    ok = ok and not app.faults
    print(f"window {m.r32(CTX + 4):#x}, page {m.r32(CTX + 0x27C) & 0xFFFF}: {'finished' if ok else '; '.join(app.faults) or m.fault}")
    print(f"{sum(g.calls.values())} graphics calls, {g.frames} buffer swaps, {sum(m.svcs.values())} system calls")
    print('  ' + ', '.join(f'{k} {n}' for k, n in g.calls.most_common()))
    for k, n in (g.notes + app.notes).most_common(20):
        print(f'  note: {k} ({n})')
    for (a, pc), n in list(m.mmio.items())[:8]:
        print(f'  hardware register {a:#x} used at {pc:#x} ({n})')
    png(out, g.picture())
    print('wrote', out)
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
