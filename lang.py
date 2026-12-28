# -*- coding: utf-8 -*-
"""🌐 لغة البوت لكل سيرفر: /language. الترجمة تتم على الرسالة قبل إرسالها."""
import contextvars
import json
import os
import re

import discord
from discord import app_commands

import db

CUR = contextvars.ContextVar("lang_guild", default=None)  # للرسائل الخاصة والمتابعات

# عبارات كاملة أو طويلة (آمنة تنبدل داخل النص)
PHRASES = """إجراء من =Action by |قرار من =Decision by |📌 الحالة=📌 Status|⛔ أنت غير مخوّل لاستخدام هذه الأزرار.=⛔ You are not allowed to use these buttons.
👢 تم الطرد بواسطة =👢 Kicked by |🔓 تم استرجاع صلاحيات البوت الأصلية=🔓 The bot’s original permissions were restored|🔨 تم الحظر بواسطة =🔨 Banned by |✅ تمت الموافقة بواسطة =✅ Approved by
⚠️ العضو غير موجود في السيرفر (ربما غادر).=⚠️ The member is not in the server (they may have left).|❌ فشل التنفيذ: =❌ Action failed:
❌ ما أقدر أنفذ الإجراء. تأكد أن رتبتي أعلى من رتبة الهدف، وأن عندي صلاحية Kick/Ban.=❌ I can’t do that. Make sure my role is above the target and I have Kick/Ban.
🚨 هجوم محتمل: دخول حسابات مشبوهة بشكل جماعي=🚨 Possible raid: many suspicious accounts joining|👥 الحسابات=👥 Accounts|⏳ بانتظار القرار=⏳ Waiting for a decision
** حساب مشبوه خلال وقت قصير.=** suspicious accounts joined in a short time.|راجع القائمة قبل أي قرار جماعي.=Review the list before any group action.
⚠️ المجموعة غير موجودة أو تم التعامل معها مسبقاً.=⚠️ This group no longer exists or was already handled.|✅ تم التجاهل بواسطة =✅ Ignored by |🚨 هجوم محتمل على السيرفر!=🚨 Possible raid on the server!
⚠️ عضو جديد مشبوه=⚠️ New suspicious member|يحتاج مراجعة. هذا فحص تقديري وقد يكون العضو حقيقياً.=Needs review. This is an estimate and the member may be genuine.
👤 معلومات العضو=👤 Member info|🔍 أسباب الشك=🔍 Why it looks suspicious|📊 الفئة=📊 Category|⚠️ عضو مشبوه!=⚠️ Suspicious member!
**الاسم:**=**Name:**|**المنشن:**=**Mention:**|**تاريخ إنشاء الحساب:**=**Account created:**|**تاريخ الإنشاء:**=**Created:**
بدون صلاحيات خطيرة=No dangerous permissions|✅ ما عنده صلاحيات خطيرة=✅ No dangerous permissions|❓ ما قدرت أحدد من أضافه (تحقق من صلاحية View Audit Log)=❓ Couldn’t tell who added it (check View Audit Log)
👢 تم طرد البوت تلقائياً لأن من أضافه غير مخوّل=👢 Bot kicked automatically: added by an unauthorized person|🚨 تم إضافة بوت جديد للسيرفر=🚨 A new bot was added
يحتاج مراجعة وقرار من الإدارة.=Needs review and a decision from the staff.|🤖 معلومات البوت=🤖 Bot info|🔐 الصلاحيات=🔐 Permissions|صلاحيات: =Permissions:
🚩 **تحذير: هذا الشخص غير مخوّل بإضافة بوتات!**=🚩 **Warning: this person is not allowed to add bots!**|👤 من أضافه=👤 Added by
⚠️ حاولت أطرده تلقائياً وفشلت (ارفع رتبتي). بانتظار قرارك=⚠️ Automatic kick failed (move my role up). Waiting for your decision|⚠️ بوت جديد دخل السيرفر!=⚠️ A new bot joined!
: انحذفت رومات أو رتب بشكل مريب. وقفت الحفظ التلقائي لين تقرر.=: channels or roles were deleted suspiciously. Auto-save is paused until you decide.
⚠️ ما أقدر أقرأ سجل التدقيق. عطني صلاحية View Audit Log.=⚠️ I can’t read the audit log. Give me View Audit Log.|: رجع الحفظ التلقائي كل ساعة.=: hourly auto-save is back on.
⚠️ ما أقدر أسترجع: تأكد من صلاحية Manage Channels و Manage Roles.=⚠️ I can’t restore: check Manage Channels and Manage Roles.|♻️ خلص الاسترجاع: =♻️ Restore finished:
هذا الزر لمالك السيرفر فقط.=This button is for the server owner only.|هذا التنبيه انتهى.=This alert has ended.|هل أنت متأكد؟=Are you sure?|♻️ جاري الاسترجاع...=♻️ Restoring...
. ارفع رتبة البوت وجرب من جديد.=. Move the bot’s role up and try again.|❌ ما قدرت: =❌ Failed:
🕒 الحساب أنشئ قبل أقل من يوم=🕒 Account is less than a day old|🖼️ بدون صورة شخصية=🖼️ No avatar|🔢 الاسم فيه أرقام كثيرة=🔢 Many digits in the name
🟢 سليم=🟢 Safe|🟠 مشبوه=🟠 Suspicious|🔴 عالي الخطورة=🔴 High risk"""
PAIRS = sorted((p.split("=", 1) for line in PHRASES.split("\n") for p in line.split("|")),
               key=lambda p: -len(p[0]))
