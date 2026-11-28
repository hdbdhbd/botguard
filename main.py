# -*- coding: utf-8 -*-
"""نقطة التشغيل: يشغّل البوت ولوحة التحكم معاً في نفس العملية.   الأمر:  python main.py"""

import asyncio
import os

from dotenv import load_dotenv

load_dotenv()

from aiohttp import web  # noqa: E402

import db  # noqa: E402
from bot import bot  # noqa: E402
from web import create_app  # noqa: E402


def load_token() -> str:
    token = "".join(os.getenv("DISCORD_TOKEN", "").split()).strip("\"'")
    if token.count(".") != 2 or len(token) < 50:
        raise SystemExit("❌ DISCORD_TOKEN غير صحيح أو ناقص. ضعه كاملاً في ملف .env")
    return token


async def main():
    token = load_token()
    await db.init()

    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "8000"))
    runner = web.AppRunner(create_app(bot))
    await runner.setup()
    await web.TCPSite(runner, host, port).start()
    print(f"🌐 لوحة التحكم تشتغل على http://localhost:{port}")

    try:
        await bot.start(token)   # يبقى شغال لين تقفل البرنامج أو يصير خطأ في التوكن
    finally:
        await bot.close()
        await runner.cleanup()
        await db.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
