"""每趟行程的旅伴偏好，沿用既有 trip_preferences 資料表。"""

from datetime import timedelta
from decimal import Decimal, InvalidOperation

from mysql.connector import Error


ACTIVITY_TAGS = ["觀光景點", "在地美食", "購物", "戶外活動", "文化體驗", "夜生活", "拍照打卡", "放鬆度假"]
DIET_LABELS = {"none": "不限", "vegetarian": "素食", "halal": "清真", "no_beef": "不吃牛", "no_seafood": "不吃海鮮", "other": "其他（請在特殊需求說明）"}
TRANSPORT_LABELS = {"any": "皆可", "public": "大眾運輸", "drive": "自行開車", "taxi": "計程車／叫車", "carpool": "共乘"}
WALK_LABELS = {"low": "低（盡量少走路）", "medium": "中", "high": "高（不介意多走）"}
INTENSITY_LABELS = {"relaxed": "輕鬆型", "standard": "標準型", "packed": "充實型", "family": "親子型", "senior_friendly": "長輩友善型"}

_TABLE_MISSING = 1146


def _split_places(text):
    places = []
    for line in (text or "").splitlines():
        place = line.strip()[:100]
        if place and place not in places:
            places.append(place)
    return places[:20]


def _split_tags(value):
    return [tag for tag in (value or "").split(",") if tag]


def parse_form(form):
    errors = []
    like = [tag for tag in form.getlist("like_activities") if tag in ACTIVITY_TAGS]
    dislike = [tag for tag in form.getlist("dislike_activities") if tag in ACTIVITY_TAGS]
    if set(like) & set(dislike):
        errors.append("同一個活動不能同時勾選喜歡和不喜歡。")
    budget_limit = None
    raw_budget = form.get("budget_limit", "").strip()
    if raw_budget:
        try:
            budget_limit = Decimal(raw_budget)
        except InvalidOperation:
            budget_limit = None
        if budget_limit is None or budget_limit < 0 or budget_limit >= Decimal("10000000000"):
            errors.append("可接受預算請填 0 以上的數字。")
            budget_limit = None
    special_needs = form.get("special_needs", "").strip()
    if len(special_needs) > 500:
        errors.append("特殊需求最多 500 字。")
    diet = form.get("diet", "none")
    transport = form.get("transport_pref", "any")
    walk = form.get("walk_tolerance", "medium")
    intensity = form.get("intensity") or None
    return {
        "like_activities": ",".join(dict.fromkeys(like)) or None,
        "dislike_activities": ",".join(dict.fromkeys(dislike)) or None,
        "must_visit": "\n".join(_split_places(form.get("must_visit"))) or None,
        "avoid_places": "\n".join(_split_places(form.get("avoid_places"))) or None,
        "budget_limit": budget_limit,
        "diet": diet if diet in DIET_LABELS else "none",
        "transport_pref": transport if transport in TRANSPORT_LABELS else "any",
        "walk_tolerance": walk if walk in WALK_LABELS else "medium",
        "intensity": intensity if intensity in INTENSITY_LABELS else None,
        "special_needs": special_needs or None,
    }, errors


def save_preference(cursor, trip_id, user_id, data):
    cursor.execute("""
        INSERT INTO trip_preferences
            (trip_id, user_id, like_activities, dislike_activities, must_visit, avoid_places,
             budget_limit, diet, transport_pref, walk_tolerance, intensity, special_needs)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON DUPLICATE KEY UPDATE
            like_activities=VALUES(like_activities), dislike_activities=VALUES(dislike_activities),
            must_visit=VALUES(must_visit), avoid_places=VALUES(avoid_places), budget_limit=VALUES(budget_limit),
            diet=VALUES(diet), transport_pref=VALUES(transport_pref), walk_tolerance=VALUES(walk_tolerance),
            intensity=VALUES(intensity), special_needs=VALUES(special_needs)
    """, (trip_id, user_id, data["like_activities"], data["dislike_activities"], data["must_visit"],
          data["avoid_places"], data["budget_limit"], data["diet"], data["transport_pref"],
          data["walk_tolerance"], data["intensity"], data["special_needs"]))


