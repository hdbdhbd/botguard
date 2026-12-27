# -*- coding: utf-8 -*-
"""♻️ استرجاع السيرفر: لقطات للرتب والرومات، وترجيع المحذوف من لوحة التحكم (للمالك فقط)."""
import asyncio
import json
import time

import discord
from aiohttp import web
from discord.ext import tasks

import db

EVERY_HOURS = 1
KEEP = {"auto": 72, "manual": 5}
JOBS = {}      # guild_id -> حالة آخر استرجاع
_tasks = set()
_bot = None


# ───────── اللقطات ─────────
def capture(guild) -> dict:
    roles = [{"id": r.id, "name": r.name, "perms": r.permissions.value, "color": r.color.value,
              "hoist": r.hoist, "mentionable": r.mentionable, "position": r.position,
              "members": [m.id for m in r.members]}
             for r in guild.roles if not r.is_default() and not r.managed]
    channels = []
    for c in guild.channels:
        channels.append({
            "id": c.id, "type": c.type.name, "name": c.name, "position": c.position,
            "category": c.category_id, "topic": getattr(c, "topic", None),
            "nsfw": getattr(c, "nsfw", False), "slowmode": getattr(c, "slowmode_delay", 0),
            "bitrate": getattr(c, "bitrate", None), "user_limit": getattr(c, "user_limit", None),
            "overwrites": [[t.id, "role" if isinstance(t, discord.Role) or getattr(t, "type", None) is discord.Role else "member",
                            *[p.value for p in o.pair()]] for t, o in c.overwrites.items()],
        })
    return {"roles": roles, "channels": channels}


async def list_snaps(gid: int) -> list:
    async with db._db.execute("SELECT id, ts, kind, data FROM snapshots WHERE guild_id=? ORDER BY id DESC", (gid,)) as cur:
        rows = await cur.fetchall()
    out = []
    for r in rows:
        d = json.loads(r["data"])
        out.append({"id": r["id"], "ts": r["ts"], "kind": r["kind"], "data": d,
                    "n_channels": len(d["channels"]), "n_roles": len(d["roles"])})
    return out


async def take(guild, kind: str = "auto", force: bool = False) -> bool:
    import alert  # يستورد restore، فنستورده هنا
    data = capture(guild)
    if kind == "auto" and not force:  # لو نص الرومات أو الرتب اختفت فجأة: غالباً اختراق، لا نزحم اللقطات السليمة
        if guild.id in alert.STATE:  # فيه تنبيه ينتظر قرار المالك
            await alert.raise_alert(guild)
            return False
        last = await list_snaps(guild.id)
        def lost(now, before):  # انحذف النص أو أكثر
            return before > 0 and len(now) <= before / 2
        if last and (lost(data["channels"], last[0]["n_channels"]) or lost(data["roles"], last[0]["n_roles"])):
            await alert.raise_alert(guild)
            return False
    await db._db.execute("INSERT INTO snapshots (guild_id, ts, kind, data) VALUES (?,?,?,?)",
                         (guild.id, time.time(), kind, json.dumps(data)))
    await db._db.execute(
        "DELETE FROM snapshots WHERE guild_id=? AND kind=? AND id NOT IN "
        "(SELECT id FROM snapshots WHERE guild_id=? AND kind=? ORDER BY id DESC LIMIT ?)",
        (guild.id, kind, guild.id, kind, KEEP[kind]))
    await db._db.commit()
    return True


# ───────── المقارنة ─────────
def plan(guild, data):
    """يرجع (خريطة القديم->الموجود، الرتب الناقصة، الرومات الناقصة). المطابقة بالآيدي ثم بالاسم."""
    ids, used = {}, set()

    def match(items, existing, same):
        missing = []
        live = {x.id for x in existing}
        for i in items:
            if i["id"] in live:
                ids[i["id"]] = i["id"]
                used.add(i["id"])
        for i in items:
            if i["id"] in ids:
                continue
            found = next((x for x in existing if x.id not in used and same(i, x)), None)
            if found:
                ids[i["id"]] = found.id
                used.add(found.id)
            else:
                missing.append(i)
        return missing

    roles = match(data["roles"], guild.roles, lambda i, x: x.name == i["name"] and not x.managed and not x.is_default())
    cats = [c for c in data["channels"] if c["type"] == "category"]
    rest = [c for c in data["channels"] if c["type"] != "category"]
    same = lambda i, x: x.name == i["name"] and x.type.name == i["type"] and x.category_id == ids.get(i["category"])  # noqa: E731
    channels = match(cats, guild.channels, same) + match(rest, guild.channels, same)
    return ids, roles, channels


