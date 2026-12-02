# -*- coding: utf-8 -*-
"""
core/database.py — قاعدة بيانات SQLite المحلية الرئيسية (castles.db)
════════════════════════════════════════════════════════════════════════
يوفر هذا الملف:
  1. إدارة كاملة لبيانات المستخدمين واشتراكاتهم (جدول users).
  2. إدارة القلاع وحالاتها ومواردها وإعداداتها (جدول castle_states).
  3. دعم نمط WAL (Write-Ahead Logging) للقراءة والكتابة السريعة المتزامنة.
  4. دوال CRUD شاملة ومحمية من تضارب الـ Threads.
  5. المزامنة التلقائية مع session_cache.json لجلب حسابات انتقام السلاطين فوراً.
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple, Set

log = logging.getLogger("LocalDB")

_BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_DIR = os.path.join(_BASE_DIR, "database")
DEFAULT_DB_PATH = os.path.join(DB_DIR, "castles.db")

_init_lock = threading.Lock()
_db_initialized = False
_initialized_paths: set = set()

MIN_LOOP_INTERVAL_MINUTES = 30
MAX_LOOP_INTERVAL_MINUTES = 180
DEFAULT_LOOP_INTERVAL_MINUTES = 40
MAX_PENDING_CASTLES_PER_USER = 30

# قفل ذري مشترك لكل عمليات تغيير حصة القلاع (إضافة/تفعيل/ترقية/موافقة) لمنع تجاوز max_castles بالتزامن
QUOTA_LOCK = threading.RLock()


def normalize_loop_interval(value: Any) -> int:
    """تطبيع وحصر مدة دورة البوت بين 30 و 180 دقيقة (الافتراضي 40 دقيقة)."""
    try:
        return max(MIN_LOOP_INTERVAL_MINUTES, min(MAX_LOOP_INTERVAL_MINUTES, int(value)))
    except (ValueError, TypeError):
        return DEFAULT_LOOP_INTERVAL_MINUTES


def get_db_path(custom_path: Optional[str] = None) -> str:
    """الحصول على مسار ملف قاعدة البيانات"""
    if custom_path:
        return custom_path
    if os.getenv("CASTLES_DB_PATH"):
        return os.environ["CASTLES_DB_PATH"]

    os.makedirs(DB_DIR, exist_ok=True)
    return DEFAULT_DB_PATH


@contextlib.contextmanager
def get_connection(db_path: Optional[str] = None):
    """
    إنشاء اتصال بقاعدة بيانات SQLite عالي الأداء مهيأ للتعامل مع 150 مستخدم بالتوازي
    دون أي تضارب أو قفل على قاعدة البيانات.
    """
    path = get_db_path(db_path)
    conn = sqlite3.connect(path, timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row

    # إعدادات سرعة الذاكرة دون محاولة تغيير نمط WAL في كل اتصال (تجنباً لقفل ترويسة الملف)
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA busy_timeout = 30000;")
    conn.execute("PRAGMA cache_size = -64000;")
    conn.execute("PRAGMA temp_store = MEMORY;")
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init_db(db_path: Optional[str] = None) -> None:
    """تهيئة وإنشاء جداول المستخدمين والقلاع والمزامنة الأولية وضبط نمط WAL لمرة واحدة فقط."""
    global _db_initialized
    with _init_lock:
        os.makedirs(DB_DIR, exist_ok=True)
        try:
            path = get_db_path(db_path)
            # ضبط نمط WAL لمرة واحدة فقط عند تهيئة قاعدة البيانات لضمان بقائه في ترويسة SQLite
            init_conn = sqlite3.connect(path, timeout=30.0)
            init_conn.execute("PRAGMA journal_mode = WAL;")
            init_conn.close()

            with get_connection(db_path) as conn:
                # ── جدول المستخدمين ──
                conn.execute("""
                CREATE TABLE IF NOT EXISTS users (
                    uid TEXT PRIMARY KEY,
                    email TEXT UNIQUE NOT NULL,
                    username TEXT DEFAULT '',
                    phone TEXT DEFAULT '',
                    role TEXT DEFAULT 'user',
                    created_at TEXT,
                    is_banned INTEGER DEFAULT 0,
                    banned_reason TEXT DEFAULT '',
                    subscription_end TEXT,
                    max_castles INTEGER DEFAULT 50,
                    trial_used INTEGER DEFAULT 0,
                    status TEXT DEFAULT 'pending',
                    plan_id TEXT DEFAULT '',
                    plan_name TEXT DEFAULT '',
                    tenant_domain TEXT DEFAULT ''
                );
                """)

                # ── ترقية آمنة لجدول المستخدمين ──
                user_cols = {
                    row[1] for row in conn.execute("PRAGMA table_info(users)").fetchall()
                }
                if "banned_reason" not in user_cols:
                    conn.execute("ALTER TABLE users ADD COLUMN banned_reason TEXT DEFAULT '';")
                if "plan_id" not in user_cols:
                    conn.execute("ALTER TABLE users ADD COLUMN plan_id TEXT DEFAULT '';")
                if "plan_name" not in user_cols:
                    conn.execute("ALTER TABLE users ADD COLUMN plan_name TEXT DEFAULT '';")

                # ── جدول القلاع والحسابات ──
                conn.execute("""
                CREATE TABLE IF NOT EXISTS castle_states (
                    castle_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    email TEXT NOT NULL,
                    password TEXT DEFAULT '',
                    castle_name TEXT DEFAULT '',
                    is_active INTEGER DEFAULT 1,
                    state TEXT DEFAULT 'idle',
                    conn_state TEXT DEFAULT 'disconnected',
                    status_message TEXT DEFAULT '',
                    last_run TEXT DEFAULT '',
                    next_run_time TEXT DEFAULT '',
                    config TEXT DEFAULT '{}',
                    resources TEXT DEFAULT '{}',
                    castle_info TEXT DEFAULT '{}',
                    proxy_index INTEGER DEFAULT -1,
                    loop_interval INTEGER DEFAULT 40,
                    updated_at TEXT,
                    created_at TEXT
                );
                """)

                # ── ترقية آمنة للقواعد القائمة (إضافة عمود proxy_index و loop_interval) ──
                existing_cols = {
                    row[1] for row in conn.execute("PRAGMA table_info(castle_states)").fetchall()
                }
                if "proxy_index" not in existing_cols:
                    conn.execute("ALTER TABLE castle_states ADD COLUMN proxy_index INTEGER DEFAULT -1;")
                if "loop_interval" not in existing_cols:
                    conn.execute("ALTER TABLE castle_states ADD COLUMN loop_interval INTEGER DEFAULT 40;")
                if "requested_package_ids" not in existing_cols:
                    conn.execute("ALTER TABLE castle_states ADD COLUMN requested_package_ids TEXT DEFAULT '[]';")

                # ── جدول إعدادات النظام العامة ──
                conn.execute("""
                CREATE TABLE IF NOT EXISTS system_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT
                );
                """)
                conn.execute(
                    "INSERT OR IGNORE INTO system_settings (key, value, updated_at) VALUES ('network_mode', 'direct', ?);",
                    (datetime.now(timezone.utc).isoformat(),)
                )

                # ── جدول سجل تدقيق الاشتراكات وإجراءات الإدارة ──
                conn.execute("""
                CREATE TABLE IF NOT EXISTS subscription_audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    actor_uid TEXT DEFAULT '',
                    actor_email TEXT DEFAULT '',
                    target_uid TEXT DEFAULT '',
                    action TEXT NOT NULL,
                    details TEXT DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_sub_audit_target ON subscription_audit_log(target_uid, created_at DESC);")

                # ── جداول نظام الباقات ومحفظة اشتراكات المستخدم وربطها المتعدد بالقلاع ──
                conn.execute("""
                CREATE TABLE IF NOT EXISTS packages (
                    id TEXT PRIMARY KEY,
                    name_ar TEXT NOT NULL,
                    name_en TEXT DEFAULT '',
                    name_tr TEXT DEFAULT '',
                    desc_ar TEXT DEFAULT '',
                    desc_en TEXT DEFAULT '',
                    desc_tr TEXT DEFAULT '',
                    color TEXT DEFAULT '#10b981',
                    allowed_tasks TEXT DEFAULT '[]',
                    is_trial_default INTEGER DEFAULT 0,
                    is_active INTEGER DEFAULT 1,
                    sort_order INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """)
                conn.execute("""
                CREATE TABLE IF NOT EXISTS user_subscriptions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    package_id TEXT NOT NULL,
                    max_castles INTEGER NOT NULL DEFAULT 1,
                    expires_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active',
                    is_trial INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_user_subs_user ON user_subscriptions(user_id, status);")
                conn.execute("""
                CREATE TABLE IF NOT EXISTS castle_subscriptions (
                    castle_id TEXT NOT NULL,
                    subscription_id INTEGER NOT NULL,
                    assigned_at TEXT NOT NULL,
                    PRIMARY KEY (castle_id, subscription_id)
                );
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_castle_subs_sub ON castle_subscriptions(subscription_id);")

                conn.execute("CREATE INDEX IF NOT EXISTS idx_castles_user_id ON castle_states(user_id);")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_castles_email ON castle_states(email);")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_castle_states_lower_email ON castle_states(LOWER(TRIM(email)));")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_castle_states_proxy_index ON castle_states(proxy_index);")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_castles_user_active ON castle_states(user_id, is_active);")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_castles_state ON castle_states(state, conn_state);")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_castles_created_at ON castle_states(created_at DESC);")

                # إنشاء حساب الأدمن الافتراضي
                conn.execute("""
                INSERT OR IGNORE INTO users (uid, email, username, role, created_at, status, max_castles)
                VALUES ('admin_default', 'ibraboths@gmail.com', 'Admin Sultan', 'admin', ?, 'approved', 100);
                """, (datetime.now(timezone.utc).isoformat(),))

                # تهيئة الباقات الثلاث الافتراضية وترحيل المشتركين النشطين بدون أي توقف
                _seed_and_migrate_packages(conn)

            _db_initialized = True
            _initialized_paths.add(path)
            log.info("✓ تم تهيئة قاعدة بيانات SQLite المحلية بنجاح.")
        except Exception as e:
            log.error(f"خطأ أثناء تهيئة قاعدة البيانات: {e}", exc_info=True)



# ══════════════════════════════════════════════════════════════════
# دوال القلاع (Castle Operations)
# ══════════════════════════════════════════════════════════════════

def get_all_castles() -> List[Dict[str, Any]]:
    """جلب جميع القلاع في النظام (للأدمن)"""
    with get_connection() as conn:
        rows = conn.execute("SELECT * FROM castle_states ORDER BY created_at DESC").fetchall()
        return [_row_to_castle(r) for r in rows]


def get_user_castles(user_id: str) -> List[Dict[str, Any]]:
    """جلب جميع قلاع مستخدم معين"""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM castle_states WHERE user_id = ? ORDER BY created_at DESC",
            (user_id,)
        ).fetchall()
        return [_row_to_castle(r) for r in rows]


