from flask import Blueprint, flash, redirect, render_template, request, url_for  # 匯入 Flask 藍圖與常用功能

from activity_log import log_action  # 匯入操作紀錄共用函式
from auth import login_required  # 匯入登入/角色檢查裝飾器
from db import get_db_connection  # 匯入取得資料庫連線的函式
from utils import get_cities, normalize_place_name  # 匯入取得城市清單、異體字正規化函式
import wikidata_places  # 匯入 Wikidata 查詢函式，給沒有內建清單的國家即時查詢行政區用

locations_bp = Blueprint("locations", __name__, url_prefix="/content-admin/locations")  # 建立國家/城市管理藍圖，網址前綴 /content-admin/locations

PRESET_CITIES = {  # 定義常見國家的完整城市/行政區清單，讓內容管理員可以一鍵匯入，不用一筆一筆手動輸入
    # 每個城市是 (名稱, 地區) 的 tuple；地區沒有適合分類的就填 None，前端會直接顯示、不分組
    "台灣": [  # 台灣 6 直轄市 + 3 市 + 13 縣，共 22 個縣市，依慣用的北中南東離島分區
        ("台北市", "北部"), ("新北市", "北部"), ("基隆市", "北部"), ("桃園市", "北部"),
        ("新竹市", "北部"), ("新竹縣", "北部"), ("宜蘭縣", "北部"),
        ("台中市", "中部"), ("苗栗縣", "中部"), ("彰化縣", "中部"), ("南投縣", "中部"), ("雲林縣", "中部"),
        ("台南市", "南部"), ("高雄市", "南部"), ("嘉義市", "南部"), ("嘉義縣", "南部"), ("屏東縣", "南部"),
        ("花蓮縣", "東部"), ("台東縣", "東部"),
        ("澎湖縣", "離島"), ("金門縣", "離島"), ("連江縣", "離島"),
    ],
    "日本": [  # 日本 47 都道府縣，依慣用的 8 地方分區(近畿地方在旅遊語境常稱「關西」，故採此名)
        ("北海道", "北海道"),
        ("青森縣", "東北地方"), ("岩手縣", "東北地方"), ("宮城縣", "東北地方"),
        ("秋田縣", "東北地方"), ("山形縣", "東北地方"), ("福島縣", "東北地方"),
        ("茨城縣", "關東"), ("栃木縣", "關東"), ("群馬縣", "關東"), ("埼玉縣", "關東"),
        ("千葉縣", "關東"), ("東京都", "關東"), ("神奈川縣", "關東"),
        ("新潟縣", "中部地方"), ("富山縣", "中部地方"), ("石川縣", "中部地方"), ("福井縣", "中部地方"),
        ("山梨縣", "中部地方"), ("長野縣", "中部地方"), ("岐阜縣", "中部地方"),
        ("靜岡縣", "中部地方"), ("愛知縣", "中部地方"),
        ("三重縣", "關西"), ("滋賀縣", "關西"), ("京都府", "關西"), ("大阪府", "關西"),
        ("兵庫縣", "關西"), ("奈良縣", "關西"), ("和歌山縣", "關西"),
        ("鳥取縣", "中國地方"), ("島根縣", "中國地方"), ("岡山縣", "中國地方"),
        ("廣島縣", "中國地方"), ("山口縣", "中國地方"),
        ("德島縣", "四國"), ("香川縣", "四國"), ("愛媛縣", "四國"), ("高知縣", "四國"),
        ("福岡縣", "九州"), ("佐賀縣", "九州"), ("長崎縣", "九州"), ("熊本縣", "九州"),
        ("大分縣", "九州"), ("宮崎縣", "九州"), ("鹿兒島縣", "九州"), ("沖繩縣", "九州"),
    ],
    "泰國": [  # 泰國 76 府 + 曼谷首都圈，共 77 個一級行政區(依維基百科「泰國行政區劃」條目整理，暫無地區分類)
        ("曼谷", None), ("安納乍倫府", None), ("紅統府", None), ("汶干府", None), ("武里南府", None),
        ("差春騷府", None), ("猜納府", None), ("猜也蓬府", None), ("莊他武里府", None), ("清邁府", None),
        ("清萊府", None), ("春武里府", None), ("春蓬府", None), ("加拉信府", None), ("甘烹碧府", None),
        ("北碧府", None), ("孔敬府", None), ("甲米府", None), ("南邦府", None), ("南奔府", None),
        ("黎府", None), ("華富里府", None), ("夜豐頌府", None), ("馬哈沙拉堪府", None), ("穆達漢府", None),
        ("那空那育府", None), ("佛統府", None), ("那空拍儂府", None), ("那空叻差是瑪府", None), ("那空沙旺府", None),
        ("那空是貪瑪叻府", None), ("難府", None), ("那拉提瓦府", None), ("農磨蘭普府", None), ("廊開府", None),
        ("暖武里府", None), ("巴吞他尼府", None), ("北大年府", None), ("攀牙府", None), ("博他侖府", None),
        ("帕堯府", None), ("碧差汶府", None), ("碧武里府", None), ("披集府", None), ("彭世洛府", None),
        ("大城府", None), ("帕府", None), ("普吉府", None), ("巴真府", None), ("巴蜀府", None),
        ("拉廊府", None), ("叻武里府", None), ("羅勇府", None), ("黎逸府", None), ("沙繳府", None),
        ("沙功那空府", None), ("沙沒巴干府", None), ("沙沒沙空府", None), ("沙沒頌堪府", None), ("沙拉武里府", None),
        ("沙敦府", None), ("信武里府", None), ("四色菊府", None), ("宋卡府", None), ("素可泰府", None),
        ("素攀府", None), ("素叻他尼府", None), ("素林府", None), ("達府", None), ("董里府", None),
        ("達叻府", None), ("烏汶府", None), ("烏隆府", None), ("烏泰他尼府", None), ("程逸府", None),
        ("也拉府", None), ("益梭通府", None),
    ],
    "韓國": [  # 韓國第一級行政區(依維基百科「韓國行政區劃」條目整理，含 2026 年光州與全羅南道合併為統合特別市，暫無地區分類)
        (name, None) for name in [
            "首爾特別市", "全南光州統合特別市", "世宗特別自治市", "釜山廣域市", "大邱廣域市",
            "仁川廣域市", "大田廣域市", "蔚山廣域市", "京畿道", "江原特別自治道",
            "忠清北道", "忠清南道", "全北特別自治道", "慶尚北道", "慶尚南道", "濟州特別自治道",
        ]
    ],
}

