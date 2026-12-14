#!/usr/bin/env python3
"""LScatter live page (the host). X300 = LTE base station (started separately: ../../x300/start.sh), ZedBoard = tag,
B210 = receiver.
  Signal flow         PSS-aligned B210 snapshots, independently sampled ZedBoard circuit and FPGA trigger count.
  Diagnostics         One capture holds the LTE signal and the tag's copy 30.72 MHz above it; each capture
                      is decoded in a worker (lsc_rx.decode), --nsym data symbols of every tag buffer, picked at
                      random per capture, so over time every symbol is checked
    python3 lsc_live.py [--gain 0 = set from the LTE level] [--nsym 10] [--workers 6] [--port 8080] [--no-tag]
Keeps nothing on disk. Page: http://127.0.0.1:8080/"""
import os
for _v in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS'): os.environ.setdefault(_v, '1')   # one core per worker
import argparse, collections, json, multiprocessing, os, signal, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import numpy as np
from scipy import signal as dsp
import base64

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.normpath(os.path.join(HERE, '..', '..'))
sys.path.insert(0, ROOT); sys.path.insert(0, os.path.join(ROOT, 'b210'))
import lsc_lib as L, lsc_rx as RX  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument('--buf', default='lsc'); ap.add_argument('--gain', type=float, default=0); ap.add_argument('--level', type=float, default=-14.0)
ap.add_argument('--ms', type=float, default=10.6); ap.add_argument('--nsym', type=int, default=6); ap.add_argument('--workers', type=int, default=3)
ap.add_argument('--cpus', default=','.join(map(str,sorted(os.sched_getaffinity(0)))), help='CPUs for this program and its workers. The base station (enb_start.sh) has 0,1,4,5: '
                'the two other cores of the i7-4770, hyperthreads included')
ap.add_argument('--port', type=int, default=8080); ap.add_argument('--fsrc', type=float, default=2456e6); ap.add_argument('--ant', default='RX2', help='B210 antenna port: RX2 or TX/RX')
ap.add_argument('--k1', type=int, default=0); ap.add_argument('--g', type=int, default=0); ap.add_argument('--det-gain', type=int, default=14)
ap.add_argument('--period', type=float, default=0.25, help='seconds from one capture to the next')
ap.add_argument('--no-tag', action='store_true', help='use an already configured tag')
ap.add_argument('--cancel', action='store_true', help='subtract neighbouring tag decisions after LS and log both BERs')
ap.add_argument('--frequency', action='store_true', help='joint FFT decoder using products of reflected subcarriers')
ap.add_argument('--profile', help='per-position median reference power, measured on this bench at the selected gain')
args = ap.parse_args()
PROFILE = np.load(args.profile) if args.profile else None
FS = 61.44e6; OFF = -15.36e6
META = json.load(open(os.path.join(ROOT, 'zed', 'buffers', args.buf + '_30p72Msps_ctrl_iq_int16.json')))
PROTECT = META.get('protect_sync', False)
FEC = META.get('fec') == 'ldpc1200'
if FEC:
    import lsc_fec
    lsc_fec.windows(META['seed'])
    args.cancel = True
