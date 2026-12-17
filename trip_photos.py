"""行程相簿：每趟行程自己的私人相簿(只有這趟行程的旅伴看得到)。

資料表 trip_photos(database/migrate_1201_trip_photos.sql)。照片可以從網站上傳，也可以從 LINE 傳給官方帳號。
圖片檔用「檔頭」判斷是不是真的圖片(不信任副檔名)，只收 JPG、PNG、GIF、WEBP。
"""
import os
import time
import uuid

from flask import current_app

MAX_BYTES = 10 * 1024 * 1024  # 單張上限 10MB
MAX_PER_UPLOAD = 20  # 網頁一次最多傳幾張
SUBFOLDER = "uploads/trip_photos"
TABLE_MISSING_MESSAGE = "行程相簿的資料表還沒建立，請系統管理員執行 database/migrate_1201_trip_photos.sql"

_table_ready = False
_table_checked_at = 0.0


def detect_image_type(data):
    """依檔頭判斷圖片格式，回傳 jpg / png / gif / webp，不是支援的圖片回傳 None。"""
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def save_image_bytes(data, static_folder=None):
    """把圖片位元組存到 static/uploads/trip_photos，回傳相對路徑；太大或不是圖片會丟 ValueError。"""
    if not data:
        raise ValueError("沒有收到圖片內容")
    if len(data) > MAX_BYTES:
        raise ValueError("圖片超過 10MB")
    extension = detect_image_type(data)
    if not extension:
        raise ValueError("只支援 JPG、PNG、GIF、WEBP 圖片")
    folder = os.path.join(static_folder or current_app.static_folder, *SUBFOLDER.split("/"))
    os.makedirs(folder, exist_ok=True)
    name = f"{uuid.uuid4().hex}.{extension}"
    with open(os.path.join(folder, name), "wb") as handle:
        handle.write(data)
    return f"{SUBFOLDER}/{name}"


def delete_image_file(image_path, static_folder=None):
    """刪掉相簿的圖片檔；只允許刪 uploads/trip_photos 底下的檔案，路徑不對一律不動。"""
    if not image_path or not image_path.startswith(SUBFOLDER + "/") or ".." in image_path:
        return False
    path = os.path.join(static_folder or current_app.static_folder, *image_path.split("/"))
    try:
        os.remove(path)
        return True
    except OSError:
        return False


def table_available(cursor):
    global _table_ready, _table_checked_at
    if _table_ready:
        return True
    if time.time() - _table_checked_at < 60:
        return False
    _table_checked_at = time.time()
    try:
        cursor.execute("SELECT 1 FROM trip_photos LIMIT 0")
        cursor.fetchall()
        _table_ready = True
    except Exception:
        _table_ready = False
    return _table_ready


def load_for_trip(cursor, trip_id):
    """這趟行程的照片，新的在前；資料表還沒建立回傳 None。"""
    if not table_available(cursor):
        return None
    cursor.execute(
        """SELECT p.photo_id, p.uploaded_by, p.image_path, p.caption, p.source, p.created_at, u.nickname, u.full_name
           FROM trip_photos p JOIN users u ON u.user_id = p.uploaded_by
           WHERE p.trip_id = %s ORDER BY p.created_at DESC, p.photo_id DESC""", (trip_id,))
    return cursor.fetchall()


def add_photo(cursor, trip_id, user_id, image_path, source="web", caption=None):
    cursor.execute(
        "INSERT INTO trip_photos (trip_id, uploaded_by, image_path, caption, source) VALUES (%s,%s,%s,%s,%s)",
        (trip_id, user_id, image_path, (caption or "").strip()[:200] or None, source))
    return cursor.lastrowid


def trip_albums_for_user(cursor, user_id):
    """我參加的行程裡，有照片的行程相簿(給「旅遊相簿」頁的「我的行程相簿」用)：行程名稱、張數、封面(最新一張)。"""
    if not table_available(cursor):
        return []
    cursor.execute(
        """SELECT t.trip_id, t.trip_name, t.start_date, t.end_date, COUNT(p.photo_id) AS photo_count,
                  (SELECT p2.image_path FROM trip_photos p2 WHERE p2.trip_id = t.trip_id
                   ORDER BY p2.created_at DESC, p2.photo_id DESC LIMIT 1) AS cover_path
           FROM trips t
           JOIN trip_members tm ON tm.trip_id = t.trip_id AND tm.user_id = %s AND tm.join_status = 'accepted'
           JOIN trip_photos p ON p.trip_id = t.trip_id
           WHERE t.deleted_at IS NULL
           GROUP BY t.trip_id, t.trip_name, t.start_date, t.end_date
           ORDER BY MAX(p.created_at) DESC""", (user_id,))
    return cursor.fetchall()