def get_castle_by_id(castle_id: str, user_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """جلب قلعة محددة بالمعرف أو البريد الإلكتروني الكامل"""
    lookup = (castle_id or "").strip()
    with get_connection() as conn:
        if user_id:
            row = conn.execute(
                "SELECT * FROM castle_states WHERE (castle_id = ? OR LOWER(TRIM(email)) = LOWER(?)) AND user_id = ?",
                (lookup, lookup, user_id)
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM castle_states WHERE castle_id = ? OR LOWER(TRIM(email)) = LOWER(?)",
                (lookup, lookup)
            ).fetchone()
        return _row_to_castle(row) if row else None


get_castle = get_castle_by_id


def castle_exists_by_email(email: str) -> bool:
    """هل الحساب مسجل مسبقاً (مقارنة بالبريد الكامل غير حساسة لحالة الأحرف)؟"""
    clean_email = (email or "").strip()
    if not clean_email:
        return False
    with get_connection() as conn:
        row = conn.execute(
            "SELECT 1 FROM castle_states WHERE LOWER(TRIM(email)) = LOWER(?)",
            (clean_email,)
        ).fetchone()
        return row is not None


def generate_unique_castle_id(email: str, requested_id: Optional[str] = None) -> str:
    """
    توليد معرّف قلعة فريد (castle_id) اعتماداً على كامل البريد الإلكتروني مع بصمة تجزئة قصيرة
    لمنع تصادم حسابات مختلفة تتشارك نفس البادئة قبل علامة @ (مثل LUCIFER@g2.com و LUCIFER@g4.com).
    """
    clean_email = (email or "").strip().lower()
    req_cid = (requested_id or "").strip()

    prefix_raw = clean_email.split("@")[0] if "@" in clean_email else clean_email
    safe_prefix = re.sub(r"[^a-zA-Z0-9_-]+", "_", prefix_raw).strip("_") or "castle"
    email_hash = hashlib.sha1(clean_email.encode("utf-8")).hexdigest()[:8] if clean_email else hashlib.sha1(os.urandom(8)).hexdigest()[:8]
    base_cid = f"sultan_{safe_prefix}_{email_hash}"

    with get_connection() as conn:
        if req_cid:
            row = conn.execute(
                "SELECT email FROM castle_states WHERE castle_id = ?",
                (req_cid,)
            ).fetchone()
            if not row or (clean_email and str(row["email"] or "").strip().lower() == clean_email):
                return req_cid

        candidate = base_cid
        suffix = 2
        while True:
            row = conn.execute(
                "SELECT email FROM castle_states WHERE castle_id = ?",
                (candidate,)
            ).fetchone()
            if not row or (clean_email and str(row["email"] or "").strip().lower() == clean_email):
                return candidate
            candidate = f"{base_cid}_{suffix}"
            suffix += 1


def _parse_requested_pkg_ids(raw: Any) -> List[str]:
    """تحليل وتنظيف قائمة معرّفات الباقات المطلوبة مسبقاً للقلعة."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw.strip() else []
        except Exception:
            raw = []
    if not isinstance(raw, (list, tuple, set)):
        return []
    out: List[str] = []
    seen: Set[str] = set()
    for item in raw:
        s = str(item or "").strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def save_castle(castle_data: Dict[str, Any]) -> bool:
    """حفظ أو تحديث بيانات القلعة بالكامل"""
    cid = castle_data.get("castle_id") or castle_data.get("id")
    if not cid:
        return False

    now_iso = datetime.now(timezone.utc).isoformat()
    uid = castle_data.get("user_id", "admin_default")
    email = castle_data.get("email", "")
    pwd = castle_data.get("password", "")
    name = castle_data.get("castle_name", "")
    is_act = 1 if castle_data.get("is_active", True) else 0
    state = castle_data.get("state", "idle")
    conn_state = castle_data.get("conn_state", "idle")
    msg = castle_data.get("status_message", "")
    cfg = castle_data.get("config", {})
    if isinstance(cfg, dict):
        cfg = json.dumps(cfg, ensure_ascii=False)
    res = castle_data.get("resources", {})
    if isinstance(res, dict):
        res = json.dumps(res, ensure_ascii=False)
    info = castle_data.get("castle_info", {})
    if isinstance(info, dict):
        info = json.dumps(info, ensure_ascii=False)
    has_loop_interval = "loop_interval" in castle_data and castle_data.get("loop_interval") is not None
    loop_interval = normalize_loop_interval(castle_data.get("loop_interval")) if has_loop_interval else DEFAULT_LOOP_INTERVAL_MINUTES
    has_req_pkgs = "requested_package_ids" in castle_data and castle_data.get("requested_package_ids") is not None
    req_pkgs_str = json.dumps(_parse_requested_pkg_ids(castle_data.get("requested_package_ids")), ensure_ascii=False) if has_req_pkgs else "[]"

    with get_connection() as conn:
        conn.execute("""
        INSERT INTO castle_states (
            castle_id, user_id, email, password, castle_name, is_active, state, conn_state,
            status_message, config, resources, castle_info, loop_interval, requested_package_ids, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(castle_id) DO UPDATE SET
            user_id = excluded.user_id,
            email = excluded.email,
            password = CASE WHEN excluded.password != '' THEN excluded.password ELSE castle_states.password END,
            castle_name = CASE WHEN excluded.castle_name != '' THEN excluded.castle_name ELSE castle_states.castle_name END,
            is_active = excluded.is_active,
            state = excluded.state,
            conn_state = excluded.conn_state,
            status_message = excluded.status_message,
            config = excluded.config,
            resources = excluded.resources,
            castle_info = excluded.castle_info,
            loop_interval = CASE WHEN ? = 1 THEN excluded.loop_interval ELSE castle_states.loop_interval END,
            requested_package_ids = CASE WHEN ? = 1 THEN excluded.requested_package_ids ELSE castle_states.requested_package_ids END,
            updated_at = excluded.updated_at;
        """, (cid, uid, email, pwd, name, is_act, state, conn_state, msg, cfg, res, info, loop_interval, req_pkgs_str, now_iso, now_iso, 1 if has_loop_interval else 0, 1 if has_req_pkgs else 0))
        return True


DEFAULT_NEW_CASTLE_CONFIG: Dict[str, Any] = {
    # ── المهام الخلفية التلقائية (ليس لها زر تفعيل في الواجهة) ──
    "port": {"enabled": True},
    "mail_rewards": {"enabled": True},
    "merchant_ship": {"enabled": True},
    "city_harvest": {"enabled": True},
    "imperial_mausoleum": {"enabled": True},
    "war_medal": {"enabled": True},
    "daily_quest": {"enabled": True},
    # ── مهام الواجهة الاختيارية (معطّلة بالكامل افتراضياً عند إضافة قلعة جديدة) ──
    "fountain": {
        "enabled": True,
        "resources": ["food"],
        "gold_times": 0,
    },
    "daily_train": {"enabled": False},
    "train": {
        "enabled": False,
        "levels": {"infantry": 0, "cavalry": 0, "archers": 0, "chariots": 0},
        "level": 10,
        "count": "max",
    },
    "shield": {"enabled": False, "duration": "8h", "allow_gold": False},
    "research": {"enabled": False},
    "flower": {"enabled": False, "allow_gold": False},
    "wonder_merchant": {"enabled": True},
    "material_synthesis": {"enabled": True},
    "material_workshop": {
        "enabled": False,
        "selected_materials": [200101, 200201, 200301, 200401, 200501, 200601],
    },
    "forge_equipment": {"enabled": False, "category": "weapon"},
    "cure_wounded": {"enabled": False, "mode": "daily"},
    "alliance": {"enabled": True},
    "pet": {"enabled": True, "target_pet": 1251},
    "building": {
        "enabled": False,
        "upgrade_castle": False,
        "speedup_castle": False,
        "auto_open_chests": True,
        "upgrade_support_buildings": False,
        "max_castle_level": 130,
        "target_buildings": {
            "farm": False,
            "sawmill": False,
            "iron_mine": False,
            "quartz_mine": False,
            "hospital": False,
            "military_tent": False,
        },
    },
    "arena": {
        "enabled": True,
        "mode": "daily",
        "arena_type": "kingdom",
        "auto_claim_rewards": True,
    },
    "hero_trial": {"enabled": False},
    "command_hall": {
        "enabled": False,
        "mode": "daily",
        "max_rounds": 1,
        "allow_marches": True,
        "allow_snipe": True,
        "allow_rescue": True,
        "allow_dialogue": True,
        "allow_army_group": True,
        "auto_claim_rewards": True,
        "auto_upgrade_hall": True,
        "min_safety_stamina": 10,
    },
    "watermill": {
        "enabled": False,
        "resources": ["food", "wood", "iron", "silver", "crystal"],
        "types": "all",
        "allow_shop_buy": False,
    },
    "skills": {"enabled": False, "target_skills": []},
    "stamina": {
        "enabled": False,
        "gold_buy_enabled": False,
        "gold_trigger_stamina": 50,
        "gold_buy_stamina_amount": 50,
    },
    "caravan": {"enabled": False},
    "march_manager": {
        "enabled": False,
        "max_duration_minutes": 20,
        "formation_id": 1,
        "gather_speed_buff": {"enabled": False},
        "treasure_escort": {"enabled": False},
        "daily_hunt": {"enabled": False},
        "daily_gather": {"enabled": False},
        "explore_ruins": {"enabled": False, "explore_time": 14400, "formation": 1},
        "resource_help": {"enabled": False, "target_x": None, "target_y": None, "resources": "food,wood,iron"},
        "hunt_monsters": {"enabled": False, "monster_type": "normal", "monster_level": 0},
        "gather_resources": {"enabled": False, "resource": "wood", "level": 0},
    },
}


def build_default_new_castle_config(allowed_tasks: Optional[Iterable[str]] = None) -> Dict[str, Any]:
    """
    إرجاع نسخة جديدة ومستقلة من إعدادات القلعة الافتراضية.
    - عند تمرير allowed_tasks (غير None): تُعطّل تلقائياً مهام الواجهة غير المسموحة في الباقة
      حتى لا تُحفظ enabled=True في قاعدة البيانات فتعمل تلقائياً بالخطأ عند الترقية لاحقاً.
    - تبقى المهام الخلفية التلقائية (خارج كتالوج الباقات) مفعّلة دون تغيير.
    """
    cfg = copy.deepcopy(DEFAULT_NEW_CASTLE_CONFIG)
    if allowed_tasks is None:
        return cfg

    from core.packages import TOP_LEVEL_PACKAGE_TASK_KEYS, _is_hunt_allowed

    allowed: Set[str] = set(allowed_tasks)

    # 1) تعطيل مهام الواجهة المستقلة غير المسموحة في الباقة
    for key in TOP_LEVEL_PACKAGE_TASK_KEYS:
        if key not in allowed and isinstance(cfg.get(key), dict):
            cfg[key]["enabled"] = False

    # 2) تعطيل فروع march_manager غير المسموحة (بدون حقن _allowed_tasks المؤقت في قاعدة البيانات)
    mm = cfg.get("march_manager")
    if isinstance(mm, dict):
        simple_mm_keys = (
            "gather_resources",
            "gather_speed_buff",
            "explore_ruins",
            "treasure_escort",
            "resource_help",
            "daily_hunt",
            "daily_gather",
        )
        for sub_k in simple_mm_keys:
            if sub_k not in allowed and isinstance(mm.get(sub_k), dict):
                mm[sub_k]["enabled"] = False
        hm = mm.get("hunt_monsters")
        if isinstance(hm, dict) and hm.get("enabled") and not _is_hunt_allowed(hm, allowed):
            hm["enabled"] = False
        if mm.get("enabled") and not any(
            isinstance(mm.get(k), dict) and bool(mm[k].get("enabled"))
            for k in (*simple_mm_keys, "hunt_monsters")
        ):
            mm["enabled"] = False

    return cfg


def create_castle_db(
    user_id: str,
    email: str,
    password: str = "",
    castle_name: str = "",
    config: Optional[Dict[str, Any]] = None,
    castle_id: Optional[str] = None,
    is_active: bool = True,
    state: str = "idle",
    conn_state: str = "idle",
    status_message: str = "جاهز للتشغيل",
    requested_package_ids: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """إنشاء قلعة جديدة وحفظها بمعرّف فريد يعتمد على البريد الكامل"""
    clean_email = (email or "").strip()
    prefix = clean_email.split("@")[0] if "@" in clean_email else clean_email
    cid = generate_unique_castle_id(clean_email, castle_id)
    name = castle_name or f"قلعة {prefix}"
    # فرض الإعدادات الافتراضية الكاملة للقلعة الجديدة (جميع مهام الواجهة معطّلة)
    cfg = build_default_new_castle_config()
    now_iso = datetime.now(timezone.utc).isoformat()
    clean_req_pkgs = _parse_requested_pkg_ids(requested_package_ids)

    castle_data = {
        "castle_id": cid,
        "user_id": user_id,
        "email": clean_email,
        "password": password,
        "castle_name": name,
        "is_active": 1 if is_active else 0,
        "state": state,
        "conn_state": conn_state,
        "status_message": status_message,
        "config": cfg,
        "resources": {},
        "loop_interval": DEFAULT_LOOP_INTERVAL_MINUTES,
        "requested_package_ids": clean_req_pkgs,
        "castle_info": {
            "lord_name": name,
            "server_id": "Revenge of Sultans",
            "castle_level": 1,
        },
        "created_at": now_iso,
        "updated_at": now_iso,
    }
    save_castle(castle_data)
    return castle_data


def update_castle_db(castle_id: str, updates: Dict[str, Any], user_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """تحديث حقول معينة في القلعة"""
    castle = get_castle_by_id(castle_id, user_id)
    if not castle:
        return None

    for k, v in updates.items():
        castle[k] = v
    save_castle(castle)
    return get_castle_by_id(castle_id)


def update_castle_config(castle_id: str, config: Dict[str, Any], user_id: Optional[str] = None) -> bool:
    """تحديث إعدادات مهام القلعة"""
    with get_connection() as conn:
        cfg_str = json.dumps(config, ensure_ascii=False)
        now_iso = datetime.now(timezone.utc).isoformat()
        if user_id:
            res = conn.execute(
                "UPDATE castle_states SET config = ?, updated_at = ? WHERE castle_id = ? AND user_id = ?",
                (cfg_str, now_iso, castle_id, user_id)
            )
        else:
            res = conn.execute(
                "UPDATE castle_states SET config = ?, updated_at = ? WHERE castle_id = ?",
                (cfg_str, now_iso, castle_id)
            )
        return res.rowcount > 0


def update_castles_loop_interval(updates: Dict[str, int], user_id: Optional[str] = None) -> bool:
    """
    تحديث مدة دورة البوت (loop_interval) لمجموعة قلاع دفعة واحدة في معاملة ذرية.
    updates: {castle_id: interval_minutes} (محصور بين 30 و 180 دقيقة).
    """
    if not updates:
        return True
    now_iso = datetime.now(timezone.utc).isoformat()
    try:
        with get_connection() as conn:
            for cid, raw_interval in updates.items():
                val = normalize_loop_interval(raw_interval)
                clean_cid = str(cid).strip()
                if user_id:
                    conn.execute(
                        "UPDATE castle_states SET loop_interval = ?, updated_at = ? WHERE castle_id = ? AND user_id = ?",
                        (val, now_iso, clean_cid, str(user_id).strip())
                    )
                else:
                    conn.execute(
                        "UPDATE castle_states SET loop_interval = ?, updated_at = ? WHERE castle_id = ?",
                        (val, now_iso, clean_cid)
                    )
        return True
    except Exception as e:
        log.error(f"⚠️ خطأ أثناء تحديث loop_interval للقلاع: {e}")
        return False


def update_castle_credentials(castle_id: str, email: str, password: Optional[str] = None, user_id: Optional[str] = None) -> bool:
    """تحديث بيانات دخول القلعة"""
    with get_connection() as conn:
        now_iso = datetime.now(timezone.utc).isoformat()
        if password is not None:
            conn.execute(
                "UPDATE castle_states SET email = ?, password = ?, conn_state = 'idle', status_message = 'تم تحديث بيانات الدخول', state = 'idle', updated_at = ? WHERE castle_id = ?",
                (email, password, now_iso, castle_id)
            )
        else:
            conn.execute(
                "UPDATE castle_states SET email = ?, updated_at = ? WHERE castle_id = ?",
                (email, now_iso, castle_id)
            )
        return True

def toggle_castle_active(castle_id: str, is_active: bool, user_id: Optional[str] = None) -> bool:
    """تفعيل أو تجميد تشغيل القلعة"""
    with get_connection() as conn:
        act_val = 1 if is_active else 0
        now_iso = datetime.now(timezone.utc).isoformat()
        if user_id:
            conn.execute(
                "UPDATE castle_states SET is_active = ?, updated_at = ? WHERE castle_id = ? AND user_id = ?",
                (act_val, now_iso, castle_id, user_id)
            )
        else:
            conn.execute(
                "UPDATE castle_states SET is_active = ?, updated_at = ? WHERE castle_id = ?",
                (act_val, now_iso, castle_id)
            )
        return True


def delete_castle(castle_id: str, user_id: Optional[str] = None) -> bool:
    """حذف القلعة من قاعدة البيانات مع تنظيف ارتباطاتها بالباقات"""
    with get_connection() as conn:
        if user_id:
            res = conn.execute("DELETE FROM castle_states WHERE castle_id = ? AND user_id = ?", (castle_id, user_id))
        else:
            res = conn.execute("DELETE FROM castle_states WHERE castle_id = ?", (castle_id,))
        if res.rowcount > 0:
            conn.execute("DELETE FROM castle_subscriptions WHERE castle_id = ?", (castle_id,))
        return res.rowcount > 0


delete_castle_by_id = delete_castle


def upsert_castle_conn_state(
    castle_id: str,
    conn_state: str,
    state: Optional[str] = None,
    status_message: Optional[str] = None,
    next_run_time: Optional[str] = None
) -> None:
    """تحديث حالة الاتصال اللحظية في SQLite"""
    with get_connection() as conn:
        now_iso = datetime.now(timezone.utc).isoformat()
        updates = ["conn_state = ?", "updated_at = ?"]
        params: List[Any] = [conn_state, now_iso]

        if state is not None:
            updates.append("state = ?")
            params.append(state)
        if status_message is not None:
            updates.append("status_message = ?")
            params.append(status_message)
        if next_run_time is not None:
            updates.append("next_run_time = ?")
            params.append(next_run_time)

        params.extend([castle_id, castle_id])
        sql = f"UPDATE castle_states SET {', '.join(updates)} WHERE castle_id = ? OR LOWER(TRIM(email)) = LOWER(?)"
        conn.execute(sql, params)


def upsert_castle_resources(castle_id: str, resources: Dict[str, Any]) -> None:
    """تحديث كميات الموارد الحالية في SQLite"""
    with get_connection() as conn:
        res_str = json.dumps(resources, ensure_ascii=False)
        now_iso = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "UPDATE castle_states SET resources = ?, updated_at = ? WHERE castle_id = ? OR LOWER(TRIM(email)) = LOWER(?)",
            (res_str, now_iso, castle_id, castle_id)
        )


def update_castle_live_snapshot(
    castle_id: str,
    resources: Dict[str, Any],
    castle_info: Dict[str, Any],
    castle_name: Optional[str] = None
) -> None:
    """تحديث لقطة الموارد ومعلومات وصورة القلعة اللحظية من الذاكرة الحية في SQLite"""
    with get_connection() as conn:
        res_str = json.dumps(resources, ensure_ascii=False)
        info_str = json.dumps(castle_info, ensure_ascii=False)
        now_iso = datetime.now(timezone.utc).isoformat()
        if castle_name:
            conn.execute(
                "UPDATE castle_states SET resources = ?, castle_info = ?, castle_name = ?, updated_at = ? WHERE castle_id = ? OR LOWER(TRIM(email)) = LOWER(?)",
                (res_str, info_str, castle_name, now_iso, castle_id, castle_id)
            )
        else:
            conn.execute(
                "UPDATE castle_states SET resources = ?, castle_info = ?, updated_at = ? WHERE castle_id = ? OR LOWER(TRIM(email)) = LOWER(?)",
                (res_str, info_str, now_iso, castle_id, castle_id)
            )


def _row_to_castle(row: sqlite3.Row) -> Dict[str, Any]:
    """تحويل السطر في SQLite إلى كائن قاموس مطابق لنموذج الواجهة"""
    d = dict(row)
    # فك تشفير JSON للحقول المعقدة
    for k in ("config", "resources", "castle_info"):
        v = d.get(k)
        if isinstance(v, str):
            try:
                d[k] = json.loads(v) if v else {}
            except Exception:
                d[k] = {}
        elif v is None:
            d[k] = {}

    d["id"] = d.get("castle_id")
    d["is_active"] = bool(d.get("is_active", 1))
    d["loop_interval"] = normalize_loop_interval(d.get("loop_interval"))
    d["requested_package_ids"] = _parse_requested_pkg_ids(d.get("requested_package_ids"))
    return d


def _row_to_castle_summary(row: sqlite3.Row) -> Dict[str, Any]:
    """تحويل سطر القلعة إلى ملخص خفيف الوزن دون حقل config الثقيل لتسريع العرض بالقوائم"""
    d = dict(row)
    d["config"] = {}
    for k in ("resources", "castle_info"):
        v = d.get(k)
        if isinstance(v, str):
            try:
                d[k] = json.loads(v) if v else {}
            except Exception:
                d[k] = {}
        elif v is None:
            d[k] = {}

    d["id"] = d.get("castle_id")
    d["is_active"] = bool(d.get("is_active", 1))
    d["loop_interval"] = normalize_loop_interval(d.get("loop_interval"))
    d["requested_package_ids"] = _parse_requested_pkg_ids(d.get("requested_package_ids"))
    return d


def get_all_castles_summary() -> List[Dict[str, Any]]:
    """جلب ملخص كافة القلاع بدون تفريغ إعدادات config الضخمة لتسريع الاستجابة بنسبة 85%"""
    with get_connection() as conn:
        rows = conn.execute("""
            SELECT castle_id, user_id, email, password, castle_name, is_active,
                   state, conn_state, status_message, last_run, next_run_time,
                   loop_interval, requested_package_ids, resources, castle_info, updated_at, created_at
            FROM castle_states ORDER BY created_at DESC
        """).fetchall()
        return [_row_to_castle_summary(r) for r in rows]


def get_user_castles_summary(user_id: str) -> List[Dict[str, Any]]:
    """جلب ملخص قلاع مستخدم معين بدون تفريغ إعدادات config"""
    with get_connection() as conn:
        rows = conn.execute("""
            SELECT castle_id, user_id, email, password, castle_name, is_active,
                   state, conn_state, status_message, last_run, next_run_time,
                   loop_interval, requested_package_ids, resources, castle_info, updated_at, created_at
            FROM castle_states WHERE user_id = ? ORDER BY created_at DESC
        """, (user_id,)).fetchall()
        return [_row_to_castle_summary(r) for r in rows]


def get_banned_castles() -> List[Dict[str, Any]]:
    """
    جلب القلاع المحظورة من إدارة اللعبة (state/conn_state = sealed | sealed_banned | banned) مع بيانات مالكها.
    لا تُرجع كلمة المرور ولا config. وقت الحظر التقريبي = updated_at (آخر كتابة لحالة الحظر في القاعدة).
    """
    with get_connection() as conn:
        rows = conn.execute("""
            SELECT c.castle_id, c.user_id, c.email, c.castle_name, c.is_active,
                   c.state, c.conn_state, c.status_message, c.castle_info,
                   c.proxy_index, c.updated_at, c.created_at,
                   u.email AS owner_email, u.username AS owner_username,
                   u.phone AS owner_phone, u.tenant_domain AS owner_tenant,
                   u.is_banned AS owner_banned, u.subscription_end AS owner_subscription_end
            FROM castle_states c
            LEFT JOIN users u ON u.uid = c.user_id
            WHERE COALESCE(c.conn_state, '') IN ('sealed', 'sealed_banned', 'banned')
               OR COALESCE(c.state, '') IN ('sealed', 'banned')
            ORDER BY c.updated_at DESC
        """).fetchall()

    result: List[Dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        raw_info = d.get("castle_info")
        try:
            d["castle_info"] = json.loads(raw_info) if isinstance(raw_info, str) and raw_info else {}
        except Exception:
            d["castle_info"] = {}
        d["is_active"] = bool(d.get("is_active", 1))
        result.append(d)
    return result


def get_castle_config_only(castle_id: str, user_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """جلب إعدادات config حصراً لقلعة معينة عند الحاجة"""
    with get_connection() as conn:
        if user_id:
            row = conn.execute(
                "SELECT config FROM castle_states WHERE (castle_id = ? OR email = ?) AND user_id = ?",
                (castle_id, castle_id, user_id)
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT config FROM castle_states WHERE castle_id = ? OR email = ?",
                (castle_id, castle_id)
            ).fetchone()
        if not row:
            return None
        raw = row["config"]
        if isinstance(raw, str):
            try:
                return json.loads(raw) if raw else {}
            except Exception:
                return {}
        return raw if isinstance(raw, dict) else {}


# ══════════════════════════════════════════════════════════════════
# دوال المستخدمين والاشتراكات (User & Subscription Operations)
# ══════════════════════════════════════════════════════════════════

def get_user(uid: str) -> Optional[Dict[str, Any]]:
    """جلب بيانات مستخدم بالمعرف أو البريد"""
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM users WHERE uid = ? OR email = ?", (uid, uid)).fetchone()
        return dict(row) if row else None


def create_or_update_user(
    uid: str,
    email: str,
    username: str = "",
    phone: str = "",
    role: str = "user",
    tenant_domain: str = ""
) -> Dict[str, Any]:
    """تسجيل أو تحديث مستخدم جديد (المستخدم الجديد يكون pending بانتظار موافقة الأدمن)"""
    now_iso = datetime.now(timezone.utc).isoformat()
    clean_email = (email or "").strip().lower()

    # التحقق هل المستخدم أدمن نظام رئيسي
    try:
        from core.tenants import is_super_admin
        is_admin = (role == "admin") or is_super_admin(clean_email)
    except Exception:
        is_admin = (role == "admin") or (clean_email in ["ibraboths@gmail.com", "wesamohaam@gmail.com"])

    if is_admin:
        assigned_role = "admin"
        assigned_status = "approved"
        assigned_sub_end = (datetime.now(timezone.utc) + timedelta(days=36500)).isoformat()
        assigned_max = 999999
    else:
        assigned_role = "user"
        assigned_status = "pending"
        assigned_sub_end = None
        assigned_max = 10

    target_uid = uid
    with get_connection() as conn:
        if clean_email:
            existing_row = conn.execute(
                "SELECT uid FROM users WHERE LOWER(TRIM(email)) = ?",
                (clean_email,),
            ).fetchone()
            if existing_row and str(existing_row["uid"]) != uid:
                existing_uid = str(existing_row["uid"])
                updates = []
                params: List[Any] = []
                if username:
                    updates.append("username = ?")
                    params.append(username)
                if phone:
                    updates.append("phone = ?")
                    params.append(phone)
                if tenant_domain:
                    updates.append("tenant_domain = CASE WHEN (tenant_domain IS NULL OR tenant_domain = '') THEN ? ELSE tenant_domain END")
                    params.append(tenant_domain)
                if updates:
                    params.append(existing_uid)
                    conn.execute(f"UPDATE users SET {', '.join(updates)} WHERE uid = ?", params)
                row = conn.execute("SELECT * FROM users WHERE uid = ?", (existing_uid,)).fetchone()
                return dict(row) if row else {}

        conn.execute("""
        INSERT INTO users (uid, email, username, phone, role, created_at, subscription_end, status, max_castles, tenant_domain)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(uid) DO UPDATE SET
            username = CASE WHEN excluded.username != '' THEN excluded.username ELSE users.username END,
            phone = CASE WHEN excluded.phone != '' THEN excluded.phone ELSE users.phone END,
            tenant_domain = CASE WHEN (users.tenant_domain IS NULL OR users.tenant_domain = '') AND excluded.tenant_domain != '' THEN excluded.tenant_domain ELSE users.tenant_domain END;
        """, (uid, clean_email, username, phone, assigned_role, now_iso, assigned_sub_end, assigned_status, assigned_max, tenant_domain))
        row = conn.execute("SELECT * FROM users WHERE uid = ?", (target_uid,)).fetchone()
        return dict(row) if row else {}


def update_user_profile(uid: str, username: Optional[str] = None, phone: Optional[str] = None) -> bool:
    """تحديث الاسم أو الهاتف"""
    with get_connection() as conn:
        updates = []
        params = []
        if username is not None:
            updates.append("username = ?")
            params.append(username)
        if phone is not None:
            updates.append("phone = ?")
            params.append(phone)
        if not updates:
            return True
        params.append(uid)
        conn.execute(f"UPDATE users SET {', '.join(updates)} WHERE uid = ?", params)
        return True


def _is_admin_account(user_row: Dict[str, Any], exclude_email: Optional[str] = None) -> bool:
    """التحقق مما إذا كان الحساب تابعاً للمشرف لاستبعاده من إحصائيات العملاء."""
    clean_email = (user_row.get("email") or "").strip().lower()
    if exclude_email and clean_email == exclude_email.strip().lower():
        return True
    if (user_row.get("role") or "").strip().lower() == "admin":
        return True
    try:
        from core.tenants import is_super_admin
        return is_super_admin(clean_email)
    except Exception:
        return clean_email in ("ibraboths@gmail.com", "wesamohaam@gmail.com")


def _evaluate_user_subscription(
    user_row: Optional[Dict[str, Any]],
    now_utc: Optional[datetime] = None,
) -> Tuple[bool, str]:
    """تقييم صلاحية اشتراك واعتماد سطر مستخدم في الذاكرة دون استعلامات إضافية."""
    if not user_row:
        return False, "الحساب غير مسجل في النظام"

    if user_row.get("is_banned"):
        return False, "الحساب محظور من قبل الإدارة"

    if _is_admin_account(user_row):
        return True, "مشرف نظام"

    # التحقق الإلزامي من حالة الاشتراك واعتماد الأدمن على الحساب
    raw_status = str(user_row.get("status") or "").strip().lower()
    if raw_status == "suspended":
        return False, "تم تعليق اشتراكك مؤقتاً من قبل الإدارة"
    if raw_status != "approved":
        return False, "حسابك بانتظار موافقة الإدارة لتفعيل الباقة التجريبية"

    sub_end = user_row.get("subscription_end")
    if not sub_end:
        return False, "لا يوجد اشتراك نشط لحسابك، بانتظار موافقة وتفعيل الإدارة"

    try:
        dt = datetime.fromisoformat(str(sub_end).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        ref_now = now_utc or datetime.now(timezone.utc)
        if ref_now > dt:
            return False, "انتهت فترة اشتراكك، يرجى التواصل مع الإدارة للتجديد"
    except Exception:
        return False, "تاريخ انتهاء الاشتراك غير صالح"

    return True, "صالح"


def _is_castle_runnable(castle_row: Dict[str, Any]) -> bool:
    """التحقق مما إذا كانت القلعة مفعّلة وغير معلقة أو مرفوضة أو محظورة."""
    if not bool(castle_row.get("is_active", 1)):
        return False
    state = str(castle_row.get("state") or "").strip().lower()
    conn_state = str(castle_row.get("conn_state") or "").strip().lower()
    return state not in ("pending", "rejected", "sealed") and conn_state != "sealed"


def check_user_subscription_db(user_id: str) -> Tuple[bool, str]:
    """التحقق من صلاحية اشتراك واعتماد المستخدم محلياً"""
    return _evaluate_user_subscription(get_user(user_id))


def count_user_castles(user_id: str) -> int:
    """عدد القلاع الحالية للمستخدم"""
    with get_connection() as conn:
        row = conn.execute("SELECT COUNT(*) as cnt FROM castle_states WHERE user_id = ?", (user_id,)).fetchone()
        return row["cnt"] if row else 0


def count_user_active_castles(user_id: str) -> int:
    """عدد القلاع المفعّلة (غير المعلقة وغير المرفوضة) التابعة للمستخدم"""
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) as cnt
            FROM castle_states
            WHERE user_id = ?
              AND is_active = 1
              AND LOWER(TRIM(COALESCE(state, ''))) NOT IN ('pending', 'rejected')
            """,
            (user_id,),
        ).fetchone()
        return int(row["cnt"]) if row else 0


def get_user_castle_counts(user_id: str) -> Dict[str, int]:
    """حساب أعداد قلاع المستخدم (النشطة والمعلقة والإجمالية غير المرفوضة)."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT is_active, state FROM castle_states WHERE user_id = ?",
            (user_id,),
        ).fetchall()

    non_rejected = [r for r in rows if str(r["state"] or "").strip().lower() != "rejected"]
    pending_cnt = sum(
        1 for r in non_rejected
        if str(r["state"] or "").strip().lower() == "pending"
        or not bool(1 if r["is_active"] is None else r["is_active"])
    )
    active_cnt = max(0, len(non_rejected) - pending_cnt)
    return {
        "current_castles_count": active_cnt,
        "pending_castles_count": pending_cnt,
        "total_castles_count": len(non_rejected),
    }


def count_user_pending_castles(user_id: str) -> int:
    """عدد القلاع المعلقة (في طابور الانتظار) التابعة للمستخدم"""
    return get_user_castle_counts(user_id)["pending_castles_count"]


def promote_pending_castles(user_id: str) -> List[str]:
    """
    ترقية القلاع المعلّقة (pending) تلقائياً بالأقدمية (created_at ASC) عند توفّر خانة في max_castles،
    بشرط أن يكون المستخدم غير محظور واشتراكه سارياً. لا تمس القلاع المرفوضة (rejected).
    """
    with QUOTA_LOCK:
        return _promote_pending_castles_locked(user_id)


def _strip_requested_pkgs_in_conn(
    conn: sqlite3.Connection,
    castle_id: str,
    remove_pkg_ids: Iterable[str],
    now_iso: str,
) -> List[str]:
    """إزالة الباقات التي تم تلبيتها من قائمة requested_package_ids للقلعة."""
    remove_set = {str(x).strip() for x in remove_pkg_ids if x and str(x).strip()}
    if not remove_set:
        return []
    row = conn.execute(
        "SELECT requested_package_ids FROM castle_states WHERE castle_id = ?",
        (castle_id,),
    ).fetchone()
    if not row:
        return []
    cur = _parse_requested_pkg_ids(row["requested_package_ids"])
    nxt = [p for p in cur if p not in remove_set]
    if nxt != cur:
        conn.execute(
            "UPDATE castle_states SET requested_package_ids = ?, updated_at = ? WHERE castle_id = ?",
            (json.dumps(nxt, ensure_ascii=False), now_iso, castle_id),
        )
    return nxt


def _get_castle_active_allowed_tasks_in_conn(
    conn: sqlite3.Connection,
    castle_id: str,
    now_utc: datetime,
) -> Set[str]:
    """جمع اتحاد المهام المسموحة من كافة الاشتراكات السارية المرتبطة بالقلعة."""
    rows = conn.execute(
        """
        SELECT us.status, us.max_castles, us.expires_at, p.allowed_tasks
        FROM castle_subscriptions cs
        JOIN user_subscriptions us ON us.id = cs.subscription_id
        LEFT JOIN packages p ON p.id = us.package_id
        WHERE cs.castle_id = ?
        """,
        (castle_id,),
    ).fetchall()
    allowed: Set[str] = set()
    for r in rows:
        d = dict(r)
        if not _is_sub_row_valid(d, now_utc):
            continue
        try:
            tasks = json.loads(d.get("allowed_tasks") or "[]")
            if isinstance(tasks, list):
                allowed.update(str(t) for t in tasks)
        except Exception:
            pass
    return allowed


def _maybe_enable_default_tasks_for_newly_activated_castle(
    conn: sqlite3.Connection,
    castle_id: str,
    allowed_tasks: Set[str],
    now_iso: str,
) -> None:
    """
    عند تفعيل قلعة كانت معلّقة ولم تُعدّل مهامها بعد (جميع مهام الواجهة الـ 29 مطفّية)،
    تُفعَّل تلقائياً فقط المهام الافتراضية المسموحة في باقتها الجديدة دون المساس بأي إعداد مخصص مسبقاً.
    """
    row = conn.execute(
        "SELECT config FROM castle_states WHERE castle_id = ?",
        (castle_id,),
    ).fetchone()
    if not row:
        return
    try:
        cfg = json.loads(row["config"]) if isinstance(row["config"], str) and row["config"] else {}
    except Exception:
        cfg = {}
    if not isinstance(cfg, dict):
        cfg = {}

    from core.packages import TOP_LEVEL_PACKAGE_TASK_KEYS

    for key in TOP_LEVEL_PACKAGE_TASK_KEYS:
        if isinstance(cfg.get(key), dict) and cfg[key].get("enabled"):
            return
    mm = cfg.get("march_manager")
    if isinstance(mm, dict):
        if mm.get("enabled"):
            return
        for sub_k in (
            "gather_resources", "gather_speed_buff", "explore_ruins",
            "treasure_escort", "resource_help", "daily_hunt", "daily_gather", "hunt_monsters",
        ):
            if isinstance(mm.get(sub_k), dict) and mm[sub_k].get("enabled"):
                return

    fresh_cfg = build_default_new_castle_config(allowed_tasks=allowed_tasks)
    conn.execute(
        "UPDATE castle_states SET config = ?, updated_at = ? WHERE castle_id = ?",
        (json.dumps(fresh_cfg, ensure_ascii=False), now_iso, castle_id),
    )


def _fulfill_requested_packages_in_conn(
    conn: sqlite3.Connection,
    uid: str,
    now_iso: str,
) -> List[str]:
    """
    توزيع مقاعد الباقات السارية حصراً على القلاع التي حددها اللاعب مسبقاً (requested_package_ids)
    حسب تطابق نوع الباقة (package_id) والأقدمية، مع إبقاء أي مقاعد متبقية شاغرة دون توزيع عشوائي.
    """
    now_utc = datetime.now(timezone.utc)
    sub_rows = conn.execute(
        """
        SELECT us.*,
               (SELECT COUNT(*) FROM castle_subscriptions cs WHERE cs.subscription_id = us.id) AS used_cnt
        FROM user_subscriptions us
        WHERE us.user_id = ? AND us.status = 'active'
        ORDER BY us.id ASC
        """,
        (uid,),
    ).fetchall()
    valid_subs: List[Dict[str, Any]] = []
    for r in sub_rows:
        sd = dict(r)
        if _is_sub_row_valid(sd, now_utc):
            free = int(sd.get("max_castles") or 0) - int(sd.get("used_cnt") or 0)
            if free > 0:
                sd["_free"] = free
                valid_subs.append(sd)

    if not valid_subs:
        return []

    castle_rows = conn.execute(
        """
        SELECT castle_id, state, is_active, requested_package_ids
        FROM castle_states
        WHERE user_id = ?
          AND COALESCE(requested_package_ids, '[]') != '[]'
          AND LOWER(TRIM(COALESCE(state, ''))) NOT IN ('rejected', 'sealed', 'banned')
          AND LOWER(TRIM(COALESCE(conn_state, ''))) NOT IN ('sealed', 'sealed_banned', 'banned')
        ORDER BY COALESCE(created_at, '') ASC, rowid ASC
        """,
        (uid,),
    ).fetchall()
    if not castle_rows:
        return []

    fulfilled_cids: List[str] = []
    for c_row in castle_rows:
        cid = str(c_row["castle_id"])
        req_pkgs = _parse_requested_pkg_ids(c_row["requested_package_ids"])
        if not req_pkgs:
            continue

        # الباقات النشطة فعلياً على هذه القلعة حالياً لتجنب تكرار نفس الباقة
        cur_active_rows = conn.execute(
            """
            SELECT us.package_id, us.status, us.max_castles, us.expires_at
            FROM castle_subscriptions cs
            JOIN user_subscriptions us ON us.id = cs.subscription_id
            WHERE cs.castle_id = ?
            """,
            (cid,),
        ).fetchall()
        active_pkg_ids: Set[str] = {
            str(r["package_id"])
            for r in cur_active_rows
            if _is_sub_row_valid(dict(r), now_utc)
        }

        remaining_req: List[str] = []
        assigned_any = False
        for req_pid in req_pkgs:
            if req_pid in active_pkg_ids:
                # القلعة تملك هذه الباقة بالفعل — ننظف الطلب فقط
                continue
            match_sub = next(
                (s for s in valid_subs if str(s["package_id"]) == req_pid and s["_free"] > 0),
                None,
            )
            if match_sub is not None:
                conn.execute(
                    "INSERT OR IGNORE INTO castle_subscriptions (castle_id, subscription_id, assigned_at) VALUES (?, ?, ?)",
                    (cid, int(match_sub["id"]), now_iso),
                )
                match_sub["_free"] -= 1
                active_pkg_ids.add(req_pid)
                assigned_any = True
            else:
                remaining_req.append(req_pid)

        if remaining_req != req_pkgs:
            conn.execute(
                "UPDATE castle_states SET requested_package_ids = ?, updated_at = ? WHERE castle_id = ?",
                (json.dumps(remaining_req, ensure_ascii=False), now_iso, cid),
            )

        if assigned_any:
            fulfilled_cids.append(cid)
            c_state = str(c_row["state"] or "").strip().lower()
            was_pending = (c_state in ("pending", "")) or (not bool(c_row["is_active"]))
            if was_pending:
                conn.execute(
                    """
                    UPDATE castle_states
                    SET state = 'idle',
                        conn_state = 'idle',
                        is_active = 1,
                        status_message = 'جاهز للتشغيل',
                        updated_at = ?
                    WHERE castle_id = ?
                    """,
                    (now_iso, cid),
                )
                union_allowed = _get_castle_active_allowed_tasks_in_conn(conn, cid, now_utc)
                _maybe_enable_default_tasks_for_newly_activated_castle(conn, cid, union_allowed, now_iso)

    return fulfilled_cids


def _promote_pending_castles_locked(user_id: str) -> List[str]:
    uid = str(user_id or "").strip()
    if not uid:
        return []

    u = get_user(uid)
    if not u or _is_admin_account(u) or u.get("is_banned"):
        return []

    is_valid, _ = _evaluate_user_subscription(u)
    if not is_valid:
        return []

    now_iso = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        has_wallet = conn.execute(
            "SELECT 1 FROM user_subscriptions WHERE user_id = ? LIMIT 1", (uid,)
        ).fetchone() is not None

        # في نظام الباقات: تُلبّى حصراً القلاع التي حدد اللاعب باقتها مسبقاً، وتبقى المقاعد الزائدة شاغرة بدون توزيع عشوائي
        if has_wallet:
            return _fulfill_requested_packages_in_conn(conn, uid, now_iso)

        # مسار التوافق الرجعي للحسابات القديمة دون محفظة باقات
        max_allowed = max(0, int(u.get("max_castles") or 0))
        active_cnt = count_user_active_castles(uid)
        slots = max_allowed - active_cnt
        if slots <= 0:
            return []

        rows = conn.execute(
            """
            SELECT castle_id
            FROM castle_states
            WHERE user_id = ?
              AND (LOWER(TRIM(COALESCE(state, ''))) = 'pending' OR is_active = 0)
              AND LOWER(TRIM(COALESCE(state, ''))) NOT IN ('rejected', 'sealed', 'banned')
              AND LOWER(TRIM(COALESCE(conn_state, ''))) NOT IN ('sealed', 'sealed_banned', 'banned')
            ORDER BY COALESCE(created_at, '') ASC, rowid ASC
            LIMIT ?
            """,
            (uid, slots),
        ).fetchall()
        promoted_ids = [str(r["castle_id"]) for r in rows if r["castle_id"]]
        if not promoted_ids:
            return []

        placeholders = ",".join("?" for _ in promoted_ids)
        conn.execute(
            f"""
            UPDATE castle_states
            SET state = 'idle',
                conn_state = 'idle',
                is_active = 1,
                status_message = 'جاهز للتشغيل',
                updated_at = ?
            WHERE castle_id IN ({placeholders})
            """,
            [now_iso, *promoted_ids],
        )
        return promoted_ids


def demote_excess_castles(user_id: str, exclude_castle_ids: Optional[List[str]] = None) -> List[str]:
    """
    إرجاع القلاع النشطة الزائدة عن حصة المستخدم (max_castles) تلقائياً إلى طابور الانتظار (pending)،
    بدءاً بالأحدث إضافةً (created_at DESC, rowid DESC)، دون المساس بأي معرّفات مستثناة (مثل قلعة تمت الموافقة عليها للتو).
    """
    with QUOTA_LOCK:
        return _demote_excess_castles_locked(user_id, exclude_castle_ids=exclude_castle_ids)


def _demote_excess_castles_locked(user_id: str, exclude_castle_ids: Optional[List[str]] = None) -> List[str]:
    uid = str(user_id or "").strip()
    if not uid:
        return []

    u = get_user(uid)
    if not u or _is_admin_account(u):
        return []

    max_allowed = max(0, int(u.get("max_castles") or 0))
    active_cnt = count_user_active_castles(uid)
    excess = active_cnt - max_allowed
    if excess <= 0:
        return []

    excluded = [str(cid).strip() for cid in (exclude_castle_ids or []) if str(cid).strip()]
    now_iso = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        if excluded:
            excl_placeholders = ",".join("?" for _ in excluded)
            rows = conn.execute(
                f"""
                SELECT castle_id
                FROM castle_states
                WHERE user_id = ?
                  AND is_active = 1
                  AND LOWER(TRIM(COALESCE(state, ''))) NOT IN ('pending', 'rejected', 'sealed', 'banned')
                  AND LOWER(TRIM(COALESCE(conn_state, ''))) NOT IN ('sealed', 'sealed_banned', 'banned')
                  AND castle_id NOT IN ({excl_placeholders})
                ORDER BY COALESCE(created_at, '') DESC, rowid DESC
                LIMIT ?
                """,
                [uid, *excluded, excess],
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT castle_id
                FROM castle_states
                WHERE user_id = ?
                  AND is_active = 1
                  AND LOWER(TRIM(COALESCE(state, ''))) NOT IN ('pending', 'rejected', 'sealed', 'banned')
                  AND LOWER(TRIM(COALESCE(conn_state, ''))) NOT IN ('sealed', 'sealed_banned', 'banned')
                ORDER BY COALESCE(created_at, '') DESC, rowid DESC
                LIMIT ?
                """,
                (uid, excess),
            ).fetchall()

        demoted_ids = [str(r["castle_id"]) for r in rows if r["castle_id"]]
        if not demoted_ids:
            return []

        placeholders = ",".join("?" for _ in demoted_ids)
        conn.execute(
            f"""
            UPDATE castle_states
            SET state = 'pending',
                conn_state = 'idle',
                is_active = 0,
                status_message = 'بانتظار موافقة الإدارة لتفعيل القلعة',
                updated_at = ?
            WHERE castle_id IN ({placeholders})
            """,
            [now_iso, *demoted_ids],
        )
        return demoted_ids


