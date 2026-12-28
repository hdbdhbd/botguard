# -*- coding: utf-8 -*-
"""
منطق البوت (متعدد السيرفرات): مراجعة دخول البوتات + كشف الحسابات المشبوهة + كشف الهجمات.
كل الإعدادات لكل سيرفر تُقرأ من قاعدة البيانات وتتغير من لوحة التحكم.
"""

import asyncio
import os
import re
import time
from collections import deque

import discord
from discord import app_commands
from discord.ext import commands

import assistant
import db
import antispam
import irondome
import rolewatch
import voice

BASE_URL = os.getenv("BASE_URL", "http://localhost:8000").rstrip("/")
DEV_GUILD_ID = int(os.getenv("DEV_GUILD_ID", "0") or 0)  # اختياري: مزامنة فورية لسيرفر تجربة
MAX_BULK = 300          # أقصى عدد أعضاء في /bulk مرة وحدة
AUDIT_RETRIES = 3       # محاولات قراءة سجل التدقيق

intents = discord.Intents.default()
intents.members = True  # ضروري (فعّله من Developer Portal أيضاً)

bot = commands.Bot(command_prefix="!", intents=intents)

LEVEL_NAMES = {"low": "🟢 سليم", "medium": "🟠 مشبوه", "high": "🔴 عالي الخطورة"}


# ══════════════════════════════════════════════
#                 دوال مساعدة
# ══════════════════════════════════════════════
def is_authorized(user) -> bool:
    """هل الشخص مخوّل في سيرفره؟ (مالك السيرفر، أو شخص/رتبة محددة من لوحة التحكم)"""
    guild = getattr(user, "guild", None)
    if guild is None:
        return False
    if user.id == guild.owner_id:
        return True
    s = db.settings(guild.id)
    if user.id in s["admin_user_ids"]:
        return True
    return any(role.id in s["admin_role_ids"] for role in getattr(user, "roles", []))


def can_configure(user) -> bool:
    """يقدر يضبط البوت: مخوّل أو عنده Manage Server"""
    perms = getattr(user, "guild_permissions", None)
    return is_authorized(user) or bool(perms and (perms.manage_guild or perms.administrator))


def adder_is_authorized(guild: discord.Guild, adder) -> bool:
    m = guild.get_member(adder.id)
    if m is not None:
        return is_authorized(m)
    return adder.id == guild.owner_id or adder.id in db.settings(guild.id)["admin_user_ids"]


def log_channel(guild: discord.Guild):
    cid = db.settings(guild.id)["log_channel_id"]
    ch = guild.get_channel(cid) if cid else None
    return ch if isinstance(ch, discord.TextChannel) else None


async def name_of(guild: discord.Guild, uid: int) -> str:
    m = guild.get_member(uid)
    if m:
        return m.name
    return (await db.join_names(guild.id, [uid])).get(uid, "")


async def find_bot_adder(guild: discord.Guild, bot_member: discord.Member):
    """يدور في سجل التدقيق على من أضاف البوت، ويعيد المحاولة لأن السجل يتأخر أحياناً."""
    for attempt in range(AUDIT_RETRIES):
        await asyncio.sleep(2 + attempt * 1.5)
        try:
            async for entry in guild.audit_logs(limit=15, action=discord.AuditLogAction.bot_add):
                if entry.target and entry.target.id == bot_member.id:
                    return entry.user
        except discord.Forbidden:
            print(f"⚠️ [{guild.name}] ما عندي صلاحية View Audit Log")
            return None
        except discord.HTTPException as e:
            print(f"⚠️ [{guild.name}] خطأ في قراءة سجل التدقيق: {e}")
    return None


# ══════════════════════════════════════════════
#   الصلاحيات الخطيرة + الحجر التلقائي
# ══════════════════════════════════════════════
PERM_LABELS = {
    "administrator": "Administrator (كل الصلاحيات)",
    "manage_guild": "إدارة السيرفر",
    "manage_roles": "إدارة الرتب",
    "manage_channels": "إدارة الرومات",
    "ban_members": "حظر الأعضاء",
    "kick_members": "طرد الأعضاء",
    "manage_webhooks": "إدارة الويب هوك",
    "mention_everyone": "منشن @everyone",
    "moderate_members": "مهلة الأعضاء",
}
DANGEROUS_MASK = discord.Permissions(**{k: True for k in PERM_LABELS}).value


def dangerous_perms_of(perms: discord.Permissions) -> list:
    if perms.administrator:
        return [PERM_LABELS["administrator"]]
    return [label for key, label in PERM_LABELS.items() if getattr(perms, key)]


async def quarantine_bot(member: discord.Member) -> str:
    saved, failed = {}, []
    for role in member.roles:
        if role.is_default() or not role.tags or role.tags.bot_id != member.id:
            continue
        original = role.permissions.value
        if not original & DANGEROUS_MASK:
            continue
        try:
            await role.edit(
                permissions=discord.Permissions(original & ~DANGEROUS_MASK),
                reason="حجر تلقائي: بوت جديد بانتظار مراجعة الإدارة",
            )
            saved[str(role.id)] = original
        except discord.HTTPException:
            failed.append(role.name)

    if saved:
        await db.q_save(member.id, member.guild.id, saved)

    if saved and not failed:
        return "🔒 تم سحب الصلاحيات الخطيرة مؤقتاً لين تقرر (تنرجع لو ضغطت سماح)"
    if saved and failed:
        return f"🔒 سُحبت جزئياً. فشل السحب من: {'، '.join(failed)} (ارفع رتبتي فوق رتبة البوت)"
    return "⚠️ ما قدرت أسحب الصلاحيات. ارفع رتبتي فوق رتبة البوت وتأكد عندي Manage Roles"