CONTINENT_COUNTRIES = (  # 全世界國家(含常見旅遊目的地)，依大洲分組；「一鍵匯入全世界國家」跟「城市管理」的大洲篩選都共用這份清單
    ("亞洲", (
        "台灣", "中國", "香港", "澳門", "日本", "韓國", "南韓", "北韓", "蒙古國", "印度", "印度尼西亞",
        "伊朗", "伊拉克", "以色列", "約旦", "哈薩克", "吉爾吉斯", "塔吉克", "土庫曼", "烏茲別克",
        "寮國", "黎巴嫩", "馬來西亞", "馬爾地夫", "緬甸", "尼泊爾", "巴基斯坦", "巴勒斯坦", "菲律賓",
        "卡達", "新加坡", "斯里蘭卡", "敘利亞", "泰國", "阿拉伯聯合大公國", "越南", "葉門", "阿曼",
        "沙烏地阿拉伯", "科威特", "巴林", "孟加拉", "不丹", "柬埔寨", "汶萊", "東帝汶",
    )),
    ("歐洲", (
        "阿爾巴尼亞", "安道爾", "亞美尼亞", "奧地利", "亞塞拜然", "白俄羅斯", "比利時", "波赫",
        "保加利亞", "克羅埃西亞", "賽普勒斯", "捷克", "丹麥", "愛沙尼亞", "芬蘭", "法國", "喬治亞",
        "德國", "希臘", "匈牙利", "冰島", "愛爾蘭", "義大利", "科索沃", "拉脫維亞", "列支敦斯登",
        "立陶宛", "盧森堡", "北馬其頓", "馬爾他", "摩爾多瓦", "摩納哥", "蒙特內哥羅", "荷蘭", "挪威",
        "波蘭", "葡萄牙", "羅馬尼亞", "俄羅斯", "聖馬利諾", "塞爾維亞", "斯洛伐克", "斯洛維尼亞",
        "西班牙", "瑞典", "瑞士", "烏克蘭", "英國", "梵蒂岡",
    )),
    ("美洲", (
        "加拿大", "美國", "墨西哥", "貝里斯", "哥斯大黎加", "薩爾瓦多", "瓜地馬拉", "宏都拉斯",
        "尼加拉瓜", "巴拿馬", "安地卡及巴布達", "巴哈馬", "巴貝多", "古巴", "多米尼克", "多明尼加",
        "格瑞那達", "海地", "牙買加", "聖克里斯多福及尼維斯", "聖露西亞", "聖文森及格瑞那丁",
        "千里達及托巴哥", "阿根廷", "玻利維亞", "巴西", "智利", "哥倫比亞", "厄瓜多", "蓋亞那",
        "巴拉圭", "秘魯", "蘇利南", "烏拉圭", "委內瑞拉",
    )),
    ("非洲", (
        "阿爾及利亞", "安哥拉", "貝南", "波札那", "布吉納法索", "蒲隆地", "喀麥隆", "維德角",
        "中非", "查德", "葛摩", "剛果民主共和國", "剛果共和國", "吉布地", "埃及", "赤道幾內亞",
        "厄利垂亞", "史瓦帝尼", "衣索比亞", "加彭", "甘比亞", "迦納", "幾內亞", "幾內亞比索",
        "象牙海岸", "肯亞", "賴索托", "賴比瑞亞", "利比亞", "馬達加斯加", "馬拉威", "馬利",
        "茅利塔尼亞", "模里西斯", "摩洛哥", "莫三比克", "納米比亞", "尼日", "奈及利亞", "盧安達",
        "聖多美普林西比", "塞內加爾", "塞席爾", "獅子山", "索馬利亞", "南非", "南蘇丹", "蘇丹",
        "坦尚尼亞", "多哥", "突尼西亞", "烏干達", "尚比亞", "辛巴威",
    )),
    ("大洋洲", (
        "澳洲", "斐濟", "吉里巴斯", "諾魯", "紐西蘭", "紐埃", "帛琉", "巴布亞紐幾內亞", "薩摩亞",
        "索羅門群島", "東加", "吐瓦魯", "萬那杜", "密克羅尼西亞聯邦", "馬紹爾群島",
    )),
)
WORLD_CONTINENTS = [continent for continent, _names in CONTINENT_COUNTRIES] + ["其他地區"]  # 大洲篩選按鈕的顯示順序，清單裡沒分類到的國家歸在「其他地區」
WORLD_COUNTRIES = tuple(name for _continent, names in CONTINENT_COUNTRIES for name in names)  # 攤平成原本的清單，給「一鍵匯入全世界國家」用
COUNTRY_CONTINENT = {name: continent for continent, names in CONTINENT_COUNTRIES for name in names}  # 國家名稱 -> 大洲，給城市管理頁的大洲篩選用


