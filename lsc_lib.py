"""LScatter reproduction: what the tag sends and how the receiver reads it (shared by the buffer generator, the
simulation and the B210 receiver).

LTE, 20 MHz: basic timing unit Ts = 1/30.72 MHz. A subframe is 30720 units = 14 OFDM symbols (cyclic prefix 160 units
for the first symbol of a slot, 144 for the others, then 2048 useful units).

Tag (paper sections 3.2.2-3.2.3): the switch toggles at 30.72 MHz, one square-wave cycle per timing unit; the phase of
that cycle (0 or pi) is one tag bit. Per OFDM symbol 1200 units carry data, the same number as the LTE subcarriers;
they sit in the middle of the useful part (424 units after the cyclic prefix), and every other unit is phase 0.

The protected plan has a 5 ms period. Preamble A follows PSS, then
66 payload windows and preamble B precede the next SSS. All window
indices use the beginning of subframe 0 or 5 as their origin.
"""
import numpy as np

FS = 30.72e6
NFFT, CP0, CP = 2048, 160, 144
SLOT, SF, HALF = 15360, 30720, 153600
SYM_IN_SLOT = np.array([0, 2208, 4400, 6592, 8784, 10976, 13168])
NDATA = 1200
DATA_OFF = 424                      # units between the end of the cyclic prefix and the first data unit
SEED = 2020


def sym_start(l):
    """Start of symbol l (0..13) in units from the start of its subframe, and its cyclic prefix length."""
    return (l // 7) * SLOT + int(SYM_IN_SLOT[l % 7]), (CP0 if l % 7 == 0 else CP)


GAP = 1536                          # units (50 us) of idle before the next trigger: with 32 us idle one trigger in five came during the buffer and was lost
MAXSYM = 70


def windows(trig, protect_sync=False):
    """[(kind, first data unit counted from the start of subframe 0, symbol start)] in time order.
    kind: 'A', 'B' = preambles, ('D', k) = data symbol number k."""
    w = []
    if protect_sync:
        # Start after both sync symbols. Finish B in symbol 4 before
        # the next SSS. Never modulate either sync symbol, even as training.
        for i in range(7, 75):
            sf, l = divmod(i, 14)
            s, c = sym_start(l)
            w.append((sf * SF + s + c + DATA_OFF, sf * SF + s))
        if w[0][0] < trig + 32 or w[-1][0] + NDATA + 128 >= trig + HALF:
            raise ValueError("sync-safe buffer does not fit trigger interval")
    for sf in range(0 if protect_sync else 11):
        for l in range(14):
            s, c = sym_start(l); first = sf * SF + s + c + DATA_OFF
            if first >= trig + 32 and first + NDATA <= trig + HALF - GAP: w.append((first, sf * SF + s))
    out = [('A',) + w[0]]
    out += [(('D', k),) + x for k, x in enumerate(w[1:-1])]
    out.append(('B',) + w[-1])
    return out


def bits(seed=SEED):
    """(preamble A, preamble B, data[MAXSYM, 1200]) as 0/1 arrays. 1 = phase pi. A plan uses the first rows of data."""
    r = np.random.default_rng(seed)
    pa = r.integers(0, 2, NDATA).astype(np.uint8); pb = r.integers(0, 2, NDATA).astype(np.uint8)
    d = r.integers(0, 2, (MAXSYM, NDATA)).astype(np.uint8)
    return pa, pb, d


def plan(trig, seed=SEED, protect_sync=False):
    """The tag buffer as one value per unit: 0 = phase 0, 1 = phase pi. Index 0 = the trigger (t = trig).
    Ends 64 units after the last window."""
    pa, pb, d = bits(seed)
    win = windows(trig, protect_sync)
    u = np.zeros(win[-1][1] + NDATA + 64 - trig, np.uint8)
    for kind, first, _ in win:
        b = pa if kind == 'A' else pb if kind == 'B' else d[kind[1]]
        u[first - trig:first - trig + NDATA] = b
    return u


def pack(u):
    """Unit values -> ZedBoard buffer (int16 I, Q pairs): I[3:0] = the four switch slots of one unit, first slot in
    bit 3 (phase 0 = 1100, phase pi = 0011); Q[0] = 1 on the first samples marks the buffer start. Padded with idle
    (1111, switch held) to a multiple of 64 samples."""
    n = -(-u.size // 64) * 64
    nib = np.full(n, 15, np.int16)
    nib[:u.size] = np.where(u == 1, 3, 12)
    q = np.zeros(n, np.int16); q[:160] = 1
    iq = np.empty(2 * n, np.int16); iq[0::2] = nib; iq[1::2] = q
    return iq
