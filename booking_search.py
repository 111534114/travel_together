from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import secrets

from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, session, url_for
from auth import login_required
from db import get_db_connection
from utils import format_hm
import tdx_trains

booking_bp = Blueprint('booking', __name__)
TABLES = {'hotel': ('accommodations', 'accommodation_id'), 'flight': ('flights', 'flight_id'), 'train': ('trains', 'train_id')}
ENDPOINTS = {'visitor_hotel_search': 'hotel', 'visitor_flight_search': 'flight', 'visitor_train_search': 'train'}
# 畫面上要顯示搜尋篩選欄、愛心收藏狀態的頁面(多座城市結果頁也要，但它的網址參數不一樣，所以不放進上面會做網址檢查的 ENDPOINTS)
CONTEXT_KINDS = {**ENDPOINTS, 'visitor_multi_city_flight_search': 'flight', 'visitor_flight_return_options': 'flight'}
FARES = {'all': '全部票種', 'regular': '一般票', 'discount': '打折票', 'promotion': '優惠票', 'student': '學生票'}
# 火車票種只放 TDX 查得到真實票價的種類；'all' 顯示全票價
TRAIN_FARES = {'all': '全票', 'concession': '優待票（孩童／敬老／愛心）', 'group': '團體票（高鐵 11 人以上）'}
GROUP_MIN_PAX = 11  # 高鐵團體票最低人數
# 開放訂票期間，超過就不給選(TDX 也查不到更後面的時刻表，會變成顯示資料庫的範例車次，讓使用者誤以為是真的)：
#   高鐵：乘車日前 29 天內(含乘車當日) → 今天 + 28 天
#   台鐵：乘車日前 28 天(四週)起開放   → 今天 + 28 天
# 數字是「今天往後最多幾天」，規定改了只要改這裡(前端日曆的上限也是從這裡算好傳過去)
TRAIN_AHEAD_DAYS = {'thsr': 28, 'tra': 28}
TRAIN_BOOKING_RULES = {'thsr': '高鐵開放乘車日前 29 天內（含當日）訂票', 'tra': '台鐵開放乘車日前 28 天（四週）起訂票'}


def train_rule_max_date(rail):
    """依固定規則算出的最晚日期(不含疏運提前開放)。"""
    return date.today() + timedelta(days=TRAIN_AHEAD_DAYS[rail])


def train_max_date(rail=''):
    """可以查詢的最晚日期。高鐵：固定規則和 TDX 已公布時刻表取比較晚的(春節、連假疏運會提前開放)；
    台鐵：TDX 時刻表一次公布約 60 天，比開放訂票早很多，只能用固定規則。
    rail 沒指定(高鐵＋台鐵一起查)就用兩者中比較早的期限。"""
    if rail == 'thsr':
        published = tdx_trains.thsr_last_train_date()
        rule = train_rule_max_date('thsr')
        return max(rule, published) if published else rule
    if rail == 'tra':
        return train_rule_max_date('tra')
    return min(train_max_date('thsr'), train_max_date('tra'))


@booking_bp.app_template_global()
def train_max_dates():
    """給前端日曆用的 {'thsr': 'YYYY-MM-DD', 'tra': ..., '': ...}。只有用到的頁面才會呼叫(高鐵那份會查 TDX，有快取)。"""
    result = {key: train_max_date(key) for key in ('thsr', 'tra')}
    result[''] = min(result.values())
    return {key: value.isoformat() for key, value in result.items()}


@booking_bp.app_template_global()
def train_early_open(rail, travel_date):
    """這天是否超過一般開放期間、屬於疏運提前開放(只有高鐵會發生)。"""
    try:
        return rail == 'thsr' and date.fromisoformat(travel_date) > train_rule_max_date('thsr')
    except (TypeError, ValueError):
        return False
