# -*- coding: utf-8 -*-
"""
🚫 مكافحة السبام (مجانية): لو أحد أرسل N رسائل خلال X ثانية، يحصل على تحذير أو ميوت (Timeout).
كلها قابلة للتعديل من لوحة التحكم: العدد، الثواني، مدة الميوت بالدقائق، تحذير أول مرة أو لا، وحذف رسائل السبام.

الحذر:
- ما نقرأ محتوى الرسائل أبداً، بس نعدّها (ما نحتاج صلاحية Message Content).
- ما نطبّقها على: البوتات، مالك السيرفر، المخوّلين، ومن عنده صلاحيات إشراف (Administrator أو Manage Server أو
  Manage Messages أو Moderate Members أو طرد/حظر).
- لو للبوت ما عنده صلاحية Moderate Members أو رتبته أقل: ما يسوي شي (يسجّل فقط).
- التحذير الأول يتذكّره البوت 10 دقايق، وبعدها يرجع التحذير من جديد.
"""
import asyncio
import time
from collections import defaultdict, deque
from datetime import timedelta

import discord

import db

WARN_MEMORY = 600          # ثواني: لو تكرر السبام خلالها بعد التحذير ينكتم
KEEP = 30                  # أقصى عدد رسائل نحتفظ بها لكل عضو
LOG_PER_MINUTE = 5

_win = defaultdict(deque)  # (guild, user) -> [(وقت، رسالة)]
_warned: dict = {}
_logs = defaultdict(deque)
_calls = 0


def _is_staff(member: discord.Member, s: dict) -> bool:
    if member.bot or member.id == member.guild.owner_id:
        return True
    if member.id in s["admin_user_ids"] or any(r.id in s["admin_role_ids"] for r in member.roles):
        return True
    p = member.guild_permissions
    return bool(p.administrator or p.manage_guild or p.manage_messages or p.moderate_members or p.kick_members or p.ban_members)


def _prune(now: float):
    for key in [k for k, dq in _win.items() if not dq or dq[-1][0] < now - 60][:2000]:
        _win.pop(key, None)
    for key in [k for k, t in _warned.items() if t < now - WARN_MEMORY][:2000]:
        _warned.pop(key, None)


def _log_ok(guild_id: int) -> bool:
    now, dq = time.time(), _logs[guild_id]
    while dq and dq[0] < now - 60:
        dq.popleft()
    if len(dq) >= LOG_PER_MINUTE:
        return False
    dq.append(now)
    return True


async def _notify(guild_id: int, channel, title: str, member, detail: str, color):
    if channel is None or not _log_ok(guild_id):
        return
    e = discord.Embed(title=title, description=f"{member.mention} (`{member.id}`)\n{detail}", color=color, timestamp=discord.utils.utcnow())
    try:
        await channel.send(embed=e)
    except discord.HTTPException:
        pass


async def handle(message: discord.Message, log_channel) -> None:
    global _calls
    guild, author = message.guild, message.author
    if guild is None or not hasattr(author, "guild_permissions") or author.bot:
        return
    s = db.settings(guild.id)
    if not s["spam_enabled"]:
        return
    now = time.time()
    _calls += 1
    if _calls % 500 == 0:
        _prune(now)
    key = (guild.id, author.id)
    dq = _win[key]
    dq.append((now, message))
    while dq and (dq[0][0] < now - s["spam_seconds"] or len(dq) > KEEP):
        dq.popleft()
    if len(dq) < s["spam_msgs"]:
        return
    burst = [m for _, m in dq]
    dq.clear()
    if _is_staff(author, s):
        return

    me = guild.me
    minutes = s["spam_mute_minutes"]
    where = f"#{message.channel.name}" if hasattr(message.channel, "name") else "قناة"
    detail = f"{len(burst)} رسائل خلال {s['spam_seconds']} ثانية في {where}"

    if me is not None and s["spam_delete"] and me.guild_permissions.manage_messages:
        for m in burst:
            try:
                await m.delete()
            except discord.HTTPException:
                pass

    if s["spam_warn_first"] and now - _warned.get(key, 0) > WARN_MEMORY:
        _warned[key] = now
        await db.add_event(guild.id, "spam_warn", target_id=author.id, target_name=str(author), level="low", details=detail)
        try:
            await message.channel.send(
                f"⚠️ {author.mention} خفّف السرعة في الرسائل. لو تكرر بتاخذ ميوت {minutes} دقيقة.",
                delete_after=15, allowed_mentions=discord.AllowedMentions(users=[author]))
        except discord.HTTPException:
            pass
        await _notify(guild.id, log_channel, "⚠️ تحذير سبام", author, detail, discord.Color.orange())
        return

    if me is None or not me.guild_permissions.moderate_members or author.top_role >= me.top_role:
        await db.add_event(guild.id, "spam_fail", target_id=author.id, target_name=str(author), level="medium",
                           details=detail + " | ما قدرنا نكتمه: البوت يحتاج صلاحية Moderate Members ورتبة أعلى من العضو")
        await _notify(guild.id, log_channel, "⚠️ سبام: ما قدرنا نكتم العضو", author, detail + "\nأعطِ البوت صلاحية إسكات الأعضاء (Timeout) ورتبة أعلى.", discord.Color.red())
        return
    try:
        await author.timeout(timedelta(minutes=minutes), reason=f"مكافحة السبام: {detail}")
    except discord.HTTPException:
        await db.add_event(guild.id, "spam_fail", target_id=author.id, target_name=str(author), level="medium", details=detail + " | فشل الميوت")
        return
    _warned.pop(key, None)
    await db.add_event(guild.id, "spam_mute", target_id=author.id, target_name=str(author), level="medium", details=f"{detail} | ميوت {minutes} دقيقة")
    try:
        await message.channel.send(f"🔇 {author.mention} انكتم {minutes} دقيقة بسبب السبام.", delete_after=15,
                                   allowed_mentions=discord.AllowedMentions(users=[author]))
    except discord.HTTPException:
        pass
    await _notify(guild.id, log_channel, "🔇 ميوت بسبب السبام", author, f"{detail}\nمدة الميوت: {minutes} دقيقة", discord.Color.red())
