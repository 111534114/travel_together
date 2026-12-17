"""LINE 一對一記帳：確認旅程、付款人與分攤後寫入網站帳本。

短期草稿存於既有 app_settings；確認時鎖住草稿列，避免重送 postback 重複記帳。
"""

from datetime import datetime
from decimal import Decimal, InvalidOperation
import hashlib
import json
import re
import secrets
import time
import unicodedata

from mysql.connector import Error

import currency_rates
from db import get_db_connection
from currency_list import CURRENCY_LIST
import ledger
import line_flex as flex


def _unit_words():
    """記帳時金額後面可以接的「單位詞」→ 幣別代碼：所有幣別的中文名稱(去掉括號裡的符號)，加上大家平常的講法。
    「元」「塊」就是新台幣；「港元」「美元」「日元」這種比較長的一定要先比對，不然會被當成「元」。"""
    words = {}
    for code, label in CURRENCY_LIST:
        words[re.split(r"[（(]", label)[0].strip()] = code
    words.update({
        "元": "TWD", "元整": "TWD", "塊": "TWD", "塊錢": "TWD", "圓": "TWD", "台幣": "TWD", "臺幣": "TWD", "新臺幣": "TWD", "NT": "TWD",
        "日圓": "JPY", "日幣": "JPY", "韓幣": "KRW", "韓圜": "KRW", "韓圓": "KRW", "美金": "USD", "美圓": "USD",
        "港元": "HKD", "澳幣": "AUD", "澳元": "AUD", "新幣": "SGD", "新加坡幣": "SGD", "馬幣": "MYR", "令吉": "MYR",
        "人民币": "CNY", "泰幣": "THB", "紐幣": "NZD", "紐西蘭元": "NZD", "新西蘭幣": "NZD", "加元": "CAD", "瑞郎": "CHF",
        "越南幣": "VND", "歐": "EUR", "英": "GBP",
    })
    words.pop("歐", None)
    words.pop("英", None)  # 單一個字太容易誤判，不收
    return dict(sorted(words.items(), key=lambda item: -len(item[0])))


# 金額前面的幣別符號(NFKC 會把全形的「￥」轉成「¥」)。單獨的「$」維持原本的規則算新台幣；
# 「¥」在台灣多半指日圓，要記人民幣請寫「人民幣」「RMB」或「CNY」。
PREFIX_SYMBOLS = {
    "NT$": "TWD", "$": "TWD", "US$": "USD", "HK$": "HKD", "AU$": "AUD", "A$": "AUD", "SG$": "SGD", "S$": "SGD",
    "NZ$": "NZD", "CA$": "CAD", "C$": "CAD", "CN¥": "CNY", "RMB": "CNY", "€": "EUR", "£": "GBP", "₩": "KRW", "¥": "JPY",
}
_PREFIX_PATTERN = "|".join(re.escape(sym) for sym in sorted(PREFIX_SYMBOLS, key=len, reverse=True))

UNIT_WORDS = _unit_words()
_UNIT_PATTERN = "|".join(re.escape(word) for word in UNIT_WORDS)  # 已依長度由長到短排好

_CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "兩": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_CN_UNITS = {"十": 10, "百": 100, "千": 1000}
_PLAIN_AMOUNT = re.compile(r"[0-9][0-9,]*(?:\.[0-9]{1,2})?")


def parse_amount(text):
    """金額文字 → Decimal，看不懂回傳 None。可以是 1,200、200.5，也可以是 2千、兩千、兩千五、一萬二、1.5萬、一百二十五。
    口語的省略寫法：最後一個數字是前一個單位的下一位(兩千五＝2500、三百五＝350、一萬二＝12000)；中間有「零」就不是省略(一千零五＝1005)。
    單獨的國字數字(例如「二」「二五」)沒有十百千萬，不當成金額，避免把品名裡的字誤認成錢。"""
    text = text.replace(",", "").replace("万", "萬").replace("两", "兩")
    if _PLAIN_AMOUNT.fullmatch(text):
        return Decimal(text)
    if not any(ch in text for ch in "十百千萬"):
        return None
    total = section = Decimal(0)
    number = None
    last_unit, zero_seen, i = None, False, 0
    while i < len(text):
        ch = text[i]
        if ch.isdigit() or ch == ".":
            j = i
            while j < len(text) and (text[j].isdigit() or text[j] == "."):
                j += 1
            try:
                number = Decimal(text[i:j])
            except InvalidOperation:
                return None
            i = j
            continue
        if ch in _CN_DIGITS:
            if ch in "零〇":
                zero_seen = True
            number = Decimal(_CN_DIGITS[ch])
        elif ch in _CN_UNITS:
            section += (number if number is not None else Decimal(1)) * _CN_UNITS[ch]
            last_unit, number = _CN_UNITS[ch], None
        elif ch == "萬":
            total += (section + (number or Decimal(0)) or Decimal(1)) * 10000
            section, number, last_unit, zero_seen = Decimal(0), None, 10000, False
        else:
            return None
        i += 1
    if number is not None:
        if last_unit and not zero_seen and number < 10:
            section += number * last_unit / 10  # 兩千五：5 是「百」位
        else:
            section += number
    return total + section


