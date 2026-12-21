import asyncio, json, logging, os, time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from google import genai
from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup as KB
from telegram.error import BadRequest
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler,
                          MessageHandler, filters)

BASE = Path(__file__).parent
load_dotenv(BASE / ".env")
CHANNEL = os.environ["CHANNEL_ID"]
OWNER = int(os.environ["ADMIN_ID"])
MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
TZ = ZoneInfo(os.getenv("TIMEZONE", "Asia/Tehran"))
PHOTOS, PATTERN, STATE = BASE / "photos", BASE / "pattern.txt", BASE / "state.json"
MAX_PHOTOS = 10
CONTACT = os.getenv("APPLY_CONTACT", "").strip()
RECRUIT_DAY = int(os.getenv("RECRUIT_DAY", "4"))  # 0=دوشنبه ، 4=جمعه
RECRUIT_TIME = os.getenv("RECRUIT_TIME", "19:00")
ANGLES = ["تبلیغ سرور و دعوت به دنبال‌کردن کانال", "معرفی حال‌وهوای رول‌پلی",
          "خبر اینکه سرور در حال به‌روزرسانی است", "یک نکته آموزشی رول‌پلی",
          "سؤال از اعضا برای گفتگو", "دعوت از دوستان به کامیونیتی"]
PHOTOS.mkdir(exist_ok=True)
logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)  # توکن در لاگ نیفتد
ai = genai.Client(api_key=os.environ["GEMINI_API_KEY"], enterprise=True)


def load():
    s = {"index": 0, "paused": False, "approve": False, "tone": "صمیمی و حرفه‌ای",
         "history": [], "admins": [], "queue": [], "drafts": {}, "fired": [],
         "count": 0, "last": "-"}
    if STATE.exists():
        s.update(json.loads(STATE.read_text(encoding="utf-8")))
    s.setdefault("times", os.getenv("POST_TIME", "12:00 17:00").split())
    return s


def save(s):
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATE)


def change(**values):
    s = load()
    s.update(values)
    save(s)


def is_admin(uid):
    return uid == OWNER or uid in load()["admins"]


def photos():
    return sorted(PHOTOS.glob("*.jpg"))


def pick_photo(name=None):
    if name and (PHOTOS / name).exists():
        return PHOTOS / name
    files = photos()
    if not files:
        return None
    return files[load()["index"] % len(files)]


async def generate(topic=""):
    if not PATTERN.exists():
        raise RuntimeError("الگو تنظیم نشده.")
    s = load()
    topic = topic or ANGLES[s["count"] % len(ANGLES)]
    old = "\n---\n".join(s["history"]) or "ندارد"
    prompt = (
        "یک پست تلگرام دقیقاً طبق الگو بنویس. فقط متن پست، بدون مارک‌داون، "
        "حداکثر ۹۰۰ کاراکتر. فقط از اطلاعات الگو استفاده کن؛ تاریخ، IP، لینک، امکانات یا جایزه از خودت نساز.\n"
        f"لحن: {s['tone']}\nموضوع: {topic}\n"
        f"الگو:\n{PATTERN.read_text(encoding='utf-8')}\n"
        f"پست‌های قبلی (تکرار نکن):\n{old}")
    for attempt in range(3):
        try:
            res = await ai.aio.interactions.create(model=MODEL, input=prompt)
            if res.output_text:
                return res.output_text.strip()[:1024]
            raise RuntimeError("پاسخ خالی از Gemini")
        except Exception:
            if attempt == 2:
                raise
            await asyncio.sleep(10 * (attempt + 1))


async def publish(bot, text, photo=None):
    image = pick_photo(photo)
    if image:
        await bot.send_photo(CHANNEL, image, caption=text[:1024])
    else:
        await bot.send_message(CHANNEL, text)
    s = load()
    s["index"] += 1
    s["count"] += 1
    s["history"] = (s["history"] + [text[:200]])[-10:]
    s["last"] = datetime.now(TZ).strftime("%Y-%m-%d %H:%M")
    save(s)


async def draft(bot, chat, text):
    photo = pick_photo()
    keys = KB([[B("✅ انتشار", callback_data="d:pub"), B("❌ لغو", callback_data="d:no")],
               [B("🔄 دوباره", callback_data="d:redo"), B("✏️ ویرایش", callback_data="d:edit")]])
    if photo:
        msg = await bot.send_photo(chat, photo, caption=text[:1024], reply_markup=keys)
    else:
        msg = await bot.send_message(chat, text, reply_markup=keys)
    s = load()
    s["drafts"][f"{chat}:{msg.message_id}"] = [text, photo.name if photo else None]
    s["drafts"] = dict(list(s["drafts"].items())[-20:])
    save(s)