# ───────── الاسترجاع ─────────
async def _create(guild, c, category, overwrites):
    kw = {"name": c["name"], "category": category, "overwrites": overwrites, "position": c["position"],
          "reason": "استرجاع السيرفر"}
    t = c["type"]
    if t == "category":
        kw.pop("category")
        return await guild.create_category(**kw)
    if t in ("voice", "stage_voice"):
        if t == "stage_voice":
            return await guild.create_stage_channel(**kw)
        if c["bitrate"]:
            kw["bitrate"] = min(c["bitrate"], int(guild.bitrate_limit))
        return await guild.create_voice_channel(user_limit=c["user_limit"] or 0, **kw)
    if c["topic"]:
        kw["topic"] = c["topic"]
    if t == "forum":
        return await guild.create_forum(**kw)
    return await guild.create_text_channel(nsfw=c["nsfw"], slowmode_delay=c["slowmode"] or 0,
                                           news=t == "news" and "COMMUNITY" in guild.features, **kw)


async def run(guild, data, job):
    ids, roles, channels = plan(guild, data)
    job["total"] = len(roles) + len(channels)
    mine = guild.me.guild_permissions

    # الأعلى أولاً: كل رتبة جديدة تنضاف أسفل القائمة فيطلع الترتيب صح
    for r in sorted(roles, key=lambda r: -r["position"]):
        try:
            perms = r["perms"] if mine.administrator else r["perms"] & mine.value
            role = await guild.create_role(name=r["name"], permissions=discord.Permissions(perms),
                                           colour=discord.Colour(r["color"]), hoist=r["hoist"],
                                           mentionable=r["mentionable"], reason="استرجاع السيرفر")
            ids[r["id"]] = role.id
            if perms != r["perms"]:
                job["errors"].append(f"رتبة {r['name']}: رجعت بصلاحيات ناقصة / Role restored with fewer permissions")
            for uid in r["members"]:
                m = guild.get_member(uid)
                if m:
                    try:
                        await m.add_roles(role, reason="استرجاع السيرفر")
                    except discord.HTTPException:
                        job["errors"].append(f"ما قدرت أعطي {m.name} رتبة {r['name']} / Could not give the role")
        except discord.HTTPException as e:
            job["errors"].append(f"رتبة {r['name']}: {e.text or e.status}")
        job["done"] += 1

    everyone = guild.default_role.id
    for c in sorted(channels, key=lambda c: (c["type"] != "category", c["position"])):
        ow = {}
        for tid, kind, allow, deny in c["overwrites"]:
            new = everyone if tid == guild.id else ids.get(tid, tid)
            if kind == "role" and guild.get_role(new) is None:
                continue
            ow[discord.Object(id=new, type=discord.Role if kind == "role" else discord.Member)] = \
                discord.PermissionOverwrite.from_pair(discord.Permissions(allow), discord.Permissions(deny))
        parent = guild.get_channel(ids.get(c["category"], 0))
        try:
            try:
                new = await _create(guild, c, parent, ow)
            except discord.Forbidden:  # ما نترك روم خاص مكشوف: ننشئه مخفي ونبلّغ المالك
                hidden = {guild.default_role: discord.PermissionOverwrite(view_channel=False)}
                new = await _create(guild, c, parent, hidden)
                job["errors"].append(f"#{c['name']}: رجع مخفي، اضبط صلاحياته يدوياً / Restored hidden, set its permissions manually")
            ids[c["id"]] = new.id
        except discord.HTTPException as e:
            job["errors"].append(f"#{c['name']}: {e.text or e.status}")
        job["done"] += 1

    # ربط إعدادات البوت بالآيديات الجديدة
    s = db.settings(guild.id)
    patch = {k: [ids.get(i, i) for i in s[k]] for k in ("command_channel_ids", "admin_role_ids", "rolewatch_role_ids")}
    patch["log_channel_id"] = ids.get(s["log_channel_id"], s["log_channel_id"])
    await db.save_settings(guild.id, patch)


