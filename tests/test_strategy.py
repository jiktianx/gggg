import math
import unittest

from crypto_radar.analysis import (
    TFS,
    _detect_123,
    analyze_symbol,
    analyze_timeframe,
    fmt_price,
    label_timeframes,
    order_price_step,
    round_to_tick,
)
from crypto_radar.models import Candle
from crypto_radar.report import best_order_message


def mirrored_frames(frames):
    """Price-mirror candles to obtain a deterministic downtrend for 123-top."""
    pivot = 300.0
    out = {}
    for tf, bars in frames.items():
        out[tf] = [
            Candle(
                open_time=b.open_time, open=pivot - b.open, high=pivot - b.low,
                low=pivot - b.high, close=pivot - b.close, volume=b.volume,
                close_time=b.close_time, quote_volume=b.quote_volume, trades=b.trades,
                taker_buy_base=b.taker_buy_base, taker_buy_quote=b.taker_buy_quote,
            ) for b in bars
        ]
    return out


def synthetic_frames(symbol_price=100.0, vol=0.006):
    """Deterministic oscillating uptrend; no network and no future data."""
    frames = {}
    step_minutes = {"4h": 240, "1h": 60, "15m": 15, "5m": 1}
    for tf in TFS:
        bars = []
        step_ms = step_minutes[tf] * 60_000
        for i in range(100):
            # A gentle upward drift with cycles so pivot detection has swings.
            base = symbol_price * (1.0 + 0.002 * i + vol * math.sin(i / 4.5))
            o = base
            c = base * (1.0 + 0.0008)
            h = max(o, c) * 1.003
            l = min(o, c) * 0.997
            qv = 1_000_000.0 + 30_000.0 * i
            bars.append(
                Candle(
                    open_time=1_700_000_000_000 + i * step_ms,
                    open=o,
                    high=h,
                    low=l,
                    close=c,
                    volume=1000.0 + i,
                    close_time=1_700_000_000_000 + i * step_ms + step_ms - 1,
                    quote_volume=qv,
                    trades=100 + i,
                    taker_buy_base=(1000.0 + i) * (0.52 if i % 3 else 0.48),
                    taker_buy_quote=qv * (0.52 if i % 3 else 0.48),
                )
            )
        frames[tf] = bars
    return frames


