"""LINE 傳照片進行程相簿：使用者把照片傳給官方帳號，就會存進他選的那趟行程的相簿(私人，旅伴看得到)。

流程：
1. 傳照片 → 只有一趟「進行中」的旅程(或總共只有一趟可上傳的旅程)就直接存進去；
   不確定是哪一趟就回一張卡片讓他選，選之前傳的照片先記下來，選了一次全部存進去。
2. 選好之後 60 分鐘內再傳的照片都直接存進同一趟；傳「換相簿」可以重新選。
只有旅程的建立者、編輯者可以上傳(查看者只能看)。選擇狀態短期存在既有的 app_settings 資料表。
"""
import json
import re
import time
from datetime import date

import requests
from mysql.connector import Error

import trip_photos
from config import LINE_BOT_ACCESS_TOKEN
from db import get_db_connection
import line_flex as flex

CONTENT_URL = "https://api-data.line.me/v2/bot/message/{message_id}/content"
STATE_PREFIX = "line_photo_"  # + user_id，app_settings 的鍵最長 50 字
SELECT_SECONDS = 60 * 60  # 選好旅程後，這段時間內傳的照片都直接存進去
MAX_PENDING = 8  # 還沒選旅程時最多先記幾張(app_settings 的值最長 255 字)
MAX_CHOICES = 10
POSTBACK = re.compile(r"^linkphoto:([0-9]{1,12})$")
SWITCH_WORDS = {"換相簿", "切換相簿", "選相簿", "相簿"}
NOT_LINKED = "請先在網站個人資料頁綁定 LINE，才能把照片傳進行程相簿。"


def is_switch_command(text):
    return (text or "").strip() in SWITCH_WORDS


def _user(cursor, line_sub):
    cursor.execute("SELECT user_id FROM users WHERE line_sub=%s AND status='active' LIMIT 1", (line_sub,))
    return cursor.fetchone()


def _editable_trips(cursor, user_id):
    cursor.execute(
        """SELECT t.trip_id, t.trip_name, t.start_date, t.end_date FROM trips t
           JOIN trip_members tm ON tm.trip_id=t.trip_id AND tm.user_id=%s AND tm.join_status='accepted'
                AND tm.member_role IN ('owner','editor')
           WHERE t.deleted_at IS NULL AND t.status<>'cancelled'
           ORDER BY t.start_date DESC, t.trip_id DESC LIMIT %s""", (user_id, MAX_CHOICES + 1))
    return cursor.fetchall()


def _read_state(cursor, user_id):
    cursor.execute("SELECT setting_value FROM app_settings WHERE setting_key=%s", (STATE_PREFIX + str(user_id),))
    row = cursor.fetchone()
    try:
        state = json.loads(row["setting_value"]) if row else {}
    except ValueError:
        state = {}
    return {"t": int(state.get("t") or 0), "e": int(state.get("e") or 0), "p": [str(i) for i in state.get("p") or []]}


def _write_state(cursor, user_id, state):
    value = json.dumps(state, separators=(",", ":"))
    cursor.execute(
        """INSERT INTO app_settings (setting_key,setting_value,updated_by) VALUES (%s,%s,%s)
           ON DUPLICATE KEY UPDATE setting_value=VALUES(setting_value), updated_by=VALUES(updated_by)""",
        (STATE_PREFIX + str(user_id), value, user_id))


def _download(message_id):
    """向 LINE 要這張照片的內容；失敗回傳 None。"""
    try:
        response = requests.get(CONTENT_URL.format(message_id=message_id), timeout=20,
                                headers={"Authorization": "Bearer " + LINE_BOT_ACCESS_TOKEN})
        response.raise_for_status()
        return response.content
    except requests.RequestException as error:
        print("下載 LINE 照片失敗：", error)
        return None


def _save_photos(cursor, user_id, trip_id, message_ids):
    """下載並存進行程相簿，回傳成功張數。"""
    saved = 0
    for message_id in message_ids:
        data = _download(message_id)
        if not data:
            continue
        try:
            path = trip_photos.save_image_bytes(data)
        except ValueError as error:
            print("LINE 照片無法存入相簿：", error)
            continue
        trip_photos.add_photo(cursor, trip_id, user_id, path, "line")
        saved += 1
    return saved


def _choice_card(trips, waiting):
    bubbles = []
    for trip in trips[:MAX_CHOICES]:
        body = [flex.info_row("日期", f"{trip['start_date']}～{trip['end_date']}"),
                flex.text(f"已收到 {waiting} 張照片，選好旅程就會存進去。", size="sm", color=flex.MUTED)]
        button = {"type": "button", "style": "secondary", "height": "sm",
                  "action": {"type": "postback", "label": "存到這趟相簿", "data": f"linkphoto:{trip['trip_id']}",
                             "displayText": f"存到「{trip['trip_name']}」相簿"[:300]}}
        bubbles.append(flex.bubble(flex.header("照片要存到哪一趟？", trip["trip_name"]), body, [button], size="kilo"))
    card = flex.flex_message("照片要存到哪一趟旅程的相簿？", bubbles[0] if len(bubbles) == 1 else flex.carousel(bubbles))
    return ["只顯示最近 10 趟旅程；其他旅程請到網站上傳。", card] if len(trips) > MAX_CHOICES else card