@locations_bp.route("/")  # 設定國家與城市管理頁路由
@login_required("content_admin")  # 限制只有內容管理員登入後才能存取
def manage_locations():  # 定義國家與城市管理頁函式
    connection = get_db_connection()  # 建立資料庫連線

    if connection is None:  # 如果連線失敗
        flash("資料庫連線失敗", "error")  # 顯示錯誤提示
        return render_template("content_admin/locations.html", countries=[], cities=[], location_groups=[], world_continents=WORLD_CONTINENTS, deleted_countries=[], deleted_cities=[])  # 回傳空清單頁面

    cursor = connection.cursor(dictionary=True)  # 建立字典格式游標

    try:  # 開始查詢資料
        cursor.execute("""
            SELECT co.country_id, co.name,
                   COUNT(DISTINCT ci.city_id) AS city_count
            FROM countries co
            LEFT JOIN cities ci ON ci.country_id = co.country_id AND ci.deleted_at IS NULL
            WHERE co.deleted_at IS NULL
            GROUP BY co.country_id, co.name
            ORDER BY co.name
        """)  # 查詢所有未刪除的國家，並統計每個國家底下有幾個未刪除的城市
        countries = cursor.fetchall()  # 取出國家清單

        cities = get_cities(cursor)  # 查詢所有城市，已經依國家、地區慣用順序、城市名稱排序好

        cursor.execute("""
            SELECT country_id, name, deleted_at FROM countries
            WHERE deleted_at IS NOT NULL ORDER BY deleted_at DESC
        """)  # 查詢回收桶裡的國家
        deleted_countries = cursor.fetchall()

        cursor.execute("""
            SELECT ci.city_id, ci.name, ci.deleted_at, co.name AS country_name
            FROM cities ci JOIN countries co ON co.country_id = ci.country_id
            WHERE ci.deleted_at IS NOT NULL ORDER BY ci.deleted_at DESC
        """)  # 查詢回收桶裡的城市，帶上所屬國家名稱方便辨識
        deleted_cities = cursor.fetchall()

    finally:  # 不論成功或失敗都要執行
        cursor.close()  # 關閉游標
        connection.close()  # 關閉資料庫連線

    location_groups = []  # 組成方便樣板顯示的巢狀結構：每個國家底下依地區分組(沒有地區分類的城市自成一組，排在最後)
    for country in countries:  # 逐一處理每個國家
        country_cities = [city for city in cities if city["country_id"] == country["country_id"]]  # 篩選出這個國家的城市(cities 已經照地區排序過)
        regions = []  # 這個國家底下的地區分組清單
        current_region = "__unset__"  # 用一個不可能出現的值當初始標記，確保第一筆一定會開新分組
        for city in country_cities:  # 逐一處理每個城市(已經照地區排序，同地區的會連續出現)
            if city["region"] != current_region:  # 如果跟目前分組的地區不同(包含第一筆、或換到下一個地區)
                regions.append({"name": city["region"], "cities": []})  # 開一個新的地區分組
                current_region = city["region"]  # 更新目前分組的地區標記
            regions[-1]["cities"].append(city)  # 把這個城市加進目前分組
        country["continent"] = COUNTRY_CONTINENT.get(normalize_place_name(country["name"]), "其他地區")  # 查這個國家屬於哪個大洲，查不到的歸類到「其他地區」；直接標在國家本身，國家列表、城市分組兩邊共用
        location_groups.append({"country": country, "regions": regions})  # 加入這個國家的完整分組結果

    return render_template(  # 渲染國家與城市管理頁面
        "content_admin/locations.html",
        countries=countries,  # 國家清單
        cities=cities,  # 城市清單
        location_groups=location_groups,  # 依國家、地區分組好的城市清單(給城市區塊顯示用)
        world_continents=WORLD_CONTINENTS,  # 大洲篩選按鈕的顯示順序
        deleted_countries=deleted_countries,  # 回收桶裡的國家清單
        deleted_cities=deleted_cities,  # 回收桶裡的城市清單
    )


@locations_bp.route("/countries/new", methods=["POST"])  # 設定新增國家的路由，只允許 POST
@login_required("content_admin")  # 限制只有內容管理員登入後才能存取
def create_country():  # 定義新增國家函式
    name = request.form.get("name", "").strip()  # 取得表單輸入的國家名稱

    if not name:  # 如果名稱是空的
        flash("請輸入國家名稱", "error")  # 顯示錯誤提示
        return redirect(url_for("locations.manage_locations"))  # 導回國家與城市管理頁

    connection = get_db_connection()  # 建立資料庫連線

    if connection is None:  # 如果連線失敗
        flash("資料庫連線失敗", "error")  # 顯示錯誤提示
        return redirect(url_for("locations.manage_locations"))  # 導回國家與城市管理頁

    cursor = connection.cursor()  # 建立一般游標

    try:  # 嘗試新增資料
        cursor.execute("INSERT INTO countries(name) VALUES (%s)", (name,))  # 執行新增國家的 SQL
        log_action(cursor, "create_country", "country", cursor.lastrowid, f"新增國家：{name}")  # 寫入操作紀錄
        connection.commit()  # 提交交易(國家資料與操作紀錄一起寫入)
        flash("國家新增成功", "success")  # 顯示成功訊息
    except Exception as error:  # 如果新增過程發生例外(例如名稱重複)
        connection.rollback()  # 回復交易
        print("新增國家失敗：", error)  # 在伺服器端印出錯誤內容
        flash("新增國家失敗，名稱可能已存在", "error")  # 顯示錯誤提示
    finally:  # 不論成功或失敗都要執行
        cursor.close()  # 關閉游標
        connection.close()  # 關閉資料庫連線

    return redirect(url_for("locations.manage_locations"))  # 導回國家與城市管理頁


