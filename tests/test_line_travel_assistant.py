import unittest
from datetime import datetime, date, timezone, timedelta
from unittest.mock import MagicMock, patch

import line_commands
import line_travel_assistant as assistant
from blueprints.line_webhook import handle_event


class LineTravelIntentTests(unittest.TestCase):
    def test_help_uses_generic_food_example(self):
        for reply in (line_commands.unknown_text(), line_commands.help_text()):
            self.assertIn("附近吃什麼", reply)
            self.assertNotIn("士林夜市推薦吃什麼", reply)

    def test_natural_questions_and_existing_command(self):
        self.assertEqual(line_commands.normalize("明天的行程要帶什麼？"), "tomorrow_packing")
        self.assertEqual(line_commands.normalize("下一站附近吃什麼？"), "next_stop_food")
        self.assertEqual(line_commands.normalize("附近有什麼餐廳"), "nearby_food")
        self.assertEqual(line_commands.normalize("士林夜市推薦吃什麼"), "place_food")
        self.assertEqual(line_commands.normalize("台北101附近有什麼餐廳"), "place_food")
        self.assertEqual(line_commands.normalize("我想看下一趟旅程"), line_commands.NEXT_TRIP)
        self.assertIsNone(assistant.intent_for("今天天氣如何"))

    def test_nearby_question_requests_location_without_database(self):
        with patch("line_commands.get_db_connection") as get_db:
            reply = line_commands.reply_for("U1", "附近吃什麼")
        self.assertIn("傳送 LINE 位置資訊", reply)
        get_db.assert_not_called()

    def test_tomorrow_question_requires_linked_member(self):
        connection = MagicMock()
        connection.cursor.return_value.fetchone.return_value = None
        with patch("line_commands.get_db_connection", return_value=connection):
            reply = line_commands.reply_for("U1", "明天要帶什麼")
        self.assertIn("綁定", reply)


