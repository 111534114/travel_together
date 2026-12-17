import unittest
from unittest.mock import MagicMock, patch

from app import app


class BulkDeleteTripsTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        with self.client.session_transaction() as session:
            session.update(user_id=1, role="member")
        self.cursor = MagicMock()
        self.connection = MagicMock()
        self.connection.cursor.return_value = self.cursor

    def post(self, ids, owned=()):
        self.cursor.fetchall.return_value = [{"trip_id": i} for i in owned]
        with patch("blueprints.member._connection_or_home", return_value=self.connection):
            return self.client.post("/member/trips/bulk-delete", data={"trip_ids": ids})

    def updates(self):
        return [c.args for c in self.cursor.execute.call_args_list if c.args[0].startswith("UPDATE trips")]

    def test_soft_deletes_only_owned_trips(self):
        response = self.post(["3", "4", "5", "3", "abc"], owned=(3, 5))  # 4 不是自己建立的
        self.assertIn("#trip-trash", response.location)
        sql, params = self.updates()[0]
        self.assertIn("deleted_at=NOW()", sql)
        self.assertEqual(params, (1, 3, 5, 1))
        self.assertIn("owner_id=%s", self.cursor.execute.call_args_list[0].args[0])
        self.assertEqual(self.cursor.execute.call_args_list[0].args[1], (3, 4, 5, 1))  # 重複、非數字先濾掉
        self.connection.commit.assert_called_once()

    def test_nothing_owned_changes_nothing(self):
        self.post(["4"], owned=())
        self.assertEqual(self.updates(), [])

    def test_empty_selection(self):
        self.post([])
        self.cursor.execute.assert_not_called()


class BulkDeleteItineraryTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        with self.client.session_transaction() as session:
            session.update(user_id=1, role="member")
        self.cursor = MagicMock()
        self.cursor.rowcount = 2
        self.connection = MagicMock()
        self.connection.cursor.return_value = self.cursor

    def post(self, ids, role="editor"):
        with patch("blueprints.member._connection_or_home", return_value=self.connection), \
             patch("blueprints.member._member_access", return_value={"trip_id": 5, "member_role": role}):
            return self.client.post("/member/trips/5/itinerary/bulk-delete", data={"itinerary_ids": ids})

    def deletes(self):
        return [c.args for c in self.cursor.execute.call_args_list if c.args[0].startswith("DELETE FROM itineraries")]

    def test_editor_deletes_only_within_this_trip(self):
        self.post(["7", "8", "7", "x"])
        sql, params = self.deletes()[0]
        self.assertIn("AND trip_id=%s", sql)
        self.assertEqual(params, (7, 8, 5))
        self.connection.commit.assert_called_once()

    def test_viewer_cannot_delete(self):
        self.post(["7"], role="viewer")
        self.assertEqual(self.deletes(), [])

    def test_empty_selection(self):
        self.post([])
        self.assertEqual(self.deletes(), [])


if __name__ == "__main__":
    unittest.main()
