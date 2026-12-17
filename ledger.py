"""行程記帳：整理「誰付了什麼、每個人分攤多少、誰該還誰多少」。

資料都放在原本的 expenses / expense_splits / categories 資料表，不用改資料庫：
- expenses.amount + expenses.currency：使用者記的原始金額與幣別(例如 ¥5,600)
- expense_splits.split_amount：換算成「行程幣別」後，每個人分攤的金額。
  付錢的人自己那一份直接是已付；其他人是未付，還錢後標成已付。
- 一筆費用換成行程幣別的總額 = 所有分攤加起來(舊資料沒有分攤的，就用 amount)。
"""
from collections import OrderedDict
from datetime import date
from decimal import ROUND_CEILING, ROUND_DOWN, Decimal

# 記帳的類別：名稱 → 圖示。categories 資料表裡沒有的會自動補上(類別管理頁一樣可以看到、修改)
CATEGORY_ICONS = OrderedDict([
    ("餐飲", "🍜"), ("交通", "🚃"), ("住宿", "🏨"), ("門票", "🎫"), ("購物", "🛍️"), ("其他", "📦"),
])
DEFAULT_ICON = "💰"

# 記帳可以選的幣別(行程本身的幣別一定會在最前面)
CURRENCIES = ["TWD", "JPY", "KRW", "USD", "EUR", "HKD", "CNY", "THB", "SGD", "VND", "MYR", "GBP", "AUD"]
CURRENCY_LABELS = {
    "TWD": "新台幣", "JPY": "日圓", "KRW": "韓元", "USD": "美元", "EUR": "歐元", "HKD": "港幣", "CNY": "人民幣",
    "THB": "泰銖", "SGD": "新加坡幣", "VND": "越南盾", "MYR": "馬幣", "GBP": "英鎊", "AUD": "澳幣",
}
# 沒有小數的幣別：輸入金額只能是整數；行程幣別是這些時，每人分攤一律無條件進位到整數(台幣實際付錢不會有小數)
ZERO_DECIMAL_CURRENCIES = {"TWD", "JPY", "KRW", "VND"}
WEEKDAYS = "一二三四五六日"
CENT = Decimal("0.01")


def currency_choices(trip_currency):
    codes = [trip_currency] + [c for c in CURRENCIES if c != trip_currency]
    return [{"code": c, "label": CURRENCY_LABELS.get(c, c)} for c in codes]


def ensure_categories(cursor):
    """回傳記帳類別 [{category_id, name, icon}]，缺的預設類別會補進 categories 資料表。"""
    cursor.execute("SELECT category_id, category_name FROM categories WHERE category_type='expense' AND status='active'")
    rows = cursor.fetchall()
    have = {row["category_name"] for row in rows}
    for name in CATEGORY_ICONS:
        if name not in have:
            cursor.execute("INSERT INTO categories (category_type, category_name, description) VALUES ('expense', %s, %s)",
                           (name, f"{name}相關費用"))
            rows.append({"category_id": cursor.lastrowid, "category_name": name})
    order = list(CATEGORY_ICONS)
    rows.sort(key=lambda r: (order.index(r["category_name"]) if r["category_name"] in order else len(order), r["category_id"]))
    return [{"category_id": r["category_id"], "name": r["category_name"], "icon": CATEGORY_ICONS.get(r["category_name"], DEFAULT_ICON)}
            for r in rows]


def whole_up(value):
    """無條件進位到整數，例如 37.5 → 38、25.01 → 26。"""
    return Decimal(value).to_integral_value(rounding=ROUND_CEILING)


def split_equally(total, user_ids, currency=None):
    """把總額平均分給這些人。
    currency(行程幣別)沒有小數時(例如台幣)：每人都是 總額÷人數 無條件進位到整數，所以加起來可能比總額多一點點。
    其他幣別：以分為單位，除不盡的零頭從前面的人開始多分 1 分，加起來剛好等於總額。"""
    if currency in ZERO_DECIMAL_CURRENCIES:
        share = whole_up(Decimal(total) / len(user_ids))
        return [(uid, share) for uid in user_ids]
    total = Decimal(total).quantize(CENT)
    count = len(user_ids)
    base = (total / count).quantize(CENT, rounding=ROUND_DOWN)
    extra = int(((total - base * count) / CENT).to_integral_value())
    return [(uid, base + (CENT if index < extra else Decimal("0"))) for index, uid in enumerate(user_ids)]


def trip_amount(expense):
    """這筆費用換成行程幣別的總額。"""
    if expense.get("splits"):
        return sum((Decimal(s["split_amount"]) for s in expense["splits"]), Decimal("0"))
    return Decimal(expense["amount"])


def _name(row, prefix=""):
    return row.get(prefix + "nickname") or row.get(prefix + "full_name") or "旅伴"


