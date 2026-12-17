import os
import re
from datetime import datetime

from flask import Blueprint, current_app, flash, redirect, render_template, request, send_file, session, url_for

from activity_log import log_action
from auth import login_required
from db import get_db_connection
from notification_preferences import send_notification
from chat_moderation import REMOVED_CHAT_CONTENT, SETTING_KEY, parse_terms, remove_trip_message
from blueprints.friend_groups import _event_registration_deadline, _event_registration_open, _event_start_datetime, _has_attended_event, _international_candidate_reviews, _latest_application

friend_groups_admin_bp = Blueprint("friend_groups_admin", __name__, url_prefix="/content-admin/friend-groups")

PAGE_SIZE = 20

APPLICATION_STATUS_LABELS = {"pending": "待審核", "approved": "已核准", "rejected": "已退回"}
EVENT_STATUS_LABELS = {"open": "開放中", "closed": "已關閉", "cancelled": "已取消"}

TRAVELER_TYPE_NAMES = {
    ("relaxed", "group"): "悠閒派對咖",
    ("relaxed", "small_group"): "悠閒知己型",
    ("relaxed", "solo"): "悠閒漫遊者",
    ("balanced", "group"): "均衡社交家",
    ("balanced", "small_group"): "均衡旅伴",
    ("balanced", "solo"): "均衡獨行俠",
    ("packed", "group"): "熱血團長",
    ("packed", "small_group"): "熱血戰友",
    ("packed", "solo"): "熱血特種兵",
}


def _format_time(value):
    if value is None:
        return None
    total_seconds = int(value.total_seconds())
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def _feature_enabled(cursor):
    cursor.execute("SELECT setting_value FROM app_settings WHERE setting_key='friend_group_enabled'")
    row = cursor.fetchone()
    return bool(row) and row["setting_value"] == "1"


def _parsed_event_items(form):
    starts = form.getlist("item_start_time[]")
    ends = form.getlist("item_end_time[]")
    titles = form.getlist("item_title[]")
    locations = form.getlist("item_location[]")
    items = []
    for start_time, end_time, title, location in zip(starts, ends, titles, locations):
        title = title.strip()
        if not title or not start_time:
            continue
        items.append((start_time, end_time or None, title, location.strip() or None))
    return items


def _save_event_items(cursor, event_id, items):
    cursor.execute("DELETE FROM friend_group_event_items WHERE event_id=%s", (event_id,))
    for sort_order, (start_time, end_time, title, location) in enumerate(items):
        cursor.execute("""
            INSERT INTO friend_group_event_items (event_id, start_time, end_time, title, location, sort_order)
            VALUES (%s,%s,%s,%s,%s,%s)
        """, (event_id, start_time, end_time, title, location, sort_order))


def _parse_registration_deadline(form):
    """管理員輸入的是台灣當地時間，截止必須早於活動開始。"""
    try:
        event_start = _event_start_datetime({
            "event_date": form.get("event_date", "").strip(),
            "start_time": form.get("start_time", "").strip() or None,
        })
        raw = form.get("registration_deadline", "").strip()
        deadline = datetime.strptime(raw, "%Y-%m-%dT%H:%M") if raw else None
    except ValueError:
        return None, "請填寫有效的活動日期、開始時間與報名截止時間。"
    if deadline is not None and deadline >= event_start:
        return None, "報名截止時間必須早於活動開始；若同一天截止，請先填寫活動開始時間。"
    return deadline, None


@friend_groups_admin_bp.route("/applications")
@login_required("content_admin")
def list_applications():
    status = request.args.get("status", "pending").strip()
    keyword = request.args.get("keyword", "").strip()[:100]  # 搜尋申請人姓名/暱稱
    page = request.args.get("page", "1")
    page = int(page) if page.isdigit() and int(page) > 0 else 1

    if status not in APPLICATION_STATUS_LABELS and status != "all":
        status = "pending"

    connection = get_db_connection()
    if connection is None:
        flash("資料庫連線失敗", "error")
        return render_template(
            "content_admin/friend_groups/applications.html",
            applications=[], status=status, status_labels=APPLICATION_STATUS_LABELS, keyword=keyword,
            page=1, total_pages=1, total=0, feature_enabled=False,
        )

    cursor = connection.cursor(dictionary=True)
    try:
        feature_enabled = _feature_enabled(cursor)
        params = []
        conditions = []
        if status != "all":
            conditions.append("a.status = %s")
            params.append(status)
        if keyword:
            conditions.append("(u.full_name LIKE %s OR u.nickname LIKE %s)")
            params.extend([f"%{keyword}%"] * 2)
        where_clause = ("WHERE " + " AND ".join(conditions)) if conditions else ""

        cursor.execute(
            f"""
            SELECT COUNT(*) AS total FROM friend_group_applications a
            JOIN users u ON u.user_id = a.user_id
            {where_clause}
            """,
            params,
        )
        total = cursor.fetchone()["total"]
        total_pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
        page = min(page, total_pages)
        offset = (page - 1) * PAGE_SIZE

        cursor.execute(
            f"""
            SELECT a.application_id, a.note, a.status, a.review_note, a.created_at,
                   u.user_id, u.full_name, u.nickname, u.birthdate
            FROM friend_group_applications a
            JOIN users u ON u.user_id = a.user_id
            {where_clause}
            ORDER BY a.created_at ASC
            LIMIT %s OFFSET %s
            """,
            params + [PAGE_SIZE, offset]
        )
        applications = cursor.fetchall()
    finally:
        cursor.close()
        connection.close()

    return render_template(
        "content_admin/friend_groups/applications.html",
        applications=applications, status=status, status_labels=APPLICATION_STATUS_LABELS, keyword=keyword,
        page=page, total_pages=total_pages, total=total, feature_enabled=feature_enabled,
    )


