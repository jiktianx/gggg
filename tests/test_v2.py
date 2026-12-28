import unittest

from crypto_radar.v2 import (
    M, V2_NAMES, V2_RULES, V2_THRESHOLD, V2_WEIGHTS, V2Bar,
    chain_stage, evaluate_tianci_v2, integer_order_levels,
)
from tests.test_strategy import synthetic_frames


def bar(minute, o, h, l, c, v=1.0):
    return V2Bar(minute * M, o, h, l, c, v)


class TianciV2Tests(unittest.TestCase):
    def test_v2_baseline_constants(self):
        self.assertEqual(sum(V2_WEIGHTS.values()), 100)
        self.assertEqual(V2_THRESHOLD, 75)
        self.assertEqual(list(V2_WEIGHTS.values()), [25, 20, 15, 15, 10, 10, 5])
        self.assertEqual(V2_NAMES, ("回踩确认多", "深度回调多", "反弹受阻空", "高位诱多空"))
        self.assertEqual(V2_RULES["ETH"], {"sl": 12.0, "tp1": 20.0, "tp2": 25.0, "tick": 0.01})
        self.assertEqual(V2_RULES["BTC"], {"sl": 350.0, "tp1": 600.0, "tp2": 750.0, "tick": 0.1})

    def test_stage_zero_waits_for_sweep(self):
        stage, msg, ext, events = chain_stage(
            {"15m": [bar(15, 100, 102, 100.5, 101)], "5m": [bar(15, 100, 101, 100, 100.5)]},
            1, 100.0, 1.0, 0,
        )
        self.assertEqual((stage, ext), (0, None))
        self.assertIn("等扫", msg)

    def test_episode_extreme_covers_every_pre_reclaim_bar(self):
        # Audit counterexample: two adverse 15M bars before reclaim. The true
        # sweep low is 89, not the second bar's 94. Stop safety must use 89.
        recent = [bar(15, 99.5, 100.5, 89, 99), bar(30, 99.5, 101, 94, 101)]
        stage, msg, ext, events = chain_stage(
            {"15m": recent, "5m": [bar(30, 101, 101, 101, 101)]}, 1, 100.0, 1.0, 0,
        )
        self.assertEqual(ext, 89)
        self.assertEqual(stage, 2)
        self.assertEqual(events["sweep_time"], 15 * M)
        self.assertEqual(events["reclaim_time"], 30 * M)

    def test_later_touch_cannot_reset_used_first_retest(self):
        # First valid retest was 5M t=20. Later 15M t=30 only touches 99.5,
        # still above first sweep extreme 99. It must NOT create a new stage-3.
        recent = [bar(15, 99.5, 101, 99, 101), bar(30, 101, 103, 99.5, 102)]
        b5 = [
            bar(20, 100.3, 101.2, 100.1, 100.8),
            bar(25, 100.8, 102, 100.7, 101.8),
            bar(30, 101.8, 102.5, 101, 102.2),
        ]
        stage, msg, ext, events = chain_stage({"15m": recent, "5m": b5}, 1, 100.0, 1.0, 0)
        self.assertEqual(ext, 99)
        self.assertEqual(stage, 2)
        self.assertEqual(msg, "首个复测已过，不追")
        self.assertEqual(events["retest_time"], 20 * M)

    def test_fresh_first_retest_is_stage_three(self):
        recent = [bar(30, 99.5, 101, 99.2, 101), bar(45, 101, 102, 100.5, 101.5)]
        b5 = [
            bar(35, 101, 102, 101.2, 101.5),
            bar(40, 101.5, 102, 101.3, 101.8),
            bar(45, 100.6, 101.8, 100.2, 101.4),
        ]
        stage, msg, ext, events = chain_stage({"15m": recent, "5m": b5}, 1, 100.0, 1.0, 0)
        self.assertEqual(stage, 3)
        self.assertEqual(ext, 99.2)
        self.assertEqual(events["retest_time"], 45 * M)
        self.assertIn("复测通过", msg)

    def test_v2_review_refuses_insufficient_or_misaligned_data(self):
        frames = synthetic_frames()
        result = evaluate_tianci_v2(
            symbol="ETHUSDT", base="ETH", frames=frames, funding_rate=0.0001,
            as_of_ms=frames["5m"][-1].close_time + 1, provider="okx",
        )
        self.assertFalse(result["valid"])
        self.assertFalse(result["qualified"])
        self.assertTrue(result["errors"])
        self.assertIn("观望", result["conclusion"])

    def test_v2_does_not_reuse_radar_score_or_apply_to_altcoins(self):
        self.assertEqual(sum(V2_WEIGHTS.values()), 100)
        self.assertNotIn("历史转折点与针头位置", V2_WEIGHTS)
        frames = synthetic_frames()
        result = evaluate_tianci_v2(
            symbol="SOLUSDT", base="SOL", frames=frames, funding_rate=None,
        )
        self.assertFalse(result["valid"])
        self.assertIn("不适用", result["conclusion"])

    def test_integer_order_levels_round_directionally_and_merge_duplicates(self):
        raw = {
            1: [(48120.87, "15m"), (47650.0, "1h"), (47650.4, "4h"), (50222.5, "15m")],
            -1: [(48412.9, "15m"), (48500.0, "1h"), (1538.3, "15m")],
        }
        snapped = integer_order_levels(raw)
        self.assertEqual(
            snapped[1],
            [(48120.0, "15m"), (47650.0, "1h"), (50222.0, "15m")],
        )
        self.assertEqual(
            snapped[-1],
            [(48413.0, "15m"), (48500.0, "1h"), (1539.0, "15m")],
        )


if __name__ == "__main__":
    unittest.main()
