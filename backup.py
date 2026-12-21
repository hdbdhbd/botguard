# -*- coding: utf-8 -*-
"""
💾 الذاكرة الدائمة: نسخة احتياطية خارج جهاز الاستضافة (داخل ديسكورد) واسترجاع تلقائي لو القاعدة ضاعت.

لماذا؟ الاستضافة (Railway) تبدأ بجهاز نظيف مع كل نشر، فأي ملف قاعدة عادي يضيع.
- الحل الأساسي: Volume (تخزين دائم). وإذا كان مركّب، القاعدة تنحفظ لحالها.
- شبكة الأمان (هذا الملف): البوت يرسل نسخة مضغوطة من الإعدادات (وفريق المطورين والتذاكر لو التشفير مفعّل)
  إلى روم خاص BACKUP_CHANNEL_ID أو رسالة خاصة لمالك التطبيق، وعند التشغيل لو القاعدة فاضية يسترجع آخر نسخة.

الأمان:
- ما نسترجع إلا من رسائل أرسلها البوت نفسه، وبجداول وأعمدة معروفة فقط، وبدون استبدال أي شي موجود.
- ما ننسخ قاعدة فاضية (عشان ما تغطي على نسخة سليمة).
- التذاكر ما تنرسل إلا لو تشفيرها مفعّل (تنرسل وهي مشفّرة).
"""
import gzip
import io
import json
import os
import time

import discord
from discord.ext import tasks

import db
import devstats

CHANNEL_ID = int(os.getenv("BACKUP_CHANNEL_ID", "0") or 0)
EVERY_HOURS = float(os.getenv("BACKUP_EVERY_HOURS", "12") or 12)
PREFIX = "botguard-backup-"
MAX_BYTES = 7_500_000          # تحت حد المرفقات
MAX_UNPACKED = 60_000_000      # حماية من الملفات المضغوطة الخبيثة
_bot = None


async def _targets(bot, include_dm: bool = True) -> list:
    """أماكن الحفظ: الروم المحدد لو شغّال، وإلا رسائل خاصة لمالك التطبيق"""
    out = []
    if CHANNEL_ID:
        try:
            out.append(("channel", bot.get_channel(CHANNEL_ID) or await bot.fetch_channel(CHANNEL_ID)))
        except discord.HTTPException:
            pass
    if include_dm and (not out or include_dm == "all"):
        await devstats.ensure(bot)
        for uid in sorted(devstats._owner_ids):
            try:
                user = bot.get_user(uid) or await bot.fetch_user(uid)
                out.append(("dm", await user.create_dm()))
            except discord.HTTPException:
                pass
    return out


async def build_blob():
    for with_tickets in ([True, False] if db.crypto_enabled() else [False]):
        data = await db.export_tables(with_tickets)
        blob = gzip.compress(json.dumps(
            {"v": 1, "created": time.time(), "tickets": with_tickets, "tables": data}, ensure_ascii=False).encode("utf-8"))
        if len(blob) <= MAX_BYTES:
            return blob, with_tickets
    return None, False


async def run_backup(bot, reason: str = "تلقائي") -> str:
    if db.looks_fresh():
        return "القاعدة فاضية: ما فيه شي يستاهل النسخ."
    blob, with_tickets = await build_blob()
    if blob is None:
        return "حجم النسخة كبير جداً."
    targets = await _targets(bot)
    if not targets:
        return "ما لقيت مكان أحفظ فيه: حدد BACKUP_CHANNEL_ID أو تأكد إن الخاص مفتوح لمالك التطبيق."
    name = f"{PREFIX}{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}.json.gz"
    text = (f"💾 نسخة احتياطية ({reason}): الإعدادات وفريق المطورين{' والتذاكر (مشفّرة)' if with_tickets else ''}. "
            "لا تحذفها، تنستخدم للاسترجاع التلقائي لو ضاعت القاعدة.")
    sent = []
    for kind, ch in targets:
        try:
            await ch.send(text, file=discord.File(io.BytesIO(blob), filename=name), silent=(reason == "تلقائي"))
            sent.append(kind)
        except (discord.HTTPException, TypeError):
            try:
                await ch.send(text, file=discord.File(io.BytesIO(blob), filename=name))
                sent.append(kind)
            except discord.HTTPException:
                continue
    if not sent:
        return "فشل إرسال النسخة."
    await db.meta_set("last_backup_ts", str(time.time()))
    await db.meta_set("last_backup_where", "روم النسخ" if "channel" in sent else "رسالة خاصة لمالك التطبيق")
    return f"تم حفظ نسخة ({len(blob) // 1024} ك.ب) في: " + ("روم النسخ" if "channel" in sent else "الرسائل الخاصة")


