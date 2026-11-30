import csv  # 匯入 csv，用來解析上傳的 CSV 檔案內容
import io  # 匯入 io，用來把上傳的檔案內容包裝成可供 csv 模組讀取的物件
import os  # 匯入 os，用來從上傳檔名拆出不含副檔名的檔名(批次上傳圖片比對用)

from flask import Blueprint, flash, jsonify, redirect, render_template, request, session, url_for  # 匯入 Flask 藍圖與常用功能

from activity_log import log_action  # 匯入操作紀錄共用函式
from auth import login_required  # 匯入登入/角色檢查裝飾器
from blueprints.locations import COUNTRY_CONTINENT, WORLD_CONTINENTS  # 匯入國家 -> 大洲對照表，給篩選列的大洲下拉選單用
from db import get_db_connection  # 匯入取得資料庫連線的函式
from google_places import (  # 匯入 Google Places API 相關函式
    MAX_SEARCH_RESULTS,  # 單一關鍵字搜尋最多能拿到的筆數上限(Google 本身的限制)
    PlacesApiError,  # Google Places API 呼叫失敗時拋出的例外類別
    build_photo_url,  # 把照片資源名稱組成可以下載圖片的網址
    extract_place_fields,  # 把 Google 回傳的地點資料整理成我們需要的欄位
    is_configured,  # 檢查是否已設定 API 金鑰
    search_place,  # 用文字搜尋一個地點
    search_places,  # 用關鍵字搜尋多筆地點(例如「台北市 飯店」)
)
from utils import (  # 匯入圖片、下拉選單、CSV 匯入匯出相關的共用工具函式
    build_place_description,  # 沒有現成簡介時，自動組一段描述
    csv_response,  # 組成 CSV 檔案下載回應
    delete_uploaded_image,  # 刪除已上傳圖片
    get_categories,  # 取得分類清單
    get_cities,  # 取得城市清單
    group_cities_by_region,  # 把城市清單依國家、地區分組，給下拉選單分組(optgroup)顯示用
    get_countries,  # 取得國家清單
    get_or_create_category,  # 依名稱找分類，找不到就自動新增
    get_or_create_city,  # 依名稱找城市，找不到就自動新增
    get_or_create_country,  # 依名稱找國家，找不到就自動新增
    normalize_place_name,  # 異體字正規化，查大洲對照表前要先正規化名稱才對得起來
    save_image_from_url,  # 從網址下載圖片
    save_uploaded_image,  # 儲存上傳圖片
)

accommodations_bp = Blueprint(  # 建立住宿管理藍圖
    "accommodations", __name__, url_prefix="/content-admin/accommodations"  # 網址前綴 /content-admin/accommodations
)

PAGE_SIZE = 20  # 定義列表頁每頁顯示筆數

STATUS_CHOICES = ("active", "hidden", "pending")  # 定義住宿狀態允許的合法值

MAX_GOOGLE_IMPORT_ROWS = 50  # 定義單次 Google 地圖匯入最多可處理的地點數量，避免一次送出過多付費 API 請求


def _parse_time(value):  # 定義內部函式：處理時間欄位(入住/退房時間)的字串
    value = value.strip()  # 去除頭尾空白
    return value or None  # 空字串轉成 None，否則回傳原字串(例如 "15:00")


def _parse_form(form_data):  # 定義內部函式：把表單資料解析成乾淨的欄位字典，並做基本驗證
    form = {  # 從表單中逐一取出欄位，並做去除空白等初步處理
        "category_id": form_data.get("category_id", "").strip() or None,  # 分類 ID，空字串轉成 None(未分類)
        "name": form_data.get("name", "").strip(),  # 住宿名稱
        "country_id": form_data.get("country_id", "").strip(),  # 國家 ID
        "city_id": form_data.get("city_id", "").strip(),  # 城市 ID
        "address": form_data.get("address", "").strip() or None,  # 地址，空字串轉成 None
        "accommodation_type": form_data.get("accommodation_type", "").strip() or None,  # 住宿類型，空字串轉成 None
        "price_per_night": form_data.get("price_per_night", "").strip(),  # 每晚房價(先當字串處理)
        "check_in_time": _parse_time(form_data.get("check_in_time", "")),  # 入住時間
        "check_out_time": _parse_time(form_data.get("check_out_time", "")),  # 退房時間
        "description": form_data.get("description", "").strip() or None,  # 住宿描述，空字串轉成 None
        "website_url": form_data.get("website_url", "").strip() or None,  # 官方網站，空字串轉成 None
        "status": form_data.get("status", "active").strip(),  # 狀態，預設 active
        "remove_image": form_data.get("remove_image") == "on",  # 是否要移除目前圖片(編輯時使用)
        "image_url": form_data.get("image_url", "").strip(),  # 圖片網址(選填，用來從網路下載圖片)
        "google_photo_name": form_data.get("google_photo_name", "").strip() or None,  # 按「查詢 Google」帶回的代表照資源名稱，沒上傳檔案也沒填圖片網址時，存檔時改用這張
    }

    errors = []  # 建立錯誤訊息清單

    if not form["name"]:  # 如果名稱是空的
        errors.append("請輸入住宿名稱")  # 加入錯誤訊息

    if not form["country_id"]:  # 如果沒選國家
        errors.append("請選擇國家")  # 加入錯誤訊息

    if not form["city_id"]:  # 如果沒選城市
        errors.append("請選擇城市")  # 加入錯誤訊息

    if form["price_per_night"] == "":  # 如果房價欄位是空的
        form["price_per_night"] = 0  # 預設為 0
    else:  # 如果有輸入房價
        try:  # 嘗試轉換成浮點數
            form["price_per_night"] = float(form["price_per_night"])  # 轉換成浮點數
            if form["price_per_night"] < 0:  # 如果是負數
                raise ValueError  # 主動拋出錯誤，統一交給下面的 except 處理
        except ValueError:  # 如果轉換失敗或是負數
            errors.append("房價必須是不小於 0 的數字")  # 加入錯誤訊息
            form["price_per_night"] = 0  # 錯誤時退回預設值 0

    if form["status"] not in STATUS_CHOICES:  # 如果狀態不在合法清單內
        form["status"] = "active"  # 強制改回預設值

    return form, errors  # 回傳整理後的表單資料與錯誤清單


def _load_options(cursor):  # 定義內部函式：一次取得新增/編輯表單需要的下拉選單資料
    cities = get_cities(cursor)  # 取得城市清單(已依國家、地區排序)
    countries = get_countries(cursor)  # 取得國家清單
    for country in countries:  # 幫每個國家標上所屬大洲，篩選列的「先選大洲再選國家」要用
        country["continent"] = COUNTRY_CONTINENT.get(normalize_place_name(country["name"]), "其他地區")
    return {
        "countries": countries,  # 國家清單(含大洲分類)
        "cities": cities,  # 城市清單
        "city_groups": group_cities_by_region(cities),  # 依國家、地區分組後的城市清單(給下拉選單分組顯示用)
        "categories": get_categories(cursor, "accommodation"),  # 住宿分類清單
        "api_configured": is_configured(),  # 是否已設定 Google Places API 金鑰，決定要不要顯示查詢按鈕
        "world_continents": WORLD_CONTINENTS,  # 大洲篩選下拉選單的顯示順序
    }


