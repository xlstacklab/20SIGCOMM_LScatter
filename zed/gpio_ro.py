"""Board side: read the tag FPGA's debug lines from the Zynq GPIO input register (bank 3, EMIO 32-63).
gpio_i[63:55] = debug word (dbg_sel 0: the detector's trigger count, 9 bits), gpio_i[54:51] = {dac_enable, active,
trig_pend, run}.    python3 gpio_ro.py [seconds]   -> count now, and triggers per second over that time"""
import mmap, os, struct, sys, time
fd = os.open('/dev/mem', os.O_RDONLY | os.O_SYNC)
m = mmap.mmap(fd, 4096, mmap.MAP_SHARED, mmap.PROT_READ, offset=0xE000A000)


def rd():
    v = struct.unpack('<I', m[0x6C:0x70])[0]
    return (v >> 23) & 0x1FF, (v >> 19) & 0xF


secs = float(sys.argv[1]) if len(sys.argv) > 1 else 1.0
c0, f0 = rd(); t0 = time.time(); n = 0; last = c0
while time.time() - t0 < secs:
    c, f = rd(); n += (c - last) % 512; last = c; time.sleep(0.02)
dt = time.time() - t0
print('GPIO count %d flags %s; %d triggers in %.2f s = %.1f /s' % (last, format(f, '04b'), n, dt, n / dt))
