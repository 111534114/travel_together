-- 行程相簿：每趟行程自己的相簿，只有這趟行程的旅伴看得到(私人)，可以從網站或 LINE 上傳照片。
-- 跟「旅遊相簿」的公開景點貼文(attraction_posts)是分開的：那個是公開、要管理員審核；這個是旅伴之間的私人相簿。
-- 刪除行程時照片紀錄會跟著 CASCADE 刪除(圖片檔案留在 static/uploads/trip_photos)。
-- 此 migration 可重複執行(CREATE TABLE IF NOT EXISTS)。

START TRANSACTION;

CREATE TABLE IF NOT EXISTS `trip_photos` (
  `photo_id` bigint(20) UNSIGNED NOT NULL AUTO_INCREMENT,
  `trip_id` bigint(20) UNSIGNED NOT NULL,
  `uploaded_by` bigint(20) UNSIGNED NOT NULL,
  `image_path` varchar(255) NOT NULL COMMENT '相對於 static/ 的圖片路徑',
  `caption` varchar(200) DEFAULT NULL,
  `source` enum('web','line') NOT NULL DEFAULT 'web' COMMENT '從網站或 LINE 上傳',
  `created_at` datetime NOT NULL DEFAULT current_timestamp(),
  PRIMARY KEY (`photo_id`),
  KEY `idx_trip_photos_trip` (`trip_id`, `created_at`),
  KEY `idx_trip_photos_user` (`uploaded_by`),
  CONSTRAINT `fk_trip_photos_trip` FOREIGN KEY (`trip_id`) REFERENCES `trips` (`trip_id`) ON DELETE CASCADE,
  CONSTRAINT `fk_trip_photos_user` FOREIGN KEY (`uploaded_by`) REFERENCES `users` (`user_id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

COMMIT;
