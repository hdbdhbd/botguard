# -*- coding: utf-8 -*-
"""
🛡️ القبة الحديدية: صاحب السيرفر يحدد أقل عمر للحساب، وأي حساب أصغر منه ينطرد عند الانضمام
ويوصله رسالة خاصة فيها التاريخ اللي يكتمل فيه عمر حسابه عشان يرجع.

الحذر (عشان ما تطرد أحد بالغلط):
- ثلاث حالات: معطّل / تجريبي (يسجّل مين كان بيُطرد بدون ما يطرد) / فعّال. وننصح بالتجريبي أول يومين.
- تشتغل على اللي ينضم بعد التفعيل فقط، ولا تلمس الأعضاء الموجودين.
- ما تطرد: البوتات، مالك السيرفر، المخوّلين، اللي عنده Administrator أو Manage Server، وقائمة الاستثناء.
- عمر الحساب من تاريخ إنشائه في ديسكورد (ما ينزوّر).
- لو روم التنبيهات غير محدد، أو صلاحية الطرد ناقصة، أو رتبة البوت أقل: ما تطرد (تسجّل فقط).
- الرسالة الخاصة محدودة (10 بالدقيقة لكل سيرفر) عشان ما يتقيّد البوت، والطرد يستمر حتى لو الرسالة ما انرسلت.
- كل حالة تنسجل في السجل، وفي روم التنبيهات أول 5 بالدقيقة والباقي في ملخص واحد.
- أي خطأ داخلها ما يوقف البوت: ترجع وما تطرد أحد.
"""
import asyncio
import io
import random
import re
import secrets
import time
from collections import defaultdict, deque
from datetime import timedelta

import discord
from discord.ext import tasks
from PIL import Image, ImageDraw, ImageFilter, ImageFont

import db

MODES = ("off", "dry", "on")
DM_PER_MINUTE = 10
LOG_PER_MINUTE = 5
MAX_ATTEMPTS = 3
_bot = None

_dm = defaultdict(deque)
_logs = defaultdict(deque)
_extra = defaultdict(int)
_flush_tasks: dict = {}


def feature_enabled(guild_id: int) -> bool:
    """القبة الحديدية ميزة بريميوم: تنقفل تلقائياً لما ينتهي الاشتراك وإعداداتها تبقى محفوظة"""
    return db.premium_active(guild_id)


def _allow(store: dict, key, limit: int, window: int = 60) -> bool:
    now, dq = time.time(), store[key]
    while dq and dq[0] < now - window:
        dq.popleft()
    if len(dq) >= limit:
        return False
    dq.append(now)
    return True


def exempt_reason(member: discord.Member, s: dict) -> str:
    guild = member.guild
    if member.bot:
        return "بوت"
    if member.id == guild.owner_id:
        return "مالك السيرفر"
    if member.id in s.get("iron_dome_whitelist", []):
        return "قائمة الاستثناء"
    if member.id in s["admin_user_ids"] or any(r.id in s["admin_role_ids"] for r in getattr(member, "roles", [])):
        return "مخوّل"
    perms = getattr(member, "guild_permissions", None)
    if perms and (perms.administrator or perms.manage_guild):
        return "إدارة السيرفر"
    return ""


def _embed(member, days: int, dry: bool, dm_note: str, ready_ts: int, note: str = "") -> discord.Embed:
    e = discord.Embed(
        title="🧪 القبة الحديدية (تجريبي): كان بيُطرد" if dry else "🛡️ القبة الحديدية: تم طرد حساب جديد",
        color=discord.Color.orange() if dry else discord.Color.red(), timestamp=discord.utils.utcnow(),
    )
    e.add_field(name="الحساب", value=f"{member.mention}\n`{member.id}`", inline=True)
    e.add_field(name="تاريخ إنشاء الحساب", value=f"<t:{int(member.created_at.timestamp())}:R>", inline=True)
    e.add_field(name="العمر المطلوب", value=f"{days} يوم\nيكتمل <t:{ready_ts}:D>", inline=True)
    if dm_note:
        e.add_field(name="الرسالة الخاصة", value=dm_note, inline=False)
    if note:
        e.set_footer(text=note)
    return e


