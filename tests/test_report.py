import unittest

from crypto_radar.analysis import analyze_symbol
from crypto_radar.report import SCORE_MAX, render_markdown
from tests.test_strategy import synthetic_frames


class ReportTests(unittest.TestCase):
    def test_report_sections_and_numbers(self):
        frames = synthetic_frames()
        a = analyze_symbol("TESTUSDT", "TEST", frames, float(frames["5m"][-1].close), 0.01, 10_000_000, 0.0)
        meta = {
            "now_cst": "2026-01-01 00:00:00 UTC+8",
            "now_utc": "2025-12-31 16:00:00 UTC",
            "universe_total": 500,
            "analyzed": 500,
            "eligible": 300,
            "min_volume": 1_000_000,
            "limit": 100,
            "errors": {},
        }
        md = render_markdown(a, meta, [a])
        for heading in [
            "# 加密雷达 × 天赐体系｜联合研究报告",
            "## 一、当前行情综合研判",
            "## 二、多周期结构分析",
            "## 三、关键支撑压力与斐波那契",
            "## 四、资金面、技术结构证据与加权评分",
            "## 五、四单策略参考",
            "## 六、行情走势推演图",
            "## 七、TradingAgents 风格多角色决策",
            "## 八、雷达主观察方案（自定义风控；非天赐V2执行单）",
            "不构成交易建议",
        ]:
            self.assertIn(heading, md)
        self.assertEqual(sum(SCORE_MAX.values()), 100)
        self.assertEqual(md.count("确认模式"), 1)
        self.assertNotIn("NaN", md)
        self.assertIn("EasiCoin该合约单仓最大杠杆 200倍", md)
        self.assertIn("保证金止损必须落在 120%–200% 区间", md)
        self.assertIn("价格止损幅度 0.60%–1.00%", md)
        self.assertIn("盈亏比要求1:1.5以上", md)
        self.assertIn("账户本金 **10,000.00 USDT**", md)
        self.assertIn("单次开仓保证金 **100.00 USDT**", md)
        self.assertIn("固定本金与单次保证金仓位管理", md)
        self.assertIn("名义仓位 = 保证金 × 该币EasiCoin最大杠杆", md)
        self.assertIn("止损预计亏损", md)
        self.assertNotIn("第二止盈", md)
        self.assertNotIn("1:1.2", md)
        self.assertIn("雷达本轮无顺势有效候选：观望", md)
        self.assertIn("V2硬时序未通过", md)
        self.assertIn("二者不混用", md)
        self.assertIn("缺失项记0分", md)


if __name__ == "__main__":
    unittest.main()