@locations_bp.route("/countries/<int:country_id>/edit", methods=["POST"])  # 設定編輯國家名稱的路由，網址帶入國家 ID
@login_required("content_admin")  # 限制只有內容管理員登入後才能存取
def edit_country(country_id):  # 定義編輯國家函式
    name = request.form.get("name", "").strip()  # 取得表單輸入的新國家名稱

    if not name:  # 如果名稱是空的
        flash("請輸入國家名稱", "error")  # 顯示錯誤提示
        return redirect(url_for("locations.manage_locations"))  # 導回國家與城市管理頁

    connection = get_db_connection()  # 建立資料庫連線

    if connection is None:  # 如果連線失敗
        flash("資料庫連線失敗", "error")  # 顯示錯誤提示
        return redirect(url_for("locations.manage_locations"))  # 導回國家與城市管理頁

    cursor = connection.cursor()  # 建立一般游標

    try:  # 嘗試更新資料
        cursor.execute(  # 執行更新國家名稱的 SQL
            "UPDATE countries SET name = %s WHERE country_id = %s",
            (name, country_id)
        )
        log_action(cursor, "update_country", "country", country_id, f"更新國家名稱為：{name}")  # 寫入操作紀錄
        connection.commit()  # 提交交易(國家資料與操作紀錄一起寫入)
        flash("國家名稱已更新", "success")  # 顯示成功訊息
    except Exception as error:  # 如果更新過程發生例外(例如名稱重複)
        connection.rollback()  # 回復交易
        print("更新國家失敗：", error)  # 在伺服器端印出錯誤內容
        flash("更新國家失敗，名稱可能已存在", "error")  # 顯示錯誤提示
    finally:  # 不論成功或失敗都要執行
        cursor.close()  # 關閉游標
        connection.close()  # 關閉資料庫連線

    return redirect(url_for("locations.manage_locations"))  # 導回國家與城市管理頁


@locations_bp.route("/countries/<int:country_id>/delete", methods=["POST"])  # 設定刪除國家的路由，網址帶入國家 ID
@login_required("content_admin")  # 限制只有內容管理員登入後才能存取
def delete_country(country_id):  # 定義刪除國家函式
    connection = get_db_connection()  # 建立資料庫連線

    if connection is None:  # 如果連線失敗
        flash("資料庫連線失敗", "error")  # 顯示錯誤提示
        return redirect(url_for("locations.manage_locations"))  # 導回國家與城市管理頁

    cursor = connection.cursor(dictionary=True)  # 建立字典格式游標

    try:  # 開始執行刪除(軟刪除：只標記刪除時間，資料列還在，可從回收桶復原)
        cursor.execute("SELECT name FROM countries WHERE country_id = %s AND deleted_at IS NULL", (country_id,))  # 先查出國家名稱，等下寫操作紀錄要用
        existing = cursor.fetchone()  # 取得查詢結果(可能為 None)

        cursor.execute("UPDATE countries SET deleted_at = NOW() WHERE country_id = %s AND deleted_at IS NULL", (country_id,))  # 標記刪除時間，不真的砍掉資料列

        if existing:  # 如果原本有查到這個國家(代表確實刪除了)
            log_action(cursor, "delete_country", "country", country_id, f"刪除國家：{existing['name']}")  # 寫入操作紀錄

        connection.commit()  # 提交交易(國家資料與操作紀錄一起寫入)
        flash("國家已移入回收桶，可以隨時復原", "success")  # 顯示成功訊息
    except Exception as error:  # 如果刪除過程發生例外
        connection.rollback()  # 回復交易
        print("刪除國家失敗：", error)  # 在伺服器端印出錯誤內容
        flash("刪除國家失敗，請再試一次", "error")  # 顯示錯誤提示
    finally:  # 不論成功或失敗都要執行
        cursor.close()  # 關閉游標
        connection.close()  # 關閉資料庫連線

    return redirect(url_for("locations.manage_locations"))  # 導回國家與城市管理頁


@locations_bp.route("/countries/import-world", methods=["POST"])  # 設定一鍵匯入全世界國家的路由
@login_required("content_admin")  # 限制只有內容管理員登入後才能存取
def import_world_countries():  # 定義一鍵匯入全世界國家函式：新增內建清單裡還沒有的國家，已存在的名稱會跳過
    connection = get_db_connection()  # 建立資料庫連線

    if connection is None:  # 如果連線失敗
        flash("資料庫連線失敗", "error")  # 顯示錯誤提示
        return redirect(url_for("locations.manage_locations"))  # 導回國家與城市管理頁

    cursor = connection.cursor()  # 建立一般游標

    try:  # 嘗試匯入
        cursor.execute("SELECT name FROM countries")  # 查詢目前已有的國家名稱
        existing_names = {normalize_place_name(row[0]) for row in cursor.fetchall()}  # 正規化異體字後整理成集合，避免「台灣」「臺灣」被當成兩筆

        new_names = [  # 篩選出內建清單裡還沒有的國家名稱
            name for name in WORLD_COUNTRIES if normalize_place_name(name) not in existing_names
        ]

        for name in new_names:  # 逐一新增還沒有的國家
            cursor.execute("INSERT INTO countries(name) VALUES (%s)", (name,))  # 執行新增國家的 SQL

        if new_names:  # 如果有新增任何國家
            log_action(cursor, "import_world_countries", "country", None, f"一鍵匯入全世界國家，新增 {len(new_names)} 筆")  # 寫入操作紀錄
            connection.commit()  # 提交交易(國家資料與操作紀錄一起寫入)
            flash(f"已匯入 {len(new_names)} 個國家，可以再到下面對想排行程的國家按「一鍵匯入所有城市」補上城市資料。", "success")  # 顯示成功訊息
        else:  # 如果內建清單裡的國家都已經存在
            flash("內建清單裡的國家都已經存在，沒有新增任何資料。", "success")  # 顯示提示訊息
    except Exception as error:  # 如果匯入過程發生例外
        connection.rollback()  # 回復交易
        print("匯入全世界國家失敗：", error)  # 在伺服器端印出錯誤內容
        flash("匯入失敗，請稍後再試", "error")  # 顯示錯誤提示
    finally:  # 不論成功或失敗都要執行
        cursor.close()  # 關閉游標
        connection.close()  # 關閉資料庫連線

    return redirect(url_for("locations.manage_locations"))  # 導回國家與城市管理頁


