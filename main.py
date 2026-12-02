import os
import re
import io
import html
import logging
import requests
from datetime import datetime, time, timedelta, timezone
from dotenv import load_dotenv
from telegram import BotCommand, Update, InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto
from telegram.error import NetworkError
from telegram.ext import ApplicationBuilder, CommandHandler, CallbackQueryHandler, ContextTypes

load_dotenv()

bot_token = os.getenv("Telegram_Bot_Token")
BACKEND_API_URL = os.getenv("BACKEND_API_URL", "http://localhost:3000/api/v1").rstrip("/")
SUPERADMIN_EMAIL = os.getenv("SUPERADMIN_EMAIL", "admin@plts.com")
SUPERADMIN_PASSWORD = os.getenv("SUPERADMIN_PASSWORD", "")
# Kunci untuk endpoint internal backend: daftar subscriber dan catatan pengiriman alert
SERVICE_API_KEY = os.getenv("SERVICE_API_KEY", "")
# Service renderer membuat kartu PNG (status, alert, laporan harian) dari ilustrasi dashboard
RENDERER_URL = os.getenv("RENDERER_URL", "http://localhost:4000").rstrip("/")
# Alamat publik dashboard; kosong = tombol "Buka dashboard" tidak ditampilkan (link localhost tidak bisa dibuka dari HP)
DASHBOARD_URL = os.getenv("DASHBOARD_URL", "").rstrip("/")
# Chat tim pengelola (dipisah koma). Siapa pun boleh /start dan menerima alert, tapi ekspor CSV
# dan "Tandai dilihat" hanya untuk tim, karena bot memakai akun admin ke backend.
TEAM_CHAT_IDS = {int(x) for x in os.getenv("TELEGRAM_ADMIN_CHAT_IDS", "").replace(" ", "").split(",") if x.lstrip("-").isdigit()}
WIB = timezone(timedelta(hours=7))
DAILY_REPORT_AT = time(18, 30, tzinfo=WIB)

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
# Job cek alert jalan tiap 30 detik; log INFO-nya hanya bising
logging.getLogger("apscheduler").setLevel(logging.WARNING)
logger = logging.getLogger("solarpulse")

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

def api_post(endpoint: str):
    token = get_jwt_token()
    if not token:
        return None
    try:
        res = requests.post(f"{BACKEND_API_URL}{endpoint}", headers={"Authorization": f"Bearer {token}"}, timeout=12)
        if res.status_code == 401 and get_jwt_token(force_refresh=True):
            res = requests.post(f"{BACKEND_API_URL}{endpoint}", headers={"Authorization": f"Bearer {get_jwt_token()}"}, timeout=12)
        return res
    except Exception as e:
        logging.warning(f"POST {endpoint} gagal: {e}")
        return None

#KARTU GAMBAR DARI RENDERER
def render_png(path: str, params: dict = None):
    """PNG dari renderer, atau None bila renderer tidak tersedia (bot lalu mengirim teks saja)."""
    try:
        res = requests.get(f"{RENDERER_URL}{path}", headers=SERVICE_HEADERS, params=params, timeout=20)
        if res.status_code == 200:
            return io.BytesIO(res.content)
        logging.warning(f"Renderer {path} membalas {res.status_code}")
    except Exception as e:
        logging.warning(f"Renderer {path} gagal: {e}")
    return None

def fmt(value, digits=2):
    """Angka gaya Indonesia: koma desimal, titik ribuan."""
    s = f"{float(value):,.{digits}f}"
    return s.replace(",", "_").replace(".", ",").replace("_", ".")

def dashboard_button(label: str, path: str = "/"):
    return [InlineKeyboardButton(label, url=f"{DASHBOARD_URL}{path}")] if DASHBOARD_URL else []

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

#STATUS: kartu gambar + tombol
def status_keyboard():
    rows = [
        [InlineKeyboardButton("🔄 Perbarui", callback_data="refresh_status"), InlineKeyboardButton("📥 Unduh CSV", callback_data="export_csv")],
    ]
    link = dashboard_button("Buka dashboard")
    if link:
        rows.append(link)
    return InlineKeyboardMarkup(rows)

STATUS_LABEL = {"normal": "Normal", "warning": "Peringatan", "critical": "Kritis", "offline": "Tidak ada data"}