@accommodations_bp.route("/")  # 設定住宿列表頁路由
@login_required("content_admin")  # 限制只有內容管理員登入後才能存取
def list_accommodations():  # 定義住宿列表頁函式
    keyword = request.args.get("keyword", "").strip()  # 取得搜尋關鍵字參數
    country_id = request.args.get("country_id", "").strip()  # 取得國家篩選參數
    city_id = request.args.get("city_id", "").strip()  # 取得城市篩選參數
    category_id = request.args.get("category_id", "").strip()  # 取得分類篩選參數
    status = request.args.get("status", "").strip()  # 取得狀態篩選參數
    page = request.args.get("page", "1")  # 取得頁碼參數(字串)
    page = int(page) if page.isdigit() and int(page) > 0 else 1  # 驗證頁碼為正整數，否則預設第 1 頁

    sort_options = {
        "name-asc": "ac.name ASC", "name-desc": "ac.name DESC",
        "category-asc": "cat.category_name ASC", "category-desc": "cat.category_name DESC",
        "location-asc": "co.name ASC, ci.name ASC", "location-desc": "co.name DESC, ci.name DESC",
        "accommodation_type-asc": "ac.accommodation_type ASC",
        "accommodation_type-desc": "ac.accommodation_type DESC",
        "price_per_night-asc": "ac.price_per_night ASC", "price_per_night-desc": "ac.price_per_night DESC",
        "status-asc": "ac.status ASC", "status-desc": "ac.status DESC",
        "ai_verified_at-asc": "ac.ai_verified_at ASC", "ai_verified_at-desc": "ac.ai_verified_at DESC",
    }
    sort = request.args.get("sort", "").strip()
    if sort not in sort_options:
        sort = ""

    connection = get_db_connection()  # 建立資料庫連線

    if connection is None:  # 如果連線失敗
        flash("資料庫連線失敗", "error")  # 顯示錯誤提示
        return render_template(  # 回傳空清單頁面
            "content_admin/accommodations/list.html",
            accommodations=[], countries=[], cities=[], categories=[], world_continents=WORLD_CONTINENTS,
            keyword=keyword, country_id=country_id, city_id=city_id,
            category_id=category_id, status=status, sort=sort, page=1, total_pages=1, total=0
        )

    cursor = connection.cursor(dictionary=True)  # 建立字典格式游標

    try:  # 開始查詢資料
        conditions = ["ac.deleted_at IS NULL"]  # 建立 SQL WHERE 條件清單，一律排除已軟刪除(在回收桶裡)的住宿
        params = []  # 建立對應的參數清單

        if keyword:  # 如果有輸入關鍵字
            conditions.append("(ac.name LIKE %s OR ac.address LIKE %s)")  # 加入依名稱或地址模糊搜尋的條件
            params.extend([f"%{keyword}%", f"%{keyword}%"])  # 加入對應的兩個參數

        if country_id:  # 如果有篩選國家
            conditions.append("ac.country_id = %s")  # 加入國家條件
            params.append(country_id)  # 加入對應參數

        if city_id:  # 如果有篩選城市
            conditions.append("ac.city_id = %s")  # 加入城市條件
            params.append(city_id)  # 加入對應參數

        if category_id:  # 如果有篩選分類
            conditions.append("ac.category_id = %s")  # 加入分類條件
            params.append(category_id)  # 加入對應參數

        if status:  # 如果有篩選狀態
            conditions.append("ac.status = %s")  # 加入狀態條件
            params.append(status)  # 加入對應參數

        where_clause = ("WHERE " + " AND ".join(conditions)) if conditions else ""  # 把所有條件組成 WHERE 子句

        cursor.execute(  # 查詢符合條件的住宿總筆數(用來算分頁)
            f"SELECT COUNT(*) AS total FROM accommodations ac {where_clause}",
            params
        )
        total = cursor.fetchone()["total"]  # 取出總筆數

        total_pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)  # 計算總頁數(無條件進位，至少 1 頁)
        page = min(page, total_pages)  # 如果頁碼超過總頁數，修正為最後一頁
        offset = (page - 1) * PAGE_SIZE  # 計算 SQL 要跳過的筆數
        order_clause = f"ORDER BY {sort_options[sort]}, ac.accommodation_id DESC" if sort else "ORDER BY ac.accommodation_id DESC"

        cursor.execute(  # 查詢當頁的住宿資料，並關聯分類、國家、城市名稱
            f"""
            SELECT ac.accommodation_id, ac.name, ac.address, ac.accommodation_type,
                   ac.price_per_night, ac.check_in_time, ac.check_out_time,
                   ac.image_path, ac.status, ac.ai_verified_at,
                   cat.category_name, co.name AS country_name, ci.name AS city_name
            FROM accommodations ac
            LEFT JOIN categories cat ON cat.category_id = ac.category_id
            JOIN countries co ON co.country_id = ac.country_id
            JOIN cities ci ON ci.city_id = ac.city_id
            {where_clause}
            {order_clause}
            LIMIT %s OFFSET %s
            """,
            params + [PAGE_SIZE, offset]  # 加上分頁用的 LIMIT、OFFSET 參數
        )
        accommodations = cursor.fetchall()  # 取出當頁住宿清單

        for accommodation in accommodations:  # 「待確認」的住宿通常是 Google 匯入時資料不齊全，直接列出缺什麼，不用自己一筆一筆點進編輯頁找
            if accommodation["status"] == "pending":
                missing = []
                if not accommodation["address"]:
                    missing.append("地址")
                if not accommodation["category_name"]:
                    missing.append("分類")
                accommodation["pending_reason"] = "缺" + "、".join(missing) if missing else None

        options = _load_options(cursor)  # 取得下拉選單需要的國家/城市/分類清單

    finally:  # 不論成功或失敗都要執行
        cursor.close()  # 關閉游標
        connection.close()  # 關閉資料庫連線

    return render_template(  # 渲染住宿列表頁面
        "content_admin/accommodations/list.html",
        accommodations=accommodations,  # 當頁住宿清單
        countries=options["countries"],  # 國家下拉選單資料(含大洲分類)
        cities=options["cities"],  # 城市下拉選單資料
        categories=options["categories"],  # 分類下拉選單資料
        world_continents=options["world_continents"],  # 大洲篩選下拉選單的顯示順序
        keyword=keyword,  # 搜尋關鍵字(回填搜尋框)
        country_id=country_id,  # 國家篩選值(回填下拉選單)
        city_id=city_id,  # 城市篩選值(回填下拉選單)
        category_id=category_id,  # 分類篩選值(回填下拉選單)
        status=status,  # 狀態篩選值(回填下拉選單)
        sort=sort,  # 排序方式(回填下拉選單並保留分頁條件)
        page=page,  # 目前頁碼
        total_pages=total_pages,  # 總頁數
        total=total,  # 符合條件的總筆數
    )


@accommodations_bp.route("/map")  # 設定住宿地圖檢視頁路由
@login_required("content_admin")  # 限制只有內容管理員登入後才能存取
def map_view():  # 定義住宿地圖檢視函式
    connection = get_db_connection()  # 建立資料庫連線

    if connection is None:  # 如果連線失敗
        flash("資料庫連線失敗", "error")  # 顯示錯誤提示
        return render_template("content_admin/accommodations/map.html", accommodations=[], missing_count=0)  # 回傳空地圖頁面

    cursor = connection.cursor(dictionary=True)  # 建立字典格式游標

    try:  # 開始查詢資料
        cursor.execute(  # 查詢所有啟用中、且有經緯度的住宿(沒有座標的無法標在地圖上)
            """
            SELECT ac.accommodation_id, ac.name, ac.address, ac.latitude, ac.longitude,
                   ac.accommodation_type, ac.price_per_night, cat.category_name,
                   co.name AS country_name, ci.name AS city_name
            FROM accommodations ac
            LEFT JOIN categories cat ON cat.category_id = ac.category_id
            JOIN countries co ON co.country_id = ac.country_id
            JOIN cities ci ON ci.city_id = ac.city_id
            WHERE ac.status = 'active' AND ac.deleted_at IS NULL
              AND ac.latitude IS NOT NULL AND ac.longitude IS NOT NULL
            ORDER BY ac.accommodation_id DESC
            """
        )
        accommodations = cursor.fetchall()  # 取出有座標的啟用住宿清單

        for accommodation in accommodations:  # 把經緯度與房價轉成一般數字，才能安全序列化成 JSON 給地圖 JS 使用
            accommodation["latitude"] = float(accommodation["latitude"])
            accommodation["longitude"] = float(accommodation["longitude"])
            accommodation["price_per_night"] = float(accommodation["price_per_night"] or 0)
            accommodation["edit_url"] = url_for("accommodations.edit_accommodation", accommodation_id=accommodation["accommodation_id"])  # 預先組好編輯連結，地圖彈出視窗直接可用

        cursor.execute(  # 查詢啟用中但沒有座標的住宿數量(提示要補上經緯度才能顯示在地圖上)
            "SELECT COUNT(*) AS total FROM accommodations WHERE status = 'active' AND deleted_at IS NULL AND (latitude IS NULL OR longitude IS NULL)"
        )
        missing_count = cursor.fetchone()["total"]  # 取出沒有座標的住宿數量

    finally:  # 不論成功或失敗都要執行
        cursor.close()  # 關閉游標
        connection.close()  # 關閉資料庫連線

    return render_template(  # 渲染地圖檢視頁面
        "content_admin/accommodations/map.html",
        accommodations=accommodations,  # 有座標的住宿清單(給地圖標記使用)
        missing_count=missing_count,  # 沒有座標、無法顯示在地圖上的住宿數量
    )