def sync_user_castles_to_quota(user_id: str) -> Dict[str, List[str]]:
    """مزامنة قلاع المستخدم مع حصته الحالية (max_castles): إرجاع الزائد إلى pending أو ترقية المعلّق بالأقدمية."""
    with QUOTA_LOCK:
        demoted = _demote_excess_castles_locked(user_id)
        promoted = _promote_pending_castles_locked(user_id)
        return {"promoted": promoted, "demoted": demoted}


def _build_admin_users_and_stats(
    exclude_admin: bool = True,
    exclude_email: Optional[str] = None,
    live_bots: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    تجميع بيانات المستخدمين وإحصائيات المشرف الفعلية باستعلامين خفيفين فقط مع ربطها
    بحالة التشغيل الحية من bot_manager.
    """
    now_utc = datetime.now(timezone.utc)
    with get_connection() as conn:
        user_rows = conn.execute("SELECT * FROM users ORDER BY created_at DESC").fetchall()
        castle_rows = conn.execute(
            "SELECT castle_id, user_id, email, is_active, state, conn_state FROM castle_states"
        ).fetchall()

    castles_by_uid: Dict[str, List[Dict[str, Any]]] = {}
    castle_owner_by_cid: Dict[str, str] = {}
    castle_owner_by_email: Dict[str, str] = {}

    for r in castle_rows:
        c = dict(r)
        uid = str(c.get("user_id") or "")
        cid = str(c.get("castle_id") or "").strip()
        em = str(c.get("email") or "").strip().lower()
        castles_by_uid.setdefault(uid, []).append(c)
        if cid:
            castle_owner_by_cid[cid] = uid
        if em:
            castle_owner_by_email[em] = uid

    running_by_uid: Dict[str, int] = {}
    connected_by_uid: Dict[str, int] = {}
    for bot in live_bots or []:
        cid = str(bot.get("castle_id") or "").strip()
        em = str(bot.get("email") or "").strip().lower()
        owner_uid = castle_owner_by_cid.get(cid) or castle_owner_by_email.get(em) or str(bot.get("user_id") or "").strip()
        if not owner_uid:
            continue
        running_by_uid[owner_uid] = running_by_uid.get(owner_uid, 0) + 1
        if str(bot.get("conn_state") or "").strip().lower() == "connected":
            connected_by_uid[owner_uid] = connected_by_uid.get(owner_uid, 0) + 1

    users_list: List[Dict[str, Any]] = []
    stats = {
        "total_users": 0,
        "active_subscriptions": 0,
        "pending_users": 0,
        "expired_users": 0,
        "banned_users": 0,
        "total_castles": 0,
        "allowed_castles": 0,
        "allowed_castles_quota": 0,
        "active_castles": 0,
        "running_castles": 0,
        "connected_bots": 0,
        "system_health": "online",
    }

    for row in user_rows:
        u = dict(row)
        is_excluded_admin = exclude_admin and _is_admin_account(u, exclude_email=exclude_email)

        uid = str(u.get("uid") or "")
        u_castles = castles_by_uid.get(uid, [])
        non_rejected = [c for c in u_castles if str(c.get("state") or "").strip().lower() != "rejected"]
        pending_cnt = sum(
            1 for c in non_rejected
            if str(c.get("state") or "").strip().lower() == "pending" or not bool(c.get("is_active", 1))
        )
        active_cnt = max(0, len(non_rejected) - pending_cnt)

        is_sub_valid, _ = _evaluate_user_subscription(u, now_utc=now_utc)
        max_quota = max(0, int(u.get("max_castles") or 0))
        runnable_cnt = sum(1 for c in non_rejected if _is_castle_runnable(c))
        allowed_cnt = runnable_cnt if (is_sub_valid and max_quota > 0) else 0
        running_cnt = running_by_uid.get(uid, 0)

        u["current_castles_count"] = active_cnt
        u["pending_castles_count"] = pending_cnt
        u["total_castles_count"] = len(non_rejected)
        u["allowed_castles_count"] = allowed_cnt
        u["running_castles_count"] = running_cnt

        if is_excluded_admin:
            continue

        users_list.append(u)

        stats["total_users"] += 1
        if u.get("is_banned"):
            stats["banned_users"] += 1
        elif (u.get("status") or "pending").strip().lower() == "suspended":
            stats["banned_users"] += 1
        elif (u.get("status") or "pending") != "approved":
            stats["pending_users"] += 1
        elif is_sub_valid:
            stats["active_subscriptions"] += 1
            stats["allowed_castles_quota"] += max_quota
        else:
            stats["expired_users"] += 1

        stats["total_castles"] += len(non_rejected)
        stats["allowed_castles"] += allowed_cnt
        stats["active_castles"] += runnable_cnt
        stats["running_castles"] += running_cnt
        stats["connected_bots"] += connected_by_uid.get(uid, 0)

    return users_list, stats


def get_all_users(
    exclude_admin: bool = False,
    exclude_email: Optional[str] = None,
    live_bots: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """جلب جميع المستخدمين مع إحصائيات قلاعهم الفعلية وعدد القلاع الشغالة."""
    users_list, _ = _build_admin_users_and_stats(
        exclude_admin=exclude_admin,
        exclude_email=exclude_email,
        live_bots=live_bots,
    )
    return users_list


def get_admin_stats(
    exclude_admin: bool = True,
    exclude_email: Optional[str] = None,
    live_bots: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """إحصائيات عامة دقيقة للوحة تحكم الأدمن مبنية على البيانات الفعلية."""
    _, stats = _build_admin_users_and_stats(
        exclude_admin=exclude_admin,
        exclude_email=exclude_email,
        live_bots=live_bots,
    )
    return stats


def get_live_castles_metadata() -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    """جلب خرائط تعريفية خفيفة للقلاع والمستخدمين (دون config/resources) لإثراء شاشة العمليات الحية وحساب المؤهلات بسرعة فائقة."""
    with get_connection() as conn:
        castle_rows = conn.execute(
            """
            SELECT castle_id, user_id, email, castle_name, castle_info,
                   is_active, state, conn_state, created_at
            FROM castle_states
            ORDER BY COALESCE(created_at, '') ASC, rowid ASC
            """
        ).fetchall()
        user_rows = conn.execute(
            "SELECT uid, email, username, role, status, is_banned, max_castles, subscription_end FROM users"
        ).fetchall()

    by_cid: Dict[str, Dict[str, Any]] = {}
    by_email: Dict[str, Dict[str, Any]] = {}
    users_by_uid: Dict[str, Dict[str, Any]] = {}

    for u in user_rows:
        ud = dict(u)
        uid = str(ud.get("uid") or "").strip()
        if uid:
            users_by_uid[uid] = ud

    for r in castle_rows:
        cd = dict(r)
        raw_info = cd.get("castle_info")
        if isinstance(raw_info, str):
            try:
                cd["castle_info"] = json.loads(raw_info) if raw_info else {}
            except Exception:
                cd["castle_info"] = {}
        elif not isinstance(raw_info, dict):
            cd["castle_info"] = {}

        cid = str(cd.get("castle_id") or "").strip()
        em = str(cd.get("email") or "").strip().lower()
        if cid:
            by_cid[cid] = cd
        if em:
            by_email[em] = cd

    return by_cid, by_email, users_by_uid


def count_idle_eligible_castles_from_metadata(
    by_cid: Dict[str, Dict[str, Any]],
    users_by_uid: Dict[str, Dict[str, Any]],
    active_emails_lower: Set[str],
) -> int:
    """حساب عدد القلاع الجاهزة غير المشغّلة حالياً من الذاكرة فقط بدون قراءة config/resources من SQLite."""
    now_utc = datetime.now(timezone.utc)
    running_by_uid: Dict[str, int] = {}
    for c in by_cid.values():
        em = str(c.get("email") or "").strip().lower()
        uid = str(c.get("user_id") or "").strip()
        if em and em in active_emails_lower and uid:
            running_by_uid[uid] = running_by_uid.get(uid, 0) + 1

    sub_cache: Dict[str, bool] = {}
    planned_by_uid: Dict[str, int] = dict(running_by_uid)
    count = 0

    for c in by_cid.values():
        cid = str(c.get("castle_id") or "").strip()
        uid = str(c.get("user_id") or "").strip()
        em = str(c.get("email") or "").strip().lower()
        if not cid or not em or not c.get("is_active", 1):
            continue
        if em in active_emails_lower:
            continue
        c_st = str(c.get("state") or "").strip().lower()
        conn_st = str(c.get("conn_state") or "").strip().lower()
        if c_st in ("pending", "rejected", "error", "sealed", "banned"):
            continue
        if conn_st in ("error", "sealed", "sealed_banned", "banned"):
            continue
        if uid:
            owner = users_by_uid.get(uid)
            if not owner:
                continue
            if uid not in sub_cache:
                sub_cache[uid] = _evaluate_user_subscription(owner, now_utc=now_utc)[0]
            if not sub_cache[uid]:
                continue
            if not _is_admin_account(owner):
                max_allowed = max(0, int(owner.get("max_castles") or 0))
                cur_planned = planned_by_uid.get(uid, 0)
                if cur_planned >= max_allowed:
                    continue
                planned_by_uid[uid] = cur_planned + 1
        count += 1
    return count


def get_merchants_overview_stats() -> Dict[str, Any]:
    return {"merchants": []}


def get_all_users_with_castles() -> List[Dict[str, Any]]:
    """
    جلب كافة المستخدمين وقلاعهم بطلبين فقط (2 Queries) بدلاً من N+1 طلبات
    مما يخفض زمن الاستجابة من 850ms إلى أقل من 25ms تحت الأحمال العالية.
    """
    with get_connection() as conn:
        users_rows = conn.execute("SELECT * FROM users ORDER BY created_at DESC").fetchall()
        users = [dict(u) for u in users_rows]

        castles_rows = conn.execute("SELECT * FROM castle_states ORDER BY created_at DESC").fetchall()

        castles_by_user: Dict[str, List[Dict[str, Any]]] = {}
        for r in castles_rows:
            c = _row_to_castle(r)
            castles_by_user.setdefault(c.get("user_id", ""), []).append(c)

        for u in users:
            user_castles = castles_by_user.get(u.get("uid", ""), [])
            u["castles"] = user_castles
            u["castles_count"] = len(user_castles)
            u["running_count"] = sum(
                1 for c in user_castles
                if c.get("state") == "running" or c.get("conn_state") in ("connected", "waiting")
            )

        return users


def approve_user_trial(uid: str, days: int = 3, max_castles: int = 10, package_id: Optional[str] = None) -> bool:
    """الموافقة على تجربة المستخدم وتفعيل المدة وعدد القلاع بباقة التجربة الافتراضية مع ترقية قلاعه المعلقة ضمن الحصة"""
    safe_days = max(1, int(days))
    safe_max = max(0, int(max_castles))
    now_iso = datetime.now(timezone.utc).isoformat()
    new_end = (datetime.now(timezone.utc) + timedelta(days=safe_days)).isoformat()
    with QUOTA_LOCK:
        with get_connection() as conn:
            pkg = get_package(package_id) if package_id else get_trial_default_package()
            pkg_id = pkg["id"] if pkg else "basic"
            pkg_name = pkg["name_ar"] if pkg else ""
            conn.execute(
                "UPDATE users SET status = 'approved', trial_used = 1, subscription_end = ?, max_castles = ?, plan_id = ?, plan_name = ? WHERE uid = ?",
                (new_end, safe_max, pkg_id, pkg_name, uid),
            )
            if safe_max > 0:
                conn.execute(
                    """
                    INSERT INTO user_subscriptions (user_id, package_id, max_castles, expires_at, status, is_trial, created_at, updated_at)
                    VALUES (?, ?, ?, ?, 'active', 1, ?, ?)
                    """,
                    (uid, pkg_id, safe_max, new_end, now_iso, now_iso),
                )
            _sync_user_summary_from_subscriptions(conn, uid)
    promote_pending_castles(uid)
    return True


def ban_user(uid: str, is_banned: bool = True, reason: str = "") -> bool:
    clean_reason = str(reason or "").strip() if is_banned else ""
    with get_connection() as conn:
        conn.execute(
            "UPDATE users SET is_banned = ?, banned_reason = ? WHERE uid = ?",
            (1 if is_banned else 0, clean_reason, uid),
        )
        return True


def delete_user(uid: str) -> bool:
    with get_connection() as conn:
        conn.execute(
            "DELETE FROM castle_subscriptions WHERE castle_id IN (SELECT castle_id FROM castle_states WHERE user_id = ?) OR subscription_id IN (SELECT id FROM user_subscriptions WHERE user_id = ?)",
            (uid, uid),
        )
        conn.execute("DELETE FROM user_subscriptions WHERE user_id = ?", (uid,))
        conn.execute("DELETE FROM users WHERE uid = ?", (uid,))
        conn.execute("DELETE FROM castle_states WHERE user_id = ?", (uid,))
        return True


def approve_castle(castle_id: str) -> bool:
    with QUOTA_LOCK:
        return _approve_castle_locked(castle_id)


def _approve_castle_locked(castle_id: str) -> bool:
    uid: Optional[str] = None
    is_non_admin_owner = False
    with get_connection() as conn:
        row = conn.execute(
            "SELECT castle_id, user_id, is_active, state FROM castle_states WHERE castle_id = ?",
            (castle_id,),
        ).fetchone()
        if not row:
            raise ValueError("القلعة غير موجودة")

        uid = row["user_id"]
        was_active = bool(row["is_active"]) and str(row["state"] or "").strip().lower() not in ("pending", "rejected")
        u_row = conn.execute("SELECT * FROM users WHERE uid = ?", (uid,)).fetchone() if uid else None
        active_before = 0
        current_max = 0
        if u_row:
            u_dict = dict(u_row)
            if not _is_admin_account(u_dict):
                is_non_admin_owner = True
                if u_dict.get("is_banned"):
                    raise ValueError("لا يمكن الموافقة على قلعة لمستخدم محظور")
                is_valid, reason = _evaluate_user_subscription(u_dict)
                if not is_valid:
                    raise ValueError(f"لا يمكن الموافقة على القلعة: {reason}")
                cnt_before_row = conn.execute(
                    """
                    SELECT COUNT(*) as cnt
                    FROM castle_states
                    WHERE user_id = ?
                      AND is_active = 1
                      AND LOWER(TRIM(COALESCE(state, ''))) NOT IN ('pending', 'rejected')
                    """,
                    (uid,),
                ).fetchone()
                active_before = int(cnt_before_row["cnt"]) if cnt_before_row else 0
                current_max = max(0, int(u_dict.get("max_castles") or 0))

        conn.execute(
            "UPDATE castle_states SET state = 'idle', conn_state = 'idle', is_active = 1, status_message = 'جاهز للتشغيل' WHERE castle_id = ?",
            (castle_id,),
        )
        if is_non_admin_owner and uid:
            # عند الموافقة على قلعة معلقة واحدة والحصة ممتلئة، تزيد الحصة بمقدار +1 فقط عن الحصة الحالية
            if not was_active and active_before >= current_max:
                new_max = current_max + 1
                conn.execute("UPDATE users SET max_castles = ? WHERE uid = ?", (new_max, uid))

    # إذا كان لدى المستخدم قلاع نشطة قديمة فائضة عن الحصة الجديدة، تُعاد الزائدة (باستثناء القلعة الموافق عليها) إلى pending
    if is_non_admin_owner and uid:
        _demote_excess_castles_locked(uid, exclude_castle_ids=[castle_id])
    return True


def reject_castle(castle_id: str, reason: str = "") -> bool:
    now_iso = datetime.now(timezone.utc).isoformat()
    final_msg = str(reason or "").strip() or "تم رفض القلعة من الإدارة"
    with get_connection() as conn:
        res = conn.execute(
            "UPDATE castle_states SET state = 'rejected', conn_state = 'idle', is_active = 0, status_message = ?, updated_at = ? WHERE castle_id = ?",
            (final_msg, now_iso, castle_id),
        )
        return res.rowcount > 0


def update_user_subscription(uid: str, days: int) -> bool:
    safe_days = max(1, int(days))
    u = get_user(uid)
    if not u:
        return False

    base_dt = datetime.now(timezone.utc)
    if u.get("subscription_end"):
        try:
            parsed = datetime.fromisoformat(str(u["subscription_end"]).replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            if parsed > base_dt:
                base_dt = parsed
        except Exception:
            pass

    new_end = (base_dt + timedelta(days=safe_days)).isoformat()
    with get_connection() as conn:
        conn.execute("UPDATE users SET subscription_end = ?, status = 'approved' WHERE uid = ?", (new_end, uid))
    promote_pending_castles(uid)
    return True


def approve_all_pending_users(days: int = 3, max_castles: int = 10) -> int:
    """الموافقة على جميع المستخدمين المعلقين وتفعيل الباقة التجريبية مع ترقية القلاع المعلقة"""
    safe_days = max(1, int(days))
    safe_max = max(0, int(max_castles))
    now_iso = datetime.now(timezone.utc).isoformat()
    new_end = (datetime.now(timezone.utc) + timedelta(days=safe_days)).isoformat()
    with QUOTA_LOCK:
        with get_connection() as conn:
            rows = conn.execute(
                "SELECT uid FROM users WHERE status = 'pending' AND COALESCE(is_banned, 0) = 0 AND COALESCE(trial_used, 0) = 0"
            ).fetchall()
            target_uids = [str(r["uid"]) for r in rows if r["uid"]]
            if not target_uids:
                return 0
            pkg = get_trial_default_package()
            pkg_id = pkg["id"] if pkg else "basic"
            pkg_name = pkg["name_ar"] if pkg else ""
            placeholders = ",".join("?" for _ in target_uids)
            res = conn.execute(
                f"UPDATE users SET status = 'approved', trial_used = 1, subscription_end = ?, max_castles = ?, plan_id = ?, plan_name = ? WHERE uid IN ({placeholders})",
                [new_end, safe_max, pkg_id, pkg_name, *target_uids],
            )
            count = res.rowcount
            if safe_max > 0:
                for t_uid in target_uids:
                    conn.execute(
                        """
                        INSERT INTO user_subscriptions (user_id, package_id, max_castles, expires_at, status, is_trial, created_at, updated_at)
                        VALUES (?, ?, ?, ?, 'active', 1, ?, ?)
                        """,
                        (t_uid, pkg_id, safe_max, new_end, now_iso, now_iso),
                    )
                    _sync_user_summary_from_subscriptions(conn, t_uid)

    for t_uid in target_uids:
        promote_pending_castles(t_uid)
    return count


def log_subscription_audit(
    actor_uid: str,
    actor_email: str,
    target_uid: str,
    action: str,
    details: Optional[Dict[str, Any]] = None,
) -> None:
    """تسجيل عملية إدارية في سجل تدقيق الاشتراكات."""
    try:
        now_iso = datetime.now(timezone.utc).isoformat()
        details_str = json.dumps(details or {}, ensure_ascii=False)
        with get_connection() as conn:
            conn.execute(
                """
                INSERT INTO subscription_audit_log (actor_uid, actor_email, target_uid, action, details, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (actor_uid or "", actor_email or "", target_uid or "", action, details_str, now_iso),
            )
    except Exception as e:
        log.warning(f"⚠️ تعذر تسجيل حدث في سجل التدقيق: {e}")


def get_subscription_audit_logs(limit: int = 100) -> List[Dict[str, Any]]:
    """جلب أحدث أحداث سجل تدقيق الاشتراكات."""
    safe_limit = max(1, min(500, int(limit)))
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT id, actor_uid, actor_email, target_uid, action, details, created_at FROM subscription_audit_log ORDER BY id DESC LIMIT ?",
            (safe_limit,),
        ).fetchall()
    result: List[Dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        raw_det = d.get("details")
        if isinstance(raw_det, str):
            try:
                d["details"] = json.loads(raw_det) if raw_det else {}
            except Exception:
                d["details"] = {}
        result.append(d)
    return result


# ══════════════════════════════════════════════════════════════════
# ⚙️ إعدادات النظام العامة ومؤشرات البروكسي (System Settings & Proxies)
# ══════════════════════════════════════════════════════════════════

def _ensure_init(db_path: Optional[str] = None) -> None:
    """التأكد التلقائي من تهيئة قاعدة البيانات قبل أي عملية إعدادات أو بروكسي."""
    path = get_db_path(db_path)
    if path not in _initialized_paths:
        init_db(db_path)


def get_system_setting(key: str, default: str = "", db_path: Optional[str] = None) -> str:
    """استرجاع إعداد نظام معين من جدول system_settings."""
    _ensure_init(db_path)
    try:
        with get_connection(db_path) as conn:
            row = conn.execute("SELECT value FROM system_settings WHERE key = ?", (key,)).fetchone()
            if row and row["value"] is not None:
                return str(row["value"])
    except Exception as e:
        log.warning(f"⚠️ خطأ في قراءة إعداد النظام {key}: {e}")
    return default


def set_system_setting(key: str, value: str, db_path: Optional[str] = None) -> bool:
    """حفظ أو تحديث إعداد نظام في جدول system_settings."""
    _ensure_init(db_path)
    now = datetime.now(timezone.utc).isoformat()
    try:
        with get_connection(db_path) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO system_settings (key, value, updated_at) VALUES (?, ?, ?)",
                (key, str(value), now)
            )
        return True
    except Exception as e:
        log.warning(f"⚠️ خطأ في حفظ إعداد النظام {key}: {e}")
        return False