@friend_groups_admin_bp.route("/early-access")
@login_required("system_admin")
def early_access():
    connection = get_db_connection()
    if connection is None:
        flash("資料庫連線失敗", "error")
        return redirect(url_for("system_admin_home"))
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute("""
            SELECT DISTINCT u.user_id, u.nickname, u.full_name, e.title AS event_title,
                   s.setting_value AS early_access
            FROM friend_group_event_participants p
            JOIN friend_group_events e ON e.event_id=p.event_id
            JOIN users u ON u.user_id=p.user_id
            LEFT JOIN app_settings s ON s.setting_key=CONCAT('friend_group_early_access_',u.user_id)
            WHERE p.status='attended' AND e.event_date=CURDATE()
              AND (SELECT a.status FROM friend_group_applications a
                   WHERE a.user_id=u.user_id ORDER BY a.created_at DESC LIMIT 1)='approved'
            ORDER BY u.user_id
        """)
        members = cursor.fetchall()
    finally:
        cursor.close(); connection.close()
    return render_template("content_admin/friend_groups/early_access.html", members=members,
                           active_page="early_access")


@friend_groups_admin_bp.route("/early-access/<int:user_id>", methods=["POST"])
@login_required("system_admin")
def set_early_access(user_id):
    value = request.form.get("enabled")
    reason = request.form.get("reason", "").strip()
    if value not in ("0", "1") or (value == "1" and not reason) or len(reason) > 200:
        flash("請填寫有效的核准原因（最多 200 字）。", "error")
        return redirect(url_for("friend_groups_admin.early_access"))
    connection = get_db_connection()
    if connection is None:
        flash("資料庫連線失敗", "error")
        return redirect(url_for("friend_groups_admin.early_access"))
    cursor = connection.cursor(dictionary=True)
    try:
        application = _latest_application(cursor, user_id)
        cursor.execute("""SELECT 1 FROM friend_group_event_participants p
                          JOIN friend_group_events e ON e.event_id=p.event_id
                          WHERE p.user_id=%s AND p.status='attended' AND e.event_date=CURDATE() LIMIT 1""",
                       (user_id,))
        checked_in = cursor.fetchone() is not None
        if not application or application["status"] != "approved" or not checked_in:
            flash("此會員尚未通過申請，或今天尚未在官方活動報到。", "error")
            return redirect(url_for("friend_groups_admin.early_access"))
        cursor.execute("""INSERT INTO app_settings (setting_key,setting_value,updated_by)
                          VALUES (%s,%s,%s) ON DUPLICATE KEY UPDATE
                          setting_value=VALUES(setting_value),updated_by=VALUES(updated_by)""",
                       (f"friend_group_early_access_{user_id}", value, session["user_id"]))
        action = "核准" if value == "1" else "撤銷"
        log_action(cursor, "set_friend_group_early_access", "user", user_id,
                   f"{action}官方活動當日開團資格" + (f"；原因：{reason}" if reason else ""))
        if value == "1":
            send_notification(cursor, user_id, "friend_group", "system", "已開放揪團資格",
                              "管理員已確認你今天的官方活動報到，現在可以發起揪團。",
                              url_for("friend_groups.index") + "#friend-groups")
        connection.commit()
        flash(f"已{action}此會員的當日開團資格。", "success")
    except Exception as error:
        connection.rollback()
        current_app.logger.exception("更新當日開團資格失敗：%s", error)
        flash("更新失敗，請稍後再試。", "error")
    finally:
        cursor.close(); connection.close()
    return redirect(url_for("friend_groups_admin.early_access"))


@friend_groups_admin_bp.route("/international-hosts")
@login_required("content_admin")
def international_hosts():
    connection = get_db_connection()
    if connection is None:
        flash("資料庫連線失敗", "error")
        return redirect(url_for("friend_groups_admin.list_applications"))
    cursor = connection.cursor(dictionary=True)
    try:
        reviews = _international_candidate_reviews(cursor)
        candidates = {}
        for review in reviews:
            candidate = candidates.setdefault(review["host_user_id"], {
                "user_id": review["host_user_id"], "name": review["nickname"] or review["full_name"],
                "reviews": [], "approved": False,
            })
            candidate["reviews"].append(review)
        cursor.execute("""SELECT u.user_id, u.nickname, u.full_name
                          FROM app_settings s JOIN users u
                            ON u.user_id=CAST(SUBSTRING(s.setting_key, 28) AS UNSIGNED)
                          WHERE LEFT(s.setting_key,27)='friend_group_international_' AND s.setting_value='1'""")
        for user in cursor.fetchall():
            candidates.setdefault(user["user_id"], {
                "user_id": user["user_id"], "name": user["nickname"] or user["full_name"],
                "reviews": [], "approved": True,
            })
        for candidate in candidates.values():
            cursor.execute("SELECT setting_value FROM app_settings WHERE setting_key=%s",
                           (f"friend_group_international_{candidate['user_id']}",))
            row = cursor.fetchone()
            candidate["approved"] = bool(row and row["setting_value"] == "1")
    finally:
        cursor.close(); connection.close()
    return render_template("content_admin/friend_groups/international_hosts.html",
                           candidates=list(candidates.values()))


