# -*- coding: utf-8 -*-
"""
إحصائيات المطورين: مؤشرات الهجوم + صحة البوت في كل سيرفر + تحديد من هو مطور.
لوحة المطورين نفسها (الويب) في web.py، وهذا الملف يجمع لها البيانات.

من هو مطور؟ (بالترتيب)
  1. مالك تطبيق البوت (أو فريقه) في Developer Portal: تلقائي بدون أي إعداد
  2. الآيديات في متغير DEV_IDS (اختياري، تعتبر مطورين رئيسيين)
  3. اللي يضيفهم المطور الرئيسي من لوحة المطورين (محفوظين في قاعدة البيانات)
"""
import os
import platform
import time
from collections import defaultdict, deque

import discord
from discord import app_commands
from discord.ext import commands

import db

ENV_IDS = {int(x) for x in os.getenv("DEV_IDS", "").replace(" ", "").split(",") if x.isdigit()}

JOIN_FLOOD = 15    # دخول خلال 5 دقايق في سيرفر واحد
SUSP_RAID = 8      # حسابات مشبوهة خلال 10 دقايق
ERR_BURST = 10     # أخطاء أوامر خلال 5 دقايق
GUILD_BURST = 5    # سيرفرات أضافت البوت خلال 10 دقايق
NEED = {"manage_roles": "إدارة الرتب", "kick_members": "طرد الأعضاء",
        "ban_members": "حظر الأعضاء", "view_audit_log": "عرض سجل التدقيق"}
LOCALES = {"ar": "العربية", "en-US": "English (US)", "en-GB": "English (UK)", "fr": "Français", "tr": "Türkçe", "es-ES": "Español",
           "de": "Deutsch", "ru": "Русский", "id": "Indonesia", "ur": "اردو"}

# ── من هو المطور ──
_owner_ids: set = set()   # مالك التطبيق أو مالك الفريق (يقدر يضيف ويشيل مطورين)
_team_ids: set = set()    # أعضاء فريق التطبيق
_last_refresh = 0.0


async def ensure(bot, force: bool = False):
    """يحدّث مالك التطبيق وفريقه من ديسكورد (كل 10 دقايق)"""
    global _last_refresh
    if not force and time.time() - _last_refresh < 600 and _owner_ids:
        return
    try:
        info = await bot.application_info()
        if info.team:
            _owner_ids.clear(), _team_ids.clear()
            _owner_ids.add(info.team.owner_id)
            _team_ids.update(m.id for m in info.team.members)
        else:
            _owner_ids.clear()
            _owner_ids.add(info.owner.id)
        _last_refresh = time.time()
    except discord.HTTPException:
        pass


def is_super(uid: int) -> bool:
    return uid in _owner_ids or uid in ENV_IDS


def is_dev(uid: int) -> bool:
    return is_super(uid) or uid in _team_ids or uid in db.dev_ids()


def all_dev_ids() -> set:
    return _owner_ids | _team_ids | ENV_IDS | db.dev_ids()


def _count(dq: deque, sec: int) -> int:
    cut = time.time() - sec
    return sum(1 for t in dq if t > cut)