async def restore_quarantine(guild: discord.Guild, bot_id: int) -> bool:
    rec = await db.q_pop(bot_id, guild.id)
    if not rec:
        return False
    restored = False
    for rid, value in rec.items():
        role = guild.get_role(int(rid))
        if role is None:
            continue
        try:
            await role.edit(permissions=discord.Permissions(value), reason="سماح من الإدارة: استرجاع الصلاحيات")
            restored = True
        except discord.HTTPException:
            pass
    return restored


# ══════════════════════════════════════════════
#   تنفيذ الإجراءات (موحّد)
# ══════════════════════════════════════════════
ACTION_NAMES = {"kick": "طرد", "ban": "حظر", "approve": "سماح"}
ACTION_CHOICES = [
    app_commands.Choice(name="👢 طرد", value="kick"),
    app_commands.Choice(name="🔨 حظر", value="ban"),
    app_commands.Choice(name="✅ سماح (إخراجهم من القائمة)", value="approve"),
]


async def log_actions(guild: discord.Guild, invoker, action: str, ids: list):
    """يسجل حدث لكل شخص انطبق عليه الإجراء (للوحة التحكم)"""
    if not ids:
        return
    names = await db.join_names(guild.id, ids)
    rows = []
    for uid in ids:
        m = guild.get_member(uid)
        rows.append({
            "guild_id": guild.id, "type": action, "target_id": uid,
            "target_name": (m.name if m else names.get(uid, "")),
            "actor_id": invoker.id, "actor_name": invoker.name,
        })
    await db.add_events(rows)


async def run_action(guild: discord.Guild, invoker, action: str, ids: list) -> dict:
    """ينفذ الإجراء، ويتجاوز المخوّلين والمالك والبوت نفسه، ويحدّث السجل والإحصائيات"""
    res = {"done": 0, "failed": 0, "skipped": 0, "gone": 0, "nolog": 0}
    reason = f"إجراء من {invoker} ({invoker.id})"
    todo = []
    for uid in ids:
        m = guild.get_member(uid)
        if uid in (invoker.id, guild.owner_id, bot.user.id) or (m and is_authorized(m)):
            res["skipped"] += 1
        else:
            todo.append(uid)

    if action == "approve":
        marked = await db.mark_status(guild.id, todo, "approved")
        res["done"] = len(marked)
        res["nolog"] = len(todo) - len(marked)
        await log_actions(guild, invoker, "approve", list(marked))
        return res

    ok_ids = []
    for uid in todo:
        try:
            if action == "kick":
                m = guild.get_member(uid)
                if m is None:
                    res["gone"] += 1
                    continue
                await m.kick(reason=reason)
            else:
                await guild.ban(discord.Object(id=uid), reason=reason)
            ok_ids.append(uid)
            res["done"] += 1
        except discord.HTTPException:
            res["failed"] += 1
        await asyncio.sleep(0.5)  # نتجنب حد المعدّل
    await db.mark_status(guild.id, ok_ids, "kicked" if action == "kick" else "banned")
    await log_actions(guild, invoker, action, ok_ids)
    return res


def res_text(res: dict) -> str:
    parts = [f"✔️ تم: {res['done']}", f"❌ فشل: {res['failed']}",
             f"⏭️ تم تجاوزهم (إدارة/مالك): {res['skipped']}", f"🚪 غادروا قبل: {res['gone']}"]
    if res.get("nolog"):
        parts.append(f"📭 مو في السجل: {res['nolog']}")
    return " | ".join(parts)


# ══════════════════════════════════════════════
#   الأزرار الدائمة
# ══════════════════════════════════════════════
BUTTON_INFO = {
    "kick":    ("طرد البوت",  discord.ButtonStyle.danger,    "👢"),
    "ban":     ("حظر البوت",  discord.ButtonStyle.danger,    "🔨"),
    "approve": ("سماح بالبقاء", discord.ButtonStyle.success, "✅"),
}
HUMAN_LABELS = {"kick": "طرد العضو", "ban": "حظر العضو", "approve": "سماح بالبقاء"}


class DecisionButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"botguard:(?P<action>kick|ban|approve):(?P<bot_id>\d+)",
):
    def __init__(self, action: str, bot_id: int, human: bool = False):
        label, style, emoji = BUTTON_INFO[action]
        if human:
            label = HUMAN_LABELS[action]
        super().__init__(
            discord.ui.Button(label=label, style=style, emoji=emoji, custom_id=f"botguard:{action}:{bot_id}")
        )
        self.action = action
        self.bot_id = bot_id

    @classmethod
    async def from_custom_id(cls, interaction, item, match: re.Match):
        return cls(match["action"], int(match["bot_id"]))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not is_authorized(interaction.user):
            await interaction.response.send_message("⛔ أنت غير مخوّل لاستخدام هذه الأزرار.", ephemeral=True)
            return False
        return True

    async def callback(self, interaction: discord.Interaction):
        guild = interaction.guild
        await interaction.response.defer()

        reason = f"قرار من {interaction.user} ({interaction.user.id})"
        now = discord.utils.format_dt(discord.utils.utcnow(), "F")
        who = interaction.user.mention
        target_name = await name_of(guild, self.bot_id)

        try:
            if self.action == "kick":
                member = guild.get_member(self.bot_id) or await guild.fetch_member(self.bot_id)
                target_name = member.name
                await member.kick(reason=reason)
                await db.mark_status(guild.id, [self.bot_id], "kicked")
                await db.q_pop(self.bot_id, guild.id)
                status, color = f"👢 تم الطرد بواسطة {who}\n🕒 {now}", discord.Color.orange()

            elif self.action == "ban":
                await guild.ban(discord.Object(id=self.bot_id), reason=reason)
                await db.mark_status(guild.id, [self.bot_id], "banned")
                await db.q_pop(self.bot_id, guild.id)
                status, color = f"🔨 تم الحظر بواسطة {who}\n🕒 {now}", discord.Color.dark_red()

            else:  # approve
                await db.mark_status(guild.id, [self.bot_id], "approved")
                extra = "\n🔓 تم استرجاع صلاحيات البوت الأصلية" if await restore_quarantine(guild, self.bot_id) else ""
                status, color = f"✅ تمت الموافقة بواسطة {who}\n🕒 {now}{extra}", discord.Color.green()

        except discord.NotFound:
            await interaction.followup.send("⚠️ العضو غير موجود في السيرفر (ربما غادر).", ephemeral=True)
            return
        except discord.Forbidden:
            await interaction.followup.send(
                "❌ ما أقدر أنفذ الإجراء. تأكد أن رتبتي أعلى من رتبة الهدف، وأن عندي صلاحية Kick/Ban.",
                ephemeral=True,
            )
            return
        except discord.HTTPException as e:
            await interaction.followup.send(f"❌ فشل التنفيذ: {e}", ephemeral=True)
            return

        await db.add_event(
            guild.id, self.action, target_id=self.bot_id, target_name=target_name,
            actor_id=interaction.user.id, actor_name=interaction.user.name,
        )
        embed = interaction.message.embeds[0]
        embed.color = color
        embed.set_field_at(len(embed.fields) - 1, name="📌 الحالة", value=status, inline=False)
        await interaction.edit_original_response(content=None, embed=embed, view=None)


