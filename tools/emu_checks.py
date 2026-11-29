#!/usr/bin/env python3
"""Check the compression-menu part of d5300-patch by running the firmware's own code on RAM dumps of a camera, in Unicorn.

  work/venv/bin/python tools/emu_checks.py [--ram DIR] [--recipe FILE] [CHECK ...]       default: every check

  stock      the edits' stock bytes match the firmware, and how many bytes each stage changes
  fill       copying settings to the working copy: 0xBE against 0x4B9
  group7     the per-photo record, built by the real group 7 function
  event      a compression row stores 0xBE; bit depth still stores 0xBD
  keys       RIGHT, OK and LEFT on the NEF page and on the compression page
  burst      which row of the burst table is used
  cost       the remaining-shots estimate for each value of 0xBE
  pool       which RAW+JPEG combinations fit the 67.6 MB buffer pool
  range      values outside 0-2 are refused
  reset      settings_reset_defaults puts 0xBE back to 2
  packet     how the maker-option packet sets 0x4B9 (stock)
  labels     the new English labels decode correctly
  volatile   the earlier variant that sets 0x4B9 instead: nothing is marked for saving
  reach      changing 0xBE or 0x4B9 runs no code that changing the bit depth does not (with real notifications)
  dispatch   all 0x563 elements and 28 keys, stock against patched: only the two intended pairs differ
  recipes    the recipe patch/d5300-patch.json (or --recipe FILE) holds every byte of the edits checked here (only the guard's final jump differs)
  guard      RAW+FINE fix: the guard alone, in the real per-photo function, and the buffer pool with it
  grey       RAW+FINE fix: condition 0x61 and the rows it disables, by the firmware's three availability routines

The edits are in tools/edits/menu.json and tools/edits/menu-rawfine.json. stock, labels and recipes need only the decoded firmware
(work/D5300 from setup.sh); every other check also needs two RAM dumps of your own camera in DIR (default work/ram): ram_idle.bin and
ram_nefmenu.bin, 0x10000000 onwards, read with ptpread.py, the second with the NEF (RAW) recording page open (docs/emulation.md).
Dumps contain the camera's serial number, so never share them. Needs unicorn. It only changes emulator memory. Locks, notifications, some drawing and the
highlighted row are replaced by stand-ins, so a pass shows the logic, not that the camera works. An edit in a section that
start-up copies to RAM is also made in the dump's copy, which must still hold the stock bytes."""
import itertools
import json
import os
import struct
import sys

from build_ram_image import COPIES
from fwlib import ROOT, Image, need, need_dump, take_option, usage

FLASH, RAM, STOP = 0x90020000, 0x10000000, 0x7FFF0000
OK = 0xF0000000
MANAGER, VIEW, GROUP_CTOR_VT, WORK, WORK_LEN = 0x103A601C, 0x105A0640, 0x900E4EB8, 0x103C2274, 0x3C8
BE, BD, B9 = 0x103BA954, 0x103BA950, 0x103BD8BC
QUALITY, SIZE, FN_RAW = 0x103BA850, 0x103BA854, 0x103BD514          # settings 0x87, 0x88 and 0x3B6 (the Fn button's "+NEF")
SCRATCH = 0x10C00000
ram_dir = os.path.join(ROOT, 'work', 'ram')
recipe = os.path.join(ROOT, 'patch', 'd5300-patch.json')
failed = []


EDITS = os.path.join(ROOT, 'tools', 'edits')


def design():
    with open(os.path.join(EDITS, 'menu.json')) as f:
        return json.load(f)


def edits():
    return design()['edits']


def patch():
    return {int(e['address'], 16): bytes.fromhex(e['new']) for e in edits()}


def volatile_patch():
    return {int(e['address'], 16): bytes.fromhex(e['new']) for e in design()['volatile_variant']['edits']}


def fix_edits():
    with open(os.path.join(EDITS, 'menu-rawfine.json')) as f:
        return json.load(f)['edits']


def fix_patch():
    """The menu edits and the RAW+FINE fix together: the menu part of d5300-patch."""
    return {**patch(), **{int(e['address'], 16): bytes.fromhex(e['new']) for e in fix_edits()}}


def ram_copy(a):
    """Where start-up copies this flash address to, or None."""
    for flash, ram, n in COPIES:
        if flash <= a < flash + n:
            return ram + a - flash


def block1():
    return bytearray(Image().data)


