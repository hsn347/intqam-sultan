# -*- coding: utf-8 -*-
"""
core/hot_reload.py — محرك التحديث الساخن الموحّد والآمن (Atomic Zero-Downtime Hot-Reload)
═════════════════════════════════════════════════════════════════════════════════════════
يدير إعادة التحميل الساخن الآمن لمختلف طبقات المشروع داخل العملية الشغالة دون إيقاف القلاع
أو قطع أي اتصال TCP حي، مع:
  1. رفض قاطع لملفات الخط الأحمر (core/game_client.py, bot_manager.py, bot_engine.py, ...).
  2. فحص صياغة (compile / json.loads) وتوسيع تلقائي للاعتماديات قبل لمس الذاكرة.
  3. حفظ ذري للأقفال والحالة الحية (QUOTA_LOCK, _manager_lock, LiveMemoryEngine.init_data,
     ExcludeManager._reserved, ConnectionCircuitBreakerError identity).
  4. تراجع ذري كامل (True Dict-Level Rollback) لـ sys.modules ولكلاسات الكائنات الحية عند أي خطأ.
"""

from __future__ import annotations

from collections import deque
import copy
from datetime import datetime, timezone
import importlib
import json
import logging
import os
import sys
import threading
import time
from typing import Any, Deque, Dict, List, Optional, Set, Tuple

log = logging.getLogger("hot_reload")

_ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_TASKS_DIR = os.path.join(_ROOT_DIR, "tasks")
_CORE_DIR = os.path.join(_ROOT_DIR, "core")
_PROXY_DIR = os.path.join(_ROOT_DIR, "proxy")

_HOT_RELOAD_LOCK = threading.RLock()
_HISTORY: Deque[Dict[str, Any]] = deque(maxlen=20)

# تثبيت هوية استثناء قاطع الاتصال منذ التحميل الأول حتى لا تتعطل كتل except عبر الـ reload
from tasks.base_task import ConnectionCircuitBreakerError as _ORIG_CIRCUIT_BREAKER_ERR

# ملفات الخط الأحمر: يُحظر تحديثها ساخناً داخل العملية لحماية المقابس الحية والحسابات
RED_LINE_MODULES: Set[str] = {
    "core.game_client",
    "bot_manager",
    "bot_engine",
    "core.hot_reload",
    "core.engine_client",
    "api_server",
}

# الوحدات الأساسية المدعومة للتحديث الساخن المحمي
ALLOWED_CORE_MODULES: Dict[str, str] = {
    "core.database": os.path.join(_CORE_DIR, "database.py"),
    "core.user_tasks": os.path.join(_CORE_DIR, "user_tasks.py"),
    "core.castle_skin": os.path.join(_CORE_DIR, "castle_skin.py"),
    "core.tenants": os.path.join(_CORE_DIR, "tenants.py"),
    "core.live_memory": os.path.join(_CORE_DIR, "live_memory.py"),
    "core.bot_cycle": os.path.join(_CORE_DIR, "bot_cycle.py"),
    "proxy.proxy_manager": os.path.join(_PROXY_DIR, "proxy_manager.py"),
}

# ملفات بيانات JSON المدعومة لتحديث الكاش الفوري
ALLOWED_JSON_FILES: Dict[str, str] = {
    "core/buildings_prereqs.json": os.path.join(_CORE_DIR, "buildings_prereqs.json"),
    "core/technology_rules.json": os.path.join(_CORE_DIR, "technology_rules.json"),
}

# اعتماديات المهام المتبادلة (التوسيع التلقائي عند تعديل وحدة أساسية)
_TASK_DEPENDENTS: Dict[str, List[str]] = {
    "train": ["daily_train"],
    "march_capacity": ["explore_ruins"],
    "march_manager": [
        "gather_speed_buff",
        "escort_treasure",
        "hunt_monsters",
        "gather_resources",
        "explore_ruins",
        "resource_help",
    ],
}

_TASK_PRIORITY_ORDER: List[str] = ["base_task", "train", "march_capacity", "march_manager"]