def settlements(expenses, members):
    """兩兩互相抵銷後「誰該給誰多少」。只算還沒還的分攤；A 欠 B、B 也欠 A 就先互相抵掉。"""
    debts = {}
    for expense in expenses:
        payer = expense["payer_id"]
        for split in expense.get("splits") or []:
            if split["user_id"] == payer or split["settlement_status"] != "unpaid":
                continue
            debts[(split["user_id"], payer)] = debts.get((split["user_id"], payer), Decimal("0")) + Decimal(split["split_amount"])
    names = {m["user_id"]: _name(m) for m in members}
    result, seen = [], set()
    for (a, b) in debts:
        if (a, b) in seen:
            continue
        seen.update({(a, b), (b, a)})
        net = debts.get((a, b), Decimal("0")) - debts.get((b, a), Decimal("0"))
        if net == 0:
            continue
        debtor, creditor = (a, b) if net > 0 else (b, a)
        result.append({"from_id": debtor, "from_name": names.get(debtor, "旅伴"), "to_id": creditor,
                       "to_name": names.get(creditor, "旅伴"), "amount": abs(net)})
    result.sort(key=lambda r: -r["amount"])
    return result


def _whole_expense(expense):
    """舊資料可能存了小數(例如 37.50)：行程幣別沒有小數時，畫面上每人分攤一律無條件進位。"""
    splits = [dict(s, split_amount=whole_up(s["split_amount"])) for s in expense.get("splits") or []]
    return dict(expense, splits=splits, **({} if splits else {"amount": whole_up(expense["amount"])}))


def build(expenses, members, me, categories, today=None, currency=None):
    """整理成畫面要用的樣子：照日期分組的帳目、我的分攤、總花費、結餘。
    currency 是行程幣別；沒有小數的幣別(台幣)每人分攤會先無條件進位，所有合計、結餘都用進位後的金額算。"""
    if currency in ZERO_DECIMAL_CURRENCIES:
        expenses = [_whole_expense(e) for e in expenses]
    icon_of = {c["category_id"]: c["icon"] for c in categories}
    name_of_cat = {c["category_id"]: c["name"] for c in categories}
    actual = [e for e in expenses if e.get("expense_type", "actual") == "actual"]
    days = OrderedDict()
    total = mine = i_owe = owed_to_me = Decimal("0")
    for e in actual:
        amount_in_trip = trip_amount(e)
        total += amount_in_trip
        my_split = next((s for s in e.get("splits") or [] if s["user_id"] == me), None)
        if e.get("scope") == "personal" and not e.get("splits") and e["payer_id"] == me:
            my_share = amount_in_trip  # 舊資料：自己的個人支出沒有分攤紀錄
        else:
            my_share = Decimal(my_split["split_amount"]) if my_split else None
        if my_share is not None:
            mine += my_share
        if e["payer_id"] == me:
            lent = sum((Decimal(s["split_amount"]) for s in e.get("splits") or []
                        if s["user_id"] != me and s["settlement_status"] == "unpaid"), Decimal("0"))
            owed_to_me += lent
            state = "payer"
        elif my_split:
            unpaid = my_split["settlement_status"] == "unpaid"
            if unpaid:
                i_owe += Decimal(my_split["split_amount"])
            state = "owe" if unpaid else "settled"
        else:
            state = "none"
        row = {
            "expense_id": e["expense_id"], "name": e["expense_name"], "icon": icon_of.get(e.get("category_id"), DEFAULT_ICON),
            "category_id": e.get("category_id"), "category": name_of_cat.get(e.get("category_id"), ""),
            "payer_id": e["payer_id"], "payer_name": _name(e, "payer_"), "payer_is_me": e["payer_id"] == me,
            "amount": Decimal(e["amount"]), "currency": e.get("currency") or "TWD", "trip_amount": amount_in_trip,
            "my_share": my_share, "state": state, "scope": e.get("scope"), "date": e["expense_date"],
            "note": e.get("note") or "", "receipt_path": e.get("receipt_path"), "items": e.get("items") or [],
            "splits": [{"user_id": s["user_id"], "name": _name(s), "amount": Decimal(s["split_amount"]),
                        "status": s["settlement_status"]} for s in e.get("splits") or []],
            "created_by": e.get("created_by"),
        }
        days.setdefault(e["expense_date"], []).append(row)
    day_list = [{"date": d, "label": f"{d.month}/{d.day}（週{WEEKDAYS[d.weekday()]}）",
                 "total": sum((r["trip_amount"] for r in rows), Decimal("0")), "expenses": rows}
                for d, rows in sorted(days.items(), key=lambda kv: kv[0], reverse=True)]
    return {"days": day_list, "total": total, "mine": mine, "i_owe": i_owe, "owed_to_me": owed_to_me,
            "settlements": settlements(actual, members), "count": len(actual)}


def default_date(trip_start, trip_end, today=None):
    """新增時預設的日期：旅行期間就是今天，還沒出發就是第一天，已經結束就是最後一天。"""
    today = today or date.today()
    if today < trip_start:
        return trip_start
    if today > trip_end:
        return trip_end
    return today
