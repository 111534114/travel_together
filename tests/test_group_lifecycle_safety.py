"""揪團生命週期：刪除保護、截止狀態、取消與中止。"""

from datetime import date, datetime
import unittest
from unittest.mock import MagicMock, patch

from flask import session

from app import app
from blueprints.friend_groups import (
    _group_display_status, _group_lifecycle_events, _record_group_event,
    apply_group, cancel_group, delete_group, interrupt_group,
)


class GroupLifecycleSafetyTests(unittest.TestCase):
    def _request(self, path, handler, cursor, data=None):
        connection = MagicMock()
        connection.cursor.return_value = cursor
        with app.test_request_context(path, method="POST", data=data or {}):
            session.update(user_id=1, role="member")
            with patch("blueprints.friend_groups._connection_or_home", return_value=connection):
                result = handler(8)
        return result, connection

    def test_delete_rejects_any_past_application(self):
        cursor = MagicMock()
        cursor.fetchone.side_effect = [
            {"host_user_id": 1, "status": "cancelled", "event_date": date(2099, 1, 1), "start_time": "09:00"},
            {"applications": 1, "photos": 0, "reviews": 0, "trip_reviews": 0, "reports": 0},
        ]
        result, connection = self._request("/member/friend-groups/groups/8/delete", delete_group, cursor)
        self.assertEqual(result.status_code, 302)
        self.assertFalse(any("DELETE FROM friend_groups" in call.args[0] for call in cursor.execute.call_args_list))
        connection.commit.assert_not_called()

    def test_started_group_cannot_use_cancel_or_delete(self):
        group = {"host_user_id": 1, "status": "open", "event_date": date(2026, 11, 30),
                 "start_time": "09:00", "title": "宜蘭行", "trip_id": 9}
        with patch("blueprints.friend_groups._taipei_now", return_value=datetime(2026, 11, 30, 12)):
            cursor = MagicMock()
            cursor.fetchone.return_value = group
            _, connection = self._request("/member/friend-groups/groups/8/cancel", cancel_group, cursor,
                                          {"reason": "天氣不佳"})
            connection.commit.assert_not_called()
            self.assertFalse(any("UPDATE friend_groups" in call.args[0] for call in cursor.execute.call_args_list))

    def test_interrupt_keeps_joined_trip_access_and_records_reason(self):
        cursor = MagicMock()
        cursor.fetchone.return_value = {
            "host_user_id": 1, "status": "open", "event_date": date(2026, 11, 30),
            "end_date": None, "start_time": "09:00", "end_time": "18:00",
            "title": "宜蘭行", "trip_id": 9,
        }
        cursor.fetchall.return_value = [{"user_id": 2, "status": "approved"},
                                         {"user_id": 3, "status": "pending"}]
        with patch("blueprints.friend_groups._taipei_now", return_value=datetime(2026, 11, 30, 12)), \
             patch("blueprints.friend_groups.send_notification") as notify, \
             patch("blueprints.friend_groups._interrupted_status_supported", return_value=True), \
             patch("blueprints.friend_groups._lifecycle_table_exists", return_value=True):
            _, connection = self._request("/member/friend-groups/groups/8/interrupt", interrupt_group, cursor,
                                          {"reason": "現場天候不佳"})
        sql = "\n".join(call.args[0] for call in cursor.execute.call_args_list)
        self.assertIn("status='interrupted'", sql)
        self.assertIn("INSERT INTO friend_group_lifecycle_events", sql)
        self.assertNotIn("join_status='removed'", sql)
        self.assertEqual(notify.call_count, 2)
        connection.commit.assert_called_once()

    def test_registration_label_uses_deadline(self):
        group = {"status": "open", "event_date": date(2026, 12, 5), "end_date": None, "end_time": None}
        self.assertEqual(_group_display_status(group, date(2026, 12, 2), datetime(2026, 12, 2, 23, 59)), "開放報名")
        self.assertEqual(_group_display_status(group, date(2026, 12, 2), datetime(2026, 12, 3, 0, 0)),
                         "報名已截止，等待主揪確認")

    def test_application_locks_group_and_rechecks_formation(self):
        cursor = MagicMock()
        cursor.fetchone.side_effect = [
            {"group_id": 8, "status": "open", "host_user_id": 2, "event_date": date(2099, 1, 5)},
            {"setting_value": "formed"},
        ]
        with patch("blueprints.friend_groups._can_use_groups", return_value=True), \
             patch("blueprints.friend_groups._registration_deadline", return_value=date(2099, 1, 3)):
            _, connection = self._request("/member/friend-groups/groups/8/apply", apply_group, cursor)
        sql = "\n".join(call.args[0] for call in cursor.execute.call_args_list)
        self.assertIn("status='open' FOR UPDATE", sql)
        self.assertNotIn("INSERT INTO friend_group_members", sql)
        connection.commit.assert_not_called()

    def test_reason_is_preserved_before_database_migration(self):
        cursor = MagicMock()
        cursor.fetchone.side_effect = [None, None]
        with patch("blueprints.friend_groups._taipei_now", return_value=datetime(2026, 11, 30, 12)):
            _record_group_event(cursor, 8, 1, "cancelled", "天氣不佳")
        sql = "\n".join(call.args[0] for call in cursor.execute.call_args_list)
        self.assertIn("INSERT INTO app_settings", sql)
        saved_events = cursor.execute.call_args.args[1][1]
        self.assertIn("天氣不佳", saved_events)

        cursor = MagicMock()
        cursor.fetchone.side_effect = [None, {"setting_value": saved_events}]
        self.assertEqual(_group_lifecycle_events(cursor, 8)[0]["reason"], "天氣不佳")


if __name__ == "__main__":
    unittest.main()