class LineTravelDataTests(unittest.TestCase):
    NOW = datetime(2026, 11, 29, 10, 0, tzinfo=timezone(timedelta(hours=8)))

    def test_tomorrow_reply_uses_real_itinerary_and_forecast(self):
        cursor = MagicMock()
        cursor.fetchone.return_value = {"trip_id": 4, "trip_name": "台北散步", "country": "台灣", "city": "台北市"}
        cursor.fetchall.return_value = [{"title": "動物園"}, {"title": "夜市"}]
        forecast = {"emoji": "🌧️", "weather": "雨", "min": 17, "max": 22, "rain": 80}
        with patch("line_travel_assistant.weather.get_day_forecast", return_value=forecast):
            reply = assistant.tomorrow_packing_reply(cursor, 8, self.NOW)
        self.assertIn("台北散步", reply)
        self.assertIn("動物園、夜市", reply)
        self.assertIn("帶傘", reply)
        self.assertIn("外套", reply)
        self.assertNotIn("護照", reply)
        self.assertEqual(cursor.execute.call_args_list[0].args[1], (8, date(2026, 11, 30), date(2026, 11, 30)))

    def test_no_trip_is_not_invented(self):
        cursor = MagicMock()
        cursor.fetchone.return_value = None
        with patch("line_travel_assistant.weather.get_day_forecast") as forecast:
            reply = assistant.tomorrow_packing_reply(cursor, 8, self.NOW)
        self.assertIn("查不到你明天參加的行程", reply)
        forecast.assert_not_called()

    def test_nearby_food_returns_only_in_radius(self):
        cursor = MagicMock()
        cursor.fetchall.return_value = [
            {"name": "近餐廳", "address": "台北市", "latitude": 25.0, "longitude": 121.0, "distance_km": 0.3},
            {"name": "遠餐廳", "address": "新北市", "latitude": 25.2, "longitude": 121.3, "distance_km": 30.0},
        ]
        connection = MagicMock()
        connection.cursor.return_value = cursor
        with patch("line_travel_assistant.get_db_connection", return_value=connection):
            reply = assistant.nearby_restaurants_reply(25.0, 121.0)
        self.assertIn("近餐廳", reply)
        self.assertNotIn("遠餐廳", reply)
        self.assertIn("google.com/maps", reply)
        self.assertIn("r.status='active'", cursor.execute.call_args.args[0])
        connection.close.assert_called_once()

    def test_named_place_uses_site_coordinates_and_real_restaurants(self):
        cursor = MagicMock()
        cursor.fetchone.return_value = {"name": "士林夜市", "latitude": 25.088, "longitude": 121.524}
        cursor.fetchall.return_value = [{"name": "夜市旁餐廳", "address": "台北市", "latitude": 25.089,
                                         "longitude": 121.525, "distance_km": 0.2}]
        reply = assistant.place_food_reply(cursor, "士林夜市推薦吃什麼")
        self.assertIn("「士林夜市」附近", reply)
        self.assertIn("夜市旁餐廳", reply)
        self.assertEqual(cursor.execute.call_args_list[0].args[1], ("士林夜市", "士林夜市", "士林夜市"))
        self.assertEqual(cursor.execute.call_args_list[1].args[1][:3], (25.088, 25.088, 121.524))

    def test_missing_named_place_asks_for_location_instead_of_inventing_food(self):
        cursor = MagicMock()
        cursor.fetchone.return_value = None
        reply = assistant.place_food_reply(cursor, "未知夜市推薦吃什麼")
        self.assertIn("找不到「未知夜市」", reply)
        self.assertIn("傳送 LINE 位置資訊", reply)
        self.assertEqual(cursor.execute.call_count, 1)

    def test_named_place_question_does_not_require_linked_account(self):
        cursor = MagicMock()
        cursor.fetchone.return_value = None
        connection = MagicMock()
        connection.cursor.return_value = cursor
        with patch("line_commands.get_db_connection", return_value=connection), \
             patch("line_commands._find_user") as find_user:
            reply = line_commands.reply_for("U1", "士林夜市推薦吃什麼")
        self.assertIn("傳送 LINE 位置資訊", reply)
        find_user.assert_not_called()

    def test_next_stop_without_coordinates_asks_for_location(self):
        cursor = MagicMock()
        cursor.fetchone.side_effect = [
            {"trip_id": 4, "trip_name": "台北散步"},
            {"title": "手動輸入的地點", "latitude": None, "longitude": None},
        ]
        reply = assistant.next_stop_food_reply(cursor, 8, self.NOW)
        self.assertIn("傳送 LINE 位置資訊", reply)
        self.assertEqual(cursor.execute.call_count, 2)

    def test_next_stop_uses_its_coordinates_for_restaurants(self):
        cursor = MagicMock()
        cursor.fetchone.side_effect = [
            {"trip_id": 4, "trip_name": "台北散步"},
            {"title": "動物園", "latitude": 24.99, "longitude": 121.58},
        ]
        cursor.fetchall.return_value = [{"name": "旁邊餐廳", "address": "台北市", "latitude": 24.991,
                                         "longitude": 121.581, "distance_km": 0.2}]
        reply = assistant.next_stop_food_reply(cursor, 8, self.NOW)
        self.assertIn("下一站「動物園」附近", reply)
        self.assertIn("旁邊餐廳", reply)
        self.assertEqual(cursor.execute.call_args.args[1][:3], (24.99, 24.99, 121.58))

    def test_location_event_keeps_scenic_results_and_adds_food(self):
        event = {"type": "message", "replyToken": "token", "source": {"type": "user", "userId": "U1"},
                 "message": {"type": "location", "latitude": 25.0, "longitude": 121.0}}
        with patch("blueprints.line_webhook.line_travel_assistant.nearby_restaurants_reply", return_value="附近餐廳") as food, \
             patch("blueprints.line_webhook.line_places.nearby_reply", return_value="附近景點") as places, \
             patch("blueprints.line_webhook.line_messaging.reply_message") as send:
            handle_event(event)
        food.assert_called_once_with(25.0, 121.0)
        places.assert_called_once_with("U1", 25.0, 121.0)
        self.assertEqual(send.call_args.args[1], ["附近餐廳", "附近景點"])


if __name__ == "__main__":
    unittest.main()