@accommodations_bp.route("/new", methods=["GET", "POST"])  # 設定新增住宿頁路由
@login_required("content_admin")  # 限制只有內容管理員登入後才能存取
def create_accommodation():  # 定義新增住宿函式
    connection = get_db_connection()  # 建立資料庫連線

    if connection is None:  # 如果連線失敗
        flash("資料庫連線失敗", "error")  # 顯示錯誤提示
        return redirect(url_for("accommodations.list_accommodations"))  # 導回住宿列表頁

    cursor = connection.cursor(dictionary=True)  # 建立字典格式游標

    try:  # 開始處理表單/資料庫操作
        options = _load_options(cursor)  # 先取得下拉選單資料

        if request.method == "POST":  # 如果是表單送出請求
            form, errors = _parse_form(request.form)  # 解析並驗證表單資料

            if not errors:  # 如果基本驗證沒有錯誤，才處理圖片
                try:  # 嘗試儲存圖片(優先用上傳的檔案，沒有檔案才改用圖片網址)
                    image_path = save_uploaded_image(request.files.get("image"), "accommodations")  # 儲存上傳圖片，回傳相對路徑或 None

                    if image_path is None:  # 如果沒有上傳檔案
                        image_path = save_image_from_url(form["image_url"], "accommodations")  # 改嘗試從圖片網址下載

                    if image_path is None and form["google_photo_name"]:  # 如果也沒填圖片網址，改用查詢 Google 時帶回的代表照
                        image_path = save_image_from_url(build_photo_url(form["google_photo_name"]), "accommodations")
                except ValueError as error:  # 如果圖片格式不符合規定、下載失敗等
                    errors.append(str(error))  # 把錯誤訊息加入錯誤清單
                    image_path = None  # 圖片路徑設為 None

            if errors:  # 如果有任何驗證錯誤
                for message in errors:  # 逐一顯示每個錯誤訊息
                    flash(message, "error")
                return render_template(  # 重新顯示新增表單，並保留使用者已輸入的資料
                    "content_admin/accommodations/form.html",
                    mode="create", accommodation=form, **options
                )

            try:  # 嘗試寫入資料庫
                cursor.execute(  # 執行新增住宿的 SQL
                    """
                    INSERT INTO accommodations
                    (category_id, name, country_id, city_id, address, accommodation_type,
                     price_per_night, check_in_time, check_out_time, description,
                     website_url, image_path, status, created_by)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    """,
                    (
                        form["category_id"], form["name"], form["country_id"], form["city_id"],  # 分類、名稱、國家、城市
                        form["address"], form["accommodation_type"], form["price_per_night"],  # 地址、住宿類型、房價
                        form["check_in_time"], form["check_out_time"], form["description"],  # 入住時間、退房時間、描述
                        form["website_url"], image_path, form["status"], session["user_id"]  # 網站、圖片路徑、狀態、建立者
                    )
                )
                log_action(  # 把這次新增動作寫入操作紀錄
                    cursor, "create_accommodation", "accommodation", cursor.lastrowid,
                    f"新增住宿：{form['name']}"
                )
                connection.commit()  # 提交交易，正式寫入資料庫(住宿資料與操作紀錄一起寫入)
                flash("住宿新增成功", "success")  # 顯示成功訊息
            except Exception as error:  # 如果寫入過程發生例外
                connection.rollback()  # 回復交易
                print("新增住宿失敗：", error)  # 在伺服器端印出錯誤內容
                flash("新增住宿失敗", "error")  # 顯示錯誤提示

            return redirect(url_for("accommodations.list_accommodations"))  # 不論成功或失敗，都導回住宿列表頁

        return render_template(  # GET 請求，顯示空白的新增表單
            "content_admin/accommodations/form.html",
            mode="create", accommodation=None, **options
        )

    finally:  # 不論上面流程如何結束都要執行
        cursor.close()  # 關閉游標
        connection.close()  # 關閉資料庫連線


@accommodations_bp.route("/<int:accommodation_id>/edit", methods=["GET", "POST"])  # 設定編輯住宿頁路由，網址帶入住宿 ID
@login_required("content_admin")  # 限制只有內容管理員登入後才能存取
def edit_accommodation(accommodation_id):  # 定義編輯住宿函式
    connection = get_db_connection()  # 建立資料庫連線

    if connection is None:  # 如果連線失敗
        flash("資料庫連線失敗", "error")  # 顯示錯誤提示
        return redirect(url_for("accommodations.list_accommodations"))  # 導回住宿列表頁

    cursor = connection.cursor(dictionary=True)  # 建立字典格式游標

    try:  # 開始處理表單/資料庫操作
        options = _load_options(cursor)  # 取得下拉選單資料

        cursor.execute(  # 依 ID 查詢住宿目前的完整資料(已軟刪除的不能直接編輯)
            "SELECT * FROM accommodations WHERE accommodation_id = %s AND deleted_at IS NULL",
            (accommodation_id,)
        )
        existing = cursor.fetchone()  # 取得查詢結果

        if existing is None:  # 如果查無此住宿(可能已被刪除)
            flash("找不到這筆住宿資料", "error")  # 顯示錯誤提示
            return redirect(url_for("accommodations.list_accommodations"))  # 導回住宿列表頁

        if request.method == "POST":  # 如果是表單送出請求
            form, errors = _parse_form(request.form)  # 解析並驗證表單資料
            image_path = existing["image_path"]  # 預設沿用原本的圖片路徑

            new_file = request.files.get("image")  # 取得使用者這次上傳的檔案
            if new_file and new_file.filename:  # 如果使用者有選擇新圖片檔案
                try:  # 嘗試儲存新圖片
                    uploaded_path = save_uploaded_image(new_file, "accommodations")  # 儲存新圖片，取得新路徑
                    if uploaded_path:  # 如果有成功存到新圖片
                        delete_uploaded_image(existing["image_path"])  # 刪除舊圖片檔案
                        image_path = uploaded_path  # 更新要存進資料庫的圖片路徑
                except ValueError as error:  # 如果新圖片格式不符合規定
                    errors.append(str(error))  # 加入錯誤訊息
            elif form["remove_image"]:  # 如果沒有上傳新圖片，但使用者勾選了「移除目前圖片」
                delete_uploaded_image(existing["image_path"])  # 刪除硬碟上的舊圖片
                image_path = None  # 圖片路徑改為 None
            elif form["image_url"]:  # 如果沒有上傳新圖片、沒勾選移除，但有填圖片網址
                try:  # 嘗試從網址下載新圖片
                    downloaded_path = save_image_from_url(form["image_url"], "accommodations")  # 下載圖片，取得新路徑
                    if downloaded_path:  # 如果有成功下載到新圖片
                        delete_uploaded_image(existing["image_path"])  # 刪除舊圖片檔案
                        image_path = downloaded_path  # 更新要存進資料庫的圖片路徑
                except ValueError as error:  # 如果下載失敗、格式不符合規定
                    errors.append(str(error))  # 加入錯誤訊息
            elif form["google_photo_name"]:  # 如果也沒填圖片網址，改用查詢 Google 時帶回的代表照
                try:
                    downloaded_path = save_image_from_url(build_photo_url(form["google_photo_name"]), "accommodations")
                    if downloaded_path:
                        delete_uploaded_image(existing["image_path"])
                        image_path = downloaded_path
                except ValueError as error:
                    errors.append(str(error))

            if errors:  # 如果有任何驗證錯誤
                for message in errors:  # 逐一顯示每個錯誤訊息
                    flash(message, "error")
                form["accommodation_id"] = accommodation_id  # 把住宿 ID 補回表單資料
                form["image_path"] = image_path  # 把目前圖片路徑補回表單資料
                return render_template(  # 重新顯示編輯表單
                    "content_admin/accommodations/form.html",
                    mode="edit", accommodation=form, **options
                )

            try:  # 嘗試更新資料庫
                cursor.execute(  # 執行更新住宿的 SQL
                    """
                    UPDATE accommodations
                    SET category_id = %s, name = %s, country_id = %s, city_id = %s,
                        address = %s, accommodation_type = %s, price_per_night = %s,
                        check_in_time = %s, check_out_time = %s, description = %s,
                        website_url = %s, image_path = %s, status = %s
                    WHERE accommodation_id = %s
                    """,
                    (
                        form["category_id"], form["name"], form["country_id"], form["city_id"],  # 分類、名稱、國家、城市
                        form["address"], form["accommodation_type"], form["price_per_night"],  # 地址、住宿類型、房價
                        form["check_in_time"], form["check_out_time"], form["description"],  # 入住時間、退房時間、描述
                        form["website_url"], image_path, form["status"], accommodation_id  # 網站、圖片路徑、狀態、WHERE 條件用的住宿 ID
                    )
                )
                log_action(  # 把這次更新動作寫入操作紀錄
                    cursor, "update_accommodation", "accommodation", accommodation_id,
                    f"更新住宿：{form['name']}"
                )
                connection.commit()  # 提交交易，正式更新資料庫(住宿資料與操作紀錄一起寫入)
                flash("住宿資料已更新", "success")  # 顯示成功訊息
            except Exception as error:  # 如果更新過程發生例外
                connection.rollback()  # 回復交易
                print("更新住宿失敗：", error)  # 在伺服器端印出錯誤內容
                flash("更新住宿失敗", "error")  # 顯示錯誤提示

            return redirect(url_for("accommodations.list_accommodations"))  # 不論成功或失敗，都導回住宿列表頁

        return render_template(  # GET 請求，顯示已填好目前資料的編輯表單
            "content_admin/accommodations/form.html",
            mode="edit", accommodation=existing, **options
        )

    finally:  # 不論上面流程如何結束都要執行
        cursor.close()  # 關閉游標
        connection.close()  # 關閉資料庫連線


