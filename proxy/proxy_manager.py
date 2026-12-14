# -*- coding: utf-8 -*-
"""
proxy/proxy_manager.py — مدير بروكسيات SOCKS5 الذكي
══════════════════════════════════════════════════════════════════════════════════════
- دعم البروكسيات السكنية المدفوعة (Static Residential) كخيار معتمد.
- دعم البروكسيات المجانية (Free Datacenter) كخيار احتياطي.
- النمط الافتراضي الأولي عند الإطلاق هو 'direct' حتى يتم تفعيل البروكسي يدوياً من لوحة الأدمن.
- كاش محلي دائم لكل فئة (Permanent Caches): استهلاك صفر API أثناء التشغيل اليومي.
- حظر التسريب الصارم (Strict Anti-Leak): لا يسمح بالاتصال المباشر إطلاقاً عند تفعيل أي نمط بروكسي.
- توحيد IP قلاع نفس المستخدم (User-Centric Grouping) لتبدو كشبكة منزلية طبيعية.
- توزيع متوازن ومتساوٍ للحمولة (Least-Loaded Balancing) على جميع الـ IPs.
- دعم الفحص المباشر للبروكسي من لوحة التحكم (Live Proxy Health Test).
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
import json
import logging
import os
import random
import socket
import threading
import time
import urllib.request
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

log = logging.getLogger("proxy_manager")

WEBSHARE_API_KEY = os.environ.get("WEBSHARE_API_KEY", "2jvvi0xryjubgg224ub15mrk7sdb1y9g5zp7x5mw")
WEBSHARE_API_URL = "https://proxy.webshare.io/api/v2/proxy/list/?mode=direct&page=1&page_size=100"

_DIR = os.path.dirname(os.path.abspath(__file__))

# ملفات الكاش المنفصلة
_RESIDENTIAL_CACHE_FILE = os.path.join(_DIR, "static_residential_proxies.json")
_FREE_CACHE_FILE = os.path.join(_DIR, "webshare_free_proxies.json")
_CACHE_FILE = os.path.join(_DIR, "webshare_proxies.json")
_USER_BINDINGS_FILE = os.path.join(_DIR, "user_proxy_bindings.json")

# الذاكرة الحية لمجموعات البروكسيات
_residential_proxies: List[Dict[str, Any]] = []
_free_proxies: List[Dict[str, Any]] = []
_proxies: List[Dict[str, Any]] = []  # توافق عكسي للباقة النشطة

# قواميس الارتباطات لكل فئة: {"residential": {...}, "free": {...}}
_user_bindings: Dict[str, Dict[str, str]] = {"residential": {}, "free": {}}
_castle_bindings: Dict[str, Dict[str, str]] = {"residential": {}, "free": {}}

_manager_lock = threading.Lock()
_lock = _manager_lock
_proxy_enabled: bool = False  # البداية الافتراضية 'direct' حتى التفعيل من لوحة الأدمن
_cached_server_ip: Optional[str] = None
_DRAINED_PROXIES_SETTING_KEY = "drained_proxy_ips"

# عتبة القلعة الضعيفة/الحساسة (100% من القلاع المحظورة المعروف مستواها كانت <= Lv.24)
WEAK_CASTLE_MAX_LEVEL = 30


def _ip_subnet24(ip: str) -> str:
    """استخراج نطاق /24 من عنوان IPv4 (مثلاً 82.21.15.73 -> 82.21.15) لكشف وفصل البروكسيات المتجاورة."""
    parts = str(ip or "").strip().split(".")
    if len(parts) == 4 and all(p.isdigit() for p in parts):
        return f"{parts[0]}.{parts[1]}.{parts[2]}"
    return ""


def _is_weak_castle(castle_level: Optional[int]) -> bool:
    """تصنيف القلعة كضعيفة/حساسة: مستوى <= WEAK_CASTLE_MAX_LEVEL أو غير معروف مستواها بعد."""
    return castle_level is None or castle_level <= 0 or castle_level <= WEAK_CASTLE_MAX_LEVEL


class _ProxyDistributionState:
    """
    مصفوفة التشتيت المكاني والشبكي بـ 8 مستويات أولوية (الأصغر هو الأفضل):
      1) same_kingdom_weak        — فصل القلاع الضعيفة من نفس المملكة على نفس الـ IP
      2) same_subnet_kingdom_weak — فصل القلاع الضعيفة من نفس المملكة على نفس نطاق /24
      3) same_kingdom_all         — فصل جميع قلاع نفس المملكة على نفس الـ IP
      4) same_subnet_kingdom_all  — فصل جميع قلاع نفس المملكة على نفس نطاق /24
      5) same_user_kingdom        — فصل قلاع نفس المستخدم داخل نفس المملكة
      6) same_user                — فصل قلاع نفس المستخدم عبر الممالك
      7) weak_total               — موازنة إجمالي القلاع الضعيفة (للقلعة الضعيفة فقط)
      8) total                    — الأقل حمولة إجمالية
    """

    def __init__(self, proxies: List[Dict[str, Any]]):
        self.total_proxies = len(proxies)
        self.subnet_by_idx: List[str] = [_ip_subnet24(_proxy_ip(p)) for p in proxies]
        self.total: Dict[int, int] = {i: 0 for i in range(self.total_proxies)}
        self.weak_total: Dict[int, int] = {i: 0 for i in range(self.total_proxies)}
        self.user_counts: Dict[str, Dict[int, int]] = defaultdict(lambda: defaultdict(int))
        self.kingdom_all: Dict[str, Dict[int, int]] = defaultdict(lambda: defaultdict(int))
        self.kingdom_weak: Dict[str, Dict[int, int]] = defaultdict(lambda: defaultdict(int))
        self.subnet_kingdom_all: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
        self.subnet_kingdom_weak: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
        self.user_kingdom: Dict[Tuple[str, str], Dict[int, int]] = defaultdict(lambda: defaultdict(int))

    def _sub(self, idx: int) -> str:
        return self.subnet_by_idx[idx] if 0 <= idx < self.total_proxies else ""

    def add(self, idx: int, user_id: str, kingdom_id: str, is_weak: bool) -> None:
        if self.total_proxies <= 0:
            return
        safe = int(idx) % self.total_proxies
        sub = self._sub(safe)
        self.total[safe] = self.total.get(safe, 0) + 1
        if is_weak:
            self.weak_total[safe] = self.weak_total.get(safe, 0) + 1
        if user_id:
            self.user_counts[user_id][safe] += 1
        if kingdom_id:
            self.kingdom_all[kingdom_id][safe] += 1
            if sub:
                self.subnet_kingdom_all[kingdom_id][sub] += 1
            if is_weak:
                self.kingdom_weak[kingdom_id][safe] += 1
                if sub:
                    self.subnet_kingdom_weak[kingdom_id][sub] += 1
            if user_id:
                self.user_kingdom[(user_id, kingdom_id)][safe] += 1

    def remove(self, idx: int, user_id: str, kingdom_id: str, is_weak: bool) -> None:
        if self.total_proxies <= 0:
            return
        safe = int(idx) % self.total_proxies
        sub = self._sub(safe)
        self.total[safe] = max(0, self.total.get(safe, 0) - 1)
        if is_weak:
            self.weak_total[safe] = max(0, self.weak_total.get(safe, 0) - 1)
        if user_id:
            self.user_counts[user_id][safe] = max(0, self.user_counts[user_id][safe] - 1)
        if kingdom_id:
            self.kingdom_all[kingdom_id][safe] = max(0, self.kingdom_all[kingdom_id][safe] - 1)
            if sub:
                self.subnet_kingdom_all[kingdom_id][sub] = max(0, self.subnet_kingdom_all[kingdom_id][sub] - 1)
            if is_weak:
                self.kingdom_weak[kingdom_id][safe] = max(0, self.kingdom_weak[kingdom_id][safe] - 1)
                if sub:
                    self.subnet_kingdom_weak[kingdom_id][sub] = max(0, self.subnet_kingdom_weak[kingdom_id][sub] - 1)
            if user_id:
                self.user_kingdom[(user_id, kingdom_id)][safe] = max(0, self.user_kingdom[(user_id, kingdom_id)][safe] - 1)

    def score(self, idx: int, user_id: str, kingdom_id: str, is_weak: bool) -> Tuple[int, int, int, int, int, int, int, int]:
        sub = self._sub(idx)
        same_k_weak = self.kingdom_weak[kingdom_id][idx] if kingdom_id else 0
        same_sub_k_weak = self.subnet_kingdom_weak[kingdom_id][sub] if (kingdom_id and sub) else 0
        same_k_all = self.kingdom_all[kingdom_id][idx] if kingdom_id else 0
        same_sub_k_all = self.subnet_kingdom_all[kingdom_id][sub] if (kingdom_id and sub) else 0
        same_u_k = self.user_kingdom[(user_id, kingdom_id)][idx] if (user_id and kingdom_id) else 0
        same_u = self.user_counts[user_id][idx] if user_id else 0
        w_load = self.weak_total.get(idx, 0) if is_weak else 0
        t_load = self.total.get(idx, 0)
        return (
            same_k_weak,
            same_sub_k_weak,
            same_k_all,
            same_sub_k_all,
            same_u_k,
            same_u,
            w_load,
            t_load,
        )

    def pick_best(self, candidates: List[int], user_id: str, kingdom_id: str, is_weak: bool) -> int:
        return min(candidates, key=lambda i: self.score(i, user_id, kingdom_id, is_weak))

    def weak_kingdom_overlaps_by_index(self) -> Dict[int, List[Dict[str, Any]]]:
        """تداخلات الممالك للقلاع الضعيفة (count >= 2) لكل فهرس بروكسي."""
        per_idx: Dict[int, List[Dict[str, Any]]] = {}
        for k_id, idx_map in self.kingdom_weak.items():
            if not k_id:
                continue
            for idx, cnt in idx_map.items():
                if cnt >= 2:
                    per_idx.setdefault(idx, []).append({"kingdom": k_id, "count": int(cnt)})
        for idx in per_idx:
            per_idx[idx].sort(key=lambda x: (-x["count"], x["kingdom"]))
        return per_idx

    def conflict_metrics(self) -> Dict[str, int]:
        weak_k = sum(
            max(0, cnt - 1)
            for k_id, m in self.kingdom_weak.items()
            if k_id
            for cnt in m.values()
        )
        sub_weak_k = sum(
            max(0, cnt - 1)
            for k_id, m in self.subnet_kingdom_weak.items()
            if k_id
            for sub, cnt in m.items()
            if sub
        )
        all_k = sum(
            max(0, cnt - 1)
            for k_id, m in self.kingdom_all.items()
            if k_id
            for cnt in m.values()
        )
        same_u = sum(
            max(0, cnt - 1)
            for uid, m in self.user_counts.items()
            if uid
            for cnt in m.values()
        )
        return {
            "weak_kingdom_conflicts": int(weak_k),
            "subnet24_weak_conflicts": int(sub_weak_k),
            "kingdom_conflicts": int(all_k),
            "user_conflicts": int(same_u),
        }

    @classmethod
    def from_profiles(
        cls,
        proxies: List[Dict[str, Any]],
        profiles: List[Dict[str, Any]],
        exclude_emails: Optional[Set[str]] = None,
    ) -> "_ProxyDistributionState":
        state = cls(proxies)
        excluded = exclude_emails or set()
        for prof in profiles:
            em = (prof.get("email") or "").strip().lower()
            if em in excluded:
                continue
            pidx = prof.get("proxy_index")
            if pidx is None or int(pidx) < 0:
                continue
            state.add(
                int(pidx),
                (prof.get("user_id") or "").strip(),
                (prof.get("kingdom_id") or "").strip(),
                _is_weak_castle(prof.get("castle_level")),
            )
        return state


def _sort_castles_weak_first(castles: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """ترتيب القلاع قبل التوزيع الجماعي: الضعيفة والممالك الأكثر كثافة أولاً."""
    k_freq: Dict[str, int] = defaultdict(int)
    for c in castles:
        k = (c.get("kingdom_id") or "").strip()
        if k:
            k_freq[k] += 1
    return sorted(
        castles,
        key=lambda c: (
            0 if _is_weak_castle(c.get("castle_level")) else 1,
            -k_freq.get((c.get("kingdom_id") or "").strip(), 0),
            c.get("castle_level") if isinstance(c.get("castle_level"), int) else 0,
            c.get("email") or "",
        ),
    )


def _build_dist_state_locked(
    proxies: List[Dict[str, Any]],
    exclude_emails: Optional[Set[str]] = None,
) -> Tuple[_ProxyDistributionState, Dict[str, Dict[str, Any]]]:
    """بناء مصفوفة التشتيت المكاني وخريطة القلاع في استعلام SQLite واحد."""
    profiles: List[Dict[str, Any]] = []
    by_email: Dict[str, Dict[str, Any]] = {}
    try:
        from core.database import get_all_castles_proxy_profile
        profiles = get_all_castles_proxy_profile()
        for p in profiles:
            by_email[p["email"]] = p
    except Exception as e:
        log.debug(f"[ProxyMgr] تعذر بناء مصفوفة توزيع البروكسيات: {e}")
    return _ProxyDistributionState.from_profiles(proxies, profiles, exclude_emails=exclude_emails), by_email


# ══════════════════════════════════════════════════════════════════════════════
# البوابة الزمنية لتشتيت الاتصال (Per-IP Concurrency, Login Pacing & Kingdom Mutex)
# غير حاجبة بالكامل (asyncio.Event) — استهلاك 0% CPU واستجابة فورية لإشارة الإيقاف
# ══════════════════════════════════════════════════════════════════════════════

IP_GATE_MAX_CONCURRENT = 2
IP_GATE_PACING_MIN_SEC = 15.0
IP_GATE_PACING_MAX_SEC = 35.0
IP_GATE_SOFT_ESCAPE_SEC = 240.0  # فكّ ذكي ناعم بعد 4 دقائق للدورات الطويلة (صيد الوحوش)


class ProxyTimingGate:
    """
    حارس تشتيت زمني للاتصالات المتزامنة على كل IP سكني:
      - حد افتراضي: 2 اتصال متزامن لكل IP (مع فكّ ناعم بعد 4 دقائق عند انشغال القلاع بدورات طويلة).
      - فاصل دخول عشوائي: 15-35 ثانية بين أي عمليتي دخول على نفس الـ IP.
      - منع تزامن قلعتين من نفس المملكة في نفس اللحظة على نفس الـ IP أو نفس نطاق /24.
    """

    def __init__(
        self,
        max_concurrent: int = IP_GATE_MAX_CONCURRENT,
        pacing_min_sec: float = IP_GATE_PACING_MIN_SEC,
        pacing_max_sec: float = IP_GATE_PACING_MAX_SEC,
        soft_escape_sec: float = IP_GATE_SOFT_ESCAPE_SEC,
    ):
        self.max_concurrent = max(1, int(max_concurrent))
        self.pacing_min_sec = max(0.0, float(pacing_min_sec))
        self.pacing_max_sec = max(self.pacing_min_sec, float(pacing_max_sec))
        self.soft_escape_sec = max(0.0, float(soft_escape_sec))

        self._active_by_ip: Dict[str, Set[str]] = {}
        self._active_by_ip_kingdom: Dict[Tuple[str, str], Set[str]] = {}
        self._active_by_sub_kingdom: Dict[Tuple[str, str], Set[str]] = {}
        self._next_login_allowed_at: Dict[str, float] = {}
        self._wake_events: Dict[int, asyncio.Event] = {}
        self._seq: int = 0

    def _get_wake_event(self) -> asyncio.Event:
        loop_id = id(asyncio.get_running_loop())
        ev = self._wake_events.get(loop_id)
        if ev is None:
            ev = asyncio.Event()
            self._wake_events[loop_id] = ev
        return ev

    def _broadcast_wake(self) -> None:
        try:
            loop_id = id(asyncio.get_running_loop())
        except RuntimeError:
            loop_id = None
        if loop_id is not None and loop_id in self._wake_events:
            old_ev = self._wake_events[loop_id]
            self._wake_events[loop_id] = asyncio.Event()
            old_ev.set()

    async def acquire(
        self,
        ip: str,
        kingdom_id: str = "",
        stop_event: Optional[asyncio.Event] = None,
        on_wait: Optional[Callable[[str], None]] = None,
    ) -> Optional[Tuple[str, str, str, str]]:
        """حجز دور اتصال للـ IP والمملكة. يعيد slot_token لتحريره في finally، أو None إذا أُوقف البوت أثناء الانتظار."""
        clean_ip = str(ip or "").strip()
        if not clean_ip or clean_ip == "direct":
            return ("", "", "", "")
        sub24 = _ip_subnet24(clean_ip)
        clean_k = str(kingdom_id or "").strip()
        if clean_k and not clean_k.isdigit():
            clean_k = ""

        started_wait = time.monotonic()
        notified_wait = False

        while True:
            if stop_event is not None and stop_event.is_set():
                return None

            ev = self._get_wake_event()
            now = time.monotonic()
            waited = now - started_wait

            pacing_rem = self._next_login_allowed_at.get(clean_ip, 0.0) - now
            kingdom_busy = bool(
                clean_k
                and (
                    self._active_by_ip_kingdom.get((clean_ip, clean_k))
                    or (sub24 and self._active_by_sub_kingdom.get((sub24, clean_k)))
                )
            )
            cur_count = len(self._active_by_ip.get(clean_ip, ()))
            concurrency_busy = (cur_count >= self.max_concurrent) and (waited < self.soft_escape_sec)

            if pacing_rem <= 0.0 and not kingdom_busy and not concurrency_busy:
                self._seq += 1
                token = f"slot_{self._seq}"
                self._active_by_ip.setdefault(clean_ip, set()).add(token)
                if clean_k:
                    self._active_by_ip_kingdom.setdefault((clean_ip, clean_k), set()).add(token)
                    if sub24:
                        self._active_by_sub_kingdom.setdefault((sub24, clean_k), set()).add(token)
                gap = random.uniform(self.pacing_min_sec, self.pacing_max_sec)
                self._next_login_allowed_at[clean_ip] = now + gap
                if len(self._next_login_allowed_at) > 256:
                    self._next_login_allowed_at = {k: v for k, v in self._next_login_allowed_at.items() if v > now}
                return (token, clean_ip, sub24, clean_k)

            # حساب أدق مهلة انتظار حتى تحرير الخانة أو انتهاء فاصل الدخول
            if kingdom_busy:
                reason = "kingdom_busy"
                wait_timeout = 10.0
            elif concurrency_busy:
                reason = "concurrency_busy"
                wait_timeout = min(max(0.25, self.soft_escape_sec - waited), 10.0)
            else:
                reason = "login_pacing"
                wait_timeout = max(0.05, pacing_rem)

            if not notified_wait and on_wait is not None and (kingdom_busy or concurrency_busy or pacing_rem >= 3.0):
                notified_wait = True
                try:
                    on_wait(reason)
                except Exception:
                    pass

            if stop_event is not None:
                t_ev = asyncio.create_task(ev.wait())
                t_stop = asyncio.create_task(stop_event.wait())
                try:
                    await asyncio.wait(
                        {t_ev, t_stop},
                        timeout=wait_timeout,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                finally:
                    for t in (t_ev, t_stop):
                        if not t.done():
                            t.cancel()
                            try:
                                await t
                            except (asyncio.CancelledError, Exception):
                                pass
            else:
                try:
                    await asyncio.wait_for(ev.wait(), timeout=wait_timeout)
                except asyncio.TimeoutError:
                    pass

    def release(self, slot: Optional[Tuple[str, str, str, str]]) -> None:
        """تحرير خانة الاتصال حتمياً (يُستدعى داخل finally) وإيقاظ القلاع المنتظرة فوراً."""
        if not slot:
            return
        token, clean_ip, sub24, clean_k = slot
        if not token or not clean_ip:
            return

        ip_set = self._active_by_ip.get(clean_ip)
        if ip_set is not None:
            ip_set.discard(token)
            if not ip_set:
                self._active_by_ip.pop(clean_ip, None)

        if clean_k:
            ik_set = self._active_by_ip_kingdom.get((clean_ip, clean_k))
            if ik_set is not None:
                ik_set.discard(token)
                if not ik_set:
                    self._active_by_ip_kingdom.pop((clean_ip, clean_k), None)
            if sub24:
                sk_set = self._active_by_sub_kingdom.get((sub24, clean_k))
                if sk_set is not None:
                    sk_set.discard(token)
                    if not sk_set:
                        self._active_by_sub_kingdom.pop((sub24, clean_k), None)

        self._broadcast_wake()


_timing_gate = ProxyTimingGate()


async def acquire_ip_slot(
    ip: str,
    kingdom_id: str = "",
    stop_event: Optional[asyncio.Event] = None,
    on_wait: Optional[Callable[[str], None]] = None,
) -> Optional[Tuple[str, str, str, str]]:
    """حجز دور اتصال عبر بوابة التشتيت الزمني المركزية."""
    return await _timing_gate.acquire(ip=ip, kingdom_id=kingdom_id, stop_event=stop_event, on_wait=on_wait)


def release_ip_slot(slot: Optional[Tuple[str, str, str, str]]) -> None:
    """تحرير دور الاتصال في بوابة التشتيت الزمني المركزية."""
    _timing_gate.release(slot)


def _proxy_ip(item: Dict[str, Any]) -> str:
    """استخراج عنوان IP البروكسي بشكل موحّد."""
    return str(item.get("proxy_address", "") or "").strip()


def _url_ip(url: str) -> str:
    """استخراج عنوان IP من رابط socks5."""
    if not url:
        return ""
    try:
        return url.split("@")[-1].split(":")[0].strip()
    except Exception:
        return ""


def _get_drained_ips_locked() -> set:
    """قراءة قائمة عناوين IP البروكسيات المُخلاة الدائمة من SQLite (system_settings)."""
    try:
        from core.database import get_system_setting
        raw = get_system_setting(_DRAINED_PROXIES_SETTING_KEY, default="[]")
        parsed = json.loads(raw) if raw else []
        if isinstance(parsed, list):
            return {str(ip).strip() for ip in parsed if str(ip).strip()}
    except Exception as e:
        log.warning(f"[ProxyMgr] تعذرت قراءة البروكسيات المُخلاة من قاعدة البيانات: {e}")
    return set()


def _save_drained_ips_locked(ips: set) -> bool:
    """حفظ قائمة عناوين IP البروكسيات المُخلاة في SQLite (محمية عبر النشر وإعادة التشغيل)."""
    try:
        from core.database import set_system_setting
        cleaned = sorted({str(ip).strip() for ip in ips if str(ip).strip()})
        return bool(set_system_setting(_DRAINED_PROXIES_SETTING_KEY, json.dumps(cleaned, ensure_ascii=False)))
    except Exception as e:
        log.warning(f"[ProxyMgr] فشل حفظ البروكسيات المُخلاة في قاعدة البيانات: {e}")
        return False


def get_drained_proxy_ips() -> List[str]:
    """استرجاع قائمة عناوين IP البروكسيات المُخلاة حالياً."""
    with _manager_lock:
        return sorted(_get_drained_ips_locked())


def _detect_local_outbound_ip() -> str:
    """كشف IP الواجهة المحلية دون إرسال حزم خارجية."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except Exception:
        pass
    return "direct"