@friend_groups_admin_bp.route("/international-hosts/<int:user_id>", methods=["POST"])
@login_required("content_admin")
def set_international_host(user_id):
    value = request.form.get("approved")
    if value not in ("0", "1"):
        flash("請選擇有效的審核結果。", "error")
        return redirect(url_for("friend_groups_admin.international_hosts"))
    connection = get_db_connection()
    if connection is None:
        flash("資料庫連線失敗", "error")
        return redirect(url_for("friend_groups_admin.international_hosts"))
    cursor = connection.cursor(dictionary=True)
    try:
        if value == "1" and (not _has_attended_event(cursor, user_id) or not _international_candidate_reviews(cursor, user_id)):
            flash("這位會員尚未完成官方活動、國內揪團及團員文字評價。", "error")
            return redirect(url_for("friend_groups_admin.international_hosts"))
        if value == "0":
            cursor.execute("SELECT setting_value FROM app_settings WHERE setting_key=%s",
                           (f"friend_group_international_{user_id}",))
            existing = cursor.fetchone()
            if not existing or existing["setting_value"] != "1":
                flash("這位會員目前沒有國際揪團資格。", "error")
                return redirect(url_for("friend_groups_admin.international_hosts"))
        cursor.execute("""INSERT INTO app_settings (setting_key,setting_value,updated_by) VALUES (%s,%s,%s)
                          ON DUPLICATE KEY UPDATE setting_value=VALUES(setting_value),updated_by=VALUES(updated_by)""",
                       (f"friend_group_international_{user_id}", value, session["user_id"]))
        action = "開放" if value == "1" else "撤銷"
        send_notification(cursor, user_id, "friend_group", "system", f"國際揪團資格已{action}",
                          f"旅遊管理員已{action}你的國際揪團資格。", url_for("friend_groups.index") + "#friend-groups")
        log_action(cursor, "set_international_host", "user", user_id, f"{action}國際揪團資格")
        connection.commit()
        flash(f"已{action}國際揪團資格。", "success")
    except Exception as error:
        connection.rollback()
        current_app.logger.exception("更新國際揪團資格失敗：%s", error)
        flash("更新失敗，請稍後再試。", "error")
    finally:
        cursor.close(); connection.close()
    return redirect(url_for("friend_groups_admin.international_hosts"))


@friend_groups_admin_bp.route("/settings/chat-terms")
@login_required("system_admin")
def chat_terms():
    connection = get_db_connection()
    if connection is None:
        flash("資料庫連線失敗", "error")
        return render_template("content_admin/friend_groups/chat_terms.html", blocked_terms="",
                               active_page="chat_terms")
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute("SELECT setting_value FROM app_settings WHERE setting_key=%s", (SETTING_KEY,))
        row = cursor.fetchone()
        blocked_terms = row["setting_value"] if row else ""
    finally:
        cursor.close()
        connection.close()
    return render_template("content_admin/friend_groups/chat_terms.html", blocked_terms=blocked_terms,
                           active_page="chat_terms")


@friend_groups_admin_bp.route("/settings/chat-terms", methods=["POST"])
@login_required("system_admin")
def save_chat_terms():
    terms = parse_terms(request.form.get("blocked_terms", ""))
    value = ",".join(terms)
    if any(len(term) > 40 for term in terms):
        flash("每個敏感詞最多 40 字。", "error")
        return redirect(url_for("friend_groups_admin.chat_terms"))
    connection = get_db_connection()
    if connection is None:
        flash("資料庫連線失敗", "error")
        return redirect(url_for("friend_groups_admin.chat_terms"))
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute("""INSERT INTO app_settings (setting_key, setting_value, updated_by) VALUES (%s,%s,%s)
                          ON DUPLICATE KEY UPDATE setting_value=VALUES(setting_value), updated_by=VALUES(updated_by)""",
                       (SETTING_KEY, value, session["user_id"]))
        log_action(cursor, "update_chat_terms", "app_setting", None, "更新聊天室敏感詞")
        connection.commit()
        flash("聊天室敏感詞已更新。", "success")
    except Exception:
        connection.rollback()
        flash("設定失敗，請再試一次。", "error")
    finally:
        cursor.close()
        connection.close()
    return redirect(url_for("friend_groups_admin.chat_terms"))


