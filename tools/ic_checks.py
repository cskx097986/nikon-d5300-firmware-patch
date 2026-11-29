#!/usr/bin/env python3
"""Emulated checks of the RAW corrections (docs/pipeline.md), on a RAM dump of your own camera read after a photo.

  ic_checks.py [-h] [--ram DIR] [gate] [record] [stages] [frontend] [flow] [sequence] [dsp] [table] [bypass]      default: every check

  gate, record, stages   the filter switch, the two one-byte edits and the stages they act in
  frontend               which table row each front-end loader uses
  flow                   the order of the still-image stages, from the firmware's own table
  sequence               the whole still capture (prepare, expose, read): which registers are written last, and what exposure changes
  dsp                    where the DSP program is, and the job numbers it gets
  table                  the built-in default calibration table (0x9138D0DC): unity gains, enable words, floor, the RAW-develop settings
  bypass                 the earlier one-byte front-end edits and the RawOb edit: which registers and fields change, with that table

The one-byte edits are in tools/edits/image-correction.json (earlier designs, not in d5300-patch). Needs Unicorn (work/venv), work/D5300
from setup.sh and the dump DIR/ram_shot1.bin (default work/ram): 0x10000000 onwards, read with ptpread.py right after a photo (docs/emulation.md). The
dump holds the camera's serial number, so never share it. Runs the firmware's own functions; locks, the RTOS and the image hardware are replaced.
Nothing here filters or scales a pixel. It checks decisions, tables and register addresses only."""
import json, os, sys
import emu_checks as C
from emu_checks import Emu, OK, expect
from fwlib import ROOT, take_option

DUMP, REC, JOB, BASE = 'ram_shot1', 0x10D00000, 0x10D10000, 0x10D20000


def edits(*names):
    with open(os.path.join(ROOT, 'tools', 'edits', 'image-correction.json')) as f:
        return {int(e['address'], 16): bytes.fromhex(e['new']) for e in json.load(f)['edits'] if e['name'] in names}


def fake(e, base):
    """An object whose 64 virtual functions return OK."""
    vt, code = base + 0x400, base + 0x800
    e.w32(base, vt)
    for i in range(64):
        e.w32(vt + 4 * i, (code + 4 * i) | 1)
        e.u.mem_write(code + 4 * i, b'\x70\x47\x00\xbf')
        e.stubs[code + 4 * i] = lambda x: OK


def quiet(e):
    e.rtos_ok = True
    for a in (0x90245A18, 0x90245A1E, 0x9029FE0A, 0x902B4B90):
        e.stubs[a] = lambda x: OK


def flag(mode, tv, iso=96, lenr=0):
    e = Emu(DUMP)
    e.u.mem_write(REC, bytes(0x5E40))
    e.u.mem_write(JOB, bytes(0x200))
    e.w32(JOB + 0x30, REC)
    e.w32(REC + 0x81C, mode)
    e.u.mem_write(JOB + 0xD5, bytes([lenr, 0x55]))
    e.u.mem_write(REC + 6, bytes([iso, tv & 0xFF]))
    return e.u.mem_read(JOB + 0xD6, 1)[0] if e.call(0x90267EAF, BASE, JOB, 0, 0) else None


def check_gate():
    tv = (-40, -30, 0, 11, 12, 13, 29, 72)
    expect('mode 0, ISO 800: filter at shutter codes ' + str(tv), [flag(0, t) for t in tv], [1, 1, 1, 1, 1, 0, 0, 0])
    iso = (60, 96, 132, 145, 146, 168)
    expect('mode 0, short exposure, ISO codes ' + str(iso), [flag(0, 29, i) for i in iso], [0, 0, 0, 0, 1, 1])
    expect('mode 1: always', [flag(1, t) for t in tv], [1] * 8)
    expect('mode 2, no long-exposure NR: never, also at high ISO', [flag(2, t) for t in tv] + [flag(2, 29, i) for i in iso], [0] * 14)
    expect('mode 2 with long-exposure NR', [flag(2, t, 96, 1) for t in tv], [1] * 8)


def record(changes, be=2):
    e = Emu(DUMP, changes)
    e.w32(C.BE, be)
    e.u.mem_write(REC, bytes(0x5E40))
    e.at(0x9020859E, e.u.emu_stop)
    e.call(0x902084DD, C.objects(0x91456D74, DUMP)[0], 0, REC)
    return bytes(e.u.mem_read(REC, 0x5E40))