@accommodations_bp.route("/<int:accommodation_id>/delete", methods=["POST"])  # 設定刪除住宿的路由，網址帶入住宿 ID，只允許 POST
@login_required("content_admin")  # 限制只有內容管理員登入後才能存取
def delete_accommodation(accommodation_id):  # 定義刪除住宿函式
    connection = get_db_connection()  # 建立資料庫連線

    if connection is None:  # 如果連線失敗
        flash("資料庫連線失敗", "error")  # 顯示錯誤提示
        return redirect(url_for("accommodations.list_accommodations"))  # 導回住宿列表頁

    cursor = connection.cursor(dictionary=True)  # 建立字典格式游標

    try:  # 開始執行刪除(軟刪除：只標記刪除時間，資料列與圖片都還在，可從回收桶復原)
        cursor.execute(  # 先查出這筆住宿目前的名稱，等下操作紀錄要用
            "SELECT name FROM accommodations WHERE accommodation_id = %s AND deleted_at IS NULL",
            (accommodation_id,)
        )
        existing = cursor.fetchone()  # 取得查詢結果(可能為 None)

        cursor.execute(  # 標記刪除時間，不真的砍掉資料列
            "UPDATE accommodations SET deleted_at = NOW() WHERE accommodation_id = %s AND deleted_at IS NULL",
            (accommodation_id,)
        )

        if existing:  # 如果原本有查到這筆資料(代表確實刪除了某筆住宿)
            log_action(  # 把這次刪除動作寫入操作紀錄
                cursor, "delete_accommodation", "accommodation", accommodation_id,
                f"刪除住宿：{existing['name']}"
            )

        connection.commit()  # 提交交易，正式標記刪除(住宿資料與操作紀錄一起寫入)

        flash("住宿已移入回收桶，可以隨時復原", "success")  # 顯示成功訊息

    except Exception as error:  # 如果刪除過程發生例外
        connection.rollback()  # 回復交易
        print("刪除住宿失敗：", error)  # 在伺服器端印出錯誤內容
        flash("刪除住宿失敗，請再試一次", "error")  # 顯示錯誤提示

    finally:  # 不論成功或失敗都要執行
        cursor.close()  # 關閉游標
        connection.close()  # 關閉資料庫連線

    return redirect(url_for("accommodations.list_accommodations", **request.args.to_dict()))  # 導回住宿列表頁，並保留原本的搜尋/篩選參數


def _parse_bulk_ids():  # 定義內部函式：從表單取出勾選的住宿 ID 清單，並過濾掉不是數字的髒資料
    raw_ids = request.form.getlist("accommodation_ids")  # 取得所有被勾選的 checkbox 值
    return [raw_id for raw_id in raw_ids if raw_id.isdigit()]  # 只保留看起來是正整數的值


@accommodations_bp.route("/bulk/activate", methods=["POST"])  # 設定批次啟用住宿的路由
@login_required("content_admin")  # 限制只有內容管理員登入後才能存取
def bulk_activate_accommodations():  # 定義批次啟用住宿函式
    ids = _parse_bulk_ids()  # 取得勾選的住宿 ID 清單

    if not ids:  # 如果沒有勾選任何住宿
        flash("請先勾選要啟用的住宿", "error")  # 顯示錯誤提示
        return redirect(url_for("accommodations.list_accommodations"))  # 導回住宿列表頁

    connection = get_db_connection()  # 建立資料庫連線

    if connection is None:  # 如果連線失敗
        flash("資料庫連線失敗", "error")  # 顯示錯誤提示
        return redirect(url_for("accommodations.list_accommodations"))  # 導回住宿列表頁

    cursor = connection.cursor()  # 建立一般游標

    try:  # 嘗試批次更新
        placeholders = ",".join(["%s"] * len(ids))  # 組成跟 ID 數量一樣多的 %s 佔位符
        cursor.execute(  # 執行批次更新狀態的 SQL
            f"UPDATE accommodations SET status = 'active' WHERE accommodation_id IN ({placeholders})",
            tuple(ids)
        )
        updated_count = cursor.rowcount  # 取得實際被更新的筆數

        log_action(  # 把這次批次啟用寫入操作紀錄
            cursor, "bulk_activate_accommodations", "accommodation", None,
            f"批次啟用 {updated_count} 筆住宿"
        )
        connection.commit()  # 提交交易(狀態更新與操作紀錄一起寫入)
        flash(f"已啟用 {updated_count} 筆住宿", "success")  # 顯示成功訊息
    except Exception as error:  # 如果更新過程發生例外
        connection.rollback()  # 回復交易
        print("批次啟用住宿失敗：", error)  # 在伺服器端印出錯誤內容
        flash("批次啟用失敗", "error")  # 顯示錯誤提示
    finally:  # 不論成功或失敗都要執行
        cursor.close()  # 關閉游標
        connection.close()  # 關閉資料庫連線

    return redirect(url_for("accommodations.list_accommodations"))  # 導回住宿列表頁


@accommodations_bp.route("/bulk/delete", methods=["POST"])  # 設定批次刪除住宿的路由
@login_required("content_admin")  # 限制只有內容管理員登入後才能存取
def bulk_delete_accommodations():  # 定義批次刪除住宿函式
    ids = _parse_bulk_ids()  # 取得勾選的住宿 ID 清單

    if not ids:  # 如果沒有勾選任何住宿
        flash("請先勾選要刪除的住宿", "error")  # 顯示錯誤提示
        return redirect(url_for("accommodations.list_accommodations"))  # 導回住宿列表頁

    connection = get_db_connection()  # 建立資料庫連線

    if connection is None:  # 如果連線失敗
        flash("資料庫連線失敗", "error")  # 顯示錯誤提示
        return redirect(url_for("accommodations.list_accommodations"))  # 導回住宿列表頁

    cursor = connection.cursor(dictionary=True)  # 建立字典格式游標

    try:  # 嘗試批次刪除(軟刪除：只標記刪除時間，資料列與圖片都還在，可從回收桶復原)
        placeholders = ",".join(["%s"] * len(ids))  # 組成跟 ID 數量一樣多的 %s 佔位符

        cursor.execute(  # 執行批次軟刪除的 SQL
            f"UPDATE accommodations SET deleted_at = NOW() WHERE accommodation_id IN ({placeholders}) AND deleted_at IS NULL",
            tuple(ids)
        )
        deleted_count = cursor.rowcount  # 取得實際被刪除的筆數

        log_action(  # 把這次批次刪除寫入操作紀錄
            cursor, "bulk_delete_accommodations", "accommodation", None,
            f"批次刪除 {deleted_count} 筆住宿"
        )
        connection.commit()  # 提交交易(刪除與操作紀錄一起寫入)

        flash(f"已將 {deleted_count} 筆住宿移入回收桶", "success")  # 顯示成功訊息
    except Exception as error:  # 如果刪除過程發生例外
        connection.rollback()  # 回復交易
        print("批次刪除住宿失敗：", error)  # 在伺服器端印出錯誤內容
        flash("批次刪除失敗，請再試一次", "error")  # 顯示錯誤提示
    finally:  # 不論成功或失敗都要執行
        cursor.close()  # 關閉游標
        connection.close()  # 關閉資料庫連線

    return redirect(url_for("accommodations.list_accommodations"))  # 導回住宿列表頁


