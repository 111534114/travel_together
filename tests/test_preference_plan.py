"""旅伴偏好 → 推薦行程（不用 AI）：偏好彙整、挑選與排序景點餐廳、加入每日行程的路由。"""
import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

import trip_preferences
from app import app

ROWS = [
    {"user_id": 1, "like_activities": "戶外活動,在地美食", "dislike_activities": "購物", "must_visit": "九份",
     "avoid_places": "西門町", "budget_limit": Decimal("8000"), "diet": "vegetarian", "transport_pref": "public",
     "walk_tolerance": "high", "intensity": "relaxed", "special_needs": "有長輩同行"},
    {"user_id": 2, "like_activities": "在地美食,文化體驗", "dislike_activities": None, "must_visit": None,
     "avoid_places": None, "budget_limit": Decimal("5000"), "diet": "none", "transport_pref": "any",
     "walk_tolerance": "medium", "intensity": "relaxed", "special_needs": None},
]
TRIP = {"trip_id": 8, "city_id": 3, "city": "台北市", "member_role": "editor",
        "start_date": date(2026, 12, 1), "end_date": date(2026, 12, 3)}


def place(pid, name, category, lat=25.03, lng=121.56, popular=0):
    return {"place_id": pid, "name": name, "address": f"{name}地址", "latitude": lat, "longitude": lng,
            "image_path": None, "is_popular": popular, "category_name": category}


ATTRACTIONS = [
    place(1, "象山步道", "公園綠地與登山步道"),
    place(2, "西門町商圈", "觀光景點"),            # 成員不想去
    place(3, "五分埔商圈", "購物與市集"),           # 有人不喜歡購物
    place(4, "九份老街", "觀光景點", 25.10, 121.84),  # 成員必去
    place(5, "龍山寺", "宗教寺廟與歷史古蹟"),
    place(6, "大安森林公園", "公園綠地與登山步道"),
    place(7, "已經排過的景點", "自然景觀"),
]
RESTAURANTS = [place(11, "阿宗麵線", "移動餐車 / 小吃攤"), place(12, "寧夏夜市", "市場"), place(13, "鼎泰豐", "中式餐廳")]


def plan_cursor(used=({"attraction_id": 7, "restaurant_id": None},)):
    cursor = MagicMock()
    cursor.fetchall.side_effect = [list(used), [dict(p) for p in ATTRACTIONS], [dict(p) for p in RESTAURANTS]]
    return cursor


class ProfileTests(unittest.TestCase):
    def test_group_profile_ranks_majority_first(self):
        profile = trip_preferences.group_profile(ROWS)
        self.assertEqual(profile["respondents"], 2)
        self.assertEqual(profile["likes"][0], ("在地美食", 2))
        self.assertEqual(profile["dislikes"], [("購物", 1)])
        self.assertEqual(profile["intensity"], ["輕鬆型"])


class RecommendTests(unittest.TestCase):
    def test_no_preferences_means_no_plan(self):
        self.assertIsNone(trip_preferences.recommend_plan(MagicMock(), TRIP, [], TRIP["start_date"]))

    def test_plan_follows_preferences(self):
        plan = trip_preferences.recommend_plan(plan_cursor(), TRIP, ROWS, TRIP["start_date"])
        names = [item["name"] for day in plan["days"] for item in day["items"]]
        self.assertEqual(plan["days"][0]["items"][0]["name"], "九份老街")  # 必去的排第一天第一個
        self.assertNotIn("西門町商圈", names)       # 不想去的地點
        self.assertNotIn("五分埔商圈", names)       # 有人不喜歡購物、沒人喜歡 → 排除
        self.assertIn("寧夏夜市", names)            # 市場同時算在地美食（2 人喜歡）與購物（1 人不喜歡）→ 照樣推薦
        self.assertNotIn("已經排過的景點", names)    # 已經在行程裡
        self.assertEqual(plan["per_day"], 2)       # 全團選輕鬆型 → 每天 2 個景點

    def test_each_day_has_meals_and_is_time_ordered(self):
        plan = trip_preferences.recommend_plan(plan_cursor(), TRIP, ROWS, TRIP["start_date"])
        first = plan["days"][0]["items"]
        self.assertEqual([i["time"] for i in first], sorted(i["time"] for i in first))
        self.assertEqual([i.get("meal") for i in first if i["kind"] == "restaurant"], ["午餐", "晚餐"])
        self.assertEqual(plan["days"][0]["date"], date(2026, 12, 1))
        self.assertIn("在地美食（2 人）", " ".join(i["reason"] for d in plan["days"] for i in d["items"]))

    def test_days_never_go_past_trip_end(self):
        plan = trip_preferences.recommend_plan(plan_cursor(), TRIP, ROWS, date(2026, 12, 3))
        self.assertEqual([d["date"] for d in plan["days"]], [date(2026, 12, 3)])


