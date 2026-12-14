# -*- coding: utf-8 -*-
"""
core/engine_client.py — محرك تشغيل البوتات الموحد + جسر الاتصال المزدوج (Embedded & Split Mode)
═══════════════════════════════════════════════════════════════════════════════════════════════
يوفر ثلاث طبقات متكاملة بلا أي تكرار للكود:
  1. EngineRuntime: المالك الوحيد الفعلي لـ BotManager، طابور التشغيل التدريجي، Auto-Resume،
     مراقب انتهاء الباقات (60ث)، مخزن السجلات الحلقي المحدود، proxy_manager، و core.hot_reload.
  2. LocalEngineClient: يعمل داخل نفس العملية (Embedded Mode — التطوير المحلي على Windows).
  3. RemoteEngineClient: يتصل بـ bot_engine.py عبر 127.0.0.1:8766 (Split Mode — الإنتاج على Linux)
     مع مرآة ذاكرة محلية تتحدث بطلب خفيف واحد كل 1.0 ثانية لصفر حمل على الـ WebSockets.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict, deque
import copy
from datetime import datetime
import json
import logging
import os
import random
import secrets
import threading
import time
from typing import Any, Callable, Deque, Dict, Iterable, List, Optional, Set, Tuple

import requests

import core.database as db
import core.tenants as tenants

log = logging.getLogger("engine_client")

_ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_AUTO_RESUME_FILE = os.path.join(_ROOT_DIR, "auto_resume.json")
_INTERNAL_SECRET_FILE = os.path.join(_ROOT_DIR, ".internal_secret")

GRADUAL_DELAY_MIN_SEC: float = 10.0
GRADUAL_DELAY_MAX_SEC: float = 15.0
LOG_BUFFER_MAXLEN: int = 1000


def resolve_internal_secret() -> str:
    """قراءة سر الـ IPC الداخلي من متغير البيئة أو ملف .internal_secret (أو توليد سر عشوائي للجلسة)."""
    env_val = (os.environ.get("INTERNAL_API_SECRET") or "").strip()
    if env_val:
        return env_val
    if os.path.isfile(_INTERNAL_SECRET_FILE):
        try:
            with open(_INTERNAL_SECRET_FILE, "r", encoding="utf-8") as fp:
                for line in fp:
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    if "=" in line:
                        k, v = line.split("=", 1)
                        if k.strip() == "INTERNAL_API_SECRET" and v.strip():
                            return v.strip().strip('"').strip("'")
                    else:
                        return line
        except Exception:
            pass
    return secrets.token_urlsafe(32)


# ══════════════════════════════════════════════════════════════════
# 1. مخزن السجلات الحلقي المحدود (Bounded Monotonic Log Store)
# ══════════════════════════════════════════════════════════════════

class BoundedLogStore:
    """مخزن سجلات محدود بالذاكرة لكل قلعة برقم تسلسلي تصاعدي يمنع التسريب ويدعم إعادة الاتصال."""

    def __init__(self, maxlen: int = LOG_BUFFER_MAXLEN):
        self._maxlen = maxlen
        self._lock = threading.Lock()
        self._seq: int = 0
        self._buffers: Dict[str, Deque[Tuple[int, str]]] = {}

    def push(self, identifier: str, msg: str) -> int:
        key = str(identifier or "").strip()
        if not key:
            return 0
        with self._lock:
            self._seq += 1
            seq = self._seq
            buf = self._buffers.get(key)
            if buf is None:
                buf = deque(maxlen=self._maxlen)
                self._buffers[key] = buf
            buf.append((seq, msg))
            return seq

    def ensure(self, identifier: str) -> None:
        key = str(identifier or "").strip()
        if not key:
            return
        with self._lock:
            if key not in self._buffers:
                self._buffers[key] = deque(maxlen=self._maxlen)

    def clear(self, *identifiers: Any) -> None:
        """تفريغ سجلات قلعة محذوفة من الذاكرة لمنع أي تراكم طويل الأمد."""
        with self._lock:
            for raw_id in identifiers:
                key = str(raw_id or "").strip()
                if key:
                    self._buffers.pop(key, None)

    def fetch_since(
        self,
        identifiers: Iterable[str],
        after_seq: int = 0,
        limit: int = 50,
    ) -> Dict[str, Any]:
        seen: Set[int] = set()
        collected: List[Tuple[int, str]] = []
        with self._lock:
            cur_seq = self._seq
            for raw_id in identifiers:
                key = str(raw_id or "").strip()
                if not key:
                    continue
                buf = self._buffers.get(key)
                if not buf:
                    continue
                for seq, line in buf:
                    if seq > after_seq and seq not in seen:
                        seen.add(seq)
                        collected.append((seq, line))
        collected.sort(key=lambda item: item[0])
        if limit > 0 and len(collected) > limit:
            collected = collected[:limit]
        last_seq = collected[-1][0] if collected else max(after_seq, cur_seq if after_seq == 0 else after_seq)
        return {
            "lines": [[s, ln] for s, ln in collected],
            "last_seq": last_seq,
        }


# ══════════════════════════════════════════════════════════════════
# 2. وكيل قراءة موحد لحالة البوت (BotSnapshot)
# ══════════════════════════════════════════════════════════════════

class BotSnapshot:
    """كائن قراءة خفيف يطابق واجهة الخصائص التي يقرؤها api_server من CastleBot."""

    __slots__ = (
        "_info",
        "email",
        "castle_id",
        "user_id",
        "is_running",
        "conn_state",
        "status_message",
        "next_run_time",
        "is_password_error",
        "is_sealed",
        "seal_type",
        "seal_reason",
        "is_task_alive",
    )

    def __init__(self, info: Dict[str, Any], is_task_alive: bool = False):
        self._info = info
        self.email: str = str(info.get("email") or "")
        self.castle_id: str = str(info.get("castle_id") or "")
        self.user_id: str = str(info.get("user_id") or "")
        self.is_running: bool = bool(info.get("is_running", False))
        self.conn_state: str = str(info.get("conn_state") or "idle")
        self.status_message: str = str(info.get("status_message") or "")
        self.next_run_time: Optional[str] = info.get("next_run_time")
        self.is_password_error: bool = bool(info.get("is_password_error", False))
        self.is_sealed: bool = bool(info.get("is_sealed", False))
        self.seal_type: Optional[int] = info.get("seal_type")
        self.seal_reason: str = str(info.get("seal_reason") or "")
        self.is_task_alive: bool = bool(is_task_alive)

    def get_live_info(self) -> Dict[str, Any]:
        return dict(self._info)


# ══════════════════════════════════════════════════════════════════
# 3. تنفيذ عمليات البروكسي الموحدة (Single Source of Truth)
# ══════════════════════════════════════════════════════════════════

def execute_proxy_action_sync(action: str, payload: Optional[Dict[str, Any]] = None) -> Any:
    """تنفيذ متزامن لعمليات proxy_manager غير الشبكية داخل مالك البروكسي الوحيد."""
    import proxy as proxy_pkg

    p = payload or {}
    if action == "status":
        return proxy_pkg.proxy_status()
    if action == "get_ips":
        return proxy_pkg.get_proxy_ips()
    if action == "get_proxy_ip_for_email":
        return proxy_pkg.get_proxy_ip_for_email(str(p.get("email", "") or ""))
    if action == "is_enabled":
        return bool(proxy_pkg.is_proxy_enabled())
    if action == "get_server_public_ip":
        return proxy_pkg.get_server_public_ip()
    if action == "get_for_account":
        return proxy_pkg.get_proxy_for_account(
            str(p.get("email", "") or ""),
            user_id=p.get("user_id"),
        )
    if action == "sync_castle_index":
        return proxy_pkg.sync_castle_proxy_index(
            str(p.get("email", "") or ""),
            user_id=p.get("user_id"),
        )
    if action == "remove_castle":
        return proxy_pkg.remove_castle_proxy(str(p.get("email", "") or ""))
    if action == "remove_user_bindings":
        return proxy_pkg.remove_user_proxy_bindings(
            str(p.get("user_id", "") or ""),
            list(p.get("emails") or []),
        )
    if action == "assign_castle":
        return proxy_pkg.assign_castle_to_proxy(
            str(p.get("castle_email", "") or ""),
            p.get("proxy_index"),
        )
    if action == "assign_user":
        return proxy_pkg.assign_user_to_proxy(
            str(p.get("user_id", "") or ""),
            p.get("proxy_index"),
        )
    if action == "drain":
        return proxy_pkg.drain_proxies(
            proxy_ips=p.get("proxy_ips") or None,
            proxy_indices=p.get("proxy_indices") or None,
        )
    if action == "restore":
        return proxy_pkg.restore_proxy(
            proxy_ip=str(p.get("proxy_ip", "") or "").strip() or None,
            proxy_index=p.get("proxy_index"),
        )
    if action == "rebalance":
        return proxy_pkg.rebalance_proxies(
            scope=str(p.get("scope", "stopped") or "stopped"),
            dry_run=bool(p.get("dry_run", True)),
            running_emails=p.get("running_emails") or [],
        )
    if action == "unbind_castle":
        return proxy_pkg.unbind_castle(str(p.get("castle_email", "") or ""))
    if action == "unbind_user":
        return proxy_pkg.unbind_user(str(p.get("user_id", "") or ""))
    if action == "list_webshare_accounts":
        return proxy_pkg.list_webshare_accounts()
    if action == "add_webshare_account":
        return proxy_pkg.add_webshare_account(
            str(p.get("name", "") or ""),
            str(p.get("api_key", "") or ""),
        )
    if action == "delete_webshare_account":
        return proxy_pkg.delete_webshare_account(str(p.get("account_id", "") or ""))
    if action == "activate_webshare_account":
        return proxy_pkg.activate_webshare_account(str(p.get("account_id", "") or ""))
    if action == "sync_proxies":
        return proxy_pkg.sync_proxies_from_webshare(
            hold_new_as_drained=bool(p.get("hold_new_as_drained", True)),
        )
    if action == "get_network_mode":
        st = proxy_pkg.proxy_status()
        return {
            "mode": proxy_pkg.get_network_mode(),
            "enabled": bool(proxy_pkg.is_proxy_enabled()),
            "total_proxies": st.get("total", 0),
            "residential_count": st.get("residential_count", 0),
            "free_count": st.get("free_count", 0),
            "server_ip": st.get("server_ip", ""),
            "active_account": st.get("active_account"),
        }
    if action == "set_network_mode":
        mode = str(p.get("mode", "") or "").strip().lower()
        active_mode = proxy_pkg.set_network_mode(mode)
        return {
            "mode": active_mode,
            "enabled": bool(proxy_pkg.is_proxy_enabled()),
        }
    raise ValueError(f"Unknown sync proxy action: {action}")


async def execute_proxy_action(action: str, payload: Optional[Dict[str, Any]] = None) -> Any:
    """تنفيذ أي عملية على proxy_manager محلياً داخل مالك البروكسي الوحيد (EngineRuntime)."""
    if action == "test_single":
        import proxy as proxy_pkg
        p = payload or {}
        return await proxy_pkg.test_single_proxy(str(p.get("proxy_url", "") or "").strip())
    if action == "sync_proxies":
        import proxy as proxy_pkg
        p = payload or {}
        return await asyncio.to_thread(
            proxy_pkg.sync_proxies_from_webshare,
            bool(p.get("hold_new_as_drained", True)),
        )
    return execute_proxy_action_sync(action, payload)


# ══════════════════════════════════════════════════════════════════
# 4. محرك التشغيل الموحد (EngineRuntime)
# ══════════════════════════════════════════════════════════════════

class EngineRuntime:
    """
    المالك المركزي الوحيد للبوتات الحية، البروكسي، التشغيل التدريجي، الاستئناف،
    مراقب الباقات، السجلات الحلقية، والتحديث الساخن.
    يُستخدم مباشرة داخل bot_engine.py (Split Mode) أو داخل LocalEngineClient (Embedded Mode).
    """

    def __init__(self, on_cache_invalidate: Optional[Callable[[Optional[Iterable[str]]], None]] = None):
        from bot_manager import BotManager

        db.init_db()
        self.bot_manager = BotManager()
        self.logs = BoundedLogStore(maxlen=LOG_BUFFER_MAXLEN)
        self._on_cache_invalidate = on_cache_invalidate

        self.deploy_mode: bool = False
        self.gradual_running: bool = False
        self.deploying_cids: Set[str] = set()
        self.deploying_emails: Set[str] = set()
        self._gradual_cancel_event: Optional[asyncio.Event] = None
        self._gradual_task: Optional[asyncio.Task] = None
        self._auto_resume_task: Optional[asyncio.Task] = None
        self._expiry_task: Optional[asyncio.Task] = None
        self._gradual_progress: Dict[str, Any] = {
            "running": False,
            "total": 0,
            "started": 0,
            "skipped": 0,
        }
        self._startup_resume_cids: List[str] = []
        self._reconcile_startup_state()

    def _invalidate(self, castle_ids: Optional[Iterable[str]] = None) -> None:
        if self._on_cache_invalidate:
            try:
                self._on_cache_invalidate(castle_ids)
            except Exception:
                pass

    def _read_auto_resume_file(self) -> List[Dict[str, Any]]:
        if not os.path.exists(_AUTO_RESUME_FILE):
            return []
        try:
            with open(_AUTO_RESUME_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, list) else []
        except Exception as exc:
            log.warning(f"⚠️ تعذر قراءة auto_resume.json: {exc}")
            return []

    def _reconcile_startup_state(self) -> None:
        try:
            items = self._read_auto_resume_file()
            cids = [str(x.get("castle_id")).strip() for x in items if isinstance(x, dict) and x.get("castle_id")]
            self._startup_resume_cids = cids
            if cids:
                self.deploy_mode = True
                self.deploying_cids.update(cids)
                self.deploying_emails.update(
                    str(x.get("email")).strip().lower()
                    for x in items
                    if isinstance(x, dict) and x.get("email")
                )
            cleaned = db.reset_stuck_castles_db(exclude_castle_ids=cids or None)
            log.info(
                f"✓ [Engine] تسوية حالات القلاع العالقة عند الإقلاع (تنظيف: {cleaned}، بانتظار الاستئناف: {len(cids)})."
            )
        except Exception as exc:
            log.warning(f"⚠️ [Engine] تعذر تسوية حالات القلاع عند الإقلاع: {exc}")

    async def start_background_workers(self) -> None:
        if self._startup_resume_cids or os.path.exists(_AUTO_RESUME_FILE):
            self._auto_resume_task = asyncio.create_task(self._handle_auto_resume(), name="engine-auto-resume")
        self._expiry_task = asyncio.create_task(self._subscription_expiry_watchdog(), name="engine-subscription-expiry")

    async def shutdown(self) -> None:
        log.info("🛑 [Engine] يستعد للإغلاق — إيقاف جميع البوتات النشطة بأمان...")
        for bg in (self._gradual_task, self._auto_resume_task, self._expiry_task):
            if bg and not bg.done():
                bg.cancel()
                try:
                    await asyncio.wait_for(bg, timeout=2.0)
                except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                    pass
        try:
            await self.bot_manager.stop_all()
            log.info("✓ [Engine] تم إيقاف كافة البوتات النشطة بنجاح.")
        except Exception as exc:
            log.error(f"خطأ أثناء إيقاف البوتات عند الإغلاق: {exc}")

    # ── مساعدات الحالة والخلط ─────────────────────────────────────

    def get_gradual_progress(self) -> Dict[str, Any]:
        is_active = bool(self.gradual_running and self._gradual_task and not self._gradual_task.done())
        total = int(self._gradual_progress.get("total") or 0) if is_active else 0
        started = int(self._gradual_progress.get("started") or 0) if is_active else 0
        skipped = int(self._gradual_progress.get("skipped") or 0) if is_active else 0
        remaining = max(0, total - started - skipped) if is_active else 0
        return {
            "running": is_active,
            "total": total,
            "started": started,
            "skipped": skipped,
            "remaining": remaining,
        }

    def _set_deploying_marks(self, castles: Iterable[Dict[str, Any]], message: str) -> List[str]:
        cids: List[str] = []
        for c in castles:
            cid = str(c.get("castle_id", "")).strip()
            em = str(c.get("email", "")).strip().lower()
            if cid:
                cids.append(cid)
                self.deploying_cids.add(cid)
            if em:
                self.deploying_emails.add(em)
        if cids:
            db.set_castles_deploying_db(cids, message=message)
            self._invalidate(cids)
        return cids

    def _clear_deploying_mark(self, castle_id: Optional[str] = None, email: Optional[str] = None) -> None:
        if castle_id:
            self.deploying_cids.discard(str(castle_id).strip())
            self._invalidate([str(castle_id).strip()])
        if email:
            self.deploying_emails.discard(str(email).strip().lower())

    @staticmethod
    def _interleave_shuffle(castles: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        خلط وتناوب ذكي للإقلاع التدريجي (Proxy Round-Robin + Kingdom/User Interleaving):
          1. يجمّع القلاع حسب البروكسي (proxy_index) بحيث لا تقلع قلعتان متتاليتان على نفس البروكسي أبداً
             (مع 10 بروكسيات × 10-15ث = ~دقيقتين بين كل قلعة وأخرى على نفس البروكسي تلقائياً).
          2. داخل كل بروكسي يفرّق الممالك والمستخدمين بالتناوب حتى لا تتتابع قلعتان من نفس المملكة أو المالك.
          3. في النمط المباشر أو للقلاع غير المربوطة، يتراجع تلقائياً للتناوب حسب المستخدم.
        """
        if len(castles) <= 1:
            return list(castles)

        prof_by_email: Dict[str, Dict[str, Any]] = {}
        try:
            for p in db.get_all_castles_proxy_profile():
                prof_by_email[p["email"]] = p
        except Exception:
            pass

        total_proxies = 0
        try:
            import proxy as proxy_pkg
            if proxy_pkg.is_proxy_enabled():
                total_proxies = len(proxy_pkg.get_proxy_ips() or [])
        except Exception:
            pass

        def _round_robin_groups(items: List[Dict[str, Any]], key_fn) -> List[Dict[str, Any]]:
            sub: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
            for it in items:
                sub[key_fn(it)].append(it)
            for grp in sub.values():
                random.shuffle(grp)
            qs = list(sub.values())
            random.shuffle(qs)
            out: List[Dict[str, Any]] = []
            while qs:
                for q in qs:
                    if q:
                        out.append(q.pop(0))
                qs = [q for q in qs if q]
            return out

        proxy_buckets: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for c in castles:
            em = str(c.get("email") or "").strip().lower()
            prof = prof_by_email.get(em) or {}
            raw_idx = prof.get("proxy_index")
            if raw_idx is None:
                raw_idx = c.get("proxy_index")
            try:
                pidx = int(raw_idx) if raw_idx is not None else -1
            except (TypeError, ValueError):
                pidx = -1

            if pidx >= 0 and total_proxies > 0:
                bkey = f"p:{pidx % total_proxies}"
            elif pidx >= 0:
                bkey = f"p:{pidx}"
            else:
                bkey = f"u:{str(c.get('user_id') or prof.get('user_id') or 'unknown')}"
            proxy_buckets[bkey].append(c)

        # داخل كل بروكسي: تناوب بين الممالك (أو المستخدمين إذا كانت المملكة غير معروفة)
        def _inner_key(c: Dict[str, Any]) -> str:
            em = str(c.get("email") or "").strip().lower()
            prof = prof_by_email.get(em) or {}
            k_id = str(prof.get("kingdom_id") or c.get("kingdom_id") or "").strip()
            uid = str(c.get("user_id") or prof.get("user_id") or "unknown").strip()
            return f"k:{k_id}" if k_id else f"u:{uid}"

        queues = [_round_robin_groups(grp, _inner_key) for grp in proxy_buckets.values()]
        random.shuffle(queues)
        result: List[Dict[str, Any]] = []
        while queues:
            for q in queues:
                if q:
                    result.append(q.pop(0))
            queues = [q for q in queues if q]
        return result

    def is_bot_active(self, email: str) -> bool:
        em = str(email or "").strip()
        if not em:
            return False
        bot = self.bot_manager.get_bot(em)
        if bot and getattr(bot, "is_running", False):
            return True
        task = self.bot_manager.tasks.get(em) or self.bot_manager.tasks.get(em.lower())
        if task and not task.done():
            return True
        return False

    def _collect_eligible_castles(self, skip_active: bool = False) -> List[Dict[str, Any]]:
        all_castles = sorted(db.get_all_castles(), key=lambda row: str(row.get("created_at") or ""))
        running_by_uid: Dict[str, int] = defaultdict(int)
        running_cids: Set[str] = set()
        running_emails: Set[str] = set()
        if skip_active:
            for c in all_castles:
                cid = str(c.get("castle_id", "")).strip()
                uid = str(c.get("user_id", "")).strip()
                em = str(c.get("email", "")).strip()
                if self.is_bot_active(em):
                    if cid:
                        running_cids.add(cid)
                    if em:
                        running_emails.add(em.lower())
                    if uid:
                        running_by_uid[uid] += 1

        eligible: List[Dict[str, Any]] = []
        sub_cache: Dict[str, Tuple[bool, str]] = {}
        user_cache: Dict[str, Optional[Dict[str, Any]]] = {}
        per_user_planned: Dict[str, int] = defaultdict(int, running_by_uid)

        for c in all_castles:
            cid = str(c.get("castle_id", "")).strip()
            uid = str(c.get("user_id", "")).strip()
            em = str(c.get("email", "")).strip()
            if not cid or not em or not c.get("is_active", 1):
                continue
            if skip_active and (cid in running_cids or em.lower() in running_emails):
                continue
            c_st = str(c.get("state", "")).strip().lower()
            conn_st = str(c.get("conn_state", "")).strip().lower()
            if c_st in ("pending", "rejected", "error", "sealed", "banned"):
                continue
            if conn_st in ("error", "sealed", "sealed_banned", "banned"):
                continue
            if uid:
                if uid not in sub_cache:
                    sub_cache[uid] = db.check_user_subscription_db(uid)
                if not sub_cache[uid][0]:
                    continue
                if uid not in user_cache:
                    user_cache[uid] = db.get_user(uid)
                owner = user_cache[uid]
                if owner and not tenants.is_super_admin(owner):
                    max_allowed = max(0, int(owner.get("max_castles") or 0))
                    if per_user_planned[uid] >= max_allowed:
                        continue
                    per_user_planned[uid] += 1
            raw_cfg = c.get("config") or {}
            if isinstance(raw_cfg, str):
                try:
                    raw_cfg = json.loads(raw_cfg) if raw_cfg.strip() else {}
                except Exception:
                    raw_cfg = {}
            eligible.append({
                "castle_id": cid,
                "user_id": uid,
                "email": em,
                "password": c.get("password", ""),
                "config": raw_cfg,
                "loop_interval": db.normalize_loop_interval(c.get("loop_interval")),
            })
        return eligible

    def _make_log_callback(self, cid: str, email: str) -> Callable[[str], None]:
        self.logs.ensure(cid)
        if email and email != cid:
            self.logs.ensure(email)

        def _cb(msg: str) -> None:
            self.logs.push(cid, msg)
            if email and email != cid:
                self.logs.push(email, msg)

        return _cb

    async def start_bot(
        self,
        email: str,
        *,
        config: Optional[Dict[str, Any]] = None,
        password: str = "",
        castle_id: str = "",
        user_id: str = "",
        loop_interval: Optional[int] = None,
    ) -> bool:
        cid = str(castle_id or email).strip()
        em = str(email).strip()
        self._clear_deploying_mark(cid, em)
        started = await self.bot_manager.start_bot(
            em,
            config=config if isinstance(config, dict) else {},
            password=password or "",
            castle_id=cid,
            user_id=user_id or "",
            loop_interval=loop_interval,
            log_callback=self._make_log_callback(cid, em),
        )
        return bool(started)

    async def launch_castle(self, castle: Dict[str, Any]) -> bool:
        cid = str(castle.get("castle_id", "")).strip()
        em = str(castle.get("email", "")).strip()
        uid = str(castle.get("user_id", "")).strip()
        if not cid or not em:
            return False
        existing = self.bot_manager.get_bot(em)
        if existing and existing.is_running:
            self._clear_deploying_mark(cid, em)
            return False
        started = await self.start_bot(
            em,
            config=castle.get("config") if isinstance(castle.get("config"), dict) else {},
            password=castle.get("password", ""),
            castle_id=cid,
            user_id=uid,
            loop_interval=castle.get("loop_interval"),
        )
        if started:
            db.upsert_castle_conn_state(
                castle_id=cid,
                conn_state="starting",
                state="running",
                status_message="جاري الاتصال واستئناف العمل...",
            )
            self._invalidate([cid])
        return bool(started)

    async def stop_bot(self, email: str) -> bool:
        return bool(await self.bot_manager.stop_bot(email))

    async def stop_all(self) -> None:
        await self.bot_manager.stop_all()

    def reload_bot_config(self, email: str) -> bool:
        bot = self.bot_manager.get_bot(email)
        if bot is None:
            return False
        bot.reload_config_from_db()
        return True

    def reset_bot_credentials(self, email: str, password: str) -> bool:
        bot = self.bot_manager.get_bot(email)
        if bot is None:
            return False
        bot.is_password_error = False
        bot.password = password
        bot.conn_state = "disconnected"
        bot.status_message = ""
        return True

    async def send_game_command(
        self,
        email: str,
        cmd: str,
        subcmd: str,
        data: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        bot = self.bot_manager.get_bot(email)
        if bot and bot.conn and bot.conn.is_connected:
            resp = await bot.conn.query(str(cmd), str(subcmd), data or {}, timeout=8.0)
            return {"status": "ok", "source": "live_connection", "response": resp}

        from core.game_client import RosClient

        def _exec_direct():
            client = RosClient(email=email)
            try:
                return client.execute_command(str(cmd), str(subcmd), data or {})
            finally:
                client.close()

        res = await asyncio.to_thread(_exec_direct)
        return {"status": "ok", "source": "direct_ros_client", "response": res}

    def get_logs(self, castle_id: str, email: Optional[str] = None, after_seq: int = 0, limit: int = 50) -> Dict[str, Any]:
        ids = [castle_id]
        if email and email != castle_id:
            ids.append(email)
        # ضمان ربط الـ callback للبوت النشط
        target_em = email or castle_id
        bot = self.bot_manager.get_bot(target_em)
        if bot and bot._log_callback is None:
            bot._log_callback = self._make_log_callback(castle_id, target_em)
        return self.logs.fetch_since(ids, after_seq=after_seq, limit=limit)

    def clear_logs(self, castle_id: str, email: Optional[str] = None) -> None:
        self.logs.clear(castle_id, email)

    # ── المهام الخلفية: التشغيل التدريجي، الاستئناف، مراقب الباقات ──

    @staticmethod
    async def _wait_gradual_delay(cancel_event: asyncio.Event, delay_sec: float) -> bool:
        try:
            await asyncio.wait_for(cancel_event.wait(), timeout=delay_sec)
            return True
        except asyncio.TimeoutError:
            return cancel_event.is_set()

    async def _gradual_start_worker(self, castles: List[Dict[str, Any]], cancel_event: asyncio.Event) -> None:
        started = 0
        skipped = 0
        total = len(castles)
        self._gradual_progress.update({"running": True, "total": total, "started": 0, "skipped": 0})
        try:
            for idx, c in enumerate(castles):
                if cancel_event.is_set():
                    log.info(f"🛑 [Gradual] تم إلغاء التشغيل التدريجي بعد {started}/{total} حساب.")
                    break
                cid = str(c.get("castle_id", "")).strip()
                em = str(c.get("email", "")).strip()
                launched_now = False
                try:
                    live_row = db.get_castle_by_id(cid)
                    if not live_row or not live_row.get("is_active", 1):
                        skipped += 1
                        self._gradual_progress["skipped"] = skipped
                        self._clear_deploying_mark(cid, em)
                        continue
                    live_st = str(live_row.get("state") or "").strip().lower()
                    live_conn = str(live_row.get("conn_state") or "").strip().lower()
                    if live_st in ("pending", "rejected", "error", "sealed", "banned") or live_conn in ("error", "sealed", "sealed_banned", "banned"):
                        skipped += 1
                        self._gradual_progress["skipped"] = skipped
                        self._clear_deploying_mark(cid, em)
                        continue
                    owner_uid = str(live_row.get("user_id") or c.get("user_id") or "").strip()
                    if owner_uid:
                        ok_sub, _ = db.check_user_subscription_db(owner_uid)
                        if not ok_sub:
                            skipped += 1
                            self._gradual_progress["skipped"] = skipped
                            self._clear_deploying_mark(cid, em)
                            continue
                        owner_rec = db.get_user(owner_uid)
                        if owner_rec and not tenants.is_super_admin(owner_rec):
                            max_allowed = max(0, int(owner_rec.get("max_castles") or 0))
                            running_now = sum(
                                1 for uc in db.get_user_castles_summary(owner_uid)
                                if self.is_bot_active(uc.get("email") or "")
                            )
                            if running_now >= max_allowed:
                                skipped += 1
                                self._gradual_progress["skipped"] = skipped
                                self._clear_deploying_mark(cid, em)
                                continue

                    ok = await self.launch_castle(c)
                    if ok:
                        launched_now = True
                        started += 1
                        self._gradual_progress["started"] = started
                        log.info(f"✅ [Gradual] ({started}/{total}) بدأ: {em or cid[:8]}")
                    else:
                        skipped += 1
                        self._gradual_progress["skipped"] = skipped
                except Exception as exc:
                    skipped += 1
                    self._gradual_progress["skipped"] = skipped
                    self._clear_deploying_mark(cid, em)
                    log.warning(f"⚠️ [Gradual] تعذر تشغيل {em or cid}: {exc}")

                if launched_now and idx < total - 1 and not cancel_event.is_set():
                    delay = random.uniform(GRADUAL_DELAY_MIN_SEC, GRADUAL_DELAY_MAX_SEC)
                    if await self._wait_gradual_delay(cancel_event, delay):
                        log.info(f"🛑 [Gradual] توقف الانتظار بسبب إشارة الإلغاء ({started}/{total}).")
                        break

            log.info(f"🎉 [Gradual] اكتمل: شُغّل {started}، تخطي {skipped} من أصل {total}.")
        except asyncio.CancelledError:
            log.info(f"🛑 [Gradual] تم إلغاء مهمة التشغيل التدريجي ({started}/{total}).")
            raise
        finally:
            self.gradual_running = False
            self.deploy_mode = False
            self._gradual_progress.update({"running": False, "total": 0, "started": 0, "skipped": 0})
            self.deploying_cids.clear()
            self.deploying_emails.clear()
            self._invalidate()
            log.info("🔓 [Gradual] تم فتح قفل النشر وإنهاء التشغيل التدريجي.")

    async def _handle_auto_resume(self) -> None:
        try:
            await asyncio.sleep(1.0)
            to_resume = self._read_auto_resume_file()
            if os.path.exists(_AUTO_RESUME_FILE):
                try:
                    os.remove(_AUTO_RESUME_FILE)
                except Exception as exc:
                    log.warning(f"⚠️ تعذر حذف auto_resume.json بعد قراءته: {exc}")
            if not to_resume:
                return

            self.deploy_mode = True
            self.gradual_running = True
            cancel_ev = asyncio.Event()
            self._gradual_cancel_event = cancel_ev

            eligible_to_resume: List[Dict[str, Any]] = []
            sub_cache: Dict[str, Tuple[bool, str]] = {}
            user_cache: Dict[str, Optional[Dict[str, Any]]] = {}
            per_user_count: Dict[str, int] = defaultdict(int)
            for item in to_resume:
                if not isinstance(item, dict):
                    continue
                cid = str(item.get("castle_id", "")).strip()
                uid = str(item.get("user_id", "")).strip()
                if not cid:
                    continue
                c = db.get_castle_by_id(cid, uid or None)
                if not c:
                    self._clear_deploying_mark(cid, item.get("email"))
                    db.upsert_castle_conn_state(cid, conn_state="idle", state="idle", status_message="غير نشط")
                    continue
                c_st = str(c.get("state") or "").strip().lower()
                conn_st = str(c.get("conn_state") or "").strip().lower()
                if not c.get("is_active", 1) or c_st in ("pending", "rejected", "error", "sealed", "banned") or conn_st in ("error", "sealed", "sealed_banned", "banned"):
                    self._clear_deploying_mark(cid, c.get("email") or item.get("email"))
                    preserved_state = c_st if c_st in ("pending", "rejected", "error", "sealed", "banned") else "idle"
                    db.upsert_castle_conn_state(cid, conn_state="idle" if preserved_state == "idle" else conn_st, state=preserved_state)
                    continue
                effective_uid = uid or str(c.get("user_id", "")).strip()
                if effective_uid:
                    if effective_uid not in sub_cache:
                        sub_cache[effective_uid] = db.check_user_subscription_db(effective_uid)
                    valid, reason = sub_cache[effective_uid]
                    if not valid:
                        self._clear_deploying_mark(cid, c.get("email"))
                        db.upsert_castle_conn_state(cid, conn_state="idle", state="idle", status_message=f"متوقف: {reason}")
                        continue
                    if effective_uid not in user_cache:
                        user_cache[effective_uid] = db.get_user(effective_uid)
                    owner = user_cache[effective_uid]
                    if owner and not tenants.is_super_admin(owner):
                        max_allowed = max(0, int(owner.get("max_castles") or 0))
                        if per_user_count[effective_uid] >= max_allowed:
                            self._clear_deploying_mark(cid, c.get("email"))
                            db.upsert_castle_conn_state(cid, conn_state="idle", state="idle", status_message=f"متوقف: وصلت للحد الأقصى ({max_allowed})")
                            continue
                        per_user_count[effective_uid] += 1
                raw_cfg = c.get("config") or {}
                if isinstance(raw_cfg, str):
                    try:
                        raw_cfg = json.loads(raw_cfg) if raw_cfg.strip() else {}
                    except Exception:
                        raw_cfg = {}
                eligible_to_resume.append({
                    "castle_id": cid,
                    "user_id": effective_uid,
                    "email": c.get("email", item.get("email", "")),
                    "password": c.get("password", ""),
                    "config": raw_cfg,
                    "loop_interval": db.normalize_loop_interval(c.get("loop_interval")),
                })

            if not eligible_to_resume:
                self.gradual_running = False
                self.deploy_mode = False
                self.deploying_cids.clear()
                self.deploying_emails.clear()
                return

            shuffled = self._interleave_shuffle(eligible_to_resume)
            log.info(f"🔄 [Auto-Resume] بدء استئناف {len(shuffled)} بوت تدريجياً...")
            await self._gradual_start_worker(shuffled, cancel_ev)
        except asyncio.CancelledError:
            self.gradual_running = False
            self.deploy_mode = False
            raise
        except Exception as exc:
            log.error(f"⚠️ [Auto-Resume] خطأ غير متوقع: {exc}", exc_info=True)
            self.gradual_running = False
            self.deploy_mode = False
            self.deploying_cids.clear()
            self.deploying_emails.clear()

    async def _subscription_expiry_watchdog(self) -> None:
        last_prune_mono = 0.0
        while True:
            try:
                await asyncio.sleep(60.0)
                stopped_targets = await asyncio.to_thread(db.expire_due_user_subscriptions)
                if stopped_targets:
                    for t in stopped_targets:
                        em = t.get("email")
                        if em:
                            try:
                                await self.bot_manager.stop_bot(em)
                            except Exception:
                                pass
                    self._invalidate([t["castle_id"] for t in stopped_targets if t.get("castle_id")])

                # تنظيف تلقائي مزدوج لسجل الأحداث (180 يوماً / حد أقصى 10,000 سجل) مرة كل 24 ساعة
                now_mono = time.monotonic()
                if last_prune_mono == 0.0 or (now_mono - last_prune_mono) >= 86400.0:
                    last_prune_mono = now_mono
                    deleted_old = await asyncio.to_thread(db.prune_old_subscription_audit_logs, 180, 10000)
                    if deleted_old > 0:
                        log.info(f"🧹 [AuditLog] تم تنظيف {deleted_old} سجل أحداث قديم/زائد تلقائياً.")
            except asyncio.CancelledError:
                break
            except Exception as exc:
                log.warning(f"⚠️ خطأ في مراقب انتهاء الاشتراكات: {exc}")

    # ── أوامر النشر والتشغيل الجماعي ──────────────────────────────

    def deploy_lock(self) -> Dict[str, Any]:
        self.deploy_mode = True
        log.warning("🔒 [Deploy Lock] وضع النشر مُفعّل — تم تعليق تشغيل أي بوت جديد.")
        return {"status": "locked", "deploy_mode": True}

    def deploy_unlock(self) -> Dict[str, Any]:
        self.deploy_mode = False
        log.info("🔓 [Deploy Unlock] وضع النشر أُلغي — يمكن تشغيل البوتات مجدداً.")
        return {"status": "unlocked", "deploy_mode": False}

    async def save_running_state(self) -> Dict[str, Any]:
        self.deploy_mode = True
        if self._gradual_cancel_event is not None:
            self._gradual_cancel_event.set()
        if self._gradual_task and not self._gradual_task.done():
            self._gradual_task.cancel()
            try:
                await asyncio.wait_for(self._gradual_task, timeout=2.0)
            except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                pass
        self.gradual_running = False

        active_entries: List[Dict[str, Any]] = []
        seen_cids: Set[str] = set()
        for em, bot in list(self.bot_manager.bots.items()):
            task = self.bot_manager.tasks.get(em)
            is_alive = bool(
                bot.is_running
                or bot.conn_state in ("starting", "running", "connected", "waiting", "reconnecting")
                or (task and not task.done())
            )
            if not is_alive:
                continue
            cid = getattr(bot, "castle_id", None) or ""
            uid = getattr(bot, "user_id", None) or ""
            if not cid or not uid:
                c_rec = db.get_castle_by_id(em)
                if c_rec:
                    cid = cid or str(c_rec.get("castle_id", ""))
                    uid = uid or str(c_rec.get("user_id", ""))
            if cid and cid not in seen_cids:
                seen_cids.add(cid)
                active_entries.append({"castle_id": cid, "user_id": uid, "email": em})

        deploy_msg = "جاري رفع التغييرات إلى السيرفر... سيتم استئناف البوت تلقائياً"
        if active_entries:
            self._set_deploying_marks(active_entries, deploy_msg)
            tmp_path = f"{_AUTO_RESUME_FILE}.tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(active_entries, f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, _AUTO_RESUME_FILE)
            log.info(f"💾 [Auto-Resume Prep] تم حفظ {len(active_entries)} بوت نشط ووسمها بـ deploying.")
        elif os.path.exists(_AUTO_RESUME_FILE):
            prev_entries = self._read_auto_resume_file()
            if prev_entries:
                active_entries = prev_entries

        try:
            await self.bot_manager.stop_all()
        except Exception as exc:
            log.warning(f"⚠️ [Auto-Resume Prep] خطأ أثناء إيقاف البوتات: {exc}")

        return {
            "status": "success",
            "count": len(active_entries),
            "castles": [x["castle_id"] for x in active_entries],
        }

    async def gradual_start(self) -> Dict[str, Any]:
        if self.gradual_running and self._gradual_task and not self._gradual_task.done():
            return {"status": "rejected", "message": "عملية تشغيل تدريجي جارية بالفعل — انتظر انتهاءها أو ألغِها أولاً"}
        eligible = self._collect_eligible_castles(skip_active=False)
        if not eligible:
            return {"status": "empty", "message": "لا توجد حسابات مؤهلة للتشغيل"}
        self.gradual_running = True
        self.deploy_mode = True
        cancel_ev = asyncio.Event()
        self._gradual_cancel_event = cancel_ev
        self._set_deploying_marks(eligible, "جاري استئناف البوت تدريجياً... (وضع التحديث)")
        shuffled = self._interleave_shuffle(eligible)
        self._gradual_task = asyncio.create_task(self._gradual_start_worker(shuffled, cancel_ev), name="gradual-start")
        return {
            "status": "started",
            "total": len(shuffled),
            "message": f"بدأ التشغيل التدريجي لـ {len(shuffled)} حساب ({int(GRADUAL_DELAY_MIN_SEC)}-{int(GRADUAL_DELAY_MAX_SEC)} ثانية بين كل حساب)",
        }

    async def gradual_start_idle(self) -> Dict[str, Any]:
        if self.gradual_running and self._gradual_task and not self._gradual_task.done():
            return {
                "status": "already_running",
                "gradual_startup": self.get_gradual_progress(),
                "message": "عملية تشغيل تدريجي جارية بالفعل",
            }
        eligible_idle = self._collect_eligible_castles(skip_active=True)
        if not eligible_idle:
            return {
                "status": "empty",
                "total": 0,
                "gradual_startup": self.get_gradual_progress(),
                "message": "لا توجد قلاع مؤهلة متوقفة للتشغيل حالياً",
            }
        self.gradual_running = True
        cancel_ev = asyncio.Event()
        self._gradual_cancel_event = cancel_ev
        shuffled = self._interleave_shuffle(eligible_idle)
        self._gradual_progress.update({"running": True, "total": len(shuffled), "started": 0, "skipped": 0})
        self._gradual_task = asyncio.create_task(self._gradual_start_worker(shuffled, cancel_ev), name="admin-gradual-start-eligible")
        return {
            "status": "started",
            "total": len(shuffled),
            "gradual_startup": self.get_gradual_progress(),
            "message": f"بدأ التشغيل التدريجي لـ {len(shuffled)} قلعة جاهزة",
        }

    async def internal_stop_all(self) -> Dict[str, Any]:
        if self._gradual_cancel_event is not None:
            self._gradual_cancel_event.set()
        if self._gradual_task and not self._gradual_task.done():
            self._gradual_task.cancel()
            try:
                await asyncio.wait_for(self._gradual_task, timeout=2.0)
            except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                pass
        self.gradual_running = False
        running_count = len(self.bot_manager.bots)
        await self.bot_manager.stop_all()
        reset_count = db.stop_all_castles_idle_db("تم إيقاف البوت بواسطة المشرف")
        self.deploy_mode = False
        self.deploying_cids.clear()
        self.deploying_emails.clear()
        self._invalidate()
        return {
            "status": "stopped",
            "count": running_count or reset_count,
            "message": f"تم إيقاف البوتات بنجاح ({running_count} نشط)",
        }

    async def cancel_start_queue(self, reset_db: bool = True) -> Dict[str, Any]:
        was_running = bool(self.gradual_running and self._gradual_task and not self._gradual_task.done())
        if self._gradual_cancel_event is not None:
            self._gradual_cancel_event.set()
        if self._gradual_task and not self._gradual_task.done():
            try:
                await asyncio.wait_for(self._gradual_task, timeout=2.0)
            except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                self._gradual_task.cancel()
        self.gradual_running = False
        self.deploy_mode = False
        self._gradual_progress.update({"running": False, "total": 0, "started": 0, "skipped": 0})
        self.deploying_cids.clear()
        self.deploying_emails.clear()
        if reset_db:
            db.reset_deploying_castles_to_idle_db("تم إلغاء التشغيل التدريجي")
        self._invalidate()
        return {
            "status": "cancelled" if was_running else "no_op",
            "gradual_startup": self.get_gradual_progress(),
            "message": (
                "تم إلغاء التشغيل التدريجي. الحسابات التي بدأت بالفعل مستمرة في العمل."
                if was_running
                else "لا توجد عملية تشغيل تدريجي جارية حالياً. تم تصفير أي حسابات متبقية."
            ),
        }

    async def restart_all(self) -> Dict[str, Any]:
        if self.gradual_running and self._gradual_task and not self._gradual_task.done():
            return {"status": "rejected", "message": "عملية تشغيل تدريجي جارية بالفعل — انتظر انتهاءها أو ألغِها أولاً"}
        running_castles: List[Dict[str, Any]] = []
        seen_cids: Set[str] = set()
        sub_cache: Dict[str, Tuple[bool, str]] = {}
        user_cache: Dict[str, Optional[Dict[str, Any]]] = {}
        per_user_count: Dict[str, int] = defaultdict(int)
        for em, bot in list(self.bot_manager.bots.items()):
            task = self.bot_manager.tasks.get(em)
            if not (bot.is_running or (task and not task.done())):
                continue
            cid = getattr(bot, "castle_id", None) or ""
            c_rec = db.get_castle_by_id(cid) if cid else db.get_castle_by_id(em)
            if not c_rec:
                continue
            rcid = str(c_rec.get("castle_id", "")).strip()
            ruid = str(c_rec.get("user_id", "")).strip()
            rc_st = str(c_rec.get("state") or "").strip().lower()
            rconn_st = str(c_rec.get("conn_state") or "").strip().lower()
            if not c_rec.get("is_active", 1) or rc_st in ("pending", "rejected", "error", "sealed", "banned") or rconn_st in ("error", "sealed", "sealed_banned", "banned"):
                continue
            if ruid:
                if ruid not in sub_cache:
                    sub_cache[ruid] = db.check_user_subscription_db(ruid)
                if not sub_cache[ruid][0]:
                    continue
                if ruid not in user_cache:
                    user_cache[ruid] = db.get_user(ruid)
                owner = user_cache[ruid]
                if owner and not tenants.is_super_admin(owner):
                    max_allowed = max(0, int(owner.get("max_castles") or 0))
                    if per_user_count[ruid] >= max_allowed:
                        continue
                    per_user_count[ruid] += 1
            if rcid and rcid not in seen_cids:
                seen_cids.add(rcid)
                raw_cfg = c_rec.get("config") or {}
                if isinstance(raw_cfg, str):
                    try:
                        raw_cfg = json.loads(raw_cfg) if raw_cfg.strip() else {}
                    except Exception:
                        raw_cfg = {}
                running_castles.append({
                    "castle_id": rcid,
                    "user_id": ruid,
                    "email": str(c_rec.get("email", em)),
                    "password": c_rec.get("password", ""),
                    "config": raw_cfg,
                    "loop_interval": db.normalize_loop_interval(c_rec.get("loop_interval")),
                })
        if not running_castles:
            return {"status": "empty", "message": "لا توجد بوتات شغالة حالياً لإعادة تشغيلها"}

        self.gradual_running = True
        self.deploy_mode = True
        cancel_ev = asyncio.Event()
        self._gradual_cancel_event = cancel_ev
        await self.bot_manager.stop_all()
        self._set_deploying_marks(running_castles, "جاري إعادة تشغيل البوت تدريجياً...")
        shuffled = self._interleave_shuffle(running_castles)

        async def _delayed_restart() -> None:
            if await self._wait_gradual_delay(cancel_ev, 2.0):
                return
            await self._gradual_start_worker(shuffled, cancel_ev)

        self._gradual_task = asyncio.create_task(_delayed_restart(), name="gradual-restart")
        return {
            "status": "restarting",
            "total": len(shuffled),
            "message": f"جاري إعادة تشغيل {len(shuffled)} بوت تدريجياً ({int(GRADUAL_DELAY_MIN_SEC)}-{int(GRADUAL_DELAY_MAX_SEC)} ثانية بين كل حساب)",
        }

    def hot_reload(self, modules: Optional[List[str]] = None, tasks_only: bool = False) -> Dict[str, Any]:
        from core.hot_reload import reload_modules

        return reload_modules(targets=modules, bot_manager=self.bot_manager, tasks_only=tasks_only)

    def get_snapshot(self) -> Dict[str, Any]:
        """لقطة مضغوطة لحالة المحرك بدون ازدواجية (استدعاء get_live_info مرة واحدة فقط لكل بوت)."""
        from core.hot_reload import get_hot_reload_history

        bots_map: Dict[str, Dict[str, Any]] = {}
        tasks_alive: Dict[str, bool] = {}
        running_bots = 0
        connected_bots = 0
        for em, bot in list(self.bot_manager.bots.items()):
            task = self.bot_manager.tasks.get(em)
            alive = bool(task and not task.done())
            tasks_alive[em] = alive
            try:
                info = bot.get_live_info()
            except Exception:
                info = {
                    "castle_id": getattr(bot, "castle_id", "") or em,
                    "email": em,
                    "user_id": getattr(bot, "user_id", ""),
                    "conn_state": getattr(bot, "conn_state", "idle"),
                    "status_message": getattr(bot, "status_message", ""),
                    "is_running": bool(getattr(bot, "is_running", False)),
                }
            bots_map[em] = info
            if info.get("is_running"):
                running_bots += 1
                if info.get("conn_state") == "connected":
                    connected_bots += 1

        return {
            "ts": time.time(),
            "deploy_mode": self.deploy_mode,
            "gradual_running": self.gradual_running,
            "deploying_cids": sorted(self.deploying_cids),
            "deploying_emails": sorted(self.deploying_emails),
            "gradual_progress": self.get_gradual_progress(),
            "auto_resume_pending": os.path.exists(_AUTO_RESUME_FILE),
            "summary": {
                "total_bots": running_bots,
                "running_bots": running_bots,
                "connected_bots": connected_bots,
            },
            "bots": bots_map,
            "tasks_alive": tasks_alive,
            "hot_reload_history": get_hot_reload_history()[:5],
        }


# ══════════════════════════════════════════════════════════════════
# 5. عميل الوضع المدمج (LocalEngineClient — Windows Dev)
# ══════════════════════════════════════════════════════════════════

class LocalEngineClient:
    """واجهة مدمجة تشغّل EngineRuntime داخل نفس عملية api_server.py بدون شبكة."""

    is_remote: bool = False
    mode: str = "embedded"

    def __init__(self, on_cache_invalidate: Optional[Callable[[Optional[Iterable[str]]], None]] = None):
        self.runtime = EngineRuntime(on_cache_invalidate=on_cache_invalidate)

    @property
    def engine_healthy(self) -> bool:
        return True

    @property
    def deploy_mode(self) -> bool:
        return self.runtime.deploy_mode

    @property
    def gradual_running(self) -> bool:
        return self.runtime.gradual_running

    @property
    def deploying_cids(self) -> Set[str]:
        return self.runtime.deploying_cids

    @property
    def deploying_emails(self) -> Set[str]:
        return self.runtime.deploying_emails

    @property
    def bots(self) -> Dict[str, Any]:
        return self.runtime.bot_manager.bots

    @property
    def tasks_alive(self) -> Dict[str, bool]:
        return {em: (not t.done()) for em, t in list(self.runtime.bot_manager.tasks.items())}

    async def start(self) -> None:
        await self.runtime.start_background_workers()

    async def shutdown(self) -> None:
        await self.runtime.shutdown()

    def get_bot(self, email: str) -> Optional[Any]:
        return self.runtime.bot_manager.get_bot(email)

    def is_bot_active(self, email: str) -> bool:
        return self.runtime.is_bot_active(email)

    def list_all_bots(self) -> List[Dict[str, Any]]:
        return self.runtime.bot_manager.list_all_bots()

    def get_status_summary(self) -> Dict[str, Any]:
        return self.runtime.bot_manager.get_status_summary()

    def get_gradual_progress(self) -> Dict[str, Any]:
        return self.runtime.get_gradual_progress()

    def get_debug_state(self) -> Dict[str, Any]:
        snap = self.runtime.get_snapshot()
        return {
            "engine_mode": self.mode,
            "engine_healthy": True,
            "deploy_mode": snap["deploy_mode"],
            "gradual_running": snap["gradual_running"],
            "deploying_count": len(snap["deploying_cids"]),
            "deploying_cids": snap["deploying_cids"],
            "auto_resume_pending": snap["auto_resume_pending"],
            "active_bots_count": len(snap["bots"]),
            "active_emails": list(snap["bots"].keys()),
            "tasks_alive": snap["tasks_alive"],
            "hot_reload_history": snap["hot_reload_history"],
        }

    async def start_bot(self, email: str, **kwargs) -> bool:
        return await self.runtime.start_bot(email, **kwargs)

    async def launch_castle(self, castle: Dict[str, Any]) -> bool:
        return await self.runtime.launch_castle(castle)

    async def stop_bot(self, email: str) -> bool:
        return await self.runtime.stop_bot(email)

    async def stop_all(self) -> None:
        await self.runtime.stop_all()

    async def reload_bot_config(self, email: str) -> bool:
        return self.runtime.reload_bot_config(email)

    def reload_bot_config_sync(self, email: str) -> bool:
        return self.runtime.reload_bot_config(email)

    def reset_bot_credentials_sync(self, email: str, password: str) -> bool:
        return self.runtime.reset_bot_credentials(email, password)

    async def send_game_command(self, email: str, cmd: str, subcmd: str, data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        return await self.runtime.send_game_command(email, cmd, subcmd, data)

    async def get_logs(self, castle_id: str, email: Optional[str] = None, after_seq: int = 0, limit: int = 50) -> Dict[str, Any]:
        return self.runtime.get_logs(castle_id, email=email, after_seq=after_seq, limit=limit)

    async def clear_logs(self, castle_id: str, email: Optional[str] = None) -> None:
        self.runtime.clear_logs(castle_id, email=email)

    async def deploy_lock(self) -> Dict[str, Any]:
        return self.runtime.deploy_lock()

    async def deploy_unlock(self) -> Dict[str, Any]:
        return self.runtime.deploy_unlock()

    async def save_running_state(self) -> Dict[str, Any]:
        return await self.runtime.save_running_state()

    async def gradual_start(self) -> Dict[str, Any]:
        return await self.runtime.gradual_start()

    async def gradual_start_idle(self) -> Dict[str, Any]:
        return await self.runtime.gradual_start_idle()

    async def internal_stop_all(self) -> Dict[str, Any]:
        return await self.runtime.internal_stop_all()

    async def cancel_start_queue(self, reset_db: bool = True) -> Dict[str, Any]:
        return await self.runtime.cancel_start_queue(reset_db=reset_db)

    async def restart_all(self) -> Dict[str, Any]:
        return await self.runtime.restart_all()

    async def hot_reload(self, modules: Optional[List[str]] = None, tasks_only: bool = False) -> Dict[str, Any]:
        return self.runtime.hot_reload(modules=modules, tasks_only=tasks_only)

    async def proxy_call(self, action: str, payload: Optional[Dict[str, Any]] = None) -> Any:
        return await execute_proxy_action(action, payload)

    def proxy_call_sync(self, action: str, payload: Optional[Dict[str, Any]] = None) -> Any:
        return execute_proxy_action_sync(action, payload)


# ══════════════════════════════════════════════════════════════════
# 6. عميل الوضع المفصول (RemoteEngineClient — Linux Production)
# ══════════════════════════════════════════════════════════════════

class RemoteEngineClient:
    """
    عميل loopback سريع يتصل بـ bot_engine.py (127.0.0.1:8766):
    - يشغّل حلقة مزامنة واحدة خفيفة كل 1.0 ثانية لبناء مرآة ذاكرة محلية (RAM Mirror).
    - كافة قراءات WebSockets واللوحة تقرأ من المرآة المحلية بـ 0.01ms بدون حمل إضافي.
    - إغلاق/إعادة تشغيل api_server.py لا يوقف أي بوت في bot_engine.py إطلاقاً.
    """

    is_remote: bool = True
    mode: str = "split"

    def __init__(
        self,
        engine_url: str,
        secret: str,
        sync_interval_sec: float = 1.5,
    ):
        self._base_url = engine_url.rstrip("/")
        self._secret = secret
        self._sync_interval = max(0.3, float(sync_interval_sec))
        # جلسة HTTP منفصلة لكل Thread (threading.local) مع Keep-Alive لمنع أي حجب متبادل بين الطلبات السريعة والبطيئة
        self._tls = threading.local()
        self._sessions_lock = threading.Lock()
        self._sessions_registry: List[requests.Session] = []

        self._sync_task: Optional[asyncio.Task] = None
        self._healthy: bool = False
        self._last_sync_ts: float = 0.0

        # مرآة الذاكرة الحية (تُحدّث ذرياً بمرجع جديد في كل لقطة)
        self._deploy_mode: bool = False
        self._gradual_running: bool = False
        self._deploying_cids: Set[str] = set()
        self._deploying_emails: Set[str] = set()
        self._gradual_progress: Dict[str, Any] = {"running": False, "total": 0, "started": 0, "skipped": 0, "remaining": 0}
        self._auto_resume_pending: bool = False
        self._summary: Dict[str, Any] = {"total_bots": 0, "running_bots": 0, "active_connections": 0, "bots": []}
        self._bots: Dict[str, BotSnapshot] = {}
        self._bots_lower: Dict[str, BotSnapshot] = {}
        self._tasks_alive: Dict[str, bool] = {}
        self._hot_reload_history: List[Dict[str, Any]] = []

    def _get_thread_session(self) -> requests.Session:
        sess = getattr(self._tls, "session", None)
        if sess is None:
            sess = requests.Session()
            sess.headers.update({"X-Internal-Secret": self._secret})
            self._tls.session = sess
            with self._sessions_lock:
                self._sessions_registry.append(sess)
        return sess

    def _req_sync(self, method: str, path: str, payload: Optional[Dict[str, Any]] = None, timeout: float = 15.0) -> Any:
        url = f"{self._base_url}{path}"
        sess = self._get_thread_session()
        resp = sess.request(method, url, json=payload, timeout=timeout)
        if resp.status_code >= 400:
            detail = resp.text
            try:
                parsed = resp.json()
                detail = parsed.get("detail") or parsed.get("error") or detail
            except Exception:
                pass
            raise RuntimeError(f"Engine IPC {method} {path} failed ({resp.status_code}): {detail}")
        return resp.json()

    async def _req(self, method: str, path: str, payload: Optional[Dict[str, Any]] = None, timeout: float = 15.0) -> Any:
        return await asyncio.to_thread(self._req_sync, method, path, payload, timeout)

    def _apply_snapshot(self, snap: Dict[str, Any]) -> None:
        raw_bots = snap.get("bots") or {}
        tasks_alive = snap.get("tasks_alive") or {}
        new_bots: Dict[str, BotSnapshot] = {}
        new_bots_lower: Dict[str, BotSnapshot] = {}
        for em, info in raw_bots.items():
            b = BotSnapshot(info, is_task_alive=bool(tasks_alive.get(em, False)))
            new_bots[em] = b
            new_bots_lower[em.strip().lower()] = b

        self._deploy_mode = bool(snap.get("deploy_mode", False))
        self._gradual_running = bool(snap.get("gradual_running", False))
        self._deploying_cids = set(snap.get("deploying_cids") or [])
        self._deploying_emails = set(snap.get("deploying_emails") or [])
        self._gradual_progress = dict(snap.get("gradual_progress") or {"running": False, "total": 0, "started": 0, "skipped": 0, "remaining": 0})
        self._auto_resume_pending = bool(snap.get("auto_resume_pending", False))
        raw_summary = dict(snap.get("summary") or {"total_bots": 0, "running_bots": 0, "connected_bots": 0})
        if "bots" not in raw_summary:
            raw_summary["bots"] = [info for info in raw_bots.values() if info.get("is_running")]
        self._summary = raw_summary
        self._bots = new_bots
        self._bots_lower = new_bots_lower
        self._tasks_alive = dict(tasks_alive)
        self._hot_reload_history = list(snap.get("hot_reload_history") or [])
        self._healthy = True
        self._last_sync_ts = time.time()

    async def refresh_snapshot(self) -> bool:
        try:
            snap = await self._req("GET", "/internal/engine/snapshot", timeout=5.0)
            self._apply_snapshot(snap)
            return True
        except Exception as exc:
            self._healthy = False
            log.debug(f"[EngineSync] تعذرت مزامنة لقطة المحرك: {exc}")
            return False

    async def _sync_loop(self) -> None:
        while True:
            await self.refresh_snapshot()
            await asyncio.sleep(self._sync_interval)

    async def start(self) -> None:
        await self.refresh_snapshot()
        self._sync_task = asyncio.create_task(self._sync_loop(), name="api-engine-snapshot-sync")
        log.info(f"🔗 [Split Mode] متصل بمحرك البوتات المستقل على {self._base_url} (healthy={self._healthy}).")

    async def shutdown(self) -> None:
        # في الوضع المفصول: نغلق حلقة المزامنة فقط ولا نلمس أي بوت حي في sultan-engine!
        if self._sync_task and not self._sync_task.done():
            self._sync_task.cancel()
            try:
                await asyncio.wait_for(self._sync_task, timeout=1.5)
            except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                pass
        with self._sessions_lock:
            sessions_to_close = list(self._sessions_registry)
            self._sessions_registry.clear()
        for sess in sessions_to_close:
            try:
                sess.close()
            except Exception:
                pass
        log.info("🔌 [Split Mode] تم إغلاق اتصال API بالمحرك دون التأثير على أي بوت حي.")

    # ── خصائص وقراءات فورية من مرآة الذاكرة (0ms) ─────────────────

    @property
    def engine_healthy(self) -> bool:
        return self._healthy and (time.time() - self._last_sync_ts < 15.0)

    @property
    def deploy_mode(self) -> bool:
        return self._deploy_mode

    @property
    def gradual_running(self) -> bool:
        return self._gradual_running

    @property
    def deploying_cids(self) -> Set[str]:
        return self._deploying_cids

    @property
    def deploying_emails(self) -> Set[str]:
        return self._deploying_emails

    @property
    def bots(self) -> Dict[str, BotSnapshot]:
        return self._bots

    @property
    def tasks_alive(self) -> Dict[str, bool]:
        return self._tasks_alive

    def get_bot(self, email: str) -> Optional[BotSnapshot]:
        if not email:
            return None
        return self._bots.get(email) or self._bots_lower.get(str(email).strip().lower())

    def is_bot_active(self, email: str) -> bool:
        b = self.get_bot(email)
        return bool(b and (b.is_running or b.is_task_alive))

    def list_all_bots(self) -> List[Dict[str, Any]]:
        return [
            b.get_live_info()
            for b in self._bots.values()
            if b.is_running or b.is_task_alive
        ]

    def get_status_summary(self) -> Dict[str, Any]:
        return dict(self._summary)

    def get_gradual_progress(self) -> Dict[str, Any]:
        return dict(self._gradual_progress)

    def get_debug_state(self) -> Dict[str, Any]:
        return {
            "engine_mode": self.mode,
            "engine_url": self._base_url,
            "engine_healthy": self.engine_healthy,
            "deploy_mode": self._deploy_mode,
            "gradual_running": self._gradual_running,
            "deploying_count": len(self._deploying_cids),
            "deploying_cids": sorted(self._deploying_cids),
            "auto_resume_pending": self._auto_resume_pending,
            "active_bots_count": len(self._bots),
            "active_emails": list(self._bots.keys()),
            "tasks_alive": dict(self._tasks_alive),
            "hot_reload_history": list(self._hot_reload_history),
        }

    # ── أوامر التغيير الموجهة لمحرك البوتات ───────────────────────

    async def start_bot(
        self,
        email: str,
        *,
        config: Optional[Dict[str, Any]] = None,
        password: str = "",
        castle_id: str = "",
        user_id: str = "",
        loop_interval: Optional[int] = None,
    ) -> bool:
        res = await self._req("POST", "/internal/engine/bots/start", {
            "email": email,
            "config": config or {},
            "password": password or "",
            "castle_id": castle_id or "",
            "user_id": user_id or "",
            "loop_interval": loop_interval,
        }, timeout=20.0)
        await self.refresh_snapshot()
        return bool(res.get("started", False))

    async def launch_castle(self, castle: Dict[str, Any]) -> bool:
        res = await self._req("POST", "/internal/engine/bots/launch", {"castle": castle}, timeout=20.0)
        await self.refresh_snapshot()
        return bool(res.get("started", False))

    async def stop_bot(self, email: str) -> bool:
        res = await self._req("POST", "/internal/engine/bots/stop", {"email": email}, timeout=20.0)
        await self.refresh_snapshot()
        return bool(res.get("stopped", False))

    async def stop_all(self) -> None:
        await self._req("POST", "/internal/engine/bots/stop-all", timeout=30.0)
        await self.refresh_snapshot()

    async def reload_bot_config(self, email: str) -> bool:
        res = await self._req("POST", "/internal/engine/bots/reload-config", {"email": email}, timeout=10.0)
        return bool(res.get("reloaded", False))

    def reload_bot_config_sync(self, email: str) -> bool:
        res = self._req_sync("POST", "/internal/engine/bots/reload-config", {"email": email}, timeout=10.0)
        return bool(res.get("reloaded", False))

    def reset_bot_credentials_sync(self, email: str, password: str) -> bool:
        res = self._req_sync("POST", "/internal/engine/bots/reset-credentials", {"email": email, "password": password}, timeout=10.0)
        return bool(res.get("updated", False))

    async def send_game_command(self, email: str, cmd: str, subcmd: str, data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        return await self._req("POST", "/internal/engine/bots/cmd-send", {
            "email": email,
            "cmd": str(cmd),
            "subcmd": str(subcmd),
            "data": data or {},
        }, timeout=25.0)

    async def get_logs(self, castle_id: str, email: Optional[str] = None, after_seq: int = 0, limit: int = 50) -> Dict[str, Any]:
        return await self._req("POST", "/internal/engine/logs", {
            "castle_id": castle_id,
            "email": email,
            "after_seq": int(after_seq),
            "limit": int(limit),
        }, timeout=8.0)

    async def clear_logs(self, castle_id: str, email: Optional[str] = None) -> None:
        await self._req("POST", "/internal/engine/logs/clear", {
            "castle_id": castle_id,
            "email": email,
        }, timeout=8.0)

    async def deploy_lock(self) -> Dict[str, Any]:
        res = await self._req("POST", "/internal/engine/deploy/lock", timeout=10.0)
        await self.refresh_snapshot()
        return res

    async def deploy_unlock(self) -> Dict[str, Any]:
        res = await self._req("POST", "/internal/engine/deploy/unlock", timeout=10.0)
        await self.refresh_snapshot()
        return res

    async def save_running_state(self) -> Dict[str, Any]:
        res = await self._req("POST", "/internal/engine/deploy/save-running-state", timeout=35.0)
        await self.refresh_snapshot()
        return res

    async def gradual_start(self) -> Dict[str, Any]:
        res = await self._req("POST", "/internal/engine/deploy/gradual-start", timeout=20.0)
        await self.refresh_snapshot()
        return res

    async def gradual_start_idle(self) -> Dict[str, Any]:
        res = await self._req("POST", "/internal/engine/deploy/gradual-start-idle", timeout=20.0)
        await self.refresh_snapshot()
        return res

    async def internal_stop_all(self) -> Dict[str, Any]:
        res = await self._req("POST", "/internal/engine/deploy/stop-all", timeout=35.0)
        await self.refresh_snapshot()
        return res

    async def cancel_start_queue(self, reset_db: bool = True) -> Dict[str, Any]:
        res = await self._req("POST", "/internal/engine/deploy/cancel-queue", {"reset_db": reset_db}, timeout=15.0)
        await self.refresh_snapshot()
        return res

    async def restart_all(self) -> Dict[str, Any]:
        res = await self._req("POST", "/internal/engine/deploy/restart-all", timeout=35.0)
        await self.refresh_snapshot()
        return res

    async def hot_reload(self, modules: Optional[List[str]] = None, tasks_only: bool = False) -> Dict[str, Any]:
        res = await self._req("POST", "/internal/engine/hot-reload", {
            "modules": modules,
            "tasks_only": tasks_only,
        }, timeout=30.0)
        await self.refresh_snapshot()
        return res

    async def proxy_call(self, action: str, payload: Optional[Dict[str, Any]] = None) -> Any:
        timeout = 45.0 if action == "sync_proxies" else (
            30.0 if action in ("test_single", "activate_webshare_account", "set_network_mode") else 15.0
        )
        res = await self._req("POST", f"/internal/engine/proxy/{action}", payload or {}, timeout=timeout)
        return res.get("result")

    def proxy_call_sync(self, action: str, payload: Optional[Dict[str, Any]] = None) -> Any:
        timeout = 45.0 if action == "sync_proxies" else (
            30.0 if action in ("test_single", "activate_webshare_account", "set_network_mode") else 15.0
        )
        res = self._req_sync("POST", f"/internal/engine/proxy/{action}", payload or {}, timeout=timeout)
        return res.get("result")


def create_engine_client(
    secret: str,
    on_cache_invalidate: Optional[Callable[[Optional[Iterable[str]]], None]] = None,
) -> Any:
    """إنشاء عميل المحرك المناسب تلقائياً: Split Mode عند وجود ENGINE_URL، أو Embedded Mode محلياً."""
    engine_url = (os.environ.get("ENGINE_URL") or "").strip()
    if engine_url:
        return RemoteEngineClient(engine_url=engine_url, secret=secret)
    return LocalEngineClient(on_cache_invalidate=on_cache_invalidate)
