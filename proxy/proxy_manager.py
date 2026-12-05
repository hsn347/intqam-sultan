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
import json
import logging
import os
import socket
import threading
import time
import urllib.request
from typing import Any, Dict, List, Optional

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


def _fetch_from_api(api_key: Optional[str] = None, plan_id: Optional[int] = None) -> List[Dict[str, Any]]:
    """جلب قائمة البروكسيات من Webshare API لباقة محددة (plan_id)."""
    effective_key = (api_key or "").strip() or _get_active_webshare_api_key_locked()
    if not effective_key:
        log.warning("[ProxyMgr] لم يتم تعيين مفتاح Webshare API!")
        return []

    url = f"{WEBSHARE_API_URL}&plan_id={plan_id}" if plan_id else WEBSHARE_API_URL
    try:
        req = urllib.request.Request(
            url,
            headers={
                "Authorization": f"Token {effective_key}",
                "User-Agent": "IntqamSultan-ProxyManager/1.0"
            }
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            results = data.get("results", [])
            log.info(f"[ProxyMgr] ✓ تم جلب {len(results)} بروكسي من Webshare API (plan_id={plan_id})")
            return results
    except Exception as e:
        log.warning(f"[ProxyMgr] فشل الاتصال بـ Webshare API (plan_id={plan_id}): {e}")
        return []


def _fetch_account_pools(api_key: str) -> Optional[Dict[str, List[Dict[str, Any]]]]:
    """
    جلب وتصنيف باقات حساب Webshare النشطة بدقة إلى سكنية مدفوعة (residential) ومجانية (free)
    عبر نقطة نهاية الخطط الرسمية /api/v2/subscription/plan/ لمنع خلط المجانية بالسكنية.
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
        fetched = _fetch_from_api(api_key=clean_key, plan_id=int(pid))
        if ptype != "free" and psub in ("isp", "residential", "datacenter_and_isp"):
            res_proxies.extend(fetched)
        else:
            free_proxies.extend(fetched)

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

        # ── 3. تخصيص جديد ذكي (Anti-Affinity + Least-Loaded): فصل قلاع نفس المستخدم على بروكسيات نشطة فقط ──
        valid_indices = [
            i for i in range(total_proxies)
            if proxy_urls[i] and _proxy_ip(active_proxies[i]) not in drained_ips
        ]
        if not valid_indices:
            log.error("[ProxyMgr] 🛑 جميع البروكسيات في الباقة النشطة مُخلاة أو غير صالحة — تم إيقاف التخصيص لمنع التسريب!")
            return None

        counts: Dict[int, int] = {i: 0 for i in range(total_proxies)}
        user_counts: Dict[int, int] = {i: 0 for i in range(total_proxies)}
        try:
            from core.database import get_all_castle_proxy_counts, get_user_proxy_counts
            counts = get_all_castle_proxy_counts(total_proxies)
            if effective_user_id:
                user_counts = get_user_proxy_counts(effective_user_id, total_proxies)
        except Exception:
            for bound_url in c_bindings.values():
                for i, u in enumerate(proxy_urls):
                    if u == bound_url:
                        counts[i] = counts.get(i, 0) + 1

        least_loaded_idx = min(
            valid_indices,
            key=lambda i: (user_counts.get(i, 0), counts.get(i, 0))
        )
        selected_url = proxy_urls[least_loaded_idx]
        if not selected_url:
            return None

        try:
            from core.database import set_castle_proxy_index
            set_castle_proxy_index(clean_email, least_loaded_idx)
        except Exception as e:
            log.warning(f"[ProxyMgr] تعذر حفظ proxy_index للقلعة ({clean_email}): {e}")

        c_bindings[clean_email] = selected_url
        _save_bindings()
        new_count = counts.get(least_loaded_idx, 0) + 1
        new_u_count = user_counts.get(least_loaded_idx, 0) + 1
        log.info(
            f"[ProxyMgr] ⚖️ [فصل قلاع المستخدم] ربط القلعة {clean_email} بالبروكسي رقم [{least_loaded_idx}] "
            f"(قلاع المستخدم على هذا الـ IP: {new_u_count} | الحمولة الكلية: {new_count})."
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
            get_all_castle_proxy_counts,
            get_user_proxy_counts,
            set_castles_proxy_index_bulk,
        )

        castles: List[Dict[str, Any]] = []
        seen_emails: set = set()
        for src in sorted(target_indices):
            for c in get_castles_by_proxy_index(src, total):
                em = (c.get("email") or "").strip().lower()
                if em and em not in seen_emails:
                    seen_emails.add(em)
                    castles.append({"email": em, "user_id": (c.get("user_id") or "").strip(), "src": src})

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
            counts = get_all_castle_proxy_counts(total)
            user_counts_cache: Dict[str, Dict[int, int]] = {}
            by_dst: Dict[int, List[str]] = {}

            for c in castles:
                em = c["email"]
                uid = c["user_id"]
                src = c["src"]
                if uid:
                    if uid not in user_counts_cache:
                        user_counts_cache[uid] = get_user_proxy_counts(uid, total)
                    u_cnt = user_counts_cache[uid]
                    dst = min(candidates, key=lambda i: (u_cnt.get(i, 0), counts.get(i, 0)))
                    u_cnt[src] = max(0, u_cnt.get(src, 0) - 1)
                    u_cnt[dst] = u_cnt.get(dst, 0) + 1
                else:
                    dst = min(candidates, key=lambda i: counts.get(i, 0))

                counts[src] = max(0, counts.get(src, 0) - 1)
                counts[dst] = counts.get(dst, 0) + 1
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

    from core.database import (
        get_all_castle_proxy_counts,
        get_user_proxy_counts,
        set_castles_proxy_index_bulk,
    )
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
        counts = get_all_castle_proxy_counts(total)
        uid = (user_id or _resolve_user_id_for_email(clean_email) or "").strip()
        u_cnt = get_user_proxy_counts(uid, total) if uid else {}
        dst = min(candidates, key=lambda i: (u_cnt.get(i, 0), counts.get(i, 0)))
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


def proxy_status() -> Dict[str, Any]:
    """تقرير شامل يُظهر تفاصيل الـ IPs والقلاع والمستخدمين المربوطين لعرضها في صفحة AdminProxies."""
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
        try:
            from core.database import get_all_castle_proxy_assignments
            db_castle_map, db_user_map = get_all_castle_proxy_assignments(total_p)
        except Exception:
            pass

        proxies_list = []
        drained_ips = _get_drained_ips_locked()
        all_bound_users = set(u_bindings.keys())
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