def post(data, trip=TRIP, rows=ROWS):
    cursor = MagicMock()
    cursor.fetchall.side_effect = [rows, [{"attraction_id": 7, "restaurant_id": None}],
                                   [dict(p) for p in ATTRACTIONS], [dict(p) for p in RESTAURANTS]]
    cursor.fetchone.side_effect = [{"next_order": 3}, {"next_order": 1}, {"next_order": 1}]
    connection = MagicMock()
    connection.cursor.return_value = cursor
    client = app.test_client()
    with client.session_transaction() as s:
        s.update(user_id=1, role="member")
    with patch("blueprints.member._connection_or_home", return_value=connection), \
         patch("blueprints.member._member_access", return_value=trip), \
         patch("trip_preferences.load_trip_preferences", side_effect=lambda c, t: c.fetchall()), \
         patch("blueprints.member.date") as fake_date:
        fake_date.today.return_value = date(2026, 11, 1)
        fake_date.side_effect = lambda *a, **k: date(*a, **k)
        fake_date.fromisoformat = date.fromisoformat
        response = client.post("/member/trips/8/preferences/plan/apply", data=data)
    inserts = [c[0][1] for c in cursor.execute.call_args_list if "INSERT INTO itineraries" in c[0][0]]
    return response, inserts, connection


class ApplyRouteTests(unittest.TestCase):
    def test_add_one_day_links_places_and_appends(self):
        response, inserts, connection = post({"day": "2026-12-01"})
        self.assertIn("side=prefplan", response.headers["Location"])
        self.assertEqual({row[2] for row in inserts}, {date(2026, 12, 1)})
        self.assertEqual(inserts[0][4], "九份老街")
        self.assertEqual(inserts[0][8], 4)            # 連到網站的景點 id
        self.assertEqual([row[9] for row in inserts], list(range(3, 3 + len(inserts))))  # 接在原本項目後面
        connection.commit.assert_called_once()

    def test_only_picked_items_are_added(self):
        picks = ["attraction:4:2026-12-01", "restaurant:11:2026-12-01", "attraction:5:2026-12-02"]
        _, inserts, connection = post({"pick": picks})
        self.assertEqual([(row[2], row[4]) for row in inserts],
                         [(date(2026, 12, 1), "九份老街"), (date(2026, 12, 1), "阿宗麵線"), (date(2026, 12, 2), "龍山寺")])
        self.assertEqual([row[3] for row in inserts], ["attraction", "restaurant", "attraction"])
        connection.commit.assert_called_once()

    def test_items_go_to_the_chosen_date(self):
        picks = ["attraction:4:2026-12-01", "attraction:5:2026-12-02"]
        _, inserts, _ = post({"pick": picks, "target-2026-12-01": "2026-12-03", "target-2026-12-02": "2026-12-03"})
        self.assertEqual([(row[2], row[4]) for row in inserts], [(date(2026, 12, 3), "九份老街"), (date(2026, 12, 3), "龍山寺")])
        self.assertEqual([row[9] for row in inserts], [3, 4])  # 兩個推薦天加到同一天：接著排，不會重複順序

    def test_target_outside_trip_falls_back_to_recommended_day(self):
        _, inserts, _ = post({"pick": ["attraction:4:2026-12-01"], "target-2026-12-01": "2030-01-01"})
        self.assertEqual(inserts[0][2], date(2026, 12, 1))
        _, inserts, _ = post({"pick": ["attraction:4:2026-12-01"], "target-2026-12-01": "亂填"})
        self.assertEqual(inserts[0][2], date(2026, 12, 1))

    def test_picks_not_in_recommendation_are_ignored(self):
        # 改過的 id、推薦清單外的地點、日期對不上：都不會寫入
        _, inserts, connection = post({"pick": ["attraction:999:2026-12-01", "attraction:2:2026-12-01", "attraction:4:2026-12-02"]})
        self.assertEqual(inserts, [])
        connection.commit.assert_not_called()

    def test_nothing_picked_is_refused(self):
        _, inserts, connection = post({})
        self.assertEqual(inserts, [])
        connection.commit.assert_not_called()

    def test_viewer_cannot_add(self):
        _, inserts, connection = post({"pick": ["attraction:4:2026-12-01"]}, trip={**TRIP, "member_role": "viewer"})
        self.assertEqual(inserts, [])
        connection.commit.assert_not_called()

    def test_nothing_to_add_without_preferences(self):
        _, inserts, connection = post({"pick": ["attraction:4:2026-12-01"]}, rows=[])
        self.assertEqual(inserts, [])
        connection.commit.assert_not_called()


