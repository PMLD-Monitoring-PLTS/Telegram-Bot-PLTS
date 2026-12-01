import os
import io
import logging
import requests
from datetime import datetime
from dotenv import load_dotenv
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ApplicationBuilder, CommandHandler, CallbackQueryHandler, ContextTypes

load_dotenv()

bot_token = os.getenv("Telegram_Bot_Token")
BACKEND_API_URL = os.getenv("BACKEND_API_URL", "http://localhost:3000/api/v1").rstrip("/")
SUPERADMIN_EMAIL = os.getenv("SUPERADMIN_EMAIL", "admin@plts.com")
SUPERADMIN_PASSWORD = os.getenv("SUPERADMIN_PASSWORD", "")
# Kunci untuk endpoint internal backend: daftar subscriber dan catatan pengiriman alert
SERVICE_API_KEY = os.getenv("SERVICE_API_KEY", "")

if not bot_token:
    raise ValueError("Telegram_Bot_Token belum diatur di file .env!")
if not SERVICE_API_KEY:
    raise ValueError("SERVICE_API_KEY belum diatur di file .env!")

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", 
    level=logging.INFO
)
# httpx mencatat URL lengkap yang memuat token bot; jangan sampai masuk log
logging.getLogger("httpx").setLevel(logging.WARNING)

CACHED_JWT_TOKEN = None
SERVICE_HEADERS = {"X-Service-Key": SERVICE_API_KEY}

#HELPER AUTENTIKASI JWT KE BACKEND 
def get_jwt_token(force_refresh: bool = False):
    global CACHED_JWT_TOKEN
    if CACHED_JWT_TOKEN and not force_refresh:
        return CACHED_JWT_TOKEN

    try:
        res = requests.post(
            f"{BACKEND_API_URL}/auth/login",
            json={"email": SUPERADMIN_EMAIL, "password": SUPERADMIN_PASSWORD},
            timeout=10
        )
        if res.status_code == 200:
            data = res.json()
            CACHED_JWT_TOKEN = data.get("access_token")
            return CACHED_JWT_TOKEN
        logging.error(f"Gagal login ke API ({res.status_code}): {res.text}")
    except Exception as e:
        logging.warning(f"API Backend belum terjangkau: {e}")
    return None

def api_get(endpoint: str, params: dict = None):
    token = get_jwt_token()
    if not token:
        return None

    headers = {"Authorization": f"Bearer {token}"}
    try:
        res = requests.get(f"{BACKEND_API_URL}{endpoint}", headers=headers, params=params, timeout=12)
    
        if res.status_code == 401:
            token = get_jwt_token(force_refresh=True)
            if not token:
                return None
            headers = {"Authorization": f"Bearer {token}"}
            res = requests.get(f"{BACKEND_API_URL}{endpoint}", headers=headers, params=params, timeout=12)
        return res
    except Exception as e:
        logging.warning(f"Request ke {endpoint} gagal: {e}")
        return None

#ENDPOINT INTERNAL (subscriber & pengiriman alert disimpan di backend, bukan di memori)
def internal(method: str, endpoint: str, **kwargs):
    try:
        res = requests.request(method, f"{BACKEND_API_URL}/internal{endpoint}", headers=SERVICE_HEADERS, timeout=10, **kwargs)
        if res.status_code >= 400:
            logging.error(f"Internal {method} {endpoint} gagal ({res.status_code}): {res.text}")
            return None
        return res.json()
    except Exception as e:
        logging.warning(f"Internal {method} {endpoint} gagal: {e}")
        return None

#FETCH DATA REALTIME (/telemetry/latest) 
def get_latest_telemetry():
    fallback_data = {
        "panel": {"voltage": 0.0, "current": 0.0, "power": 0.0},
        "beban": {"voltage": 0.0, "current": 0.0, "power": 0.0},
        "baterai": {"voltage": 0.0, "current": 0.0, "power": 0.0},
        "system_status": "offline",
        "last_updated": "-"
    }

    res = api_get("/telemetry/latest")
    if res and res.status_code == 200:
        body = res.json()
        if body.get("status") == "success" and "data" in body:
            return body["data"]

    return fallback_data

#FETCH FILE CSV (/telemetry/export/csv) 
def fetch_csv_report():
    res = api_get("/telemetry/export/csv")
    if res and res.status_code == 200:
        return io.BytesIO(res.content), "Success"
    elif res:
        return None, f"Error HTTP {res.status_code}"
    return None, "Backend API server is currently offline/unreachable"

