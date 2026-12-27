# -*- coding: utf-8 -*-
"""لوحة التحكم (aiohttp + Jinja2): تسجيل دخول بديسكورد OAuth2 + إحصائيات + إعدادات لكل سيرفر.
بدون FastAPI وبدون أي مكتبة تحتاج تجميع، فتشتغل على Termux."""

import asyncio
import contextvars
import os
import secrets
import time
import traceback
from collections import defaultdict, deque
from pathlib import Path
from urllib.parse import urlencode, urlparse

import aiohttp
import discord
from aiohttp import web
from jinja2 import ChoiceLoader, DictLoader, Environment, FileSystemLoader, TemplateNotFound, select_autoescape

import db
import backup
import devstats
import premium
import restore

BASE = Path(__file__).parent
# ملفات تُخدم من جذر المشروع لو انرفعت هناك بالغلط (بالاسم فقط، وما يتخدم أي ملف ثاني من الجذر)
FLAT_STATIC = {"style.css", "app.js", "chart.umd.js"}
SITE_NAME = os.getenv("BOT_NAME", "BOT -X-")
CLIENT_ID = os.getenv("DISCORD_CLIENT_ID", "")
CLIENT_SECRET = os.getenv("DISCORD_CLIENT_SECRET", "")
BASE_URL = os.getenv("BASE_URL", "http://localhost:8000").rstrip("/")
REDIRECT_URI = f"{BASE_URL}/callback"
SECURE_COOKIES = BASE_URL.startswith("https://")
API = "https://discord.com/api/v10"
# __Host- يجبر المتصفح: Secure + بدون Domain + Path=/ (يمنع حقن الكوكي من نطاقات فرعية)
COOKIE = "__Host-bg_session" if SECURE_COOKIES else "bg_session"
STATE_COOKIE = "__Host-bg_state" if SECURE_COOKIES else "bg_state"
DEV_SESSION_MAX = 12 * 3600   # المطور يعيد تسجيل الدخول لو جلسته أقدم من 12 ساعة
SESSION_TTL = 7 * 86400
# View Channel + Send Messages + Embed Links + View Audit Log + Kick + Ban + Manage Roles
BOT_PERMISSIONS = 1099780091014 | 16  # + Manage Channels للاسترجاع + Manage Messages و Moderate Members (لمكافحة السبام)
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
IRON_FIELDS = ("iron_dome_mode", "iron_dome_min_days", "iron_dome_whitelist", "iron_dome_captcha", "iron_dome_wait",
               "rolewatch_enabled", "rolewatch_role_ids", "rolewatch_ping")  # ميزات بريميوم  # ميزة بريميوم
LOCKED_FIELDS = ("ping_role_ids", "admin_role_ids", "admin_user_ids", "trusted_bot_ids",
                "iron_dome_mode", "iron_dome_min_days", "iron_dome_whitelist", "iron_dome_captcha", "iron_dome_wait",
                "rolewatch_enabled", "rolewatch_role_ids", "rolewatch_ping")  # قرارات الطرد والمراقبة للمالك فقط  # من يملك الصلاحية: للمالك فقط، المطور ما يلمسها
FIELD_LABELS = {
    "log_channel_id": "روم التنبيهات", "admin_role_ids": "الرتب الإدارية", "ping_role_ids": "رتب المنشن", "admin_user_ids": "أشخاص مخوّلون",
    "command_channel_ids": "رومات الأوامر", "trusted_bot_ids": "البوتات الموثوقة",
    "fake_check_enabled": "فحص الحسابات المشبوهة", "ping_for_suspicious": "منشن المالك للمشبوهين",
    "auto_quarantine": "الحجر التلقائي", "adder_action": "إجراء من أضاف بوت غير مخوّل",
    "new_account_days": "عمر الحساب الجديد (أيام)", "suspicion_threshold": "حد الشك",
    "high_score": "حد الخطورة العالية", "raid_count": "عدد حسابات الهجوم",
    "raid_window_seconds": "نافذة كشف الهجوم (ث)", "raid_cooldown_seconds": "تهدئة الهجوم (ث)",
    "iron_dome_mode": "القبة الحديدية", "iron_dome_min_days": "القبة: أقل عمر للحساب (أيام)",
    "iron_dome_whitelist": "القبة: قائمة الاستثناء", "iron_dome_captcha": "القبة: تحقق بالصورة",
    "iron_dome_wait": "القبة: مهلة التحقق (دقائق)",
    "rolewatch_enabled": "مراقبة الرتب الإدارية", "rolewatch_role_ids": "الرتب المراقبة", "rolewatch_ping": "منشن المالك عند التنبيه",
    "score_age1": "نقاط: حساب أقل من يوم", "score_new": "نقاط: حساب جديد", "score_noavatar": "نقاط: بدون صورة",
    "score_digits": "نقاط: اسم فيه أرقام", "spam_enabled": "مكافحة السبام", "spam_msgs": "السبام: عدد الرسائل",
    "spam_seconds": "السبام: الثواني", "spam_mute_minutes": "السبام: مدة الميوت (دقيقة)",
    "spam_warn_first": "السبام: تحذير أول مرة", "spam_delete": "السبام: حذف الرسائل",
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
    "irondome": "🛡️ القبة الحديدية (طرد)",
    "irondome_dry": "🧪 القبة الحديدية (تجريبي)",
    "irondome_fail": "⚠️ القبة الحديدية (فشل)",
    "irondome_challenge": "🔐 القبة: تحدي تحقق",
    "irondome_pass": "✅ القبة: نجح التحقق",
    "role_added": "🚨 رتبة إدارية أُضيفت",
    "role_removed": "🔻 رتبة إدارية سُحبت",
    "admin_left": "👋 إداري خرج",
    "spam_warn": "⚠️ تحذير سبام",
    "spam_mute": "🔇 ميوت سبام",
    "spam_fail": "⚠️ سبام (فشل الميوت)",
    "dev_access": "🔑 إذن مطوّر",
}
LEVEL_LABELS = {"low": "سليم", "medium": "مشبوه", "high": "عالي الخطورة"}


