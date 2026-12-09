# -*- coding: utf-8 -*-
"""
core/user_tasks.py — الكتالوج المركزي للمهام المسموحة لكل مستخدم ومنطق فرض الصلاحيات
══════════════════════════════════════════════════════════════════════════════════════
يُعرّف المهام الـ 29 القابلة للتحكم من صفحة المستخدمين موزّعة على الـ 7 أقسام،
ودوال تنقية وحماية الإعدادات (في API وعند بداية كل دورة في bot_cycle و march_manager).
"""

from __future__ import annotations

import copy
from typing import Any, Dict, Iterable, List, Optional, Set

# ─── الأقسام السبعة بترتيب لوحة القلعة الرسمي ─────────────────────────────────────────
TASK_TABS: List[Dict[str, str]] = [
    {"id": "gather",    "label_ar": "جمع الموارد",       "label_en": "Resource Gathering",  "label_tr": "Kaynak Toplama"},
    {"id": "train",     "label_ar": "التدريب العسكري",   "label_en": "Troop Training",      "label_tr": "Asker Eğitimi"},
    {"id": "combat",    "label_ar": "الهجوم",            "label_en": "Combat",              "label_tr": "Savaş"},
    {"id": "watermill", "label_ar": "دعم الموارد",       "label_en": "Resource Boost",      "label_tr": "Kaynak Desteği"},
    {"id": "transport", "label_ar": "مساعدة الموارد",    "label_en": "Resource Help",       "label_tr": "Kaynak Yardımı"},
    {"id": "daily",     "label_ar": "النشاط اليومي",     "label_en": "Daily Activity",      "label_tr": "Günlük Aktivite"},
    {"id": "building",  "label_ar": "التطوير والمكافآت", "label_en": "Growth & Rewards",    "label_tr": "Gelişim ve Ödüller"},
]

