# -*- coding: utf-8 -*-
"""لوحة التحكم (aiohttp + Jinja2): تسجيل دخول بديسكورد OAuth2 + إحصائيات + إعدادات لكل سيرفر.
بدون FastAPI وبدون أي مكتبة تحتاج تجميع، فتشتغل على Termux."""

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

EVENT_LABELS = {
    "suspicious": "⚠️ حساب مشبوه",
    "bot_join": "🤖 دخول بوت",
    "bot_trusted": "✅ بوت موثوق",
    "raid": "🚨 هجوم جماعي",
    "kick": "👢 طرد",
    "ban": "🔨 حظر",
    "approve": "✅ سماح",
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
        html = env.get_template(name).render(**ctx)
        return web.Response(text=html, status=status, content_type="text/html")

    # ───────── الجلسات والصلاحيات ─────────
    async def get_session(request):
        sid = request.cookies.get(COOKIE)
        if not sid:
            return None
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

    async def require_guild(request):
        sess = await require_session(request)
        guild = bot.get_guild(gid_of(request))
        if guild is None:
            raise Forbidden("البوت غير موجود في هذا السيرفر. أضفه أولاً من صفحة السيرفرات.")
        if not await can_manage(guild, int(sess["user"]["id"])):
            raise Forbidden("ما عندك صلاحية إدارة هذا السيرفر (تحتاج Manage Server).")
        return sess, guild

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
        sess, guild = await require_guild(request)
        s = db.settings(guild.id)
        return render(
            "settings.html", user=sess["user"], guild=guild, tab="settings", s=s, csrf=sess["csrf"],
            saved=request.query.get("saved") == "1", test=request.query.get("test", ""),
            **settings_context(guild, s),
        )

    async def settings_save(request):
        sess, guild = await require_guild(request)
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
        await db.save_settings(guild.id, patch)
        return redirect(f"/dashboard/{guild.id}/settings?saved=1")

    async def send_test(request):
        sess, guild = await require_guild(request)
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
    app.router.add_static("/static", str(BASE / "static"))
    return app
