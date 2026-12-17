import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

import ledger
from app import app

MEMBERS = [{"user_id": 1, "full_name": "阿明", "nickname": None},
           {"user_id": 2, "full_name": "安婷", "nickname": None},
           {"user_id": 3, "full_name": "小美", "nickname": None}]
CATS = [{"category_id": 7, "name": "餐飲", "icon": "🍜"}, {"category_id": 6, "name": "交通", "icon": "🚃"}]


def expense(eid, payer, total, splits, day=date(2026, 11, 27), **extra):
    row = {"expense_id": eid, "expense_name": f"帳{eid}", "payer_id": payer, "payer_full_name": "", "payer_nickname": None,
           "payer_name": "", "amount": Decimal(total), "currency": "TWD", "expense_date": day, "expense_type": "actual",
           "scope": "shared", "category_id": 7, "created_by": payer, "note": "", "receipt_path": None, "items": [],
           "splits": [{"user_id": u, "split_amount": Decimal(a), "settlement_status": ("paid" if u == payer else s),
                       "full_name": f"u{u}", "nickname": None} for u, a, s in splits]}
    row.update(extra)
    return row


class SplitTests(unittest.TestCase):
    def test_equal_split_adds_up_exactly(self):
        parts = ledger.split_equally(Decimal("100"), [1, 2, 3])
        self.assertEqual([a for _, a in parts], [Decimal("33.34"), Decimal("33.33"), Decimal("33.33")])
        self.assertEqual(sum(a for _, a in parts), Decimal("100.00"))

    def test_single_person(self):
        self.assertEqual(ledger.split_equally(Decimal("55.5"), [2]), [(2, Decimal("55.50"))])


class WholeTwdTests(unittest.TestCase):
    """台幣沒有小數：每人分攤無條件進位到整數。"""
    def test_twd_shares_round_up(self):
        self.assertEqual(ledger.split_equally(Decimal("150"), [1, 2, 3, 4], "TWD"), [(u, Decimal("38")) for u in (1, 2, 3, 4)])
        self.assertEqual(ledger.split_equally(Decimal("102.16"), [1, 2, 3, 4], "TWD")[0][1], Decimal("26"))  # 25.54 → 26
        self.assertEqual(ledger.split_equally(Decimal("100"), [1, 2], "TWD")[0][1], Decimal("50"))         # 整除不多算

    def test_old_decimal_data_shows_rounded_up(self):
        rows = [expense(1, 1, "150", [(1, "37.50", "paid"), (2, "37.50", "unpaid"), (3, "37.50", "unpaid"), (4, "37.50", "unpaid")]),
                expense(2, 1, "102.16", [(1, "25.54", "paid"), (2, "25.54", "unpaid")])]
        data = ledger.build(rows, MEMBERS, 2, CATS, currency="TWD")
        self.assertEqual(data["i_owe"], Decimal("64"))                       # 38 + 26
        self.assertEqual([s["amount"] for s in data["settlements"] if s["from_id"] == 2], [Decimal("64")])
        self.assertEqual(data["days"][0]["expenses"][0]["my_share"] % 1, 0)

    def test_other_currencies_keep_cents(self):
        data = ledger.build([expense(1, 1, "10", [(1, "3.34", "paid"), (2, "3.33", "unpaid")])], MEMBERS, 2, CATS, currency="USD")
        self.assertEqual(data["i_owe"], Decimal("3.33"))


class SettlementTests(unittest.TestCase):
    def test_debts_between_two_people_cancel_out(self):
        rows = [expense(1, 1, 900, [(1, 300, "unpaid"), (2, 300, "unpaid"), (3, 300, "unpaid")]),   # 阿明付晚餐
                expense(2, 2, 600, [(1, 300, "unpaid"), (2, 300, "unpaid")])]                       # 安婷付車票
        result = ledger.settlements(rows, MEMBERS)
        pairs = {(r["from_id"], r["to_id"]): r["amount"] for r in result}
        self.assertEqual(pairs, {(3, 1): Decimal("300")})  # 阿明↔安婷互欠 300 抵銷，只剩小美欠阿明

    def test_paid_splits_are_not_counted(self):
        rows = [expense(1, 1, 600, [(1, 300, "unpaid"), (2, 300, "paid")])]
        self.assertEqual(ledger.settlements(rows, MEMBERS), [])

    def test_net_direction(self):
        rows = [expense(1, 1, 200, [(1, 100, "unpaid"), (2, 100, "unpaid")]),
                expense(2, 2, 600, [(1, 300, "unpaid"), (2, 300, "unpaid")])]
        result = ledger.settlements(rows, MEMBERS)
        self.assertEqual([(r["from_name"], r["to_name"], r["amount"]) for r in result], [("阿明", "安婷", Decimal("200"))])


