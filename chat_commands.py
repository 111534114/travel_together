"""聊天室關鍵字指令：在行程聊天室打「加入行程 台北101 第2天 14:00」，就直接排進每日行程。

跟 LINE 記帳一樣只用字串規則解析，不呼叫 AI。可以寫的東西（順序不拘，都可省略，只有名稱必填）：
- 日期：第2天、第二天、Day2、D2、12/20、12月20日、今天、明天、後天（省略時：旅程進行中排今天，否則排第一天）
- 時間：14:00、下午3點、3點半、晚上7點15分（省略時為「時間未定」）
- 名稱：其餘文字。會先比對網站上同國家的景點／餐廳／住宿，找到就連結那筆資料（地址、門票一起帶入）。
"""

from datetime import date, time, timedelta
import re
import unicodedata

from place_matching import search_site_places

COMMAND = re.compile(r"(?:加入|加到|排進|排入)\s*(?:到\s*)?(?:每日)?行程(?:裡|中|內)?\s*[:：]?\s*")
# 問句（「要不要加入行程？」）只是在討論，不當成指令
_QUESTION = re.compile(r"[?？嗎呢]|要不要|好不好|可不可以|是否")
# 指令前後常見的贅字，拿掉後剩下的才是名稱
_FILLER = re.compile(r"^(?:請|幫我|麻煩|我們|我要|要|在|把|將|就)+|(?:吧|好了|啦|喔|哦|囉|一下)+$")
_LAST_DAY = re.compile(r"最後(?:一|1)?天|最終日")
_FIRST_DAY = re.compile(r"首日|第一天的?")
USAGE = "用法：加入行程 台北101 第2天 14:00（日期、時間可省略）"

