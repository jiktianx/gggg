import unittest

from crypto_radar.exchange import DEFAULT_LIMITS, OKXFutures, fetch_symbol_frames, normalize_timeframe_limits
from crypto_radar.models import Candle


class LimitTests(unittest.TestCase):
    def test_defaults_are_per_timeframe(self):
        self.assertEqual(normalize_timeframe_limits(), {"4h": 150, "1h": 200, "15m": 250, "5m": 300})
        self.assertEqual(DEFAULT_LIMITS, {"4h": 150, "1h": 200, "15m": 250, "5m": 300})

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
        self.assertEqual(calls, [("4h", 150), ("1h", 200), ("15m", 250), ("5m", 300)])
        self.assertEqual({tf: len(bars) for tf, bars in frames.items()}, {"4h": 150, "1h": 200, "15m": 250, "5m": 300})

    def test_okx_paginates_to_get_300_closed_bars_when_current_bar_is_in_first_page(self):
        client = object.__new__(OKXFutures)
        client._symbol_to_inst = {"TESTUSDT": "TEST-USDT-SWAP"}
        step = 5 * 60_000
        latest_open = (1_800_000_000_000 // step) * step
        seq = [latest_open - i * step for i in range(0, 310)]
        def row(ts, confirmed="1"):
            return [str(ts), "100", "101", "99", "100.5", "12", "12", "1200", confirmed]
        calls = []
        def fake_get(path, params, **kwargs):
            calls.append(dict(params))
            assert path == "/market/candles"
            if "after" not in params:
                # One unfinished current bar + 299 confirmed = full first page.
                return [row(seq[0], "0")] + [row(t) for t in seq[1:300]]
            pivot = int(params["after"])
            return [row(t) for t in seq if t < pivot][:params["limit"]]
        client._get = fake_get
        bars = client.klines("TESTUSDT", "5m", limit=300)
        self.assertEqual(len(bars), 300)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["limit"], 300)
        self.assertEqual(calls[1]["after"], str(seq[299]))
        self.assertEqual(bars[-1].open_time, seq[1])
        self.assertEqual(bars[0].open_time, seq[300])
        self.assertEqual([b.open_time for b in bars], sorted(b.open_time for b in bars))


if __name__ == "__main__":
    unittest.main()