# كلمات قصيرة: تترجم فقط إذا كانت هي النص كله (عشان ما نخرب الأسماء)
WORDS = {"استرجاع": "Restore", "كل شي تمام": "All good", "طرد": "Kick", "حظر": "Ban", "سماح": "Allow",
         "نعم": "Yes", "لا": "No", "✅ تم.": "✅ Done."}
RULES = [(r"🕒 الحساب جديد \(عمره (\d+) يوم\)", r"🕒 New account (\1 days old)"),
         (r"\((\d+) نقاط\)", r"(\1 points)"), (r"دخل \*\*(\d+)", r"**\1"), (r"\.\.\. و(\d+) آخرين", r"... and \1 more"),
         (r"`\) حذف (\d+) روم/رتبة\. وش أسوي فيه؟", r"`) deleted \1 channels/roles. What should I do?"),
         (r"(Restore finished: *\d+) من (\d+)", r"\1 of \2")]

# باقي نصوص البوت من lang_en.json: الطويلة تنبدل داخل النص، والقصيرة فقط إذا كانت هي النص كله
with open(os.path.join(os.path.dirname(__file__), "lang_en.json"), encoding="utf-8") as _f:
    for _ar, _en in json.load(_f).items():
        WORDS.setdefault(_ar, _en)
        if len(_ar) >= 10:
            PAIRS.append([_ar, _en])
PAIRS.sort(key=lambda p: -len(p[0]))


def is_en(gid) -> bool:
    return bool(gid) and db.settings(gid).get("lang") == "en"


def tr(text, gid):
    if not text or not is_en(gid):
        return text
    if text.strip() in WORDS:
        return WORDS[text.strip()]
    for ar, en in PAIRS:
        text = text.replace(ar, en + " " if ar.endswith(" ") and not en.endswith(" ") else en)
    for pattern, repl in RULES:
        text = re.sub(pattern, repl, text)
    return text


def _translate(args, kw, gid):
    if not is_en(gid):
        return args, kw
    args = [tr(a, gid) if isinstance(a, str) else a for a in args]
    if kw.get("content"):
        kw["content"] = tr(kw["content"], gid)
    embeds = [e for e in [kw.get("embed"), *(kw.get("embeds") or [])] if isinstance(e, discord.Embed)]
    for e in embeds:
        e.title, e.description = tr(e.title, gid), tr(e.description, gid)
        for i, f in enumerate(e.fields):
            e.set_field_at(i, name=tr(f.name, gid), value=tr(f.value, gid), inline=f.inline)
        if e.author.name:
            e.set_author(name=tr(e.author.name, gid), url=e.author.url, icon_url=e.author.icon_url)
        if e.footer.text:
            e.set_footer(text=tr(e.footer.text, gid), icon_url=e.footer.icon_url)
    view = kw.get("view")
    for item in getattr(view, "children", []):
        button = getattr(item, "item", item)
        if getattr(button, "label", None):
            button.label = tr(button.label, gid)
    return args, kw


def _hook(cls, name, find):
    original = getattr(cls, name)

    async def wrapper(self, *args, **kw):
        gid = find(self) or CUR.get()
        if gid:
            CUR.set(gid)
        args, kw = _translate(args, kw, gid)
        return await original(self, *args, **kw)

    setattr(cls, name, wrapper)


@app_commands.command(name="language", description="Bot language / لغة البوت")
@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
@app_commands.choices(language=[app_commands.Choice(name="العربية", value="ar"),
                                app_commands.Choice(name="English", value="en")])
async def language_cmd(interaction: discord.Interaction, language: app_commands.Choice[str]):
    if not interaction.user.guild_permissions.manage_guild:
        return await interaction.response.send_message("⛔ Manage Server", ephemeral=True)
    await db.save_settings(interaction.guild_id, {"lang": language.value})
    await interaction.response.send_message(
        "✅ The bot now speaks English." if language.value == "en" else "✅ صار البوت يتكلم عربي.", ephemeral=True)


def setup(bot):
    guild_of = lambda o: getattr(getattr(o, "guild", None), "id", None)  # noqa: E731
    _hook(discord.abc.Messageable, "send", guild_of)
    _hook(discord.Message, "edit", guild_of)
    for name in ("send_message", "edit_message"):
        _hook(discord.InteractionResponse, name, lambda o: o._parent.guild_id)
    _hook(discord.Webhook, "send", lambda o: None)
    bot.tree.add_command(language_cmd)
