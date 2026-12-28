# -*- coding: utf-8 -*-
"""طبقة قاعدة البيانات (SQLite): إعدادات كل سيرفر + السجل + الإحصائيات + الهجمات + الجلسات"""

import asyncio
import json
import hashlib
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone

import aiosqlite

try:
    from cryptography.fernet import Fernet, InvalidToken, MultiFernet
except ImportError:  # المكتبة غير مثبتة: يشتغل بدون تشفير
    Fernet = None

# مسار القاعدة: DB_PATH لو محدد، وإلا داخل Volume في Railway تلقائياً (RAILWAY_VOLUME_MOUNT_PATH)، وإلا جنب الكود
_VOLUME = os.getenv("RAILWAY_VOLUME_MOUNT_PATH", "").strip()
DB_PATH = (os.getenv("DB_PATH", "").strip()
           or (os.path.join(_VOLUME, "botguard.db") if _VOLUME
               else os.path.join(os.path.dirname(os.path.abspath(__file__)), "botguard.db")))
RETENTION_DAYS = 180  # البيانات الأقدم من هذي المدة تنحذف تلقائياً عند التشغيل
AUDIT_RETENTION_DAYS = int(os.getenv("AUDIT_RETENTION_DAYS", "365") or 365)  # مدة حفظ نسخة سجل التدقيق عندنا

# ══════════ تشفير التذاكر (AES + توقيع، عبر Fernet) ══════════
# المفتاح في متغير البيئة TICKET_KEY (مو في القاعدة): لو تسربت القاعدة أو النسخ الاحتياطية، التذاكر تبقى مشفّرة.
# يقبل أكثر من مفتاح مفصولين بفاصلة: الأول للتشفير، والباقي لفك القديم (لتدوير المفتاح).
_PREFIX = "enc1:"
_KEYS = [k.strip() for k in os.getenv("TICKET_KEY", "").split(",") if k.strip()]
_fernet = _primary = None
if _KEYS:
    if Fernet is None:
        print("⚠️ TICKET_KEY مضبوط لكن مكتبة cryptography غير مثبتة: التذاكر بدون تشفير!")
    else:
        try:
            _fernet = MultiFernet([Fernet(k.encode()) for k in _KEYS])
            _primary = Fernet(_KEYS[0].encode())
        except (ValueError, TypeError):
            print("⚠️ TICKET_KEY غير صالح (لازم مفتاح مولّد من لوحة المطورين): التذاكر بدون تشفير!")
            _fernet = _primary = None
ENC_COLUMNS = (("tickets", "subject"), ("tickets", "health"), ("ticket_messages", "body"),
               ("config_changes", "old"), ("config_changes", "new"))


def crypto_enabled() -> bool:
    return _fernet is not None


def generate_key() -> str:
    return Fernet.generate_key().decode() if Fernet else ""


def _enc(text):
    if _fernet is None or text is None:
        return text
    return _PREFIX + _fernet.encrypt(str(text).encode("utf-8")).decode("ascii")


