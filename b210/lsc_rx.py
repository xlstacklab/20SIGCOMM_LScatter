"""LScatter receiver: reads the tag bits out of one wideband capture that holds both the LTE downlink (the receiver
treats it as known, as the paper's UE does after decoding it) and the tag's copy 30.72 MHz above it.

  cap     complex samples at fs, centred fc_cap; LTE at f_src, copy at f_src + 30.72 MHz
  1. two streams at the capture rate: xs = the LTE signal at baseband, zc = the copy at baseband
  2. preambles: correlate zc * conj(xs) with preamble A and B -> where each tag buffer sits (modulation offset, paper
     3.3.2) and how fast the tag clock runs against the LTE clock
  3. phase: the units that carry no data are phase 0; per OFDM symbol they give the copy's phase (the paper's phase
     offset, 3.3.1; here it also turns with the tag clock's offset)
  4. reference: a short FIR on xs (least squares on the known units) models the path through the tag; a second FIR on
     conj(xs) removes the receiver's own image of the strong LTE signal, which falls on the copy
  5. each unit: correlate the copy with the reference over that unit; the sign is the bit
"""
import numpy as np
from scipy import signal

import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import lsc_lib as L  # noqa: E402


_CAPBAND = (-18.5e6, 11e6)                          # part of the capture kept as the copy stream, around the copy's centre


def streams(cap, fs, f_src_off):
    """LTE and copy at baseband. f_src_off = f_src - fc_cap (Hz)."""
    n = np.arange(cap.size)
    f_cpy = f_src_off + L.FS
    hs = signal.firwin(129, 9.6e6, window=('kaiser', 8.0), fs=fs).astype(np.float32)
    # copy: keep -18.5 .. +11 MHz around its centre. A band that is symmetric about the copy's centre would reach past
    # the capture's upper edge and fold in what sits at its lower edge (2026-12-11: Wi-Fi channel 6 and the lower
    # sideband of the tag's data, both far stronger than the copy).
    # Lower edge -18.5 MHz, not lower: 1 MHz further down the filter lets in the LTE signal's own skirt (11.5 MHz from its
    # carrier), which is stronger than the copy (simulation: fit on the known units 7 dB instead of 34 dB).
    lo, hi = _CAPBAND
    hc = signal.firwin(129, (hi - lo) / 2, window=('kaiser', 8.0), fs=fs)
    hc = (hc * np.exp(2j * np.pi * ((hi + lo) / 2) / fs * (np.arange(129) - 64))).astype(np.complex64)
    xs = signal.fftconvolve(cap * np.exp(-2j * np.pi * f_src_off / fs * n).astype(np.complex64), hs, 'same')
    zc = signal.fftconvolve(cap * np.exp(-2j * np.pi * f_cpy / fs * n).astype(np.complex64), hc, 'same')
    return xs.astype(np.complex64), zc.astype(np.complex64)


def _corr(r, p, spu):
    """|correlation| of r with the +-1 pattern p held spu samples per unit (spu may be fractional)."""
    m = int(round(p.size * spu))
    pat = (1.0 - 2.0 * p[np.minimum((np.arange(m) / spu).astype(int), p.size - 1)]).astype(np.float32)
    return signal.fftconvolve(r, pat[::-1], 'valid')


def _peaks(c, min_dist, n_max, rel=0.5):
    a = np.abs(c); out = []
    thr = rel * a.max()
    a = a.copy()
    while len(out) < n_max:
        i = int(a.argmax())
        if a[i] < thr: break
        out.append(i); a[max(0, i - min_dist):i + min_dist] = 0
    return sorted(out)


def _frac(a, i):
    """Sub-sample peak position by a parabola through three points."""
    if i <= 0 or i >= a.size - 1: return float(i)
    y0, y1, y2 = a[i - 1], a[i], a[i + 1]
    d = y0 - 2 * y1 + y2
    return i + (0.5 * (y0 - y2) / d if d != 0 else 0.0)


def _integ(R, s0, s1):
    """Integral of the sample sequence whose running sum is R (R[k] = sum of the first k samples) from s0 to s1."""
    def at(s):
        k = np.floor(s).astype(np.int64); f = s - k
        k = np.clip(k, 0, R.size - 2)
        return R[k] + f * (R[k + 1] - R[k])
    return at(s1) - at(s0)


