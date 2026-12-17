import unittest
from datetime import date
from unittest.mock import MagicMock, patch

from app import app

TRIP = {"trip_id": 5, "member_role": "editor", "start_date": date(2026, 12, 15), "end_date": date(2026, 12, 20)}
HOURS = {"park_name": "日本環球影城（Universal Studios Japan）", "date": "2026-12-17", "opening_time": "09:00", "closing_time": "20:30"}


class AddParkHoursTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        with self.client.session_transaction() as session:
            session.update(user_id=1, role="member")
        self.cursor = MagicMock()
        self.connection = MagicMock()
        self.connection.cursor.return_value = self.cursor

    def post(self, hours=HOURS, trip=TRIP, duplicate=False, **form):
        data = {"park": "abc", "date": "2026-12-17", **form}
        self.cursor.fetchone.side_effect = [{"itinerary_id": 9}] if duplicate else [None, {"next_order": 4}]
        with patch("blueprints.member._connection_or_home", return_value=self.connection), \
             patch("blueprints.member._member_access", return_value=trip), \
             patch("blueprints.member.theme_parks.get_park_hours", return_value=hours):
            return self.client.post("/member/trips/5/park-hours/add", data=data, follow_redirects=False)

    def inserts(self):
        return [call for call in self.cursor.execute.call_args_list if "INSERT INTO itineraries" in call.args[0]]

    def test_adds_amusement_park_item_with_server_side_hours(self):
        response = self.post()
        self.assertEqual(response.status_code, 302)
        insert = self.inserts()[0].args[1]
        self.assertEqual(insert, (5, 1, "2026-12-17", "日本環球影城", "09:00", "20:30", 4))  # 中文名稱、開園／閉園時間
        self.connection.commit.assert_called_once()

    def test_ignores_times_sent_by_browser(self):
        self.post(start_time="03:00", end_time="23:59")
        self.assertEqual(self.inserts()[0].args[1][4:6], ("09:00", "20:30"))

    def test_rejects_date_outside_trip(self):
        self.post(date="2026-12-25")
        self.assertEqual(self.inserts(), [])

    def test_rejects_when_hours_not_found(self):
        self.post(hours=None)
        self.assertEqual(self.inserts(), [])

    def test_does_not_add_duplicate(self):
        self.post(duplicate=True)
        self.assertEqual(self.inserts(), [])

    def test_viewer_cannot_add(self):
        self.post(trip=dict(TRIP, member_role="viewer"))
        self.assertEqual(self.inserts(), [])


if __name__ == "__main__":
    unittest.main()