def _import_cities_for_country(cursor, country_id):
    """幫一個國家匯入城市清單(內建清單優先，沒有的話即時查詢維基百科)，給單一國家、批次匯入共用。
    回傳 (country_name 或 None, 這次新增的城市數, 附加說明文字)；country_name 是 None 代表找不到這個國家。"""
    cursor.execute("SELECT name FROM countries WHERE country_id = %s", (country_id,))  # 查出這個國家的名稱，才能對照預設清單
    country = cursor.fetchone()  # 取得查詢結果

    if not country:  # 如果找不到這個國家
        return None, 0, "找不到這個國家"

    country_name = country["name"]  # 取出國家名稱，方便後面重複使用
    source_note = ""  # 預設不附加來源說明(內建清單不需要特別註明)
    preset_items = None  # 預設還沒有取得任何清單，每一筆是 (城市名稱, 地區或 None) 的 tuple

    if country_name in PRESET_CITIES:  # 如果這個國家有內建、已經查證過的城市清單
        preset_items = [  # 直接使用內建清單(正規化異體字，地區維持原樣)
            (normalize_place_name(name), region) for name, region in PRESET_CITIES[country_name]
        ]
    else:  # 如果沒有內建清單，改即時向 Wikidata 查詢
        try:  # 嘗試查詢
            raw_names = wikidata_places.get_admin_divisions(country_name)  # 即時查詢這個國家的第一級行政區中文名稱
        except wikidata_places.WikidataError as error:  # 如果查詢過程發生錯誤(連線失敗、服務異常等)
            return country_name, 0, f"查詢失敗：{error}"

        if raw_names:  # 如果有查到行政區名稱
            preset_items = [(normalize_place_name(name), None) for name in raw_names]  # 正規化異體字(Wikidata 查詢結果沒有地區分類)
            source_note = "（來源：維基百科，建議確認名稱正確性）"  # 附加來源說明，提醒可能需要人工確認
        else:  # 如果查無資料(國家對不到、或沒有中文名稱資料)
            return country_name, 0, "維基百科查無行政區資料"

    if not preset_items:  # 理論上不會發生，保險起見還是擋一下
        return country_name, 0, "查無可用的城市清單"

    cursor.execute("SELECT name FROM cities WHERE country_id = %s", (country_id,))  # 查出這個國家目前已有的城市名稱
    existing_names = {normalize_place_name(row["name"]) for row in cursor.fetchall()}  # 整理成集合，方便比對避免重複

    new_items = [(name, region) for name, region in preset_items if name not in existing_names]  # 篩選出還沒有的城市

    for name, region in new_items:  # 逐一新增缺少的城市(附帶地區分類)
        cursor.execute("INSERT INTO cities(country_id, name, region) VALUES (%s, %s, %s)", (country_id, name, region))

    log_action(  # 把這次一鍵匯入寫入操作紀錄
        cursor, "import_preset_cities", "country", country_id,
        f"一鍵匯入 {country_name} 城市 {len(new_items)} 筆"
    )
    return country_name, len(new_items), source_note


@locations_bp.route("/countries/<int:country_id>/import-cities", methods=["POST"])  # 設定一鍵匯入該國家所有城市的路由，網址帶入國家 ID
@login_required("content_admin")  # 限制只有內容管理員登入後才能存取
def import_preset_cities(country_id):  # 定義一鍵匯入城市函式
    connection = get_db_connection()  # 建立資料庫連線

    if connection is None:  # 如果連線失敗
        flash("資料庫連線失敗", "error")  # 顯示錯誤提示
        return redirect(url_for("locations.manage_locations"))  # 導回國家與城市管理頁

    cursor = connection.cursor(dictionary=True)  # 建立字典格式游標

    try:  # 開始執行匯入
        country_name, added, note = _import_cities_for_country(cursor, country_id)  # 呼叫共用函式實際執行匯入

        if country_name is None:  # 如果找不到這個國家
            flash(note, "error")  # 顯示錯誤提示(note 這時候就是錯誤訊息)
        else:
            connection.commit()  # 提交交易(城市資料與操作紀錄一起寫入)
            if added:  # 如果有新增到城市
                flash(f"已匯入 {added} 個城市{note}", "success")  # 顯示成功訊息
            elif "失敗" in note or "查無" in note:  # 查詢過程本身就失敗或查無資料
                flash(f"「{country_name}」{note}，請手動新增城市", "error")  # 顯示錯誤提示
            else:  # 查得到清單，但城市都已經存在
                flash("這個國家的城市清單已經是最新的，沒有新增任何城市", "success")  # 顯示提示訊息
    except Exception as error:  # 如果匯入過程發生例外
        connection.rollback()  # 回復交易
        print("一鍵匯入城市失敗：", error)  # 在伺服器端印出錯誤內容
        flash("匯入失敗，請再試一次", "error")  # 顯示錯誤提示
    finally:  # 不論成功或失敗都要執行
        cursor.close()  # 關閉游標
        connection.close()  # 關閉資料庫連線

    return redirect(url_for("locations.manage_locations"))  # 導回國家與城市管理頁


BULK_IMPORT_LIMIT = 15  # 一次最多處理幾個國家：沒有內建清單的國家要即時查維基百科，選太多筆一次處理容易逾時


