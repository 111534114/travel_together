import time  # 用來記錄快取抓取時間，判斷是否需要重新呼叫 API

import truststore  # 改用作業系統原生憑證庫驗證 SSL，修正 Python 3.13 誤判憑證無效的已知問題
truststore.inject_into_ssl()

import requests  # 匯入 requests，用來呼叫 ThemeParks.wiki 開放資料 API

# ThemeParks.wiki：免費、不需金鑰的樂園開放資料 API，收錄全球主要樂園(含迪士尼全系列)的即時營業時間。
# https://api.themeparks.wiki/docs/v1
SCHEDULE_URL = "https://api.themeparks.wiki/v1/entity/{entity_id}/schedule"

CACHE_TTL_SECONDS = 60 * 60  # 快取存活時間(1小時)：營業時間不會頻繁變動，不用每次都打 API

DESTINATIONS_URL = "https://api.themeparks.wiki/v1/destinations"
LIST_TTL_SECONDS = 24 * 60 * 60  # 樂園清單一天抓一次
LIST_RETRY_SECONDS = 5 * 60  # 清單抓失敗時，5 分鐘後再試

# 全部樂園清單由 get_all_parks() 從 API 抓；這幾座迪士尼寫死在這裡，API 連不上時選單至少還有它們。
DISNEY_PARKS = [
    {"id": "tokyo-disneyland", "name": "東京迪士尼樂園", "entity_id": "3cc919f1-d16d-43e0-8c3f-1dd269bd1a42"},
    {"id": "tokyo-disneysea", "name": "東京迪士尼海洋", "entity_id": "67b290d5-3478-4f23-b601-2f8fb71ba803"},
    {"id": "shanghai-disneyland", "name": "上海迪士尼樂園", "entity_id": "ddc4357c-c148-4b36-9888-07894fe75e83"},
    {"id": "hongkong-disneyland", "name": "香港迪士尼樂園", "entity_id": "bd0eb47b-2f02-4d4d-90fa-cb3a68988e3b"},
    {"id": "disneyland-paris", "name": "巴黎迪士尼樂園", "entity_id": "dae968d5-630d-4719-8b06-3d107e944401"},
    {"id": "disneyland-anaheim", "name": "美國加州迪士尼樂園", "entity_id": "7340550b-c14d-4def-80bb-acdb51d49a66"},
    {"id": "disney-california-adventure", "name": "美國加州冒險樂園", "entity_id": "832fcd51-ea19-4e77-85c7-75d5843b127c"},
    {"id": "magic-kingdom", "name": "美國佛州迪士尼：神奇王國", "entity_id": "75ea578a-adc8-4116-a54d-dccb60765ef9"},
    {"id": "epcot", "name": "美國佛州迪士尼：EPCOT", "entity_id": "47f90d2c-e191-4239-a466-5892ef59a88b"},
]

_PARKS_BY_ID = {park["id"]: park for park in DISNEY_PARKS}

_schedule_cache = {}  # {entity_id 或 (entity_id, "年/月"): (抓取時間, 回傳的 schedule 清單)}
_list_cache = {"expires": 0, "parks": []}

# 常見樂園的中文名稱(API 只有英文)；沒列在這裡的就顯示原文名稱
ZH_NAMES = {
    "Universal Studios Japan": "日本環球影城", "Universal Studios Singapore": "新加坡環球影城",
    "Universal Studios Beijing": "北京環球影城", "Universal Studios Hollywood": "好萊塢環球影城",
    "Universal Studios Florida": "奧蘭多環球影城", "Universal Islands of Adventure": "奧蘭多環球冒險島",
    "Universal Epic Universe": "奧蘭多環球史詩宇宙", "Universal Volcano Bay": "奧蘭多環球火山灣水上樂園",
    "Disney's Hollywood Studios": "美國佛州迪士尼：好萊塢影城", "Disney's Animal Kingdom Theme Park": "美國佛州迪士尼：動物王國",
    "Disney's Typhoon Lagoon Water Park": "美國佛州迪士尼：颱風湖水上樂園", "Disney's Blizzard Beach Water Park": "美國佛州迪士尼：暴風雪海灘",
    "Disney Adventure World": "巴黎迪士尼：冒險世界",
    "Everland": "韓國愛寶樂園", "Caribbean Bay": "韓國加勒比海灣", "Lotte World Adventure": "首爾樂天世界",
    "LEGOLAND® Korea": "韓國樂高樂園", "LEGOLAND Japan": "日本樂高樂園",
    "Fuji-Q Highland": "富士急樂園", "Huis Ten Bosch": "豪斯登堡", "Nagashima Spa Land": "長島溫泉樂園", "Tokyo Joypolis": "東京 Joypolis",
    "Ocean Park": "香港海洋公園", "Genting SkyWorlds Theme Park": "雲頂 SkyWorlds 主題樂園",
    "Chimelong Paradise": "廣州長隆歡樂世界", "Chimelong Water Park": "廣州長隆水上樂園", "Chimelong Safari Park": "廣州長隆野生動物世界",
    "Chimelong Birds Park": "廣州長隆飛鳥樂園", "Chimelong Ocean Kingdom": "珠海長隆海洋王國", "Chimelong Spaceship": "珠海長隆海洋科學館",
    "LEGOLAND Billund": "丹麥樂高樂園", "LEGOLAND Windsor": "英國溫莎樂高樂園", "LEGOLAND Deutschland": "德國樂高樂園",
    "LEGOLAND California": "加州樂高樂園", "LEGOLAND Florida": "佛州樂高樂園", "LEGOLAND New York": "紐約樂高樂園",
    "Europa-Park": "德國歐洲主題公園", "Phantasialand": "德國幻想樂園", "Efteling": "荷蘭艾夫特琳",
    "PortAventura Park": "西班牙冒險港樂園", "Ferrari Land": "西班牙法拉利樂園", "Ferrari World Abu Dhabi": "阿布達比法拉利世界",
    "Warner Bros. World Abu Dhabi": "阿布達比華納兄弟世界", "Parc Asterix": "法國阿斯泰利克斯樂園", "Gardaland": "義大利加達雲霄樂園",
    "Alton Towers": "英國奧爾頓塔", "Thorpe Park": "英國索普公園", "Peppa Pig Theme Park": "佩佩豬主題樂園",
    "Liseberg": "瑞典利瑟貝里", "Energylandia": "波蘭能源樂園",
    "Warner Bros. Movie World": "澳洲華納電影世界", "Sea World": "澳洲海洋世界",
    "Cedar Point": "雪松點樂園", "Knott's Berry Farm": "加州納氏草莓樂園", "Canada's Wonderland": "加拿大奇幻樂園",
    "SeaWorld Orlando": "奧蘭多海洋世界", "SeaWorld San Diego": "聖地牙哥海洋世界",
}