def status_caption(data: dict) -> str:
    panel, beban, baterai = data.get("panel", {}), data.get("beban", {}), data.get("baterai", {})
    batt_ma = float(baterai.get("current", 0))
    arah = "mengisi" if batt_ma >= 100 else "mengosongkan" if batt_ma <= -100 else "diam"
    status = str(data.get("system_status", "offline"))
    when = data.get("last_updated", "-")
    try:
        when = datetime.fromisoformat(when).astimezone(WIB).strftime("%d/%m %H.%M WIB")
    except (TypeError, ValueError):
        pass
    return (
        f"<b>Status: {STATUS_LABEL.get(status, status)}</b>\n"
        f"Panel {fmt(panel.get('power', 0))} W, beban {fmt(beban.get('power', 0))} W\n"
        f"Aki {fmt(baterai.get('voltage', 0))} V, {arah} ({fmt(batt_ma, 0)} mA)\n"
        f"<i>Data {html.escape(str(when))}</i>"
    )

async def send_status(chat_id: int, context: ContextTypes.DEFAULT_TYPE):
    data = get_latest_telemetry()
    photo = render_png("/status.png")
    if photo:
        await context.bot.send_photo(chat_id=chat_id, photo=photo, caption=status_caption(data), parse_mode="HTML", reply_markup=status_keyboard())
    else:
        await context.bot.send_message(chat_id=chat_id, text=status_caption(data), parse_mode="HTML", reply_markup=status_keyboard())

#COMMAND HANDLERS 
async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    registered = internal("PUT", f"/telegram/subscribers/{update.effective_chat.id}", json={"username": user.username})

    welcome_text = (
        f"Halo, {html.escape(user.first_name or '')}! 👋\n\n"
        "Selamat datang di bot SolarPulse, pemantau PLTS ☀️\n"
        + ("Chat ini sudah terdaftar untuk menerima peringatan otomatis dan laporan harian.\n\n" if registered else "⚠️ Gagal mendaftar, backend tidak terjangkau. Coba /start lagi nanti.\n\n") +
        "📌 Perintah:\n"
        "• /status - Kondisi sekarang (gambar + angka)\n"
        "• /laporan - Laporan energi hari ini\n"
        "• /export - Unduh riwayat 7 hari (.csv)\n"
        "• /stop - Berhenti menerima peringatan\n"
        "• /help - Panduan"
    )
    await update.message.reply_text(welcome_text)

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    help_text = (
        "ℹ️ Panduan bot SolarPulse\n\n"
        "/status\nGambar kondisi PLTS sekarang: panel, beban, dan aki, lengkap dengan cuaca. Tekan 🔄 Perbarui untuk mengganti gambar dengan data terbaru.\n\n"
        "/laporan\nGrafik daya hari ini dan energi yang dihasilkan serta dipakai. Dikirim otomatis tiap pukul 18.30 WIB.\n\n"
        "/export\nRiwayat 7 hari terakhir dalam format CSV.\n\n"
        "Peringatan otomatis\nDikirim saat aki, arus, atau perangkat melewati batas. Tekan ✅ Tandai dilihat setelah ditangani."
    )
    await update.message.reply_text(help_text)

async def stop_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if internal("DELETE", f"/telegram/subscribers/{update.effective_chat.id}") is None:
        await update.message.reply_text("❌ Gagal berhenti berlangganan, backend tidak terjangkau. Coba lagi nanti.")
        return
    await update.message.reply_text("🔕 Kamu tidak akan menerima peringatan lagi. Kirim /start untuk berlangganan lagi.")

async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await send_status(update.effective_chat.id, context)

async def report_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await send_daily_report(context, [update.effective_chat.id])

def is_team(update: Update) -> bool:
    user, chat = update.effective_user, update.effective_chat
    return (user is not None and user.id in TEAM_CHAT_IDS) or (chat is not None and chat.id in TEAM_CHAT_IDS)


TEAM_ONLY = "🔒 Hanya tim pengelola PLTS yang bisa melakukan ini."


async def export_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_team(update):
        await update.message.reply_text(TEAM_ONLY)
        return
    wait_msg = await update.message.reply_text("⏳ Mengunduh CSV dari server...")
    csv_file, status_msg = fetch_csv_report()
    if not csv_file:
        await wait_msg.edit_text(f"❌ CSV gagal diunduh ({status_msg}).")
        return
    filename = f"telemetry_{datetime.now(WIB).strftime('%Y%m%d_%H%M%S')}.csv"
    await update.message.reply_document(document=csv_file, filename=filename, caption="📊 Riwayat telemetri PLTS, 7 hari terakhir")
    await wait_msg.delete()