@locations_bp.route("/countries/bulk-import-cities", methods=["POST"])  # 設定批次匯入多個國家城市的路由
@login_required("content_admin")  # 限制只有內容管理員登入後才能存取
def bulk_import_preset_cities():  # 定義批次匯入城市函式：勾選多個國家，一次全部匯入
    country_ids = [int(raw_id) for raw_id in request.form.getlist("country_ids") if raw_id.isdigit()]  # 取得勾選的國家 ID 清單

    if not country_ids:  # 如果沒有勾選任何國家
        flash("請先勾選要匯入城市的國家", "error")  # 顯示錯誤提示
        return redirect(url_for("locations.manage_locations"))  # 導回國家與城市管理頁

    skipped_count = max(0, len(country_ids) - BULK_IMPORT_LIMIT)  # 超過上限的部分這次不處理，記下數量提醒使用者
    country_ids = country_ids[:BULK_IMPORT_LIMIT]  # 這次只處理前面 BULK_IMPORT_LIMIT 筆

    connection = get_db_connection()  # 建立資料庫連線

    if connection is None:  # 如果連線失敗
        flash("資料庫連線失敗", "error")  # 顯示錯誤提示
        return redirect(url_for("locations.manage_locations"))  # 導回國家與城市管理頁

    cursor = connection.cursor(dictionary=True)  # 建立字典格式游標
    total_added = 0  # 這次總共新增的城市數
    ok_names = []  # 成功處理(不論有沒有新增到城市)的國家名稱
    failed_names = []  # 查詢失敗或查無資料的國家名稱(附原因)

    for country_id in country_ids:  # 逐一處理每個勾選的國家，每個國家獨立 commit，單一國家失敗不影響其他國家
        try:
            country_name, added, note = _import_cities_for_country(cursor, country_id)
            if country_name is None:
                failed_names.append(f"（ID {country_id}）{note}")
                connection.rollback()
                continue
            connection.commit()
            total_added += added
            if added or not ("失敗" in note or "查無" in note):
                ok_names.append(country_name)
            else:
                failed_names.append(f"{country_name}（{note}）")
        except Exception as error:  # 單一國家處理失敗不中斷整批
            connection.rollback()
            print(f"批次匯入城市失敗(country_id={country_id})：", error)
            failed_names.append(f"（ID {country_id}）處理時發生錯誤")

    cursor.close()  # 關閉游標
    connection.close()  # 關閉資料庫連線

    message = f"已處理 {len(ok_names)} 個國家，共新增 {total_added} 個城市"  # 組成結果訊息
    if failed_names:
        message += f"；{len(failed_names)} 個國家沒有成功：{'、'.join(failed_names[:5])}" + ("…" if len(failed_names) > 5 else "")
    if skipped_count:
        message += f"（一次最多處理 {BULK_IMPORT_LIMIT} 個國家，還有 {skipped_count} 個沒選到，請再匯入一次）"
    flash(message, "success" if ok_names else "error")

    return redirect(url_for("locations.manage_locations"))  # 導回國家與城市管理頁


@locations_bp.route("/cities/new", methods=["POST"])  # 設定新增城市的路由，只允許 POST
@login_required("content_admin")  # 限制只有內容管理員登入後才能存取
def create_city():  # 定義新增城市函式
    country_id = request.form.get("country_id", "").strip()  # 取得表單選擇的國家 ID
    name = request.form.get("name", "").strip()  # 取得表單輸入的城市名稱
    region = request.form.get("region", "").strip() or None  # 取得表單輸入的地區分類(選填，空字串轉成 None)

    if not country_id or not name:  # 如果國家沒選或名稱是空的
        flash("請選擇國家並輸入城市名稱", "error")  # 顯示錯誤提示
        return redirect(url_for("locations.manage_locations"))  # 導回國家與城市管理頁

    connection = get_db_connection()  # 建立資料庫連線

    if connection is None:  # 如果連線失敗
        flash("資料庫連線失敗", "error")  # 顯示錯誤提示
        return redirect(url_for("locations.manage_locations"))  # 導回國家與城市管理頁

    cursor = connection.cursor()  # 建立一般游標

    try:  # 嘗試新增資料
        cursor.execute(  # 執行新增城市的 SQL
            "INSERT INTO cities(country_id, name, region) VALUES (%s, %s, %s)",
            (country_id, name, region)
        )
        log_action(cursor, "create_city", "city", cursor.lastrowid, f"新增城市：{name}")  # 寫入操作紀錄
        connection.commit()  # 提交交易(城市資料與操作紀錄一起寫入)
        flash("城市新增成功", "success")  # 顯示成功訊息
    except Exception as error:  # 如果新增過程發生例外(例如同一國家下城市名稱重複)
        connection.rollback()  # 回復交易
        print("新增城市失敗：", error)  # 在伺服器端印出錯誤內容
        flash("新增城市失敗，此國家下可能已有相同名稱的城市", "error")  # 顯示錯誤提示
    finally:  # 不論成功或失敗都要執行
        cursor.close()  # 關閉游標
        connection.close()  # 關閉資料庫連線

    return redirect(url_for("locations.manage_locations"))  # 導回國家與城市管理頁


@locations_bp.route("/cities/<int:city_id>/edit", methods=["POST"])  # 設定編輯城市的路由，網址帶入城市 ID
@login_required("content_admin")  # 限制只有內容管理員登入後才能存取
def edit_city(city_id):  # 定義編輯城市函式
    country_id = request.form.get("country_id", "").strip()  # 取得表單選擇的所屬國家 ID
    name = request.form.get("name", "").strip()  # 取得表單輸入的城市名稱

    if not country_id or not name:  # 如果國家沒選或名稱是空的
        flash("請選擇國家並輸入城市名稱", "error")  # 顯示錯誤提示
        return redirect(url_for("locations.manage_locations"))  # 導回國家與城市管理頁

    connection = get_db_connection()  # 建立資料庫連線

    if connection is None:  # 如果連線失敗
        flash("資料庫連線失敗", "error")  # 顯示錯誤提示
        return redirect(url_for("locations.manage_locations"))  # 導回國家與城市管理頁

    cursor = connection.cursor()  # 建立一般游標

    try:  # 嘗試更新資料
        region = request.form.get("region", "").strip() or None  # 取得表單輸入的地區分類(選填，空字串轉成 None)
        cursor.execute(  # 執行更新城市資料的 SQL(可同時更換所屬國家、地區分類)
            "UPDATE cities SET country_id = %s, name = %s, region = %s WHERE city_id = %s",
            (country_id, name, region, city_id)
        )
        log_action(cursor, "update_city", "city", city_id, f"更新城市資料為：{name}")  # 寫入操作紀錄
        connection.commit()  # 提交交易(城市資料與操作紀錄一起寫入)
        flash("城市資料已更新", "success")  # 顯示成功訊息
    except Exception as error:  # 如果更新過程發生例外(例如名稱重複)
        connection.rollback()  # 回復交易
        print("更新城市失敗：", error)  # 在伺服器端印出錯誤內容
        flash("更新城市失敗，此國家下可能已有相同名稱的城市", "error")  # 顯示錯誤提示
    finally:  # 不論成功或失敗都要執行
        cursor.close()  # 關閉游標
        connection.close()  # 關閉資料庫連線

    return redirect(url_for("locations.manage_locations"))  # 導回國家與城市管理頁