def check_record():
    code = C.block1()
    with open(os.path.join(ROOT, 'tools', 'edits', 'image-correction.json')) as f:
        for x in json.load(f)['edits']:
            a, old = int(x['address'], 16), bytes.fromhex(x['stock'])
            expect(f"stock bytes of {x['name']}", bytes(code[a - C.FLASH:a - C.FLASH + len(old)]).hex(), x['stock'])
    for be in range(3):
        for menu in ({}, C.patch()):
            stock = record(menu, be)
            for names, want in ((('filter',), {0x81C: 2}), (('defects',), {0x824: 0}), (('filter', 'defects'), {0x81C: 2, 0x824: 0})):
                new = record({**menu, **edits(*names)}, be)
                got = {i: int.from_bytes(new[i:i + 4], 'little') for i in range(0, len(new), 4) if new[i:i + 4] != stock[i:i + 4]}
                expect(f"0xBE={be}{' with the menu edits' if menu else ''}, {'+'.join(names)}: fields changed", got, want)


def reduction(lenr, on, kind):
    e, log = Emu(DUMP), []
    quiet(e)
    u, p = e.u, REC
    x, item, rec, mgr = p + 0x100, p + 0x200, p + 0x400, p + 0x8000
    u.mem_write(p, bytes(0x6000))
    for a, v in ((p, x), (x + 0x18, item), (item + 0x10, mgr), (item + 0x30, rec), (item + 0x54, 0x1111), (item + 0x58, 0x2222),
                 (item + 0x5C, 0x3333), (item + 0x74, 0x1111)):
        e.w32(a, v)
    fake(e, mgr)
    for o in (0xC8, 0xD0):
        u.mem_write(item + o, bytes([kind]))
    u.mem_write(item + 0xD4, bytes([1, lenr, on]))
    for a, name, r in ((0x902C7F76, 'buffer', 0x4444), (0x901666AC, 'filter', OK), (0x90166872, 'filter, kinds 3 8 10', OK), (0x90166A6E, 'lenr', OK), (0x902C810A, 'swap', 0x4444)):
        e.stubs[a] = lambda q, n=name, v=r: (log.append(n), v)[1]
    done = e.call(0x90166CF5, p + 0x60, p, p + 0x50)
    return done, hex(e.r32(item + 0x74)), log


def defects(enable):
    e, log = Emu(DUMP), []
    quiet(e)
    p = REC
    x, item, rec, mgr = p + 0x100, p + 0x200, p + 0x8000, p + 0x18000
    e.u.mem_write(p, bytes(0x1F000))
    for a, v in ((p, x), (x + 0x18, item), (item + 0x10, mgr), (item + 0x30, rec), (item + 0x50, 8), (rec + 0x818, 2), (rec + 0x824, enable), (rec + 0x828, 1)):
        e.w32(a, v)
    fake(e, mgr)
    for a, n in ((0x90266B4C, 'jobs 0 1 4'), (0x90266F64, None), (0x902653EA, 'job 2'), (0x90265354, 'result')):
        e.stubs[a] = lambda q, n=n: (log.append(n) if n else None, OK)[1]
    return e.call(0x902670E3, 0x1046C288, p, p + 0x50), log


def listed(enable, tv):
    e = Emu(DUMP)
    e.u.mem_write(REC, bytes(0x5E40))
    e.w32(REC + 0x824, enable)
    e.w32(REC + 0xBCC, 322)
    e.w32(REC + 0x3A4, 0x607)
    e.u.mem_write(REC + 6, bytes([96, tv & 0xFF]))
    e.w32(BASE + 0x738C8, 1984)
    e.stubs[0x90267250] = lambda q: (q.w32(0x1046C288 + 0x150, BASE), 1)[1]
    return e.call(0x9026752F, 0x1046C288, 0, REC), e.r32(0x1011B2EC) - BASE if e.r32(0x1011B2EC) else 0, e.r32(0x1011B390)


