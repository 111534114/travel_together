-- 「我的旅程」依最後打開的時間排序：記錄每位旅伴最後一次打開每趟行程的時間
-- 依賴既有的 trips、users 資料表；可重複執行（IF NOT EXISTS）
-- 程式第一次用到時也會自動建立，資料庫帳號沒有建表權限時請手動執行這個檔案

CREATE TABLE IF NOT EXISTS trip_views (
    trip_id BIGINT UNSIGNED NOT NULL,
    user_id BIGINT UNSIGNED NOT NULL,
    last_viewed_at DATETIME NOT NULL,
    PRIMARY KEY (trip_id, user_id),
    INDEX idx_trip_views_user (user_id, last_viewed_at),
    CONSTRAINT fk_trip_views_trip FOREIGN KEY (trip_id) REFERENCES trips(trip_id) ON DELETE CASCADE,
    CONSTRAINT fk_trip_views_user FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
) ENGINE=InnoDB;
