import io
import os
import tempfile
import unittest
from datetime import date, timedelta
from unittest.mock import MagicMock, patch

from app import app
import line_photos
import trip_photos

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 64
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
TRIP = {"trip_id": 5, "member_role": "editor", "start_date": date(2026, 12, 15), "end_date": date(2026, 12, 20)}


class ImageStorageTests(unittest.TestCase):
    def test_detects_real_formats_not_extensions(self):
        self.assertEqual(trip_photos.detect_image_type(JPEG), "jpg")
        self.assertEqual(trip_photos.detect_image_type(PNG), "png")
        self.assertEqual(trip_photos.detect_image_type(b"GIF89a" + b"0" * 8), "gif")
        self.assertEqual(trip_photos.detect_image_type(b"RIFF1234WEBPVP8 "), "webp")
        self.assertIsNone(trip_photos.detect_image_type(b"<html>not an image</html>"))
        self.assertIsNone(trip_photos.detect_image_type(b"%PDF-1.4"))

    def test_save_and_delete_stays_inside_photo_folder(self):
        with tempfile.TemporaryDirectory() as static:
            path = trip_photos.save_image_bytes(JPEG, static)
            self.assertTrue(path.startswith("uploads/trip_photos/") and path.endswith(".jpg"))
            self.assertTrue(os.path.exists(os.path.join(static, *path.split("/"))))
            self.assertFalse(trip_photos.delete_image_file("uploads/other/x.jpg", static))
            self.assertFalse(trip_photos.delete_image_file("uploads/trip_photos/../../app.py", static))
            self.assertTrue(trip_photos.delete_image_file(path, static))
            self.assertFalse(os.path.exists(os.path.join(static, *path.split("/"))))

    def test_rejects_bad_files(self):
        with tempfile.TemporaryDirectory() as static:
            for bad in (b"", b"hello world", JPEG + b"0" * trip_photos.MAX_BYTES):
                with self.assertRaises(ValueError):
                    trip_photos.save_image_bytes(bad, static)


class WebRouteTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        with self.client.session_transaction() as session:
            session.update(user_id=1, role="member")
        self.cursor = MagicMock()
        self.connection = MagicMock()
        self.connection.cursor.return_value = self.cursor

    def post(self, url, data=None, trip=TRIP, **patches):
        with patch("blueprints.trip_photos.get_db_connection", return_value=self.connection), \
             patch("blueprints.trip_photos._member_access", return_value=trip), \
             patch("trip_photos.table_available", return_value=True), \
             patch("trip_photos.save_image_bytes", side_effect=patches.get("save", lambda data: "uploads/trip_photos/x.jpg")) as save, \
             patch("trip_photos.add_photo") as add, \
             patch("trip_photos.delete_image_file") as remove:
            response = self.client.post(url, data=data or {}, content_type="multipart/form-data")
        return response, save, add, remove

    def files(self, *names):
        return {"photos": [(io.BytesIO(JPEG), name) for name in names]}

    def test_editor_uploads_several_photos(self):
        response, save, add, _ = self.post("/member/trips/5/photos", self.files("a.jpg", "b.jpg"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(add.call_count, 2)
        self.connection.commit.assert_called_once()

    def test_viewer_cannot_upload(self):
        _, save, add, _ = self.post("/member/trips/5/photos", self.files("a.jpg"), trip=dict(TRIP, member_role="viewer"))
        add.assert_not_called()

    def test_non_member_cannot_upload(self):
        response, _, add, _ = self.post("/member/trips/5/photos", self.files("a.jpg"), trip=None)
        add.assert_not_called()

    def test_bad_file_is_reported_and_good_one_kept(self):
        def fake_save(data):
            if data != JPEG:
                raise ValueError("只支援 JPG、PNG、GIF、WEBP 圖片")
            return "uploads/trip_photos/ok.jpg"
        data = {"photos": [(io.BytesIO(JPEG), "ok.jpg"), (io.BytesIO(b"<script>"), "evil.jpg")]}
        _, save, add, _ = self.post("/member/trips/5/photos", data, save=fake_save)
        self.assertEqual(add.call_count, 1)

    def test_too_many_files(self):
        names = [f"{i}.jpg" for i in range(trip_photos.MAX_PER_UPLOAD + 1)]
        _, save, add, _ = self.post("/member/trips/5/photos", self.files(*names))
        add.assert_not_called()

    def delete(self, uploaded_by, trip):
        self.cursor.fetchone.return_value = {"photo_id": 9, "uploaded_by": uploaded_by, "image_path": "uploads/trip_photos/x.jpg"}
        return self.post("/member/trips/5/photos/9/delete", trip=trip)

    def test_delete_permissions(self):
        _, _, _, remove = self.delete(1, TRIP)  # 編輯者刪自己的
        remove.assert_called_once()
        _, _, _, remove = self.delete(2, TRIP)  # 編輯者不能刪別人的
        remove.assert_not_called()
        _, _, _, remove = self.delete(2, dict(TRIP, member_role="owner"))  # 建立者可以刪任何人的
        remove.assert_called_once()
        _, _, _, remove = self.delete(1, dict(TRIP, member_role="viewer"))  # 查看者不能刪
        remove.assert_not_called()


class LinePhotoTests(unittest.TestCase):
    def run_image(self, trips, state=None, message_id="111", saved_ok=True):
        connection = MagicMock()
        writes = []
        today = date.today()
        patches = [
            patch("line_photos.get_db_connection", return_value=connection),
            patch("line_photos._user", return_value={"user_id": 1}),
            patch("line_photos._editable_trips", return_value=trips),
            patch("line_photos._read_state", return_value=state or {"t": 0, "e": 0, "p": []}),
            patch("line_photos._write_state", side_effect=lambda cursor, uid, st: writes.append(st)),
            patch("line_photos._download", return_value=JPEG if saved_ok else None),
            patch("trip_photos.table_available", return_value=True),
            patch("trip_photos.save_image_bytes", return_value="uploads/trip_photos/l.jpg"),
            patch("trip_photos.add_photo"),
        ]
        for p in patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in patches])
        return line_photos.handle_image("Uabc", message_id), writes

    def trip(self, trip_id, name, start, end):
        return {"trip_id": trip_id, "trip_name": name, "start_date": start, "end_date": end}

    def test_single_editable_trip_saves_directly(self):
        today = date.today()
        reply, writes = self.run_image([self.trip(7, "東京行", today + timedelta(30), today + timedelta(35))])
        self.assertIn("已加入「東京行」相簿", reply)
        self.assertEqual(writes[-1]["t"], 7)
        self.assertEqual(writes[-1]["p"], [])

    def test_one_ongoing_trip_among_many_is_chosen(self):
        today = date.today()
        trips = [self.trip(1, "未來", today + timedelta(40), today + timedelta(45)),
                 self.trip(2, "進行中", today - timedelta(1), today + timedelta(2)),
                 self.trip(3, "過去", today - timedelta(60), today - timedelta(55))]
        reply, writes = self.run_image(trips)
        self.assertIn("進行中", reply)
        self.assertEqual(writes[-1]["t"], 2)

    def test_ambiguous_asks_once_and_remembers_photos(self):
        today = date.today()
        trips = [self.trip(1, "A", today + timedelta(10), today + timedelta(12)), self.trip(2, "B", today + timedelta(20), today + timedelta(22))]
        reply, writes = self.run_image(trips)
        self.assertEqual(reply["type"], "flex")
        self.assertEqual(writes[-1], {"t": 0, "e": 0, "p": ["111"]})
        reply, writes = self.run_image(trips, state={"t": 0, "e": 0, "p": ["111"]}, message_id="222")
        self.assertIsNone(reply)  # 第二張不再重複問
        self.assertEqual(writes[-1]["p"], ["111", "222"])

    def test_remembered_trip_is_used_until_expiry(self):
        import time
        today = date.today()
        trips = [self.trip(1, "A", today + timedelta(10), today + timedelta(12)), self.trip(2, "B", today + timedelta(20), today + timedelta(22))]
        reply, writes = self.run_image(trips, state={"t": 2, "e": int(time.time()) + 600, "p": []})
        self.assertIn("已加入「B」相簿", reply)
        reply, writes = self.run_image(trips, state={"t": 2, "e": int(time.time()) - 5, "p": []})
        self.assertEqual(reply["type"], "flex")  # 過期了又要重新問

    def test_no_editable_trip(self):
        reply, _ = self.run_image([])
        self.assertIn("沒有可以上傳照片的旅程", reply)

    def test_download_failure_is_reported(self):
        today = date.today()
        reply, _ = self.run_image([self.trip(7, "東京行", today, today)], saved_ok=False)
        self.assertIn("沒有存進去", reply)

    def test_postback_saves_pending_photos(self):
        import time
        today = date.today()
        written = []
        with patch("line_photos.get_db_connection", return_value=MagicMock()), \
             patch("line_photos._user", return_value={"user_id": 1}), \
             patch("line_photos._editable_trips", return_value=[self.trip(2, "B", today, today)]), \
             patch("line_photos._read_state", return_value={"t": 0, "e": 0, "p": ["1", "2", "3"]}), \
             patch("line_photos._write_state", side_effect=lambda c, u, s: written.append(s)), \
             patch("line_photos._download", return_value=JPEG), \
             patch("trip_photos.save_image_bytes", return_value="uploads/trip_photos/l.jpg"), \
             patch("trip_photos.add_photo") as add:
            reply = line_photos.handle_postback("Uabc", "linkphoto:2")
            self.assertIn("3 張", reply)
            self.assertEqual(add.call_count, 3)
            self.assertEqual(written[-1]["t"], 2)
            self.assertIsNone(line_photos.handle_postback("Uabc", "vote:1:2"))
            self.assertIn("不能", line_photos.handle_postback("Uabc", "linkphoto:99"))  # 不是自己可編輯的旅程

    def test_switch_command(self):
        self.assertTrue(line_photos.is_switch_command("換相簿"))
        self.assertTrue(line_photos.is_switch_command(" 相簿 "))
        self.assertFalse(line_photos.is_switch_command("記帳 午餐 200"))


if __name__ == "__main__":
    unittest.main()
