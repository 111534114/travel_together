"""Member-facing AI itinerary drafts. Suggestions are never bookings or live quotes."""

from datetime import date
import json
import random
import re
import time

import requests

import currency_rates

from config import ANTHROPIC_API_KEY, GEMINI_API_KEY


MODEL = "claude-haiku-4-5-20251001"
GEMINI_MODEL = "gemini-3.5-flash-lite"
GEMINI_503_RETRY_DELAYS = (2, 4)
ITEM_TYPES = {"attraction", "restaurant", "accommodation", "transport", "shopping", "meeting", "free_time", "other"}
TRANSPORT_METHODS = {"步行", "腳踏車", "自行車", "YouBike", "公車", "捷運／地鐵", "火車", "高鐵", "客運", "開車", "計程車", "飛機", "船"}
PLANNING_NEEDS = {
    "no_car": "不開車，優先安排大眾運輸可到達的地點",
    "with_senior": "同行有長輩，安排休息時間並避免過多階梯",
    "short_walk": "每段步行盡量不超過 15 分鐘",
    "rain_backup": "需要雨天可替換的室內備案",
}


def normalize_plan(payload, start_date, end_date):
    """Accept only bounded, schema-shaped suggestions before writing to the database."""
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        raise ValueError("AI 未回傳有效的行程草稿，請再試一次。")
    items = []
    for entry in payload["items"][:35]:
        if not isinstance(entry, dict):
            continue
        try:
            item_date = date.fromisoformat(str(entry.get("date", "")))
        except ValueError:
            continue
        if not start_date <= item_date <= end_date:
            continue
        item_type = str(entry.get("type", "other"))
        title = str(entry.get("title", "")).strip()[:150]
        if item_type not in ITEM_TYPES or not title:
            continue
        start_time = str(entry.get("start_time") or "").strip()
        if start_time and not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", start_time):
            start_time = ""
        try:
            cost = max(0.0, float(entry.get("estimated_cost") or 0))
        except (TypeError, ValueError):
            cost = 0.0
        # AI 給的是當地幣別金額（cost_currency），換算成新臺幣；認不得的幣別寧可留 0 也不要放錯的數字
        if cost and entry.get("cost_currency"):
            cost = currency_rates.convert(cost, str(entry["cost_currency"])) or 0.0
        cost = min(cost, 10_000_000)
        method = str(entry.get("transport_method") or "").strip()
        if method not in TRANSPORT_METHODS:
            method = ""
        try:
            minutes = int(entry.get("transport_minutes") or 0)
        except (TypeError, ValueError):
            minutes = 0
        minutes = minutes if method and 0 < minutes <= 240 else 0
        items.append({
            "date": item_date.isoformat(), "type": item_type, "title": title,
            "start_time": start_time or None,
            "address": str(entry.get("address") or "").strip()[:255] or None,
            "estimated_cost": round(cost),
            "notes": str(entry.get("notes") or "").strip()[:1000] or None,
            "recommendation_reason": str(entry.get("recommendation_reason") or "").strip()[:280] or None,
            "verification_note": str(entry.get("verification_note") or "").strip()[:280] or None,
            "transport_method": method or None, "transport_minutes": minutes,
        })
    if not items:
        raise ValueError("AI 草稿沒有可儲存的每日項目，請調整需求後重試。")
    return {"summary": str(payload.get("summary") or "").strip()[:1000], "items": items}


def itinerary_notes(item):
    """Keep new AI explanations in the existing itinerary notes column."""
    parts = []
    if item.get("recommendation_reason"):
        parts.append(f"推薦原因：{item['recommendation_reason']}")
    if item.get("verification_note"):
        parts.append(f"待確認：{item['verification_note']}")
    if item.get("notes"):
        parts.append(f"備註：{item['notes']}" if parts else item["notes"])
    return "\n".join(parts)[:1000] or None


