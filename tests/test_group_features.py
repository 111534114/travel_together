import json
import re
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import MagicMock, patch

from flask import render_template, session

from app import app
from blueprints.friend_groups import _active_group_access, _album_image_type, _group_attendance_availability, _registration_deadline, ai_plan, approve_group_member, delete_group, leave_group, new_group, save_ai_plan
from blueprints.member import chat_feed, chat_remove, chat_send
from group_ai_planner import generate_plan, itinerary_notes, normalize_plan
from chat_moderation import blocked_term, parse_terms
from content_admin_permissions import _ENDPOINT_ACTIONS


class FakeCursor:
    def __init__(self, rows):
        self.rows = iter(rows)
        self.queries = []

    def execute(self, query, params=None):
        self.queries.append((query, params))

    def fetchone(self):
        return next(self.rows)


class GroupFeatureTests(unittest.TestCase):
    def test_past_group_is_not_labeled_open_in_manage_page(self):
        with app.test_request_context("/member/friend-groups/groups/8/manage"):
            group = {"group_id": 8, "title": "宜蘭一日遊", "event_date": date(2026, 11, 16),
                     "end_date": None, "location": "宜蘭", "trip_id": None, "status": "open"}
            can_mark_attended, can_mark_no_show = _group_attendance_availability(group, datetime(2026, 11, 18))
            html = render_template("member/friend_groups/group_manage.html", group=group,
                                   members=[], today=date(2026, 11, 18),
                                   can_mark_attended=can_mark_attended, can_mark_no_show=can_mark_no_show)
            self.assertIn("已結束", html)
            self.assertNotIn("開放中", html)
            group["status"] = "cancelled"
            can_mark_attended, can_mark_no_show = _group_attendance_availability(group, datetime(2026, 11, 18))
            cancelled_html = render_template("member/friend_groups/group_manage.html", group=group,
                                             members=[], today=date(2026, 11, 18),
                                             can_mark_attended=can_mark_attended, can_mark_no_show=can_mark_no_show)
            self.assertIn("已取消", cancelled_html)
            self.assertNotIn("已結束", cancelled_html)

    def test_new_group_post_has_matching_insert_parameters(self):
        cursor = MagicMock()
        cursor.fetchone.return_value = {
            "trip_id": 8, "trip_name": "宜蘭一日遊", "start_date": date(2099, 1, 5),
            "end_date": date(2099, 1, 5), "country_id": 1, "city_id": 2, "country_name": "台灣",
        }
        cursor.lastrowid = 9
        connection = MagicMock()
        connection.cursor.return_value = cursor
        tier = {"level": 1, "allow_multi_day": False, "can_host_international": False, "max_capacity": 6,
                "hosted_required": 3, "rating_required": 4.5}
        form = {"existing_trip_id": "8", "title": "宜蘭一日遊", "event_date": "2099-01-05",
                "registration_lead_days": "2", "start_time": "09:00", "end_time": "18:30"}
        with app.test_request_context("/member/friend-groups/groups/new", method="POST", data=form):
            session.update(user_id=2, role="member")
            with patch("blueprints.friend_groups._connection_or_home", return_value=connection), \
                 patch("blueprints.friend_groups._can_use_groups", return_value=True), \
                 patch("blueprints.friend_groups._has_completed_onboarding", return_value=True), \
                 patch("blueprints.friend_groups._host_tier", return_value=tier), \
                 patch("blueprints.friend_groups.get_countries", return_value=[]), \
                 patch("blueprints.friend_groups.get_cities", return_value=[]), \
                 patch("blueprints.friend_groups._city_matches_country", return_value=True), \
                 patch("blueprints.friend_groups._is_domestic_country", return_value=True):
                response = new_group()
        inserts = [call.args for call in cursor.execute.call_args_list if "INSERT INTO friend_groups" in call.args[0]]
        self.assertEqual(response.status_code, 302)
        self.assertEqual(len(inserts), 1)
        self.assertEqual(inserts[0][0].count("%s"), len(inserts[0][1]))
        connection.commit.assert_called_once()

    def test_new_group_offers_first_and_last_itinerary_times(self):
        cursor = MagicMock()
        cursor.fetchall.return_value = [{
            "trip_id": 8, "trip_name": "宜蘭一日遊", "start_date": date(2099, 1, 5),
            "end_date": date(2099, 1, 5), "country_id": 1, "city_id": 2, "country_name": "台灣",
            "first_start_time": "09:00", "last_end_time": "18:30",
        }]
        connection = MagicMock()
        connection.cursor.return_value = cursor
        tier = {"level": 1, "label": "新手團長", "avg_rating": None,
                "hosted_count": 0, "max_capacity": 6, "hosted_required": 3,
                "rating_required": 4.5, "allow_multi_day": False, "can_host_international": False}
        with app.test_request_context("/member/friend-groups/groups/new"):
            session.update(user_id=2, role="member")
            with patch("blueprints.friend_groups._connection_or_home", return_value=connection), \
                 patch("blueprints.friend_groups._can_use_groups", return_value=True), \
                 patch("blueprints.friend_groups._has_completed_onboarding", return_value=True), \
                 patch("blueprints.friend_groups._host_tier", return_value=tier), \
                 patch("blueprints.friend_groups.get_countries", return_value=[]), \
                 patch("blueprints.friend_groups.get_cities", return_value=[]):
                html = new_group()
        self.assertIn('data-start-time="09:00"', html)
        self.assertIn('data-end-time="18:30"', html)
        query = cursor.execute.call_args.args[0]
        self.assertIn("i.start_time IS NOT NULL", query)
        self.assertIn("i.end_time IS NOT NULL", query)
        self.assertIn("i.itinerary_date DESC, i.end_time DESC", query)

    def test_only_host_can_delete_cancelled_group(self):
        for group in ({"host_user_id": 2, "status": "open"},
                      {"host_user_id": 3, "status": "cancelled"}, None):
            with self.subTest(group=group):
                cursor = MagicMock()
                cursor.fetchone.return_value = group
                connection = MagicMock()
                connection.cursor.return_value = cursor
                with app.test_request_context("/member/friend-groups/groups/8/delete", method="POST"):
                    session.update(user_id=2, role="member")
                    with patch("blueprints.friend_groups._connection_or_home", return_value=connection):
                        response = delete_group(8)
                self.assertEqual(response.status_code, 302)
                self.assertFalse(any("DELETE FROM friend_groups" in call.args[0] for call in cursor.execute.call_args_list))
                connection.commit.assert_not_called()

    def test_host_deletes_cancelled_group_without_deleting_linked_trip(self):
        cursor = MagicMock()
        cursor.fetchone.side_effect = [
            {"host_user_id": 2, "status": "cancelled", "event_date": date(2099, 1, 5), "start_time": "09:00"},
            {"applications": 0, "photos": 0, "reviews": 0, "trip_reviews": 0, "reports": 0},
        ]
        cursor.fetchall.return_value = []
        connection = MagicMock()
        connection.cursor.return_value = cursor
        with app.test_request_context("/member/friend-groups/groups/8/delete", method="POST"):
            session.update(user_id=2, role="member")
            with patch("blueprints.friend_groups._connection_or_home", return_value=connection):
                response = delete_group(8)
        self.assertEqual(response.status_code, 302)
        queries = [call.args[0] for call in cursor.execute.call_args_list]
        self.assertTrue(any("DELETE FROM friend_groups" in query for query in queries))
        self.assertFalse(any("DELETE FROM trips" in query for query in queries))
        connection.commit.assert_called_once()

    def test_chat_feed_returns_json_for_trip_owner(self):
        cursor = MagicMock()
        cursor.fetchall.side_effect = [[], []]
        cursor.fetchone.return_value = {"latest": 0}
        connection = MagicMock()
        connection.cursor.return_value = cursor
        with app.test_request_context("/member/trips/8/chat?after=1"):
            session.update(user_id=2, role="member")
            with patch("blueprints.member.get_db_connection", return_value=connection), \
                 patch("blueprints.member._member_access", return_value={"member_role": "owner"}), \
                 patch("blueprints.member._chat_reply_available", return_value=False), \
                 patch("blueprints.member._chat_members", return_value=[]), \
                 patch("blueprints.member._open_vote_progress", return_value=[]):
                response = chat_feed(8)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["can_moderate"])

    def test_album_image_type_supports_allowed_headers(self):
        self.assertEqual(_album_image_type(b"\xff\xd8\xff\xe0data"), "jpeg")
        self.assertEqual(_album_image_type(b"\x89PNG\r\n\x1a\ndata"), "png")
        self.assertEqual(_album_image_type(b"GIF89adata"), "gif")
        self.assertEqual(_album_image_type(b"RIFF\x04\x00\x00\x00WEBPdata"), "webp")
        self.assertIsNone(_album_image_type(b"RIFF\x04\x00\x00\x00WAVEdata"))
        self.assertIsNone(_album_image_type(b"not an image"))

    def test_report_handling_requires_admin_edit_permission(self):
        self.assertEqual(_ENDPOINT_ACTIONS["friend_groups_admin"]["handle_group_report"], "edit")

    def test_removed_member_cannot_access_group_private_content(self):
        cursor = FakeCursor([{"group_id": 3, "host_user_id": 1, "trip_id": 9}, None])
        self.assertIsNone(_active_group_access(cursor, 3, 2))
        self.assertIn("m.status='approved'", cursor.queries[-1][0])
        self.assertIn("tm.join_status='accepted'", cursor.queries[-1][0])

    def test_host_can_access_group_private_content(self):
        cursor = FakeCursor([{"group_id": 3, "host_user_id": 1, "trip_id": 9}])
        self.assertEqual(_active_group_access(cursor, 3, 1)["group_id"], 3)
        self.assertEqual(len(cursor.queries), 1)

    def test_ai_plan_drops_dates_outside_trip_and_invalid_items(self):
        plan = normalize_plan({"summary": "台北行", "items": [
            {"date": "2026-12-01", "type": "transport", "title": "搭乘交通", "estimated_cost": 500},
            {"date": "2026-12-10", "type": "attraction", "title": "不在行程內"},
            {"date": "2026-12-02", "type": "unknown", "title": "不支援"},
        ]}, date(2026, 12, 1), date(2026, 12, 3))
        self.assertEqual(len(plan["items"]), 1)
        self.assertEqual(plan["items"][0]["type"], "transport")

    def test_ai_plan_requires_a_valid_item(self):
        with self.assertRaises(ValueError):
            normalize_plan({"items": [{"date": "2026-12-10", "type": "other", "title": "X"}]},
                           date(2026, 12, 1), date(2026, 12, 3))

    def test_ai_plan_keeps_item_explanations_and_older_drafts(self):
        item = {"date": "2026-12-01", "type": "attraction", "title": "公園",
                "notes": "門票請確認", "recommendation_reason": "符合戶外散步需求",
                "verification_note": "開放時間與交通請確認"}
        normalized = normalize_plan({"items": [item]}, date(2026, 12, 1), date(2026, 12, 1))["items"][0]
        saved_notes = itinerary_notes(normalized)
        self.assertIn("推薦原因：符合戶外散步需求", saved_notes)
        self.assertIn("待確認：開放時間與交通請確認", saved_notes)
        self.assertIn("備註：門票請確認", saved_notes)
        old_item = normalize_plan({"items": [{"date": "2026-12-01", "type": "attraction",
                                               "title": "舊草稿", "notes": "原本備註"}]},
                                  date(2026, 12, 1), date(2026, 12, 1))["items"][0]
        self.assertEqual(itinerary_notes(old_item), "原本備註")

    def test_ai_plan_requires_line_for_get_post_and_save(self):
        for path, method in [
            ("/member/friend-groups/ai-plan", "GET"),
            ("/member/friend-groups/ai-plan", "POST"),
            ("/member/friend-groups/ai-plan/3/save", "POST"),
        ]:
            with self.subTest(path=path, method=method):
                connection = MagicMock()
                with app.test_request_context(path, method=method):
                    session.update(user_id=2, role="member")
                    with patch("blueprints.friend_groups._connection_or_home", return_value=connection), \
                         patch("blueprints.friend_groups._has_line_bound", return_value=False):
                        response = ai_plan() if path.endswith("ai-plan") else save_ai_plan(3)
                self.assertEqual(response.status_code, 302)
                self.assertIn("/line/bind", response.location)
                connection.cursor.return_value.execute.assert_not_called()
                connection.cursor.return_value.close.assert_called_once()
                connection.close.assert_called_once()

    def test_ai_plan_shows_missing_key_beside_disabled_button(self):
        connection = MagicMock()
        with app.test_request_context("/member/friend-groups/ai-plan"):
            session.update(user_id=2, role="member")
            with patch("blueprints.friend_groups._connection_or_home", return_value=connection), \
                 patch("blueprints.friend_groups._has_line_bound", return_value=True), \
                 patch("blueprints.friend_groups.get_countries", return_value=[]), \
                 patch("blueprints.friend_groups.get_cities", return_value=[]), \
                 patch("blueprints.friend_groups.ANTHROPIC_API_KEY", ""), \
                 patch("blueprints.friend_groups.GEMINI_API_KEY", ""), \
                 patch("blueprints.friend_groups._taipei_now", return_value=datetime(2026, 12, 17, 12)):
                html = ai_plan()
        self.assertIn("智慧規劃尚未啟用", html)
        self.assertIn("伺服器尚未設定智慧規劃服務金鑰", html)
        self.assertIn('disabled aria-describedby="aiPlanStatus"', html)
        self.assertIn('name="country_name"', html)
        self.assertIn('id="aiCountrySuggestions"', html)
        self.assertIn('name="start_date" min="2026-12-17"', html)
        self.assertIn('name="end_date" min="2026-12-17"', html)

    def test_ai_plan_region_picker_uses_existing_destination_fields(self):
        connection = MagicMock()
        with app.test_request_context("/member/friend-groups/ai-plan"):
            session.update(user_id=2, role="member")
            with patch("blueprints.friend_groups._connection_or_home", return_value=connection), \
                 patch("blueprints.friend_groups._has_line_bound", return_value=True), \
                 patch("blueprints.friend_groups.get_countries", return_value=[{"country_id": 1, "name": "日本"}]), \
                 patch("blueprints.friend_groups.get_cities", return_value=[{"city_id": 2, "country_id": 1,
                                                                             "name": "東京都", "region": "關東"}]):
                page = ai_plan()
        picker_data = re.search(r'<script type="application/json" id="aiRegionData">(.*?)</script>', page)
        self.assertIsNotNone(picker_data)
        region = json.loads(picker_data.group(1))
        self.assertEqual(region["countries"][0]["continent"], "亞洲")
        self.assertEqual(region["cities"][0]["region"], "關東")
        self.assertIn('id="aiRegionTrigger"', page)
        self.assertIn('name="country_name"', page)
        self.assertIn('name="city_id"', page)

    def test_ai_plan_checks_draft_table_before_calling_external_ai(self):
        cursor = MagicMock()
        cursor.fetchone.side_effect = [{"name": "日本"}, {"name": "東京"}, {"table_count": 0}]
        connection = MagicMock()
        connection.cursor.return_value = cursor
        form = {"country_name": "日本", "city_id": "2", "start_date": "2099-01-01",
                "end_date": "2099-01-02", "people_count": "2", "budget": "1000",
                "user_request": "景點與美食"}
        with app.test_request_context("/member/friend-groups/ai-plan", method="POST", data=form):
            session.update(user_id=2, role="member")
            with patch("blueprints.friend_groups._connection_or_home", return_value=connection), \
                 patch("blueprints.friend_groups._has_line_bound", return_value=True), \
                 patch("blueprints.friend_groups.get_countries", return_value=[{"country_id": 1, "name": "日本"}]), \
                 patch("blueprints.friend_groups.get_cities", return_value=[{"city_id": 2, "country_id": 1, "name": "東京"}]), \
                 patch("blueprints.friend_groups._city_matches_country", return_value=True) as matches, \
                 patch("blueprints.friend_groups.ANTHROPIC_API_KEY", "test-key"), \
                 patch("blueprints.friend_groups.generate_plan") as generate:
                response, status = ai_plan()
        self.assertEqual(status, 400)
        self.assertIn("AI 草稿資料表尚未建立", response)
        self.assertIn("景點與美食", response)
        matches.assert_called_once_with(cursor, "1", "2")
        generate.assert_not_called()

    def test_ai_plan_rejects_past_date_in_taipei_before_external_ai(self):
        cursor = MagicMock()
        connection = MagicMock()
        connection.cursor.return_value = cursor
        form = {"country_name": "日本", "city_id": "2", "start_date": "2026-12-16",
                "end_date": "2026-12-17", "people_count": "2", "budget": "1000",
                "user_request": "景點與美食"}
        with app.test_request_context("/member/friend-groups/ai-plan", method="POST", data=form):
            session.update(user_id=2, role="member")
            with patch("blueprints.friend_groups._connection_or_home", return_value=connection), \
                 patch("blueprints.friend_groups._has_line_bound", return_value=True), \
                 patch("blueprints.friend_groups.get_countries", return_value=[{"country_id": 1, "name": "日本"}]), \
                 patch("blueprints.friend_groups.get_cities", return_value=[{"city_id": 2, "country_id": 1, "name": "東京"}]), \
                 patch("blueprints.friend_groups._city_matches_country", return_value=True), \
                 patch("blueprints.friend_groups._taipei_now", return_value=datetime(2026, 12, 17, 12)), \
                 patch("blueprints.friend_groups.GEMINI_API_KEY", "test-key"), \
                 patch("blueprints.friend_groups.generate_plan") as generate:
                response, status = ai_plan()
        self.assertEqual(status, 400)
        self.assertIn("從今天起", response)
        generate.assert_not_called()

    def test_ai_plan_rejects_country_name_outside_suggestions(self):
        cursor = MagicMock()
        connection = MagicMock()
        connection.cursor.return_value = cursor
        form = {"country_name": "不存在的國家", "city_id": "2", "start_date": "2099-01-01",
                "end_date": "2099-01-02", "people_count": "2", "budget": "1000",
                "user_request": "景點與美食"}
        with app.test_request_context("/member/friend-groups/ai-plan", method="POST", data=form):
            session.update(user_id=2, role="member")
            with patch("blueprints.friend_groups._connection_or_home", return_value=connection), \
                 patch("blueprints.friend_groups._has_line_bound", return_value=True), \
                 patch("blueprints.friend_groups.get_countries", return_value=[{"country_id": 1, "name": "日本"}]), \
                 patch("blueprints.friend_groups.get_cities", return_value=[]), \
                 patch("blueprints.friend_groups.GEMINI_API_KEY", "test-key"), \
                 patch("blueprints.friend_groups.generate_plan") as generate:
                response, status = ai_plan()
        self.assertEqual(status, 400)
        self.assertIn("請輸入清單中的國家名稱", response)
        generate.assert_not_called()

    def test_ai_plan_passes_selected_needs_and_stores_them_in_draft(self):
        cursor = MagicMock()
        cursor.fetchone.side_effect = [{"name": "日本"}, {"name": "東京"}, {"table_count": 1}]
        cursor.lastrowid = 9
        connection = MagicMock()
        connection.cursor.return_value = cursor
        form = {"country_name": "日本", "city_id": "2", "start_date": "2099-01-01",
                "end_date": "2099-01-02", "people_count": "2", "budget": "1000",
                "user_request": "景點與美食", "no_car": "1", "rain_backup": "1"}
        with app.test_request_context("/member/friend-groups/ai-plan", method="POST", data=form):
            session.update(user_id=2, role="member")
            with patch("blueprints.friend_groups._connection_or_home", return_value=connection), \
                 patch("blueprints.friend_groups._has_line_bound", return_value=True), \
                 patch("blueprints.friend_groups.get_countries", return_value=[{"country_id": 1, "name": "日本"}]), \
                 patch("blueprints.friend_groups.get_cities", return_value=[{"city_id": 2, "country_id": 1, "name": "東京"}]), \
                 patch("blueprints.friend_groups._city_matches_country", return_value=True), \
                 patch("blueprints.friend_groups.GEMINI_API_KEY", "test-key"), \
                 patch("blueprints.friend_groups.generate_plan", return_value={"summary": "東京行",
                       "items": [{"date": "2099-01-01", "type": "attraction", "title": "公園"}]}) as generate:
                response = ai_plan()
        self.assertEqual(response.status_code, 302)
        self.assertIn("draft_id=9", response.location)
        self.assertEqual(generate.call_args.kwargs["requirements"], ["no_car", "rain_backup"])
        draft_insert = next(call for call in cursor.execute.call_args_list
                            if "INSERT INTO friend_group_ai_drafts" in call.args[0])
        self.assertEqual(json.loads(draft_insert.args[1][-1])["requirements"], ["no_car", "rain_backup"])

    def test_ai_plan_preview_renders_new_and_old_drafts(self):
        for item, expected in [
            ({"date": "2099-01-01", "type": "attraction", "title": "公園",
              "recommendation_reason": "適合散步", "verification_note": "交通待查"}, "適合散步"),
            ({"date": "2099-01-01", "type": "attraction", "title": "舊草稿"}, "未提供具體原因"),
        ]:
            with self.subTest(expected=expected):
                cursor = MagicMock()
                cursor.fetchone.return_value = {"draft_id": 3, "draft_json": json.dumps({
                    "summary": "一日遊", "items": [item], "requirements": ["no_car"]})}
                connection = MagicMock()
                connection.cursor.return_value = cursor
                with app.test_request_context("/member/friend-groups/ai-plan?draft_id=3"):
                    session.update(user_id=2, role="member")
                    with patch("blueprints.friend_groups._connection_or_home", return_value=connection), \
                         patch("blueprints.friend_groups._has_line_bound", return_value=True), \
                         patch("blueprints.friend_groups.get_countries", return_value=[]), \
                         patch("blueprints.friend_groups.get_cities", return_value=[]):
                        page = ai_plan()
                self.assertIn(expected, page)
                self.assertIn("待確認：", page)
                self.assertIn("不開車", page)

    def test_gemini_plan_uses_key_header_and_normalizes_response(self):
        item = {"date": "2026-12-01", "type": "attraction", "title": "台北101"}
        response = MagicMock()
        response.json.return_value = {"candidates": [{"content": {"parts": [{"text": '{"items": ['},
                                                                       {"text": json.dumps(item) + "]}"}]}}]}
        with patch("group_ai_planner.GEMINI_API_KEY", "test-gemini"), \
             patch("group_ai_planner.ANTHROPIC_API_KEY", "test-anthropic"), \
             patch("group_ai_planner.requests.post", return_value=response) as post:
            plan = generate_plan("景點", "台灣", "台北", date(2026, 12, 1), date(2026, 12, 2), 2, 1000)
        self.assertEqual(plan["items"][0]["title"], "台北101")
        self.assertIn("/models/gemini-3.5-flash-lite:generateContent", post.call_args.args[0])
        self.assertEqual(post.call_args.kwargs["headers"]["x-goog-api-key"], "test-gemini")
        self.assertNotIn("test-gemini", post.call_args.args[0])

    def test_ai_plan_prompt_includes_only_selected_travel_needs(self):
        response = MagicMock(status_code=200)
        response.json.return_value = {"candidates": [{"content": {"parts": [{"text": json.dumps({
            "items": [{"date": "2026-12-01", "type": "attraction", "title": "公園",
                       "recommendation_reason": "適合散步", "verification_note": "交通待查"}]
        })}]}}]}
        with patch("group_ai_planner.GEMINI_API_KEY", "test-key"), \
             patch("group_ai_planner.requests.post", return_value=response) as post:
            plan = generate_plan("散步", "台灣", "台北", date(2026, 12, 1), date(2026, 12, 1), 2, 1000,
                                 requirements=["no_car", "rain_backup", "unknown"])
        prompt = post.call_args.kwargs["json"]["contents"][0]["parts"][0]["text"]
        self.assertIn("不開車，優先安排大眾運輸", prompt)
        self.assertIn("需要雨天可替換的室內備案", prompt)
        self.assertNotIn("同行有長輩，安排休息時間", prompt)
        self.assertNotIn("unknown", prompt)
        self.assertEqual(plan["items"][0]["recommendation_reason"], "適合散步")

    def test_gemini_retries_503_then_reports_service_busy(self):
        unavailable = MagicMock(status_code=503)
        with patch("group_ai_planner.GEMINI_API_KEY", "test-gemini"), \
             patch("group_ai_planner.requests.post", side_effect=[unavailable] * 3) as post, \
             patch("group_ai_planner.random.uniform", return_value=0), \
             patch("group_ai_planner.time.sleep") as sleep:
            with self.assertRaisesRegex(ValueError, "目前繁忙（503）"):
                generate_plan("景點", "台灣", "台北", date(2026, 12, 1), date(2026, 12, 2), 2, 1000)
        self.assertEqual(post.call_count, 3)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [2, 4])

    def test_gemini_retry_can_recover(self):
        unavailable = MagicMock(status_code=503)
        recovered = MagicMock(status_code=200)
        recovered.json.return_value = {"candidates": [{"content": {"parts": [{"text": json.dumps({
            "items": [{"date": "2026-12-01", "type": "attraction", "title": "台北101"}]
        })}]}}]}
        with patch("group_ai_planner.GEMINI_API_KEY", "test-gemini"), \
             patch("group_ai_planner.requests.post", side_effect=[unavailable, recovered]) as post, \
             patch("group_ai_planner.time.sleep"):
            plan = generate_plan("景點", "台灣", "台北", date(2026, 12, 1), date(2026, 12, 2), 2, 1000)
        self.assertEqual(post.call_count, 2)
        self.assertEqual(plan["items"][0]["title"], "台北101")

    def test_gemini_retry_can_recover_on_third_attempt(self):
        unavailable = MagicMock(status_code=503)
        recovered = MagicMock(status_code=200)
        recovered.json.return_value = {"candidates": [{"content": {"parts": [{"text": json.dumps({
            "items": [{"date": "2026-12-01", "type": "attraction", "title": "台北101"}]
        })}]}}]}
        with patch("group_ai_planner.GEMINI_API_KEY", "test-gemini"), \
             patch("group_ai_planner.requests.post", side_effect=[unavailable, unavailable, recovered]) as post, \
             patch("group_ai_planner.random.uniform", return_value=0), \
             patch("group_ai_planner.time.sleep") as sleep:
            plan = generate_plan("景點", "台灣", "台北", date(2026, 12, 1), date(2026, 12, 2), 2, 1000)
        self.assertEqual(post.call_count, 3)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [2, 4])
        self.assertEqual(plan["items"][0]["title"], "台北101")

    def test_saving_ai_draft_is_private_even_if_public_is_submitted(self):
        cursor = MagicMock()
        cursor.fetchone.return_value = {
            "draft_json": json.dumps({"items": [{"date": "2026-12-01", "type": "attraction", "title": "台北101",
                                                  "recommendation_reason": "符合城市景觀需求",
                                                  "verification_note": "門票與開放時間請確認"}]}),
            "start_date": date(2026, 12, 1), "end_date": date(2026, 12, 2),
            "country_id": 1, "city_id": 2, "people_count": 2, "budget": 1000,
            "user_request": "景點",
        }
        cursor.lastrowid = 17
        connection = MagicMock()
        connection.cursor.return_value = cursor
        with app.test_request_context("/member/friend-groups/ai-plan/3/save", method="POST", data={"title": "台北兩日遊", "visibility": "public"}):
            session.update(user_id=2, role="member")
            with patch("blueprints.friend_groups._connection_or_home", return_value=connection):
                with patch("blueprints.friend_groups._has_line_bound", return_value=True):
                    response = save_ai_plan(3)
        self.assertEqual(response.status_code, 302)
        inserts = [call.args[0] for call in cursor.execute.call_args_list if "INSERT INTO trips" in call.args[0]]
        self.assertEqual(len(inserts), 1)
        self.assertIn("'private','planning'", inserts[0])
        itinerary_insert = next(call for call in cursor.execute.call_args_list if "INSERT INTO itineraries" in call.args[0])
        self.assertIn("推薦原因：符合城市景觀需求", itinerary_insert.args[1][8])
        self.assertIn("待確認：門票與開放時間請確認", itinerary_insert.args[1][8])
        connection.commit.assert_called_once()

    def test_approval_adds_viewer_to_linked_trip(self):
        cursor = MagicMock()
        cursor.fetchone.side_effect = [
            {"host_user_id": 1, "title": "測試團", "capacity": 5, "trip_id": 8, "status": "open",
             "event_date": date(2099, 1, 5), "start_time": "09:00"},
            {"status": "pending"}, {"c": 0},
        ]
        connection = MagicMock()
        connection.cursor.return_value = cursor
        with app.test_request_context("/member/friend-groups/groups/3/members/2/approve", method="POST"):
            session.update(user_id=1, role="member")
            with patch("blueprints.friend_groups.get_db_connection", return_value=connection), \
                 patch("blueprints.friend_groups.send_notification"):
                approve_group_member(3, 2)
        connection.commit.assert_called_once()
        statements = "\n".join(call.args[0] for call in cursor.execute.call_args_list)
        self.assertIn("member_role='viewer'", statements)
        self.assertIn("join_status='accepted'", statements)

    def test_chat_terms_normalize_spacing_and_fullwidth(self):
        cursor = MagicMock()
        cursor.fetchone.return_value = {"setting_value": "保證獲利,色情服務"}
        self.assertEqual(blocked_term(cursor, "保 證 獲 利"), "保證獲利")
        self.assertEqual(blocked_term(cursor, "色情 服務"), "色情服務")
        self.assertIsNone(blocked_term(cursor, "集合時間是早上九點"))
        self.assertEqual(parse_terms("詐騙，匯款\n詐騙"), ["詐騙", "匯款"])

    def test_group_registration_deadline_uses_selected_lead_days(self):
        cursor = MagicMock()
        cursor.fetchone.return_value = {"setting_value": "3"}
        group = {"group_id": 9, "event_date": date(2026, 12, 10)}
        self.assertEqual(_registration_deadline(cursor, group), date(2026, 12, 7))
        self.assertEqual(group["registration_lead_days"], 3)

    def test_trip_chat_rejects_blocked_content_before_insert(self):
        cursor = MagicMock()
        cursor.fetchone.return_value = {"setting_value": "保證獲利"}
        connection = MagicMock()
        connection.cursor.return_value = cursor
        with app.test_request_context("/member/trips/8/chat", method="POST", json={"content": "保證獲利，請匯款"}):
            session.update(user_id=2, role="member")
            with patch("blueprints.member.get_db_connection", return_value=connection), \
                 patch("blueprints.member._member_access", return_value={"member_role": "viewer"}):
                response, status = chat_send(8)
        self.assertEqual(status, 400)
        self.assertIn("禁止內容", response.get_json()["error"])
        connection.commit.assert_not_called()

    def test_trip_owner_can_remove_chat_message_with_audit_log(self):
        cursor = MagicMock()
        cursor.fetchone.return_value = {"content": "不當訊息"}
        cursor.rowcount = 1
        connection = MagicMock()
        connection.cursor.return_value = cursor
        with app.test_request_context("/member/trips/8/chat/4/remove", method="POST"):
            session.update(user_id=2, role="member")
            with patch("blueprints.member.get_db_connection", return_value=connection), \
                 patch("blueprints.member._member_access", return_value={"member_role": "owner"}):
                response = chat_remove(8, 4)
        self.assertTrue(response.get_json()["ok"])
        statements = "\n".join(call.args[0] for call in cursor.execute.call_args_list)
        self.assertIn("INSERT INTO edit_logs", statements)
        self.assertIn("UPDATE trip_chat_messages", statements)
        connection.commit.assert_called_once()

    def test_leaving_group_revokes_trip_membership(self):
        cursor = MagicMock()
        cursor.fetchone.side_effect = [
            {"group_id": 3, "trip_id": 8, "host_user_id": 1, "title": "測試團", "status": "open"},
            {"status": "approved"},
        ]
        connection = MagicMock()
        connection.cursor.return_value = cursor
        with app.test_request_context("/member/friend-groups/groups/3/leave", method="POST"):
            session.update(user_id=2, role="member")
            with patch("blueprints.friend_groups.get_db_connection", return_value=connection), \
                 patch("blueprints.friend_groups.send_notification"):
                leave_group(3)
        connection.commit.assert_called_once()
        statements = "\n".join(call.args[0] for call in cursor.execute.call_args_list)
        self.assertIn("UPDATE trip_members SET join_status='left'", statements)


if __name__ == "__main__":
    unittest.main()