@friend_groups_admin_bp.route("/chat")
@login_required("content_admin")
def group_chat_messages():
    connection = get_db_connection()
    if connection is None:
        flash("資料庫連線失敗", "error")
        return redirect(url_for("friend_groups_admin.list_applications"))
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute("""SELECT m.message_id, m.trip_id, m.content, m.created_at,
                                 g.title AS group_title, u.nickname, u.full_name
                          FROM trip_chat_messages m
                          JOIN friend_groups g ON g.trip_id=m.trip_id AND g.status != 'cancelled'
                          JOIN users u ON u.user_id=m.user_id
                          ORDER BY m.message_id DESC LIMIT 100""")
        messages = cursor.fetchall()
    finally:
        cursor.close()
        connection.close()
    return render_template("content_admin/friend_groups/chat.html", messages=messages,
                           removed_marker=REMOVED_CHAT_CONTENT)


@friend_groups_admin_bp.route("/chat/<int:trip_id>/<int:message_id>/remove", methods=["POST"])
@login_required("content_admin")
def remove_group_chat_message(trip_id, message_id):
    connection = get_db_connection()
    if connection is None:
        flash("資料庫連線失敗", "error")
        return redirect(url_for("friend_groups_admin.group_chat_messages"))
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute("SELECT 1 FROM friend_groups WHERE trip_id=%s AND status != 'cancelled' LIMIT 1", (trip_id,))
        if not cursor.fetchone():
            flash("找不到這個揪團聊天室。", "error")
        elif remove_trip_message(cursor, trip_id, message_id, session["user_id"]):
            connection.commit()
            flash("訊息已移除，原文保留在編輯紀錄。", "success")
        else:
            flash("找不到可移除的訊息。", "error")
    except Exception:
        connection.rollback()
        flash("移除失敗，請再試一次。", "error")
    finally:
        cursor.close()
        connection.close()
    return redirect(url_for("friend_groups_admin.group_chat_messages"))


@friend_groups_admin_bp.route("/applications/<int:application_id>/approve", methods=["POST"])
@login_required("content_admin")
def approve_application(application_id):
    back_status = request.form.get("status", "pending")
    connection = get_db_connection()
    if connection is None:
        flash("資料庫連線失敗", "error")
        return redirect(url_for("friend_groups_admin.list_applications", status=back_status))

    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute("SELECT user_id FROM friend_group_applications WHERE application_id=%s", (application_id,))
        application = cursor.fetchone()
        if not application:
            flash("找不到這筆申請。", "error")
            return redirect(url_for("friend_groups_admin.list_applications", status=back_status))

        cursor.execute(
            """UPDATE friend_group_applications
               SET status='approved', reviewed_by=%s, reviewed_at=NOW(), review_note=NULL
               WHERE application_id=%s""",
            (session["user_id"], application_id)
        )
        send_notification(cursor, application["user_id"], "friend_group", "system", "交友揪團申請已核准",
                          "你的交友揪團使用申請已經通過，先去報名一場官方活動吧！",
                          url_for("friend_groups.index") + "#friend-groups")
        log_action(cursor, "approve_friend_group_application", "friend_group_application", application_id, "核准交友揪團使用申請")
        connection.commit()
        flash("申請已核准。", "success")
    except Exception as error:
        connection.rollback()
        print("核准交友揪團申請失敗：", error)
        flash("核准失敗，請再試一次。", "error")
    finally:
        cursor.close()
        connection.close()
    return redirect(url_for("friend_groups_admin.list_applications", status=back_status))


@friend_groups_admin_bp.route("/applications/<int:application_id>/reject", methods=["POST"])
@login_required("content_admin")
def reject_application(application_id):
    back_status = request.form.get("status", "pending")
    review_note = request.form.get("review_note", "").strip()
    if not review_note:
        flash("退回時請填寫原因。", "error")
        return redirect(url_for("friend_groups_admin.list_applications", status=back_status))

    connection = get_db_connection()
    if connection is None:
        flash("資料庫連線失敗", "error")
        return redirect(url_for("friend_groups_admin.list_applications", status=back_status))

    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute("SELECT user_id FROM friend_group_applications WHERE application_id=%s", (application_id,))
        application = cursor.fetchone()
        if not application:
            flash("找不到這筆申請。", "error")
            return redirect(url_for("friend_groups_admin.list_applications", status=back_status))

        cursor.execute(
            """UPDATE friend_group_applications
               SET status='rejected', reviewed_by=%s, reviewed_at=NOW(), review_note=%s
               WHERE application_id=%s""",
            (session["user_id"], review_note, application_id)
        )
        send_notification(cursor, application["user_id"], "friend_group", "system", "交友揪團申請被退回",
                          f"你的交友揪團使用申請沒有通過，原因：{review_note}",
                          url_for("friend_groups.index") + "#friend-groups")
        log_action(cursor, "reject_friend_group_application", "friend_group_application", application_id, f"退回交友揪團使用申請，原因：{review_note}")
        connection.commit()
        flash("申請已退回。", "success")
    except Exception as error:
        connection.rollback()
        print("退回交友揪團申請失敗：", error)
        flash("退回失敗，請再試一次。", "error")
    finally:
        cursor.close()
        connection.close()
    return redirect(url_for("friend_groups_admin.list_applications", status=back_status))


