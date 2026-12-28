# -*- coding: utf-8 -*-
"""🚨 تنبيه الاختراق: يوصل لمالك السيرفر بالخاص، والأزرار له وحده."""
import asyncio
import datetime as dt
import json
import time

import discord

import db
import lang
import restore

DEFAULTS = {"channels": 5, "roles": 5, "seconds": 3}   # يغيرها المالك من صفحة الاسترجاع
LIMITS = {}                 # gid -> حدود المالك
STATE = {}                  # gid -> التنبيه المفتوح (الحفظ التلقائي واقف طول ما هو موجود)
_hits = {}                  # (gid, نوع) -> [(وقت، فاعل)]
_bot = None


async def _save(gid):
    if gid in STATE:
        await db._db.execute("INSERT OR REPLACE INTO restore_state VALUES (?,?)", (gid, json.dumps(STATE[gid])))
    else:
        await db._db.execute("DELETE FROM restore_state WHERE guild_id=?", (gid,))
    await db._db.commit()


def _view(*buttons):
    v = discord.ui.View(timeout=None)
    for label, style, act, gid, uid in buttons:
        v.add_item(Button(act, gid, uid, label, style))
    return v


async def _dm(guild, text, view=None) -> bool:
    try:
        owner = guild.owner or await _bot.fetch_user(guild.owner_id)
        lang.CUR.set(guild.id)
        kw = {"view": view} if view else {}
        await owner.send(text[:1900], **kw)
        return True
    except discord.HTTPException as e:
        print(f"⚠️ [تنبيه] ما قدرت أراسل مالك {guild.name}: {e}")
        return False


async def _ask(guild):
    S = discord.ButtonStyle
    STATE[guild.id]["sent"] = await _dm(
        guild, f"🚨 **{guild.name}**: انحذفت رومات أو رتب بشكل مريب. وقفت الحفظ التلقائي لين تقرر.",
        _view(("استرجاع", S.danger, "restore", guild.id, 0), ("كل شي تمام", S.success, "ok", guild.id, 0)))
    await _save(guild.id)


async def raise_alert(guild):
    if guild.id in STATE:
        if not STATE[guild.id].get("sent"):
            await _ask(guild)
        return
    STATE[guild.id] = {"culprits": {}, "stripped": {}, "sent": True}   # نحجزها قبل أي await
    snaps = await restore.list_snaps(guild.id)
    if not snaps:
        STATE.pop(guild.id)
        return
    # نثبّت اللقطة السليمة أسبوع حتى لو ضغط "كل شي تمام"
    await db._db.execute("DELETE FROM snapshots WHERE kind='safe' AND ts<?", (time.time() - 7 * 86400,))
    cur = await db._db.execute("INSERT INTO snapshots (guild_id, ts, kind, data) VALUES (?,?,?,?)",
                               (guild.id, snaps[0]["ts"], "safe", json.dumps(snaps[0]["data"])))
    await db._db.commit()
    STATE[guild.id].update(snap=cur.lastrowid, since=snaps[0]["ts"])
    await _ask(guild)


async def _strip(guild, uid):
    """يسحب رتب الفاعل فوراً (ويحفظها عشان ترجع لو ضغط المالك سماح)."""
    m = guild.get_member(uid)
    if not m:
        return
    roles = [r for r in m.roles if not r.is_default() and not r.managed and r < guild.me.top_role]
    try:
        if roles:
            await m.remove_roles(*roles, reason="حذف جماعي مريب")
        for r in m.roles:  # رتبة البوت المدارة ما تنسحب، فنصفّر صلاحياتها
            if m.bot and r.managed and r < guild.me.top_role:
                await r.edit(permissions=discord.Permissions.none(), reason="حذف جماعي مريب")
    except discord.HTTPException as e:
        print(f"⚠️ [تنبيه] ما قدرت أسحب رتب {uid}: {e}")
    STATE[guild.id]["stripped"].setdefault(str(uid), []).extend(r.id for r in roles)
    await _save(guild.id)


def limits(gid) -> dict:
    return LIMITS.get(gid, DEFAULTS)


async def set_limits(gid, channels, roles, seconds):
    clamp = lambda v, lo, hi, d: max(lo, min(hi, int(v))) if str(v).isdecimal() else d  # noqa: E731
    new = {"channels": clamp(channels, 2, 50, 5), "roles": clamp(roles, 2, 50, 5), "seconds": clamp(seconds, 1, 60, 3)}
    LIMITS[gid] = new
    await db._db.execute("INSERT OR REPLACE INTO restore_limits VALUES (?,?)", (gid, json.dumps(new)))
    await db._db.commit()


async def on_audit(entry):
    kind = {discord.AuditLogAction.channel_delete: "channels", discord.AuditLogAction.role_delete: "roles"}.get(entry.action)
    guild, uid = entry.guild, entry.user_id
    if not kind or uid in (guild.owner_id, _bot.user.id):
        return
    cfg, now = limits(guild.id), time.time()
    hits = _hits[(guild.id, kind)] = [h for h in _hits.get((guild.id, kind), []) if now - h[0] <= cfg["seconds"]] + [(now, uid)]
    if len(hits) < cfg[kind]:
        return
    await raise_alert(guild)
    for who in {u for _, u in hits}:
        if guild.id in STATE and str(who) not in STATE[guild.id]["stripped"]:
            STATE[guild.id]["stripped"][str(who)] = []
            await _strip(guild, who)