# ─── كتالوج المهام القابلة للتحكم (29 قياسية + مهام حصرية باختيار المشرف) ───────────
TASK_CATALOG: List[Dict[str, Any]] = [
    # 1. جمع الموارد
    {"key": "gather_resources",     "tab": "gather",    "label_ar": "جمع الموارد",         "label_en": "Gather Resources",       "label_tr": "Kaynak Toplama"},
    {"key": "gather_speed_buff",    "tab": "gather",    "label_ar": "تسريع الجمع",         "label_en": "Gather Speed Boost",     "label_tr": "Toplama Hızı Artışı"},
    # 2. التدريب العسكري
    {"key": "train",                "tab": "train",     "label_ar": "تدريب الجنود",        "label_en": "Train Troops",           "label_tr": "Asker Eğitimi"},
    # 3. الهجوم
    {"key": "hunt_monsters_normal", "tab": "combat",    "label_ar": "الوحوش العادية (1–40)", "label_en": "Normal Monsters (1–40)", "label_tr": "Normal Canavarlar (1–40)"},
    {"key": "hunt_monsters_nebula", "tab": "combat",    "label_ar": "وحوش السحاب (41–50)",  "label_en": "Nebula Monsters (41–50)", "label_tr": "Bulutsu Canavarları (41–50)"},
    {"key": "explore_ruins",        "tab": "combat",    "label_ar": "استكشاف الأطلال",     "label_en": "Explore Ruins",          "label_tr": "Harabe Keşfi"},
    {"key": "treasure_escort",      "tab": "combat",    "label_ar": "حراسة الكنز",         "label_en": "Treasure Escort",        "label_tr": "Hazine Eskortu"},
    {"key": "palace_rally_speedup", "tab": "combat",    "exclusive": True, "label_ar": "تسريع حشود القصر الملكي", "label_en": "Palace Rally Speedup", "label_tr": "Saray Akın Hızlandırma"},
    # 4. دعم الموارد
    {"key": "watermill",            "tab": "watermill", "label_ar": "دعم إنتاج الحقول",    "label_en": "Resource Production",    "label_tr": "Kaynak Üretim Desteği"},
    # 5. مساعدة الموارد
    {"key": "resource_help",        "tab": "transport", "label_ar": "مساعدة ونقل الموارد", "label_en": "Resource Transport",     "label_tr": "Kaynak Gönderimi"},
    # 6. النشاط اليومي
    {"key": "daily_hunt",           "tab": "daily",     "label_ar": "صيد الوحوش اليومي",   "label_en": "Daily Monster Hunt",     "label_tr": "Günlük Canavar Avı"},
    {"key": "daily_gather",         "tab": "daily",     "label_ar": "الجمع اليومي",        "label_en": "Daily Gathering",        "label_tr": "Günlük Toplama"},
    {"key": "alliance",             "tab": "daily",     "label_ar": "شؤون التحالف",        "label_en": "Alliance Tasks",         "label_tr": "İttifak Görevleri"},
    {"key": "pet",                  "tab": "daily",     "label_ar": "الحيوان الأليف",      "label_en": "Pet Patrol",             "label_tr": "Evcil Hayvan"},
    {"key": "fountain",             "tab": "daily",     "label_ar": "نافورة الأمنيات",     "label_en": "Wishing Fountain",       "label_tr": "Dilek Çeşmesi"},
    {"key": "flower",               "tab": "daily",     "label_ar": "إهداء الزهور",        "label_en": "Send Flowers",           "label_tr": "Çiçek Gönderimi"},
    {"key": "wonder_merchant",      "tab": "daily",     "label_ar": "التاجر العجيب",       "label_en": "Wonder Merchant",        "label_tr": "Gizemli Tüccar"},
    {"key": "material_synthesis",   "tab": "daily",     "label_ar": "دمج المواد",          "label_en": "Material Synthesis",     "label_tr": "Malzeme Birleştirme"},
    {"key": "forge_equipment",      "tab": "daily",     "label_ar": "ورشة الحدادة",        "label_en": "Forge Equipment",        "label_tr": "Ekipman Dövme"},
    {"key": "cure_wounded",         "tab": "daily",     "label_ar": "علاج الجرحى",         "label_en": "Heal Wounded",           "label_tr": "Yaralı İyileştirme"},
    {"key": "daily_train",          "tab": "daily",     "label_ar": "التدريب اليومي",      "label_en": "Daily Training",         "label_tr": "Günlük Eğitim"},
    {"key": "arena",                "tab": "daily",     "label_ar": "حلبة الفرسان",        "label_en": "Knights Arena",          "label_tr": "Şövalye Arenası"},
    {"key": "hero_trial",           "tab": "daily",     "label_ar": "محاكمة الأبطال",      "label_en": "Hero Trial",             "label_tr": "Kahraman Sınavı"},
    {"key": "command_hall",         "tab": "daily",     "label_ar": "قاعة القيادة",       "label_en": "Command Hall",           "label_tr": "Komuta Salonu"},
    # 7. التطوير والمكافآت
    {"key": "building",             "tab": "building",  "label_ar": "البناء وتطوير القلعة", "label_en": "Building Upgrade",      "label_tr": "Bina Yükseltme"},
    {"key": "research",             "tab": "building",  "label_ar": "الأبحاث",             "label_en": "Academy Research",       "label_tr": "Akademi Araştırması"},
    {"key": "skills",               "tab": "building",  "label_ar": "مهارات اللورد",       "label_en": "Lord Skills",            "label_tr": "Lord Becerileri"},
    {"key": "material_workshop",    "tab": "building",  "label_ar": "ورشة المواد",         "label_en": "Material Workshop",      "label_tr": "Malzeme Atölyesi"},
    {"key": "stamina",              "tab": "building",  "label_ar": "استهلاك وتعبئة الطاقة", "label_en": "Stamina Refill",       "label_tr": "Enerji Doldurma"},
    {"key": "shield",               "tab": "building",  "label_ar": "درع السلام",          "label_en": "Peace Shield",           "label_tr": "Barış Kalkanı"},
]

