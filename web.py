# -*- coding: utf-8 -*-
"""لوحة التحكم (aiohttp + Jinja2): تسجيل دخول بديسكورد OAuth2 + إحصائيات + إعدادات لكل سيرفر.
بدون FastAPI وبدون أي مكتبة تحتاج تجميع، فتشتغل على Termux."""

import asyncio
import os
import secrets
import time
from pathlib import Path
from urllib.parse import urlencode

import aiohttp
import discord
from aiohttp import web
from jinja2 import Environment, FileSystemLoader, select_autoescape

import db
import devstats

BASE = Path(__file__).parent
SITE_NAME = os.getenv("BOT_NAME", "BotGuard")
CLIENT_ID = os.getenv("DISCORD_CLIENT_ID", "")
CLIENT_SECRET = os.getenv("DISCORD_CLIENT_SECRET", "")
BASE_URL = os.getenv("BASE_URL", "http://localhost:8000").rstrip("/")
REDIRECT_URI = f"{BASE_URL}/callback"
SECURE_COOKIES = BASE_URL.startswith("https://")
API = "https://discord.com/api/v10"
COOKIE = "bg_session"
SESSION_TTL = 7 * 86400
# View Channel + Send Messages + Embed Links + View Audit Log + Kick + Ban + Manage Roles
BOT_PERMISSIONS = 268455046
PAGE_SIZE = 30
ALLOW_INVITES = os.getenv("DEV_ALLOW_INVITES") == "1"          # زر رابط دعوة مؤقت للمطورين (معطّل افتراضياً)
ALERT_CHANNEL_ID = int(os.getenv("DEV_ALERT_CHANNEL_ID", "0") or 0)  # روم إشعارات التذاكر (اختياري)
MAX_OPEN_PER_GUILD = 3

CATEGORIES = {
    "alerts": "التنبيهات ما توصلني",
    "actions": "البوت ما يطرد أو يحظر",
    "settings": "ما فهمت إعداد معين",
    "suspicious": "حساسية فحص الحسابات المشبوهة",
    "bug": "البوت يشتغل بشكل غلط",
    "other": "شي ثاني",
}
TICKET_STATUS = {"open": "⏳ بانتظار مطوّر", "claimed": "🔧 قيد المعالجة", "solved": "✅ تم الحل", "closed": "⚫ مغلقة"}
GRANT_OPTIONS = {"1h": 3600, "24h": 86400, "ticket": 0}
GRANT_LABELS = {"1h": "ساعة وحدة", "24h": "24 ساعة", "ticket": "لين تنتهي التذكرة"}
LOCKED_FIELDS = ("admin_role_ids", "admin_user_ids")  # من يملك الصلاحية: للمالك فقط، المطور ما يلمسها
FIELD_LABELS = {
    "log_channel_id": "روم التنبيهات", "admin_role_ids": "الرتب الإدارية", "admin_user_ids": "أشخاص مخوّلون",
    "command_channel_ids": "رومات الأوامر", "trusted_bot_ids": "البوتات الموثوقة",
    "fake_check_enabled": "فحص الحسابات المشبوهة", "ping_for_suspicious": "منشن المالك للمشبوهين",
    "auto_quarantine": "الحجر التلقائي", "adder_action": "إجراء من أضاف بوت غير مخوّل",
    "new_account_days": "عمر الحساب الجديد (أيام)", "suspicion_threshold": "حد الشك",
    "high_score": "حد الخطورة العالية", "raid_count": "عدد حسابات الهجوم",
    "raid_window_seconds": "نافذة كشف الهجوم (ث)", "raid_cooldown_seconds": "تهدئة الهجوم (ث)",
}

EVENT_LABELS = {
    "suspicious": "⚠️ حساب مشبوه",
    "bot_join": "🤖 دخول بوت",
    "bot_trusted": "✅ بوت موثوق",
    "raid": "🚨 هجوم جماعي",
    "kick": "👢 طرد",
    "ban": "🔨 حظر",
    "approve": "✅ سماح",
    "settings": "⚙️ تعديل إعدادات",
    "dev_access": "🔑 إذن مطوّر",
}
LEVEL_LABELS = {"low": "سليم", "medium": "مشبوه", "high": "عالي الخطورة"}


class AuthRedirect(Exception):
    pass


class Forbidden(Exception):
    def __init__(self, message: str):
        self.message = message


def invite_url(guild_id: int = 0) -> str:
    params = {"client_id": CLIENT_ID, "permissions": BOT_PERMISSIONS, "scope": "bot applications.commands"}
    if guild_id:
        params.update({"guild_id": guild_id, "disable_guild_select": "true"})
    return "https://discord.com/oauth2/authorize?" + urlencode(params)


def redirect(url: str) -> web.Response:
    return web.Response(status=303, headers={"Location": url})


def same(a, b) -> bool:
    """مقارنة آمنة لنصوص (تتحمل أي حروف)"""
    return secrets.compare_digest(str(a).encode("utf-8"), str(b).encode("utf-8"))