def generate_plan(user_request, country, city, start_date, end_date, people_count, budget, low_carbon=False,
                  requirements=None):
    if not (GEMINI_API_KEY or ANTHROPIC_API_KEY):
        raise RuntimeError("尚未設定 GEMINI_API_KEY 或 ANTHROPIC_API_KEY，暫時無法使用 AI 規劃。")
    selected_needs = [PLANNING_NEEDS[key] for key in (requirements or []) if key in PLANNING_NEEDS]
    prompt = (
        "你是旅遊行程草稿助手。所有顯示給旅客的內容請使用繁體中文。只回傳 JSON 物件，不要 Markdown。"
        "格式：{\"summary\":\"...\",\"items\":[{\"date\":\"YYYY-MM-DD\","
        "\"type\":\"attraction|restaurant|accommodation|transport|shopping|meeting|free_time|other\","
        "\"title\":\"...\",\"start_time\":\"HH:MM 或空字串\",\"address\":\"...\","
        "\"estimated_cost\":6500,\"cost_currency\":\"JPY\",\"notes\":\"...\","
        "\"recommendation_reason\":\"...\",\"verification_note\":\"...\","
        "\"transport_method\":\"步行|腳踏車|公車|捷運／地鐵|火車|開車或空字串\","
        "\"transport_minutes\":15}]}。"
        "每一天安排景點、交通與住宿建議（當天往返可不排住宿），最多 35 筆。"
        f"estimated_cost 必填：這一項「全部 {people_count} 人合計」的參考花費，用當地幣別的數字（不要自己換算匯率），"
        "cost_currency 填該幣別的 ISO 代碼（日本 JPY、韓國 KRW、台灣 TWD、美國 USD、歐元區 EUR…），系統會自動換算成新臺幣；"
        "依當地一般行情估算（門票、一餐的平均消費、住宿一晚的房價、交通票價等）；"
        "真的免費（例如免門票的寺廟、公園、自由散步）才填 0。"
        "這是行前預算參考，不是即時報價，請在 notes 簡短寫出估算依據（例如「門票約 ¥2,000／人」）。"
        "不要捏造即時班次、空房或宣稱已訂位；不確定的內容在 notes 標示須自行查證。"
        "每一項都要填 recommendation_reason，具體說明為何符合旅客需求或旅程安排；"
        "每一項都要填 verification_note，說明尚未核實且出發前應自行確認的營業時間、價格、交通、無障礙等資訊；"
        "不得聲稱這些資訊已查證。若無特定資訊，請寫『營業時間、價格與交通請自行確認』。"
        "每個移動項目請填交通方式與到下一站的預估移動分鐘數；沒有移動則留空和 0。"
        + ("本次選擇低碳優先：同一天的景點盡量安排在相近區域，優先步行、腳踏車和大眾運輸；"
           "僅在合理可行時推薦，長距離或不安全路段不要強迫步行或騎車。"
           "在 notes 簡短說明交通建議，標示路線與時間仍需查證。" if low_carbon else "") +
        ("額外旅行條件：" + "；".join(selected_needs) + "。無法完全符合時請在對應項目的 verification_note 明確指出。"
         if selected_needs else "") +
        "summary 欄位只需要一兩句話描述這趟行程的主題與亮點（例如城市、天數、風格），"
        "不要提到日期或天數是怎麼決定的、是否跟旅客原本的要求一致——這個日期範圍是系統另外計算好的，"
        "不一定是旅客原文裡寫的日期，你看不出兩者差異的原因，不要臆測或在 summary 裡解釋，系統會另外告知旅客。"
        f"目的地：{country} {city}。系統安排的日期：{start_date} 到 {end_date}（已經是最終日期，直接照這個排即可）。人數：{people_count}。"
        f"總預算參考：{budget} TWD。旅客需求：{user_request}"
    )
    if GEMINI_API_KEY:
        for attempt in range(len(GEMINI_503_RETRY_DELAYS) + 1):
            try:
                response = requests.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent",
                    headers={"x-goog-api-key": GEMINI_API_KEY, "Content-Type": "application/json"},
                    json={"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                          "generationConfig": {"responseMimeType": "application/json", "maxOutputTokens": 8192}},
                    timeout=35,
                )
                if response.status_code == 503:
                    if attempt < len(GEMINI_503_RETRY_DELAYS):
                        time.sleep(GEMINI_503_RETRY_DELAYS[attempt] + random.uniform(0, 0.5))
                        continue
                    raise ValueError("Google AI 目前繁忙（503），已自動重試仍無法產生草稿。請稍後再試，已填內容會保留。")
                if response.status_code == 429:
                    raise ValueError("Google AI 使用額度或呼叫次數已達上限（429），請稍後再試或檢查額度。")
                response.raise_for_status()
                break
            except requests.Timeout as error:
                raise ValueError("Google AI 回應逾時，請稍後再試。") from error
            except requests.ConnectionError as error:
                raise ValueError("目前無法連線 Google AI，請檢查網路後重試。") from error
            except requests.HTTPError as error:
                status = error.response.status_code if error.response is not None else response.status_code
                raise ValueError(f"Google AI 回傳錯誤（HTTP {status}），請檢查服務設定後重試。") from error
        candidates = response.json().get("candidates", [])
        parts = candidates[0].get("content", {}).get("parts", []) if candidates else []
        content = "".join(part.get("text", "") for part in parts).strip()
    else:
        response = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": ANTHROPIC_API_KEY, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json={"model": MODEL, "max_tokens": 3500, "messages": [{"role": "user", "content": prompt}]},
            timeout=35,
        )
        response.raise_for_status()
        body = response.json()
        content = "".join(block.get("text", "") for block in body.get("content", []) if block.get("type") == "text").strip()
    if content.startswith("```"):
        content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.IGNORECASE).strip()
    try:
        payload = json.loads(content)
    except json.JSONDecodeError as error:
        raise ValueError("AI 未回傳可讀取的行程草稿，請再試一次。") from error
    return normalize_plan(payload, start_date, end_date)