class MyPreferenceTests(unittest.TestCase):
    """偏好行程只依自己填的偏好：偏好不同的旅伴看到不同推薦。"""
    def test_only_my_row_is_used(self):
        with app.test_request_context():
            from flask import session
            from blueprints.member import _my_preference_rows
            session["user_id"] = 2
            self.assertEqual([row["user_id"] for row in _my_preference_rows(ROWS)], [2])
            session["user_id"] = 99
            self.assertEqual(_my_preference_rows(ROWS), [])

    def test_different_preferences_give_different_plans(self):
        first = trip_preferences.recommend_plan(plan_cursor(), TRIP, ROWS[:1], TRIP["start_date"])
        second = trip_preferences.recommend_plan(plan_cursor(), TRIP, ROWS[1:], TRIP["start_date"])
        names = lambda plan: [item["name"] for day in plan["days"] for item in day["items"]]
        self.assertEqual(names(first)[0], "九份老街")       # 只有第 1 位把九份列為必去
        self.assertNotEqual(names(first), names(second))
        self.assertIn("西門町商圈", names(second))          # 第 2 位沒有說不想去西門町


class VoteRuleTests(unittest.TestCase):
    def test_needs_half_of_members_and_more_agree_than_disagree(self):
        import pref_plan_votes as ppv
        self.assertEqual(ppv.needed_agrees(4), 2)
        self.assertEqual(ppv.needed_agrees(3), 2)
        self.assertTrue(ppv.is_passed({"agree": 2, "disagree": 1}, 4))
        self.assertFalse(ppv.is_passed({"agree": 2, "disagree": 2}, 4))
        self.assertFalse(ppv.is_passed({"agree": 1, "disagree": 0}, 4))

    def test_pending_keys_skip_added_and_failed(self):
        import pref_plan_votes as ppv
        rows = [{"kind": "attraction", "place_id": 1, "added_at": None, "ended": False, "passed": False},
                {"kind": "attraction", "place_id": 2, "added_at": "x", "ended": True, "passed": True},
                {"kind": "restaurant", "place_id": 3, "added_at": None, "ended": True, "passed": False},
                {"kind": "restaurant", "place_id": 4, "added_at": None, "ended": True, "passed": True}]
        self.assertEqual(ppv.pending_keys(rows), {"attraction:1", "restaurant:4"})


