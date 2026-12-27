from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tianci_v3_market as v3m  # noqa: E402
from crypto_radar.exchange import OKXFutures  # noqa: E402


def detail(symbol: str, score: int, aligned: bool = True, gate: bool = False,
           *, kind: str = "反弹受阻空", side: str = "short") -> dict:
    entry, stop, tp1 = 10.0, 10.2, 9.7
    return {
        "symbol": symbol,
        "score": score,
        "status": "可跟踪·待确认",
        "price": 10.05,
        "quote_volume_24h": 100_000_000,
        "timeframes": {
            "4h": {"label": "下跌趋势", "bias": -0.55, "structure": "高低点持续下移，位于EMA20/50下方"},
            "1h": {"label": "下跌延续", "bias": -0.35, "structure": "高点降低、低点降低"},
            "15m": {"label": "震荡", "bias": -0.1, "structure": "区间震荡", "range_low": 9.8, "range_high": 10.2, "close": 10.05},
            "5m": {"label": "短线走弱", "bias": -0.3, "structure": "反弹受阻"},
        },
        "levels_above": [{"price": 10.08, "sources": ["1小时前高"]}, {"price": 10.16, "sources": ["1小时前高"]}],
        "levels_below": [{"price": 9.92, "sources": ["1小时前低"]}, {"price": 9.85, "sources": ["1小时前低"]}],
        "best_order": {
            "kind": kind, "side": side, "entry": entry, "stop": stop, "tp1": tp1, "rr1": 1.5,
            "trigger": "反弹至10.0附近假突破，5分钟转空后二次反抽受阻。",
            "invalidation_price": 10.1, "trend_aligned": aligned, "gate_passed": gate,
            "gate_reasons": [] if gate else ["入场距现价过近", "15M未收回"],
            "score": score,
            "score_parts": {
                "历史转折点与针头位置": 21, "流动性清扫与诱多诱空": 14,
                "4小时及1小时趋势结构": 11, "ICT订单块与FVG缺口": 6,
                "成交量与MACD动能": 4, "道氏理论及K线形态": 7, "斐波那契辅助验证": 5,
            },
        },
        "score_parts": {
            "历史转折点与针头位置": 21, "流动性清扫与诱多诱空": 14,
            "4小时及1小时趋势结构": 11, "ICT订单块与FVG缺口": 6,
            "成交量与MACD动能": 4, "道氏理论及K线形态": 7, "斐波那契辅助验证": 5,
        },
        "position_management": {
            "margin_per_trade_usdt": 100, "leverage": 50, "notional_usdt": 5000,
            "margin_pct_of_equity": 1.0, "stop_loss_usdt": 120, "take_profit_usdt": 180,
        },
    }


def scan_data() -> dict:
    arb = detail("ARBUSDT", 83, aligned=False, gate=False, kind="回踩确认多", side="long")
    btc = detail("BTCUSDT", 80, aligned=True, gate=False, kind="回踩确认多", side="long")
    eth = detail("ETHUSDT", 77, aligned=True, gate=False)
    return {
        "meta": {
            "now_cst": "2026-12-27 16:02:13 UTC+8", "provider": "okx",
            "analyzed": 155, "eligible": 40,
        },
        "top_details": [arb, btc, eth],
        "required_symbol_details": [btc, eth],
        "leaderboard_top50": [
            {"symbol": "ARBUSDT", "score": 83},
            {"symbol": "BTCUSDT", "score": 80},
            {"symbol": "ETHUSDT", "score": 77},
        ],
        "tianci_v2": [
            {"symbol": "BTCUSDT", "qualified": False, "selected": None},
            {"symbol": "ETHUSDT", "qualified": False, "selected": None},
        ],
    }