@friend_groups_admin_bp.route("/settings/toggle", methods=["POST"])
@login_required("content_admin")
def toggle_setting():
    connection = get_db_connection()
    if connection is None:
        flash("資料庫連線失敗", "error")
        return redirect(url_for("friend_groups_admin.list_applications"))

    cursor = connection.cursor(dictionary=True)
    try:
        enabled = _feature_enabled(cursor)
        new_value = "0" if enabled else "1"
        cursor.execute(
            """INSERT INTO app_settings (setting_key, setting_value, updated_by) VALUES ('friend_group_enabled', %s, %s)
               ON DUPLICATE KEY UPDATE setting_value=VALUES(setting_value), updated_by=VALUES(updated_by)""",
            (new_value, session["user_id"])
        )
        log_action(cursor, "toggle_friend_group_setting", "app_setting", None, f"交友揪團功能總開關切換為 {'開啟' if new_value == '1' else '關閉'}")
        connection.commit()
        flash(f"交友揪團功能已{'開啟' if new_value == '1' else '關閉'}。", "success")
    except Exception as error:
        connection.rollback()
        print("切換交友揪團開關失敗：", error)
        flash("切換失敗，請再試一次。", "error")
    finally:
        cursor.close()
        connection.close()
    return redirect(url_for("friend_groups_admin.list_applications"))


@friend_groups_admin_bp.route("/events")
@login_required("content_admin")
def list_events():
    connection = get_db_connection()
    if connection is None:
        flash("資料庫連線失敗", "error")
        return render_template("content_admin/friend_groups/events_list.html", events=[])

    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute("""
            SELECT e.*,
                   (SELECT COUNT(*) FROM friend_group_event_participants p WHERE p.event_id=e.event_id AND p.status IN ('registered','attended')) AS registered_count,
                   (SELECT COUNT(*) FROM friend_group_event_participants p WHERE p.event_id=e.event_id AND p.status='attended') AS attended_count
            FROM friend_group_events e
            ORDER BY e.event_date DESC
        """)
        events = cursor.fetchall()
        for event in events:
            event["registration_open"] = _event_registration_open(event)
            event["registration_deadline_display"] = _event_registration_deadline(event).strftime("%Y/%m/%d %H:%M")
    finally:
        cursor.close()
        connection.close()
    return render_template(
        "content_admin/friend_groups/events_list.html",
        events=events, status_labels=EVENT_STATUS_LABELS,
    )


@friend_groups_admin_bp.route("/events/new", methods=["GET", "POST"])
@login_required("content_admin")
def new_event():
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        description = request.form.get("description", "").strip() or None
        location = request.form.get("location", "").strip() or None
        event_date = request.form.get("event_date", "").strip()
        start_time = request.form.get("start_time") or None
        end_time = request.form.get("end_time") or None
        capacity = request.form.get("capacity") or None

        if not title or not event_date:
            flash("請填寫活動名稱與日期。", "error")
            return redirect(url_for("friend_groups_admin.new_event"))
        registration_deadline, deadline_error = _parse_registration_deadline(request.form)
        if deadline_error:
            flash(deadline_error, "error")
            return redirect(url_for("friend_groups_admin.new_event"))

        connection = get_db_connection()
        if connection is None:
            flash("資料庫連線失敗", "error")
            return redirect(url_for("friend_groups_admin.list_events"))
        cursor = connection.cursor()
        try:
            cursor.execute("""
                INSERT INTO friend_group_events (title, description, location, event_date, start_time, end_time, registration_deadline, capacity, created_by)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """, (title, description, location, event_date, start_time, end_time, registration_deadline, capacity, session["user_id"]))
            event_id = cursor.lastrowid
            _save_event_items(cursor, event_id, _parsed_event_items(request.form))
            log_action(cursor, "create_friend_group_event", "friend_group_event", event_id, f"建立官方活動：{title}")
            connection.commit()
            flash("官方活動已建立。", "success")
        except Exception as error:
            connection.rollback()
            print("建立官方活動失敗：", error)
            flash("建立失敗，請再試一次。", "error")
        finally:
            cursor.close()
            connection.close()
        return redirect(url_for("friend_groups_admin.list_events"))

    return render_template("content_admin/friend_groups/event_form.html", event=None, event_items=[])


