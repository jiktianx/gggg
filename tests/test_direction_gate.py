import copy
import unittest
from unittest.mock import patch

from crypto_radar import analysis as analysis_module
from crypto_radar.analysis import _apply_hard_gates, analyze_symbol
from crypto_radar.models import Level
from crypto_radar.report import SCORE_MAX, best_order_message, render_markdown
from tests.test_strategy import synthetic_frames


class DirectionGateTests(unittest.TestCase):
    def test_tp_inside_overhead_supply_and_too_close_entry_are_vetoed(self):
        frames = synthetic_frames()
        price = float(frames["5m"][-1].close)
        a = analyze_symbol("TESTUSDT", "TEST", frames, price, 0.01, 10_000_000, 0.0)
        p = copy.deepcopy(next(x for x in a.plans if x.side == "long"))
        p.countertrend = False
        p.trend_aligned = True
        p.gate_passed = True
        p.gate_reasons = []
        p.stop = p.entry - 1.0
        p.stop_distance = 1.0
        p.tp1 = p.entry + 1.5
        p.tp1_distance = 1.5
        obstacle = Level(price=p.entry + 0.6, side="above", weight=7.5, touches=8, high_sources=["15m"])
        _apply_hard_gates([p], a.timeframes, [obstacle], price, 0.01, a.timeframes["5m"].atr)
        self.assertFalse(p.structural_target_ok)
        self.assertFalse(p.gate_passed)
        self.assertEqual(p.blocking_levels[0]["price"], p.entry + 0.6)
        self.assertTrue(any("TP1前存在反向结构位" in x for x in p.gate_reasons))
        # Spot only 0.05 USDT from entry versus 1.0 USDT stop = 0.05R chase.
        p2 = copy.deepcopy(a.watch)
        p2.gate_passed = True
        p2.gate_reasons = []
        p2.entry = price - 0.05
        p2.stop_distance = 1.0
        p2.tp1 = p2.entry + 1.5
        p2.tp1_distance = 1.5
        _apply_hard_gates([p2], a.timeframes, [], price, 0.01, a.timeframes["5m"].atr)
        self.assertFalse(p2.gate_passed)
        self.assertTrue(any("追单位置" in x for x in p2.gate_reasons))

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
        self.assertTrue(a.watch.trend_aligned)
        # The synthetic uptrend has no fresh sweep/reclaim/retest, so it must
        # ALSO fail the new V2 timing gate rather than being pushed.
        self.assertFalse(a.watch.gate_passed)
        self.assertTrue(any("V2硬时序未通过" in r for r in a.watch.gate_reasons))
        self.assertFalse(any("逆4小时趋势硬否决" in r for r in a.watch.gate_reasons))
        self.assertLess(a.watch.score, 100)
        self.assertNotIn("逆4小时趋势硬否决", a.watch.gate_reasons)

    def test_vetoed_display_candidate_keeps_full_format_with_warning(self):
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
        self.assertIn("不是入场指令", msg)
        self.assertIn("单点入场", msg)
        self.assertIn("模型分", msg)
        self.assertIn("止损", msg)
        self.assertIn("盈亏比", msg)
        self.assertIn("不挂单、不入场", msg)
        md = render_markdown(a, {"now_cst": "test", "now_utc": "test"}, [a])
        self.assertIn("雷达本轮无顺势有效候选：观望", md)
        self.assertIn("硬否决·仅供复盘，不推送", md)
        self.assertIn("不进入Telegram观察单推送", md)


if __name__ == "__main__":
    unittest.main()