#MENU
def get_status_keyboard():
    keyboard = [
        [
            InlineKeyboardButton("☀️ Solar Panel", callback_data="status_panel"),
            InlineKeyboardButton("💡 Load", callback_data="status_load"),
        ],
        [
            InlineKeyboardButton("🔋 Battery", callback_data="status_battery"),
            InlineKeyboardButton("📊 All Metrics", callback_data="status_all"),
        ],
        [
            InlineKeyboardButton("📥 Download CSV Report", callback_data="export_csv"),
        ]
    ]
    return InlineKeyboardMarkup(keyboard)

#COMMAND HANDLERS 
async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    registered = internal("PUT", f"/telegram/subscribers/{update.effective_chat.id}", json={"username": user.username})

    welcome_text = (
        f"Hello, {user.first_name}! 👋\n\n"
        f"Welcome to PLTS PMLD Monitoring Bot ☀️⚡\n"
        + ("Your chat is now registered for automated system alerts.\n\n" if registered else "⚠️ Failed to register for alerts, backend is unreachable. Try /start again later.\n\n") +
        f"📌 Available Commands:\n"
        f"• /status - Check real-time metrics (Panel, Load, Battery)\n"
        f"• /export - Download telemetry history report (.csv)\n"
        f"• /help - Usage guide & system documentation\n"
        f"• /stop - Stop receiving automated alerts\n\n"
        f"Use the menu button [/] next to the chat box for quick access."
    )
    await update.message.reply_text(welcome_text)

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    help_text = (
        "ℹ️ PLTS Monitoring System Guide\n\n"
        "1. /status\n"
        "Displays real-time electrical telemetry parameters from the backend API:\n"
        "• Solar Panel: Voltage, Input Current, Generated Power.\n"
        "• Load: Output Voltage, Current Consumption, Power Draw.\n"
        "• Battery: Voltage, Charge/Discharge Current, Battery Power.\n\n"
        "2. /export\n"
        "Downloads the last 7 days of telemetry history as a CSV file.\n\n"
        "3. Automated Alerts\n"
        "Monitors system thresholds automatically and notifies you on warning/critical events."
    )
    await update.message.reply_text(help_text)

async def stop_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if internal("DELETE", f"/telegram/subscribers/{update.effective_chat.id}") is None:
        await update.message.reply_text("❌ Failed to unsubscribe, backend is unreachable. Try again later.")
        return
    await update.message.reply_text("🔕 You will no longer receive automated alerts. Use /start to subscribe again.")

async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = "PLTS PMLD Telemetry Menu\nSelect the parameter category you want to check:"
    await update.message.reply_text(text, reply_markup=get_status_keyboard())

async def export_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    wait_msg = await update.message.reply_text("⏳ Downloading CSV report from server...")
    
    csv_file, status_msg = fetch_csv_report()
    if not csv_file:
        await wait_msg.edit_text(f"❌ Failed to download CSV report ({status_msg}).")
        return

    filename = f"telemetry_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    await update.message.reply_document(
        document=csv_file,
        filename=filename,
        caption="📊 PLTS Telemetry History Report (Last 7 Days)"
    )
    await wait_msg.delete()