@accommodations_bp.route("/trash")  # 設定住宿回收桶頁路由
@login_required("content_admin")  # 限制只有內容管理員登入後才能存取
def list_trash():  # 定義住宿回收桶函式
    connection = get_db_connection()  # 建立資料庫連線

    if connection is None:  # 如果連線失敗
        flash("資料庫連線失敗", "error")  # 顯示錯誤提示
        return render_template("content_admin/accommodations/trash.html", accommodations=[])  # 回傳空回收桶頁面

    cursor = connection.cursor(dictionary=True)  # 建立字典格式游標

    try:  # 開始查詢資料
        cursor.execute(  # 查詢所有已軟刪除的住宿，關聯分類、國家、城市名稱
            """
            SELECT ac.accommodation_id, ac.name, ac.deleted_at, ac.image_path,
                   cat.category_name, co.name AS country_name, ci.name AS city_name
            FROM accommodations ac
            LEFT JOIN categories cat ON cat.category_id = ac.category_id
            JOIN countries co ON co.country_id = ac.country_id
            JOIN cities ci ON ci.city_id = ac.city_id
            WHERE ac.deleted_at IS NOT NULL
            ORDER BY ac.deleted_at DESC
            """
        )
        accommodations = cursor.fetchall()  # 取出回收桶裡的住宿清單
    finally:  # 不論成功或失敗都要執行
        cursor.close()  # 關閉游標
        connection.close()  # 關閉資料庫連線

    return render_template(  # 渲染回收桶頁面
        "content_admin/accommodations/trash.html",
        accommodations=accommodations,  # 回收桶裡的住宿清單
    )


@accommodations_bp.route("/<int:accommodation_id>/restore", methods=["POST"])  # 設定從回收桶復原住宿的路由
@login_required("content_admin")  # 限制只有內容管理員登入後才能存取
def restore_accommodation(accommodation_id):  # 定義復原住宿函式
    connection = get_db_connection()  # 建立資料庫連線

    if connection is None:  # 如果連線失敗
        flash("資料庫連線失敗", "error")  # 顯示錯誤提示
        return redirect(url_for("accommodations.list_trash"))  # 導回回收桶頁面

    cursor = connection.cursor(dictionary=True)  # 建立字典格式游標

    try:  # 開始執行復原
        cursor.execute("SELECT name FROM accommodations WHERE accommodation_id = %s AND deleted_at IS NOT NULL", (accommodation_id,))  # 查出這筆住宿的名稱(要在回收桶裡才能復原)
        existing = cursor.fetchone()  # 取得查詢結果

        if not existing:  # 如果找不到(不在回收桶裡)
            flash("找不到這筆住宿資料", "error")  # 顯示錯誤提示
        else:
            cursor.execute("UPDATE accommodations SET deleted_at = NULL WHERE accommodation_id = %s", (accommodation_id,))  # 清空刪除時間，等於復原
            log_action(  # 把這次復原動作寫入操作紀錄
                cursor, "restore_accommodation", "accommodation", accommodation_id,
                f"從回收桶復原住宿：{existing['name']}"
            )
            connection.commit()  # 提交交易
            flash("住宿已復原", "success")  # 顯示成功訊息
    except Exception as error:  # 如果復原過程發生例外
        connection.rollback()  # 回復交易
        print("復原住宿失敗：", error)  # 在伺服器端印出錯誤內容
        flash("復原失敗，請再試一次", "error")  # 顯示錯誤提示
    finally:  # 不論成功或失敗都要執行
        cursor.close()  # 關閉游標
        connection.close()  # 關閉資料庫連線

    return redirect(url_for("accommodations.list_trash"))  # 導回回收桶頁面


@accommodations_bp.route("/<int:accommodation_id>/permanent-delete", methods=["POST"])  # 設定從回收桶永久刪除住宿的路由
@login_required("content_admin")  # 限制只有內容管理員登入後才能存取
def permanently_delete_accommodation(accommodation_id):  # 定義永久刪除住宿函式
    connection = get_db_connection()  # 建立資料庫連線

    if connection is None:  # 如果連線失敗
        flash("資料庫連線失敗", "error")  # 顯示錯誤提示
        return redirect(url_for("accommodations.list_trash"))  # 導回回收桶頁面

    cursor = connection.cursor(dictionary=True)  # 建立字典格式游標

    try:  # 開始執行永久刪除
        cursor.execute(  # 先查出這筆住宿目前的名稱與圖片路徑(必須在回收桶裡才能永久刪除)
            "SELECT name, image_path FROM accommodations WHERE accommodation_id = %s AND deleted_at IS NOT NULL",
            (accommodation_id,)
        )
        existing = cursor.fetchone()  # 取得查詢結果(可能為 None)

        if not existing:  # 如果找不到(不在回收桶裡)
            flash("找不到這筆住宿資料", "error")  # 顯示錯誤提示
        else:
            cursor.execute("DELETE FROM accommodations WHERE accommodation_id = %s", (accommodation_id,))  # 真的從資料庫刪除這筆資料列

            log_action(  # 把這次永久刪除動作寫入操作紀錄
                cursor, "permanent_delete_accommodation", "accommodation", accommodation_id,
                f"永久刪除住宿：{existing['name']}"
            )
            connection.commit()  # 提交交易，正式從資料庫刪除

            delete_uploaded_image(existing["image_path"])  # 一併刪除硬碟上的圖片檔案

            flash("住宿已永久刪除，無法復原", "success")  # 顯示成功訊息
    except Exception as error:  # 如果刪除過程發生例外(例如仍有其他資料參照這筆住宿)
        connection.rollback()  # 回復交易
        print("永久刪除住宿失敗：", error)  # 在伺服器端印出錯誤內容
        flash("永久刪除失敗，請確認沒有其他資料仍在使用此住宿", "error")  # 顯示錯誤提示
    finally:  # 不論成功或失敗都要執行
        cursor.close()  # 關閉游標
        connection.close()  # 關閉資料庫連線

    return redirect(url_for("accommodations.list_trash"))  # 導回回收桶頁面


@accommodations_bp.route("/geocode", methods=["POST"])  # 設定單一住宿查詢 Google 地圖資料的路由(新增/編輯表單上的查詢按鈕用)
@login_required("content_admin")  # 限制只有內容管理員登入後才能存取
def geocode_accommodation():  # 定義查詢函式：不直接存檔，只回傳資料給前端填入表單欄位，由使用者按「儲存」才真的寫進資料庫
    if not is_configured():  # 如果還沒設定 Google Places API 金鑰
        return jsonify(error="尚未設定 Google Places API 金鑰"), 400

    query = request.form.get("query", "").strip()  # 取得前端送來的查詢字串(通常是住宿名稱+地址)
    if not query:  # 如果查詢字串是空的
        return jsonify(error="請先輸入住宿名稱"), 400

    try:
        place = search_place(query)  # 呼叫 Google Places API 搜尋地點
    except PlacesApiError as error:  # 如果 API 呼叫失敗(金鑰錯誤、額度用完等)
        return jsonify(error=str(error)), 502

    if not place:  # 如果查無結果
        return jsonify(error="找不到符合的地點，請確認名稱或地址是否正確"), 404

    fields = extract_place_fields(place)  # 把 Google 回傳的資料整理成我們需要的欄位

    connection = get_db_connection()  # 建立資料庫連線，準備把國家/城市名稱轉成 ID(找不到就自動新增)
    if connection is None:
        return jsonify(error="資料庫連線失敗"), 503
    cursor = connection.cursor()  # get_or_create_country/city 是用位置索引(row[0])取值，要用非字典格式的 cursor
    country_id = city_id = None
    try:
        if fields["country_name"]:  # 如果 Google 有回傳國家名稱
            country_id = get_or_create_country(cursor, fields["country_name"])  # 找不到就自動新增這個國家
            if fields["city_name"]:  # 如果 Google 有回傳城市名稱
                city_id = get_or_create_city(cursor, country_id, fields["city_name"])  # 找不到就自動新增這個城市
        connection.commit()  # 新增國家/城市也要 commit，不然查詢結果不會存住
    finally:
        cursor.close()
        connection.close()

    return jsonify(  # 回傳整理好的資料給前端，由 JS 填入表單欄位(住宿沒有 opening_hours 欄位，入住/退房時間跟 Google 的營業時間文字格式不同，不自動帶；
        # photo_name 只是 Google 的照片資源代稱、不含金鑰，真正的下載網址等實際存檔時才在後端組出來，避免把 API 金鑰外洩到瀏覽器)
        address=fields["address"],
        website_url=fields["website_url"],
        description=fields["description"],
        country_id=country_id,
        country_name=fields["country_name"],
        city_id=city_id,
        city_name=fields["city_name"],
        photo_name=fields["photo_name"],
    )