CABIN_CLASSES = {'all': '全部艙等', '經濟艙': '經濟艙', '豪華經濟艙': '豪華經濟艙', '商務艙': '商務艙', '頭等艙': '頭等艙'}
TRAIN_TYPE_LABELS = {'thsr': '高鐵', 'tra': '台鐵'}
TIME_BANDS = [
    ('dawn', '凌晨 00:00–06:00', '00:00', '06:00'),
    ('morning', '上午 06:00–12:00', '06:00', '12:00'),
    ('afternoon', '下午 12:00–18:00', '12:00', '18:00'),
    ('evening', '晚上 18:00–24:00', '18:00', '24:00'),
]


def validate_search(kind, args):
    fields = {'hotel': [('destination', '目的地'), ('checkin', '入住日期'), ('checkout', '退房日期')],
              'flight': [('from', '出發地'), ('to', '目的地'), ('depart', '去程日期')],
              'train': [('from', '出發站'), ('to', '到達站'), ('date', '去程日期')]}[kind]
    mode = args.get('trip_mode', 'roundtrip' if kind == 'flight' else 'oneway')
    if kind != 'hotel' and mode == 'roundtrip':
        fields = fields + [('return', '回程日期')]
    errors = {key: '請填寫' + label for key, label in fields if not args.get(key, '').strip()}
    if kind != 'hotel' and mode not in ('oneway', 'roundtrip'):
        errors['trip_mode'] = '請選擇單程或來回'
    dates = {}
    for key in ('checkin', 'checkout') if kind == 'hotel' else (('depart', 'return') if kind == 'flight' else ('date', 'return')):
        if kind != 'hotel' and key == 'return' and mode == 'oneway':
            continue
        value = args.get(key, '')
        if value:
            try:
                dates[key] = date.fromisoformat(value)
                if dates[key] < date.today():
                    errors[key] = '日期不能早於今天'
                elif kind == 'train' and dates[key] > train_max_date(args.get('rail', '')):
                    rule = TRAIN_BOOKING_RULES.get(args.get('rail', ''), '高鐵、台鐵尚未開放這天的訂票')
                    errors[key] = f'{rule}，目前最晚只能查到 {train_max_date(args.get("rail", "")):%m/%d}'
                    if args.get('rail') == 'thsr':
                        errors[key] += '（連假疏運提前開放時會自動延長）'
            except ValueError:
                errors[key] = '請填寫有效日期'
    start, end = ('checkin', 'checkout') if kind == 'hotel' else ('depart' if kind == 'flight' else 'date', 'return')
    if start in dates and end in dates and (dates[end] < dates[start] or (kind == 'hotel' and dates[end] == dates[start])):
        errors[end] = '退房日期必須晚於入住' if kind == 'hotel' else '回程不能早於去程'
    if kind != 'hotel' and args.get('from', '').strip() and args.get('from', '').strip() == args.get('to', '').strip():
        errors['to'] = '出發地與目的地不能相同'
    for key in ('min_price', 'max_price'):
        if args.get(key):
            try:
                value = Decimal(args[key])
                if not value.is_finite() or value < 0 or value > 100000000:
                    raise InvalidOperation
            except (InvalidOperation, ValueError):
                errors[key] = '請輸入有效的非負金額'
    if not any(k in errors for k in ('min_price', 'max_price')) and args.get('min_price') and args.get('max_price'):
        if Decimal(args['min_price']) > Decimal(args['max_price']):
            errors['max_price'] = '最高預算不能小於最低預算'
    if kind == 'flight':
        if (args.get('cabin') or 'all') not in CABIN_CLASSES:  # 空字串(沒選艙等)等同「全部艙等」
            errors['cabin'] = '請選擇有效艙等'
    elif args.get('fare', 'all') not in (TRAIN_FARES if kind == 'train' else FARES):
        errors['fare'] = '請選擇有效票種'
    if kind == 'flight' and args.get('stops', '') not in ('', 'direct', 'connecting'):
        errors['stops'] = '請選擇有效的轉機條件'
    count_key = 'guests' if kind == 'hotel' else 'pax'
    max_count = 9 if kind == 'flight' else 99  # Google Flights 一次最多查 9 位乘客
    if args.get(count_key) and (not args[count_key].isdigit() or not 1 <= int(args[count_key]) <= max_count):
        errors[count_key] = f'人數須介於 1 與 {max_count}'
    if kind == 'train' and args.get('fare') == 'group':  # 高鐵團體票限 11 人以上、台鐵沒有團體票價資料
        if args.get('rail') == 'tra':
            errors['fare'] = '台鐵沒有團體票，請選擇其他票種'
        elif not (args.get('pax', '').isdigit() and int(args['pax']) >= GROUP_MIN_PAX):
            errors['fare'] = f'團體票需 {GROUP_MIN_PAX} 人以上，請增加人數或選擇其他票種'
    return errors


