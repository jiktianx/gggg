import unittest

from crypto_radar.analysis import analyze_symbol
from crypto_radar.models import Candle
from crypto_radar.price_action import analyze_price_action, classify_bar
from crypto_radar.report import best_order_message, render_markdown
from tests.test_strategy import synthetic_frames


def candle(o, h, l, c):
    return Candle(0, o, h, l, c, 10, 1000, 100, 1, 5, 50)


class PriceActionTests(unittest.TestCase):
    def test_latest_bar_classification_uses_closed_candle_shape(self):
        rejection = classify_bar(candle(99, 102, 95, 101.5), candle(101, 102, 98, 99), atr=1.0)
        self.assertIn("看涨拒绝K（长下影）", rejection["tags"])
        self.assertIn("看涨吞没", rejection["tags"])
        strong = classify_bar(candle(100, 110, 99.8, 109.5), atr=1.0)
        self.assertIn("强趋势K", strong["tags"])
        inside = classify_bar(candle(100.5, 101.5, 99.5, 100.8), candle(100, 102, 99, 101), atr=1.0)
        self.assertIn("内包K", inside["tags"])

    def test_price_action_is_attached_but_does_not_change_score_or_push_format(self):
        frames = synthetic_frames()
        price = float(frames["5m"][-1].close)
        a = analyze_symbol("TESTUSDT", "TEST", frames, price, 0.01, 10_000_000, 0.0)
        self.assertEqual(set(a.price_action["timeframes"]), {"4h", "1h", "15m", "5m"})
        self.assertFalse(a.price_action["affects_score_or_push"])
        msg = best_order_message(a, {"now_cst": "2026-12-27 01:03:26 UTC+8"}, "BTCUSDT 专单")
        self.assertIn("【BTCUSDT 专单｜仅研究，不构成交易建议】", msg)
        self.assertIn("单点入场", msg)
        self.assertIn("止损", msg)
        self.assertIn("止盈", msg)
        self.assertIn("EasiCoin该币单仓最大杠杆", msg)
        self.assertIn("止损预计亏损", msg)
        self.assertIn("当前操作：观望等待确认。数据时间：", msg)
        self.assertNotIn("裸K价格行为", msg)
        md = render_markdown(a, {"now_cst": "test", "now_utc": "test"}, [a])
        self.assertIn("裸K价格行为读数（研究观察；本轮不改分数/闸门/推送）", md)
        self.assertIn("回调阶段", md)

    def test_pa_layer_does_not_mutate_legacy_best_plan(self):
        frames = synthetic_frames()
        a = analyze_symbol("TESTUSDT", "TEST", frames, float(frames["5m"][-1].close), 0.01, 10_000_000, 0.0)
        self.assertEqual(a.watch.kind, "深度回调多")
        self.assertEqual(a.score_total, 31)
        self.assertIn("latest_closed_candle", a.price_action["timeframes"]["15m"])
        self.assertIn("pullback", a.price_action["timeframes"]["1h"])


if __name__ == "__main__":
    unittest.main()