COMMAND = re.compile(r"^\s*(?:請\s*)?(?:幫我\s*)?記(?:一筆)?帳\s*[:：]?\s*")
AMOUNT_AT_END = re.compile(
    r"(?<![0-9,.\-])(?:(?P<prefix>" + _PREFIX_PATTERN + r"|[A-Za-z]{3})\s*)?"
    r"(?P<amount>[0-9零〇一二兩两三四五六七八九十百千萬万][0-9,.零〇一二兩两三四五六七八九十百千萬万]*)\s*"
    r"(?P<suffix>" + _UNIT_PATTERN + r"|[A-Za-z]{3})?\s*$",
    re.IGNORECASE,
)
POSTBACK = re.compile(r"^lineledger:([0-9a-f]{16}):(trip|payer|split|confirm|cancel)(?::([A-Za-z0-9_-]{1,20}))?$")
PREFIX = "line_ledger_"
EXPIRY_SECONDS = 15 * 60
MAX_CHOICES = 10
USAGE = ("可以輸入「記帳 午餐300」、「記帳 午餐 300 JPY」，也可以說「午餐花了300元」、「晚餐 2000 日圓」、「伴手禮 20 美金」，金額也可以寫「兩千」「2千5」「一萬二」。"
         "接著選旅程、付款人及分攤方式，最後按確認。")


def is_command(text):
    return bool(COMMAND.match(text or "")) or parse_request(text) is not None


def parse_request(text):
    content = unicodedata.normalize("NFKC", text or "").strip()
    command = COMMAND.match(content)
    if command:
        content = content[command.end():].strip()
    match = AMOUNT_AT_END.search(content)
    if not match:
        return None
    name_part = content[:match.start()].strip(" \t:：，,。")
    natural = re.search(r"(?:花了?|花費|付了?|支出)$", name_part)
    if not command and not match.group("suffix") and not natural:
        return None
    name = (name_part[:natural.start()] if natural else name_part).strip(" \t:：，,。")
    if not name or len(name) > 60:
        return None
    amount = parse_amount(match.group("amount"))
    if amount is None:
        return None
    if amount <= 0 or amount > Decimal("99999999"):
        return None
    prefix = (match.group("prefix") or "").upper()
    suffix = (match.group("suffix") or "").upper()
    prefix = PREFIX_SYMBOLS.get(prefix, prefix)
    suffix = UNIT_WORDS.get(match.group("suffix") or "", suffix)  # 中文單位詞換成幣別代碼(英文代碼維持原樣)
    if prefix and suffix and prefix != suffix:
        return None
    currency = prefix or suffix
    if currency and currency not in ledger.CURRENCIES:
        return None
    return name, amount, currency


def _user(cursor, line_sub):
    cursor.execute("SELECT user_id FROM users WHERE line_sub=%s AND status='active' LIMIT 1", (line_sub,))
    return cursor.fetchone()


def _trip(cursor, user_id, trip_id):
    cursor.execute(
        """SELECT t.trip_id,t.trip_name,t.currency,t.start_date,t.end_date FROM trips t
           JOIN trip_members tm ON tm.trip_id=t.trip_id AND tm.user_id=%s AND tm.join_status='accepted'
           WHERE t.trip_id=%s AND t.deleted_at IS NULL AND t.status<>'cancelled'""",
        (user_id, trip_id),
    )
    return cursor.fetchone()