def handle_image(line_sub, message_id):
    """收到一張照片。回傳要回覆的訊息(文字或卡片)；回傳 None 代表不用回覆(例如連續傳多張時只在第一張問)。"""
    connection = get_db_connection()
    if connection is None:
        return "資料庫暫時無法連線，請稍後再傳一次。"
    cursor = connection.cursor(dictionary=True)
    try:
        user = _user(cursor, line_sub)
        if not user:
            return NOT_LINKED
        if not trip_photos.table_available(cursor):
            return "行程相簿還沒啟用，請系統管理員先建立相簿資料表。"
        trips = _editable_trips(cursor, user["user_id"])
        if not trips:
            return "你目前沒有可以上傳照片的旅程（需要是旅程的建立者或編輯者）。"
        now = int(time.time())
        state = _read_state(cursor, user["user_id"])
        by_id = {trip["trip_id"]: trip for trip in trips}
        target = by_id.get(state["t"]) if state["e"] > now else None
        first_time = False
        if not target:
            today = date.today()
            ongoing = [trip for trip in trips if trip["start_date"] <= today <= trip["end_date"]]
            if len(trips) == 1:
                target = trips[0]
            elif len(ongoing) == 1:
                target = ongoing[0]
            first_time = target is not None
        if not target:
            # 不知道要存哪一趟：先記下這張，只在第一張時問一次
            ask = not state["p"]
            if len(state["p"]) < MAX_PENDING and str(message_id) not in state["p"]:
                state["p"].append(str(message_id))
            _write_state(cursor, user["user_id"], {"t": 0, "e": 0, "p": state["p"]})
            connection.commit()
            return _choice_card(trips, len(state["p"])) if ask else None
        saved = _save_photos(cursor, user["user_id"], target["trip_id"], [message_id])
        _write_state(cursor, user["user_id"], {"t": target["trip_id"], "e": now + SELECT_SECONDS, "p": []})
        connection.commit()
        if not saved:
            return "這張照片沒有存進去（下載失敗或格式不支援），請再傳一次。"
        note = f"✅ 已加入「{target['trip_name']}」相簿。"
        if first_time:
            note += "\n接下來 1 小時傳的照片都會存到這裡；要換旅程請傳「換相簿」。"
        return note
    except Error as error:
        connection.rollback()
        print("LINE 照片存入相簿失敗：", error)
        return "照片暫時存不進去，請稍後再試。"
    finally:
        cursor.close()
        connection.close()


def handle_postback(line_sub, data):
    """卡片上選了旅程：把先前記下的照片全部存進去，並記住這趟 1 小時。不是這個功能的 postback 回傳 None。"""
    match = POSTBACK.fullmatch(data or "")
    if not match:
        return None
    trip_id = int(match.group(1))
    connection = get_db_connection()
    if connection is None:
        return "資料庫暫時無法連線，請稍後再試。"
    cursor = connection.cursor(dictionary=True)
    try:
        user = _user(cursor, line_sub)
        if not user:
            return NOT_LINKED
        trip = next((t for t in _editable_trips(cursor, user["user_id"]) if t["trip_id"] == trip_id), None)
        if not trip:
            return "你不能把照片存到這趟旅程（需要是建立者或編輯者）。"
        state = _read_state(cursor, user["user_id"])
        saved = _save_photos(cursor, user["user_id"], trip_id, state["p"])
        _write_state(cursor, user["user_id"], {"t": trip_id, "e": int(time.time()) + SELECT_SECONDS, "p": []})
        connection.commit()
        if not state["p"]:
            return f"已選「{trip['trip_name']}」。接下來 1 小時傳的照片都會存到這趟相簿。"
        return f"✅ 已把 {saved} 張照片加入「{trip['trip_name']}」相簿。接下來 1 小時傳的照片都會存到這裡；要換旅程請傳「換相簿」。"
    except Error as error:
        connection.rollback()
        print("LINE 選擇相簿失敗：", error)
        return "暫時無法處理，請稍後再試。"
    finally:
        cursor.close()
        connection.close()


def reset(line_sub):
    """「換相簿」：清掉已選的旅程，下一張照片重新問。"""
    connection = get_db_connection()
    if connection is None:
        return "資料庫暫時無法連線，請稍後再試。"
    cursor = connection.cursor(dictionary=True)
    try:
        user = _user(cursor, line_sub)
        if not user:
            return NOT_LINKED
        _write_state(cursor, user["user_id"], {"t": 0, "e": 0, "p": []})
        connection.commit()
        return "好的，下一張照片我會再問你要存到哪一趟旅程的相簿。"
    except Error as error:
        connection.rollback()
        print("LINE 重設相簿失敗：", error)
        return "暫時無法處理，請稍後再試。"
    finally:
        cursor.close()
        connection.close()