def check_stages():
    expect('filter off: the frame passes unchanged', reduction(0, 0, 0), (True, '0x1111', []))
    expect('filter on: extra buffer, pass, swap', reduction(0, 1, 0), (True, '0x4444', ['buffer', 'filter', 'swap']))
    expect('long-exposure NR', reduction(1, 1, 0), (True, '0x3333', ['lenr']))
    for k in (3, 8, 10):
        expect(f'kind {k} off', reduction(0, 0, k), (True, '0x1111', []))
        expect(f'kind {k} on', reduction(0, 1, k), (True, '0x3333', ['filter, kinds 3 8 10']))
    expect('pixel defects on', defects(1), (True, ['jobs 0 1 4', 'job 2', 'result']))
    expect('pixel defects off', defects(0), (True, ['job 2', 'result']))
    for tv in (29, -40):
        expect(f'front-end list, shutter code {tv}: on', listed(1, tv), (True, 0x7D24, 1984))
        expect(f'front-end list, shutter code {tv}: off', listed(0, tv), (True, 0, 0))


def loads(fn, **state):
    """Run a front-end loader on a made-up calibration table whose words are their own offsets."""
    e, w, table = Emu(DUMP), [], 0x12000000
    e.u.mem_map(0xA0080000, 0x10000)
    e.w32(0x1011B334, table)
    for i in range(0, 0x11000, 4):
        e.w32(table + i, i)
    e.w32(0x1011B2A4, 0)
    for a, v in (('tv', 0x1011B360), ('aperture', 0x1011B364), ('iso', 0x1011B368)):
        if a in state:
            e.w32(v, state[a])
    if 'lens' in state:
        e.u.mem_write(0x1011B2A8, bytes([state['lens']]))
    e.stubs[0x901F2E5C] = lambda q: 0
    e.u.hook_add(e.uc.UC_HOOK_MEM_WRITE, lambda u, t, a, s, v, d: w.append((a, v)), begin=0xA0080000, end=0xA008FFFF)
    return w if e.call(fn | 1) else None


def check_frontend():
    for ap, row in ((0, 0), (0x20, 1), (0x44, 7), (0x58, 11), (0x68, 13), (0x78, 16), (0xC0, 16)):
        got = [x for x in loads(0x901EF67C, aperture=ap) if 0xA0081C9C <= x[0] <= 0xA0081CA8]
        expect(f'gain row for aperture code {ap:#x}', got, [(0xA0081C9C + 4 * i, 0x6000 + 16 * row + 4 * i) for i in range(4)])
    for ap, lens, table in ((0, 0, 0x7FE0), (0, 0x22, 0x7E00), (0x68, 0x16, 0x81C0), (0x80, 0x16, 0x83A0)):
        w = loads(0x901F0A8E, aperture=ap, lens=lens)
        expect(f'curves for aperture {ap:#x}, lens byte {lens:#x}', (len(w), hex(w[0][0]), hex(w[0][1])), (60, '0xa0081b88', hex(table)))
    for tv, table in ((0x31, 0x6880), (0x30, 0x68C0)):
        expect(f'0xA008189C group at shutter code x4 = {tv:#x}', hex(loads(0x901F0C6A, tv=tv, iso=0x240)[0][1]), hex(table))


def flows():
    """The main still flow and the RAW sub-flow: {number, count, groups}; group = {priority, 0, count, stages}; stage = {flag, object}."""
    e = Emu(DUMP)

    def name(obj):
        info = e.r32(e.r32(obj) - 4)
        return bytes(e.u.mem_read(e.r32(info + 4), 64)).split(b'\0')[0].decode().lstrip('0123456789')

    def groups(a):
        n, p = e.r32(a + 4), e.r32(a + 8)
        for g in (e.r32(p + 4 * i) for i in range(n)):
            yield [name(e.r32(e.r32(g + 12) + 8 * j + 4)).replace('CCIPPProcStill', '').replace('CCIPPStartStill', '>') for j in range(e.r32(g + 8))]
    return list(groups(0x912B446C)), list(groups(0x912B44E8))


def check_flow():
    main, raw = flows()
    expect('main still flow, the groups before the JPEG steps', main[:4], [['Pre'], ['>FDSubFlow', 'PixelDefects'], [
        'ImageActiveDLighting', 'ImageSelectColor', 'AwbCalc', 'ImageCalc', '>SfltSubFlow', 'StageRepeat'], ['FtfoReduction']])
    expect('the RAW sub-flow starts after FtfoReduction', main[4][0], '>RawSubFlow')
    expect('RAW sub-flow', raw, [['RAW', 'CheckSubRAW']])