def _members(cursor, trip_id):
    cursor.execute(
        """SELECT tm.user_id,COALESCE(NULLIF(u.nickname,''),u.full_name) AS name FROM trip_members tm
           JOIN users u ON u.user_id=tm.user_id
           WHERE tm.trip_id=%s AND tm.join_status='accepted' ORDER BY tm.created_at,tm.user_id""",
        (trip_id,),
    )
    return cursor.fetchall()


def _data(token, action, value=None):
    return f"lineledger:{token}:{action}" + (f":{value}" if value is not None else "")


def _button(label, token, action, value=None):
    return {
        "type": "button", "style": "secondary", "height": "sm",
        "action": {"type": "postback", "label": label[:20], "data": _data(token, action, value),
                   "displayText": label[:300]},
    }


def _amount(amount):
    return f"{Decimal(amount):,.2f}".rstrip("0").rstrip(".")


def _members_fingerprint(members):
    ids = ",".join(str(member["user_id"]) for member in sorted(members, key=lambda member: member["user_id"]))
    return hashlib.sha256(ids.encode("ascii")).hexdigest()[:12]


def _trip_choices(token, name, amount, currency, trips):
    bubbles = []
    for trip in trips[:MAX_CHOICES]:
        body = [flex.info_row("帳目", name), flex.info_row("金額", f"{currency or trip['currency']} {_amount(amount)}"),
                flex.info_row("日期", f"{trip['start_date']}～{trip['end_date']}")]
        bubbles.append(flex.bubble(flex.header("記帳：選擇旅程", trip["trip_name"]), body,
                                   [_button("選這趟旅程", token, "trip", trip["trip_id"])], size="kilo"))
    result = flex.flex_message("選擇要記帳的旅程", bubbles[0] if len(bubbles) == 1 else flex.carousel(bubbles))
    return ["只顯示最近 10 趟旅程；其他旅程請到網站記帳。", result] if len(trips) > MAX_CHOICES else result


def _payer_choices(token, trip, members, user_id):
    ordered = sorted(members, key=lambda member: member["user_id"] != user_id)
    bubbles = [flex.bubble(flex.header("記帳：誰先付款", member["name"]),
                           [flex.info_row("旅程", trip["trip_name"]),
                            flex.text("選擇實際先付這筆錢的人。", size="sm", color=flex.MUTED)],
                           [_button("選這位付款人", token, "payer", member["user_id"])], size="kilo")
               for member in ordered[:MAX_CHOICES]]
    result = flex.flex_message("選擇付款人", bubbles[0] if len(bubbles) == 1 else flex.carousel(bubbles))
    return ["只顯示前 10 位旅伴；其他付款人可到網站記帳。", result] if len(ordered) > MAX_CHOICES else result


def _split_choices(token, trip, payer, members):
    return flex.flex_message("選擇記帳分攤方式", flex.bubble(
        flex.header("記帳：如何分攤", trip["trip_name"]),
        [flex.info_row("付款人", payer["name"]),
         flex.text(f"全部平分：{len(members)} 位已加入的旅伴各分一份。", size="sm"),
         flex.text("個人支出：只有付款人承擔。若要自訂分攤對象，請到網站記帳。", size="sm", color=flex.MUTED)],
        [_button("全部平分", token, "split", "all"), _button("個人支出", token, "split", "personal"),
         flex.uri_button("到網站自訂", f"/member/trips/{trip['trip_id']}#budget", style="link")], size="kilo"))


def _confirm(token, state, trip, payer, members):
    currency = state["c"] or trip["currency"]
    amount = Decimal(state["a"])
    split_text = (f"全部 {len(members)} 人平分" if state["m"] == "all" else f"只有 {payer['name']}（個人支出）")
    if currency == trip["currency"]:
        count = len(members) if state["m"] == "all" else 1
        split_text += f"，約 {trip['currency']} {_amount(amount / count)}／人"
    else:
        split_text += f"；儲存時換算成 {trip['currency']} 分攤"
    expense_date = ledger.default_date(trip["start_date"], trip["end_date"])
    return flex.flex_message("確認記帳內容", flex.bubble(
        flex.header("確認後才會寫入網站", state["n"]),
        [flex.info_row("旅程", trip["trip_name"]), flex.info_row("金額", f"{currency} {_amount(amount)}"),
         flex.info_row("付款人", payer["name"]), flex.info_row("分攤", split_text),
         flex.info_row("日期", expense_date.isoformat())],
        [_button("確認記帳", token, "confirm", state["v"]), _button("取消", token, "cancel")], size="kilo"))


