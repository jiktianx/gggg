import json
import unittest

from crypto_radar.aicoin import parse_heatmap_html, selected_summary


class AiCoinPublicHeatmapTests(unittest.TestCase):
    def test_public_page_sources_are_parsed_with_venue_and_key_liquidation_buckets(self):
        sources = [
            {"value": "binance", "label": "币安", "pair": "btcswapusdt:binance",
             "scope": "币安 BTC 永续 · 估算", "cell": "每格约 $51 × 1 小时",
             "rail": {"price": 49341.9, "sumAbove": 299164708, "sumBelow": 242492103,
                      "above": [{"v0": 50800, "v1": 50900, "usd": 13370539, "dist": 0.0305}],
                      "below": [{"v0": 48800, "v1": 48900, "usd": 12960614, "dist": -0.0099}]}},
            {"value": "okx", "label": "OKX", "pair": "btcswapusdt:okcoinfutures",
             "scope": "OKX BTC 永续 · 估算", "cell": "每格约 $51 × 1 小时",
             "rail": {"price": 49347.4, "sumAbove": 171998087, "sumBelow": 113740278,
                      "above": [{"v0": 50800, "v1": 50900, "usd": 10144702, "dist": 0.0304}],
                      "below": [{"v0": 48500, "v1": 48600, "usd": 12949381, "dist": -0.0161}]}},
        ]
        flight = '7f:["$","div",{"children":"before","sources":' + json.dumps(sources) + ',"tail":1}]'
        html = "<script>self.__next_f.push(" + json.dumps([1, flight]) + ")</script>"
        data = parse_heatmap_html(html, "btc", "okx")
        self.assertTrue(data["available"])
        self.assertTrue(data["preferred_venue_match"])
        self.assertEqual(data["selected"]["venue"], "okx")
        self.assertEqual(data["selected"]["above_short_liquidation"][0]["low"], 50800.0)
        self.assertAlmostEqual(data["selected"]["above_short_liquidation"][0]["usd"], 10144702.0)
        self.assertEqual(len(data["venues"]), 2)
        text = selected_summary(data)
        self.assertIn("AiCoin", text)
        self.assertIn("10.14M", text)
        self.assertIn("不是完整时间×价格热力矩阵", text)
        with self.assertRaises(ValueError):
            parse_heatmap_html("<html>no data</html>", "btc")


if __name__ == "__main__":
    unittest.main()
