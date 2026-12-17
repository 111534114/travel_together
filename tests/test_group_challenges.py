import io
import json
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from flask import Flask, render_template, session
from blueprints import friend_groups as groups


class ChallengeTest(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__,
                         template_folder=str(Path(__file__).resolve().parents[1] / "templates"))
        self.app.secret_key = "test"
        self.app.register_blueprint(groups.friend_groups_bp)
        self.client = self.app.test_client()
        self.tasks = []
        self.group = dict(group_id=1, host_user_id=1, status="open", trip_id=None, title="宜蘭一日遊")

    def submit(self, user, action, **data):
        with self.client.session_transaction() as state:
            state.update(role="member", user_id=user, challenge_token="test")
        db = MagicMock()
        cursor = db.cursor.return_value
        cursor.lastrowid = 66
        cursor.fetchall.return_value = [{"user_id": 2}, {"user_id": 3}]
        cursor.fetchone.side_effect = [self.group, {"setting_value": json.dumps(self.tasks)}]
        if self.tasks:
            data.setdefault("challenge_id", self.tasks[0]["challenge_id"])
        with patch.object(groups, "get_db_connection", return_value=None), patch.object(
                groups, "_connection_or_home", return_value=db), patch.object(
                groups, "_active_group_access", return_value=self.group if user else None):
            response = self.client.post("/member/friend-groups/groups/1/challenges",
                                        data=dict(action=action, token="test", **data))
        if db.commit.called:
            self.tasks = json.loads(cursor.execute.call_args.args[1][1])
        return response.status_code

    @patch.object(groups, "send_notification")
    def test_notify_on_creation_only(self, notify):
        self.group["trip_id"] = 17
        self.assertEqual(self.submit(1, "add", title="全團合照"), 302)
        self.assertEqual([call.args[1] for call in notify.call_args_list], [2, 3])
        args = notify.call_args.args
        self.assertEqual(args[2], "friend_group")
        self.assertIn("宜蘭一日遊", args[5])
        self.assertIn("全團合照", args[5])
        self.assertEqual(args[6], "/member/friend-groups/groups/1#challenges")
        notify.reset_mock()
        self.submit(1, "edit", title="合照")
        self.submit(2, "complete")
        notify.assert_not_called()

    def test_permissions_and_lifecycle(self):
        self.assertEqual(self.submit(2, "add", title="a"), 403)
        self.assertEqual(self.submit(1, "add", title="a"), 302)
        self.assertEqual(self.submit(1, "edit", title="合照"), 302)
        self.assertEqual(self.tasks[0]["title"], "合照")
        self.assertEqual(self.submit(0, "complete"), 403)
        self.assertEqual(self.submit(2, "complete"), 302)
        self.submit(3, "complete")
        self.assertEqual(self.tasks[0]["completed_by"], 2)
        with self.app.test_request_context():
            session.update(user_id=2, challenge_token="test")
            html = render_template("member/friend_groups/_challenges.html",
                                   group=self.group, is_host=False, challenges=self.tasks)
            self.assertIn("全團達陣", html)
            self.assertNotIn("新增挑戰", html)
        self.assertEqual(self.submit(3, "undo"), 403)
        self.submit(2, "undo")
        self.assertIsNone(self.tasks[0]["completed_at"])
        self.assertEqual(self.submit(2, "delete"), 403)
        self.submit(1, "delete")
        self.assertEqual(self.tasks, [])

    def test_optional_photo(self):
        self.submit(1, "add", title="公園")
        self.submit(2, "complete", photo=(io.BytesIO(b"invalid"), "bad.jpg"))
        self.assertIsNone(self.tasks[0]["completed_at"])
        with patch.object(groups.os, "makedirs"), patch.object(groups, "open", create=True) as output:
            self.submit(2, "complete", photo=(io.BytesIO(b"GIF89a"), "photo.gif"))
            output.return_value.__enter__.return_value.write.assert_called_once_with(b"GIF89a")
        self.assertEqual(self.tasks[0]["photo_id"], 66)
