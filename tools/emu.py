#!/usr/bin/env python3
"""Run one D5300 firmware function on the PC with Unicorn. No camera involved.

  work/venv/bin/python tools/emu.py ADDR [ARG ...]   up to 4 integer arguments go in r0-r3
      --file F        another decoded block 1 (default work/D5300/block1_b930_103.bin, or $D5300_BLOCK)
      --mem A=HEX     write bytes to RAM before the call; repeatable
      --reg R=V       set a register, such as r9=0x10800000; repeatable
      --show A,LEN    print memory after the call; repeatable
      --trace         print every instruction
      --max N         instruction limit (default 200000)

ADDR is the function's address. An odd address (function address plus 1) runs as Thumb, an even one as ARM.
Flash is read-only at 0x90020000. RAM is 0x10000000-0x13D80000, with the boot-time copies from ramcode.bin.
Peripherals, the RTOS and other RAM contents are absent, so only self-contained functions give meaningful results.
Exit status is 0 only if the function returned. Needs unicorn and capstone, and work/D5300 from setup.sh.
Self-test: tools/emu.py 0x90220aaf 2 returns r0=0x8799 (the TIFF compression value 34713 for a compressed NEF)."""
import argparse
import os
import sys

from fwlib import D5300_BLOCK, RAMCODE, need

try:
    from capstone import CS_ARCH_ARM, CS_MODE_ARM, CS_MODE_THUMB, Cs
    from unicorn import (UC_ARCH_ARM, UC_HOOK_CODE, UC_HOOK_MEM_INVALID, UC_MEM_FETCH_UNMAPPED,
                         UC_MEM_READ_UNMAPPED, UC_MODE_ARM, UC_PROT_EXEC, UC_PROT_READ, Uc, UcError)
    from unicorn import arm_const as R
except ImportError:
    sys.exit(__doc__ if '-h' in sys.argv or '--help' in sys.argv else 'needs unicorn and capstone: run it with work/venv/bin/python (see setup.sh)')

FLASH, RAM, RAM_END = 0x90020000, 0x10000000, 0x13D80000
STOP, STACK = 0x7FFF0000, 0x70100000          # outside every real range
num = lambda s: int(s, 0)


def regs():
    d = {f'r{i}': getattr(R, f'UC_ARM_REG_R{i}') for i in range(13)}
    d.update(sp=R.UC_ARM_REG_SP, lr=R.UC_ARM_REG_LR, pc=R.UC_ARM_REG_PC)
    return d


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('addr', type=num)
    p.add_argument('args', type=num, nargs='*')
    p.add_argument('--file', default=D5300_BLOCK)
    p.add_argument('--mem', action='append', default=[])
    p.add_argument('--reg', action='append', default=[])
    p.add_argument('--show', action='append', default=[])
    p.add_argument('--trace', action='store_true')
    p.add_argument('--max', type=num, default=200000)
    a = p.parse_args()
    if len(a.args) > 4:
        p.error('at most 4 arguments')

    with open(need(a.file), 'rb') as f:
        code = f.read()
    ram = need(RAMCODE)

    u, reg = Uc(UC_ARCH_ARM, UC_MODE_ARM), regs()
    u.mem_map(FLASH, (len(code) + 0xFFF) & ~0xFFF, UC_PROT_READ | UC_PROT_EXEC)
    u.mem_write(FLASH, code)
    u.mem_map(RAM, RAM_END - RAM)
    with open(ram, 'rb') as f:
        u.mem_write(RAM, f.read())
    u.mem_map(STACK - 0x100000, 0x100000)
    u.mem_map(STOP, 0x1000)
    for i, v in enumerate(a.args):
        u.reg_write(reg[f'r{i}'], v & 0xFFFFFFFF)
    u.reg_write(reg['sp'], STACK - 0x100)
    u.reg_write(reg['lr'], STOP)
    for s in a.reg:
        k, v = s.split('=')
        u.reg_write(reg[k.lower()], num(v) & 0xFFFFFFFF)
    for s in a.mem:
        k, v = s.split('=')
        u.mem_write(num(k), bytes.fromhex(v))

    md = {t: Cs(CS_ARCH_ARM, CS_MODE_THUMB if t else CS_MODE_ARM) for t in (0, 1)}
    seen = {'n': 0}

    def on_code(uc, addr, size, _):
        seen['n'] += 1
        if a.trace:
            t = (uc.reg_read(R.UC_ARM_REG_CPSR) >> 5) & 1
            text = [f'{i.mnemonic} {i.op_str}' for i in md[t].disasm(bytes(uc.mem_read(addr, size)), addr)]
            print(f'{addr:08x}  {text[0] if text else "?"}')

    def on_bad(uc, kind, addr, size, value, _):
        what = {UC_MEM_READ_UNMAPPED: 'read', UC_MEM_FETCH_UNMAPPED: 'fetch'}.get(kind, 'write')
        seen['bad'] = f'{what} of {addr:#010x}'
        return False

    u.hook_add(UC_HOOK_CODE, on_code)
    u.hook_add(UC_HOOK_MEM_INVALID, on_bad)
    try:
        u.emu_start(a.addr, STOP, count=a.max)
    except UcError as e:
        pc = u.reg_read(reg['pc'])
        print(f"stopped at {pc:#010x}: {seen.get('bad', e)} ({seen['n']} instructions)")
        sys.exit(1)
    pc = u.reg_read(reg['pc'])
    done = pc == STOP
    r0 = u.reg_read(reg['r0'])
    print(f"{'returned' if done else f'instruction limit reached at {pc:#010x}'}: "
          f"r0={r0:#x} ({r0}), r1={u.reg_read(reg['r1']):#x}, {seen['n']} instructions")
    for s in a.show:
        k, n = map(num, s.split(','))
        print(f'{k:#010x}: {bytes(u.mem_read(k, n)).hex()}')
    sys.exit(0 if done else 1)


if __name__ == '__main__':
    main()
