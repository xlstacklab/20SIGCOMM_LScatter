"""Local numerical checks. Does not need a radio or any recorded IQ."""
import json
from pathlib import Path
import unittest
import numpy as np
import lsc_rx as rx
import lsc_lib as L
import lsc_fec as fec


class FrequencyTests(unittest.TestCase):
    def test_products(self):
        rng = np.random.default_rng(3417)
        y, h = rng.normal(size=(2, 32)) + 1j*rng.normal(size=(2, 32))
        refs = np.arange(0, 32, 6)
        expected = (y[:, None] * y[refs].conj()) @ h[refs]
        for phase in (0., 1.03, np.pi, -0.93):
            np.testing.assert_allclose(
                rx._ref_product(y*np.exp(1j*phase), h, refs), expected, atol=1e-11)

    def test_frequency_metric(self):
        rng = np.random.default_rng(127)
        n = L.NFFT*rx.OSU
        x = rng.normal(size=n)+1j*rng.normal(size=n)
        sl = slice(L.DATA_OFF*rx.OSU,(L.DATA_OFF+L.NDATA)*rx.OSU)
        known = x.copy()
        known[sl] = 0.
        bits = rng.choice([-1.,1.],L.NDATA)
        observation = x.copy()
        observation[sl] *= np.repeat(bits, rx.OSU)
        for symbol in (0, 4, 6):
            a = rx._freq_rhs(observation, x, known, sl, symbol)
            b = rx._freq_rhs(observation*np.exp(1.37j), x, known, sl, symbol)
            for hypothesis in (None, bits):
                np.testing.assert_allclose(a(hypothesis), b(hypothesis), atol=1e-10)

    def test_tag_buffer(self):
        root = Path(__file__).resolve().parents[1]/'zed/buffers'
        p = root/'lsc_sync_30p72Msps_ctrl_iq_int16.bin'
        meta = json.loads(p.with_suffix('.json').read_text())
        trig = meta['trig']
        windows = L.windows(trig, True)
        a, b, _ = L.bits(meta['seed'])
        _, words = fec.windows(meta['seed'])
        switch = np.fromfile(p, dtype='<i2')[::2]
        self.assertEqual(len(windows)-2, 66)
        self.assertLess(len(switch), L.HALF)
        self.assertEqual(windows[0][2], L.sym_start(7)[0])
        self.assertEqual(windows[-1][2], L.HALF+L.sym_start(4)[0])
        for kind, first, _ in windows:
            data = a if kind=='A' else b if kind=='B' else words[kind[1]]
            j = first-trig
            np.testing.assert_array_equal(switch[j:j+1200], np.where(data,3,12))
        for half in (0, L.HALF):
            start = max(0, half+L.sym_start(5)[0]-trig)
            end = half+L.sym_start(7)[0]-trig
            self.assertFalse(np.any(switch[start:end]==3))


if __name__ == '__main__':
    unittest.main()
