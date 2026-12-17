import unittest

import smart_trip
from app import app


class TransportEstimateTests(unittest.TestCase):
    def test_matches_free_text_methods(self):
        cases = {"步行": "walk", "走路": "walk", "YouBike": "bike", "機車": "scooter", "Uber": "taxi", "計程車": "taxi",
                 "自駕": "car", "租車": "car", "公車": "bus", "捷運／地鐵": "metro", "客運": "coach", "台鐵": "train",
                 "高鐵": "hsr", "渡輪": "ferry", "飛機": "plane"}
        for text, key in cases.items():
            with self.subTest(text=text):
                self.assertEqual(smart_trip.match_transport_model(text)["key"], key)
        for text in ("", None, "隨便亂打", "   "):
            self.assertIsNone(smart_trip.match_transport_model(text))

    def test_estimate_is_slower_for_slower_modes(self):
        walk, bus, car, hsr = (smart_trip.estimate_minutes(m, 4.6) for m in ("步行", "公車", "開車", "高鐵"))
        self.assertGreater(walk, bus)
        self.assertGreater(bus, car)
        self.assertEqual(smart_trip.estimate_minutes("步行", 1.0), 2 + round(1.0 * 1.3 / 4.5 * 60))
        self.assertEqual(smart_trip.estimate_minutes("飛機", 5), 120)  # 飛機再近也有機場的固定耗時
        self.assertGreaterEqual(smart_trip.estimate_minutes("開車", 0.05), 3)  # 最少 3 分鐘
        self.assertIsNone(smart_trip.estimate_minutes("隨便亂打", 5))
        self.assertIsNone(smart_trip.estimate_minutes("步行", None))

    def test_models_are_complete(self):
        for model in smart_trip.TRANSPORT_MODELS:
            self.assertTrue(model["keywords"] and model["speed"] > 0 and model["overhead"] >= 0 and model["road"] >= 1)
            self.assertTrue(model["verb"])  # 項目名稱裡的說法，例如「搭公車」「開車」，換交通方式時用來改名稱開頭
        self.assertEqual(len({m["key"] for m in smart_trip.TRANSPORT_MODELS}), len(smart_trip.TRANSPORT_MODELS))

    def test_template_gets_the_same_models(self):
        self.assertIs(app.jinja_env.globals["transport_models"], smart_trip.TRANSPORT_MODELS)
        template = app.jinja_env.get_template("member/trip_detail.html")
        source = open(template.filename, encoding="utf-8").read()
        self.assertIn('id="transportModels"', source)
        self.assertIn("js/transport-estimate.js", source)


if __name__ == "__main__":
    unittest.main()


class DurationDisplayTests(unittest.TestCase):
    def test_hours_only_above_sixty_minutes(self):
        from app import duration_zh
        cases = {0: "0 分鐘", 45: "45 分鐘", 60: "60 分鐘", 61: "1 小時 1 分鐘", 120: "2 小時", 301: "5 小時 1 分鐘", None: "0 分鐘"}
        for minutes, text in cases.items():
            with self.subTest(minutes=minutes):
                self.assertEqual(duration_zh(minutes), text)
