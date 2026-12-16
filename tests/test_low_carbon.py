import unittest
from datetime import date

from group_ai_planner import normalize_plan
from low_carbon import active_travel_summary


class LowCarbonTests(unittest.TestCase):
    def test_ai_transport_fields_are_bounded(self):
        payload = {"items": [
            {"date": "2026-12-20", "type": "transport", "title": "步行", "transport_method": "步行", "transport_minutes": 15},
            {"date": "2026-12-20", "type": "transport", "title": "異常", "transport_method": "飛行魔毯", "transport_minutes": 9999},
        ]}
        items = normalize_plan(payload, date(2026, 12, 20), date(2026, 12, 20))["items"]
        self.assertEqual((items[0]["transport_method"], items[0]["transport_minutes"]), ("步行", 15))
        self.assertEqual((items[1]["transport_method"], items[1]["transport_minutes"]), (None, 0))

    def test_only_active_travel_is_compared(self):
        summary = active_travel_summary([
            {"transport_method": "步行", "transport_minutes": 60},
            {"transport_method": "腳踏車", "transport_minutes": 30},
            {"transport_method": "公車", "transport_minutes": 50},
            {"transport_method": "步行", "transport_minutes": 0},
        ])
        self.assertEqual(summary, {"legs": 2, "distance_km": 12.0, "avoided_car_kg": 3.0})
        self.assertIsNone(active_travel_summary([{"transport_method": "公車", "transport_minutes": 20}]))


if __name__ == "__main__":
    unittest.main()
