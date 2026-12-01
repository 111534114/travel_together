import unittest
from datetime import date, datetime, timedelta
from unittest.mock import MagicMock, patch

from flask import render_template

from app import app
from blueprints.friend_groups import (_event_registration_deadline, _event_registration_open,
                                     _official_event_current, _official_event_finished)
from blueprints.friend_groups_admin import _parse_registration_deadline


class OfficialEventDeadlineTests(unittest.TestCase):
    def test_cutoff_is_exclusive_and_defaults_to_event_start(self):
        event = {
            "event_date": date(2026, 12, 5), "start_time": timedelta(hours=9, minutes=30),
            "registration_deadline": None, "status": "open",
        }
        self.assertEqual(_event_registration_deadline(event), datetime(2026, 12, 5, 9, 30))
        self.assertTrue(_event_registration_open(event, datetime(2026, 12, 5, 9, 29)))
        self.assertFalse(_event_registration_open(event, datetime(2026, 12, 5, 9, 30)))
        event["registration_deadline"] = datetime(2026, 12, 4, 18)
        self.assertFalse(_event_registration_open(event, datetime(2026, 12, 4, 18)))

    def test_admin_deadline_must_precede_activity(self):
        form = {"event_date": "2026-12-05", "start_time": "09:30", "registration_deadline": "2026-12-04T18:00"}
        self.assertEqual(_parse_registration_deadline(form), (datetime(2026, 12, 4, 18), None))
        form["registration_deadline"] = "2026-12-05T09:30"
        self.assertIsNotNone(_parse_registration_deadline(form)[1])

    def test_event_list_keeps_registerable_events_visible(self):
        event = {"registration_open": True, "my_status": None, "capacity": 10, "registered_count": 2}
        self.assertTrue(_official_event_current(event))
        event["my_status"] = "attended"
        self.assertFalse(_official_event_current(event))
        event["my_status"] = None
        event["registered_count"] = 10
        self.assertFalse(_official_event_current(event))
        event["my_status"] = "registered"
        self.assertTrue(_official_event_current(event))
        event["registration_open"] = False
        self.assertFalse(_official_event_current(event))
        event["registration_open"] = True
        event["event_ended"] = True
        self.assertFalse(_official_event_current(event))

        activity = {"event_date": date(2026, 12, 5), "end_time": timedelta(hours=18)}
        self.assertFalse(_official_event_finished(activity, datetime(2026, 12, 5, 17, 59)))
        self.assertTrue(_official_event_finished(activity, datetime(2026, 12, 5, 18)))

    def test_older_events_are_inside_collapsed_section(self):
        current = {"event_id": 1, "title": "可報名活動", "event_date": date(2026, 12, 8),
                   "start_time": None, "registration_deadline_display": "2026/12/07 18:00",
                   "location": "台北", "registered_count": 1, "capacity": 10, "description": "",
                   "schedule": [], "my_status": None, "registration_open": True, "event_ended": False}
        previous = {**current, "event_id": 2, "title": "已結束活動", "event_date": date(2026, 11, 1),
                    "registration_open": False, "event_ended": True}
        with app.test_request_context("/member/friend-groups/#friend-groups"):
            page = render_template(
                "member/friend_groups/index.html", friend_group_on=True, line_bound=True,
                application={"status": "approved"}, unlocked=False, checked_in_today=False,
                profile=None, current_events=[current], previous_events=[previous],
                my_groups=[], browse_groups=[], joined_groups=[], my_member_groups=[],
                filters={"region": "", "date": "", "budget": "", "available": False},
            )
        self.assertLess(page.index("可報名活動"), page.index('id="past-official-events"'))
        self.assertGreater(page.index("已結束活動"), page.index('id="past-official-events"'))
        self.assertIn("查看更多已截止、已報到或已結束的官方活動", page)

    def test_expired_registration_cannot_insert_participant(self):
        client = app.test_client()
        with client.session_transaction() as session:
            session["user_id"] = 7
            session["role"] = "member"
        cursor = MagicMock()
        cursor.fetchone.return_value = {
            "event_id": 3, "status": "open", "event_date": date(2026, 12, 5),
            "start_time": timedelta(hours=9, minutes=30),
            "registration_deadline": datetime(2026, 12, 4, 18), "capacity": 10,
        }
        connection = MagicMock()
        connection.cursor.return_value = cursor
        with patch("blueprints.friend_groups._connection_or_home", return_value=connection), \
             patch("blueprints.friend_groups._latest_application", return_value={"status": "approved"}), \
             patch("blueprints.friend_groups._event_registration_open", return_value=False):
            response = client.post("/member/friend-groups/events/3/register")
        self.assertEqual(response.status_code, 302)
        statements = "\n".join(str(call.args[0]) for call in cursor.execute.call_args_list)
        self.assertNotIn("INSERT INTO friend_group_event_participants", statements)
        connection.commit.assert_not_called()

    def test_templates_compile(self):
        for name in (
            "content_admin/friend_groups/event_form.html",
            "content_admin/friend_groups/events_list.html",
            "member/friend_groups/index.html",
            "member/friend_groups/event_detail.html",
        ):
            with self.subTest(name=name):
                self.assertIsNotNone(app.jinja_env.get_template(name))


if __name__ == "__main__":
    unittest.main()