async def _flush_later(guild_id: int, channel):
    await asyncio.sleep(60)
    n = _extra.pop(guild_id, 0)
    _flush_tasks.pop(guild_id, None)
    if n and channel is not None:
        try:
            await channel.send(embed=discord.Embed(
                title="🛡️ القبة الحديدية: ملخص",
                description=f"تم التعامل مع **{n}** حساب إضافي خلال الدقيقة الأخيرة. التفاصيل الكاملة في سجل لوحة التحكم.",
                color=discord.Color.dark_grey()))
        except discord.HTTPException:
            pass


async def _notify(guild_id: int, channel, embed: discord.Embed):
    if channel is None:
        return
    if _allow(_logs, guild_id, LOG_PER_MINUTE):
        try:
            await channel.send(embed=embed)
        except discord.HTTPException:
            pass
    else:
        _extra[guild_id] += 1
        if guild_id not in _flush_tasks:
            _flush_tasks[guild_id] = asyncio.create_task(_flush_later(guild_id, channel))


def make_captcha(code: str) -> bytes:
    """صورة أرقام فيها تشويش خفيف (يقرأها الإنسان بسهولة ويصعب على قراءة آلية بسيطة)"""
    n = len(code)
    img = Image.new("RGB", (62 * n + 40, 112), (238, 241, 250))
    d = ImageDraw.Draw(img)
    for _ in range(16):
        col = tuple(random.randint(120, 200) for _ in range(3))
        d.line([(random.randint(0, img.width), random.randint(0, img.height)) for _ in range(2)], fill=col, width=random.randint(1, 3))
    font = ImageFont.load_default(size=66)
    for i, ch in enumerate(code):
        tile = Image.new("RGBA", (86, 96), (0, 0, 0, 0))
        ImageDraw.Draw(tile).text((14, 6), ch, font=font, fill=(26, 36, 92, 255))
        tile = tile.rotate(random.randint(-20, 20), resample=Image.BICUBIC, expand=True)
        img.paste(tile, (16 + i * 60 + random.randint(-4, 4), random.randint(0, 10)), tile)
    for _ in range(260):
        d.point((random.randint(0, img.width - 1), random.randint(0, img.height - 1)), fill=tuple(random.randint(90, 190) for _ in range(3)))
    img = img.filter(ImageFilter.SMOOTH)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _log_channel(guild):
    cid = db.settings(guild.id)["log_channel_id"]
    ch = guild.get_channel(cid) if cid else None
    return ch if isinstance(ch, discord.TextChannel) else None


async def _kick(member, channel, days: int, ready_ts: int, base: str, headline: str, note: str = "") -> bool:
    """رسالة خاصة (محدودة) بتاريخ الرجوع ثم طرد وتسجيل"""
    guild = member.guild
    dm_note = ""
    if _allow(_dm, guild.id, DM_PER_MINUTE):
        text = (f"مرحباً {member.name} 👋\n{headline}\n"
                f"يكتمل عمر حسابك المطلوب ({days} يوم) في <t:{ready_ts}:D> (<t:{ready_ts}:R>).\n"
                f"حاول الانضمام من جديد بعد هذا التاريخ ✅")
        try:
            await asyncio.wait_for(member.send(text), timeout=5)
            dm_note = "أُرسلت ✅"
        except (discord.HTTPException, asyncio.TimeoutError):
            dm_note = "ما قدرنا نرسلها (الخاص مقفول) ⚠️"
    else:
        dm_note = "ما أُرسلت (حد الرسائل الخاصة) ⚠️"
    try:
        await member.kick(reason=f"القبة الحديدية: حساب أقل من {days} يوم" + (f" ({note})" if note else ""))
    except discord.HTTPException as e:
        await db.add_event(guild.id, "irondome_fail", target_id=member.id, target_name=str(member), level="medium",
                           details=f"{base} | فشل الطرد: {type(e).__name__}")
        await _notify(guild.id, channel, _embed(member, days, True, dm_note, ready_ts, "فشل الطرد: تأكد من صلاحيات ورتبة البوت"))
        return False
    await db.add_event(guild.id, "irondome", target_id=member.id, target_name=str(member), level="medium",
                       details=f"{base} | الرسالة الخاصة: {dm_note}" + (f" | {note}" if note else ""))
    await _notify(guild.id, channel, _embed(member, days, False, dm_note, ready_ts, note), )
    return True