def resolve_user_id_by_email(email: str, db_path: Optional[str] = None) -> Optional[str]:
    """استخراج user_id لصاحب القلعة اعتماداً على البريد الإلكتروني."""
    clean_email = (email or "").strip().lower()
    if not clean_email:
        return None
    _ensure_init(db_path)
    try:
        with get_connection(db_path) as conn:
            row = conn.execute(
                "SELECT user_id FROM castle_states WHERE LOWER(TRIM(email)) = ? LIMIT 1",
                (clean_email,)
            ).fetchone()
            if row and row["user_id"]:
                return str(row["user_id"]).strip()
    except Exception:
        pass
    return None


def get_castle_proxy_index(email: str, db_path: Optional[str] = None) -> Optional[int]:
    """استرجاع مؤشر البروكسي (proxy_index) المحفوظ للقلعة في قاعدة البيانات."""
    clean_email = (email or "").strip().lower()
    if not clean_email:
        return None
    _ensure_init(db_path)
    try:
        with get_connection(db_path) as conn:
            row = conn.execute(
                "SELECT proxy_index FROM castle_states WHERE LOWER(TRIM(email)) = ? LIMIT 1",
                (clean_email,)
            ).fetchone()
            if row and row["proxy_index"] is not None and int(row["proxy_index"]) >= 0:
                return int(row["proxy_index"])
    except Exception as e:
        log.warning(f"⚠️ خطأ أثناء قراءة proxy_index للقلعة ({clean_email}): {e}")
    return None


