"""Helper for many small reads in one service-mode session (always leaves service mode). See ptpread.py.

    from ramsession import Ram
    with Ram() as r:
        print(hex(r.u32(0x103A601C)))
"""
import sys, struct
sys.path.insert(0, __file__.rsplit('/', 1)[0])
from ptpread import PTP
class Ram:
    def __enter__(self):
        self.cam = PTP(); self.cam.transact(0x1002, (1,))
        rc = self.cam.transact(0xFC01, (0, 0, 0))[0]
        if rc != 0x2001: raise RuntimeError(f'FC01 {rc:#x}')
        return self
    def read(self, addr, n):
        out = b''
        for off in range(0, n, 0x10000):
            k = min(0x10000, n - off)
            rc, data, _ = self.cam.transact(0xFE34, (addr + off, k, 0))
            if rc != 0x2001 or len(data) != k: raise RuntimeError(f'read {addr+off:#x}: {rc:#x}')
            out += data
        return out
    def u32(self, a): return struct.unpack('<I', self.read(a, 4))[0]
    def __exit__(self, *e):
        try: self.cam.transact(0xFC02, (0, 0, 0))
        finally: self.cam.transact(0x1003)


if __name__ == '__main__':
    sys.exit(__doc__.strip())