async def _job(guild, data, job):
    try:
        await run(guild, data, job)
    except Exception as e:  # noqa: BLE001
        job["errors"].append(f"توقف الاسترجاع / Restore stopped: {type(e).__name__}: {e}")
    finally:
        job["running"] = False


# ───────── صفحة لوحة التحكم ─────────
def add_routes(app, require_guild, check_csrf, render):
    async def owner(request):
        sess, guild = await require_guild(request)
        if int(sess["user"]["id"]) != guild.owner_id:
            raise web.HTTPForbidden(text="هذي الصفحة لمالك السيرفر فقط. / Server owner only.")
        return sess, guild

    async def page(request):
        sess, guild = await owner(request)
        snaps = await list_snaps(guild.id)
        picked = next((s for s in snaps if str(s["id"]) == request.query.get("snap")), None)
        preview = plan(guild, picked["data"])[1:] if picked else None
        import alert
        lang = request.query.get("lang") or request.cookies.get("bg_lang")
        lang = "en" if lang == "en" else "ar"
        resp = render("restore.html", lang=lang, user=sess["user"], guild=guild, tab="restore", csrf=sess["csrf"],
                      snaps=snaps, picked=picked, preview=preview, job=JOBS.get(guild.id), limits=alert.limits(guild.id),
                      err=request.query.get("err", ""))
        resp.set_cookie("bg_lang", lang, max_age=31536000, samesite="Lax")
        return resp

    async def action(request):
        sess, guild = await owner(request)
        form = await request.post()
        check_csrf(sess, form)
        back = f"/dashboard/{guild.id}/restore"
        if JOBS.get(guild.id, {}).get("running"):
            raise web.HTTPSeeOther(back)
        if form.get("action") == "limits":
            import alert
            await alert.set_limits(guild.id, form.get("channels"), form.get("roles"), form.get("seconds"))
            raise web.HTTPSeeOther(back)
        if form.get("action") == "snapshot":
            await take(guild, "manual")
            raise web.HTTPSeeOther(back)
        snap = next((s for s in await list_snaps(guild.id) if str(s["id"]) == form.get("snap")), None)
        if not snap or str(form.get("confirm", "")).strip() != guild.name.strip():
            raise web.HTTPSeeOther(f"{back}?err=confirm&snap={snap['id'] if snap else ''}")
        perms = guild.me.guild_permissions
        if not (perms.manage_channels and perms.manage_roles):
            raise web.HTTPSeeOther(f"{back}?err=perms")
        job = JOBS[guild.id] = {"running": True, "done": 0, "total": 0, "errors": []}
        task = asyncio.create_task(_job(guild, snap["data"], job))
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
        raise web.HTTPSeeOther(back)

    app.router.add_get("/dashboard/{gid}/restore", page)
    app.router.add_post("/dashboard/{gid}/restore", action)


@tasks.loop(hours=EVERY_HOURS)
async def _loop():
    for guild in list(_bot.guilds):
        try:
            if not JOBS.get(guild.id, {}).get("running"):
                await take(guild)
        except Exception as e:  # noqa: BLE001
            print(f"⚠️ [اللقطات] {guild.name}: {type(e).__name__}: {e}")


@_loop.before_loop
async def _wait():
    await _bot.wait_until_ready()


async def init_db():
    await db._db.execute("CREATE TABLE IF NOT EXISTS snapshots (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                         "guild_id INTEGER NOT NULL, ts REAL NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL)")
    await db._db.commit()


async def setup(bot):
    global _bot
    _bot = bot
    await init_db()
    import alert
    await alert.setup(bot)
    if not _loop.is_running():
        _loop.start()