@accommodations_bp.route("/import/google", methods=["GET", "POST"])  # 設定用 Google 地圖批次匯入住宿的路由(貼地點名稱清單；查到的候選一樣會先進預覽確認，跟依關鍵字搜尋共用同一套審核畫面，不會直接寫入資料庫)
@login_required("content_admin")  # 限制只有內容管理員登入後才能存取
def import_from_google():  # 定義 Google 地圖批次匯入住宿函式：輸入是一行一個精確名稱，跟「依關鍵字搜尋」只是候選來源不同，後面審核流程共用
    if request.method == "GET":  # 如果是進頁面(還沒送出地點清單)
        return render_template(  # 顯示上傳表單頁面，並告知目前 API 金鑰是否已設定
            "content_admin/accommodations/import_google.html",
            api_configured=is_configured()
        )

    if not is_configured():  # 如果還沒設定 Google Places API 金鑰
        flash("尚未設定 Google Places API 金鑰，請先在專案的 .env 檔案設定 GOOGLE_MAPS_API_KEY", "error")  # 顯示錯誤提示
        return redirect(url_for("accommodations.import_from_google"))  # 導回匯入頁面

    raw_text = request.form.get("place_names", "")  # 取得使用者輸入的地點名稱清單(一行一個)
    queries = [line.strip() for line in raw_text.splitlines() if line.strip()]  # 拆成一行一行，並去掉空白列

    if not queries:  # 如果沒有輸入任何地點名稱
        flash("請至少輸入一個地點名稱", "error")  # 顯示錯誤提示
        return redirect(url_for("accommodations.import_from_google"))  # 導回匯入頁面

    if len(queries) > MAX_GOOGLE_IMPORT_ROWS:  # 如果一次輸入的地點數量超過上限
        flash(f"一次最多只能匯入 {MAX_GOOGLE_IMPORT_ROWS} 筆，請分批處理", "error")  # 顯示錯誤提示
        return redirect(url_for("accommodations.import_from_google"))  # 導回匯入頁面

    candidates = []  # 逐一查詢每個名稱，查到的地點整理成跟「依關鍵字搜尋」一樣的候選格式
    not_found = []  # 記錄查無結果的名稱，查完一次性提示，不中斷其他筆
    for query in queries:  # 每一行各自呼叫一次單筆查詢(跟關鍵字搜尋一次拿多筆候選不同)
        try:
            place = search_place(query)  # 用文字搜尋這個名稱，取相關性最高的第一筆
        except PlacesApiError as error:  # 如果呼叫 Google Places API 時發生錯誤(例如金鑰無效、超過用量)
            flash(f"Google API 錯誤：{error}", "error")
            return redirect(url_for("accommodations.import_from_google"))
        if place is None:  # 如果 Google 地圖上找不到符合的地點
            not_found.append(query)
            continue
        fields = extract_place_fields(place)  # 把 Google 回傳的資料整理成我們需要的欄位
        fields["name"] = fields["name"] or query  # 取得地點名稱，找不到就用原本輸入的查詢字串
        candidates.append(fields)

    if not_found:  # 如果有名稱查無結果，提示使用者但不影響其他查到的候選
        flash(f"以下 {len(not_found)} 個名稱 Google 地圖查無結果，已略過：{'、'.join(not_found)}", "error")

    if not candidates:  # 如果一筆候選都沒查到
        flash("沒有任何地點可以匯入，請確認名稱是否正確", "error")
        return redirect(url_for("accommodations.import_from_google"))

    connection = get_db_connection()  # 開一個連線取我們系統現有的分類清單，讓預覽頁可以直接選用
    categories = []
    existing_names = set()
    if connection is not None:
        cursor = connection.cursor(dictionary=True)
        try:
            categories = get_categories(cursor, "accommodation")
            cursor.execute("SELECT name FROM accommodations WHERE deleted_at IS NULL")  # 查出系統現有住宿名稱，等一下標記候選地點是否已經匯入過
            existing_names = {row["name"].strip().lower() for row in cursor.fetchall() if row["name"]}
        finally:
            cursor.close()
            connection.close()

    category_lookup = {cat["category_name"].strip().lower(): cat["category_id"] for cat in categories}
    for candidate in candidates:  # 嘗試用 Google 判斷的類型文字去比對我們現有的分類，比對到就先幫忙選起來
        guess_name = (candidate.get("category_name") or "").strip().lower()
        candidate["suggested_category_id"] = category_lookup.get(guess_name)
        candidate["already_imported"] = bool(candidate.get("name")) and candidate["name"].strip().lower() in existing_names  # 名稱跟系統現有住宿完全相同就標記已匯入過，避免重複匯入

    return render_template(  # 跟「依關鍵字搜尋匯入」共用同一套預覽確認畫面與確認匯入路由，審核規則完全一致，不再直接寫入資料庫
        "content_admin/accommodations/import_google_search_preview.html",
        keyword=f"貼上的 {len(queries)} 個地點名稱", candidates=list(enumerate(candidates)), categories=categories,
    )


@accommodations_bp.route("/import/google-search", methods=["GET", "POST"])  # 設定「依關鍵字搜尋多筆地點、批次匯入」的路由(第一步：搜尋並列出候選清單)
@login_required("content_admin")
def search_import_accommodations():  # 定義搜尋函式：輸入一個或多個泛用關鍵字(每行一個，例如「大安區 飯店」「信義區 飯店」)，每個關鍵字各自搜尋一次，結果合併去重後一次拿回一批候選地點
    if request.method == "GET":
        return render_template(
            "content_admin/accommodations/import_google_search.html",
            api_configured=is_configured(), max_results=MAX_SEARCH_RESULTS, max_keywords=MAX_GOOGLE_IMPORT_ROWS
        )

    if not is_configured():
        flash("尚未設定 Google Places API 金鑰，請先在專案的 .env 檔案設定 GOOGLE_MAPS_API_KEY", "error")
        return redirect(url_for("accommodations.search_import_accommodations"))

    raw_keywords = request.form.get("keyword", "")  # 取得使用者輸入的關鍵字清單(一行一個，例如「大安區 飯店」)
    keywords = [line.strip() for line in raw_keywords.splitlines() if line.strip()]  # 拆成一行一行，並去掉空白列
    if not keywords:
        flash("請至少輸入一個搜尋關鍵字", "error")
        return redirect(url_for("accommodations.search_import_accommodations"))

    if len(keywords) > MAX_GOOGLE_IMPORT_ROWS:  # 如果一次輸入的關鍵字數量超過上限
        flash(f"一次最多只能輸入 {MAX_GOOGLE_IMPORT_ROWS} 個關鍵字，請分批處理", "error")
        return redirect(url_for("accommodations.search_import_accommodations"))

    max_results = request.form.get("max_results", "20").strip()
    max_results = int(max_results) if max_results.isdigit() else 20
    max_results = max(1, min(max_results, MAX_SEARCH_RESULTS))

    candidates = []  # 所有關鍵字搜尋結果合併後的候選清單
    seen_names = set()  # 這次搜尋範圍內已經出現過的名稱，避免不同關鍵字查到同一個地點時重複列出兩次
    empty_keywords = []  # 記錄查無結果的關鍵字，查完一次性提示，不中斷其他關鍵字
    for keyword in keywords:  # 每個關鍵字各自呼叫一次多筆搜尋，結果全部合併
        try:
            places = search_places(keyword, max_results)
        except PlacesApiError as error:
            flash(f"Google API 錯誤（關鍵字「{keyword}」）：{error}", "error")
            return redirect(url_for("accommodations.search_import_accommodations"))

        if not places:
            empty_keywords.append(keyword)
            continue

        for place in places:  # 把每一筆 Google 資料整理成我們需要的欄位，並過濾掉跟先前關鍵字重複的地點
            fields = extract_place_fields(place)
            name_key = (fields.get("name") or "").strip().lower()
            if name_key and name_key in seen_names:
                continue
            if name_key:
                seen_names.add(name_key)
            candidates.append(fields)

    if empty_keywords:
        flash(f"以下 {len(empty_keywords)} 個關鍵字查無符合的地點，已略過：{'、'.join(empty_keywords)}", "error")

    if not candidates:
        flash("Google 地圖查無符合這些關鍵字的地點，請換個關鍵字再試一次", "error")
        return redirect(url_for("accommodations.search_import_accommodations"))

    connection = get_db_connection()  # 開一個連線取我們系統現有的分類清單，讓預覽頁可以直接選用
    categories = []
    existing_names = set()
    if connection is not None:
        cursor = connection.cursor(dictionary=True)
        try:
            categories = get_categories(cursor, "accommodation")
            cursor.execute("SELECT name FROM accommodations WHERE deleted_at IS NULL")  # 查出系統現有住宿名稱，等一下標記候選地點是否已經匯入過
            existing_names = {row["name"].strip().lower() for row in cursor.fetchall() if row["name"]}
        finally:
            cursor.close()
            connection.close()

    category_lookup = {cat["category_name"].strip().lower(): cat["category_id"] for cat in categories}
    for candidate in candidates:  # 嘗試用 Google 判斷的類型文字去比對我們現有的分類，比對到就先幫忙選起來
        guess_name = (candidate.get("category_name") or "").strip().lower()
        candidate["suggested_category_id"] = category_lookup.get(guess_name)
        candidate["already_imported"] = bool(candidate.get("name")) and candidate["name"].strip().lower() in existing_names  # 名稱跟系統現有住宿完全相同就標記已匯入過，避免重複匯入

    return render_template(
        "content_admin/accommodations/import_google_search_preview.html",
        keyword=f"{len(keywords)} 個關鍵字搜尋結果（共 {len(candidates)} 筆）", candidates=list(enumerate(candidates)), categories=categories,
    )