def panel():
    s = load()
    rows = [
        [("📊 وضعیت", "status"), ("👁 پیش‌نمایش", "preview")],
        [("✍️ پست با موضوع", "topic"), ("📝 پست دستی", "manual")],
        [("⏰ زمان‌بندی", "queue"), ("🗓 صف پست‌ها", "list")],
        [("🕔 ساعت‌ها", "times"), ("📋 الگو", "pattern")],
        [("🎭 لحن", "tone"), ("🖼 عکس‌ها", "photos")],
        [("▶️ فعال‌کردن" if s["paused"] else "⏸ توقف", "pause")],
        [("👥 ادمین‌ها", "admins"), ("💾 بکاپ", "backup")]]
    return KB([[B(t, callback_data="p:" + d) for t, d in r] for r in rows])


ASK = {
    "topic": "موضوع پست را بفرست.",
    "manual": "متن پست را بفرست.",
    "queue": "خط اول: 2026-12-25 17:00\nخط‌های بعد: متن پست",
    "times": "ساعت‌ها را با فاصله بفرست، مثل: 10:00 17:00",
    "pattern": "الگوی جدید را بفرست.",
    "tone": "لحن جدید را بفرست (مثلاً رسمی، طنز، تبلیغاتی).",
    "admins": "آیدی عددی ادمین را بفرست. اگر از قبل باشد حذف می‌شود.",
}


async def start(update, context):
    if is_admin(update.effective_user.id):
        context.user_data.clear()
        await update.message.reply_text("🎛 پنل مدیریت Caspianbot", reply_markup=panel())


async def on_button(update, context):
    q = update.callback_query
    uid, bot = q.from_user.id, context.bot
    if not is_admin(uid):
        return await q.answer("دسترسی نداری")
    await q.answer()
    kind, act = q.data.split(":")
    chat, say = q.message.chat_id, q.message.reply_text
    context.user_data.clear()
    s = load()

    if kind == "d":
        item = s["drafts"].pop(f"{chat}:{q.message.message_id}", None)
        save(s)
        await q.edit_message_reply_markup(None)
        if not item:
            return
        if act == "pub":
            await publish(bot, *item)
            await say("✅ منتشر شد.")
        elif act == "redo":
            await draft(bot, chat, await generate())
        elif act == "edit":
            context.user_data["wait"] = "manual"
            await say("متن زیر را کپی، ویرایش و ارسال کن:")
            await say(item[0])
        return

    if act in ("pause", "approve"):
        key = "paused" if act == "pause" else "approve"
        change(**{key: not s[key]})
        try:
            await q.edit_message_reply_markup(panel())
        except BadRequest:
            pass
    elif act == "status":
        members = await bot.get_chat_member_count(CHANNEL)
        await say(f"وضعیت: {'متوقف' if s['paused'] else 'فعال'}\n"
                  f"ساعت‌ها: {' '.join(s['times'])} ({TZ})\n"
                  f"اعضای کانال: {members}\nپست‌های منتشرشده: {s['count']}\n"
                  f"آخرین پست: {s['last']}\nدر صف: {len(s['queue'])}\n"
                  f"عکس‌ها: {len(photos())}\nلحن: {s['tone']}\nمدل: {MODEL}")
    elif act == "preview":
        await say("⏳ در حال ساخت...")
        await draft(bot, chat, await generate())
    elif act == "list":
        if not s["queue"]:
            return await say("صف خالی است.")
        for p in s["queue"]:
            await say(f"{p['at']}\n{p['text'][:200]}",
                      reply_markup=KB([[B("🗑 حذف", callback_data=f"x:{p['id']}")]]))
    elif kind == "x":
        change(queue=[p for p in s["queue"] if str(p["id"]) != act])
        await q.edit_message_text("حذف شد.")
    elif act == "photos":
        await say(f"{len(photos())} از {MAX_PHOTOS} عکس. برای افزودن، عکس بفرست.",
                  reply_markup=KB([[B("🗑 حذف همه", callback_data="p:clear")]]))
    elif act == "clear":
        for f in photos():
            f.unlink()
        await say("عکس‌ها حذف شدند.")
    elif act in ("admins", "backup") and uid != OWNER:
        await say("فقط مالک ربات دسترسی دارد.")
    elif act == "backup":
        save(s)
        for f in (STATE, PATTERN):
            if f.exists():
                await bot.send_document(OWNER, f)
    elif act in ASK:
        context.user_data["wait"] = act
        extra = ""
        if act == "pattern" and PATTERN.exists():
            extra = "\n\nالگوی فعلی:\n" + PATTERN.read_text(encoding="utf-8")[:3000]
        if act == "admins":
            extra = f"\nادمین‌ها: {s['admins'] or 'ندارد'}"
        await say(ASK[act] + extra + "\n/cancel برای انصراف")