async def find_latest(bot):
    best = None
    for _, ch in await _targets(bot, include_dm="all"):
        try:
            async for m in ch.history(limit=100):
                if m.author.id != bot.user.id:
                    continue
                for a in m.attachments:
                    if a.filename.startswith(PREFIX) and a.size < 20_000_000:
                        if best is None or m.created_at > best[0]:
                            best = (m.created_at, a)
                        break
        except discord.HTTPException:
            continue
    return best


async def restore_if_fresh(bot) -> str:
    if not db.looks_fresh():
        return ""
    best = await find_latest(bot)
    if not best:
        return ""
    raw = await best[1].read()
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as gz:
        payload = json.loads(gz.read(MAX_UNPACKED).decode("utf-8"))
    if payload.get("v") != 1 or not isinstance(payload.get("tables"), dict):
        return ""
    counts = await db.import_tables(payload["tables"])
    await db.meta_set("last_restore_ts", str(time.time()))
    when = best[0].strftime("%Y-%m-%d %H:%M UTC")
    return f"استرجعت آخر نسخة ({when}): {counts.get('guild_settings', 0)} سيرفر، {counts.get('developers', 0)} مطوّر، {counts.get('tickets', 0)} تذكرة."


async def _notify_owner(bot, text: str):
    await devstats.ensure(bot)
    for uid in sorted(devstats._owner_ids):
        try:
            user = bot.get_user(uid) or await bot.fetch_user(uid)
            await user.send(text)
        except discord.HTTPException:
            pass


@tasks.loop(minutes=10)
async def _loop():
    try:
        last = float(await db.meta_get("last_backup_ts", "0") or 0)
        age = time.time() - last
        gap = 300 if CHANNEL_ID else 1800   # بالخاص نقلل الإزعاج
        if db.take_dirty():
            if age >= gap:
                await run_backup(_bot, "تلقائي")
            else:
                db.mark_dirty()  # بدري، نأجلها للدورة الجاية
        elif age >= EVERY_HOURS * 3600:
            await run_backup(_bot, "تلقائي")
    except Exception as e:  # noqa: BLE001
        print(f"⚠️ [النسخ الاحتياطي] {type(e).__name__}: {e}")


async def setup(bot):
    global _bot
    _bot = bot
    info = db.storage_info()
    try:
        msg = await restore_if_fresh(bot)
        if msg:
            print(f"♻️ {msg}")
            await _notify_owner(bot, f"♻️ **القاعدة كانت فاضية، {msg}**\nتأكد من الإعدادات في لوحة التحكم." +
                                ("" if info["persistent"] else "\n⚠️ التخزين عندك مؤقت (ما فيه Volume)، فكل نشر جديد يمسح القاعدة وترجع من النسخة. ركّب Volume عشان تنحل نهائياً."))
        elif not info["persistent"]:
            await _notify_owner(bot, "⚠️ **التخزين مؤقت**: قاعدة البيانات خارج Volume، فكل نشر جديد في Railway يمسح الإعدادات.\n"
                                     "الحل: في Railway اضغط New ثم Volume، واربطه بخدمة البوت على المسار `/data` (بدون أي متغيرات ثانية).")
    except Exception as e:  # noqa: BLE001
        print(f"⚠️ [النسخ الاحتياطي] تعذر الاسترجاع: {type(e).__name__}: {e}")
    if not info["persistent"]:
        print("⚠️ التخزين مؤقت (ما فيه Volume على Railway): الإعدادات تنمسح مع كل نشر. النسخ الاحتياطي في ديسكورد يعوّض جزئياً.")
    if not _loop.is_running():
        _loop.start()
