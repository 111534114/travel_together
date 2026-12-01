import unittest
from datetime import date
from unittest.mock import MagicMock, patch

from flask import get_flashed_messages, session

from app import app
from blueprints.member import edit_trip


class TripDateShiftTests(unittest.TestCase):
    TRIP = {
        "trip_id": 42, "member_role": "owner", "start_date": date(2026, 12, 3),
        "end_date": date(2026, 12, 4), "cover_image_path": None,
    }
    FORM = {
        "trip_name": "台北兩日遊", "country_id": "1", "city_id": "2",
        "start_date": "2026-12-03", "end_date": "2026-12-04",
        "people_count": "2", "total_budget": "3000", "currency": "TWD",
        "introduction": "", "visibility": "private",
    }

    def post(self, form_changes, itinerary_items, update_error=None):
        connection = MagicMock()
        cursor = connection.cursor.return_value
        cursor.fetchall.return_value = itinerary_items
        cursor.executemany.side_effect = update_error
        with app.test_request_context("/member/trips/42/edit", method="POST", data={**self.FORM, **form_changes}):
            session.update(user_id=7, role="member")
            with patch("blueprints.member._connection_or_home", return_value=connection), \
                 patch("blueprints.member._member_access", return_value=dict(self.TRIP)), \
                 patch("blueprints.member.get_countries", return_value=[]), \
                 patch("blueprints.member.get_cities", return_value=[]), \
                 patch("blueprints.member._city_matches_country", return_value=True), \
                 patch("blueprints.member.render_template", return_value="date error"):
                if update_error:
                    with self.assertRaises(RuntimeError):
                        edit_trip(42)
                    return None, connection, cursor, []
                response = edit_trip(42)
                messages = [message for _category, message in get_flashed_messages(with_categories=True)]
        return response, connection, cursor, messages

    def test_moving_start_shifts_all_itinerary_items_in_same_transaction(self):
        items = [
            {"itinerary_id": 11, "itinerary_date": date(2026, 12, 3), "title": "景點"},
            {"itinerary_id": 12, "itinerary_date": date(2026, 12, 4), "title": "餐廳"},
        ]
        response, connection, cursor, messages = self.post(
            {"start_date": "2026-12-05", "end_date": "2026-12-06"}, items,
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(cursor.executemany.call_args.args[1], [
            (date(2026, 12, 5), 11, 42), (date(2026, 12, 6), 12, 42),
        ])
        connection.commit.assert_called_once()
        self.assertTrue(any("2 個每日行程項目" in message for message in messages))

    def test_extending_end_keeps_item_dates(self):
        items = [{"itinerary_id": 11, "itinerary_date": date(2026, 12, 3), "title": "景點"}]
        response, connection, cursor, _ = self.post({"end_date": "2026-12-06"}, items)
        self.assertEqual(response.status_code, 302)
        cursor.executemany.assert_not_called()
        connection.commit.assert_called_once()

    def test_shrinking_end_blocks_items_outside_new_range(self):
        items = [{"itinerary_id": 12, "itinerary_date": date(2026, 12, 4), "title": "餐廳"}]
        response, connection, cursor, messages = self.post({"end_date": "2026-12-03"}, items)
        self.assertEqual(response, "date error")
        self.assertTrue(any("餐廳（2026-12-04）" in message for message in messages))
        self.assertFalse(any("UPDATE trips SET" in call.args[0] for call in cursor.execute.call_args_list))
        connection.commit.assert_not_called()

    def test_failure_updating_items_rolls_back_trip_date(self):
        items = [{"itinerary_id": 11, "itinerary_date": date(2026, 12, 3), "title": "景點"}]
        _, connection, _, _ = self.post(
            {"start_date": "2026-12-05", "end_date": "2026-12-06"}, items, RuntimeError("write failed"),
        )
        connection.rollback.assert_called_once()
        connection.commit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