async def on_text(update, context):
    uid, msg = update.effective_user.id, update.message
    if not is_admin(uid):
        return
    wait, text = context.user_data.pop("wait", None), msg.text.strip()
    s = load()
    try:
        if wait == "topic":
            await draft(context.bot, msg.chat_id, await generate(text))
            return
        if wait == "manual":
            await draft(context.bot, msg.chat_id, text)
            return
        if wait == "queue":
            when, body = text.split("\n", 1)
            at = datetime.strptime(when.strip(), "%Y-%m-%d %H:%M")
            if at.replace(tzinfo=TZ) <= datetime.now(TZ):
                raise ValueError("زمان گذشته است")
            s["queue"].append({"id": time.time_ns(), "at": at.strftime("%Y-%m-%d %H:%M"),
                               "text": body[:1024]})
        elif wait == "times":
            s["times"] = sorted({datetime.strptime(t, "%H:%M").strftime("%H:%M")
                                 for t in text.split()})
        elif wait == "pattern":
            PATTERN.write_text(text, encoding="utf-8")
        elif wait == "tone":
            s["tone"] = text[:100]
        elif wait == "admins" and uid == OWNER:
            s["admins"] = list(set(s["admins"]) ^ {int(text)})
        else:
            return await msg.reply_text("/panel")
    except ValueError:
        context.user_data["wait"] = wait
        return await msg.reply_text("قالب یا زمان اشتباه است. دوباره بفرست یا /cancel")
    save(s)
    await msg.reply_text("✅ ذخیره شد.", reply_markup=panel())


async def on_photo(update, context):
    if not is_admin(update.effective_user.id):
        return
    if len(photos()) >= MAX_PHOTOS:
        return await update.message.reply_text("ظرفیت عکس پر است.")
    file = await update.message.photo[-1].get_file()
    await file.download_to_drive(PHOTOS / f"{time.time_ns()}.jpg")
    await update.message.reply_text(f"✅ عکس {len(photos())} ذخیره شد.")


async def tick(context):
    """هر ۳۰ ثانیه: صف زمان‌بندی و پست روزانه"""
    bot, now, s = context.bot, datetime.now(TZ), load()
    if s["paused"]:
        return
    stamp = now.strftime("%Y-%m-%d %H:%M")
    due = [p for p in s["queue"] if p["at"] <= stamp]
    s["queue"] = [p for p in s["queue"] if p not in due]
    slots = []
    for t in s["times"]:
        h, m = map(int, t.split(":"))
        late = now - now.replace(hour=h, minute=m, second=0, microsecond=0)
        key = f"{now:%Y-%m-%d} {t}"
        if timedelta(0) <= late < timedelta(minutes=10) and key not in s["fired"]:
            slots.append(key)
    s["fired"] = (s["fired"] + slots)[-50:]
    h, m = map(int, RECRUIT_TIME.split(":"))
    late = now - now.replace(hour=h, minute=m, second=0, microsecond=0)
    week = "-".join(map(str, now.isocalendar()[:2]))
    recruit = (now.weekday() == RECRUIT_DAY and s.get("recruit_week") != week
               and timedelta(0) <= late < timedelta(minutes=10))
    if recruit:
        s["recruit_week"] = week
    save(s)
    for p in due:
        try:
            await publish(bot, p["text"])
        except Exception as e:
            await bot.send_message(OWNER, f"❌ پست زمان‌بندی‌شده ارسال نشد: {e}\n\n{p['text']}")
    for _ in slots:
        try:
            text = await generate()
            await publish(bot, text)
        except Exception as e:
            await bot.send_message(OWNER, f"❌ پست روزانه ارسال نشد: {e}")

    if recruit:
        try:
            if not CONTACT:
                raise RuntimeError("APPLY_CONTACT در .env خالی است")
            text = await generate("آگهی استخدام ادمین برای کامیونیتی Caspian RolePlay. "
                                  "شرط، حقوق یا مزایا از خودت نساز. آیدی ننویس.")
            await publish(bot, f"{text[:900]}\n\n📩 درخواست ادمینی: {CONTACT}")
        except Exception as e:
            await bot.send_message(OWNER, f"❌ آگهی استخدام ارسال نشد: {e}")


async def on_error(update, context):
    logging.error("error", exc_info=context.error)
    await context.bot.send_message(OWNER, f"❌ خطا: {context.error}")


def main():
    app = Application.builder().token(os.environ["BOT_TOKEN"]).build()
    private = filters.ChatType.PRIVATE
    app.add_handler(CommandHandler(["start", "panel", "cancel"], start, filters=private))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(private & filters.PHOTO, on_photo))
    app.add_handler(MessageHandler(private & filters.TEXT & ~filters.COMMAND, on_text))
    app.add_error_handler(on_error)
    app.job_queue.run_repeating(tick, interval=30, first=5)
    app.run_polling()


if __name__ == "__main__":
    main()