@friend_groups_admin_bp.route("/events/<int:event_id>/edit", methods=["GET", "POST"])
@login_required("content_admin")
def edit_event(event_id):
    connection = get_db_connection()
    if connection is None:
        flash("資料庫連線失敗", "error")
        return redirect(url_for("friend_groups_admin.list_events"))
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute("SELECT * FROM friend_group_events WHERE event_id=%s", (event_id,))
        event = cursor.fetchone()
        if not event:
            flash("找不到這場活動。", "error")
            return redirect(url_for("friend_groups_admin.list_events"))
        event["start_time"] = _format_time(event["start_time"])
        event["end_time"] = _format_time(event["end_time"])
        cursor.execute("SELECT * FROM friend_group_event_items WHERE event_id=%s ORDER BY sort_order", (event_id,))
        event_items = cursor.fetchall()
        for item in event_items:
            item["start_time"] = _format_time(item["start_time"])
            item["end_time"] = _format_time(item["end_time"])

        if request.method == "POST":
            title = request.form.get("title", "").strip()
            description = request.form.get("description", "").strip() or None
            location = request.form.get("location", "").strip() or None
            event_date = request.form.get("event_date", "").strip()
            start_time = request.form.get("start_time") or None
            end_time = request.form.get("end_time") or None
            capacity = request.form.get("capacity") or None

            if not title or not event_date:
                flash("請填寫活動名稱與日期。", "error")
                return redirect(url_for("friend_groups_admin.edit_event", event_id=event_id))
            registration_deadline, deadline_error = _parse_registration_deadline(request.form)
            if deadline_error:
                flash(deadline_error, "error")
                return redirect(url_for("friend_groups_admin.edit_event", event_id=event_id))

            cursor.execute("""
                UPDATE friend_group_events
                SET title=%s, description=%s, location=%s, event_date=%s, start_time=%s, end_time=%s, registration_deadline=%s, capacity=%s
                WHERE event_id=%s
            """, (title, description, location, event_date, start_time, end_time, registration_deadline, capacity, event_id))
            _save_event_items(cursor, event_id, _parsed_event_items(request.form))
            log_action(cursor, "update_friend_group_event", "friend_group_event", event_id, f"編輯官方活動：{title}")
            connection.commit()
            flash("活動內容已更新。", "success")
            return redirect(url_for("friend_groups_admin.list_events"))
    finally:
        cursor.close()
        connection.close()
    return render_template("content_admin/friend_groups/event_form.html", event=event, event_items=event_items)


@friend_groups_admin_bp.route("/events/<int:event_id>/cancel", methods=["POST"])
@login_required("content_admin")
def cancel_event(event_id):
    connection = get_db_connection()
    if connection is None:
        flash("資料庫連線失敗", "error")
        return redirect(url_for("friend_groups_admin.list_events"))
    cursor = connection.cursor()
    try:
        cursor.execute("UPDATE friend_group_events SET status='cancelled' WHERE event_id=%s", (event_id,))
        log_action(cursor, "cancel_friend_group_event", "friend_group_event", event_id, "取消官方活動")
        connection.commit()
        flash("活動已取消。", "success")
    except Exception as error:
        connection.rollback()
        print("取消官方活動失敗：", error)
        flash("取消失敗，請再試一次。", "error")
    finally:
        cursor.close()
        connection.close()
    return redirect(url_for("friend_groups_admin.list_events"))


@friend_groups_admin_bp.route("/events/<int:event_id>/participants")
@login_required("content_admin")
def event_participants(event_id):
    connection = get_db_connection()
    if connection is None:
        flash("資料庫連線失敗", "error")
        return redirect(url_for("friend_groups_admin.list_events"))
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute("SELECT * FROM friend_group_events WHERE event_id=%s", (event_id,))
        event = cursor.fetchone()
        if not event:
            flash("找不到這場活動。", "error")
            return redirect(url_for("friend_groups_admin.list_events"))

        cursor.execute("""
            SELECT p.*, u.full_name, u.nickname
            FROM friend_group_event_participants p JOIN users u ON u.user_id=p.user_id
            WHERE p.event_id=%s
            ORDER BY FIELD(p.status,'registered','attended','no_show','cancelled'), p.registered_at
        """, (event_id,))
        participants = cursor.fetchall()

        cursor.execute("""
            SELECT a.*, u.nickname, u.full_name FROM friend_group_event_announcements a
            JOIN users u ON u.user_id = a.posted_by
            WHERE a.event_id=%s ORDER BY a.created_at DESC
        """, (event_id,))
        announcements = cursor.fetchall()
    finally:
        cursor.close()
        connection.close()
    return render_template(
        "content_admin/friend_groups/event_participants.html",
        event=event, participants=participants, announcements=announcements,
    )


@friend_groups_admin_bp.route("/events/<int:event_id>/announcements", methods=["POST"])
@login_required("content_admin")
def post_event_announcement(event_id):
    connection = get_db_connection()
    if connection is None:
        flash("資料庫連線失敗", "error")
        return redirect(url_for("friend_groups_admin.event_participants", event_id=event_id))
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute("SELECT title FROM friend_group_events WHERE event_id=%s", (event_id,))
        event = cursor.fetchone()
        if not event:
            flash("找不到這場活動。", "error")
            return redirect(url_for("friend_groups_admin.list_events"))

        content = request.form.get("content", "").strip()
        if not content or len(content) > 1000:
            flash("請填寫公告內容，且不能超過 1000 字。", "error")
            return redirect(url_for("friend_groups_admin.event_participants", event_id=event_id))

        cursor.execute(
            "INSERT INTO friend_group_event_announcements (event_id, posted_by, content) VALUES (%s,%s,%s)",
            (event_id, session["user_id"], content)
        )
        cursor.execute("""
            SELECT user_id FROM friend_group_event_participants
            WHERE event_id=%s AND status IN ('registered','attended')
        """, (event_id,))
        for row in cursor.fetchall():
            send_notification(cursor, row["user_id"], "event", "system", "活動公告更新",
                              f"「{event['title']}」有新公告：{content[:50]}",
                              url_for("friend_groups.event_detail", event_id=event_id))
        log_action(cursor, "post_friend_group_event_announcement", "friend_group_event", event_id, "發布活動公告")
        connection.commit()
        flash("公告已發布。", "success")
    except Exception as error:
        connection.rollback()
        print("發布活動公告失敗：", error)
        flash("發布失敗，請再試一次。", "error")
    finally:
        cursor.close()
        connection.close()
    return redirect(url_for("friend_groups_admin.event_participants", event_id=event_id))


