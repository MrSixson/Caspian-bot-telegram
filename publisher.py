"""Core publisher for the scheduled Caspianbot workflow."""
import asyncio
import json
import logging
import os
import random
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from google import genai
from google.genai import types
from telegram import Bot
from telegram.error import TelegramError

BASE = Path(__file__).resolve().parent
PHOTOS = BASE / "photos"
PATTERN = BASE / "pattern.txt"
STATE = BASE / "state.json"
TZ = ZoneInfo(os.getenv("TIMEZONE", "Asia/Tehran"))
MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
POST_TIMES = tuple(os.getenv("POST_TIMES", "12:00,17:00").replace(" ", "").split(","))
RECRUIT_DAY = int(os.getenv("RECRUIT_DAY", "4"))  # Monday=0 ... Friday=4
RECRUIT_TIME = os.getenv("RECRUIT_TIME", "19:00")
WINDOW_MINUTES = int(os.getenv("POST_WINDOW_MINUTES", "45"))

DEFAULT_STATE = {
    "index": 0,
    "count": 0,
    "history": [],
    "fired": [],
    "last": None,
}


def load_state():
    state = dict(DEFAULT_STATE)
    if STATE.exists():
        try:
            saved = json.loads(STATE.read_text(encoding="utf-8"))
            if not isinstance(saved, dict):
                raise ValueError("state.json must contain a JSON object")
            state.update(saved)
        except (json.JSONDecodeError, OSError) as exc:
            raise RuntimeError(f"Cannot read state.json safely: {exc}") from exc
    state.setdefault("fired", [])
    state.setdefault("history", [])
    return state


def save_state(state):
    temp = STATE.with_suffix(".tmp")
    temp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(STATE)


def photo_files():
    if not PHOTOS.exists():
        return []
    return sorted(
        (p for p in PHOTOS.iterdir()
         if p.is_file() and p.suffix.lower() in {".jpg", ".jpeg"}),
        key=lambda p: p.name.lower(),
    )


def choose_photo(state):
    files = photo_files()
    if not files:
        return None
    return files[int(state.get("index", 0)) % len(files)]


def make_prompt(topic, history):
    if not PATTERN.is_file():
        raise RuntimeError("pattern.txt is missing")
    previous = "\n---\n".join(history[-10:]) or "ندارد"
    return (
        "برای کانال تلگرام Caspian MTA RolePlay یک پست فارسی بنویس. "
        "فقط متن نهایی پست را برگردان، بدون توضیح و بدون Markdown. "
        "حداکثر ۹۰۰ کاراکتر. فقط از اطلاعات pattern.txt استفاده کن؛ "
        "هیچ IP، لینک، تاریخ، قابلیت، جایزه، حقوق یا آماری را حدس نزن. "
        "از تکرار پست‌های قبلی خودداری کن.\n"
        f"موضوع: {topic}\n"
        f"الگوی معتبر سرور:\n{PATTERN.read_text(encoding='utf-8')}\n"
        f"پست‌های قبلی:\n{previous}"
    )


async def generate_text(topic, state):
    api_key = os.environ["GEMINI_API_KEY"]
    # Bound network waits so a stalled Gemini request cannot consume the full Actions job.
    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(timeout=60_000),
    )
    prompt = make_prompt(topic, state.get("history", []))
    last_error = None
    try:
        for attempt in range(3):
            try:
                logging.info("Requesting post text from Gemini model %s (attempt %s/3).", MODEL, attempt + 1)
                response = await asyncio.to_thread(
                    client.models.generate_content,
                    model=MODEL,
                    contents=prompt,
                )
                result = (response.text or "").strip()
                if not result:
                    raise RuntimeError("Gemini returned an empty response")
                logging.info("Gemini generated %s characters.", len(result))
                return result[:1024]
            except Exception as exc:
                last_error = exc
                logging.exception("Gemini request failed on attempt %s/3.", attempt + 1)
                if attempt == 2:
                    raise
                await asyncio.sleep(5 * (2 ** attempt) + random.random())
        raise RuntimeError(str(last_error))
    finally:
        client.close()