# ── فحص صحة البوت في سيرفر ──
def guild_checks(g: discord.Guild) -> list:
    """فحوصات مفصّلة بشكل [[الحالة، الاسم، التفصيل]]، والحالة: ok أو warn أو bad"""
    me = g.me
    if g.unavailable or me is None:
        return [["bad", "السيرفر", "غير متاح أو البوت غير ظاهر فيه"]]
    p, out = me.guild_permissions, []
    for key, name in NEED.items():
        has = getattr(p, key) or p.administrator
        out.append(["ok" if has else "bad", name, "موجودة" if has else "ناقصة"])
    cid = db.settings(g.id)["log_channel_id"]
    ch = g.get_channel(cid) if cid else None
    if not cid:
        out.append(["warn", "روم التنبيهات", "غير محدد (يحدده صاحب السيرفر من الإعدادات)"])
    elif not isinstance(ch, discord.TextChannel):
        out.append(["bad", "روم التنبيهات", "محذوف أو ما يشوفه البوت"])
    else:
        cp = ch.permissions_for(me)
        can = cp.view_channel and cp.send_messages and cp.embed_links
        out.append(["ok" if can else "bad", "روم التنبيهات", f"#{ch.name}" + ("" if can else " (ما يقدر يرسل فيه)")])
    s = db.settings(g.id)
    if s.get("spam_enabled"):  # مكافحة السبام مفعّلة: لازم صلاحيات الإسكات والحذف
        has = p.moderate_members or p.administrator
        out.append(["ok" if has else "bad", "إسكات الأعضاء (للسبام)", "موجودة" if has else "ناقصة: مكافحة السبام ما راح تكتم أحد"])
        has = p.manage_messages or p.administrator
        out.append(["ok" if has else "warn", "حذف الرسائل (للسبام)", "موجودة" if has else "ناقصة: ما راح تنحذف رسائل السبام"])
    if s.get("iron_dome_mode") == "on" and s.get("iron_dome_captcha"):  # القبة بالتحقق تحتاج الإسكات والطرد
        has = p.moderate_members or p.administrator
        out.append(["ok" if has else "bad", "إسكات الأعضاء (للقبة الحديدية)", "موجودة" if has else "ناقصة: القبة ما راح تشتغل فعلياً"])
    # رتبة البوت: الطرد والحظر يشتغلون على أي عضو أقل من رتبته (والداخلين الجدد ما عندهم رتب)،
    # فما نحذّر إلا لو رتبته في أسفل القائمة تماماً (يعني ممكن ما يقدر يحجر صلاحيات بوتات أضيفت)
    pos, total = me.top_role.position, len(g.roles)
    low = pos <= 1 and total > 2
    out.append(["warn" if low else "ok", "رتبة البوت", f"{pos} من {total}" + (" (في أسفل القائمة، ارفعها)" if low else "")])
    return out


def check_guild(g: discord.Guild):
    issues = [[sev, f"{label}: {detail}"] for sev, label, detail in guild_checks(g) if sev != "ok"]
    status = "bad" if any(i[0] == "bad" for i in issues) else "warn" if issues else "ok"
    return status, issues


async def guild_details(bot, g: discord.Guild) -> dict:
    """تفاصيل سيرفر واحد لصفحة المطورين (تنطلب عند الضغط على السيرفر فقط)"""
    now, s = time.time(), db.settings(g.id)
    prem, row = db.premium_info(g.id), await db.premium_get(g.id)
    ov = await db.guild_overview(g.id, now - 7 * 86400)
    owner = g.get_member(g.owner_id) or bot.get_user(g.owner_id)
    ts = lambda dt: {"ts": dt.timestamp()} if dt else "—"  # noqa: E731
    yn = lambda v: "مفعّل" if v else "معطّل"  # noqa: E731
    ch = g.get_channel(s["log_channel_id"]) if s["log_channel_id"] else None
    locale = getattr(getattr(g, "preferred_locale", None), "value", None) or str(getattr(g, "preferred_locale", "—"))
    iron = {"off": "معطّلة", "dry": "تجريبية", "on": "فعّالة"}.get(s["iron_dome_mode"], "—")
    iron += (f" (أقل عمر {s['iron_dome_min_days']} يوم" + ("، تحقق بالصورة" if s["iron_dome_captcha"] else "") + ")") if s["iron_dome_mode"] != "off" else ""
    sec = []
    sec.append(["عن السيرفر", [
        ["الأعضاء", f"{g.member_count or 0:,}"],
        ["المالك", getattr(owner, "name", None) or "غير معروف"],
        ["تاريخ إنشاء السيرفر", ts(getattr(g, "created_at", None))],
        ["الرومات", f"{len(getattr(g, 'text_channels', []))} كتابية، {len(getattr(g, 'voice_channels', []))} صوتية"],
        ["الرتب", str(len(g.roles))],
        ["لغة السيرفر", LOCALES.get(locale, locale)],
    ]])
    sec.append(["البوت", [
        ["تاريخ إضافة البوت", ts(getattr(g.me, "joined_at", None)) if g.me else "—"],
        ["رتبة البوت", f"{g.me.top_role.position} من {len(g.roles)}" if g.me else "—"],
    ]])
    sec.append(["الاشتراك", [
        ["الخطة", "👑 بريميوم" if prem["active"] else "مجاني"],
        *([["ينتهي", {"ts": prem["expires"]}], ["المتبقي", f"{prem['days']} يوم"]] if prem["active"] else
          ([["انتهى في", {"ts": prem["expires"]}]] if prem["expires"] else [])),
        *([["أضافه", row["granted_name"] or "—"]] if row else []),
        *([["ملاحظة", row["note"]]] if row and row["note"] else []),
    ]])
    sec.append(["الإعدادات الحالية", [
        ["روم التنبيهات", f"#{ch.name}" if ch else "غير محدد"],
        ["فحص الحسابات", yn(s["fake_check_enabled"])],
        ["الحجر التلقائي للبوتات", yn(s["auto_quarantine"])],
        ["مكافحة السبام", yn(s["spam_enabled"])],
        ["مراقبة الرتب الإدارية", (yn(s["rolewatch_enabled"]) + f" ({len(s['rolewatch_role_ids'])} رتبة)") if s["rolewatch_enabled"] else "معطّلة"],
        ["القبة الحديدية", iron],
        ["رتب إدارية محددة", str(len(s["admin_role_ids"]))],
    ]])
    sec.append(["النشاط (آخر 7 أيام)", [
        ["دخول جدد", str(ov["joins"])], ["حسابات مشبوهة", str(ov["suspicious"])],
        ["طرد", str(ov["kicks"])], ["حظر", str(ov["bans"])], ["إجراءات السبام", str(ov["spam"])],
        ["آخر حدث", {"ts": ov["last_event"]} if ov["last_event"] else "لا يوجد"],
    ]])
    sec.append(["الدعم", [["تذاكر مفتوحة", str(ov["tickets_open"])], ["كل التذاكر", str(ov["tickets_total"])]]])
    return {"sections": sec, "tech": [["معرّف السيرفر", str(g.id)], ["معرّف المالك", str(g.owner_id)]]}