@booking_bp.before_app_request
def guard_search():
    kind = ENDPOINTS.get(request.endpoint)
    if not kind or not request.args:
        return None
    errors = validate_search(kind, request.args)
    if not errors:
        return None
    return render_template(kind + '_search.html', search_errors=errors,
                           destination=request.args.get('destination' if kind == 'hotel' else 'to', ''),
                           origin=request.args.get('from', ''), checkin=request.args.get('checkin', ''),
                           checkout=request.args.get('checkout', ''), depart_date=request.args.get('depart', ''),
                           return_date=request.args.get('return', ''), travel_date=request.args.get('date', ''),
                           rail=request.args.get('rail', '') if request.args.get('rail') in TRAIN_TYPE_LABELS else '',
                           rail_label=TRAIN_TYPE_LABELS.get(request.args.get('rail', ''), '高鐵／台鐵'),
                           guests=2, pax=1, nights=None, accommodations=[], outbound_flights=[], return_flights=[], trains=[],
                           price_buckets=[], price_max=None, airline_facets=[], train_type_facets=[], car_class_facets=[], depart_band_options=[],
                           hotels=[], hotel_total=0, rooms=1, party={'adults_per_room': 2, 'ages_per_room': [], 'note': '', 'children': 0, 'rooms': 1},
                           party_label='', hotel_source='db', live_failed=False, using_live_data=True, next_page_token=None,
                           train_groups=[], return_groups=[]), 400


def price_buckets(rows, field, count=4):
    """依照目前搜尋結果的實際價格分布，動態切出幾個價格區間(仿照常見訂票網站的做法，
    不是寫死固定的級距)。結果數量或價格種類太少時切不出有意義的區間，就不提供篩選。"""
    all_prices = sorted(float(r[field]) for r in rows if r.get(field) and r[field] > 0)
    unique_prices = sorted(set(all_prices))
    if len(unique_prices) < count:
        return []

    step = 50 if unique_prices[-1] < 2000 else (100 if unique_prices[-1] < 10000 else 500)
    def nice(value):
        return int(round(value / step) * step)

    n = len(unique_prices)
    edges = sorted({0} | {nice(unique_prices[min(int(i * n / count), n - 1)]) for i in range(1, count)})

    buckets = []
    for i, low in enumerate(edges):
        high = edges[i + 1] if i + 1 < len(edges) else None
        matched = sum(1 for p in all_prices if p >= low and (high is None or p < high))
        if matched:
            buckets.append({'low': low, 'high': high, 'count': matched})
    return buckets


