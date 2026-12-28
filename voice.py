# -*- coding: utf-8 -*-
"""
المحادثة الصوتية مع المساعد (تجريبية): /voice join و /voice leave و /voice status

المسار: تتكلم في الروم الصوتي ← تحويل الكلام لنص (Groq Whisper) ← المساعد (Claude + أدوات القراءة)
        ← تحويل الرد لصوت (edge-tts) ← يتشغل في الروم.

- يستمع للمخوّلين فقط (نفس صلاحيات /ask).
- الصوت يبقى في الذاكرة ويُرسل لخدمة تحويل الكلام لنص، ولا يُحفظ على الجهاز.
- كل شي بمهام خلفية داخل try/except، فلو فشل الصوت ما يتأثر البوت الأساسي.
"""

import array
import asyncio
import io
import math
import os
import re
import sys
import tempfile
import time
import wave

import discord
import httpx
from discord import app_commands

import assistant
import db
import premium
import speech

try:  # مكتبة استقبال الصوت (تدعم تشفير DAVE) — اختيارية
    from discord_voice_reception import VoiceRecvClient
    RECV_ERROR = ""
except Exception as e:  # noqa: BLE001
    VoiceRecvClient = None
    RECV_ERROR = f"{type(e).__name__}: {e}"

# ══════════ الإعدادات (من .env) ══════════
GROQ_KEY = os.getenv("GROQ_API_KEY", "").strip()
STT_MODEL = os.getenv("VOICE_STT_MODEL", "whisper-large-v3").strip()
STT_LANG = os.getenv("VOICE_STT_LANG", "ar").strip()          # ar أو en أو auto (تعرّف تلقائي على اللغة)
STT_PROMPT = os.getenv("VOICE_STT_PROMPT", "سيرفر ديسكورد، حظر، طرد، ميوت، تذكرة، بريميوم، الاسترجاع، Discord, ban, kick, timeout").strip()
TTS_VOICE = speech.AR_VOICE                                  # الصوت العربي (وصوت إنجليزي تلقائي للكلمات الإنجليزية)
SILENCE_SECONDS = float(os.getenv("VOICE_SILENCE_SECONDS", "1.4") or 1.4)   # صمت بعده نعتبر الجملة انتهت
MIN_RMS = float(os.getenv("VOICE_MIN_RMS", "250") or 250)                   # أقل مستوى صوت نقبله
IDLE_LEAVE_SECONDS = 90                                                    # يطلع لو الروم فاضي
MAX_UTTERANCE_SECONDS = 20
MIN_UTTERANCE_SECONDS = 0.6
BYTES_PER_SECOND = 48000 * 2 * 2  # 48kHz، ستيريو، 16-bit

SESSIONS = {}  # guild_id -> Session
_is_auth = None
_bot = None