@locations_bp.route("/cities/<int:city_id>/delete", methods=["POST"])  # 設定刪除城市的路由，網址帶入城市 ID
@login_required("content_admin")  # 限制只有內容管理員登入後才能存取
def delete_city(city_id):  # 定義刪除城市函式
    connection = get_db_connection()  # 建立資料庫連線

    if connection is None:  # 如果連線失敗
        flash("資料庫連線失敗", "error")  # 顯示錯誤提示
        return redirect(url_for("locations.manage_locations"))  # 導回國家與城市管理頁

    cursor = connection.cursor(dictionary=True)  # 建立字典格式游標

    try:  # 開始執行刪除(軟刪除：只標記刪除時間，資料列還在，可從回收桶復原)
        cursor.execute("SELECT name FROM cities WHERE city_id = %s AND deleted_at IS NULL", (city_id,))  # 先查出城市名稱，等下寫操作紀錄要用
        existing = cursor.fetchone()  # 取得查詢結果(可能為 None)

        cursor.execute("UPDATE cities SET deleted_at = NOW() WHERE city_id = %s AND deleted_at IS NULL", (city_id,))  # 標記刪除時間，不真的砍掉資料列

        if existing:  # 如果原本有查到這個城市(代表確實刪除了)
            log_action(cursor, "delete_city", "city", city_id, f"刪除城市：{existing['name']}")  # 寫入操作紀錄

        connection.commit()  # 提交交易(城市資料與操作紀錄一起寫入)
        flash("城市已移入回收桶，可以隨時復原", "success")  # 顯示成功訊息
    except Exception as error:  # 如果刪除過程發生例外
        connection.rollback()  # 回復交易
        print("刪除城市失敗：", error)  # 在伺服器端印出錯誤內容
        flash("刪除城市失敗，請再試一次", "error")  # 顯示錯誤提示
    finally:  # 不論成功或失敗都要執行
        cursor.close()  # 關閉游標
        connection.close()  # 關閉資料庫連線

    return redirect(url_for("locations.manage_locations"))  # 導回國家與城市管理頁


@locations_bp.route("/countries/<int:country_id>/restore", methods=["POST"])  # 設定從回收桶復原國家的路由
@login_required("content_admin")  # 限制只有內容管理員登入後才能存取
def restore_country(country_id):  # 定義復原國家函式
    connection = get_db_connection()  # 建立資料庫連線

    if connection is None:  # 如果連線失敗
        flash("資料庫連線失敗", "error")  # 顯示錯誤提示
        return redirect(url_for("locations.manage_locations"))  # 導回國家與城市管理頁

    cursor = connection.cursor(dictionary=True)  # 建立字典格式游標

    try:  # 開始執行復原
        cursor.execute("SELECT name FROM countries WHERE country_id = %s AND deleted_at IS NOT NULL", (country_id,))  # 查出這個國家的名稱(要在回收桶裡才能復原)
        existing = cursor.fetchone()  # 取得查詢結果

        if not existing:  # 如果找不到(不在回收桶裡)
            flash("找不到這筆國家資料", "error")  # 顯示錯誤提示
        else:
            cursor.execute("UPDATE countries SET deleted_at = NULL WHERE country_id = %s", (country_id,))  # 清空刪除時間，等於復原
            log_action(cursor, "restore_country", "country", country_id, f"從回收桶復原國家：{existing['name']}")  # 寫入操作紀錄
            connection.commit()  # 提交交易
            flash("國家已復原", "success")  # 顯示成功訊息
    except Exception as error:  # 如果復原過程發生例外
        connection.rollback()  # 回復交易
        print("復原國家失敗：", error)  # 在伺服器端印出錯誤內容
        flash("復原失敗，請再試一次", "error")  # 顯示錯誤提示
    finally:  # 不論成功或失敗都要執行
        cursor.close()  # 關閉游標
        connection.close()  # 關閉資料庫連線

    return redirect(url_for("locations.manage_locations"))  # 導回國家與城市管理頁