def build_view(target_id: int, human: bool = False) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    for action in ("kick", "ban", "approve"):
        view.add_item(DecisionButton(action, target_id, human))
    return view


# ══════════════════════════════════════════════
#   كشف الحسابات المشبوهة
# ══════════════════════════════════════════════
def suspicion_score(age_days: float, has_avatar: bool, name: str, s: dict):
    score, reasons = 0, []
    if age_days < 1:
        score += s["score_age1"]
        reasons.append(f"🕒 الحساب أنشئ قبل أقل من يوم (+{s['score_age1']})")
    elif age_days < s["new_account_days"]:
        score += s["score_new"]
        reasons.append(f"🕒 الحساب جديد (عمره {int(age_days)} يوم) (+{s['score_new']})")
    if not has_avatar:
        score += s["score_noavatar"]
        reasons.append(f"🖼️ بدون صورة شخصية (+{s['score_noavatar']})")
    digits = sum(ch.isdigit() for ch in name)
    if digits >= 5 or re.search(r"\d{4,}$", name):
        score += s["score_digits"]
        reasons.append(f"🔢 الاسم فيه أرقام كثيرة (+{s['score_digits']})")
    return score, reasons


def level_of(score: int, s: dict) -> str:
    if score >= s["high_score"]:
        return "high"
    if score >= s["suspicion_threshold"]:
        return "medium"
    return "low"


# ══════════════════════════════════════════════
#   كشف الهجوم الجماعي (حالة منفصلة لكل سيرفر)
# ══════════════════════════════════════════════
recent_suspicious = {}  # guild_id -> deque[(ts, uid)]
active_raid = {}        # guild_id -> {"rid": int, "until": float}


def note_suspicious(guild_id: int, now: float, uid: int, s: dict):
    dq = recent_suspicious.setdefault(guild_id, deque())
    dq.append((now, uid))
    while dq and now - dq[0][0] > s["raid_window_seconds"]:
        dq.popleft()
    if len(dq) >= s["raid_count"]:
        return list(dict.fromkeys(u for _, u in dq))
    return None


def build_raid_embed(group: dict, status: str = None, color=None) -> discord.Embed:
    ids = group["ids"]
    embed = discord.Embed(
        title="🚨 هجوم محتمل: دخول حسابات مشبوهة بشكل جماعي",
        description=f"دخل **{len(ids)}** حساب مشبوه خلال وقت قصير.\nراجع القائمة قبل أي قرار جماعي.",
        color=color or discord.Color.red(),
        timestamp=discord.utils.utcnow(),
    )
    text = "\n".join(f"<@{u}> `{u}`" for u in ids[:20])
    if len(ids) > 20:
        text += f"\n... و{len(ids) - 20} آخرين"
    embed.add_field(name="👥 الحسابات", value=text, inline=False)
    embed.add_field(name="📌 الحالة", value=status or "⏳ بانتظار القرار", inline=False)
    return embed


RAID_LABELS = {
    "kick":   ("طرد المجموعة",  discord.ButtonStyle.danger,    "👢"),
    "ban":    ("حظر المجموعة",  discord.ButtonStyle.danger,    "🔨"),
    "ignore": ("تجاهل",         discord.ButtonStyle.secondary, "✅"),
}


class RaidButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"raidguard:(?P<action>kick|ban|ignore):(?P<gid>\d+)",
):
    def __init__(self, action: str, gid: int):
        label, style, emoji = RAID_LABELS[action]
        super().__init__(
            discord.ui.Button(label=label, style=style, emoji=emoji, custom_id=f"raidguard:{action}:{gid}")
        )
        self.action = action
        self.gid = gid

    @classmethod
    async def from_custom_id(cls, interaction, item, match: re.Match):
        return cls(match["action"], int(match["gid"]))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not is_authorized(interaction.user):
            await interaction.response.send_message("⛔ أنت غير مخوّل لاستخدام هذه الأزرار.", ephemeral=True)
            return False
        return True

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer()
        guild = interaction.guild

        group = await db.raid_claim(self.gid, guild.id)  # قفل ذرّي: أول ضغطة فقط تنفّذ
        if not group:
            await interaction.followup.send("⚠️ المجموعة غير موجودة أو تم التعامل معها مسبقاً.", ephemeral=True)
            return
        if active_raid.get(guild.id, {}).get("rid") == self.gid:
            active_raid.pop(guild.id, None)

        who = interaction.user.mention
        now = discord.utils.format_dt(discord.utils.utcnow(), "F")

        if self.action == "ignore":
            await run_action(guild, interaction.user, "approve", group["ids"])
            status, color = f"✅ تم التجاهل بواسطة {who}\n🕒 {now}", discord.Color.green()
        else:
            res = await run_action(guild, interaction.user, self.action, group["ids"])
            verb = "الطرد" if self.action == "kick" else "الحظر"
            status = f"👢 تم {verb} بواسطة {who}\n{res_text(res)}\n🕒 {now}"
            color = discord.Color.dark_red()

        embed = build_raid_embed(group, status, color)
        try:
            await interaction.edit_original_response(content=None, embed=embed, view=None)
        except discord.HTTPException:
            try:
                await interaction.message.edit(content=None, embed=embed, view=None)
            except discord.HTTPException:
                pass