@accommodations_bp.route("/import/google-search/confirm", methods=["POST"])  # 設定「依關鍵字搜尋」第二步：確認要匯入哪幾筆候選地點
@login_required("content_admin")
def confirm_search_import_accommodations():  # 定義確認匯入函式：把預覽頁勾選的候選地點，正式寫進資料庫
    selected_indices = request.form.getlist("selected")
    if not selected_indices:
        flash("請至少勾選一筆要匯入的地點", "error")
        return redirect(url_for("accommodations.search_import_accommodations"))

    connection = get_db_connection()
    if connection is None:
        flash("資料庫連線失敗", "error")
        return redirect(url_for("accommodations.search_import_accommodations"))

    cursor = connection.cursor()
    results = []
    success_count = 0

    try:
        for row_number, index in enumerate(selected_indices, start=1):
            try:
                name = request.form.get(f"name_{index}", "").strip()
                country_name = request.form.get(f"country_name_{index}", "").strip()
                city_name = request.form.get(f"city_name_{index}", "").strip()
                category_name = request.form.get(f"category_name_{index}", "").strip() or None  # Google 判斷的類型文字；比對不到既有分類時會拿這個文字自動新增一筆分類

                if not country_name or not city_name:
                    results.append((row_number, name or f"第 {index} 筆", False, "無法從 Google 資料判斷國家或城市，請改用手動新增"))
                    continue

                address = request.form.get(f"address_{index}", "").strip() or None
                website_url = request.form.get(f"website_url_{index}", "").strip() or None
                description_raw = request.form.get(f"description_{index}", "").strip() or None
                latitude_raw = request.form.get(f"latitude_{index}", "").strip()
                longitude_raw = request.form.get(f"longitude_{index}", "").strip()
                latitude = float(latitude_raw) if latitude_raw else None
                longitude = float(longitude_raw) if longitude_raw else None
                accommodation_type = category_name

                category_id_raw = request.form.get(f"category_id_{index}", "").strip()  # 預覽頁下拉選單選的是我們系統既有的分類 ID
                category_id = int(category_id_raw) if category_id_raw.isdigit() else None
                if category_id is None:  # 下拉選單沒選到既有分類
                    if category_name:  # Google 有給分類文字(只是跟系統現有分類比對不到)，直接用這個文字自動新增一筆分類
                        category_id = get_or_create_category(cursor, "accommodation", category_name)
                    else:  # Google 連分類文字都沒提供(小地點常見)，保底歸到「其他」，避免卡在待確認
                        category_id = get_or_create_category(cursor, "accommodation", "其他")

                country_id = get_or_create_country(cursor, country_name)
                city_id = get_or_create_city(cursor, country_id, city_name)

                description = description_raw or build_place_description(
                    name, category_name, country_name, city_name
                )

                photo_note = ""  # 照片下載結果附註，預設沒有特別訊息
                image_path = None
                photo_name = request.form.get(f"photo_name_{index}", "").strip() or None  # 這間住宿的 Google 代表照資源名稱(沒有就是 None)
                want_photo = request.form.get(f"import_photo_{index}") == "on"  # 預覽頁有沒有勾選「同時匯入照片」
                if photo_name and want_photo:
                    try:
                        image_path = save_image_from_url(build_photo_url(photo_name), "accommodations")  # 呼叫 Place Photo 端點換成真正圖片網址後下載存檔
                    except ValueError as photo_error:  # 下載失敗不影響整筆住宿匯入，只是沒有照片
                        photo_note = f"，照片下載失敗：{photo_error}"
                elif photo_name and not want_photo:
                    photo_note = "，未勾選匯入照片"

                is_data_complete = bool(address and category_id)  # 房價、入住退房時間 Google 不會提供，不列入完整度判斷
                status = "active" if is_data_complete else "pending"

                cursor.execute(  # 價格、入住/退房時間 Google 不提供，維持預設值，需要人工補上
                    """
                    INSERT INTO accommodations
                    (category_id, name, country_id, city_id, address, latitude, longitude, accommodation_type,
                     description, website_url, image_path, status, created_by)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    """,
                    (
                        category_id, name, country_id, city_id, address, latitude, longitude, accommodation_type,
                        description, website_url, image_path, status, session["user_id"]
                    )
                )
                success_count += 1
                category_note = f"，類型：{category_name}" if category_name else ""
                status_note = "已直接啟用" if is_data_complete else "狀態為「待確認」，請人工複核後改為啟用"
                results.append((row_number, name, True, f"已從 Google 地圖匯入，{status_note}{category_note}{photo_note}；房價、入住退房時間請自行補上"))

            except Exception as error:
                results.append((row_number, request.form.get(f"name_{index}", f"第 {index} 筆"), False, str(error)))

        log_action(
            cursor, "import_accommodations_google_search", "accommodation", None,
            f"依關鍵字搜尋匯入住宿，成功 {success_count} 筆，失敗 {len(results) - success_count} 筆"
        )
        connection.commit()
    finally:
        cursor.close()
        connection.close()

    return render_template(
        "content_admin/accommodations/import_google_result.html",
        results=results, success_count=success_count, fail_count=len(results) - success_count,
    )


@accommodations_bp.route("/bulk-upload-images", methods=["GET", "POST"])  # 設定批次上傳圖片的路由：一次選多張照片，依檔名自動比對要更新哪一筆住宿的圖片
@login_required("content_admin")  # 限制只有內容管理員登入後才能存取
def bulk_upload_images():  # 定義批次上傳圖片函式：不用一筆一筆進編輯頁上傳，適合同學那邊已經有一批照片檔案、檔名就是住宿名稱的情境
    if request.method == "GET":  # 如果是進頁面(還沒選擇檔案)
        return render_template("content_admin/accommodations/bulk_upload_images.html")

    files = [f for f in request.files.getlist("images") if f and f.filename]  # 取得這次選擇的所有圖片檔案，過濾掉空的欄位
    if not files:  # 如果一張都沒選
        flash("請至少選擇一張圖片", "error")
        return redirect(url_for("accommodations.bulk_upload_images"))

    connection = get_db_connection()
    if connection is None:
        flash("資料庫連線失敗", "error")
        return redirect(url_for("accommodations.bulk_upload_images"))

    cursor = connection.cursor(dictionary=True)
    results = []  # 每一張照片的比對/上傳結果，格式跟其他匯入功能一致：(編號, 檔名, 是否成功, 說明)
    success_count = 0
    new_image_paths = []
    old_image_paths = []

    try:
        cursor.execute("SELECT accommodation_id, name, image_path FROM accommodations WHERE deleted_at IS NULL")
        candidates = cursor.fetchall()  # 先一次把現有住宿名稱都抓出來，在 Python 裡比對，不用每張照片各查一次資料庫

        for row_number, file in enumerate(files, start=1):
            original_name = file.filename
            stem = os.path.splitext(original_name)[0].strip().lower()  # 去掉副檔名、轉小寫，準備拿來跟住宿名稱比對

            matches = [c for c in candidates if c["name"] and c["name"].strip().lower() == stem]  # 先試完全相符(檔名跟住宿名稱一字不差，忽略大小寫)
            match_type = "檔名完全相符"

            if not matches:  # 沒有完全相符，改試部分相符(檔名可能多打了日期、編號等)
                matches = [
                    c for c in candidates
                    if c["name"] and (c["name"].strip().lower() in stem or stem in c["name"].strip().lower())
                ]
                match_type = "檔名部分相符"

            if not matches:  # 完全比對不到，列入失敗清單，交給人工處理
                results.append((row_number, original_name, False, "找不到名稱相符的住宿，請確認檔名是否包含住宿名稱，或改到編輯頁手動上傳"))
                continue

            if len(matches) > 1:  # 同時比對到多筆，無法自動判斷要對應哪一筆，避免誤改
                names = "、".join(m["name"] for m in matches[:5])
                results.append((row_number, original_name, False, f"檔名同時符合多筆住宿（{names}⋯），無法自動判斷，請改到編輯頁手動上傳"))
                continue

            target = matches[0]
            try:
                image_path = save_uploaded_image(file, "accommodations")
            except ValueError as error:  # 圖片格式不符合規定、檔案太大等
                results.append((row_number, original_name, False, str(error)))
                continue

            new_image_paths.append(image_path)
            cursor.execute(
                "UPDATE accommodations SET image_path = %s WHERE accommodation_id = %s",
                (image_path, target["accommodation_id"])
            )
            old_image_paths.append(target["image_path"])
            target["image_path"] = image_path  # 同步更新這次比對用的清單，避免後面的照片又比對到同一筆時用到舊路徑
            success_count += 1
            results.append((row_number, original_name, True, f"已比對到「{target['name']}」（{match_type}），圖片已更新"))

        log_action(
            cursor, "bulk_upload_accommodation_images", "accommodation", None,
            f"批次上傳住宿圖片，成功 {success_count} 筆，失敗 {len(results) - success_count} 筆"
        )
        connection.commit()
    except Exception:
        connection.rollback()
        for path in new_image_paths:
            delete_uploaded_image(path)
        raise
    finally:
        cursor.close()
        connection.close()

    for path in old_image_paths:
        if path and path.replace("\\", "/").startswith("uploads/accommodations/"):
            delete_uploaded_image(path)

    return render_template(
        "content_admin/accommodations/bulk_upload_images_result.html",
        results=results, success_count=success_count, fail_count=len(results) - success_count,
    )


