import unittest

from crypto_radar.indicators import atr, ema, macd, rsi


class IndicatorTests(unittest.TestCase):
    def test_ema_constant(self):
        self.assertAlmostEqual(ema([10.0] * 30, 20)[-1], 10.0)

    def test_rsi_extremes(self):
        up = [100.0 + i for i in range(40)]
        down = [100.0 - i for i in range(40)]
        self.assertAlmostEqual(rsi(up, 14)[-1], 100.0)
        self.assertAlmostEqual(rsi(down, 14)[-1], 0.0)

    def test_macd_and_atr_are_finite(self):
        closes = [100.0 + i * 0.2 for i in range(80)]
        highs = [x + 0.5 for x in closes]
        lows = [x - 0.5 for x in closes]
        dif, dea, hist = macd(closes)
        self.assertEqual(len(dif), len(closes))
        self.assertEqual(len(dea), len(closes))
        self.assertEqual(len(hist), len(closes))
        self.assertTrue(all(abs(x) < 1000 for x in hist))
        a = atr(highs, lows, closes, 14)
        self.assertGreater(a[-1], 0)
        self.assertTrue(all(x > 0 for x in a))

    def test_fibonacci_retracement_roundtrip(self):
        low, high = 100.0, 200.0
        up = high - (high - low) * 0.618
        down = low + (high - low) * 0.618
        self.assertAlmostEqual(up, 138.2)
        self.assertAlmostEqual(down, 161.8)


if __name__ == "__main__":
    unittest.main()

