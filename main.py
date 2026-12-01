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
SUPERADMIN_PASSWORD = os.getenv("SUPERADMIN_PASSWORD", "Admin@PLTS2026!")

if not bot_token:
    raise ValueError("Telegram_Bot_Token belum diatur di file .env!")

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", 
    level=logging.INFO
)

SUBSCRIBED_CHAT_IDS = set()
CACHED_JWT_TOKEN = None
SENT_ALERT_IDS = set()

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
    SUBSCRIBED_CHAT_IDS.add(update.effective_chat.id)

    welcome_text = (
        f"Hello, {user.first_name}! 👋\n\n"
        f"Welcome to PLTS PMLD Monitoring Bot ☀️⚡\n"
        f"Your chat is now registered for automated system alerts.\n\n"
        f"📌 Available Commands:\n"
        f"• /status - Check real-time metrics (Panel, Load, Battery)\n"
        f"• /export - Download telemetry history report (.csv)\n"
        f"• /help - Usage guide & system documentation\n\n"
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

async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    SUBSCRIBED_CHAT_IDS.add(update.effective_chat.id)
    text = "PLTS PMLD Telemetry Menu\nSelect the parameter category you want to check:"
    await update.message.reply_text(text, reply_markup=get_status_keyboard())

async def export_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    SUBSCRIBED_CHAT_IDS.add(update.effective_chat.id)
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
    SUBSCRIBED_CHAT_IDS.add(query.message.chat_id)
    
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

#CHECK ALERTS LOG (/alerts/log)
async def check_system_alerts(context: ContextTypes.DEFAULT_TYPE):
    if not SUBSCRIBED_CHAT_IDS:
        return

    res = api_get("/alerts/log", params={"limit": 5})
    if not res or res.status_code != 200:
        return

    body = res.json()
    alerts = body.get("data", {}).get("alerts", [])

    if not SENT_ALERT_IDS and alerts:
        for item in alerts:
            if item.get("id"):
                SENT_ALERT_IDS.add(item["id"])
        return

    for item in reversed(alerts):
        alert_id = item.get("id")
        if not alert_id or alert_id in SENT_ALERT_IDS:
            continue

        SENT_ALERT_IDS.add(alert_id)
        level = str(item.get("level", "warning")).upper()
        metric = item.get("metric", "-")
        value = item.get("value", "-")
        threshold = item.get("threshold", "-")
        message = item.get("message", "Parameter exceeded safe threshold.")

        alert_msg = (
            f"🚨 PLTS {level} ALERT 🚨\n\n"
            f"• Metric    : {metric}\n"
            f"• Value     : {value} (Limit: {threshold})\n"
            f"• Info      : {message}\n\n"
            "Use /status to check real-time system metrics."
        )

        for chat_id in list(SUBSCRIBED_CHAT_IDS):
            try:
                await context.bot.send_message(chat_id=chat_id, text=alert_msg)
            except Exception as e:
                logging.error(f"Failed to send alert to {chat_id}: {e}")

#MAIN PROGRAM 
if __name__ == "__main__":
    print("Starting PLTS Monitoring Telegram Bot...")
    
    app = ApplicationBuilder().token(bot_token).build()

    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("status", status_command))
    app.add_handler(CommandHandler("export", export_command))
    app.add_handler(CallbackQueryHandler(button_click_handler))
    
    if app.job_queue:
        app.job_queue.run_repeating(check_system_alerts, interval=30, first=10)
    
    app.run_polling()