def build_raid_view(gid: int) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    for action in ("kick", "ban", "ignore"):
        view.add_item(RaidButton(action, gid))
    return view


def mentions(guild, s: dict, owner: bool = True):
    """نص المنشن: المالك (إذا مطلوب) + الرتب اللي اختارها من الإعدادات."""
    roles = [i for i in s["ping_role_ids"] if guild.get_role(i)]
    users = [guild.owner_id] if owner else []
    text = " ".join([f"<@{u}>" for u in users] + [f"<@&{r}>" for r in roles])
    allowed = discord.AllowedMentions(users=[discord.Object(id=u) for u in users],
                                      roles=[discord.Object(id=r) for r in roles])
    return text, allowed


async def start_raid(channel: discord.TextChannel, guild: discord.Guild, ids: list, s: dict):
    rid = await db.raid_create(guild.id, ids, channel.id)
    group = {"ids": ids}
    notify_id = guild.owner_id
    who, allowed = mentions(guild, s)
    msg = await channel.send(
        content=f"{who} 🚨 هجوم محتمل على السيرفر!",
        embed=build_raid_embed(group),
        view=build_raid_view(rid),
        allowed_mentions=allowed,
    )
    await db.raid_set_message(rid, msg.id)
    active_raid[guild.id] = {"rid": rid, "until": time.time() + s["raid_cooldown_seconds"]}
    recent_suspicious.pop(guild.id, None)
    await db.add_event(guild.id, "raid", details=f"{len(ids)} حساب مشبوه")


async def add_to_raid(guild_id: int, uid: int):
    raid = active_raid.get(guild_id)
    if not raid:
        return
    group = await db.raid_add_id(raid["rid"], uid)
    if not group:
        return
    try:
        ch = bot.get_channel(group["channel_id"])
        msg = await ch.fetch_message(group["message_id"])
        await msg.edit(embed=build_raid_embed(group))
    except (discord.NotFound, discord.HTTPException, AttributeError):
        pass


async def check_suspicious_member(member: discord.Member):
    s = db.settings(member.guild.id)
    if not s["fake_check_enabled"]:
        return
    try:
        now = time.time()
        age_days = (discord.utils.utcnow() - member.created_at).total_seconds() / 86400
        score, reasons = suspicion_score(age_days, member.avatar is not None, member.name, s)
        level = level_of(score, s)
        await db.record_join(member.guild.id, member.id, member.name, score, level)
        if level == "low":
            return

        await db.add_event(
            member.guild.id, "suspicious", target_id=member.id, target_name=member.name,
            level=level, score=score, details=" | ".join(reasons),
        )

        channel = log_channel(member.guild)
        if channel is None:
            print(f"⚠️ [{member.guild.name}] روم اللوجات غير محدد (من لوحة التحكم أو /setlog)")
            return

        gid = member.guild.id
        raid = active_raid.get(gid)
        if raid and now < raid["until"]:
            await add_to_raid(gid, member.id)
            return

        group_ids = note_suspicious(gid, now, member.id, s)
        if group_ids:
            await start_raid(channel, member.guild, group_ids, s)
            return

        embed = discord.Embed(
            title="⚠️ عضو جديد مشبوه",
            description="يحتاج مراجعة. هذا فحص تقديري وقد يكون العضو حقيقياً.",
            color=discord.Color.red() if level == "high" else discord.Color.orange(),
            timestamp=discord.utils.utcnow(),
        )
        embed.set_thumbnail(url=member.display_avatar.url)
        embed.add_field(
            name="👤 معلومات العضو",
            value=(
                f"**الاسم:** {member.name}\n"
                f"**المنشن:** {member.mention}\n"
                f"**ID:** `{member.id}`\n"
                f"**تاريخ إنشاء الحساب:** {discord.utils.format_dt(member.created_at, 'F')}"
            ),
            inline=False,
        )
        embed.add_field(name="🔍 أسباب الشك", value="\n".join(reasons), inline=False)
        embed.add_field(name="📊 الفئة", value=f"{LEVEL_NAMES[level]} ({score} نقاط)", inline=True)
        embed.add_field(name="📌 الحالة", value="⏳ بانتظار القرار", inline=False)

        notify_id = member.guild.owner_id
        who, allowed = mentions(member.guild, s, owner=s["ping_for_suspicious"])
        content = f"{who} ⚠️ عضو مشبوه!" if who else None
        await channel.send(
            content=content,
            embed=embed,
            view=build_view(member.id, human=True),
            allowed_mentions=allowed,
        )
    except discord.Forbidden:
        print(f"⚠️ [{member.guild.name}] ما عندي صلاحية الإرسال في روم اللوجات")
    except discord.HTTPException as e:
        print(f"⚠️ [{member.guild.name}] فشل إرسال تنبيه العضو المشبوه: {e}")
    except Exception as e:
        print(f"⚠️ [{member.guild.name}] خطأ في فحص العضو: {e}")


