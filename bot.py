import asyncio, json, logging, os, time
from datetime import datetime, time as dtime
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from google import genai
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler,
                          ContextTypes, MessageHandler, filters)

BASE = Path(__file__).parent
load_dotenv(BASE / ".env")
BOT_TOKEN = os.environ["BOT_TOKEN"]
CHANNEL_ID = os.environ["CHANNEL_ID"]
ADMIN_ID = int(os.environ["ADMIN_ID"])
MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
TZ = ZoneInfo(os.getenv("TIMEZONE", "Asia/Tehran"))
PHOTOS = BASE / "photos"
PATTERN = BASE / "pattern.txt"
STATE = BASE / "state.json"
PHOTOS.mkdir(exist_ok=True)

logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)  # توکن در لاگ نیفتد
log = logging.getLogger("Caspianbot")
ai = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
ADMIN = filters.User(ADMIN_ID)
lock = asyncio.Lock()


def load():
    data = {"index": 0, "paused": False, "history": [],
            "time": os.getenv("POST_TIME", "17:00"), "last": "-"}
    if STATE.exists():
        data.update(json.loads(STATE.read_text(encoding="utf-8")))
    return data


def save(data):
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATE)


def photos():
    return sorted(PHOTOS.glob("*.jpg"))


async def generate():
    if not PATTERN.exists():
        raise RuntimeError("الگو تنظیم نشده. از /setpattern استفاده کن.")
    history = "\n---\n".join(load()["history"]) or "ندارد"
    prompt = (
        "تو نویسنده کانال تلگرام هستی. یک پست تازه دقیقاً طبق الگوی زیر بنویس.\n"
        "فقط متن پست را بده، بدون مارک‌داون و توضیح اضافه، حداکثر ۹۰۰ کاراکتر.\n"
        "خبر، آمار یا قیمت از خودت نساز.\n\n"
        f"الگو:\n{PATTERN.read_text(encoding='utf-8')}\n\n"
        f"پست‌های قبلی (تکرارشان نکن):\n{history}"
    )
    for attempt in range(3):
        try:
            res = await ai.aio.interactions.create(model=MODEL, input=prompt)
            text = (res.output_text or "").strip()
            if not text:
                raise RuntimeError("پاسخ خالی از Gemini")
            if len(text) > 1000:
                text = text[:1000].rsplit("\n", 1)[0]
            return text
        except Exception:
            if attempt == 2:
                raise
            await asyncio.sleep(10 * (attempt + 1))


def next_photo():
    files = photos()
    if not files:
        raise RuntimeError("هیچ عکسی نداری. عکس‌ها را برای ربات بفرست.")
    return files[load()["index"] % len(files)]


async def publish(bot, text):
    async with lock:
        await bot.send_photo(CHANNEL_ID, next_photo(), caption=text)
        s = load()
        s["index"] += 1
        s["history"] = (s["history"] + [text[:200]])[-10:]
        s["last"] = datetime.now(TZ).strftime("%Y-%m-%d %H:%M")
        save(s)


async def daily(context: ContextTypes.DEFAULT_TYPE):
    if load()["paused"]:
        return
    try:
        await publish(context.bot, await generate())
        await context.bot.send_message(ADMIN_ID, "✅ پست امروز منتشر شد.")
    except Exception as e:
        log.exception("daily post failed")
        await context.bot.send_message(ADMIN_ID, f"❌ پست روزانه ارسال نشد: {e}")


def schedule(app):
    for job in app.job_queue.get_jobs_by_name("daily"):
        job.schedule_removal()
    h, m = map(int, load()["time"].split(":"))
    app.job_queue.run_daily(daily, dtime(h, m, tzinfo=TZ), name="daily",
                            job_kwargs={"misfire_grace_time": 3600})