TRIG = META['trig']; NSYM = len(L.windows(TRIG, PROTECT)) - 2; MBPS = NSYM * L.NDATA / 5e-3 / 1e6
NSPEC = 512
PLAN = L.windows(TRIG, PROTECT)
# Show a complete 5 ms interval including the tag's two preambles. Start at
# symbol 4, two symbols before the PSS. All times below use the receiver clock.
START = L.sym_start(4)[0]
SYMBOLS = np.array([i // 14 * L.SF + L.sym_start(i % 14)[0] - START for i in range(4, 75)])
FFT_AT = SYMBOLS[1:] - L.NFFT
NB_FILTER = dsp.firwin(513, 1.08e6 / FS).astype(np.float32)
FLOW = {}


def packed(values):
    return base64.b64encode(np.clip(np.rint(values), 0, 255).astype('u1').tobytes()).decode('ascii')


def snapshot(x, result, seq):
    """Display only. The decoder and the FPGA do not use these traces."""
    b = result['bufs'][0] if result['bufs'] else None
    starts = result['sf_starts']
    if not starts.size:
        return None
    # 61.44 MS/s = two samples per LTE timing unit. Keep the tag associated
    # with the same PSS, never a neighbouring half-frame from this capture.
    if b:
        estimate = b['sA'] - PLAN[0][1] * 2
        starts = sorted(starts, key=lambda t: abs(t - estimate))
    for sf in starts:
        i = round(float(sf)) + START * 2
        if i >= 0 and i + 2 * L.HALF <= x.size:
            break
    else:
        return None
    if b and abs(sf - estimate) > 200 * 61.44:
        b = None
    # The direct path is at -Fs/4. Mix it to DC and skip each actual LTE CP.
    raw = x[i:i + 2 * L.HALF].copy()
    raw.reshape(-1, 4)[:] *= np.array([1, 1j, -1, -1j], np.complex64)
    samples = raw[2 * FFT_AT[:, None] + np.arange(4096)]
    f = np.fft.fft(samples, axis=1)[:, np.r_[-600:0, 1:601]]
    # Reject spurious sync candidates on noise using the same N_ID_2 as RX.
    m = np.arange(62)
    ref = np.exp(-1j * np.pi * 25 * np.where(m < 31, m*(m+1), (m+1)*(m+2)) / 63)
    pss = f[2, 569:631]
    quality = float(abs(np.vdot(ref, pss))**2 / (62 * np.vdot(pss, pss).real + 1e-30))
    if not np.isfinite(quality) or quality < 0.18:
        return None
    rb = (abs(f)**2).reshape(70, 100, 12).mean(2)
    db = 10 * np.log10(rb / (np.median(rb) + 1e-30) + 1e-12)
    # Centre-band power, not a PSS matched filter. Model the tag's RC
    # at 1.92 MS/s. Use the preceding samples to establish the filter state.
    pad = min(i // 32, 600) * 32
    v = x[i-pad:i + 2 * L.HALF].copy()
    v.reshape(-1, 4)[:] *= np.array([1, 1j, -1, -1j], np.complex64)
    p = abs(dsp.resample_poly(v, 1, 32, window=NB_FILTER))**2
    p /= p[-9600:].mean() + 1e-20
    a = 1 - (1 - 2.0**(-12 if args.k1 else -11))**16
    rc = dsp.lfilter([a], [1, a - 1], p, zi=[1 - a])[0]
    def trace(y):
        return packed(y[-9600:].reshape(600, 16).mean(1) * 51)
    frame = dict(seq=seq, grid=packed((db + 9) * 16), power=trace(p), rc=trace(rc),
                 match=round(quality, 3), tag=None)
    if b:
        step = (b['sB'] - b['sA']) / (PLAN[-1][1] - PLAN[0][1])
        def pos(unit):
            return round(float((b['sA'] - i + (unit - PLAN[0][1]) * step) / 61.44), 3)
        frame['tag'] = dict(trigger=pos(TRIG), windows=[pos(u) for _, u, _ in PLAN],
                            width=round(float(L.NDATA * step / 61.44), 3))
    return frame


def spectrum(x):
    m = min(x.size, 200 * NSPEC) // NSPEC * NSPEC
    P = (np.abs(np.fft.fftshift(np.fft.fft(x[:m].reshape(-1, NSPEC) * np.hanning(NSPEC), axis=1), axes=1)) ** 2).mean(0) / (NSPEC ** 2 * 0.375)
    return 10 * np.log10(P + 1e-20)


def work(job):
    x, seq, phi, q_ref = job
    t0 = time.time()
    out = dict(seq=seq, bits=0, errs=0, n=0)
    p = np.abs(x) ** 2
    out['rms'] = float(10 * np.log10(p.mean() + 1e-20)); out['peak'] = float(10 * np.log10(p.max() + 1e-20))
    rng = np.random.default_rng(seq)
    syms = sorted(rng.choice(NSYM, min(args.nsym, NSYM), replace=False).tolist())
    try:
        r = RX.decode(x, FS, OFF, TRIG, syms=syms, want_view=True, phi=phi, max_bufs=1, fit_rows=100000, q_ref=q_ref, cancel=args.cancel, fec=FEC, seed=META.get('seed', L.SEED), profile=PROFILE, protect_sync=PROTECT, frequency=args.frequency)
    except Exception as e:                                # a capture the decoder cannot use must not stop the page
        out['why'] = repr(e)[:200]; out['dt'] = time.time() - t0; return out
    out['why'] = r.get('why')
    out['interfered'] = r.get('interfered', False)
    try:
        out['flow'] = snapshot(x, r, seq)
    except Exception as exc:
        print('display:', repr(exc)[:120], flush=True)
    if r['bufs']:
        # The profile screens whole packets. The _all counts keep every decoded symbol.
        out.update(bits=r['bits'], errs=r['errs'], bits_all=r['bits_all'], errs_all=r['errs_all'], errs_before=r['errs_before'], q0=r['q0'], syms=r['syms'], hit=r['syms_hit'],
                   n=len(r['bufs']), snr=r['snr_known_db'],
                   late=[b['late_units'] / 30.72 for b in r['bufs'] if b['late_units'] is not None],
                   ppm=[b['ppm'] for b in r['bufs']], pre=sum(b['pre_errs'] for b in r['bufs']),
                   src=r['pow_src_db'], cpy=r['pow_cpy_db'], phi=(r.get('phi') if phi is None else None))
        if FEC:
            for key in ('payload_bits', 'payload_errs', 'failed_words', 'rejected_bits', 'retries', 'recovered'):
                out[key] = r[key]
        out['views'] = [dict(sym=int(v['sym']), exp=''.join(map(str, v['exp'].tolist())), got=''.join(map(str, v['got'].tolist())),
                             soft=np.clip(v['soft'], -3, 3).round(2).tolist()) for v in r.get('views') or [] if not v.get('hit')]
        if out.get('flow') and out['flow']['tag'] and out['views']:
            v = out['views'][len(out['views']) // 2]
            out['flow']['example'] = dict(sym=v['sym'], exp=v['exp'], got=v['got'])
    out['dt'] = time.time() - t0
    return out


class Radio:
    def __init__(self, gain):
        import uhd
        self.uhd = uhd
        self.u = uhd.usrp.MultiUSRP('type=b200,master_clock_rate=61.44e6,num_recv_frames=1024')
        self.u.set_rx_subdev_spec(uhd.usrp.SubdevSpec('A:A'), 0); self.u.set_rx_rate(FS, 0)
        self.u.set_rx_freq(uhd.types.TuneRequest(args.fsrc - OFF), 0); self.u.set_rx_gain(gain, 0)
        self.u.set_rx_antenna(args.ant, 0); self.u.set_rx_bandwidth(56e6, 0)
        time.sleep(0.5)
        st = uhd.usrp.StreamArgs('fc32', 'sc16'); st.channels = [0]; self.rx = self.u.get_rx_stream(st)
        self.md = uhd.types.RXMetadata(); self.pre = 61440
        self.n = int(args.ms * 1e-3 * FS) + self.pre; self.buf = np.zeros((1, self.n), np.complex64)

    def capture(self):
        uhd = self.uhd
        cmd = uhd.types.StreamCMD(uhd.types.StreamMode.num_done); cmd.num_samps = self.n; cmd.stream_now = True
        self.rx.issue_stream_cmd(cmd)
        k = 0; ovf = 0
        while k < self.n:
            r = self.rx.recv(self.buf[:, k:], self.md, 1.0)
            if self.md.error_code == uhd.types.RXMetadataErrorCode.overflow: ovf += 1
            elif self.md.error_code != uhd.types.RXMetadataErrorCode.none: break
            k += r
        return self.buf[0, self.pre:k].copy(), ovf


# ---------------------------------------------------------------- state shown on the page
LOCK = threading.Lock()
ST = dict(stage='starting', t0=time.time(), bits=0, errs=0, caps=0, used=0, gain=None, why=None, v=0)
RECENT = collections.deque(maxlen=60)       # (bits, errs) of the last captures
LATE = collections.deque(maxlen=600); PPM = collections.deque(maxlen=60); SNR = collections.deque(maxlen=60)
PHI = collections.deque(maxlen=15)           # the receiver's phase constant, searched in one capture out of five
LEV = collections.deque(maxlen=20); TIMES = collections.deque(maxlen=40); DT = collections.deque(maxlen=20)
VIEW = dict(v=0); SPEC = dict(v=0, db=None)
VQ = collections.deque(maxlen=12)            # decoded symbols waiting for their turn on the page
Q0 = collections.deque(maxlen=200)           # each capture's usual unexplained power: the lowest of them is the receiver's own noise
SYNC = dict(v=0, rate=None, t=0.0)
UART = [None]                               # the board's console while the stream runs on it


def absorb(o):
    with LOCK:
        ST['caps'] += 1; TIMES.append(time.time()); DT.append(o.get('dt', 0)); LEV.append((o['rms'], o['peak']))
        ST['why'] = o.get('why')
        ST['excluded'] = ST.get('excluded', 0) + int(o.get('interfered', False))
        if o.get('flow'):
            FLOW.update(data=o['flow'], t=time.time())
        if o['n']:
            if FEC:
                for key in ('payload_bits', 'payload_errs', 'failed_words', 'rejected_bits', 'retries', 'recovered'):
                    ST[key] = ST.get(key, 0) + o[key]
            ST['errs_before'] = ST.get('errs_before', 0) + o['errs_before']
            Q0.append(o['q0']); ST['bits_all'] = ST.get('bits_all', 0) + o['bits_all']; ST['errs_all'] = ST.get('errs_all', 0) + o['errs_all']
            ST['syms'] = ST.get('syms', 0) + o['syms']; ST['hit'] = ST.get('hit', 0) + o['hit']
        if o['n'] and o['bits']:
            ST['used'] += 1; ST['bits'] += o['bits']; ST['errs'] += o['errs']; RECENT.append((o['bits'], o['errs']))
            LATE.extend(o['late']); PPM.extend(o['ppm']); SNR.append(o['snr'])
            if o.get('phi') is not None: PHI.append(o['phi'])
            LEV[-1] = LEV[-1] + (o['src'], o['cpy'])
            VQ.extend(o.get('views') or [])


def presenter():
    """One decoded OFDM symbol after the other on the page: a capture brings several at once."""
    while True:
        time.sleep(0.12)
        with LOCK:
            if VQ: VIEW.update(VQ.popleft()); VIEW['v'] += 1


def env_thread():
    """Reads the board's ENV lines for ever; restarts the board script if the line goes quiet."""
    sys.path.insert(0, os.path.join(ROOT, 'zed'))
    import zed_tag as zt, zed
    while True:
        s = None
        try:
            s = zed.open_port(zt.port()); UART[0] = s
            s.write(b'\x03\r'); time.sleep(0.5); s.reset_input_buffer()
            zt.need(s, os.path.join(ROOT, 'zed', 'envstream.py'), '/tmp/envstream.py')
            s.write(('python3 /tmp/envstream.py --k1 %d --g %d\r' % (12 if args.k1 else 11, (12, 13, 14, 16)[args.g])).encode())
            buf = b''; last = time.time(); prev = None
            while time.time() - last < 12:
                ch = s.read(s.in_waiting or 1)
                if not ch: continue
                buf += ch
                while b'\n' in buf:
                    line, buf = buf.split(b'\n', 1); line = line.strip()
                    if not line.startswith(b'ENV '): continue
                    try: e = json.loads(line[4:])
                    except ValueError: continue
                    last = time.time()
                    with LOCK:
                        SYNC.update(rate=e.get('rate'), env=e['env'], cmp=e['cmp'], trg=e['trg'], us=e['us'], g=e['g'], k1=e['k1'], lvl=e['lvl'], t=time.time())
                        SYNC['v'] += 1
        except Exception as ex:
            print('sync stream:', repr(ex)[:160], flush=True)
        finally:
            UART[0] = None
            try:
                if s is not None: s.write(b'\x03\r'); s.close()
            except Exception: pass
        time.sleep(2)


def state():
    with LOCK:
        now = time.time()
        rb = sum(b for b, _ in RECENT); re_ = sum(e for _, e in RECENT)
        late = np.array(LATE) if LATE else np.zeros(0)
        d = dict(stage=ST['stage'], up=round(now - ST['t0']), page=os.path.getmtime(os.path.join(HERE, 'lsc.html')), mbps=MBPS, nsym=NSYM, trig_us=round(TRIG / 30.72, 1),
                 bits=ST['bits'], errs=ST['errs'], ber=(ST['errs'] / ST['bits'] if ST['bits'] else None),
                 ber_recent=(re_ / rb if rb else None), caps=ST['caps'], used=ST['used'], gain=ST['gain'], why=ST['why'],
                 snr=(float(np.median(SNR)) if SNR else None), ppm=(float(np.median(PPM)) if PPM else None),
                 fps=(round((len(TIMES) - 1) / (TIMES[-1] - TIMES[0]), 1) if len(TIMES) > 2 and now - TIMES[-1] < 5 else 0),
                 dec_s=(round(float(np.mean(DT)), 2) if DT else None))
        if LEV:
            d['rms'] = round(float(np.mean([v[0] for v in LEV])), 1); d['peak'] = round(float(max(v[1] for v in LEV)), 1)
            c = [v for v in LEV if len(v) == 4]
            if c: d['src'] = round(float(np.mean([v[2] for v in c])), 1); d['cpy'] = round(float(np.mean([v[3] for v in c])), 1)
        if late.size > 5:
            med = float(np.median(late)); dv = late - med; dv = dv[np.abs(dv) < 100]
            if dv.size == 0: dv = np.zeros(1)          # no decoded frame near the median yet: the page still gets its state
            h, edges = np.histogram(dv, bins=41, range=(-41, 41))
            d['late'] = dict(med=round(med, 1), rms=round(float(np.sqrt(np.mean(dv ** 2))), 1), n=int(dv.size), hist=h.tolist(), lo=-41, hi=41,
                             p95=round(float(np.percentile(np.abs(dv), 95)), 1))
        d['sync'] = dict(SYNC, age=round(now - SYNC['t'], 1) if SYNC['t'] else None)
        d['view'] = dict(VIEW)
        d['all_bits'] = ST.get('bits_all', 0)
        d['protect_sync'] = PROTECT
        d['frequency'] = args.frequency
        d['cancel'] = args.cancel
        d['packet_filter'] = PROFILE is not None
        d['excluded'] = ST.get('excluded', 0)
        if FEC:
            for key in ('payload_bits', 'payload_errs', 'failed_words', 'rejected_bits', 'retries', 'recovered'):
                d[key] = ST.get(key, 0)
            d['payload_mbps'] = META['payload_mbps']
            d['payload_ber'] = d['payload_errs'] / d['payload_bits'] if d['payload_bits'] else None
        d['errs_before'] = ST.get('errs_before', 0)
        d['errs_all'] = ST.get('errs_all', 0)
        d['near_rail_ppm'] = round(1e6 * ST.get('rail', 0) / max(1, ST.get('samples', 0)), 2)
        d['all_ber'] = ST.get('errs_all', 0) / d['all_bits'] if d['all_bits'] else None
        d['flow'] = FLOW.get('data')
        d['flow_age'] = round(now - FLOW['t'], 2) if FLOW else None
        d['edges'] = (SYMBOLS / 30.72).round(3).tolist()
        d['spec'] = dict(v=SPEC['v'], db=(SPEC['db'].round(1).tolist() if SPEC['db'] is not None else None), f0=(args.fsrc - OFF - FS / 2) / 1e6, df=FS / NSPEC / 1e6,
                         fsrc=args.fsrc / 1e6, fcpy=(args.fsrc + L.FS) / 1e6)
        return d


class Hd(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def do_GET(self):
        if self.path.startswith('/state'): b = json.dumps(state()).encode(); ct = 'application/json'
        elif self.path in ('/', '/index.html', '/lsc.html'): b = open(os.path.join(HERE, 'lsc.html'), 'rb').read(); ct = 'text/html; charset=utf-8'
        else: self.send_response(404); self.end_headers(); return
        self.send_response(200); self.send_header('Content-Type', ct); self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b)


def bye(*_):
    """Stop the stream on the board (it would keep printing on the console and block every later command), then leave."""
    try:
        if UART[0] is not None: UART[0].write(b'\x03\r'); UART[0].flush(); time.sleep(0.3)
    except Exception: pass
    os._exit(0)


def main():
    # the base station (pdsch_enodeb) runs on this computer too and must never wait for a core. With workers on the
    # hyperthreads of its cores it fell behind: its signal had gaps (PSS 5.5-5.9 ms apart) and the tag lost triggers
    os.sched_setaffinity(0, {int(c) for c in args.cpus.split(',')})
    pool = multiprocessing.get_context('fork').Pool(args.workers, initializer=os.nice, initargs=(19,))   # before any thread and before the radio
    srv = ThreadingHTTPServer(('127.0.0.1', args.port), Hd); threading.Thread(target=srv.serve_forever, daemon=True).start()
    if not args.no_tag:
        ST['stage'] = 'starting the tag'
        r = subprocess.run([sys.executable, os.path.join(ROOT, 'zed', 'lsc_tag.py'), 'start', '--buf', args.buf, '--k1', str(args.k1), '--g', str(args.g),
                            '--gain', str(args.det_gain), '--src-mhz', str(args.fsrc/1e6), '--center-mhz', str(args.fsrc/1e6-12)], capture_output=True, text=True, timeout=400)
        print('tag:', (r.stdout.strip().splitlines() or ['?'])[-1][:120], flush=True)
    signal.signal(signal.SIGTERM, bye); signal.signal(signal.SIGINT, bye)
    threading.Thread(target=env_thread, daemon=True).start()
    threading.Thread(target=presenter, daemon=True).start()

    ST['stage'] = 'starting the receiver'
    radio = Radio(args.gain or 45)
    if not args.gain:                                   # put the direct LTE signal at --level dBFS rms: its peaks then stay under full scale
        for _ in range(4):
            x, _ = radio.capture(); lev = 10 * np.log10(np.mean(np.abs(x) ** 2) + 1e-20)
            g = float(np.clip(round(radio.u.get_rx_gain(0) + args.level - lev), 20, 70))
            print('LTE at %.1f dBFS with gain %.0f; gain set to %.0f' % (lev, radio.u.get_rx_gain(0), g), flush=True)
            if abs(g - radio.u.get_rx_gain(0)) < 1: break
            radio.u.set_rx_gain(g, 0); time.sleep(0.4)
    ST['gain'] = radio.u.get_rx_gain(0); ST['stage'] = 'live'
    print('B210 61.44 MS/s at %.2f MHz, gain %.0f; tag %s: %d data symbols per 5 ms = %.2f Mb/s; page on port %d' % (
        (args.fsrc - OFF) / 1e6, ST['gain'], args.buf, NSYM, MBPS, args.port), flush=True)
    pending = collections.deque(); seq = 0; tlog = time.time(); tcap = 0.0
    while True:
        while pending and pending[0].ready(): absorb(pending.popleft().get())
        dt = tcap + args.period - time.time()
        if dt > 0: time.sleep(dt)
        tcap = time.time(); x, ovf = radio.capture(); sp = spectrum(x)
        with LOCK: SPEC['db'] = sp if SPEC['db'] is None else 0.6 * SPEC['db'] + 0.4 * sp; SPEC['v'] += 1
        if len(pending) >= args.workers: continue
        with LOCK:
            ST['rail'] = ST.get('rail', 0) + int(np.count_nonzero((abs(x.real) > .9998) | (abs(x.imag) > .9998)))
            ST['samples'] = ST.get('samples', 0) + x.size
        seq += 1
        phi = float(np.angle(np.mean(np.exp(1j * np.array(PHI))))) if len(PHI) >= 3 and seq % 5 else None
        q_ref = float(np.percentile(np.array(Q0), 10)) if len(Q0) >= 20 else None
        pending.append(pool.apply_async(work, ((x, seq, phi, q_ref),)))
        if time.time() - tlog > 15:
            tlog = time.time(); s = state()
            if FEC:
                print('LDPC: %d payload bits, %d errors, %d failed words, %d lost bits incl. discarded words' %
                      (s['payload_bits'], s['payload_errs'], s['failed_words'], s['rejected_bits']), flush=True)
            if args.cancel:
                print('paired: %d bits, %d LS errors, %d after cancellation, %.2f ppm near full scale' %
                      (s['all_bits'], s['errs_before'], s['errs_all'], s['near_rail_ppm']), flush=True)
            print('captures %d used %d  bits %d errs %d BER %s recent %s  SNR %s dB  ppm %s  sync %s/s  late %s  %.1f captures/s decode %s s  rms %s peak %s  %s' % (
                s['caps'], s['used'], s['bits'], s['errs'], '%.2e' % s['ber'] if s['ber'] is not None else '-',
                '%.2e' % s['ber_recent'] if s['ber_recent'] is not None else '-', '%.1f' % s['snr'] if s['snr'] is not None else '-',
                '%.1f' % s['ppm'] if s['ppm'] is not None else '-', '%.1f' % s['sync']['rate'] if s['sync'].get('rate') is not None else '-',
                s.get('late', {}).get('rms'), s['fps'], s['dec_s'], s.get('rms'), s.get('peak'), s['why'] or ''), flush=True)
            print('   raw BER %.2e, power exclusions %d/%d captures, %d/%d symbols, LDPC retries %d recovered %d' %
                  (s['all_ber'] or 0, s['excluded'], s['caps'], ST.get('hit', 0), ST.get('syms', 0),
                   s.get('retries', 0), s.get('recovered', 0)), flush=True)


if __name__ == '__main__':
    main()
