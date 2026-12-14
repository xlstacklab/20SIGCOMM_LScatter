"""Decode consecutive half-frames, including all data symbols, from B210 IQ.
The rate is measured over the on-air interval. Offline decoding need not run
in real time. A missing buffer or failed parity check delivers zero payload.
"""
import sys, json, argparse
from pathlib import Path
import numpy as np
import lsc_rx as rx
import lsc_lib as L
import lsc_fec

def run(path, n, coded, profile=None, calibrate=False, protect_sync=False, frequency=False, use_feedback=True):
    fs = 61.44e6
    samples = np.memmap(path, np.complex64, mode='r')
    buf = 'lsc_sync' if protect_sync else 'lsc'
    meta = json.loads((Path(__file__).resolve().parents[1] / f'zed/buffers/{buf}_30p72Msps_ctrl_iq_int16.json').read_text())
    trig = meta['trig']
    nsym = meta['data_symbols']
    half = 2 * L.HALF
    # Frame timing comes only from LTE PSS. Do not use tag success to
    # choose which half-frames count. Allow a guard around each buffer.
    first = rx.streams(samples[:3*half], fs, -fs/4)[0]
    starts = sorted(v for v in rx.sf_starts(first, fs) if v >= 0)
    if not starts:
        raise ValueError('No LTE reference found')
    first = round(starts[0])
    guard = int(.0006*fs)
    if first + n*half + guard > samples.size:
        raise ValueError('Not enough IQ for the requested duration')
    checked = errors = decoded = payload_err = rejected = misses = failed = baseline = 0
    per = nsym * (lsc_fec.K if coded else L.NDATA)
    powers = []
    excluded = 0
    retries = recovered = 0
    for j in range(n):
        i = first + j*half
        x = samples[i:i+half+guard]
        r = rx.decode(x,fs,-fs/4,trig,max_bufs=1,fit_rows=100000,cancel=True,fec=coded,
                      profile=profile,measure_only=calibrate,protect_sync=protect_sync,frequency=frequency,use_feedback=use_feedback)
        if calibrate:
            if 'power' in r:
                powers.append(r['power'])
            continue
        if r.get('interfered'):
            excluded += 1
            print(j, 'interference excluded', flush=True)
            continue
        if not r['bufs'] or not r.get('bits_all') or abs(r['bufs'][0]['sA']-L.windows(trig, protect_sync)[0][1]*2) > fs*.0001:
            misses += 1
            print(j,'no valid preamble pair',flush=True)
            continue
        checked += r['bits_all']
        errors += r['errs_all']
        baseline += r['errs_before']
        decoded += r['payload_bits'] if coded else r['bits_all']
        payload_err += r['payload_errs'] if coded else r['errs_all']
        rejected += r['rejected_bits'] if coded else r['errs_all']
        failed += r['failed_words']
        retries += r['retries']
        recovered += r['recovered']
        print(j, r['bits_all'],r['errs_before'],r['errs_all'],r['payload_bits'],r['payload_errs'],r['failed_words'],round(r['snr_known_db'],2),flush=True)
    if calibrate:
        if len(powers) < n/2:
            raise RuntimeError('Insufficient calibration packets')
        return np.median(powers, axis=0)
    counted = n - excluded
    result = dict(protect_sync=protect_sync, frequency=frequency, half_frames=n,excluded=excluded,missing=misses,raw_bits=checked,baseline_err=baseline,raw_err=errors,
                  payload_checked=decoded,payload_err=payload_err,failed_words=failed,retries=retries,recovered=recovered,
                  payload_missing=per*counted-decoded, delivered=decoded-rejected,
                  clean_mbps=(decoded-rejected)/(counted*.005)/1e6 if counted else None,
                  delivered_mbps=(decoded-rejected)/(n*.005)/1e6)
    print(json.dumps(result))
    return result

if __name__ == '__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('path')
    ap.add_argument('--frames',type=int,default=20)
    ap.add_argument('--ldpc',action='store_true')
    ap.add_argument('--profile')
    ap.add_argument('--protect-sync',action='store_true')
    ap.add_argument('--frequency',action='store_true')
    ap.add_argument('--no-feedback',action='store_true',help='compare one-pass frequency decoding without LDPC feedback')
    ap.add_argument('--calibrate',help='write a reference profile using a separate calibration capture')
    args=ap.parse_args()
    result=run(args.path,args.frames,args.ldpc,np.load(args.profile) if args.profile else None,bool(args.calibrate),args.protect_sync,args.frequency,not args.no_feedback)
    if args.calibrate:
        np.save(args.calibrate,result)
