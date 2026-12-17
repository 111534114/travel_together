from flask import Blueprint, abort, request  # 匯入 Flask 藍圖、中止請求、取得請求內容

import line_messaging  # 匯入 LINE 官方帳號共用工具
import line_commands
import line_votes  # 匯入 LINE 投票（投票卡片按鈕的 postback 處理）
import line_ledger  # LINE 記帳卡片按鈕
import line_photos  # LINE 傳照片進行程相簿
import line_places  # 匯入傳位置找附近景點
import line_travel_assistant  # 匯入站內餐廳查詢與旅遊問答

line_webhook_bp = Blueprint("line_webhook", __name__)  # 建立 LINE 官方帳號 webhook 藍圖

UNLINKED_HINT = (
    "歡迎加入 Travel Together！\n"
    "請到網站個人資料頁按「綁定 LINE」，或使用「LINE 登入」，接收行程通知。"
)


# Webhook URL 請填：https://你的公開網址/line/webhook（本機開發可用 ngrok 產生 HTTPS 網址）
@line_webhook_bp.route("/line/webhook", methods=["POST"])
def webhook():
    body = request.get_data()  # 簽章是對原始內容計算的，必須用未經解析的位元組
    if not line_messaging.verify_signature(body, request.headers.get("X-Line-Signature", "")):
        abort(400)

    payload = request.get_json(silent=True) or {}
    for event in payload.get("events", []):  # LINE Console 按 Verify 時 events 會是空陣列
        try:
            handle_event(event)
        except Exception as error:  # 單一事件失敗不影響其他事件，也避免 LINE 一直重送
            print("處理 LINE 事件失敗：", error)
    return "OK"


def handle_event(event):
    source = event.get("source", {})
    line_sub = source.get("userId")
    if source.get("type") != "user" or not line_sub:  # 只處理一對一聊天，群組事件略過
        return

    event_type = event.get("type")
    if event_type == "follow":  # 加好友或解除封鎖
        linked = line_messaging.set_friend_status(line_sub, True)
        if not linked and event.get("replyToken"):
            line_messaging.reply_text(event["replyToken"], UNLINKED_HINT)
    elif event_type == "unfollow":  # 封鎖官方帳號（此事件沒有 replyToken）
        line_messaging.set_friend_status(line_sub, False)
    elif event_type == "postback" and event.get("replyToken"):
        # 卡片上的按鈕：投票（vote:{vote_id}:{choice}）、景點加入行程（addplace:{attraction_id}:{trip_id}，日期在 params）
        postback = event.get("postback", {})
        reply = (line_ledger.handle_postback(line_sub, postback.get("data"))
                 or line_photos.handle_postback(line_sub, postback.get("data"))
                 or line_votes.handle_postback(line_sub, postback.get("data"))
                 or line_places.handle_postback(line_sub, postback.get("data"), postback.get("params")))
        if reply:
            line_messaging.reply_message(event["replyToken"], reply, quick_replies=line_commands.QUICK_REPLIES)
    elif event_type == "message" and event.get("replyToken"):
        # 圖文選單的「文字」按鈕和使用者打字都會走這裡；看不懂的文字、貼圖、圖片等回覆使用說明提示
        message = event.get("message", {})
        if message.get("type") == "text":
            reply = line_commands.reply_for(line_sub, message.get("text"))
        elif message.get("type") == "image":  # 傳照片：存進行程相簿；連續傳多張時只有第一張會回覆
            reply = line_photos.handle_image(line_sub, message.get("id"))
            if reply:
                line_messaging.reply_message(event["replyToken"], reply, quick_replies=line_commands.QUICK_REPLIES)
            return
        elif message.get("type") == "location":  # 傳送位置資訊：同時找附近餐廳與景點
            latitude, longitude = message.get("latitude"), message.get("longitude")
            food = line_travel_assistant.nearby_restaurants_reply(latitude, longitude)
            attractions = line_places.nearby_reply(line_sub, latitude, longitude)
            reply = [food] + (attractions if isinstance(attractions, list) else [attractions])
        else:
            reply = line_commands.unknown_text()
        line_messaging.reply_message(event["replyToken"], reply, quick_replies=line_commands.QUICK_REPLIES)