@friend_groups_admin_bp.route("/events/<int:event_id>/participants/<int:user_id>/check-in", methods=["POST"])
@login_required("content_admin")
def check_in_participant(event_id, user_id):
    connection = get_db_connection()
    if connection is None:
        flash("資料庫連線失敗", "error")
        return redirect(url_for("friend_groups_admin.event_participants", event_id=event_id))
    cursor = connection.cursor()
    try:
        cursor.execute(
            "SELECT 1 FROM friend_group_event_participants WHERE user_id=%s AND status='attended' LIMIT 1",
            (user_id,)
        )
        already_unlocked = cursor.fetchone() is not None

        cursor.execute(
            "UPDATE friend_group_event_participants SET status='attended', checked_in_at=NOW() WHERE event_id=%s AND user_id=%s",
            (event_id, user_id)
        )
        if not already_unlocked:
            send_notification(cursor, user_id, "friend_group", "system", "官方活動報到完成",
                              "已記錄你的官方活動報到。活動日期結束後，系統會自動開放加入與發起揪團；若需當天使用，可由系統管理員確認後提早開放。發起揪團前也請完成新手開團引導。",
                              url_for("friend_groups.index") + "#friend-groups")
        log_action(cursor, "check_in_friend_group_participant", "friend_group_event", event_id, f"標記報到：使用者 {user_id}")
        connection.commit()
        flash("已標記報到。", "success")
    except Exception as error:
        connection.rollback()
        print("標記報到失敗：", error)
        flash("操作失敗，請再試一次。", "error")
    finally:
        cursor.close()
        connection.close()
    return redirect(url_for("friend_groups_admin.event_participants", event_id=event_id))


@friend_groups_admin_bp.route("/events/<int:event_id>/participants/<int:user_id>/no-show", methods=["POST"])
@login_required("content_admin")
def mark_no_show_participant(event_id, user_id):
    connection = get_db_connection()
    if connection is None:
        flash("資料庫連線失敗", "error")
        return redirect(url_for("friend_groups_admin.event_participants", event_id=event_id))
    cursor = connection.cursor()
    try:
        cursor.execute(
            "UPDATE friend_group_event_participants SET status='no_show', checked_in_at=NULL WHERE event_id=%s AND user_id=%s",
            (event_id, user_id)
        )
        log_action(cursor, "mark_no_show_friend_group_participant", "friend_group_event", event_id, f"標記未出席：使用者 {user_id}")
        connection.commit()
        flash("已標記未出席。", "success")
    except Exception as error:
        connection.rollback()
        print("標記未出席失敗：", error)
        flash("操作失敗，請再試一次。", "error")
    finally:
        cursor.close()
        connection.close()
    return redirect(url_for("friend_groups_admin.event_participants", event_id=event_id))


@friend_groups_admin_bp.route("/stats")
@login_required("content_admin")
def stats():
    connection = get_db_connection()
    if connection is None:
        flash("資料庫連線失敗", "error")
        return render_template("content_admin/friend_groups/stats.html", type_counts=[], total=0)

    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute("""
            SELECT traveler_type, COUNT(*) AS total
            FROM traveler_profiles
            GROUP BY traveler_type
            ORDER BY total DESC
        """)
        type_counts = cursor.fetchall()
        total = sum(row["total"] for row in type_counts)
    finally:
        cursor.close()
        connection.close()
    return render_template("content_admin/friend_groups/stats.html", type_counts=type_counts, total=total)


@friend_groups_admin_bp.route("/reports")
@login_required("content_admin")
def group_reports():
    connection = get_db_connection()
    if connection is None:
        flash("資料庫連線失敗", "error")
        return redirect(url_for("friend_groups_admin.list_applications"))
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute("""
            SELECT r.*, g.title, g.status AS group_status, u.nickname AS reporter_name
            FROM friend_group_content_reports r
            JOIN friend_groups g ON g.group_id=r.group_id
            JOIN users u ON u.user_id=r.reporter_id
            ORDER BY FIELD(r.status,'pending','resolved','rejected'), r.created_at DESC
            LIMIT 200
        """)
        reports = cursor.fetchall()
    except Exception as error:
        print("載入揪團檢舉失敗：", error)
        flash("無法讀取檢舉，請先套用揪團資料庫遷移檔。", "error")
        reports = []
    finally:
        cursor.close(); connection.close()
    return render_template("content_admin/friend_groups/reports.html", reports=reports)