def load_trip_preferences(cursor, trip_id):
    """只統計目前仍在行程裡的成員；缺資料表時回傳 None。"""
    try:
        cursor.execute("""
            SELECT p.* FROM trip_preferences p
            JOIN trip_members tm ON tm.trip_id=p.trip_id AND tm.user_id=p.user_id AND tm.join_status='accepted'
            WHERE p.trip_id=%s
        """, (trip_id,))
    except Error as error:
        if getattr(error, "errno", None) != _TABLE_MISSING:
            raise
        return None
    return cursor.fetchall()


def my_form_values(cursor, rows, user_id):
    mine = next((row for row in rows or [] if row["user_id"] == user_id), None)
    source = "trip" if mine else None
    if mine is None:
        try:
            cursor.execute("""SELECT like_activities, dislike_activities, diet, transport_pref, walk_tolerance
                              FROM traveler_profiles WHERE user_id=%s""", (user_id,))
            mine = cursor.fetchone()
            source = "profile" if mine else None
        except Error as error:
            if getattr(error, "errno", None) != _TABLE_MISSING:
                raise
    mine = mine or {}
    return {
        "like_activities": _split_tags(mine.get("like_activities")),
        "dislike_activities": _split_tags(mine.get("dislike_activities")),
        "must_visit": mine.get("must_visit") or "",
        "avoid_places": mine.get("avoid_places") or "",
        "budget_limit": mine.get("budget_limit"),
        "diet": mine.get("diet") or "none",
        "transport_pref": mine.get("transport_pref") or "any",
        "walk_tolerance": mine.get("walk_tolerance") or "medium",
        "intensity": mine.get("intensity"),
        "special_needs": mine.get("special_needs") or "",
    }, source


def summarize(rows):
    rows = rows or []
    total = len(rows)
    likes = {tag: 0 for tag in ACTIVITY_TAGS}
    intensities = {key: 0 for key in INTENSITY_LABELS}
    must_visit, avoid, budgets = {}, {}, []
    for row in rows:
        for tag in _split_tags(row["like_activities"]):
            if tag in likes:
                likes[tag] += 1
        if row["intensity"] in intensities:
            intensities[row["intensity"]] += 1
        for place in _split_places(row["must_visit"]):
            must_visit[place] = must_visit.get(place, 0) + 1
        for place in _split_places(row["avoid_places"]):
            avoid[place] = avoid.get(place, 0) + 1
        if row["budget_limit"] is not None:
            budgets.append(Decimal(row["budget_limit"]))
    bars = lambda counts, labels: [(labels.get(key, key), count, round(count * 100 / total) if total else 0)
                                    for key, count in counts]
    by_count = lambda counts: sorted(counts.items(), key=lambda item: -item[1])
    return {
        "respondents": total,
        "activities": bars(by_count(likes), {}),
        "intensity": bars(intensities.items(), INTENSITY_LABELS),
        "average_budget": (sum(budgets) / len(budgets)).quantize(Decimal("1")) if budgets else None,
        "budget_count": len(budgets),
        "must_visit": by_count(must_visit),
        "avoid_places": by_count(avoid),
    }

# ===== 依旅伴偏好推薦行程（不用 AI，直接用網站收錄的景點與餐廳排） =====

# 偏好活動 → 網站景點／餐廳分類
ACTIVITY_CATEGORIES = {
    "觀光景點": ["觀光景點", "休閒遊樂與主題", "觀光工廠與地方展館"],
    "在地美食": ["台式餐廳", "移動餐車 / 小吃攤", "市場", "中式餐廳"],
    "購物": ["購物與市集", "市場"],
    "戶外活動": ["公園綠地與登山步道", "自行車道與戶外運動", "自然景觀"],
    "文化體驗": ["人文歷史與古蹟", "宗教寺廟與歷史古蹟", "藝術與教育", "觀光工廠與地方展館"],
    "夜生活": ["餐酒館", "市場"],
    "拍照打卡": ["自然景觀", "藝術與教育", "咖啡廳 / 早午餐", "觀光景點"],
    "放鬆度假": ["公園綠地與登山步道", "咖啡廳 / 早午餐", "自然景觀"],
}


