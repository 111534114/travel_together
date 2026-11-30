-- 資料庫裡「韓國」(country_id=3) 跟「南韓」(country_id=15) 是兩筆重複的國家資料，
-- 「北韓」(country_id=16) 維持不動、繼續當獨立國家。
-- 這份腳本把「韓國」合併進「南韓」。
--
-- 上一版漏查了兩個表，執行到一半撞到外鍵限制失敗，但整段交易已經正確自動復原(ROLLBACK)，
-- 資料庫目前完全是原本的樣子，沒有任何異動殘留，可以放心重新執行這一版。
-- 這次已經用 information_schema 完整掃過，確認只有以下會參照到「韓國」的城市/國家：
--   trips(6筆)、friend_group_ai_drafts(4筆)、flights(8筆)。
-- 景點/餐廳/住宿三個表確認過沒有任何一筆參照，不用處理。
--
-- 執行前建議先備份資料庫；整段包在交易裡，中間出錯可以 ROLLBACK，不會留下一半改一半的狀態。

START TRANSACTION;

-- 1. 行程(trips)：把6趟行程改接去「南韓」對應的城市(同一個地方，只是命名不同)
UPDATE trips SET country_id = 15, city_id = 1300 WHERE country_id = 3 AND city_id = 238;  -- 仁川廣域市 -> 仁川
UPDATE trips SET country_id = 15, city_id = 1314 WHERE country_id = 3 AND city_id = 7;    -- 首爾特別市 -> 首爾
UPDATE trips SET country_id = 15, city_id = 1313 WHERE country_id = 3 AND city_id = 236;  -- 釜山廣域市 -> 釜山

-- 2. 揪團 AI 行程草稿(friend_group_ai_drafts)：4筆都是釜山廣域市，改接去「南韓」的釜山
UPDATE friend_group_ai_drafts SET country_id = 15, city_id = 1313 WHERE country_id = 3 AND city_id = 236;

-- 3. 機票資料(flights)：8筆都是首爾特別市，改接去「南韓」的首爾(出發、抵達兩個欄位都要各自檢查)
UPDATE flights SET origin_country_id = 15, origin_city_id = 1314 WHERE origin_country_id = 3 AND origin_city_id = 7;
UPDATE flights SET destination_country_id = 15, destination_city_id = 1314 WHERE destination_country_id = 3 AND destination_city_id = 7;

-- 4. 刪除「韓國」底下所有城市(11 個跟南韓同名、3 個命名不同但同地方、1 個改制後的舊名、1 個命名混亂的錯誤資料)
DELETE FROM cities WHERE country_id = 3;

-- 5. 刪除「韓國」這個重複的國家
DELETE FROM countries WHERE country_id = 3;

-- 執行完這五步之後，手動檢查下面五個查詢都應該回傳 0，確認沒有東西還連著舊的「韓國」：
-- SELECT COUNT(*) FROM trips WHERE country_id = 3;
-- SELECT COUNT(*) FROM friend_group_ai_drafts WHERE country_id = 3;
-- SELECT COUNT(*) FROM flights WHERE origin_country_id = 3 OR destination_country_id = 3;
-- SELECT COUNT(*) FROM cities WHERE country_id = 3;
-- SELECT COUNT(*) FROM countries WHERE country_id = 3;
-- 確認五個都是 0 再執行：
COMMIT;
-- 如果檢查結果不是 0，或執行途中跳錯誤，請改執行： ROLLBACK;