# الدوال التعاقدية الإلزامية في LiveMemoryEngine قبل قبول ترقية الكائنات الحية
_LIVE_MEMORY_REQUIRED_METHODS: Tuple[str, ...] = (
    "ingest_packet",
    "ingest_packet_with_report",
    "handle_notify",
    "is_memory_ready",
    "get_own_local_queues",
    "get_other_local_queues",
    "get_snapshot",
)

# متغيرات الحالة الحية والأقفال في core/database.py
_DB_PRESERVE_ATTRS: Tuple[str, ...] = (
    "QUOTA_LOCK",
    "_init_lock",
    "_db_initialized",
    "_initialized_paths",
)

# متغيرات الحالة الحية والأقفال في proxy/proxy_manager.py
_PROXY_PRESERVE_ATTRS: Tuple[str, ...] = (
    "_residential_proxies",
    "_free_proxies",
    "_proxies",
    "_user_bindings",
    "_castle_bindings",
    "_manager_lock",
    "_lock",
    "_proxy_enabled",
    "_cached_server_ip",
    "_pools_loaded",
    "_timing_gate",
)


def get_hot_reload_history() -> List[Dict[str, Any]]:
    """إرجاع سجل آخر 20 عملية تحديث ساخن (الأحدث أولاً)."""
    with _HOT_RELOAD_LOCK:
        return list(reversed(_HISTORY))


def _record_history(entry: Dict[str, Any]) -> None:
    _HISTORY.append({
        "ts": datetime.now(timezone.utc).isoformat(),
        **entry,
    })


def _collect_all_task_stems(include_exclude_manager: bool = False) -> List[str]:
    stems: List[str] = []
    if not os.path.isdir(_TASKS_DIR):
        return stems
    for fname in sorted(os.listdir(_TASKS_DIR)):
        if not fname.endswith(".py") or fname == "__init__.py":
            continue
        stem = fname[:-3]
        if stem == "exclude_manager" and not include_exclude_manager:
            continue
        stems.append(stem)
    return stems


def _order_task_stems(stems: Set[str]) -> List[str]:
    ordered: List[str] = []
    for p in _TASK_PRIORITY_ORDER:
        if p in stems:
            ordered.append(p)
    for s in sorted(stems):
        if s not in ordered:
            ordered.append(s)
    return ordered


def _resolve_single_target(raw: str) -> Tuple[str, str]:
    """
    تطبيع اسم هدف واحد إلى (kind, canonical_name).
    kind في: 'all', 'tasks_all', 'task', 'tasks_pkg', 'core', 'json', 'red_line', 'invalid'
    """
    s = (raw or "").strip().replace("\\", "/")
    if s.startswith("./"):
        s = s[2:]
    if not s or ".." in s:
        return ("invalid", s)

    low = s.lower()
    if low == "all":
        return ("all", "all")
    if low in ("tasks", "tasks:all", "tasks/*"):
        return ("tasks_all", "tasks")

    # ملفات JSON المدعومة
    if s in ALLOWED_JSON_FILES:
        return ("json", s)
    if low in ("buildings_prereqs.json", "core.buildings_prereqs.json"):
        return ("json", "core/buildings_prereqs.json")
    if low in ("technology_rules.json", "core.technology_rules.json"):
        return ("json", "core/technology_rules.json")

    # تطبيع المسار أو الاسم النقطي إلى اسم موديول
    mod_name = s[:-3] if s.endswith(".py") else s
    mod_name = mod_name.replace("/", ".")

    # فحص الخط الأحمر الصارم أولاً
    if mod_name in RED_LINE_MODULES:
        return ("red_line", mod_name)

    # اختصارات البروكسي
    if mod_name in ("proxy", "proxy.__init__", "core.proxy_manager", "proxy_manager"):
        return ("core", "proxy.proxy_manager")

    # الوحدات الأساسية المدعومة
    if mod_name in ALLOWED_CORE_MODULES:
        return ("core", mod_name)

    # حزمة tasks/__init__.py
    if mod_name in ("tasks.__init__", "tasks"):
        return ("tasks_pkg", "tasks")

    # مهام tasks/<stem>
    if mod_name.startswith("tasks."):
        stem = mod_name.split(".", 1)[1]
        if "." in stem or not stem:
            return ("invalid", raw)
        if stem == "fountain":
            stem = "treasure"
        return ("task", stem)

    # اسم مهمة مختصر (للتوافق مع --reload-tasks wonder_merchant flower)
    if "." not in mod_name:
        if mod_name == "fountain":
            return ("task", "treasure")
        bot_cycle_mod = sys.modules.get("core.bot_cycle")
        registered = getattr(bot_cycle_mod, "REGISTERED_TASKS", []) if bot_cycle_mod else []
        for cls in list(registered):
            c_name = getattr(cls, "name", "")
            c_alias = getattr(cls, "alias", "")
            if mod_name in (c_name, c_alias) and cls.__module__.startswith("tasks."):
                return ("task", cls.__module__.split(".", 1)[1])
        if os.path.isfile(os.path.join(_TASKS_DIR, f"{mod_name}.py")):
            return ("task", mod_name)

    return ("invalid", raw)