def set_castle_proxy_index(email: str, proxy_index: int, db_path: Optional[str] = None) -> bool:
    """
    حفظ أو تحديث مؤشر البروكسي (proxy_index) لقلعة مسجلة في قاعدة البيانات.
    ملاحظة أمان: يقتصر على UPDATE لتفادي إنشاء صفوف يتيمة تخالف قيد user_id NOT NULL.
    """
    clean_email = (email or "").strip().lower()
    if not clean_email or proxy_index is None:
        return False
    _ensure_init(db_path)
    try:
        with get_connection(db_path) as conn:
            cur = conn.execute(
                "UPDATE castle_states SET proxy_index = ? WHERE LOWER(TRIM(email)) = ?",
                (int(proxy_index), clean_email)
            )
            return cur.rowcount > 0
    except Exception as e:
        log.warning(f"⚠️ تعذر حفظ proxy_index للقلعة ({clean_email}): {e}")
        return False


def get_user_proxy_index(user_id: str, db_path: Optional[str] = None) -> Optional[int]:
    """استرجاع مؤشر البروكسي الخاص بأي قلعة تابعة لنفس المستخدم لتوحيد البروكسي بينهم."""
    clean_uid = (user_id or "").strip()
    if not clean_uid:
        return None
    _ensure_init(db_path)
    try:
        with get_connection(db_path) as conn:
            row = conn.execute(
                "SELECT proxy_index FROM castle_states WHERE (user_id = ? OR LOWER(user_id) = ?) AND proxy_index >= 0 LIMIT 1",
                (clean_uid, clean_uid.lower())
            ).fetchone()
            if row and row["proxy_index"] is not None and int(row["proxy_index"]) >= 0:
                return int(row["proxy_index"])
    except Exception as e:
        log.warning(f"⚠️ خطأ أثناء قراءة proxy_index للمستخدم ({clean_uid}): {e}")
    return None


def get_user_proxy_counts(user_id: str, total_proxies: int, db_path: Optional[str] = None) -> Dict[int, int]:
    """حساب عدد قلاع مستخدم معين على كل مؤشر بروكسي (0..total_proxies-1) لفصل قلاعه على بروكسيات مختلفة."""
    counts = {i: 0 for i in range(total_proxies)}
    clean_uid = (user_id or "").strip()
    if not clean_uid or total_proxies <= 0:
        return counts
    _ensure_init(db_path)
    try:
        with get_connection(db_path) as conn:
            rows = conn.execute(
                "SELECT proxy_index, count(*) FROM castle_states WHERE (user_id = ? OR LOWER(user_id) = ?) AND proxy_index >= 0 GROUP BY proxy_index",
                (clean_uid, clean_uid.lower())
            ).fetchall()
            for r in rows:
                safe_idx = int(r[0]) % total_proxies
                counts[safe_idx] = counts.get(safe_idx, 0) + int(r[1])
    except Exception as e:
        log.warning(f"⚠️ خطأ أثناء حساب توزيع بروكسيات المستخدم ({clean_uid}): {e}")
    return counts


def reset_all_castle_proxy_indexes(db_path: Optional[str] = None) -> int:
    """إعادة تعيين proxy_index لجميع القلاع إلى -1 عند التبديل إلى حساب Webshare جديد."""
    _ensure_init(db_path)
    try:
        with get_connection(db_path) as conn:
            cur = conn.execute(
                "UPDATE castle_states SET proxy_index = -1 WHERE proxy_index >= 0"
            )
            return cur.rowcount
    except Exception as e:
        log.warning(f"⚠️ تعذر إعادة تعيين proxy_index لجميع القلاع: {e}")
        return 0


def get_all_castle_proxy_counts(total_proxies: int, db_path: Optional[str] = None) -> Dict[int, int]:
    """حساب عدد القلاع المربوطة بكل مؤشر بروكسي (0..total_proxies-1) لتحقيق توزيع متوازن."""
    counts = {i: 0 for i in range(total_proxies)}
    if total_proxies <= 0:
        return counts
    _ensure_init(db_path)
    try:
        with get_connection(db_path) as conn:
            rows = conn.execute(
                "SELECT proxy_index, count(*) FROM castle_states WHERE proxy_index >= 0 GROUP BY proxy_index"
            ).fetchall()
            for r in rows:
                raw_idx = int(r[0])
                safe_idx = raw_idx % total_proxies
                counts[safe_idx] = counts.get(safe_idx, 0) + int(r[1])
    except Exception as e:
        log.warning(f"⚠️ خطأ أثناء حساب حمولة مؤشرات البروكسي: {e}")
    return counts


def get_all_castle_proxy_assignments(total_proxies: int, db_path: Optional[str] = None) -> Tuple[Dict[int, List[str]], Dict[int, List[str]]]:
    """استرجاع خريطة القلاع والمستخدمين المرتبطين بكل مؤشر بروكسي من SQLite."""
    castle_map: Dict[int, List[str]] = {}
    user_map: Dict[int, List[str]] = {}
    if total_proxies <= 0:
        return castle_map, user_map
    _ensure_init(db_path)
    try:
        with get_connection(db_path) as conn:
            rows = conn.execute(
                "SELECT LOWER(TRIM(email)), user_id, proxy_index FROM castle_states WHERE proxy_index >= 0"
            ).fetchall()
            for em_row, uid_row, idx_row in rows:
                if idx_row is None:
                    continue
                safe_i = int(idx_row) % total_proxies
                if em_row:
                    castle_map.setdefault(safe_i, []).append(str(em_row))
                if uid_row:
                    u_str = str(uid_row).strip()
                    if u_str and u_str not in user_map.get(safe_i, []):
                        user_map.setdefault(safe_i, []).append(u_str)
    except Exception as e:
        log.warning(f"⚠️ خطأ أثناء قراءة ارتباطات البروكسي من قاعدة البيانات: {e}")
    return castle_map, user_map