def sf_starts(xs, fs, nid2=0):
    """Capture positions (samples, fractional) where subframe 0 or 5 of the LTE signal starts: from the PSS, which is
    the last symbol of the first slot of those subframes."""
    spu = fs / L.FS; m = np.arange(62); root = (25, 29, 34)[nid2]
    zc = np.where(m < 31, np.exp(-1j * np.pi * root * m * (m + 1) / 63), np.exp(-1j * np.pi * root * (m + 1) * (m + 2) / 63))
    n = int(round(L.NFFT * spu)); F = np.zeros(n, complex); F[np.r_[n - 31:n, 1:32]] = zc
    pss = np.fft.ifft(F).astype(np.complex64)
    c = np.abs(signal.fftconvolve(xs, np.conj(pss[::-1]), 'valid'))
    half = int(L.HALF * spu)
    pk = _peaks(c, half // 2, xs.size // half + 2, rel=0.6)
    s6, cp = L.sym_start(6)
    return [_frac(c, i) - (s6 + cp) * spu for i in pk]


OSU = 8                                              # model samples per unit
HIT = 1.5                                            # a symbol counts as hit when its unexplained part is this many times the usual one
_Q = np.r_[np.ones(4), -np.ones(4)] * np.exp(-2j * np.pi * np.arange(8) / 8)   # one switch cycle, seen at the copy's baseband
_KAPPA = _Q.mean()                                   # its share at the copy's centre (|.| = 0.653, about 2/pi)
_MARG = 96                                           # known units kept on each side of the data units
_BAND = (-18e6, 9.5e6, 3e6)                          # part of the copy used, around its centre: clear of the LTE signal below
                                                     # and of the capture's edge above; transition width


def _band_acf():
    W = OSU * L.FS; lo, hi, tr = _BAND
    n = int(np.ceil((60 - 8) / (14.36 * tr / W))) | 1
    h = signal.firwin(n, (hi - lo) / 2, window=('kaiser', 5.65), fs=W)
    hB = h * np.exp(2j * np.pi * ((hi + lo) / 2) / W * (np.arange(n) - n // 2))
    return np.correlate(hB, hB, 'full'), n - 1       # R[k] at index k + (n - 1)


_R, _RC = _band_acf()


def set_band(lo, hi, tr=3e6):
    """Use another part of the copy (Hz around its centre): for a capture centred on the copy, where the LTE signal
    sits at the capture's edge and nothing limits the upper side."""
    global _BAND, _CAPBAND, _R, _RC
    _BAND = (lo, hi, tr); _CAPBAND = (lo - 0.5e6, hi + 1.5e6)
    _R, _RC = _band_acf()


def _tag_grid(sig, pos0, step, n, pad=48, UP=16):
    """sig (capture rate) at the positions pos0 + (j + 0.5) step, j < n: band-limited interpolation."""
    from scipy import fft as sfft
    k0 = int(np.floor(pos0)) - pad
    m = sfft.next_fast_len(int(np.ceil(n * step)) + 2 * pad + 2)
    if k0 < 0 or k0 + m > sig.size: return None
    S = sfft.fft(sig[k0:k0 + m]); Su = np.zeros(m * UP, np.complex128); hf = m // 2
    Su[:hf] = S[:hf]; Su[-(m - hf):] = S[hf:]
    up = sfft.ifft(Su) * UP
    t = (pos0 - k0 + (np.arange(n) + 0.5) * step) * UP
    i = np.floor(t).astype(np.int64); f = t - i
    return up[i] * (1 - f) + up[i + 1] * f


def _ref_product(y, pilot, r):
    """Compute sum_r (Y_k conj(Y_r)) pilot_r without a dense outer product."""
    return y * np.vdot(y[r], pilot[r])


def _freq_rhs(Y, Z, known, sl, symbol):
    """Equations 6-7, with a bank of references and a relaxed binary solve.

    Both factors of each observation are from the reflected band. The
    measured LTE waveform enters only the forward model Z. For an estimate
    h_r of the model reference, fit Y_k Y_r* to (A b + known)_k h_r*.
    Normalize the common gain using measured energy, project onto h and
    update h once from the first joint decision. This is an alternating
    approximation, not exhaustive binary minimization.
    """
    from scipy.fft import fft, ifft
    y = fft(Y)
    K = fft(known)
    bins = np.r_[-600:0, 1:601]
    # Normal CP, PCI 0, port 0. Symbols without CRS use the whole active
    # grid as model references. They are not assumed to carry known pilots.
    l = symbol % 7
    refs = bins[0::6] if l == 0 else bins[3::6] if l == 4 else bins
    # The matched filter includes the measured sideband beyond 1200 LTE
    # tones. The corresponding normal matrix is banded in tag timing units.
    impulse = np.zeros(Y.size, complex)
    impulse[np.arange(-_RC, _RC+1)] = _R
    weight = fft(impulse).real
    def rhs(candidate=None):
        if candidate is None:
            h = K
        else:
            model = known.copy()
            model[sl] = Z[sl] * np.repeat(candidate, OSU)
            h = fft(model)
        # The initial model has no payload. Use the known guard waveform
        # across all active bins before specializing to CRS positions.
        r = bins if candidate is None else refs
        prod = _ref_product(y, h, r)
        gain = abs(np.vdot(y[r], h[r]))
        if gain < 1e-20:
            raise ValueError('No usable reference energy')
        matched = ifft(weight * (prod / gain - K))
        return (Z[sl].conj()*matched[sl]).reshape(L.NDATA, OSU).sum(1).real
    return rhs


def _ls_symbol(xr, zi, pos, step, rr, lam, eps=0.0, uref=437.0, cancel=False, fft_window=None, retry=None):
    """Least squares over the 1200 data units of one symbol (direct-path time-domain approximation).
    pos = capture position of the first data unit, step = capture samples per model sample.
    Model: zi = band{ rr xr m / kappa }, m = the switch waveform (known +1 outside the data units).
    Returns the 1200 soft values (about +1 for phase 0, -1 for phase pi), or None at the capture's edge.
    With cancel=True also return the original LS decisions for a paired error count."""
    N = L.NDATA; M = _MARG; n = (N + 2 * M) * OSU
    if fft_window is not None:
        start, symbol = fft_window
        # Snap the useful LTE interval to the nearest tag unit (<= Ts/2).
        M = int(round((pos-start)/(OSU*step)))
        # A payload near an edge is still valid. Keep one filter half-width
        # of context and move the FFT minimally if a timing tail requires it.
        # The reference and observation always use the identical interval.
        margin = (_RC + OSU-1)//OSU
        M = max(margin, min(M, L.NFFT-N-margin))
        n = L.NFFT * OSU
        rr = 1.0  # no direct-path phase correction in the frequency solver
    p0 = pos - M * OSU * step
    X = _tag_grid(xr, p0, step, n); Y = _tag_grid(zi, p0, step, n)
    if X is None or Y is None: return None
    ramp = np.exp(-2j * np.pi * eps * ((np.arange(n) + 0.5) / OSU - M - uref))     # tag clock offset: the copy turns by -2 pi eps per unit;
    Z = (X * (rr / _KAPPA)) * ramp * np.tile(_Q, n // OSU)
    known = Z.copy(); known[M * OSU:(M + N) * OSU] = 0
    Zd = Z[M * OSU:(M + N) * OSU]
    if fft_window is not None:
        rhs = _freq_rhs(Y, Z, known, slice(M*OSU, (M+N)*OSU), symbol)
        c = rhs()
    else:
        Yf = signal.fftconvolve(Y - known, _R, 'same')
        c = (np.conj(Zd) * Yf[M * OSU:(M + N) * OSU]).reshape(N, OSU).sum(1).real
    D = _RC // OSU + 1
    G = np.zeros((D + 1, N))
    Zc = np.conj(Zd); T = Zd.size
    for j in range(-(OSU - 1), _RC + 1):
        rj = _R[_RC - j]                                # R[-j]
        if j >= 0: P = Zc[:T - j] * Zd[j:] * rj; t0 = 0
        else: P = Zc[-j:] * Zd[:T + j] * rj; t0 = -j
        Pm = np.zeros(T); Pm[t0:t0 + P.size] = P.real
        Pm = Pm.reshape(N, OSU)
        d0, r = divmod(j, OSU)
        if d0 >= 0: G[d0] += Pm[:, :OSU - r].sum(1)
        if r and d0 + 1 >= 0 and d0 + 1 <= D: G[d0 + 1] += Pm[:, OSU - r:].sum(1)
    G[0] += lam
    from scipy.linalg import solveh_banded
    soft = solveh_banded(G, c, lower=True)
    if fft_window is not None:
        c = rhs(np.where(soft < 0, -1., 1.))
        soft = solveh_banded(G, c, lower=True)
    if not cancel:
        return soft
    # Finite receiver bandwidth mixes adjacent timing units. The two allowed
    # rotations give coefficients +1 and -1. Subtract the neighbours' estimated
    # contribution from each matched filter output in one parallel pass.
    # Keep the diagonal separate so a unit never cancels its own observation.
    from scipy.linalg.blas import dsbmv
    decisions = np.where(soft < 0, -1., 1.)
    diag = G[0].copy()
    G[0] = 0.
    interference = dsbmv(D, 1., np.asfortranarray(G), decisions, lower=1)
    residual = c - interference
    if retry is not None:
        # G now has zero diagonal. A retry changes only the neighbours,
        # never the measured value of the bit being decoded.
        def retry_llr(signs):
            other = dsbmv(D, 1., np.asfortranarray(G), signs, lower=1)
            return 2 * (c - other) / max(lam, 1e-30)
        retry.append(retry_llr)
    # Temper the likelihood because the cancelled neighbours are estimates.
    return residual / np.maximum(diag, 1e-30), decisions, 2 * residual / max(lam, 1e-30)


def decode(cap, fs, f_src_off, trig, seed=L.SEED, eq_taps=7, want_view=False, shift=0.0, ls=True, syms=None, phi=None, max_bufs=None, fit_rows=400000, xs_ext=None, q_ref=None, cancel=False, fec=False, profile=None, measure_only=False, protect_sync=False, frequency=False, use_feedback=True):
    """Returns a dict: per tag buffer found, its position, clock offset, bit errors; totals; optional view data."""
    spu = fs / L.FS
    xs, zc = streams(cap, fs, f_src_off)
    if xs_ext is not None: xs = xs_ext                   # the LTE signal known in advance, aligned to this capture
    pa, pb, data = L.bits(seed)
    if fec:
        if not (ls and cancel):
            raise ValueError('LDPC requires soft output from cancellation')
        import lsc_fec
        payload, data = lsc_fec.windows(seed)
    win = L.windows(trig, protect_sync)
    uA = win[0][1]; uB = win[-1][1]                      # first data unit of each preamble, from subframe 0
    r0 = zc * np.conj(xs)
    cA = _corr(r0, pa, spu); cB = _corr(r0, pb, spu)
    half = int(L.HALF * spu)
    nmax = cap.size // half + 2
    iA = _peaks(cA, half // 2, nmax); iB = _peaks(cB, half // 2, nmax)
    aA = np.abs(cA); aB = np.abs(cB)
    out = dict(bufs=[], bits=0, errs=0, fs=fs, errs_before=0,
               payload_bits=0, payload_errs=0, failed_words=0, rejected_bits=0,
               retries=0, recovered=0)
    sf0 = np.array(sf_starts(xs, fs)); out['sf_starts'] = sf0
    gap = (uB - uA) * spu
    pairs = []
    for i in iA:
        j = [k for k in iB if abs(k - i - gap) < 300 * spu]
        if j: pairs.append((_frac(aA, i) + shift, _frac(aB, j[0]) + shift))
    if not pairs:
        out['why'] = 'no preamble pair (A peaks %d, B peaks %d)' % (len(iA), len(iB)); return out
    if max_bufs: pairs = pairs[:max_bufs]              # the live page decodes one buffer per capture

    Rsum = None
    # ---- pass 1: per symbol phase from the units that carry no data, with the plain product
    def unit_pos(sA, sB, u):
        return sA + (u - uA) * (sB - sA) / (uB - uA)

    def sym_tables(sA, sB):
        rows = []
        for kind, first, s0 in win:
            c = first - s0 - L.DATA_OFF                    # cyclic prefix
            end = s0 + c + L.NFFT
            rows.append((kind, first, s0, end))
        return rows

    X = np.concatenate([[0], np.cumsum(r0)])
    plan_all = []
    for sA, sB in pairs:
        rows = sym_tables(sA, sB); ph = []
        for kind, first, s0, end in rows:
            a = _integ(X, unit_pos(sA, sB, s0 + 8), unit_pos(sA, sB, first - 8)) + \
                _integ(X, unit_pos(sA, sB, first + L.NDATA + 8), unit_pos(sA, sB, end - 8))
            ph.append(a)
        plan_all.append((sA, sB, rows, np.array(ph)))

    # ---- reference FIR (least squares on the units without data) and the image FIR
    K = eq_taps; h = K // 2
    idx = []; rot = []
    for sA, sB, rows, ph in plan_all:
        for (kind, first, s0, end), a in zip(rows, ph):
            for u0, u1 in ((s0 + 8, first - 8), (first + L.NDATA + 8, end - 8)):
                k = np.arange(int(np.ceil(unit_pos(sA, sB, u0))), int(unit_pos(sA, sB, u1)))
                k = k[(k > K) & (k < cap.size - K)]
                idx.append(k); rot.append(np.full(k.size, a / (abs(a) + 1e-30)))
    idx = np.concatenate(idx); rot = np.concatenate(rot).astype(np.complex64)
    if idx.size > fit_rows:
        sel = np.random.default_rng(0).choice(idx.size, fit_rows, replace=False); idx = idx[sel]; rot = rot[sel]
    A = np.empty((idx.size, 2 * K), np.complex64)
    for t in range(K):
        A[:, t] = rot * xs[idx - (t - h)]
        A[:, K + t] = np.conj(xs[idx - (t - h)])
    y = zc[idx]
    coef = np.linalg.lstsq(A, y, rcond=None)[0]
    w, v = coef[:K], coef[K:]
    res = y - A @ coef
    snr_known = float(10 * np.log10(np.mean(np.abs(A[:, :K] @ w) ** 2) / (np.mean(np.abs(res) ** 2) + 1e-30)))
    kern = np.zeros(K, np.complex64); kern[:] = w                       # xr[s] = sum_t w[t] xs[s - (t - h)]
    xr = signal.fftconvolve(xs, kern, 'full')[h:h + xs.size]
    zi = zc - signal.fftconvolve(np.conj(xs), v.astype(np.complex64), 'full')[h:h + xs.size]
    r1 = zi * np.conj(xr)
    X1 = np.concatenate([[0], np.cumsum(r1)])
    P1 = np.concatenate([[0], np.cumsum(np.abs(xr) ** 2)])

    views = []
    noise_w = float(np.mean(np.abs(res) ** 2)) * (OSU * L.FS) / 37e6          # noise per model sample, if it were white
    UREF = 437.0                                        # centroid of the no-data units of a symbol, in units after the first data unit
    tau = 2 * np.pi

    def sym_meas(sA, sB, kind, first, s0, end):
        ref = _integ(X1, unit_pos(sA, sB, s0 + 8), unit_pos(sA, sB, first - 8)) + \
              _integ(X1, unit_pos(sA, sB, first + L.NDATA + 8), unit_pos(sA, sB, end - 8))
        rr = ref / (abs(ref) + 1e-30)
        step = (sB - sA) / (uB - uA)                    # capture samples per tag unit
        pref = unit_pos(sA, sB, first + UREF)
        psi = np.angle(rr) + tau * pref / spu           # the copy's phase carries the unit boundaries' position: one turn per unit
        return rr, step, psi

    # Screen a whole tag packet before slicing any data. Compare like LTE
    # symbol positions across captures: pilot, sync and idle power differ.
    if profile is not None or measure_only:
        if len(plan_all) != 1:
            raise ValueError('packet filtering requires max_bufs=1')
        sA0, sB0, rows0, _ = plan_all[0]
        power = []
        for kind, first, s0, end in rows0:
            rr, _, _ = sym_meas(sA0, sB0, kind, first, s0, end)
            idx = np.concatenate([np.arange(int(np.ceil(unit_pos(sA0,sB0,u))), int(unit_pos(sA0,sB0,v)))
                                  for u,v in ((s0+8,first-8),(first+L.NDATA+8,end-8))])
            idx = idx[(idx >= 0) & (idx < len(zi))]
            if idx.size < 100:
                out['why'] = 'incomplete reference'
                return out
            power.append(float(np.mean(abs(zi[idx]-rr*xr[idx])**2)))
        out['power'] = np.asarray(power)
        if measure_only:
            return out
        ratio = out['power'] / np.maximum(profile, 1e-30)
        # A single +6 dB burst, or sustained excess for three consecutive
        # OFDM symbols (~214 us), rejects the packet. No bit decisions used.
        if ratio.max() > 4 or np.any(np.convolve((ratio > HIT).astype(int), np.ones(3), 'valid') >= 3):
            out.update(interfered=True, why='interference on reference units')
            return out

    # ---- the constant between phase and unit position (the channel's phase): from the first preamble, by trying positions
    out['phi'] = phi
    if ls and phi is None:
        sA, sB, rows, ph = plan_all[0]
        kind, first, s0, end = rows[0]
        rr, step, psi = sym_meas(sA, sB, kind, first, s0, end)
        exp = 1.0 - 2.0 * pa
        cand = np.arange(-1.0, 1.0001, 0.1) * spu / 2; met = []
        for dlt in cand:
            soft = _ls_symbol(xr, zi, unit_pos(sA, sB, first) + dlt, step / OSU, rr, noise_w, step / spu - 1, UREF)
            met.append(-1.0 if soft is None else float(np.mean(exp * np.clip(soft, -2, 2))))
        k = int(np.argmax(met)); dbest = cand[k]
        if 0 < k < len(cand) - 1:
            y0, y1, y2 = met[k - 1], met[k], met[k + 1]; dd = y0 - 2 * y1 + y2
            if dd < 0: dbest += 0.5 * (y0 - y2) / dd * (cand[1] - cand[0])
        phi = float(np.mod(psi - tau * dbest / spu, tau)); out['phi'] = phi; out['phi_metric'] = float(max(met))

    for bi, (sA, sB, rows, ph) in enumerate(plan_all):
        ppm = ((sB - sA) / gap - 1.0) * 1e6
        b = dict(sA=sA, sB=sB, ppm=ppm, errs=0, bits=0, pre_errs=0, sym_errs=[], dpos=[], sym_q=[], q_all=[], v0=len(views))
        tag_sf = sA - uA * spu                           # where the tag believes its subframe 0/5 started
        b['late_units'] = float((tag_sf - sf0[np.argmin(np.abs(sf0 - tag_sf))]) / spu) if sf0.size else None
        for kind, first, s0, end in rows:
            rr, step, psi = sym_meas(sA, sB, kind, first, s0, end)
            exp = pa if kind == 'A' else pb if kind == 'B' else data[kind[1]]
            # the power the reference leaves unexplained on this symbol's units without data: receiver noise gives
            # every symbol the same value; another transmitter on the band raises it (see HIT)
            kk = np.concatenate([np.arange(int(np.ceil(unit_pos(sA, sB, u0))), int(unit_pos(sA, sB, u1)))
                                 for u0, u1 in ((s0 + 8, first - 8), (first + L.NDATA + 8, end - 8))])
            kk = kk[(kk > 0) & (kk < zi.size)]
            q = float(np.mean(np.abs(zi[kk] - rr * xr[kk]) ** 2)) if kk.size > 100 else float('nan')
            b['q_all'].append(q)
            if ls:
                if not (syms is None or kind in ('A', 'B') or kind[1] in syms): continue
                dlt = -spu * (np.mod(phi - psi + np.pi, tau) - np.pi) / tau      # position correction, within half a unit
                refine = cancel and kind not in ('A', 'B')
                fft_window = None
                if frequency and kind not in ('A', 'B'):
                    if not sf0.size:
                        continue
                    sf = sf0[np.argmin(abs(sf0-tag_sf))]
                    symbol = np.searchsorted(L.SYM_IN_SLOT, s0 % L.SLOT)
                    fft_window = (sf + (first-L.DATA_OFF)*spu, symbol)
                retry = [] if use_feedback and frequency and refine and fec else None
                soft = _ls_symbol(xr, zi, unit_pos(sA, sB, first) + dlt, step / OSU, rr, noise_w, step / spu - 1, UREF, cancel=refine, fft_window=fft_window, retry=retry)
                if soft is None: continue
                if refine:
                    soft, first_pass, llr = soft
                    if fec:
                        feedback = np.empty(L.NDATA) if retry else None
                        decoded, valid = lsc_fec.decode(llr, feedback=feedback)
                        if not valid and retry:
                            out['retries'] += 1
                            candidate, valid = lsc_fec.decode(retry[0](feedback))
                            if valid:
                                out['recovered'] += 1
                                decoded = candidate
                        errors = int(np.count_nonzero(decoded != payload[kind[1]]))
                        out['payload_bits'] += decoded.size
                        out['payload_errs'] += errors
                        out['failed_words'] += int(not valid)
                        out['rejected_bits'] += decoded.size if not valid else errors
                b['dpos'].append(float(dlt))
            else:
                u = first + np.arange(L.NDATA + 1)
                sp = unit_pos(sA, sB, u.astype(np.float64))
                soft = (_integ(X1, sp[:-1], sp[1:]) * np.conj(rr)).real / (_integ(P1, sp[:-1], sp[1:]).real + 1e-30)
            got = (soft < 0).astype(np.uint8)
            e = int(np.count_nonzero(got != exp))
            if kind in ('A', 'B'): b['pre_errs'] += e
            else:
                out['errs_before'] += int(np.count_nonzero((first_pass < 0) != exp)) if ls and cancel else e
                b['errs'] += e; b['bits'] += L.NDATA; b['sym_errs'].append(e); b['sym_q'].append(q)
                if want_view:
                    views.append(dict(exp=exp.copy(), got=got, soft=np.asarray(soft, np.float32), sym=kind[1]))
        out['bufs'].append(b); out['bits'] += b['bits']; out['errs'] += b['errs']
    # Legacy per-symbol power gate, disabled when the packet profile is used.
    # Excess residual power alone cannot identify the cause or transmitter.
    qa = np.array([q for b in out['bufs'] for q in b['q_all'] if q == q])
    q0 = float(np.percentile(qa, 30)) if qa.size else float('nan'); out['q0'] = q0         # this capture's usual value
    if q_ref is not None: q0 = q_ref                    # the receiver's own noise, from many captures (a capture can be hit as a whole)
    out['bits_all'] = out['bits']; out['errs_all'] = out['errs']; out['bits'] = 0; out['errs'] = 0; out['syms_hit'] = 0; out['syms'] = 0
    for b in out['bufs']:
        b['sym_hit'] = [bool(profile is None and q > HIT * q0) for q in b['sym_q']]
        b['bits_all'] = b['bits']; b['errs_all'] = b['errs']
        b['errs'] = int(sum(e for e, h in zip(b['sym_errs'], b['sym_hit']) if not h)); b['bits'] = L.NDATA * (len(b['sym_hit']) - sum(b['sym_hit']))
        out['bits'] += b['bits']; out['errs'] += b['errs']; out['syms'] += len(b['sym_hit']); out['syms_hit'] += sum(b['sym_hit'])
        if want_view:
            for vw, h in zip(views[b['v0']:], b['sym_hit']): vw['hit'] = h
    out['snr_known_db'] = snr_known
    out['w'] = w; out['v'] = v
    out['image_db'] = float(10 * np.log10(np.sum(np.abs(v) ** 2) / (np.sum(np.abs(w) ** 2) + 1e-30)))
    out['pow_src_db'] = float(10 * np.log10(np.mean(np.abs(xs) ** 2) + 1e-30))
    out['pow_cpy_db'] = float(10 * np.log10(np.mean(np.abs(zc) ** 2) + 1e-30))
    if want_view: out['view'] = views[0] if views else None; out['views'] = views
    return out
