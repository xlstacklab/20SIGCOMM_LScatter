#!/usr/bin/env python3
"""Tag buffer for the LScatter reproduction (plan in ../lsc_lib.py): one switch cycle per LTE timing unit, phase 0 or
pi; played once per sync trigger at a board rate of 30.72 MS/s (4 switch slots per unit).
    python3 gen_lsc.py [--name lsc] [--trig 13434] [--plain]
--trig: where the trigger falls, in units after the start of subframe 0 (measured 2026-12-11 with the B210 with RC 67 us, threshold 1.5 x average and data in every subframe: 11600, in
the SSS symbol, 51 us before the PSS symbol (13168)). The receiver reports the measured value; set it so the data sit centred in the LTE symbols.
--plain: no data, phase 0 throughout (a plain copy of the LTE signal, for level checks)."""
import argparse, json, os, sys
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..'))
import lsc_lib as L

ap = argparse.ArgumentParser()
ap.add_argument('--name', default='lsc'); ap.add_argument('--trig', type=int, default=11600)
ap.add_argument('--seed', type=int, default=L.SEED); ap.add_argument('--plain', action='store_true')
a = ap.parse_args()
u = L.plan(a.trig, a.seed)
if a.plain: u[:] = 0
iq = L.pack(u)
fn = os.path.join(HERE, 'buffers', a.name + '_30p72Msps_ctrl_iq_int16.bin')
os.makedirs(os.path.dirname(fn), exist_ok=True)
iq.tofile(fn)
nd = len(L.windows(a.trig)) - 2
meta = dict(name=a.name, fs=L.FS, trig=a.trig, seed=a.seed, plain=a.plain, units=int(u.size), samples=iq.size // 2,
            ms=u.size / L.FS * 1e3, data_symbols=nd, data_bits=0 if a.plain else nd * L.NDATA,
            mbps=0 if a.plain else nd * L.NDATA / 5e-3 / 1e6)
json.dump(meta, open(fn[:-4] + '.json', 'w'), indent=1)
print('BUFFER', json.dumps(meta))