def create_app(bot) -> web.Application:
    env = Environment(loader=FileSystemLoader(str(BASE / "templates")), autoescape=select_autoescape(["html"]))
    env.globals.update(
        site_name=SITE_NAME, EVENT_LABELS=EVENT_LABELS, LEVEL_LABELS=LEVEL_LABELS, invite_url=invite_url,
    )

    def render(name: str, status: int = 200, **ctx) -> web.Response:
        u = ctx.get("user")
        ctx.setdefault("is_dev", bool(u and devstats.is_dev(int(u["id"]))))
        html = env.get_template(name).render(**ctx)
        return web.Response(text=html, status=status, content_type="text/html")

    # ───────── الجلسات والصلاحيات ─────────
    async def get_session(request):
        sid = request.cookies.get(COOKIE)
        if not sid:
            return None
        await devstats.ensure(bot)
        data = await db.session_get(sid)
        if data:
            data["_sid"] = sid
        return data

    async def require_session(request) -> dict:
        sess = await get_session(request)
        if not sess:
            raise AuthRedirect()
        return sess

    async def can_manage(guild, user_id: int) -> bool:
        """نتحقق من صلاحية المستخدم من البوت نفسه (مو من المتصفح) عند كل طلب"""
        if user_id == guild.owner_id:
            return True
        member = guild.get_member(user_id)
        if member is None:
            try:
                member = await guild.fetch_member(user_id)
            except discord.HTTPException:
                return False
        perms = member.guild_permissions
        return perms.administrator or perms.manage_guild

    def gid_of(request) -> int:
        try:
            return int(request.match_info["gid"])
        except (KeyError, ValueError):
            raise web.HTTPNotFound()

    async def require_guild(request, allow_grant: bool = False):
        sess = await require_session(request)
        guild = bot.get_guild(gid_of(request))
        if guild is None:
            raise Forbidden("البوت غير موجود في هذا السيرفر. أضفه أولاً من صفحة السيرفرات.")
        uid = int(sess["user"]["id"])
        if await can_manage(guild, uid):
            return sess, guild
        if allow_grant and devstats.is_dev(uid):  # مطور معه إذن تعديل ساري من مالك السيرفر (صفحة الإعدادات فقط)
            grant = await db.active_grant(guild.id, uid)
            if grant:
                request["grant"] = grant
                return sess, guild
        raise Forbidden("ما عندك صلاحية إدارة هذا السيرفر (تحتاج Manage Server).")

    def check_csrf(sess: dict, form):
        token = str(form.get("csrf", ""))
        if not token or not same(token, sess.get("csrf", "")):
            raise Forbidden("انتهت صلاحية الطلب، حدّث الصفحة وجرب مرة ثانية.")

    @web.middleware
    async def middleware(request, handler):
        try:
            resp = await handler(request)
        except AuthRedirect:
            resp = redirect("/login")
        except Forbidden as e:
            sess = await get_session(request)
            resp = render("error.html", status=403, user=sess["user"] if sess else None,
                          title="غير مسموح", message=e.message)
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "same-origin"
        return resp

    # ───────── الصفحات العامة وتسجيل الدخول ─────────
    async def index(request):
        sess = await get_session(request)
        return render("index.html", user=sess["user"] if sess else None)

    async def login(request):
        if not CLIENT_ID:
            raise Forbidden("DISCORD_CLIENT_ID غير موجود في ملف .env")
        state = secrets.token_urlsafe(16)
        # مع Secret: code flow. بدونه: implicit grant (التوكن يرجع في الـ fragment ويتحقق منه السيرفر)
        url = "https://discord.com/oauth2/authorize?" + urlencode({
            "client_id": CLIENT_ID, "redirect_uri": REDIRECT_URI,
            "response_type": "code" if CLIENT_SECRET else "token",
            "scope": "identify guilds", "state": state, "prompt": "none",
        })
        resp = redirect(url)
        resp.set_cookie("bg_state", state, max_age=600, httponly=True, samesite="Lax", secure=SECURE_COOKIES)
        return resp

    def finish_login_response(sid: str, as_json: bool) -> web.Response:
        resp = web.json_response({"ok": True, "redirect": "/dashboard"}) if as_json else redirect("/dashboard")
        resp.set_cookie(COOKIE, sid, max_age=SESSION_TTL, httponly=True, samesite="Lax", secure=SECURE_COOKIES)
        resp.del_cookie("bg_state")
        return resp

    def build_session_data(u: dict, raw_guilds: list) -> dict:
        user = {"id": u["id"], "name": u.get("global_name") or u["username"], "avatar": u.get("avatar")}
        guilds = [
            {"id": g["id"], "name": g["name"], "icon": g.get("icon"),
             "owner": g.get("owner", False), "permissions": g.get("permissions", "0")}
            for g in raw_guilds
        ]
        return {"user": user, "guilds": guilds, "csrf": secrets.token_urlsafe(24)}

    async def callback(request):
        if not CLIENT_SECRET:  # implicit: التوكن في الـ fragment، تقرأه صفحة صغيرة وترسله لـ /auth/complete
            return render("callback.html", user=None)
        code = request.query.get("code", "")
        state = request.query.get("state", "")
        if request.query.get("error") or not code:
            return redirect("/")
        saved_state = request.cookies.get("bg_state", "")
        if not state or not saved_state or not same(state, saved_state):
            raise Forbidden("فشل التحقق من تسجيل الدخول (state). جرّب تسجيل الدخول من جديد.")

        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as client:
            async with client.post(f"{API}/oauth2/token", data={
                "client_id": CLIENT_ID, "client_secret": CLIENT_SECRET, "grant_type": "authorization_code",
                "code": code, "redirect_uri": REDIRECT_URI,
            }) as tok:
                if tok.status != 200:
                    raise Forbidden("ديسكورد رفض تسجيل الدخول. تأكد من Client Secret ومن رابط الـ Redirect.")
                access_token = (await tok.json())["access_token"]
            headers = {"Authorization": f"Bearer {access_token}"}
            async with client.get(f"{API}/users/@me", headers=headers) as me:
                if me.status != 200:
                    raise Forbidden("تعذر جلب معلومات حسابك من ديسكورد.")
                u = await me.json()
            async with client.get(f"{API}/users/@me/guilds", headers=headers) as gs:
                if gs.status != 200:
                    raise Forbidden("تعذر جلب قائمة سيرفراتك من ديسكورد.")
                raw_guilds = await gs.json()

        sid = await db.session_create(build_session_data(u, raw_guilds), SESSION_TTL)
        return finish_login_response(sid, as_json=False)

    async def auth_complete(request):
        """يستلم توكن الـ implicit grant من الصفحة، ويتحقق أنه صادر لتطبيقنا نحن، ثم ينشئ الجلسة"""
        def fail(msg: str, code: int = 403):
            return web.json_response({"ok": False, "error": msg}, status=code)

        try:
            body = await request.json()
        except Exception:
            return fail("طلب غير صالح.", 400)
        token = str(body.get("access_token", ""))
        state = str(body.get("state", ""))
        saved_state = request.cookies.get("bg_state", "")
        if not token or not state or not saved_state or not same(state, saved_state):
            return fail("فشل التحقق من تسجيل الدخول (state). جرّب تسجيل الدخول من جديد.")

        headers = {"Authorization": f"Bearer {token}"}
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as client:
            async with client.get(f"{API}/oauth2/@me", headers=headers) as info:
                if info.status != 200:
                    return fail("ديسكورد رفض التوكن.")
                data = await info.json()
            # أهم فحص: التوكن لازم يكون صادر لتطبيقنا (يمنع استخدام توكن من تطبيق ثاني)
            if str(data.get("application", {}).get("id")) != str(CLIENT_ID) or not data.get("user"):
                return fail("هذا التوكن ما صدر لهذا التطبيق.")
            async with client.get(f"{API}/users/@me/guilds", headers=headers) as gs:
                if gs.status != 200:
                    return fail("تعذر جلب قائمة سيرفراتك من ديسكورد.")
                raw_guilds = await gs.json()

        sid = await db.session_create(build_session_data(data["user"], raw_guilds), SESSION_TTL)
        return finish_login_response(sid, as_json=True)

    async def logout(request):
        sid = request.cookies.get(COOKIE)
        if sid:
            await db.session_delete(sid)
        resp = redirect("/")
        resp.del_cookie(COOKIE)
        return resp

    # ───────── قائمة السيرفرات ─────────
    async def dashboard(request):
        sess = await require_session(request)
        guilds = []
        for g in sess["guilds"]:
            perms = int(g.get("permissions") or 0)
            if g.get("owner") or perms & 0x8 or perms & 0x20:
                gid = int(g["id"])
                guilds.append({**g, "in_bot": bot.get_guild(gid) is not None, "invite": invite_url(gid)})
        guilds.sort(key=lambda x: (not x["in_bot"], x["name"].lower()))
        return render("dashboard.html", user=sess["user"], guilds=guilds)

    # ───────── نظرة عامة ─────────
    async def overview(request):
        sess, guild = await require_guild(request)
        gid = guild.id
        try:
            days = int(request.query.get("days", "7"))
        except ValueError:
            days = 7
        if days not in (1, 7, 30):
            days = 7
        st = await db.stats(gid, time.time() - days * 86400)
        series = await db.timeseries(gid, max(days, 7))
        recent, _ = await db.list_events(gid, limit=8)
        s = db.settings(gid)

        warnings = []
        me = guild.me
        if me is not None:
            need = {
                "view_audit_log": "عرض سجل التدقيق (لمعرفة من أضاف البوت)",
                "kick_members": "طرد الأعضاء",
                "ban_members": "حظر الأعضاء",
                "manage_roles": "إدارة الرتب (للحجر التلقائي)",
            }
            missing = [label for key, label in need.items() if not getattr(me.guild_permissions, key)]
            if missing:
                warnings.append("ينقص البوت صلاحيات: " + "، ".join(missing))
        ch = guild.get_channel(s["log_channel_id"]) if s["log_channel_id"] else None
        if ch is None:
            warnings.append("روم التنبيهات غير محدد: ما راح توصلك تنبيهات لين تحدده من الإعدادات.")
        if not s["admin_role_ids"] and not s["admin_user_ids"]:
            warnings.append("ما حددت رتبة إدارية: حالياً مالك السيرفر فقط يقدر يستخدم الأزرار والأوامر.")

        cards = [
            ("👥", "الأعضاء الجدد", st["joins_total"], ""),
            ("⚠️", "حسابات مشبوهة", st["levels"]["medium"] + st["levels"]["high"], "warn"),
            ("🤖", "بوتات أُضيفت", st["bots"], ""),
            ("👢", "طُرد", st["kicked"], "danger"),
            ("🔨", "حُظر", st["banned"], "danger"),
            ("✅", "سُمح لهم", st["approved"], "ok"),
            ("🚨", "هجمات مكتشفة", st["raids"], "danger"),
            ("⏳", "بانتظار القرار", st["pending"], "warn"),
        ]
        return render(
            "overview.html", user=sess["user"], guild=guild, tab="overview", days=days,
            stats=st, series=series, recent=recent, cards=cards, warnings=warnings,
        )

    # ───────── السجل ─────────
    async def activity(request):
        sess, guild = await require_guild(request)
        type_filter = request.query.get("type", "")
        if type_filter not in EVENT_LABELS:
            type_filter = ""
        try:
            page = max(1, int(request.query.get("page", "1")))
        except ValueError:
            page = 1
        rows, total = await db.list_events(guild.id, type_filter, PAGE_SIZE, (page - 1) * PAGE_SIZE)
        pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
        return render(
            "activity.html", user=sess["user"], guild=guild, tab="activity",
            rows=rows, total=total, page=page, pages=pages, type=type_filter,
        )

    # ───────── الإعدادات ─────────
    def settings_context(guild, s: dict) -> dict:
        return {
            "channels": [{"id": str(c.id), "name": c.name} for c in guild.text_channels],
            "roles": [
                {"id": str(r.id), "name": r.name, "color": f"#{r.color.value:06x}" if r.color.value else ""}
                for r in sorted(guild.roles, key=lambda r: -r.position) if not r.is_default() and not r.managed
            ],
            "sel_roles": {str(i) for i in s["admin_role_ids"]},
            "sel_cmd_channels": {str(i) for i in s["command_channel_ids"]},
            "log_channel": str(s["log_channel_id"] or ""),
            "admin_users_text": "\n".join(str(i) for i in s["admin_user_ids"]),
            "trusted_bots_text": "\n".join(str(i) for i in s["trusted_bot_ids"]),
        }

    async def settings_page(request):
        sess, guild = await require_guild(request, allow_grant=True)
        s = db.settings(guild.id)
        grant = request.get("grant")
        return render(
            "settings.html", user=sess["user"], guild=guild, tab="settings", s=s, csrf=sess["csrf"],
            grant=grant, locked=bool(grant), changes=await db.changes_list(guild.id, 8),
            saved=request.query.get("saved") == "1", test=request.query.get("test", ""),
            **settings_context(guild, s),
        )

    async def settings_save(request):
        sess, guild = await require_guild(request, allow_grant=True)
        grant = request.get("grant")
        form = await request.post()
        check_csrf(sess, form)

        def num(key, lo, hi, default):
            try:
                return max(lo, min(hi, int(form.get(key, default))))
            except (TypeError, ValueError):
                return default

        channel_ids = {c.id for c in guild.text_channels}
        role_ids = {r.id for r in guild.roles if not r.is_default()}

        def pick(key, allowed):
            out = []
            for v in form.getall(key, []):
                if str(v).isdigit() and int(v) in allowed:
                    out.append(int(v))
            return out

        raw_log = str(form.get("log_channel_id", ""))
        log_channel_id = int(raw_log) if raw_log.isdigit() else 0
        if log_channel_id not in channel_ids:
            log_channel_id = 0

        threshold = num("suspicion_threshold", 1, 10, 2)
        adder_action = form.get("adder_action")
        patch = {
            "log_channel_id": log_channel_id,
            "admin_role_ids": pick("admin_role_ids", role_ids),
            "command_channel_ids": pick("command_channel_ids", channel_ids),
            "admin_user_ids": db.parse_ids(str(form.get("admin_user_ids", "")))[:50],
            "trusted_bot_ids": db.parse_ids(str(form.get("trusted_bot_ids", "")))[:100],
            "fake_check_enabled": "fake_check_enabled" in form,
            "ping_for_suspicious": "ping_for_suspicious" in form,
            "auto_quarantine": "auto_quarantine" in form,
            "adder_action": adder_action if adder_action in ("alert", "kick_bot") else "alert",
            "new_account_days": num("new_account_days", 1, 90, 7),
            "suspicion_threshold": threshold,
            "high_score": max(threshold, num("high_score", 1, 15, 4)),
            "raid_count": num("raid_count", 2, 50, 5),
            "raid_window_seconds": num("raid_window_seconds", 30, 3600, 180),
            "raid_cooldown_seconds": num("raid_cooldown_seconds", 60, 7200, 600),
        }
        if grant:  # المطور ما يغيّر من يملك الصلاحية في السيرفر
            for k in LOCKED_FIELDS:
                patch.pop(k, None)
        old = db.settings(guild.id)
        norm = lambda v: sorted(v) if isinstance(v, list) else v  # noqa: E731
        changed = [k for k, v in patch.items() if norm(old.get(k)) != norm(v)]
        await db.save_settings(guild.id, patch)
        if changed:
            await record_changes(sess, guild, old, patch, changed, grant)
        return redirect(f"/dashboard/{guild.id}/settings?saved=1")

    async def send_test(request):
        sess, guild = await require_guild(request, allow_grant=True)
        form = await request.post()
        check_csrf(sess, form)
        s = db.settings(guild.id)
        ch = guild.get_channel(s["log_channel_id"]) if s["log_channel_id"] else None
        result = "nochannel"
        if isinstance(ch, discord.TextChannel):
            try:
                await ch.send(embed=discord.Embed(
                    title="✅ رسالة تجربة",
                    description=f"أرسلها {sess['user']['name']} من لوحة التحكم. التنبيهات راح توصل هنا.",
                    color=discord.Color.green(),
                ))
                result = "ok"
            except discord.HTTPException:
                result = "fail"
        return redirect(f"/dashboard/{guild.id}/settings?test={result}")

    # ───────── تسجيل تعديلات الإعدادات ─────────
    def fmt_val(key, val, guild) -> str:
        if key == "log_channel_id":
            ch = guild.get_channel(val) if val else None
            return f"#{ch.name}" if ch else "غير محدد"
        if key == "admin_role_ids":
            return "، ".join((guild.get_role(i).name if guild.get_role(i) else str(i)) for i in val) or "—"
        if key == "command_channel_ids":
            return "، ".join(("#" + guild.get_channel(i).name if guild.get_channel(i) else str(i)) for i in val) or "كل الرومات"
        if isinstance(val, list):
            return "، ".join(str(x) for x in val) or "—"
        if isinstance(val, bool):
            return "مفعّل" if val else "معطّل"
        if key == "adder_action":
            return "طرد البوت" if val == "kick_bot" else "تنبيه فقط"
        return str(val)[:200]

    async def record_changes(sess, guild, old: dict, patch: dict, changed: list, grant):
        uid, name = int(sess["user"]["id"]), sess["user"]["name"]
        rows = [{
            "guild_id": guild.id, "actor_id": uid, "actor_name": name, "ticket_id": grant["id"] if grant else 0,
            "via": "dev" if grant else "manager", "field": FIELD_LABELS.get(k, k),
            "old": fmt_val(k, old.get(k), guild), "new": fmt_val(k, patch[k], guild),
        } for k in changed]
        await db.change_add(rows)
        summary = "؛ ".join(f"{r['field']}: {r['old']} ← {r['new']}" for r in rows)[:900]
        await db.add_event(guild.id, "settings", actor_id=uid, actor_name=name, details=summary)
        if not grant:
            return
        await sysmsg(grant["id"], f"⚙️ عدّل المطوّر {name} الإعدادات:\n" + "\n".join(
            f"• {r['field']}: {r['old']} ← {r['new']}" for r in rows))
        ch = guild.get_channel(db.settings(guild.id)["log_channel_id"] or 0)
        if isinstance(ch, discord.TextChannel):
            embed = discord.Embed(title="🛠️ مطوّر عدّل إعدادات البوت",
                                  description=f"{name} • تذكرة #{grant['id']} (بموافقة مالك السيرفر)",
                                  color=discord.Color.blurple(), timestamp=discord.utils.utcnow())
            for r in rows[:10]:
                embed.add_field(name=r["field"], value=f"{r['old']} ← {r['new']}"[:1000], inline=False)
            try:
                await ch.send(embed=embed)
            except discord.HTTPException:
                pass

    # ───────── التذاكر (طلب مساعدة المطورين) ─────────
    _tasks, _last_notify, _last_msg = set(), {}, {}

    def spawn(coro):
        t = asyncio.create_task(coro)
        _tasks.add(t)
        t.add_done_callback(_tasks.discard)

    async def dm(uid: int, text: str, key=None, every: int = 600):
        now = time.time()
        if key is not None:
            if now - _last_notify.get((uid, key), 0) < every:
                return
            _last_notify[(uid, key)] = now
        try:
            user = bot.get_user(uid) or await bot.fetch_user(uid)
            await user.send(text)
        except Exception:  # noqa: BLE001
            pass

    async def alert_devs(text: str):
        for uid in devstats.all_dev_ids():
            await dm(uid, text)
        ch = bot.get_channel(ALERT_CHANNEL_ID) if ALERT_CHANNEL_ID else None
        if ch is not None:
            try:
                await ch.send(discord.utils.escape_mentions(text), allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                pass

    async def sysmsg(tid: int, text: str):
        await db.msg_add(tid, 0, "", "system", text)

    async def refresh_grant(t: dict) -> dict:
        """لو انتهت مدة الإذن نحدّث الحالة ونسجلها في المحادثة"""
        if t["grant_status"] == "active" and t["grant_expires"] and t["grant_expires"] <= time.time():
            await db.ticket_update(t["id"], grant_status="expired")
            await sysmsg(t["id"], "⌛ انتهت مدة إذن التعديل. لو المطوّر يحتاج مدة أطول يطلب إذن جديد.")
            return await db.ticket_get(t["id"])
        return t

    async def require_dev(request):
        sess = await require_session(request)
        uid = int(sess["user"]["id"])
        if not devstats.is_dev(uid):
            raise Forbidden("هذي الصفحة للمطورين فقط.")
        return sess, uid

    async def require_ticket(request):
        """المطورين يشوفون كل التذاكر. غيرهم: بس إدارة السيرفر صاحب التذكرة (يتأكد البوت عند كل طلب)"""
        sess = await require_session(request)
        try:
            tid = int(request.match_info["tid"])
        except (KeyError, ValueError):
            raise web.HTTPNotFound()
        t = await db.ticket_get(tid)
        if not t:
            raise web.HTTPNotFound()
        uid = int(sess["user"]["id"])
        if devstats.is_dev(uid):
            role = "dev"
        else:
            guild = bot.get_guild(t["guild_id"])
            if guild is None or not await can_manage(guild, uid):
                raise Forbidden("ما عندك صلاحية على هذي التذكرة.")
            role = "owner" if uid == guild.owner_id else "staff"
        return sess, await refresh_grant(t), role, uid

    async def support_page(request):
        sess, guild = await require_guild(request)
        tickets = await db.tickets_list(guild.id, limit=30)
        return render(
            "support.html", user=sess["user"], guild=guild, tab="support", tickets=tickets, csrf=sess["csrf"],
            categories=CATEGORIES, statuses=TICKET_STATUS, err=request.query.get("err", ""),
            max_open=MAX_OPEN_PER_GUILD,
        )

    async def support_new(request):
        sess, guild = await require_guild(request)
        form = await request.post()
        check_csrf(sess, form)
        back = f"/dashboard/{guild.id}/support"
        subject = str(form.get("subject", "")).strip()[:100]
        body = str(form.get("body", "")).strip()[:2000]
        category = str(form.get("category", "other"))
        if category not in CATEGORIES:
            category = "other"
        if len(subject) < 3 or len(body) < 10:
            return redirect(back + "?err=short")
        if await db.ticket_count_open(guild.id) >= MAX_OPEN_PER_GUILD:
            return redirect(back + "?err=limit")
        uid, name = int(sess["user"]["id"]), sess["user"]["name"]
        tid = await db.ticket_create(guild.id, guild.name, uid, name, category, subject, devstats.health_snapshot(guild))
        await db.msg_add(tid, uid, name, "owner" if uid == guild.owner_id else "staff", body)
        await sysmsg(tid, "تم فتح التذكرة وإرفاق فحص تلقائي لحالة البوت في سيرفرك. بانتظار أول مطوّر يستلمها.")
        spawn(alert_devs(f"🆘 تذكرة جديدة #{tid} من سيرفر {guild.name}\n{CATEGORIES[category]}: {subject}\n{BASE_URL}/support/{tid}"))
        return redirect(f"/support/{tid}")

    async def ticket_page(request):
        sess, t, role, uid = await require_ticket(request)
        guild = bot.get_guild(t["guild_id"])
        return render(
            "ticket.html", user=sess["user"], t=t, role=role, uid=uid, guild=guild, csrf=sess["csrf"],
            msgs=await db.msgs_list(t["id"]), changes=await db.changes_list(t["guild_id"], 20, t["id"]),
            categories=CATEGORIES, statuses=TICKET_STATUS, grant_options=GRANT_LABELS,
            is_owner=guild is not None and uid == guild.owner_id,
            is_assignee=role == "dev" and t["assignee_id"] == uid,
            live=devstats.check_guild(guild)[0] if guild else "gone",
        )

    async def ticket_messages(request):
        sess, t, role, uid = await require_ticket(request)
        try:
            after = int(request.query.get("after", "0"))
        except ValueError:
            after = 0
        msgs = await db.msgs_list(t["id"], after)
        return web.json_response({
            "messages": [{"id": m["id"], "ts": m["ts"], "name": m["author_name"], "role": m["role"], "body": m["body"]}
                         for m in msgs],
            "state": f"{t['status']}|{t['grant_status']}|{t['assignee_id']}",
        }, headers={"Cache-Control": "no-store"})

    async def ticket_post(request):
        sess, t, role, uid = await require_ticket(request)
        form = await request.post()
        check_csrf(sess, form)
        as_json = "application/json" in request.headers.get("Accept", "")

        def done(ok: bool, msg: str = "", status: int = 200):
            if as_json:
                return web.json_response({"ok": ok, "error": msg}, status=status)
            if not ok:
                raise Forbidden(msg)
            return redirect(f"/support/{t['id']}")

        body = str(form.get("body", "")).strip()[:2000]
        if not body:
            return done(False, "الرسالة فاضية.", 400)
        if t["status"] == "closed":
            return done(False, "التذكرة مغلقة. أعد فتحها أول.", 409)
        now, key = time.time(), (t["id"], uid)
        if now - _last_msg.get(key, 0) < 1.5:
            return done(False, "بطّئ شوي.", 429)
        _last_msg[key] = now
        if await db.msg_count(t["id"]) >= 500:
            return done(False, "وصلت التذكرة للحد الأقصى من الرسائل. افتح تذكرة جديدة.", 409)

        name = sess["user"]["name"]
        guild = bot.get_guild(t["guild_id"])
        if role == "dev":
            if t["status"] == "open" and t["assignee_id"] == 0 and await db.ticket_claim(t["id"], uid, name):
                await sysmsg(t["id"], f"🔧 استلم المطوّر {name} التذكرة")
                t = await db.ticket_get(t["id"])
            if t["assignee_id"] != uid:
                return done(False, "التذكرة مستلمة من مطوّر ثاني (أو ما استلمتها بعد).", 403)
            mrole = "dev"
        else:
            mrole = role
            if t["status"] == "solved":  # رد بعد الحل = المشكلة باقية
                await db.ticket_update(t["id"], status="claimed")
        await db.msg_add(t["id"], uid, name, mrole, body)

        link = f"{BASE_URL}/support/{t['id']}"
        if mrole == "dev":
            targets = {t["opener_id"]} | ({guild.owner_id} if guild else set())
            for target in targets:
                spawn(dm(target, f"💬 رد جديد من المطوّر على التذكرة #{t['id']}: {link}", ("m", t["id"]), 600))
        elif t["assignee_id"]:
            spawn(dm(t["assignee_id"], f"💬 رد جديد من {name} على التذكرة #{t['id']}: {link}", ("m", t["id"]), 300))
        return done(True)

    async def ticket_action(request):
        sess, t, role, uid = await require_ticket(request)
        form = await request.post()
        check_csrf(sess, form)
        act = str(form.get("action", ""))
        tid, name, now = t["id"], sess["user"]["name"], time.time()
        guild = bot.get_guild(t["guild_id"])
        is_owner = guild is not None and uid == guild.owner_id
        is_assignee = role == "dev" and t["assignee_id"] == uid
        closed = t["status"] == "closed"
        link = f"{BASE_URL}/support/{tid}"
        grant_live = t["grant_status"] in ("active", "requested")

        if act == "claim" and role == "dev" and t["status"] == "open":
            if not await db.ticket_claim(tid, uid, name):
                raise Forbidden("استلمها مطوّر ثاني قبلك.")
            await sysmsg(tid, f"🔧 استلم المطوّر {name} التذكرة")
            spawn(dm(t["opener_id"], f"🔧 المطوّر {name} استلم تذكرتك #{tid}: {link}"))
        elif act == "release" and is_assignee and not closed:
            await db.ticket_update(tid, status="open", assignee_id=0, assignee_name="", grant_status="none", grant_expires=0)
            await sysmsg(tid, f"↩️ تخلى المطوّر {name} عن التذكرة. رجعت بانتظار مطوّر.")
        elif act == "request_grant" and is_assignee and t["status"] == "claimed" \
                and t["grant_status"] in ("none", "revoked", "expired"):
            await db.ticket_update(tid, grant_status="requested")
            await sysmsg(tid, f"🔑 طلب المطوّر {name} إذن تعديل إعدادات البوت في هذا السيرفر. القرار لمالك السيرفر فقط.")
            if guild:
                spawn(dm(guild.owner_id, f"🔑 مطوّر يطلب إذن تعديل إعدادات البوت في {guild.name} (تذكرة #{tid}): {link}"))
        elif act == "approve_grant" and is_owner and t["grant_status"] == "requested" and not closed:
            dur = str(form.get("duration", "1h"))
            dur = dur if dur in GRANT_OPTIONS else "1h"
            await db.ticket_update(tid, grant_status="active", grant_by=uid,
                                   grant_expires=(now + GRANT_OPTIONS[dur]) if GRANT_OPTIONS[dur] else 0)
            await sysmsg(tid, f"✅ وافق {name} (مالك السيرفر) للمطوّر {t['assignee_name']} على تعديل الإعدادات. المدة: {GRANT_LABELS[dur]}.")
            await db.add_event(t["guild_id"], "dev_access", target_id=t["assignee_id"], target_name=t["assignee_name"],
                               actor_id=uid, actor_name=name, details=f"إذن تعديل إعدادات ({GRANT_LABELS[dur]}) - تذكرة #{tid}")
            spawn(dm(t["assignee_id"], f"✅ وافق مالك السيرفر على إذن التعديل (تذكرة #{tid}): {link}"))
        elif act == "deny_grant" and is_owner and t["grant_status"] == "requested":
            await db.ticket_update(tid, grant_status="none")
            await sysmsg(tid, f"⛔ رفض {name} طلب إذن التعديل.")
        elif act == "revoke_grant" and (is_owner or is_assignee) and t["grant_status"] == "active":
            await db.ticket_update(tid, grant_status="revoked", grant_expires=0)
            await sysmsg(tid, f"🔒 سُحب إذن التعديل بواسطة {name}.")
            await db.add_event(t["guild_id"], "dev_access", target_id=t["assignee_id"], target_name=t["assignee_name"],
                               actor_id=uid, actor_name=name, details=f"سُحب إذن التعديل - تذكرة #{tid}")
        elif act == "solve" and is_assignee and t["status"] == "claimed":
            await db.ticket_update(tid, status="solved", grant_status="revoked" if grant_live else t["grant_status"], grant_expires=0)
            await sysmsg(tid, f"🟢 حدّد {name} المشكلة كمحلولة. لو باقية اكتب ردّ وترجع المعالجة، أو أغلق التذكرة.")
            spawn(dm(t["opener_id"], f"🟢 تذكرتك #{tid} انحلّت. راجعها وأغلقها لو تمام: {link}"))
        elif act == "close" and not closed:
            await db.ticket_update(tid, status="closed", closed_ts=now,
                                   grant_status="revoked" if grant_live else t["grant_status"], grant_expires=0)
            await sysmsg(tid, f"⚫ أغلق {name} التذكرة. أي إذن تعديل انسحب تلقائياً.")
        elif act == "reopen" and t["status"] in ("closed", "solved"):
            if guild and await db.ticket_count_open(t["guild_id"]) >= MAX_OPEN_PER_GUILD and closed:
                raise Forbidden("عندكم تذاكر مفتوحة كثيرة. أغلق وحدة أول.")
            await db.ticket_update(tid, status="claimed" if t["assignee_id"] else "open", closed_ts=0)
            await sysmsg(tid, f"🔄 أعاد {name} فتح التذكرة.")
        else:
            raise Forbidden("هذا الإجراء غير متاح الحين.")
        return redirect(f"/support/{tid}")

    # ───────── لوحة المطورين ─────────
    async def dev_page(request):
        sess, uid = await require_dev(request)
        return render(
            "dev.html", user=sess["user"], csrf=sess["csrf"], team=await db.dev_list(), is_super=devstats.is_super(uid),
            builtin=sorted(str(i) for i in devstats.all_dev_ids() - db.dev_ids()), allow_invites=ALLOW_INVITES,
        )

    async def dev_api(request):
        sess, uid = await require_dev(request)
        cog = bot.get_cog("DevStats")
        if cog is None:
            return web.json_response({"error": "وحدة DevStats غير مفعّلة في البوت"}, status=503)
        data = await cog.snapshot()
        tickets = await db.tickets_list(statuses=db.OPEN_STATUSES, limit=100)
        data["tickets"] = [{
            "id": t["id"], "guild": t["guild_name"], "subject": t["subject"], "cat": CATEGORIES.get(t["category"], ""),
            "status": t["status"], "assignee": t["assignee_name"], "mine": t["assignee_id"] == uid,
            "opener": t["opener_name"], "updated": t["updated"], "grant": t["grant_status"],
        } for t in tickets]
        data["invites"] = ALLOW_INVITES
        return web.json_response(data, headers={"Cache-Control": "no-store"})

    async def dev_team(request):
        sess, uid = await require_dev(request)
        if not devstats.is_super(uid):
            raise Forbidden("إضافة وإزالة المطورين للمطوّر الرئيسي فقط.")
        form = await request.post()
        check_csrf(sess, form)
        ids = db.parse_ids(str(form.get("user_id", "")))[:1]
        if ids:
            if form.get("action") == "add":
                try:
                    u = bot.get_user(ids[0]) or await bot.fetch_user(ids[0])
                    await db.dev_add(ids[0], u.name, uid)
                except discord.HTTPException:
                    raise Forbidden("ما لقيت حساب بهذا الآيدي في ديسكورد.")
            elif form.get("action") == "remove":
                await db.dev_remove(ids[0])
        return redirect("/dev")

    async def dev_invite(request):
        sess, uid = await require_dev(request)
        form = await request.post()
        check_csrf(sess, form)
        guild = bot.get_guild(gid_of(request))
        if not (ALLOW_INVITES and guild):
            return web.json_response({"error": "غير متاح"}, status=403)
        for ch in guild.text_channels:
            if ch.permissions_for(guild.me).create_instant_invite:
                try:
                    inv = await ch.create_invite(max_age=600, max_uses=1, unique=True, reason=f"لوحة المطورين ({sess['user']['name']})")
                except discord.HTTPException:
                    continue
                print(f"🔗 [dev] {sess['user']['name']} أنشأ رابط دعوة مؤقت لسيرفر {guild.name} ({guild.id})")
                return web.json_response({"url": inv.url})
        return web.json_response({"error": "ما عنده صلاحية إنشاء دعوات"}, status=403)

    # ───────── المسارات ─────────
    app = web.Application(middlewares=[middleware])
    app.router.add_get("/", index)
    app.router.add_get("/login", login)
    app.router.add_get("/callback", callback)
    app.router.add_post("/auth/complete", auth_complete)
    app.router.add_get("/logout", logout)
    app.router.add_get("/dashboard", dashboard)
    app.router.add_get("/dashboard/{gid}", overview)
    app.router.add_get("/dashboard/{gid}/activity", activity)
    app.router.add_get("/dashboard/{gid}/settings", settings_page)
    app.router.add_post("/dashboard/{gid}/settings", settings_save)
    app.router.add_post("/dashboard/{gid}/test", send_test)
    app.router.add_get("/dashboard/{gid}/support", support_page)
    app.router.add_post("/dashboard/{gid}/support", support_new)
    app.router.add_get("/support/{tid}", ticket_page)
    app.router.add_get("/support/{tid}/messages", ticket_messages)
    app.router.add_post("/support/{tid}/message", ticket_post)
    app.router.add_post("/support/{tid}/action", ticket_action)
    app.router.add_get("/dev", dev_page)
    app.router.add_get("/dev/api", dev_api)
    app.router.add_post("/dev/team", dev_team)
    app.router.add_post("/dev/invite/{gid}", dev_invite)
    app.router.add_static("/static", str(BASE / "static"))
    return app