# ══════════════════════════════════════════════
#                 أحداث البوت
# ══════════════════════════════════════════════
@bot.event
async def setup_hook():
    bot.add_dynamic_items(DecisionButton, RaidButton)
    try:
        await assistant.setup(bot, is_authorized)  # المساعد الذكي (معزول، قراءة فقط)
    except Exception as e:  # noqa: BLE001
        print(f"⚠️ تعذر تشغيل المساعد الذكي: {e}")
    try:
        await voice.setup(bot, is_authorized)  # المحادثة الصوتية (اختياري)
    except Exception as e:  # noqa: BLE001
        print(f"⚠️ تعذر تشغيل المحادثة الصوتية: {e}")
    try:
        import devstats  # إحصائيات المطورين + أمر /dev (لوحة المطورين في الموقع)
        await devstats.setup(bot)
    except Exception as e:  # noqa: BLE001
        print(f"⚠️ تعذر تشغيل إحصائيات المطورين: {e}")
    try:
        await irondome.setup(bot)  # إنهاء تحديات التحقق المنتهية (الطرد لمن ما جاوب)
    except Exception as e:  # noqa: BLE001
        print(f"⚠️ تعذر تشغيل القبة الحديدية: {e}")
    try:
        import premium  # تنبيه مالك السيرفر قبل انتهاء البريميوم وعند انتهائه
        await premium.setup(bot)
    except Exception as e:  # noqa: BLE001
        print(f"⚠️ تعذر تشغيل البريميوم: {e}")
    try:
        import backup  # نسخة احتياطية خارجية + استرجاع تلقائي لو القاعدة ضاعت
        await backup.setup(bot)
    except Exception as e:  # noqa: BLE001
        print(f"⚠️ تعذر تشغيل النسخ الاحتياطي: {e}")
    try:
        import lang  # لغة البوت
        lang.setup(bot)
        import restore  # لقطات السيرفر والاسترجاع
        await restore.setup(bot)
    except Exception as e:  # noqa: BLE001
        print(f"⚠️ تعذر تشغيل الاسترجاع: {e}")
    try:
        if DEV_GUILD_ID:  # وضع التجربة: مزامنة فورية لسيرفر واحد فقط
            guild = discord.Object(id=DEV_GUILD_ID)
            bot.tree.copy_global_to(guild=guild)
            await bot.tree.sync(guild=guild)
        else:             # الوضع العادي: أوامر عامة لكل السيرفرات
            await bot.tree.sync()
        print("✅ تمت مزامنة أوامر السلاش")
    except discord.HTTPException as e:
        print(f"⚠️ فشلت مزامنة الأوامر: {e}")


@bot.event
async def on_ready():
    print(f"✅ البوت شغال: {bot.user} ({bot.user.id}) | السيرفرات: {len(bot.guilds)}")


@bot.event
async def on_guild_join(guild: discord.Guild):
    """رسالة ترحيب تشرح الإعداد في سيرفر جديد"""
    ch = guild.system_channel
    if ch and ch.permissions_for(guild.me).send_messages:
        try:
            await ch.send(
                "👋 شكراً لإضافتي!\n"
                f"افتح لوحة التحكم لتحديد روم التنبيهات والرتب المخوّلة: {BASE_URL}/dashboard/{guild.id}\n"
                "أو استخدم `/setlog` لتحديد روم التنبيهات مباشرة.\n"
                "⚠️ لازم تكون رتبتي أعلى من رتب البوتات والأعضاء اللي أبي أطردهم أو أحظرهم."
            )
        except discord.HTTPException:
            pass


async def _antispam_listener(message: discord.Message):
    """مكافحة السبام: ما نقرأ محتوى الرسائل، بس نعدّها (ما يحتاج Message Content)"""
    if message.guild is None:  # رسالة خاصة: ممكن تكون جواب تحقق القبة الحديدية
        try:
            await irondome.handle_dm(message)
        except Exception as e:  # noqa: BLE001
            print(f"⚠️ [القبة الحديدية] {type(e).__name__}: {e}")
        return
    try:
        await antispam.handle(message, log_channel(message.guild))
    except Exception as e:  # noqa: BLE001
        print(f"⚠️ [السبام] {type(e).__name__}: {e}")


bot.add_listener(_antispam_listener, "on_message")
bot.add_listener(rolewatch.on_member_update, "on_member_update")   # مراقبة الرتب الإدارية (بريميوم)
bot.add_listener(rolewatch.on_member_remove, "on_member_remove")