async def start(update: Update, context):
    await update.message.reply_text(
        "Caspianbot آماده است.\n"
        "عکس‌ها را همین‌جا بفرست (تا ۴ تا)\n"
        "/setpattern متن الگو\n/preview پیش‌نمایش\n/postnow انتشار فوری\n"
        "/settime 17:00\n/pause توقف\n/resume ادامه\n/status وضعیت\n/clearphotos حذف عکس‌ها")


async def set_pattern(update: Update, context):
    parts = update.message.text.split(maxsplit=1)
    if len(parts) < 2:
        return await update.message.reply_text("بعد از /setpattern متن الگو را بنویس.")
    PATTERN.write_text(parts[1], encoding="utf-8")
    await update.message.reply_text("✅ الگو ذخیره شد.")


async def add_photo(update: Update, context):
    if len(photos()) >= 4:
        return await update.message.reply_text("۴ عکس داری. اول /clearphotos را بزن.")
    file = await update.message.photo[-1].get_file()
    await file.download_to_drive(PHOTOS / f"{time.time_ns()}.jpg")
    await update.message.reply_text(f"✅ عکس {len(photos())} از ۴ ذخیره شد.")


async def clear_photos(update: Update, context):
    for f in photos():
        f.unlink()
    await update.message.reply_text("عکس‌ها حذف شدند.")


async def send_preview(context):
    text = await generate()
    keys = InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ انتشار", callback_data="pub"),
        InlineKeyboardButton("🔄 دوباره", callback_data="redo")]])
    msg = await context.bot.send_photo(ADMIN_ID, next_photo(), caption=text, reply_markup=keys)
    context.bot_data[msg.message_id] = text


async def preview(update: Update, context):
    try:
        await send_preview(context)
    except Exception as e:
        await update.message.reply_text(f"❌ {e}")


async def post_now(update: Update, context):
    try:
        await publish(context.bot, await generate())
        await update.message.reply_text("✅ منتشر شد.")
    except Exception as e:
        await update.message.reply_text(f"❌ {e}")


async def button(update: Update, context):
    q = update.callback_query
    if q.from_user.id != ADMIN_ID:
        return
    await q.answer()
    text = context.bot_data.pop(q.message.message_id, None)
    await q.edit_message_reply_markup(None)
    if text is None:
        return
    try:
        if q.data == "pub":
            await publish(context.bot, text)
            await q.message.reply_text("✅ منتشر شد.")
        else:
            await send_preview(context)
    except Exception as e:
        await q.message.reply_text(f"❌ {e}")


async def set_time(update: Update, context):
    try:
        value = datetime.strptime(context.args[0], "%H:%M").strftime("%H:%M")
    except (IndexError, ValueError):
        return await update.message.reply_text("مثال: /settime 17:00")
    s = load()
    s["time"] = value
    save(s)
    schedule(context.application)
    await update.message.reply_text(f"✅ ساعت پست: {value}")


async def toggle(update: Update, context):
    s = load()
    s["paused"] = update.message.text.startswith("/pause")
    save(s)
    await update.message.reply_text("⏸ متوقف شد." if s["paused"] else "▶️ فعال شد.")


async def status(update: Update, context):
    s = load()
    await update.message.reply_text(
        f"وضعیت: {'متوقف' if s['paused'] else 'فعال'}\nساعت: {s['time']} ({TZ})\n"
        f"عکس‌ها: {len(photos())}/4\nالگو: {'دارد' if PATTERN.exists() else 'ندارد'}\n"
        f"آخرین پست: {s['last']}\nمدل: {MODEL}")


def main():
    app = Application.builder().token(BOT_TOKEN).build()
    commands = {"start": start, "setpattern": set_pattern, "preview": preview,
                "postnow": post_now, "settime": set_time, "pause": toggle,
                "resume": toggle, "status": status, "clearphotos": clear_photos}
    for name, fn in commands.items():
        app.add_handler(CommandHandler(name, fn, filters=ADMIN))
    app.add_handler(MessageHandler(filters.PHOTO & ADMIN, add_photo))
    app.add_handler(CallbackQueryHandler(button))
    schedule(app)
    app.run_polling()


if __name__ == "__main__":
    main()
