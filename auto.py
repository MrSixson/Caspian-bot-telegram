"""یک بار اجرا می‌شود و پست‌های موعدرسیده امروز را می‌فرستد (برای GitHub Actions)"""
import asyncio, os
from datetime import datetime
from telegram import Bot
import bot as core


async def main():
    now = datetime.now(core.TZ)
    today, hm = f"{now:%Y-%m-%d}", f"{now:%H:%M}"
    due = [t for t in core.load()["times"] if t <= hm]
    jobs = [(f"{today} {due[-1]}", False)] if due else []
    if core.CONTACT and now.weekday() == core.RECRUIT_DAY and hm >= core.RECRUIT_TIME:
        jobs.append((f"{today} recruit", True))
    async with Bot(os.environ["BOT_TOKEN"]) as tg:
        for key, recruit in jobs:
            if key in core.load()["fired"]:
                continue
            if recruit:
                text = await core.generate("آگهی استخدام ادمین برای کامیونیتی Caspian RolePlay. "
                                           "شرط، حقوق یا مزایا از خودت نساز. آیدی ننویس.")
                text = f"{text[:900]}\n\n📩 درخواست ادمینی: {core.CONTACT}"
            else:
                text = await core.generate()
            await core.publish(tg, text)
            s = core.load()
            s["fired"] = (s["fired"] + [key])[-50:]
            core.save(s)


asyncio.run(main())
