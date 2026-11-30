-- 揪團取消、中止與恢復紀錄。先備份共用資料庫；網站不會自動執行本檔。
-- 須先執行既有的 migrate_1102_group_features.sql。
ALTER TABLE friend_groups
    MODIFY COLUMN status ENUM('open','closed','cancelled','interrupted') NOT NULL DEFAULT 'open';

CREATE TABLE IF NOT EXISTS friend_group_lifecycle_events (
    event_id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    group_id BIGINT UNSIGNED NOT NULL,
    actor_id BIGINT UNSIGNED NOT NULL,
    event_type ENUM('cancelled','interrupted','restored','not_formed') NOT NULL,
    reason VARCHAR(500) NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    KEY idx_group_lifecycle (group_id, event_id),
    CONSTRAINT fk_group_lifecycle_group FOREIGN KEY (group_id) REFERENCES friend_groups(group_id) ON DELETE CASCADE,
    CONSTRAINT fk_group_lifecycle_actor FOREIGN KEY (actor_id) REFERENCES users(user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