async def validate_target(bot):
    """Resolve the configured channel and verify that this bot can publish there."""
    raw_target = os.environ["CHANNEL_ID"].strip()
    try:
        chat = await bot.get_chat(raw_target)
        me = await bot.get_me()
        member = await bot.get_chat_member(chat.id, me.id)
    except TelegramError as exc:
        raise RuntimeError(
            "Telegram cannot resolve CHANNEL_ID or the bot cannot access that chat. "
            "For a public channel use its exact @username; for a private channel use "
            "its numeric -100... ID and add this bot as an administrator. "
            f"Telegram said: {exc}"
        ) from exc

    if member.status not in {"administrator", "creator"}:
        raise RuntimeError(
            "The bot can see the target chat but is not an administrator. "
            "Promote it to channel administrator and allow posting messages/media."
        )
    if member.status == "administrator" and getattr(member, "can_post_messages", True) is False:
        raise RuntimeError(
            "The bot is an administrator but does not have the permission to post messages."
        )

    logging.info(
        "Telegram target verified: chat_id=%s, title=%s, bot_status=%s.",
        chat.id, chat.title or chat.username or "unknown", member.status
    )
    return chat.id


async def send_post(bot, target_chat_id, text, state):
    image = choose_photo(state)
    if image:
        with image.open("rb") as photo:
            await bot.send_photo(
                chat_id=target_chat_id,
                photo=photo,
                caption=text[:1024],
            )
    else:
        await bot.send_message(chat_id=target_chat_id, text=text[:4096])


def record_success(state, key, text, now):
    state["index"] = int(state.get("index", 0)) + 1
    state["count"] = int(state.get("count", 0)) + 1
    state["history"] = (state.get("history", []) + [text[:220]])[-10:]
    state["fired"] = (state.get("fired", []) + [key])[-100:]
    state["last"] = now.isoformat(timespec="minutes")
    save_state(state)


def due_daily_slot(now, state):
    fired = set(state.get("fired", []))
    eligible = []
    for raw in POST_TIMES:
        hour, minute = map(int, raw.split(":"))
        slot = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        key = f"{now:%Y-%m-%d} {raw}"
        age = (now - slot).total_seconds() / 60
        if 0 <= age <= WINDOW_MINUTES and key not in fired:
            eligible.append((slot, key))
    return max(eligible, default=(None, None), key=lambda item: item[0] or datetime.min.replace(tzinfo=now.tzinfo))[1]


def recruitment_due(now, state):
    if now.weekday() != RECRUIT_DAY:
        return None
    hour, minute = map(int, RECRUIT_TIME.split(":"))
    slot = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    key = f"{now:%Y-%m-%d} recruit"
    age = (now - slot).total_seconds() / 60
    if 0 <= age <= WINDOW_MINUTES and key not in set(state.get("fired", [])):
        return key
    return None


async def run():
    required = ("BOT_TOKEN", "GEMINI_API_KEY", "CHANNEL_ID", "APPLY_CONTACT")
    missing = [name for name in required if not os.getenv(name, "").strip()]
    if missing:
        raise RuntimeError("Missing GitHub Secrets: " + ", ".join(missing))

    now = datetime.now(TZ)
    state = load_state()
    force_publish = os.getenv("FORCE_PUBLISH", "").strip().lower() in {"1", "true", "yes", "on"}
    if force_publish:
        # A manual test run deliberately bypasses the schedule and publishes one daily-style post.
        daily_key = f"manual-{now.isoformat(timespec='minutes')}"
        recruit_key = None
        logging.info("Manual test publishing is enabled; one post will be sent.")
    else:
        daily_key = due_daily_slot(now, state)
        recruit_key = recruitment_due(now, state)

    if not daily_key and not recruit_key:
        logging.info("No scheduled post is due at %s. Nothing to publish.", now.isoformat())
        return

    async with Bot(token=os.environ["BOT_TOKEN"]) as bot:
        target_chat_id = await validate_target(bot)
        if daily_key:
            topic = "تبلیغ سرور و دعوت به همراهی کامیونیتی؛ متن تازه و غیرتکراری"
            text = await generate_text(topic, state)
            await send_post(bot, target_chat_id, text, state)
            record_success(state, daily_key, text, now)
            logging.info("Published daily post for slot %s", daily_key)

        if recruit_key:
            topic = (
                "آگهی جذب ادمین برای کامیونیتی Caspian RolePlay. "
                "شرایط، حقوق، مزایا یا تعداد ظرفیت را اختراع نکن."
            )
            text = await generate_text(topic, state)
            text = f"{text[:900]}\n\n📩 درخواست همکاری: {os.environ['APPLY_CONTACT'].strip()}"
            await send_post(bot, text, state)
            record_success(state, recruit_key, text, now)
            logging.info("Published weekly recruitment post for %s", recruit_key)


if __name__ == "__main__":
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(message)s",
    )
    asyncio.run(run())
