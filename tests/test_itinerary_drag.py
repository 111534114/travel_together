import unittest
from datetime import date
from unittest.mock import MagicMock, patch

from app import app

TRIP = {"trip_id": 21, "trip_name": "台北", "member_role": "owner", "start_date": date(2026, 11, 11), "end_date": date(2026, 11, 15)}


def run(path, body, fetchall=(), fetchone=(), trip=TRIP):
    cursor = MagicMock()
    cursor.fetchall.side_effect = list(fetchall)
    cursor.fetchone.side_effect = list(fetchone)
    cursor.lastrowid = 99
    connection = MagicMock()
    connection.cursor.return_value = cursor
    client = app.test_client()
    with client.session_transaction() as s:
        s.update(user_id=4, role="member")
    with patch("blueprints.member.get_db_connection", return_value=connection), \
         patch("blueprints.member._member_access", return_value=trip), \
         patch("blueprints.member._can_edit", return_value=bool(trip)):
        response = client.post(path, json=body)
    return response, cursor, connection


def sql_calls(cursor, prefix):
    return [c.args for c in cursor.execute.call_args_list if c.args[0].strip().startswith(prefix)]


class MoveBetweenDaysTests(unittest.TestCase):
    URL = "/member/trips/21/itinerary/reorder"

    def test_same_day_reorder_still_works(self):
        response, cursor, connection = run(self.URL, {"itinerary_date": "2026-11-12", "ordered_ids": [3, 1, 2]},
                                           fetchall=[[{"itinerary_id": 1}, {"itinerary_id": 2}, {"itinerary_id": 3}]])
        self.assertTrue(response.get_json()["ok"])
        self.assertEqual([c[1][0] for c in sql_calls(cursor, "UPDATE itineraries SET sort_order")], [1, 2, 3])
        self.assertFalse(sql_calls(cursor, "UPDATE itineraries SET itinerary_date"))
        connection.commit.assert_called_once()

    def test_item_dragged_from_another_day_changes_date(self):
        response, cursor, _ = run(self.URL, {"itinerary_date": "2026-11-13", "ordered_ids": [5, 7], "moved_id": 7},
                                  fetchall=[[{"itinerary_id": 5}]],
                                  fetchone=[{"itinerary_id": 7, "itinerary_date": date(2026, 11, 12)}])
        self.assertTrue(response.get_json()["ok"])
        moved = sql_calls(cursor, "UPDATE itineraries SET itinerary_date")
        self.assertEqual(moved[0][1], (date(2026, 11, 13), 7, 21))

    def test_moving_to_empty_day(self):
        response, cursor, _ = run(self.URL, {"itinerary_date": "2026-11-14", "ordered_ids": [7], "moved_id": 7},
                                  fetchall=[[]], fetchone=[{"itinerary_id": 7, "itinerary_date": date(2026, 11, 12)}])
        self.assertTrue(response.get_json()["ok"])

    def test_item_from_other_trip_is_refused(self):
        response, _, connection = run(self.URL, {"itinerary_date": "2026-11-13", "ordered_ids": [5, 7], "moved_id": 7},
                                      fetchall=[[{"itinerary_id": 5}]], fetchone=[None])
        self.assertEqual(response.status_code, 409)
        connection.commit.assert_not_called()

    def test_day_outside_trip_is_refused(self):
        response, _, connection = run(self.URL, {"itinerary_date": "2026-12-25", "ordered_ids": [7], "moved_id": 7})
        self.assertEqual(response.status_code, 400)
        connection.commit.assert_not_called()

    def test_viewer_cannot_move(self):
        response, _, _ = run(self.URL, {"itinerary_date": "2026-11-13", "ordered_ids": [7]}, trip=None)
        self.assertEqual(response.status_code, 403)


class DropAttractionTests(unittest.TestCase):
    URL = "/member/trips/21/itinerary/drop-attraction"
    ATTRACTION = {"name": "台北101", "address": "信義路五段7號", "ticket_price": 600}

    def test_dropped_card_is_added_at_position_without_time(self):
        response, cursor, connection = run(self.URL, {"attraction_id": 1, "itinerary_date": "2026-11-12", "position": 1},
                                           fetchone=[self.ATTRACTION],
                                           fetchall=[[{"itinerary_id": 10}, {"itinerary_id": 11}]])
        self.assertTrue(response.get_json()["ok"])
        insert = sql_calls(cursor, "INSERT INTO itineraries")[0]
        self.assertIn("NULL,NULL,FALSE", insert[0])  # 先不設定時間
        self.assertEqual(insert[1], (21, 4, date(2026, 11, 12), "台北101", "信義路五段7號", 600, 1))
        order = [c[1][1] for c in sql_calls(cursor, "UPDATE itineraries SET sort_order")]
        self.assertEqual(order, [10, 99, 11])  # 放在第 1 個後面
        connection.commit.assert_called_once()

    def test_position_past_end_goes_last(self):
        response, cursor, _ = run(self.URL, {"attraction_id": 1, "itinerary_date": "2026-11-12", "position": 50},
                                  fetchone=[self.ATTRACTION], fetchall=[[{"itinerary_id": 10}]])
        self.assertEqual([c[1][1] for c in sql_calls(cursor, "UPDATE itineraries SET sort_order")], [10, 99])

    def test_missing_attraction(self):
        response, _, connection = run(self.URL, {"attraction_id": 1, "itinerary_date": "2026-11-12", "position": 0},
                                      fetchone=[None])
        self.assertEqual(response.status_code, 404)
        connection.commit.assert_not_called()

    def test_outside_trip_dates_and_no_permission(self):
        response, _, _ = run(self.URL, {"attraction_id": 1, "itinerary_date": "2026-12-25", "position": 0})
        self.assertEqual(response.status_code, 400)
        response, _, _ = run(self.URL, {"attraction_id": 1, "itinerary_date": "2026-11-12", "position": 0}, trip=None)
        self.assertEqual(response.status_code, 403)

    def test_bad_input(self):
        response, _, _ = run(self.URL, {"attraction_id": "abc", "itinerary_date": "2026-11-12"})
        self.assertEqual(response.status_code, 400)


if __name__ == "__main__":
    unittest.main()
