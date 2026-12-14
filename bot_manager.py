# -*- coding: utf-8 -*-
"""
python bot_manager.py --email oorrnn44@gmail.com -p asdfghjkl150
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import gc
import importlib
import json
import logging
import os
import random
import sys
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

_ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
if _ROOT_DIR not in sys.path:
    sys.path.insert(0, _ROOT_DIR)

from core.game_client import (
    AccountSession,
    GateCredentials,
    GameConnection,
    SessionCache,
    async_login,
    ERROR_CODES,
    ConcurrentLoginError,
    PROXY_SLOW_TUNNEL_MS,
)
from tasks import BaseTask, TaskResult, ConnectionCircuitBreakerError
import core.bot_cycle as _bot_cycle_mod
from core.bot_cycle import (
    REGISTERED_TASKS,
    TASK_METADATA,
    ALWAYS_AUTO_TASKS,
    MANDATORY_CORE_TASKS,
    DEFAULT_BOT_CONFIG,
)
from core.hot_reload import reload_modules, reload_task_modules


def _cycle():
    """جلب أحدث نسخة محملة ساخناً من وحدة منطق دورة البوت (core.bot_cycle)."""
    return sys.modules.get("core.bot_cycle") or _bot_cycle_mod


log = logging.getLogger("bot_manager")
logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s][%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)

# ═════════════════════════════════════════════════════════════════════════════
# 2. كلاس إدارة حساب واحد (CastleBot)
# ═════════════════════════════════════════════════════════════════════════════

class CastleBot:
    """
    يدير دورة حياة حساب قلعة واحد بشكل مستقل وغير متزامن (Async):
    - بدء وإيقاف الاتصال.
    - تنفيذ دورات العمل والانتظار.
    - استخراج الحالة اللحظية (Live Info) للـ API أو واجهة المستخدم.
    """

    def __init__(
        self,
        email: str,
        password: Optional[str] = None,
        config: Optional[Dict[str, Any]] = None,
        log_callback: Optional[Callable[[str], None]] = None,
        stop_event: Optional[threading.Event] = None,
        castle_id: Optional[str] = None,
        user_id: Optional[str] = None,
        loop_interval_minutes: Optional[int] = None,
        manager: Optional["BotManager"] = None,
    ):
        self.email = email
        self.password = password
        self.castle_id: str = castle_id or ""
        self.user_id: str = user_id or ""
        self.user_email: str = ""
        self._manager: Optional["BotManager"] = manager
        self._stop_reason: Optional[str] = None
        self.config = copy.deepcopy(_cycle().DEFAULT_BOT_CONFIG)
        self.loop_interval_minutes: int = (
            max(30, min(180, int(loop_interval_minutes)))
            if loop_interval_minutes is not None
            else 40
        )
        self._cli_fixed_interval: Optional[int] = (
            int(config["cli_fixed_interval"])
            if isinstance(config, dict) and config.get("cli_fixed_interval")
            else None
        )

        # تحميل إعدادات الحساب وتفضيلات المستخدم المحفوظة في قاعدة البيانات
        self.reload_config_from_db()

        try:
            import core.database as db
            if not self.castle_id or not self.user_id:
                c_meta = db.get_castle_by_id(self.email)
                if c_meta:
                    self.castle_id = self.castle_id or str(c_meta.get("castle_id") or "")
                    self.user_id = self.user_id or str(c_meta.get("user_id") or "")
            if self.user_id and not self.user_email:
                u_meta = db.get_user(self.user_id)
                if u_meta:
                    self.user_email = str(u_meta.get("email") or "")
        except Exception:
            pass

        if config:
            if "tasks" in config and isinstance(config["tasks"], dict):
                self.config.setdefault("tasks", {}).update(config["tasks"])
            for k, v in config.items():
                if k != "tasks":
                    self.config[k] = v
                    if k in self.config.get("tasks", {}):
                        self.config["tasks"][k] = v

        self._log_callback = log_callback
        self._stop_event = stop_event or threading.Event()
        self._async_stop = asyncio.Event()

        # بيانات الجلسة والاتصال
        self.account: Optional[AccountSession] = None
        self.conn: Optional[GameConnection] = None
        self.creds: Optional[GateCredentials] = None
        self._last_proxy_url: Optional[str] = None

        # متغيرات الحالة اللحظية (Live Monitoring State)
        self.is_running: bool = False
        self.is_sealed: bool = False
        self.is_password_error: bool = False
        self.seal_type: Optional[int] = None
        self.seal_reason: str = ""
        self.conn_state: str = "initialized"   # initialized, starting, connected, waiting, disconnected, sealed, stopped
        self.status_message: str = "تمت التهيئة"
        self.start_time: float = 0.0
        self.last_activity_time: float = 0.0
        self.iteration: int = 0
        self.next_run_time: Optional[str] = None
        self.last_kick_reason: str = ""
        self.reconnect_attempt: int = 0
        # عطل البروكسي: سبب آخر محاولة اتصال فاشلة + عدد المحاولات المتتالية المعطوبة (لقرار الإخلاء التلقائي)
        self._proxy_fail_reason: str = ""
        self._proxy_fail_streak: int = 0

    @property
    def short_name(self) -> str:
        """اسم الحساب المختصر النظيف بدون نطاق الإيميل"""
        em = str(self.email)
        return em.split("@")[0] if "@" in em else em

    def log_brief(self, line: str, print_to_term: bool = True):
        """
        طباعة سطر موجز ومباشر في التيرمنال وتمريره لموجه السجلات
        مع إيموجي وعلامة النجاح أو الفشل وبدون إغراق أو تكرار
        """
        if print_to_term:
            print(line, flush=True)
        if self._log_callback:
            try:
                self._log_callback(line)
            except Exception:
                pass

    def log(self, message: str):
        """طباعة السجلات وتمريرها لموجه السجلات أو واجهة الـ API إن وجدت"""
        formatted = f"[{self.email}] {message}"
        if self._log_callback:
            try:
                self._log_callback(formatted)
            except Exception:
                pass
        print(f"[{datetime.now().strftime('%H:%M:%S')}] {formatted}", flush=True)

    def reload_config_from_db(self):
        """إعادة تحميل إعدادات وتفضيلات الحساب والباقة عبر وحدة core.bot_cycle الساخنة."""
        _cycle().reload_config_from_db(self)

    def _set_state(self, state: str, message: str, next_run: Optional[str] = None):
        self.conn_state = state
        self.status_message = message
        self.last_activity_time = time.time()
        self.next_run_time = next_run
        try:
            import core.database as db
            db.upsert_castle_conn_state(
                self.email,
                conn_state=self.conn_state,
                state="running" if self.is_running else ("error" if state == "error" else ("sealed" if state == "sealed" else "idle")),
                status_message=self.status_message,
                next_run_time=self.next_run_time or ""
            )
        except Exception:
            pass

    def get_live_info(self) -> Dict[str, Any]:
        """استخراج بيانات التشغيل اللحظية الحية عبر وحدة core.bot_cycle الساخنة."""
        return _cycle().get_live_info(self)

    async def connect(self) -> bool:
        """تحميل الجلسة والمصادقة والاتصال بمقبس البوابة الرسمي عبر البروكسي أو مباشر وفق إعدادات الشبكة."""
        self._set_state("starting", "جاري قراءة الجلسة والمصادقة...")
        self._proxy_fail_reason = ""

        # حسم البروكسي المعتمد للقلعة مرة واحدة لهذه الجلسة مع تطبيق حظر التسريب الصارم
        effective_proxy_arg: str = ""
        try:
            from proxy import get_proxy_for_account, is_proxy_enabled
            if is_proxy_enabled():
                resolved_proxy = get_proxy_for_account(self.email, user_id=self.user_id or None)
                if not resolved_proxy:
                    msg = "🛑 تعذر تخصيص بروكسي SOCKS5 للقلعة — تم إيقاف الاتصال لمنع تسريب IP السيرفر (Anti-Leak)."
                    self.log(msg)
                    self._set_state("error", msg)
                    return False
                effective_proxy_arg = resolved_proxy
        except Exception as e:
            msg = f"🛑 خطأ في فحص إعدادات البروكسي: {e}"
            self.log(msg)
            self._set_state("error", msg)
            return False

        self._last_proxy_url = effective_proxy_arg or None

        # قراءة بيانات الحساب من session_cache.json
        user_id, session_id, matched_email = SessionCache.get_account(self.email)
        if not user_id or not session_id:
            pwd = self.password
            if not pwd:
                try:
                    import core.database as db
                    c_data = db.get_castle_by_id(self.email)
                    if c_data and c_data.get("password"):
                        pwd = c_data["password"]
                except Exception:
                    pass

            if pwd:
                self.log("جاري توثيق الحساب عبر خادم SDK بكلمة المرور...")
                from core.game_client import sdk_login, get_account_device_profile
                # يجب تمرير device_id لضمان تطابق بصمة الجهاز بين SDK وخادم الدخول
                _prof = get_account_device_profile(self.email)
                auth_res = sdk_login(
                    self.email,
                    pwd,
                    device_id=_prof["deviceId"],
                    proxy_url=effective_proxy_arg or None,
                )
                if auth_res.get("success"):
                    user_id = auth_res["userId"]
                    session_id = auth_res["sessionId"]
                    matched_email = self.email
                    SessionCache.set_account(
                        self.email, user_id, session_id,
                        device_id=_prof["deviceId"],
                        model=_prof["model"],
                        os_version=_prof["osVersion"]
                    )
                    self.log("✓ تم توثيق الحساب بنجاح واستخراج الجلسة.")
                else:
                    is_pwd = auth_res.get("is_password_error") or "PASSWORD" in str(auth_res.get("error_code", "")).upper() or "EMAIL_NOT_EXISTS" in str(auth_res.get("error_code", "")).upper() or "كلمة" in str(auth_res.get("error_msg", ""))
                    if is_pwd:
                        self.is_password_error = True
                        self.is_running = False
                        msg = auth_res.get("error_msg") or "كلمة المرور غير صحيحة"
                        self.log(f"🛑 [خطأ كلمة المرور] {msg} — تم إيقاف البوت فوراً وبشكل نهائي لحماية الحساب من الحظر.")
                        self._set_state("error", msg)
                        try:
                            import core.database as db
                            db.upsert_castle_conn_state(
                                castle_id=self.email,
                                conn_state="error",
                                state="error",
                                status_message=msg,
                            )
                        except Exception:
                            pass
                        return False

                    msg = f"فشلت مصادقة الحساب: {auth_res.get('error_msg')} (كود: {auth_res.get('error_code')})"
                    self.log(f"[-] {msg}")
                    if auth_res.get("proxy_failure"):
                        self._proxy_fail_reason = str(auth_res.get("error_msg") or "proxy failure")[:200]
                    self._set_state("error", msg)
                    return False
            else:
                msg = f"الحساب غير مسجل في session_cache.json ولا تتوفر كلمة المرور!"
                self.log(f"[-] {msg}")
                self._set_state("error", msg)
                return False

        self.account = AccountSession(
            email=matched_email or self.email,
            user_id=user_id,
            session_id=session_id,
            password=self.password  # ← ضروري لتجديد التوكن تلقائياً عند 504
        )

        # المصادقة مع خادم تسجيل الدخول عبر تبادل مفاتيح DH (بحد أقصى محاولتين)
        self.log("جاري الاتصال بخادم تسجيل الدخول...")
        creds = await async_login(self.account, proxy_url=effective_proxy_arg)
        if not creds:
            if self.account and getattr(self.account, "is_password_error", False):
                self.is_password_error = True
                self.is_running = False
                msg = getattr(self.account, "error_msg", "") or getattr(self.account, "auth_error_msg", "") or "كلمة المرور غير صحيحة"
                self.log(f"🛑 [خطأ كلمة المرور] {msg} — تم إيقاف البوت فوراً وبشكل نهائي لحماية الحساب من الحظر.")
                self._set_state("error", msg)
                try:
                    import core.database as db
                    db.upsert_castle_conn_state(
                        castle_id=self.email,
                        conn_state="error",
                        state="error",
                        status_message=msg,
                    )
                except Exception:
                    pass
                return False

            if self.account and self.account.is_sealed:
                self.is_sealed = True
                self.is_running = False
                self.seal_type = getattr(self.account, "seal_type", 0)
                self.seal_reason = self.account.seal_reason
                msg = f"❌ [حساب محظور] الحساب مجمد أو محظور من إدارة اللعبة: {self.seal_reason}"
                self.log(msg)
                self._set_state("sealed", msg)
                return False

            self._proxy_fail_reason = str(getattr(self.account, "proxy_failure_msg", "") or "")[:200]
            msg = "فشلت المصادقة مع خادم تسجيل الدخول (Login Handshake Failed)"
            self.log(f"[-] {msg}")
            self._set_state("disconnected", msg)
            return False

        self.creds = creds
        self.log(f"✓ تم استخراج البوابة ({creds.gate_ip}:{creds.gate_port}) للمملكة {creds.kingdom_id} (UID={creds.uid})")

        if not self.is_running or self._stop_event.is_set() or self._async_stop.is_set():
            return False

        # إغلاق أي اتصال مقبس قديم بأمان لمنع بقاء مهام استماع معلقة في الذاكرة
        if self.conn:
            try:
                await self.conn.close()
            except Exception:
                pass
            self.conn = None

        # فتح اتصال البوابة غير المتزامن بـ asyncio
        self.conn = GameConnection(self.account, creds, proxy_url=effective_proxy_arg)
        self.conn.notify_log_callback = None  # معطل مؤقتاً لحذف طباعة إشعارات السوكت في التيرمنال
        self.conn.brief_log_callback = lambda line: self.log_brief(line, print_to_term=False)
        if not self.is_running or self._stop_event.is_set() or self._async_stop.is_set():
            if self.conn:
                await self.conn.close()
                self.conn = None
            return False

        ok = await self.conn.connect()
        if not ok:
            if getattr(self.conn, "is_other_device", False):
                return False
            _gate_ms = int(getattr(self.conn, "proxy_connect_ms", 0) or 0)
            self._proxy_fail_reason = str(getattr(self.conn, "proxy_failure_msg", "") or "")[:200]
            if not self._proxy_fail_reason and effective_proxy_arg and _gate_ms > PROXY_SLOW_TUNNEL_MS:
                self._proxy_fail_reason = f"نفق بطيء ({_gate_ms}ms > {PROXY_SLOW_TUNNEL_MS}ms)"
            msg = "فشلت مصافحة خادم البوابة (Gate Handshake Failed)"
            self.log(f"[-] {msg}")
            self._set_state("disconnected", msg)
            return False

        # انتظار اكتمال تفريغ متحكمات القلعة في الذاكرة الحية (CMD 1000)
        # مهلة 25ث تغطي التأخير البشري (1.5-3ث) + تحميل حزمة القلاع الكبيرة (حتى 22ث)
        try:
            await asyncio.wait_for(self.conn.controllers_ready.wait(), timeout=25.0)
        except asyncio.TimeoutError:
            if getattr(self.conn, "is_other_device", False):
                return False
            loaded_cnt = len(getattr(self.conn, "init_data", {}) or {})
            alive_flag = getattr(self.conn, "_alive", False)
            msg = (
                f"فشل تحميل متحكمات القلعة بعد الاتصال (Timeout 25s | المستلم: {loaded_cnt} متحكم | السوكت: {'نشط' if alive_flag else 'مغلق'}) "
                f"— قطع الاتصال بأمان لحماية الحساب من الحظر."
            )
            self.log(f"⚠️ {msg}")
            if self.conn:
                await self.conn.close()
            self._set_state("error", msg)
            return False

        # انتظار اكتمال مزامنة طوابير المسيرات الأولية (CMD 1007/1000) قبل انطلاق حلقة المهام
        session_init_ev = getattr(self.conn, "session_init_complete", None)
        if session_init_ev is not None:
            try:
                await asyncio.wait_for(session_init_ev.wait(), timeout=12.0)
            except asyncio.TimeoutError:
                self.log("⚠️ تأخرت مزامنة طوابير الخريطة الأولية (1007/1000) — المتابعة مع الحماية الاحتياطية.")

        self._set_state("connected", f"متصل بالبوابة بنجاح (المملكة {creds.kingdom_id})")
        self.log(f"👑 تم الاتصال بالبوابة بنجاح! الحساب نشط الآن 100%.")
        self.sync_live_data_to_db()
        return True

    def sync_live_data_to_db(self):
        """حفظ لقطة الذاكرة الحية في SQLite عبر وحدة core.bot_cycle الساخنة."""
        _cycle().sync_live_data_to_db(self)

    async def execute_tasks(self):
        """تشغيل خط أنابيب المهام عبر وحدة core.bot_cycle الساخنة."""
        await _cycle().execute_tasks(self)

    def _check_cycle_eligibility(self) -> Tuple[bool, str]:
        """فحص أهلية القلعة والاشتراك بداية الدورة عبر وحدة core.bot_cycle الساخنة."""
        return _cycle().check_cycle_eligibility(self)

    async def _wait_cycle_sleep(self, sleep_duration: float) -> bool:
        """انتظار الدورة بنمط Zero-CPU مع عرض حالة انتظار الدورة العادية على الكارد."""
        sleep_duration = max(1.0, float(sleep_duration))
        next_ts = time.time() + sleep_duration
        next_iso = datetime.fromtimestamp(next_ts, timezone.utc).isoformat()
        next_dt = datetime.fromtimestamp(next_ts).strftime("%H:%M:%S")
        wait_minutes = round(sleep_duration / 60, 1)

        self._set_state(
            "waiting",
            f"انتظار الدورة (متبقي {int(wait_minutes)} دقيقة - الساعة {next_dt})",
            next_run=next_iso
        )
        self.log(f"😴 انتهت الدورة. الدورة التالية #{self.iteration + 1} في تمام الساعة [{next_dt}] (بعد {int(wait_minutes)} دقيقة)...")

        try:
            await asyncio.wait_for(self._async_stop.wait(), timeout=sleep_duration)
            return False
        except (asyncio.TimeoutError, TimeoutError):
            return True

    async def run(self):
        """الحلقة الرئيسية للتشغيل المستمر مع ضمان التنظيف الحتمي عند الإلغاء (Main Lifecycle Loop)"""
        self.is_running = True
        self.conn_state = "starting"
        self.start_time = time.time()
        self._async_stop.clear()

        reconnect_wait = int(self.config.get("reconnect_wait_seconds", 30))
        # فرض عدم تجاوز محاولتين كحد أقصى في أي حال
        max_reconnect = min(int(self.config.get("max_reconnect_attempts", 2)), 2)

        self.log(f"🚀 انطلقت حلقة تشغيل البوت (أقصى محاولات إعادة اتصال: {max_reconnect}).")
        _ip_gate_slot = None

        def _release_gate() -> None:
            nonlocal _ip_gate_slot
            if _ip_gate_slot is not None:
                try:
                    from proxy import release_ip_slot
                    release_ip_slot(_ip_gate_slot)
                except Exception:
                    pass
                _ip_gate_slot = None

        try:
            while self.is_running and not self._stop_event.is_set() and not self._async_stop.is_set():
                eligible, block_reason = self._check_cycle_eligibility()
                if not eligible:
                    self.log(f"🛑 [فحص بداية الدورة] {block_reason} — إيقاف البوت تلقائياً دون الاتصال بالسيرفر.")
                    self._stop_reason = block_reason
                    self.is_running = False
                    break

                # استكمال نافذة الراحة اليومية النشطة (إن وجدت بعد إعادة تشغيل السيرفر) قبل أي اتصال
                if not (getattr(self, "_cli_fixed_interval", None) and int(self._cli_fixed_interval) > 0):
                    try:
                        import core.database as _db
                        _rest_cid = self.castle_id or self.email
                        _rest = _db.get_or_create_daily_rest(_rest_cid)
                        if int(_rest.get("status") or 0) == 1:
                            _rem = float(_rest.get("rest_end_ts") or 0.0) - time.time()
                            if _rem > 5.0:
                                _done = await self._wait_cycle_sleep(_rem)
                                if _done:
                                    _db.complete_daily_rest(_rest_cid)
                                continue
                            _db.complete_daily_rest(_rest_cid)
                    except Exception:
                        pass

                self.iteration += 1
                self.log(f"\n{'═' * 55}\n  🔄 بدء الدورة رقم #{self.iteration}\n{'═' * 55}")

                # 1. حجز دور في بوابة التشتيت الزمني للـ IP قبل الاتصال (لا تُحجز أثناء النوم)
                if (not self.conn or not self.conn.is_connected) and _ip_gate_slot is None:
                    try:
                        from proxy import acquire_ip_slot, get_proxy_for_account, get_proxy_ip_for_email, is_proxy_enabled
                        if is_proxy_enabled():
                            gate_ip = get_proxy_ip_for_email(self.email)
                            if not gate_ip:
                                resolved_u = get_proxy_for_account(self.email, user_id=self.user_id or None) or ""
                                gate_ip = resolved_u.split("@")[-1].split(":")[0].strip() if resolved_u else ""
                            gate_kingdom = str(getattr(self.creds, "kingdom_id", "") or "").strip()
                            if not gate_kingdom:
                                try:
                                    import core.database as _db
                                    gate_kingdom = _db.get_castle_kingdom_id(self.email)
                                except Exception:
                                    gate_kingdom = ""
                            if gate_ip and gate_ip != "direct":
                                def _on_gate_wait(reason: str) -> None:
                                    self._set_state("waiting", "⏳ جاري تجهيز الاتصال...")
                                    self.log(f"🚦 [بوابة البروكسي] انتظار دور التشتيت الزمني ({gate_ip} | سبب={reason})...")

                                _ip_gate_slot = await acquire_ip_slot(
                                    gate_ip,
                                    kingdom_id=gate_kingdom,
                                    stop_event=self._async_stop,
                                    on_wait=_on_gate_wait,
                                )
                                if _ip_gate_slot is None:
                                    break
                    except asyncio.CancelledError:
                        raise
                    except Exception as _ge:
                        self.log(f"⚠️ تعذر فحص بوابة التشتيت الزمني للـ IP: {_ge}")

                # 2. الاتصال باللعبة إن لم يكن متصلاً
                if not self.conn or not self.conn.is_connected:
                    ok = await self.connect()
                    if not ok:
                        _release_gate()
                        if getattr(self, "is_password_error", False) or (self.conn_state == "error" and ("كلمة" in self.status_message or "password" in self.status_message.lower())):
                            self.log("🛑 تم إيقاف تشغيل البوت نهائياً بسبب خطأ في كلمة المرور — يرجى تصحيح كلمة المرور من واجهة المستخدم.")
                            self.is_running = False
                            break

                        if self.is_sealed or self.conn_state == "sealed":
                            self.log("🛑 الحساب محظور نهائياً من اللعبة — إيقاف تشغيل البوت فوراً وبدون أي محاولات إعادة اتصال.")
                            break

                        if getattr(self.conn, "is_other_device", False):
                            await self.handle_concurrent_login()
                            continue

                        self.reconnect_attempt += 1
                        # عطل البروكسي نفسه: يُحتسب فقط إذا كانت المحاولات المتتالية كلها معطوبة بسببه
                        self._proxy_fail_streak = self._proxy_fail_streak + 1 if self._proxy_fail_reason else 0
                        if self.reconnect_attempt >= max_reconnect:
                            if self._proxy_fail_streak >= max_reconnect:
                                await self._handle_proxy_failure_and_wait()
                                continue
                            self.log(f"🛑 تم استنفاد الحد الأقصى لمحاولات إعادة الاتصال ({max_reconnect}). إيقاف البوت لحماية الحساب.")
                            self._set_state("error", "فشل الاتصال بعد محاولتين")
                            break
                        wait_t = reconnect_wait + random.randint(2, 5)
                        self.log(f"⏳ إعادة المحاولة ({self.reconnect_attempt}/{max_reconnect}) بعد {wait_t} ثانية...")
                        self._set_state("reconnecting", f"إعادة الاتصال خلال {wait_t} ثانية...")
                        await asyncio.sleep(wait_t)
                        continue

                    self.reconnect_attempt = 0
                    self._proxy_fail_streak = 0

                # 2. تنفيذ المهام النشطة
                try:
                    await self.execute_tasks()
                except ConcurrentLoginError:
                    _release_gate()
                    if self.conn and getattr(self.conn, "is_sealed", False):
                        await self._handle_seal_disconnect()
                        break
                    await self.handle_concurrent_login()
                    continue
                except ConnectionCircuitBreakerError as e:
                    _release_gate()
                    self.log(f"⚡ [قاطع الاتصال] تم اعتراض دورة المهام بواسطة قاطع الاتصال: {e}")
                    if self.conn and getattr(self.conn, "is_sealed", False):
                        await self._handle_seal_disconnect()
                        break
                    if self.conn and getattr(self.conn, "is_other_device", False):
                        await self.handle_concurrent_login()
                        continue
                    self.log("🔄 جاري تنظيف المقبس والاستعداد لإعادة الاتصال الآمنة...")
                    if self.conn:
                        try:
                            await self.conn.close()
                        except Exception:
                            pass
                        self.conn = None

                    # حماية من محاولات إعادة الاتصال السريعة المتتالية (Ban Prevention)
                    self.reconnect_attempt += 1
                    if self.reconnect_attempt >= max_reconnect:
                        self.log(f"🛑 تم استنفاد الحد الأقصى لمحاولات إعادة الاتصال بعد قاطع الاتصال ({max_reconnect}). إيقاف البوت مؤقتاً لحماية الحساب.")
                        self._set_state("error", "انقطع الاتصال بالسيرفر وتكرر فشل استعادة الجلسة")
                        break

                    backoff_delay = 120  # انتظار دقيقتين قبل إعادة الاتصال
                    self.log(f"⏳ انقطع الاتصال — تهدئة وانتظار دقيقتين ({backoff_delay} ثانية) قبل إعادة المحاولة ({self.reconnect_attempt}/{max_reconnect})...")
                    self._set_state("reconnecting", f"إعادة الاتصال خلال دقيقتين ({backoff_delay} ثانية)...")
                    # الحفاظ على رقم الدورة الحالي حتى لا تتزايد الدورات خلال الاستعادة
                    self.iteration = max(0, self.iteration - 1)
                    await asyncio.sleep(backoff_delay)
                    continue
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    self.log(f"⚠️ خطأ أثناء تنفيذ دورة المهام: {e}")

                # فحص قاطع الاتصال بعد دورة المهام: إذا انقطع الاتصال أو حُظر الحساب أو طُرد لجهاز آخر
                if not self.conn or not getattr(self.conn, "is_connected", False):
                    _release_gate()
                    if self.conn and getattr(self.conn, "is_sealed", False):
                        await self._handle_seal_disconnect()
                        break
                    if self.conn and getattr(self.conn, "is_other_device", False):
                        await self.handle_concurrent_login()
                        continue
                    self.log("⚠️ انقطع اتصال البوابة بعد دورة المهام — الانتقال لإعادة الاتصال الآمنة.")
                    if self.conn:
                        try:
                            await self.conn.close()
                        except Exception:
                            pass
                        self.conn = None
                    self.reconnect_attempt += 1
                    if self.reconnect_attempt >= max_reconnect:
                        self.log(f"🛑 تم استنفاد الحد الأقصى لمحاولات إعادة الاتصال ({max_reconnect}). إيقاف البوت مؤقتاً لحماية الحساب.")
                        self._set_state("error", "انقطع الاتصال بالسيرفر بعد دورة المهام")
                        break
                    backoff_delay = 120  # انتظار دقيقتين قبل إعادة الاتصال
                    self.log(f"⏳ انقطع الاتصال — انتظار دقيقتين ({backoff_delay} ثانية) قبل إعادة المحاولة ({self.reconnect_attempt}/{max_reconnect})...")
                    self._set_state("reconnecting", f"إعادة الاتصال خلال دقيقتين ({backoff_delay} ثانية)...")
                    self.iteration = max(0, self.iteration - 1)
                    await asyncio.sleep(backoff_delay)
                    continue

                # 3. إغلاق اتصال البوابة بأمان وتحرير خانة البوابة الزمنية قبل النوم (40-60 دقيقة)
                # يرسل إشعار الخروج الرسمي (1037/2 switch=False) ويوقف الـ Heartbeat ويمسح init_data
                if self.conn:
                    try:
                        await self.conn.close()
                    except Exception:
                        pass
                    self.conn = None
                _release_gate()

                # تنظيف صريح لمجمّع الذاكرة بعد تحرير كائن الاتصال وبيانات القلعة
                try:
                    gc.collect()
                except Exception:
                    pass

                # 4. حساب موعد الدورة القادمة والانتظار (الراحة اليومية 3-3.5 ساعات أو الدورة العادية + عشوائية 0-10 دقائق)
                entered_daily_rest = False
                if getattr(self, "_cli_fixed_interval", None) and int(self._cli_fixed_interval) > 0:
                    sleep_duration = float(int(self._cli_fixed_interval) * 60)
                else:
                    sleep_duration = 0.0
                    try:
                        import core.database as _db
                        _rest_cid = self.castle_id or self.email
                        _rest = _db.get_or_create_daily_rest(_rest_cid)
                        if int(_rest.get("status") or 0) == 0 and time.time() >= float(_rest.get("rest_start_ts") or 0.0):
                            _rest_end_ts = _db.start_daily_rest(_rest_cid)
                            sleep_duration = max(60.0, _rest_end_ts - time.time())
                            entered_daily_rest = True
                    except Exception:
                        entered_daily_rest = False
                    if sleep_duration <= 0.0:
                        base_m = max(30, min(180, int(getattr(self, "loop_interval_minutes", 40) or 40)))
                        sleep_duration = float(random.randint(base_m * 60, (base_m + 10) * 60))

                _wait_done = await self._wait_cycle_sleep(sleep_duration)
                if entered_daily_rest and _wait_done:
                    try:
                        import core.database as _db
                        _db.complete_daily_rest(self.castle_id or self.email)
                    except Exception:
                        pass
        except asyncio.CancelledError:
            self.log("🛑 تم استلام إشارة إلغاء المهمة الرئيسية للبوت.")
        except Exception as e:
            self.log(f"⚠️ خطأ غير متوقع في الحلقة الرئيسية: {e}")
        finally:
            # تنظيف حتمي لا يفشل أبداً حتى عند مقاطعة الكود
            _release_gate()
            await self.stop()

    async def _handle_proxy_failure_and_wait(self):
        """
        عطل بروكسي القلعة بعد استنفاد محاولتي إعادة الاتصال:
          1. إخلاء البروكسي المعطّل تلقائياً (دائم، بحماية الحد الأدنى/المعدل) ونقل القلعة لبروكسي صالح.
          2. اعتبار الدورة منتهية والانتظار للدورة القادمة (نفس مهلة الدورة العادية) دون إيقاف البوت.
        لا تُجري أي طلب شبكي إضافي.
        """
        reason = self._proxy_fail_reason or "عطل بروكسي"
        failed_url = getattr(self, "_last_proxy_url", None) or ""
        self.reconnect_attempt = 0
        self._proxy_fail_streak = 0
        self.log(f"🚧 [عطل بروكسي] فشل الاتصال عبر البروكسي في المحاولتين ({reason}) — إخلاء البروكسي ونقل القلعة لبروكسي صالح.")
        new_ip = ""
        try:
            from proxy import handle_proxy_failure
            res = await asyncio.to_thread(
                handle_proxy_failure, self.email, failed_url, reason, self.user_id or None
            )
            new_ip = str(res.get("new_ip") or "")
            self.log(
                f"🚧 [عطل بروكسي] نتيجة الإخلاء: {res.get('status')} | البروكسي الجديد: {new_ip or 'لم يُخصص بعد'}"
            )
        except Exception as e:
            self.log(f"⚠️ [عطل بروكسي] تعذرت معالجة العطل: {e}")

        # الانتظار للدورة القادمة (نفس حساب المهلة العادية)
        if getattr(self, "_cli_fixed_interval", None) and int(self._cli_fixed_interval) > 0:
            sleep_duration = int(self._cli_fixed_interval) * 60
        else:
            base_m = max(30, min(180, int(getattr(self, "loop_interval_minutes", 40) or 40)))
            sleep_duration = random.randint(base_m * 60, (base_m + 10) * 60)
        next_ts = time.time() + sleep_duration
        next_iso = datetime.fromtimestamp(next_ts, timezone.utc).isoformat()
        next_dt = datetime.fromtimestamp(next_ts).strftime("%H:%M:%S")
        wait_minutes = round(sleep_duration / 60, 1)
        self._set_state(
            "waiting",
            f"انتظار الدورة (متبقي {int(wait_minutes)} دقيقة - الساعة {next_dt})",
            next_run=next_iso
        )
        self.log(f"😴 انتهت الدورة (عطل بروكسي). الدورة التالية #{self.iteration + 1} في تمام الساعة [{next_dt}] (بعد {int(wait_minutes)} دقيقة)...")
        try:
            await asyncio.wait_for(self._async_stop.wait(), timeout=float(sleep_duration))
        except (asyncio.TimeoutError, TimeoutError):
            pass

    async def _handle_seal_disconnect(self):
        """إيقاف فوري ونهائي عند رصد حظر القلعة لحظياً أثناء الجلسة (NOTIFY_SERVER_STATUS: seal)."""
        seal_type = getattr(self.conn, "seal_type", None) if self.conn else None
        seal_reason = (getattr(self.conn, "seal_reason", "") if self.conn else "") or "حظر الحساب من إدارة اللعبة"
        self.is_sealed = True
        self.is_running = False
        self.seal_type = seal_type if seal_type is not None else 0
        self.seal_reason = seal_reason

        if self.conn:
            try:
                await self.conn.close()
            except Exception:
                pass
            self.conn = None

        msg = f"❌ [حساب محظور] الحساب مجمد أو محظور من إدارة اللعبة: {self.seal_reason}"
        self.log(f"🛑 {msg} — تم إيقاف البوت نهائياً بدون محاولات إعادة اتصال.")
        self._set_state("sealed", msg)

    async def handle_concurrent_login(self):
        """
        التعامل مع رصد تسجيل الدخول من جهاز آخر (404 User Not Found):
        1. إغلاق مقبس الاتصال فوراً لإعطاء اللاعب البشري الأولوية والتحكم الكامل بالقلعة.
        2. ضبط حالة كارد القلعة في لوحة التحكم وقاعدة البيانات إلى 'disconnected' (دخول من جهاز آخر).
        3. التوقف الكامل والهدوء لمدة 4 دقائق (240 ثانية) مع إمكانية مقاطعة الانتظار فوراً إذا طلب المستخدم إيقاف البوت.
        4. فحص استعادة الاتصال بعد انقضاء الـ 4 دقائق بهدوء تام دون أي حرب طرد للجلسات.
        """
        if self.conn:
            try:
                await self.conn.close()
            except Exception:
                pass

        wait_seconds = 240  # 4 دقائق كاملة
        next_ts = time.time() + wait_seconds
        next_iso = datetime.fromtimestamp(next_ts, timezone.utc).isoformat()
        next_dt = datetime.fromtimestamp(next_ts).strftime("%H:%M:%S")

        # ضبط الحالة على 'disconnected' لتعكس كارد القلعة في الواجهة شارة "دخول من جهاز آخر" مباشرة
        self._set_state(
            "disconnected",
            f"دخول من جهاز آخر: تم تعليق البوت لمدة 4 دقائق لمنح اللاعب التحكم الكامل (استئناف الساعة {next_dt})",
            next_run=next_iso
        )
        self.log("⚠️ تم رصد تسجيل دخول للقلعة من جهاز آخر (404 User Not Found).")
        self.log(f"⏸️ سيتم إيقاف البوت مؤقتاً لمدة 4 دقائق للسماح للمستخدم باللعب بحرية تامة دون أي فصل (العودة في [{next_dt}])...")

        try:
            await asyncio.wait_for(self._async_stop.wait(), timeout=float(wait_seconds))
        except (asyncio.TimeoutError, TimeoutError):
            pass

        if not self.is_running or self._stop_event.is_set() or self._async_stop.is_set():
            return

        self.log("🔄 انتهت فترة الانتظار (4 دقائق). جاري فحص استعادة الاتصال بالقلعة...")
        if self.conn:
            self.conn.is_other_device = False

    async def stop(self):
        """إيقاف البوت بأمان وإغلاق كافة مقابس الاتصال وتفريغ الموارد"""
        if not self.is_running and self.conn_state == "stopped":
            return
        self.is_running = False
        self._async_stop.set()
        self.log("🛑 جاري إيقاف البوت وفصل الاتصال...")
        if self.conn:
            try:
                await self.conn.close()
            except Exception:
                pass
            self.conn = None
        self.account = None
        self.creds = None
        try:
            gc.collect()
        except Exception:
            pass
        if getattr(self, "is_password_error", False):
            self.conn_state = "error"
            try:
                import core.database as db
                db.upsert_castle_conn_state(
                    self.email,
                    conn_state="error",
                    state="error",
                    status_message=self.status_message or "كلمة المرور غير صحيحة",
                )
            except Exception:
                pass
        elif getattr(self, "is_sealed", False) or self.conn_state == "sealed":
            self.conn_state = "sealed"
            try:
                import core.database as db
                db.upsert_castle_conn_state(
                    self.email,
                    conn_state="sealed",
                    state="sealed",
                    status_message=self.status_message or "الحساب محظور",
                )
            except Exception:
                pass
        else:
            self._set_state("stopped", self._stop_reason or "متوقف")
        self.log("✓ تم إيقاف البوت بنجاح وتفريغ كافة كائناته من الذاكرة.")

# ═════════════════════════════════════════════════════════════════════════════
# 3. المدير المركزي لتعدد البوتات (BotManager)
# ═════════════════════════════════════════════════════════════════════════════

class BotManager:
    """
    المدير المركزي لإدارة وتنسيق تشغيل عدة حسابات بالتوازي:
    - تشغيل / إيقاف بوت معين.
    - تشغيل / إيقاف جميع الحسابات.
    - استعلام الحالات الحية (Live States) لتغذية الـ Dashboard و api_server.
    """

    def __init__(self):
        self.bots: Dict[str, CastleBot] = {}
        self.tasks: Dict[str, asyncio.Task] = {}
        self._start_locks: Dict[str, asyncio.Lock] = {}
        self._lock = asyncio.Lock()

    def _get_castle_lock(self, email: str) -> asyncio.Lock:
        if email not in self._start_locks:
            self._start_locks[email] = asyncio.Lock()
        return self._start_locks[email]

    def get_bot(self, email: str) -> Optional[CastleBot]:
        return self.bots.get(email)

    def list_all_bots(self) -> List[Dict[str, Any]]:
        """إرجاع البوتات النشطة فقط وتصفية البوتات المتوقفة لمنع ظهور Zombie Processes"""
        active_list = []
        for em, bot in list(self.bots.items()):
            task = self.tasks.get(em)
            if bot.is_running or (task and not task.done()):
                active_list.append(bot.get_live_info())
        return active_list

    async def start_bot(
        self,
        email: str,
        config: Optional[Dict[str, Any]] = None,
        password: Optional[str] = None,
        log_callback: Optional[Callable[[str], None]] = None,
        castle_id: Optional[str] = None,
        user_id: Optional[str] = None,
        loop_interval: Optional[int] = None,
    ) -> bool:
        """تشغيل بوت لحساب محدد مع منع التكرار وضمان تنظيف أي بقايا سابقة"""
        castle_lock = self._get_castle_lock(email)
        async with castle_lock:
            # 1. التحقق إذا كان البوت يعمل حالياً بالفعل أو في طور الإقلاع
            existing_bot = self.bots.get(email)
            existing_task = self.tasks.get(email)
            if existing_bot and (existing_bot.is_running or existing_bot.conn_state in ("starting", "running", "waiting")):
                if existing_task and not existing_task.done():
                    if log_callback:
                        existing_bot._log_callback = log_callback
                    log.warning(f"[Manager] الحساب {email} قيد التشغيل بالفعل — تم رفض طلب التشغيل المكرر.")
                    return True

            # 2. تنظيف أي مهمة قديمة عالقة وانتظار إنهائها
            if existing_task and not existing_task.done():
                existing_task.cancel()
                try:
                    await asyncio.wait_for(existing_task, timeout=3.0)
                except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                    pass
            self.tasks.pop(email, None)

            if existing_bot:
                await existing_bot.stop()
                self.bots.pop(email, None)

            # 3. إنشاء وتشغيل البوت الجديد
            bot = CastleBot(
                email=email,
                password=password,
                config=config,
                log_callback=log_callback,
                castle_id=castle_id,
                user_id=user_id,
                loop_interval_minutes=loop_interval,
                manager=self,
            )
            bot.conn_state = "starting"
            self.bots[email] = bot
            task = asyncio.create_task(bot.run(), name=f"bot_{email}")
            self.tasks[email] = task
            log.info(f"[Manager] تم بدء تشغيل البوت للحساب: {email}")
            return True

    async def stop_bot(self, email: str) -> bool:
        """إيقاف البوت وإنهاء كافة مهامه ومقابسه وإزالته من سجل العمليات الحية"""
        castle_lock = self._get_castle_lock(email)
        async with castle_lock:
            bot = self.bots.get(email)
            task = self.tasks.pop(email, None)

            if not bot and not task:
                return False

            if bot:
                bot.conn_state = "stopping"
                await bot.stop()

            if task and not task.done():
                task.cancel()
                try:
                    await asyncio.wait_for(task, timeout=4.0)
                except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                    pass

            # إزالة البوت من سجل العمليات النشطة لتحرير الذاكرة وتحديث الواجهة
            self.bots.pop(email, None)
            log.info(f"[Manager] تم تفريغ وإيقاف البوت بنجاح للحساب: {email} (Zero Zombie Workers)")
            return True

    async def start_all(self, config_override: Optional[Dict[str, Any]] = None):
        """تشغيل جميع الحسابات المسجلة في session_cache.json بالتوازي"""
        accs = SessionCache.load_all()
        if not accs:
            log.warning("[Manager] لا توجد أي حسابات مسجلة في session_cache.json!")
            return

        log.info(f"[Manager] بدء تشغيل كافة الحسابات المتاحة ({len(accs)} حساب)...")
        for email in accs:
            await self.start_bot(email, config=config_override)

    async def stop_all(self):
        """إيقاف جميع البوتات النشطة بالتوازي مع ضمان انتهاء كافة المهام"""
        log.info("[Manager] جاري إيقاف جميع البوتات النشطة...")
        emails = list(set(list(self.bots.keys()) + list(self.tasks.keys())))
        if emails:
            await asyncio.gather(*(self.stop_bot(em) for em in emails), return_exceptions=True)
        log.info("[Manager] تم إيقاف وتفريغ جميع البوتات بنجاح (100% Clean Shutdown).")

    def get_status_summary(self) -> Dict[str, Any]:
        """ملخص حالة النظام العام لـ API"""
        active_bots = [b for b in self.bots.values() if b.is_running]
        total = len(active_bots)
        running = sum(1 for b in active_bots if b.is_running)
        connected = sum(1 for b in active_bots if b.conn_state == "connected")
        return {
            "total_bots": total,
            "running_bots": running,
            "connected_bots": connected,
            "bots": [b.get_live_info() for b in active_bots],
        }

# ═════════════════════════════════════════════════════════════════════════════
# 4. واجهة التشغيل المباشرة (CLI Runner)
# ═════════════════════════════════════════════════════════════════════════════

async def async_main():
    parser = argparse.ArgumentParser(description="مدير البوتات وحلقات التشغيل (bot_manager.py)")
    parser.add_argument("--email", type=str, default="", help="تشغيل بوت لحساب محدد")
    parser.add_argument("--password", "-p", type=str, default="", help="كلمة المرور لتوثيق الحساب لأول مرة وتخزينه تلقائياً")
    parser.add_argument("--all", action="store_true", help="تشغيل جميع الحسابات المسجلة")
    parser.add_argument("--interval", type=int, default=0, help="تحديد فاصل ثابت بالدقائق بين الدورات (افتراضياً: عشوائي بين 40 و 60 دقيقة)")
    parser.add_argument("--treasure", action="store_true", help="تفعيل مهمة نافورة الكنوز (وفق اختيار المستخدم)")
    parser.add_argument("--no-port", action="store_true", help="تعطيل مهمة الميناء التلقائية")
    parser.add_argument("--list", action="store_true", help="عرض قائمة الحسابات وحالتها")
    args = parser.parse_args()

    if args.list:
        accs = SessionCache.load_all()
        print("\n" + "=" * 65)
        print("  📋 قائمة الحسابات المتوفرة في النظام:")
        print("=" * 65)
        for i, (em, d) in enumerate(accs.items(), 1):
            print(f" [{i}] {em} (UID: {d.get('userId')})")
        print(f"💡 الإجمالي: {len(accs)} حساب مسجل.\n")
        return

    mgr = BotManager()
    cfg: Dict[str, Any] = {"tasks": {}}
    if args.interval and args.interval > 0:
        cfg["cli_fixed_interval"] = args.interval
    if args.treasure:
        cfg["tasks"]["fountain"] = {"enabled": True}
        cfg["tasks"]["treasure_hunt"] = {"enabled": True}
    if args.no_port:
        cfg["tasks"]["port"] = {"enabled": False}

    if args.email:
        await mgr.start_bot(args.email, config=cfg, password=args.password or None)
    elif args.all:
        await mgr.start_all(config_override=cfg)
    else:
        # إذا لم يُحدد إيميل، نشغل الحساب الأول من الكاش كعينة
        accs = SessionCache.load_all()
        if not accs:
            print("[-] لا توجد حسابات مسجلة في session_cache.json. يرجى إضافة حساب أولاً.")
            return
        first_email = list(accs.keys())[0]
        print(f"[*] لم يُحدد إيميل، تشغيل البوت للحساب الأول افتراضياً: {first_email}")
        await mgr.start_bot(first_email, config=cfg)

    # حلقة إبقاء البرنامج الرئيسي حياً واستقبال إشارة الإيقاف Ctrl+C
    try:
        while True:
            await asyncio.sleep(2)
    except (KeyboardInterrupt, asyncio.CancelledError):
        print("\n[!] تم استلام إشارة الإيقاف (Ctrl+C)...")
        await mgr.stop_all()

def main():
    try:
        asyncio.run(async_main())
    except (KeyboardInterrupt, SystemExit):
        pass

if __name__ == "__main__":
    main()