def expect(text, got, want):
    good = got == want
    print(f"  {'ok  ' if good else 'FAIL'} {text}: {got}" + ('' if good else f'   expected {want}'))
    if not good:
        failed.append(text)


class Emu:
    def __init__(self, dump='ram_idle', changes=None):
        import unicorn
        from unicorn import arm_const
        self.uc, self.arm = unicorn, arm_const
        code, copies = block1(), []
        for a, b in (changes or {}).items():
            if ram_copy(a):
                copies.append((a, ram_copy(a), bytes(code[a - FLASH:a - FLASH + len(b)]), b))
            code[a - FLASH:a - FLASH + len(b)] = b
        path = need_dump(os.path.join(ram_dir, dump + '.bin'))
        u = self.u = unicorn.Uc(unicorn.UC_ARCH_ARM, unicorn.UC_MODE_ARM)
        u.mem_map(FLASH, (len(code) + 0xFFFF) & ~0xFFFF)
        u.mem_write(FLASH, bytes(code))
        u.mem_map(RAM, 0x4000000)
        with open(path, 'rb') as f:
            u.mem_write(RAM, f.read())
        for a, ram, old, new in copies:                  # as start-up would have copied the patched flash
            if bytes(u.mem_read(ram, len(old))) != old:
                sys.exit(f'{path}: the RAM copy of {a:#x} at {ram:#x} is not the stock value')
            u.mem_write(ram, new)
        u.mem_map(0x70000000, 0x100000)
        u.mem_map(STOP, 0x1000)
        self.stubs, self.rtos_ok = {}, False
        self.code_hook = u.hook_add(unicorn.UC_HOOK_CODE, self._code)
        u.hook_add(unicorn.UC_HOOK_INTR, self._intr)
        # 901449e2/901449c6 lock and unlock the settings; the others queue notifications
        for a in (0x901449E2, 0x901449C6, 0x9010EEFC, 0x9025D04E, 0x9010EE40, 0x9022EEA2):
            self.stubs[a] = lambda e: OK

    def _code(self, u, a, size, data):
        if a in self.stubs:
            r = self.stubs[a](self)
            if r is not None:
                self.set('R0', r)
                self.set('PC', self.get('LR'))

    def _intr(self, u, number, data):
        if self.rtos_ok and number == 2:                 # let RTOS calls succeed
            self.set('R0', 0)
        else:
            u.emu_stop()

    def get(self, r):
        return self.u.reg_read(getattr(self.arm, 'UC_ARM_REG_' + r))

    def set(self, r, v):
        self.u.reg_write(getattr(self.arm, 'UC_ARM_REG_' + r), v & 0xFFFFFFFF)

    def r32(self, a):
        return struct.unpack('<I', self.u.mem_read(a, 4))[0]

    def w32(self, a, v):
        self.u.mem_write(a, struct.pack('<I', v & 0xFFFFFFFF))

    def at(self, addr, fn):
        self.u.hook_add(self.uc.UC_HOOK_CODE, lambda u, a, s, d: fn(), begin=addr, end=addr)

    def run(self, start, limit=2000000):
        try:
            self.u.emu_start(start, STOP, count=limit)
        except self.uc.UcError:
            pass

    def call(self, f, *args, limit=2000000):
        for i, v in enumerate(args):
            self.set(f'R{i}', v)
        self.set('SP', 0x700F0000)
        self.set('LR', STOP | 1)
        self.run(f, limit)
        return self.get('PC') & ~1 == STOP

    def fill(self):
        """Build the group object, clear the working copy and let the settings manager fill it (vtable slot 4)."""
        self.u.mem_write(SCRATCH, bytes(64))
        self.w32(SCRATCH, self.r32(GROUP_CTOR_VT))
        self.u.mem_write(WORK, bytes(WORK_LEN))
        return self.call(0x90144B87, MANAGER, SCRATCH)

    def focus(self, item):
        ctl = self.r32(VIEW + 0x40)
        sub = (ctl + self.r32(self.r32(ctl) - 0x40)) & 0xFFFFFFFF
        self.stubs[self.r32(self.r32(sub)) & ~1] = lambda e: item
        self.stubs[0x901DEF7E] = lambda e: ctl


def check_stock():
    code, total = block1(), {}
    for e in edits():
        a, old, new = int(e['address'], 16), bytes.fromhex(e['stock']), bytes.fromhex(e['new'])
        expect(f"stage {e['stage']} stock bytes at {a:#x}", bytes(code[a - FLASH:a - FLASH + len(old)]).hex(), old.hex())
        total[e['stage']] = total.get(e['stage'], 0) + sum(x != y for x, y in zip(old, new))
    expect('changed bytes per stage, without the CRC', total, {1: 6, 2: 12, 3: 51})