# ══════════ معالجة الصوت (بدون audioop لأنه محذوف في بايثون الجديد) ══════════
def prep_audio(pcm: bytes):
    """PCM ستيريو 48k ← WAV أحادي 16k. يرجع (wav, rms, seconds)."""
    n = len(pcm) // 4 * 4
    a = array.array("h")
    a.frombytes(pcm[:n])
    if sys.byteorder == "big":
        a.byteswap()
    out = array.array("h", [sum(a[i:i + 6]) // 6 for i in range(0, len(a) - 5, 6)])
    if not out:
        return b"", 0.0, 0.0
    rms = math.sqrt(sum(x * x for x in out) / len(out))
    if sys.byteorder == "big":
        out.byteswap()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(out.tobytes())
    return buf.getvalue(), rms, n / BYTES_PER_SECOND


_CLEAN = re.compile(r"https?://\S+|[*_`#>|~\[\]()]")


def clean_for_tts(text: str) -> str:
    return speech.clean(text)


async def transcribe(wav: bytes) -> str:
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.post(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {GROQ_KEY}"},
            files={"file": ("speech.wav", wav, "audio/wav")},
            data={"model": STT_MODEL, "response_format": "json", "temperature": "0",
                  **({"language": STT_LANG} if STT_LANG and STT_LANG != "auto" else {}),
                  **({"prompt": STT_PROMPT} if STT_PROMPT else {})},
        )
    if r.status_code != 200:
        raise RuntimeError(f"STT {r.status_code}: {r.text[:150]}")
    return (r.json().get("text") or "").strip()


# ══════════ جلسة الصوت لكل سيرفر ══════════
class Session:
    """تعمل كـ AudioSink: تستقبل الإطارات وتجمعها لجمل حسب الصمت."""

    def __init__(self, guild: discord.Guild, vc, text_channel):
        self.guild, self.vc, self.text_channel = guild, vc, text_channel
        self.buffers, self.last = {}, {}
        self.queue = asyncio.Queue(maxsize=3)
        self.busy = False            # البوت يفكر أو يتكلم: نتجاهل الصوت الداخل
        self.tasks = []
        self.empty_since = None
        self.utterances = self.answers = self.errors = 0
        self.closed = False

    # --- AudioSink ---
    async def write(self, frame) -> None:
        if self.busy or frame.pcm is None or frame.concealed:
            return
        member = self.guild.get_member(frame.member_id)
        if member is None or member.bot or not _is_auth(member):
            return
        buf = self.buffers.setdefault(frame.member_id, bytearray())
        buf += frame.pcm
        self.last[frame.member_id] = time.monotonic()
        if len(buf) >= MAX_UTTERANCE_SECONDS * BYTES_PER_SECOND:
            self._flush(frame.member_id)

    async def close(self, reason: str) -> None:
        self.buffers.clear()

    # --- تجميع الجمل ---
    def _flush(self, member_id: int) -> None:
        pcm = bytes(self.buffers.pop(member_id, b""))
        self.last.pop(member_id, None)
        if len(pcm) < MIN_UTTERANCE_SECONDS * BYTES_PER_SECOND:
            return
        try:
            self.queue.put_nowait((member_id, pcm))
        except asyncio.QueueFull:
            pass  # مشغول: نتجاهل

    async def _watcher(self):
        while not self.closed:
            await asyncio.sleep(0.25)
            now = time.monotonic()
            for mid in list(self.buffers):
                if now - self.last.get(mid, now) >= SILENCE_SECONDS:
                    self._flush(mid)
            if not self.vc.is_connected():
                await leave(self.guild.id, "انقطع الاتصال بالروم الصوتي")
                return
            humans = [m for m in self.vc.channel.members if not m.bot]
            if humans:
                self.empty_since = None
            elif self.empty_since is None:
                self.empty_since = now
            elif now - self.empty_since > IDLE_LEAVE_SECONDS:
                await leave(self.guild.id, "الروم فاضي")
                return

    async def _worker(self):
        while not self.closed:
            member_id, pcm = await self.queue.get()
            self.busy = True
            try:
                await self.handle(member_id, pcm)
            except Exception as e:  # noqa: BLE001
                self.errors += 1
                print(f"⚠️ [الصوت] [{self.guild.name}] {type(e).__name__}: {e}")
            finally:
                self.buffers.clear()
                self.last.clear()
                self.busy = False

    # --- معالجة جملة وحدة ---
    async def handle(self, member_id: int, pcm: bytes) -> None:
        wav, rms, secs = await asyncio.to_thread(prep_audio, pcm)
        if not wav or rms < MIN_RMS:
            return
        self.utterances += 1
        print(f"🎙️ [الصوت] [{self.guild.name}] سمعت جملة ({secs:.1f} ث)")
        text = await transcribe(wav)
        if len(text) < 2:
            return
        if not assistant.use_quota(self.guild.id):
            await self.say("وصلنا الحد اليومي لأسئلة المساعد.")
            return
        answer = await asyncio.wait_for(assistant.run_assistant(self.guild, text, voice=True), timeout=60)
        self.answers += 1
        await self.say(answer)

    async def say(self, text: str) -> None:
        """ينطق الرد: المقاطع العربية بصوت عربي والإنجليزية بصوت إنجليزي. التوليد بالتوازي والتشغيل بالترتيب"""
        parts = speech.plan(text)
        if not parts or not self.vc.is_connected():
            return
        import edge_tts  # مكتبة اختيارية

        stamp = int(time.time() * 1000)

        async def synth(i: int, part: dict) -> str:
            path = os.path.join(tempfile.gettempdir(), f"xbot_tts_{self.guild.id}_{stamp}_{i}.mp3")
            try:
                await edge_tts.Communicate(part["text"], part["voice"], rate=speech.RATE).save(path)
            except Exception:  # noqa: BLE001  صوت غير متاح: نرجع للصوت العربي بدل ما نسكت
                if part["voice"] == TTS_VOICE:
                    raise
                await edge_tts.Communicate(part["text"], TTS_VOICE, rate=speech.RATE).save(path)
            return path

        jobs = [asyncio.create_task(synth(i, p)) for i, p in enumerate(parts)]
        paths = []
        try:
            for job in jobs:
                path = await job
                paths.append(path)
                done, loop = asyncio.Event(), asyncio.get_running_loop()
                self.vc.play(discord.FFmpegPCMAudio(path), after=lambda _e: loop.call_soon_threadsafe(done.set))
                await asyncio.wait_for(done.wait(), timeout=120)
        finally:
            for job in jobs:
                job.cancel()
            await asyncio.gather(*jobs, return_exceptions=True)
            for i in range(len(parts)):
                try:
                    os.remove(os.path.join(tempfile.gettempdir(), f"xbot_tts_{self.guild.id}_{stamp}_{i}.mp3"))
                except OSError:
                    pass

    async def greet(self):
        self.busy = True
        try:
            await self.say("هلا، أنا إكس. اسألني عن حالة السيرفر.")
        except Exception as e:  # noqa: BLE001
            self.errors += 1
            print(f"⚠️ [الصوت] فشل تشغيل التحية (تأكد من ffmpeg و edge-tts): {type(e).__name__}: {e}")
            try:
                await self.text_channel.send("⚠️ دخلت الروم بس ما قدرت أتكلم. تأكد من تثبيت `ffmpeg` و `edge-tts`.")
            except discord.HTTPException:
                pass
        finally:
            self.busy = False

    def start(self):
        self.tasks = [asyncio.create_task(self._watcher()), asyncio.create_task(self._worker()),
                      asyncio.create_task(self.greet())]


async def leave(guild_id: int, reason: str = "") -> bool:
    s = SESSIONS.pop(guild_id, None)
    if s is None:
        return False
    s.closed = True
    for t in s.tasks:
        if t is not asyncio.current_task():
            t.cancel()
    try:
        await s.vc.disconnect()
    except Exception as e:  # noqa: BLE001
        print(f"⚠️ [الصوت] خطأ عند الخروج: {e}")
    if reason:
        try:
            await s.text_channel.send(f"👋 طلعت من الروم الصوتي ({reason}).")
        except discord.HTTPException:
            pass
    return True


def _missing() -> list:
    out = []
    if VoiceRecvClient is None:
        out.append(f"مكتبة استقبال الصوت غير مثبتة ({RECV_ERROR[:80]})")
    if not GROQ_KEY:
        out.append("GROQ_API_KEY غير موجود في .env")
    try:
        import edge_tts  # noqa: F401
    except ImportError:
        out.append("مكتبة edge-tts غير مثبتة")
    if not discord.opus.is_loaded():
        for name in (os.path.join(os.environ.get("PREFIX", ""), "lib", "libopus.so"), "libopus.so.0", "opus"):
            try:
                discord.opus.load_opus(name)
                break
            except Exception:  # noqa: BLE001
                continue
        if not discord.opus.is_loaded():
            out.append("مكتبة opus غير موجودة (في ترمكس: pkg install libopus)")
    return out


# ══════════ الأوامر ══════════
voice_group = app_commands.Group(name="voice", description="محادثة صوتية مع المساعد الذكي (للإدارة)", guild_only=True)


@voice_group.command(name="join", description="يدخل الروم الصوتي ويسمعك ويرد بصوته")
@app_commands.describe(channel="الروم الصوتي اللي أدخله")
async def join_cmd(interaction: discord.Interaction, channel: discord.VoiceChannel):
    if not _is_auth(interaction.user):
        await interaction.response.send_message("⛔ هذا الأمر للإدارة المخوّلة فقط.", ephemeral=True)
        return
    if not db.premium_active(interaction.guild_id):
        await interaction.response.send_message(premium.locked_text("المحادثة الصوتية مع المساعد"), ephemeral=True)
        return
    guild = interaction.guild
    if guild.id in SESSIONS:
        await interaction.response.send_message("أنا داخل روم صوتي أصلاً. استخدم `/voice leave` أول.", ephemeral=True)
        return
    problems = _missing()
    if problems:
        await interaction.response.send_message("⚠️ ما أقدر أشغّل الصوت:\n- " + "\n- ".join(problems), ephemeral=True)
        return
    perms = channel.permissions_for(guild.me)
    if not (perms.connect and perms.speak):
        await interaction.response.send_message("⚠️ ما عندي صلاحية Connect و Speak في هذا الروم.", ephemeral=True)
        return

    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        vc = await channel.connect(cls=VoiceRecvClient, timeout=30)
    except Exception as e:  # noqa: BLE001
        print(f"⚠️ [الصوت] فشل الدخول: {type(e).__name__}: {e}")
        await interaction.followup.send("❌ ما قدرت أدخل الروم الصوتي. شوف رسائل الخطأ في ترمكس.", ephemeral=True)
        return
    session = Session(guild, vc, interaction.channel)
    try:
        vc.listen(session)
    except Exception as e:  # noqa: BLE001
        print(f"⚠️ [الصوت] فشل بدء الاستماع: {type(e).__name__}: {e}")
        await vc.disconnect()
        await interaction.followup.send("❌ دخلت بس ما قدرت أبدأ الاستماع.", ephemeral=True)
        return
    SESSIONS[guild.id] = session
    session.start()
    await interaction.followup.send(
        f"🎙️ دخلت {channel.mention}. تكلم وأنا أسمعك وأرد بصوتي.\n"
        "• أسمع المخوّلين بس، والصوت ما ينحفظ (يتحول لنص عبر خدمة خارجية ويتشال).\n"
        "• انتظر أول ما أنتهي من الرد قبل تسأل ثاني.\n"
        "• `/voice leave` عشان يطلع، و`/voice status` لو ما سمعك.",
        ephemeral=True,
    )


@voice_group.command(name="leave", description="يطلع من الروم الصوتي")
async def leave_cmd(interaction: discord.Interaction):
    if not _is_auth(interaction.user):
        await interaction.response.send_message("⛔ هذا الأمر للإدارة المخوّلة فقط.", ephemeral=True)
        return
    ok = await leave(interaction.guild_id)
    await interaction.response.send_message("👋 طلعت." if ok else "ما أنا داخل أي روم صوتي.", ephemeral=True)


@voice_group.command(name="status", description="حالة الاستماع (لتشخيص المشاكل)")
async def status_cmd(interaction: discord.Interaction):
    if not _is_auth(interaction.user):
        await interaction.response.send_message("⛔ هذا الأمر للإدارة المخوّلة فقط.", ephemeral=True)
        return
    s = SESSIONS.get(interaction.guild_id)
    if s is None:
        await interaction.response.send_message("ما أنا داخل أي روم صوتي.", ephemeral=True)
        return
    h = s.vc.receiver_health
    if h is None:
        lines = ["الاستماع غير شغال."]
    else:
        ago = f"{(discord.utils.utcnow() - h.last_frame_at).total_seconds():.0f} ث" if h.last_frame_at else "ما وصل شي"
        lines = [
            f"يستمع: {h.listening} | جاهز للالتقاط: {h.capture_ready}",
            f"إطارات مستلمة: {h.delivered_frames} | مفقودة: {h.dropped_frames}",
            f"أخطاء فك: {h.decode_errors} | أخطاء المعالجة: {h.sink_errors}",
            f"آخر إطار: {ago}",
        ]
    lines.append(f"جمل مسموعة: {s.utterances} | ردود: {s.answers} | أخطاء: {s.errors}")
    lines.append(f"مشغول الحين: {s.busy}")
    await interaction.response.send_message("\n".join(lines), ephemeral=True)


async def setup(bot, is_authorized):
    global _bot, _is_auth
    _bot, _is_auth = bot, is_authorized
    if not assistant.API_KEY:
        return  # الصوت يعتمد على المساعد
    bot.tree.add_command(voice_group)
    problems = _missing()
    if problems:
        print("ℹ️ المحادثة الصوتية: أمر /voice مسجّل لكن ناقص: " + " | ".join(problems))
    else:
        print("✅ المحادثة الصوتية جاهزة (/voice join)")
