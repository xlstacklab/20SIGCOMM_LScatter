"""Optional high-rate LDPC for an LScatter timing window.

Each 1,200-bit window carries 1,056 payload bits plus 144 parity bits.
The tag buffer is encoded once, in advance. No extra slots, clock changes
or coding operations on the ZedBoard. The decoder takes soft inputs only.
"""
import functools
import random
import numpy as np

N, M = 1200, 144
K = N - M


@functools.lru_cache(maxsize=1)
def code():
    # Three checks per variable, 25 variables per check. Reject repeated
    # check pairs to avoid 4-cycles. Fixed design, independent of payload.
    rng = random.Random(1056)
    for _ in range(100):
        used = [set() for i in range(M)]
        H = np.zeros((M, N), np.uint8)
        deg = [0] * M
        for j in range(N):
            rows = []
            avail = [r for r in range(M) if deg[r] < 25]
            for i in range(3):
                if not avail:
                    break
                lo = min(deg[r] for r in avail)
                r = rng.choice([r for r in avail if deg[r] == lo])
                rows.append(r)
                avail = [s for s in avail if s != r and s not in used[r]]
            if len(rows) < 3:
                break
            for r in rows:
                H[r, j] = 1
                deg[r] += 1
                used[r].update(rows)
        if H.sum() != 3*N:
            continue
        R = H.copy()
        pivots = []
        for j in range(N-1, -1, -1):
            k = len(pivots)
            ix = np.flatnonzero(R[k:, j])
            if not ix.size:
                continue
            a = k + ix[0]
            R[[k,a]] = R[[a,k]]
            v = R[:,j].copy()
            v[k] = 0
            R ^= v[:,None] * R[k]
            pivots.append(j)
            if len(pivots) == M:
                break
        if len(pivots) == M:
            info = np.setdiff1d(np.arange(N), pivots)
            return np.nonzero(H)[1].reshape(M,25), info, np.array(pivots), R[:,info]
    raise RuntimeError('LDPC matrix generation failed')


def encode(payload):
    checks, info, parity, generator = code()
    src = np.asarray(payload, dtype=np.uint8)
    if src.shape[-1] != K:
        raise ValueError('an LDPC payload must contain 1056 bits')
    bits = np.zeros((*src.shape[:-1], N), np.uint8)
    bits[..., info] = src
    bits[..., parity] = (src @ generator.T) & 1
    return bits


@functools.lru_cache(maxsize=4)
def windows(seed):
    """Payload and on-air words for the repeatable bench test."""
    import lsc_lib as L
    payload = L.bits(seed)[2][:, :K].copy()
    return payload, encode(payload)


def build_buffer(protect_sync=False):
    import json
    from pathlib import Path
    import lsc_lib as L
    root = Path(__file__).resolve().parent / 'zed' / 'buffers'
    meta = json.loads((root / 'lsc_30p72Msps_ctrl_iq_int16.json').read_text())
    if protect_sync:
        # Centre the observed -8.43 to +14.33 us trigger range. Advancing
        # playback by 96 ticks (3.125 us) also gives SSS a trailing guard.
        meta['trig'] += 96
    trig = meta['trig']
    u = L.plan(trig, meta['seed'], protect_sync)
    payload, words = windows(meta['seed'])
    for kind, first, _ in L.windows(trig, protect_sync)[1:-1]:
        start = first - trig
        u[start:start+N] = words[kind[1]]
    iq = L.pack(u)
    if protect_sync:
        meta.update(samples=iq.size//2, units=u.size, ms=1000*u.size/L.FS, protect_sync=True)
        for sf in (0,5):
            left = sf*L.SF+L.sym_start(5)[0]-trig
            right = sf*L.SF+L.sym_start(7)[0]-trig
            assert not u[max(0,left):right].any()
    assert iq.size // 2 == meta['samples'] and not np.any(words[:,code()[0]].sum(axis=2) % 2)
    meta.update(name='lsc_sync' if protect_sync else 'lsc_ldpc', fec='ldpc1200', payload_bits=K * meta['data_symbols'],
                payload_mbps=meta['mbps'] * K / N)
    path = root / (meta['name'] + '_30p72Msps_ctrl_iq_int16.bin')
    iq.tofile(path)
    path.with_suffix('.json').write_text(json.dumps(meta, indent=2) + '\n')
    print(meta)


def decode(llr, iterations=20, feedback=None):
    """Sum-product decoding. Optionally expose the most consistent soft signs.

    Feedback uses only the received likelihoods and parity constraints.
    Failed checks still return the original systematic decisions for BER.
    """
    checks, info, _, _ = code()
    channel = np.clip(np.asarray(llr, float), -20, 20)
    prior = channel[checks]
    raw = (channel < 0).astype(np.uint8)
    best = M + 1
    for _ in range(iterations):
        t = np.tanh(np.clip(prior, -24, 24) / 2)
        # Bound both the denominator and the argument of atanh.
        t = np.where(abs(t) < 1e-12, 1e-12, t)
        update = 2 * np.arctanh(np.clip(t.prod(axis=1)[:,None] / t, -.99999999, .99999999))
        posterior = channel + np.bincount(checks.ravel(), update.ravel(), minlength=N)
        bits = (posterior < 0).astype(np.uint8)
        failed = np.count_nonzero(bits[checks].sum(axis=1) & 1)
        if not failed:
            return bits[info], True
        if feedback is not None and failed < best:
            best = failed
            feedback[:] = np.tanh(0.5*posterior)
        prior = posterior[checks] - update
    return raw[info], False


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--protect-sync', action='store_true')
    build_buffer(parser.parse_args().protect_sync)