def health_snapshot(g: discord.Guild) -> list:
    """لقطة تنرفق مع التذكرة: مشاكل الصلاحيات + ملخص الإعدادات"""
    _, issues = check_guild(g)
    s = db.settings(g.id)
    yn = lambda v: "مفعّل" if v else "معطّل"  # noqa: E731
    out = list(issues) if issues else [["ok", "فحوصات الصلاحيات والروم سليمة"]]
    out.append(["info", f"فحص الحسابات: {yn(s['fake_check_enabled'])} | حد الشك {s['suspicion_threshold']} | عالي الخطورة {s['high_score']}"])
    out.append(["info", f"الحجر التلقائي: {yn(s['auto_quarantine'])} | طرد من أضاف بوت غير مخوّل: {yn(s['adder_action'] == 'kick_bot')}"])
    out.append(["info", f"كشف الهجوم: {s['raid_count']} مشبوه خلال {s['raid_window_seconds']} ثانية"])
    out.append(["info", f"رتب إدارية محددة: {len(s['admin_role_ids'])} | أشخاص: {len(s['admin_user_ids'])} | بوتات موثوقة: {len(s['trusted_bot_ids'])}"])
    out.append(["info", f"الأعضاء: {g.member_count} | رتبة البوت {g.me.top_role.position if g.me else '?'} من {len(g.roles)}"])
    return out