def check_fill():
    for be in range(3):
        for b9 in range(3):
            got = []
            for changes in ({}, patch()):
                e = Emu('ram_idle', changes)
                e.w32(BE, be)
                e.w32(B9, b9)
                done = e.fill()
                got.append((done, e.r32(0x103C25FC), bytes(e.u.mem_read(WORK, WORK_LEN))))
            other = [i for i in range(WORK_LEN) if got[0][2][i] != got[1][2][i] and not 0x388 <= i < 0x38C]
            expect(f'0xBE={be} 0x4B9={b9}: stock copy, patched copy, other bytes changed',
                   (got[0][0], got[0][1], got[1][0], got[1][1], other), (True, b9, True, be, []))


def objects(vtable, dump='ram_idle'):
    """Where a dump holds this vtable address in an aligned word: the objects of that class."""
    with open(need_dump(os.path.join(ram_dir, dump + '.bin')), 'rb') as f:
        ram = f.read()
    key, found, i = struct.pack('<I', vtable), [], ram.find(struct.pack('<I', vtable))
    while i >= 0:
        if i % 4 == 0:
            found.append(RAM + i)
        i = ram.find(key, i + 1)
    return found


def check_group7():
    obj = objects(0x91456D74)
    expect('CSTGCInformationManagerImpl objects', len(obj), 1)
    for be in range(3):
        for name, changes, want in (('stock', {}, 2), ('patched', patch(), be)):
            e = Emu('ram_idle', changes)
            e.w32(BE, be)
            rec = 0x10D00000
            e.u.mem_write(rec, bytes(0x5E40))
            e.at(0x9020859E, e.u.emu_stop)               # just after the fourth memcpy
            e.call(0x902084DD, obj[0], 0, rec)
            expect(f'0xBE={be} {name}: record +0x818, +0x3DC', (e.r32(rec + 0x818), e.r32(rec + 0x3DC)), (want, be))


def commit(changes, event, item):
    e, sets = Emu('ram_nefmenu', changes), []
    e.stubs[0x901DB7FE] = lambda x: OK
    e.focus(item)
    e.w32(BE, 3)                                         # any value the event cannot store
    e.at(0x90144AB6, lambda: sets.append((hex(e.get('R1')), e.r32(e.get('R2')))))
    e.w32(0x10127880 + 0xC, 0)
    e.at(0x901DDD14, e.u.emu_stop)
    e.call(0x901DC2FD, VIEW, event)
    return sets, e.r32(BE), e.r32(0x10127880 + 0xC)


def check_event():
    for row in range(3):
        expect(f'stock row {row}', commit({}, 0x112, 0x80003A6 + row)[0], [('0x2a2', row)])
        expect(f'patched row {row}: set, live value, save flag', commit(patch(), 0x112, 0x80003A6 + row), ([('0xbe', row)], row, 1))
    for ev, v in ((0x3B, 0), (0x3C, 1)):
        expect(f'bit depth event {ev:#x}', commit(patch(), ev, 0x800014F + v)[0], [('0xbd', v)])


def press(changes, item, key):
    e, log = Emu('ram_nefmenu', changes), []
    for a in (0x901DB7FE, 0x901DB7BA, 0x901DEF82):
        e.stubs[a] = lambda x: OK
    e.focus(item)
    buf, code = SCRATCH + 0x10000, STOP + 0x900          # a fake message object
    e.w32(buf, buf + 0x100)
    e.w32(buf + 0x100, code | 1)
    e.u.mem_write(code, b'\x70\x47')
    e.stubs[0x900D58BC] = lambda x: buf
    e.stubs[code] = lambda x: buf + 0x200
    e.stubs[0x9003190A] = lambda x: (log.append(f"post {x.get('R1')} {x.r32(buf + 0x200):#x}"), 0)[1]
    e.at(0x901DC2FC, lambda: log.append(f"event {e.get('R1'):#x}"))
    done = e.call(0x900E516B, VIEW, key)
    return log if done else log + ['did not return']


