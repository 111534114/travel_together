-- 偏好行程「加入前投票」：記錄每個投票對應的推薦地點，投票通過後照這份資料加入每日行程
-- 依賴既有的 votes、trips 資料表；可重複執行（IF NOT EXISTS）
-- 程式第一次用到時也會自動建立，資料庫帳號沒有建表權限時請手動執行這個檔案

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
) ENGINE=InnoDB;