#CALLBACK BUTTON HANDLER
async def button_click_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    choice = query.data

    if choice == "export_csv":
        await query.message.reply_text("⏳ Downloading CSV report from server...")
        csv_file, status_msg = fetch_csv_report()
        if not csv_file:
            await query.message.reply_text(f"❌ Failed to download CSV report ({status_msg}).")
            return
        filename = f"telemetry_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        await query.message.reply_document(
            document=csv_file,
            filename=filename,
            caption="📊 PLTS Telemetry History Report (Last 7 Days)"
        )
        return

    data = get_latest_telemetry()

    panel = data.get("panel", {})
    beban = data.get("beban", {})
    baterai = data.get("baterai", {})
    sys_status = str(data.get("system_status", "unknown")).upper()

    p_v = float(panel.get("voltage", 0.0))
    p_i_ma = float(panel.get("current", 0.0))
    p_i = p_i_ma / 1000.0
    p_w = float(panel.get("power", 0.0))
    
    l_v = float(beban.get("voltage", 0.0))
    l_i_ma = float(beban.get("current", 0.0))
    l_i = l_i_ma / 1000.0
    l_w = float(beban.get("power", 0.0))
    
    b_v = float(baterai.get("voltage", 0.0))
    b_i_ma = float(baterai.get("current", 0.0))
    b_i = b_i_ma / 1000.0
    b_w = float(baterai.get("power", 0.0))
    
    b_status = "Discharging 🔋" if b_i < 0 else "Charging ⚡"

    if choice == "status_panel":
        response_text = (
            "SOLAR PANEL METRICS\n"
            f"• Voltage : {p_v:.2f} V\n"
            f"• Current : {p_i:.2f} A ({p_i_ma:.1f} mA)\n"
            f"• Power   : {p_w:.2f} W\n"
            f"System Status: {sys_status}"
        )
    elif choice == "status_load":
        response_text = (
            "LOAD METRICS\n"
            f"• Voltage : {l_v:.2f} V\n"
            f"• Current : {l_i:.2f} A ({l_i_ma:.1f} mA)\n"
            f"• Power   : {l_w:.2f} W\n"
            f"System Status: {sys_status}"
        )
    elif choice == "status_battery":
        response_text = (
            "BATTERY METRICS\n"
            f"• Voltage : {b_v:.2f} V\n"
            f"• Current : {b_i:.2f} A ({b_i_ma:.1f} mA)\n"
            f"• Power   : {b_w:.2f} W\n"
            f"• Mode    : {b_status}\n"
            f"System Status: {sys_status}"
        )
    elif choice == "status_all":
        response_text = (
            "ALL REAL-TIME METRICS\n\n"
            "SOLAR PANEL\n"
            f"• Voltage : {p_v:.2f} V\n"
            f"• Current : {p_i:.2f} A ({p_i_ma:.1f} mA)\n"
            f"• Power   : {p_w:.2f} W\n\n"
            "LOAD\n"
            f"• Voltage : {l_v:.2f} V\n"
            f"• Current : {l_i:.2f} A ({l_i_ma:.1f} mA)\n"
            f"• Power   : {l_w:.2f} W\n\n"
            "BATTERY\n"
            f"• Voltage : {b_v:.2f} V\n"
            f"• Current : {b_i:.2f} A ({b_i_ma:.1f} mA)\n"
            f"• Power   : {b_w:.2f} W\n"
            f"• Mode    : {b_status}\n\n"
            f"System Status: {sys_status}"
        )

    await query.edit_message_text(
        text=response_text, 
        reply_markup=get_status_keyboard()
    )

#KIRIM ALERT BARU (backend mencatat alert mana yang sudah dikirim, jadi aman saat bot restart)
ALERT_UNITS = {
    "baterai.voltage": "V",
    "baterai.voltage_high": "V",
    "baterai.discharge_current": "mA",
    "beban.current": "mA",
    "device.offline": "min",
}

async def check_system_alerts(context: ContextTypes.DEFAULT_TYPE):
    pending = internal("GET", "/alerts/undelivered", params={"limit": 20})
    if not pending or not pending.get("data"):
        return
    subscribers = internal("GET", "/telegram/subscribers")
    if not subscribers or not subscribers.get("data"):
        return

    for item in pending["data"]:
        level = str(item.get("level", "warning")).upper()
        metric = item.get("metric", "-")
        unit = ALERT_UNITS.get(metric, "")
        alert_msg = (
            f"🚨 PLTS {level} ALERT 🚨\n\n"
            f"• Metric    : {metric}\n"
            f"• Value     : {item.get('value', '-')} {unit} (Limit: {item.get('threshold', '-')} {unit})\n"
            f"• Info      : {item.get('message', 'Parameter exceeded safe threshold.')}\n\n"
            "Use /status to check real-time system metrics."
        )
        for sub in subscribers["data"]:
            chat_id = sub["chat_id"]
            report = {"alert_id": item["id"], "chat_id": chat_id, "status": "delivered"}
            try:
                await context.bot.send_message(chat_id=chat_id, text=alert_msg)
            except Exception as e:
                logging.error(f"Failed to send alert to {chat_id}: {e}")
                report.update(status="failed", error_message=str(e)[:255])
            internal("POST", "/alerts/deliveries", json=report)

#MAIN PROGRAM 
if __name__ == "__main__":
    print("Starting PLTS Monitoring Telegram Bot...")
    
    app = ApplicationBuilder().token(bot_token).build()

    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("status", status_command))
    app.add_handler(CommandHandler("export", export_command))
    app.add_handler(CommandHandler("stop", stop_command))
    app.add_handler(CallbackQueryHandler(button_click_handler))
    
    if app.job_queue:
        app.job_queue.run_repeating(check_system_alerts, interval=30, first=10)
    
    app.run_polling()