_CN_DIGITS = {"一": 1, "二": 2, "兩": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_DAY_INDEX = re.compile(r"第\s*([0-9]{1,2}|[一二兩三四五六七八九十]{1,3})\s*天|(?<![A-Za-z])(?:day|d)\s*([0-9]{1,2})(?![0-9])", re.IGNORECASE)
_MONTH_DAY = re.compile(r"(?<![0-9])([0-9]{1,2})\s*(?:/|月)\s*([0-9]{1,2})\s*(?:日|號)?(?![0-9])")
_RELATIVE = {"今天": 0, "明天": 1, "後天": 2}
_RELATIVE_RE = re.compile("|".join(_RELATIVE))
_CLOCK = re.compile(r"(?<![0-9])([0-9]{1,2})\s*:\s*([0-9]{2})(?![0-9])")
_SPOKEN_TIME = re.compile(r"(上午|早上|中午|下午|傍晚|晚上)?\s*([0-9]{1,2}|[一二兩三四五六七八九十]{1,3})\s*[點点]\s*(半|[0-9]{1,2}\s*分)?")
_PM_WORDS = ("下午", "傍晚", "晚上")
_TRIM = " \t\r\n,，、。:：;；-~～|｜"
TITLE_MAX = 150


def _chinese_number(text):
    if text.isdigit():
        return int(text)
    if text == "十":
        return 10
    if "十" in text:
        tens, _, ones = text.partition("十")
        return (_CN_DIGITS.get(tens, 0) if tens else 1) * 10 + (_CN_DIGITS.get(ones, 0) if ones else 0)
    return _CN_DIGITS.get(text)


def _take(pattern, text):
    """找出第一個符合的片段，回傳 (match, 拿掉該片段後的文字)。"""
    match = pattern.search(text)
    if not match:
        return None, text
    return match, text[:match.start()] + " " + text[match.end():]


def is_command(text):
    return parse_add_itinerary(text) is not None


def parse_add_itinerary(text):
    """解析「加入行程 …」；不是這個指令回傳 None，是指令但缺名稱時 title 為空字串。"""
    content = unicodedata.normalize("NFKC", text or "").strip()
    command = COMMAND.search(content)
    if not command or command.start() > 20 or _QUESTION.search(content):
        return None
    before = content[:command.start()]
    after = content[command.end():].split("\n", 1)[0]
    rest = before + " \x00 " + after  # \x00 標記指令的位置，之後用來分前後
    result = {"title": "", "day_index": None, "month_day": None, "relative": None, "time": None}

    def take_day(rest):
        match, rest = _take(_LAST_DAY, rest)
        if match:
            result["day_index"] = -1  # -1 代表最後一天，resolve_day 再換算
            return rest
        match, rest = _take(_FIRST_DAY, rest)
        if match:
            result["day_index"] = 1
            return rest
        match, rest = _take(_DAY_INDEX, rest)
        if match:
            result["day_index"] = _chinese_number(match.group(1) or match.group(2))
            return rest
        match, rest = _take(_MONTH_DAY, rest)
        if match:
            result["month_day"] = (int(match.group(1)), int(match.group(2)))
            return rest
        match, rest = _take(_RELATIVE_RE, rest)
        if match:
            result["relative"] = _RELATIVE[match.group(0)]
        return rest

    rest = take_day(rest)

    match, rest = _take(_CLOCK, rest)
    if match:
        hour, minute = int(match.group(1)), int(match.group(2))
    else:
        match, rest = _take(_SPOKEN_TIME, rest)
        if match:
            hour = _chinese_number(match.group(2))
            extra = match.group(3) or ""
            minute = 30 if extra == "半" else int(re.sub(r"\D", "", extra) or 0)
            if match.group(1) in _PM_WORDS and hour is not None and hour < 12:
                hour += 12
    if match and hour is not None and 0 <= hour < 24 and 0 <= minute < 60:
        result["time"] = time(hour, minute)
    elif match:
        result["time"] = "invalid"

    before, _, after = rest.partition("\x00")
    clean = lambda part: _FILLER.sub("", re.sub(r"\s+", " ", part).strip(_TRIM)).strip(_TRIM)
    # 「加入行程 101」名稱在後面；「把台北101加入行程」名稱在前面
    result["title"] = (clean(after) or clean(before))[:TITLE_MAX]
    return result


def resolve_day(parsed, start_date, end_date, today):
    """把解析結果換成實際日期；超出旅程期間回傳 (None, 錯誤訊息)。"""
    total_days = (end_date - start_date).days + 1
    if parsed["day_index"] is not None:
        index = total_days if parsed["day_index"] == -1 else parsed["day_index"]
        if not 1 <= index <= total_days:
            return None, f"這趟旅程只有 {total_days} 天，沒有第 {index} 天。"
        return start_date + timedelta(days=index - 1), None
    if parsed["month_day"]:
        month, day = parsed["month_day"]
        for year in sorted({start_date.year, end_date.year}):
            try:
                candidate = date(year, month, day)
            except ValueError:
                continue
            if start_date <= candidate <= end_date:
                return candidate, None
        return None, f"{month}/{day} 不在旅程期間內（{start_date:%m/%d}～{end_date:%m/%d}）。"
    if parsed["relative"] is not None:
        candidate = today + timedelta(days=parsed["relative"])
        if not start_date <= candidate <= end_date:
            return None, f"{candidate:%m/%d} 不在旅程期間內（{start_date:%m/%d}～{end_date:%m/%d}）。"
        return candidate, None
    return (today if start_date <= today <= end_date else start_date), None


def find_place(cursor, title, city_id, country_id):
    """依序找景點、餐廳、住宿，回傳 (類型, 資料) 或 (None, None)。名稱完全相同優先，其次同城市、名稱最短。"""
    best = None
    for item_type in ("attraction", "restaurant", "accommodation"):
        for row in search_site_places(cursor, item_type, title, city_id, country_id, limit=5):
            score = (row["name"] == title, bool(row.get("same_city")), -len(row["name"]))
            if best is None or score > best[0]:
                best = (score, item_type, row)
    return (best[1], best[2]) if best else (None, None)


WEEKDAYS = "一二三四五六日"


def add_to_itinerary(cursor, trip, user_id, parsed, today=None):
    """寫入每日行程。回傳 (成功與否, 要顯示的訊息)。呼叫端負責 commit。"""
    if not parsed["title"]:
        return False, "要加入什麼呢？" + USAGE
    if parsed["time"] == "invalid":
        return False, "時間看不懂，請寫成 14:00 或 下午2點。"
    day, error = resolve_day(parsed, trip["start_date"], trip["end_date"], today or date.today())
    if error:
        return False, error

    item_type, place = find_place(cursor, parsed["title"], trip.get("city_id"), trip.get("country_id"))
    title = (place["name"] if place else parsed["title"])[:TITLE_MAX]
    link_column = {"attraction": "attraction_id", "restaurant": "restaurant_id", "accommodation": "accommodation_id"}.get(item_type)
    cursor.execute("SELECT COALESCE(MAX(sort_order),0)+1 AS next_order FROM itineraries WHERE trip_id=%s AND itinerary_date=%s",
                   (trip["trip_id"], day))
    order = cursor.fetchone()["next_order"]
    columns = "trip_id,created_by,itinerary_date,item_type,title,start_time,is_all_day,address,estimated_cost,notes,sort_order"
    values = [trip["trip_id"], user_id, day, item_type or "other", title, parsed["time"], 0,
              place["address"] if place else None, (place.get("cost") or 0) if place else 0, "由聊天室加入", order]
    if link_column:
        columns += "," + link_column
        values.append(place["id"])
    cursor.execute(f"INSERT INTO itineraries ({columns}) VALUES ({','.join(['%s'] * len(values))})", tuple(values))

    day_number = (day - trip["start_date"]).days + 1
    when = f"第{day_number}天 {day:%m/%d}（{WEEKDAYS[day.weekday()]}）"
    when += f" {parsed['time']:%H:%M}" if parsed["time"] else "，時間未定"
    return True, f"✅ 已加入行程：{title}｜{when}"