class DevStats(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot, self.t0 = bot, time.time()
        self.joins = defaultdict(deque)       # guild_id -> أوقات الدخول
        self.errors, self.cmds, self.adds = deque(), deque(), deque()
        self._orig_err = bot.tree.on_error
        bot.tree.on_error = self._on_err      # نعدّ الأخطاء ثم نمرّرها لمعالجك الأصلي

    async def cog_load(self):
        await ensure(self.bot, force=True)

    async def cog_unload(self):
        self.bot.tree.on_error = self._orig_err

    async def _on_err(self, interaction, error):
        self.errors.append(time.time())
        await self._orig_err(interaction, error)

    @commands.Cog.listener()
    async def on_member_join(self, m: discord.Member):
        self.joins[m.guild.id].append(time.time())

    @commands.Cog.listener()
    async def on_guild_join(self, g: discord.Guild):
        self.adds.append(time.time())

    @commands.Cog.listener()
    async def on_app_command_completion(self, interaction, command):
        self.cmds.append(time.time())

    def _prune(self):
        cut = time.time() - 1800
        for dq in (*self.joins.values(), self.errors, self.cmds, self.adds):
            while dq and dq[0] < cut:
                dq.popleft()

    async def threat(self):
        now, sig = time.time(), []
        names = {g.id: g.name for g in self.bot.guilds}
        for gid, dq in self.joins.items():
            n = _count(dq, 300)
            if n >= JOIN_FLOOD:
                sig.append(["bad", names.get(gid, "؟"), f"{n} دخول خلال 5 دقايق"])
            if n:
                try:
                    rows = await db.joins_since(gid, now - 600)
                    s = sum(1 for j in rows if j["level"] in ("medium", "high"))
                    if s >= SUSP_RAID:
                        sig.append(["bad", names.get(gid, "؟"), f"{s} حساب مشبوه خلال 10 دقايق"])
                except Exception:  # noqa: BLE001
                    pass
        if _count(self.errors, 300) >= ERR_BURST:
            sig.append(["warn", "عام", "ارتفاع أخطاء الأوامر"])
        if _count(self.adds, 600) >= GUILD_BURST:
            sig.append(["warn", "عام", "إضافة جماعية للبوت لسيرفرات"])
        lat = self.bot.latency
        if lat != lat or lat > 1.0:
            sig.append(["warn", "عام", "بطء أو انقطاع في الاتصال بديسكورد"])
        level = "attack" if any(s[0] == "bad" for s in sig) else "elevated" if sig else "normal"
        return level, sig

    async def snapshot(self) -> dict:
        self._prune()
        level, sig = await self.threat()
        now = time.time()
        series = [sum(1 for dq in self.joins.values() for t in dq if now - (i + 1) * 60 < t <= now - i * 60)
                  for i in range(29, -1, -1)]
        guilds = []
        for g in self.bot.guilds:
            status, issues = check_guild(g)
            guilds.append({"id": str(g.id), "name": g.name, "members": g.member_count or 0,
                           "owner": str(g.owner_id), "status": status, "issues": issues, "checks": guild_checks(g)})
        guilds.sort(key=lambda x: {"bad": 0, "warn": 1, "ok": 2}[x["status"]])
        lat = self.bot.latency
        return {
            "bot": {"name": str(self.bot.user), "id": str(self.bot.user.id),
                    "latency": round(lat * 1000) if lat == lat else -1,
                    "uptime": int(now - self.t0), "guilds": len(guilds),
                    "users": sum(g["members"] for g in guilds),
                    "errors": _count(self.errors, 300), "cmds": _count(self.cmds, 300),
                    "py": platform.python_version(), "dpy": discord.__version__},
            "threat": {"level": level, "signals": sig},
            "joins": series, "guilds": guilds,
        }

    @app_commands.command(name="dev", description="ملخص سريع للمطورين")
    @app_commands.default_permissions(administrator=True)
    async def dev_cmd(self, interaction: discord.Interaction):
        if not is_dev(interaction.user.id):
            await interaction.response.send_message("⛔ للمطورين فقط.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        d = await self.snapshot()
        b, t = d["bot"], d["threat"]
        icon = {"normal": "🟢 آمن", "elevated": "🟠 تحذير", "attack": "🔴 هجوم محتمل"}[t["level"]]
        bad = [g for g in d["guilds"] if g["status"] != "ok"]
        pending = await db.tickets_list(statuses=("open",), limit=50)
        e = discord.Embed(title="🛠️ ملخص المطورين", color=discord.Color.dark_teal())
        e.add_field(name="الحالة", value=icon, inline=True)
        e.add_field(name="السرعة", value=f"{b['latency']}ms", inline=True)
        e.add_field(name="السيرفرات", value=f"{b['guilds']} ({len(bad)} فيها مشاكل)", inline=True)
        e.add_field(name="🆘 تذاكر بانتظار مطوّر", value=str(len(pending)), inline=True)
        if t["signals"]:
            e.add_field(name="مؤشرات", value="\n".join(f"• {s[1]}: {s[2]}" for s in t["signals"][:8]), inline=False)
        await interaction.followup.send(embed=e, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(DevStats(bot))
