#!/usr/bin/env python3
"""Minimal PTP client for reading memory from a Nikon D5300 over USB (04b0:0431).

  ptpread.py info                                 list supported operations (no session, no service mode)
  ptpread.py read ADDR LEN [OUT] --service        read and hexdump (first 256 bytes), or save to OUT
  ptpread.py dump ADDR LEN OUT [CHUNK] --service  read a large range in chunks
  ptpread.py compare ADDR LEN BLOCK --service     compare with a decrypted block file (loaded at 0x90020000)

--reset first resets the USB connection, like replugging (USB only; sends no PTP operation). Try it if every command times out.

Operations sent: GetDeviceInfo, OpenSession, CloseSession, 0xFE34 (read memory) and, with --service, 0xFC01/0xFC02
(enter/leave Nikon's service mode; 0xFE34 is refused without it). No memory-write or settings
operation is sent, but entering service mode does change the camera's internal state until you leave it or close the session.

Service mode is undocumented. Use it only on your own camera, with nothing else using it. Reads were tested on one D5300
with firmware C 1.03 and nothing else. Dumps contain your camera's serial number, so do not publish them.
Needs pyusb and permission to open the USB device. On Linux, stop anything that has claimed the camera (for example gvfs)."""
import struct, sys, time
try:
    import usb.core, usb.util
except ImportError:
    usb = None

VID, PID = 0x04B0, 0x0431
CMD, DATA, RESP = 1, 2, 3

class PTP:
    def __init__(self, reset=False):
        if usb is None: sys.exit('pyusb is not installed: pip install pyusb')
        self.dev = usb.core.find(idVendor=VID, idProduct=PID)
        if self.dev is None: sys.exit('camera not found')
        if reset:
            print('resetting the USB connection')
            try: self.dev.reset()
            except usb.core.USBError as e: print('reset:', e)      # the device may reappear under a new number
            usb.util.dispose_resources(self.dev)
            for _ in range(10):
                time.sleep(1)
                self.dev = usb.core.find(idVendor=VID, idProduct=PID)
                if self.dev is not None: break
            else: sys.exit('camera did not come back after the reset')
        try:
            if self.dev.is_kernel_driver_active(0): self.dev.detach_kernel_driver(0)
        except Exception: pass
        cfg = self.dev.get_active_configuration()
        intf = cfg[(0, 0)]
        usb.util.claim_interface(self.dev, intf)
        self.ep_out = usb.util.find_descriptor(intf, custom_match=lambda e: usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_OUT and usb.util.endpoint_type(e.bmAttributes) == usb.util.ENDPOINT_TYPE_BULK)
        self.ep_in = usb.util.find_descriptor(intf, custom_match=lambda e: usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_IN and usb.util.endpoint_type(e.bmAttributes) == usb.util.ENDPOINT_TYPE_BULK)
        self.tid = 0

    def _send(self, code, params):
        self.tid += 1
        pkt = struct.pack('<IHHI', 12 + 4 * len(params), CMD, code, self.tid) + b''.join(struct.pack('<I', p) for p in params)
        self.ep_out.write(pkt, timeout=5000)

    def _read_container(self):
        buf = bytes(self.ep_in.read(0x10000, timeout=10000))
        length, ctype, code, tid = struct.unpack_from('<IHHI', buf)
        while len(buf) < length:
            buf += bytes(self.ep_in.read(0x10000, timeout=10000))
        return ctype, code, buf[12:length]

    def transact(self, code, params=()):
        """Command with optional data-in phase. Returns (response_code, data, response_params)."""
        self._send(code, params)
        data = b''
        ctype, rcode, payload = self._read_container()
        if ctype == DATA:
            data = payload
            ctype, rcode, payload = self._read_container()
        rparams = struct.unpack('<%dI' % (len(payload) // 4), payload[:len(payload) // 4 * 4])
        return rcode, data, rparams

def parse_ops(info):
    # DeviceInfo: u16 StdVersion, u32 VendorExtID, u16 VendorExtVersion, string VendorExtDesc, u16 FunctionalMode, u16 array ops
    p = 8
    n = info[p]; p += 1 + 2 * n          # PTP string: count byte + UTF-16 chars
    p += 2                               # functional mode
    cnt = struct.unpack_from('<I', info, p)[0]; p += 4
    return list(struct.unpack_from('<%dH' % cnt, info, p))

def main(a):
    need = {'info': 1, 'read': 3, 'dump': 4, 'compare': 4}
    if not a or a[0] not in need or len([x for x in a if x not in ('--service', '--reset')]) < need[a[0]]:
        sys.exit(__doc__)
    cam = PTP('--reset' in a)
    a = [x for x in a if x != '--reset']
    if a[0] == 'info':
        rc, info, _ = cam.transact(0x1001)
        ops = parse_ops(info)
        print('GetDeviceInfo response', hex(rc), '-', len(ops), 'operations')
        print('vendor ops:', ' '.join(f'{o:04x}' for o in ops if o >= 0x9000))
        for o in (0xFE34, 0xFE31, 0xFC01, 0xFEB1):
            print(f'  {o:#06x} advertised: {o in ops}')
        return
    rc, _, _ = cam.transact(0x1002, (1,))          # OpenSession
    print('OpenSession', hex(rc))
    svc = '--service' in a
    a = [x for x in a if x != '--service']
    try:
        if svc:
            rc, _, rp = cam.transact(0xFC01, (0, 0, 0))  # CPTPCSystemRegulationIn; params as NikonDump sends them
            print('FC01 enter service mode:', hex(rc), rp)
            if rc not in (0x2001, 0x201E):
                print('service mode refused; not reading'); return
        addr, ln = int(a[1], 0), int(a[2], 0)
        if a[0] == 'dump':                         # dump ADDR LEN OUT [CHUNK]
            chunk = int(a[4], 0) if len(a) > 4 else 0x10000
            t0 = time.time(); out = open(a[3], 'wb'); got = 0
            for off in range(0, ln, chunk):
                n = min(chunk, ln - off)
                rc, data, _ = cam.transact(0xFE34, (addr + off, n, 0))
                if rc != 0x2001 or len(data) != n:
                    print(f'stop at {addr+off:#x}: response {rc:#06x}, {len(data)} bytes'); break
                out.write(data); got += n
            out.close(); dt = time.time() - t0
            print(f'dumped {got:#x} bytes from {addr:#x} to {a[3]} in {dt:.1f}s ({got/max(dt,1e-3)/1024:.0f} KiB/s)')
            return
        rc, data, rp = cam.transact(0xFE34, (addr, ln, 0))  # D5300 validator (FUN_9024e042) requires exactly 3 params
        print(f'FE34 read {addr:#x}+{ln:#x}: response {rc:#06x}, {len(data)} bytes')
        if a[0] == 'read':
            if len(a) > 3: open(a[3], 'wb').write(data); print('saved', a[3])
            else:
                for i in range(0, min(len(data), 256), 16): print(f'{addr+i:08x}  {data[i:i+16].hex(" ")}')
        elif a[0] == 'compare':
            ref = open(a[3], 'rb').read()[addr - 0x90020000: addr - 0x90020000 + ln]
            same = sum(x == y for x, y in zip(data, ref))
            print(f'match {same}/{len(ref)} bytes', 'IDENTICAL' if data == ref else '')
    finally:
        if svc:
            try: print('FC02 exit service mode:', hex(cam.transact(0xFC02, (0, 0, 0))[0]))
            except Exception as e: print('FC02 failed:', e)
        print('CloseSession', hex(cam.transact(0x1003)[0]))

if __name__ == '__main__':
    main(sys.argv[1:])