IMPORT_HEADER = [  # 定義住宿 CSV 匯入需要的欄位順序，範本下載與匯入解析都用這份清單
    "name", "country", "city", "category", "address", "accommodation_type",
    "price_per_night", "check_in_time", "check_out_time", "description",
    "website_url", "status"
]


@accommodations_bp.route("/import/template.csv")  # 設定下載住宿匯入範本的路由
@login_required("content_admin")  # 限制只有內容管理員登入後才能存取
def download_accommodation_template():  # 定義下載匯入範本函式
    example_row = [  # 準備一列範例資料，讓使用者知道每個欄位該怎麼填
        "台北W飯店", "台灣", "台北市", "飯店", "台北市信義區忠孝東路五段10號",
        "飯店", "8000", "15:00", "12:00", "市中心精品飯店", "https://www.marriott.com",
        "active"
    ]
    return csv_response(  # 組成並回傳 CSV 下載回應
        "accommodations_import_template.csv",  # 下載檔名
        IMPORT_HEADER,  # CSV 表頭
        [example_row]  # CSV 範例資料列
    )


@accommodations_bp.route("/import", methods=["GET", "POST"])  # 設定住宿 CSV 匯入頁路由
@login_required("content_admin")  # 限制只有內容管理員登入後才能存取
def import_accommodations():  # 定義住宿 CSV 匯入函式
    if request.method == "GET":  # 如果是進頁面(還沒上傳檔案)
        return render_template("content_admin/accommodations/import.html")  # 顯示上傳表單頁面

    uploaded_file = request.files.get("csv_file")  # 取得使用者上傳的檔案

    if not uploaded_file or not uploaded_file.filename:  # 如果沒有選擇檔案
        flash("請選擇要匯入的 CSV 檔案", "error")  # 顯示錯誤提示
        return redirect(url_for("accommodations.import_accommodations"))  # 導回匯入頁面

    if not uploaded_file.filename.lower().endswith(".csv"):  # 如果副檔名不是 .csv
        flash("請上傳 CSV 格式的檔案", "error")  # 顯示錯誤提示
        return redirect(url_for("accommodations.import_accommodations"))  # 導回匯入頁面

    try:  # 嘗試把上傳內容解碼成文字
        content = uploaded_file.read().decode("utf-8-sig")  # 讀取檔案內容並用 utf-8-sig 解碼(可自動去除 BOM)
    except UnicodeDecodeError:  # 如果不是合法的 UTF-8 編碼
        flash("檔案編碼有誤，請使用 UTF-8 編碼的 CSV 檔案", "error")  # 顯示錯誤提示
        return redirect(url_for("accommodations.import_accommodations"))  # 導回匯入頁面

    reader = csv.DictReader(io.StringIO(content))  # 用 CSV 讀取器把內容解析成一列一列的字典

    connection = get_db_connection()  # 建立資料庫連線

    if connection is None:  # 如果連線失敗
        flash("資料庫連線失敗", "error")  # 顯示錯誤提示
        return redirect(url_for("accommodations.import_accommodations"))  # 導回匯入頁面

    cursor = connection.cursor()  # 建立一般游標(不需要字典格式，方便搭配 get_or_create 系列函式)
    results = []  # 建立每一列的匯入結果清單，元素為 (列號, 名稱, 是否成功, 說明)
    success_count = 0  # 建立成功筆數計數器

    try:  # 開始逐列處理匯入資料
        for row_number, row in enumerate(reader, start=2):  # 從第 2 列開始編號(第 1 列是表頭)
            name = (row.get("name") or "").strip()  # 取得住宿名稱
            country_name = (row.get("country") or "").strip()  # 取得國家名稱
            city_name = (row.get("city") or "").strip()  # 取得城市名稱

            if not name or not country_name or not city_name:  # 如果名稱、國家、城市任一為空
                results.append((row_number, name or "(無名稱)", False, "名稱、國家、城市為必填欄位"))  # 記錄失敗原因
                continue  # 跳過這一列，繼續處理下一列

            try:  # 嘗試把房價轉成數字
                price_per_night = float(row.get("price_per_night") or 0)  # 沒填就當 0
                if price_per_night < 0:  # 如果是負數
                    price_per_night = 0  # 修正為 0
            except ValueError:  # 如果轉換失敗
                price_per_night = 0  # 修正為 0

            status = (row.get("status") or "active").strip()  # 取得狀態，預設 active
            if status not in STATUS_CHOICES:  # 如果不是合法狀態
                status = "active"  # 修正為預設值

            check_in_time = _parse_time(row.get("check_in_time") or "")  # 取得入住時間，空字串轉成 None
            check_out_time = _parse_time(row.get("check_out_time") or "")  # 取得退房時間，空字串轉成 None

            try:  # 嘗試處理這一列的國家/城市/分類並寫入資料庫
                country_id = get_or_create_country(cursor, country_name)  # 取得(或新增)國家 ID
                city_id = get_or_create_city(cursor, country_id, city_name)  # 取得(或新增)城市 ID
                category_name = (row.get("category") or "").strip()  # 取得分類名稱
                category_id = get_or_create_category(cursor, "accommodation", category_name)  # 取得(或新增)分類 ID

                cursor.execute(  # 執行新增住宿的 SQL
                    """
                    INSERT INTO accommodations
                    (category_id, name, country_id, city_id, address, accommodation_type,
                     price_per_night, check_in_time, check_out_time, description,
                     website_url, status, created_by)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    """,
                    (
                        category_id, name, country_id, city_id,  # 分類、名稱、國家、城市
                        (row.get("address") or "").strip() or None,  # 地址
                        (row.get("accommodation_type") or "").strip() or None,  # 住宿類型
                        price_per_night, check_in_time, check_out_time,  # 房價、入住時間、退房時間
                        (row.get("description") or "").strip() or None,  # 描述
                        (row.get("website_url") or "").strip() or None,  # 官方網站
                        status, session["user_id"]  # 狀態、建立者
                    )
                )
                success_count += 1  # 成功筆數加一
                results.append((row_number, name, True, ""))  # 記錄這一列匯入成功
            except Exception as error:  # 如果這一列處理過程發生例外(不中斷整批匯入)
                results.append((row_number, name, False, str(error)))  # 記錄這一列失敗與原因

        log_action(  # 把這次批次匯入寫入操作紀錄
            cursor, "import_accommodations", "accommodation", None,
            f"CSV 匯入住宿，成功 {success_count} 筆，失敗 {len(results) - success_count} 筆"
        )
        connection.commit()  # 提交交易，正式寫入這次匯入成功的所有住宿與操作紀錄

    finally:  # 不論成功或失敗都要執行
        cursor.close()  # 關閉游標
        connection.close()  # 關閉資料庫連線

    return render_template(  # 渲染匯入結果頁面
        "content_admin/accommodations/import_result.html",
        results=results,  # 每一列的匯入結果
        success_count=success_count,  # 成功筆數
        fail_count=len(results) - success_count,  # 失敗筆數
    )