#CALLBACK BUTTON HANDLER
async def button_click_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    choice = query.data or ""

    if choice == "refresh_status":
        # Ganti gambar di pesan yang sama, bukan kirim pesan baru
        data = get_latest_telemetry()
        photo = render_png("/status.png")
        if photo and query.message.photo:
            await query.edit_message_media(InputMediaPhoto(photo, caption=status_caption(data), parse_mode="HTML"), reply_markup=status_keyboard())
        else:
            await query.message.reply_text(status_caption(data), parse_mode="HTML", reply_markup=status_keyboard())
        await query.answer("Diperbarui")
        return

    if choice.startswith("ack:"):
        if not is_team(update):
            await query.answer(TEAM_ONLY, show_alert=True)
            return
        alert_id = choice.split(":", 1)[1]
        if not re.fullmatch(r"alrt_\d+", alert_id):
            await query.answer()
            return
        # Nama Telegram orang yang menekan tombol dicatat di backend (dashboard menampilkannya)
        tapper = query.from_user
        name = tapper.full_name or (f"@{tapper.username}" if tapper.username else "Telegram")
        res = internal("POST", f"/alerts/{alert_id}/ack", json={"name": name})
        if not res:
            await query.answer("Gagal menandai, coba lagi", show_alert=True)
            return
        item = res.get("data", {})
        who = html.escape(item.get("acknowledged_by") or name)
        when = datetime.now(WIB).strftime("%H.%M")
        caption = (query.message.caption_html or "") + f"\n\n✅ Dilihat oleh {who} pukul {when} WIB"
        # Tombol "Tandai dilihat" dihapus, tombol lain tetap
        keyboard = query.message.reply_markup.inline_keyboard if query.message.reply_markup else []
        rows = [[b for b in row if not (b.callback_data or "").startswith("ack:")] for row in keyboard]
        await query.edit_message_caption(caption=caption, parse_mode="HTML", reply_markup=InlineKeyboardMarkup([r for r in rows if r]))
        await query.answer("Ditandai dilihat")
        return

    if choice == "export_csv" and not is_team(update):
        await query.answer(TEAM_ONLY, show_alert=True)
        return
    await query.answer()
    if choice == "export_csv":
        await query.message.reply_text("⏳ Mengunduh CSV dari server...")
        csv_file, status_msg = fetch_csv_report()
        if not csv_file:
            await query.message.reply_text(f"❌ CSV gagal diunduh ({status_msg}).")
            return
        filename = f"telemetry_{datetime.now(WIB).strftime('%Y%m%d_%H%M%S')}.csv"
        await query.message.reply_document(document=csv_file, filename=filename, caption="📊 Riwayat telemetri PLTS, 7 hari terakhir")

#KIRIM ALERT BARU (backend mencatat alert mana yang sudah dikirim, jadi aman saat bot restart)
ALERT_UNITS = {
    "baterai.voltage": "V",
    "baterai.voltage_high": "V",
    "baterai.discharge_current": "mA",
    "beban.current": "mA",
    "device.offline": "menit",
}
METRIC_LABEL = {
    "baterai.voltage": "Tegangan aki rendah",
    "baterai.voltage_high": "Tegangan aki terlalu tinggi",
    "baterai.discharge_current": "Arus discharge aki",
    "beban.current": "Arus beban",
    "device.offline": "Perangkat offline",
}

def alert_caption(item: dict) -> str:
    level = "🔴 KRITIS" if item.get("level") == "critical" else "🟠 PERINGATAN"
    metric = item.get("metric", "-")
    unit = ALERT_UNITS.get(metric, "")
    digits = 2 if unit == "V" else 0
    try:
        start = datetime.fromisoformat(item["timestamp"]).astimezone(WIB).strftime("%H.%M WIB")
    except (KeyError, ValueError):
        start = "-"
    return (
        f"<b>{level}: {html.escape(METRIC_LABEL.get(metric, metric))}</b>\n"
        f"Nilai {fmt(item.get('value', 0), digits)} {unit}, batas {fmt(item.get('threshold', 0), digits)} {unit}\n"
        f"Mulai {start}\n\n"
        "Gambar menunjukkan kondisi sistem saat ini."
    )

