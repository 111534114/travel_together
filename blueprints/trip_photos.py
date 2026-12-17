"""行程相簿的網址(行程頁「相簿」分頁用)。

- POST /member/trips/<id>/photos                  上傳照片(建立者、編輯者；查看者只能看)
- POST /member/trips/<id>/photos/<photo_id>/delete  刪除照片(行程建立者，或編輯者刪自己傳的)
"""
from flask import Blueprint, flash, redirect, request, session, url_for

import trip_photos
from auth import login_required
from blueprints.member import _can_edit, _member_access
from db import get_db_connection

trip_photos_bp = Blueprint("trip_photos", __name__, url_prefix="/member/trips/<int:trip_id>/photos")


def _back(trip_id):
    return redirect(url_for("member.trip_detail", trip_id=trip_id) + "#album")


@trip_photos_bp.route("", methods=["POST"])
@login_required("member")
def upload(trip_id):
    files = [f for f in request.files.getlist("photos") if f and f.filename]
    if not files:
        flash("請先選擇要上傳的照片。", "error"); return _back(trip_id)
    if len(files) > trip_photos.MAX_PER_UPLOAD:
        flash(f"一次最多上傳 {trip_photos.MAX_PER_UPLOAD} 張照片。", "error"); return _back(trip_id)
    connection = get_db_connection()
    if connection is None:
        flash("目前無法連線資料庫，請稍後再試。", "error"); return _back(trip_id)
    cursor = connection.cursor(dictionary=True)
    saved_paths = []
    try:
        trip = _member_access(cursor, trip_id, session["user_id"])
        if not trip:
            flash("你沒有這趟行程的權限。", "error"); return redirect(url_for("member.dashboard"))
        if not _can_edit(trip):
            flash("查看者只能瀏覽相簿，不能上傳照片。", "error"); return _back(trip_id)
        if not trip_photos.table_available(cursor):
            flash(trip_photos.TABLE_MISSING_MESSAGE, "error"); return _back(trip_id)
        caption = request.form.get("caption", "")
        failed = []
        for file_storage in files:
            try:
                path = trip_photos.save_image_bytes(file_storage.read(trip_photos.MAX_BYTES + 1))
            except ValueError as error:
                failed.append(f"{file_storage.filename}（{error}）")
                continue
            saved_paths.append(path)
            trip_photos.add_photo(cursor, trip_id, session["user_id"], path, "web", caption)
        connection.commit()
        if saved_paths:
            flash(f"已上傳 {len(saved_paths)} 張照片到行程相簿。", "success")
        if failed:
            flash("這些檔案沒有上傳：" + "、".join(failed), "error")
    except Exception:
        connection.rollback()
        for path in saved_paths:
            trip_photos.delete_image_file(path)  # 資料庫寫入失敗，把已經存下來的圖片檔清掉
        flash("上傳照片失敗，請稍後再試。", "error")
    finally:
        cursor.close(); connection.close()
    return _back(trip_id)


@trip_photos_bp.route("/<int:photo_id>/delete", methods=["POST"])
@login_required("member")
def delete(trip_id, photo_id):
    connection = get_db_connection()
    if connection is None:
        flash("目前無法連線資料庫，請稍後再試。", "error"); return _back(trip_id)
    cursor = connection.cursor(dictionary=True)
    try:
        trip = _member_access(cursor, trip_id, session["user_id"])
        if not trip:
            flash("你沒有這趟行程的權限。", "error"); return redirect(url_for("member.dashboard"))
        cursor.execute("SELECT photo_id, uploaded_by, image_path FROM trip_photos WHERE photo_id=%s AND trip_id=%s", (photo_id, trip_id))
        photo = cursor.fetchone()
        is_owner = trip["member_role"] == "owner"
        if not photo:
            flash("找不到這張照片。", "error")
        elif not (is_owner or (_can_edit(trip) and photo["uploaded_by"] == session["user_id"])):
            flash("只有上傳者或行程建立者可以刪除這張照片。", "error")
        else:
            cursor.execute("DELETE FROM trip_photos WHERE photo_id=%s", (photo_id,))
            connection.commit()
            trip_photos.delete_image_file(photo["image_path"])
            flash("照片已刪除。", "success")
    except Exception:
        connection.rollback(); flash("刪除照片失敗，請稍後再試。", "error")
    finally:
        cursor.close(); connection.close()
    return _back(trip_id)