def check_keys():
    right, left, ok = 1, 2, 10
    for item, ev in ((0x800014F, 0x3B), (0x8000150, 0x3C)):
        both = [f'event {ev:#x}', 'post 1 0x8']
        expect(f'stock {item:#x} RIGHT', press({}, item, right), both)
        expect(f'stock {item:#x} OK', press({}, item, ok), both)
        expect(f'patched {item:#x} RIGHT', press(patch(), item, right), ['post 3 0xbf'])
        expect(f'patched {item:#x} OK', press(patch(), item, ok), both)
        expect(f'patched {item:#x} LEFT', press(patch(), item, left), ['post 0 0x1'])
    expect('stock Display options row RIGHT (the model for the new path)', press({}, 0x800039F, right), ['post 3 0xbf'])
    expect('patched compression row OK', press(patch(), 0x80003A7, ok), ['event 0x112', 'post 0 0x1'])


def check_burst():
    for b9, be, row in ((2, 0, 1), (2, 1, 3), (2, 2, 2), (0, 2, 1), (1, 2, 2)):
        e, got = Emu(), []
        e.w32(BE, be)
        e.w32(B9, b9)
        for r, v in (('R6', MANAGER), ('R9', 1), ('R11', 0), ('SP', 0x700F0000)):
            e.set(r, v)
        e.at(0x900DF6B0, lambda: (got.append(e.get('R8')), e.u.emu_stop()))
        e.run(0x900DF670 | 1)
        expect(f'0x4B9={b9} 0xBE={be}: burst row', got, [row])


def check_cost():
    """CSTMARecordCostInfo, the observer of 0xBE: bytes per RAW file (+0x60) and per shot (+0x64)."""
    obj = 0x104C98D0
    live = Emu()
    want = live.r32(obj + 0x60)
    sizes = {}
    for be in (2, 1, 0):
        for bd in (0, 1):
            e = Emu()
            e.w32(BE, be)
            e.w32(BD, bd)
            ok = e.call(0x90151B7B, obj)
            sizes[be, bd] = e.r32(obj + 0x60) if ok and e.get('R0') == OK else None
    expect('cost of a 14-bit lossy RAW equals the value in the dump', sizes[2, 1], want)
    for (be, bd), want in {(2, 0): 30348426, (1, 0): 41225956, (0, 0): 41244004, (1, 1): 53312100, (0, 1): 53288036}.items():
        expect(f'0xBE={be} {12 + 2 * bd}-bit: bytes per RAW', sizes[be, bd], want)
    e, now, bad = Emu(), {}, 0
    e.at(0x901519FE, lambda: [e.w32(obj + k, v) for k, v in now.items()])   # just after the settings are copied in
    for be in range(3):
        for bd in range(2):
            for quality in range(7):
                for size in range(3):
                    for area in range(2):
                        now.update({0x3C: bd, 0x40: be, 0x44: quality, 0x48: size, 0x50: area})
                        if not e.call(0x90151B7B, obj) or e.get('R0') != OK or not e.r32(obj + 0x64):
                            bad += 1
    expect('252 combinations of mode, depth, quality, size and the next setting: failures', bad, 0)


POOL_SIZES = (0x902A2809, 0x902CAA45, 0x902CA311, 0x902C997D, 0x902C9015)     # RAW, two previews, JPEG, its preview


