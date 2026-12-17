"""台灣假日日曆：判斷某一晚的「隔天」是不是放假(週末、國定假日、補假、連假)，用來估算假日前夕的住宿房價。

資料來源：TaiwanCalendar 開源專案(整理自行政院人事行政總處的中華民國政府行政機關辦公日曆表)，
每年一個檔，第一次用到那一年時下載，存在 database/tw_calendar/<年>.json，之後不用再連網路；
下載不到又沒有存檔時，退回「只把週六、週日當休息日」(看不到國定假日，但不會壞掉)。

房價加成：我們用 Google Hotels 實際查過同一批飯店(台北、台中，2027 年 1 月)，週五、週六晚上的房價約是週二的
1.7 倍(7 間比較)，台北除夕夜約 1.3 倍。樣本不大，所以預設取保守的 1.6 倍；要調整只要改 PEAK_FACTOR。
"""
import json
import os
import time
from datetime import date, timedelta

import requests

try:  # 用作業系統的憑證庫，避免部分電腦 Python 驗證 SSL 失敗
    import truststore
    truststore.inject_into_ssl()
except Exception:  # pragma: no cover
    pass

PEAK_FACTOR = 1.6
CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "database", "tw_calendar")
SOURCES = (
    "https://cdn.jsdelivr.net/gh/ruyut/TaiwanCalendar/data/{year}.json",
    "https://raw.githubusercontent.com/ruyut/TaiwanCalendar/master/data/{year}.json",
)
RETRY_SECONDS = 10 * 60  # 下載失敗後，這段時間內不要再試
WEEKDAY_NAMES = "一二三四五六日"
TAIWAN_NAMES = {"台灣", "臺灣", "taiwan", "中華民國"}

_years = {}  # {年: {date: (是否休息日, 假日名稱)} 或 None}
_failed_at = {}


def is_taiwan(country_name):
    return (country_name or "").strip().lower() in TAIWAN_NAMES


def _parse(rows):
    table = {}
    for row in rows:
        text = str(row.get("date", ""))
        if len(text) == 8 and text.isdigit():
            table[date(int(text[:4]), int(text[4:6]), int(text[6:]))] = (bool(row.get("isHoliday")), (row.get("description") or "").strip())
    return table


def _load_year(year):
    if year in _years:
        return _years[year]
    path = os.path.join(CACHE_DIR, f"{year}.json")
    rows = None
    try:
        with open(path, encoding="utf-8") as handle:
            rows = json.load(handle)
    except (OSError, ValueError):
        if time.time() - _failed_at.get(year, 0) > RETRY_SECONDS:
            for url in SOURCES:
                try:
                    response = requests.get(url.format(year=year), timeout=8)
                    response.raise_for_status()
                    rows = response.json()
                    if isinstance(rows, list) and len(rows) >= 365:
                        os.makedirs(CACHE_DIR, exist_ok=True)
                        with open(path, "w", encoding="utf-8") as handle:
                            json.dump(rows, handle, ensure_ascii=False)
                        break
                    rows = None
                except (requests.RequestException, ValueError):
                    rows = None
            if rows is None:
                _failed_at[year] = time.time()
    table = _parse(rows) if rows else None
    if table:
        _years[year] = table  # 有資料才記住；失敗的下次(過了重試時間)再試
    return table


def off_day(day):
    """這一天是不是休息日 → (是否休息日, 假日名稱, 資料是不是來自日曆)。沒有日曆資料時只看週六、週日。"""
    table = _load_year(day.year)
    if table and day in table:
        return table[day][0], table[day][1], True
    return day.weekday() >= 5, "", False


def night_info(night):
    """住這一晚(night 是入住那天)，隔天如果放假，住宿通常比較貴：回傳 {"label", "holiday", "factor"}；不是回傳 None。"""
    tomorrow = night + timedelta(days=1)
    is_off, name, _ = off_day(tomorrow)
    if not is_off:
        return None
    if name:
        label = f"隔天放假（{name}）"
    elif night.weekday() == 4:
        label = "週五晚上（週末前夕）"
    elif night.weekday() == 5:
        label = "週六晚上（週末）"
    else:
        label = f"週{WEEKDAY_NAMES[night.weekday()]}晚上（隔天放假）"
    return {"label": label, "holiday": name or None, "factor": PEAK_FACTOR}
