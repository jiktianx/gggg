import unittest
from unittest.mock import patch

from crypto_radar import analysis as analysis_module
from crypto_radar.analysis import analyze_symbol
from crypto_radar.report import SCORE_MAX, best_order_message, render_markdown
from tests.test_strategy import synthetic_frames


class DirectionGateTests(unittest.TestCase):
    def test_countertrend_high_score_cannot_be_selected_or_pushed(self):
        frames = synthetic_frames()
        original_score = analysis_module.score_plan

        def artificial_high_short(plan, *args, **kwargs):
            parts = original_score(plan, *args, **kwargs)
            return {k: SCORE_MAX[k] for k in parts} if plan.side == "short" else parts

        with patch.object(analysis_module, "score_plan", side_effect=artificial_high_short):
            a = analyze_symbol(
                "TESTUSDT", "TEST", frames, float(frames["5m"][-1].close), 0.01,
                10_000_000, 0.0,
            )
        # This reproduces the old failure mode: the inverse-4H short has a
        # perfect artificial 100 score, higher than every aligned long.
        shorts = [p for p in a.plans if p.side == "short"]
        self.assertTrue(shorts)
        self.assertTrue(all(p.score == 100 and p.countertrend for p in shorts))
        self.assertTrue(all(not p.gate_passed for p in shorts))
        self.assertEqual(a.watch.side, "long")
        self.assertTrue(a.watch.gate_passed)
        self.assertTrue(a.watch.trend_aligned)
        self.assertLess(a.watch.score, 100)
        self.assertNotIn("逆4小时趋势硬否决", a.watch.gate_reasons)

    def test_vetoed_display_candidate_message_contains_no_trade_levels(self):
        frames = synthetic_frames()
        a = analyze_symbol("TESTUSDT", "TEST", frames, float(frames["5m"][-1].close), 0.01, 10_000_000, 0.0)
        a.watch.gate_passed = False
        a.watch.countertrend = True
        a.watch.trend_aligned = False
        a.watch.gate_reasons = ["逆4小时趋势硬否决"]
        a.score_status = "观望·无顺势有效候选"
        msg = best_order_message(a, {"now_cst": "test"}, "TESTUSDT 专单")
        self.assertIn("硬否决", msg)
        self.assertIn("本轮观望", msg)
        self.assertIn("不提供入场价、止损止盈或仓位建议", msg)
        self.assertNotIn("单点入场", msg)
        self.assertNotIn("模型分", msg)
        md = render_markdown(a, {"now_cst": "test", "now_utc": "test"}, [a])
        self.assertIn("雷达本轮无顺势有效候选：观望", md)
        self.assertIn("硬否决·仅供复盘，不推送", md)
        self.assertIn("不进入Telegram观察单推送", md)


if __name__ == "__main__":
    unittest.main()