def _dec(text):
    if not isinstance(text, str) or not text.startswith(_PREFIX):
        return text
    if _fernet is None:
        return "🔒 [مشفّر: مفتاح التشفير غير مضبوط]"
    try:
        return _fernet.decrypt(text[len(_PREFIX):].encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        return "🔒 [تعذر فك التشفير: المفتاح غير صحيح]"


async def crypto_migrate() -> int:
    """يشفّر أي بيانات قديمة غير مشفّرة، ولو فيه أكثر من مفتاح يحدّث القديم للمفتاح الأول"""
    if _fernet is None:
        return 0
    n = 0
    for table, col in ENC_COLUMNS:
        async with _db.execute(f"SELECT id, {col} FROM {table}") as cur:
            rows = await cur.fetchall()
        for r in rows:
            v = r[1]
            if v is None:
                continue
            if not v.startswith(_PREFIX):
                new = _enc(v)
            elif len(_KEYS) > 1:
                token = v[len(_PREFIX):].encode("ascii")
                try:
                    _primary.decrypt(token)
                    continue  # مشفّر أصلاً بالمفتاح الأول
                except InvalidToken:
                    pass
                try:
                    new = _PREFIX + _fernet.rotate(token).decode("ascii")
                except InvalidToken:
                    continue
            else:
                continue
            await _db.execute(f"UPDATE {table} SET {col}=? WHERE id=?", (new, r[0]))
            n += 1
    await _db.commit()
    return n


# الإعدادات الافتراضية لأي سيرفر جديد
DEFAULTS = {
    "log_channel_id": 0,
    "admin_role_ids": [],
    "admin_user_ids": [],
    "trusted_bot_ids": [],
    "command_channel_ids": [],
    "fake_check_enabled": True,
    "new_account_days": 7,
    "suspicion_threshold": 2,
    "high_score": 4,
    "ping_for_suspicious": False,
    "auto_quarantine": True,
    "adder_action": "alert",          # alert | kick_bot
    "raid_count": 5,
    "raid_window_seconds": 180,
    "raid_cooldown_seconds": 600,
    # جدول نقاط الحسابات المشبوهة (يحدده صاحب السيرفر)
    "score_age1": 3,       # حساب أقل من يوم
    "score_new": 2,        # حساب أقل من new_account_days
    "score_noavatar": 1,   # بدون صورة
    "score_digits": 1,     # اسم فيه أرقام كثيرة
    # مكافحة السبام (مجانية)
    "spam_enabled": False,
    "spam_msgs": 4,
    "spam_seconds": 2,
    "spam_mute_minutes": 10,
    "spam_warn_first": True,
    "spam_delete": True,
    # مراقبة الرتب الإدارية (بريميوم)
    "rolewatch_enabled": False,
    "rolewatch_role_ids": [],
    "ping_role_ids": [],
    "lang": "ar",
    "rolewatch_ping": True,
    "iron_dome_captcha": True,        # تحقق بصورة أرقام قبل الطرد
    "iron_dome_wait": 10,             # مهلة الإجابة (دقائق) وهو مكتوم
    "iron_dome_mode": "off",          # off | dry (تجريبي) | on
    "iron_dome_min_days": 7,
    "iron_dome_whitelist": [],
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS guild_settings (
    guild_id INTEGER PRIMARY KEY,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS joins (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    name TEXT,
    score INTEGER,
    level TEXT,
    ts REAL NOT NULL,
    status TEXT
);
CREATE INDEX IF NOT EXISTS ix_joins_g ON joins(guild_id, ts);
CREATE INDEX IF NOT EXISTS ix_joins_u ON joins(guild_id, user_id);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    ts REAL NOT NULL,
    type TEXT NOT NULL,
    target_id INTEGER DEFAULT 0,
    target_name TEXT DEFAULT '',
    actor_id INTEGER DEFAULT 0,
    actor_name TEXT DEFAULT '',
    level TEXT DEFAULT '',
    score INTEGER DEFAULT 0,
    details TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_events_g ON events(guild_id, ts);
CREATE TABLE IF NOT EXISTS raid_groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    ids TEXT NOT NULL,
    channel_id INTEGER,
    message_id INTEGER DEFAULT 0,
    closed INTEGER DEFAULT 0,
    ts REAL
);
CREATE TABLE IF NOT EXISTS quarantine (
    bot_id INTEGER,
    guild_id INTEGER,
    roles TEXT,
    PRIMARY KEY (bot_id, guild_id)
);
CREATE TABLE IF NOT EXISTS sessions (
    sid TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    expires REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_events (
    entry_id INTEGER PRIMARY KEY,
    guild_id INTEGER NOT NULL,
    ts REAL NOT NULL,
    action TEXT NOT NULL,
    category TEXT NOT NULL,
    actor_id INTEGER DEFAULT 0,
    actor_name TEXT DEFAULT '',
    target_id INTEGER DEFAULT 0,
    target_name TEXT DEFAULT '',
    details TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_audit_g ON audit_events(guild_id, ts);
CREATE TABLE IF NOT EXISTS audit_cursor (
    guild_id INTEGER PRIMARY KEY,
    last_id INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS developers (
    user_id INTEGER PRIMARY KEY,
    name TEXT DEFAULT '',
    added_by INTEGER DEFAULT 0,
    ts REAL
);
CREATE TABLE IF NOT EXISTS tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    guild_name TEXT DEFAULT '',
    opener_id INTEGER NOT NULL,
    opener_name TEXT DEFAULT '',
    category TEXT DEFAULT 'other',
    subject TEXT NOT NULL,
    status TEXT DEFAULT 'open',            -- open | claimed | solved | closed
    assignee_id INTEGER DEFAULT 0,
    assignee_name TEXT DEFAULT '',
    created REAL NOT NULL,
    updated REAL NOT NULL,
    closed_ts REAL DEFAULT 0,
    health TEXT DEFAULT '[]',
    grant_status TEXT DEFAULT 'none',      -- none | requested | active | revoked | expired
    grant_expires REAL DEFAULT 0,          -- 0 = لين تنتهي التذكرة
    grant_by INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_tickets_g ON tickets(guild_id, status);
CREATE INDEX IF NOT EXISTS ix_tickets_s ON tickets(status, updated);
CREATE TABLE IF NOT EXISTS premium (
    guild_id INTEGER PRIMARY KEY,
    expires REAL NOT NULL,
    granted_by INTEGER DEFAULT 0,
    granted_name TEXT DEFAULT '',
    note TEXT DEFAULT '',
    created REAL,
    updated REAL
);
CREATE TABLE IF NOT EXISTS iron_pending (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    code TEXT NOT NULL,
    attempts INTEGER DEFAULT 0,
    created REAL NOT NULL,
    expires REAL NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS security_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    actor_id INTEGER DEFAULT 0,
    actor_name TEXT DEFAULT '',
    action TEXT NOT NULL,
    detail TEXT DEFAULT '',
    ip TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_sl_ts ON security_log(ts);
CREATE TABLE IF NOT EXISTS ticket_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id INTEGER NOT NULL,
    dev_id INTEGER NOT NULL,
    action TEXT NOT NULL,                  -- claim | solve | release
    ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_tl_dev ON ticket_log(dev_id, action);
CREATE TABLE IF NOT EXISTS ticket_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id INTEGER NOT NULL,
    ts REAL NOT NULL,
    author_id INTEGER DEFAULT 0,
    author_name TEXT DEFAULT '',
    role TEXT NOT NULL,                    -- owner | staff | dev | system
    body TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_tm_t ON ticket_messages(ticket_id, id);
CREATE TABLE IF NOT EXISTS config_changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    ts REAL NOT NULL,
    actor_id INTEGER DEFAULT 0,
    actor_name TEXT DEFAULT '',
    ticket_id INTEGER DEFAULT 0,
    via TEXT DEFAULT '',                   -- manager | dev
    field TEXT NOT NULL,
    old TEXT DEFAULT '',
    new TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_cc_g ON config_changes(guild_id, ts);
CREATE TABLE IF NOT EXISTS daily_summaries (
    guild_id INTEGER NOT NULL,
    day TEXT NOT NULL,
    data TEXT NOT NULL,
    PRIMARY KEY (guild_id, day)
);
"""

_db = None
_dirty = False                # فيه تغييرات جديدة تستاهل نسخة احتياطية
_premium: dict = {}           # guild_id -> وقت انتهاء البريميوم (كاش)
_dev_ids = set()            # المطورين المضافين من لوحة المطورين (كاش)
_stored = {}                 # guild_id -> الإعدادات المحفوظة (كاش في الذاكرة)
_raid_lock = asyncio.Lock()


def parse_ids(text: str) -> list:
    """يستخرج الآيديات من نص فيه منشن أو أرقام (بدون تكرار)"""
    seen, out = set(), []
    for x in re.findall(r"\d{15,20}", text or ""):
        if x not in seen:
            seen.add(x)
            out.append(int(x))
    return out


async def init():
    global _db
    folder = os.path.dirname(DB_PATH)
    if folder:
        os.makedirs(folder, exist_ok=True)  # لو المجلد (مثل /data) غير موجود ننشئه بدل ما ينهار البوت
    _db = await aiosqlite.connect(DB_PATH)
    _db.row_factory = aiosqlite.Row
    await _db.execute("PRAGMA journal_mode=WAL")
    await _db.executescript(SCHEMA)
    if _fernet is not None:
        moved = await crypto_migrate()
        print(f"🔐 تشفير التذاكر مفعّل" + (f" (تم تشفير/تحديث {moved} سجل)" if moved else ""))
    else:
        print("⚠️ تشفير التذاكر غير مفعّل: ولّد مفتاح من لوحة المطورين > المطورين وحطه في TICKET_KEY")
    cutoff = time.time() - RETENTION_DAYS * 86400
    await _db.execute("DELETE FROM events WHERE ts < ?", (cutoff,))
    await _db.execute("DELETE FROM joins WHERE ts < ?", (cutoff,))
    await _db.execute("DELETE FROM raid_groups WHERE ts < ?", (cutoff,))
    await _db.execute("DELETE FROM sessions WHERE expires < ?", (time.time(),))
    await _db.execute("DELETE FROM audit_events WHERE ts < ?", (time.time() - AUDIT_RETENTION_DAYS * 86400,))
    await _db.commit()
    await load_cache()
    if not await meta_get("first_boot"):
        await meta_set("first_boot", str(time.time()))


async def load_cache():
    _premium.clear()
    async with _db.execute("SELECT guild_id, expires FROM premium") as cur:
        _premium.update({r[0]: r[1] async for r in cur})
    async with _db.execute("SELECT user_id FROM developers") as cur:
        _dev_ids.update([r[0] async for r in cur])
    async with _db.execute("SELECT guild_id, data FROM guild_settings") as cur:
        async for row in cur:
            try:
                _stored[row["guild_id"]] = json.loads(row["data"])
            except json.JSONDecodeError:
                pass


async def meta_get(key: str, default: str = "") -> str:
    async with _db.execute("SELECT value FROM meta WHERE key=?", (key,)) as cur:
        r = await cur.fetchone()
    return r[0] if r else default


async def meta_set(key: str, value: str):
    await _db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))
    await _db.commit()


def mark_dirty():
    global _dirty
    _dirty = True


def take_dirty() -> bool:
    global _dirty
    d, _dirty = _dirty, False
    return d


def looks_fresh() -> bool:
    """قاعدة جديدة/فاضية: ما فيها إعدادات سيرفرات ولا مطورين (يعني ما فيها شي يستاهل النسخ، وممكن تنسترجع)"""
    return not _stored and not _dev_ids


def storage_info() -> dict:
    """هل القاعدة على تخزين دائم؟ على Railway لازم تكون داخل Volume، وإلا تنمسح مع كل نشر"""
    on_railway = any(os.getenv(k) for k in ("RAILWAY_ENVIRONMENT", "RAILWAY_PROJECT_ID", "RAILWAY_SERVICE_ID"))
    path = os.path.abspath(DB_PATH)
    in_volume = bool(_VOLUME) and path.startswith(os.path.abspath(_VOLUME) + os.sep)
    return {"path": DB_PATH, "size": os.path.getsize(DB_PATH) if os.path.exists(DB_PATH) else 0,
            "on_railway": on_railway, "volume": _VOLUME, "in_volume": in_volume,
            "persistent": in_volume or not on_railway, "guilds": len(_stored), "devs": len(_dev_ids)}


# ══════════ النسخ الاحتياطي والاسترجاع ══════════
BACKUP_CORE = ("guild_settings", "developers", "premium")
BACKUP_TICKETS = ("tickets", "ticket_messages", "ticket_log", "config_changes")


async def export_tables(with_tickets: bool) -> dict:
    out = {}
    for table in BACKUP_CORE + (BACKUP_TICKETS if with_tickets else ()):
        async with _db.execute(f"SELECT * FROM {table}") as cur:  # أسماء ثابتة من القائمة فوق
            cols = [d[0] for d in cur.description]
            out[table] = {"cols": cols, "rows": [list(r) for r in await cur.fetchall()]}
    return out


async def import_tables(tables: dict) -> dict:
    """يرجّع بيانات من نسخة احتياطية. جداول وأعمدة معروفة فقط، ولا يستبدل شي موجود (OR IGNORE)"""
    counts = {}
    for table, blob in (tables or {}).items():
        if table not in BACKUP_CORE + BACKUP_TICKETS or not isinstance(blob, dict):
            continue
        async with _db.execute(f"PRAGMA table_info({table})") as cur:
            real = {r[1] for r in await cur.fetchall()}
        cols = [c for c in blob.get("cols", []) if c in real]
        idx = [i for i, c in enumerate(blob.get("cols", [])) if c in real]
        if not cols:
            continue
        sql = f"INSERT OR IGNORE INTO {table} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})"
        n = 0
        for row in blob.get("rows", [])[:200000]:
            try:
                await _db.execute(sql, [row[i] for i in idx])
                n += 1
            except (aiosqlite.Error, IndexError):
                continue
        counts[table] = n
    await _db.commit()
    await load_cache()
    return counts


async def close():
    if _db is not None:
        await _db.close()


# ══════════ الإعدادات ══════════
def settings(guild_id: int) -> dict:
    """إعدادات السيرفر (الافتراضي + المحفوظ). دالة عادية لأنها من الكاش."""
    return {**DEFAULTS, **_stored.get(guild_id, {})}


async def save_settings(guild_id: int, patch: dict):
    stored = _stored.setdefault(guild_id, {})
    stored.update(patch)
    await _db.execute(
        "INSERT OR REPLACE INTO guild_settings (guild_id, data) VALUES (?, ?)",
        (guild_id, json.dumps(stored, ensure_ascii=False)),
    )
    await _db.commit()
    mark_dirty()


# ══════════ السجل (الأحداث) ══════════
async def add_events(rows: list):
    if not rows:
        return
    now = time.time()
    await _db.executemany(
        "INSERT INTO events (guild_id, ts, type, target_id, target_name, actor_id, actor_name, level, score, details) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        [
            (
                r["guild_id"], r.get("ts", now), r["type"], r.get("target_id", 0), r.get("target_name", ""),
                r.get("actor_id", 0), r.get("actor_name", ""), r.get("level", ""), r.get("score", 0),
                r.get("details", ""),
            )
            for r in rows
        ],
    )
    await _db.commit()


async def add_event(guild_id: int, type: str, **kw):
    await add_events([{"guild_id": guild_id, "type": type, **kw}])


async def list_events(guild_id: int, type_filter: str = "", limit: int = 30, offset: int = 0):
    where, params = "guild_id = ?", [guild_id]
    if type_filter:
        where += " AND type = ?"
        params.append(type_filter)
    async with _db.execute(f"SELECT COUNT(*) FROM events WHERE {where}", params) as cur:
        total = (await cur.fetchone())[0]
    async with _db.execute(
        f"SELECT * FROM events WHERE {where} ORDER BY ts DESC, id DESC LIMIT ? OFFSET ?",
        params + [limit, offset],
    ) as cur:
        rows = [dict(r) async for r in cur]
    return rows, total


# ══════════ سجل الدخول ══════════
async def record_join(guild_id: int, user_id: int, name: str, score: int, level: str):
    await _db.execute(
        "INSERT INTO joins (guild_id, user_id, name, score, level, ts) VALUES (?,?,?,?,?,?)",
        (guild_id, user_id, name, score, level, time.time()),
    )
    await _db.commit()


def _chunks(items, n=500):
    for i in range(0, len(items), n):
        yield items[i:i + n]


async def mark_status(guild_id: int, ids, status: str) -> set:
    """يعلّم الأعضاء (سماح/طرد/حظر) عشان ما يظهرون في القوائم الجماعية. يرجع اللي انعلّموا فعلاً."""
    ids = list(ids)
    marked = set()
    for part in _chunks(ids):
        q = ",".join("?" * len(part))
        async with _db.execute(
            f"SELECT DISTINCT user_id FROM joins WHERE guild_id=? AND status IS NULL AND user_id IN ({q})",
            (guild_id, *part),
        ) as cur:
            marked |= {r[0] async for r in cur}
        await _db.execute(
            f"UPDATE joins SET status=? WHERE guild_id=? AND status IS NULL AND user_id IN ({q})",
            (status, guild_id, *part),
        )
    await _db.commit()
    return marked


async def pending_ids(guild_id: int, level: str, since: float) -> list:
    async with _db.execute(
        "SELECT user_id FROM joins WHERE guild_id=? AND level=? AND ts>=? AND status IS NULL "
        "GROUP BY user_id ORDER BY MIN(ts)",
        (guild_id, level, since),
    ) as cur:
        return [r[0] async for r in cur]


async def join_names(guild_id: int, ids) -> dict:
    out = {}
    for part in _chunks(list(ids)):
        q = ",".join("?" * len(part))
        async with _db.execute(
            f"SELECT user_id, name FROM joins WHERE guild_id=? AND user_id IN ({q}) ORDER BY ts",
            (guild_id, *part),
        ) as cur:
            async for r in cur:
                out[r["user_id"]] = r["name"] or ""
    return out


async def joins_since(guild_id: int, since: float) -> list:
    async with _db.execute(
        "SELECT user_id, name, score, level FROM joins WHERE guild_id=? AND ts>=? ORDER BY ts",
        (guild_id, since),
    ) as cur:
        return [dict(r) async for r in cur]


# ══════════ الإحصائيات ══════════
async def stats(guild_id: int, since: float) -> dict:
    levels = {"low": 0, "medium": 0, "high": 0}
    async with _db.execute(
        "SELECT level, COUNT(*) c FROM joins WHERE guild_id=? AND ts>=? GROUP BY level", (guild_id, since)
    ) as cur:
        async for r in cur:
            if r["level"] in levels:
                levels[r["level"]] = r["c"]

    async with _db.execute(
        "SELECT COUNT(DISTINCT user_id) FROM joins WHERE guild_id=? AND ts>=? "
        "AND level IN ('medium','high') AND status IS NULL",
        (guild_id, since),
    ) as cur:
        pending = (await cur.fetchone())[0]

    by_type = {}
    async with _db.execute(
        "SELECT type, COUNT(*) c FROM events WHERE guild_id=? AND ts>=? GROUP BY type", (guild_id, since)
    ) as cur:
        async for r in cur:
            by_type[r["type"]] = r["c"]

    mods = []
    async with _db.execute(
        "SELECT actor_id, MAX(actor_name) actor_name, COUNT(*) c, "
        "SUM(type='kick') k, SUM(type='ban') b, SUM(type='approve') a "
        "FROM events WHERE guild_id=? AND ts>=? AND type IN ('kick','ban','approve') AND actor_id != 0 "
        "GROUP BY actor_id ORDER BY c DESC LIMIT 5",
        (guild_id, since),
    ) as cur:
        async for r in cur:
            mods.append(dict(r))

    return {
        "joins_total": sum(levels.values()),
        "levels": levels,
        "pending": pending,
        "bots": by_type.get("bot_join", 0) + by_type.get("bot_trusted", 0),
        "bots_trusted": by_type.get("bot_trusted", 0),
        "kicked": by_type.get("kick", 0),
        "banned": by_type.get("ban", 0),
        "approved": by_type.get("approve", 0),
        "raids": by_type.get("raid", 0),
        "top_mods": mods,
    }


async def timeseries(guild_id: int, days: int) -> dict:
    now = datetime.now(timezone.utc)
    keys = [(now - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(days - 1, -1, -1)]
    since = datetime.strptime(keys[0], "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()
    data = {k: {"joins": 0, "suspicious": 0, "bots": 0, "removed": 0} for k in keys}

    async with _db.execute(
        "SELECT date(ts,'unixepoch') d, level, COUNT(*) c FROM joins "
        "WHERE guild_id=? AND ts>=? GROUP BY d, level",
        (guild_id, since),
    ) as cur:
        async for r in cur:
            if r["d"] in data:
                data[r["d"]]["joins"] += r["c"]
                if r["level"] in ("medium", "high"):
                    data[r["d"]]["suspicious"] += r["c"]

    async with _db.execute(
        "SELECT date(ts,'unixepoch') d, type, COUNT(*) c FROM events "
        "WHERE guild_id=? AND ts>=? AND type IN ('bot_join','bot_trusted','kick','ban') GROUP BY d, type",
        (guild_id, since),
    ) as cur:
        async for r in cur:
            if r["d"] in data:
                key = "bots" if r["type"].startswith("bot_") else "removed"
                data[r["d"]][key] += r["c"]

    return {
        "labels": [k[5:] for k in keys],
        "joins": [data[k]["joins"] for k in keys],
        "suspicious": [data[k]["suspicious"] for k in keys],
        "bots": [data[k]["bots"] for k in keys],
        "removed": [data[k]["removed"] for k in keys],
    }


# ══════════ مجموعات الهجوم ══════════
def _raid_row(r) -> dict:
    return {
        "id": r["id"], "guild_id": r["guild_id"], "ids": json.loads(r["ids"]),
        "channel_id": r["channel_id"], "message_id": r["message_id"], "closed": bool(r["closed"]),
    }


async def raid_create(guild_id: int, ids: list, channel_id: int) -> int:
    cur = await _db.execute(
        "INSERT INTO raid_groups (guild_id, ids, channel_id, ts) VALUES (?,?,?,?)",
        (guild_id, json.dumps(ids), channel_id, time.time()),
    )
    await _db.commit()
    return cur.lastrowid


async def raid_set_message(raid_id: int, message_id: int):
    await _db.execute("UPDATE raid_groups SET message_id=? WHERE id=?", (message_id, raid_id))
    await _db.commit()


async def raid_get(raid_id: int):
    async with _db.execute("SELECT * FROM raid_groups WHERE id=?", (raid_id,)) as cur:
        r = await cur.fetchone()
    return _raid_row(r) if r else None


async def raid_claim(raid_id: int, guild_id: int):
    """يقفل المجموعة بشكل ذرّي: يرجعها لأول من يضغط فقط، وغيره يرجع له None"""
    cur = await _db.execute(
        "UPDATE raid_groups SET closed=1 WHERE id=? AND guild_id=? AND closed=0", (raid_id, guild_id)
    )
    await _db.commit()
    if cur.rowcount != 1:
        return None
    return await raid_get(raid_id)


async def raid_add_id(raid_id: int, uid: int):
    async with _raid_lock:
        g = await raid_get(raid_id)
        if not g or g["closed"]:
            return None
        if uid not in g["ids"]:
            g["ids"].append(uid)
            await _db.execute("UPDATE raid_groups SET ids=? WHERE id=?", (json.dumps(g["ids"]), raid_id))
            await _db.commit()
        return g


# ══════════ الحجر ══════════
async def q_save(bot_id: int, guild_id: int, roles: dict):
    await _db.execute(
        "INSERT OR REPLACE INTO quarantine (bot_id, guild_id, roles) VALUES (?,?,?)",
        (bot_id, guild_id, json.dumps(roles)),
    )
    await _db.commit()


async def q_pop(bot_id: int, guild_id: int):
    async with _db.execute(
        "SELECT roles FROM quarantine WHERE bot_id=? AND guild_id=?", (bot_id, guild_id)
    ) as cur:
        r = await cur.fetchone()
    if not r:
        return None
    await _db.execute("DELETE FROM quarantine WHERE bot_id=? AND guild_id=?", (bot_id, guild_id))
    await _db.commit()
    return json.loads(r["roles"])


# ══════════ جلسات الموقع ══════════
def _sid_hash(sid: str) -> str:
    """نخزّن بصمة المعرّف فقط، فلو تسربت القاعدة ما يقدر أحد يستخدم الجلسات"""
    return hashlib.sha256(sid.encode("utf-8")).hexdigest()


async def session_create(data: dict, ttl: int) -> str:
    sid = secrets.token_urlsafe(32)
    await _db.execute(
        "INSERT INTO sessions (sid, data, expires) VALUES (?,?,?)",
        (_sid_hash(sid), json.dumps(data, ensure_ascii=False), time.time() + ttl),
    )
    await _db.commit()
    return sid


async def session_get(sid: str):
    if not sid or len(sid) > 200:
        return None
    async with _db.execute("SELECT data, expires FROM sessions WHERE sid=?", (_sid_hash(sid),)) as cur:
        r = await cur.fetchone()
    if not r:
        return None
    if r["expires"] < time.time():
        await session_delete(sid)
        return None
    return json.loads(r["data"])


async def session_delete(sid: str):
    await _db.execute("DELETE FROM sessions WHERE sid=?", (_sid_hash(sid),))
    await _db.commit()


async def seclog_add(actor_id: int, actor_name: str, action: str, detail: str = "", ip: str = ""):
    await _db.execute(
        "INSERT INTO security_log (ts, actor_id, actor_name, action, detail, ip) VALUES (?,?,?,?,?,?)",
        (time.time(), actor_id, str(actor_name)[:80], action, str(detail)[:300], str(ip)[:64]),
    )
    await _db.execute("DELETE FROM security_log WHERE ts < ?", (time.time() - 90 * 86400,))
    await _db.commit()


async def seclog_list(limit: int = 40) -> list:
    async with _db.execute("SELECT * FROM security_log ORDER BY id DESC LIMIT ?", (limit,)) as cur:
        return [dict(r) async for r in cur]


# ══════════ مساعد الذكاء: نسخة سجل التدقيق + الملخصات اليومية ══════════
async def audit_cursor(guild_id: int) -> int:
    async with _db.execute("SELECT last_id FROM audit_cursor WHERE guild_id=?", (guild_id,)) as cur:
        r = await cur.fetchone()
    return r["last_id"] if r else 0


async def audit_set_cursor(guild_id: int, last_id: int):
    await _db.execute("INSERT OR REPLACE INTO audit_cursor (guild_id, last_id) VALUES (?,?)", (guild_id, last_id))
    await _db.commit()


async def add_audit(rows: list):
    if not rows:
        return
    await _db.executemany(
        "INSERT OR IGNORE INTO audit_events "
        "(entry_id, guild_id, ts, action, category, actor_id, actor_name, target_id, target_name, details) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        [
            (r["entry_id"], r["guild_id"], r["ts"], r["action"], r["category"], r.get("actor_id", 0),
             r.get("actor_name", ""), r.get("target_id", 0), r.get("target_name", ""), r.get("details", ""))
            for r in rows
        ],
    )
    await _db.commit()


async def audit_list(guild_id: int, since: float, category: str = "", limit: int = 40) -> list:
    where, params = "guild_id=? AND ts>=?", [guild_id, since]
    if category:
        where += " AND category=?"
        params.append(category)
    async with _db.execute(
        f"SELECT ts, action, category, actor_id, actor_name, target_id, target_name, details "
        f"FROM audit_events WHERE {where} ORDER BY ts DESC LIMIT ?",
        params + [limit],
    ) as cur:
        return [dict(r) async for r in cur]


async def audit_bounds(guild_id: int) -> dict:
    async with _db.execute(
        "SELECT MIN(ts) a, COUNT(*) c FROM audit_events WHERE guild_id=?", (guild_id,)
    ) as cur:
        r = await cur.fetchone()
    return {"first_ts": r["a"], "count": r["c"]}


async def events_since(guild_id: int, since: float, types: list = None, limit: int = 40) -> list:
    where, params = "guild_id=? AND ts>=?", [guild_id, since]
    if types:
        where += " AND type IN (%s)" % ",".join("?" * len(types))
        params += list(types)
    async with _db.execute(
        f"SELECT ts, type, target_id, target_name, actor_id, actor_name, level, score, details "
        f"FROM events WHERE {where} ORDER BY ts DESC, id DESC LIMIT ?",
        params + [limit],
    ) as cur:
        return [dict(r) async for r in cur]


async def joins_detail(guild_id: int, since: float, levels: list, limit: int = 40) -> list:
    q = ",".join("?" * len(levels))
    async with _db.execute(
        f"SELECT ts, user_id, name, score, level, status FROM joins "
        f"WHERE guild_id=? AND ts>=? AND level IN ({q}) ORDER BY ts DESC LIMIT ?",
        (guild_id, since, *levels, limit),
    ) as cur:
        return [dict(r) async for r in cur]


async def first_data_ts(guild_id: int):
    best = None
    for table in ("joins", "events", "audit_events"):
        async with _db.execute(f"SELECT MIN(ts) FROM {table} WHERE guild_id=?", (guild_id,)) as cur:
            v = (await cur.fetchone())[0]
        if v is not None and (best is None or v < best):
            best = v
    return best


async def range_data(guild_id: int, start: float, end: float) -> dict:
    """بيانات فترة محددة (لبناء الملخص اليومي)"""
    out = {"joins": {"low": 0, "medium": 0, "high": 0}, "events": {}, "audit_by_category": {}, "audit_by_action": {}}
    async with _db.execute(
        "SELECT level, COUNT(*) c FROM joins WHERE guild_id=? AND ts>=? AND ts<? GROUP BY level",
        (guild_id, start, end),
    ) as cur:
        async for r in cur:
            if r["level"] in out["joins"]:
                out["joins"][r["level"]] = r["c"]
    async with _db.execute(
        "SELECT type, COUNT(*) c FROM events WHERE guild_id=? AND ts>=? AND ts<? GROUP BY type",
        (guild_id, start, end),
    ) as cur:
        async for r in cur:
            out["events"][r["type"]] = r["c"]
    async with _db.execute(
        "SELECT category, action, COUNT(*) c FROM audit_events WHERE guild_id=? AND ts>=? AND ts<? "
        "GROUP BY category, action",
        (guild_id, start, end),
    ) as cur:
        async for r in cur:
            out["audit_by_category"][r["category"]] = out["audit_by_category"].get(r["category"], 0) + r["c"]
            out["audit_by_action"][r["action"]] = r["c"]

    async with _db.execute(
        "SELECT ts, type, target_name, actor_name, level, details FROM events "
        "WHERE guild_id=? AND ts>=? AND ts<? AND type IN ('bot_join','bot_trusted','kick','ban','raid') "
        "ORDER BY ts LIMIT 25",
        (guild_id, start, end),
    ) as cur:
        out["notable_events"] = [dict(r) async for r in cur]
    async with _db.execute(
        "SELECT ts, action, actor_name, target_name, details FROM audit_events "
        "WHERE guild_id=? AND ts>=? AND ts<? AND category IN ('bots','integrations','webhooks','roles','server') "
        "ORDER BY ts LIMIT 25",
        (guild_id, start, end),
    ) as cur:
        out["notable_audit"] = [dict(r) async for r in cur]
    async with _db.execute(
        "SELECT MAX(actor_name) actor_name, COUNT(*) c FROM audit_events "
        "WHERE guild_id=? AND ts>=? AND ts<? AND actor_id != 0 GROUP BY actor_id ORDER BY c DESC LIMIT 5",
        (guild_id, start, end),
    ) as cur:
        out["top_audit_actors"] = [dict(r) async for r in cur]
    return out


async def summary_exists(guild_id: int, day: str) -> bool:
    async with _db.execute("SELECT 1 FROM daily_summaries WHERE guild_id=? AND day=?", (guild_id, day)) as cur:
        return await cur.fetchone() is not None


async def summary_save(guild_id: int, day: str, data: dict):
    await _db.execute(
        "INSERT OR REPLACE INTO daily_summaries (guild_id, day, data) VALUES (?,?,?)",
        (guild_id, day, json.dumps(data, ensure_ascii=False)),
    )
    await _db.commit()


async def summaries_list(guild_id: int, days: int) -> list:
    async with _db.execute(
        "SELECT day, data FROM daily_summaries WHERE guild_id=? ORDER BY day DESC LIMIT ?", (guild_id, days)
    ) as cur:
        return [{"day": r["day"], "data": json.loads(r["data"])} async for r in cur]


# ══════════ المطورون + نظام التذاكر (طلب المساعدة) ══════════
OPEN_STATUSES = ("open", "claimed", "solved")
_TICKET_COLS = {"status", "assignee_id", "assignee_name", "closed_ts", "grant_status", "grant_expires", "grant_by", "subject"}


def dev_ids() -> set:
    return set(_dev_ids)


async def dev_list() -> list:
    async with _db.execute("SELECT * FROM developers ORDER BY ts") as cur:
        return [dict(r) async for r in cur]


async def dev_add(user_id: int, name: str, added_by: int):
    await _db.execute(
        "INSERT OR REPLACE INTO developers (user_id, name, added_by, ts) VALUES (?,?,?,?)",
        (user_id, name, added_by, time.time()),
    )
    await _db.commit()
    _dev_ids.add(user_id)
    mark_dirty()


async def dev_remove(user_id: int):
    await _db.execute("DELETE FROM developers WHERE user_id=?", (user_id,))
    await _db.commit()
    _dev_ids.discard(user_id)
    mark_dirty()


def _ticket_row(r) -> dict:
    d = dict(r)
    d["subject"] = _dec(d.get("subject"))
    try:
        d["health"] = json.loads(_dec(d.get("health")) or "[]")
    except json.JSONDecodeError:
        d["health"] = []
    return d


async def ticket_create(guild_id: int, guild_name: str, opener_id: int, opener_name: str,
                        category: str, subject: str, health: list) -> int:
    now = time.time()
    cur = await _db.execute(
        "INSERT INTO tickets (guild_id, guild_name, opener_id, opener_name, category, subject, created, updated, health) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (guild_id, guild_name, opener_id, opener_name, category, _enc(subject), now, now,
         _enc(json.dumps(health, ensure_ascii=False))),
    )
    await _db.commit()
    mark_dirty()
    return cur.lastrowid


async def ticket_get(tid: int):
    async with _db.execute("SELECT * FROM tickets WHERE id=?", (tid,)) as cur:
        r = await cur.fetchone()
    return _ticket_row(r) if r else None


async def tickets_list(guild_id: int = 0, statuses=None, assignee_id: int = 0, limit: int = 100) -> list:
    where, params = ["1=1"], []
    if guild_id:
        where.append("guild_id=?")
        params.append(guild_id)
    if statuses:
        where.append("status IN (%s)" % ",".join("?" * len(statuses)))
        params += list(statuses)
    if assignee_id:
        where.append("assignee_id=?")
        params.append(assignee_id)
    async with _db.execute(
        f"SELECT * FROM tickets WHERE {' AND '.join(where)} ORDER BY updated DESC LIMIT ?", params + [limit]
    ) as cur:
        return [_ticket_row(r) async for r in cur]


async def ticket_count_open(guild_id: int) -> int:
    async with _db.execute(
        "SELECT COUNT(*) FROM tickets WHERE guild_id=? AND status IN ('open','claimed','solved')", (guild_id,)
    ) as cur:
        return (await cur.fetchone())[0]


async def ticket_update(tid: int, **fields):
    fields = {k: v for k, v in fields.items() if k in _TICKET_COLS}
    if "subject" in fields:
        fields["subject"] = _enc(fields["subject"])
    fields["updated"] = time.time()
    sets = ", ".join(f"{k}=?" for k in fields)
    await _db.execute(f"UPDATE tickets SET {sets} WHERE id=?", list(fields.values()) + [tid])
    await _db.commit()


async def ticket_claim(tid: int, dev_id: int, dev_name: str) -> bool:
    """استلام ذرّي: أول مطور يضغط فقط ياخذ التذكرة"""
    cur = await _db.execute(
        "UPDATE tickets SET status='claimed', assignee_id=?, assignee_name=?, updated=? "
        "WHERE id=? AND status='open' AND assignee_id=0",
        (dev_id, dev_name, time.time(), tid),
    )
    await _db.commit()
    return cur.rowcount == 1


async def msg_add(tid: int, author_id: int, author_name: str, role: str, body: str) -> int:
    now = time.time()
    cur = await _db.execute(
        "INSERT INTO ticket_messages (ticket_id, ts, author_id, author_name, role, body) VALUES (?,?,?,?,?,?)",
        (tid, now, author_id, author_name, role, _enc(body)),
    )
    await _db.execute("UPDATE tickets SET updated=? WHERE id=?", (now, tid))
    await _db.commit()
    return cur.lastrowid


async def msgs_list(tid: int, after: int = 0, limit: int = 300) -> list:
    async with _db.execute(
        "SELECT * FROM ticket_messages WHERE ticket_id=? AND id>? ORDER BY id LIMIT ?", (tid, after, limit)
    ) as cur:
        return [{**dict(r), "body": _dec(r["body"])} async for r in cur]


async def msg_count(tid: int) -> int:
    async with _db.execute("SELECT COUNT(*) FROM ticket_messages WHERE ticket_id=?", (tid,)) as cur:
        return (await cur.fetchone())[0]


async def active_grant(guild_id: int, dev_id: int):
    """إذن التعديل الساري: المطور هو المستلم، والمالك وافق، والمدة ما انتهت، والتذكرة مو مغلقة"""
    async with _db.execute(
        "SELECT * FROM tickets WHERE guild_id=? AND assignee_id=? AND grant_status='active' "
        "AND status IN ('open','claimed','solved') AND (grant_expires=0 OR grant_expires>?) "
        "ORDER BY updated DESC LIMIT 1",
        (guild_id, dev_id, time.time()),
    ) as cur:
        r = await cur.fetchone()
    return _ticket_row(r) if r else None


async def change_add(rows: list):
    if not rows:
        return
    now = time.time()
    await _db.executemany(
        "INSERT INTO config_changes (guild_id, ts, actor_id, actor_name, ticket_id, via, field, old, new) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        [(r["guild_id"], now, r.get("actor_id", 0), r.get("actor_name", ""), r.get("ticket_id", 0),
          r.get("via", ""), r["field"], _enc(r.get("old", "")), _enc(r.get("new", ""))) for r in rows],
    )
    await _db.commit()


async def changes_list(guild_id: int, limit: int = 10, ticket_id: int = 0) -> list:
    where, params = "guild_id=?", [guild_id]
    if ticket_id:
        where += " AND ticket_id=?"
        params.append(ticket_id)
    async with _db.execute(
        f"SELECT * FROM config_changes WHERE {where} ORDER BY id DESC LIMIT ?", params + [limit]
    ) as cur:
        return [{**dict(r), "old": _dec(r["old"]), "new": _dec(r["new"])} async for r in cur]


async def dev_log_add(ticket_id: int, dev_id: int, action: str):
    await _db.execute("INSERT INTO ticket_log (ticket_id, dev_id, action, ts) VALUES (?,?,?,?)",
                      (ticket_id, dev_id, action, time.time()))
    await _db.commit()


async def dev_stats() -> dict:
    """إحصائيات كل مطور: كم استلم، كم رد، كم حل، كم تخلى، كم تذكرة بيده الحين"""
    out = {}

    def row(uid):
        return out.setdefault(uid, {"claimed": 0, "solved": 0, "released": 0, "replies": 0, "active": 0, "last": 0.0})

    async with _db.execute("SELECT dev_id, action, COUNT(*), MAX(ts) FROM ticket_log GROUP BY dev_id, action") as cur:
        async for uid, action, n, last in cur:
            r = row(uid)
            r[{"claim": "claimed", "solve": "solved", "release": "released"}.get(action, "claimed")] += n
            r["last"] = max(r["last"], last or 0)
    async with _db.execute(
        "SELECT author_id, COUNT(*), MAX(ts) FROM ticket_messages WHERE role='dev' GROUP BY author_id"
    ) as cur:
        async for uid, n, last in cur:
            r = row(uid)
            r["replies"] = n
            r["last"] = max(r["last"], last or 0)
    async with _db.execute(
        "SELECT assignee_id, COUNT(*) FROM tickets WHERE status='claimed' AND assignee_id>0 GROUP BY assignee_id"
    ) as cur:
        async for uid, n in cur:
            row(uid)["active"] = n
    return out


async def ticket_totals() -> dict:
    async with _db.execute("SELECT status, COUNT(*) FROM tickets GROUP BY status") as cur:
        return {k: n async for k, n in cur}


# ══════════ البريميوم (اشتراك لكل سيرفر) ══════════
def premium_active(guild_id: int) -> bool:
    """القفل تلقائي: نقارن وقت الانتهاء بالوقت الحالي عند كل استخدام (ما نحتاج مهمة خلفية)"""
    return _premium.get(guild_id, 0) > time.time()


def premium_expires(guild_id: int) -> float:
    return _premium.get(guild_id, 0.0)


def premium_info(guild_id: int) -> dict:
    exp = _premium.get(guild_id, 0.0)
    left = exp - time.time()
    return {"active": left > 0, "expires": exp, "days": max(0, int(-(-left // 86400))) if left > 0 else 0}


async def premium_add(guild_id: int, days: int, by_id: int, by_name: str, note: str = "") -> float:
    """يضيف مدة: لو عنده اشتراك ساري تنضاف بعد انتهائه، وإلا تبدأ من الحين"""
    now = time.time()
    expires = max(now, _premium.get(guild_id, 0.0)) + days * 86400
    await _db.execute(
        "INSERT INTO premium (guild_id, expires, granted_by, granted_name, note, created, updated) VALUES (?,?,?,?,?,?,?) "
        "ON CONFLICT(guild_id) DO UPDATE SET expires=excluded.expires, granted_by=excluded.granted_by, "
        "granted_name=excluded.granted_name, updated=excluded.updated, "
        "note=CASE WHEN excluded.note != '' THEN excluded.note ELSE premium.note END",
        (guild_id, expires, by_id, str(by_name)[:80], str(note)[:100], now, now),
    )
    await _db.commit()
    _premium[guild_id] = expires
    mark_dirty()
    return expires


async def premium_cancel(guild_id: int):
    """يوقف الاشتراك فوراً (الإعدادات تبقى محفوظة وترجع لو جدّد)"""
    now = time.time()
    await _db.execute("UPDATE premium SET expires=?, updated=? WHERE guild_id=?", (now, now, guild_id))
    await _db.commit()
    if guild_id in _premium:
        _premium[guild_id] = now
    mark_dirty()


async def premium_list() -> list:
    async with _db.execute("SELECT * FROM premium ORDER BY expires DESC") as cur:
        return [dict(r) async for r in cur]


async def premium_get(guild_id: int):
    async with _db.execute("SELECT * FROM premium WHERE guild_id=?", (guild_id,)) as cur:
        r = await cur.fetchone()
    return dict(r) if r else None


async def guild_overview(guild_id: int, since: float) -> dict:
    """أرقام سريعة لسيرفر واحد لصفحة المطورين: نشاط الفترة وآخر حدث وعدد التذاكر"""
    out = {}
    async with _db.execute("SELECT COUNT(*) FROM joins WHERE guild_id=? AND ts>=?", (guild_id, since)) as cur:
        out["joins"] = (await cur.fetchone())[0]
    async with _db.execute(
        "SELECT COUNT(*) FROM joins WHERE guild_id=? AND ts>=? AND level IN ('medium','high')", (guild_id, since)
    ) as cur:
        out["suspicious"] = (await cur.fetchone())[0]
    for key, types in (("kicks", ("kick", "irondome")), ("bans", ("ban",)), ("spam", ("spam_mute", "spam_warn"))):
        async with _db.execute(
            f"SELECT COUNT(*) FROM events WHERE guild_id=? AND ts>=? AND type IN ({','.join('?' * len(types))})",
            (guild_id, since, *types),
        ) as cur:
            out[key] = (await cur.fetchone())[0]
    async with _db.execute("SELECT MAX(ts) FROM events WHERE guild_id=?", (guild_id,)) as cur:
        out["last_event"] = (await cur.fetchone())[0] or 0
    async with _db.execute(
        "SELECT COUNT(*), SUM(status IN ('open','claimed','solved')) FROM tickets WHERE guild_id=?", (guild_id,)
    ) as cur:
        r = await cur.fetchone()
        out["tickets_total"], out["tickets_open"] = r[0] or 0, r[1] or 0
    return out


# ══════════ تحديات القبة الحديدية (تحقق قبل الطرد) ══════════
async def iron_add(guild_id: int, user_id: int, code: str, wait_seconds: float):
    now = time.time()
    await _db.execute(
        "INSERT OR REPLACE INTO iron_pending (guild_id, user_id, code, attempts, created, expires) VALUES (?,?,?,?,?,?)",
        (guild_id, user_id, code, 0, now, now + wait_seconds),
    )
    await _db.commit()


async def iron_for_user(user_id: int) -> list:
    async with _db.execute("SELECT * FROM iron_pending WHERE user_id=? ORDER BY created", (user_id,)) as cur:
        return [dict(r) async for r in cur]


async def iron_bump(guild_id: int, user_id: int) -> int:
    await _db.execute("UPDATE iron_pending SET attempts=attempts+1 WHERE guild_id=? AND user_id=?", (guild_id, user_id))
    await _db.commit()
    async with _db.execute("SELECT attempts FROM iron_pending WHERE guild_id=? AND user_id=?", (guild_id, user_id)) as cur:
        r = await cur.fetchone()
    return r[0] if r else 0


async def iron_delete(guild_id: int, user_id: int):
    await _db.execute("DELETE FROM iron_pending WHERE guild_id=? AND user_id=?", (guild_id, user_id))
    await _db.commit()


async def iron_expired(now: float = 0) -> list:
    async with _db.execute("SELECT * FROM iron_pending WHERE expires<=?", (now or time.time(),)) as cur:
        return [dict(r) async for r in cur]
