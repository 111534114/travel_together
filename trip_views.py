"""記錄每位旅伴最後一次打開每趟行程的時間，「我的旅程」用它把剛剛看過的行程排在最前面。"""

import time

CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS trip_views (
    trip_id BIGINT UNSIGNED NOT NULL,
    user_id BIGINT UNSIGNED NOT NULL,
    last_viewed_at DATETIME NOT NULL,
    PRIMARY KEY (trip_id, user_id),
    INDEX idx_trip_views_user (user_id, last_viewed_at),
    CONSTRAINT fk_trip_views_trip FOREIGN KEY (trip_id) REFERENCES trips(trip_id) ON DELETE CASCADE,
    CONSTRAINT fk_trip_views_user FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
) ENGINE=InnoDB
"""

_table_ready = False
_table_checked_at = 0.0


def table_available(cursor):
    """先確認表在不在(已手動匯入就算沒有建表權限也能用)，不在才自動建立；失敗一分鐘內不再重試。"""
    global _table_ready, _table_checked_at
    if _table_ready:
        return True
    if time.time() - _table_checked_at < 60:
        return False
    _table_checked_at = time.time()
    for sql in ("SELECT 1 FROM trip_views LIMIT 0", CREATE_TABLE_SQL):
        try:
            cursor.execute(sql)
            if sql.startswith("SELECT"):
                cursor.fetchall()
            _table_ready = True
            return True
        except Exception as error:
            if not sql.startswith("SELECT"):
                print("無法建立 trip_views 資料表：", error)
    return False


def touch(cursor, trip_id, user_id):
    """記下這個人剛剛打開了這趟行程。呼叫端負責 commit；失敗不影響頁面。"""
    try:
        if table_available(cursor):
            cursor.execute("""INSERT INTO trip_views (trip_id, user_id, last_viewed_at) VALUES (%s, %s, NOW())
                              ON DUPLICATE KEY UPDATE last_viewed_at = NOW()""", (trip_id, user_id))
    except Exception as error:
        print("記錄行程瀏覽時間失敗：", error)