class BuildTests(unittest.TestCase):
    def test_my_share_and_totals(self):
        rows = [expense(1, 1, 900, [(1, 300, "unpaid"), (2, 300, "unpaid"), (3, 300, "unpaid")]),
                expense(2, 2, 600, [(2, 300, "unpaid"), (3, 300, "unpaid")], day=date(2026, 11, 28)),
                expense(3, 3, 999, [], expense_type="estimated")]  # 預估支出不放進記帳
        data = ledger.build(rows, MEMBERS, me=1, categories=CATS)
        self.assertEqual(data["total"], Decimal("1500"))
        self.assertEqual(data["mine"], Decimal("300"))
        self.assertEqual(data["owed_to_me"], Decimal("600"))
        self.assertEqual(data["i_owe"], Decimal("0"))
        self.assertEqual([d["date"] for d in data["days"]], [date(2026, 11, 28), date(2026, 11, 27)])  # 新的日子在上面
        by_id = {e["expense_id"]: e for d in data["days"] for e in d["expenses"]}
        self.assertEqual(by_id[1]["state"], "payer")
        self.assertEqual(by_id[2]["state"], "none")   # 沒有分到我
        self.assertEqual(by_id[1]["icon"], "🍜")

    def test_owe_and_settled_states(self):
        rows = [expense(1, 2, 600, [(1, 300, "unpaid"), (2, 300, "unpaid")]),
                expense(2, 2, 400, [(1, 200, "paid"), (2, 200, "unpaid")])]
        data = ledger.build(rows, MEMBERS, me=1, categories=CATS)
        by_id = {e["expense_id"]: e for d in data["days"] for e in d["expenses"]}
        self.assertEqual((by_id[1]["state"], by_id[1]["my_share"]), ("owe", Decimal("300")))
        self.assertEqual(by_id[2]["state"], "settled")
        self.assertEqual(data["i_owe"], Decimal("300"))

    def test_foreign_currency_uses_converted_splits(self):
        row = expense(1, 1, 3000, [(1, 330, "unpaid"), (2, 330, "unpaid")], currency="JPY")
        data = ledger.build([row], MEMBERS, me=1, categories=CATS)
        self.assertEqual(data["total"], Decimal("660"))   # 行程幣別
        self.assertEqual(data["days"][0]["expenses"][0]["amount"], Decimal("3000"))  # 原本記的日圓

    def test_default_date(self):
        start, end = date(2026, 12, 1), date(2026, 12, 5)
        self.assertEqual(ledger.default_date(start, end, today=date(2026, 11, 1)), start)
        self.assertEqual(ledger.default_date(start, end, today=date(2026, 12, 3)), date(2026, 12, 3))
        self.assertEqual(ledger.default_date(start, end, today=date(2027, 1, 1)), end)


TRIP = {"trip_id": 8, "trip_name": "日本", "currency": "TWD", "member_role": "editor", "start_date": date(2026, 11, 26), "end_date": date(2026, 11, 30)}


def post(path, data, fetchone=(), fetchall=(), trip=TRIP, rate=None):
    cursor = MagicMock()
    cursor.fetchone.side_effect = list(fetchone)
    cursor.fetchall.side_effect = list(fetchall)
    cursor.lastrowid = 77
    connection = MagicMock()
    connection.cursor.return_value = cursor
    client = app.test_client()
    with client.session_transaction() as s:
        s.update(user_id=1, role="member")
    patches = [patch("blueprints.member._connection_or_home", return_value=connection),
               patch("blueprints.member._member_access", return_value=trip),
               patch("ledger.ensure_categories", return_value=[{"category_id": 7, "name": "餐飲", "icon": "🍜"}])]
    if rate is not None:
        patches.append(patch("currency_rates.convert", side_effect=lambda amount, f, t="TWD": float(amount) * rate if f != t else float(amount)))
    for p in patches: p.start()
    try:
        response = client.post(path, data=data)
    finally:
        for p in patches: p.stop()
    return response, cursor, connection


def calls(cursor, prefix):
    return [c.args for c in cursor.execute.call_args_list if c.args[0].strip().startswith(prefix)]


