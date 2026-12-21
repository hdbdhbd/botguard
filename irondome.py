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
import time
from collections import defaultdict, deque
from datetime import timedelta

import discord

import db

MODES = ("off", "dry", "on")
DM_PER_MINUTE = 10
LOG_PER_MINUTE = 5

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
            mode, note = "dry", "البوت ما عنده صلاحية Kick Members: وضع تجريبي"
        elif member.top_role >= me.top_role:
            mode, note = "dry", "رتبة العضو أعلى من رتبة البوت: وضع تجريبي"

    if mode == "dry":
        await db.add_event(guild.id, "irondome_dry", target_id=member.id, target_name=str(member), level="medium",
                           details=base + (f" | {note}" if note else ""))
        await _notify(guild.id, channel, _embed(member, days, True, "", ready_ts, note))
        return False

    # ── طرد فعلي: رسالة خاصة (محدودة) ثم طرد ──
    dm_note = ""
    if _allow(_dm, guild.id, DM_PER_MINUTE):
        text = (f"مرحباً {member.name} 👋\n"
                f"تم إخراجك تلقائياً من سيرفر **{guild.name}** لأن حسابك أقل من **{days} يوم**، وهذي سياسة حماية يحددها السيرفر.\n"
                f"يكتمل عمر حسابك المطلوب في <t:{ready_ts}:D> (<t:{ready_ts}:R>).\n"
                f"حاول الانضمام من جديد بعد هذا التاريخ ✅")
        try:
            await asyncio.wait_for(member.send(text), timeout=5)
            dm_note = "أُرسلت ✅"
        except (discord.HTTPException, asyncio.TimeoutError):
            dm_note = "ما قدرنا نرسلها (الخاص مقفول) ⚠️"
    else:
        dm_note = "ما أُرسلت (حد الرسائل الخاصة) ⚠️"

    try:
        await member.kick(reason=f"القبة الحديدية: حساب أقل من {days} يوم")
    except discord.HTTPException as e:
        await db.add_event(guild.id, "irondome_fail", target_id=member.id, target_name=str(member), level="medium",
                           details=f"{base} | فشل الطرد: {type(e).__name__}")
        await _notify(guild.id, channel, _embed(member, days, True, dm_note, ready_ts, "فشل الطرد: تأكد من صلاحيات ورتبة البوت"))
        return False

    await db.add_event(guild.id, "irondome", target_id=member.id, target_name=str(member), level="medium",
                       details=f"{base} | الرسالة الخاصة: {dm_note}")
    await _notify(guild.id, channel, _embed(member, days, False, dm_note, ready_ts))
    return True
