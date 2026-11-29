"""Shared helpers: where things live, reading a decoded firmware block by address, and clear messages for missing inputs."""
import os, struct, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = 0x90020000                       # load address of the main ARM block on EXPEED 4 bodies
D5300_BLOCK = os.environ.get('D5300_BLOCK') or os.path.join(ROOT, 'work', 'D5300', 'block1_b930_103.bin')
RAMCODE = os.path.join(ROOT, 'work', 'D5300', 'ramcode.bin')

FIRMWARE_HELP = ('It is decoded from your own copy of Nikon\'s D5300 firmware C 1.03 (D5300_0103.bin, from Nikon\'s download '
                 'centre): run ./setup.sh /path/to/D5300_0103.bin, or set D5300_BLOCK to a decoded block 1.')
DUMP_HELP = ('It is a memory dump of your own camera, read over USB with tools/ptpread.py (see docs/emulation.md, '
             '"Reading your own camera"). No dump is in this repository: dumps hold the camera\'s serial number.')


def need(path, help_text=FIRMWARE_HELP):
    """Exit with a clear message if an input file is missing."""
    if not os.path.exists(path):
        sys.exit(f'{path} not found.\n{help_text}')
    return path


def need_dump(path):
    return need(path, DUMP_HELP)


class Image:
    """A decoded block plus its load address."""
    def __init__(self, path=None, base=BASE):
        self.path, self.base = path or D5300_BLOCK, base
        need(self.path)
        with open(self.path, 'rb') as f:
            self.data = f.read()

    def __contains__(self, addr):
        return self.base <= addr < self.base + len(self.data)

    def u16(self, addr):
        return struct.unpack_from('<H', self.data, addr - self.base)[0]

    def u32(self, addr):
        return struct.unpack_from('<I', self.data, addr - self.base)[0]

    def bytes(self, addr, n):
        return self.data[addr - self.base: addr - self.base + n]


def take_option(args, name, default=None):
    """Remove `name VALUE` from args and return VALUE."""
    if name in args:
        i = args.index(name)
        if i + 1 >= len(args):
            sys.exit(f'{name} needs a value')
        value = args[i + 1]
        del args[i:i + 2]
        return value
    return default


def usage(doc):
    sys.exit(doc.strip())


if __name__ == '__main__':
    usage(__doc__)