def capture(tv=72, aperture=0x48, iso=0x240, lens=0x16, mode=0, changes=None, values=None, listed=True):
    """Steps of the still task 0x901F1E6A on a made-up table whose words hold their own offset. Returns {register or sensor address: (step, value)}."""
    e, table, base, step, last = Emu(DUMP, changes), 0x12000000, 0x1011B324, [''], {}
    e.rtos_ok = True
    e.u.mem_map(0xA0000000, 0x700000)
    e.u.mem_map(0xA3400000, 0x1000)
    if values:
        e.u.mem_write(table, values[:0x11000])
    else:
        for i in range(0, 0x11000, 4):
            e.w32(table + i, 0x5A000000 | i)
        for a, v in ((0x10980, 0x03020100), (0x10984, 0x07060504), (0x10988, 0x02010908), (0x1098C, 0x06050403), (0x10990, 0x02010807), (0x10994, 0x06050403),
                     (0x10998, 0x01090807), (0x1099C, 0x05040302), (0x109A0, 0x09080706)):
            e.w32(table + a, v)                          # the row numbers that 0x901EF2DC looks up
    if not listed:
        e.w32(0x1011B2EC, 0)
    for a, v in ((0x10, table), (0x3C, tv * 4), (0x40, aperture), (0x44, iso), (-0x34, 0)):
        e.w32(base + a, v)
    for a, v in ((-0x80, 0), (-0x7F, 0), (-0x7C, lens), (-0x6D, mode)):
        e.u.mem_write(base + a, bytes([v]))
    e.w32(0x1011B2CC, 1)
    for a in (0x9024E96E, 0x9024EA7E, 0x9024EAFA, 0x9024E9CA, 0x90105870, 0x901059F6, 0x9002EA24, 0x90030E9C, 0x90030C08, 0x90030DF4, 0x901EE7B8, 0x901F2E4E,
              0x901F2E40, 0x90031122, 0x90105C02, 0x9034A59C, 0x901F2EBC, 0x901F2FBA, 0x901F0290, 0x901F2E86):
        e.stubs[a] = lambda q: 0
    e.stubs[0x9002EA0E] = lambda q: (q.w32(q.get('R3'), 2), 0)[1]        # event wait: "go", not "stop"
    e.stubs[0x901EE84E] = lambda q: (last.__setitem__(('sensor', q.get('R0') & 0xFF), (step[0], q.get('R1') & 0xFF)), 0)[1]
    e.u.hook_add(e.uc.UC_HOOK_MEM_WRITE, lambda u, t, a, s, v, d: last.__setitem__(a, (step[0], v & 0xFFFFFFFF)), begin=0xA0000000, end=0xA06FFFFF)
    e.at(0x901F12EA, lambda: step.__setitem__(0, 'readout'))
    for step[0], f in (('prepare', 0x901F0EF7), ('expose', 0x901F1753)):
        if not e.call(f):
            return None
    return last


def check_sequence():
    stock = capture()
    image = {a: s for a, (s, _) in stock.items() if isinstance(a, int) and 0xA0081800 <= a < 0xA0081D00}
    expect('image registers 0xA0081800-CFF written, and at which step last', (len(image), sorted(set(image.values())), [hex(a) for a, s in image.items() if s == 'readout']),
           (132, ['expose', 'prepare'], []))
    expect('registers written at readout', sorted({hex(a & ~0xFFF) for a, (s, _) in stock.items() if s == 'readout'}), ['0xa0000000', '0xa0080000', '0xa0081000', '0xa0089000'])

    def changes(**k):
        new = capture(**k)
        return sorted(hex(a) if isinstance(a, int) else a for a in new if new[a][1] != stock[a][1])

    def steps(key, values):
        out, old = {}, capture(**{key: values[0]})
        for v in values[1:]:
            new = capture(**{key: v})
            d = [a for a in new if new[a][1] != old[a][1]]
            if d:
                out[v] = (len(d), hex(min(d)), hex(max(d)))
            old = new
        return out
    expect('shutter: 12 = 1/4 s, 0 = 1 s, -18 = 8 s', steps('tv', range(20, -40, -1)), {
        12: (30, '0xa0081810', '0xa00818a8'), 0: (26, '0xa0081810', '0xa0081898'), -18: (4, '0xa008189c', '0xa00818a8')})
    expect('dark frame of long-exposure NR (mode 1): changes', changes(mode=1), [])
    gains = [0xA0081CAC + 4 * i for i in range(4)]
    rows = [tuple(capture(iso=i)[a][1] for a in gains) for i in (0x1E0, 0x240, 0x248, 0x300, 0x308, 0x310)]
    expect('0xA0081CAC-CB8, different rows for ISO 100, 200, 220, 800, 850, 900', [rows[0] == rows[1], rows[1] == rows[2], rows[2] == rows[3], rows[3] == rows[4], rows[4] == rows[5]],
           [False, False, True, False, False])


