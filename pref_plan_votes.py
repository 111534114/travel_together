"""偏好行程「加入前投票」：勾選的推薦地點各自發起一個贊成／反對投票(沿用網站的 votes 資料表)，
旅伴在「提案與投票」投票；通過的項目再由建立者／共同編輯者一鍵加進每日行程。

推薦行程是依每個人自己的偏好排的，所以發起投票時把地點資料存一份在 pref_plan_vote_items，
之後加入行程用這份資料，不必再重新推薦。
"""

import math
import time
from datetime import datetime, timedelta

VOTE_DAYS = (1, 2, 3)
TITLE_PREFIX = "偏好行程："

CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS pref_plan_vote_items (
    vote_id BIGINT UNSIGNED PRIMARY KEY,
    trip_id BIGINT UNSIGNED NOT NULL,
    kind ENUM('attraction','restaurant') NOT NULL,
    place_id BIGINT UNSIGNED NOT NULL,
    plan_date DATE NOT NULL,
    start_time VARCHAR(5) NULL,
    name VARCHAR(150) NOT NULL,
    address VARCHAR(255) NULL,
    reason VARCHAR(255) NULL,
    added_at DATETIME NULL,
    INDEX idx_pref_plan_vote_items_trip (trip_id),
    CONSTRAINT fk_pref_plan_vote_items_vote FOREIGN KEY (vote_id) REFERENCES votes(vote_id) ON DELETE CASCADE,
    CONSTRAINT fk_pref_plan_vote_items_trip FOREIGN KEY (trip_id) REFERENCES trips(trip_id) ON DELETE CASCADE
) ENGINE=InnoDB
"""

_table_ready = False
_table_checked_at = 0.0


def table_available(cursor):
    """資料表不存在時自動建立；建立失敗一分鐘內不再重試。"""
    global _table_ready, _table_checked_at
    if _table_ready:
        return True
    if time.time() - _table_checked_at < 60:
        return False
    _table_checked_at = time.time()
    try:  # 先確認表在不在：已經手動匯入的話，就算資料庫帳號沒有建表權限也能用
        cursor.execute("SELECT 1 FROM pref_plan_vote_items LIMIT 0")
        cursor.fetchall()
        _table_ready = True
        return True
    except Exception:
        pass
    try:
        cursor.execute(CREATE_TABLE_SQL)
        _table_ready = True
    except Exception as error:
        print("無法建立 pref_plan_vote_items 資料表：", error)
    return _table_ready


def needed_agrees(member_count):
    """至少要一半(無條件進位)的旅伴同意才算通過。"""
    return max(1, math.ceil(max(1, member_count) / 2))


def is_passed(item, member_count):
    return item["agree"] > item["disagree"] and item["agree"] >= needed_agrees(member_count)


def create_votes(cursor, trip_id, user_id, items, days=1):
    """每個地點發起一個贊成／反對投票。items 是推薦清單裡的項目(要有 date)。回傳發起的投票 id 清單。"""
    deadline = datetime.now() + timedelta(days=days if days in VOTE_DAYS else 1)
    created = []
    for item in items:
        title = f"{TITLE_PREFIX}{item['date'].strftime('%m/%d')} {item.get('time') or ''} {item['name']}".replace("  ", " ")
        cursor.execute("""INSERT INTO votes (trip_id,created_by,title,vote_type,deadline_at)
                          VALUES (%s,%s,%s,'approval',%s)""", (trip_id, user_id, title[:150], deadline))
        vote_id = cursor.lastrowid
        cursor.execute("""INSERT INTO pref_plan_vote_items (vote_id,trip_id,kind,place_id,plan_date,start_time,name,address,reason)
                          VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                       (vote_id, trip_id, item["kind"], item["place_id"], item["date"], item.get("time"),
                        item["name"][:150], (item.get("address") or None) and item["address"][:255],
                        (item.get("reason") or None) and item["reason"][:255]))
        created.append(vote_id)
    return created


def load(cursor, trip_id, member_count):
    """這趟行程所有偏好行程投票(還在的)，附上票數、是否通過、是否已結束。"""
    cursor.execute("""
        SELECT i.*, v.status, v.deadline_at, v.created_by,
               COALESCE(u.nickname, u.full_name) AS creator_name,
               (SELECT COUNT(*) FROM vote_records r WHERE r.vote_id=v.vote_id AND r.approval_choice='agree') AS agree,
               (SELECT COUNT(*) FROM vote_records r WHERE r.vote_id=v.vote_id AND r.approval_choice='disagree') AS disagree
        FROM pref_plan_vote_items i
        JOIN votes v ON v.vote_id = i.vote_id
        JOIN users u ON u.user_id = v.created_by
        WHERE i.trip_id=%s AND v.status <> 'cancelled'
        ORDER BY i.plan_date, i.start_time, i.vote_id
    """, (trip_id,))
    now = datetime.now()
    rows = cursor.fetchall()
    for row in rows:
        row["agree"], row["disagree"] = int(row["agree"] or 0), int(row["disagree"] or 0)
        row["ended"] = row["status"] != "open" or row["deadline_at"] < now
        row["passed"] = is_passed(row, member_count)
    return rows


def pending_keys(rows):
    """已經在投票中(或通過但還沒加入)的地點，推薦清單上就不能再勾選發起投票。"""
    return {f"{row['kind']}:{row['place_id']}" for row in rows if not row["added_at"] and not (row["ended"] and not row["passed"])}


def mark_added(cursor, vote_ids):
    for vote_id in vote_ids:
        cursor.execute("UPDATE pref_plan_vote_items SET added_at=NOW() WHERE vote_id=%s", (vote_id,))
        cursor.execute("UPDATE votes SET status='closed' WHERE vote_id=%s AND status='open'", (vote_id,))