async def _challenge(member, channel, s: dict, days: int, ready_ts: int, base: str) -> bool:
    """يكتم العضو مؤقتاً ويرسل له صورة أرقام: يجاوب صح يبقى، وإلا ينطرد"""
    guild, wait = member.guild, int(s["iron_dome_wait"])
    code = "".join(secrets.choice("0123456789") for _ in range(5))
    try:
        await member.timeout(timedelta(minutes=wait + 1), reason="القبة الحديدية: تحقق من الحساب")
    except discord.HTTPException as e:
        await db.add_event(guild.id, "irondome_fail", target_id=member.id, target_name=str(member), level="medium",
                           details=f"{base} | ما قدرنا نكتمه للتحقق: {type(e).__name__}")
        await _notify(guild.id, channel, _embed(member, days, True, "", ready_ts, "ما قدرنا نكتم العضو: تأكد من صلاحية Moderate Members ورتبة البوت"))
        return False
    sent = False
    if _allow(_dm, guild.id, DM_PER_MINUTE):
        text = (f"مرحباً {member.name} 👋\nحسابك أقل من **{days} يوم**، وسيرفر **{guild.name}** يتحقق من الحسابات الجديدة.\n"
                f"اكتب الأرقام اللي في الصورة هنا في الخاص خلال **{wait} دقائق** عشان تثبت إنك مو حساب وهمي، وإلا بيتم إخراجك.\n"
                f"(لك {MAX_ATTEMPTS} محاولات)")
        try:
            await asyncio.wait_for(member.send(text, file=discord.File(io.BytesIO(make_captcha(code)), filename="verify.png")), timeout=8)
            sent = True
        except (discord.HTTPException, asyncio.TimeoutError):
            pass
    if not sent:
        try:
            await member.timeout(None)
        except discord.HTTPException:
            pass
        return await _kick(member, channel, days, ready_ts, base,
                           f"تم إخراجك من سيرفر **{guild.name}** لأن حسابك أقل من **{days} يوم**، وما قدرنا نرسل لك التحقق (الخاص مقفول).",
                           "ما قدرنا نرسل التحقق")
    await db.iron_add(guild.id, member.id, code, wait * 60)
    await db.add_event(guild.id, "irondome_challenge", target_id=member.id, target_name=str(member), level="medium",
                       details=f"{base} | أُرسل له تحقق، المهلة {wait} دقائق")
    e = _embed(member, days, False, f"أُرسلت صورة تحقق، المهلة {wait} دقائق", ready_ts)
    e.title, e.color = "🔐 القبة الحديدية: تحدي تحقق", discord.Color.blurple()
    await _notify(guild.id, channel, e)
    return True


async def _resolve(row: dict, ok: bool, reason: str = "") -> bool:
    """ينهي التحدي: نجاح (فك الميوت) أو فشل (طرد)"""
    guild = _bot.get_guild(row["guild_id"]) if _bot else None
    await db.iron_delete(row["guild_id"], row["user_id"])
    if guild is None:
        return False
    member = guild.get_member(row["user_id"])
    if member is None:
        try:
            member = await guild.fetch_member(row["user_id"])
        except discord.HTTPException:
            return False
    s, channel = db.settings(guild.id), _log_channel(guild)
    days = int(s["iron_dome_min_days"])
    ready_ts = int((member.created_at + timedelta(days=days)).timestamp())
    base = f"عمر الحساب {(discord.utils.utcnow() - member.created_at).total_seconds() / 86400:.1f} يوم، المطلوب {days}"
    if ok:
        try:
            await member.timeout(None, reason="القبة الحديدية: نجح التحقق")
        except discord.HTTPException:
            pass
        await db.add_event(guild.id, "irondome_pass", target_id=member.id, target_name=str(member), level="low", details=f"{base} | نجح التحقق")
        e = _embed(member, days, False, "", ready_ts)
        e.title, e.color = "✅ القبة الحديدية: نجح التحقق", discord.Color.green()
        await _notify(guild.id, channel, e)
        return True
    if s["iron_dome_mode"] != "on" or not feature_enabled(guild.id):  # الإعدادات تغيّرت: نحرره بدون طرد
        try:
            await member.timeout(None)
        except discord.HTTPException:
            pass
        return False
    return await _kick(member, channel, days, ready_ts, base,
                       f"تم إخراجك من سيرفر **{guild.name}** لأن حسابك أقل من **{days} يوم** و{reason}.", reason)


