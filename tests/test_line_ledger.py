"""LINE 記帳：確認流程、權限、重複點擊與外幣待辦標示。"""

from datetime import date
from decimal import Decimal
import json
import time
import unittest
from unittest.mock import MagicMock, patch

import line_commands
import line_ledger
from blueprints.line_webhook import handle_event


TRIP = {"trip_id": 5, "trip_name": "台北兩日遊", "currency": "TWD",
        "start_date": date(2026, 12, 1), "end_date": date(2026, 12, 2)}
MEMBERS = [{"user_id": 1, "name": "主揪"}, {"user_id": 2, "name": "旅伴"}]


class DraftCursor:
    def __init__(self):
        self.draft_key = None
        self.draft_value = None
        self.lastrowid = 77
        self.one = None
        self.rows = []
        self.expense_inserts = []
        self.split_inserts = []
        self.closed = False

    def execute(self, sql, params=None):
        if "FROM users WHERE line_sub" in sql:
            self.one = {"user_id": 1 if params[0] == "U1" else 2}
        elif "SELECT t.trip_id,t.trip_name" in sql and "LIMIT 11" in sql:
            self.rows = [TRIP]
        elif "SELECT setting_value FROM app_settings" in sql:
            self.one = {"setting_value": self.draft_value} if self.draft_value else None
        elif "INSERT INTO app_settings" in sql:
            self.draft_key, self.draft_value = params[:2]
        elif "UPDATE app_settings" in sql:
            self.draft_value = params[0]
        elif "INSERT INTO expenses" in sql:
            self.expense_inserts.append(params)
        elif "INSERT INTO expense_splits" in sql:
            self.split_inserts.append(params)

    def fetchone(self):
        return self.one

    def fetchall(self):
        return self.rows

    def close(self):
        self.closed = True


class DraftConnection:
    def __init__(self):
        self.cursor_obj = DraftCursor()
        self.commits = 0
        self.rollbacks = 0

    def cursor(self, **kwargs):
        return self.cursor_obj

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        pass