def _ranked(counts):
    return [name for name, count in sorted(counts.items(), key=lambda item: -item[1]) if count]


def group_profile(rows):
    """把全團偏好整理成摘要；多數人喜歡的排前面，有人不喜歡的活動會列出來避開。"""
    rows = rows or []
    likes, dislikes, intensity, diet, walk, transport = {}, {}, {}, {}, {}, {}
    must, avoid, needs, budgets = {}, {}, [], []
    for row in rows:
        for tag in _split_tags(row.get("like_activities")):
            likes[tag] = likes.get(tag, 0) + 1
        for tag in _split_tags(row.get("dislike_activities")):
            dislikes[tag] = dislikes.get(tag, 0) + 1
        for key, bucket in ((row.get("intensity"), intensity), (row.get("diet"), diet),
                            (row.get("walk_tolerance"), walk), (row.get("transport_pref"), transport)):
            if key:
                bucket[key] = bucket.get(key, 0) + 1
        for place in _split_places(row.get("must_visit")):
            must[place] = must.get(place, 0) + 1
        for place in _split_places(row.get("avoid_places")):
            avoid[place] = avoid.get(place, 0) + 1
        if row.get("special_needs"):
            needs.append(str(row["special_needs"])[:200])
        if row.get("budget_limit") is not None:
            budgets.append(Decimal(row["budget_limit"]))
    return {
        "respondents": len(rows),
        "likes": [(tag, likes[tag]) for tag in _ranked(likes)],
        "dislikes": [(tag, dislikes[tag]) for tag in _ranked(dislikes)],
        "intensity": [INTENSITY_LABELS[k] for k in _ranked(intensity) if k in INTENSITY_LABELS],
        "diet": [DIET_LABELS[k] for k in _ranked(diet) if k in DIET_LABELS and k != "none"],
        "walk": [WALK_LABELS[k] for k in _ranked(walk) if k in WALK_LABELS],
        "transport": [TRANSPORT_LABELS[k] for k in _ranked(transport) if k in TRANSPORT_LABELS and k != "any"],
        "must_visit": _ranked(must),
        "avoid_places": _ranked(avoid),
        "special_needs": needs[:10],
        "min_budget": min(budgets) if budgets else None,
    }

PLAN_MAX_DAYS = 5
# 每天排幾個景點：依全團最多人選的行程強度
STOPS_PER_DAY = {"輕鬆型": 2, "長輩友善型": 2, "親子型": 2, "標準型": 3, "充實型": 4}
STOP_TIMES = {2: ["09:30", "14:00"], 3: ["09:30", "14:00", "16:30"], 4: ["09:00", "10:45", "14:00", "16:30"]}
LUNCH_TIME, DINNER_TIME = "12:00", "18:30"


def _tags_for(category):
    return [tag for tag, names in ACTIVITY_CATEGORIES.items() if category in names]


def _score(place, likes, dislikes, must_visit, avoid):
    """這個地點有多符合全團偏好；回傳 (分數, 理由)，不該推薦的回傳 None。
    一個分類可能同時對應喜歡和不喜歡的活動（例如「市場」算在地美食也算購物），不喜歡的人數不少於喜歡的人數才排除。"""
    name, category = place["name"] or "", place["category_name"] or ""
    if any(word and (word in name or name in word) for word in avoid):
        return None
    if any(word and (word in name or name in word) for word in must_visit):
        return 1000, "成員必去"
    tags = _tags_for(category)
    matched = [(tag, likes[tag]) for tag in tags if likes.get(tag)]
    disliked = sum(dislikes.get(tag, 0) for tag in tags)
    if disliked and disliked >= sum(count for _tag, count in matched):
        return None
    score = sum(count for _tag, count in matched) + (0.5 if place.get("is_popular") else 0)
    reason = "、".join(f"{tag}（{count} 人）" for tag, count in sorted(matched, key=lambda item: -item[1]))
    return score, (f"符合：{reason}" if reason else "")


