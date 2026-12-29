import os
import time
import json
import sqlite3
import logging
import threading
from datetime import datetime, timedelta, timezone

import requests

TOKEN = (os.getenv("BOT_TOKEN", "") or os.getenv("BOT_TOKEN ", "")).strip()
BASE_URL = os.getenv("SOROUSH_API_BASE", "https://api.splus.ir/bot").rstrip("/")
DB_PATH = os.getenv("DB_PATH", "/data/bot.sqlite3")
POLL_TIMEOUT = int(os.getenv("POLL_TIMEOUT", "25"))

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("soroush-scheduler")

if not TOKEN:
    raise RuntimeError("BOT_TOKEN is missing. Add it in Railway Variables.")

session = requests.Session()
session.headers.update({"Content-Type": "application/json"})


def api(method, payload=None):
    url = f"{BASE_URL}{TOKEN}/{method}"
    response = session.post(url, json=payload or {}, timeout=40)
    response.raise_for_status()
    data = response.json()
    if isinstance(data, dict) and data.get("ok") is False:
        raise RuntimeError(str(data))
    return data


def db():
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS users (
            chat_id TEXT PRIMARY KEY, channel_id TEXT, state TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner_chat_id TEXT NOT NULL, channel_id TEXT NOT NULL,
            from_chat_id TEXT NOT NULL, message_id TEXT NOT NULL,
            due_at REAL NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP, error TEXT
        )""")
        c.execute("CREATE INDEX IF NOT EXISTS jobs_due_idx ON jobs(status, due_at)")


def send(chat_id, text):
    return api("sendMessage", {"chat_id": chat_id, "text": text})


def get_message(update):
    # Bot API updates may wrap the message in different event keys.
    for key in ("message", "edited_message", "channel_post"):
        value = update.get(key)
        if isinstance(value, dict):
            return value
    return None


def get_chat_id(message):
    chat = message.get("chat") or {}
    return chat.get("id") or message.get("chat_id")


def get_message_id(message):
    return message.get("message_id") or message.get("id")


def get_text(message):
    return message.get("text") or message.get("caption") or ""


def user_row(chat_id):
    with db() as c:
        return c.execute("SELECT * FROM users WHERE chat_id=?", (str(chat_id),)).fetchone()


def set_user(chat_id, channel_id=None, state=None):
    with db() as c:
        c.execute("""INSERT INTO users(chat_id, channel_id, state) VALUES(?,?,?)
            ON CONFLICT(chat_id) DO UPDATE SET
            channel_id=COALESCE(excluded.channel_id, users.channel_id),
            state=COALESCE(excluded.state, users.state)""",
            (str(chat_id), channel_id, state))


def parse_delay(value):
    value = value.strip().lower().replace("دقیقه", "m").replace("ساعت", "h").replace("ثانیه", "s")
    if value.isdigit():
        return int(value) * 60
    if len(value) >= 2 and value[:-1].isdigit() and value[-1] in ("s", "m", "h"):
        n = int(value[:-1])
        return n * {"s": 1, "m": 60, "h": 3600}[value[-1]]
    # HH:MM means next occurrence in the server's local timezone (UTC).
    if len(value) == 5 and value[2] == ":":
        hour, minute = map(int, value.split(":"))
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError("ساعت معتبر نیست.")
        now = datetime.now(timezone.utc)
        due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if due <= now:
            due += timedelta(days=1)
        return int((due - now).total_seconds())
    raise ValueError("زمان را مثل 30s یا 10m یا 1h یا ساعت 18:30 بفرست.")


def handle_message(message):
    chat_id = get_chat_id(message)
    message_id = get_message_id(message)
    if chat_id is None or message_id is None:
        return
    chat_id = str(chat_id)
    text = get_text(message).strip()

    # This first version intentionally accepts private-chat setup only.
    chat_type = (message.get("chat") or {}).get("type", "private")
    if chat_type not in ("private", None):
        return

    if text in ("/start", "/start@"):
        set_user(chat_id, state="channel")
        send(chat_id,
             "سلام! به ربات زمان‌بندی پست خوش آمدی.\n\n"
             "اول شناسه عددی کانالت را بفرست (مثلاً -100...).\n"
             "ربات را باید خودت از داخل سروش‌پلاس به کانال اضافه کنی و دسترسی انتشار پست بدهی. "
             "ربات از روی لینک دعوت عضو کانال نمی‌شود.")
        return

    if text == "/cancel":
        set_user(chat_id, state="idle")
        send(chat_id, "عملیات فعلی لغو شد. برای شروع دوباره /start را بفرست.")
        return

    if text == "/help":
        send(chat_id, "راهنما:\n/start شروع\n/cancel لغو مرحله فعلی\n"
                      "بعد از تنظیم کانال، محتوا را برای من بفرست و زمان انتشار را تعیین کن. "
                      "زمان نسبی: 30s، 10m، 1h؛ یا ساعت 18:30.")
        return

    user = user_row(chat_id)
    if not user:
        set_user(chat_id, state="channel")
        send(chat_id, "برای شروع /start را بفرست.")
        return

    state = user["state"] or "idle"
    if state == "channel":
        if not text:
            send(chat_id, "لطفاً شناسه عددی کانال را به صورت متن بفرست.")
            return
        set_user(chat_id, channel_id=text, state="content")
        send(chat_id,
             "شناسه کانال ذخیره شد. حالا ربات را دستی به کانال اضافه کن و مدیرش کن.\n"
             "سپس متن، عکس، ویدئو یا فایل موردنظرت را همین‌جا برای من بفرست. "
             "برای پیام‌های رسانه‌ای، ارسال/فوروارد پیام اصلی را انجام بده.")
        return

    if state == "content":
        if not user["channel_id"]:
            set_user(chat_id, state="channel")
            send(chat_id, "اول شناسه کانال را بفرست.")
            return
        # The message itself is retained in the user's private chat; later copyMessage republishes it.
        with db() as c:
            c.execute("""INSERT INTO jobs(owner_chat_id, channel_id, from_chat_id, message_id, due_at, status)
                         VALUES(?,?,?,?,?,?)""",
                      (chat_id, user["channel_id"], chat_id, str(message_id), 0, "draft"))
        set_user(chat_id, state="time")
        send(chat_id, "محتوا دریافت شد. چه زمانی منتشر شود؟\n"
                      "مثال: 30s (۳۰ ثانیه)، 10m (۱۰ دقیقه)، 1h (۱ ساعت)، یا 18:30")
        return

    if state == "time":
        try:
            delay = parse_delay(text)
        except Exception as exc:
            send(chat_id, str(exc))
            return
        with db() as c:
            draft = c.execute("""SELECT id FROM jobs WHERE owner_chat_id=? AND status='draft'
                                 ORDER BY id DESC LIMIT 1""", (chat_id,)).fetchone()
            if not draft:
                set_user(chat_id, state="content")
                send(chat_id, "محتوای در انتظار پیدا نشد. دوباره محتوا را بفرست.")
                return
            due = time.time() + max(delay, 5)
            c.execute("UPDATE jobs SET due_at=?, status='pending' WHERE id=?", (due, draft["id"]))
        set_user(chat_id, state="content")
        due_text = datetime.fromtimestamp(due, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        send(chat_id, f"زمان‌بندی ثبت شد.\nشناسه برنامه: {draft['id']}\nزمان تقریبی: {due_text}\n\n"
                      "برای زمان‌بندی پست بعدی، محتوای بعدی را بفرست.")
        return

    if state == "idle":
        send(chat_id, "برای شروع /start را بفرست یا برای راهنما /help.")
    else:
        set_user(chat_id, state="content")
        send(chat_id, "محتوای بعدی را بفرست.")


def publish_due():
    while True:
        try:
            with db() as c:
                jobs = c.execute("""SELECT * FROM jobs WHERE status='pending' AND due_at<=?
                                    ORDER BY due_at LIMIT 10""", (time.time(),)).fetchall()
            for job in jobs:
                try:
                    api("copyMessage", {
                        "chat_id": job["channel_id"],
                        "from_chat_id": job["from_chat_id"],
                        "message_id": int(job["message_id"]),
                    })
                    with db() as c:
                        c.execute("UPDATE jobs SET status='sent', error=NULL WHERE id=?", (job["id"],))
                    send(job["owner_chat_id"], f"پست برنامه #{job['id']} منتشر شد. ✅")
                except Exception as exc:
                    log.exception("Publishing job %s failed", job["id"])
                    with db() as c:
                        c.execute("UPDATE jobs SET status='failed', error=? WHERE id=?", (str(exc)[:1000], job["id"]))
                    send(job["owner_chat_id"], f"انتشار برنامه #{job['id']} ناموفق بود.\n"
                                               "شناسه کانال، دسترسی مدیر ربات و پشتیبانی API را بررسی کن.")
        except Exception:
            log.exception("Scheduler loop failed")
        time.sleep(3)


def poll_updates():
    offset = None
    while True:
        try:
            payload = {"timeout": POLL_TIMEOUT}
            if offset is not None:
                payload["offset"] = offset
            result = api("getUpdates", payload)
            updates = result.get("result", []) if isinstance(result, dict) else result
            if not isinstance(updates, list):
                log.warning("Unexpected getUpdates response: %s", str(result)[:500])
                time.sleep(4)
                continue
            for update in updates:
                try:
                    update_id = update.get("update_id")
                    if update_id is not None:
                        offset = int(update_id) + 1
                    message = get_message(update)
                    if message:
                        handle_message(message)
                except Exception:
                    log.exception("Could not process update: %s", str(update)[:500])
        except Exception:
            log.exception("Polling failed; retrying")
            time.sleep(5)


if __name__ == "__main__":
    init_db()
    threading.Thread(target=publish_due, daemon=True).start()
    log.info("Soroush scheduler started")
    poll_updates()