class AuthRedirect(Exception):
    pass


class TooMany(Exception):
    def __init__(self, wait: int):
        self.wait = wait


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


class _FlatLoader(FileSystemLoader):
    """يقرأ قوالب *.html من جذر المشروع: لو ملف انرفع في الجذر بدل templates يشتغل وتغلب نسخته القديمة"""

    def get_source(self, environment, template):
        if "/" in template or "\\" in template or not template.endswith(".html"):
            raise TemplateNotFound(template)
        return super().get_source(environment, template)


_DEV_NAV_FALLBACK = """<nav class="dv-tabs dv-nav" aria-label="أقسام لوحة المطورين">
  <a class="{{ 'on' if dtab == 'tickets' else '' }}" href="/dev/tickets">🆘 التذاكر{% if nav_open %} <b>{{ nav_open }}</b>{% endif %}</a>
  <a class="{{ 'on' if dtab == 'servers' else '' }}" href="/dev/servers">🖥️ السيرفرات</a>
  <a class="{{ 'on' if dtab == 'team' else '' }}" href="/dev/team">👥 المطورين</a>
  <a class="{{ 'on' if dtab == 'premium' else '' }}" href="/dev/premium">👑 البريميوم</a>
  <a class="{{ 'on' if dtab == 'status' else '' }}" href="/dev/status">🛡️ حالة البوت</a>
</nav>
"""


def make_env(base: Path) -> Environment:
    return Environment(
        loader=ChoiceLoader([
            _FlatLoader(str(base)),                           # 1) الجذر (الأحدث لو انرفع هناك)
            FileSystemLoader(str(base / "templates")),        # 2) مجلد templates
            DictLoader({"_dev_nav.html": _DEV_NAV_FALLBACK}),  # 3) احتياط لو الملف ما انرفع
        ]),
        autoescape=select_autoescape(["html"]),
    )


async def static_file(request):
    name = request.match_info["name"]
    if "/" in name or "\\" in name or name.startswith("."):
        raise web.HTTPNotFound()
    folders = ((BASE, FLAT_STATIC), (BASE / "static", None))
    for folder, allowed in folders:
        f = folder / name
        if (allowed is None or name in allowed) and f.is_file():
            return web.FileResponse(f, headers={"Cache-Control": "public, max-age=300"})
    raise web.HTTPNotFound()


def client_ip(request) -> str:
    """عنوان الزائر خلف بروكسي Railway (X-Real-Ip أو آخر عنوان في X-Forwarded-For)"""
    real = request.headers.get("X-Real-Ip", "").strip()
    if real:
        return real[:64]
    xff = request.headers.get("X-Forwarded-For", "")
    if xff:
        return xff.split(",")[-1].strip()[:64]
    return request.remote or "?"


def same(a, b) -> bool:
    """مقارنة آمنة لنصوص (تتحمل أي حروف)"""
    return secrets.compare_digest(str(a).encode("utf-8"), str(b).encode("utf-8"))


