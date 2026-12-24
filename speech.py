# -*- coding: utf-8 -*-
"""
🔊 نطق مفهوم للمساعد الصوتي:
- عربي واضح بصوت عربي، وأي كلمة أو جملة إنجليزية تنقرأ بصوت إنجليزي (بدل ما يخرّبها الصوت العربي).
- تنظيف النص (روابط، منشن، إيموجي، رموز) قبل النطق، وتقطيع الجمل الطويلة عند علامات الترقيم.
- اختيار تلقائي لصوت إنجليزي بنفس الجنس (ذكر/أنثى) للصوت العربي المختار.
- سرعة أبطأ شوي (افتراضياً -6%) لأنها أوضح بالعربي.

الإعدادات من .env:
  VOICE_TTS_VOICE      الصوت العربي (الافتراضي ar-SA-HamedNeural). الأوضح عادةً: ar-SA-HamedNeural أو ar-SA-ZariyahNeural
  VOICE_TTS_VOICE_EN   الصوت الإنجليزي (اختياري، وإلا يُختار تلقائياً)
  VOICE_TTS_RATE       السرعة مثل -6% أو +0% أو -12%
"""
import os
import re

AR_VOICE = os.getenv("VOICE_TTS_VOICE", "ar-SA-HamedNeural").strip() or "ar-SA-HamedNeural"
EN_VOICE_ENV = os.getenv("VOICE_TTS_VOICE_EN", "").strip()
_rate = os.getenv("VOICE_TTS_RATE", "-6%").strip()
RATE = _rate if re.fullmatch(r"[+-]\d{1,2}%", _rate) else "+0%"
MAX_CHARS = 700

_FEMALE = {"zariyah", "salma", "sana", "fatima", "noura", "amal", "laila", "aysha", "layla", "amany", "rana",
           "maryam", "iman", "mouna", "reem", "amina"}


def pick_en_voice(ar_voice: str = "") -> str:
    """صوت إنجليزي بنفس جنس الصوت العربي (إلا لو حددته في VOICE_TTS_VOICE_EN)"""
    if EN_VOICE_ENV:
        return EN_VOICE_ENV
    name = (ar_voice or AR_VOICE).split("-")[-1].replace("Neural", "").lower()
    return "en-US-AriaNeural" if name in _FEMALE else "en-US-GuyNeural"


# كلمات عربية متكررة في سياق البوت ينطقها الصوت أوضح بالتشكيل
PRONUNCIATIONS = {
    "أدمن": "أَدْمِن", "ميوت": "مِيُوت", "بريميوم": "بْرِيمْيُوم", "تكت": "تِكِت", "تيكت": "تِكِت",
}
# يمسك الكلمة حتى لو ملتصقة ببادئة (ال، بال، لل، وال، ف...)
_PRON = re.compile(r"(?<!\w)((?:لل|[وفبلك]?(?:ال)?))(" + "|".join(map(re.escape, sorted(PRONUNCIATIONS, key=len, reverse=True))) + r")(?!\w)")

_URL = re.compile(r"https?://\S+")
_MENTION = re.compile(r"<(?:@[!&]?|#)\d+>|<a?:\w+:\d+>")
_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200d]")
_MD = re.compile(r"[*_`#>|~\[\]{}()\\^=]+")
_EN_WORD = r"[A-Za-z0-9]+(?:['’\-_.][A-Za-z0-9]+)*"
_EN = re.compile(rf"[A-Za-z][A-Za-z0-9]*(?:['’\-_.][A-Za-z0-9]+)*(?:[ \t]+{_EN_WORD})*")
_HAS_WORD = re.compile(r"[A-Za-z0-9\u0600-\u06FF]")


def clean(text: str, limit: int = MAX_CHARS) -> str:
    t = _URL.sub(" ", text or "")
    t = _MENTION.sub(" ", t)
    t = _EMOJI.sub(" ", t)
    t = _MD.sub(" ", t)
    t = t.replace("/", " ")
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) > limit:
        cut = t[:limit]
        m = max(cut.rfind(c) for c in ".!?؟،،:;")
        t = cut[: m + 1] if m > limit * 0.5 else cut[: cut.rfind(" ")] if " " in cut else cut
    return t.strip()


def segments(text: str) -> list:
    """يقسم النص إلى مقاطع [(lang, text)] حسب الكتابة: ar للعربي، en للإنجليزي"""
    out, pos = [], 0

    def add(lang: str, part: str):
        part = part.strip()
        lead = re.match(r"^[^\w]+", part)  # علامة ترقيم في بداية الجزء تلصق بالمقطع اللي قبله
        if lead and out:
            out[-1][1] += lead.group(0).strip()
            part = part[lead.end():].strip()
        if not part:
            return
        if not _HAS_WORD.search(part):  # علامات ترقيم فقط: نلصقها بالمقطع اللي قبلها عشان توقفة النطق
            if out:
                out[-1][1] += part
            return
        if out and out[-1][0] == lang:
            out[-1][1] += " " + part
        else:
            out.append([lang, part])

    for m in _EN.finditer(text):
        add("ar", text[pos:m.start()])
        add("en", m.group(0))
        pos = m.end()
    add("ar", text[pos:])
    return [(lang, t) for lang, t in out]


def plan(text: str, ar_voice: str = "", en_voice: str = "") -> list:
    """خطة النطق: قائمة {lang, voice, text}. لو ما فيه حرف عربي نقرأ الكل بصوت إنجليزي"""
    ar_voice = ar_voice or AR_VOICE
    en_voice = en_voice or pick_en_voice(ar_voice)
    chunks = segments(clean(text))
    if not any("\u0600" <= c <= "\u06FF" for c in "".join(t for _, t in chunks)):
        chunks = [("en", " ".join(t for _, t in chunks))] if chunks else []
    res = []
    for lang, t in chunks:
        if lang == "ar":
            t = _PRON.sub(lambda m: m.group(1) + PRONUNCIATIONS[m.group(2)], t)
        res.append({"lang": lang, "voice": ar_voice if lang == "ar" else en_voice, "text": t})
    return res