class TestMarketCard(unittest.TestCase):
    def test_three_strategy_cards_are_eth_btc_and_top_alt(self):
        msg = v3m.build_market_message(scan_data())
        self.assertEqual(msg.count("策略1 12/27"), 1)
        self.assertEqual(msg.count("策略2 12/27"), 1)
        self.assertEqual(msg.count("策略3 12/27"), 1)
        self.assertIn("[品种] ETH", msg)
        self.assertIn("[品种] BTC", msg)
        self.assertIn("[品种] ARB", msg)
        self.assertIn("★当前最高观察：ARBUSDT 83/100（未过全部硬门槛，仅观察）", msg)
        self.assertIn("策略3 12/27 ★当前最高观察", msg)
        self.assertIn("[品种] ARB ★", msg)
        self.assertNotIn("策略1 12/27 ★", msg)
        self.assertNotIn("策略2 12/27 ★", msg)
        self.assertIn("非ETH/BTC最高分 83", msg)
        self.assertIn("[模式] 易币全仓/分仓模式挂单", msg)
        self.assertIn("[入场位置] 10±1%（9.9—10.1）", msg)
        self.assertIn("[止损] 10.2", msg)
        self.assertIn("（保证金约-120.0%）", msg)
        self.assertIn("[止盈] 9.7（保证金约+180.0%，毛利）", msg)
        self.assertIn("[盈亏比] 1:1.50", msg)
        self.assertNotIn("9.7|9.6", msg)
        self.assertIn("[仓位] 1%（50倍杠杆）", msg)
        self.assertIn("优先第一止盈位，格局的记得减仓推保护", msg)
        self.assertIn("4H方向：下跌趋势", msg)
        self.assertIn("1H结构：高点降低、低点降低", msg)
        self.assertIn("压力 10.08 / 10.16｜支撑 9.92 / 9.85", msg)
        self.assertIn("15M区间：9.8—10.2｜位置 63%", msg)
        self.assertIn("触发：反弹至10.0附近假突破", msg)
        self.assertIn("失效：15M收盘站上 10.1 取消，不反手", msg)
        self.assertIn("评分拆解：", msg)
        self.assertIn("未过硬门槛：\n• 入场距现价过近", msg)
        self.assertIn("V2严格层（BTC/ETH）：观望", msg)
        self.assertIn("[执行状态] 未过全部硬门槛，仅观察", msg)
        self.assertLessEqual(len(msg), 4090)

    def test_summary_lists_exactly_three_roles(self):
        summary = v3m.build_market_summary(scan_data())
        self.assertEqual(summary["analyzed"], 155)
        self.assertEqual(summary["eligible"], 40)
        self.assertEqual([x["symbol"] for x in summary["selected"]], ["ETHUSDT", "BTCUSDT", "ARBUSDT"])
        self.assertEqual([x["role"] for x in summary["selected"]], ["ETH固定", "BTC固定", "非ETH/BTC评分最高"])
        self.assertEqual(summary["highest"]["symbol"], "ARBUSDT")

    def test_star_follows_the_highest_score_not_a_fixed_slot(self):
        data = scan_data()
        data["required_symbol_details"][0]["score"] = 90  # BTC
        data["top_details"][1]["score"] = 90
        msg = v3m.build_market_message(data)
        self.assertIn("★当前最高观察：BTCUSDT 90/100", msg)
        self.assertIn("策略2 12/27 ★当前最高观察", msg)
        self.assertIn("[品种] BTC ★", msg)
        self.assertNotIn("策略3 12/27 ★", msg)

    def test_missing_btc_or_eth_details_fails_loudly(self):
        data = scan_data()
        data["required_symbol_details"] = [x for x in data["required_symbol_details"] if x["symbol"] != "BTCUSDT"]
        data["top_details"] = [x for x in data["top_details"] if x["symbol"] != "BTCUSDT"]
        with self.assertRaises(ValueError):
            v3m.build_market_message(data)

    def test_gate_pass_label(self):
        data = scan_data()
        data["required_symbol_details"][0]["best_order"]["gate_passed"] = True
        data["required_symbol_details"][0]["best_order"]["gate_reasons"] = []
        msg = v3m.build_market_message(data)
        self.assertIn("[执行状态] 已过全部硬门槛", msg)
        self.assertEqual(msg.count("[执行状态] 未过全部硬门槛，仅观察"), 2)

    def test_due_interval_and_boundary_gap(self):
        # One second before a 15-minute slot boundary.
        boundary = (1_800_000_000_000 // (15 * 60_000)) * (15 * 60_000)
        start = boundary - 1_000
        due, state = v3m.push_due({}, start, 15)
        self.assertTrue(due)
        due2, _ = v3m.push_due(state, start + 1_000, 15)
        self.assertFalse(due2)
        # Crossing a slot boundary 1 second later is still blocked by min gap.
        due3, _ = v3m.push_due(state, boundary + 1_000, 15)
        self.assertFalse(due3)
        due4, _ = v3m.push_due(state, start + 15 * 60_000, 15)
        self.assertTrue(due4)

    def test_run_writes_clear_artifacts_without_network(self):
        with tempfile.TemporaryDirectory() as td:
            source = Path(td) / "latest.json"
            source.write_text(json.dumps(scan_data(), ensure_ascii=False), encoding="utf-8")
            out = Path(td) / "out"
            result = v3m.run(source, out, notify="none")
            self.assertFalse(result["sent"])
            self.assertEqual(result["summary"]["selected"][2]["symbol"], "ARBUSDT")
            self.assertTrue((out / "v3_market_latest_telegram.txt").is_file())
            self.assertIn("[品种] ARB", (out / "v3_market_latest_telegram.txt").read_text(encoding="utf-8"))

    def test_manual_force_can_send_outside_the_15_minute_window(self):
        boundary = (1_800_000_000_000 // (15 * 60_000)) * (15 * 60_000)
        now = boundary + 60_000
        with tempfile.TemporaryDirectory() as td:
            source = Path(td) / "latest.json"
            source.write_text(json.dumps(scan_data(), ensure_ascii=False), encoding="utf-8")
            state = Path(td) / "state.json"
            state.write_text(json.dumps({"last_slot": now // (15 * 60_000), "last_sent_ms": now}))
            with patch.object(v3m, "send_telegram", return_value=True) as mocked:
                result = v3m.run(source, None, "telegram", state, 15, now, force=True)
            self.assertTrue(result["sent"])
            mocked.assert_called_once()

    def test_okx_taker_volume_column_order(self):
        client = OKXFutures()
        client._symbol_to_inst = {"BTCUSDT": "BTC-USDT-SWAP"}

        def fake_get(path, params=None):
            if path == "/public/funding-rate":
                return [{"fundingRate": "0.0001", "ts": "1800000000000"}]
            if path == "/rubik/stat/contracts/open-interest-history":
                return []
            if path == "/rubik/stat/taker-volume":
                # Official order: [ts, sellVol, buyVol]. Sell 60, buy 40.
                return [["1800000000000", "60", "40"]]
            return []

        client._get = fake_get  # type: ignore[method-assign]
        snapshot = client.derivatives_snapshot("BTCUSDT")
        self.assertAlmostEqual(snapshot["taker_buy_ratio"], 0.4)
        self.assertAlmostEqual(snapshot["cvd_proxy"], -0.2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