def check_dsp():
    e = Emu(DUMP)
    p = e.r32(0x90259208)
    expect('DSP program: address, size, first bytes (an Xtensa window handler)', (hex(p), bytes(e.u.mem_read(p, 15)).hex()), ('0x9127c200', '00c54910d54920e5' + '4930f549003400'))
    got = []
    for job in range(7):
        e.u.mem_write(REC, bytes(0x40))
        e.u.mem_write(REC + 0x10, bytes([job]))
        e.call(0x90259179, 0, REC)
        got.append(e.get('R0') & 0xFF)
    expect('DSP command for jobs 0-5', got[:6], [1, 2, 3, 4, 9, 0])


def default_table():
    """Store 1: {area 4, offset 0x750, id 1, RAM 0x2DAB9F10, size 0x1F8AC, default 0x9138D0DC}."""
    return bytes(C.block1()[0x9138D0DC - C.FLASH:0x9138D0DC - C.FLASH + 0x1F8AC])


def develop():
    """Registers that the RAW-develop path 0x901F2ABA writes, as offsets into the table or plain values."""
    e, table, last = Emu(DUMP), 0x12000000, {}
    e.rtos_ok = True
    e.u.mem_map(0xA0000000, 0x700000)
    e.w32(0x1011B334, table)
    for i in range(0, 0x11000, 4):
        e.w32(table + i, 0x5A000000 | i)
    for a in (0x9024E96E, 0x90105870, 0x901059F6, 0x9002EA24, 0x9002EA0E, 0x90030E9C, 0x90030C08, 0x901EE7B8, 0x10039C0C, 0x10039BE4):
        e.stubs[a] = lambda q: 0
    e.u.mem_write(REC, bytes(64))
    for o, v in ((0, 0x28000000), (4, 4016 << 16 | 6016), (8, 6 << 16 | 600), (12, 0x240)):
        e.w32(REC + o, v)
    e.u.hook_add(e.uc.UC_HOOK_MEM_WRITE, lambda u, t, a, s, v, d: last.__setitem__(a, v & 0xFFFFFFFF), begin=0xA0081800, end=0xA0081CFF)
    e.call(0x901F2ABB, REC, 0x29000000, 0, 0, 0)
    return last


