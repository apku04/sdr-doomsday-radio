"""python -m unittest discover -s tests

Noise squelch: the NFM demodulator's noise_db must stay at the hiss level for noise and for
wideband / off-channel bursts (ISM gadgets), and drop well below the threshold for a real
FM signal. Threshold used on the Pi: receiver.noise_squelch_db = -12.
"""
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from sdr.dsp import MODES, Demodulator  # noqa: E402

THRESH = -12.0
P = MODES["nfm"]
FS = P["fs"]


def to_raw(iq):
    """Complex baseband (as the dongle sees it, tuned offset_hz above) -> uint8 I/Q bytes."""
    u = np.empty(2 * len(iq), dtype=np.float32)
    u[0::2], u[1::2] = iq.real, iq.imag
    return np.clip(np.round(u * 127.5 + 127.5), 0, 255).astype(np.uint8).tobytes()


def signal(kind, snr_db, blocks=6, seed=1):
    rng = np.random.default_rng(seed)
    n = P["block"] * blocks
    t = np.arange(n) / FS
    noise = (rng.normal(size=n) + 1j * rng.normal(size=n)) / np.sqrt(2)
    amp = np.sqrt(10 ** (snr_db / 10) * 12e3 / FS)   # SNR in the ~12 kHz channel
    if kind == "fm":
        audio = 0.6 * np.sin(2 * np.pi * 1000 * t) + 0.4 * np.sin(2 * np.pi * 370 * t)
        s = amp * np.exp(1j * 2 * np.pi * 3000 * np.cumsum(audio) / FS)
    elif kind == "chirp":   # LoRa-like 125 kHz sweep
        f = ((t * 1000) % 1) * 125e3 - 62.5e3
        s = amp * np.exp(2j * np.pi * np.cumsum(f) / FS)
    elif kind == "fsk":     # data gadget, +-20 kHz
        bits = rng.integers(0, 2, int(n / FS * 4800) + 2)
        f = np.repeat(bits * 2 - 1, int(FS / 4800) + 1)[:n] * 20e3
        s = amp * np.exp(2j * np.pi * np.cumsum(f) / FS)
    else:
        s = 0
    iq = (s + noise) * 0.05
    iq = iq * np.exp(-2j * np.pi * P["offset_hz"] * t)   # wanted channel sits at -offset
    return to_raw(iq.astype(np.complex64))


def noise_db(raw):
    dm = Demodulator("nfm")
    vals = []
    for i in range(0, len(raw), dm.block_bytes):
        dm.process(raw[i:i + dm.block_bytes])
        vals.append(dm.noise_db)
    return float(np.median(vals[1:]))   # skip the first block (filter warm-up)


class NoiseSquelchTest(unittest.TestCase):
    def test_noise_stays_closed(self):
        self.assertGreater(noise_db(signal("none", 0)), THRESH + 4)

    def test_fm_opens(self):
        for snr in (10, 20, 30):
            self.assertLess(noise_db(signal("fm", snr)), THRESH, f"FM at {snr} dB SNR")

    def test_gadget_bursts_stay_closed(self):
        for kind in ("chirp", "fsk"):
            for snr in (10, 30):
                self.assertGreater(noise_db(signal(kind, snr)), THRESH + 3, f"{kind} at {snr} dB")

    def test_wfm_has_no_noise_metric(self):
        dm = Demodulator("wfm")
        dm.process(bytes([128]) * dm.block_bytes)
        self.assertIsNone(dm.noise_db)


if __name__ == "__main__":
    unittest.main()
