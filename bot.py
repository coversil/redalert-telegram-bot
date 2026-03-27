import asyncio
import json
import os
import logging
from pathlib import Path
from dotenv import load_dotenv
import socketio
from telegram import Update, Bot
from telegram.ext import Application, CommandHandler, ContextTypes

load_dotenv()

# --- Configuration ---
REDALERT_API_KEY = os.getenv("REDALERT_API_KEY")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
USE_TEST_SERVER = os.getenv("USE_TEST_SERVER", "false").lower() == "true"

SUBSCRIBERS_FILE = Path(__file__).parent / "subscribers.json"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger(__name__)

# --- Subscribers management ---
def load_subscribers() -> set:
    """Load subscriber chat IDs from file."""
    if SUBSCRIBERS_FILE.exists():
        try:
            data = json.loads(SUBSCRIBERS_FILE.read_text())
            return set(data)
        except Exception:
            return set()
    return set()


def save_subscribers(subs: set):
    """Save subscriber chat IDs to file."""
    SUBSCRIBERS_FILE.write_text(json.dumps(list(subs)))


subscribers: set = load_subscribers()

# --- Alert type emoji mapping ---
ALERT_EMOJI = {
    "missiles": "\U0001F6A8",           # 🚨
    "radiologicalEvent": "\u2622\ufe0f", # ☢️
    "earthQuake": "\U0001F30D",          # 🌍
    "tsunami": "\U0001F30A",             # 🌊
    "hostileAircraftIntrusion": "\u2708\ufe0f",  # ✈️
    "hazardousMaterials": "\u2623\ufe0f", # ☣️
    "terroristInfiltration": "\u26a0\ufe0f",     # ⚠️
    "newsFlash": "\U0001F4E2",           # 📢
    "endAlert": "\u2705",                # ✅
    # Drills
    "missilesDrill": "\U0001F6A8 [תרגיל]",
    "radiologicalEventDrill": "\u2622\ufe0f [תרגיל]",
    "earthQuakeDrill": "\U0001F30D [תרגיל]",
    "tsunamiDrill": "\U0001F30A [תרגיל]",
    "hostileAircraftIntrusionDrill": "\u2708\ufe0f [תרגיל]",
    "hazardousMaterialsDrill": "\u2623\ufe0f [תרגיל]",
    "terroristInfiltrationDrill": "\u26a0\ufe0f [תרגיל]",
}

# --- Telegram bot reference (set in main) ---
bot: Bot = None


# --- Telegram command handlers ---
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /start - subscribe user to alerts."""
    chat_id = update.effective_chat.id
    subscribers.add(chat_id)
    save_subscribers(subscribers)
    log.info("New subscriber: %s (total: %d)", chat_id, len(subscribers))
    await update.message.reply_text(
        "\U0001F6A8 <b>ברוכים הבאים לבוט התראות צבע אדום!</b>\n\n"
        "מעכשיו תקבלו התראות בזמן אמת על:\n"
        "\U0001F6A8 טילים ורקטות\n"
        "\U0001F30D רעידות אדמה\n"
        "\u2708\ufe0f חדירת כלי טיס\n"
        "\u26a0\ufe0f חדירת מחבלים\n"
        "ועוד...\n\n"
        "לביטול התראות: /stop\n"
        "סטטוס: /status",
        parse_mode="HTML",
    )


async def cmd_stop(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /stop - unsubscribe user from alerts."""
    chat_id = update.effective_chat.id
    subscribers.discard(chat_id)
    save_subscribers(subscribers)
    log.info("Unsubscribed: %s (total: %d)", chat_id, len(subscribers))
    await update.message.reply_text(
        "\u2705 הוסרת מרשימת ההתראות.\n"
        "להצטרפות מחדש: /start"
    )