@bot.event
async def on_member_join(member: discord.Member):
    if not member.bot:
        if await irondome.check_member(member, log_channel(member.guild)):
            return  # انطرد بالقبة الحديدية: ما نكمل بقية الفحوصات
        await check_suspicious_member(member)
        return

    guild = member.guild
    s = db.settings(guild.id)

    # بوت موثوق: يتسمح تلقائياً
    if member.id in s["trusted_bot_ids"]:
        await db.add_event(guild.id, "bot_trusted", target_id=member.id, target_name=member.name,
                           details="سماح تلقائي (قائمة الموثوقين)")
        return

    # 1) نقرأ الصلاحيات ثم نحجر فوراً
    perms_list = dangerous_perms_of(member.guild_permissions)
    quarantine_note = None
    if s["auto_quarantine"] and perms_list:
        quarantine_note = await quarantine_bot(member)

    # 2) من أضافه؟
    adder = await find_bot_adder(guild, member)
    adder_unauth = adder is not None and not adder_is_authorized(guild, adder)

    # 3) طرد تلقائي لو مفعّل واللي أضافه غير مخوّل
    auto_kicked, kick_failed = False, False
    if adder_unauth and s["adder_action"] == "kick_bot":
        try:
            await member.kick(reason="أضافه شخص غير مخوّل")
            auto_kicked = True
            await db.q_pop(member.id, guild.id)
        except discord.HTTPException:
            kick_failed = True

    # 4) نسجل الأحداث (حتى لو ما فيه روم لوجات)
    details = ("صلاحيات: " + "، ".join(perms_list)) if perms_list else "بدون صلاحيات خطيرة"
    if adder_unauth:
        details += " | أضافه شخص غير مخوّل"
    await db.add_event(
        guild.id, "bot_join", target_id=member.id, target_name=member.name,
        actor_id=adder.id if adder else 0, actor_name=adder.name if adder else "",
        level="high" if perms_list else "low", details=details,
    )
    if auto_kicked:
        await db.add_event(guild.id, "kick", target_id=member.id, target_name=member.name,
                           details="طرد تلقائي: من أضافه غير مخوّل")

    channel = log_channel(guild)
    if channel is None:
        print(f"⚠️ [{guild.name}] روم اللوجات غير محدد، ما أرسلت تنبيه للبوت {member}")
        return

    embed = discord.Embed(
        title="🚨 تم إضافة بوت جديد للسيرفر",
        description="يحتاج مراجعة وقرار من الإدارة.",
        color=discord.Color.red(),
        timestamp=discord.utils.utcnow(),
    )
    embed.set_thumbnail(url=member.display_avatar.url)
    embed.add_field(
        name="🤖 معلومات البوت",
        value=(
            f"**الاسم:** {member.name}\n"
            f"**المنشن:** {member.mention}\n"
            f"**ID:** `{member.id}`\n"
            f"**تاريخ الإنشاء:** {discord.utils.format_dt(member.created_at, 'F')}"
        ),
        inline=False,
    )
    if perms_list:
        perms_text = "⚠️ " + "، ".join(perms_list)
        if quarantine_note:
            perms_text += f"\n{quarantine_note}"
    else:
        perms_text = "✅ ما عنده صلاحيات خطيرة"
    embed.add_field(name="🔐 الصلاحيات", value=perms_text, inline=False)

    if adder:
        adder_text = f"**الاسم:** {adder.name}\n**المنشن:** {adder.mention}\n**ID:** `{adder.id}`"
        if adder_unauth:
            adder_text += "\n🚩 **تحذير: هذا الشخص غير مخوّل بإضافة بوتات!**"
    else:
        adder_text = "❓ ما قدرت أحدد من أضافه (تحقق من صلاحية View Audit Log)"
    embed.add_field(name="👤 من أضافه", value=adder_text, inline=False)

    if auto_kicked:
        status = "👢 تم طرد البوت تلقائياً لأن من أضافه غير مخوّل"
        embed.color = discord.Color.orange()
    elif kick_failed:
        status = "⚠️ حاولت أطرده تلقائياً وفشلت (ارفع رتبتي). بانتظار قرارك"
    else:
        status = "⏳ بانتظار القرار"
    embed.add_field(name="📌 الحالة", value=status, inline=False)

    notify_id = guild.owner_id
    kwargs = {} if auto_kicked else {"view": build_view(member.id)}
    try:
        who, allowed = mentions(member.guild, db.settings(member.guild.id))
        await channel.send(
            content=f"{who} ⚠️ بوت جديد دخل السيرفر!",
            embed=embed,
            allowed_mentions=allowed,
            **kwargs,
        )
    except discord.Forbidden:
        print(f"⚠️ [{guild.name}] ما عندي صلاحية الإرسال في روم اللوجات")
    except discord.HTTPException as e:
        print(f"⚠️ [{guild.name}] فشل إرسال التنبيه: {e}")


# ══════════════════════════════════════════════
#                 أوامر السلاش
# ══════════════════════════════════════════════
def channel_allowed():
    async def predicate(interaction: discord.Interaction) -> bool:
        allowed = db.settings(interaction.guild_id)["command_channel_ids"] if interaction.guild_id else []
        if not allowed or interaction.channel_id in allowed or is_authorized(interaction.user):
            return True
        raise app_commands.CheckFailure("channel")
    return app_commands.check(predicate)


@bot.tree.command(name="help", description="عرض قائمة أوامر البوت")
@app_commands.guild_only()
@channel_allowed()
async def help_cmd(interaction: discord.Interaction):
    embed = discord.Embed(title="📖 أوامر البوت", color=discord.Color.purple())
    for name, desc in (
        ("/help", "عرض هذه القائمة"),
        ("/ping", "سرعة استجابة البوت"),
        ("/botinfo", "معلومات عن البوت"),
        ("/serverinfo", "معلومات عن السيرفر"),
        ("/dashboard", "رابط لوحة التحكم (للإدارة)"),
        ("/links", "رابط سيرفر البوت ولوحة التحكم"),
        ("/setlog", "تحديد روم التنبيهات (للإدارة)"),
        ("/joinstats", "إحصائيات الأعضاء الجدد (للإدارة)"),
        ("/bulk", "طرد/حظر/سماح لفئة كاملة (للإدارة)"),
        ("/member", "طرد/حظر/سماح لأشخاص معينين (للإدارة)"),
        ("/ask", "اسأل المساعد الذكي عن الحماية والأحداث (للإدارة)"),
        ("/voice", "محادثة صوتية مع المساعد في روم صوتي (للإدارة)"),
        ("/language", "تغيير لغة البوت (للإدارة)"),
    ):
        embed.add_field(name=name, value=desc, inline=False)
    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="ping", description="قياس سرعة استجابة البوت")
@app_commands.guild_only()
@channel_allowed()
async def ping_cmd(interaction: discord.Interaction):
    await interaction.response.send_message(f"🏓 Pong! `{round(bot.latency * 1000)}ms`")


@bot.tree.command(name="botinfo", description="معلومات عن البوت")
@app_commands.guild_only()
@channel_allowed()
async def botinfo_cmd(interaction: discord.Interaction):
    embed = discord.Embed(title="🤖 معلومات البوت", color=discord.Color.purple())
    embed.add_field(name="الاسم", value=str(bot.user), inline=True)
    embed.add_field(name="ID", value=f"`{bot.user.id}`", inline=True)
    embed.add_field(name="عدد السيرفرات", value=str(len(bot.guilds)), inline=True)
    embed.add_field(name="السرعة", value=f"{round(bot.latency * 1000)}ms", inline=True)
    embed.add_field(name="إصدار discord.py", value=discord.__version__, inline=True)
    embed.set_thumbnail(url=bot.user.display_avatar.url)
    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="serverinfo", description="معلومات عن السيرفر")