def _nearest(origin, places):
    """離 origin 最近的地點；沒有座標時就照原本的排序（分數高的優先）。"""
    from smart_trip import coordinates, distance_km
    here = coordinates(*origin) if origin else None
    if here is None:
        return places[0]
    def distance(place):
        there = coordinates(place.get("latitude"), place.get("longitude"))
        return distance_km(here, there) if there else 9999
    return min(places, key=distance)


def recommend_plan(cursor, trip, rows, start_date):
    """依全團旅伴偏好，從網站收錄的景點、餐廳排出幾天的行程（不呼叫 AI）。
    已經排進這趟行程的地點不會重複推薦。回傳 None 表示還沒有人填偏好。"""
    if not rows:
        return None
    profile = group_profile(rows)
    likes = dict(profile["likes"])
    dislikes = dict(profile["dislikes"])
    must_visit, avoid = profile["must_visit"], profile["avoid_places"]

    cursor.execute("SELECT attraction_id, restaurant_id FROM itineraries WHERE trip_id=%s", (trip["trip_id"],))
    used = cursor.fetchall()
    used_attractions = {row["attraction_id"] for row in used if row.get("attraction_id")}
    used_restaurants = {row["restaurant_id"] for row in used if row.get("restaurant_id")}

    def candidates(table, id_column, used_ids, popular):
        cursor.execute(f"""
            SELECT p.{id_column} AS place_id, p.name, p.address, p.latitude, p.longitude, p.image_path,
                   {'p.is_popular' if popular else '0'} AS is_popular, COALESCE(c.category_name, '') AS category_name
            FROM {table} p LEFT JOIN categories c ON c.category_id = p.category_id
            WHERE p.city_id=%s AND p.status='active' AND p.deleted_at IS NULL
        """, (trip["city_id"],))
        ranked = []
        for place in cursor.fetchall():
            if place["place_id"] in used_ids:
                continue
            scored = _score(place, likes, dislikes, must_visit, avoid)
            if scored is None:
                continue
            place["score"], place["reason"] = scored
            ranked.append(place)
        ranked.sort(key=lambda place: (-place["score"], place["name"]))
        return ranked

    attractions = candidates("attractions", "attraction_id", used_attractions, True)
    restaurants = candidates("restaurants", "restaurant_id", used_restaurants, False)
    per_day = STOPS_PER_DAY.get(profile["intensity"][0] if profile["intensity"] else "", 3)
    remaining_days = (trip["end_date"] - start_date).days + 1
    day_count = max(0, min(PLAN_MAX_DAYS, remaining_days, -(-len(attractions) // per_day)))

    days = []
    for index in range(day_count):
        if not attractions:
            break
        day = start_date + timedelta(days=index)
        anchor = attractions.pop(0)  # 每天先放分數最高的，再接附近的景點，減少來回奔波
        stops = [anchor]
        while len(stops) < per_day and attractions:
            last = stops[-1]
            nxt = _nearest((last.get("latitude"), last.get("longitude")), attractions[:8])
            attractions.remove(nxt)
            stops.append(nxt)
        items = []
        times = STOP_TIMES[per_day]
        lunch_after = 1 if per_day == 4 else 0  # 上午的景點排完接午餐（4 個景點的話上午有兩個）
        for position, stop in enumerate(stops):
            items.append({"kind": "attraction", "time": times[position], **stop})
            if position == min(lunch_after, len(stops) - 1) and restaurants:
                meal = _nearest((stop.get("latitude"), stop.get("longitude")), restaurants[:10])
                restaurants.remove(meal)
                items.append({"kind": "restaurant", "time": LUNCH_TIME, "meal": "午餐", **meal})
        if restaurants:
            last = stops[-1]
            meal = _nearest((last.get("latitude"), last.get("longitude")), restaurants[:10])
            restaurants.remove(meal)
            items.append({"kind": "restaurant", "time": DINNER_TIME, "meal": "晚餐", **meal})
        items.sort(key=lambda item: item["time"])
        days.append({"date": day, "items": items})
    return {"profile": profile, "per_day": per_day, "days": days}