ALL_TASK_KEYS: List[str] = [item["key"] for item in TASK_CATALOG]
ALL_TASK_SET: Set[str] = set(ALL_TASK_KEYS)

# المهام الحصرية (Opt-in فقط): لا تُمنح تلقائياً للمستخدمين العاديين عند allowed_tasks=NULL،
# وتُفتح حصراً للمشرف أو لمن يمنحها له المشرف صراحةً من لوحة إدارة المستخدمين.
EXCLUSIVE_TASK_KEYS: Set[str] = {item["key"] for item in TASK_CATALOG if item.get("exclusive")}
STANDARD_TASK_KEYS: List[str] = [item["key"] for item in TASK_CATALOG if not item.get("exclusive")]
STANDARD_TASK_SET: Set[str] = set(STANDARD_TASK_KEYS)

# المهام الفرعية التابعة لمدير المسيرات (march_manager)
MARCH_SUBTASK_KEYS: Set[str] = {
    "gather_resources",
    "gather_speed_buff",
    "hunt_monsters_normal",
    "hunt_monsters_nebula",
    "explore_ruins",
    "treasure_escort",
    "resource_help",
    "daily_hunt",
    "daily_gather",
}

# المهام المستقلة المباشرة في config و bot_cycle (خارج march_manager)
TOP_LEVEL_TASK_KEYS: Set[str] = ALL_TASK_SET - MARCH_SUBTASK_KEYS

_SIMPLE_MM_KEYS = (
    "gather_resources",
    "gather_speed_buff",
    "explore_ruins",
    "treasure_escort",
    "resource_help",
    "daily_hunt",
    "daily_gather",
)


def normalize_allowed_tasks(raw: Any) -> List[str]:
    """تنظيف قائمة مفاتيح المهام والإبقاء فقط على المفاتيح الرسمية المعرّفة في الكتالوج."""
    if not raw or not isinstance(raw, (list, tuple, set)):
        return []
    seen: Set[str] = set()
    clean: List[str] = []
    for item in raw:
        k = str(item or "").strip()
        if k in ALL_TASK_SET and k not in seen:
            seen.add(k)
            clean.append(k)
    return clean


def _is_hunt_allowed(mm_hunt_cfg: Any, allowed: Set[str]) -> bool:
    """التحقق هل نوع الصيد المضبوط (عادي أم سحاب) مسموح للمستخدم."""
    if not isinstance(mm_hunt_cfg, dict) or not mm_hunt_cfg.get("enabled"):
        return False
    m_type = str(mm_hunt_cfg.get("monster_type") or "normal").strip().lower()
    if m_type in ("nebula", "nebula_monster", "cloud"):
        return "hunt_monsters_nebula" in allowed
    return "hunt_monsters_normal" in allowed


