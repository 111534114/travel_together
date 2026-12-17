import unittest
from datetime import date
from unittest.mock import MagicMock, patch

import smart_trip
import tw_calendar

# 2027：2/4 除夕前一天(小年夜) 2/5 除夕 2/6~2/8 春節 2/9~2/10 補假；平常的週六日也標休息日
def day(d, off, name=""):
    return {"date": d.strftime("%Y%m%d"), "isHoliday": off, "description": name}


def fake_table():
    rows = []
    d = date(2027, 1, 1)
    while d.year == 2027:
        rows.append(day(d, d.weekday() >= 5))
        d = date.fromordinal(d.toordinal() + 1)
    for i, row in enumerate(rows):
        if row["date"] == "20270101":
            rows[i] = day(date(2027, 1, 1), True, "開國紀念日")
        if row["date"] == "20270205":
            rows[i] = day(date(2027, 2, 5), True, "農曆除夕")
    return tw_calendar._parse(rows)


class CalendarTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.dict(tw_calendar._years, {2027: fake_table()})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_weekend_and_holiday_eve_are_peak(self):
        self.assertIsNone(tw_calendar.night_info(date(2027, 1, 12)))  # 週二
        self.assertEqual(tw_calendar.night_info(date(2027, 1, 15))["label"], "週五晚上（週末前夕）")
        self.assertEqual(tw_calendar.night_info(date(2027, 1, 16))["label"], "週六晚上（週末）")
        self.assertIsNone(tw_calendar.night_info(date(2027, 1, 17)))  # 週日晚上，隔天上班
        holiday = tw_calendar.night_info(date(2027, 2, 4))
        self.assertEqual(holiday["holiday"], "農曆除夕")
        self.assertEqual(holiday["factor"], tw_calendar.PEAK_FACTOR)

    def test_without_calendar_data_falls_back_to_weekend(self):
        with patch.dict(tw_calendar._years, {}, clear=True), \
             patch.object(tw_calendar, "_load_year", return_value=None):
            self.assertTrue(tw_calendar.night_info(date(2030, 1, 4)))  # 週五晚上
            self.assertIsNone(tw_calendar.night_info(date(2030, 1, 8)))  # 週二

    def test_taiwan_detection(self):
        self.assertTrue(tw_calendar.is_taiwan("台灣"))
        self.assertTrue(tw_calendar.is_taiwan("臺灣"))
        self.assertFalse(tw_calendar.is_taiwan("日本"))
        self.assertFalse(tw_calendar.is_taiwan(None))


class BudgetTests(unittest.TestCase):
    def lodging(self, **kw):
        result = smart_trip.estimate_budget([], 2, 3, [3000, 3000, 3000], "mid", **kw)
        return next(line["amount"] for line in result["lines"] if line["key"] == "lodging"), result

    def test_peak_night_factor_applies_only_to_those_nights(self):
        flat, _ = self.lodging()
        peak, result = self.lodging(night_factors=[1, 1.6, 1])
        self.assertEqual(flat, 9000)
        self.assertEqual(peak, 3000 + 4800 + 3000)
        self.assertTrue(any("1 晚" in note and "放假" in note for note in result["notes"]))

    def test_no_factors_means_unchanged_and_no_note(self):
        _, result = self.lodging(night_factors=[1, 1, 1])
        self.assertFalse(any("放假" in note for note in result["notes"]))

    def test_reference_price_nights_also_get_factor(self):
        result = smart_trip.estimate_budget([], 2, 2, [None, None], "mid", night_factors=[1, 1.6])
        tier_price = smart_trip.LODGING_TIERS["mid"][1]
        self.assertEqual(next(l["amount"] for l in result["lines"] if l["key"] == "lodging"), round(tier_price + tier_price * 1.6))


class StayPlanTests(unittest.TestCase):
    def build(self, country, booked_day=None):
        import blueprints.member as member
        trip = {"trip_id": 1, "start_date": date(2027, 1, 14), "end_date": date(2027, 1, 17), "country": country,
                "country_id": 1, "people_count": 2, "city_id": 1, "city": "台北"}
        items = []
        if booked_day:
            items.append({"itinerary_date": booked_day, "item_type": "accommodation", "title": "旅館", "lat": None, "lng": None,
                          "price_per_night": 3000, "estimated_cost": 3000})
        with patch.dict(tw_calendar._years, {2027: fake_table()}), \
             patch.object(member, "_match_map_coords", return_value=None), \
             patch.object(member.smart_trip, "find_nearby_accommodations", return_value=[]):
            return member._build_stay_plan(MagicMock(), trip, items, "mid")

    def test_taiwan_trip_marks_peak_nights(self):
        plan, budget = self.build("台灣")
        self.assertEqual([bool(n["peak"]) for n in plan], [False, True, True])  # 1/14(四) 1/15(五) 1/16(六)

    def test_foreign_trip_is_not_adjusted(self):
        plan, _ = self.build("日本")
        self.assertFalse(any(n["peak"] for n in plan))

    def test_booked_night_keeps_actual_price(self):
        _, with_booked = self.build("台灣", booked_day=date(2027, 1, 15))
        _, none_booked = self.build("台灣")
        lodging = lambda b: next(l["amount"] for l in b["lines"] if l["key"] == "lodging")
        tier = smart_trip.LODGING_TIERS["mid"][1]
        rooms = 1
        self.assertEqual(lodging(none_booked), round(tier * 1 + tier * 1.6 + tier * 1.6))
        self.assertEqual(lodging(with_booked), round(tier * 1 + 3000 + tier * 1.6))  # 1/15 是已安排的，維持 3000


if __name__ == "__main__":
    unittest.main()
