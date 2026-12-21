# -*- coding: utf-8 -*-
"""
👑 البريميوم: اشتراك لكل سيرفر بمدة يحددها المطوّر الرئيسي من لوحة المطورين.

- يفتح: المساعد الذكي (/ask و/voice) والقبة الحديدية.
- القفل تلقائي: عند كل استخدام نقارن وقت الانتهاء بالوقت الحالي (db.premium_active).
- إعدادات العميل تبقى محفوظة لو انتهى الاشتراك وترجع لو جدّد.
- تنبيه لمالك السيرفر بالخاص قبل الانتهاء بـ 3 أيام، ولما ينتهي (مرة وحدة لكل اشتراك).
"""
import os
import time

import discord
from discord.ext import tasks

import db

SUPPORT_URL = os.getenv("SUPPORT_SERVER_URL", "").strip()
if not SUPPORT_URL.startswith(("https://", "http://")):
    SUPPORT_URL = ""
WARN_DAYS = 3


def locked_text(feature: str) -> str:
    return (f"👑 **{feature}** ميزة بريميوم، وسيرفرك ما عنده اشتراك فعّال.\n"
            f"للتفعيل تواصل مع المطورين{': ' + SUPPORT_URL if SUPPORT_URL else '.'}")


async def _dm_owner(bot, guild_id: int, text: str):
    guild = bot.get_guild(guild_id)
    if guild is None:
        return
    try:
        user = bot.get_user(guild.owner_id) or await bot.fetch_user(guild.owner_id)
        await user.send(text)
    except discord.HTTPException:
        pass


@tasks.loop(hours=6)
async def _loop():
    try:
        now = time.time()
        for row in await db.premium_list():
            gid, exp = row["guild_id"], row["expires"]
            left = exp - now
            guild = _bot.get_guild(gid)
            name = guild.name if guild else str(gid)
            if 0 < left <= WARN_DAYS * 86400:
                key = f"pw:{gid}:{int(exp)}"
                if not await db.meta_get(key):
                    await db.meta_set(key, "1")
                    await _dm_owner(_bot, gid, f"👑 اشتراك البريميوم لسيرفر **{name}** ينتهي <t:{int(exp)}:R>.\n"
                                               f"للتجديد تواصل مع المطورين{': ' + SUPPORT_URL if SUPPORT_URL else '.'}")
            elif left <= 0 and left > -7 * 86400:
                key = f"pe:{gid}:{int(exp)}"
                if not await db.meta_get(key):
                    await db.meta_set(key, "1")
                    await _dm_owner(_bot, gid, f"⌛ انتهى اشتراك البريميوم لسيرفر **{name}**. الميزات انقفلت وإعداداتك محفوظة، "
                                               "وترجع تشتغل لحالها لو جدّدت.")
    except Exception as e:  # noqa: BLE001
        print(f"⚠️ [البريميوم] {type(e).__name__}: {e}")


_bot = None


async def setup(bot):
    global _bot
    _bot = bot
    if not _loop.is_running():
        _loop.start()