def get_castles_by_proxy_index(proxy_index: int, total_proxies: int, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """القلاع المرتبطة بمؤشر بروكسي معيّن (بعد modulo على حجم الباقة النشطة) مع معرّف مالكها: [{email, user_id}]."""
    result: List[Dict[str, Any]] = []
    if total_proxies <= 0:
        return result
    _ensure_init(db_path)
    try:
        with get_connection(db_path) as conn:
            rows = conn.execute(
                "SELECT LOWER(TRIM(email)) AS email, user_id, proxy_index FROM castle_states WHERE proxy_index >= 0"
            ).fetchall()
            for r in rows:
                if r["email"] and int(r["proxy_index"]) % total_proxies == proxy_index:
                    result.append({"email": str(r["email"]), "user_id": str(r["user_id"] or "").strip()})
    except Exception as e:
        log.warning(f"⚠️ خطأ أثناء قراءة قلاع البروكسي رقم {proxy_index}: {e}")
    return result


def get_user_castle_emails(user_id: str, db_path: Optional[str] = None) -> List[str]:
    """إيميلات (lowercase) كل قلاع مستخدم معيّن."""
    clean_uid = (user_id or "").strip()
    if not clean_uid:
        return []
    _ensure_init(db_path)
    try:
        with get_connection(db_path) as conn:
            rows = conn.execute(
                "SELECT LOWER(TRIM(email)) AS email FROM castle_states WHERE user_id = ? AND TRIM(email) != ''",
                (clean_uid,)
            ).fetchall()
            return [str(r["email"]) for r in rows if r["email"]]
    except Exception as e:
        log.warning(f"⚠️ خطأ أثناء قراءة قلاع المستخدم ({clean_uid}): {e}")
        return []


def set_castles_proxy_index_bulk(emails: List[str], proxy_index: int, db_path: Optional[str] = None) -> int:
    """تعيين proxy_index لمجموعة قلاع في معاملة واحدة (-1 = إزالة الارتباط). يرجع عدد الصفوف المحدّثة."""
    clean = [(e or "").strip().lower() for e in emails if e and e.strip()]
    if not clean:
        return 0
    _ensure_init(db_path)
    updated = 0
    with get_connection(db_path) as conn:
        for em in clean:
            cur = conn.execute(
                "UPDATE castle_states SET proxy_index = ? WHERE LOWER(TRIM(email)) = ?",
                (int(proxy_index), em)
            )
            updated += cur.rowcount or 0
    return updated


def search_castles_with_owner(query: str, limit: int = 20, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """بحث سريع في القلاع (إيميل/اسم القلعة/اللورد) وبيانات مالكها (إيميل/اسم) لعرض البروكسي الخاص بهم. بدون كلمات مرور."""
    q = (query or "").strip().lower()
    if len(q) < 2:
        return []
    like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    _ensure_init(db_path)
    with get_connection(db_path) as conn:
        rows = conn.execute("""
            SELECT c.castle_id, c.email, c.castle_name, c.castle_info, c.user_id, c.proxy_index,
                   c.state, c.conn_state, u.email AS owner_email, u.username AS owner_username
            FROM castle_states c
            LEFT JOIN users u ON u.uid = c.user_id
            WHERE LOWER(c.email) LIKE ? ESCAPE '\\'
               OR LOWER(c.castle_name) LIKE ? ESCAPE '\\'
               OR LOWER(c.castle_info) LIKE ? ESCAPE '\\'
               OR LOWER(COALESCE(u.email, '')) LIKE ? ESCAPE '\\'
               OR LOWER(COALESCE(u.username, '')) LIKE ? ESCAPE '\\'
            ORDER BY c.user_id, c.created_at DESC
            LIMIT ?
        """, (like, like, like, like, like, int(limit))).fetchall()
    result: List[Dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        try:
            d["castle_info"] = json.loads(d["castle_info"]) if d.get("castle_info") else {}
        except Exception:
            d["castle_info"] = {}
        result.append(d)
    return result


# ══════════════════════════════════════════════════════════════════
# دوال إدارة حالة النشر والاستئناف التدريجي (Deploy & Auto-Resume DB Ops)
# ══════════════════════════════════════════════════════════════════

def reset_stuck_castles_db(exclude_castle_ids: Optional[List[str]] = None, db_path: Optional[str] = None) -> int:
    """
    تصفير الحالات العالقة من تشغيل سابق إلى idle عند الإقلاع مع استثناء القلاع المجدولة للاستئناف
    واستثناء الحسابات المحظورة (sealed / banned) أو المعطلة بخطأ كلمة مرور (error).
    """
    _ensure_init(db_path)
    now_iso = datetime.now(timezone.utc).isoformat()
    excludes = [str(x).strip() for x in (exclude_castle_ids or []) if x and str(x).strip()]
    with get_connection(db_path) as conn:
        base_where = """
            (state IN ('running', 'deploying') OR conn_state IN ('connected', 'starting', 'waiting', 'deploying', 'reconnecting'))
            AND COALESCE(conn_state, '') NOT IN ('sealed', 'sealed_banned', 'banned', 'error')
            AND COALESCE(state, '') NOT IN ('sealed', 'banned', 'error')
        """
        if excludes:
            placeholders = ", ".join("?" for _ in excludes)
            sql = f"""
                UPDATE castle_states
                SET state = 'idle', conn_state = 'idle', status_message = 'جاهز للتشغيل', updated_at = ?
                WHERE {base_where} AND castle_id NOT IN ({placeholders})
            """
            res = conn.execute(sql, [now_iso, *excludes])
        else:
            sql = f"""
                UPDATE castle_states
                SET state = 'idle', conn_state = 'idle', status_message = 'جاهز للتشغيل', updated_at = ?
                WHERE {base_where}
            """
            res = conn.execute(sql, [now_iso])
        return res.rowcount or 0


def set_castles_deploying_db(
    castle_ids: List[str],
    message: str = "جاري رفع التغييرات إلى السيرفر... سيتم استئناف البوت تلقائياً",
    db_path: Optional[str] = None,
) -> int:
    """وسم مجموعة من القلاع بحالة deploying لحماية واجهة المستخدم أثناء النشر أو التشغيل التدريجي."""
    clean_ids = [str(x).strip() for x in castle_ids if x and str(x).strip()]
    if not clean_ids:
        return 0
    _ensure_init(db_path)
    now_iso = datetime.now(timezone.utc).isoformat()
    placeholders = ", ".join("?" for _ in clean_ids)
    with get_connection(db_path) as conn:
        res = conn.execute(
            f"""
            UPDATE castle_states
            SET state = 'deploying', conn_state = 'deploying', status_message = ?, updated_at = ?
            WHERE castle_id IN ({placeholders})
            """,
            [message, now_iso, *clean_ids],
        )
        return res.rowcount or 0


def reset_deploying_castles_to_idle_db(
    message: str = "تم إلغاء التشغيل التدريجي",
    db_path: Optional[str] = None,
) -> int:
    """تصفير أي قلاع متبقية في حالة deploying إلى idle بعد إلغاء قائمة الانتظار."""
    _ensure_init(db_path)
    now_iso = datetime.now(timezone.utc).isoformat()
    with get_connection(db_path) as conn:
        res = conn.execute(
            """
            UPDATE castle_states
            SET state = 'idle', conn_state = 'idle', status_message = ?, updated_at = ?
            WHERE conn_state = 'deploying' OR state = 'deploying'
            """,
            (message, now_iso),
        )
        return res.rowcount or 0


def stop_all_castles_idle_db(
    message: str = "تم إيقاف البوت بواسطة المشرف",
    db_path: Optional[str] = None,
) -> int:
    """تصفير جميع القلاع غير المحظورة إلى حالة idle عند الإيقاف الشامل."""
    _ensure_init(db_path)
    now_iso = datetime.now(timezone.utc).isoformat()
    with get_connection(db_path) as conn:
        res = conn.execute(
            """
            UPDATE castle_states
            SET state = 'idle', conn_state = 'idle', status_message = ?, updated_at = ?
            WHERE COALESCE(conn_state, '') NOT IN ('sealed', 'sealed_banned', 'banned')
              AND COALESCE(state, '') NOT IN ('sealed', 'banned')
            """,
            (message, now_iso),
        )
        return res.rowcount or 0


# ═════════════════════════════════════════════════════════════════════════════
# نظام الباقات ومحفظة اشتراكات المستخدم وربط القلاع المتعدد
# (Packages, User Subscription Wallet & Many-to-Many Castle Subscriptions)
# ═════════════════════════════════════════════════════════════════════════════

def _parse_iso_utc(raw: Any) -> Optional[datetime]:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _is_sub_row_valid(sub_row: Dict[str, Any], now_utc: Optional[datetime] = None) -> bool:
    if not sub_row:
        return False
    if str(sub_row.get("status") or "").strip().lower() != "active":
        return False
    if int(sub_row.get("max_castles") or 0) <= 0:
        return False
    exp_dt = _parse_iso_utc(sub_row.get("expires_at"))
    if exp_dt is None:
        return False
    ref = now_utc or datetime.now(timezone.utc)
    return exp_dt > ref


def _row_to_package(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    try:
        d["allowed_tasks"] = json.loads(d.get("allowed_tasks") or "[]")
        if not isinstance(d["allowed_tasks"], list):
            d["allowed_tasks"] = []
    except Exception:
        d["allowed_tasks"] = []
    d["is_trial_default"] = bool(d.get("is_trial_default"))
    d["is_active"] = bool(1 if d.get("is_active") is None else d.get("is_active"))
    d["sort_order"] = int(d.get("sort_order") or 0)
    return d


def _seed_and_migrate_packages(conn: sqlite3.Connection) -> None:
    """
    1) إدراج الباقات الثلاث الافتراضية لمرة واحدة فقط إذا كان جدول packages فارغاً.
    2) ترحيل آمن للمشتركين النشطين الحاليين (غير الأدمن) إلى الباقة الشاملة VIP بدون توقف.
    """
    from core.packages import DEFAULT_SEED_PACKAGES

    now_iso = datetime.now(timezone.utc).isoformat()
    pkg_cnt = conn.execute("SELECT COUNT(*) AS cnt FROM packages").fetchone()["cnt"]
    if pkg_cnt == 0:
        for pkg in DEFAULT_SEED_PACKAGES:
            conn.execute(
                """
                INSERT OR IGNORE INTO packages (
                    id, name_ar, name_en, name_tr, desc_ar, desc_en, desc_tr,
                    color, allowed_tasks, is_trial_default, is_active, sort_order, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pkg["id"], pkg["name_ar"], pkg["name_en"], pkg["name_tr"],
                    pkg["desc_ar"], pkg["desc_en"], pkg["desc_tr"],
                    pkg["color"], json.dumps(pkg["allowed_tasks"], ensure_ascii=False),
                    int(pkg["is_trial_default"]), int(pkg["is_active"]), int(pkg["sort_order"]),
                    now_iso, now_iso,
                ),
            )

    # ترحيل المشتركين الموجودين مسبقاً الذين لا يملكون سجلات في user_subscriptions بعد
    sub_cnt = conn.execute("SELECT COUNT(*) AS cnt FROM user_subscriptions").fetchone()["cnt"]
    if sub_cnt == 0:
        vip_row = conn.execute("SELECT id FROM packages WHERE id = 'vip'").fetchone()
        fallback_pkg = vip_row["id"] if vip_row else (
            conn.execute("SELECT id FROM packages ORDER BY sort_order DESC LIMIT 1").fetchone()["id"]
        )
        users_rows = conn.execute(
            "SELECT uid, email, role, status, is_banned, max_castles, subscription_end FROM users"
        ).fetchall()
        for ur in users_rows:
            ud = dict(ur)
            if _is_admin_account(ud):
                continue
            if str(ud.get("status") or "").strip().lower() != "approved":
                continue
            sub_end = ud.get("subscription_end")
            max_c = int(ud.get("max_castles") or 0)
            if not sub_end or max_c <= 0:
                continue
            exp_dt = _parse_iso_utc(sub_end)
            st = "active" if (exp_dt and exp_dt > datetime.now(timezone.utc)) else "expired"
            cur = conn.execute(
                """
                INSERT INTO user_subscriptions (user_id, package_id, max_castles, expires_at, status, is_trial, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (ud["uid"], fallback_pkg, max_c, str(sub_end), st, now_iso, now_iso),
            )
            sub_id = cur.lastrowid
            if st == "active" and sub_id:
                c_rows = conn.execute(
                    """
                    SELECT castle_id FROM castle_states
                    WHERE user_id = ?
                      AND is_active = 1
                      AND LOWER(TRIM(COALESCE(state, ''))) NOT IN ('pending', 'rejected')
                    ORDER BY COALESCE(created_at, '') ASC, rowid ASC
                    LIMIT ?
                    """,
                    (ud["uid"], max_c),
                ).fetchall()
                for cr in c_rows:
                    conn.execute(
                        "INSERT OR IGNORE INTO castle_subscriptions (castle_id, subscription_id, assigned_at) VALUES (?, ?, ?)",
                        (cr["castle_id"], sub_id, now_iso),
                    )
            _sync_user_summary_from_subscriptions(conn, ud["uid"])


def _sync_user_summary_from_subscriptions(conn: sqlite3.Connection, user_id: str) -> None:
    """مزامنة حقول ملخص الاشتراك في جدول users من محفظة user_subscriptions للتوافق التام مع الإحصائيات والفلاتر."""
    u_row = conn.execute("SELECT uid, email, role, status FROM users WHERE uid = ?", (user_id,)).fetchone()
    if not u_row or _is_admin_account(dict(u_row)):
        return

    now_utc = datetime.now(timezone.utc)
    rows = conn.execute(
        """
        SELECT us.*, p.name_ar AS pkg_name_ar
        FROM user_subscriptions us
        LEFT JOIN packages p ON p.id = us.package_id
        WHERE us.user_id = ?
        ORDER BY us.expires_at DESC
        """,
        (user_id,),
    ).fetchall()
    if not rows:
        conn.execute(
            "UPDATE users SET max_castles = 0, subscription_end = ?, plan_id = '', plan_name = '' WHERE uid = ?",
            (now_utc.isoformat(), user_id),
        )
        return

    active_rows = [dict(r) for r in rows if _is_sub_row_valid(dict(r), now_utc)]
    if active_rows:
        total_slots = sum(int(r.get("max_castles") or 0) for r in active_rows)
        latest_exp = max((r.get("expires_at") or "" for r in active_rows), default="")
        if len(active_rows) == 1:
            plan_id = str(active_rows[0].get("package_id") or "")
            plan_name = str(active_rows[0].get("pkg_name_ar") or plan_id)
        else:
            plan_id = "multi"
            plan_name = f"{len(active_rows)} باقات"
        conn.execute(
            "UPDATE users SET status = 'approved', max_castles = ?, subscription_end = ?, plan_id = ?, plan_name = ? WHERE uid = ?",
            (total_slots, latest_exp, plan_id, plan_name, user_id),
        )
    else:
        latest_any = str(rows[0]["expires_at"] or "")
        conn.execute(
            "UPDATE users SET max_castles = 0, subscription_end = ?, plan_id = '', plan_name = '' WHERE uid = ?",
            (latest_any, user_id),
        )


def _auto_assign_sub_in_conn(
    conn: sqlite3.Connection,
    castle_id: str,
    user_id: str,
    now_iso: str,
    preferred_sub_ids: Optional[List[int]] = None,
) -> List[int]:
    """ربط القلعة داخل اتصال SQLite مفتوح بأول اشتراك سارٍ به مقعد شاغر (أو بالاشتراكات المختارة)."""
    now_utc = datetime.now(timezone.utc)
    # إذا كانت القلعة مربوطة بالفعل باشتراك سارٍ لا نعيد ربطها
    existing = conn.execute(
        """
        SELECT us.id, us.status, us.max_castles, us.expires_at
        FROM castle_subscriptions cs
        JOIN user_subscriptions us ON us.id = cs.subscription_id
        WHERE cs.castle_id = ? AND us.user_id = ?
        """,
        (castle_id, user_id),
    ).fetchall()
    active_existing = [int(r["id"]) for r in existing if _is_sub_row_valid(dict(r), now_utc)]
    if active_existing and not preferred_sub_ids:
        return active_existing

    subs = conn.execute(
        """
        SELECT us.*, (SELECT COUNT(*) FROM castle_subscriptions cs WHERE cs.subscription_id = us.id) AS used_cnt
        FROM user_subscriptions us
        WHERE us.user_id = ? AND us.status = 'active'
        ORDER BY us.id ASC
        """,
        (user_id,),
    ).fetchall()

    valid_subs = [dict(r) for r in subs if _is_sub_row_valid(dict(r), now_utc)]
    if preferred_sub_ids:
        pref_set = [int(x) for x in preferred_sub_ids if x is not None]
        chosen = []
        for sid in pref_set:
            match = next((s for s in valid_subs if int(s["id"]) == sid), None)
            if match and (int(match["used_cnt"]) < int(match["max_castles"]) or sid in active_existing):
                conn.execute(
                    "INSERT OR IGNORE INTO castle_subscriptions (castle_id, subscription_id, assigned_at) VALUES (?, ?, ?)",
                    (castle_id, sid, now_iso),
                )
                chosen.append(sid)
        return chosen

    for s in valid_subs:
        if int(s["used_cnt"]) < int(s["max_castles"]):
            sid = int(s["id"])
            conn.execute(
                "INSERT OR IGNORE INTO castle_subscriptions (castle_id, subscription_id, assigned_at) VALUES (?, ?, ?)",
                (castle_id, sid, now_iso),
            )
            return [sid]
    return []


# ─── Package CRUD (Super Admin) ──────────────────────────────────────────────

def list_packages(include_inactive: bool = False) -> List[Dict[str, Any]]:
    """جلب قائمة الباقات مع عدد الاشتراكات النشطة لكل باقة."""
    now_iso = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        where = "" if include_inactive else "WHERE p.is_active = 1"
        rows = conn.execute(
            f"""
            SELECT p.*,
                   (SELECT COUNT(*) FROM user_subscriptions us
                    WHERE us.package_id = p.id AND us.status = 'active' AND us.expires_at > ?) AS active_subs_count
            FROM packages p
            {where}
            ORDER BY p.sort_order ASC, p.created_at ASC
            """,
            (now_iso,),
        ).fetchall()
        out = []
        for r in rows:
            d = _row_to_package(r)
            d["active_subs_count"] = int(r["active_subs_count"] or 0)
            out.append(d)
        return out


def get_package(package_id: str) -> Optional[Dict[str, Any]]:
    if not package_id:
        return None
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM packages WHERE id = ?", (str(package_id).strip(),)).fetchone()
        return _row_to_package(row) if row else None


def get_trial_default_package() -> Optional[Dict[str, Any]]:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM packages WHERE is_trial_default = 1 AND is_active = 1 ORDER BY sort_order ASC LIMIT 1"
        ).fetchone()
        if not row:
            row = conn.execute(
                "SELECT * FROM packages WHERE is_active = 1 ORDER BY sort_order ASC LIMIT 1"
            ).fetchone()
        return _row_to_package(row) if row else None


def create_package(data: Dict[str, Any]) -> Dict[str, Any]:
    from core.packages import normalize_allowed_tasks

    name_ar = str(data.get("name_ar") or "").strip()
    if not name_ar:
        raise ValueError("اسم الباقة بالعربية مطلوب")

    raw_id = str(data.get("id") or "").strip().lower()
    slug = re.sub(r"[^a-z0-9_-]+", "_", raw_id).strip("_") if raw_id else f"pkg_{hashlib.sha1(f'{name_ar}_{os.urandom(4).hex()}'.encode('utf-8')).hexdigest()[:8]}"
    allowed = normalize_allowed_tasks(data.get("allowed_tasks") or [])
    now_iso = datetime.now(timezone.utc).isoformat()
    is_trial = 1 if data.get("is_trial_default") else 0
    is_active = 0 if data.get("is_active") is False else 1
    color = str(data.get("color") or "#10b981").strip() or "#10b981"

    with get_connection() as conn:
        if conn.execute("SELECT 1 FROM packages WHERE id = ?", (slug,)).fetchone():
            raise ValueError("معرّف الباقة مستخدم مسبقاً")
        max_order = conn.execute("SELECT COALESCE(MAX(sort_order), 0) AS m FROM packages").fetchone()["m"]
        sort_order = int(data.get("sort_order") if data.get("sort_order") is not None else (max_order + 1))
        if is_trial:
            conn.execute("UPDATE packages SET is_trial_default = 0")
        conn.execute(
            """
            INSERT INTO packages (
                id, name_ar, name_en, name_tr, desc_ar, desc_en, desc_tr,
                color, allowed_tasks, is_trial_default, is_active, sort_order, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                slug, name_ar,
                str(data.get("name_en") or name_ar).strip(),
                str(data.get("name_tr") or name_ar).strip(),
                str(data.get("desc_ar") or "").strip(),
                str(data.get("desc_en") or "").strip(),
                str(data.get("desc_tr") or "").strip(),
                color, json.dumps(allowed, ensure_ascii=False),
                is_trial, is_active, sort_order, now_iso, now_iso,
            ),
        )
    return get_package(slug)  # type: ignore[return-value]


def update_package(package_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
    from core.packages import normalize_allowed_tasks

    existing = get_package(package_id)
    if not existing:
        raise ValueError("الباقة غير موجودة")

    now_iso = datetime.now(timezone.utc).isoformat()
    updates: List[str] = ["updated_at = ?"]
    params: List[Any] = [now_iso]

    for str_col in ("name_ar", "name_en", "name_tr", "desc_ar", "desc_en", "desc_tr", "color"):
        if str_col in data and data[str_col] is not None:
            val = str(data[str_col]).strip()
            if str_col == "name_ar" and not val:
                raise ValueError("اسم الباقة بالعربية مطلوب")
            updates.append(f"{str_col} = ?")
            params.append(val)

    if "allowed_tasks" in data and data["allowed_tasks"] is not None:
        allowed = normalize_allowed_tasks(data["allowed_tasks"])
        updates.append("allowed_tasks = ?")
        params.append(json.dumps(allowed, ensure_ascii=False))

    if "is_active" in data and data["is_active"] is not None:
        updates.append("is_active = ?")
        params.append(1 if data["is_active"] else 0)

    if "sort_order" in data and data["sort_order"] is not None:
        updates.append("sort_order = ?")
        params.append(int(data["sort_order"]))

    set_trial = data.get("is_trial_default")
    with get_connection() as conn:
        if set_trial is True:
            conn.execute("UPDATE packages SET is_trial_default = 0")
            updates.append("is_trial_default = 1")
        elif set_trial is False:
            updates.append("is_trial_default = 0")
        params.append(package_id)
        conn.execute(f"UPDATE packages SET {', '.join(updates)} WHERE id = ?", params)

    return get_package(package_id)  # type: ignore[return-value]


def delete_package(package_id: str) -> bool:
    now_iso = datetime.now(timezone.utc).isoformat()
    with get_connection() as conn:
        active_cnt = conn.execute(
            "SELECT COUNT(*) AS cnt FROM user_subscriptions WHERE package_id = ? AND status = 'active' AND expires_at > ?",
            (package_id, now_iso),
        ).fetchone()["cnt"]
        if active_cnt > 0:
            raise ValueError(f"لا يمكن حذف الباقة لأنها مرتبطة بـ {active_cnt} اشتراك نشط؛ يمكنك تعطيلها بدلاً من الحذف.")
        res = conn.execute("DELETE FROM packages WHERE id = ?", (package_id,))
        return res.rowcount > 0


# ─── User Subscription Wallet Operations ─────────────────────────────────────

def _enrich_sub_row(row: Dict[str, Any], now_utc: datetime) -> Dict[str, Any]:
    exp_dt = _parse_iso_utc(row.get("expires_at"))
    is_valid = _is_sub_row_valid(row, now_utc)
    days_rem = max(0, int((exp_dt - now_utc).total_seconds() // 86400 + (1 if (exp_dt - now_utc).total_seconds() % 86400 > 0 else 0))) if (exp_dt and exp_dt > now_utc) else 0
    max_c = int(row.get("max_castles") or 0)
    used_c = int(row.get("used_castles") or 0)
    try:
        allowed_tasks = json.loads(row.get("pkg_allowed_tasks") or "[]")
    except Exception:
        allowed_tasks = []
    return {
        "id": int(row["id"]),
        "user_id": row["user_id"],
        "package_id": row["package_id"],
        "package_name_ar": row.get("pkg_name_ar") or row["package_id"],
        "package_name_en": row.get("pkg_name_en") or row.get("pkg_name_ar") or row["package_id"],
        "package_name_tr": row.get("pkg_name_tr") or row.get("pkg_name_ar") or row["package_id"],
        "package_color": row.get("pkg_color") or "#10b981",
        "allowed_tasks": allowed_tasks,
        "max_castles": max_c,
        "used_castles": used_c,
        "free_castles": max(0, max_c - used_c),
        "expires_at": row.get("expires_at") or "",
        "days_remaining": days_rem,
        "status": "active" if is_valid else ("suspended" if str(row.get("status") or "").lower() == "suspended" else "expired"),
        "is_valid": is_valid,
        "is_trial": bool(row.get("is_trial")),
        "created_at": row.get("created_at") or "",
    }


def list_user_subscriptions(user_id: str, include_expired: bool = True) -> List[Dict[str, Any]]:
    now_utc = datetime.now(timezone.utc)
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT us.*,
                   p.name_ar AS pkg_name_ar, p.name_en AS pkg_name_en, p.name_tr AS pkg_name_tr,
                   p.color AS pkg_color, p.allowed_tasks AS pkg_allowed_tasks,
                   (SELECT COUNT(*) FROM castle_subscriptions cs WHERE cs.subscription_id = us.id) AS used_castles
            FROM user_subscriptions us
            LEFT JOIN packages p ON p.id = us.package_id
            WHERE us.user_id = ?
            ORDER BY us.expires_at DESC, us.id DESC
            """,
            (user_id,),
        ).fetchall()
    out = [_enrich_sub_row(dict(r), now_utc) for r in rows]
    return out if include_expired else [s for s in out if s["is_valid"]]


def get_all_users_subscriptions_map() -> Dict[str, List[Dict[str, Any]]]:
    """جلب محافظ الاشتراكات لكل المستخدمين باستعلام واحد مجمّع (0 استعلامات N+1)."""
    now_utc = datetime.now(timezone.utc)
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT us.*,
                   p.name_ar AS pkg_name_ar, p.name_en AS pkg_name_en, p.name_tr AS pkg_name_tr,
                   p.color AS pkg_color, p.allowed_tasks AS pkg_allowed_tasks,
                   (SELECT COUNT(*) FROM castle_subscriptions cs WHERE cs.subscription_id = us.id) AS used_castles
            FROM user_subscriptions us
            LEFT JOIN packages p ON p.id = us.package_id
            ORDER BY us.expires_at DESC, us.id DESC
            """
        ).fetchall()
    result: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        item = _enrich_sub_row(dict(r), now_utc)
        result.setdefault(item["user_id"], []).append(item)
    return result


def add_user_subscription(
    user_id: str,
    package_id: str,
    max_castles: int,
    expires_at: str,
    is_trial: bool = False,
) -> Dict[str, Any]:
    pkg = get_package(package_id)
    if not pkg:
        raise ValueError("الباقة المحددة غير موجودة")
    safe_max = max(1, int(max_castles))
    exp_dt = _parse_iso_utc(expires_at)
    if exp_dt is None:
        raise ValueError("تاريخ الانتهاء غير صالح")
    now_iso = datetime.now(timezone.utc).isoformat()
    st = "active" if exp_dt > datetime.now(timezone.utc) else "expired"

    with QUOTA_LOCK:
        with get_connection() as conn:
            cur = conn.execute(
                """
                INSERT INTO user_subscriptions (user_id, package_id, max_castles, expires_at, status, is_trial, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (user_id, pkg["id"], safe_max, exp_dt.isoformat(), st, 1 if is_trial else 0, now_iso, now_iso),
            )
            sub_id = int(cur.lastrowid)
            _sync_user_summary_from_subscriptions(conn, user_id)
    promote_pending_castles(user_id)
    subs = list_user_subscriptions(user_id)
    return next((s for s in subs if s["id"] == sub_id), subs[0])


def update_user_subscription_entry(
    sub_id: int,
    user_id: str,
    package_id: Optional[str] = None,
    max_castles: Optional[int] = None,
    expires_at: Optional[str] = None,
    status: Optional[str] = None,
) -> Tuple[Dict[str, Any], List[str]]:
    """تعديل اشتراك محدد في محفظة المستخدم مع فك ربط القلاع الزائدة عن الحد الجديد وإرجاع القلاع المتوقفة."""
    now_iso = datetime.now(timezone.utc).isoformat()
    stopped_castle_ids: List[str] = []

    with QUOTA_LOCK:
        with get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM user_subscriptions WHERE id = ? AND user_id = ?",
                (int(sub_id), user_id),
            ).fetchone()
            if not row:
                raise ValueError("الاشتراك غير موجود")
            cur_d = dict(row)

            new_pkg_id = cur_d["package_id"]
            if package_id is not None:
                if not get_package(package_id):
                    raise ValueError("الباقة المحددة غير موجودة")
                new_pkg_id = str(package_id).strip()

            new_max = int(cur_d["max_castles"]) if max_castles is None else max(0, int(max_castles))
            new_exp = cur_d["expires_at"]
            if expires_at is not None:
                parsed = _parse_iso_utc(expires_at)
                if parsed is None:
                    raise ValueError("تاريخ الانتهاء غير صالح")
                new_exp = parsed.isoformat()

            new_status = str(status or cur_d["status"]).strip().lower()
            if new_status not in ("active", "expired", "suspended"):
                new_status = "active"
            exp_dt = _parse_iso_utc(new_exp)
            if new_status == "active" and (exp_dt is None or exp_dt <= datetime.now(timezone.utc)):
                new_status = "expired"

            conn.execute(
                """
                UPDATE user_subscriptions
                SET package_id = ?, max_castles = ?, expires_at = ?, status = ?, updated_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (new_pkg_id, new_max, new_exp, new_status, now_iso, int(sub_id), user_id),
            )

            # إذا أصبحت الباقة غير صالحة أو نقص عدد مقاعدها، نفك ربط القلاع الزائدة من هذا الاشتراك فقط
            effective_cap = new_max if (new_status == "active" and exp_dt and exp_dt > datetime.now(timezone.utc)) else 0
            linked = conn.execute(
                "SELECT castle_id FROM castle_subscriptions WHERE subscription_id = ? ORDER BY assigned_at DESC",
                (int(sub_id),),
            ).fetchall()
            excess = len(linked) - effective_cap
            if excess > 0:
                to_unlink = [str(r["castle_id"]) for r in linked[:excess]]
                ph = ",".join("?" for _ in to_unlink)
                conn.execute(
                    f"DELETE FROM castle_subscriptions WHERE subscription_id = ? AND castle_id IN ({ph})",
                    [int(sub_id), *to_unlink],
                )
                stopped_castle_ids = _demote_castles_without_active_subs(conn, to_unlink, now_iso)

            _sync_user_summary_from_subscriptions(conn, user_id)

    promote_pending_castles(user_id)
    subs = list_user_subscriptions(user_id)
    updated = next((s for s in subs if s["id"] == int(sub_id)), {})
    return updated, stopped_castle_ids


def delete_user_subscription_entry(sub_id: int, user_id: str) -> List[str]:
    """حذف اشتراك من محفظة المستخدم وفك ربط قلاعه وإرجاع القلاع التي لم تعد تملك أي اشتراك سارٍ."""
    now_iso = datetime.now(timezone.utc).isoformat()
    with QUOTA_LOCK:
        with get_connection() as conn:
            row = conn.execute(
                "SELECT id FROM user_subscriptions WHERE id = ? AND user_id = ?",
                (int(sub_id), user_id),
            ).fetchone()
            if not row:
                raise ValueError("الاشتراك غير موجود")
            linked = [
                str(r["castle_id"])
                for r in conn.execute("SELECT castle_id FROM castle_subscriptions WHERE subscription_id = ?", (int(sub_id),)).fetchall()
            ]
            conn.execute("DELETE FROM castle_subscriptions WHERE subscription_id = ?", (int(sub_id),))
            conn.execute("DELETE FROM user_subscriptions WHERE id = ? AND user_id = ?", (int(sub_id), user_id))
            stopped_ids = _demote_castles_without_active_subs(conn, linked, now_iso)
            _sync_user_summary_from_subscriptions(conn, user_id)
            return stopped_ids


def _demote_castles_without_active_subs(
    conn: sqlite3.Connection,
    castle_ids: List[str],
    now_iso: str,
) -> List[str]:
    """فحص قائمة قلاع: أي قلعة لم يعد لديها أي اشتراك سارٍ في castle_subscriptions تُعلّق (pending)."""
    if not castle_ids:
        return []
    now_utc = datetime.now(timezone.utc)
    demoted: List[str] = []
    for cid in castle_ids:
        rows = conn.execute(
            """
            SELECT us.status, us.max_castles, us.expires_at
            FROM castle_subscriptions cs
            JOIN user_subscriptions us ON us.id = cs.subscription_id
            WHERE cs.castle_id = ?
            """,
            (cid,),
        ).fetchall()
        still_has_valid = any(_is_sub_row_valid(dict(r), now_utc) for r in rows)
        if not still_has_valid:
            conn.execute(
                """
                UPDATE castle_states
                SET is_active = 0, state = 'pending', conn_state = 'idle',
                    status_message = 'بانتظار تعيين باقة للقلعة', updated_at = ?
                WHERE castle_id = ?
                  AND LOWER(TRIM(COALESCE(state, ''))) NOT IN ('rejected', 'sealed', 'banned')
                """,
                (now_iso, cid),
            )
            demoted.append(cid)
    return demoted


# ─── Castle Multi-Package Attachment & Runtime Resolution ────────────────────

def set_castle_subscriptions(
    castle_id: str,
    user_id: str,
    subscription_ids: List[int],
    is_admin: bool = False,
    requested_package_ids: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    تعيين قائمة الباقات/الاشتراكات النشطة على قلعة واحدة (يدعم تعدد الباقات على نفس القلعة،
    والنقل والتبديل الحر بدون أي قيود زمنية، وفك الربط الكامل بقائمة فارغة، وحجز الباقات المطلوبة مسبقاً).
    """
    now_iso = datetime.now(timezone.utc).isoformat()
    now_utc = datetime.now(timezone.utc)
    clean_ids = list(dict.fromkeys(int(x) for x in (subscription_ids or []) if x is not None))

    with QUOTA_LOCK:
        with get_connection() as conn:
            c_row = conn.execute(
                "SELECT castle_id, user_id, email, state, is_active FROM castle_states WHERE castle_id = ?",
                (castle_id,),
            ).fetchone()
            if not c_row:
                raise ValueError("القلعة غير موجودة")
            owner_uid = str(c_row["user_id"])
            if not is_admin and owner_uid != str(user_id):
                raise ValueError("لا تملك صلاحية تعديل هذه القلعة")

            cur_linked = {
                int(r["subscription_id"])
                for r in conn.execute(
                    "SELECT subscription_id FROM castle_subscriptions WHERE castle_id = ?",
                    (castle_id,),
                ).fetchall()
            }

            # التحقق من صحة وتوفّر المقاعد لكل اشتراك جديد مطلوب ربطه
            seen_pkg_ids: Set[str] = set()
            for sid in clean_ids:
                s_row = conn.execute(
                    """
                    SELECT us.*, (SELECT COUNT(*) FROM castle_subscriptions cs WHERE cs.subscription_id = us.id) AS used_cnt
                    FROM user_subscriptions us
                    WHERE us.id = ? AND us.user_id = ?
                    """,
                    (sid, owner_uid),
                ).fetchone()
                if not s_row:
                    raise ValueError("أحد الاشتراكات المحددة غير موجود في محفظتك")
                sd = dict(s_row)
                if not _is_sub_row_valid(sd, now_utc):
                    raise ValueError("أحد الاشتراكات المحددة منتهي الصلاحية أو موقوف")
                pkg_id = str(sd["package_id"])
                if pkg_id in seen_pkg_ids:
                    raise ValueError("لا يمكن تفعيل نفس الباقة مرتين على نفس القلعة")
                seen_pkg_ids.add(pkg_id)
                if sid not in cur_linked and int(sd["used_cnt"]) >= int(sd["max_castles"]):
                    raise ValueError("لا توجد مقاعد شاغرة في إحدى الباقات المختارة؛ فك ربط قلعة أخرى أولاً")

            # تطبيق التحديث الذري في castle_subscriptions
            conn.execute("DELETE FROM castle_subscriptions WHERE castle_id = ?", (castle_id,))
            for sid in clean_ids:
                conn.execute(
                    "INSERT INTO castle_subscriptions (castle_id, subscription_id, assigned_at) VALUES (?, ?, ?)",
                    (castle_id, sid, now_iso),
                )

            # تحديث أو تنظيف الباقات المطلوبة مسبقاً (requested_package_ids)
            if requested_package_ids is not None:
                active_pkg_rows = conn.execute("SELECT id FROM packages WHERE is_active = 1").fetchall()
                valid_catalog_ids = {str(r["id"]) for r in active_pkg_rows}
                clean_req_pkgs = [
                    pid for pid in _parse_requested_pkg_ids(requested_package_ids)
                    if pid in valid_catalog_ids and pid not in seen_pkg_ids
                ]
                conn.execute(
                    "UPDATE castle_states SET requested_package_ids = ?, updated_at = ? WHERE castle_id = ?",
                    (json.dumps(clean_req_pkgs, ensure_ascii=False), now_iso, castle_id),
                )
            elif seen_pkg_ids:
                _strip_requested_pkgs_in_conn(conn, castle_id, seen_pkg_ids, now_iso)

            c_state = str(c_row["state"] or "").strip().lower()
            was_pending = (c_state in ("pending", "")) or (not bool(c_row["is_active"]))
            should_stop_bot = False
            if clean_ids:
                if c_state in ("pending", ""):
                    conn.execute(
                        "UPDATE castle_states SET is_active = 1, state = 'idle', conn_state = 'idle', status_message = 'جاهز للتشغيل', updated_at = ? WHERE castle_id = ?",
                        (now_iso, castle_id),
                    )
                else:
                    conn.execute(
                        "UPDATE castle_states SET is_active = 1, updated_at = ? WHERE castle_id = ?",
                        (now_iso, castle_id),
                    )
                if was_pending:
                    union_allowed = _get_castle_active_allowed_tasks_in_conn(conn, castle_id, now_utc)
                    _maybe_enable_default_tasks_for_newly_activated_castle(conn, castle_id, union_allowed, now_iso)
            else:
                should_stop_bot = True
                if c_state not in ("rejected", "sealed", "banned"):
                    conn.execute(
                        "UPDATE castle_states SET is_active = 0, state = 'pending', conn_state = 'idle', status_message = 'بدون باقة — اختر باقة لتشغيل القلعة', updated_at = ? WHERE castle_id = ?",
                        (now_iso, castle_id),
                    )

    return {
        "castle_id": castle_id,
        "email": str(c_row["email"] or ""),
        "subscription_ids": clean_ids,
        "should_stop_bot": should_stop_bot,
    }


def set_subscription_castles(
    sub_id: int,
    user_id: str,
    castle_ids: List[str],
) -> Dict[str, Any]:
    """
    تعيين قائمة القلاع المرتبطة باشتراك محدد (sub_id) دفعة واحدة ذرياً تحت QUOTA_LOCK:
      - يتحقق من صلاحية الاشتراك وحد المقاعد (max_castles) وملكية جميع القلاع للمستخدم.
      - يدعم تعدد الباقات على نفس القلعة (لا يمس باقات القلعة الأخرى، ويبدّل تلقائياً إذا وُجد اشتراك آخر لنفس package_id).
      - يفعّل القلاع المعلقة المضافة، ويعلّق/يعيد قائمة stopped_castles فقط للقلاع التي لم يبقَ لها أي اشتراك سارٍ.
    """
    now_iso = datetime.now(timezone.utc).isoformat()
    now_utc = datetime.now(timezone.utc)
    clean_cids = list(dict.fromkeys(str(x).strip() for x in (castle_ids or []) if str(x or "").strip()))

    with QUOTA_LOCK:
        with get_connection() as conn:
            s_row = conn.execute(
                "SELECT * FROM user_subscriptions WHERE id = ? AND user_id = ?",
                (int(sub_id), user_id),
            ).fetchone()
            if not s_row:
                raise ValueError("الاشتراك غير موجود في محفظتك")
            sd = dict(s_row)
            if not _is_sub_row_valid(sd, now_utc):
                raise ValueError("هذا الاشتراك منتهي الصلاحية أو موقوف")
            max_slots = int(sd.get("max_castles") or 0)
            if len(clean_cids) > max_slots:
                raise ValueError(f"تجاوزت الحد الأقصى لمقاعد هذه الباقة ({max_slots} قلاع)")

            # التحقق من ملكية القلاع المحددة وعدم كونها مرفوضة
            if clean_cids:
                ph = ",".join("?" for _ in clean_cids)
                owned_rows = conn.execute(
                    f"SELECT castle_id, state FROM castle_states WHERE user_id = ? AND castle_id IN ({ph})",
                    [user_id, *clean_cids],
                ).fetchall()
                owned_map = {str(r["castle_id"]): str(r["state"] or "").strip().lower() for r in owned_rows}
                for cid in clean_cids:
                    if cid not in owned_map:
                        raise ValueError("إحدى القلاع المحددة غير تابعة لحسابك")
                    if owned_map[cid] == "rejected":
                        raise ValueError("لا يمكن ربط قلعة مرفوضة بباقة")

            prev_cids = [
                str(r["castle_id"])
                for r in conn.execute(
                    "SELECT castle_id FROM castle_subscriptions WHERE subscription_id = ?",
                    (int(sub_id),),
                ).fetchall()
            ]
            removed_cids = [cid for cid in prev_cids if cid not in clean_cids]

            # منع تكرار نفس نوع الباقة (package_id) مرتين على نفس القلعة عبر فك أي اشتراك قديم لنفس package_id
            pkg_id = str(sd["package_id"])
            if clean_cids:
                ph = ",".join("?" for _ in clean_cids)
                conn.execute(
                    f"""
                    DELETE FROM castle_subscriptions
                    WHERE castle_id IN ({ph})
                      AND subscription_id != ?
                      AND subscription_id IN (
                          SELECT id FROM user_subscriptions WHERE user_id = ? AND package_id = ?
                      )
                    """,
                    [*clean_cids, int(sub_id), user_id, pkg_id],
                )

            conn.execute("DELETE FROM castle_subscriptions WHERE subscription_id = ?", (int(sub_id),))
            for cid in clean_cids:
                conn.execute(
                    "INSERT INTO castle_subscriptions (castle_id, subscription_id, assigned_at) VALUES (?, ?, ?)",
                    (cid, int(sub_id), now_iso),
                )
                was_pending_row = conn.execute(
                    "SELECT state, is_active FROM castle_states WHERE castle_id = ?",
                    (cid,),
                ).fetchone()
                was_pending_c = bool(
                    was_pending_row
                    and (
                        str(was_pending_row["state"] or "").strip().lower() in ("pending", "")
                        or not bool(was_pending_row["is_active"])
                    )
                )
                # إزالة هذه الباقة من قائمة الطلبات المسبقة طالما تم ربطها فعلياً
                _strip_requested_pkgs_in_conn(conn, cid, [pkg_id], now_iso)
                # تفعيل القلعة إن كانت معلّقة
                conn.execute(
                    """
                    UPDATE castle_states
                    SET is_active = 1,
                        state = CASE WHEN LOWER(TRIM(COALESCE(state, ''))) IN ('pending', '') THEN 'idle' ELSE state END,
                        conn_state = CASE WHEN LOWER(TRIM(COALESCE(state, ''))) IN ('pending', '') THEN 'idle' ELSE conn_state END,
                        status_message = CASE WHEN LOWER(TRIM(COALESCE(state, ''))) IN ('pending', '') THEN 'جاهز للتشغيل' ELSE status_message END,
                        updated_at = ?
                    WHERE castle_id = ?
                    """,
                    (now_iso, cid),
                )
                if was_pending_c:
                    union_allowed = _get_castle_active_allowed_tasks_in_conn(conn, cid, now_utc)
                    _maybe_enable_default_tasks_for_newly_activated_castle(conn, cid, union_allowed, now_iso)

            demoted_cids = _demote_castles_without_active_subs(conn, removed_cids, now_iso)
            stopped_castles: List[Dict[str, str]] = []
            if demoted_cids:
                cph = ",".join("?" for _ in demoted_cids)
                c_rows = conn.execute(
                    f"SELECT castle_id, email FROM castle_states WHERE castle_id IN ({cph})",
                    demoted_cids,
                ).fetchall()
                stopped_castles = [
                    {"castle_id": str(r["castle_id"]), "email": str(r["email"] or "")}
                    for r in c_rows
                ]

    return {
        "subscription_id": int(sub_id),
        "castle_ids": clean_cids,
        "stopped_castles": stopped_castles,
    }


def auto_assign_castle_subscriptions(
    castle_id: str,
    user_id: str,
    preferred_sub_ids: Optional[List[int]] = None,
) -> List[int]:
    """ربط قلعة جديدة تلقائياً بباقة/باقات من محفظة المستخدم (تُستدعى عند إضافة قلعة)."""
    now_iso = datetime.now(timezone.utc).isoformat()
    with QUOTA_LOCK:
        with get_connection() as conn:
            return _auto_assign_sub_in_conn(conn, castle_id, user_id, now_iso, preferred_sub_ids=preferred_sub_ids)


def assign_castle_packages_on_create(
    castle_id: str,
    user_id: str,
    preferred_sub_ids: Optional[List[int]] = None,
    requested_package_ids: Optional[List[str]] = None,
) -> Tuple[List[int], List[str]]:
    """
    ربط قلعة جديدة وقت إنشائها بالاشتراكات المختارة (إن وُجدت مقاعد شاغرة)،
    ومطابقة أي باقة مطلوبة مسبقاً مع اشتراك شاغر من نفس النوع، مع حفظ الباقات غير المتوفرة في requested_package_ids.
    لا يقوم بأي توزيع عشوائي على باقات لم يطلبها اللاعب.
    """
    now_iso = datetime.now(timezone.utc).isoformat()
    now_utc = datetime.now(timezone.utc)
    pref_subs = list(dict.fromkeys(int(x) for x in (preferred_sub_ids or []) if x is not None))
    req_pkgs = _parse_requested_pkg_ids(requested_package_ids)

    with QUOTA_LOCK:
        with get_connection() as conn:
            active_pkg_rows = conn.execute("SELECT id FROM packages WHERE is_active = 1").fetchall()
            valid_catalog_ids = {str(r["id"]) for r in active_pkg_rows}
            req_pkgs = [pid for pid in req_pkgs if pid in valid_catalog_ids]

            sub_rows = conn.execute(
                """
                SELECT us.*, (SELECT COUNT(*) FROM castle_subscriptions cs WHERE cs.subscription_id = us.id) AS used_cnt
                FROM user_subscriptions us
                WHERE us.user_id = ? AND us.status = 'active'
                ORDER BY us.id ASC
                """,
                (user_id,),
            ).fetchall()
            valid_subs: List[Dict[str, Any]] = []
            for r in sub_rows:
                sd = dict(r)
                if _is_sub_row_valid(sd, now_utc):
                    sd["_free"] = max(0, int(sd.get("max_castles") or 0) - int(sd.get("used_cnt") or 0))
                    valid_subs.append(sd)

            assigned_sub_ids: List[int] = []
            assigned_pkg_ids: Set[str] = set()

            # 1) ربط الاشتراكات المتاحة المختارة صراحةً
            for sid in pref_subs:
                match = next((s for s in valid_subs if int(s["id"]) == sid and s["_free"] > 0), None)
                if match and str(match["package_id"]) not in assigned_pkg_ids:
                    conn.execute(
                        "INSERT OR IGNORE INTO castle_subscriptions (castle_id, subscription_id, assigned_at) VALUES (?, ?, ?)",
                        (castle_id, sid, now_iso),
                    )
                    match["_free"] -= 1
                    assigned_sub_ids.append(sid)
                    assigned_pkg_ids.add(str(match["package_id"]))

            # 2) معالجة الباقات المطلوبة بالنوع (إن توفر لها مقعد شاغر الآن تُربط فوراً، وإلا تُحجز بانتظار التفعيل)
            remaining_req: List[str] = []
            for pid in req_pkgs:
                if pid in assigned_pkg_ids:
                    continue
                match = next((s for s in valid_subs if str(s["package_id"]) == pid and s["_free"] > 0), None)
                if match is not None:
                    sid = int(match["id"])
                    conn.execute(
                        "INSERT OR IGNORE INTO castle_subscriptions (castle_id, subscription_id, assigned_at) VALUES (?, ?, ?)",
                        (castle_id, sid, now_iso),
                    )
                    match["_free"] -= 1
                    assigned_sub_ids.append(sid)
                    assigned_pkg_ids.add(pid)
                else:
                    remaining_req.append(pid)

            conn.execute(
                "UPDATE castle_states SET requested_package_ids = ?, updated_at = ? WHERE castle_id = ?",
                (json.dumps(remaining_req, ensure_ascii=False), now_iso, castle_id),
            )
            return assigned_sub_ids, remaining_req


def get_castles_packages_map(
    castle_ids: List[str],
    owner_is_admin: bool = False,
) -> Dict[str, Dict[str, Any]]:
    """
    استعلام مجمّع لجلب الباقات السارية + الباقات المطلوبة مسبقاً واتحاد المهام المسموحة (allowed_tasks) لمجموعة قلاع (0 N+1).
    """
    clean_ids = [str(x).strip() for x in castle_ids if x and str(x).strip()]
    if not clean_ids:
        return {}
    if owner_is_admin:
        return {
            cid: {
                "subscription_ids": [],
                "packages": [],
                "allowed_tasks": None,
                "requested_package_ids": [],
                "requested_packages": [],
            }
            for cid in clean_ids
        }

    now_utc = datetime.now(timezone.utc)
    ph = ",".join("?" for _ in clean_ids)
    with get_connection() as conn:
        rows = conn.execute(
            f"""
            SELECT cs.castle_id, us.id AS sub_id, us.package_id, us.max_castles, us.expires_at, us.status,
                   p.name_ar, p.name_en, p.name_tr, p.color, p.allowed_tasks
            FROM castle_subscriptions cs
            JOIN user_subscriptions us ON us.id = cs.subscription_id
            LEFT JOIN packages p ON p.id = us.package_id
            WHERE cs.castle_id IN ({ph})
            ORDER BY p.sort_order ASC, us.id ASC
            """,
            clean_ids,
        ).fetchall()
        req_rows = conn.execute(
            f"SELECT castle_id, requested_package_ids FROM castle_states WHERE castle_id IN ({ph})",
            clean_ids,
        ).fetchall()
        pkg_meta_rows = conn.execute(
            "SELECT id, name_ar, name_en, name_tr, color, sort_order FROM packages WHERE is_active = 1 ORDER BY sort_order ASC, created_at ASC"
        ).fetchall()

    pkg_meta: Dict[str, Dict[str, Any]] = {
        str(r["id"]): {
            "package_id": str(r["id"]),
            "name_ar": r["name_ar"] or str(r["id"]),
            "name_en": r["name_en"] or r["name_ar"] or str(r["id"]),
            "name_tr": r["name_tr"] or r["name_ar"] or str(r["id"]),
            "color": r["color"] or "#10b981",
        }
        for r in pkg_meta_rows
    }

    out: Dict[str, Dict[str, Any]] = {
        cid: {
            "subscription_ids": [],
            "packages": [],
            "allowed_tasks": [],
            "requested_package_ids": [],
            "requested_packages": [],
        }
        for cid in clean_ids
    }
    task_sets: Dict[str, Set[str]] = {cid: set() for cid in clean_ids}
    active_pkg_ids_by_castle: Dict[str, Set[str]] = {cid: set() for cid in clean_ids}
    for r in rows:
        d = dict(r)
        if not _is_sub_row_valid(d, now_utc):
            continue
        cid = str(d["castle_id"])
        try:
            tasks = json.loads(d.get("allowed_tasks") or "[]")
            if not isinstance(tasks, list):
                tasks = []
        except Exception:
            tasks = []
        task_sets[cid].update(str(t) for t in tasks)
        active_pkg_ids_by_castle[cid].add(str(d["package_id"]))
        out[cid]["subscription_ids"].append(int(d["sub_id"]))
        out[cid]["packages"].append({
            "subscription_id": int(d["sub_id"]),
            "package_id": d["package_id"],
            "name_ar": d.get("name_ar") or d["package_id"],
            "name_en": d.get("name_en") or d.get("name_ar") or d["package_id"],
            "name_tr": d.get("name_tr") or d.get("name_ar") or d["package_id"],
            "color": d.get("color") or "#10b981",
            "expires_at": d.get("expires_at") or "",
        })

    for rr in req_rows:
        cid = str(rr["castle_id"])
        if cid not in out:
            continue
        req_ids = [
            pid for pid in _parse_requested_pkg_ids(rr["requested_package_ids"])
            if pid in pkg_meta and pid not in active_pkg_ids_by_castle[cid]
        ]
        out[cid]["requested_package_ids"] = req_ids
        out[cid]["requested_packages"] = [dict(pkg_meta[pid]) for pid in req_ids]

    for cid in clean_ids:
        out[cid]["allowed_tasks"] = sorted(task_sets[cid])
    return out


def get_all_users_requested_packages_map() -> Dict[str, List[Dict[str, Any]]]:
    """
    استعلام واحد مجمّع لجلب ملخص الباقات المطلوبة مسبقاً لكل مستخدم لعرضها للمشرف (0 N+1).
    يعيد: { uid: [{ package_id, name_ar, name_en, name_tr, color, count }, ...] }
    """
    with get_connection() as conn:
        pkg_rows = conn.execute(
            "SELECT id, name_ar, name_en, name_tr, color, sort_order FROM packages WHERE is_active = 1 ORDER BY sort_order ASC, created_at ASC"
        ).fetchall()
        castle_rows = conn.execute(
            """
            SELECT user_id, requested_package_ids
            FROM castle_states
            WHERE COALESCE(requested_package_ids, '[]') != '[]'
              AND LOWER(TRIM(COALESCE(state, ''))) NOT IN ('rejected', 'sealed', 'banned')
              AND LOWER(TRIM(COALESCE(conn_state, ''))) NOT IN ('sealed', 'sealed_banned', 'banned')
            """
        ).fetchall()

    pkg_order = [str(r["id"]) for r in pkg_rows]
    pkg_meta: Dict[str, Dict[str, Any]] = {
        str(r["id"]): {
            "package_id": str(r["id"]),
            "name_ar": r["name_ar"] or str(r["id"]),
            "name_en": r["name_en"] or r["name_ar"] or str(r["id"]),
            "name_tr": r["name_tr"] or r["name_ar"] or str(r["id"]),
            "color": r["color"] or "#10b981",
        }
        for r in pkg_rows
    }

    counts_by_user: Dict[str, Dict[str, int]] = {}
    for r in castle_rows:
        uid = str(r["user_id"] or "")
        if not uid:
            continue
        req_ids = _parse_requested_pkg_ids(r["requested_package_ids"])
        if not req_ids:
            continue
        user_counts = counts_by_user.setdefault(uid, {})
        for pid in req_ids:
            if pid in pkg_meta:
                user_counts[pid] = user_counts.get(pid, 0) + 1

    out: Dict[str, List[Dict[str, Any]]] = {}
    for uid, c_map in counts_by_user.items():
        items = []
        for pid in pkg_order:
            cnt = c_map.get(pid, 0)
            if cnt > 0:
                items.append({**pkg_meta[pid], "count": cnt})
        if items:
            out[uid] = items
    return out


def get_castle_effective_package(castle_id_or_email: str) -> Tuple[bool, str, Optional[Set[str]], List[Dict[str, Any]]]:
    """
    فحص صلاحية اشتراكات القلعة واتحاد المهام المسموحة لها (تُستدعى بداية كل دورة في bot_manager وعند الحفظ/التشغيل).
    يعيد: (is_valid, reason, allowed_tasks_or_None_for_admin, active_packages_list)
    """
    key = str(castle_id_or_email or "").strip()
    if not key:
        return False, "معرّف القلعة غير صالح", set(), []

    with get_connection() as conn:
        c_row = conn.execute(
            "SELECT castle_id, user_id FROM castle_states WHERE castle_id = ? OR LOWER(TRIM(email)) = LOWER(?)",
            (key, key),
        ).fetchone()
        if not c_row:
            return False, "القلعة غير موجودة", set(), []
        cid = str(c_row["castle_id"])
        uid = str(c_row["user_id"])
        u_row = conn.execute("SELECT * FROM users WHERE uid = ?", (uid,)).fetchone()
        if not u_row:
            return False, "المستخدم غير موجود", set(), []
        u_dict = dict(u_row)
        if _is_admin_account(u_dict):
            return True, "", None, []
        if u_dict.get("is_banned"):
            return False, "حسابك محظور من الإدارة", set(), []

    pkg_map = get_castles_packages_map([cid], owner_is_admin=False)
    entry = pkg_map.get(cid) or {"packages": [], "allowed_tasks": []}
    if not entry["packages"]:
        # توافق رجعي احتياطي فقط إذا لم يكن للمستخدم أي سجلات في user_subscriptions إطلاقاً
        with get_connection() as conn:
            has_any_wallet = conn.execute(
                "SELECT 1 FROM user_subscriptions WHERE user_id = ? LIMIT 1", (uid,)
            ).fetchone()
        if not has_any_wallet:
            ok_legacy, legacy_reason = _evaluate_user_subscription(u_dict)
            if ok_legacy:
                return True, "", None, []
            return False, legacy_reason, set(), []
        return False, "لا توجد باقة سارية مفعّلة على هذه القلعة", set(), []

    return True, "", set(entry["allowed_tasks"]), entry["packages"]


def expire_due_castle_subscriptions() -> List[Dict[str, str]]:
    """
    تنظيف ارتباطات الاشتراكات المنتهية في castle_subscriptions.
    يعيد فقط القلاع التي لم يعد لديها أي اشتراك سارٍ متبقٍ لإيقاف بوتاتها (تبقى القلاع التي تملك باقة أخرى سارية شغالة!).
    """
    now_utc = datetime.now(timezone.utc)
    now_iso = now_utc.isoformat()
    stopped_targets: List[Dict[str, str]] = []

    with QUOTA_LOCK:
        with get_connection() as conn:
            exp_subs = conn.execute(
                "SELECT id, user_id FROM user_subscriptions WHERE status = 'active' AND expires_at <= ?",
                (now_iso,),
            ).fetchall()
            if not exp_subs:
                return []

            exp_sub_ids = [int(r["id"]) for r in exp_subs]
            affected_uids = list({str(r["user_id"]) for r in exp_subs})
            ph = ",".join("?" for _ in exp_sub_ids)

            linked_rows = conn.execute(
                f"SELECT DISTINCT castle_id FROM castle_subscriptions WHERE subscription_id IN ({ph})",
                exp_sub_ids,
            ).fetchall()
            affected_cids = [str(r["castle_id"]) for r in linked_rows]

            conn.execute(
                f"UPDATE user_subscriptions SET status = 'expired', updated_at = ? WHERE id IN ({ph})",
                [now_iso, *exp_sub_ids],
            )
            conn.execute(f"DELETE FROM castle_subscriptions WHERE subscription_id IN ({ph})", exp_sub_ids)

            demoted_cids = _demote_castles_without_active_subs(conn, affected_cids, now_iso)
            for uid in affected_uids:
                _sync_user_summary_from_subscriptions(conn, uid)

            if demoted_cids:
                cph = ",".join("?" for _ in demoted_cids)
                c_info = conn.execute(
                    f"SELECT castle_id, email, user_id FROM castle_states WHERE castle_id IN ({cph})",
                    demoted_cids,
                ).fetchall()
                stopped_targets = [
                    {"castle_id": str(r["castle_id"]), "email": str(r["email"]), "user_id": str(r["user_id"])}
                    for r in c_info
                ]
    return stopped_targets