class StrategyTests(unittest.TestCase):
    def test_rounding(self):
        self.assertEqual(round_to_tick(62.125, 0.01), 62.13)
        self.assertEqual(round_to_tick(62.125, 0.01, "down"), 62.12)
        self.assertEqual(round_to_tick(62.125, 0.01, "up"), 62.13)
        self.assertEqual(fmt_price(62.1, 0.01), "62.10")

    def test_plans_follow_coin_leverage_risk_band(self):
        frames = synthetic_frames()
        a = analyze_symbol(
            symbol="TESTUSDT",
            base="TEST",
            frames=frames,
            price=float(frames["5m"][-1].close),
            tick=0.01,
            quote_volume=10_000_000,
            price_change_pct=0.0,
            min_volume=1_000_000,
        )
        self.assertEqual(len(a.plans), 4)
        self.assertEqual([p.order_no for p in a.plans], [1, 2, 3, 4])
        self.assertTrue(a.eligible)
        self.assertIsNotNone(a.watch)
        self.assertEqual(a.leverage, 200.0)
        self.assertEqual(a.min_loss_pct, 120.0)
        self.assertEqual(a.max_loss_pct, 200.0)
        self.assertEqual(a.account_equity_usdt, 10_000.0)
        self.assertEqual(a.margin_per_trade_usdt, 100.0)
        self.assertAlmostEqual(a.min_price_stop_pct, 0.6)
        self.assertAlmostEqual(a.max_price_stop_pct, 1.0)
        for p in a.plans:
            self.assertGreater(p.stop_distance, 0)
            self.assertGreater(p.tp1_distance, p.stop_distance)
            self.assertGreaterEqual(p.rr1, 1.5 - 1e-9)
            self.assertLess(p.rr1, 1.51)
            self.assertGreaterEqual(p.stop_pct, a.min_price_stop_pct - 1e-7)
            self.assertLessEqual(p.stop_pct, a.max_price_stop_pct + 1e-9)
            self.assertGreaterEqual(p.stop_pct * a.leverage, 120.0 - 1e-7)
            self.assertLessEqual(p.stop_pct * a.leverage, a.max_loss_pct + 1e-7)
            self.assertFalse(hasattr(p, "tp2"))
            # directional geometry
            if p.side == "long":
                self.assertLess(p.stop, p.entry)
                self.assertGreater(p.tp1, p.entry)
            else:
                self.assertGreater(p.stop, p.entry)
                self.assertLess(p.tp1, p.entry)
        self.assertEqual(a.score_total, sum(a.score_parts.values()))
        self.assertTrue(0 <= a.score_total <= 100)
        expected_weights = {
            "历史转折点与针头位置": 25, "流动性清扫与诱多诱空": 20,
            "4小时及1小时趋势结构": 15, "ICT订单块与FVG缺口": 15,
            "成交量与MACD动能": 10, "道氏理论及K线形态": 10, "斐波那契辅助验证": 5,
        }
        self.assertEqual(set(a.score_parts), set(expected_weights))
        for key, maximum in expected_weights.items():
            self.assertTrue(0 <= a.score_parts[key] <= maximum)
        self.assertIn("sweep_score", a.watch.evidence)
        self.assertIn("fvg_score", a.watch.evidence)
        self.assertIn("funding_alignment", a.watch.evidence)
        pos = a.position_for(a.watch)
        self.assertEqual(pos["margin_per_trade_usdt"], 100.0)
        self.assertEqual(pos["notional_usdt"], 20_000.0)
        self.assertGreater(pos["quantity"], 0)
        self.assertLess(pos["stop_loss_usdt"], 200.0 + 0.01)
        self.assertGreaterEqual(pos["stop_loss_usdt"], 120.0 - 0.01)
        self.assertAlmostEqual(pos["take_profit_usdt"], pos["stop_loss_usdt"] * 1.5, delta=0.02)
        self.assertAlmostEqual(pos["account_loss_pct"], pos["stop_loss_usdt"] / 100.0, delta=0.001)

    def test_max_loss_cap_compresses_volatile_coin(self):
        frames = synthetic_frames(vol=0.25)
        a = analyze_symbol(
            "VOLATILEUSDT", "VOLATILE", frames,
            float(frames["5m"][-1].close), 0.01, 10_000_000, 0.0,
        )
        self.assertTrue(any(p.risk_cap_applied for p in a.plans))
        for p in a.plans:
            self.assertGreaterEqual(p.stop_pct, 0.6 - 1e-7)
            self.assertLessEqual(p.stop_pct, 1.0 + 1e-9)
            self.assertLessEqual(p.stop_pct * a.leverage, 200.0 + 1e-7)
            self.assertGreaterEqual(p.rr1, 1.5 - 1e-9)

    def test_btc_eth_order_levels_are_whole_usdt_while_altcoins_keep_tick(self):
        self.assertEqual(order_price_step("BTC", 0.1), 1.0)
        self.assertEqual(order_price_step("ETH", 0.01), 1.0)
        self.assertEqual(order_price_step("RIVER", 0.0001), 0.0001)
        frames = synthetic_frames()
        price = float(frames["5m"][-1].close)
        for symbol, base, tick in (("BTCUSDT", "BTC", 0.1), ("ETHUSDT", "ETH", 0.01)):
            a = analyze_symbol(symbol, base, frames, price, tick, 10_000_000, 0.0)
            self.assertEqual(a.order_step, 1.0)
            for p in a.plans:
                self.assertEqual(p.entry, float(round(p.entry)))
                self.assertEqual(p.stop, float(round(p.stop)))
                self.assertEqual(p.tp1, float(round(p.tp1)))
                self.assertEqual(p.invalidation_price, float(round(p.invalidation_price)))
            msg = best_order_message(a, {"now_cst": "test"})
            self.assertNotRegex(msg, r"单点入场 \d+\.\d+｜")
            self.assertRegex(msg, r"单点入场 \d+｜止损 \d+（")
            self.assertRegex(msg, r"止盈 \d+（")
        alt = analyze_symbol("RIVERUSDT", "RIVER", frames, price, 0.0001, 10_000_000, 0.0)
        self.assertEqual(alt.order_step, 0.0001)

    def test_low_volatility_stop_is_widened_to_120_percent_margin_floor(self):
        frames = synthetic_frames(vol=0.001)
        a = analyze_symbol(
            "CAPUSDT", "CAP", frames,
            float(frames["5m"][-1].close), 0.01, 10_000_000, 0.0,
            leverage=75.0, leverage_source="EasiCoin test",
        )
        self.assertTrue(any(p.risk_floor_applied for p in a.plans))
        for p in a.plans:
            self.assertGreaterEqual(p.stop_pct * a.leverage, 120.0 - 1e-7)
            self.assertLessEqual(p.stop_pct * a.leverage, 200.0 + 1e-7)
            self.assertGreaterEqual(p.rr1, 1.5 - 1e-9)

    def test_different_easicoin_leverage_changes_price_band(self):
        frames = synthetic_frames(vol=0.05)
        a = analyze_symbol(
            "INJUSDT", "INJ", frames,
            float(frames["5m"][-1].close), 0.01, 10_000_000, 0.0,
            leverage=75.0, leverage_source="EasiCoin test", min_loss_pct=120.0, max_loss_pct=200.0,
        )
        self.assertEqual(a.leverage, 75.0)
        self.assertAlmostEqual(a.min_price_stop_pct, 1.6)
        self.assertAlmostEqual(a.max_price_stop_pct, 200.0 / 75.0)
        for p in a.plans:
            self.assertGreaterEqual(p.stop_pct, 1.6 - 1e-7)
            self.assertLessEqual(p.stop_pct, 200.0 / 75.0 + 1e-7)
            self.assertGreaterEqual(p.stop_pct * 75.0, 120.0 - 1e-7)
            self.assertLessEqual(p.stop_pct * 75.0, 200.0 + 1e-7)
            self.assertGreaterEqual(p.rr1, 1.5 - 1e-9)

    def test_full_dict_is_json_serializable(self):
        import json

        frames = synthetic_frames()
        a = analyze_symbol("TESTUSDT", "TEST", frames, float(frames["5m"][-1].close), 0.01, 10_000_000, 0.0)
        json.dumps(a.full_dict(), ensure_ascii=False)
        self.assertTrue(a.compact_dict()["best_order"])

    def test_123_bullish_reversal_is_detected_and_scored(self):
        frames = synthetic_frames(vol=0.25)
        states = {tf: analyze_timeframe(tf, frames[tf]) for tf in TFS}
        patterns = _detect_123(states)
        bullish = [p for p in patterns if p["direction"] == "long"]
        self.assertTrue(any(p["status"] == "confirmed" for p in bullish))
        self.assertIn("123底反转·confirmed", max(
            (p for p in analyze_symbol("TESTUSDT", "TEST", frames, float(frames["5m"][-1].close), 0.01, 10_000_000, 0.0).plans
             if p.side == "long"), key=lambda p: p.score).evidence["patterns"])

    def test_123_bearish_reversal_is_detected_on_mirrored_market(self):
        frames = mirrored_frames(synthetic_frames(vol=0.25))
        states = {tf: analyze_timeframe(tf, frames[tf]) for tf in TFS}
        patterns = _detect_123(states)
        bearish = [p for p in patterns if p["direction"] == "short"]
        self.assertTrue(any(p["status"] == "confirmed" for p in bearish))
        for p in bearish:
            self.assertLessEqual(p["p3"], p["p1"] + max(0.06 * states[p["tf"]].atr, p["p1"] * 0.0008))

    def test_report_not_rendered_empty(self):
        # Smoke check that labels and scores are populated for all timeframes.
        frames = synthetic_frames()
        states = {tf: analyze_timeframe(tf, frames[tf]) for tf in TFS}
        label_timeframes(states)
        for tf in TFS:
            self.assertTrue(states[tf].label)
            self.assertTrue(states[tf].structure_text)
            self.assertTrue(-1.0 <= states[tf].bias <= 1.0)


if __name__ == "__main__":
    unittest.main()