def get_server_public_ip() -> str:
    """استرجاع IP السيرفر الحقيقي العام وتخزينه في الذاكرة لتجنب أي تأخير."""
    global _cached_server_ip
    if _cached_server_ip:
        return _cached_server_ip
    try:
        req = urllib.request.Request("https://api.ipify.org", headers={"User-Agent": "IntqamSultanBot/1.0"})
        with urllib.request.urlopen(req, timeout=2.5) as resp:
            val = resp.read().decode("utf-8").strip()
            if val:
                _cached_server_ip = val
    except Exception:
        pass
    if not _cached_server_ip:
        _cached_server_ip = _detect_local_outbound_ip()
    return _cached_server_ip or "direct"


def get_network_mode() -> str:
    """
    استرجاع نمط الاتصال:
      - 'direct': IP السيرفر المباشر (افتراضي عند التشغيل الأولي)
      - 'residential': بروكسيات سكنية ثابتة مدفوعة (Static Residential)
      - 'free': بروكسيات مجانية (Free Datacenter)
    """
    try:
        from core.database import get_system_setting
        val = get_system_setting("network_mode", default="direct")
        if val in ("direct", "free", "residential"):
            return val
        if val == "socks5":
            return "residential"
    except Exception:
        pass
    return "residential" if _proxy_enabled else "direct"


def set_network_mode(mode: str) -> str:
    """تحديد نمط الاتصال وحفظه في قاعدة البيانات وتحميل الباقة المطلوبة."""
    global _proxy_enabled
    target = str(mode or "").strip().lower()
    if target == "socks5":
        target = "residential"
    elif target not in ("direct", "free", "residential"):
        target = "direct"

    try:
        from core.database import set_system_setting
        set_system_setting("network_mode", target)
    except Exception as e:
        log.warning(f"[ProxyMgr] فشل حفظ نمط الشبكة في قاعدة البيانات: {e}")

    _proxy_enabled = (target != "direct")

    # إعادة تحميل الباقة النشطة فوراً
    with _manager_lock:
        _ensure_loaded(force=False)
        _sync_active_proxies_legacy()

    if target == "direct":
        log.warning("[ProxyMgr] 🌐 تم تفعيل نمط الاتصال المباشر (Direct Server IP) — البروكسيات معطلة.")
    elif target == "free":
        log.info("[ProxyMgr] 🛡️ تم تفعيل نمط البروكسيات المجانية الاحتياطية (Free Datacenter).")
    else:
        log.info("[ProxyMgr] 🌟 تم تفعيل نمط البروكسيات السكنية المدفوعة المعتمدة (Static Residential).")
    return target


def is_proxy_enabled() -> bool:
    return get_network_mode() in ("residential", "free", "socks5")