def price_range(rows, field):
    prices = [float(row[field]) for row in rows if row.get(field) and row[field] > 0]
    if not prices:
        return None
    top = max(prices)
    step = 50 if top < 2000 else (100 if top < 10000 else 500)
    return int((top // step + 1) * step)


def value_range(rows, field):
    """算出目前搜尋結果裡，某個數值欄位(例如航程時長、中停時長，單位分鐘)實際的最小值跟最大值，
    給時長篩選滑桿的左右邊界用——滑桿範圍要是這批結果真實的時長區間，不是隨便訂的。
    資料不足 2 筆不同的值就不用篩選(全部航班時長都一樣，篩了也沒意義)。"""
    values = [row[field] for row in rows if row.get(field) is not None]
    if len(set(values)) < 2:
        return None
    return min(values), max(values)


AIRCRAFT_ORDER = ['大型飛機', '中型飛機', '小型飛機']  # 機型篩選的顯示順序


def facet_options(rows, field, labels=None, price_field=None, order=None):
    """算出目前搜尋結果裡，某個欄位(例如航空公司、聯盟、車種)有哪些不同的值可以勾選篩選，
    附帶各自的筆數、顯示用文字；只有 2 種以上的值才有篩選意義，否則回傳空清單(不顯示篩選)。
    有給 price_field 的話，每個選項還會附上這個值底下所有結果的最低價(例如「日本航空」最便宜的那班多少錢)，
    是從目前這批搜尋結果裡實際算出來的真實最低價，不是另外估的。"""
    counts = {}
    min_prices = {}
    for row in rows:
        value = row.get(field)
        if not value:
            continue
        counts[value] = counts.get(value, 0) + 1
        if price_field:
            price = row.get(price_field)
            if price is not None and (value not in min_prices or price < min_prices[value]):
                min_prices[value] = price
    if len(counts) < 2:
        return []
    return sorted(
        (
            {
                'value': value, 'label': (labels or {}).get(value, value), 'count': count,
                'min_price': min_prices.get(value) if price_field else None,
            }
            for value, count in counts.items()
        ),
        # 有給 order 就照指定的順序排(例如機型：大型、中型、小型)，沒列在裡面的排最後；否則依筆數多的在前
        key=(lambda opt: (order.index(opt['value']) if opt['value'] in order else len(order), -opt['count'])) if order else (lambda opt: -opt['count'])
    )


def apply_value_range(rows, field, param_prefix, bounds=None):
    """用 query string 的 {param_prefix}_min / {param_prefix}_max 篩選某個數值欄位(分鐘)在範圍內的資料，
    例如 duration_min/duration_max 篩航程時長、layover_min/layover_max 篩中停時長。
    沒帶這兩個參數就不篩選(顯示全部)。
    bounds 是這批結果真實的 (最小, 最大)：側邊欄的滑桿每次送出表單都會一起送出目前的範圍，就算使用者完全沒動它；
    範圍涵蓋了整個 bounds 就等於沒有限制，不要篩選——不然沒有這個欄位的航班(例如直飛沒有「中停時長」)會被誤殺，
    勾一個「直飛」就變成查無資料。"""
    min_raw = request.args.get(f"{param_prefix}_min")
    max_raw = request.args.get(f"{param_prefix}_max")
    if not min_raw and not max_raw:
        return rows
    try:
        min_val = int(min_raw) if min_raw else None
        max_val = int(max_raw) if max_raw else None
    except ValueError:
        return rows
    if bounds and (min_val is None or min_val <= bounds[0]) and (max_val is None or max_val >= bounds[1]):
        return rows
    result = []
    for row in rows:
        value = row.get(field)
        if value is None:
            continue
        if min_val is not None and value < min_val:
            continue
        if max_val is not None and value > max_val:
            continue
        result.append(row)
    return result


def apply_facets(rows, fields):
    """fields 是 [(資料欄位, 網址參數名稱), ...] 的清單；每個參數用 checkbox 多選，
    使用者有勾選才會篩選，沒勾就不限制。"""
    result = rows
    for field, param in fields:
        selected = request.args.getlist(param)
        if selected:
            result = [row for row in result if row.get(field) in selected]
    return result

def time_band_options(rows, field):
    options = []
    for key, label, start, end in TIME_BANDS:
        count = sum(1 for row in rows if row.get(field) and start <= format_hm(row[field]) < end)
        if count:
            options.append({'value': key, 'label': label, 'count': count})
    return options if len(options) >= 2 else []

def apply_time_band(rows, field):
    selected = request.args.getlist('depart_band')
    if not selected:
        return rows
    bands = [b for b in TIME_BANDS if b[0] in selected]
    def matches(row):
        value = row.get(field)
        if not value:
            return False
        hm = format_hm(value)
        return any(start <= hm < end for _, _, start, end in bands)
    return [row for row in rows if matches(row)]


def filter_prices(rows, field, duration_field=None, stops_field=None, cabin_field=None):
    low = Decimal(request.args.get('min_price') or '0')
    high = Decimal(request.args['max_price']) if request.args.get('max_price') else None
    fare = request.args.get('fare', 'all')
    cabin = request.args.get('cabin') or 'all'  # 網址帶了空的 cabin= 時(例如回程頁)也當作全部艙等，不然所有航班都會被濾掉
    stops_filter = request.args.get('stops', '') if stops_field else ''
    result = []
    for row in rows:
        if cabin_field:
            if cabin != 'all' and row.get(cabin_field) != cabin:
                continue
        elif row.get('fares') is not None:  # 即時火車車次：換成所選票種的真實票價，這班車沒有該票種就不列出
            if fare != 'all':
                if fare not in row['fares']:
                    continue
                row = dict(row, price=row['fares'][fare], fare_label=TRAIN_FARES.get(fare, ''))
        # Existing transport records are standard fares; no discount is inferred.
        elif fare not in ('all', row.get('fare_type', 'regular')):
            continue
        if stops_filter == 'direct' and row.get(stops_field):
            continue
        if stops_filter == 'connecting' and not row.get(stops_field):
            continue
        price = row.get(field)
        known = price is not None and price > 0
        if (low or high is not None) and (not known or price < low or (high is not None and price > high)):
            continue
        result.append(row)
    sort = request.args.get('sort', '')
    if sort == 'featured':
        sort = 'fastest'  # 舊網址的「綜合推薦」現在就是「最快抵達」
    if not sort and stops_field:
        sort = 'fastest'  # 機票沒選排序時預設用「最快抵達」(車票沒有轉機欄位，維持原本順序)
    if sort in ('price_asc', 'price_desc'):
        result.sort(key=lambda r: (not bool(r.get(field)), (r.get(field) or 0) * (-1 if sort == 'price_desc' else 1)))
    elif sort == 'fastest' and duration_field:
        # 最快抵達：依「實際抵達的先後」排——出發時刻加上整趟花的時間(含轉機等待)，越早抵達越前面，
        # 這樣跨日、轉機的航班也比得對(不是單看抵達的時鐘時間)；同一時間抵達的再比價格。
        def _arrival_order(row):
            depart = row.get('departure_minutes')
            if depart is None:
                try:
                    hour, minute = str(row.get('departure_time') or '').split(':')[:2]
                    depart = int(hour) * 60 + int(minute)
                except ValueError:
                    depart = None
            duration = row.get(duration_field)
            if depart is None or duration is None:
                return (1, 0, 0)  # 缺資料的排最後
            return (0, depart + duration, row.get(field) or 0)
        result.sort(key=_arrival_order)
    elif sort in ('depart_earliest', 'depart_latest'):
        # 當日最早/最晚：優先用已經算好的 departure_minutes(即時資料才有)，沒有的話(本地班表)
        # 自己把 "HH:MM" 轉成分鐘數再比較，兩種來源混在同一個排序鍵裡型別才會一致，不會排序到一半噴錯。
        def _depart_minutes(row):
            if row.get('departure_minutes') is not None:
                return row['departure_minutes']
            try:
                hour, minute = str(row.get('departure_time') or '').split(':')
                return int(hour) * 60 + int(minute)
            except ValueError:
                return 24 * 60  # 時間格式不對的(理論上不會發生)排到最後面，不要讓排序整個失敗

        result.sort(key=_depart_minutes, reverse=(sort == 'depart_latest'))
    if stops_field and stops_filter != 'connecting':
        # 機票的原則：不管用哪種排序，直飛的航班一律排在轉機的前面(Python 的排序是穩定的，直飛與轉機各自維持上面排好的順序)
        result.sort(key=lambda r: bool(r.get(stops_field)))
    return result


@booking_bp.app_context_processor
def booking_context():
    session.setdefault('booking_csrf', secrets.token_urlsafe(32))
    saved = set()
    live_saved = set()
    if session.get('role') == 'member' and (request.endpoint in CONTEXT_KINDS or request.endpoint == 'booking.favorites'):
        connection = get_db_connection()
        if connection:
            cursor = connection.cursor()
            try:
                cursor.execute('SELECT kind,target_id FROM booking_favorites WHERE user_id=%s', (session['user_id'],))
                saved = set(cursor.fetchall())
                try:
                    cursor.execute('SELECT kind,item_key FROM booking_live_favorites WHERE user_id=%s', (session['user_id'],))
                    live_saved = set(cursor.fetchall())
                except Exception:
                    live_saved = set()  # 還沒建立 booking_live_favorites 資料表(見 database/migrate_1118_live_favorites.sql)
            finally:
                cursor.close(); connection.close()
    return dict(booking_saved=saved, booking_live_saved=live_saved, booking_csrf=session['booking_csrf'], fare_options=FARES, train_fare_options=TRAIN_FARES, GROUP_MIN_PAX=GROUP_MIN_PAX,
                cabin_options=CABIN_CLASSES, booking_kind=CONTEXT_KINDS.get(request.endpoint))


@booking_bp.route('/member/booking-favorites/<kind>/<int:target_id>', methods=['POST'])
@login_required('member')
def save_favorite(kind, target_id):
    is_fetch = request.headers.get('X-Requested-With') == 'fetch'

    def fail(status, message):
        # 愛心是背景送出(fetch)，回 JSON 讓畫面顯示真正的原因；一般表單送出照舊回錯誤頁
        current_app.logger.warning('收藏失敗(%s) user_id=%s kind=%s id=%s：%s', status, session.get('user_id'), kind, target_id, message)
        if is_fetch:
            return jsonify(error=message), status
        abort(status)

    if kind not in TABLES:
        return fail(404, '收藏類型不正確。')
    if not secrets.compare_digest(request.form.get('csrf', ''), session.get('booking_csrf', '!')):
        return fail(400, '頁面已過期(登入狀態有變動)，請重新整理頁面後再試。')
    action = request.form.get('action')
    if action not in ('save', 'remove'):
        return fail(400, '收藏資料不正確，請重新整理頁面後再試。')
    connection = get_db_connection()
    if connection is None:
        return fail(503, '目前無法連線資料庫，請稍後再試。')
    cursor = connection.cursor()
    try:
        if action == 'save':
            table, key = TABLES[kind]
            extra = ' AND deleted_at IS NULL' if kind == 'hotel' else ''
            # 收藏的即時(TDX)車次存成 status='hidden'(不出現在一般搜尋)，在收藏頁取消後再按一次要能加回來
            status_sql = "status IN ('active','hidden')" if kind == 'train' else "status='active'"
            cursor.execute(f"SELECT {key} FROM {table} WHERE {key}=%s AND {status_sql}" + extra, (target_id,))
            if not cursor.fetchone():
                return fail(404, '這個項目已下架或不存在，無法收藏。')
            cursor.execute('INSERT IGNORE INTO booking_favorites(user_id,kind,target_id) VALUES (%s,%s,%s)', (session['user_id'], kind, target_id))
        else:
            cursor.execute('DELETE FROM booking_favorites WHERE user_id=%s AND kind=%s AND target_id=%s', (session['user_id'], kind, target_id))
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close(); connection.close()
    if request.headers.get('X-Requested-With') == 'fetch':
        return jsonify(ok=True, saved=(action == 'save'))
    target = request.form.get('next', '')
    if not target.startswith(('/visitor/hotels', '/visitor/flights', '/visitor/trains', '/member/booking-favorites')) or '\\' in target or '\r' in target or '\n' in target:
        target = url_for('booking.favorites')
    return redirect(target)


@booking_bp.route('/member/booking-favorites/live', methods=['POST'])
@login_required('member')
def save_live_favorite():
    """收藏即時查詢結果(Google 機票／住宿)：沒有資料庫 id，存一份當下的摘要(標題、說明、參考價格、連結)。"""
    data = request.get_json(silent=True) or {}
    if not secrets.compare_digest(str(data.get('csrf', '')), session.get('booking_csrf', '!')):
        return jsonify(error='頁面已過期，請重新整理後再試。'), 400
    kind, action = data.get('kind'), data.get('action')
    key = str(data.get('key') or '').strip()
    if kind not in ('hotel', 'flight') or action not in ('save', 'remove') or not 1 <= len(key) <= 190:
        return jsonify(error='收藏資料不正確。'), 400
    title = str(data.get('title') or '').strip()[:200]
    subtitle = str(data.get('subtitle') or '').strip()[:300] or None
    link = str(data.get('link') or '').strip()[:1000] or None
    if link and not (link.startswith(('https://', 'http://')) or (link.startswith('/') and not link.startswith('//'))):
        link = None
    try:
        price = Decimal(str(data['price'])) if data.get('price') not in (None, '') else None
        if price is not None and not (price.is_finite() and 0 <= price <= 100000000):
            price = None
    except InvalidOperation:
        price = None
    if action == 'save' and not title:
        return jsonify(error='收藏資料不正確。'), 400
    connection = get_db_connection()
    if connection is None:
        return jsonify(error='目前無法連線資料庫，請稍後再試。'), 503
    cursor = connection.cursor()
    try:
        if action == 'save':
            cursor.execute("""INSERT INTO booking_live_favorites(user_id,kind,item_key,title,subtitle,price,link)
                              VALUES (%s,%s,%s,%s,%s,%s,%s)
                              ON DUPLICATE KEY UPDATE title=VALUES(title), subtitle=VALUES(subtitle), price=VALUES(price), link=VALUES(link)""",
                           (session['user_id'], kind, key, title, subtitle, price, link))
        else:
            cursor.execute('DELETE FROM booking_live_favorites WHERE user_id=%s AND kind=%s AND item_key=%s', (session['user_id'], kind, key))
        connection.commit()
    except Exception as error:
        connection.rollback()
        current_app.logger.exception('即時收藏失敗 user_id=%s', session.get('user_id'))
        if 'booking_live_favorites' in str(error):
            return jsonify(error='收藏資料表還沒建立，請先執行 database/migrate_1118_live_favorites.sql。'), 503
        return jsonify(error='收藏失敗，請稍後再試。'), 500
    finally:
        cursor.close(); connection.close()
    return jsonify(ok=True, saved=(action == 'save'))


LIVE_TRAIN_KEY_SQL = ("SELECT train_id FROM trains WHERE train_type=%s AND train_number=%s AND car_class=%s "
                      "AND origin_station=%s AND destination_station=%s AND TIME_FORMAT(departure_time,'%H:%i')=%s "
                      "ORDER BY status='active' DESC, train_id LIMIT 1")


def _live_train_key(row):
    return (row['train_type'], row['train_number'], row['car_class'], row['origin_station'],
            row['destination_station'], format_hm(row['departure_time']))


def mark_saved_live_trains(rows):
    """即時(TDX)車次沒有資料庫 train_id，收藏時會另存一份到 trains 表；這裡把已收藏的車次對回去，
    讓結果頁的愛心顯示「已收藏」並能取消收藏(row['favorite_id'] = 對應的 train_id)。"""
    live_rows = [row for row in rows if row.get('is_live')]
    if session.get('role') != 'member' or not live_rows:
        return
    connection = get_db_connection()
    if not connection:
        return
    cursor = connection.cursor()
    try:
        cursor.execute("""SELECT t.train_id, t.train_type, t.train_number, t.car_class, t.origin_station,
                                 t.destination_station, TIME_FORMAT(t.departure_time,'%H:%i')
                          FROM booking_favorites f JOIN trains t ON t.train_id=f.target_id
                          WHERE f.user_id=%s AND f.kind='train'""", (session['user_id'],))
        saved = {tuple(record[1:]): record[0] for record in cursor.fetchall()}
    finally:
        cursor.close(); connection.close()
    for row in live_rows:
        row['favorite_id'] = saved.get(_live_train_key(row))


@booking_bp.route('/member/booking-favorites/train/live', methods=['POST'])
@login_required('member')
def save_live_train():
    """收藏即時(TDX)車次：不相信表單送來的票價等資料，而是用站名＋日期重新向 TDX 查一次(有快取)，
    找到同一班車後存一份到 trains 表(status='hidden'，不會出現在一般搜尋結果)，再加入收藏。"""
    if not secrets.compare_digest(request.form.get('csrf', ''), session.get('booking_csrf', '!')):
        abort(400)
    live_id = request.form.get('live_id', '')
    rail = request.form.get('rail', '')
    rows = tdx_trains.search_trains(request.form.get('from', ''), request.form.get('to', ''),
                                    request.form.get('date', '') or None, rail if rail in TRAIN_TYPE_LABELS else None)
    row = next((r for r in rows or [] if r['train_id'] == live_id), None)
    ajax = request.headers.get('X-Requested-With') == 'fetch'
    saved_train_id = None
    if row is None:
        if ajax:
            return jsonify(error='找不到這班車次，可能班表已更新，請重新搜尋後再收藏。'), 404
        flash('找不到這班車次，可能班表已更新，請重新搜尋後再收藏。', 'error')
    else:
        connection = get_db_connection()
        if connection is None:
            abort(503)
        cursor = connection.cursor()
        try:
            key = _live_train_key(row)
            cursor.execute(LIVE_TRAIN_KEY_SQL, key)
            found = cursor.fetchone()
            if found:
                train_id = found[0]
            else:
                cursor.execute("""INSERT INTO trains (train_type, train_number, car_class, origin_station, destination_station,
                                                      departure_time, arrival_time, duration_minutes, price, seats_available, status)
                                  VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,0,'hidden')""",
                               key[:5] + (row['departure_time'], row['arrival_time'], row['duration_minutes'], row['price']))
                train_id = cursor.lastrowid
            cursor.execute('INSERT IGNORE INTO booking_favorites(user_id,kind,target_id) VALUES (%s,%s,%s)',
                           (session['user_id'], 'train', train_id))
            connection.commit()
            saved_train_id = train_id
        except Exception:
            connection.rollback()
            raise
        finally:
            cursor.close(); connection.close()
    if ajax:
        return jsonify(ok=True, saved=True, favorite_id=saved_train_id)
    target = request.form.get('next', '')
    if not target.startswith('/visitor/trains') or any(ch in target for ch in '\\\r\n'):
        target = url_for('booking.favorites')
    return redirect(target)


@booking_bp.route('/member/booking-favorites')
@login_required('member')
def favorites():
    connection = get_db_connection()
    if connection is None:
        abort(503)
    cursor = connection.cursor(dictionary=True)
    groups = {}
    try:
        for kind, (table, key) in TABLES.items():
            cursor.execute(f'SELECT f.target_id, t.* FROM booking_favorites f LEFT JOIN {table} t ON t.{key}=f.target_id WHERE f.user_id=%s AND f.kind=%s ORDER BY f.created_at DESC', (session['user_id'], kind))
            groups[kind] = cursor.fetchall()
        live = {'hotel': [], 'flight': []}
        try:
            cursor.execute('SELECT kind,item_key,title,subtitle,price,link FROM booking_live_favorites WHERE user_id=%s ORDER BY created_at DESC', (session['user_id'],))
            for row in cursor.fetchall():
                live[row['kind']].append(row)
        except Exception:
            pass  # 還沒建立 booking_live_favorites 資料表時，即時收藏區塊就是空的
    finally:
        cursor.close(); connection.close()
    # 收藏沒有記日期，「重新查詢」連結預設帶今天(住宿是今天入住、明天退房)，使用者到結果頁可以再改日期
    today = date.today()
    return render_template('member/booking_favorites.html', groups=groups, live=live, today=today.isoformat(),
                           tomorrow=(today + timedelta(days=1)).isoformat())