class LineLedgerTests(unittest.TestCase):
    def test_request_syntax_and_limits(self):
        self.assertEqual(line_ledger.parse_request("記帳 午餐 1,200 JPY"), ("午餐", Decimal("1200"), "JPY"))
        for message, expected in (
            ("記帳 午餐300", ("午餐", Decimal("300"), "")),
            ("記帳午餐300元", ("午餐", Decimal("300"), "TWD")),
            ("幫我記一筆帳：晚餐花了350塊", ("晚餐", Decimal("350"), "TWD")),
            ("午餐花了300元", ("午餐", Decimal("300"), "TWD")),
            ("午餐300元", ("午餐", Decimal("300"), "TWD")),
            ("記帳 7-11午餐 NT$300", ("7-11午餐", Decimal("300"), "TWD")),
            ("記帳 午餐300日圓", ("午餐", Decimal("300"), "JPY")),
            ("記帳 午餐３００元", ("午餐", Decimal("300"), "TWD")),
            ("記帳 拉麵 1,200日幣", ("拉麵", Decimal("1200"), "JPY")),
            ("記帳 烤肉 30000韓元", ("烤肉", Decimal("30000"), "KRW")),
            ("記帳 伴手禮 20美金", ("伴手禮", Decimal("20"), "USD")),
            ("記帳 咖啡 5歐元", ("咖啡", Decimal("5"), "EUR")),
            ("記帳 車票 80港元", ("車票", Decimal("80"), "HKD")),
            ("記帳 小吃 12.5新幣", ("小吃", Decimal("12.5"), "SGD")),
            ("記帳 冰沙 80泰銖", ("冰沙", Decimal("80"), "THB")),
            ("記帳 紀念品 15英鎊", ("紀念品", Decimal("15"), "GBP")),
            ("記帳 午餐 300人民幣", ("午餐", Decimal("300"), "CNY")),
            ("記帳 門票 90新加坡元", ("門票", Decimal("90"), "SGD")),
            ("記帳 午餐 300台幣", ("午餐", Decimal("300"), "TWD")),
            ("記帳 午餐 €20", ("午餐", Decimal("20"), "EUR")),
            ("記帳 午餐 £15", ("午餐", Decimal("15"), "GBP")),
            ("記帳 拉麵 ¥1200", ("拉麵", Decimal("1200"), "JPY")),
            ("記帳 拉麵 ￥1,200", ("拉麵", Decimal("1200"), "JPY")),
            ("記帳 烤肉 ₩30000", ("烤肉", Decimal("30000"), "KRW")),
            ("記帳 午餐 US$20", ("午餐", Decimal("20"), "USD")),
            ("記帳 車票 HK$80", ("車票", Decimal("80"), "HKD")),
            ("記帳 午餐 RMB300", ("午餐", Decimal("300"), "CNY")),
            ("記帳 午餐 $20", ("午餐", Decimal("20"), "TWD")),
            ("記帳 午餐 2千", ("午餐", Decimal("2000"), "")),
            ("記帳 午餐 兩千", ("午餐", Decimal("2000"), "")),
            ("記帳 午餐 兩千五", ("午餐", Decimal("2500"), "")),
            ("午餐花了兩千五百塊", ("午餐", Decimal("2500"), "TWD")),
            ("記帳 午餐 兩百塊", ("午餐", Decimal("200"), "TWD")),
            ("記帳 住宿 一萬二", ("住宿", Decimal("12000"), "")),
            ("記帳 機票 1.5萬元", ("機票", Decimal("15000"), "TWD")),
            ("記帳 晚餐 三千日幣", ("晚餐", Decimal("3000"), "JPY")),
            ("記帳 伴手禮 兩千五百韓元", ("伴手禮", Decimal("2500"), "KRW")),
            ("記帳 住宿 一千零五", ("住宿", Decimal("1005"), "")),
            ("記帳 午餐 一百二十五", ("午餐", Decimal("125"), "")),
            ("記帳 午餐 二十五塊", ("午餐", Decimal("25"), "TWD")),
            ("記帳 午餐200塊", ("午餐", Decimal("200"), "TWD")),
            ("記帳 午餐 200元", ("午餐", Decimal("200"), "TWD")),
            ("記帳 午餐 200 元整", ("午餐", Decimal("200"), "TWD")),
            ("記帳 午餐200塊錢", ("午餐", Decimal("200"), "TWD")),
        ):
            with self.subTest(message=message):
                self.assertEqual(line_ledger.parse_request(message), expected)
                self.assertTrue(line_ledger.is_command(message))
        self.assertIsNone(line_ledger.parse_request("記帳 午餐 二"))  # 沒有十百千萬的單獨國字不當成金額
        self.assertIsNone(line_ledger.parse_request("記帳 午餐 -10"))
        self.assertIsNone(line_ledger.parse_request("記帳 午餐 0"))
        self.assertIsNone(line_ledger.parse_request("記帳 午餐 100000000"))
        self.assertIsNone(line_ledger.parse_request("記帳 午餐 300 XYZ"))
        self.assertIsNone(line_ledger.parse_request("台北101"))
        self.assertFalse(line_ledger.is_command("台北101"))
        self.assertIsNone(line_ledger.parse_request("午餐300"))
        self.assertTrue(line_ledger.is_command("記帳 午餐 300"))

    def test_confirm_writes_once_to_website_tables(self):
        connection = DraftConnection()
        cursor = connection.cursor_obj
        with patch("line_ledger.get_db_connection", return_value=connection), \
             patch("line_ledger._trip", return_value=TRIP), \
             patch("line_ledger._members", return_value=MEMBERS), \
             patch("line_ledger.currency_rates.convert", return_value=Decimal("300")):
            first = line_ledger.start("U1", "記帳 午餐 300")
            self.assertEqual(first["type"], "flex")
            token = cursor.draft_key.removeprefix(line_ledger.PREFIX)
            self.assertEqual(line_ledger.handle_postback("U1", f"lineledger:{token}:trip:5")["type"], "flex")
            self.assertEqual(line_ledger.handle_postback("U1", f"lineledger:{token}:payer:1")["type"], "flex")
            preview = line_ledger.handle_postback("U1", f"lineledger:{token}:split:all")
            self.assertIn("確認記帳內容", preview["altText"])
            version = json.loads(cursor.draft_value)["v"]
            self.assertEqual(cursor.expense_inserts, [])  # 確認前不能寫入帳目
            done = line_ledger.handle_postback("U1", f"lineledger:{token}:confirm:{version}")
            self.assertIn("已記入", done)
            self.assertEqual(len(cursor.expense_inserts), 1)
            self.assertEqual(cursor.expense_inserts[0][0:4], (5, 1, 1, "午餐"))
            self.assertEqual([(p[1], p[2], p[3]) for p in cursor.split_inserts],
                             [(1, Decimal("150.00"), "paid"), (2, Decimal("150.00"), "unpaid")])
            repeated = line_ledger.handle_postback("U1", f"lineledger:{token}:confirm:{version}")
            self.assertIn("不會重複新增", repeated)
            self.assertEqual(len(cursor.expense_inserts), 1)

    def test_wrong_user_or_stale_confirmation_cannot_write(self):
        connection = DraftConnection()
        cursor = connection.cursor_obj
        cursor.draft_key = line_ledger.PREFIX + "a" * 16
        cursor.draft_value = json.dumps({"u": 1, "n": "午餐", "a": "300", "c": "", "t": 5,
                                         "p": 1, "m": "all", "v": 3, "e": int(time.time()) + 60})
        with patch("line_ledger.get_db_connection", return_value=connection), \
             patch("line_ledger._trip", return_value=TRIP), \
             patch("line_ledger._members", return_value=MEMBERS):
            self.assertIn("不屬於你的帳號", line_ledger.handle_postback("U2", f"lineledger:{'a'*16}:confirm:3"))
            self.assertIn("已變更", line_ledger.handle_postback("U1", f"lineledger:{'a'*16}:confirm:2"))
        self.assertEqual(cursor.expense_inserts, [])

    def test_changed_member_list_requires_new_confirmation(self):
        connection = DraftConnection()
        cursor = connection.cursor_obj
        cursor.draft_key = line_ledger.PREFIX + "c" * 16
        cursor.draft_value = json.dumps({"u": 1, "n": "午餐", "a": "300", "c": "", "t": 5,
                                         "p": 1, "m": "all", "h": line_ledger._members_fingerprint(MEMBERS),
                                         "v": 3, "e": int(time.time()) + 60})
        changed_members = MEMBERS + [{"user_id": 3, "name": "新旅伴"}]
        with patch("line_ledger.get_db_connection", return_value=connection), \
             patch("line_ledger._trip", return_value=TRIP), \
             patch("line_ledger._members", return_value=changed_members):
            reply = line_ledger.handle_postback("U1", f"lineledger:{'c'*16}:confirm:3")
        self.assertIn("名單已變動", reply[0])
        self.assertEqual(cursor.expense_inserts, [])

    def test_personal_foreign_currency_uses_converted_trip_amount(self):
        connection = DraftConnection()
        cursor = connection.cursor_obj
        cursor.draft_key = line_ledger.PREFIX + "d" * 16
        cursor.draft_value = json.dumps({"u": 1, "n": "咖啡", "a": "300", "c": "JPY", "t": 5,
                                         "p": 2, "m": "personal", "h": line_ledger._members_fingerprint(MEMBERS),
                                         "v": 3, "e": int(time.time()) + 60})
        with patch("line_ledger.get_db_connection", return_value=connection), \
             patch("line_ledger._trip", return_value=TRIP), \
             patch("line_ledger._members", return_value=MEMBERS), \
             patch("line_ledger.ledger.default_date", return_value=date(2026, 12, 1)), \
             patch("line_ledger.currency_rates.convert", return_value=Decimal("63.00")):
            reply = line_ledger.handle_postback("U1", f"lineledger:{'d'*16}:confirm:3")
        self.assertIn("JPY 300", reply)
        self.assertEqual(cursor.expense_inserts[0][4:8], ("personal", Decimal("300"), "JPY", date(2026, 12, 1)))
        self.assertEqual([(p[1], p[2], p[3]) for p in cursor.split_inserts],
                         [(2, Decimal("63.00"), "paid")])

    def test_expired_draft_does_not_write(self):
        connection = DraftConnection()
        cursor = connection.cursor_obj
        cursor.draft_key = line_ledger.PREFIX + "e" * 16
        cursor.draft_value = json.dumps({"u": 1, "n": "午餐", "a": "300", "c": "", "t": 5,
                                         "p": 1, "m": "all", "v": 3, "e": int(time.time()) - 1})
        with patch("line_ledger.get_db_connection", return_value=connection):
            reply = line_ledger.handle_postback("U1", f"lineledger:{'e'*16}:confirm:3")
        self.assertIn("超過 15 分鐘", reply)
        self.assertEqual(cursor.expense_inserts, [])

    def test_unaccepted_trip_cannot_be_selected(self):
        connection = DraftConnection()
        cursor = connection.cursor_obj
        cursor.draft_key = line_ledger.PREFIX + "b" * 16
        cursor.draft_value = json.dumps({"u": 1, "n": "午餐", "a": "300", "c": "", "t": 0,
                                         "p": 0, "m": "", "v": 0, "e": int(time.time()) + 60})
        with patch("line_ledger.get_db_connection", return_value=connection), patch("line_ledger._trip", return_value=None):
            self.assertIn("不是旅程成員", line_ledger.handle_postback("U1", f"lineledger:{'b'*16}:trip:5"))
        self.assertEqual(cursor.expense_inserts, [])

    def test_webhook_routes_ledger_postback_without_touching_votes(self):
        event = {"type": "postback", "replyToken": "reply", "source": {"type": "user", "userId": "U1"},
                 "postback": {"data": "lineledger:aaaaaaaaaaaaaaaa:confirm:3"}}
        with patch("blueprints.line_webhook.line_ledger.handle_postback", return_value="已記入") as ledger_reply, \
             patch("blueprints.line_webhook.line_votes.handle_postback") as votes, \
             patch("blueprints.line_webhook.line_messaging.reply_message") as send:
            handle_event(event)
        ledger_reply.assert_called_once()
        votes.assert_not_called()
        self.assertEqual(send.call_args.args[1], "已記入")

    def test_text_command_reaches_ledger_flow(self):
        with patch("line_commands.line_ledger.start", return_value="請選旅程") as start:
            self.assertEqual(line_commands.reply_for("U1", "記帳 午餐300"), "請選旅程")
        start.assert_called_once_with("U1", "記帳 午餐300")

    def test_unpaid_split_uses_trip_currency_in_line(self):
        cursor = MagicMock()
        cursor.fetchall.side_effect = [[], [{"expense_name": "午餐", "trip_currency": "TWD",
                                              "split_amount": Decimal("100.50"), "trip_name": "台北兩日遊",
                                              "payer_name": "主揪"}]]
        card = line_commands.todo_card(cursor, 2)
        contents = json.dumps(card, ensure_ascii=False)
        self.assertIn("TWD 100.5", contents)
        self.assertIn("t.currency AS trip_currency", cursor.execute.call_args_list[1].args[0])


if __name__ == "__main__":
    unittest.main()