def _check_python_syntax(file_path: str) -> None:
    with open(file_path, "r", encoding="utf-8") as fp:
        src = fp.read()
    compile(src, file_path, "exec")


def _check_json_syntax(file_path: str) -> None:
    with open(file_path, "r", encoding="utf-8") as fp:
        data = json.load(fp)
    if not isinstance(data, (dict, list)):
        raise ValueError("ملف JSON يجب أن يحتوي كائناً أو قائمة صالحة")


def _atomic_exec_update_module(
    mod_name: str,
    file_path: str,
    preserve_attrs: Tuple[str, ...] = (),
) -> Any:
    """
    تنفيذ الملف المحدّث أولاً داخل namespace معزول ثم ترحيل قاموس الموديول دفعة واحدة:
    - نافذة تضارب 0ms للخيوط القارئة (لا يظهر أي AttributeError لحظي أثناء القراءة المتوازية).
    - في حال حدوث خطأ أثناء التنفيذ، لا يُمسّ mod.__dict__ الأصلي إطلاقاً.
    """
    mod = sys.modules.get(mod_name)
    if mod is None:
        return importlib.import_module(mod_name)

    with open(file_path, "r", encoding="utf-8") as fp:
        src = fp.read()
    code_obj = compile(src, file_path, "exec")

    staging_ns: Dict[str, Any] = {}
    for dunder in ("__name__", "__file__", "__package__", "__loader__", "__spec__", "__path__", "__cached__"):
        if dunder in mod.__dict__:
            staging_ns[dunder] = mod.__dict__[dunder]
    staging_ns["__builtins__"] = __builtins__

    exec(code_obj, staging_ns)

    for attr in preserve_attrs:
        if attr in mod.__dict__:
            staging_ns[attr] = mod.__dict__[attr]

    # استبدال ذري: تحديث المفاتيح الجديدة أولاً ثم إزالة المفاتيح غير الموجودة فقط
    stale_keys = [k for k in list(mod.__dict__.keys()) if k not in staging_ns and not (k.startswith("__") and k.endswith("__"))]
    mod.__dict__.update(staging_ns)
    for k in stale_keys:
        mod.__dict__.pop(k, None)
    return mod


def _sync_bot_manager_compat_refs() -> None:
    """مزامنة المراجع المتوافقة عكسياً في bot_manager إن كان محملاً في الذاكرة."""
    bm_mod = sys.modules.get("bot_manager")
    bc_mod = sys.modules.get("core.bot_cycle")
    tasks_pkg = sys.modules.get("tasks")
    if bm_mod is None:
        return
    if bc_mod is not None:
        if hasattr(bm_mod, "REGISTERED_TASKS") and isinstance(bm_mod.REGISTERED_TASKS, list):
            bm_mod.REGISTERED_TASKS[:] = list(getattr(bc_mod, "REGISTERED_TASKS", []))
        for attr in ("DEFAULT_BOT_CONFIG", "TASK_METADATA", "ALWAYS_AUTO_TASKS", "MANDATORY_CORE_TASKS"):
            if hasattr(bc_mod, attr):
                setattr(bm_mod, attr, getattr(bc_mod, attr))
    if tasks_pkg is not None:
        for attr in ("BaseTask", "TaskResult"):
            if hasattr(tasks_pkg, attr):
                setattr(bm_mod, attr, getattr(tasks_pkg, attr))


