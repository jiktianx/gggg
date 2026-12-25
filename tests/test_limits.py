import unittest

from crypto_radar.exchange import DEFAULT_LIMITS, fetch_symbol_frames, normalize_timeframe_limits
from crypto_radar.models import Candle


class LimitTests(unittest.TestCase):
    def test_defaults_are_per_timeframe(self):
        self.assertEqual(normalize_timeframe_limits(), {"4h": 100, "1h": 150, "15m": 200, "5m": 250})
        self.assertEqual(DEFAULT_LIMITS, {"4h": 100, "1h": 150, "15m": 200, "5m": 250})

    def test_dict_override_and_legacy_scalar(self):
        custom = normalize_timeframe_limits({"4h": 80, "1h": 160, "15m": 210, "5m": 260})
        self.assertEqual(custom, {"4h": 80, "1h": 160, "15m": 210, "5m": 260})
        self.assertEqual(normalize_timeframe_limits(100), {"4h": 100, "1h": 100, "15m": 100, "5m": 100})

    def test_fetch_requests_and_retains_each_limit(self):
        calls = []
        class FakeClient:
            def klines(self, symbol, interval, limit=100, end_time=None):
                calls.append((interval, limit))
                return [
                    Candle(i, 1, 1, 1, 1, 1, i, 1, 1, 1, 1)
                    for i in range(limit)
                ]

        frames = fetch_symbol_frames(FakeClient(), "TESTUSDT", now_ms=1000)
        self.assertEqual(calls, [("4h", 100), ("1h", 150), ("15m", 200), ("5m", 250)])
        self.assertEqual({tf: len(bars) for tf, bars in frames.items()}, {"4h": 100, "1h": 150, "15m": 200, "5m": 250})


if __name__ == "__main__":
    unittest.main()
