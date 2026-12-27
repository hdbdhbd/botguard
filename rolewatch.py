# -*- coding: utf-8 -*-
"""
👁️ مراقبة الرتب الإدارية (بريميوم): صاحب السيرفر يحدد رتب (مثل Admin و Mod)، والبوت ينبّه لما:
  • أحد ياخذ رتبة منها (ومن اللي أعطاه، وهل أعطى نفسه)
  • أحد تنسحب منه رتبة منها (ومن اللي سحبها)
  • إداري (عنده رتبة منها) يطلع من السيرفر، أو ينطرد، أو ينحظر (ومن اللي سوّاها)

يعتمد على سجل التدقيق (View Audit Log) لمعرفة اللي سوّاها. ولو ما قدر يعرف يكتب "غير معروف".
القفل تلقائي لما ينتهي الاشتراك.
"""
import asyncio
import time
from collections import defaultdict, deque

import discord

import db

LOG_PER_MINUTE = 8
_logs = defaultdict(deque)


def feature_enabled(guild_id: int) -> bool:
    return db.premium_active(guild_id)


def _log_ok(guild_id: int) -> bool:
    now, dq = time.time(), _logs[guild_id]
    while dq and dq[0] < now - 60:
        dq.popleft()
    if len(dq) >= LOG_PER_MINUTE:
        return False
    dq.append(now)
    return True


def _channel(guild):
    cid = db.settings(guild.id)["log_channel_id"]
    ch = guild.get_channel(cid) if cid else None
    return ch if isinstance(ch, discord.TextChannel) else None


def _watch(guild):
    """الرتب المراقبة لهذا السيرفر، أو None لو الميزة مطفية/مقفولة"""
    s = db.settings(guild.id)
    if not s["rolewatch_enabled"] or not feature_enabled(guild.id) or not s["rolewatch_role_ids"]:
        return None
    return s, set(s["rolewatch_role_ids"])


async def _find_actor(guild, target_id: int, action, role_ids=None, tries: int = 3):
    """يدور في سجل التدقيق على اللي نفّذ الإجراء (السجل يتأخر ثواني)"""
    for i in range(tries):
        await asyncio.sleep(1.2 if i == 0 else 1.8)
        try:
            async for e in guild.audit_logs(limit=15, action=action):
                if getattr(e.target, "id", None) != target_id or (discord.utils.utcnow() - e.created_at).total_seconds() > 25:
                    continue
                if role_ids:
                    changed = {r.id for r in (getattr(e.before, "roles", None) or [])} | {r.id for r in (getattr(e.after, "roles", None) or [])}
                    if changed and not (changed & role_ids):
                        continue
                return e.user
        except discord.HTTPException:
            return None
    return None


def _names(guild, ids) -> str:
    return "، ".join((guild.get_role(i).name if guild.get_role(i) else str(i)) for i in sorted(ids))


async def _report(guild, member, kind: str, title: str, roles: str, actor, note: str, color):
    s = db.settings(guild.id)
    who = f"{actor.mention} (`{actor.id}`)" if actor else "غير معروف (تأكد من صلاحية عرض سجل التدقيق)"
    await db.add_event(guild.id, kind, target_id=member.id, target_name=str(member), actor_id=getattr(actor, "id", 0),
                       actor_name=str(actor) if actor else "", level="high" if kind == "role_added" else "medium",
                       details=f"الرتب: {roles}" + (f" | {note}" if note else ""))
    ch = _channel(guild)
    if ch is None or not _log_ok(guild.id):
        return
    e = discord.Embed(title=title, color=color, timestamp=discord.utils.utcnow())
    e.add_field(name="العضو", value=f"{member.mention} (`{member.id}`)", inline=True)
    e.add_field(name="الرتب", value=roles[:1000] or "—", inline=True)
    e.add_field(name="بواسطة", value=who, inline=False)
    if note:
        e.set_footer(text=note)
    ping = f"<@{guild.owner_id}>" if s["rolewatch_ping"] and kind in ("role_added", "admin_left") else None
    roles = [i for i in s["ping_role_ids"] if guild.get_role(i)] if kind in ("role_added", "admin_left") else []
    ping = " ".join(filter(None, [ping, *(f"<@&{i}>" for i in roles)])) or None
    try:
        await ch.send(content=ping, embed=e, allowed_mentions=discord.AllowedMentions(users=[discord.Object(guild.owner_id)], roles=[discord.Object(i) for i in roles]))
    except discord.HTTPException:
        pass


async def on_member_update(before: discord.Member, after: discord.Member) -> None:
    try:
        w = _watch(after.guild)
        if w is None:
            return
        _, watch = w
        b, a = {r.id for r in before.roles}, {r.id for r in after.roles}
        added, removed = (a - b) & watch, (b - a) & watch
        if not (added or removed):
            return
        actor = await _find_actor(after.guild, after.id, discord.AuditLogAction.member_role_update, added | removed)
        selfgrant = actor is not None and actor.id == after.id
        if added:
            await _report(after.guild, after, "role_added", "🚨 تمت إضافة رتبة إدارية", _names(after.guild, added), actor,
                          "⚠️ أعطى نفسه الرتبة!" if selfgrant else "", discord.Color.red())
        if removed:
            await _report(after.guild, after, "role_removed", "🔻 تم سحب رتبة إدارية", _names(after.guild, removed), actor,
                          "سحب الرتبة من نفسه" if selfgrant else "", discord.Color.orange())
    except Exception as e:  # noqa: BLE001
        print(f"⚠️ [مراقبة الرتب] {type(e).__name__}: {e}")


async def on_member_remove(member: discord.Member) -> None:
    try:
        w = _watch(member.guild)
        if w is None:
            return
        held = {r.id for r in member.roles} & w[1]
        if not held:
            return
        guild, how, actor = member.guild, "غادر السيرفر بنفسه", None
        for action, label in ((discord.AuditLogAction.ban, "تم حظره"), (discord.AuditLogAction.kick, "تم طرده")):
            found = await _find_actor(guild, member.id, action, tries=2)
            if found is not None:
                how, actor = label, found
                break
        await _report(guild, member, "admin_left", f"👋 إداري خرج من السيرفر: {how}", _names(guild, held), actor,
                      "" if actor else "ما لقينا سجل طرد أو حظر، غالباً غادر بنفسه", discord.Color.blurple())
    except Exception as e:  # noqa: BLE001
        print(f"⚠️ [مراقبة الرتب] {type(e).__name__}: {e}")