@locations_bp.route("/countries/<int:country_id>/permanent-delete", methods=["POST"])  # 設定從回收桶永久刪除國家的路由
@login_required("content_admin")  # 限制只有內容管理員登入後才能存取
def permanently_delete_country(country_id):  # 定義永久刪除國家函式
    connection = get_db_connection()  # 建立資料庫連線

    if connection is None:  # 如果連線失敗
        flash("資料庫連線失敗", "error")  # 顯示錯誤提示
        return redirect(url_for("locations.manage_locations"))  # 導回國家與城市管理頁

    cursor = connection.cursor(dictionary=True)  # 建立字典格式游標

    try:  # 開始執行永久刪除
        cursor.execute("SELECT name FROM countries WHERE country_id = %s AND deleted_at IS NOT NULL", (country_id,))  # 查出這個國家的名稱(必須在回收桶裡才能永久刪除)
        existing = cursor.fetchone()  # 取得查詢結果

        if not existing:  # 如果找不到(不在回收桶裡)
            flash("找不到這筆國家資料", "error")  # 顯示錯誤提示
        else:
            cursor.execute("DELETE FROM countries WHERE country_id = %s", (country_id,))  # 真的從資料庫刪除這筆資料列
            log_action(cursor, "permanent_delete_country", "country", country_id, f"永久刪除國家：{existing['name']}")  # 寫入操作紀錄
            connection.commit()  # 提交交易，正式從資料庫刪除
            flash("國家已永久刪除，無法復原", "success")  # 顯示成功訊息
    except Exception as error:  # 如果刪除過程發生例外(例如底下還有城市資料仍參照這個國家)
        connection.rollback()  # 回復交易
        print("永久刪除國家失敗：", error)  # 在伺服器端印出錯誤內容
        flash("永久刪除失敗，請確認此國家底下的城市(含回收桶內)都已經先永久刪除", "error")  # 顯示錯誤提示
    finally:  # 不論成功或失敗都要執行
        cursor.close()  # 關閉游標
        connection.close()  # 關閉資料庫連線

    return redirect(url_for("locations.manage_locations"))  # 導回國家與城市管理頁


@locations_bp.route("/cities/<int:city_id>/restore", methods=["POST"])  # 設定從回收桶復原城市的路由
@login_required("content_admin")  # 限制只有內容管理員登入後才能存取
def restore_city(city_id):  # 定義復原城市函式
    connection = get_db_connection()  # 建立資料庫連線

    if connection is None:  # 如果連線失敗
        flash("資料庫連線失敗", "error")  # 顯示錯誤提示
        return redirect(url_for("locations.manage_locations"))  # 導回國家與城市管理頁

    cursor = connection.cursor(dictionary=True)  # 建立字典格式游標

    try:  # 開始執行復原
        cursor.execute("""
            SELECT ci.name, co.deleted_at AS country_deleted_at
            FROM cities ci JOIN countries co ON co.country_id = ci.country_id
            WHERE ci.city_id = %s AND ci.deleted_at IS NOT NULL
        """, (city_id,))  # 查出這個城市的名稱、順便看所屬國家是不是也在回收桶裡(要在回收桶裡才能復原)
        existing = cursor.fetchone()  # 取得查詢結果

        if not existing:  # 如果找不到(不在回收桶裡)
            flash("找不到這筆城市資料", "error")  # 顯示錯誤提示
        else:
            cursor.execute("UPDATE cities SET deleted_at = NULL WHERE city_id = %s", (city_id,))  # 清空刪除時間，等於復原
            log_action(cursor, "restore_city", "city", city_id, f"從回收桶復原城市：{existing['name']}")  # 寫入操作紀錄
            connection.commit()  # 提交交易
            if existing["country_deleted_at"]:  # 如果所屬國家也還在回收桶裡，提醒要一併復原
                flash(f"城市「{existing['name']}」已復原，但所屬國家還在回收桶裡，記得也一併復原國家。", "success")  # 顯示提醒訊息
            else:
                flash("城市已復原", "success")  # 顯示成功訊息
    except Exception as error:  # 如果復原過程發生例外
        connection.rollback()  # 回復交易
        print("復原城市失敗：", error)  # 在伺服器端印出錯誤內容
        flash("復原失敗，請再試一次", "error")  # 顯示錯誤提示
    finally:  # 不論成功或失敗都要執行
        cursor.close()  # 關閉游標
        connection.close()  # 關閉資料庫連線

    return redirect(url_for("locations.manage_locations"))  # 導回國家與城市管理頁


@locations_bp.route("/cities/<int:city_id>/permanent-delete", methods=["POST"])  # 設定從回收桶永久刪除城市的路由
@login_required("content_admin")  # 限制只有內容管理員登入後才能存取
def permanently_delete_city(city_id):  # 定義永久刪除城市函式
    connection = get_db_connection()  # 建立資料庫連線

    if connection is None:  # 如果連線失敗
        flash("資料庫連線失敗", "error")  # 顯示錯誤提示
        return redirect(url_for("locations.manage_locations"))  # 導回國家與城市管理頁

    cursor = connection.cursor(dictionary=True)  # 建立字典格式游標

    try:  # 開始執行永久刪除
        cursor.execute("SELECT name FROM cities WHERE city_id = %s AND deleted_at IS NOT NULL", (city_id,))  # 查出這個城市的名稱(必須在回收桶裡才能永久刪除)
        existing = cursor.fetchone()  # 取得查詢結果

        if not existing:  # 如果找不到(不在回收桶裡)
            flash("找不到這筆城市資料", "error")  # 顯示錯誤提示
        else:
            cursor.execute("DELETE FROM cities WHERE city_id = %s", (city_id,))  # 真的從資料庫刪除這筆資料列
            log_action(cursor, "permanent_delete_city", "city", city_id, f"永久刪除城市：{existing['name']}")  # 寫入操作紀錄
            connection.commit()  # 提交交易，正式從資料庫刪除
            flash("城市已永久刪除，無法復原", "success")  # 顯示成功訊息
    except Exception as error:  # 如果刪除過程發生例外(例如仍有景點、餐廳、住宿或行程參照這個城市)
        connection.rollback()  # 回復交易
        print("永久刪除城市失敗：", error)  # 在伺服器端印出錯誤內容
        flash("永久刪除失敗，請確認沒有其他資料仍在使用此城市", "error")  # 顯示錯誤提示
    finally:  # 不論成功或失敗都要執行
        cursor.close()  # 關閉游標
        connection.close()  # 關閉資料庫連線

    return redirect(url_for("locations.manage_locations"))  # 導回國家與城市管理頁