def check_table():
    t = default_table()
    w = lambda o: int.from_bytes(t[o:o + 4], 'little')
    e = Emu(DUMP)
    expect('store 1 descriptor', [hex(e.r32(0x912BF920 + 4 * i)) for i in range(6)], ['0x4', '0x750', '0x1', '0x2dab9f10', '0x1f8ac', '0x9138d0dc'])
    expect('enable word: still (14-bit, from ISO 6400, 12-bit), live view, RAW develop', [hex(w(o)) for o in (0x4540, 0x46CC, 0x4858, 0x4E88, 0x5E00)], ['0x1e8f', '0x1e8f', '0x1e8f', '0x1e07', '0x1205'])
    expect('gain by aperture: last row, and f/3.5 (R G B G)', [[hex(w(0x6000 + 16 * r + 4 * i)) for i in range(4)] for r in (16, 11)], [['0x1000'] * 4, ['0x101d', '0x1006', '0xfe9', '0x1006']])
    expect('floor, in units of 4: up to ISO 5000, from 6400, 12800, 25600', [(w(0x6E80 + 8 * i) ^ 0x1000) - 0x1000 for i in range(4)], [-2, -4, -7, -14])
    expect('digital gain of all four colours, row per 1/12 stop from ISO 800: at 2000, 2500, 3200, 5000, 6400, 12800, last row', [[w(0xE9E0 + 16 * r + 4 * i) for i in range(4)] for r in (16, 20, 24, 32, 36, 48, 59)],
           [[g] * 4 for g in (0x1000, 0x11F6, 0x16A1, 0x23EB, 0x16A1, 0x16A1, 0x2AB7)])
    d = develop()
    expect('RAW develop: enable word, gains, and the groups it does not program', (hex(d[0xA0081800]), [hex(w(d[a] & 0xFFFFF)) for a in range(0xA0081C9C, 0xA0081CBC, 4)], [
        a for a in (0xA0081810, 0xA0081884, 0xA008189C, 0xA0081B80, 0xA0081B88, 0xA0081C88, 0xA0081CC4) if a in d]), ('0x5a005e00', ['0x1000'] * 8, []))
    expect('block at 0xA008189C: 1/30 s, 1/4 s, 16 s', [[hex(w(0x6880 + 0x40 * r)), hex(w(0x688C + 0x40 * r))] for r in range(3)], [['0x0', '0x0'], ['0x4000', '0x4000'], ['0x4000', '0x4000']])
    curve = lambda o, k, c: [w(o + 0xF0 * k + 0x28 * c + 4 * i) for i in range(10)]
    expect('curve 3 at f/2-f/5.6: exit pupil code 20-33 and below 20', [[hex(x) for x in curve(0x80D0, k, 3)] for k in (1, 2)], [
        ['0x0', '0x0', '0xe800', '0x0', '0x0', '0x0', '0x0', '0xe800', '0x0', '0x4000'], ['0x0'] * 8 + ['0x1ffe', '0x4000']])


def check_bypass():
    t = default_table()
    with open(os.path.join(ROOT, 'tools', 'edits', 'image-correction.json')) as f:
        x = {e['name']: e for e in json.load(f)['edits']}
    code = C.block1()
    get = lambda n: {int(e['address'], 16): bytes.fromhex(e['new']) for e in x.values() if e['name'].startswith(n)}
    for e in x.values():
        a, old = int(e['address'], 16), bytes.fromhex(e['stock'])
        expect(f"stock bytes of {e['name']}", bytes(code[a - C.FLASH:a - C.FLASH + len(old)]).hex(), e['stock'])
    for tv, iso in ((72, 0x300), (-30, 0x240), (72, 0x420)):
        stock = capture(tv=tv, iso=iso, aperture=0x58, values=t)
        for n, want in (('curves', {'0xa0081800': '0x1e8f>0x1e07'}), ('floor', {} if iso >= 0x420 else {'0xa0081cc4': '0x1ffe>0x1fc7'})):
            new = capture(tv=tv, iso=iso, aperture=0x58, values=t, changes=get(n))
            expect(f'{n} edit, shutter code {tv}, ISO units {iso:#x}: registers changed', {hex(a): f'{stock[a][1]:#x}>{new[a][1]:#x}' for a in stock if stock[a][1] != new[a][1]}, want)
    expect('curves edit without a pixel list (0x4BD off): no effect', hex(capture(values=t, changes=get('curves'), listed=False)[0xA0081800][1]), '0x1e8f')
    a, b = record({}), record(get('rawob'))
    expect('RawOb edit: record fields changed', {hex(i): int.from_bytes(b[i:i + 4], 'little') for i in range(0, len(a), 4) if a[i:i + 4] != b[i:i + 4]}, {'0x82c': 1})


CHECKS = {'gate': check_gate, 'record': check_record, 'stages': check_stages, 'frontend': check_frontend, 'flow': check_flow, 'sequence': check_sequence, 'dsp': check_dsp, 'table': check_table, 'bypass': check_bypass}


def main(args):
    if '-h' in args or '--help' in args:
        print(__doc__)
        return
    C.ram_dir = take_option(args, '--ram', C.ram_dir)
    if any(n not in CHECKS for n in args):
        sys.exit(__doc__)
    for n in args or CHECKS:
        print(n)
        CHECKS[n]()
    print('all passed' if not C.failed else f'{len(C.failed)} FAILED')
    sys.exit(bool(C.failed))


if __name__ == '__main__':
    main(sys.argv[1:])