def reload_modules(
    targets: Optional[List[str]] = None,
    bot_manager: Any = None,
    tasks_only: bool = False,
) -> Dict[str, Any]:
    """
    إعادة تحميل ساخنة وذرية لوحدة واحدة أو مجموعة وحدات (أو الكل) داخل العملية الشغالة.
    - لا يوقف أي قلعة ولا يقطع أي مقبس TCP حي.
    - يتراجع تلقائياً عن أي تغيير في sys.modules أو كلاسات الكائنات الحية عند حدوث أي خطأ.
    """
    t0 = time.perf_counter()
    raw_targets = [str(t).strip() for t in (targets or []) if str(t).strip()]

    want_core: Set[str] = set()
    want_tasks: Set[str] = set()
    want_tasks_pkg: bool = False
    want_json: Set[str] = set()

    if not raw_targets:
        if tasks_only:
            want_tasks.update(_collect_all_task_stems(include_exclude_manager=False))
            want_tasks_pkg = True
            want_core.add("core.bot_cycle")
        else:
            want_core.update(ALLOWED_CORE_MODULES.keys())
            want_tasks.update(_collect_all_task_stems(include_exclude_manager=False))
            want_tasks_pkg = True
            want_json.update(ALLOWED_JSON_FILES.keys())
    else:
        for raw in raw_targets:
            kind, canon = _resolve_single_target(raw)
            if kind == "red_line":
                res = {
                    "status": "error",
                    "stage": "red_line_blocked",
                    "rolled_back": False,
                    "blocked_module": canon,
                    "error": f"الوحدة '{canon}' من ملفات الخط الأحمر — يُمنع تحديثها ساخناً لحماية الاتصالات الحية.",
                }
                _record_history(res)
                return res
            if kind == "invalid":
                res = {
                    "status": "error",
                    "stage": "validation",
                    "rolled_back": False,
                    "error": f"هدف غير صالح أو غير مدعوم للتحديث الساخن: {raw!r}",
                }
                _record_history(res)
                return res
            if kind == "all":
                if tasks_only:
                    want_tasks.update(_collect_all_task_stems(include_exclude_manager=False))
                    want_tasks_pkg = True
                    want_core.add("core.bot_cycle")
                else:
                    want_core.update(ALLOWED_CORE_MODULES.keys())
                    want_tasks.update(_collect_all_task_stems(include_exclude_manager=False))
                    want_tasks_pkg = True
                    want_json.update(ALLOWED_JSON_FILES.keys())
            elif kind == "tasks_all":
                want_tasks.update(_collect_all_task_stems(include_exclude_manager=False))
                want_tasks_pkg = True
                want_core.add("core.bot_cycle")
            elif kind == "tasks_pkg":
                want_tasks_pkg = True
                want_core.add("core.bot_cycle")
            elif kind == "task":
                file_path = os.path.join(_TASKS_DIR, f"{canon}.py")
                if not os.path.isfile(file_path):
                    res = {
                        "status": "error",
                        "stage": "validation",
                        "rolled_back": False,
                        "error": f"ملف المهمة غير موجود على السيرفر: tasks/{canon}.py",
                    }
                    _record_history(res)
                    return res
                want_tasks.add(canon)
            elif kind == "core":
                file_path = ALLOWED_CORE_MODULES[canon]
                if not os.path.isfile(file_path):
                    res = {
                        "status": "error",
                        "stage": "validation",
                        "rolled_back": False,
                        "error": f"الملف غير موجود على السيرفر: {file_path}",
                    }
                    _record_history(res)
                    return res
                want_core.add(canon)
            elif kind == "json":
                file_path = ALLOWED_JSON_FILES[canon]
                if not os.path.isfile(file_path):
                    res = {
                        "status": "error",
                        "stage": "validation",
                        "rolled_back": False,
                        "error": f"ملف البيانات غير موجود على السيرفر: {canon}",
                    }
                    _record_history(res)
                    return res
                want_json.add(canon)

    requested_summary = (
        sorted(want_core)
        + [f"tasks.{s}" for s in sorted(want_tasks)]
        + (["tasks"] if want_tasks_pkg else [])
        + sorted(want_json)
    )

    # توسيع اعتماديات المهام تلقائياً
    expanded_tasks: Set[str] = set(want_tasks)
    if "base_task" in expanded_tasks:
        expanded_tasks.update(_collect_all_task_stems(include_exclude_manager=False))
    else:
        queue = list(expanded_tasks)
        while queue:
            cur = queue.pop(0)
            for dep in _TASK_DEPENDENTS.get(cur, []):
                if dep not in expanded_tasks and os.path.isfile(os.path.join(_TASKS_DIR, f"{dep}.py")):
                    expanded_tasks.add(dep)
                    queue.append(dep)

    # أي تغيير في tasks/* (عدا exclude_manager لوحده) يستتبع تحديث tasks/__init__ و core.bot_cycle لاكتشاف أي مهام جديدة
    non_exclude_tasks = expanded_tasks - {"exclude_manager"}
    if non_exclude_tasks or want_tasks_pkg:
        want_tasks_pkg = True
        want_core.add("core.bot_cycle")

    ordered_tasks = _order_task_stems(expanded_tasks)

    # ── المرحلة 1: فحص الصياغة المسبق لجميع الملفات قبل لمس الذاكرة الحية ──
    files_to_check_py: List[Tuple[str, str]] = []
    for mod_name in sorted(want_core):
        files_to_check_py.append((mod_name, ALLOWED_CORE_MODULES[mod_name]))
    if "proxy.proxy_manager" in want_core:
        proxy_init = os.path.join(_PROXY_DIR, "__init__.py")
        if os.path.isfile(proxy_init):
            files_to_check_py.append(("proxy", proxy_init))
    for stem in ordered_tasks:
        files_to_check_py.append((f"tasks.{stem}", os.path.join(_TASKS_DIR, f"{stem}.py")))
    if want_tasks_pkg:
        tasks_init = os.path.join(_TASKS_DIR, "__init__.py")
        if os.path.isfile(tasks_init):
            files_to_check_py.append(("tasks", tasks_init))

    for mod_label, fpath in files_to_check_py:
        try:
            _check_python_syntax(fpath)
        except Exception as syn_err:
            res = {
                "status": "error",
                "stage": "syntax_check",
                "rolled_back": False,
                "failed_module": mod_label,
                "error": f"خطأ صياغة في {mod_label}: {syn_err}",
            }
            _record_history(res)
            return res

    for jkey in sorted(want_json):
        try:
            _check_json_syntax(ALLOWED_JSON_FILES[jkey])
        except Exception as jerr:
            res = {
                "status": "error",
                "stage": "syntax_check",
                "rolled_back": False,
                "failed_module": jkey,
                "error": f"خطأ صياغة JSON في {jkey}: {jerr}",
            }
            _record_history(res)
            return res

    # ── المرحلة 2: إعادة التحميل الذرية تحت القفل مع نسخة احتياطية كاملة للتراجع ──
    with _HOT_RELOAD_LOCK:
        # تحديد كل الموديولات التي ستُمس لأخذ نسخة احتياطية كاملة من __dict__
        touched_mod_names: List[str] = []
        core_pre_order = [
            "core.database",
            "core.user_tasks",
            "core.castle_skin",
            "core.tenants",
            "proxy.proxy_manager",
            "core.live_memory",
        ]
        for mn in core_pre_order:
            if mn in want_core:
                touched_mod_names.append(mn)
                if mn == "proxy.proxy_manager":
                    touched_mod_names.extend(["proxy", "core.proxy_manager"])

        for stem in ordered_tasks:
            touched_mod_names.append(f"tasks.{stem}")
        if want_tasks_pkg:
            touched_mod_names.append("tasks")
        if "core.bot_cycle" in want_core:
            touched_mod_names.append("core.bot_cycle")

        # أخذ لقطة عميقة لـ sys.modules و __dict__ لكل موديول قبل الـ reload
        old_sys_mods: Dict[str, Any] = {}
        old_mod_dicts: Dict[str, Dict[str, Any]] = {}
        for mn in touched_mod_names:
            m = sys.modules.get(mn)
            old_sys_mods[mn] = m
            if m is not None:
                old_mod_dicts[mn] = dict(m.__dict__)

        # لقطة إضافية لحماية كائنات الذاكرة الحية في حال التراجع (مع تتبع أي سمات جديدة أُضيفت لها)
        old_lme_bindings: List[Tuple[Any, type, List[str]]] = []
        gc_mod = sys.modules.get("core.game_client")
        old_gc_lme = getattr(gc_mod, "LiveMemoryEngine", None) if gc_mod is not None else None
        old_excl_binding: Optional[Tuple[Any, type]] = None
        bm_mod = sys.modules.get("bot_manager")
        old_bm_state: Dict[str, Any] = {}
        if bm_mod is not None:
            for attr in ("REGISTERED_TASKS", "DEFAULT_BOT_CONFIG", "TASK_METADATA", "ALWAYS_AUTO_TASKS", "MANDATORY_CORE_TASKS", "BaseTask", "TaskResult"):
                if hasattr(bm_mod, attr):
                    val = getattr(bm_mod, attr)
                    old_bm_state[attr] = list(val) if isinstance(val, list) else val

        reloaded_list: List[str] = []
        rebound_live_engines = 0

        try:
            importlib.invalidate_caches()

            # (أ) core.database عبر التحديث الذري المعزول (0ms race window) مع حفظ الأقفال وحالة التهيئة
            if "core.database" in want_core:
                db_mod = _atomic_exec_update_module(
                    "core.database",
                    ALLOWED_CORE_MODULES["core.database"],
                    preserve_attrs=_DB_PRESERVE_ATTRS,
                )
                api_mod = sys.modules.get("api_server")
                if api_mod is not None and hasattr(db_mod, "QUOTA_LOCK"):
                    api_mod._quota_lock = db_mod.QUOTA_LOCK
                db_mod.init_db()
                reloaded_list.append("core.database")

            # (ب) الوحدات النقية عبر التحديث الذري المعزول (user_tasks, castle_skin, tenants)
            for pure_name in ("core.user_tasks", "core.castle_skin", "core.tenants"):
                if pure_name in want_core:
                    _atomic_exec_update_module(pure_name, ALLOWED_CORE_MODULES[pure_name])
                    reloaded_list.append(pure_name)

            # (ج) proxy.proxy_manager عبر التحديث الذري المعزول مع حفظ القفل وكافة ارتباطات البروكسي بالذاكرة
            if "proxy.proxy_manager" in want_core:
                pm_mod = sys.modules.get("proxy.proxy_manager")
                pm_lock = getattr(pm_mod, "_manager_lock", None) if pm_mod is not None else None
                if pm_lock is not None:
                    pm_lock.acquire()
                try:
                    pm_mod = _atomic_exec_update_module(
                        "proxy.proxy_manager",
                        ALLOWED_CORE_MODULES["proxy.proxy_manager"],
                        preserve_attrs=_PROXY_PRESERVE_ATTRS,
                    )
                    if "proxy" in sys.modules:
                        importlib.reload(sys.modules["proxy"])
                    if "core.proxy_manager" in sys.modules:
                        importlib.reload(sys.modules["core.proxy_manager"])
                finally:
                    if pm_lock is not None:
                        pm_lock.release()
                reloaded_list.append("proxy.proxy_manager")

            # (د) core.live_memory مع فحص التعاقد وترقية كلاس وسمات كل محرك ذاكرة حي تحت _thread_lock
            if "core.live_memory" in want_core:
                lm_mod = _atomic_exec_update_module("core.live_memory", ALLOWED_CORE_MODULES["core.live_memory"])
                new_lme_cls = getattr(lm_mod, "LiveMemoryEngine", None)
                if new_lme_cls is None or not isinstance(new_lme_cls, type):
                    raise RuntimeError("فشل العثور على كلاس LiveMemoryEngine بعد إعادة تحميل core.live_memory")
                missing_methods = [m for m in _LIVE_MEMORY_REQUIRED_METHODS if not callable(getattr(new_lme_cls, m, None))]
                if missing_methods:
                    raise RuntimeError(f"كلاس LiveMemoryEngine الجديد يفتقد دوال حرجة: {missing_methods}")

                # استخراج السمات الافتراضية من نسخة فحص نظيفة لتهيئة أي سمة جديدة في __init__ على القلاع المتصلة مسبقاً
                probe_defaults: Dict[str, Any] = {}
                try:
                    probe_inst = new_lme_cls(init_data={})
                    for k, v in probe_inst.__dict__.items():
                        if k not in ("init_data", "_thread_lock", "_async_lock"):
                            probe_defaults[k] = v
                except Exception:
                    probe_defaults = {}

                if gc_mod is not None:
                    gc_mod.LiveMemoryEngine = new_lme_cls

                if bot_manager is not None and hasattr(bot_manager, "bots"):
                    for bot in list(bot_manager.bots.values()):
                        conn = getattr(bot, "conn", None)
                        engine = getattr(conn, "memory_engine", None) if conn is not None else None
                        if engine is None:
                            continue
                        tlock = getattr(engine, "_thread_lock", None)

                        def _upgrade_engine(eng: Any) -> None:
                            old_cls = eng.__class__
                            added_keys: List[str] = []
                            eng.__class__ = new_lme_cls
                            for ak, av in probe_defaults.items():
                                if ak not in eng.__dict__:
                                    try:
                                        eng.__dict__[ak] = copy.deepcopy(av)
                                    except Exception:
                                        eng.__dict__[ak] = av
                                    added_keys.append(ak)
                            ensure_hook = getattr(eng, "_ensure_live_attrs", None)
                            if callable(ensure_hook):
                                ensure_hook()
                            old_lme_bindings.append((eng, old_cls, added_keys))

                        if tlock is not None:
                            with tlock:
                                _upgrade_engine(engine)
                        else:
                            _upgrade_engine(engine)
                        rebound_live_engines += 1
                reloaded_list.append("core.live_memory")

            # (هـ) المهام (tasks/*) بما فيها exclude_manager المحمي
            for stem in ordered_tasks:
                full_name = f"tasks.{stem}"
                if stem == "exclude_manager":
                    ex_mod = sys.modules.get(full_name)
                    old_inst = getattr(ex_mod, "_manager_instance", None) if ex_mod is not None else None
                    old_ex_lock = getattr(ex_mod, "_manager_lock", None) if ex_mod is not None else None
                    ex_mod = importlib.reload(ex_mod) if ex_mod is not None else importlib.import_module(full_name)
                    if old_ex_lock is not None:
                        ex_mod._manager_lock = old_ex_lock
                    if old_inst is not None:
                        new_ex_cls = getattr(ex_mod, "ExcludeManager", None)
                        if new_ex_cls is None:
                            raise RuntimeError("كلاس ExcludeManager مفقود بعد إعادة تحميل tasks.exclude_manager")
                        with old_inst._lock:
                            old_excl_binding = (old_inst, old_inst.__class__)
                            old_inst.__class__ = new_ex_cls
                        ex_mod._manager_instance = old_inst
                    reloaded_list.append(full_name)
                    continue

                if full_name in sys.modules:
                    mod = importlib.reload(sys.modules[full_name])
                else:
                    mod = importlib.import_module(full_name)

                # تثبيت هوية ConnectionCircuitBreakerError في base_task وأي مهمة استوردته
                if hasattr(mod, "ConnectionCircuitBreakerError"):
                    mod.ConnectionCircuitBreakerError = _ORIG_CIRCUIT_BREAKER_ERR
                reloaded_list.append(full_name)

            # (و) حزمة tasks/__init__.py
            if want_tasks_pkg:
                tasks_pkg = (
                    importlib.reload(sys.modules["tasks"])
                    if "tasks" in sys.modules
                    else importlib.import_module("tasks")
                )
                if hasattr(tasks_pkg, "ConnectionCircuitBreakerError"):
                    tasks_pkg.ConnectionCircuitBreakerError = _ORIG_CIRCUIT_BREAKER_ERR
                reloaded_list.append("tasks")

            # (ز) core.bot_cycle (تحديث REGISTERED_TASKS و DEFAULT_BOT_CONFIG ومنطق الدورة تلقائياً)
            if "core.bot_cycle" in want_core:
                bc_mod = (
                    importlib.reload(sys.modules["core.bot_cycle"])
                    if "core.bot_cycle" in sys.modules
                    else importlib.import_module("core.bot_cycle")
                )
                if hasattr(bc_mod, "ConnectionCircuitBreakerError"):
                    bc_mod.ConnectionCircuitBreakerError = _ORIG_CIRCUIT_BREAKER_ERR
                _sync_bot_manager_compat_refs()
                reloaded_list.append("core.bot_cycle")

            # (ح) تصفير كاشات قواعد JSON
            if "core/buildings_prereqs.json" in want_json:
                bld_mod = sys.modules.get("tasks.building")
                if bld_mod is not None and hasattr(bld_mod, "_BUILDINGS_CONFIG_CACHE"):
                    bld_mod._BUILDINGS_CONFIG_CACHE = None
                reloaded_list.append("core/buildings_prereqs.json")
            if "core/technology_rules.json" in want_json:
                res_mod = sys.modules.get("tasks.research")
                if res_mod is not None and hasattr(res_mod, "_TECH_RULES_CACHE"):
                    res_mod._TECH_RULES_CACHE = {}
                reloaded_list.append("core/technology_rules.json")

            bc_now = sys.modules.get("core.bot_cycle")
            reg_count = len(getattr(bc_now, "REGISTERED_TASKS", [])) if bc_now is not None else 0
            expanded_only = [m for m in reloaded_list if m not in requested_summary]
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

            log.info(
                "♻️ [Hot-Reload] تم إعادة تحميل %d وحدة بنجاح (%.1fms | live_mem_rebound=%d): %s",
                len(reloaded_list),
                elapsed_ms,
                rebound_live_engines,
                ", ".join(reloaded_list),
            )
            res = {
                "status": "ok",
                "reloaded": reloaded_list,
                "expanded_dependencies": expanded_only,
                "registered_tasks_count": reg_count,
                "live_memory_rebound": rebound_live_engines,
                "active_bots_untouched": len(bot_manager.bots) if (bot_manager is not None and hasattr(bot_manager, "bots")) else 0,
                "duration_ms": elapsed_ms,
            }
            _record_history({
                "status": "ok",
                "reloaded": reloaded_list,
                "duration_ms": elapsed_ms,
            })
            return res

        except Exception as err:
            # ── التراجع الذري الكامل (True Dict-Level Rollback) ──
            for mn, prev_mod in old_sys_mods.items():
                if prev_mod is not None:
                    prev_dict = old_mod_dicts.get(mn)
                    if prev_dict is not None:
                        prev_mod.__dict__.clear()
                        prev_mod.__dict__.update(prev_dict)
                    sys.modules[mn] = prev_mod
                else:
                    sys.modules.pop(mn, None)

            if gc_mod is not None and old_gc_lme is not None:
                gc_mod.LiveMemoryEngine = old_gc_lme

            for engine, old_cls, added_keys in old_lme_bindings:
                try:
                    tlock = getattr(engine, "_thread_lock", None)
                    if tlock is not None:
                        with tlock:
                            engine.__class__ = old_cls
                            for ak in added_keys:
                                engine.__dict__.pop(ak, None)
                    else:
                        engine.__class__ = old_cls
                        for ak in added_keys:
                            engine.__dict__.pop(ak, None)
                except Exception:
                    pass

            if old_excl_binding is not None:
                try:
                    inst, old_cls = old_excl_binding
                    with inst._lock:
                        inst.__class__ = old_cls
                except Exception:
                    pass

            if bm_mod is not None:
                for attr, val in old_bm_state.items():
                    if attr == "REGISTERED_TASKS" and isinstance(getattr(bm_mod, attr, None), list):
                        bm_mod.REGISTERED_TASKS[:] = val
                    else:
                        setattr(bm_mod, attr, val)

            log.error("❌ [Hot-Reload] فشل إعادة التحميل وتم التراجع الذري الكامل: %s", err, exc_info=True)
            res = {
                "status": "error",
                "stage": "reload",
                "rolled_back": True,
                "error": str(err),
            }
            _record_history({
                "status": "error",
                "rolled_back": True,
                "error": str(err),
            })
            return res


def reload_task_modules(targets: Optional[List[str]] = None, bot_manager: Any = None) -> Dict[str, Any]:
    """غلاف توافق عكسي للنقطة القديمة /api/internal/reload-tasks."""
    return reload_modules(targets=targets, bot_manager=bot_manager, tasks_only=True)