async def _culprits(guild, since):
    found = {}
    after = dt.datetime.fromtimestamp(since, dt.timezone.utc)
    for action in (discord.AuditLogAction.channel_delete, discord.AuditLogAction.role_delete):
        try:
            async for e in guild.audit_logs(action=action, after=after, limit=200):
                if e.user_id not in (guild.owner_id, _bot.user.id):
                    found[str(e.user_id)] = found.get(str(e.user_id), 0) + 1
        except discord.HTTPException:
            await _dm(guild, "⚠️ ما أقدر أقرأ سجل التدقيق. عطني صلاحية View Audit Log.")
            break
    return found


async def _close(guild):
    STATE.pop(guild.id, None)
    await _save(guild.id)
    await restore.take(guild, force=True)
    await _dm(guild, f"✅ **{guild.name}**: رجع الحفظ التلقائي كل ساعة.")


async def _restore(guild):
    st = STATE[guild.id]
    snap = next((s for s in await restore.list_snaps(guild.id) if s["id"] == st["snap"]), None)
    perms = guild.me.guild_permissions
    if not snap or not (perms.manage_channels and perms.manage_roles):
        await _dm(guild, "⚠️ ما أقدر أسترجع: تأكد من صلاحية Manage Channels و Manage Roles.")
        return await _ask(guild)
    job = restore.JOBS[guild.id] = {"running": True, "done": 0, "total": 0, "errors": []}
    await restore._job(guild, snap["data"], job)
    await _dm(guild, f"♻️ خلص الاسترجاع: {job['done']} من {job['total']}.\n" + "\n".join(job["errors"][:15]))
    st["culprits"] = await _culprits(guild, st["since"])
    await _save(guild.id)
    if not st["culprits"]:
        return await _close(guild)
    S = discord.ButtonStyle
    for uid, count in st["culprits"].items():
        await _dm(guild, f"<@{uid}> (`{uid}`) حذف {count} روم/رتبة. وش أسوي فيه؟",
                  _view(("طرد", S.primary, "kick", guild.id, int(uid)), ("حظر", S.danger, "ban", guild.id, int(uid)),
                        ("سماح", S.success, "allow", guild.id, int(uid))))


class Button(discord.ui.DynamicItem[discord.ui.Button], template=r"rs:(?P<act>[a-z]+):(?P<gid>\d+):(?P<uid>\d+)"):
    """أزرار تشتغل حتى بعد إعادة تشغيل البوت."""

    def __init__(self, act, gid, uid, label="…", style=discord.ButtonStyle.secondary):
        super().__init__(discord.ui.Button(label=label, style=style, custom_id=f"rs:{act}:{gid}:{uid}"))
        self.act, self.gid, self.uid = act, gid, uid

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["act"], int(match["gid"]), int(match["uid"]), item.label, item.style)

    async def callback(self, interaction):
        lang.CUR.set(self.gid)
        guild = _bot.get_guild(self.gid)
        if not guild or interaction.user.id != guild.owner_id:
            return await interaction.response.send_message("هذا الزر لمالك السيرفر فقط.", ephemeral=True)
        st = STATE.get(guild.id)
        await interaction.response.edit_message(view=None)  # يمنع الضغط مرتين
        if not st:
            return await interaction.followup.send("هذا التنبيه انتهى.")
        S = discord.ButtonStyle
        if self.act == "ok":
            await interaction.followup.send("هل أنت متأكد؟", view=_view(
                ("نعم", S.success, "yes", guild.id, 0), ("لا", S.secondary, "no", guild.id, 0)))
        elif self.act == "yes":
            await _close(guild)
        elif self.act == "no":
            await _ask(guild)
        elif self.act == "restore":
            await interaction.followup.send("♻️ جاري الاسترجاع...")
            await _restore(guild)
        elif str(self.uid) in st["culprits"]:
            try:
                target = discord.Object(id=self.uid)
                if self.act == "kick":
                    await guild.kick(target, reason="قرار المالك بعد الاختراق")
                elif self.act == "ban":
                    await guild.ban(target, reason="قرار المالك بعد الاختراق")
                else:
                    m = guild.get_member(self.uid)
                    roles = [r for r in map(guild.get_role, st["stripped"].get(str(self.uid), [])) if r]
                    if m and roles:
                        await m.add_roles(*roles, reason="سمح له المالك")
                await interaction.followup.send("✅ تم.")
            except discord.HTTPException as e:
                return await interaction.followup.send(
                    f"❌ ما قدرت: {e.text or e.status}. ارفع رتبة البوت وجرب من جديد.", view=_view(
                        ("طرد", S.primary, "kick", guild.id, self.uid), ("حظر", S.danger, "ban", guild.id, self.uid),
                        ("سماح", S.success, "allow", guild.id, self.uid)))
            st["culprits"].pop(str(self.uid), None)
            await _save(guild.id)
            if not st["culprits"]:
                await _close(guild)


async def setup(bot):
    global _bot
    _bot = bot
    await db._db.execute("CREATE TABLE IF NOT EXISTS restore_state (guild_id INTEGER PRIMARY KEY, data TEXT NOT NULL)")
    async with db._db.execute("SELECT guild_id, data FROM restore_state") as cur:
        for row in await cur.fetchall():
            STATE[row[0]] = json.loads(row[1])
    await db._db.execute("CREATE TABLE IF NOT EXISTS restore_limits (guild_id INTEGER PRIMARY KEY, data TEXT NOT NULL)")
    async with db._db.execute("SELECT guild_id, data FROM restore_limits") as cur:
        for row in await cur.fetchall():
            LIMITS[row[0]] = json.loads(row[1])
    bot.add_dynamic_items(Button)
    bot.add_listener(on_audit, "on_audit_log_entry_create")
