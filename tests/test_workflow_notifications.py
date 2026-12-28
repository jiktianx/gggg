"""Regression guards for the restored separate-message full-market delivery."""
from __future__ import annotations

import unittest
from pathlib import Path

from crypto_radar.analysis import analyze_symbol
from crypto_radar.report import best_order_message
from tests.test_strategy import synthetic_frames

ROOT = Path(__file__).resolve().parents[1]


class FullMarketNotificationWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.workflow = (ROOT / ".github" / "workflows" / "scan.yml").read_text(encoding="utf-8")
        self.v3_workflow = (ROOT / ".github" / "workflows" / "tianci-v3.yml").read_text(encoding="utf-8")
        self.cli = (ROOT / "crypto_radar" / "cli.py").read_text(encoding="utf-8")

    def test_full_market_scan_uses_separate_legacy_messages(self):
        self.assertIn("--notify telegram", self.workflow)
        self.assertIn("--alert-min-score 0", self.workflow)
        self.assertIn("--notify-symbols ETHUSDT,BTCUSDT", self.workflow)

    def test_full_market_scan_checks_every_five_minutes(self):
        self.assertIn('cron: "*/5 * * * *"', self.workflow)
        self.assertNotIn('cron: "*/15 * * * *"', self.workflow)

    def test_full_market_scan_uses_the_original_cryptoradar_bot(self):
        self.assertIn("TELEGRAM_BOT_TOKEN: ${{ secrets.TELEGRAM_BOT_TOKEN }}", self.workflow)
        self.assertIn("TELEGRAM_CHAT_ID: ${{ secrets.TELEGRAM_CHAT_ID || secrets.TG_CHAT_ID }}", self.workflow)
        self.assertNotIn("secrets.V3_TG_BOT_TOKEN", self.workflow)

    def test_v3_strict_workflow_keeps_the_dedicated_v3_bot(self):
        self.assertIn(
            "TELEGRAM_BOT_TOKEN: ${{ secrets.V3_TG_BOT_TOKEN || secrets.TELEGRAM_BOT_TOKEN }}",
            self.v3_workflow,
        )

    def test_v3_workflow_checks_every_five_minutes_and_allows_latest_bar_brief(self):
        self.assertIn('cron: "1-59/5 * * * *"', self.v3_workflow)
        self.assertIn("--report-minutes 5", self.v3_workflow)
        self.assertIn("--brief-max-age-seconds 285", self.v3_workflow)

    def test_automatic_workflow_does_not_call_the_merged_four_card_pusher(self):
        self.assertNotIn("tianci_v3_market.py", self.workflow)
        self.assertNotIn("tianci-v3-market", self.workflow)
        self.assertNotIn("force_push", self.workflow)

    def test_cli_still_dispatches_three_distinct_heads_in_a_loop(self):
        self.assertIn('dispatches.append(("全市场最优", best_order_message(result.best, result.meta)))', self.cli)
        self.assertIn('dispatches.append((f"{symbol} 专单", best_order_message(symbol_analysis, result.meta, f"{symbol} 专单")))', self.cli)
        self.assertIn("for label, message in dispatches:", self.cli)
        self.assertIn("send_telegram(message)", self.cli)

    def test_dedicated_message_keeps_full_detail_and_aicoin_section(self):
        frames = synthetic_frames()
        price = float(frames["5m"][-1].close)
        a = analyze_symbol("TESTUSDT", "TEST", frames, price, 0.01, 10_000_000, 0.0)
        a.aicoin = {
            "available": True,
            "note": "AiCoin页面公开的现价上下8%内；不同venue不可直接混加。",
            "selected": {
                "scope": "OKX TEST 永续 · 10/25/50/100 倍估算",
                "venue": "okx",
                "price": 100.0,
                "above_short_liquidation": [{"low": 101.0, "high": 102.0, "usd": 2_000_000}],
                "below_long_liquidation": [{"low": 98.0, "high": 99.0, "usd": 3_000_000}],
            },
        }
        msg = best_order_message(
            a,
            {"now_cst": "test", "tianci_v2": {"global": {"conclusion": "观望"}}},
            "BTCUSDT 专单",
        )
        self.assertIn("【BTCUSDT 专单｜仅研究，不构成交易建议】", msg)
        self.assertIn("AiCoin清算：AiCoin OKX TEST 永续", msg)
        self.assertIn("触发条件：", msg)
        self.assertIn("失效条件：", msg)
        self.assertNotIn("[策略单]", msg)


if __name__ == "__main__":
    unittest.main()