async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /status - show bot status."""
    chat_id = update.effective_chat.id
    is_subscribed = chat_id in subscribers
    status_text = "מנוי \u2705" if is_subscribed else "לא מנוי \u274c"
    server_text = "בדיקה \U0001F9EA" if USE_TEST_SERVER else "פרודקשן \U0001F7E2"
    await update.message.reply_text(
        f"\U0001F4CA <b>סטטוס הבוט</b>\n\n"
        f"מצב: {status_text}\n"
        f"מנויים פעילים: {len(subscribers)}\n\n"
        f"שרת: {server_text}",
        parse_mode="HTML",
    )


# --- Send alerts to all subscribers ---
async def broadcast_alert(alert: dict):
    """Format and send a single alert to ALL subscribers."""
    alert_type = alert.get("type", "unknown")
    title = alert.get("title", alert_type)
    cities = alert.get("cities", [])
    instructions = alert.get("instructions", "")

    emoji = ALERT_EMOJI.get(alert_type, "\U0001F514")  # 🔔 default
    cities_text = ", ".join(cities) if cities else "לא צוין"

    message = (
        f"{emoji} <b>{title}</b>\n\n"
        f"\U0001F4CD <b>ישובים:</b> {cities_text}\n"
    )
    if instructions:
        message += f"\n\u26a0\ufe0f <b>הנחיות:</b> {instructions}\n"

    failed = []
    for chat_id in list(subscribers):
        try:
            await bot.send_message(
                chat_id=chat_id,
                text=message,
                parse_mode="HTML",
            )
        except Exception as e:
            log.error("Failed to send to %s: %s", chat_id, e)
            # If user blocked the bot, remove them
            if "blocked" in str(e).lower() or "not found" in str(e).lower():
                failed.append(chat_id)

    # Clean up users who blocked the bot
    if failed:
        for cid in failed:
            subscribers.discard(cid)
        save_subscribers(subscribers)
        log.info("Removed %d blocked subscribers", len(failed))

    log.info("Alert sent to %d subscribers (%s, %d cities)",
             len(subscribers), alert_type, len(cities))


# --- Socket.IO client ---
sio = socketio.AsyncClient(
    reconnection=True,
    reconnection_attempts=0,  # infinite
    reconnection_delay=1,
    reconnection_delay_max=30,
    logger=False,
    engineio_logger=False,
)


@sio.event
async def connect():
    log.info("Connected to RedAlert server")


@sio.event
async def disconnect():
    log.warning("Disconnected from RedAlert server")


@sio.on("alert")
async def on_alert(alerts):
    """Handle the general 'alert' event (array of alerts)."""
    log.info("Received %d alert(s)", len(alerts))
    for alert in alerts:
        await broadcast_alert(alert)


@sio.on("endAlert")
async def on_end_alert(alert):
    """Handle end-of-alert event."""
    alert["type"] = "endAlert"
    if "title" not in alert:
        alert["title"] = "סיום התרעה"
    await broadcast_alert(alert)


# --- Connect to RedAlert ---
async def connect_redalert():
    """Connect to RedAlert Socket.IO server with robust retry."""
    while True:
        try:
            if sio.connected:
                log.info("Already connected to RedAlert, skipping...")
                return
            if USE_TEST_SERVER:
                url = "https://redalert.orielhaim.com/test"
                log.info("Connecting to TEST server (no API key needed)...")
                await sio.connect(url, transports=["websocket", "polling"])
            else:
                url = "https://redalert.orielhaim.com"
                log.info("Connecting to PRODUCTION server...")
                await sio.connect(url, auth={"apiKey": REDALERT_API_KEY}, transports=["websocket", "polling"])
            log.info("RedAlert connected! Waiting for alerts...")
            return
        except Exception as e:
            log.error("Failed to connect to RedAlert: %s", e)
            log.info("Will retry in 10 seconds...")
            await asyncio.sleep(10)


async def watchdog():
    """Periodically check RedAlert connection and reconnect if needed."""
    while True:
        await asyncio.sleep(30)
        if not sio.connected:
            log.warning("WATCHDOG: RedAlert disconnected! Reconnecting...")
            try:
                await connect_redalert()
            except Exception as e:
                log.error("WATCHDOG: Reconnection failed: %s", e)
        else:
            log.debug("WATCHDOG: RedAlert connection alive")


async def post_init(application):
    """Called after the Telegram bot is initialized."""
    global bot
    bot = application.bot
    log.info("Telegram bot initialized, connecting to RedAlert...")
    # Connect to RedAlert in the background
    asyncio.create_task(connect_redalert())
    # Start watchdog
    asyncio.create_task(watchdog())


def main():
    if not TELEGRAM_BOT_TOKEN:
        log.error("TELEGRAM_BOT_TOKEN must be set in .env")
        return
    if not USE_TEST_SERVER and not REDALERT_API_KEY:
        log.error("REDALERT_API_KEY must be set in .env (or set USE_TEST_SERVER=true)")
        return

    log.info("Starting RedAlert Telegram Bot...")
    log.info("Loaded %d existing subscribers", len(subscribers))

    # Build Telegram bot
    app = Application.builder().token(TELEGRAM_BOT_TOKEN).post_init(post_init).build()

    # Register commands
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("stop", cmd_stop))
    app.add_handler(CommandHandler("status", cmd_status))

    # Run the bot (this blocks and handles everything)
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
