import unittest

from crypto_radar.leverage import load_easicoin_leverage, parse_easicoin_payload


class LeverageTests(unittest.TestCase):
    def test_parse_uses_per_symbol_single_position_max_leverage(self):
        payload = {
            "time": 1798209313370,
            "data": {
                "LinearPerpetual": [
                    {"symbolName": "BTCUSDT", "quoteCurrency": "USDT", "contractStatus": "Trading", "spPosMaxLeverageE2": "20000"},
                    {"symbolName": "INJUSDT", "quoteCurrency": "USDT", "contractStatus": "Trading", "spPosMaxLeverageE2": "7500"},
                    {"symbolName": "OLDUSDT", "quoteCurrency": "USDT", "contractStatus": "Closed", "spPosMaxLeverageE2": "1000"},
                ],
                "StockRwaPerpetual": [],
            },
        }
        book = parse_easicoin_payload(payload)
        self.assertEqual(book.symbols, {"BTCUSDT": 200.0, "INJUSDT": 75.0})
        self.assertEqual(book.field, "spPosMaxLeverageE2/100")

    def test_bundled_official_snapshot_has_coin_specific_leverage(self):
        book = load_easicoin_leverage(fetch_live=False)
        self.assertEqual(book.symbols["BTCUSDT"], 200.0)
        self.assertEqual(book.symbols["ETHUSDT"], 200.0)
        self.assertEqual(book.symbols["INJUSDT"], 75.0)
        self.assertEqual(book.symbols["SOLUSDT"], 100.0)
        self.assertGreater(len(book.symbols), 400)


if __name__ == "__main__":
    unittest.main()