def apply_allowed_tasks_to_runtime_config(
    config: Dict[str, Any],
    allowed_tasks: Optional[Iterable[str]],
) -> Dict[str, Any]:
    """
    فلترة نسخة الذاكرة لإعدادات القلعة عند بداية كل دورة في bot_cycle.py فقط (دون تعديل قاعدة البيانات).
    - allowed_tasks is None: صلاحية كاملة (جميع الـ 29 مهمة مفتوحة) دون تقييد.
    - خلاف ذلك: تُعطّل أي مهمة غير موجودة في allowed_tasks (مع الإبقاء على المهام الخلفية الإلزامية).
    """
    if allowed_tasks is None:
        return config

    allowed: Set[str] = set(allowed_tasks)
    filtered = copy.deepcopy(config)
    tasks_cfg = filtered.get("tasks") if isinstance(filtered.get("tasks"), dict) else None

    # 1) فلترة المهام المستقلة الـ 20
    for key in TOP_LEVEL_TASK_KEYS:
        if key not in allowed:
            if isinstance(filtered.get(key), dict):
                filtered[key]["enabled"] = False
            if tasks_cfg is not None and isinstance(tasks_cfg.get(key), dict):
                tasks_cfg[key]["enabled"] = False

    # 2) فلترة المهام الفرعية داخل march_manager
    mm_targets = []
    if isinstance(filtered.get("march_manager"), dict):
        mm_targets.append(filtered["march_manager"])
    if tasks_cfg is not None and isinstance(tasks_cfg.get("march_manager"), dict):
        mm_targets.append(tasks_cfg["march_manager"])

    for mm in mm_targets:
        mm["_allowed_tasks"] = sorted(allowed & MARCH_SUBTASK_KEYS)
        for sub_k in _SIMPLE_MM_KEYS:
            if sub_k not in allowed:
                if isinstance(mm.get(sub_k), dict):
                    mm[sub_k]["enabled"] = False
                if sub_k == "resource_help" and isinstance(mm.get("transport"), dict):
                    mm["transport"]["enabled"] = False

        # فصل الوحوش العادية عن وحوش السحاب
        hm = mm.get("hunt_monsters")
        if isinstance(hm, dict) and hm.get("enabled"):
            if not _is_hunt_allowed(hm, allowed):
                hm["enabled"] = False

        # إيقاف march_manager لهذه الدورة إذا لم يبقَ أي فرع نشط ومسموح
        any_sub_enabled = any(
            isinstance(mm.get(k), dict) and bool(mm[k].get("enabled"))
            for k in (*_SIMPLE_MM_KEYS, "hunt_monsters")
        ) or (
            "resource_help" in allowed
            and isinstance(mm.get("transport"), dict)
            and bool(mm["transport"].get("enabled"))
        )
        if not any_sub_enabled:
            mm["enabled"] = False

    return filtered


def sanitize_config_update_for_user_tasks(
    existing_cfg: Dict[str, Any],
    updates_cfg: Dict[str, Any],
    allowed_tasks: Optional[Iterable[str]],
) -> Dict[str, Any]:
    """
    حماية الحفظ في api_server.py:
    - تمنع تفعيل أو تعديل أي مهمة مقفولة على المستخدم عبر طلب API مزوّر.
    - تحافظ على الإعدادات القديمة للمهام المقفولة في قاعدة البيانات دون مسحها حتى لا تضيع عند إعادة فتحها لاحقاً.
    """
    if allowed_tasks is None:
        return updates_cfg

    allowed: Set[str] = set(allowed_tasks)
    safe_updates = copy.deepcopy(updates_cfg)

    # 1) حماية المهام المستقلة
    for key in TOP_LEVEL_TASK_KEYS:
        if key in safe_updates and key not in allowed:
            if key in existing_cfg:
                safe_updates[key] = copy.deepcopy(existing_cfg[key])
            elif isinstance(safe_updates[key], dict):
                safe_updates[key]["enabled"] = False

    # 2) حماية المهام الفرعية داخل march_manager
    if isinstance(safe_updates.get("march_manager"), dict):
        new_mm = safe_updates["march_manager"]
        old_mm = existing_cfg.get("march_manager") if isinstance(existing_cfg.get("march_manager"), dict) else {}

        for sub_k in _SIMPLE_MM_KEYS:
            if sub_k not in allowed:
                if sub_k in old_mm:
                    new_mm[sub_k] = copy.deepcopy(old_mm[sub_k])
                elif isinstance(new_mm.get(sub_k), dict):
                    new_mm[sub_k]["enabled"] = False
                if sub_k == "resource_help":
                    if "transport" in old_mm:
                        new_mm["transport"] = copy.deepcopy(old_mm["transport"])
                    elif isinstance(new_mm.get("transport"), dict):
                        new_mm["transport"]["enabled"] = False

        # حماية فصل الوحوش العادية عن وحوش السحاب
        if isinstance(new_mm.get("hunt_monsters"), dict):
            new_hm = new_mm["hunt_monsters"]
            if new_hm.get("enabled") and not _is_hunt_allowed(new_hm, allowed):
                old_hm = old_mm.get("hunt_monsters")
                if isinstance(old_hm, dict):
                    new_mm["hunt_monsters"] = copy.deepcopy(old_hm)
                else:
                    new_hm["enabled"] = False

    return safe_updates