class SaveRouteTests(unittest.TestCase):
    MEMBERS_ROWS = [[{"user_id": 1}, {"user_id": 2}, {"user_id": 3}]]

    def test_new_expense_in_yen_is_split_in_trip_currency(self):
        data = {"expense_name": "燒肉", "amount": "11000", "currency": "JPY", "expense_date": "2026-11-27",
                "payer_id": "2", "split_user_ids": ["1", "2", "3"], "category_id": "7"}
        response, cursor, connection = post("/member/trips/8/ledger", data, fetchall=self.MEMBERS_ROWS, rate=0.21)
        self.assertTrue(response.headers["Location"].endswith("#budget"))
        insert = calls(cursor, "INSERT INTO expenses")[0][1]
        self.assertEqual(insert[1:9], (7, 1, 2, "燒肉", "shared", Decimal("11000"), "JPY", date(2026, 11, 27)))
        splits = [c[1] for c in calls(cursor, "INSERT INTO expense_splits")]
        self.assertEqual([s[2] for s in splits], [Decimal("770.00"), Decimal("770.00"), Decimal("770.00")])  # 11000*0.21=2310
        self.assertEqual([s[3] for s in splits], ["unpaid", "paid", "unpaid"])  # 安婷付的，她自己那份算已付
        connection.commit.assert_called_once()

    def test_personal_expense(self):
        data = {"expense_name": "咖啡", "amount": "120", "currency": "TWD", "expense_date": "2026-11-27",
                "payer_id": "1", "split_user_ids": ["1"]}
        _, cursor, _ = post("/member/trips/8/ledger", data, fetchall=self.MEMBERS_ROWS)
        self.assertEqual(calls(cursor, "INSERT INTO expenses")[0][1][5], "personal")
        self.assertEqual(len(calls(cursor, "INSERT INTO expense_splits")), 1)

    def test_payer_must_be_member_and_someone_must_share(self):
        base = {"expense_name": "x", "amount": "100", "currency": "TWD", "expense_date": "2026-11-27"}
        _, cursor, connection = post("/member/trips/8/ledger", {**base, "payer_id": "9", "split_user_ids": ["1"]}, fetchall=self.MEMBERS_ROWS)
        connection.commit.assert_not_called()
        _, cursor, connection = post("/member/trips/8/ledger", {**base, "payer_id": "1"}, fetchall=self.MEMBERS_ROWS)
        connection.commit.assert_not_called()

    def test_bad_amount_is_refused_before_db(self):
        response, cursor, connection = post("/member/trips/8/ledger", {"expense_name": "x", "amount": "-5", "expense_date": "2026-11-27"})
        cursor.execute.assert_not_called()

    def test_yen_fraction_is_refused_before_db_write(self):
        data = {"expense_name": "車票", "amount": "100.5", "currency": "JPY", "expense_date": "2026-11-27",
                "payer_id": "1", "split_user_ids": ["1", "2"]}
        response, cursor, connection = post("/member/trips/8/ledger", data, fetchall=self.MEMBERS_ROWS)
        self.assertFalse(calls(cursor, "INSERT INTO expenses"))
        connection.commit.assert_not_called()

    def test_edit_rebuilds_splits_and_needs_permission(self):
        data = {"expense_name": "燒肉", "amount": "900", "currency": "TWD", "expense_date": "2026-11-27",
                "payer_id": "1", "split_user_ids": ["1", "2"]}
        mine = {"expense_id": 5, "created_by": 1, "payer_id": 1, "receipt_path": None}
        _, cursor, connection = post("/member/trips/8/ledger/5", data, fetchone=[mine], fetchall=self.MEMBERS_ROWS)
        self.assertTrue(calls(cursor, "UPDATE expenses"))
        self.assertTrue(calls(cursor, "DELETE FROM expense_splits"))
        connection.commit.assert_called_once()
        others = {"expense_id": 5, "created_by": 2, "payer_id": 2, "receipt_path": None}
        _, cursor, connection = post("/member/trips/8/ledger/5", data, fetchone=[others], fetchall=self.MEMBERS_ROWS)
        self.assertFalse(calls(cursor, "UPDATE expenses"))  # 別人記、別人付的，一般成員不能改
        connection.commit.assert_not_called()

    def test_settle_all_owner_clears_whole_trip(self):
        _, cursor, connection = post("/member/trips/8/ledger/settle-all", {}, trip={**TRIP, "member_role": "owner"})
        sql, params = calls(cursor, "UPDATE expense_splits")[0]
        self.assertNotIn("es.user_id=%s OR e.payer_id=%s", sql)
        self.assertEqual(params, (8,))
        connection.commit.assert_called_once()

    def test_settle_all_member_clears_only_own_debts_and_credits(self):
        _, cursor, connection = post("/member/trips/8/ledger/settle-all", {})
        sql, params = calls(cursor, "UPDATE expense_splits")[0]
        self.assertIn("es.user_id=%s OR e.payer_id=%s", sql)   # 自己欠別人、別人欠自己
        self.assertEqual(params, (8, 1, 1))
        connection.commit.assert_called_once()

    def test_twd_amount_with_decimals_is_refused(self):
        data = {"expense_name": "飲料", "amount": "45.5", "currency": "TWD", "expense_date": "2026-11-27",
                "payer_id": "1", "split_user_ids": ["1", "2"]}
        _, cursor, connection = post("/member/trips/8/ledger", data, fetchall=self.MEMBERS_ROWS)
        self.assertFalse(calls(cursor, "INSERT INTO expenses"))
        connection.commit.assert_not_called()

    def test_twd_trip_saves_whole_shares(self):
        data = {"expense_name": "麵", "amount": "500", "currency": "JPY", "expense_date": "2026-11-27",
                "payer_id": "1", "split_user_ids": ["1", "2", "3", "4"]}
        _, cursor, _ = post("/member/trips/8/ledger", data, fetchall=[[{"user_id": u} for u in (1, 2, 3, 4)]], rate=0.20432)
        shares = [c[1][2] for c in calls(cursor, "INSERT INTO expense_splits")]
        self.assertEqual(shares, [Decimal("26")] * 4)  # 102.16 ÷ 4 = 25.54 → 26

    def test_date_must_be_inside_trip(self):
        base = {"expense_name": "燒肉", "amount": "900", "currency": "TWD", "payer_id": "1", "split_user_ids": ["1"]}
        for day in ("2026-11-25", "2026-12-01"):  # 行程是 11/26～11/30
            _, cursor, connection = post("/member/trips/8/ledger", {**base, "expense_date": day}, fetchall=self.MEMBERS_ROWS)
            self.assertFalse(calls(cursor, "INSERT INTO expenses"))
            connection.commit.assert_not_called()
        _, cursor, connection = post("/member/trips/8/ledger", {**base, "expense_date": "2026-11-30"}, fetchall=self.MEMBERS_ROWS)
        connection.commit.assert_called_once()  # 最後一天可以

    def test_old_expense_outside_trip_can_keep_its_date(self):
        # 行程改過日期，舊帳落在期間外：日期沒改就照樣能修改其他欄位，改成另一個期間外的日期則不行
        old = {"expense_id": 5, "created_by": 1, "payer_id": 1, "receipt_path": None, "expense_date": date(2026, 11, 20)}
        base = {"expense_name": "燒肉", "amount": "900", "currency": "TWD", "payer_id": "1", "split_user_ids": ["1"]}
        _, cursor, connection = post("/member/trips/8/ledger/5", {**base, "expense_date": "2026-11-20"}, fetchone=[old], fetchall=self.MEMBERS_ROWS)
        connection.commit.assert_called_once()
        _, cursor, connection = post("/member/trips/8/ledger/5", {**base, "expense_date": "2026-11-21"}, fetchone=[old], fetchall=self.MEMBERS_ROWS)
        connection.commit.assert_not_called()


class DeleteAndSettleTests(unittest.TestCase):
    def test_delete_own_expense(self):
        mine = {"expense_id": 5, "expense_name": "燒肉", "created_by": 1, "payer_id": 1, "receipt_path": None}
        with patch("blueprints.member.delete_uploaded_image"):
            _, cursor, connection = post("/member/trips/8/ledger/5/delete", {}, fetchone=[mine], fetchall=[[]])
        self.assertTrue(calls(cursor, "DELETE FROM expenses"))
        connection.commit.assert_called_once()

    def test_settle_marks_both_directions(self):
        _, cursor, connection = post("/member/trips/8/ledger/settle", {"from_id": "1", "to_id": "2"})
        sql, params = calls(cursor, "UPDATE expense_splits")[0]
        self.assertIn("(es.user_id=%s AND e.payer_id=%s) OR (es.user_id=%s AND e.payer_id=%s)", sql)
        self.assertEqual(params, (8, 1, 2, 2, 1))
        connection.commit.assert_called_once()

    def test_outsider_cannot_settle_others(self):
        _, cursor, connection = post("/member/trips/8/ledger/settle", {"from_id": "2", "to_id": "3"})
        connection.commit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