def get_all_parks():
    """ThemeParks.wiki 收錄的全部樂園 [{id, name}]，給查詢視窗的選單用。抓不到時退回內建的迪士尼清單。"""
    now = time.time()
    if now >= _list_cache["expires"]:
        try:
            response = requests.get(DESTINATIONS_URL, timeout=10)
            response.raise_for_status()
            builtin = {park["entity_id"] for park in DISNEY_PARKS}
            parks = []
            for destination in response.json().get("destinations", []):
                for park in destination.get("parks", []):
                    original, entity_id = park.get("name"), park.get("id")
                    if not original or not entity_id or entity_id in builtin:
                        continue
                    zh = ZH_NAMES.get(original)
                    parks.append({"id": entity_id, "name": f"{zh}（{original}）" if zh else original,
                                  "entity_id": entity_id, "zh": bool(zh)})
            parks.sort(key=lambda p: (not p["zh"], p["name"].lower()))  # 有中文名稱的(常見樂園)排前面
            _list_cache.update(parks=parks, expires=now + LIST_TTL_SECONDS)
        except (requests.RequestException, ValueError) as error:
            print("查詢樂園清單失敗：", error)
            _list_cache["expires"] = now + LIST_RETRY_SECONDS
    return get_disney_parks() + [{"id": p["id"], "name": p["name"]} for p in _list_cache["parks"]]


def _find_park(park_id):
    park = _PARKS_BY_ID.get(park_id)
    if park:
        return park
    if not _list_cache["parks"]:
        get_all_parks()
    return next((p for p in _list_cache["parks"] if p["id"] == park_id), None)


def _schedule(cache_key, url):
    cached = _schedule_cache.get(cache_key)
    if cached and time.time() - cached[0] < CACHE_TTL_SECONDS:
        return cached[1]
    try:
        response = requests.get(url, timeout=8)
        response.raise_for_status()
        schedule = response.json().get("schedule", [])
    except (requests.RequestException, ValueError) as error:
        print("查詢樂園開放時間失敗：", error)
        return cached[1] if cached else []  # 連不上就用舊的班表，呼叫端仍會篩選指定日期
    _schedule_cache[cache_key] = (time.time(), schedule)
    return schedule


def get_disney_parks():  # 提供給前端下拉選單使用的樂園清單
    return [{"id": park["id"], "name": park["name"]} for park in DISNEY_PARKS]


def get_park_hours(park_id, target_date):  # 查詢指定樂園在指定日期的開園／閉園時間，查不到回傳 None
    park = _find_park(park_id)
    if not park:
        return None

    entity_id = park["entity_id"]
    base = SCHEDULE_URL.format(entity_id=entity_id)
    month = f"{target_date[:4]}/{target_date[5:7]}"
    # 預設的班表只有最近一段時間；日期比較後面的話，再查那個月份的班表
    sources = ((entity_id, base), ((entity_id, month), f"{base}/{month}"))
    for cache_key, url in sources:
        for day in _schedule(cache_key, url):
            if day.get("date") == target_date and day.get("type") == "OPERATING":
                opening = day.get("openingTime")
                closing = day.get("closingTime")
                return {
                    "park_name": park["name"],
                    "date": target_date,
                    "opening_time": opening[11:16] if opening else None,  # 只取 HH:MM(樂園當地時間)
                    "closing_time": closing[11:16] if closing else None,
                }
    return None