def _write_state(cursor, key, state):
    value = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
    if len(value) > 255:
        raise ValueError("記帳內容太長，請縮短名稱後再試。")
    cursor.execute("UPDATE app_settings SET setting_value=%s WHERE setting_key=%s", (value, key))


def start(line_sub, text):
    parsed = parse_request(text)
    if parsed is None:
        return USAGE
    name, amount, currency = parsed
    connection = get_db_connection()
    if connection is None:
        return "資料庫暫時無法連線，請稍後再試。"
    cursor = connection.cursor(dictionary=True)
    try:
        user = _user(cursor, line_sub)
        if not user:
            return "請先在網站個人資料頁綁定 LINE，才能用 LINE 記帳。"
        cursor.execute(
            """SELECT t.trip_id,t.trip_name,t.currency,t.start_date,t.end_date FROM trips t
               JOIN trip_members tm ON tm.trip_id=t.trip_id AND tm.user_id=%s AND tm.join_status='accepted'
               WHERE t.deleted_at IS NULL AND t.status<>'cancelled'
               ORDER BY t.start_date DESC,t.trip_id DESC LIMIT 11""", (user["user_id"],))
        trips = cursor.fetchall()
        if not trips:
            return "目前沒有你已加入、可記帳的旅程。請先到網站建立或加入旅程。"
        token = secrets.token_hex(8)
        state = {"u": user["user_id"], "n": name, "a": str(amount), "c": currency,
                 "t": 0, "p": 0, "m": "", "v": 0, "e": int(time.time()) + EXPIRY_SECONDS}
        value = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
        if len(value) > 255:
            return "帳目名稱太長，請縮短後再試。"
        cursor.execute("DELETE FROM app_settings WHERE LEFT(setting_key,12)=%s AND updated_at < NOW() - INTERVAL 7 DAY", (PREFIX,))
        cursor.execute("INSERT INTO app_settings (setting_key,setting_value,updated_by) VALUES (%s,%s,%s)",
                       (PREFIX + token, value, user["user_id"]))
        connection.commit()
        return _trip_choices(token, name, amount, currency, trips)
    except Error as error:
        connection.rollback()
        print("LINE 記帳準備失敗：", error)
        return "記帳暫時無法使用，請稍後再試。"
    finally:
        cursor.close()
        connection.close()