def alert_keyboard(item: dict):
    rows = [[InlineKeyboardButton("✅ Tandai dilihat", callback_data=f"ack:{item['id']}"), InlineKeyboardButton("🔄 Kondisi terbaru", callback_data="refresh_status")]]
    link = dashboard_button("Buka log alert", "/alert")
    if link:
        rows.append(link)
    return InlineKeyboardMarkup(rows)

async def check_system_alerts(context: ContextTypes.DEFAULT_TYPE):
    pending = internal("GET", "/alerts/undelivered", params={"limit": 20})
    if not pending or not pending.get("data"):
        return
    subscribers = internal("GET", "/telegram/subscribers")
    if not subscribers or not subscribers.get("data"):
        return

    for item in pending["data"]:
        photo_bytes = render_png("/alert.png", {"id": item["id"]})
        for sub in subscribers["data"]:
            chat_id = sub["chat_id"]
            report = {"alert_id": item["id"], "chat_id": chat_id, "status": "delivered"}
            try:
                if photo_bytes:
                    photo_bytes.seek(0)
                    await context.bot.send_photo(chat_id=chat_id, photo=io.BytesIO(photo_bytes.getvalue()), caption=alert_caption(item), parse_mode="HTML", reply_markup=alert_keyboard(item))
                else:
                    await context.bot.send_message(chat_id=chat_id, text=alert_caption(item), parse_mode="HTML", reply_markup=alert_keyboard(item))
            except Exception as e:
                logging.error(f"Failed to send alert to {chat_id}: {e}")
                report.update(status="failed", error_message=str(e)[:255])
            internal("POST", "/alerts/deliveries", json=report)

#LAPORAN HARIAN
async def send_daily_report(context: ContextTypes.DEFAULT_TYPE, chat_ids=None):
    if chat_ids is None:
        subscribers = internal("GET", "/telegram/subscribers")
        chat_ids = [s["chat_id"] for s in (subscribers or {}).get("data", [])]
    if not chat_ids:
        return
    photo = render_png("/daily.png")
    caption = f"<b>Laporan PLTS {datetime.now(WIB).strftime('%d/%m/%Y')}</b>\nGrafik daya hari ini beserta energi panel dan beban."
    link = dashboard_button("Buka riwayat", "/riwayat?preset=today")
    markup = InlineKeyboardMarkup([link]) if link else None
    for chat_id in chat_ids:
        try:
            if photo:
                await context.bot.send_photo(chat_id=chat_id, photo=io.BytesIO(photo.getvalue()), caption=caption, parse_mode="HTML", reply_markup=markup)
            else:
                await context.bot.send_message(chat_id=chat_id, text=caption + "\n\n(Gambar laporan sedang tidak tersedia.)", parse_mode="HTML", reply_markup=markup)
        except Exception as e:
            logging.error(f"Failed to send report to {chat_id}: {e}")

async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    # Internet putus sesaat: polling pulih sendiri, cukup satu baris log tanpa traceback
    if isinstance(context.error, NetworkError):
        logger.warning("Koneksi ke Telegram gagal sementara: %s", context.error)
        return
    logger.error("Error tak tertangani", exc_info=context.error)


async def set_commands(app):
    # Menu "/" di Telegram; menimpa daftar lama dari BotFather setiap bot start
    await app.bot.set_my_commands([
        BotCommand("status", "Kondisi PLTS sekarang (gambar)"),
        BotCommand("laporan", "Laporan energi hari ini"),
        BotCommand("export", "Unduh riwayat 7 hari (.csv)"),
        BotCommand("help", "Panduan"),
        BotCommand("start", "Daftar notifikasi"),
        BotCommand("stop", "Berhenti menerima notifikasi"),
    ])


async def daily_report_job(context: ContextTypes.DEFAULT_TYPE):
    await send_daily_report(context)

#MAIN PROGRAM 
if __name__ == "__main__":
    print("Starting PLTS Monitoring Telegram Bot...")

    app = ApplicationBuilder().token(bot_token).post_init(set_commands).build()

    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("status", status_command))
    app.add_handler(CommandHandler("laporan", report_command))
    app.add_handler(CommandHandler("export", export_command))
    app.add_handler(CommandHandler("stop", stop_command))
    app.add_handler(CallbackQueryHandler(button_click_handler))
    app.add_error_handler(error_handler)

    if app.job_queue:
        app.job_queue.run_repeating(check_system_alerts, interval=10, first=10)
        app.job_queue.run_daily(daily_report_job, time=DAILY_REPORT_AT)

    app.run_polling()
