"""Board side, for the live page: what the LScatter sync circuit sees, about once per second, as one text line.
Takes the detector antenna's samples (AD9364 RX, already set up by the tag's start script: LO = LTE carrier, 1 MHz
wide) and runs the circuit's arithmetic on them, as bs_pss_det.v does in the FPGA, on 64-sample averages:
  p = I^2 + Q^2 -> RC low-pass (2^K1 samples) -> average (2^19 samples) -> comparator: high above G/8 x average,
  low again under (G-1)/8 x average -> trigger on the rising edge, then 4.5 ms hold-off.
Also reads the FPGA's own trigger counter (GPIO).  Line: ENV {json}.     python3 envstream.py [--k1 11] [--g 12]"""
import argparse, json, mmap, os, struct, sys, time
import numpy as np
import adi

ap = argparse.ArgumentParser()
ap.add_argument('--k1', type=int, default=11); ap.add_argument('--g', type=int, default=12)
ap.add_argument('--n', type=int, default=1 << 19); ap.add_argument('--pts', type=int, default=900)
a = ap.parse_args()
fd = os.open('/dev/mem', os.O_RDONLY | os.O_SYNC)
gp = mmap.mmap(fd, 4096, mmap.MAP_SHARED, mmap.PROT_READ, offset=0xE000A000)
sdr = adi.ad9364(uri='local:')
sdr.rx_enabled_channels = [0]; sdr.rx_buffer_size = a.n
FS = float(sdr.sample_rate); D = 64; fs = FS / D
a1 = 1 - (1 - 2.0 ** -a.k1) ** D; a2 = 2.0 ** -13; hold_n = int(4.5e-3 * fs)
S = None; sdr.rx(); prev = None; rate = None
while True:
    x = sdr.rx()
    cnt = (struct.unpack('<I', gp[0x6C:0x70])[0] >> 23) & 0x1FF; tc = time.time()
    if prev is not None and tc - prev[0] < 2.0: rate = round(((cnt - prev[1]) % 512) / (tc - prev[0]), 1)   # the counter has 9 bits: 2.56 s at 200/s
    prev = (tc, cnt)
    p = x.real * x.real + x.imag * x.imag
    lvl = 10 * np.log10(p.mean() / 2048.0 ** 2 + 1e-20)
    pd = p[:p.size // D * D].reshape(-1, D).mean(1).tolist()
    e = pd[0]; E = [0.0] * len(pd)
    for i, v in enumerate(pd):
        e += (v - e) * a1; E[i] = e
    if S is None: S = sum(E) / len(E)
    st = False; hold = 0; cmp_ = []; trg = []; r0 = 0; s = S; Sv = [0.0] * len(E)
    for i, e in enumerate(E):
        s += (e - s) * a2; Sv[i] = s
        if not st and 8 * e > a.g * s:
            st = True; r0 = i
            if i >= hold: trg.append(i); hold = i + hold_n
        elif st and 8 * e < (a.g - 1) * s:
            st = False; cmp_.append((r0, i))
    if st: cmp_.append((r0, len(E)))
    S = s
    k = len(E) // a.pts                                   # points on the page: k x 64 samples each
    env = [min(255, int(255 * max(E[i * k:(i + 1) * k]) / (3 * s))) for i in range(a.pts)]
    out = dict(t=round(tc, 3), cnt=cnt, rate=rate, lvl=round(lvl, 1), us=round(k * D / FS * 1e6, 3), g=a.g, k1=a.k1,
               env=''.join('%02x' % v for v in env), cmp=[(r // k, f // k) for r, f in cmp_ if r // k < a.pts],
               trg=[i // k for i in trg if i // k < a.pts])
    sys.stdout.write('ENV ' + json.dumps(out, separators=(',', ':')) + '\n'); sys.stdout.flush()
