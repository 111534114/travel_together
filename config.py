import os  # 匯入作業系統相關功能，用來讀取環境變數

from dotenv import load_dotenv  # 匯入 dotenv，用來讀取本機的 .env 檔案(不會進 git)

load_dotenv()  # 載入 .env 檔案裡設定的環境變數(檔案不存在也不會報錯)

# 本機開發可沿用原本的預設值；對外開放前請在 .env 設定專用資料庫帳號。
DB_CONFIG = {
    "host": os.environ.get("DB_HOST", "localhost"),
    "port": int(os.environ.get("DB_PORT", "3306")),
    "user": os.environ.get("DB_USER", "root"),
    "password": os.environ.get("DB_PASSWORD", ""),
    "database": os.environ.get("DB_NAME", "travel_together"),
    "use_pure": True,
}

# 對外服務時須在 .env 設定固定且隨機的金鑰，不能將金鑰提交到 Git。
FLASK_SECRET_KEY = os.environ.get("FLASK_SECRET_KEY", "")

# Google Places API 金鑰，用來批次匯入 Google 地圖景點資料
# 請在專案根目錄建立 .env 檔案，寫入一行：GOOGLE_MAPS_API_KEY=你的金鑰
# .env 已經被 .gitignore 排除，不會被提交到 GitHub
GOOGLE_MAPS_API_KEY = os.environ.get("GOOGLE_MAPS_API_KEY", "")
# 行程頁地圖用的金鑰會出現在網頁原始碼裡，建議另外建一把只開「Maps JavaScript API」、並限制網站網址(HTTP referrer)的金鑰：
# GOOGLE_MAPS_BROWSER_KEY=你的瀏覽器金鑰；沒有設定時先沿用 GOOGLE_MAPS_API_KEY。
GOOGLE_MAPS_BROWSER_KEY = os.environ.get("GOOGLE_MAPS_BROWSER_KEY", "") or GOOGLE_MAPS_API_KEY

# Claude API(Anthropic)金鑰，用來提供 AI 助理對話功能
# 請在 .env 檔案裡新增一行：ANTHROPIC_API_KEY=你的金鑰
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")

# 中央氣象署開放資料平台授權碼，用來提供訪客頁面的台灣縣市天氣預報功能
# 請到 https://opendata.cwa.gov.tw 註冊會員取得授權碼，並在 .env 檔案裡新增一行：CWA_API_KEY=你的授權碼
CWA_API_KEY = os.environ.get("CWA_API_KEY", "")

# Google 登入 OAuth 設定
# 重新導向 URI：http://127.0.0.1:5000/auth/google/callback
GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "")

# LINE Login Channel 設定（不是 Messaging API 官方帳號）
# Callback URL：http://127.0.0.1:5000/auth/line/callback
LINE_CHANNEL_ID = os.environ.get("LINE_CHANNEL_ID", "")
LINE_CHANNEL_SECRET = os.environ.get("LINE_CHANNEL_SECRET", "")

# LINE 官方帳號 Messaging API 設定（和上面的 LINE Login 是不同 channel，但要在同一個 Provider 底下，
# 這樣同一位使用者在兩邊拿到的 userId 才會相同，資料庫的 line_sub 才能直接拿來推播）
# Webhook URL：https://你的公開網址/line/webhook
LINE_BOT_CHANNEL_SECRET = os.environ.get("LINE_BOT_CHANNEL_SECRET", "")
LINE_BOT_ACCESS_TOKEN = os.environ.get("LINE_BOT_ACCESS_TOKEN", "")
# 官方帳號的 Basic ID（例如 @861vahjn，不是機密），用來產生網站上的加好友連結與 QR Code
LINE_BOT_BASIC_ID = os.environ.get("LINE_BOT_BASIC_ID", "")

# 寄送「忘記密碼」重設信用的 SMTP 設定
# 例如用 Gmail：SMTP_HOST=smtp.gmail.com、SMTP_PORT=587，SMTP_USERNAME 是你的 Gmail，
# SMTP_PASSWORD 要用 Google 帳戶設定的「應用程式密碼」，不是你平常登入 Gmail 的密碼。
# 請在 .env 檔案裡新增：SMTP_HOST / SMTP_PORT / SMTP_USERNAME / SMTP_PASSWORD / SMTP_FROM_EMAIL
SMTP_HOST = os.environ.get("SMTP_HOST", "")
try:
    SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
except ValueError:
    SMTP_PORT = 587
SMTP_USERNAME = os.environ.get("SMTP_USERNAME", "")
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
SMTP_FROM_EMAIL = os.environ.get("SMTP_FROM_EMAIL") or SMTP_USERNAME  # 留空時改用 SMTP_USERNAME

try:
    TRIP_REMINDER_HOUR = max(0, min(23, int(os.environ.get("TRIP_REMINDER_HOUR", "9"))))
except ValueError:
    TRIP_REMINDER_HOUR = 9
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")

# LIFF（在 LINE 裡打開網頁自動登入）：LINE Developers → LINE Login channel → LIFF 分頁建立後取得的 LIFF ID
# Endpoint URL 請填：https://你的公開網址/liff
LIFF_ID = os.environ.get("LIFF_ID", "")

# Optional live flight-search providers; without credentials, use local flight data.
AMADEUS_API_KEY = os.environ.get("AMADEUS_API_KEY", "")
AMADEUS_API_SECRET = os.environ.get("AMADEUS_API_SECRET", "")
SERPAPI_API_KEY = os.environ.get("SERPAPI_API_KEY", "")
SERPAPI_HOTELS_API_KEY = os.environ.get("SERPAPI_HOTELS_API_KEY", "")  # 住宿搜尋專用的 SerpApi 金鑰(跟機票分開，額度各自計算)

# Optional live THSR/TRA timetable and fare provider (交通部 TDX); without credentials, use local train data.
TDX_CLIENT_ID = os.environ.get("TDX_CLIENT_ID", "")
TDX_CLIENT_SECRET = os.environ.get("TDX_CLIENT_SECRET", "")