def disable_proxy():
    set_network_mode("direct")


def enable_proxy():
    set_network_mode("residential")


WEBSHARE_PLANS_URL = "https://proxy.webshare.io/api/v2/subscription/plan/"


def _fetch_from_api(
    api_key: Optional[str] = None,
    plan_id: Optional[int] = None,
    strict: bool = False,
) -> List[Dict[str, Any]]:
    """جلب قائمة البروكسيات من Webshare API لباقة محددة (plan_id) مع دعم التصفح (pagination)."""
    effective_key = (api_key or "").strip() or _get_active_webshare_api_key_locked()
    if not effective_key:
        log.warning("[ProxyMgr] لم يتم تعيين مفتاح Webshare API!")
        if strict:
            raise RuntimeError("Missing Webshare API key")
        return []

    url: Optional[str] = f"{WEBSHARE_API_URL}&plan_id={plan_id}" if plan_id else WEBSHARE_API_URL
    collected: List[Dict[str, Any]] = []
    pages = 0
    try:
        while url and pages < 20:
            pages += 1
            req = urllib.request.Request(
                url,
                headers={
                    "Authorization": f"Token {effective_key}",
                    "User-Agent": "IntqamSultan-ProxyManager/1.0"
                }
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                results = data.get("results", []) if isinstance(data, dict) else []
                if isinstance(results, list):
                    collected.extend(results)
                next_url = data.get("next") if isinstance(data, dict) else None
                url = str(next_url).strip() if next_url else None
        log.info(f"[ProxyMgr] ✓ تم جلب {len(collected)} بروكسي من Webshare API (plan_id={plan_id})")
        return collected
    except Exception as e:
        log.warning(f"[ProxyMgr] فشل الاتصال بـ Webshare API (plan_id={plan_id}): {e}")
        if strict:
            raise
        return []


def _fetch_account_pools(
    api_key: str,
    strict: bool = False,
) -> Optional[Dict[str, List[Dict[str, Any]]]]:
    """
    جلب وتصنيف باقات حساب Webshare النشطة بدقة إلى سكنية مدفوعة (residential) ومجانية (free)
    عبر نقطة نهاية الخطط الرسمية /api/v2/subscription/plan/ لمنع خلط المجانية بالسكنية.
    عند strict=True: أي خطأ شبكي أثناء جلب أي باقة يُرجع None لحماية القوائم الحالية من المسح.
    """
    clean_key = (api_key or "").strip()
    if not clean_key:
        return None
    try:
        req = urllib.request.Request(
            WEBSHARE_PLANS_URL,
            headers={
                "Authorization": f"Token {clean_key}",
                "User-Agent": "IntqamSultan-ProxyManager/1.0"
            }
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            plans = data.get("results", []) if isinstance(data, dict) else []
    except Exception as e:
        log.warning(f"[ProxyMgr] فشل جلب خطط Webshare للتحقق من المفتاح: {e}")
        return None

    res_proxies: List[Dict[str, Any]] = []
    free_proxies: List[Dict[str, Any]] = []

    try:
        for plan in plans:
            if not isinstance(plan, dict):
                continue
            if str(plan.get("status", "")).lower() != "active":
                continue
            pid = plan.get("id")
            if not pid:
                continue
            ptype = str(plan.get("proxy_type", "")).lower()
            psub = str(plan.get("proxy_subtype", "")).lower()
            fetched = _fetch_from_api(api_key=clean_key, plan_id=int(pid), strict=strict)
            if ptype != "free" and psub in ("isp", "residential", "datacenter_and_isp"):
                res_proxies.extend(fetched)
            else:
                free_proxies.extend(fetched)
    except Exception as e:
        log.warning(f"[ProxyMgr] تعذر إكمال جلب باقات Webshare (strict={strict}): {e}")
        return None

    return {"residential": res_proxies, "free": free_proxies}


def _load_pool(pool_name: str) -> List[Dict[str, Any]]:
    """قراءة البروكسيات المخزنة لفئة محددة بعزل صارم ('residential' أو 'free')."""
    target = _FREE_CACHE_FILE if pool_name == "free" else _RESIDENTIAL_CACHE_FILE
    if os.path.exists(target):
        try:
            with open(target, "r", encoding="utf-8") as f:
                data = json.load(f)
                proxies = data.get("proxies", [])
                if isinstance(proxies, list):
                    return proxies
        except Exception as e:
            log.debug(f"[ProxyMgr] تعذرت قراءة الكاش ({target}): {e}")
    return []


def _save_pool(pool_name: str, proxies: List[Dict[str, Any]]):
    """حفظ قائمة البروكسيات لفئة محددة في ملف الكاش المخصص لها."""
    target = _FREE_CACHE_FILE if pool_name == "free" else _RESIDENTIAL_CACHE_FILE
    try:
        payload = {
            "saved_at": time.time(),
            "count": len(proxies),
            "type": "free_datacenter" if pool_name == "free" else "static_residential",
            "proxies": proxies
        }
        with open(target, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
    except Exception as e:
        log.warning(f"[ProxyMgr] فشل حفظ كاش البروكسي ({pool_name}): {e}")


def _load_bindings():
    """تحميل ارتباطات القلاع والمستخدمين مع دعم العزل بين المدفوع والمجاني."""
    global _user_bindings, _castle_bindings
    target = _USER_BINDINGS_FILE
    if os.path.exists(target):
        try:
            with open(target, "r", encoding="utf-8") as f:
                data = json.load(f)
                if "residential" in data and isinstance(data["residential"], dict):
                    _user_bindings["residential"] = data["residential"].get("users", {}) or {}
                    _castle_bindings["residential"] = data["residential"].get("castles", {}) or {}
                    _user_bindings["free"] = data.get("free", {}).get("users", {}) or {}
                    _castle_bindings["free"] = data.get("free", {}).get("castles", {}) or {}
                else:
                    old_users = data.get("users", {}) or {}
                    old_castles = data.get("castles", {}) or {}
                    _user_bindings["free"] = dict(old_users)
                    _castle_bindings["free"] = dict(old_castles)
                    _user_bindings["residential"] = {}
                    _castle_bindings["residential"] = {}
        except Exception as e:
            log.warning(f"[ProxyMgr] فشل قراءة ملف الارتباطات: {e}")


def _save_bindings():
    """حفظ ارتباطات القلاع والمستخدمين بشكل معزول وآمن."""
    try:
        mode = get_network_mode()
        pool_key = "free" if mode == "free" else "residential"
        payload = {
            "residential": {
                "users": _user_bindings.get("residential", {}),
                "castles": _castle_bindings.get("residential", {}),
            },
            "free": {
                "users": _user_bindings.get("free", {}),
                "castles": _castle_bindings.get("free", {}),
            },
            # توافق عكسي
            "users": _user_bindings.get(pool_key, {}),
            "castles": _castle_bindings.get(pool_key, {}),
            "active_mode": mode,
            "updated_at": time.time()
        }
        with open(_USER_BINDINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
    except Exception as e:
        log.warning(f"[ProxyMgr] فشل حفظ الارتباطات: {e}")


def _format_proxy_url(item: Dict[str, Any]) -> Optional[str]:
    host = item.get("proxy_address", "")
    port = item.get("socks5_port") or item.get("port", 0)
    user = item.get("username", "")
    pwd = item.get("password", "")
    if not host or not port:
        return None
    if user and pwd:
        return f"socks5://{user}:{pwd}@{host}:{port}"
    return f"socks5://{host}:{port}"


_pools_loaded: bool = False


def _ensure_loaded(force: bool = False):
    """التأكد من تحميل كلا الكاشين (السكني المدفوع والمجاني الاحتياطي) بعزل صارم."""
    global _residential_proxies, _free_proxies, _pools_loaded

    if _pools_loaded and not force:
        return

    if not force and (os.path.exists(_RESIDENTIAL_CACHE_FILE) or os.path.exists(_FREE_CACHE_FILE)):
        _residential_proxies = _load_pool("residential")
        _free_proxies = _load_pool("free")
        _pools_loaded = True
        return

    api_key = _get_active_webshare_api_key_locked()
    pools = _fetch_account_pools(api_key=api_key) if api_key else None
    if pools is not None:
        _residential_proxies = pools.get("residential", [])
        _free_proxies = pools.get("free", [])
        _save_pool("residential", _residential_proxies)
        _save_pool("free", _free_proxies)
    else:
        _residential_proxies = _load_pool("residential")
        _free_proxies = _load_pool("free")
    _pools_loaded = True


def get_active_proxies() -> List[Dict[str, Any]]:
    """استرجاع قائمة البروكسيات النشطة بحسب النمط المختار بعزل صارم (بدون خلط السكني بالمجاني)."""
    _ensure_loaded()
    mode = get_network_mode()
    if mode == "free":
        return _free_proxies
    return _residential_proxies


def _sync_active_proxies_legacy():
    """مزامنة القائمة العامة _proxies للتوافق مع أي استدعاءات قديمة."""
    global _proxies
    _proxies = get_active_proxies()


def _resolve_user_id_for_email(email: str) -> Optional[str]:
    try:
        from core.database import resolve_user_id_by_email
        return resolve_user_id_by_email(email)
    except Exception:
        return None


def get_proxy_for_account(account_key: str, user_id: Optional[str] = None) -> Optional[str]:
    """
    تخصيص بروكسي دائم ومستقر يعتمد فهرس البروكسي (proxy_index) المسجل في قاعدة البيانات
    مع توحيد قلاع نفس المستخدم والتوزيع المتوازن، لضمان عدم تغير موقع القلعة حتى عند تجديد البروكسيات.
    """
    if not is_proxy_enabled():
        return None

    clean_email = (account_key or "").strip().lower()
    if not clean_email:
        return None

    with _manager_lock:
        active_proxies = get_active_proxies()
        if not active_proxies:
            log.error("[ProxyMgr] 🛑 لا توجد أي بروكسيات متاحة في الباقة النشطة!")
            return None

        total_proxies = len(active_proxies)
        _load_bindings()
        mode = get_network_mode()
        pool_key = "free" if mode == "free" else "residential"

        c_bindings = _castle_bindings.setdefault(pool_key, {})
        u_bindings = _user_bindings.setdefault(pool_key, {})

        effective_user_id = (user_id or _resolve_user_id_for_email(clean_email) or "").strip() or None
        proxy_urls = [_format_proxy_url(p) for p in active_proxies]
        valid_urls = {u for u in proxy_urls if u}
        drained_ips = _get_drained_ips_locked()

        # ── 1. فحص قاعدة البيانات: هل القلعة تمتلك proxy_index محفوظ مسبقاً (وغير مُخلى)؟ ──
        db_proxy_idx: Optional[int] = None
        try:
            from core.database import get_castle_proxy_index
            db_proxy_idx = get_castle_proxy_index(clean_email)
        except Exception as e:
            log.debug(f"[ProxyMgr] تعذرت قراءة proxy_index من قاعدة البيانات: {e}")

        if db_proxy_idx is not None and db_proxy_idx >= 0:
            safe_idx = db_proxy_idx % total_proxies
            cand_ip = _proxy_ip(active_proxies[safe_idx])
            if cand_ip and cand_ip not in drained_ips:
                selected_url = _format_proxy_url(active_proxies[safe_idx])
                if selected_url:
                    c_bindings[clean_email] = selected_url
                    return selected_url
            elif cand_ip in drained_ips:
                log.info(
                    f"[ProxyMgr] 🚧 القلعة {clean_email} كانت مرتبطة بالبروكسي المُخلى ({cand_ip}) "
                    "— جاري إعادة تخصيصها تلقائياً لبروكسي نشط."
                )

        # ── 2. التوافق العكسي: فحص الارتباط المسجل مسبقاً في ملف JSON إن وجد وترقيته لقاعدة البيانات ──
        if clean_email in c_bindings and c_bindings[clean_email] in valid_urls:
            bound_url = c_bindings[clean_email]
            if _url_ip(bound_url) not in drained_ips:
                try:
                    matched_idx = proxy_urls.index(bound_url)
                    from core.database import set_castle_proxy_index
                    set_castle_proxy_index(clean_email, matched_idx)
                except Exception:
                    pass
                return bound_url

        # ── 3. تخصيص جديد ذكي (تشتيت مكاني بـ 8 مستويات: المملكة + نطاق /24 + الضعيفة + المستخدم + الحمولة) ──
        valid_indices = [
            i for i in range(total_proxies)
            if proxy_urls[i] and _proxy_ip(active_proxies[i]) not in drained_ips
        ]
        if not valid_indices:
            log.error("[ProxyMgr] 🛑 جميع البروكسيات في الباقة النشطة مُخلاة أو غير صالحة — تم إيقاف التخصيص لمنع التسريب!")
            return None

        dist, by_em = _build_dist_state_locked(active_proxies, exclude_emails={clean_email})
        c_prof = by_em.get(clean_email) or {}
        eff_uid = (effective_user_id or c_prof.get("user_id") or "").strip()
        k_id = (c_prof.get("kingdom_id") or "").strip()
        c_lvl = c_prof.get("castle_level")
        is_weak = _is_weak_castle(c_lvl)

        best_idx = dist.pick_best(valid_indices, eff_uid, k_id, is_weak)
        selected_url = proxy_urls[best_idx]
        if not selected_url:
            return None

        try:
            from core.database import set_castle_proxy_index
            set_castle_proxy_index(clean_email, best_idx)
        except Exception as e:
            log.warning(f"[ProxyMgr] تعذر حفظ proxy_index للقلعة ({clean_email}): {e}")

        c_bindings[clean_email] = selected_url
        _save_bindings()
        sc = dist.score(best_idx, eff_uid, k_id, is_weak)
        log.info(
            f"[ProxyMgr] ⚖️ [تشتيت مكاني /24] ربط القلعة {clean_email} (K={k_id or '?'} | Lv={c_lvl or '?'}) "
            f"بالبروكسي [{best_idx}] ({_proxy_ip(active_proxies[best_idx])}) "
            f"[ضعيفة/مملكة: {sc[0]} | /24: {sc[1]} | مملكة: {sc[2]} | مستخدم: {sc[5]} | حمولة: {sc[7] + 1}]."
        )
        return selected_url


def sync_castle_proxy_index(email: str, user_id: Optional[str] = None) -> Optional[int]:
    """
    مزامنة وتثبيت proxy_index في قاعدة البيانات لقلعة تم إنشاؤها للتو إذا كان نمط البروكسي مفعلاً.
    """
    if not is_proxy_enabled():
        return None
    clean_email = (email or "").strip().lower()
    if not clean_email:
        return None
    selected_url = get_proxy_for_account(clean_email, user_id=user_id)
    if not selected_url:
        return None
    with _manager_lock:
        active_proxies = get_active_proxies()
        proxy_urls = [_format_proxy_url(p) for p in active_proxies]
        if selected_url in proxy_urls:
            idx = proxy_urls.index(selected_url)
            try:
                from core.database import set_castle_proxy_index
                set_castle_proxy_index(clean_email, idx)
                return idx
            except Exception:
                pass
    return None


def get_proxy_ip_for_email(email: str) -> str:
    """استرجاع عنوان الـ IP المخصص للقلعة في الباقة النشطة (أو IP السيرفر إذا كان النمط مباشر)."""
    if not is_proxy_enabled():
        return get_server_public_ip()
    clean_email = (email or "").strip().lower()
    if not clean_email:
        return ""
    with _manager_lock:
        try:
            from core.database import get_castle_proxy_index
            db_idx = get_castle_proxy_index(clean_email)
            if db_idx is not None and db_idx >= 0:
                active = get_active_proxies()
                if active:
                    p = active[db_idx % len(active)]
                    ip = p.get("proxy_address", "")
                    if ip:
                        return ip
        except Exception:
            pass

        _load_bindings()
        mode = get_network_mode()
        pool_key = "free" if mode == "free" else "residential"
        url = _castle_bindings.get(pool_key, {}).get(clean_email, "")
        if not url:
            other_key = "residential" if pool_key == "free" else "free"
            url = _castle_bindings.get(other_key, {}).get(clean_email, "")
        if not url:
            return ""
        try:
            return url.split("@")[-1].split(":")[0]
        except Exception:
            return ""


def remove_castle_proxy(email: str) -> bool:
    """إزالة ارتباط البروكسي للقلعة المحذوفة من كلا الباقتين وقاعدة البيانات."""
    clean_email = (email or "").strip().lower()
    if not clean_email:
        return False
    with _manager_lock:
        try:
            from core.database import set_castle_proxy_index
            set_castle_proxy_index(clean_email, -1)
        except Exception:
            pass
        _load_bindings()
        changed = False
        for pool in ("residential", "free"):
            if clean_email in _castle_bindings.get(pool, {}):
                del _castle_bindings[pool][clean_email]
                changed = True
        if changed:
            _save_bindings()
            log.info(f"[ProxyMgr] 🗑️ تم حذف ارتباط البروكسي للقلعة: {clean_email}")
            return True
    return False


def set_castle_proxy(email: str, proxy_url: str) -> None:
    """ربط قلعة ببروكسي محدد في الباقة النشطة وتحديث الارتباطات."""
    clean_email = (email or "").strip().lower()
    with _manager_lock:
        _load_bindings()
        mode = get_network_mode()
        pool_key = "free" if mode == "free" else "residential"
        _castle_bindings.setdefault(pool_key, {})[clean_email] = proxy_url
        _save_bindings()


def get_castle_proxy(email: str) -> Optional[str]:
    """استرجاع رابط البروكسي المرتبط بالقلعة في الباقة النشطة."""
    clean_email = (email or "").strip().lower()
    with _manager_lock:
        _load_bindings()
        mode = get_network_mode()
        pool_key = "free" if mode == "free" else "residential"
        return _castle_bindings.get(pool_key, {}).get(clean_email)


def remove_user_proxy_bindings(user_id: str, castle_emails: Optional[List[str]] = None) -> None:
    """إزالة ارتباطات البروكسي لمستخدم وجميع قلاعه المحذوفة من كلا الباقتين."""
    clean_uid = (user_id or "").strip()
    with _manager_lock:
        _load_bindings()
        changed = False
        for pool in ("residential", "free"):
            u_b = _user_bindings.get(pool, {})
            c_b = _castle_bindings.get(pool, {})
            if clean_uid and clean_uid in u_b:
                del u_b[clean_uid]
                changed = True
            if castle_emails:
                for em in castle_emails:
                    clean_em = (em or "").strip().lower()
                    if clean_em in c_b:
                        del c_b[clean_em]
                        changed = True
        if changed:
            _save_bindings()
            log.info(f"[ProxyMgr] 🗑️ تم حذف ارتباطات البروكسي للمستخدم {clean_uid}")


# ══════════════════════════════════════════════════════════════════════════════
# التعيين اليدوي من لوحة الأدمن (Manual Assignment)
# المصدر الأساسي للحقيقة هو proxy_index في SQLite؛ يُحدَّث معه ملف الارتباطات لتبقى البطاقات متسقة.
# التغيير يسري على القلعة عند أول connect() جديد (القلاع الشغالة تبقى على IP الحالي حتى ذلك الحين).
# ══════════════════════════════════════════════════════════════════════════════

def get_proxy_ips() -> List[str]:
    """عناوين IP للبروكسيات النشطة بترتيب الفهارس (لعرض IP كل proxy_index في الواجهة)."""
    with _manager_lock:
        return [str(p.get("proxy_address", "")) for p in get_active_proxies()]


def _bind_emails_locked(emails: List[str], url: str, user_id: Optional[str] = None) -> None:
    """تحديث ملف الارتباطات لقلاع معيّنة (يُستدعى والقفل ممسوك)."""
    _load_bindings()
    pool_key = "free" if get_network_mode() == "free" else "residential"
    c_b = _castle_bindings.setdefault(pool_key, {})
    for em in emails:
        c_b[em] = url
    if user_id:
        _user_bindings.setdefault(pool_key, {})[user_id] = url
    _save_bindings()


def _validated_target_locked(proxy_index: Any, allow_drained: bool = False) -> tuple:
    """يتحقق من فهرس البروكسي الهدف. يرجع (idx, url, host, total) أو (None, None, msg, total)."""
    active = get_active_proxies()
    total = len(active)
    try:
        idx = int(proxy_index)
    except (TypeError, ValueError):
        return None, None, "فهرس البروكسي غير صالح", total
    if total == 0:
        return None, None, "لا توجد بروكسيات في الباقة النشطة", total
    if not (0 <= idx < total):
        return None, None, "فهرس البروكسي خارج النطاق", total
    url = _format_proxy_url(active[idx])
    if not url:
        return None, None, "بيانات البروكسي المختار غير مكتملة", total
    host = _proxy_ip(active[idx])
    if not allow_drained and host in _get_drained_ips_locked():
        return None, None, f"البروكسي ({host}) مُخلى ومعطّل حالياً — أعد تفعيله أولاً قبل النقل إليه", total
    return idx, url, host, total


def assign_castle_to_proxy(email: str, proxy_index: Any) -> Dict[str, Any]:
    """نقل قلعة واحدة إلى بروكسي محدد يدوياً."""
    clean_email = (email or "").strip().lower()
    if not clean_email:
        return {"ok": False, "msg": "إيميل القلعة مطلوب"}
    with _manager_lock:
        idx, url, host_or_msg, _total = _validated_target_locked(proxy_index)
        if idx is None:
            return {"ok": False, "msg": host_or_msg}
        from core.database import set_castles_proxy_index_bulk
        if set_castles_proxy_index_bulk([clean_email], idx) == 0:
            return {"ok": False, "msg": "القلعة غير موجودة"}
        _bind_emails_locked([clean_email], url)
    log.info(f"[ProxyMgr] 🔀 [يدوي] نقل القلعة {clean_email} إلى البروكسي [{idx}] ({host_or_msg}).")
    return {"ok": True, "moved": 1, "emails": [clean_email], "proxy_index": idx, "ip": host_or_msg}


def assign_user_to_proxy(user_id: str, proxy_index: Any) -> Dict[str, Any]:
    """نقل كل قلاع مستخدم إلى بروكسي محدد يدوياً (يبقون معاً على نفس الـ IP)."""
    clean_uid = (user_id or "").strip()
    if not clean_uid:
        return {"ok": False, "msg": "معرّف المستخدم مطلوب"}
    with _manager_lock:
        idx, url, host_or_msg, _total = _validated_target_locked(proxy_index)
        if idx is None:
            return {"ok": False, "msg": host_or_msg}
        from core.database import get_user_castle_emails, set_castles_proxy_index_bulk
        emails = get_user_castle_emails(clean_uid)
        if not emails:
            return {"ok": False, "msg": "لا توجد قلاع لهذا المستخدم"}
        set_castles_proxy_index_bulk(emails, idx)
        _bind_emails_locked(emails, url, user_id=clean_uid)
    log.info(f"[ProxyMgr] 🔀 [يدوي] نقل {len(emails)} قلعة للمستخدم {clean_uid} إلى البروكسي [{idx}] ({host_or_msg}).")
    return {"ok": True, "moved": len(emails), "emails": emails, "proxy_index": idx, "ip": host_or_msg}


def drain_proxies(
    proxy_ips: Optional[List[str]] = None,
    proxy_indices: Optional[List[Any]] = None,
) -> Dict[str, Any]:
    """
    إخلاء وتعطيل دائم لبروكسي واحد أو عدة بروكسيات دفعة واحدة بهوية الـ IP:
      - يحفظ الـ IPs المُخلاة في system_settings (تبقى محمية عبر النشر وإعادة التشغيل وتجديد البروكسيات).
      - يمنع إخلاء آخر بروكسي نشط متبقٍ.
      - ينقل قلاع البروكسيات المُخلاة مرة واحدة مباشرةً إلى البروكسيات النشطة غير المُخلاة (Anti-Affinity + Least-Loaded).
      - يدعم إخلاء بروكسي فارغ (0 قلاع) لقفله ومنع توزيع أي قلاع إليه.
    """
    with _manager_lock:
        active = get_active_proxies()
        total = len(active)
        if total == 0:
            return {"ok": False, "msg": "لا توجد بروكسيات في الباقة النشطة"}

        ip_to_indices: Dict[str, List[int]] = {}
        for i, p in enumerate(active):
            host = _proxy_ip(p)
            if host:
                ip_to_indices.setdefault(host, []).append(i)

        target_ips: set = set()
        target_indices: set = set()

        for raw_idx in (proxy_indices or []):
            idx, _url, host_or_msg, _t = _validated_target_locked(raw_idx, allow_drained=True)
            if idx is None:
                return {"ok": False, "msg": host_or_msg}
            target_ips.add(host_or_msg)
            target_indices.update(ip_to_indices.get(host_or_msg, [idx]))

        for raw_ip in (proxy_ips or []):
            clean_ip = str(raw_ip or "").strip()
            if not clean_ip:
                continue
            if clean_ip not in ip_to_indices:
                return {"ok": False, "msg": f"البروكسي ({clean_ip}) غير موجود في الباقة النشطة"}
            target_ips.add(clean_ip)
            target_indices.update(ip_to_indices[clean_ip])

        if not target_ips:
            return {"ok": False, "msg": "يجب تحديد بروكسي واحد على الأقل للإخلاء"}

        drained_ips = _get_drained_ips_locked()
        proposed_drained = drained_ips | target_ips
        candidates = [
            i for i in range(total)
            if _format_proxy_url(active[i]) and _proxy_ip(active[i]) not in proposed_drained
        ]
        if not candidates:
            return {"ok": False, "msg": "لا يمكن إخلاء كل البروكسيات — يجب بقاء بروكسي واحد نشط على الأقل"}

        # حفظ الـ IPs المُخلاة في SQLite فوراً قبل النقل (حتى لو كانت القلاع = 0)
        if not _save_drained_ips_locked(proposed_drained):
            return {"ok": False, "msg": "فشل حفظ حالة الإخلاء في قاعدة البيانات"}

        from core.database import (
            get_castles_by_proxy_index,
            set_castles_proxy_index_bulk,
        )

        castles: List[Dict[str, Any]] = []
        seen_emails: Set[str] = set()
        for src in sorted(target_indices):
            for c in get_castles_by_proxy_index(src, total):
                em = (c.get("email") or "").strip().lower()
                if em and em not in seen_emails:
                    seen_emails.add(em)
                    castles.append({
                        "email": em,
                        "user_id": (c.get("user_id") or "").strip(),
                        "kingdom_id": (c.get("kingdom_id") or "").strip(),
                        "castle_level": c.get("castle_level"),
                        "src": src,
                    })

        _load_bindings()
        pool_key = "free" if get_network_mode() == "free" else "residential"
        c_b = _castle_bindings.setdefault(pool_key, {})
        u_b = _user_bindings.setdefault(pool_key, {})

        # تنظيف أي ربط قديم لـ user_bindings يشير إلى بروكسي مُخلى
        drained_urls = {_format_proxy_url(active[i]) for i in target_indices}
        bindings_dirty = False
        for uid_k in [k for k, v in u_b.items() if v in drained_urls]:
            del u_b[uid_k]
            bindings_dirty = True

        targets: Dict[str, int] = {}
        moved_emails: List[str] = []
        if castles:
            dist, _by_em = _build_dist_state_locked(active, exclude_emails=seen_emails)
            by_dst: Dict[int, List[str]] = {}

            for c in _sort_castles_weak_first(castles):
                em = c["email"]
                uid = c["user_id"]
                k_id = c["kingdom_id"]
                is_weak = _is_weak_castle(c.get("castle_level"))

                dst = dist.pick_best(candidates, uid, k_id, is_weak)
                dist.add(dst, uid, k_id, is_weak)
                by_dst.setdefault(dst, []).append(em)
                dst_url = _format_proxy_url(active[dst]) or ""
                c_b[em] = dst_url
                bindings_dirty = True
                host = _proxy_ip(active[dst]) or str(dst)
                targets[host] = targets.get(host, 0) + 1
                moved_emails.append(em)

            for dst_idx, em_list in by_dst.items():
                set_castles_proxy_index_bulk(em_list, dst_idx)

        # تنظيف أي ارتباطات قديمة/يتيمة في c_b ما زالت تشير إلى بروكسي مُخلى
        for em_k in [k for k, v in c_b.items() if v in drained_urls]:
            del c_b[em_k]
            bindings_dirty = True

        if bindings_dirty:
            _save_bindings()

    drained_list = sorted(target_ips)
    log.info(f"[ProxyMgr] 🚧 [يدوي] إخلاء وتعطيل {drained_list}: نقل {len(moved_emails)} قلعة → {targets}")
    return {
        "ok": True,
        "moved": len(moved_emails),
        "emails": moved_emails,
        "targets": targets,
        "drained_ips": drained_list,
    }


def drain_proxy(proxy_index: Any) -> Dict[str, Any]:
    """إخلاء وتعطيل بروكسي واحد (غلاف متوافق عكسياً فوق drain_proxies)."""
    return drain_proxies(proxy_indices=[proxy_index])


def restore_proxy(proxy_ip: Optional[str] = None, proxy_index: Optional[Any] = None) -> Dict[str, Any]:
    """إعادة تفعيل بروكسي مُخلى بأمر صريح من الأدمن (يفتحه للاستخدام المستقبلي دون تحريك القلاع الحالية)."""
    with _manager_lock:
        target_ip = str(proxy_ip or "").strip()
        if not target_ip and proxy_index is not None:
            idx, _url, host_or_msg, _t = _validated_target_locked(proxy_index, allow_drained=True)
            if idx is None:
                return {"ok": False, "msg": host_or_msg}
            target_ip = host_or_msg
        if not target_ip:
            return {"ok": False, "msg": "يجب تحديد عنوان البروكسي لإعادة تفعيله"}

        drained_ips = _get_drained_ips_locked()
        if target_ip not in drained_ips:
            return {
                "ok": True,
                "moved": 0,
                "emails": [],
                "restored_ip": target_ip,
                "drained_ips": sorted(drained_ips),
                "already_active": True,
            }

        drained_ips.discard(target_ip)
        if not _save_drained_ips_locked(drained_ips):
            return {"ok": False, "msg": "فشل تحديث حالة البروكسي في قاعدة البيانات"}

    log.info(f"[ProxyMgr] ✅ [يدوي] إعادة تفعيل البروكسي ({target_ip}) للاستخدام المستقبلي.")
    return {
        "ok": True,
        "moved": 0,
        "emails": [],
        "restored_ip": target_ip,
        "drained_ips": sorted(drained_ips),
    }


def unbind_castle(email: str) -> Dict[str, Any]:
    """إزالة ارتباط قلعة ليُعاد تخصيصها تلقائياً عند أول اتصال (أقل بروكسي حمولة أو بروكسي قلاع مستخدمها)."""
    clean_email = (email or "").strip().lower()
    if not clean_email:
        return {"ok": False, "msg": "إيميل القلعة مطلوب"}
    remove_castle_proxy(clean_email)
    return {"ok": True, "moved": 1, "emails": [clean_email]}


# ══════════════════════════════════════════════════════════════════════════════
# الإخلاء التلقائي للبروكسيات المعطّلة (Auto-Drain)
# يُستدعى من البوت فقط بعد استنفاد محاولتي إعادة الاتصال بسبب عطل البروكسي نفسه
# (فشل مصادقة/اتصال النفق أو تأخر النفق أكثر من 3000ms في المحاولتين).
# الإخلاء دائم ولا يُعاد البروكسي إلا يدوياً عبر restore_proxy.
# ══════════════════════════════════════════════════════════════════════════════

AUTO_DRAIN_MIN_REMAINING = 3     # أقل عدد بروكسيات نشطة يجب أن يبقى بعد الإخلاء التلقائي
AUTO_DRAIN_MAX_PER_HOUR = 2      # أقصى عدد إخلاءات تلقائية خلال ساعة (حماية من عطل شبكة عام)
_AUTO_DRAIN_LOG_KEY = "auto_drained_proxy_log"
_auto_drain_lock = threading.Lock()


def get_auto_drain_log() -> List[Dict[str, Any]]:
    """سجل الإخلاءات التلقائية المحفوظ في SQLite: [{ip, reason, castle, ts}] (آخر 50 إدخالاً)."""
    try:
        from core.database import get_system_setting
        raw = get_system_setting(_AUTO_DRAIN_LOG_KEY, default="[]")
        parsed = json.loads(raw) if raw else []
        if isinstance(parsed, list):
            return [e for e in parsed if isinstance(e, dict)]
    except Exception as e:
        log.warning(f"[ProxyMgr] تعذرت قراءة سجل الإخلاء التلقائي: {e}")
    return []


def _append_auto_drain_log(ip: str, reason: str, castle: str) -> None:
    """إضافة إدخال لسجل الإخلاء التلقائي (السبب والوقت) في SQLite."""
    try:
        from core.database import set_system_setting
        entries = get_auto_drain_log()
        entries.append({"ip": ip, "reason": str(reason or "")[:300], "castle": castle, "ts": int(time.time())})
        set_system_setting(_AUTO_DRAIN_LOG_KEY, json.dumps(entries[-50:], ensure_ascii=False))
    except Exception as e:
        log.warning(f"[ProxyMgr] تعذر حفظ سجل الإخلاء التلقائي: {e}")


def auto_drain_failed_proxy(failed_ip: str, castle: str, reason: str) -> Dict[str, Any]:
    """
    إخلاء بروكسي معطّل تلقائياً (دائم) مع حماية من الإخلاء الجماعي:
      - يُحجب الإخلاء إذا بقي أقل من AUTO_DRAIN_MIN_REMAINING بروكسيات نشطة بعده.
      - يُحجب إذا حدث AUTO_DRAIN_MAX_PER_HOUR إخلاءات تلقائية خلال آخر ساعة.
    يعيد {"ok": bool, "status": drained|already_drained|blocked_min|blocked_rate|not_in_pool|failed}.
    """
    with _auto_drain_lock:
        with _manager_lock:
            active = get_active_proxies()
            pool_ips = {_proxy_ip(p) for p in active if _format_proxy_url(p)}
            drained = _get_drained_ips_locked()

        if failed_ip not in pool_ips:
            return {"ok": False, "status": "not_in_pool"}
        if failed_ip in drained:
            return {"ok": True, "status": "already_drained"}

        remaining = len(pool_ips - drained - {failed_ip})
        if remaining < AUTO_DRAIN_MIN_REMAINING:
            log.warning(
                f"[ProxyMgr] ⚠️ [إخلاء تلقائي محجوب] البروكسي {failed_ip} معطّل ({reason}) لكن سيبقى {remaining} "
                f"بروكسي نشط فقط (الحد الأدنى {AUTO_DRAIN_MIN_REMAINING}) — يلزم تدخل يدوي."
            )
            return {"ok": False, "status": "blocked_min"}

        now = time.time()
        recent = [e for e in get_auto_drain_log() if now - float(e.get("ts", 0) or 0) < 3600]
        if len(recent) >= AUTO_DRAIN_MAX_PER_HOUR:
            log.warning(
                f"[ProxyMgr] ⚠️ [إخلاء تلقائي محجوب] البروكسي {failed_ip} معطّل ({reason}) لكن تم إخلاء "
                f"{len(recent)} بروكسي تلقائياً خلال الساعة الأخيرة (الحد {AUTO_DRAIN_MAX_PER_HOUR}) — "
                "اشتباه بعطل عام في الشبكة/المزود، يلزم تدخل يدوي."
            )
            return {"ok": False, "status": "blocked_rate"}

        res = drain_proxies(proxy_ips=[failed_ip])
        if not res.get("ok"):
            log.warning(f"[ProxyMgr] ⚠️ فشل الإخلاء التلقائي للبروكسي {failed_ip}: {res.get('msg')}")
            return {"ok": False, "status": "failed", "msg": res.get("msg")}

        _append_auto_drain_log(failed_ip, reason, castle)
        log.warning(
            f"[ProxyMgr] 🚧 [إخلاء تلقائي] تم إخلاء البروكسي {failed_ip} نهائياً (السبب: {reason} | القلعة: {castle}) "
            f"— نقل {res.get('moved', 0)} قلعة. لا يعود إلا يدوياً."
        )
        return {"ok": True, "status": "drained", "moved": res.get("moved", 0)}


def _move_castle_off_ip(email: str, failed_ip: str, user_id: Optional[str] = None) -> str:
    """
    يضمن أن القلعة لم تعد على البروكسي المعطّل: إن لم ينقلها الإخلاء (حُجب أو غير مسجلة في DB)
    تُنقل لأقل بروكسي نشط حمولة (Anti-Affinity) غير المعطّل. يعيد IP البروكسي الجديد أو "" عند التعذر.
    """
    clean_email = (email or "").strip().lower()
    if not clean_email:
        return ""

    current_ip = get_proxy_ip_for_email(clean_email)
    if current_ip and current_ip != failed_ip:
        return current_ip

    from core.database import set_castles_proxy_index_bulk
    with _manager_lock:
        active = get_active_proxies()
        total = len(active)
        drained = _get_drained_ips_locked()
        candidates = [
            i for i in range(total)
            if _format_proxy_url(active[i])
            and _proxy_ip(active[i]) not in drained
            and _proxy_ip(active[i]) != failed_ip
        ]
        if not candidates:
            return ""
        dist, by_em = _build_dist_state_locked(active, exclude_emails={clean_email})
        c_prof = by_em.get(clean_email) or {}
        uid = (user_id or c_prof.get("user_id") or _resolve_user_id_for_email(clean_email) or "").strip()
        k_id = (c_prof.get("kingdom_id") or "").strip()
        is_weak = _is_weak_castle(c_prof.get("castle_level"))
        dst = dist.pick_best(candidates, uid, k_id, is_weak)
        set_castles_proxy_index_bulk([clean_email], dst)
        _bind_emails_locked([clean_email], _format_proxy_url(active[dst]) or "")
        new_ip = _proxy_ip(active[dst])
    log.info(f"[ProxyMgr] 🔀 [تلقائي] نقل القلعة {clean_email} من البروكسي المعطّل {failed_ip} إلى {new_ip}.")
    return new_ip


def handle_proxy_failure(email: str, failed_proxy_url: str, reason: str, user_id: Optional[str] = None) -> Dict[str, Any]:
    """
    معالجة عطل بروكسي قلعة (بعد استنفاد محاولتي إعادة الاتصال):
      1. إخلاء البروكسي المعطّل تلقائياً (مع حماية الحد الأدنى والمعدل).
      2. نقل القلعة إلى بروكسي صالح بغض النظر عن نتيجة الإخلاء.
    لا تُجري أي طلب شبكي (قراءة/كتابة SQLite وذاكرة فقط).
    """
    failed_ip = _url_ip(failed_proxy_url or "")
    if not failed_ip:
        return {"ok": False, "status": "no_proxy_ip", "new_ip": ""}
    drain_res = auto_drain_failed_proxy(failed_ip, email, reason)
    new_ip = _move_castle_off_ip(email, failed_ip, user_id=user_id)
    return {"ok": bool(new_ip), "status": drain_res.get("status"), "failed_ip": failed_ip, "new_ip": new_ip}


def unbind_user(user_id: str) -> Dict[str, Any]:
    """إزالة ارتباط كل قلاع مستخدم ليُعاد تخصيصها تلقائياً."""
    clean_uid = (user_id or "").strip()
    if not clean_uid:
        return {"ok": False, "msg": "معرّف المستخدم مطلوب"}
    from core.database import get_user_castle_emails, set_castles_proxy_index_bulk
    emails = get_user_castle_emails(clean_uid)
    if not emails:
        return {"ok": False, "msg": "لا توجد قلاع لهذا المستخدم"}
    set_castles_proxy_index_bulk(emails, -1)
    remove_user_proxy_bindings(clean_uid, emails)
    return {"ok": True, "moved": len(emails), "emails": emails}


async def test_single_proxy(proxy_url: str) -> Dict[str, Any]:
    """فحص نفق SOCKS5 لعنوان معين باتجاه سيرفر انتقام السلاطين وحساب الـ Ping."""
    if not proxy_url:
        return {"ok": False, "msg": "عنوان البروكسي فارغ"}

    dest_host, dest_port = ("170.33.13.16", 10000)
    try:
        from core.game_client import LOGIN_SERVER
        dest_host, dest_port = LOGIN_SERVER
    except Exception:
        pass

    t0 = time.time()
    try:
        from python_socks.async_.asyncio import Proxy
        proxy = Proxy.from_url(proxy_url)
        sock = await asyncio.wait_for(
            proxy.connect(dest_host=dest_host, dest_port=dest_port),
            timeout=8
        )
        sock.close()
        ping_ms = int((time.time() - t0) * 1000)
        return {"ok": True, "ping": ping_ms, "msg": "متصل ومؤمن بنجاح"}
    except Exception as e:
        return {"ok": False, "msg": str(e)}


def reload_proxies() -> int:
    """إعادة جلب وتحديث قائمة البروكسيات السكنية من Webshare API."""
    with _manager_lock:
        _ensure_loaded(force=True)
        _sync_active_proxies_legacy()
        active = get_active_proxies()
        return len(active)


def _merge_pool_preserving_indices(
    old_proxies: List[Dict[str, Any]],
    fetched_proxies: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    دمج قائمة البروكسيات القادمة من Webshare مع القائمة المحلية دون تغيير فهارس الـ IPs المستمرة:
      - كل IP قديم ما زال موجوداً في Webshare يحتفظ بنفس فهرسه بالضبط مع تحديث بياناته (المنفذ/بيانات الدخول/الدولة).
      - الـ IPs الجديدة تُسكَّن في الخانات التي أفرغتها الـ IPs المحذوفة أولاً، ثم تُلحق بنهاية القائمة.
      - عند تقلّص حجم الباقة وبقاء خانات فارغة، تُضغط القائمة بأقل حركة ممكنة من الذيل مع تسجيل index_remaps
        لتحديث proxy_index للقلع المستمرة في SQLite دون تغيير IP أي قلعة.
    """
    fetched_by_ip: Dict[str, Dict[str, Any]] = {}
    fetched_order: List[str] = []
    for item in fetched_proxies:
        if not isinstance(item, dict):
            continue
        ip = _proxy_ip(item)
        if not ip or not _format_proxy_url(item):
            continue
        if ip not in fetched_by_ip:
            fetched_by_ip[ip] = item
            fetched_order.append(ip)

    slots: List[Optional[Dict[str, Any]]] = [None] * len(old_proxies)
    slot_origin: List[Optional[int]] = [None] * len(old_proxies)
    kept_ips: List[str] = []
    seen_old_ips: set = set()
    removed_entries: List[tuple] = []
    freed_indices: List[int] = []

    for old_idx, old_item in enumerate(old_proxies):
        old_ip = _proxy_ip(old_item) if isinstance(old_item, dict) else ""
        if old_ip and old_ip in fetched_by_ip and old_ip not in seen_old_ips:
            slots[old_idx] = fetched_by_ip[old_ip]
            slot_origin[old_idx] = old_idx
            seen_old_ips.add(old_ip)
            kept_ips.append(old_ip)
        else:
            freed_indices.append(old_idx)
            if old_ip:
                removed_entries.append((old_idx, old_ip))

    added_ips: List[str] = [ip for ip in fetched_order if ip not in seen_old_ips]

    remaining_added = list(added_ips)
    for free_idx in freed_indices:
        if remaining_added:
            new_ip = remaining_added.pop(0)
            slots[free_idx] = fetched_by_ip[new_ip]
            slot_origin[free_idx] = None

    for new_ip in remaining_added:
        slots.append(fetched_by_ip[new_ip])
        slot_origin.append(None)

    # ضغط أي فراغات متبقية عند تقلص الباقة (بحركة دنيا من نهاية القائمة فقط)
    index_remaps: Dict[int, int] = {}
    while slots and slots[-1] is None:
        slots.pop()
        slot_origin.pop()

    i = 0
    while i < len(slots):
        if slots[i] is None:
            tail_item = slots.pop()
            tail_orig = slot_origin.pop()
            slots[i] = tail_item
            slot_origin[i] = tail_orig
            if tail_orig is not None:
                index_remaps[tail_orig] = i
            while slots and slots[-1] is None:
                slots.pop()
                slot_origin.pop()
        i += 1

    merged: List[Dict[str, Any]] = [item for item in slots if item is not None]
    return {
        "merged": merged,
        "kept_ips": kept_ips,
        "added_ips": added_ips,
        "removed_entries": removed_entries,
        "index_remaps": index_remaps,
    }


def sync_proxies_from_webshare(hold_new_as_drained: bool = True) -> Dict[str, Any]:
    """
    مزامنة آمنة ومرنة لقائمة البروكسيات من Webshare API للحساب المعتمد حالياً:
      1. جلب البروكسيات خارج _manager_lock (عدم تعطيل القلاع الشغالة أثناء اتصال API).
      2. دمج يحفظ فهارس كل الـ IPs المستمرة بنسبة 100% (صفر قفزات IP للقلاع المستقرة).
      3. عند hold_new_as_drained=True: وضع البروكسيات المكتشفة الجديدة في وضع الإخلاء/الانتظار تلقائياً
         حتى يفحصها المشرف ويعيد تفعيلها يدوياً (مع حماية تلقائية ضد بقاء 0 بروكسي نشط).
      4. معالجة كافة الحالات الحدية: استبدال بروكسيات مُخلاة، زيادة الباقة، تقلص الباقة مع إعادة
         توجيه الفهارس في SQLite، ترحيل أي قلاع يتيمة كانت على IP حي حُذف من Webshare، وتحديث
         روابط المصادقة/المنافذ في الارتباطات عند تغيّرها لنفس الـ IP.
    """
    global _residential_proxies, _free_proxies, _pools_loaded

    with _manager_lock:
        _ensure_loaded(force=False)
        acc_data = _load_webshare_accounts_locked()
        active_acc_id = str(acc_data.get("active_id", "") or "")
        api_key = _get_active_webshare_api_key_locked()

    if not api_key:
        return {"ok": False, "msg": "لا يوجد مفتاح Webshare API فعّال"}

    # جلب من Webshare خارج القفل لحماية زمن استجابة البوتات الحية
    pools = _fetch_account_pools(api_key=api_key, strict=True)
    if pools is None:
        return {
            "ok": False,
            "msg": "تعذر الاتصال بـ Webshare API لجلب البروكسيات. لم يتم تعديل القائمة الحالية.",
        }

    with _manager_lock:
        current_acc_id = str(_load_webshare_accounts_locked().get("active_id", "") or "")
        if current_acc_id != active_acc_id:
            return {
                "ok": False,
                "msg": "تم تغيير حساب Webshare النشط أثناء المزامنة — أعد المحاولة.",
            }

        _ensure_loaded(force=False)
        _load_bindings()

        mode = get_network_mode()
        active_pool_name = "free" if mode == "free" else "residential"

        old_res = list(_residential_proxies)
        old_free = list(_free_proxies)
        fetched_res = list(pools.get("residential", []) or [])
        fetched_free = list(pools.get("free", []) or [])

        old_active = old_free if active_pool_name == "free" else old_res
        fetched_active = fetched_free if active_pool_name == "free" else fetched_res

        if old_active and not fetched_active:
            return {
                "ok": False,
                "msg": "لم يُرجع Webshare أي بروكسيات صالحة للباقة النشطة — تم الإبقاء على القائمة الحالية حمايةً للقلاع.",
            }
        if (old_res or old_free) and not fetched_res and not fetched_free:
            return {
                "ok": False,
                "msg": "لم يُرجع Webshare أي بروكسيات نشطة — تم الإبقاء على القائمة الحالية.",
            }

        res_merge = _merge_pool_preserving_indices(old_res, fetched_res)
        free_merge = _merge_pool_preserving_indices(old_free, fetched_free)
        active_merge = free_merge if active_pool_name == "free" else res_merge

        merged_res = res_merge["merged"]
        merged_free = free_merge["merged"]
        merged_active = active_merge["merged"]
        old_total = len(old_active)
        new_total = len(merged_active)

        # ── 1. حساب حالة البروكسيات المُخلاة (تنظيف الميتة + قفل الجديدة اختيارياً مع حماية 0-نشط) ──
        old_drained = _get_drained_ips_locked()
        all_merged_ips = (
            {_proxy_ip(p) for p in merged_res if _proxy_ip(p)}
            | {_proxy_ip(p) for p in merged_free if _proxy_ip(p)}
        )
        new_drained: set = set(old_drained & all_merged_ips)
        stale_drained_removed = sorted(old_drained - all_merged_ips)

        held_by_pool: Dict[str, bool] = {"residential": False, "free": False}
        guard_by_pool: Dict[str, bool] = {"residential": False, "free": False}

        for p_name, p_merged, p_added in (
            ("residential", merged_res, res_merge["added_ips"]),
            ("free", merged_free, free_merge["added_ips"]),
        ):
            p_added_set = set(p_added)
            if hold_new_as_drained and p_added_set:
                surviving_active_in_pool = [
                    _proxy_ip(p)
                    for p in p_merged
                    if _proxy_ip(p)
                    and _proxy_ip(p) not in new_drained
                    and _proxy_ip(p) not in p_added_set
                ]
                if surviving_active_in_pool:
                    new_drained.update(p_added_set)
                    held_by_pool[p_name] = True
                else:
                    # حماية ضد بقاء 0 بروكسي نشط في الباقة (تجنب توقف البوتات بسبب Anti-Leak)
                    guard_by_pool[p_name] = True

        # حفظ drained_proxy_ips قبل تعديل أي قلاع أو كاش لضمان الاتساق
        if new_drained != old_drained:
            if not _save_drained_ips_locked(new_drained):
                return {"ok": False, "msg": "فشل حفظ حالة البروكسيات المُخلاة في قاعدة البيانات"}

        # ── 2. لقطة ارتباطات SQLite للباقة النشطة قبل أي تعديل لمنع تصادم الفهارس ──
        removed_old_indices = {old_idx for old_idx, _ip in active_merge["removed_entries"]}
        index_remaps: Dict[int, int] = active_merge["index_remaps"]
        orphaned_castles: List[Dict[str, Any]] = []
        surviving_emails_by_new_idx: Dict[int, List[str]] = {}
        remapped_castles_count = 0

        if old_total > 0 and (removed_old_indices or index_remaps or new_total != old_total):
            from core.database import get_castles_by_proxy_index

            seen_orphan_emails: set = set()
            for old_idx in range(old_total):
                rows = get_castles_by_proxy_index(old_idx, old_total)
                if not rows:
                    continue
                if old_idx in removed_old_indices:
                    for c in rows:
                        em = (c.get("email") or "").strip().lower()
                        if em and em not in seen_orphan_emails:
                            seen_orphan_emails.add(em)
                            orphaned_castles.append({
                                "email": em,
                                "user_id": (c.get("user_id") or "").strip(),
                                "kingdom_id": (c.get("kingdom_id") or "").strip(),
                                "castle_level": c.get("castle_level"),
                            })
                else:
                    new_idx = index_remaps.get(old_idx, old_idx)
                    if new_idx != old_idx or new_total != old_total:
                        ems = [
                            (c.get("email") or "").strip().lower()
                            for c in rows
                            if (c.get("email") or "").strip()
                        ]
                        if ems:
                            surviving_emails_by_new_idx.setdefault(new_idx, []).extend(ems)
                            if new_idx != old_idx:
                                remapped_castles_count += len(ems)

        # تطبيق إعادة توجيه/تطبيع فهارس القلاع المستمرة (تحتفظ بنفس IP بالضبط)
        if surviving_emails_by_new_idx:
            from core.database import set_castles_proxy_index_bulk
            for new_idx, em_list in surviving_emails_by_new_idx.items():
                set_castles_proxy_index_bulk(em_list, new_idx)

        # ── 3. ترحيل أي قلاع يتيمة كانت مرتبطة ببروكسي حُذف من Webshare ──
        migrated_urls_by_email: Dict[str, str] = {}
        orphaned_migrated_emails: List[str] = []
        orphaned_unbound_count = 0

        if orphaned_castles:
            from core.database import set_castles_proxy_index_bulk

            orphan_emails = [c["email"] for c in orphaned_castles]
            set_castles_proxy_index_bulk(orphan_emails, -1)

            active_candidates = [
                i for i in range(new_total)
                if _format_proxy_url(merged_active[i]) and _proxy_ip(merged_active[i]) not in new_drained
            ]
            if active_candidates:
                dist, _by_em = _build_dist_state_locked(merged_active, exclude_emails=set(orphan_emails))
                by_dst: Dict[int, List[str]] = {}

                for c in _sort_castles_weak_first(orphaned_castles):
                    em = c["email"]
                    uid = c["user_id"]
                    k_id = c.get("kingdom_id") or ""
                    is_weak = _is_weak_castle(c.get("castle_level"))

                    dst = dist.pick_best(active_candidates, uid, k_id, is_weak)
                    dist.add(dst, uid, k_id, is_weak)
                    by_dst.setdefault(dst, []).append(em)
                    migrated_urls_by_email[em] = _format_proxy_url(merged_active[dst]) or ""
                    orphaned_migrated_emails.append(em)

                for dst_idx, em_list in by_dst.items():
                    set_castles_proxy_index_bulk(em_list, dst_idx)
            else:
                orphaned_unbound_count = len(orphan_emails)

        # ── 4. تحديث وتنظيف ملف الارتباطات (JSON) لكلا الباقتين ──
        bindings_dirty = False
        for p_name, p_merged in (("residential", merged_res), ("free", merged_free)):
            ip_to_new_url = {
                _proxy_ip(p): _format_proxy_url(p)
                for p in p_merged
                if _proxy_ip(p) and _format_proxy_url(p)
            }
            c_b = _castle_bindings.setdefault(p_name, {})
            u_b = _user_bindings.setdefault(p_name, {})

            for em_k in list(c_b.keys()):
                ip_val = _url_ip(c_b[em_k])
                if ip_val in ip_to_new_url:
                    if c_b[em_k] != ip_to_new_url[ip_val]:
                        c_b[em_k] = ip_to_new_url[ip_val]
                        bindings_dirty = True
                else:
                    del c_b[em_k]
                    bindings_dirty = True

            for uid_k in list(u_b.keys()):
                ip_val = _url_ip(u_b[uid_k])
                if ip_val in ip_to_new_url:
                    if u_b[uid_k] != ip_to_new_url[ip_val]:
                        u_b[uid_k] = ip_to_new_url[ip_val]
                        bindings_dirty = True
                else:
                    del u_b[uid_k]
                    bindings_dirty = True

        if migrated_urls_by_email:
            c_b_active = _castle_bindings.setdefault(active_pool_name, {})
            for em, new_url in migrated_urls_by_email.items():
                if new_url:
                    c_b_active[em] = new_url
            bindings_dirty = True

        if bindings_dirty:
            _save_bindings()

        # ── 5. اعتماد القوائم المدموجة في الذاكرة والقرص ──
        _residential_proxies = merged_res
        _free_proxies = merged_free
        _pools_loaded = True
        _save_pool("residential", _residential_proxies)
        _save_pool("free", _free_proxies)
        _sync_active_proxies_legacy()

        added_ips = list(active_merge["added_ips"])
        removed_ips = [ip for _idx, ip in active_merge["removed_entries"]]
        kept_count = len(active_merge["kept_ips"])
        other_pool_name = "residential" if active_pool_name == "free" else "free"
        other_merge = res_merge if other_pool_name == "residential" else free_merge

        drained_in_active = sum(1 for p in merged_active if _proxy_ip(p) in new_drained)
        active_in_pool = len(merged_active) - drained_in_active
        held_effective = bool(held_by_pool[active_pool_name])
        guard_triggered = bool(guard_by_pool[active_pool_name])

        log.info(
            f"[ProxyMgr] 🔄 [مزامنة Webshare] الباقة={active_pool_name} | "
            f"الإجمالي={new_total} (نشط={active_in_pool}، مُخلى/بانتظار التفعيل={drained_in_active}) | "
            f"مستمرة={kept_count} | جديدة=+{len(added_ips)} {added_ips} | محذوفة=-{len(removed_ips)} | "
            f"قفل_الجديدة={held_effective} | حارس_0_نشط={guard_triggered} | "
            f"ترحيل_يتيمة={len(orphaned_migrated_emails)} | إعادة_فهرسة={remapped_castles_count}"
        )

        return {
            "ok": True,
            "network_mode": mode,
            "active_pool": active_pool_name,
            "total_proxies": new_total,
            "active_proxies_count": active_in_pool,
            "drained_count": drained_in_active,
            "residential_count": len(_residential_proxies),
            "free_count": len(_free_proxies),
            "kept_count": kept_count,
            "added_ips": added_ips,
            "removed_ips": removed_ips,
            "other_pool_added_count": len(other_merge["added_ips"]),
            "other_pool_removed_count": len(other_merge["removed_entries"]),
            "stale_drained_removed": stale_drained_removed,
            "held_new_as_drained": held_effective,
            "active_pool_guard_triggered": guard_triggered,
            "orphaned_migrated": len(orphaned_migrated_emails),
            "orphaned_unbound": orphaned_unbound_count,
            "remapped_castles": remapped_castles_count,
            "emails": orphaned_migrated_emails,
        }


def rebalance_proxies(
    scope: str = "stopped",
    dry_run: bool = True,
    running_emails: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """
    إعادة توزيع جراحية بأقل تحركات ممكنة لفصل تداخلات الممالك ونطاق /24 والقلاع الضعيفة (<= Lv.30) والمستخدمين:
      - scope='stopped': يحرّك القلاع الموقوفة المتصادمة فقط (0 قفزات للشغالة — الافتراضي).
      - scope='weak_conflicts': يحرّك القلاع الضعيفة المتصادمة فقط (مع أولوية الموقوفة قبل الشغالة).
      - scope='all': يحرّك جميع القلاع المتصادمة (مع أولوية الموقوفة قبل الشغالة).
      - dry_run=True: معاينة كاملة قبل/بعد بدون أي تعديل على SQLite أو الارتباطات.
    """
    clean_scope = str(scope or "stopped").strip().lower()
    if clean_scope not in ("stopped", "weak_conflicts", "all"):
        clean_scope = "stopped"
    running_set = {(e or "").strip().lower() for e in (running_emails or []) if e}

    with _manager_lock:
        _ensure_loaded()
        _load_bindings()
        mode = get_network_mode()
        pool_key = "free" if mode == "free" else "residential"
        active = get_active_proxies()
        total = len(active)
        if total < 2:
            return {"ok": False, "msg": "يلزم وجود بروكسيين نشطين على الأقل لإجراء إعادة التوزيع الذكي"}

        drained_ips = _get_drained_ips_locked()
        active_candidates = [
            i for i in range(total)
            if _format_proxy_url(active[i]) and _proxy_ip(active[i]) not in drained_ips
        ]
        if len(active_candidates) < 2:
            return {"ok": False, "msg": "يلزم وجود بروكسيين نشطين غير مُخليين على الأقل لإعادة التوزيع"}
        active_cand_set = set(active_candidates)

        from core.database import get_all_castles_proxy_profile, set_castles_proxy_index_bulk
        profiles = [
            p for p in get_all_castles_proxy_profile()
            if p.get("proxy_index") is not None and int(p["proxy_index"]) >= 0
        ]
        dist = _ProxyDistributionState.from_profiles(active, profiles)
        before_metrics = dist.conflict_metrics()

        orig_idx_map: Dict[str, int] = {}
        cur_idx_map: Dict[str, int] = {}
        prof_map: Dict[str, Dict[str, Any]] = {}
        for p in profiles:
            em = p["email"]
            idx = int(p["proxy_index"]) % total
            orig_idx_map[em] = idx
            cur_idx_map[em] = idx
            prof_map[em] = p

        for _pass in range(2):
            moved_in_pass = 0
            candidates_to_check: List[Tuple[tuple, str]] = []
            for em, p in prof_map.items():
                is_run = em in running_set
                is_weak = _is_weak_castle(p.get("castle_level"))
                if clean_scope == "stopped" and is_run:
                    continue
                if clean_scope == "weak_conflicts" and not is_weak:
                    continue
                cur_i = cur_idx_map[em]
                uid = (p.get("user_id") or "").strip()
                k_id = (p.get("kingdom_id") or "").strip()
                sub = dist._sub(cur_i)
                cur_kw = max(0, dist.kingdom_weak[k_id][cur_i] - (1 if (k_id and is_weak) else 0)) if k_id else 0
                cur_skw = max(0, dist.subnet_kingdom_weak[k_id][sub] - (1 if (k_id and sub and is_weak) else 0)) if (k_id and sub) else 0
                cur_ka = max(0, dist.kingdom_all[k_id][cur_i] - (1 if k_id else 0)) if k_id else 0
                cur_u = max(0, dist.user_counts[uid][cur_i] - 1) if uid else 0
                if cur_i in active_cand_set and cur_kw == 0 and cur_skw == 0 and cur_ka == 0 and cur_u == 0:
                    continue
                sort_key = (
                    0 if cur_i not in active_cand_set else 1,
                    0 if is_weak else 1,
                    0 if not is_run else 1,
                    -cur_kw,
                    -cur_skw,
                    -cur_ka,
                    -cur_u,
                    p.get("castle_level") if isinstance(p.get("castle_level"), int) else 0,
                    em,
                )
                candidates_to_check.append((sort_key, em))

            candidates_to_check.sort(key=lambda x: x[0])

            for _sk, em in candidates_to_check:
                p = prof_map[em]
                cur_i = cur_idx_map[em]
                uid = (p.get("user_id") or "").strip()
                k_id = (p.get("kingdom_id") or "").strip()
                is_weak = _is_weak_castle(p.get("castle_level"))

                dist.remove(cur_i, uid, k_id, is_weak)
                if cur_i in active_cand_set:
                    cur_score = dist.score(cur_i, uid, k_id, is_weak)
                else:
                    cur_score = (999999, 999999, 999999, 999999, 999999, 999999, 999999, 999999)

                best_i = dist.pick_best(active_candidates, uid, k_id, is_weak)
                best_score = dist.score(best_i, uid, k_id, is_weak)

                # شرط الحركة الجراحي: لا تتحرك القلعة إلا إذا قلّل التصادم (IP + /24 + مملكة + مستخدم) بشكل صارم
                should_move = (best_i != cur_i) and (
                    cur_i not in active_cand_set or best_score[:6] < cur_score[:6]
                )
                if should_move:
                    cur_idx_map[em] = best_i
                    dist.add(best_i, uid, k_id, is_weak)
                    moved_in_pass += 1
                else:
                    dist.add(cur_i, uid, k_id, is_weak)

            if moved_in_pass == 0:
                break

        after_metrics = dist.conflict_metrics()
        net_moves: List[Dict[str, Any]] = []
        moved_emails: List[str] = []
        by_dst: Dict[int, List[str]] = {}
        running_affected = 0

        for em, orig_i in orig_idx_map.items():
            final_i = cur_idx_map[em]
            if final_i == orig_i:
                continue
            p = prof_map[em]
            is_run = em in running_set
            if is_run:
                running_affected += 1
            moved_emails.append(em)
            by_dst.setdefault(final_i, []).append(em)
            net_moves.append({
                "email": em,
                "kingdom_id": (p.get("kingdom_id") or "").strip(),
                "castle_level": p.get("castle_level"),
                "is_weak": _is_weak_castle(p.get("castle_level")),
                "is_running": is_run,
                "from_index": orig_i,
                "to_index": final_i,
                "from_ip": _proxy_ip(active[orig_i]),
                "to_ip": _proxy_ip(active[final_i]),
            })

        net_moves.sort(key=lambda m: (0 if m["is_weak"] else 1, 0 if not m["is_running"] else 1, m["kingdom_id"], m["email"]))

        if not dry_run and by_dst:
            c_b = _castle_bindings.setdefault(pool_key, {})
            for dst_idx, em_list in by_dst.items():
                set_castles_proxy_index_bulk(em_list, dst_idx)
                dst_url = _format_proxy_url(active[dst_idx]) or ""
                if dst_url:
                    for em in em_list:
                        c_b[em] = dst_url
            _save_bindings()
            log.info(
                f"[ProxyMgr] ✨ [إعادة توزيع ذكي] النطاق={clean_scope} | تحريك={len(moved_emails)} قلعة (شغالة={running_affected}) | "
                f"ضعيفة/مملكة: {before_metrics['weak_kingdom_conflicts']}→{after_metrics['weak_kingdom_conflicts']} | "
                f"/24: {before_metrics['subnet24_weak_conflicts']}→{after_metrics['subnet24_weak_conflicts']} | "
                f"مملكة: {before_metrics['kingdom_conflicts']}→{after_metrics['kingdom_conflicts']}."
            )

        return {
            "ok": True,
            "scope": clean_scope,
            "dry_run": bool(dry_run),
            "moved": len(moved_emails),
            "running_count": running_affected,
            "before": before_metrics,
            "after": after_metrics,
            "moves": net_moves[:40],
            "total_moves_previewed": len(net_moves),
            "emails": moved_emails,
        }


def proxy_status() -> Dict[str, Any]:
    """تقرير شامل يُظهر تفاصيل الـ IPs والقلاع وشارات التداخل ونطاق /24 لعرضها في صفحة AdminProxies."""
    with _manager_lock:
        _ensure_loaded()
        _load_bindings()
        _sync_active_proxies_legacy()

        mode = get_network_mode()
        pool_key = "free" if mode == "free" else "residential"
        active_proxies = get_active_proxies()
        total_p = len(active_proxies)
        c_bindings = _castle_bindings.get(pool_key, {})
        u_bindings = _user_bindings.get(pool_key, {})

        db_castle_map: Dict[int, List[str]] = {}
        db_user_map: Dict[int, List[str]] = {}
        weak_overlaps_map: Dict[int, List[Dict[str, Any]]] = {}
        weak_conflicts_total = 0
        try:
            from core.database import get_all_castle_proxy_assignments
            db_castle_map, db_user_map = get_all_castle_proxy_assignments(total_p)
            dist_state, _by_em = _build_dist_state_locked(active_proxies)
            weak_overlaps_map = dist_state.weak_kingdom_overlaps_by_index()
            weak_conflicts_total = dist_state.conflict_metrics().get("weak_kingdom_conflicts", 0)
        except Exception:
            pass

        # كشف البروكسيات المتشاركة في نفس نطاق /24
        subnet_ips_map: Dict[str, List[str]] = defaultdict(list)
        for p in active_proxies:
            h = _proxy_ip(p)
            s24 = _ip_subnet24(h)
            if h and s24 and h not in subnet_ips_map[s24]:
                subnet_ips_map[s24].append(h)

        proxies_list = []
        drained_ips = _get_drained_ips_locked()
        all_bound_users = set(u_bindings.keys())
        shared_subnet_proxies_count = 0
        for idx, p in enumerate(active_proxies):
            url = _format_proxy_url(p)
            if url:
                host = _proxy_ip(p)
                port = p.get("socks5_port") or p.get("port")
                assigned = [em for em, u in c_bindings.items() if u == url]
                for db_em in db_castle_map.get(idx, []):
                    if db_em not in assigned:
                        assigned.append(db_em)

                users = [uid for uid, u in u_bindings.items() if u == url]
                for db_uid in db_user_map.get(idx, []):
                    if db_uid not in users:
                        users.append(db_uid)
                    all_bound_users.add(db_uid)

                s24 = _ip_subnet24(host)
                peers = [ip for ip in subnet_ips_map.get(s24, []) if ip != host] if s24 else []
                if peers:
                    shared_subnet_proxies_count += 1

                proxies_list.append({
                    "index": idx,
                    "ip": host,
                    "port": port,
                    "country": p.get("country_code", "??"),
                    "city": p.get("city_name", ""),
                    "asn": p.get("asn_name", ""),
                    "type": pool_key,
                    "is_drained": host in drained_ips,
                    "assigned_castles": assigned,
                    "assigned_users": users,
                    "weak_kingdom_overlaps": weak_overlaps_map.get(idx, []),
                    "shared_subnet24": bool(peers),
                    "subnet24_peers": peers,
                    "full_url": url
                })

        all_bound_castles = set(c_bindings.keys())
        for ems in db_castle_map.values():
            all_bound_castles.update(ems)

        drained_in_pool = sum(1 for item in proxies_list if item["is_drained"])
        active_in_pool = len(proxies_list) - drained_in_pool

        return {
            "enabled": is_proxy_enabled(),
            "network_mode": mode,
            "server_ip": get_server_public_ip(),
            "total_proxies": len(active_proxies),
            "active_proxies_count": active_in_pool,
            "drained_count": drained_in_pool,
            "drained_ips": sorted(drained_ips),
            "residential_count": len(_residential_proxies),
            "free_count": len(_free_proxies),
            "weak_kingdom_conflicts_total": int(weak_conflicts_total),
            "shared_subnet24_count": int(shared_subnet_proxies_count),
            "active_pool_name": "سكنية مدفوعة (Static Residential)" if mode == "residential" else ("مجانية (Free Datacenter)" if mode == "free" else "IP السيرفر المباشر"),
            "total_bound_castles": len(all_bound_castles),
            "total_bound_users": len(all_bound_users),
            "proxies_list": proxies_list
        }



# ══════════════════════════════════════════════════════════════════════════════
# إدارة حسابات Webshare المتعددة (إضافة / حذف / اعتماد حساب وفك الربط السابق)
# ══════════════════════════════════════════════════════════════════════════════

_WEBSHARE_ACCOUNTS_FILE = os.path.join(_DIR, "webshare_accounts.json")


def _mask_api_key(key: str) -> str:
    k = (key or "").strip()
    if len(k) <= 8:
        return "****"
    return f"{k[:4]}••••{k[-4:]}"


def _load_webshare_accounts_locked() -> Dict[str, Any]:
    data: Dict[str, Any] = {"active_id": "default", "accounts": []}
    if os.path.exists(_WEBSHARE_ACCOUNTS_FILE):
        try:
            with open(_WEBSHARE_ACCOUNTS_FILE, "r", encoding="utf-8") as f:
                raw = json.load(f)
                if isinstance(raw, dict) and isinstance(raw.get("accounts"), list):
                    data = raw
        except Exception as e:
            log.warning(f"[ProxyMgr] فشل قراءة ملف حسابات Webshare: {e}")

    if not data.get("accounts") and WEBSHARE_API_KEY:
        data = {
            "active_id": "default",
            "accounts": [{
                "id": "default",
                "name": "الحساب الافتراضي",
                "api_key": WEBSHARE_API_KEY,
                "created_at": time.time(),
            }],
        }
        _save_webshare_accounts_locked(data)
    return data


def _save_webshare_accounts_locked(data: Dict[str, Any]) -> None:
    try:
        with open(_WEBSHARE_ACCOUNTS_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        log.warning(f"[ProxyMgr] فشل حفظ ملف حسابات Webshare: {e}")


def _get_active_webshare_api_key_locked() -> str:
    data = _load_webshare_accounts_locked()
    active_id = data.get("active_id")
    for acc in data.get("accounts", []):
        if acc.get("id") == active_id and acc.get("api_key"):
            return str(acc["api_key"]).strip()
    return WEBSHARE_API_KEY


def list_webshare_accounts() -> Dict[str, Any]:
    """استرجاع قائمة حسابات Webshare المحفوظة مع إخفاء جزء من الـ API Key."""
    with _manager_lock:
        data = _load_webshare_accounts_locked()
        active_id = data.get("active_id", "")
        items = []
        for acc in data.get("accounts", []):
            items.append({
                "id": acc.get("id", ""),
                "name": acc.get("name", ""),
                "key_preview": _mask_api_key(acc.get("api_key", "")),
                "is_active": acc.get("id") == active_id,
                "created_at": acc.get("created_at", 0),
            })
        return {"ok": True, "active_id": active_id, "accounts": items}


def add_webshare_account(name: str, api_key: str) -> Dict[str, Any]:
    """إضافة حساب Webshare جديد (اسم + API Key) بدون تفعيله تلقائياً."""
    clean_name = (name or "").strip()
    clean_key = (api_key or "").strip()
    if not clean_name:
        return {"ok": False, "msg": "اسم الحساب مطلوب"}
    if len(clean_key) < 10:
        return {"ok": False, "msg": "مفتاح API Key غير صالح أو قصير جداً"}

    with _manager_lock:
        data = _load_webshare_accounts_locked()
        accounts = data.setdefault("accounts", [])
        for acc in accounts:
            if (acc.get("api_key") or "").strip() == clean_key:
                return {"ok": False, "msg": "هذا المفتاح (API Key) مضاف مسبقاً"}
        new_id = f"ws_{int(time.time() * 1000)}"
        entry = {
            "id": new_id,
            "name": clean_name,
            "api_key": clean_key,
            "created_at": time.time(),
        }
        accounts.append(entry)
        _save_webshare_accounts_locked(data)
        return {
            "ok": True,
            "account": {
                "id": new_id,
                "name": clean_name,
                "key_preview": _mask_api_key(clean_key),
                "is_active": False,
                "created_at": entry["created_at"],
            },
        }


def delete_webshare_account(account_id: str) -> Dict[str, Any]:
    """حذف حساب Webshare غير نشط."""
    clean_id = (account_id or "").strip()
    if not clean_id:
        return {"ok": False, "msg": "معرّف الحساب مطلوب"}
    with _manager_lock:
        data = _load_webshare_accounts_locked()
        if data.get("active_id") == clean_id:
            return {"ok": False, "msg": "لا يمكن حذف الحساب المعتمد حالياً — اعتمد حساباً آخر أولاً"}
        accounts = data.get("accounts", [])
        new_accounts = [a for a in accounts if a.get("id") != clean_id]
        if len(new_accounts) == len(accounts):
            return {"ok": False, "msg": "الحساب غير موجود"}
        data["accounts"] = new_accounts
        _save_webshare_accounts_locked(data)
        return {"ok": True, "deleted_id": clean_id}


def activate_webshare_account(account_id: str) -> Dict[str, Any]:
    """
    اعتماد حساب Webshare محدد:
    1. جلب خطط الحساب وتصنيف الباقات (سكنية مدفوعة vs مجانية) قبل لمس أي ارتباطات حالية.
    2. حفظ كل باقة في ملفها المعزول وتحديث الحساب المعتمد.
    3. فك ربط جميع القلاع من الحساب السابق (SQLite + JSON) لتربط نفسها تلقائياً بالبروكسيات الجديدة في الدورة القادمة.
    """
    global _residential_proxies, _free_proxies
    clean_id = (account_id or "").strip()
    if not clean_id:
        return {"ok": False, "msg": "معرّف الحساب مطلوب"}

    with _manager_lock:
        data = _load_webshare_accounts_locked()
        target = next((a for a in data.get("accounts", []) if a.get("id") == clean_id), None)
        if not target:
            return {"ok": False, "msg": "الحساب غير موجود"}
        api_key = (target.get("api_key") or "").strip()
        if not api_key:
            return {"ok": False, "msg": "مفتاح API Key فارغ لهذا الحساب"}

        # 1. جلب خطط الحساب وتصنيف السكنية والمجانية قبل لمس أي ارتباطات حالية
        pools = _fetch_account_pools(api_key=api_key)
        if pools is None:
            return {
                "ok": False,
                "msg": "فشل الاتصال بـ Webshare بهذا المفتاح (تأكد من صحة API Key). لم يتم تعديل الحساب الحالي.",
            }

        res_proxies = pools.get("residential", [])
        free_proxies = pools.get("free", [])
        if not res_proxies and not free_proxies:
            return {
                "ok": False,
                "msg": "لم يتم العثور على أي بروكسيات نشطة في هذا الحساب. لم يتم تعديل الحساب الحالي.",
            }

        # 2. حفظ كل باقة في ملفها المعزول وتحديث الحساب المعتمد
        _residential_proxies = res_proxies
        _free_proxies = free_proxies
        _save_pool("residential", res_proxies)
        _save_pool("free", free_proxies)
        data["active_id"] = clean_id
        _save_webshare_accounts_locked(data)

        # 3. فك ربط جميع القلاع من الحساب السابق لتربط نفسها تلقائياً بالبروكسيات الجديدة في الدورة القادمة
        unbound_count = 0
        try:
            from core.database import reset_all_castle_proxy_indexes
            unbound_count = reset_all_castle_proxy_indexes()
        except Exception as e:
            log.warning(f"[ProxyMgr] تعذر تصفير proxy_index في SQLite: {e}")

        _load_bindings()
        _castle_bindings["residential"] = {}
        _user_bindings["residential"] = {}
        _castle_bindings["free"] = {}
        _user_bindings["free"] = {}
        _save_bindings()
        _sync_active_proxies_legacy()

        log.info(
            f"[ProxyMgr] 🔄 تم اعتماد حساب Webshare '{target.get('name')}' "
            f"(السكنية: {len(res_proxies)} | المجانية: {len(free_proxies)}) وفك ربط {unbound_count} قلعة."
        )
        return {
            "ok": True,
            "account_id": clean_id,
            "account_name": target.get("name", ""),
            "proxies_count": len(res_proxies),
            "free_proxies_count": len(free_proxies),
            "unbound_castles": unbound_count,
            "msg": f"تم اعتماد '{target.get('name')}' — السكنية: {len(res_proxies)} | المجانية: {len(free_proxies)} | تم فك ربط {unbound_count} قلعة.",
        }