def create_app(bot) -> web.Application:
    env = make_env(BASE)
    dups = sorted(f.name for f in BASE.glob("*.html") if (BASE / "templates" / f.name).exists())
    if dups:
        print(f"ℹ️ قوالب موجودة في الجذر وفي templates (نسخة الجذر هي المستخدمة): {', '.join(dups)}")
    env.globals.update(
        site_name=SITE_NAME, EVENT_LABELS=EVENT_LABELS, LEVEL_LABELS=LEVEL_LABELS, invite_url=invite_url,
    )

    _nonce_var = contextvars.ContextVar("csp_nonce", default="")
    _hits, _strikes, _blocked = defaultdict(deque), defaultdict(deque), {}
    LIMITS = {"login": (12, 60), "write": (40, 60), "poll": (160, 60), "page": (120, 60)}

    def render(name: str, status: int = 200, **ctx) -> web.Response:
        ctx.setdefault("nonce", _nonce_var.get())
        ctx.setdefault("support_url", premium.SUPPORT_URL)
        g = ctx.get("guild")
        if g is not None and "prem" not in ctx and hasattr(g, "id"):
            ctx["prem"] = db.premium_info(g.id)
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

    def fresh(sess: dict) -> bool:
        return time.time() - float(sess.get("iat", 0)) < DEV_SESSION_MAX

    async def dev_gate(sess: dict):
        """المطور بجلسة قديمة يعيد تسجيل الدخول (ديسكورد يتحقق من حسابه من جديد)"""
        if not fresh(sess):
            await db.session_delete(sess["_sid"])
            raise AuthRedirect()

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
                await dev_gate(sess)
                request["grant"] = grant
                return sess, guild
        raise Forbidden("ما عندك صلاحية إدارة هذا السيرفر (تحتاج Manage Server).")

    def check_csrf(sess: dict, form):
        token = str(form.get("csrf", ""))
        if not token or not same(token, sess.get("csrf", "")):
            raise Forbidden("انتهت صلاحية الطلب، حدّث الصفحة وجرب مرة ثانية.")

    # ───────── الحماية: حد الطلبات + فحص المصدر + رؤوس الأمان ─────────
    def group_of(request) -> str:
        p = request.path
        if p in ("/login", "/callback", "/auth/complete"):
            return "login"
        if request.method not in ("GET", "HEAD"):
            return "write"
        if p.endswith("/messages") or p.startswith("/dev/api"):
            return "poll"
        return "page"

    def rate_wait(ip: str, request) -> int:
        now = time.time()
        if _blocked.get(ip, 0) > now:
            return int(_blocked[ip] - now) + 1
        group = group_of(request)
        limit, window = LIMITS[group]
        dq = _hits[(ip, group)]
        while dq and dq[0] < now - window:
            dq.popleft()
        if len(dq) >= limit:
            return window
        dq.append(now)
        if len(_hits) > 5000:  # تنظيف الذاكرة
            for k in [k for k, v in _hits.items() if not v or v[-1] < now - 120][:3000]:
                _hits.pop(k, None)
        return 0

    def strike(ip: str):
        """طلبات مرفوضة/مجهولة كثيرة من نفس العنوان = استكشاف. نحظره 10 دقايق"""
        now = time.time()
        dq = _strikes[ip]
        dq.append(now)
        while dq and dq[0] < now - 300:
            dq.popleft()
        if len(dq) >= 25:
            _blocked[ip] = now + 600
            dq.clear()
            spawn(db.seclog_add(0, "", "ip_blocked", "طلبات مرفوضة كثيرة خلال 5 دقايق", ip))
        if len(_strikes) > 5000:
            for k in [k for k, v in _strikes.items() if not v or v[-1] < now - 300][:3000]:
                _strikes.pop(k, None)

    def guard_origin(request, ip: str):
        """حماية إضافية فوق CSRF: الطلبات المغيّرة للبيانات لازم تجي من موقعنا نفسه"""
        if request.method in ("GET", "HEAD", "OPTIONS"):
            if request.path == "/logout" and request.headers.get("Sec-Fetch-Site") == "cross-site":
                raise Forbidden("ما نقدر ننفذ الطلب من موقع خارجي.")
            return
        origin = request.headers.get("Origin")
        bad = False
        if origin:
            bad = urlparse(origin).netloc not in {urlparse(BASE_URL).netloc, request.host}
        elif request.headers.get("Sec-Fetch-Site") == "cross-site":
            bad = True
        if bad:
            spawn(db.seclog_add(0, "", "cross_origin_blocked", f"{request.method} {request.path} من {origin}", ip))
            raise Forbidden("طلب مرفوض: مصدر الطلب غير موثوق.")

    def harden(resp, request, nonce: str, static: bool):
        h = resp.headers
        h["X-Frame-Options"] = "DENY"
        h["X-Content-Type-Options"] = "nosniff"
        h["Referrer-Policy"] = "same-origin"
        h["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=(), usb=(), interest-cohort=()"
        h["Cross-Origin-Opener-Policy"] = "same-origin"
        h["Cross-Origin-Resource-Policy"] = "same-origin"
        if SECURE_COOKIES:
            h["Strict-Transport-Security"] = "max-age=31536000"
        if static:
            return
        h["Content-Security-Policy"] = (
            f"default-src 'self'; script-src 'self' 'nonce-{nonce}'; "
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; "
            "img-src 'self' https://cdn.discordapp.com data:; connect-src 'self'; "
            "frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'"
        )
        h.setdefault("Cache-Control", "no-store")
        if request.path != "/":
            h["X-Robots-Tag"] = "noindex, nofollow"

    @web.middleware
    async def middleware(request, handler):
        nonce = secrets.token_urlsafe(16)
        _nonce_var.set(nonce)
        ip = client_ip(request)
        static = request.path.startswith("/static/")
        try:
            if not static:
                wait = rate_wait(ip, request)
                if wait:
                    raise TooMany(wait)
                guard_origin(request, ip)
            resp = await handler(request)
        except TooMany as e:
            resp = render("error.html", status=429, user=None, title="طلبات كثيرة",
                          message="أرسلت طلبات أكثر من المسموح. انتظر شوي وجرب مرة ثانية.")
            resp.headers["Retry-After"] = str(e.wait)
        except AuthRedirect:
            resp = redirect("/login")
        except Forbidden as e:
            strike(ip)
            sess = await get_session(request)
            resp = render("error.html", status=403, user=sess["user"] if sess else None,
                          title="غير مسموح", message=e.message)
        except web.HTTPNotFound:
            strike(ip)
            sess = await get_session(request)
            resp = render("error.html", status=404, user=sess["user"] if sess else None,
                          title="غير موجود", message="الصفحة اللي تدور عليها غير موجودة.")
        except web.HTTPException as e:
            resp = e
        except Exception:  # noqa: BLE001  لا نكشف تفاصيل الخطأ للزائر، نسجله في اللوغ فقط
            traceback.print_exc()
            resp = render("error.html", status=500, user=None, title="خطأ",
                          message="صار خطأ غير متوقع. جرّب مرة ثانية بعد شوي.")
        harden(resp, request, nonce, static)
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
        resp.set_cookie(STATE_COOKIE, state, max_age=600, httponly=True, samesite="Lax", secure=SECURE_COOKIES)
        return resp

    def finish_login_response(sid: str, as_json: bool) -> web.Response:
        resp = web.json_response({"ok": True, "redirect": "/dashboard"}) if as_json else redirect("/dashboard")
        resp.set_cookie(COOKIE, sid, max_age=SESSION_TTL, httponly=True, samesite="Lax", secure=SECURE_COOKIES)
        resp.del_cookie(STATE_COOKIE, path="/")
        return resp

    def build_session_data(u: dict, raw_guilds: list) -> dict:
        user = {"id": u["id"], "name": u.get("global_name") or u["username"], "avatar": u.get("avatar")}
        guilds = [
            {"id": g["id"], "name": g["name"], "icon": g.get("icon"),
             "owner": g.get("owner", False), "permissions": g.get("permissions", "0")}
            for g in raw_guilds
        ]
        return {"user": user, "guilds": guilds, "csrf": secrets.token_urlsafe(24), "iat": time.time()}

    async def callback(request):
        if not CLIENT_SECRET:  # implicit: التوكن في الـ fragment، تقرأه صفحة صغيرة وترسله لـ /auth/complete
            return render("callback.html", user=None)
        code = request.query.get("code", "")
        state = request.query.get("state", "")
        if request.query.get("error") or not code:
            return redirect("/")
        saved_state = request.cookies.get(STATE_COOKIE, "")
        if not state or not saved_state or not same(state, saved_state):
            spawn(db.seclog_add(0, "", "login_state_fail", "", client_ip(request)))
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

        old = request.cookies.get(COOKIE)
        if old:
            await db.session_delete(old)  # لا نعيد استخدام جلسة قديمة (Session fixation)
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
        saved_state = request.cookies.get(STATE_COOKIE, "")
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

        old = request.cookies.get(COOKIE)
        if old:
            await db.session_delete(old)
        sid = await db.session_create(build_session_data(data["user"], raw_guilds), SESSION_TTL)
        return finish_login_response(sid, as_json=True)

    async def logout(request):
        sid = request.cookies.get(COOKIE)
        if sid:
            await db.session_delete(sid)
        resp = redirect("/")
        resp.del_cookie(COOKIE, path="/")
        return resp

    # ───────── قائمة السيرفرات ─────────
    async def dashboard(request):
        sess = await require_session(request)
        guilds = []
        for g in sess["guilds"]:
            perms = int(g.get("permissions") or 0)
            if g.get("owner") or perms & 0x8 or perms & 0x20:
                gid = int(g["id"])
                guilds.append({**g, "in_bot": bot.get_guild(gid) is not None, "invite": invite_url(gid),
                               "premium": db.premium_active(gid)})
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
            "sel_ping": {str(i) for i in s["ping_role_ids"]},
            "sel_watch": {str(i) for i in s["rolewatch_role_ids"]},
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
            "ping_role_ids": pick("ping_role_ids", role_ids),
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
            "score_age1": num("score_age1", 0, 10, 3), "score_new": num("score_new", 0, 10, 2),
            "score_noavatar": num("score_noavatar", 0, 10, 1), "score_digits": num("score_digits", 0, 10, 1),
            "spam_enabled": "spam_enabled" in form, "spam_warn_first": "spam_warn_first" in form, "spam_delete": "spam_delete" in form,
            "spam_msgs": num("spam_msgs", 2, 20, 4), "spam_seconds": num("spam_seconds", 1, 30, 2),
            "spam_mute_minutes": num("spam_mute_minutes", 1, 1440, 10),
            "iron_dome_mode": form.get("iron_dome_mode") if form.get("iron_dome_mode") in ("off", "dry", "on") else "off",
            "iron_dome_min_days": num("iron_dome_min_days", 1, 90, 7),
            "rolewatch_enabled": "rolewatch_enabled" in form, "rolewatch_ping": "rolewatch_ping" in form,
            "rolewatch_role_ids": pick("rolewatch_role_ids", role_ids),
            "iron_dome_captcha": "iron_dome_captcha" in form, "iron_dome_wait": num("iron_dome_wait", 2, 60, 10),
            "iron_dome_whitelist": db.parse_ids(str(form.get("iron_dome_whitelist", "")))[:200],
        }
        if patch["high_score"] <= patch["suspicion_threshold"]:  # حد الخطورة العالية لازم يكون أعلى من حد التنبيه
            patch["high_score"] = patch["suspicion_threshold"] + 1
        if grant:  # المطور ما يغيّر من يملك الصلاحية في السيرفر
            for k in LOCKED_FIELDS:
                patch.pop(k, None)
        if not db.premium_active(guild.id):  # الميزات المدفوعة ما تتغير بدون اشتراك (وقيمها المحفوظة تبقى)
            for k in IRON_FIELDS:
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
        if key in ("admin_role_ids", "ping_role_ids", "rolewatch_role_ids"):
            return "، ".join((guild.get_role(i).name if guild.get_role(i) else str(i)) for i in val) or "—"
        if key == "command_channel_ids":
            return "، ".join(("#" + guild.get_channel(i).name if guild.get_channel(i) else str(i)) for i in val) or "كل الرومات"
        if isinstance(val, list):
            return "، ".join(str(x) for x in val) or "—"
        if isinstance(val, bool):
            return "مفعّل" if val else "معطّل"
        if key == "adder_action":
            return "طرد البوت" if val == "kick_bot" else "تنبيه فقط"
        if key == "iron_dome_mode":
            return {"off": "معطّل", "dry": "تجريبي", "on": "فعّال"}.get(val, str(val))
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
            spawn(db.seclog_add(uid, sess["user"]["name"], "dev_denied", request.path, client_ip(request)))
            raise Forbidden("هذي الصفحة للمطورين فقط.")
        await dev_gate(sess)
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
            await dev_gate(sess)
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
        detail = "" if db.crypto_enabled() else f"\n{CATEGORIES[category]}: {subject}"  # مع التشفير ما نكتب العنوان في ديسكورد
        spawn(alert_devs(f"🆘 تذكرة جديدة #{tid} من سيرفر {guild.name}{detail}\n{BASE_URL}/support/{tid}"))
        return redirect(f"/support/{tid}")

    async def ticket_page(request):
        sess, t, role, uid = await require_ticket(request)
        guild = bot.get_guild(t["guild_id"])
        return render(
            "ticket.html", user=sess["user"], t=t, role=role, uid=uid, guild=guild, csrf=sess["csrf"],
            msgs=await db.msgs_list(t["id"]), changes=await db.changes_list(t["guild_id"], 20, t["id"]),
            categories=CATEGORIES, statuses=TICKET_STATUS, grant_options=GRANT_LABELS,
            is_owner=guild is not None and uid == guild.owner_id,
            can_decide=((guild is not None and uid == guild.owner_id) or uid == t["opener_id"])
            and ((guild is not None and uid == guild.owner_id) or uid != t["assignee_id"]),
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
                await db.dev_log_add(t["id"], uid, "claim")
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
        # القرار لصاحب التذكرة (وهو من إدارة السيرفر) أو لمالك السيرفر. والمطور ما يوافق على طلب نفسه
        can_decide = (is_owner or uid == t["opener_id"]) and (is_owner or uid != t["assignee_id"])
        closed = t["status"] == "closed"
        link = f"{BASE_URL}/support/{tid}"
        grant_live = t["grant_status"] in ("active", "requested")

        if act == "claim" and role == "dev" and t["status"] == "open":
            if not await db.ticket_claim(tid, uid, name):
                raise Forbidden("استلمها مطوّر ثاني قبلك.")
            await db.dev_log_add(tid, uid, "claim")
            await sysmsg(tid, f"🔧 استلم المطوّر {name} التذكرة")
            spawn(dm(t["opener_id"], f"🔧 المطوّر {name} استلم تذكرتك #{tid}: {link}"))
        elif act == "release" and is_assignee and not closed:
            await db.ticket_update(tid, status="open", assignee_id=0, assignee_name="", grant_status="none", grant_expires=0)
            await db.dev_log_add(tid, uid, "release")
            await sysmsg(tid, f"↩️ تخلى المطوّر {name} عن التذكرة. رجعت بانتظار مطوّر.")
        elif act == "request_grant" and is_assignee and t["status"] == "claimed" \
                and t["grant_status"] in ("none", "revoked", "expired"):
            await db.ticket_update(tid, grant_status="requested")
            await sysmsg(tid, f"🔑 طلب المطوّر {name} إذن تعديل إعدادات البوت في هذا السيرفر. القرار لمالك السيرفر فقط.")
            for target in {t["opener_id"]} | ({guild.owner_id} if guild else set()):
                spawn(dm(target, f"🔑 مطوّر يطلب إذن تعديل إعدادات البوت في {t['guild_name']} (تذكرة #{tid}): {link}"))
        elif act == "approve_grant" and can_decide and t["grant_status"] == "requested" and not closed:
            dur = str(form.get("duration", "1h"))
            dur = dur if dur in GRANT_OPTIONS else "1h"
            await db.ticket_update(tid, grant_status="active", grant_by=uid,
                                   grant_expires=(now + GRANT_OPTIONS[dur]) if GRANT_OPTIONS[dur] else 0)
            await sysmsg(tid, f"✅ وافق {name} ({'مالك السيرفر' if is_owner else 'صاحب التذكرة'}) للمطوّر {t['assignee_name']} على تعديل الإعدادات. المدة: {GRANT_LABELS[dur]}.")
            await db.add_event(t["guild_id"], "dev_access", target_id=t["assignee_id"], target_name=t["assignee_name"],
                               actor_id=uid, actor_name=name, details=f"إذن تعديل إعدادات ({GRANT_LABELS[dur]}) - تذكرة #{tid}")
            spawn(dm(t["assignee_id"], f"✅ وافق مالك السيرفر على إذن التعديل (تذكرة #{tid}): {link}"))
        elif act == "deny_grant" and can_decide and t["grant_status"] == "requested":
            await db.ticket_update(tid, grant_status="none")
            await sysmsg(tid, f"⛔ رفض {name} طلب إذن التعديل.")
        elif act == "revoke_grant" and (can_decide or is_assignee) and t["grant_status"] == "active":
            await db.ticket_update(tid, grant_status="revoked", grant_expires=0)
            await sysmsg(tid, f"🔒 سُحب إذن التعديل بواسطة {name}.")
            await db.add_event(t["guild_id"], "dev_access", target_id=t["assignee_id"], target_name=t["assignee_name"],
                               actor_id=uid, actor_name=name, details=f"سُحب إذن التعديل - تذكرة #{tid}")
        elif act == "solve" and is_assignee and t["status"] == "claimed":
            await db.ticket_update(tid, status="solved", grant_status="revoked" if grant_live else t["grant_status"], grant_expires=0)
            await db.dev_log_add(tid, uid, "solve")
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

    # ───────── لوحة المطورين (صفحات منفصلة) ─────────
    _names: dict = {}

    async def user_name(uid: int) -> str:
        if uid not in _names:
            u = bot.get_user(uid)
            if u is None:
                try:
                    u = await bot.fetch_user(uid)
                except discord.HTTPException:
                    u = None
            _names[uid] = (getattr(u, "global_name", None) or u.name) if u else str(uid)
        return _names[uid]

    async def dev_ctx(request, tab: str) -> dict:
        sess, uid = await require_dev(request)
        pending = len(await db.tickets_list(statuses=("open",), limit=200))
        return {"user": sess["user"], "csrf": sess["csrf"], "dtab": tab, "nav_open": pending,
                "is_super": devstats.is_super(uid), "allow_invites": ALLOW_INVITES}

    async def dev_home(request):
        await require_dev(request)
        return redirect("/dev/tickets")

    async def dev_tickets_page(request):
        return render("dev_tickets.html", **await dev_ctx(request, "tickets"))

    async def dev_premium_page(request):
        ctx = await dev_ctx(request, "premium")
        now, rows = time.time(), []
        for r in await db.premium_list():
            g = bot.get_guild(r["guild_id"])
            left = r["expires"] - now
            rows.append({**r, "name": g.name if g else "سيرفر خارج البوت", "in_bot": g is not None,
                         "members": g.member_count if g else 0, "left": left,
                         "days": max(0, int(-(-left // 86400))) if left > 0 else 0,
                         "status": "active" if left > 0 and left > 7 * 86400 else "soon" if left > 0 else "expired",
                         "pct": max(0, min(100, int(left / (30 * 86400) * 100))) if left > 0 else 0})
        rows.sort(key=lambda x: (x["status"] == "expired", x["left"]))
        count = lambda st: sum(1 for x in rows if x["status"] == st)  # noqa: E731
        return render("dev_premium.html", **ctx, rows=rows, n_active=count("active") + count("soon"), n_soon=count("soon"),
                      n_expired=count("expired"), n_guilds=len(bot.guilds), ok=request.query.get("ok", ""), err=request.query.get("err", ""),
                      guild_options=sorted(((g.name, g.id) for g in bot.guilds), key=lambda t: t[0].lower()))

    async def dev_premium_action(request):
        sess, uid = await require_dev(request)
        if not devstats.is_super(uid):
            raise Forbidden("إدارة البريميوم للمطوّر الرئيسي فقط.")
        form = await request.post()
        check_csrf(sess, form)
        ids = db.parse_ids(str(form.get("guild", "")))[:1]
        if not ids:
            return redirect("/dev/premium?err=guild")
        gid, name, act = ids[0], sess["user"]["name"], str(form.get("action", ""))
        if act == "add":
            try:
                days = int(str(form.get("days", "0")))
            except ValueError:
                days = 0
            if not 1 <= days <= 3650:
                return redirect("/dev/premium?err=days")
            exp = await db.premium_add(gid, days, uid, name, str(form.get("note", "")).strip())
            await db.seclog_add(uid, name, "premium_added", f"{gid} +{days} يوم", client_ip(request))
            g = bot.get_guild(gid)
            if g:
                spawn(dm(g.owner_id, f"👑 تم تفعيل البريميوم لسيرفرك **{g.name}** حتى <t:{int(exp)}:D>. استمتع بالمساعد الذكي والقبة الحديدية!"))
        elif act == "cancel":
            await db.premium_cancel(gid)
            await db.seclog_add(uid, name, "premium_cancelled", str(gid), client_ip(request))
        else:
            return redirect("/dev/premium?err=action")
        return redirect("/dev/premium?ok=1")

    async def dev_servers_page(request):
        return render("dev_servers.html", **await dev_ctx(request, "servers"))

    async def dev_status_page(request):
        return render("dev_status.html", **await dev_ctx(request, "status"))

    async def dev_team_page(request):
        ctx = await dev_ctx(request, "team")
        stats, added = await db.dev_stats(), {d["user_id"]: d for d in await db.dev_list()}
        empty = {"claimed": 0, "solved": 0, "released": 0, "replies": 0, "active": 0, "last": 0}
        order = {"owner": 0, "super": 1, "team": 2, "added": 3}
        devs = []
        for uid in devstats.all_dev_ids():
            role = ("owner" if uid in devstats._owner_ids else "super" if uid in devstats.ENV_IDS
                    else "team" if uid in devstats._team_ids else "added")
            devs.append({"id": str(uid), "name": (added.get(uid) or {}).get("name") or await user_name(uid),
                         "role": role, **stats.get(uid, empty)})
        devs.sort(key=lambda d: (order[d["role"]], -d["claimed"]))
        tot = await db.ticket_totals()
        seclog = await db.seclog_list(40) if ctx["is_super"] else []
        return render("dev_team.html", **ctx, seclog=seclog, crypto=db.crypto_enabled(), devs=devs, totals=tot, total_all=sum(tot.values()),
                      sum_solved=sum(d["solved"] for d in devs), sum_replies=sum(d["replies"] for d in devs))

    async def dev_api(request):
        sess, uid = await require_dev(request)
        cog = bot.get_cog("DevStats")
        if cog is None:
            return web.json_response({"error": "وحدة DevStats غير مفعّلة في البوت"}, status=503)
        data = await cog.snapshot()
        data["pending"] = len(await db.tickets_list(statuses=("open",), limit=200))
        data["invites"] = ALLOW_INVITES
        data["storage"] = {**db.storage_info(), "last_backup": float(await db.meta_get("last_backup_ts", "0") or 0),
                           "backup_where": await db.meta_get("last_backup_where", ""),
                           "last_restore": float(await db.meta_get("last_restore_ts", "0") or 0),
                           "channel": bool(backup.CHANNEL_ID), "tickets_in_backup": db.crypto_enabled()}
        return web.json_response(data, headers={"Cache-Control": "no-store"})

    async def dev_api_guild(request):
        await require_dev(request)
        g = bot.get_guild(gid_of(request))
        if g is None:
            return web.json_response({"error": "السيرفر غير موجود"}, status=404)
        return web.json_response(await devstats.guild_details(bot, g), headers={"Cache-Control": "no-store"})

    async def dev_api_tickets(request):
        sess, uid = await require_dev(request)
        closed = request.query.get("scope") == "closed"
        tickets = await db.tickets_list(statuses=("closed",) if closed else db.OPEN_STATUSES, limit=50 if closed else 100)
        return web.json_response({"tickets": [{
            "id": t["id"], "guild": t["guild_name"], "subject": t["subject"], "cat": CATEGORIES.get(t["category"], ""),
            "status": t["status"], "assignee": t["assignee_name"], "mine": t["assignee_id"] == uid,
            "opener": t["opener_name"], "updated": t["updated"], "grant": t["grant_status"],
        } for t in tickets]}, headers={"Cache-Control": "no-store"})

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
                    await db.seclog_add(uid, sess["user"]["name"], "dev_added", f"{u.name} ({ids[0]})", client_ip(request))
                except discord.HTTPException:
                    raise Forbidden("ما لقيت حساب بهذا الآيدي في ديسكورد.")
            elif form.get("action") == "remove":
                await db.dev_remove(ids[0])
                await db.seclog_add(uid, sess["user"]["name"], "dev_removed", str(ids[0]), client_ip(request))
        return redirect("/dev/team")

    async def dev_genkey(request):
        """يولّد مفتاح تشفير جديد ويعرضه مرة وحدة فقط (ما ينحفظ عندنا): تنسخه وتحطه في Railway"""
        sess, uid = await require_dev(request)
        if not devstats.is_super(uid):
            raise Forbidden("توليد مفتاح التشفير للمطوّر الرئيسي فقط.")
        check_csrf(sess, await request.post())
        await db.seclog_add(uid, sess["user"]["name"], "ticket_key_generated", "", client_ip(request))
        return render("dev_key.html", user=sess["user"], dtab="team", nav_open=0, key=db.generate_key())

    async def dev_backup(request):
        sess, uid = await require_dev(request)
        if not devstats.is_super(uid):
            raise Forbidden("النسخ الاحتياطي اليدوي للمطوّر الرئيسي فقط.")
        check_csrf(sess, await request.post())
        await db.seclog_add(uid, sess["user"]["name"], "manual_backup", "", client_ip(request))
        return web.json_response({"msg": await backup.run_backup(bot, "يدوي")})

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
                await db.seclog_add(uid, sess["user"]["name"], "invite_created", f"{guild.name} ({guild.id})", client_ip(request))
                return web.json_response({"url": inv.url})
        return web.json_response({"error": "ما عنده صلاحية إنشاء دعوات"}, status=403)

    # ───────── المسارات ─────────
    app = web.Application(middlewares=[middleware], client_max_size=256 * 1024)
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
    app.router.add_get("/dev", dev_home)
    app.router.add_get("/dev/tickets", dev_tickets_page)
    app.router.add_get("/dev/servers", dev_servers_page)
    app.router.add_get("/dev/premium", dev_premium_page)
    app.router.add_post("/dev/premium", dev_premium_action)
    app.router.add_get("/dev/team", dev_team_page)
    app.router.add_get("/dev/status", dev_status_page)
    app.router.add_get("/dev/api", dev_api)
    app.router.add_get("/dev/api/tickets", dev_api_tickets)
    app.router.add_get("/dev/api/guild/{gid}", dev_api_guild)
    app.router.add_post("/dev/team", dev_team)
    app.router.add_post("/dev/invite/{gid}", dev_invite)
    app.router.add_post("/dev/ticket-key", dev_genkey)
    app.router.add_post("/dev/backup", dev_backup)
    restore.add_routes(app, require_guild, check_csrf, render)
    app.router.add_get("/static/{name}", static_file)
    return app
