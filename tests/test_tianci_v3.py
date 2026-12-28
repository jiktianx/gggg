#!/usr/bin/env python3
"""Offline regression tests for the independent Tianci V3 audit layer.

No network, Telegram, account access, order calls or file writes are used.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

import tianci_v3 as v3  # noqa: E402

M5 = 5 * 60_000
CUT = 1_800_000_000_000 - (1_800_000_000_000 % M5)


def result(
    symbol: str = "BTCUSDT",
    base: str = "BTC",
    qualified: bool = True,
    score: int = 80,
    direction: int = 1,
    name: str = "回踩确认多",
    distance: float = 0.10,
    cut_ms: int = CUT,
    valid: bool = True,
) -> dict:
    row = {
        "name": name,
        "direction": direction,
        "side": "long" if direction == 1 else "short",
        "entry": 100.0,
        "stop": 90.0 if direction == 1 else 110.0,
        "tp1": 110.0 if direction == 1 else 90.0,
        "tp2": 115.0 if direction == 1 else 85.0,
        "ext": 95.0 if direction == 1 else 105.0,
        "score": score,
        "ok": qualified,
        "stage": 3 if qualified else 0,
        "events": {"sweep_time": 1},
        "why": [] if qualified else ["等待确认"],
        "distance_in_sl": distance,
    }
    return {
        "symbol": symbol,
        "base": base,
        "valid": valid,
        "cut_ms": cut_ms,
        "qualified": qualified,
        "selected": row if qualified else None,
        "best": row,
        "rows": [row],
        "errors": [] if valid else ["数据错误"],
    }


def bar(i: int, high: float, low: float, offset: int = 0):
    return SimpleNamespace(
        open_time=offset + i * M5,
        close_time=offset + (i + 1) * M5 - 1,
        high=max(high, low),
        low=min(high, low),
        close=(high + low) / 2.0,
    )


def long_plan(**kw) -> v3.PendingPlan:
    values = dict(
        symbol="BTCUSDT",
        base="BTC",
        name="回踩确认多",
        direction=1,
        entry=100.0,
        stop=90.0,
        tp1=110.0,
        tp2=115.0,
        sweep_extreme=95.0,
        created_at_ms=0,
        expires_at_ms=15 * 60_000,
        score=80,
    )
    values.update(kw)
    return v3.PendingPlan(**values)


def short_plan(**kw) -> v3.PendingPlan:
    values = dict(
        symbol="ETHUSDT",
        base="ETH",
        name="反弹受阻空",
        direction=-1,
        entry=100.0,
        stop=110.0,
        tp1=90.0,
        tp2=85.0,
        sweep_extreme=105.0,
        created_at_ms=0,
        expires_at_ms=15 * 60_000,
        score=80,
    )
    values.update(kw)
    return v3.PendingPlan(**values)


class TestLayerSeparation(unittest.TestCase):
    def test_v2_baseline_is_not_redefined(self):
        self.assertEqual(v3.V2_RULES["BTC"], {"sl": 350.0, "tp1": 600.0, "tp2": 750.0, "tick": 0.1})
        self.assertEqual(v3.V2_RULES["ETH"], {"sl": 12.0, "tp1": 20.0, "tp2": 25.0, "tick": 0.01})
        self.assertEqual(v3.V2_THRESHOLD, 75)
        self.assertEqual(v3.V2_RULES["BTC"]["tp1"] / v3.V2_RULES["BTC"]["sl"], 600 / 350)

    def test_plan_requires_valid_qualified_ok_true_and_stage3(self):
        self.assertIsNone(v3.plan_from_result(result(qualified=False, score=99)))
        self.assertIsNone(v3.plan_from_result(result(valid=False, qualified=True)))
        r = result(qualified=True)
        r["selected"]["ok"] = False
        self.assertIsNone(v3.plan_from_result(r))
        r = result(qualified=True)
        r["selected"]["stage"] = 2
        self.assertIsNone(v3.plan_from_result(r))
        self.assertIsNotNone(v3.plan_from_result(result()))

    def test_plan_fields_expiry_and_id_are_stable(self):
        p = v3.plan_from_result(result())
        self.assertIsNotNone(p)
        assert p is not None
        self.assertEqual(p.expires_at_ms, CUT + 15 * 60_000)
        self.assertEqual(p.sweep_extreme, 95.0)
        self.assertEqual(p.side, "long")
        self.assertEqual(len(p.plan_id), 16)
        self.assertEqual(p.plan_id, v3.plan_from_result(result()).plan_id)  # type: ignore[union-attr]
        changed = result()
        changed["selected"]["entry"] = 100.1
        self.assertNotEqual(p.plan_id, v3.plan_from_result(changed).plan_id)  # type: ignore[union-attr]

    def test_unqualified_never_becomes_alert_but_stays_observed(self):
        payload = v3.build_alert_payload([result(qualified=False, score=99)], CUT + 1_000)
        self.assertEqual(payload["action"], "WAIT")
        self.assertEqual(payload["plans"], [])
        self.assertEqual(len(payload["suppressed"]), 1)
        self.assertEqual(payload["suppressed"][0]["best_score"], 99)

    def test_unqualified_brief_stars_only_relative_highest_not_direction(self):
        r = result(qualified=False, score=31, direction=-1, name="反弹受阻空")
        alert = v3.build_alert_payload([r], CUT + 1_000)
        self.assertEqual(alert["action"], "WAIT")
        msg = v3.build_brief_message(
            {"alert_payload": alert, "freshness": alert["freshness"], "results": [r], "exchange": "okx"}
        )
        self.assertIn("严格层结论：观望", msg)
        self.assertIn("★四单中相对最高分（未过门槛，无方向含义）", msg)
        self.assertIn("多空说明：四单同时含多空候选；最高分只是本轮相对排序，不是方向判断。", msg)
        self.assertIn("★仅表示四单内相对最高分，不代表方向或通过硬门槛。", msg)
        self.assertIn("1. ★反弹受阻空", msg)
        self.assertNotIn("当前最高观察", msg)

    def test_qualified_alert_still_keeps_its_star(self):
        r = result(qualified=True)
        alert = v3.build_alert_payload([r], CUT + 1_000)
        self.assertEqual(alert["action"], "ALERT")
        msg = v3.build_alert_message(
            {"alert_payload": alert, "freshness": alert["freshness"], "results": [r], "exchange": "okx"}
        )
        self.assertIn("V2严格层通过", msg)
        self.assertIn("★当前最高观察", msg)

    def test_global_unique_and_qualified_only(self):
        a = result("BTCUSDT", "BTC", True, 80, distance=0.20)
        b = result("ETHUSDT", "ETH", True, 90, direction=-1, name="反弹受阻空", distance=0.10)
        c = result("BTCUSDT", "BTC", False, 100)
        payload = v3.build_alert_payload([a, b, c], CUT + 10_000)
        self.assertEqual(payload["action"], "ALERT")
        self.assertEqual(len(payload["plans"]), 1)
        self.assertEqual(payload["plans"][0]["symbol"], "ETHUSDT")
        self.assertEqual(payload["plans"][0]["direction"], -1)
        self.assertEqual(payload["suppressed_other_qualified"][0]["symbol"], "BTCUSDT")
        self.assertEqual(len(payload["suppressed"]), 1)

    def test_tie_break_uses_smallest_distance_to_entry(self):
        far = result("BTCUSDT", "BTC", True, 80, distance=0.30)
        near = result("ETHUSDT", "ETH", True, 80, distance=0.08)
        payload = v3.build_alert_payload([far, near], CUT + 1_000)
        self.assertEqual(payload["action"], "ALERT")
        self.assertEqual(payload["plans"][0]["symbol"], "ETHUSDT")

    def test_stale_qualified_plan_is_held_not_sent(self):
        payload = v3.build_alert_payload([result()], CUT + 150_001)
        self.assertEqual(payload["action"], "WAIT")
        self.assertEqual(payload["plans"], [])
        self.assertEqual(len(payload["qualified_plans"]), 1)
        self.assertFalse(payload["freshness"]["ok"])
        self.assertIn("150", payload["reason"])

    def test_freshness_boundaries_and_mixed_cuts(self):
        r = result()
        self.assertTrue(v3.assess_freshness([r], CUT)["ok"])
        self.assertTrue(v3.assess_freshness([r], CUT + 150_000)["ok"])
        self.assertFalse(v3.assess_freshness([r], CUT + 150_001)["ok"])
        self.assertFalse(v3.assess_freshness([r], CUT - 1)["ok"])
        mixed = result("ETHUSDT", "ETH", cut_ms=CUT + M5)
        self.assertFalse(v3.assess_freshness([r, mixed], CUT + 1_000)["ok"])
        self.assertFalse(v3.assess_freshness([], CUT + 1_000)["ok"])

    def test_freshness_hard_retry_after_5m_boundary(self):
        f = v3.assess_freshness([result()], CUT + M5)
        self.assertFalse(f["ok"])
        self.assertTrue(f["retry_required"])
        self.assertIn("重新扫描", f["reason"])

    def test_alert_uses_selected_not_rejected_best(self):
        r = result(qualified=True)
        r["selected"]["ok"] = False
        payload = v3.build_alert_payload([r], CUT + 1_000)
        self.assertEqual(payload["action"], "WAIT")
        self.assertEqual(payload["qualified_plans"], [])

    def test_no_valid_result_reports_data_problem_not_a_signal(self):
        payload = v3.build_alert_payload([result(valid=False, qualified=False)], CUT + 1_000)
        self.assertEqual(payload["action"], "WAIT")
        self.assertIn("有效行情", payload["reason"])


class TestLifecycle(unittest.TestCase):
    def test_normal_long_and_short_pending_are_not_cancelled(self):
        long_state = v3.pending_plan_state(long_plan(), [bar(0, 101.5, 100.5)], now_ms=M5)
        self.assertEqual(long_state["status"], "WATCHING")
        short_state = v3.pending_plan_state(short_plan(), [bar(0, 99.5, 90.5)], now_ms=M5)
        self.assertEqual(short_state["status"], "WATCHING")

    def test_direction_aware_pending_invalidation(self):
        # Long: high above the below-entry stop is normal fluctuation; no cancel.
        self.assertEqual(
            v3.pending_plan_state(long_plan(), [bar(0, 109.5, 100.5)], now_ms=M5)["status"],
            "WATCHING",
        )
        # Long: TP1 is touched while price is still above the un-filled entry.
        self.assertEqual(
            v3.pending_plan_state(long_plan(), [bar(0, 110.0, 101.0)], now_ms=M5)["status"],
            "CANCELLED",
        )
        # Short: low below the above-entry stop is normal fluctuation; no cancel.
        self.assertEqual(
            v3.pending_plan_state(short_plan(), [bar(0, 99.5, 90.5)], now_ms=M5)["status"],
            "WATCHING",
        )
        # Short: TP1 is touched while price is still below the un-filled entry.
        self.assertEqual(
            v3.pending_plan_state(short_plan(), [bar(0, 99.5, 90.0)], now_ms=M5)["status"],
            "CANCELLED",
        )

    def test_retrigger_sweep_extreme_is_flagged(self):
        # A limit entry at 100 and a sweep extreme at 95 are both inside this
        # bar, so OHLC cannot say which came first.  It must be ambiguous, not
        # silently CANCELLED or filled.
        hits = v3._pending_invalidation_hits(1, 101.0, 95.0, 90.0, 110.0, 95.0)
        self.assertIn("再触扫单极值", hits)
        state = v3.pending_plan_state(long_plan(), [bar(0, 101.0, 95.0)], now_ms=M5)
        self.assertEqual(state["status"], "AMBIGUOUS")
        self.assertIn("再触扫单极值", state["reason"])

    def test_entry_then_tp1_tp2_or_stop(self):
        p = long_plan()
        entry = bar(0, 101.0, 99.5)
        self.assertEqual(v3.pending_plan_state(p, [entry], now_ms=M5)["status"], "ENTRY_TOUCHED")
        self.assertEqual(
            v3.pending_plan_state(p, [entry, bar(1, 111.0, 99.5)], now_ms=2 * M5)["status"],
            "TP1_HIT",
        )
        self.assertEqual(
            v3.pending_plan_state(p, [entry, bar(1, 116.0, 99.5)], now_ms=2 * M5)["status"],
            "TP2_HIT",
        )
        self.assertEqual(
            v3.pending_plan_state(p, [entry, bar(1, 101.0, 89.5)], now_ms=2 * M5)["status"],
            "STOPPED",
        )

    def test_short_entry_then_tp_and_stop(self):
        p = short_plan()
        entry = bar(0, 100.5, 99.5)
        self.assertEqual(v3.pending_plan_state(p, [entry], now_ms=M5)["status"], "ENTRY_TOUCHED")
        self.assertEqual(
            v3.pending_plan_state(p, [entry, bar(1, 99.5, 89.0)], now_ms=2 * M5)["status"],
            "TP1_HIT",
        )
        self.assertEqual(
            v3.pending_plan_state(p, [entry, bar(1, 99.5, 84.0)], now_ms=2 * M5)["status"],
            "TP2_HIT",
        )
        self.assertEqual(
            v3.pending_plan_state(p, [entry, bar(1, 110.5, 99.5)], now_ms=2 * M5)["status"],
            "STOPPED",
        )

    def test_same_bar_entry_and_stop_is_ambiguous(self):
        p = long_plan()
        state = v3.pending_plan_state(p, [bar(0, 101.0, 89.0)], now_ms=M5)
        self.assertEqual(state["status"], "AMBIGUOUS")
        self.assertIn("entry", state["ambiguous"])
        self.assertTrue(any("止损" in x for x in state["ambiguous"]))

    def test_same_bar_entry_and_target_is_not_reported_as_hit(self):
        # Old wrapper returned TP1_HIT here.  It must be ambiguous.
        p = long_plan()
        state = v3.pending_plan_state(p, [bar(0, 111.0, 99.5)], now_ms=M5)
        self.assertEqual(state["status"], "AMBIGUOUS")
        self.assertNotIn(state["status"], ("TP1_HIT", "TP2_HIT"))
        self.assertTrue(any("TP1" in x for x in state["ambiguous"]))

    def test_after_fill_same_bar_stop_and_tp_is_ambiguous(self):
        p = long_plan()
        state = v3.pending_plan_state(
            p, [bar(0, 101.0, 99.5), bar(1, 111.0, 89.0)], now_ms=2 * M5
        )
        self.assertEqual(state["status"], "AMBIGUOUS")
        self.assertIn("stop", state["ambiguous"])
        self.assertIn("tp1", state["ambiguous"])

    def test_expiry_and_no_lookahead(self):
        p = long_plan()
        # At the 15m boundary, a bar opening there cannot fill an expired plan.
        state = v3.pending_plan_state(p, [bar(3, 101.0, 99.5)], now_ms=16 * M5)
        self.assertEqual(state["status"], "EXPIRED")
        # A bar whose close_time is still in the future must be ignored.
        state = v3.pending_plan_state(p, [bar(0, 101.0, 99.5)], now_ms=150_000)
        self.assertEqual(state["status"], "WATCHING")


class _FundingBinance:
    def premium_index(self):
        return {
            "BTCUSDT": {"lastFundingRate": "0.0001", "time": str(CUT - 1_000)},
            "ETHUSDT": {"lastFundingRate": "-0.0002", "time": str(CUT - 20 * 60_000)},
        }


class _FundingOKX:
    _symbol_to_inst = {"BTCUSDT": "BTC-USDT-SWAP", "ETHUSDT": "ETH-USDT-SWAP"}

    def _get(self, path, params):
        if path == "/public/funding-rate" and params["instId"] == "BTC-USDT-SWAP":
            return [{"fundingRate": "0.0003", "ts": str(CUT - 1_000)}]
        return [{"fundingRate": "-0.0001", "ts": str(CUT - 20 * 60_000)}]


class TestFunding(unittest.TestCase):
    def test_fresh_binance_funding_and_stale_is_missing(self):
        values, details = v3.fetch_funding(_FundingBinance(), ["BTCUSDT", "ETHUSDT"], CUT, "binance")
        self.assertAlmostEqual(values["BTCUSDT"], 0.0001)  # type: ignore[arg-type]
        self.assertIsNone(values["ETHUSDT"])
        self.assertFalse(details["ETHUSDT"]["available"])
        self.assertIn("过期", details["ETHUSDT"]["note"])

    def test_fresh_okx_funding_is_used(self):
        values, details = v3.fetch_funding(_FundingOKX(), ["BTCUSDT", "ETHUSDT"], CUT, "okx")
        self.assertAlmostEqual(values["BTCUSDT"], 0.0003)  # type: ignore[arg-type]
        self.assertIsNone(values["ETHUSDT"])
        self.assertTrue(details["BTCUSDT"]["available"])

    def test_funding_failure_is_labelled_not_fake_zero(self):
        class Broken:
            def premium_index(self):
                raise RuntimeError("network down")

        values, details = v3.fetch_funding(Broken(), ["BTCUSDT"], CUT, "binance")
        self.assertIsNone(values["BTCUSDT"])
        self.assertFalse(details["BTCUSDT"]["available"])
        self.assertIn("premium_index失败", details["BTCUSDT"]["note"])


class _ScanClient:
    def __init__(self, now_ms: int):
        self.now_ms = now_ms

    def server_time(self):
        return self.now_ms


class TestScanIntegration(unittest.TestCase):
    def test_scan_uses_post_fetch_clock_for_freshness(self):
        r = result(cut_ms=CUT)
        with (
            patch.object(v3, "fetch_symbol_frames", return_value={"5m": []}),
            patch.object(v3, "fetch_funding", return_value=({"BTCUSDT": 0.0001}, {})),
            patch.object(v3, "evaluate_tianci_v2", return_value=r),
        ):
            p = v3.scan(
                "binance", ["BTCUSDT"], output_dir=None, client=_ScanClient(CUT + 1_000),
                clock=lambda: 0.0,
            )
        self.assertEqual(p["alert_payload"]["action"], "ALERT")
        self.assertTrue(p["freshness"]["ok"])
        self.assertEqual(p["generated_at_ms"], CUT + 1_000)

        with (
            patch.object(v3, "fetch_symbol_frames", return_value={"5m": []}),
            patch.object(v3, "fetch_funding", return_value=({"BTCUSDT": 0.0001}, {})),
            patch.object(v3, "evaluate_tianci_v2", return_value=result(cut_ms=CUT)),
        ):
            p2 = v3.scan(
                "binance", ["BTCUSDT"], output_dir=None, client=_ScanClient(CUT + 1_000),
                clock=iter([0.0, 200.0]).__next__,
            )
        self.assertEqual(p2["alert_payload"]["action"], "WAIT")
        self.assertFalse(p2["freshness"]["ok"])
        self.assertEqual(len(p2["alert_payload"]["qualified_plans"]), 1)

    def test_scan_rejects_altcoin_strict_layer(self):
        with self.assertRaises(ValueError):
            v3.scan("binance", ["SOLUSDT"], output_dir=None, client=_ScanClient(CUT))

    def test_scan_requests_integer_order_entry_rounding(self):
        r = result(cut_ms=CUT)
        with (
            patch.object(v3, "fetch_symbol_frames", return_value={"5m": []}),
            patch.object(v3, "fetch_funding", return_value=({"BTCUSDT": 0.0001}, {})),
            patch.object(v3, "evaluate_tianci_v2", return_value=r) as evaluate,
        ):
            v3.scan(
                "binance", ["BTCUSDT"], output_dir=None,
                client=_ScanClient(CUT + 1_000), clock=lambda: 0.0,
            )
        self.assertTrue(evaluate.call_args.kwargs.get("round_entries"))


class TestNotification(unittest.TestCase):
    def _payload(self, qualified: bool):
        res = result(qualified=qualified)
        alert = v3.build_alert_payload([res], CUT + 1_000)
        return {
            "generated_at_ms": CUT + 1_000,
            "exchange": "binance",
            "freshness": alert["freshness"],
            "alert_payload": alert,
            "results": [res],
        }

    def test_alert_message_and_dedupe(self):
        payload = self._payload(True)
        self.assertEqual(payload["alert_payload"]["action"], "ALERT")
        kind, message, state = v3.plan_notification(payload, {}, CUT + 1_000, 30)
        self.assertEqual(kind, "alert")
        assert message is not None
        self.assertIn("严格层通过", message)
        self.assertIn("计划ID", message)
        self.assertIn("止损", message)
        # Same cut and same plan_id: no duplicate.
        kind2, message2, _ = v3.plan_notification(payload, state, CUT + 2_000, 30)
        self.assertIsNone(kind2)
        self.assertIsNone(message2)

    def test_brief_once_per_slot_then_next_slot(self):
        payload = self._payload(False)
        kind, message, state = v3.plan_notification(payload, {}, CUT + 1_000, 30)
        self.assertEqual(kind, "brief")
        assert message is not None
        self.assertIn("天赐 V3", message)
        self.assertIn("观望", message)
        self.assertIn("BTCUSDT", message)
        kind2, message2, _ = v3.plan_notification(payload, state, CUT + 2_000, 30)
        self.assertIsNone(message2)
        # Move to the next 30-minute slot.
        kind3, message3, _ = v3.plan_notification(payload, state, CUT + 31 * 60_000, 30)
        self.assertEqual(kind3, "brief")
        self.assertIsNotNone(message3)

    def test_latest_closed_bar_observation_brief_allowed_after_150s(self):
        res = result(qualified=False)
        alert = v3.build_alert_payload([res], CUT + 240_000)
        self.assertEqual(alert["action"], "WAIT")
        payload = {
            "generated_at_ms": CUT + 240_000,
            "exchange": "binance",
            "freshness": alert["freshness"],
            "alert_payload": alert,
            "results": [res],
        }
        kind, message, _ = v3.plan_notification(
            payload, {}, CUT + 240_000, 5, brief_max_age_ms=285_000
        )
        self.assertEqual(kind, "brief")
        assert message is not None
        self.assertIn("最新5M收盘观察更新", message)
        self.assertIn("不在150秒告警时效内", message)
        # The default 150s guard is unchanged unless the caller opts in.
        kind_default, message_default, _ = v3.plan_notification(
            payload, {}, CUT + 240_000, 5
        )
        self.assertIsNone(kind_default)
        self.assertIsNone(message_default)
        # A value older than the configured brief age is still rejected.
        alert_old = v3.build_alert_payload([res], CUT + 299_000)
        payload_old = {
            "generated_at_ms": CUT + 299_000,
            "exchange": "binance",
            "freshness": alert_old["freshness"],
            "alert_payload": alert_old,
            "results": [res],
        }
        kind_old, message_old, _ = v3.plan_notification(
            payload_old, {}, CUT + 299_000, 5, brief_max_age_ms=285_000
        )
        self.assertIsNone(kind_old)
        self.assertIsNone(message_old)

    def test_relaxed_brief_age_never_turns_a_stale_plan_into_an_alert(self):
        res = result(qualified=True)
        alert = v3.build_alert_payload([res], CUT + 240_000)
        self.assertEqual(alert["action"], "WAIT")
        self.assertEqual(alert["plans"], [])
        self.assertEqual(len(alert["qualified_plans"]), 1)
        payload = {
            "generated_at_ms": CUT + 240_000,
            "exchange": "binance",
            "freshness": alert["freshness"],
            "alert_payload": alert,
            "results": [res],
        }
        kind, message, _ = v3.plan_notification(
            payload, {}, CUT + 240_000, 5, brief_max_age_ms=285_000
        )
        self.assertEqual(kind, "brief")
        assert message is not None
        self.assertIn("过期未发", message)

    def test_brief_explains_integer_entry_rounding(self):
        res = result(qualified=False)
        res["entry_rounding"] = "整数挂单口径"
        alert = v3.build_alert_payload([res], CUT + 1_000)
        msg = v3.build_brief_message(
            {"alert_payload": alert, "freshness": alert["freshness"], "results": [res], "exchange": "okx"}
        )
        self.assertIn("点位口径：入场取整数挂单", msg)

    def test_expired_qualifier_is_named_in_brief(self):
        res = result(qualified=True)
        alert = v3.build_alert_payload([res], CUT + 150_001)
        payload = {
            "generated_at_ms": CUT + 150_001,
            "exchange": "binance",
            "freshness": alert["freshness"],
            "alert_payload": alert,
            "results": [res],
        }
        kind, message, _ = v3.plan_notification(payload, {}, CUT + 150_001, 30)
        self.assertEqual(kind, "brief")
        assert message is not None
        self.assertIn("过期未发", message)

    def test_brief_crossing_slot_boundary_respects_min_gap(self):
        payload = self._payload(False)
        near_boundary = CUT + 15 * 60_000 - 1_000
        kind, message, state = v3.plan_notification(payload, {}, near_boundary, 15)
        self.assertEqual(kind, "brief")
        self.assertIsNotNone(message)
        after_boundary = CUT + 15 * 60_000 + 1_000
        kind2, message2, _ = v3.plan_notification(payload, state, after_boundary, 15)
        self.assertIsNone(kind2)
        self.assertIsNone(message2)
        # A full report interval after the last send is allowed again.
        kind3, message3, _ = v3.plan_notification(
            payload, state, near_boundary + 15 * 60_000, 15
        )
        self.assertEqual(kind3, "brief")
        self.assertIsNotNone(message3)

    def test_stale_round_without_qualified_plans_does_not_send_brief(self):
        res = result(qualified=False)
        alert = v3.build_alert_payload([res], CUT + 150_001)
        payload = {
            "generated_at_ms": CUT + 150_001,
            "exchange": "binance",
            "freshness": alert["freshness"],
            "alert_payload": alert,
            "results": [res],
        }
        kind, message, _ = v3.plan_notification(payload, {}, CUT + 150_001, 15, force=True)
        self.assertIsNone(kind)
        self.assertIsNone(message)

    def test_force_brief_ignores_cooldown_only_when_fresh(self):
        payload = self._payload(False)
        kind, message, state = v3.plan_notification(payload, {}, CUT + 1_000, 30)
        self.assertEqual(kind, "brief")
        self.assertIsNotNone(message)
        forced_kind, forced_message, _ = v3.plan_notification(
            payload, state, CUT + 2_000, 30, force=True
        )
        self.assertEqual(forced_kind, "brief")
        self.assertIsNotNone(forced_message)


if __name__ == "__main__":
    unittest.main(verbosity=2)