@app_commands.guild_only()
@channel_allowed()
async def serverinfo_cmd(interaction: discord.Interaction):
    g = interaction.guild
    embed = discord.Embed(title=f"🏠 {g.name}", color=discord.Color.purple())
    embed.add_field(name="ID", value=f"`{g.id}`", inline=True)
    embed.add_field(name="المالك", value=f"<@{g.owner_id}>", inline=True)
    embed.add_field(name="الأعضاء", value=str(g.member_count), inline=True)
    embed.add_field(name="الرومات", value=str(len(g.channels)), inline=True)
    embed.add_field(name="الرتب", value=str(len(g.roles)), inline=True)
    embed.add_field(name="تاريخ الإنشاء", value=discord.utils.format_dt(g.created_at, "D"), inline=True)
    if g.icon:
        embed.set_thumbnail(url=g.icon.url)
    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="dashboard", description="رابط لوحة التحكم لهذا السيرفر")
@app_commands.guild_only()
async def dashboard_cmd(interaction: discord.Interaction):
    if not can_configure(interaction.user):
        await interaction.response.send_message("⛔ هذا الأمر للإدارة فقط.", ephemeral=True)
        return
    await interaction.response.send_message(
        f"🖥️ لوحة التحكم: {BASE_URL}/dashboard/{interaction.guild_id}", ephemeral=True
    )


def _is_public_url(url: str) -> bool:
    return not any(h in url for h in ("localhost", "127.0.0.1", "0.0.0.0"))


@bot.tree.command(name="links", description="روابط لوحة التحكم وسيرفر البوت الرسمي")
@app_commands.guild_only()
async def links_cmd(interaction: discord.Interaction):
    embed = discord.Embed(title="🔗 روابط -X-", color=discord.Color.purple())
    embed.description = f"👨‍💻 مطوّر البوت: **{assistant.DEVELOPER}**"
    view = discord.ui.View()
    if assistant.SUPPORT_URL:
        embed.add_field(name="🏠 سيرفر البوت", value=f"**{assistant.HOME_SERVER}**", inline=False)
        view.add_item(discord.ui.Button(
            label=f"سيرفر {assistant.HOME_SERVER}"[:80], style=discord.ButtonStyle.link, url=assistant.SUPPORT_URL))
    else:
        embed.add_field(name="🏠 سيرفر البوت", value=f"**{assistant.HOME_SERVER}**\n(رابط الدعوة غير مضاف بعد)", inline=False)
    if can_configure(interaction.user):
        dash = f"{BASE_URL}/dashboard/{interaction.guild_id}"
        if _is_public_url(BASE_URL):
            embed.add_field(name="🖥️ لوحة التحكم", value="للإدارة فقط", inline=False)
            view.add_item(discord.ui.Button(label="لوحة التحكم", style=discord.ButtonStyle.link, url=dash))
        else:
            embed.add_field(
                name="🖥️ لوحة التحكم",
                value=f"{dash}\n⚠️ الرابط محلي ويفتح من جهاز البوت فقط (غيّر BASE_URL لرابط عام).",
                inline=False,
            )
    await interaction.response.send_message(
        embed=embed, view=view if view.children else discord.utils.MISSING, ephemeral=True
    )


@bot.tree.command(name="setlog", description="تحديد روم إرسال التنبيهات")
@app_commands.guild_only()
@app_commands.describe(channel="الروم اللي توصل فيه التنبيهات")
async def setlog_cmd(interaction: discord.Interaction, channel: discord.TextChannel):
    if not can_configure(interaction.user):
        await interaction.response.send_message("⛔ أنت غير مخوّل لاستخدام هذا الأمر.", ephemeral=True)
        return
    perms = channel.permissions_for(interaction.guild.me)
    needed = (
        ("View Channel", perms.view_channel),
        ("Send Messages", perms.send_messages),
        ("Embed Links", perms.embed_links),
    )
    missing = [name for name, ok in needed if not ok]
    if missing:
        await interaction.response.send_message(
            "❌ ما أقدر أستخدم هذا الروم، ينقصني: " + "، ".join(missing), ephemeral=True
        )
        return
    await db.save_settings(interaction.guild_id, {"log_channel_id": channel.id})
    await interaction.response.send_message(f"✅ تم تحديد روم التنبيهات: {channel.mention}", ephemeral=True)


@bot.tree.command(name="joinstats", description="إحصائيات الأعضاء الجدد حسب درجة الشك")
@app_commands.guild_only()
@app_commands.describe(hours="آخر كم ساعة (الافتراضي 24)", level="اعرض أسماء فئة معينة")
@app_commands.choices(level=[
    app_commands.Choice(name="🟢 سليم", value="low"),
    app_commands.Choice(name="🟠 مشبوه", value="medium"),
    app_commands.Choice(name="🔴 عالي الخطورة", value="high"),
])
async def joinstats_cmd(
    interaction: discord.Interaction,
    hours: app_commands.Range[int, 1, 720] = 24,
    level: app_commands.Choice[str] = None,
):
    if not is_authorized(interaction.user):
        await interaction.response.send_message("⛔ أنت غير مخوّل لاستخدام هذا الأمر.", ephemeral=True)
        return
    joins = await db.joins_since(interaction.guild_id, time.time() - hours * 3600)
    counts = {k: sum(1 for j in joins if j["level"] == k) for k in LEVEL_NAMES}

    embed = discord.Embed(title=f"📊 الأعضاء الجدد (آخر {hours} ساعة)", color=discord.Color.blurple())
    embed.add_field(name="الإجمالي", value=str(len(joins)), inline=False)
    for k, name in LEVEL_NAMES.items():
        embed.add_field(name=name, value=str(counts[k]), inline=True)
    if level is not None:
        picked = [j for j in joins if j["level"] == level.value]
        lines = [f"<@{j['user_id']}> ({j['score']} نقاط)" for j in picked[-25:]]
        text = "\n".join(lines) if lines else "ما فيه أحد في هذي الفئة."
        if len(picked) > 25:
            text += f"\n... وآخرين ({len(picked) - 25})"
        embed.add_field(name=f"قائمة {LEVEL_NAMES[level.value]}", value=text, inline=False)
    embed.set_footer(text="للتفاصيل والرسوم البيانية افتح لوحة التحكم (/dashboard)")
    await interaction.response.send_message(embed=embed, ephemeral=True)