def handle_postback(line_sub, data):
    match = POSTBACK.fullmatch(data or "")
    if not match:
        return None
    token, action, value = match.groups()
    key = PREFIX + token
    connection = get_db_connection()
    if connection is None:
        return "資料庫暫時無法連線，請稍後再試。"
    cursor = connection.cursor(dictionary=True)
    try:
        user = _user(cursor, line_sub)
        if not user:
            return "請先在網站個人資料頁綁定 LINE，才能用 LINE 記帳。"
        cursor.execute("SELECT setting_value FROM app_settings WHERE setting_key=%s FOR UPDATE", (key,))
        row = cursor.fetchone()
        if not row:
            return "這次記帳已失效，請重新輸入「記帳 午餐 300」。"
        state = json.loads(row["setting_value"])
        if state.get("u") != user["user_id"]:
            return "這張記帳卡片不屬於你的帳號。"
        if state.get("x") == "cancelled":
            return "這次記帳已取消；要重新記帳請再輸入指令。"
        if state.get("x"):
            return "這筆帳已經記過了，不會重複新增。"
        if int(time.time()) > state["e"]:
            return "這張記帳卡片已超過 15 分鐘，請重新輸入記帳指令。"
        if action == "cancel":
            state["x"] = "cancelled"
            _write_state(cursor, key, state)
            connection.commit()
            return "已取消，沒有新增帳目。"
        if action == "trip":
            trip = _trip(cursor, user["user_id"], int(value)) if value and value.isdigit() else None
            if not trip:
                return "找不到這趟旅程，或你已經不是旅程成員。"
            members = _members(cursor, trip["trip_id"])
            if not members:
                return "這趟旅程目前沒有可記帳的成員。"
            state.update(t=trip["trip_id"], p=0, m="", v=state["v"] + 1)
            _write_state(cursor, key, state)
            connection.commit()
            return _payer_choices(token, trip, members, user["user_id"])
        trip = _trip(cursor, user["user_id"], state["t"]) if state.get("t") else None
        if not trip:
            return "旅程已無法使用，請重新輸入記帳指令。"
        members = _members(cursor, trip["trip_id"])
        if not members:
            return "這趟旅程目前沒有可記帳的成員。"
        member_by_id = {member["user_id"]: member for member in members}
        if action == "payer":
            payer_id = int(value) if value and value.isdigit() else 0
            if payer_id not in member_by_id:
                return "付款人已不在這趟旅程，請重新選擇。"
            state.update(p=payer_id, m="", v=state["v"] + 1)
            _write_state(cursor, key, state)
            connection.commit()
            return _split_choices(token, trip, member_by_id[payer_id], members)
        payer = member_by_id.get(state.get("p"))
        if not payer:
            return "付款人已不在這趟旅程，請重新選擇。"
        if action == "split":
            if value not in ("all", "personal"):
                return "分攤方式無效，請重新選擇。"
            state.update(m=value, h=_members_fingerprint(members), v=state["v"] + 1)
            _write_state(cursor, key, state)
            connection.commit()
            return _confirm(token, state, trip, payer, members)
        if action != "confirm" or not value or not value.isdigit() or int(value) != state["v"] or state.get("m") not in ("all", "personal"):
            return "記帳內容已變更，請使用最新的確認卡片。"
        if state.get("h") != _members_fingerprint(members):
            state.update(m="", h="", v=state["v"] + 1)
            _write_state(cursor, key, state)
            connection.commit()
            return ["旅伴名單已變動，請重新確認分攤方式。", _split_choices(token, trip, payer, members)]
        currency = state["c"] or trip["currency"]
        if currency != trip["currency"] and currency not in ledger.CURRENCIES:
            return "這個幣別目前不支援，請改用行程幣別記帳。"
        converted = currency_rates.convert(Decimal(state["a"]), currency, trip["currency"])
        if converted is None:
            return "目前查不到匯率，請改用行程幣別記帳。"
        total = Decimal(str(converted)).quantize(Decimal("0.01"))
        split_ids = sorted(member_by_id) if state["m"] == "all" else [payer["user_id"]]
        scope = "personal" if split_ids == [payer["user_id"]] else "shared"
        expense_date = ledger.default_date(trip["start_date"], trip["end_date"])
        cursor.execute(
            """INSERT INTO expenses (trip_id,created_by,payer_id,expense_name,expense_type,scope,amount,currency,expense_date,note)
               VALUES (%s,%s,%s,%s,'actual',%s,%s,%s,%s,%s)""",
            (trip["trip_id"], user["user_id"], payer["user_id"], state["n"], scope,
             Decimal(state["a"]), currency, expense_date, "由 LINE 記帳"),
        )
        expense_id = cursor.lastrowid
        now = datetime.now()
        for member_id, share in ledger.split_equally(total, split_ids, trip["currency"]):
            paid = member_id == payer["user_id"]
            cursor.execute(
                """INSERT INTO expense_splits (expense_id,user_id,split_amount,settlement_status,paid_at)
                   VALUES (%s,%s,%s,%s,%s)""",
                (expense_id, member_id, share, "paid" if paid else "unpaid", now if paid else None),
            )
        state["x"] = expense_id
        _write_state(cursor, key, state)
        connection.commit()
        link = flex.app_link(f"/member/trips/{trip['trip_id']}#budget")
        return (f"✅ 已記入「{trip['trip_name']}」：{state['n']} {currency} {_amount(state['a'])}\n"
                f"付款人：{payer['name']}；{len(split_ids)} 人分攤。"
                + (f"\n到網站查看：{link}" if link else ""))
    except (Error, ValueError, KeyError, TypeError) as error:
        connection.rollback()
        print("LINE 記帳失敗：", error)
        return "記帳失敗，請稍後再試；若已收到成功訊息，請勿重複新增。"
    finally:
        cursor.close()
        connection.close()