async def handle_dm(message) -> bool:
    """جواب التحقق في الخاص. يرجع True لو الرسالة كانت جواب تحقق"""
    if message.guild is not None or message.author.bot:
        return False
    rows = await db.iron_for_user(message.author.id)
    if not rows:
        return False
    answer = re.sub(r"\D", "", message.content or "")
    if not answer:
        await message.channel.send("اكتب **الأرقام** اللي في الصورة (بدون كلام).")
        return True
    now = time.time()
    for row in rows:
        if answer == row["code"] and now < row["expires"]:
            if await _resolve(row, True):
                await message.channel.send("✅ تم التحقق، تقدر تتحدث في السيرفر الحين.")
            return True
    left = MAX_ATTEMPTS
    for row in rows:
        n = await db.iron_bump(row["guild_id"], row["user_id"])
        left = min(left, MAX_ATTEMPTS - n)
        if n >= MAX_ATTEMPTS:
            await _resolve(row, False, "استنفدت محاولات التحقق")
    await message.channel.send("❌ الأرقام غلط." + (f" باقي لك {left} محاولة." if left > 0 else " انتهت محاولاتك."))
    return True


async def sweep():
    """ينهي التحديات المنتهية: اللي ما جاوب ينطرد"""
    for row in await db.iron_expired():
        try:
            await _resolve(row, False, "ما جاوبت على التحقق في الوقت المحدد")
        except Exception as e:  # noqa: BLE001
            print(f"⚠️ [القبة الحديدية] sweep: {type(e).__name__}: {e}")


@tasks.loop(seconds=20)
async def _loop():
    await sweep()


async def setup(bot):
    global _bot
    _bot = bot
    if not _loop.is_running():
        _loop.start()


async def check_member(member: discord.Member, channel) -> bool:
    """True = العضو انطرد (نوقف بقية الفحوصات). False = نكمل الفحوصات العادية"""
    try:
        return await _check(member, channel)
    except Exception as e:  # noqa: BLE001  أي خطأ: ما نطرد أحد
        print(f"⚠️ [القبة الحديدية] {type(e).__name__}: {e}")
        return False


async def _check(member: discord.Member, channel) -> bool:
    guild = member.guild
    s = db.settings(guild.id)
    mode = s.get("iron_dome_mode", "off")
    if mode not in ("dry", "on") or not feature_enabled(guild.id):
        return False
    days = int(s.get("iron_dome_min_days", 7))
    age = discord.utils.utcnow() - member.created_at
    if age >= timedelta(days=days):
        return False
    if exempt_reason(member, s):
        return False

    ready_ts = int((member.created_at + timedelta(days=days)).timestamp())
    age_days = age.total_seconds() / 86400
    base = f"عمر الحساب {age_days:.1f} يوم، المطلوب {days}"

    # شروط الأمان قبل الطرد الفعلي: وإلا نحوّله لتجريبي
    note = ""
    me = guild.me
    if mode == "on":
        if channel is None:
            mode, note = "dry", "روم التنبيهات غير محدد: وضع تجريبي (حدد الروم عشان يشتغل الطرد)"
        elif me is None or not me.guild_permissions.kick_members:
            mode, note = "dry", "البوت ما عنده صلاحية طرد الأعضاء: وضع تجريبي"
        elif s.get("iron_dome_captcha") and not me.guild_permissions.moderate_members:
            mode, note = "dry", "البوت ما عنده صلاحية إسكات الأعضاء (للتحقق): وضع تجريبي"
        elif member.top_role >= me.top_role:
            mode, note = "dry", "رتبة العضو أعلى من رتبة البوت: وضع تجريبي"

    if mode == "dry":
        await db.add_event(guild.id, "irondome_dry", target_id=member.id, target_name=str(member), level="medium",
                           details=base + (f" | {note}" if note else ""))
        await _notify(guild.id, channel, _embed(member, days, True, "", ready_ts, note))
        return False

    if s.get("iron_dome_captcha"):
        return await _challenge(member, channel, s, days, ready_ts, base)
    return await _kick(member, channel, days, ready_ts, base,
                       f"تم إخراجك تلقائياً من سيرفر **{guild.name}** لأن حسابك أقل من **{days} يوم**، وهذي سياسة حماية يحددها السيرفر.")