async def deliver_result(interaction: discord.Interaction, text: str):
    """يعرض النتيجة؛ ولو انتهت مهلة التفاعل يرسلها في الروم كاحتياط"""
    try:
        await interaction.edit_original_response(content=text, embed=None, view=None)
    except discord.HTTPException:
        try:
            await interaction.channel.send(
                f"{interaction.user.mention}\n{text}",
                allowed_mentions=discord.AllowedMentions(users=[interaction.user]),
            )
        except discord.HTTPException:
            pass


class ConfirmView(discord.ui.View):
    def __init__(self, invoker, action: str, ids: list):
        super().__init__(timeout=90)
        self.invoker, self.action, self.ids = invoker, action, ids

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.invoker.id:
            await interaction.response.send_message("⛔ هذا التأكيد خاص بمن نفّذ الأمر.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="تأكيد", style=discord.ButtonStyle.danger, emoji="✅")
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        self.stop()
        res = await run_action(interaction.guild, self.invoker, self.action, self.ids)
        text = f"✅ **{ACTION_NAMES[self.action]}**\n{res_text(res)}"
        if res["failed"]:
            text += "\n⚠️ الفشل غالباً لأن رتبتي أقل من رتبة العضو، أو ما عندي صلاحية Kick/Ban."
        await deliver_result(interaction, text)

    @discord.ui.button(label="إلغاء", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="تم الإلغاء.", embed=None, view=None)
        self.stop()


async def ask_confirm(interaction: discord.Interaction, action: str, ids: list, title_extra: str):
    if not ids:
        await interaction.response.send_message("ما فيه أحد ينطبق عليه.", ephemeral=True)
        return
    preview = "\n".join(f"<@{u}>" for u in ids[:15])
    if len(ids) > 15:
        preview += f"\n... و{len(ids) - 15} آخرين"
    warn = ""
    if action == "kick":
        warn = "\nالطرد ما يمنعهم من الرجوع برابط دعوة."
    elif action == "ban":
        warn = "\nالحظر يمنعهم من الرجوع، وتقدر تفك الحظر من إعدادات السيرفر."
    embed = discord.Embed(
        title=f"⚠️ تأكيد: {ACTION_NAMES[action]} {len(ids)} عضو",
        description=f"{title_extra}{warn}",
        color=discord.Color.orange(),
    )
    embed.add_field(name="القائمة", value=preview, inline=False)
    await interaction.response.send_message(
        embed=embed, view=ConfirmView(interaction.user, action, ids), ephemeral=True
    )


@bot.tree.command(name="bulk", description="تنفيذ إجراء على فئة من الأعضاء الجدد المشبوهين")
@app_commands.guild_only()
@app_commands.describe(action="الإجراء", level="الفئة", hours="آخر كم ساعة (الافتراضي 24)")
@app_commands.choices(
    action=ACTION_CHOICES,
    level=[
        app_commands.Choice(name="🟠 مشبوه", value="medium"),
        app_commands.Choice(name="🔴 عالي الخطورة", value="high"),
    ],
)
async def bulk_cmd(
    interaction: discord.Interaction,
    action: app_commands.Choice[str],
    level: app_commands.Choice[str],
    hours: app_commands.Range[int, 1, 720] = 24,
):
    if not is_authorized(interaction.user):
        await interaction.response.send_message("⛔ أنت غير مخوّل لاستخدام هذا الأمر.", ephemeral=True)
        return
    ids = await db.pending_ids(interaction.guild_id, level.value, time.time() - hours * 3600)
    note = f"الفئة: {LEVEL_NAMES[level.value]} | آخر {hours} ساعة (من ما انطبق عليهم قرار سابق)"
    if len(ids) > MAX_BULK:
        note += f"\n⚠️ العدد {len(ids)} كبير، بننفذ على أول {MAX_BULK} فقط. كرر الأمر بعدها للباقي."
        ids = ids[:MAX_BULK]
    await ask_confirm(interaction, action.value, ids, note)


@bot.tree.command(name="member", description="تنفيذ إجراء على أشخاص معينين (منشن أو آيدي)")
@app_commands.guild_only()
@app_commands.describe(action="الإجراء", users="منشن أو آيدي، وتقدر تحط أكثر من واحد بينهم مسافة")
@app_commands.choices(action=ACTION_CHOICES)
async def member_cmd(interaction: discord.Interaction, action: app_commands.Choice[str], users: str):
    if not is_authorized(interaction.user):
        await interaction.response.send_message("⛔ أنت غير مخوّل لاستخدام هذا الأمر.", ephemeral=True)
        return
    ids = db.parse_ids(users)[:25]
    if not ids:
        await interaction.response.send_message("❌ ما لقيت آيدي أو منشن صحيح في اللي كتبته.", ephemeral=True)
        return
    await ask_confirm(interaction, action.value, ids, "الأشخاص اللي حددتهم (حد أقصى 25).")


@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    if isinstance(error, app_commands.CheckFailure):
        msg = "⛔ هذا الأمر غير متاح في هذا الروم."
    else:
        msg = "❌ صار خطأ غير متوقع."
        print(f"⚠️ خطأ في الأمر: {error}")
    if interaction.response.is_done():
        await interaction.followup.send(msg, ephemeral=True)
    else:
        await interaction.response.send_message(msg, ephemeral=True)