@friend_groups_admin_bp.route("/reports/<int:report_id>/photo")
@login_required("content_admin")
def report_photo(report_id):
    connection = get_db_connection()
    if connection is None: return ("資料庫連線失敗", 503)
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute("""
            SELECT p.stored_name FROM friend_group_content_reports r
            JOIN friend_group_album_photos p ON p.photo_id=r.photo_id
            WHERE r.report_id=%s
        """, (report_id,))
        photo = cursor.fetchone()
        if not photo: return ("照片不存在", 404)
        if not re.fullmatch(r"[0-9a-f]{40}\.(?:jpg|png|webp|gif)", photo["stored_name"]):
            return ("照片不存在", 404)
        path = os.path.join(current_app.instance_path, "group_album", photo["stored_name"])
        if not os.path.isfile(path): return ("照片檔案不存在", 404)
        mime = {".jpg":"image/jpeg", ".png":"image/png", ".webp":"image/webp", ".gif":"image/gif"}.get(os.path.splitext(path)[1].lower())
        if not mime: return ("不支援的照片", 404)
        response = send_file(path, mimetype=mime)
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response
    finally:
        cursor.close(); connection.close()


@friend_groups_admin_bp.route("/reports/<int:report_id>/handle", methods=["POST"])
@login_required("content_admin")
def handle_group_report(report_id):
    status = request.form.get("status", "")
    action = request.form.get("action", "none")
    result = request.form.get("result", "").strip()[:1000]
    if status not in ("resolved", "rejected") or action not in ("none", "close_group", "remove_photo") or not result:
        flash("請選擇處理結果並填寫原因。", "error")
        return redirect(url_for("friend_groups_admin.group_reports"))
    if status == "rejected" and action != "none":
        flash("駁回時不能同時執行內容處置。", "error")
        return redirect(url_for("friend_groups_admin.group_reports"))
    connection = get_db_connection()
    if connection is None: return redirect(url_for("friend_groups_admin.group_reports"))
    cursor = connection.cursor(dictionary=True)
    saved_path = None
    try:
        cursor.execute("""
            SELECT r.*, g.host_user_id, g.title FROM friend_group_content_reports r
            JOIN friend_groups g ON g.group_id=r.group_id
            WHERE r.report_id=%s FOR UPDATE
        """, (report_id,))
        report = cursor.fetchone()
        if not report or report["status"] != "pending":
            flash("這筆檢舉已處理。", "error")
            return redirect(url_for("friend_groups_admin.group_reports"))
        if action == "remove_photo":
            if not report["photo_id"]:
                flash("這筆檢舉沒有照片。", "error")
                return redirect(url_for("friend_groups_admin.group_reports"))
            cursor.execute("SELECT stored_name, uploaded_by FROM friend_group_album_photos WHERE photo_id=%s", (report["photo_id"],))
            photo = cursor.fetchone()
            if photo:
                if not re.fullmatch(r"[0-9a-f]{40}\.(?:jpg|png|webp|gif)", photo["stored_name"]):
                    raise ValueError("照片檔名無效，已停止刪除。")
                saved_path = os.path.join(current_app.instance_path, "group_album", photo["stored_name"])
                cursor.execute("DELETE FROM friend_group_album_photos WHERE photo_id=%s", (report["photo_id"],))
                send_notification(cursor, photo["uploaded_by"], "friend_group", "system", "揪團照片已移除",
                                  f"你上傳到「{report['title']}」的照片經管理員審查後已移除。", url_for("friend_groups.index"))
        elif action == "close_group":
            cursor.execute("""
                UPDATE friend_groups SET status=CASE WHEN status='open' THEN 'closed' ELSE status END,
                    moderation_locked=1 WHERE group_id=%s AND status != 'cancelled'
            """, (report["group_id"],))
            send_notification(cursor, report["host_user_id"], "friend_group", "system", "揪團招募已暫停",
                              f"「{report['title']}」經管理員審查後已暫停招募。", url_for("friend_groups.group_detail", group_id=report["group_id"]))
        cursor.execute("""
            UPDATE friend_group_content_reports SET status=%s, handled_by=%s, handled_at=NOW(), handling_result=%s, action_taken=%s
            WHERE report_id=%s
        """, (status, session["user_id"], result, action, report_id))
        send_notification(cursor, report["reporter_id"], "friend_group", "system", "揪團檢舉處理結果",
                          f"你的檢舉已{('結案' if status == 'resolved' else '駁回')}：{result}",
                          url_for("friend_groups.group_detail", group_id=report["group_id"]))
        connection.commit()
        if saved_path and os.path.isfile(saved_path):
            try: os.remove(saved_path)
            except OSError as error: print("移除相簿照片檔案失敗：", error)
        flash("檢舉已處理。", "success")
    except Exception as error:
        connection.rollback(); print("處理揪團檢舉失敗：", error); flash("處理失敗。", "error")
    finally:
        cursor.close(); connection.close()
    return redirect(url_for("friend_groups_admin.group_reports"))
