# -*- coding: utf-8 -*-
"""
deploy.py — أداة النشر والتحديث الذكي السلس لخادم انتقام السلاطين (Intqam-Sultan)
══════════════════════════════════════════════════════════════════════════════

python deploy_logic/deploy.py --frontend          # تحديث الواجهة فقط
python deploy_logic/deploy.py --full              # تحديث شامل + استئناف تلقائي
python deploy_logic/deploy.py --backend           # تحديث الباك إند فقط + استئناف
python deploy_logic/deploy.py --check             # فحص حالة السيرفر
python deploy_logic/deploy.py --start-all         # تشغيل الحسابات من لوحة التحكم
python deploy_logic/deploy.py --stop-all          # إيقاف البوتات من لوحة التحكم
python deploy_logic/deploy.py --stopped           # تحديث شامل مع إيقاف كل البوتات
python deploy_logic/deploy.py --gradual-start     # تشغيل تدريجي عشوائي (10-15 ثانية + خلط)
python deploy_logic/deploy.py --gradual-stop      # إيقاف جميع البوتات فوراً
python deploy_logic/deploy.py --upload-only       # رفع الملفات فقط بدون لمس البوتات
python deploy_logic/deploy.py --cancel-queue      # إلغاء التشغيل التدريجي (الشغالة تبقى)
python deploy_logic/deploy.py --restart-all       # إيقاف الكل + إعادة تشغيل تدريجي

يدعم القائمة التفاعلية أيضاً: python deploy_logic/deploy.py
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
import sys
import time
from typing import Dict, List, Optional, Set, Tuple

DEPLOY_DIR = os.path.dirname(os.path.abspath(__file__))
LOCAL_DIR = os.path.dirname(DEPLOY_DIR)
if LOCAL_DIR not in sys.path:
    sys.path.insert(0, LOCAL_DIR)

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from deploy_logic.config import (
    DeployConfig,
    RESUME_BATCH_DELAY_AVG,
    RESUME_BATCH_SIZE,
    RESUME_ITEM_DELAY_AVG,
    build_frontend_dist,
    call_engine_api,
    call_internal_api,
    create_backend_bundle,
    deploy_lock,
    deploy_unlock,
    ensure_remote_internal_secret,
    get_ssh_client,
    load_deploy_config,
    restart_service_and_wait,
    should_exclude_dir,
    should_exclude_file,
    ssh_run,
    stop_service_cleanly,
    upload_frontend_bundle,
    wait_for_api_health,
    wait_for_engine_health,
)


def upload_backend_files(client, cfg: DeployConfig) -> None:
    """تجميع وضغط ورفع ملفات الباك إند مع تطبيق الاستثناءات وتحديث ملفات الخدمة."""
    print("\n📦 [1/3] تجميع وضغط حزمة الباك إند الذرية (مع حماية القواعد والبروكسي)...")
    tar_path, packed_count = create_backend_bundle(bundle_name="backend_dist.tar.gz", exclude_proxy_json=True)
    file_size_mb = os.path.getsize(tar_path) / (1024 * 1024)
    print(f"   ✅ تم حزم {packed_count} ملفاً بنجاح ({file_size_mb:.2f} MB)")
    print("   🚫 تم استثناء: game_file و docs و tools وقواعد البيانات و proxy/*.json و deploy_config.json.")

    print("\n🚀 [2/3] رفع الحزمة الذرية إلى السيرفر عبر SFTP...")
    r_dir_q = shlex.quote(cfg.remote_dir)
    ssh_run(client, f"mkdir -p {r_dir_q}", timeout=20)
    sftp = client.open_sftp()
    remote_tar = f"{cfg.remote_dir}/backend_dist.tar.gz"
    sftp.put(tar_path, remote_tar)
    sftp.close()

    try:
        os.remove(tar_path)
    except Exception:
        pass

    print("\n⚡ [3/3] فك الضغط الذري وتحديث إعدادات النظام على السيرفر...")
    svc_src = shlex.quote(f"{cfg.remote_dir}/deploy_logic/{cfg.service_name}")
    svc_dst = shlex.quote(f"/etc/systemd/system/{cfg.service_name}")
    eng_src = shlex.quote(f"{cfg.remote_dir}/deploy_logic/{cfg.engine_service_name}")
    eng_dst = shlex.quote(f"/etc/systemd/system/{cfg.engine_service_name}")
    ngx_src = shlex.quote(f"{cfg.remote_dir}/deploy_logic/{cfg.nginx_conf_name}")
    ngx_dst = shlex.quote(f"{cfg.remote_dir}/{cfg.nginx_conf_name}")
    ngx_avail = shlex.quote(f"/etc/nginx/sites-available/{cfg.nginx_conf_name}")
    ngx_enabled = shlex.quote(f"/etc/nginx/sites-enabled/{cfg.nginx_conf_name}")
    remote_tar_q = shlex.quote(remote_tar)
    extract_cmd = (
        f"tar -xzf {remote_tar_q} -C {r_dir_q} && "
        f"rm -f {remote_tar_q} && "
        f"if [ -f {svc_src} ]; then cp -f {svc_src} {svc_dst}; fi && "
        f"if [ -f {eng_src} ]; then cp -f {eng_src} {eng_dst}; fi && "
        f"if [ -f {ngx_src} ]; then cp -f {ngx_src} {ngx_dst} && cp -f {ngx_src} {ngx_avail} && ln -sf {ngx_avail} {ngx_enabled} && (nginx -t && systemctl reload nginx || true); fi"
    )
    ssh_run(client, extract_cmd, timeout=60)
    ensure_remote_internal_secret(client, cfg)

    print("   📦 تثبيت وتحديث مكتبات البايثون في بيئة السيرفر (pip install)...")
    pip_q = shlex.quote(f"{cfg.remote_dir}/venv/bin/pip")
    req_q = shlex.quote(f"{cfg.remote_dir}/requirements.txt")
    ssh_run(client, f"{pip_q} install -q -r {req_q}", timeout=240)
    ssh_run(
        client,
        f"systemctl daemon-reload && systemctl enable {shlex.quote(cfg.engine_service_name)} {shlex.quote(cfg.service_name)} 2>/dev/null || true",
        timeout=20,
    )
    print("✅ تم رفع وتحديث كافة ملفات الباك إند وخدمتي المحرك والـ API بنجاح تام.")


def _save_active_bots_before_restart(client, cfg: DeployConfig) -> int:
    """حفظ حالة البوتات النشطة عبر /api/internal/save-running-state مع استرجاع احتياطي."""
    save_resp = call_internal_api(client, cfg, "POST", "/api/internal/save-running-state", timeout=20)
    saved_count = 0
    try:
        res_data = json.loads(save_resp)
        saved_count = int(res_data.get("count", 0))
        print(f"   ✅ تم حفظ حالة {saved_count} بوت نشط بنجاح في السيرفر.")
    except Exception:
        preview = save_resp[:120] if save_resp else "تجاوز المهلة الزمنية (انتقال للاسترجاع الاحتياطي)"
        print(f"   ⚠️ استجابة الحفظ: {preview}")

    if saved_count == 0:
        resume_file_q = shlex.quote(f"{cfg.remote_dir}/auto_resume.json")
        cat_resp = ssh_run(client, f"cat {resume_file_q} 2>/dev/null || true", timeout=15)
        try:
            prev_data = json.loads(cat_resp)
            if isinstance(prev_data, list) and len(prev_data) > 0:
                saved_count = len(prev_data)
                print(f"   ✅ تم استرجاع {saved_count} بوت محفوظ مسبقاً من auto_resume.json.")
        except Exception:
            pass
    return saved_count


def _report_gradual_resume_estimate(client, cfg: DeployConfig, saved_count: int, fallback_endpoint: str) -> None:
    """عرض تقدير وقت الاستئناف أو إطلاق البدء التدريجي إن لم توجد قائمة محفوظة."""
    if saved_count > 0:
        batches = (saved_count + RESUME_BATCH_SIZE - 1) // RESUME_BATCH_SIZE
        est_sec = int(saved_count * RESUME_ITEM_DELAY_AVG)
        print(f"\n⏳ الاستئناف التدريجي التلقائي: {saved_count} بوت (~{batches} دفعة بفاصل عشوائي 10-15 ثانية وخلط للمستخدمين)")
        print(f"   الوقت التقديري للاستئناف الكامل: ~{est_sec}ث ({est_sec // 60}د {est_sec % 60}ث)")
    else:
        print("\n🔄 لم تكن هناك بوتات نشطة مسجلة لحظياً — جاري بدء التشغيل التدريجي الآمن...")
        resume_resp = call_internal_api(client, cfg, "POST", fallback_endpoint, timeout=25)
        print(f"   ✅ استجابة التشغيل التدريجي: {resume_resp}")


def deploy_frontend_only() -> None:
    print("\n" + "=" * 65)
    print("🌐 خيار 1: تحديث الواجهة الأمامية فقط (Frontend Only)")
    print("⚡ ميزة: 0% انقطاع — البوتات الشغالة حالياً لن تتأثر إطلاقاً!")
    print("=" * 65)

    cfg = load_deploy_config()
    if not build_frontend_dist():
        return

    client = get_ssh_client(cfg)
    try:
        upload_frontend_bundle(client, cfg, reload_nginx=True)
        _write_remote_frontend_hash(client, cfg, compute_frontend_src_hash())
    finally:
        client.close()

    print("\n" + "═" * 65)
    print("🎉 اكتمل تحديث الواجهة بنجاح تام! يمكنك فحص الموقع الآن.")
    print("═" * 65)


def _deploy_server_update(include_frontend: bool) -> None:
    """تحديث مشترك للخادم (كامل أو باك إند فقط) مع القفل، حفظ الحالة، والاستئناف التلقائي."""
    title = "تحديث شامل ذكي (Full Deploy + Auto-Resume)" if include_frontend else "تحديث الباك إند فقط (Backend Only + Auto-Resume)"
    print("\n" + "=" * 65)
    print(f"🚀 {title}")
    print("🔄 استئناف تدريجي عشوائي (10-15 ثانية بين كل حساب مع خلط المستخدمين)")
    print("=" * 65)

    cfg = load_deploy_config()
    if include_frontend and not build_frontend_dist():
        return

    client = get_ssh_client(cfg)
    try:
        print("\n🔒 تفعيل وضع النشر (Deploy Lock) — تعليق تشغيل أي بوت جديد...")
        deploy_lock(client, cfg)

        print("\n💾 حفظ قائمة البوتات النشطة حالياً عبر Auto-Resume...")
        saved_count = _save_active_bots_before_restart(client, cfg)

        print(f"\n🛑 إغلاق خدمة البوت ({cfg.service_name}) على السيرفر...")
        stop_status = stop_service_cleanly(client, cfg)
        print(f"   حالة الخدمة الآن: {stop_status or 'inactive'} (متوقفة تماماً)")

        print("\n⬆️  رفع ملفات الباك إند المحدثة إلى السيرفر...")
        upload_backend_files(client, cfg)

        if include_frontend:
            print("\n⬆️  رفع حزمة الواجهة الأمامية وتحديث Nginx...")
            upload_frontend_bundle(client, cfg, reload_nginx=True)
            _write_remote_frontend_hash(client, cfg, compute_frontend_src_hash())

        print(f"\n🔄 إعادة تشغيل محرك البوتات ({cfg.engine_service_name}) ثم خادم الـ API ({cfg.service_name})...")
        restart_ok = restart_service_and_wait(client, cfg, include_engine=True)
        if not restart_ok:
            print("\n" + "!" * 65)
            print("❌ فشل إقلاع المحرك/الـ API بعد الرفع — لن يُعلن النجاح. الملفات مرفوعة لكن الخدمات لم تعمل.")
            print("   قائمة البوتات محفوظة في auto_resume.json ولن تضيع. شغّل الخدمات يدوياً:")
            print("   systemctl start sultan-engine.service && systemctl start sultan-bot.service")
            print("!" * 65)
            sys.exit(1)

        fallback = "/api/internal/gradual-start" if include_frontend else "/api/internal/resume-all-from-db"
        _report_gradual_resume_estimate(client, cfg, saved_count, fallback_endpoint=fallback)
    finally:
        client.close()

    print("\n" + "═" * 65)
    print("🎉 تم التحديث بنجاح! البوتات تستأنف تلقائياً بشكل متدرج.")
    print("═" * 65)


def deploy_full_smart() -> None:
    _deploy_server_update(include_frontend=True)


def deploy_backend_only() -> None:
    _deploy_server_update(include_frontend=False)


def check_status() -> None:
    print("\n" + "=" * 65)
    print("🔍 خيار 3: فحص حالة السيرفر والبوتات الشغالة")
    print("=" * 65)

    cfg = load_deploy_config()
    client = get_ssh_client(cfg)
    try:
        svc_q = shlex.quote(cfg.service_name)
        eng_q = shlex.quote(cfg.engine_service_name)
        svc_state = ssh_run(client, f"systemctl is-active {svc_q} || true", timeout=15)
        eng_state = ssh_run(client, f"systemctl is-active {eng_q} || true", timeout=15)
        eng_health = call_engine_api(client, cfg, "GET", "/internal/engine/health", timeout=10)
        health = call_internal_api(client, cfg, "GET", "/api/health", timeout=12)
        dbg = call_internal_api(client, cfg, "GET", "/api/internal/debug-state", timeout=12)
        print(
            f"\nحالة خادم API ({cfg.service_name}): {svc_state}"
            f"\nحالة محرك البوتات ({cfg.engine_service_name}): {eng_state}"
            f"\nصحة المحرك: {eng_health or 'غير مفصول / لا يستجيب'}"
            f"\nصحة الـ API: {health}"
            f"\nالحالة الداخلية: {dbg}\n"
        )
    finally:
        client.close()


def resume_all_castles() -> None:
    print("\n" + "=" * 65)
    print("🚀 تشغيل/استئناف جميع الحسابات الموافق عليها تدريجياً وبأمان...")
    print("=" * 65)
    cfg = load_deploy_config()
    client = get_ssh_client(cfg)
    try:
        if not restart_service_and_wait(client, cfg):
            print("❌ تعذر التأكد من جاهزية الخدمة — لم يتم إرسال أمر التشغيل التدريجي.")
            return
        resp = call_internal_api(client, cfg, "POST", "/api/internal/gradual-start", timeout=30)
        print(f"   الرد: {resp}")
    finally:
        client.close()
    print("✅ تم إرسال أمر التشغيل التدريجي لكافة الحسابات بنجاح!")


def stop_all_castles() -> None:
    print("\n" + "=" * 65)
    print("🛑 إيقاف جميع البوتات النشطة فوراً على السيرفر...")
    print("=" * 65)
    cfg = load_deploy_config()
    client = get_ssh_client(cfg)
    try:
        resp = call_internal_api(client, cfg, "POST", "/api/internal/stop-all", timeout=30)
        print(f"   الرد: {resp}")
    finally:
        client.close()
    print("✅ تم إرسال أمر إيقاف كافة البوتات وتصفير حالتها بنجاح!")


def deploy_with_all_stopped() -> None:
    print("\n" + "=" * 65)
    print("🚀 تحديث شامل للباك إند والواجهة مع إيقاف كافة البوتات بالكامل")
    print("🛑 لن يتم تشغيل أي بوت تلقائياً (ستبقى جميع الحسابات متوقفة)")
    print("=" * 65)

    cfg = load_deploy_config()
    if not build_frontend_dist():
        return

    client = get_ssh_client(cfg)
    try:
        print("\n🔒 [1/7] تفعيل وضع النشر (Deploy Lock)...")
        deploy_lock(client, cfg)

        print(f"\n🛑 [2/7] إغلاق خدمة البوت ({cfg.service_name}) على السيرفر...")
        stop_service_cleanly(client, cfg)

        print("\n⬆️  [3/7] رفع حزمة الواجهة الأمامية...")
        upload_frontend_bundle(client, cfg, reload_nginx=True)
        _write_remote_frontend_hash(client, cfg, compute_frontend_src_hash())

        print("\n⬆️  [4/7] رفع ملفات الباك إند المحدثة إلى السيرفر...")
        upload_backend_files(client, cfg)

        print("\n🧹 [5/7] حذف ملف الاستئناف وتصفير القلاع غير المحظورة إلى idle...")
        resume_file_q = shlex.quote(f"{cfg.remote_dir}/auto_resume.json")
        py_bin = shlex.quote(f"{cfg.remote_dir}/venv/bin/python3")
        r_dir = shlex.quote(cfg.remote_dir)
        ssh_run(client, f"rm -f {resume_file_q}", timeout=15)
        reset_cmd = (
            f"{py_bin} -c \"import sys; sys.path.insert(0, {r_dir!r}); "
            "from core import database as db; "
            "n = db.stop_all_castles_idle_db('تم إيقاف البوت بواسطة المشرف'); "
            "print('DB Reset Done:', n)\""
        )
        out = ssh_run(client, reset_cmd, timeout=30)
        print(f"   {out or 'DB Reset Executed'}")

        print(f"\n🔄 [6/7] إعادة تشغيل محرك البوتات ({cfg.engine_service_name}) وخادم الـ API ({cfg.service_name})...")
        restart_service_and_wait(client, cfg, include_engine=True)

        print("\n🔍 [7/7] إلغاء قفل النشر...")
        deploy_unlock(client, cfg)
    finally:
        client.close()

    print("\n" + "═" * 65)
    print("🎉 تم التحديث والرفع بنجاح! جميع البوتات متوقفة الآن وجاهزة.")
    print("═" * 65)


def gradual_start_all() -> None:
    resume_all_castles()


def gradual_stop_all() -> None:
    stop_all_castles()


def upload_only() -> None:
    print("\n" + "=" * 65)
    print("⬆️  رفع ملفات الباك إند فقط (بدون إيقاف/تشغيل أي بوت)")
    print("⚡ الملفات الجديدة ستُستخدم عند إعادة تشغيل الخدمة لاحقاً")
    print("=" * 65)
    cfg = load_deploy_config()
    client = get_ssh_client(cfg)
    try:
        upload_backend_files(client, cfg)
    finally:
        client.close()
    print("\n" + "═" * 65)
    print("🎉 تم رفع ملفات الباك إند بنجاح! البوتات الشغالة لم تتأثر.")
    print("👉 لتطبيق التحديثات، نفذ: python deploy_logic/deploy.py --restart-all")
    print("═" * 65)


def cancel_queue() -> None:
    print("\n" + "=" * 65)
    print("🛑 إلغاء عملية التشغيل التدريجي الجارية (الشغالة تبقى)")
    print("=" * 65)
    cfg = load_deploy_config()
    client = get_ssh_client(cfg)
    try:
        resp = call_internal_api(client, cfg, "POST", "/api/internal/cancel-start-queue", timeout=15)
        print(f"   الرد: {resp}")
    finally:
        client.close()
    print("✅ تم إرسال أمر الإلغاء بنجاح!")


def restart_all() -> None:
    print("\n" + "=" * 65)
    print("🔄 إيقاف جميع البوتات + إعادة تشغيل تدريجي بالتحديثات")
    print("📦 فاصل 10-15 ثانية عشوائي + خلط عشوائي")
    print("=" * 65)
    cfg = load_deploy_config()
    client = get_ssh_client(cfg)
    try:
        if not restart_service_and_wait(client, cfg):
            print("❌ تعذر التأكد من جاهزية الخدمة — لم يتم إرسال أمر إعادة التشغيل.")
            return
        resp = call_internal_api(client, cfg, "POST", "/api/internal/restart-all", timeout=30)
        print(f"   الرد: {resp}")
    finally:
        client.close()
    print("✅ تم إرسال أمر إعادة التشغيل التدريجي بنجاح!")


# ══════════════════════════════════════════════════════════════════════════════
# مصنّف النشر الذكي، التراجع الذري على القرص، والتحديث الساخن الشامل (--smart)
# ══════════════════════════════════════════════════════════════════════════════

_RED_LINE_FILES: Set[str] = {
    "core/game_client.py",
    "bot_manager.py",
    "bot_engine.py",
    "core/hot_reload.py",
    "requirements.txt",
    "deploy_logic/sultan-engine.service",
    "deploy_logic/sultan-bot.service",
    "deploy_logic/nginx-sultan.conf",
}

_API_ONLY_FILES: Set[str] = {
    "api_server.py",
    "core/engine_client.py",
}

# ملفات مشتركة بين الـ API ومحرك البوتات: تتحدث ساخناً داخل المحرك + إعادة تشغيل سريعة (1ث) للـ API فقط (0% انقطاع قلاع)
_SHARED_ENGINE_AND_API_FILES: Set[str] = {
    "core/database.py",
    "core/user_tasks.py",
    "core/tenants.py",
}

_ENGINE_HOT_ONLY_FILES: Set[str] = {
    "core/bot_cycle.py",
    "core/live_memory.py",
    "core/castle_skin.py",
    "core/palace_coordinator.py",
    "core/buildings_prereqs.json",
    "core/technology_rules.json",
    "core/proxy_manager.py",
    "proxy/proxy_manager.py",
    "proxy/__init__.py",
}


def classify_changed_paths(changed_paths: List[str]) -> Dict[str, List[str]]:
    """
    تصنيف مسارات الملفات المعدّلة إلى 4 فئات تنفيذية واضحة:
      - frontend: واجهة React (بناء ورفع Nginx — 0% انقطاع قلاع)
      - api: ملفات تستدعي إعادة تشغيل sultan-bot.service فقط (~1ث للوحة — 0% انقطاع قلاع)
      - engine_hot: وحدات محرك البوتات القابلة للـ Hot-Reload الفوري (0% انقطاع قلاع)
      - red_line: ملفات خط أحمر تستوجب Safe Gate وتأكيداً صريحاً قبل إعادة التشغيل التدريجي
      - ignored: أدوات محلية وتوثيق لا تؤثر على خادم الإنتاج
    """
    buckets: Dict[str, List[str]] = {
        "frontend": [],
        "api": [],
        "engine_hot": [],
        "red_line": [],
        "ignored": [],
    }
    for raw in sorted({p.strip().replace("\\", "/").lstrip("./") for p in changed_paths if p and p.strip()}):
        if raw.startswith("dashboard/"):
            if "/node_modules/" in f"/{raw}" or raw.startswith("dashboard/dist/"):
                buckets["ignored"].append(raw)
            else:
                buckets["frontend"].append(raw)
        elif raw in _RED_LINE_FILES:
            buckets["red_line"].append(raw)
        elif raw in _API_ONLY_FILES:
            buckets["api"].append(raw)
        elif raw in _SHARED_ENGINE_AND_API_FILES:
            buckets["engine_hot"].append(raw)
            buckets["api"].append(raw)
        elif raw in _ENGINE_HOT_ONLY_FILES:
            buckets["engine_hot"].append(raw)
        elif raw.startswith("tasks/") and raw.endswith(".py"):
            buckets["engine_hot"].append(raw)
        elif raw.startswith(("deploy_logic/", "tools/", "docs/", "scratch/", ".agents/")) or raw.endswith(".md"):
            buckets["ignored"].append(raw)
        elif raw.endswith(".py"):
            # أي ملف بايثون غير معروف في الجذر/الحزم يُعامل احتياطياً كخط أحمر للأمان المطلق
            buckets["red_line"].append(raw)
        else:
            buckets["ignored"].append(raw)
    return buckets


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fp:
        for chunk in iter(lambda: fp.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def compute_frontend_src_hash() -> str:
    """حساب بصمة موحّدة لمصادر الواجهة الأمامية لمعرفة ما إذا تغيرت منذ آخر رفع."""
    dash_dir = os.path.join(LOCAL_DIR, "dashboard")
    if not os.path.isdir(dash_dir):
        return ""
    h = hashlib.sha256()
    skip_dirs = {"node_modules", "dist", ".git", ".vite"}
    rel_files: List[Tuple[str, str]] = []
    for root, dirs, files in os.walk(dash_dir):
        dirs[:] = sorted(d for d in dirs if d not in skip_dirs)
        for fn in sorted(files):
            if fn.endswith((".tar.gz", ".log", ".tmp")):
                continue
            full = os.path.join(root, fn)
            rel = os.path.relpath(full, dash_dir).replace("\\", "/")
            rel_files.append((rel, full))
    for rel, full in sorted(rel_files):
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        h.update(_sha256_file(full).encode("ascii"))
        h.update(b"\n")
    return h.hexdigest()


def _write_remote_frontend_hash(client, cfg: DeployConfig, fe_hash: str) -> None:
    if not fe_hash:
        return
    marker = shlex.quote(f"{cfg.remote_dir}/.frontend_src_hash")
    ssh_run(client, f"printf '%s\\n' {shlex.quote(fe_hash)} > {marker}", timeout=15)


def _collect_local_backend_hashes() -> Dict[str, str]:
    """جمع بصمات SHA-256 لملفات الباك إند المحلية الخاضعة للتتبع."""
    hashes: Dict[str, str] = {}
    for root, dirs, files in os.walk(LOCAL_DIR):
        dirs[:] = [d for d in dirs if not should_exclude_dir(d)]
        rel_root = os.path.relpath(root, LOCAL_DIR)
        if rel_root != "." and any(should_exclude_dir(part) for part in rel_root.replace("\\", "/").split("/")):
            continue
        for fname in files:
            if should_exclude_file(fname):
                continue
            full = os.path.join(root, fname)
            rel = os.path.relpath(full, LOCAL_DIR).replace("\\", "/")
            if rel.startswith("proxy/") and rel.endswith(".json"):
                continue
            hashes[rel] = _sha256_file(full)
    return hashes


def _fetch_remote_hashes(client, cfg: DeployConfig, rel_paths: List[str]) -> Tuple[Dict[str, Optional[str]], str]:
    """جلب بصمات SHA-256 للملفات المستهدفة وبصمة الواجهة من السيرفر في أمر SSH واحد سريع."""
    py_bin = shlex.quote(f"{cfg.remote_dir}/venv/bin/python3")
    payload_json = json.dumps({"root": cfg.remote_dir, "paths": rel_paths}, ensure_ascii=False)
    one_liner = (
        "import hashlib,json,os,sys;"
        "d=json.loads(sys.stdin.read());root=d['root'];out={};"
        "\nfor p in d['paths']:\n"
        " fp=os.path.join(root,p)\n"
        " if os.path.isfile(fp):\n"
        "  h=hashlib.sha256()\n"
        "  with open(fp,'rb') as f: h.update(f.read())\n"
        "  out[p]=h.hexdigest()\n"
        " else: out[p]=None\n"
        "mf=os.path.join(root,'.frontend_src_hash')\n"
        "fh=open(mf,'r',encoding='utf-8').read().strip() if os.path.isfile(mf) else ''\n"
        "print(json.dumps({'files':out,'frontend_hash':fh}))"
    )
    cmd = f"{py_bin} -c {shlex.quote(one_liner)} <<'__SULTAN_HASH_EOF__'\n{payload_json}\n__SULTAN_HASH_EOF__"
    raw = ssh_run(client, cmd, timeout=30)
    try:
        parsed = json.loads(raw)
        return parsed.get("files") or {}, str(parsed.get("frontend_hash") or "")
    except Exception:
        return {}, ""


def _validate_local_files(rel_paths: List[str]) -> Tuple[bool, str]:
    """فحص صياغة محلي مسبق لكل ملف .py و .json قبل لمس السيرفر."""
    for rel in rel_paths:
        local_path = os.path.join(LOCAL_DIR, rel.replace("/", os.sep))
        if not os.path.isfile(local_path):
            return False, f"الملف غير موجود محلياً: {rel}"
        try:
            with open(local_path, "r", encoding="utf-8") as fp:
                content = fp.read()
            if rel.endswith(".py"):
                compile(content, local_path, "exec")
            elif rel.endswith(".json"):
                json.loads(content)
        except Exception as err:
            return False, f"خطأ صياغة محلي في {rel}: {err}"
    return True, ""


def _atomic_upload_with_backup(
    client,
    cfg: DeployConfig,
    rel_paths: List[str],
    existing_map: Optional[Dict[str, Optional[str]]] = None,
) -> Tuple[str, List[str]]:
    """
    رفع ذري لقائمة ملفات مع حفظ نسخة احتياطية على السيرفر في .hot_backup_<ts>
    لتمكين التراجع الفوري على القرص عند فشل الـ Hot-Reload أو إقلاع الـ API.
    """
    ts = int(time.time())
    backup_dir = f"{cfg.remote_dir}/.hot_backup_{ts}"
    created_new: List[str] = []

    if existing_map is None:
        existing_map, _ = _fetch_remote_hashes(client, cfg, rel_paths)

    sftp = client.open_sftp()
    prep_cmds: List[str] = [f"mkdir -p {shlex.quote(backup_dir)}"]
    move_cmds: List[str] = []
    staged_pairs: List[Tuple[str, str, str]] = []

    for rel in rel_paths:
        local_path = os.path.join(LOCAL_DIR, rel.replace("/", os.sep))
        remote_dst = f"{cfg.remote_dir}/{rel}"
        remote_dir = os.path.dirname(remote_dst).replace("\\", "/")
        remote_tmp = f"{remote_dst}.hot_tmp_{ts}"
        backup_dst = f"{backup_dir}/{rel}"
        backup_parent = os.path.dirname(backup_dst).replace("\\", "/")
        prep_cmds.append(f"mkdir -p {shlex.quote(remote_dir)} {shlex.quote(backup_parent)}")
        staged_pairs.append((local_path, remote_tmp, remote_dst))

    ssh_run(client, " && ".join(prep_cmds), timeout=30)

    for rel, (local_path, remote_tmp, remote_dst) in zip(rel_paths, staged_pairs):
        backup_dst = f"{backup_dir}/{rel}"
        existed = existing_map.get(rel) is not None
        if not existed:
            created_new.append(rel)
        sftp.put(local_path, remote_tmp)
        if existed:
            move_cmds.append(
                f"cp -p {shlex.quote(remote_dst)} {shlex.quote(backup_dst)} && "
                f"mv -f {shlex.quote(remote_tmp)} {shlex.quote(remote_dst)}"
            )
        else:
            move_cmds.append(f"mv -f {shlex.quote(remote_tmp)} {shlex.quote(remote_dst)}")

    sftp.close()
    if move_cmds:
        ssh_run(client, " && ".join(move_cmds), timeout=45)
    return backup_dir, created_new


def _restore_disk_backup(client, cfg: DeployConfig, backup_dir: str, rel_paths: List[str], created_new: List[str]) -> None:
    """استعادة النسخة الاحتياطية على القرص وحذف أي ملفات جديدة أُضيفت ضمن الدفعة الفاشلة."""
    cmds: List[str] = []
    created_set = set(created_new)
    for rel in rel_paths:
        remote_dst = f"{cfg.remote_dir}/{rel}"
        backup_dst = f"{backup_dir}/{rel}"
        if rel in created_set:
            cmds.append(f"rm -f {shlex.quote(remote_dst)}")
        else:
            cmds.append(f"if [ -f {shlex.quote(backup_dst)} ]; then cp -pf {shlex.quote(backup_dst)} {shlex.quote(remote_dst)}; fi")
    cmds.append(f"rm -rf {shlex.quote(backup_dir)}")
    ssh_run(client, " ; ".join(cmds), timeout=40)


def _cleanup_disk_backup(client, backup_dir: str) -> None:
    if backup_dir:
        ssh_run(client, f"rm -rf {shlex.quote(backup_dir)}", timeout=20)


def _trigger_engine_hot_reload(client, cfg: DeployConfig, modules: List[str], tasks_only: bool = False) -> Dict[str, object]:
    """استدعاء التحديث الساخن على sultan-engine مباشرة، مع توافق احتياطي مع /api/internal/hot-reload."""
    raw = call_engine_api(
        client,
        cfg,
        "POST",
        "/internal/engine/hot-reload",
        timeout=35,
        json_body={"modules": modules, "tasks_only": tasks_only},
    )
    if not raw or "{" not in raw:
        endpoint = "/api/internal/reload-tasks" if tasks_only else "/api/internal/hot-reload"
        raw = call_internal_api(client, cfg, "POST", endpoint, timeout=35, json_body={"modules": modules})
    try:
        return json.loads(raw)
    except Exception:
        return {"status": "error", "rolled_back": False, "error": f"استجابة غير متوقعة من السيرفر: {raw[:200]}"}


def smart_deploy(dry_run: bool = False, auto_confirm_restart: bool = False) -> None:
    """
    النشر الذكي التلقائي (--smart):
    يكتشف الملفات المتغيرة ببصمة SHA-256 ويطبقها بأقل انقطاع ممكن (0% انقطاع قلاع لـ ~95% من التعديلات)
    مع بوابة أمان (Safe Gate) لملفات الخط الأحمر وتراجع ذري (RAM + Disk) عند أي خطأ.
    """
    print("\n" + "=" * 68)
    print("⚡ النشر الذكي التلقائي (Smart Zero-Downtime Deploy)")
    print("🔍 فحص الفروقات عبر SHA-256 + بوابة أمان للخط الأحمر + تراجع ذري")
    print("=" * 68)

    cfg = load_deploy_config()
    local_hashes = _collect_local_backend_hashes()
    local_fe_hash = compute_frontend_src_hash()

    client = get_ssh_client(cfg)
    try:
        ensure_remote_internal_secret(client, cfg)
        print("\n🔍 [1/3] مقارنة بصمات الملفات مع السيرفر...")
        remote_files, remote_fe_hash = _fetch_remote_hashes(client, cfg, sorted(local_hashes.keys()))

        changed_paths: List[str] = []
        for rel, lhash in local_hashes.items():
            if remote_files.get(rel) != lhash:
                changed_paths.append(rel)
        if local_fe_hash and local_fe_hash != remote_fe_hash:
            changed_paths.append("dashboard/src")

        buckets = classify_changed_paths(changed_paths)
        fe_changed = bool(buckets["frontend"])
        api_files = buckets["api"]
        eng_hot_files = buckets["engine_hot"]
        red_files = buckets["red_line"]

        if not (fe_changed or api_files or eng_hot_files or red_files):
            print("✅ لا توجد أي تعديلات جديدة مقارنةً بالسيرفر — كل شيء محدّث بالفعل!")
            return

        print("\n📋 ملخص التعديلات المكتشفة:")
        if fe_changed:
            print("   🌐 [الواجهة الأمامية — 0% انقطاع]: dashboard/src تغيّرت")
        if eng_hot_files:
            print(f"   ♻️  [تحديث ساخن بالمحرك — 0% انقطاع] ({len(eng_hot_files)}): {', '.join(eng_hot_files)}")
        if api_files:
            print(f"   🔄 [تحديث API فقط ~1ث — 0% انقطاع قلاع] ({len(api_files)}): {', '.join(api_files)}")
        if red_files:
            print(f"   🔴 [ملفات خط أحمر — تتطلب إعادة تشغيل تدريجية للمحرك] ({len(red_files)}): {', '.join(red_files)}")

        if dry_run:
            print("\n🧪 وضع المعاينة (--dry-run): لم يتم رفع أو تعديل أي ملف على السيرفر.")
            return

        # ── بوابة الأمان (Safe Gate) لملفات الخط الأحمر ──
        if red_files:
            print("\n" + "!" * 68)
            print("🛑 بوابة الأمان (Safe Gate): تم رصد تعديل في ملفات خط أحمر:")
            for rf in red_files:
                print(f"   • {rf}")
            print("   يُمنع تحديث هذه الملفات ساخناً لحماية اتصالات القلاع الحية من أي تلف أو حظر.")
            print("!" * 68)
            if not auto_confirm_restart:
                try:
                    ans = input("👉 هل تريد المتابعة بإعادة تشغيل تدريجية آمنة (Auto-Resume)؟ [y/N]: ").strip().lower()
                except (KeyboardInterrupt, EOFError):
                    ans = ""
                if ans not in ("y", "yes", "نعم"):
                    print("🛑 تم إيقاف النشر بأمان بدون لمس أي قلعة شغالة.")
                    return
            client.close()
            _deploy_server_update(include_frontend=fe_changed)
            return

        # ── فحص الصياغة المحلي المسبق قبل لمس السيرفر ──
        backend_to_upload = sorted(set(eng_hot_files) | set(api_files))
        if backend_to_upload:
            ok_syn, syn_msg = _validate_local_files(backend_to_upload)
            if not ok_syn:
                print(f"\n❌ {syn_msg}\n   تم إلغاء الرفع بالكامل لحماية السيرفر.")
                return

            print(f"\n⬆️  [2/3] رفع {len(backend_to_upload)} ملفاً ذرياً مع حفظ نسخة احتياطية على القرص...")
            backup_dir, created_new = _atomic_upload_with_backup(client, cfg, backend_to_upload, existing_map=remote_files)

            # (أ) تطبيق التحديث الساخن داخل محرك البوتات (0% انقطاع)
            if eng_hot_files:
                print("\n♻️  [3/3] تفعيل التحديث الساخن الذري داخل sultan-engine...")
                res = _trigger_engine_hot_reload(client, cfg, eng_hot_files, tasks_only=False)
                if res.get("status") != "ok":
                    print(f"❌ فشل التحديث الساخن: {res.get('error')} (ram_rolled_back={res.get('rolled_back')})")
                    print("↩️  استرجاع النسخة الاحتياطية على القرص تلقائياً...")
                    _restore_disk_backup(client, cfg, backup_dir, backend_to_upload, created_new)
                    print("✅ تم التراجع الكامل (الذاكرة + القرص) — السيرفر سليم 100%.")
                    return
                print(
                    f"   ✅ نجح التحديث الساخن خلال {res.get('duration_ms', 0)}ms | "
                    f"وحدات: {len(res.get('reloaded') or [])} | "
                    f"قلاع متصلة دون انقطاع: {res.get('active_bots_untouched', 0)}"
                )

            # (ب) إذا شملت التعديلات ملفات API (أو مشتركة مع الـ API) → نعيد تشغيل sultan-bot فقط (~1ث) بدون لمس المحرك!
            if api_files:
                eng_active = ssh_run(client, f"systemctl is-active {shlex.quote(cfg.engine_service_name)} || true", timeout=10).strip()
                if eng_active != "active":
                    print(
                        f"\n⚠️ تنبيه: خدمة المحرك المستقلة ({cfg.engine_service_name}) غير نشطة بعد على السيرفر (الوضع القديم المدمج)."
                        "\n   للاستفادة من إعادة تشغيل الـ API بـ 0% انقطاع قلاع، يرجى تنفيذ --full مرة واحدة لتثبيت الخدمتين."
                    )
                    _restore_disk_backup(client, cfg, backup_dir, backend_to_upload, created_new)
                    if eng_hot_files:
                        _trigger_engine_hot_reload(client, cfg, eng_hot_files, tasks_only=False)
                    return

                print(f"\n🔄 إعادة تشغيل خادم الـ API ({cfg.service_name}) فقط (~1ث) مع بقاء القلاع في {cfg.engine_service_name} متصلة 100%...")
                svc_q = shlex.quote(cfg.service_name)
                ssh_run(client, f"systemctl restart {svc_q}; sleep 1", timeout=30)
                ok_api, health_raw = wait_for_api_health(client, cfg, max_wait_sec=20)
                if not ok_api:
                    print(f"❌ فشل إقلاع {cfg.service_name} بعد التحديث ({health_raw}) — تراجع فوري للنسخة الاحتياطية (قرص + ذاكرة المحرك)!")
                    _restore_disk_backup(client, cfg, backup_dir, backend_to_upload, created_new)
                    if eng_hot_files:
                        _trigger_engine_hot_reload(client, cfg, eng_hot_files, tasks_only=False)
                    ssh_run(client, f"systemctl restart {svc_q}; sleep 1", timeout=30)
                    wait_for_api_health(client, cfg, max_wait_sec=20)
                    print("✅ تم استرجاع النسخة السابقة في القرص والمحرك وإعادة تشغيل الـ API بسلام (القلاع لم تتأثر إطلاقاً).")
                    return
                print(f"   ✅ خادم الـ API يعمل بالنسخة الجديدة ({health_raw[:120]}) — 0% انقطاع للقلاع!")

            _cleanup_disk_backup(client, backup_dir)

        # (ج) تحديث الواجهة الأمامية إن تغيّرت
        if fe_changed:
            if not build_frontend_dist():
                return
            upload_frontend_bundle(client, cfg, reload_nginx=True)
            _write_remote_frontend_hash(client, cfg, local_fe_hash)

    finally:
        try:
            client.close()
        except Exception:
            pass

    print("\n" + "═" * 68)
    print("🎉 اكتمل النشر الذكي بنجاح تام مع 0% انقطاع للقلاع الشغالة!")
    print("═" * 68)


def hot_reload_modules_cli(targets: List[str]) -> None:
    """رفع وتحديث ساخن مباشر لوحدة أو عدة وحدات مصنّفة مع نسخة احتياطية وتراجع ذري (RAM + Disk)."""
    rel_paths: List[str] = []
    for raw in targets:
        s = raw.strip().replace("\\", "/").lstrip("./")
        if not s:
            continue
        if s.lower() == "all":
            smart_deploy(dry_run=False, auto_confirm_restart=False)
            return
        if not s.endswith((".py", ".json")):
            if "/" not in s and "." not in s and os.path.isfile(os.path.join(LOCAL_DIR, "tasks", f"{s}.py")):
                s = f"tasks/{s}.py"
            else:
                s = s.replace(".", "/") + ".py"
        if s not in rel_paths:
            rel_paths.append(s)

    if not rel_paths:
        print("❌ لم تحدد أي ملفات للتحديث الساخن.")
        return

    buckets = classify_changed_paths(rel_paths)
    if buckets["red_line"]:
        print(f"🛑 محظور: الملفات التالية من الخط الأحمر ولا تقبل التحديث الساخن: {', '.join(buckets['red_line'])}")
        return
    if not buckets["engine_hot"] and not buckets["api"]:
        print(f"❌ لا توجد وحدات صالحة للتحديث الساخن في المدخلات: {', '.join(rel_paths)}")
        return

    ok_syn, syn_msg = _validate_local_files(rel_paths)
    if not ok_syn:
        print(f"❌ {syn_msg}")
        return

    cfg = load_deploy_config()
    client = get_ssh_client(cfg)
    try:
        ensure_remote_internal_secret(client, cfg)
        backup_dir, created_new = _atomic_upload_with_backup(client, cfg, rel_paths)
        if buckets["engine_hot"]:
            res = _trigger_engine_hot_reload(client, cfg, buckets["engine_hot"], tasks_only=False)
            if res.get("status") != "ok":
                print(f"❌ فشل التحديث الساخن: {res.get('error')} — جاري استرجاع القرص...")
                _restore_disk_backup(client, cfg, backup_dir, rel_paths, created_new)
                return
            print(
                f"✅ تم التحديث الساخن في المحرك ({res.get('duration_ms', 0)}ms) | "
                f"الوحدات: {', '.join(res.get('reloaded') or [])} | "
                f"القلاع المتصلة دون انقطاع: {res.get('active_bots_untouched', 0)}"
            )
        if buckets["api"]:
            svc_q = shlex.quote(cfg.service_name)
            ssh_run(client, f"systemctl restart {svc_q}; sleep 1", timeout=30)
            ok_api, _ = wait_for_api_health(client, cfg, max_wait_sec=20)
            if not ok_api:
                _restore_disk_backup(client, cfg, backup_dir, rel_paths, created_new)
                if buckets["engine_hot"]:
                    _trigger_engine_hot_reload(client, cfg, buckets["engine_hot"], tasks_only=False)
                ssh_run(client, f"systemctl restart {svc_q}; sleep 1", timeout=30)
                print("❌ فشل إقلاع الـ API وتم التراجع التلقائي (قرص + ذاكرة المحرك).")
                return
            print(f"✅ تم تحديث خادم الـ API ({cfg.service_name}) بدون المساس بالقلاع.")
        _cleanup_disk_backup(client, backup_dir)
    finally:
        client.close()


def _resolve_local_task_files(targets: Optional[List[str]]) -> List[str]:
    tasks_dir = os.path.join(LOCAL_DIR, "tasks")
    cleaned = [t.strip().replace("\\", "/") for t in (targets or []) if t and t.strip()]
    if not cleaned or any(t.lower() == "all" for t in cleaned):
        return sorted(
            f[:-3]
            for f in os.listdir(tasks_dir)
            if f.endswith(".py") and f not in ("__init__.py", "exclude_manager.py")
        )

    stems: List[str] = []
    for raw in cleaned:
        s = raw
        if s.startswith("tasks/"):
            s = s[len("tasks/"):]
        elif s.startswith("tasks."):
            s = s[len("tasks."):]
        if s.endswith(".py"):
            s = s[:-3]
        if s == "fountain":
            s = "treasure"
        local_path = os.path.join(tasks_dir, f"{s}.py")
        if not os.path.isfile(local_path):
            raise FileNotFoundError(f"ملف المهمة غير موجود محلياً: tasks/{s}.py")
        if s not in stems:
            stems.append(s)
    return stems


def hot_reload_tasks(targets: Optional[List[str]] = None) -> None:
    """رفع ملف مهمة واحد أو عدة ملفات مهام وتطبيقها فوراً على السيرفر مع تراجع ذري (RAM + Disk) و 0% انقطاع."""
    print("\n" + "=" * 65)
    print("♻️  التحديث الساخن للمهام (Hot-Reload Tasks) - [0% انقطاع]")
    print("⚡ لن يتم إيقاف أو إعادة تشغيل أي قلعة شغالة!")
    print("=" * 65)

    try:
        stems = _resolve_local_task_files(targets)
    except FileNotFoundError as e:
        print(f"❌ {e}")
        return

    if not stems:
        print("❌ لم يتم العثور على أي ملفات مهام للرفع.")
        return

    rel_paths = [f"tasks/{s}.py" for s in stems]
    ok_syn, syn_msg = _validate_local_files(rel_paths)
    if not ok_syn:
        print(f"❌ {syn_msg} — تم إلغاء الرفع لحماية السيرفر.")
        return

    print(f"📦 الملفات المحددة للرفع ({len(rel_paths)}): {', '.join(rel_paths)}")

    cfg = load_deploy_config()
    client = get_ssh_client(cfg)
    try:
        ensure_remote_internal_secret(client, cfg)
        print("\n⬆️  [1/2] رفع ملفات المهام المحددة ذرياً مع نسخة احتياطية على القرص...")
        backup_dir, created_new = _atomic_upload_with_backup(client, cfg, rel_paths)
        print("   ✅ تم استبدال ملفات المهام على السيرفر بنجاح.")

        print("\n♻️  [2/2] تفعيل إعادة التحميل الساخن داخل محرك البوتات...")
        res = _trigger_engine_hot_reload(client, cfg, stems, tasks_only=True)

        if res.get("status") == "ok":
            _cleanup_disk_backup(client, backup_dir)
            reloaded = res.get("reloaded", [])
            expanded = res.get("expanded_dependencies", [])
            untouched = res.get("active_bots_untouched", 0)
            dur = res.get("duration_ms", 0)
            print(f"   ✅ تم التحديث الساخن بنجاح خلال {dur}ms!")
            print(f"   📌 الوحدات المحدَّثة ({len(reloaded)}): {', '.join(reloaded)}")
            if expanded:
                print(f"   🔗 اعتماديات توسعت تلقائياً: {', '.join(expanded)}")
            print(f"   🛡️ القلاع النشطة المتصلة دون أي انقطاع: {untouched}")
        else:
            print(f"   ❌ فشل التحديث الساخن (rolled_back={res.get('rolled_back')}): {res.get('error')}")
            print("   ↩️ استرجاع النسخة الاحتياطية على القرص تلقائياً...")
            _restore_disk_backup(client, cfg, backup_dir, rel_paths, created_new)
            print("   ✅ تم استرجاع الملفات السابقة على القرص بنجاح.")
    finally:
        client.close()


def _interactive_hot_reload_tasks() -> None:
    print("\nأدخل اسم ملف مهمة واحد أو عدة ملفات مفصولة بمسافة (مثلاً: wonder_merchant flower)")
    print("أو اكتب all لتحديث جميع ملفات المهام:")
    raw = input("👉 أسماء المهام: ").strip()
    if not raw:
        print("تم الإلغاء.")
        return
    hot_reload_tasks(raw.split())

def main() -> None:
    parser = argparse.ArgumentParser(description="أداة النشر والتحديث والتحكم لسيرفر انتقام السلاطين")
    parser.add_argument("--smart", action="store_true", help="نشر ذكي تلقائي (يكتشف التعديلات ويحدث ساخناً مع Safe Gate للخط الأحمر)")
    parser.add_argument("--dry-run", dest="dry_run", action="store_true", help="معاينة تصنيف التعديلات في --smart دون رفع أي ملف")
    parser.add_argument("--hot-reload", dest="hot_reload", nargs="+", metavar="MODULE", help="تحديث ساخن مباشر لوحدة أو عدة وحدات (tasks/*, core/live_memory.py, core/bot_cycle.py, api_server.py, ...)")
    parser.add_argument("--frontend", "-1", action="store_true", help="تحديث الواجهة فقط بدون لمس البوتات")
    parser.add_argument("--full", "-2", action="store_true", help="تحديث شامل مع استئناف ذكي للبوتات")
    parser.add_argument("--backend", "-4", action="store_true", help="تحديث الباك إند فقط واستئناف البوتات")
    parser.add_argument("--check", "-3", action="store_true", help="فحص حالة السيرفر والبوتات")
    parser.add_argument("--start-all", "--resume", "--resume-all", "-5", dest="start_all", action="store_true", help="تشغيل جميع الحسابات المؤهلة تدريجياً")
    parser.add_argument("--stop-all", "-6", dest="stop_all", action="store_true", help="إيقاف جميع البوتات النشطة فوراً")
    parser.add_argument("--stopped", "-7", dest="stopped", action="store_true", help="تحديث شامل مع إيقاف كافة البوتات دون تشغيلها")
    parser.add_argument("--gradual-start", dest="gradual_start", action="store_true", help="تشغيل تدريجي عشوائي للحسابات المؤهلة")
    parser.add_argument("--gradual-stop", dest="gradual_stop", action="store_true", help="إيقاف جميع البوتات النشطة فوراً")
    parser.add_argument("--upload-only", dest="upload_only", action="store_true", help="رفع ملفات الباك إند فقط بدون إعادة تشغيل")
    parser.add_argument("--cancel-queue", dest="cancel_queue", action="store_true", help="إلغاء التشغيل التدريجي الجاري")
    parser.add_argument("--restart-all", dest="restart_all", action="store_true", help="إيقاف الكل + إعادة تشغيل تدريجي بالتحديثات")
    parser.add_argument("--reload-tasks", dest="reload_tasks", nargs="*", metavar="TASK", help="تحديث ساخن لملف مهمة أو عدة ملفات مهام بدون إيقاف القلاع (0%% انقطاع)")
    args = parser.parse_args()

    if args.smart or args.dry_run:
        smart_deploy(dry_run=args.dry_run)
        return

    if args.hot_reload is not None:
        hot_reload_modules_cli(args.hot_reload)
        return

    if args.reload_tasks is not None:
        hot_reload_tasks(args.reload_tasks)
        return

    flag_actions = [
        (args.frontend, deploy_frontend_only),
        (args.full, deploy_full_smart),
        (args.backend, deploy_backend_only),
        (args.check, check_status),
        (args.start_all, resume_all_castles),
        (args.stop_all, stop_all_castles),
        (args.stopped, deploy_with_all_stopped),
        (args.gradual_start, gradual_start_all),
        (args.gradual_stop, gradual_stop_all),
        (args.upload_only, upload_only),
        (args.cancel_queue, cancel_queue),
        (args.restart_all, restart_all),
    ]
    for enabled, handler in flag_actions:
        if enabled:
            handler()
            return

    print("\n" + "═" * 65)
    print("🚀 نظام نشر وتحديث والتحكم في سيرفر انتقام السلاطين")
    print("═" * 65)
    print(" [14] ⚡ النشر الذكي التلقائي (--smart) - [0% انقطاع لـ ~95% من التعديلات]")
    print("  ─────────────────────────────────────────────")
    print("  [1] تحديث الواجهة فقط (Frontend) - [0% انقطاع]")
    print("  [2] تحديث شامل ذكي (Full Deploy + Auto-Resume)")
    print("  [3] فحص حالة السيرفر والبوتات النشطة")
    print("  [4] تحديث الباك إند فقط (Backend Only + Auto-Resume)")
    print("  [5] تشغيل الحسابات تدريجياً (Resume All)")
    print("  [6] إيقاف جميع البوتات فوراً (Stop All)")
    print("  [7] تحديث شامل + إيقاف كافة البوتات (Clean Deploy)")
    print("  ─────────────────────────────────────────────")
    print("  [8] تشغيل تدريجي عشوائي لجميع الحسابات المؤهلة")
    print("  [9] إيقاف جميع البوتات فوراً")
    print(" [10] رفع ملفات الباك إند فقط (بدون إعادة تشغيل)")
    print(" [11] إلغاء التشغيل التدريجي (الشغالة تبقى)")
    print(" [12] إيقاف الكل + إعادة تشغيل تدريجي بالتحديثات")
    print(" [13] تحديث ساخن لملف/ملفات مهام بدون إيقاف القلاع (Hot-Reload) - [0% انقطاع]")
    print("  [0] إلغاء وخروج")
    print("═" * 65)

    try:
        choice = input("👉 اختر رقم العملية: ").strip()
    except (KeyboardInterrupt, EOFError):
        print("\nتم الإلغاء.")
        return

    menu_actions = {
        "1": deploy_frontend_only,
        "2": deploy_full_smart,
        "3": check_status,
        "4": deploy_backend_only,
        "5": resume_all_castles,
        "6": stop_all_castles,
        "7": deploy_with_all_stopped,
        "8": gradual_start_all,
        "9": gradual_stop_all,
        "10": upload_only,
        "11": cancel_queue,
        "12": restart_all,
        "13": _interactive_hot_reload_tasks,
        "14": smart_deploy,
    }
    action = menu_actions.get(choice)
    if action:
        action()
    elif choice == "0":
        print("تم الخروج.")
    else:
        print("❌ خيار غير صحيح.")


if __name__ == "__main__":
    main()