def post_vote(data, trip=TRIP):
    cursor = MagicMock()
    cursor.fetchall.side_effect = [ROWS, [{"attraction_id": 7, "restaurant_id": None}],
                                   [dict(p) for p in ATTRACTIONS], [dict(p) for p in RESTAURANTS], [],
                                   [{"user_id": 2}, {"user_id": 3}]]  # 最後一個是要通知的其他旅伴
    cursor.fetchone.side_effect = [{"n": 3}, {"name": "小明"}]
    cursor.lastrowid = 50
    connection = MagicMock()
    connection.cursor.return_value = cursor
    client = app.test_client()
    with client.session_transaction() as s:
        s.update(user_id=1, role="member")
    with patch("blueprints.member._connection_or_home", return_value=connection), \
         patch("blueprints.member._member_access", return_value=trip), \
         patch("pref_plan_votes.table_available", return_value=True), \
         patch("trip_preferences.load_trip_preferences", side_effect=lambda c, t: c.fetchall()), \
         patch("blueprints.member.date") as fake_date:
        fake_date.today.return_value = date(2026, 11, 1)
        fake_date.side_effect = lambda *a, **k: date(*a, **k)
        fake_date.fromisoformat = date.fromisoformat
        client.post("/member/trips/8/preferences/plan/vote", data=data)
    calls = [c[0] for c in cursor.execute.call_args_list]
    votes = [params for sql, *rest in calls for params in rest if "INSERT INTO votes" in sql]
    items = [params for sql, *rest in calls for params in rest if "INSERT INTO pref_plan_vote_items" in sql]
    post_vote.notices = [params for sql, *rest in calls for params in rest if "INSERT INTO notifications" in sql]
    return votes, items, connection


class VoteRouteTests(unittest.TestCase):
    def test_viewer_cannot_start_votes(self):
        votes, _, connection = post_vote({"pick": ["attraction:4:2026-12-01"]}, trip={**TRIP, "member_role": "viewer"})
        self.assertEqual(votes, [])
        connection.commit.assert_not_called()

    def test_editor_starts_votes_for_picked_items(self):
        votes, items, connection = post_vote({"pick": ["attraction:4:2026-12-01", "attraction:999:2026-12-01"], "vote_days": "2"})
        self.assertEqual(len(votes), 1)                     # 推薦清單外的 id 不會發起
        self.assertIn("九份老街", votes[0][2])
        self.assertEqual(items[0][2:5], ("attraction", 4, date(2026, 12, 1)))
        connection.commit.assert_called_once()
        # 通知其他兩位旅伴（不含自己），類型是 vote，連回偏好行程
        self.assertEqual([n[0] for n in post_vote.notices], [2, 3])
        self.assertEqual(post_vote.notices[0][2], "vote")
        self.assertEqual(post_vote.notices[0][3], "小明 發起了新投票")
        self.assertIn("九份老街", post_vote.notices[0][4])
        self.assertTrue(post_vote.notices[0][5].endswith("#vote-50"))  # 點通知直接跳到投票卡

    def test_nothing_picked_starts_nothing(self):
        votes, _, connection = post_vote({})
        self.assertEqual(votes, [])
        connection.commit.assert_not_called()


class ProposalVoteNoticeTests(unittest.TestCase):
    """「提案與投票」原本的投票，建立後也通知其他旅伴。"""
    def test_new_vote_notifies_other_members(self):
        cursor = MagicMock()
        cursor.lastrowid = 77
        cursor.fetchone.return_value = {"name": "小明"}
        cursor.fetchall.return_value = [{"user_id": 2}]
        connection = MagicMock()
        connection.cursor.return_value = cursor
        client = app.test_client()
        with client.session_transaction() as s:
            s.update(user_id=1, role="member")
        with patch("blueprints.member._connection_or_home", return_value=connection), \
             patch("blueprints.member._member_access", return_value={**TRIP, "trip_name": "台北三日遊"}):
            client.post("/member/trips/8/votes", data={"title": "第二天要不要去九份", "deadline_at": "2026-12-20T20:00"})
        notices = [c[0][1] for c in cursor.execute.call_args_list if "INSERT INTO notifications" in c[0][0]]
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0][0], 2)
        self.assertIn("第二天要不要去九份", notices[0][4])
        self.assertTrue(notices[0][5].endswith("#vote-77"))
        connection.commit.assert_called_once()


if __name__ == "__main__":
    unittest.main()