def check_pool():
    """Blocks of 0x16200 bytes (0x2EA exist) that the RAW step takes for RAW+JPEG, by the firmware's own size routines."""
    e, rec, job = Emu(), 0x10D00000, 0x10D10000
    refused = []
    for mode in (2, 1, 0):
        for depth in (1, 0):
            for size in range(3):
                for quality in range(3):
                    e.u.mem_write(rec, bytes(0x1000))
                    e.w32(rec + 0x818, mode)
                    e.u.mem_write(rec + 0x24, bytes([depth]))
                    e.w32(job + 0x30, rec)
                    e.u.mem_write(job + 0xC8, bytes([3, 0, size, quality]))
                    blocks = 0
                    for f in POOL_SIZES:
                        e.call(f, 0, job)
                        blocks += -(-e.get('R0') // 0x16200)
                    if blocks > 0x2EA:
                        refused.append((mode, 12 + 2 * depth, size, quality, blocks))
    expect('RAW+JPEG that does not fit (mode, bits, size L, FINE, blocks of 746)', refused, [(1, 14, 0, 0, 758), (0, 14, 0, 0, 758)])


def check_range():
    for v, want in ((0, 0), (1, 1), (2, 2), (3, 2), (255, 2)):
        e = Emu()
        e.w32(SCRATCH, v)
        e.call(0x90144AB7, MANAGER, 0xBE, SCRATCH)
        expect(f'set 0xBE to {v}: stored value', e.r32(BE), want)


def check_reset():
    e = Emu()
    e.w32(BE, 1)
    e.w32(BD, 1)
    done = e.call(0x900DFCDF, 0, 0, 0, limit=20000000)
    expect('after reset: 0xBE, 0xBD', (e.r32(BE), e.r32(BD)), (2, 0))
    print(f"       the routine {'returned' if done else 'stopped at a system call after that'}")


def check_packet():
    for byte, want in ((0x00, 2), (0x08, 1), (0x10, 0), (0x18, 0)):
        e = Emu()
        me, code = SCRATCH, STOP + 0x800
        e.u.mem_write(me, bytes(0x1000))
        e.w32(me + 0x3C, me + 0x200)
        e.w32(me + 0x200, me + 0x300)
        e.w32(me + 0x300 + 0xC, me + 0x400)
        e.u.mem_write(me + 0x414, bytes([byte]))
        for k in range(0, 0x80, 4):
            e.w32(me + 0x600 + k, code | 1)
        for f in (0x44, 0x48):
            e.w32(me + f, me + 0x700)
        e.w32(me + 0x700, me + 0x600)
        e.u.mem_write(code, b'\x70\x47')
        e.stubs[code] = lambda x: OK
        e.w32(0x104A6CC8, 0x99)
        done = e.call(0x90179F0B, me)
        expect(f'packet byte +0x14 = {byte:#04x}: value for 0x4B9', (done, e.r32(0x104A6CC8)), (True, want))


def check_labels():
    from strbank import Bank
    bank = Bank()
    data = bytearray(bank.img.data)
    for a, b in patch().items():
        data[a - FLASH:a - FLASH + len(b)] = b
    bank.img.data = bytes(data)
    _, off, text = list(bank.languages())[1]
    for sid, want in ((0x294, 'Display options'), (0x295, 'Uncompressed'), (0x296, 'Lossless'), (0x297, 'Lossy compressed'), (0x149, 'NEF (RAW) recording')):
        expect(f'English string {sid:#x}', bank.text(off, text, sid).rstrip(), want)


def check_volatile():
    for row in range(3):
        e = Emu('ram_nefmenu', volatile_patch())
        e.stubs[0x901DB7FE] = lambda x: OK
        e.focus(0x80003A6 + row)
        before = e.r32(BE)
        e.w32(B9, (row + 1) % 3)
        e.w32(0x10127880 + 0xC, 0)
        e.at(0x901DDD14, e.u.emu_stop)
        e.call(0x901DC2FD, VIEW, 0x112)
        rec = 0x10D00000
        e.u.mem_write(rec, bytes(0x5E40))
        e.at(0x9020859E, e.u.emu_stop)
        e.call(0x902084DD, 0x1033D9AC, 0, rec)
        expect(f'row {row}: 0x4B9, record +0x818, save flag, 0xBE unchanged',
               (e.r32(B9), e.r32(rec + 0x818), e.r32(0x10127880 + 0xC), e.r32(BE) == before), (row, row, 0, True))


def reached(dump, setting, live, pairs):
    seen = set()
    for new, old in pairs:
        e = Emu(dump)
        e.stubs.clear()
        e.rtos_ok = True
        e.w32(live, old)
        e.w32(SCRATCH, new)
        e.u.hook_add(e.uc.UC_HOOK_CODE, lambda u, a, s, d: seen.add(a))
        if not e.call(0x90144AB7, MANAGER, setting, SCRATCH, limit=30000000):
            return None
    return seen


def check_reach():
    for dump in ('ram_idle', 'ram_nefmenu'):
        depth = reached(dump, 0xBD, BD, ((0, 1), (1, 0)))
        for name, sid, live in (('0xBE', 0xBE, BE), ('0x4B9', 0x4B9, B9)):
            got = reached(dump, sid, live, [(a, b) for a in range(3) for b in range(3) if a != b])
            extra = None if got is None or depth is None else sorted(hex(x) for x in got - depth)
            # 0x90147fe2 is the branch that skips marking an unsaved setting for saving
            expect(f'{dump}: code reached only by {name}', extra, [] if sid == 0xBE else ['0x90147fe2'])


def check_dispatch():
    def build(changes):
        e = Emu('ram_nefmenu', changes)
        e.u.hook_del(e.code_hook)                        # narrow hooks only, for speed
        e.rtos_ok, e.item, e.log = True, 0, []
        ctl = e.r32(VIEW + 0x40)
        sub = (ctl + e.r32(e.r32(ctl) - 0x40)) & 0xFFFFFFFF
        buf, code = SCRATCH + 0x10000, STOP + 0x900
        e.w32(buf, buf + 0x100)
        e.w32(buf + 0x100, code | 1)
        e.u.mem_write(code, b'\x70\x47')

        def ret(v):
            e.set('R0', v)
            e.set('PC', e.get('LR'))

        def note(*what):
            e.log.append(what)
            ret(0)
        e.at(e.r32(e.r32(sub)) & ~1, lambda: ret(e.item))
        e.at(0x901DEF7E, lambda: ret(ctl))
        e.at(0x901DC2FC, lambda: note('event', e.get('R1')))
        for a in (0x901DEF82, 0x901DB7BA, 0x901DB7FE):
            e.at(a, lambda: ret(OK))
        e.at(code, lambda: ret(buf + 0x200))
        e.at(0x900D58BC, lambda: ret(buf))
        e.at(0x9003190A, lambda: note('post', e.get('R1'), e.r32(buf + 0x200)))
        for o in (0xA8, 0xE0, 0xE8, 0xEC, 0x98, 0x9C, 0x100):
            e.at(e.r32(e.r32(VIEW) + o) & ~1, lambda o=o: note('call', o, e.get('R1')))
        return e

    def one(e, item, key):
        e.item, e.log = item, []
        for r, v in (('R0', VIEW), ('R1', key), ('SP', 0x700F0000), ('LR', STOP | 1)):
            e.set(r, v)
        e.run(0x900E516B, 20000)
        return e.log, e.get('PC') & ~1 == STOP
    stock, new = build({}), build(patch())
    differ, unfinished = [], 0
    for el in range(0x563):
        for key in range(1, 29):
            a, b = one(stock, 0x8000000 | el, key), one(new, 0x8000000 | el, key)
            unfinished += not (a[1] and b[1])
            if a != b:
                differ.append((hex(el), key, a[0], b[0]))
    print(f'       {0x563 * 28} pairs; {unfinished} did not finish in the emulator (the same way in both unless listed)')
    expect('pairs that differ', differ, [('0x14f', 1, [('event', 0x3B)], [('post', 3, 0xBF)]), ('0x150', 1, [('event', 0x3C)], [('post', 3, 0xBF)])])


def check_recipes():
    """The checks here read tools/edits/*.json; the published recipe must change the same bytes."""
    def changed(items, old):
        return {int(e['address'], 16) + i: (x, y) for e in items
                for i, (x, y) in enumerate(zip(bytes.fromhex(e[old]), bytes.fromhex(e['new']))) if x != y}
    want = {**changed(edits(), 'stock'), **changed(fix_edits(), 'stock')}
    with open(need(recipe, 'The recipe is part of this repository: patch/d5300-patch.json.')) as f:
        got = changed(json.load(f)['edits'], 'old')
    other = sorted(hex(a) for a in want if got.get(a) != want[a])
    # the patch sends the guard's final jump (b.w 0x900E4EA6 here) on to its switch at 0x9032A070
    expect('d5300-patch: bytes of these edits that it does not change the same way', other, ['0x9032a026', '0x9032a027', '0x9032a028', '0x9032a029'])
    print(f'       d5300-patch changes {len(got)} bytes; {len(set(got) - set(want))} belong to its switch for the RAW corrections')


def check_guard():
    """RAW+FINE fix: the record's quality (+0x3AC) 3 becomes 4, RAW+NORMAL, for size L, 14-bit and a mode other than lossy."""
    code, total, rec = block1(), 0, 0x10D00000
    for e in fix_edits():
        a, old, new = int(e['address'], 16), bytes.fromhex(e['stock']), bytes.fromhex(e['new'])
        expect(f"{e['address']}: stock bytes and equal length", (bytes(code[a - FLASH:a - FLASH + len(old)]).hex(), len(new)), (old.hex(), len(old)))
        total += sum(x != y for x, y in zip(old, new))
    expect('changed bytes, without the CRC', total, 90)
    expect('the routine that the hooked call went to, 0x900E4EA6, is empty (bx lr)', bytes(code[0x900E4EA6 - FLASH:0x900E4EA8 - FLASH]).hex(), '7047')

    # 1. The hooked call alone, on records filled by hand: from the call at 0x902087E4 to the instruction after it.
    pair, keep = [], [f'R{n}' for n in range(13) if n != 1] + ['SP', 'LR']
    for changes in (patch(), fix_patch()):
        e, seen = Emu('ram_idle', changes), []
        e.at(0x900E4EA6, lambda seen=seen: seen.append(1))
        e.at(0x902087E8, e.u.emu_stop)
        pair.append((e, seen))

    def alone(e, seen, fields):
        e.u.mem_write(rec, bytes(0x5E40))
        for k, v in fields.items():
            e.w32(rec + k, v)
        for n in range(13):
            e.set(f'R{n}', 0x1000 + n)
        for r, v in (('R4', rec), ('SP', 0x700F0000), ('LR', 0)):
            e.set(r, v)
        del seen[:]
        e.run(0x902087E4 | 1)
        return len(seen), [e.get(r) for r in keep], bytes(e.u.mem_read(rec, 0x5E40))
    bad, differ = 0, []
    for q, size, depth, mode in itertools.product(range(7), range(3), range(2), range(4)):
        a, b = (alone(e, seen, {0x3AC: q, 0x3A8: size, 0x3D8: depth, 0x818: mode}) for e, seen in pair)
        bad += not (a[0] == b[0] == 1 and a[1] == b[1])
        if a[2] != b[2]:
            differ.append((q, size, depth, mode, [hex(i) for i in range(0x5E40) if a[2][i] != b[2][i]], b[2][0x3AC]))
    expect('the call alone, 168 records: runs that miss the old routine or change a register other than r1', bad, 0)
    expect('records changed (quality, size, depth, mode, bytes, new quality); mode 3 is no valid value', differ,
           [(3, 2, 1, mode, ['0x3ac'], 4) for mode in (0, 1, 3)])

    # 2. The whole per-photo function, entry to return, from the settings: without the fix and with it.
    obj, pair = objects(0x91456D74), []
    for changes in (patch(), fix_patch()):
        e, seen = Emu('ram_idle', changes), []
        e.rtos_ok = True
        e.at(0x9032A000, lambda seen=seen: seen.append(1))
        pair.append((e, seen))

    def whole(e, seen, mode, depth, q, size, fn):
        for a, v in ((BE, mode), (BD, depth), (QUALITY, q), (SIZE, size), (FN_RAW, fn)):
            e.w32(a, v)
        e.u.mem_write(rec, bytes(0x5E40))
        del seen[:]
        done = e.call(0x902084DD, obj[0], 0, rec)
        return done, e.get('R0'), len(seen), bytes(e.u.mem_read(rec, 0x5E40))
    bad, differ = 0, []
    for now in itertools.product(range(3), range(2), range(7), range(3), range(2)):
        a, b = (whole(e, seen, *now) for e, seen in pair)
        bad += not (a[0] and b[0] and a[1] == b[1] == OK and (a[2], b[2]) == (0, 1))
        if a[3] != b[3]:
            differ.append(now + ([hex(i) for i in range(0x5E40) if a[3][i] != b[3][i]], b[3][0x3AC]))
    expect('the whole function, 252 settings: runs that fail, return another value or do not pass the guard once', bad, 0)
    expect('records changed (mode, depth, quality 0x87, size, Fn +NEF, bytes, new quality)', differ,
           [(mode, 1) + rest + (['0x3ac'], 4) for mode in (0, 1) for rest in ((1, 2, 1), (3, 2, 0), (3, 2, 1))])

    # 3. The buffer pool, as in the check "pool", from those records. This function does not fill record byte +0x24, the depth that
    # capture reads: it is set by hand to the setting here, which is the assumption the guard makes (it tests +0x3D8).
    job, tmp, blocks = 0x10D10000, 0x10D20000, {}
    for mode in (2, 1, 0):
        blocks[mode] = []
        for e, seen in pair:
            whole(e, seen, mode, 1, 3, 2, 0)
            e.u.mem_write(rec + 0x24, b'\x01')
            e.u.mem_write(tmp, bytes(16))
            e.u.mem_write(job, bytes(0x400))
            e.call(0x902C8293, 0, e.r32(rec + 0x3AC), tmp, tmp + 4)      # job kind and JPEG quality from the record's quality
            e.call(0x902C8273, 0, e.r32(rec + 0x3A8), tmp + 8)           # JPEG size
            kind, quality, size = (e.u.mem_read(tmp + k, 1)[0] for k in (0, 4, 8))
            e.w32(job + 0x30, rec)
            e.u.mem_write(job + 0xC8, bytes([kind, 0, size, quality]))
            total = 0
            for f in POOL_SIZES:
                e.call(f, 0, job)
                total += -(-e.get('R0') // 0x16200)
            blocks[mode].append((kind, total))
    expect('RAW+FINE, L, 14-bit set: (job kind, blocks of 746) without the fix and with it, by mode', blocks,
           {2: [(3, 571), (3, 571)], 1: [(3, 758), (3, 672)], 0: [(3, 758), (3, 672)]})


def check_grey():
    """RAW+FINE fix: condition 0x61 becomes "14-bit and not lossy" and disables the RAW+FINE row in the three availability tables."""
    code = block1()
    expect('stock function of condition 0x61 (table 0x915BA018, 8 bytes each)', hex(struct.unpack_from('<I', code, 0x915BA320 - FLASH)[0]), '0x902314f3')
    copied = {e['address']: hex(ram_copy(int(e['address'], 16)) or 0) for e in fix_edits()}
    expect('edits in data that start-up copies to RAM, and where to', {a: r for a, r in copied.items() if r != '0x0'},
           {'0x915ba320': '0x101218e0', '0x91590c5b': '0x100f7e3b', '0x91597e3b': '0x100ff01b'})

    e, got, kept = Emu('ram_idle', fix_patch()), {}, True
    for depth, mode in itertools.product(range(3), range(4)):
        e.w32(BD, depth)
        e.w32(BE, mode)
        for n in range(4, 12):
            e.set(f'R{n}', 0x1000 + n)
        done = e.call(0x9032A041, 0)
        kept &= done and [e.get(f'R{n}') for n in range(4, 12)] == [0x1000 + n for n in range(4, 12)] and e.get('SP') == 0x700F0000
        got[depth, mode] = e.get('R0')
    expect('new condition, depth 0-2 and mode 0-3: 1 for', sorted(k for k, v in got.items() if v == 1), [(1, 0), (1, 1), (1, 3)])
    expect('and 0 for the rest; r4-r11 and the stack are as before', (sorted(set(got.values())), kept), ([0, 1], True))

    # The firmware's own "can this row be chosen" routines, each with the object of its class from the dump. Row IDs are row + space.
    users = (('menus (CMENUModelFacade, table 0x911D60A9 in flash)', 0x91434238, 0x90236DCD, 0x8000000, 0x563, 0x145),
             ('second table (CSTBLModelFacade, 0x91590578)', 0x91435504, 0x90233D21, 0x20000000, 244, 14),
             ('third table (CINFSModelFacade, 0x91597758)', 0x91434040, 0x900D2051, 0x20000000, 244, 14))
    pair = []
    for changes in (patch(), fix_patch()):
        e = Emu('ram_idle', changes)
        e.u.hook_del(e.code_hook)                        # no stand-ins: the real locks, with RTOS calls that succeed
        e.rtos_ok = True
        pair.append(e)
    for name, vtable, routine, space, rows, fine in users:
        this = objects(vtable)
        expect(f'{name}: objects', len(this), 1)
        differ, unfinished, seen = set(), set(), {}
        for depth, mode in itertools.product(range(2), range(3)):
            for row in range(rows):
                both = []
                for e in pair:
                    e.w32(BD, depth)
                    e.w32(BE, mode)
                    both.append((e.call(routine, this[0], space | row, limit=200000), e.get('R0')))
                if not (both[0][0] and both[1][0]):
                    unfinished.add(row)
                if both[0] != both[1]:
                    differ.add(row)
                if row == fine:
                    seen[depth, mode] = (both[0][1], both[1][1])
        print(f'       {rows * 6} calls each; rows that did not finish in the emulator: {[hex(r) for r in sorted(unfinished)]}')
        expect(f'rows that the fix changes, of {rows}', sorted(differ), [fine])
        expect('that row can be chosen (depth, mode): without the fix, with it', seen,
               {(d, m): (1, 0 if d == 1 and m != 2 else 1) for d in range(2) for m in range(3)})


CHECKS = {n[6:]: f for n, f in list(globals().items()) if n.startswith('check_')}

if __name__ == '__main__':
    args = sys.argv[1:]
    ram_dir = take_option(args, '--ram', ram_dir)
    recipe = take_option(args, '--recipe', recipe)
    if '-h' in args or '--help' in args or any(a not in CHECKS for a in args):
        usage(__doc__)
    for name in args or CHECKS:
        print(name)
        CHECKS[name]()
    print(f'{len(failed)} failed' if failed else 'all passed')
    sys.exit(bool(failed))
