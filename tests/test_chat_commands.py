import unittest
from datetime import date, time
from unittest.mock import MagicMock, patch

from flask import session

import blueprints.member as member
import chat_commands as cc
from app import app


TRIP = {"trip_id": 8, "trip_name": "台北", "member_role": "editor", "city_id": 1, "country_id": 1,
        "start_date": date(2026, 12, 20), "end_date": date(2026, 12, 23)}


class ParseTests(unittest.TestCase):
    def test_not_a_command(self):
        for text in ("1", "我們去101好不好", "行程加入了嗎"):
            self.assertIsNone(cc.parse_add_itinerary(text))

    def test_title_only(self):
        parsed = cc.parse_add_itinerary("加入行程101")
        self.assertEqual(parsed["title"], "101")
        self.assertIsNone(parsed["time"])
        self.assertIsNone(parsed["day_index"])

    def test_day_and_clock_time(self):
        parsed = cc.parse_add_itinerary("幫我加入行程：台北101 第2天 14:00")
        self.assertEqual((parsed["title"], parsed["day_index"], parsed["time"]), ("台北101", 2, time(14, 0)))

    def test_chinese_day_and_spoken_time(self):
        parsed = cc.parse_add_itinerary("加入行程 第三天 下午3點半 鼎泰豐")
        self.assertEqual((parsed["title"], parsed["day_index"], parsed["time"]), ("鼎泰豐", 3, time(15, 30)))

    def test_month_day_and_day_prefix(self):
        self.assertEqual(cc.parse_add_itinerary("加入行程 12/21 象山")["month_day"], (12, 21))
        self.assertEqual(cc.parse_add_itinerary("加入行程 D4 九份")["day_index"], 4)
        self.assertEqual(cc.parse_add_itinerary("加入行程 明天 九份")["relative"], 1)

    def test_command_in_middle_of_sentence(self):
        parsed = cc.parse_add_itinerary("在最後一天加入行程 101")
        self.assertEqual((parsed["title"], parsed["day_index"]), ("101", -1))
        parsed = cc.parse_add_itinerary("把台北101加入行程 第2天 下午3點")
        self.assertEqual((parsed["title"], parsed["day_index"], parsed["time"]), ("台北101", 2, time(15, 0)))
        parsed = cc.parse_add_itinerary("幫我在第三天加入到行程 象山步道 吧")
        self.assertEqual((parsed["title"], parsed["day_index"]), ("象山步道", 3))

    def test_questions_are_not_commands(self):
        for text in ("要不要加入行程 101?", "101 可以加入行程嗎", "我們今天去101吧"):
            self.assertIsNone(cc.parse_add_itinerary(text))

    def test_invalid_time(self):
        self.assertEqual(cc.parse_add_itinerary("加入行程 101 25:00")["time"], "invalid")


class ResolveDayTests(unittest.TestCase):
    def resolve(self, text, today=date(2026, 12, 1)):
        return cc.resolve_day(cc.parse_add_itinerary(text), TRIP["start_date"], TRIP["end_date"], today)

    def test_defaults(self):
        self.assertEqual(self.resolve("加入行程 101")[0], date(2026, 12, 20))  # 還沒出發 → 第一天
        self.assertEqual(self.resolve("加入行程 101", today=date(2026, 12, 22))[0], date(2026, 12, 22))  # 旅程中 → 今天

    def test_last_day(self):
        self.assertEqual(self.resolve("在最後一天加入行程 101")[0], date(2026, 12, 23))

    def test_out_of_range(self):
        self.assertIn("只有 4 天", self.resolve("加入行程 101 第5天")[1])
        self.assertIn("不在旅程期間", self.resolve("加入行程 101 1/5")[1])
        self.assertEqual(self.resolve("加入行程 101 12/22")[0], date(2026, 12, 22))


class AddToItineraryTests(unittest.TestCase):
    def test_links_matching_site_place(self):
        cursor = MagicMock()
        cursor.fetchone.return_value = {"next_order": 3}
        place = {"id": 55, "name": "台北101觀景台", "address": "信義路五段7號", "cost": 600, "same_city": 1}
        with patch("chat_commands.search_site_places", side_effect=lambda c, t, *a, **k: [place] if t == "attraction" else []):
            ok, text = cc.add_to_itinerary(cursor, TRIP, 2, cc.parse_add_itinerary("加入行程 101 第2天 10:00"), today=date(2026, 12, 1))
        self.assertTrue(ok)
        self.assertIn("台北101觀景台｜第2天 12/21", text)
        sql, values = cursor.execute.call_args_list[-1].args
        self.assertIn("attraction_id", sql)
        self.assertEqual(values[:6], (8, 2, date(2026, 12, 21), "attraction", "台北101觀景台", time(10, 0)))
        self.assertEqual(values[-1], 55)

    def test_unknown_place_is_saved_as_other(self):
        cursor = MagicMock()
        cursor.fetchone.return_value = {"next_order": 1}
        with patch("chat_commands.search_site_places", return_value=[]):
            ok, text = cc.add_to_itinerary(cursor, TRIP, 2, cc.parse_add_itinerary("加入行程 阿嬤家吃飯"), today=date(2026, 12, 1))
        self.assertTrue(ok)
        self.assertIn("時間未定", text)
        sql, values = cursor.execute.call_args_list[-1].args
        self.assertNotIn("attraction_id", sql)
        self.assertEqual(values[3:5], ("other", "阿嬤家吃飯"))

    def test_missing_title(self):
        ok, text = cc.add_to_itinerary(MagicMock(), TRIP, 2, cc.parse_add_itinerary("加入行程"))
        self.assertFalse(ok)
        self.assertIn("用法", text)


def run_send(content, role="editor"):
    cursor = MagicMock()
    cursor.lastrowid = 77
    connection = MagicMock()
    connection.cursor.return_value = cursor
    with app.test_request_context("/member/trips/8/chat", method="POST", json={"content": content}):
        session.update(user_id=2, role="member")
        with patch("blueprints.member.get_db_connection", return_value=connection), \
             patch("blueprints.member._member_access", return_value=dict(TRIP, member_role=role)), \
             patch("blueprints.member._chat_reply_available", return_value=True), \
             patch("blueprints.member.blocked_term", return_value=None), \
             patch("blueprints.member._load_mention_members", return_value=[]), \
             patch("blueprints.member.chat_commands.add_to_itinerary", return_value=(True, "✅ 已加入行程：台北101")) as add:
            response = member.chat_send(8)
    response = response[0] if isinstance(response, tuple) else response
    return response.get_json(), cursor, add


class ChatSendCommandTests(unittest.TestCase):
    def chat_inserts(self, cursor):
        return [c.args[1] for c in cursor.execute.call_args_list if c.args[0].startswith("INSERT INTO trip_chat_messages")]

    def test_editor_command_adds_and_posts_confirmation(self):
        data, cursor, add = run_send("加入行程 101")
        add.assert_called_once()
        self.assertTrue(data["command"]["ok"])
        inserts = self.chat_inserts(cursor)
        self.assertEqual(len(inserts), 2)
        self.assertEqual(inserts[1], (8, 2, "✅ 已加入行程：台北101", 77))

    def test_viewer_cannot_add(self):
        data, cursor, add = run_send("加入行程 101", role="viewer")
        add.assert_not_called()
        self.assertFalse(data["command"]["ok"])
        self.assertEqual(len(self.chat_inserts(cursor)), 1)

    def test_plain_message_has_no_command(self):
        data, _, add = run_send("大家好")
        add.assert_not_called()
        self.assertIsNone(data["command"])


if __name__ == "__main__":
    unittest.main()
