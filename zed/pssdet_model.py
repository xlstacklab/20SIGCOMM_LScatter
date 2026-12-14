"""Bit-exact model of the FPGA sync detector bs_pss_det (LScatter sync circuit on the ZedBoard), run on the board.
  p[n]   = I^2 + Q^2                      (12-bit ADC samples, front end set to ~1 MHz at the LTE centre)
  env   += (p - env) >> K1                RC low-pass, time constant 2^K1 samples
  avg   += (env - avg) >> K2              averaging circuit, 2^K2 samples
  cmp    = env > avg * G/8  (rise),  env < avg * (G-1)/8  (fall)        comparator with hysteresis
  trig   = rising edge of cmp, then no trigger for HOLD samples (the tag knows the sync signal comes every 5 ms)
    python3 pssdet_model.py --lo 2456e6 --gain 24 [--k1 12 --k2 19 --g 13 --caps 5]
Prints the edges' spacing and, with --trace, the envelope, average and comparator every 1/16 ms (for the page)."""
import argparse
import numpy as np
import adi

ap = argparse.ArgumentParser()
ap.add_argument('--lo', type=float, required=True); ap.add_argument('--gain', type=float, default=24)
ap.add_argument('--port', default='A_BALANCED'); ap.add_argument('--bw', type=int, default=1000000)
ap.add_argument('--n', type=int, default=1 << 21); ap.add_argument('--caps', type=int, default=3)
ap.add_argument('--k1', type=int, nargs='+', default=[11, 12]); ap.add_argument('--k2', type=int, default=19)
ap.add_argument('--g', type=int, nargs='+', default=[12, 13, 14]); ap.add_argument('--hold-ms', type=float, default=4.5)
ap.add_argument('--trace', action='store_true')
a = ap.parse_args()
sdr = adi.ad9364(uri='local:')
sdr.tx_hardwaregain_chan0 = -89
sdr.rx_enabled_channels = [0]; sdr.rx_lo = int(a.lo); sdr.rx_rf_bandwidth = a.bw
sdr.gain_control_mode_chan0 = 'manual'; sdr.rx_hardwaregain_chan0 = a.gain
sdr._set_iio_attr('voltage0', 'rf_port_select', False, a.port)
sdr.rx_buffer_size = a.n
FS = float(sdr.sample_rate); sdr.rx()
res = {}
for c in range(a.caps):
    x = np.asarray(sdr.rx())
    i = x.real.astype(np.int64); q = x.imag.astype(np.int64); p = i * i + q * q
    if c == 0:
        print('PSSDET lo %.0f bw %d gain %.0f fs %.0f; level rms %.1f dBFS peak %.1f dBFS' % (
            sdr.rx_lo, sdr.rx_rf_bandwidth, sdr.rx_hardwaregain_chan0, FS,
            10 * np.log10(p.mean() / 2048.0 ** 2 + 1e-20), 10 * np.log10(p.max() / 2048.0 ** 2 + 1e-20)))
    for k1 in a.k1:
        # exact integer recursion on 8 fractional bits; vectorised per block of 2^k1/8 samples would not be exact, so loop
        env = np.empty(p.size, np.int64); e = int(p[:4096].mean()) << 8
        pl = (p << 8).tolist(); el = [0] * p.size
        for n in range(p.size):
            e += (pl[n] - e) >> k1; el[n] = e
        env = np.array(el, np.int64)
        D = 64; ed = env[::D]                                   # the average moves slowly: update it every 64 samples
        av = np.empty(ed.size, np.int64); s = int(ed[:2000].mean()); k2 = a.k2 - 6
        for n in range(ed.size):
            s += (int(ed[n]) - s) >> k2; av[n] = s
        avg = np.repeat(av, D)[:env.size]
        for g in a.g:
            hi = env * 8 > avg * g; lo = env * 8 < avg * (g - 1)
            st = False; edges = []; hold = 0; H = int(a.hold_ms * 1e-3 * FS); start = int(12e-3 * FS)
            idx = np.flatnonzero(hi | lo); idx = idx[idx >= start]
            for n in idx.tolist():
                if not st and hi[n]:
                    st = True
                    if n >= hold: edges.append(n); hold = n + H
                elif st and lo[n]: st = False
            res.setdefault((k1, g), []).append(np.diff(edges) / FS * 1e3)
        if a.trace and c == 0:
            g = a.g[len(a.g) // 2]; stp = int(FS / 16000); seg = slice(int(20e-3 * FS), int(32e-3 * FS), stp)
            m = float(env[seg].max())
            print('TRACE k1 %d g %d/8: env avg*g/8 (peak = 1) every 1/16 ms' % (k1, g))
            print('ENV ' + ' '.join('%.2f' % (v / m) for v in env[seg]))
            print('THR ' + ' '.join('%.2f' % (v * g / 8 / m) for v in avg[seg]))
sdr.rx_destroy_buffer()
for (k1, g), d in sorted(res.items()):
    d = np.concatenate(d)
    ok = np.sum(np.abs(d - 5.0) < 0.05)
    print('K1 %d (%.0f us) G %d/8 = %.3f: %3d intervals, %3d are 5.00 ms; mean %.4f std %.1f us; others: %s' % (
        k1, 2 ** k1 / FS * 1e6, g, g / 8, d.size, ok, d[np.abs(d - 5) < 0.05].mean() if ok else 0,
        d[np.abs(d - 5) < 0.05].std() * 1e3 if ok else 0, ' '.join('%.2f' % v for v in d[np.abs(d - 5.0) >= 0.05][:8])))
