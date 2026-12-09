# -*- coding: utf-8 -*-
"""
core/bot_cycle.py — منطق دورة البوت وتهيئة المهام القابل للتحديث الساخن (Hot-Reloadable Cycle Logic)
═══════════════════════════════════════════════════════════════════════════════════════════════════════
يفصل هذا الملف منطق التشغيل المتغير (سجل المهام، الإعدادات الافتراضية، قراءة الإعدادات والباقات،
تنفيذ خط أنابيب المهام، فحص الأهلية، واستخراج اللقطة الحية) عن غلاف الاتصالات المستقر في bot_manager.py.

بفضل هذا الفصل، يمكن تعديل أو إضافة مهام أو تعديل شروط الدورة وإعادة تحميل هذا الملف ساخناً
عبر core/hot_reload.py مع 0% انقطاع لأي اتصال TCP حي للقلاع.
"""

from __future__ import annotations

import asyncio
import json
import random
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Set, Tuple

from core.game_client import ConcurrentLoginError
import tasks as _tasks_pkg
from tasks import (
    AllianceTask,
    ArenaTask,
    BuildingTask,
    CityHarvestTask,
    CommandHallTask,
    ConnectionCircuitBreakerError,
    CureWoundedTask,
    DailyQuestTask,
    DailyTrainTask,
    FlowerTask,
    ForgeEquipmentTask,
    HeroTrialTask,
    ImperialMausoleumTask,
    MailRewardsTask,
    MarchManagerTask,
    MaterialSynthesisTask,
    MaterialWorkshopTask,
    MerchantShipTask,
    PalaceRallySpeedupTask,
    PetTask,
    PortTask,
    ResearchTask,
    ShieldTask,
    SkillsTask,
    StaminaTask,
    TrainTask,
    TreasureTask,
    WarMedalTask,
    WatermillTask,
    WonderMerchantTask,
)

# قائمة المهام المسجلة في دورة البوت التلقائية (الترتيب الرسمي المعتمد)
REGISTERED_TASKS: List[Any] = [
    PortTask,
    MailRewardsTask,
    MerchantShipTask,
    ImperialMausoleumTask,
    CityHarvestTask,
    WatermillTask,
    ShieldTask,
    BuildingTask,
    ResearchTask,
    FlowerTask,
    WonderMerchantTask,
    MaterialSynthesisTask,
    MaterialWorkshopTask,
    ForgeEquipmentTask,
    CureWoundedTask,
    AllianceTask,
    WarMedalTask,
    DailyTrainTask,
    PetTask,
    TreasureTask,
    TrainTask,
    ArenaTask,
    HeroTrialTask,
    StaminaTask,
    CommandHallTask,
    MarchManagerTask,
    SkillsTask,
    PortTask,
    DailyQuestTask,
]

# ═════════════════════════════════════════════════════════════════════════════
# خريطة بيانات المهام (Task Metadata: Emoji & Arabic Title)
# ═════════════════════════════════════════════════════════════════════════════

TASK_METADATA: Dict[str, Tuple[str, str]] = {
    "port": ("⚓", "الميناء"),
    "mail_rewards": ("📬", "جوائز البريد"),
    "merchant_ship": ("🚢", "سفينة التجار"),
    "treasure": ("🎰", "عجلة الحظ"),
    "city_harvest": ("🌾", "حصاد الموارد"),
    "train": ("⚔️", "تدريب الجنود"),
    "daily_train": ("⚔️", "التدريب اليومي"),
    "shield": ("🛡️", "درع السلام"),
    "research": ("🔬", "أبحاث الأكاديمية"),
    "building": ("🏰", "طابور البناء"),
    "flower": ("🌸", "بستان الزهور"),
    "wonder_merchant": ("👳", "تاجر العجائب"),
    "imperial_mausoleum": ("🏛️", "الضريح الإمبراطوري"),
    "pet": ("🦅", "الوحش الأليف"),
    "material_synthesis": ("💎", "دمج المواد"),
    "material_workshop": ("🧵", "ورشة المواد"),
    "forge_equipment": ("🔨", "ورشة الحدادة"),
    "cure_wounded": ("🏥", "علاج الجرحى"),
    "alliance": ("🤝", "شؤون التحالف"),
    "war_medal": ("🎖️", "ميدالية الحرب"),
    "arena": ("🏟️", "حلبة الفرسان"),
    "hero_trial": ("🗡️", "محاكمة الأبطال"),
    "stamina": ("⚡", "استهلاك الطاقة"),
    "command_hall": ("🏛️", "قاعة القيادة"),
    "daily_quest": ("📋", "المهام اليومية"),
    "skills": ("⚡", "مهارات اللورد"),
    "watermill": ("🌾", "مكافأة الحقول"),
    "march_manager": ("⚔️", "مدير المسيرات"),
    "palace_rally_speedup": ("🏰", "تسريع حشود القصر"),
}

# المهام التلقائية الإلزامية: تعمل دائماً بدون اشتراط إذن المستخدم ما لم يعطلها صراحة
ALWAYS_AUTO_TASKS: Set[str] = {
    "port",
    "mail_rewards",
    "merchant_ship",
    "daily_sign",
    "city_harvest",
    "imperial_mausoleum",
    "war_medal",
    "daily_quest",
}

# المهام الخلفية الإلزامية المطلقة: تعمل دائماً وبشكل قطعي دون أخذ رأي المستخدم ولا تقبل التعطيل
MANDATORY_CORE_TASKS: Set[str] = {"daily_quest", "port", "mail_rewards"}

DEFAULT_BOT_CONFIG: Dict[str, Any] = {
    "enabled": True,
    "loop_interval_minutes": 40,       # مدة الدورة الافتراضية (40 دقيقة)
    "min_loop_interval_minutes": 40,   # الحد الأدنى لفاصل الدورة (40 دقيقة)
    "max_loop_interval_minutes": 50,   # الحد الأقصى لفاصل الدورة (40 + 10 دقائق عشوائية)
    "task_delay_min_seconds": 1.0,     # الفاصل الأدنى بين المهمة والتي تليها (1 ثانية)
    "task_delay_max_seconds": 3.0,     # الفاصل الأقصى بين المهمة والتي تليها (3 ثوانٍ)
    "reconnect_wait_seconds": 30,      # مدة الانتظار قبل محاولة إعادة الاتصال
    "max_reconnect_attempts": 2,       # الحد الأقصى لمحاولات إعادة الاتصال (لا يزيد عن محاولتين)
    "tasks": {
        "port": {"enabled": True},
        "mail_rewards": {"enabled": True},
        "merchant_ship": {"enabled": True},
        "city_harvest": {"enabled": True},
        "imperial_mausoleum": {"enabled": True},
        "war_medal": {"enabled": True},
        "fountain": {
            "enabled": False,
            "resources": ["food", "wood", "iron", "steel", "mithril", "crystal"],
            "gold_times": 0,
        },
        "daily_train": {
            "enabled": False,
        },
        "train": {
            "enabled": False,
            "levels": {
                "infantry": 0,
                "cavalry": 0,
                "archers": 0,
                "chariots": 0,
            },
            "level": 10,
            "count": "max",
        },
        "shield": {
            "enabled": False,
            "duration": "8h",
            "allow_gold": False,
        },
        "research": {
            "enabled": False,
        },
        "flower": {
            "enabled": False,
            "allow_gold": False,
        },
        "wonder_merchant": {
            "enabled": False,
        },
        "material_synthesis": {
            "enabled": False,
        },
        "forge_equipment": {
            "enabled": False,
            "category": "weapon",
        },
        "cure_wounded": {
            "enabled": False,
            "mode": "daily",
        },
        "pet": {
            "enabled": False,
            "target_pet": 1256,
        },
        "alliance": {
            "enabled": False,
        },
        "building": {
            "enabled": False,
            "upgrade_castle": True,
            "speedup_castle": False,
            "auto_open_chests": True,
            "upgrade_support_buildings": True,
            "target_buildings": {
                "farm": True,
                "sawmill": True,
                "iron_mine": True,
                "quartz_mine": True,
                "hospital": True,
                "military_tent": True,
            },
        },
        "arena": {
            "enabled": False,
            "mode": "daily",
            "arena_type": "kingdom",
            "auto_claim_rewards": True,
        },
        "hero_trial": {
            "enabled": False,
        },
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
        "daily_quest": {
            "enabled": True,
        },
        "watermill": {
            "enabled": False,
            "resources": ["food", "wood", "iron", "silver", "crystal"],
            "types": "all",
        },
        "skills": {
            "enabled": False,
            "target_skills": [],
        },
        "material_workshop": {
            "enabled": False,
            "selected_materials": [200101, 200201, 200301, 200401, 200501, 200601],
        },
        "stamina": {
            "enabled": False,
            "gold_buy_enabled": False,
            "gold_trigger_stamina": 50,
            "gold_buy_stamina_amount": 50,
        },
        "caravan": {
            "enabled": False,
        },
        "palace_rally_speedup": {
            "enabled": False,
            "allow_gold": False,
            "max_speedups_per_rally": 15,
        },
        "march_manager": {
            "enabled": False,
            "max_duration_minutes": 20,
            "wait_interval_sec": 120,
            "gather_speed_buff": {
                "enabled": False,
            },
            "treasure_escort": {
                "enabled": False,
                "free_refresh": True,
            },
            "daily_hunt": {
                "enabled": False,
                "monster_type": "normal",
                "monster_level": 0,
                "auto_downgrade": True,
                "min_energy": 5,
            },
            "daily_gather": {
                "enabled": False,
                "level": 0,
                "max_distance": 120,
            },
            "explore_ruins": {
                "enabled": False,
                "explore_time": 4,
                "formation": 1,
                "max_distance": 120,
            },
            "resource_help": {
                "enabled": False,
                "target_x": 0,
                "target_y": 0,
                "resources": "food,wood,iron",
                "keep_reserve": 0,
                "respect_target_limit": True,
            },
            "hunt_monsters": {
                "enabled": False,
                "monster_type": "normal",
                "monster_level": 0,
                "auto_downgrade": True,
                "min_energy": 10,
            },
            "gather_resources": {
                "enabled": False,
                "resource": "wood",
                "level": 0,
                "max_distance": 120,
            },
        },
    },
}

_INTERVAL_META_KEYS: Set[str] = {
    "tasks",
    "min_loop_interval_minutes",
    "max_loop_interval_minutes",
    "loop_interval_minutes",
}


# ═════════════════════════════════════════════════════════════════════════════
# دوال دورة البوت الحية (Delegated from CastleBot)
# ═════════════════════════════════════════════════════════════════════════════

def is_palace_combat_mode_enabled(bot: Any) -> bool:
    """التحقق الفوري (0-Network) مما إذا كان وضع القتال الصافي للقصر الملكي مفعّلاً ومسموحاً للقلعة."""
    if not getattr(bot, "_access_valid", True):
        return False
    allowed = getattr(bot, "_allowed_tasks", None)
    if allowed is not None and "palace_rally_speedup" not in allowed:
        return False
    cfg = getattr(bot, "config", None) or {}
    tasks_cfg = cfg.get("tasks") if isinstance(cfg.get("tasks"), dict) else {}
    p_cfg = tasks_cfg.get("palace_rally_speedup") or cfg.get("palace_rally_speedup")
    return isinstance(p_cfg, dict) and bool(p_cfg.get("enabled", False))


def reload_config_from_db(bot: Any, *, trigger_wake: bool = True) -> None:
    """إعادة تحميل إعدادات وتفضيلات الحساب والباقة المحدثة من قاعدة البيانات بداية كل دورة."""
    try:
        import core.database as db
        import core.user_tasks as user_tasks_mod

        prev_palace_enabled = is_palace_combat_mode_enabled(bot)
        prev_tasks_cfg = (bot.config or {}).get("tasks") if isinstance(getattr(bot, "config", None), dict) else {}
        prev_palace_cfg = dict(prev_tasks_cfg.get("palace_rally_speedup") or {}) if isinstance(prev_tasks_cfg, dict) else {}

        c_data = (
            db.get_castle_by_id(bot.castle_id)
            if getattr(bot, "castle_id", None)
            else None
        ) or db.get_castle_by_id(bot.email)
        if not c_data:
            return

        raw_interval = c_data.get("loop_interval")
        if raw_interval is not None:
            bot.loop_interval_minutes = db.normalize_loop_interval(raw_interval)
            bot.config["loop_interval_minutes"] = bot.loop_interval_minutes
            bot.config["min_loop_interval_minutes"] = bot.loop_interval_minutes
            bot.config["max_loop_interval_minutes"] = bot.loop_interval_minutes + 10

        if not c_data.get("config"):
            return
        saved_cfg = (
            c_data["config"]
            if isinstance(c_data["config"], dict)
            else json.loads(c_data["config"])
        )
        if not isinstance(saved_cfg, dict):
            return

        tasks_cfg = bot.config.setdefault("tasks", {})
        if "tasks" in saved_cfg and isinstance(saved_cfg["tasks"], dict):
            tasks_cfg.update(saved_cfg["tasks"])

        known_task_keys = set(DEFAULT_BOT_CONFIG.get("tasks", {}).keys()) | {"march_manager"}
        for t_name in known_task_keys:
            if t_name in saved_cfg:
                tasks_cfg[t_name] = saved_cfg[t_name]

        tasks_cfg.setdefault("daily_quest", {"enabled": True})
        tasks_cfg.setdefault("mail_rewards", {"enabled": True})

        skip_root_keys = (known_task_keys - {"march_manager"}) | _INTERVAL_META_KEYS
        for k, v in saved_cfg.items():
            if k not in skip_root_keys:
                bot.config[k] = v

        # فلترة المهام المسموحة وفق صلاحيات المستخدم (بداية كل دورة فقط دون تعديل DB)
        is_access_valid, access_reason, allowed_tasks = db.get_castle_effective_access(
            getattr(bot, "castle_id", None) or bot.email
        )
        bot._access_valid = is_access_valid
        bot._access_reason = access_reason
        bot._allowed_tasks = allowed_tasks
        if allowed_tasks is not None:
            bot.config = user_tasks_mod.apply_allowed_tasks_to_runtime_config(bot.config, allowed_tasks)

        if trigger_wake and getattr(bot, "is_running", False) and hasattr(bot, "wake_now"):
            now_palace_enabled = is_palace_combat_mode_enabled(bot)
            now_tasks_cfg = (bot.config or {}).get("tasks") if isinstance(getattr(bot, "config", None), dict) else {}
            now_palace_cfg = dict(now_tasks_cfg.get("palace_rally_speedup") or {}) if isinstance(now_tasks_cfg, dict) else {}
            if (now_palace_enabled != prev_palace_enabled and (now_palace_enabled or getattr(bot, "conn", None) is not None)) or (now_palace_enabled and now_palace_cfg != prev_palace_cfg):
                bot.wake_now()
    except Exception:
        pass


def get_live_info(bot: Any) -> Dict[str, Any]:
    """استخراج بيانات التشغيل اللحظية الحية في الذاكرة (لربطها بـ api_server و bot_engine)."""
    now = time.time()
    uptime_sec = int(now - bot.start_time) if bot.start_time > 0 else 0

    conn_alive = bool(bot.conn and getattr(bot.conn, "is_connected", False))
    is_other = bool(
        (bot.conn and getattr(bot.conn, "is_other_device", False))
        or (bot.conn_state == "disconnected" and "جهاز آخر" in str(bot.status_message or ""))
    )
    if is_other:
        live_category = "other_login"
    elif bot.conn_state == "waiting":
        live_category = "waiting"
    elif bot.conn_state == "reconnecting":
        live_category = "reconnecting"
    elif bot.conn_state in ("connected", "running"):
        live_category = "running"
    else:
        live_category = "starting"

    conn_info = getattr(bot.conn, "active_connection_info", None) if bot.conn else None
    if isinstance(conn_info, dict) and conn_info:
        real_ip_type = str(conn_info.get("type") or ("socks5" if conn_info.get("is_proxied") else "direct"))
        real_ip = str(conn_info.get("real_ip") or "")
        socket_peer = str(conn_info.get("peer") or "")
        is_proxied = bool(conn_info.get("is_proxied"))
    elif bot._last_proxy_url:
        try:
            raw_ip = bot._last_proxy_url.split("@")[-1].split(":")[0]
        except Exception:
            raw_ip = ""
        real_ip_type = "socks5"
        real_ip = raw_ip
        socket_peer = raw_ip
        is_proxied = True
    else:
        real_ip_type = "direct"
        try:
            import proxy as proxy_pkg
            if proxy_pkg.is_proxy_enabled():
                mapped = proxy_pkg.get_proxy_ip_for_email(bot.email)
                if mapped:
                    real_ip_type = "socks5"
                    real_ip = mapped
                    is_proxied = True
                else:
                    real_ip = "direct"
                    is_proxied = False
            else:
                real_ip = proxy_pkg.get_server_public_ip()
                is_proxied = False
        except Exception:
            real_ip = "direct"
            is_proxied = False
        socket_peer = ""

    live_skin = None
    if bot.conn and getattr(bot.conn, "init_data", None):
        try:
            import core.castle_skin as castle_skin_mod
            live_skin = castle_skin_mod.resolve_castle_skin_model(bot.conn.init_data)
        except Exception:
            live_skin = None

    return {
        "castle_id": bot.castle_id or bot.email,
        "email": bot.email,
        "user_id": bot.user_id,
        "user_email": bot.user_email,
        "conn_state": bot.conn_state,
        "live_category": live_category,
        "status_message": bot.status_message,
        "is_running": bot.is_running,
        "is_stopped": not bot.is_running and bot.conn_state in ("stopped", "error", "sealed"),
        "is_connection_alive": conn_alive,
        "is_live_socket": conn_alive,
        "is_sealed": bot.is_sealed,
        "is_password_error": bot.is_password_error,
        "seal_type": bot.seal_type,
        "seal_reason": bot.seal_reason,
        "castle_skin": live_skin,
        "uptime_seconds": uptime_sec,
        "start_time": bot.start_time,
        "iteration": bot.iteration,
        "loop_interval_minutes": getattr(bot, "loop_interval_minutes", 40),
        "next_run_time": bot.next_run_time,
        "last_kick_reason": bot.last_kick_reason,
        "last_activity": datetime.fromtimestamp(bot.last_activity_time).strftime("%H:%M:%S") if bot.last_activity_time else None,
        "real_ip": real_ip,
        "proxy_ip": real_ip,
        "real_ip_type": real_ip_type,
        "socket_peer": socket_peer,
        "is_proxied": is_proxied,
        "gate_info": {
            "uid": bot.creds.uid if bot.creds else None,
            "kingdom_id": bot.creds.kingdom_id if bot.creds else None,
            "server_name": bot.creds.server_name if bot.creds else None,
            "gate_ip": bot.creds.gate_ip if bot.creds else None,
        } if bot.creds else None,
        "reconnect_attempt": bot.reconnect_attempt,
        "max_reconnect_attempts": int(bot.config.get("max_reconnect_attempts") or DEFAULT_BOT_CONFIG.get("max_reconnect_attempts", 2)),
    }


def sync_live_data_to_db(bot: Any) -> None:
    """استخراج فوري (0 استهلاك شبكي) للموارد والصورة والبيانات وحفظها في SQLite."""
    if not bot.conn or not getattr(bot.conn, "init_data", None):
        return
    try:
        data = bot.conn.init_data
        lord = data.get("lordInfoCtrl", {})
        base = (lord.get("base") or {}) if isinstance(lord, dict) else {}
        fc = (lord.get("fcInfo") or {}) if isinstance(lord, dict) else {}
        city = data.get("cityCtrl", {})
        res_raw = city.get("resList", {}) or city.get("reslist", {}) if isinstance(city, dict) else {}
        safe_raw = city.get("saferes", {}) if isinstance(city, dict) else {}

        gold = int(base.get("gold", 0))
        food = int(float(res_raw.get("1002", res_raw.get("food", 0))))
        wood = int(float(res_raw.get("1003", res_raw.get("wood", 0))))
        iron = int(float(res_raw.get("1004", res_raw.get("iron", 0))))
        steel = int(float(res_raw.get("1006", res_raw.get("steel", 0))))
        mithril = int(float(res_raw.get("1005", res_raw.get("mithril", 0))))
        crystal = int(float(res_raw.get("1027", res_raw.get("crystal", 0))))
        stamina = int(base.get("health", 100))

        safe_food = int(float(safe_raw.get("1002", 0)))
        safe_wood = int(float(safe_raw.get("1003", 0)))
        safe_iron = int(float(safe_raw.get("1004", 0)))
        safe_silver = int(float(safe_raw.get("1005", 0)))
        safe_crystal = int(float(safe_raw.get("1027", 0)))

        resources = {
            "food": food,
            "wood": wood,
            "iron": iron,
            "silver": mithril,
            "mithril": mithril,
            "steel": steel,
            "crystal": crystal,
            "diamond": crystal,
            "gold": gold,
            "stamina": stamina,
            "unprotected_food": max(0, food - safe_food),
            "unprotected_wood": max(0, wood - safe_wood),
            "unprotected_iron": max(0, iron - safe_iron),
            "unprotected_silver": max(0, mithril - safe_silver),
            "unprotected_diamond": max(0, crystal - safe_crystal),
            "safe_food": safe_food,
            "safe_wood": safe_wood,
            "safe_iron": safe_iron,
            "safe_silver": safe_silver,
            "safe_diamond": safe_crystal,
        }

        c_lv = int(city.get("level", 1) or 1) if isinstance(city, dict) else 1
        blist = city.get("blist", []) if isinstance(city, dict) else []
        if isinstance(blist, list):
            for b in blist:
                if isinstance(b, dict):
                    binfo = b.get("binfo") if isinstance(b.get("binfo"), dict) else b
                    if str(binfo.get("bid", "")) == "101":
                        c_lv = int(binfo.get("lv", c_lv))
                        break

        power = int(fc.get("totalFc", 0) or base.get("power", 0) or base.get("totalFc", 0))

        cinfo = city.get("cinfo", {}) if isinstance(city, dict) else {}
        pos = cinfo.get("pos", {}) if isinstance(cinfo, dict) else {}
        coord_x = int(pos.get("x", 0)) if pos.get("x") else 0
        coord_y = int(pos.get("y", 0)) if pos.get("y") else 0

        lord_name = base.get("nickName") or base.get("name") or f"قلعة {bot.email.split('@')[0]}"
        alliance = data.get("allianceCtrl", {}) if isinstance(data.get("allianceCtrl"), dict) else {}
        alliance_info = alliance.get("allianceInfo", {}) if isinstance(alliance.get("allianceInfo"), dict) else {}
        alliance_prop = alliance_info.get("property", {}) if isinstance(alliance_info.get("property"), dict) else {}
        alliance_name = (
            alliance_prop.get("name")
            or alliance.get("allianceName")
            or base.get("alliancename")
            or ""
        )

        import core.castle_skin as castle_skin_mod
        castle_skin = castle_skin_mod.resolve_castle_skin_model(data, castle_level=c_lv)

        castle_info = {
            "lord_name": lord_name,
            "castle_name": f"قلعة {lord_name}",
            "castle_level": c_lv,
            "lord_level": int(base.get("level", 1)),
            "power": power,
            "lord_power": power,
            "gold": gold,
            "imageId": base.get("imageId", ""),
            "avatar": base.get("avatar", ""),
            "castle_skin": castle_skin,
            "server_id": bot.creds.kingdom_id if bot.creds else None,
            "alliance_name": alliance_name,
            "coordinates": {"x": coord_x, "y": coord_y},
            "coord_x": coord_x,
            "coord_y": coord_y,
            "uid": bot.creds.uid if bot.creds else None,
        }

        import core.database as db
        db.update_castle_live_snapshot(
            bot.email,
            resources=resources,
            castle_info=castle_info,
            castle_name=f"قلعة {lord_name}",
        )
        bot.log(f"📊 [الذاكرة الحية] تم تحديث بيانات وموارد وصورة القلعة ({lord_name} - Lv.{c_lv}) في قاعدة البيانات.")
    except Exception as e:
        bot.log(f"⚠️ خطأ أثناء حفظ لقطة الذاكرة الحية: {e}")


async def execute_palace_combat_mode(bot: Any, *, force_sync_status: bool = True) -> str:
    """
    وضع القتال الصافي لحرب القصر الملكي (Palace-Only Combat Mode) مع الكشف الذكي لحالة الحدث:
      - يتحقق مرة واحدة عبر CMD 1050/5 (للقلاع المفعّلة فيها المهمة فقط) هل الحدث نشط أو يبدأ خلال ≤ 15 دقيقة.
      - إذا كان الحدث مغلقاً وأكثر من 15 دقيقة على بدايته -> يحفظ موعد الاستيقاظ المقصّر ويعيد "skipped_peace"
        لتشغيل المهام الدورية العادية دون تعليق القلعة.
      - إذا كان الحدث نشطاً أو خلال ≤ 15 دقيقة أو تعذر رد 1050/5 (Fail-Safe) -> يدخل المراقبة الحية
        ويخرج تلقائياً ("war_ended") فور انتهاء الحدث عبر إشعار 300 مع بقاء الزر مفعّلاً للحدث القادم.
    """
    cb_err_cls = getattr(_tasks_pkg, "ConnectionCircuitBreakerError", ConnectionCircuitBreakerError)
    wake_ev = getattr(bot, "_wake_event", None)
    if wake_ev is not None:
        wake_ev.clear()

    task_cls = getattr(_tasks_pkg, "PalaceRallySpeedupTask", PalaceRallySpeedupTask)
    task_instance = task_cls(bot.conn, bot.log, bot.config)

    # فحص حالة حرب القصر مرة واحدة للجلسة (بدون استعلام مكرر إذا سبق فحصها في نفس الدورة)
    km = task_instance.get_ctrl("kingdomMapCtrl")
    already_synced = isinstance(km, dict) and km.get("kingWarSyncedAt") is not None
    if force_sync_status or not already_synced:
        await task_instance.sync_kingdom_war_status_once()

    decision, wake_at, ready_reason = task_instance.evaluate_palace_war_readiness()
    if decision == "normal":
        bot._palace_next_wake_ts = wake_at
        bot.log(f"🕊️ [القصر] {ready_reason} — تنفيذ المهام الدورية العادية.")
        return "skipped_peace"

    bot._palace_next_wake_ts = None
    bot._set_state("connected", "⚔️ مراقبة حشود القصر الحية (وضع القتال الصافي)")
    bot.log(f"🏰 [وضع القتال الصافي] {ready_reason} — تعليق المهام الدورية وتكريس الاتصال الحي للقصر الملكي...")

    def _check_still_enabled() -> bool:
        reload_config_from_db(bot, trigger_wake=False)
        if not getattr(bot, "_access_valid", True):
            return False
        eligible, block_reason = check_cycle_eligibility(bot)
        if not eligible:
            bot.log(f"🛑 [القصر] {block_reason}")
            return False
        return is_palace_combat_mode_enabled(bot)

    exit_reason = "disabled"
    try:
        res = await task_instance.run_live_watch(bot, _check_still_enabled)
        if res and isinstance(res.data, dict) and res.data.get("exit_reason"):
            exit_reason = str(res.data["exit_reason"])
        emoji, title = TASK_METADATA.get("palace_rally_speedup", ("🏰", "تسريع حشود القصر"))
        msg = f": {res.message}" if res and res.message else ""
        bot.log_brief(f"{emoji} [{bot.short_name}] {title}{msg} ✅")
    except (ConcurrentLoginError, cb_err_cls, asyncio.CancelledError):
        raise
    except Exception as exc:
        emoji, title = TASK_METADATA.get("palace_rally_speedup", ("🏰", "تسريع حشود القصر"))
        bot.log_brief(f"{emoji} [{bot.short_name}] {title}: خطأ ({exc}) ❌")
    finally:
        if bot.conn and getattr(bot.conn, "is_connected", False):
            sync_live_data_to_db(bot)
    return exit_reason


async def execute_tasks(bot: Any) -> None:
    """تشغيل كافة المهام المسجلة في REGISTERED_TASKS تلقائياً وفق إعدادات القلعة وصلاحيات المستخدم."""
    reload_config_from_db(bot, trigger_wake=False)
    if not getattr(bot, "_access_valid", True):
        stop_msg = getattr(bot, "_access_reason", "") or "اشتراك الحساب غير سارٍ حالياً"
        bot.log(f"🔒 [الاشتراك] {stop_msg} — إيقاف الدورة بأمان.")
        bot.is_running = False
        bot._set_state("idle", stop_msg)
        return

    if is_palace_combat_mode_enabled(bot):
        mode_exit = await execute_palace_combat_mode(bot, force_sync_status=True)
        if mode_exit == "disabled":
            return
        # إذا كان الحدث مغلقاً (skipped_peace) أو انتهى للتو (war_ended) -> متابعة المهام الدورية العادية فوراً
        if not bot.conn or not getattr(bot.conn, "is_connected", False):
            return

    bot.log("⚡ [المهام] بدء دورة الفحص والتنفيذ...")
    tasks_config = bot.config.get("tasks", {})
    allowed_tasks = getattr(bot, "_allowed_tasks", None)
    task_delay_min = float(bot.config.get("task_delay_min_seconds", 1.0))
    task_delay_max = float(bot.config.get("task_delay_max_seconds", 3.0))
    executed_count = 0
    cb_err_cls = getattr(_tasks_pkg, "ConnectionCircuitBreakerError", ConnectionCircuitBreakerError)

    for task_cls in list(REGISTERED_TASKS):
        t_name = getattr(task_cls, "name", task_cls.__name__)
        is_auto = t_name in ALWAYS_AUTO_TASKS
        alias = getattr(task_cls, "alias", "")
        t_cfg = tasks_config.get(t_name) or (tasks_config.get(alias) if alias else None) or bot.config.get(t_name) or {}

        if t_name in MANDATORY_CORE_TASKS or (alias and alias in MANDATORY_CORE_TASKS):
            is_user_enabled = True
        elif allowed_tasks is not None and not is_auto and t_name != "march_manager" and t_name not in allowed_tasks:
            bot.log(f"🔒 [{t_name}] تم التخطي (غير متاحة في اشتراكك الحالي).")
            continue
        else:
            default_enabled = True if is_auto else False
            is_user_enabled = t_cfg.get("enabled", default_enabled)

        if not is_user_enabled:
            bot.log(f"⏭️ [{t_name}] تم التخطي (معطلة وفق رغبة المستخدم في الإعدادات).")
            continue

        if not bot.conn or not getattr(bot.conn, "is_connected", False):
            bot.log(f"⚡ [قاطع الاتصال] تم رصد انقطاع الاتصال قبل بدء مهمة [{t_name}] — تفعيل قاطع الاتصال وإيقاف دورة المهام فوراً.")
            raise cb_err_cls(f"انقطع الاتصال بالبوابة قبل تنفيذ مهمة [{t_name}]")

        if executed_count > 0 and task_delay_max > 0:
            delay_sec = round(random.uniform(task_delay_min, task_delay_max), 2)
            await asyncio.sleep(delay_sec)

        task_instance = None
        res = None
        try:
            task_instance = task_cls(bot.conn, bot.log, t_cfg)
            res = await task_instance.safe_execute()
            executed_count += 1
            emoji, title = TASK_METADATA.get(t_name, ("📌", t_name))
            short_acc = bot.short_name
            if res.skipped:
                msg = f": {res.message}" if res.message else ""
                bot.log_brief(f"{emoji} [{short_acc}] {title}{msg} ⏭️")
            elif res.success:
                msg = f": {res.message}" if res.message else ""
                bot.log_brief(f"{emoji} [{short_acc}] {title}{msg} ✅")
            else:
                msg = f": {res.message}" if res.message else ""
                bot.log_brief(f"{emoji} [{short_acc}] {title}{msg} ❌")
        except ConcurrentLoginError:
            raise
        except cb_err_cls:
            emoji, title = TASK_METADATA.get(t_name, ("📌", t_name))
            bot.log_brief(f"⚡ [{bot.short_name}] قاطع الاتصال: انقطع الاتصال أثناء {title} — إيقاف دورة المهام فوراً 🔌")
            raise
        except Exception as e:
            emoji, title = TASK_METADATA.get(t_name, ("📌", t_name))
            bot.log_brief(f"{emoji} [{bot.short_name}] {title}: خطأ ({e}) ❌")
        finally:
            task_instance = None
            res = None

        if not bot.conn or not getattr(bot.conn, "is_connected", False):
            bot.log(f"🛑 [المهام] قاطع الاتصال: انقطع الاتصال أثناء تنفيذ [{t_name}] — إيقاف باقي دورة المهام فوراً.")
            if bot.conn and getattr(bot.conn, "is_other_device", False):
                raise ConcurrentLoginError("تم رصد تسجيل دخول للقلعة من جهاز آخر (KICK / Concurrent Login)")
            raise cb_err_cls(f"انقطع الاتصال بالبوابة أثناء تنفيذ مهمة [{t_name}]")

    bot.log("✓ [المهام] اكتملت الدورة بنجاح.")
    sync_live_data_to_db(bot)

    # في حال تم تفعيل وضع القصر الملكي أو دخل الوقت نافذة الاستعداد (15د) أثناء الدورة العادية، انتقل فوراً على نفس المقبس
    reload_config_from_db(bot, trigger_wake=False)
    if (
        getattr(bot, "_access_valid", True)
        and is_palace_combat_mode_enabled(bot)
        and bot.conn
        and getattr(bot.conn, "is_connected", False)
    ):
        await execute_palace_combat_mode(bot, force_sync_status=False)


def check_cycle_eligibility(bot: Any) -> Tuple[bool, str]:
    """فحص محلي في بداية كل دورة (0-Network) لصلاحية القلعة والاشتراك والحظر والحد الأقصى للقلاع."""
    try:
        import core.database as db

        c_data = (
            db.get_castle_by_id(bot.castle_id)
            if getattr(bot, "castle_id", None)
            else None
        ) or db.get_castle_by_id(bot.email)

        if c_data is None:
            if getattr(bot, "castle_id", None):
                return False, "توقف تلقائياً: تم حذف القلعة من النظام"
            if not getattr(bot, "user_id", None):
                return True, ""
        else:
            if not c_data.get("is_active"):
                return False, "توقف تلقائياً: هذه القلعة مجمدة أو غير مفعلة حالياً"
            if str(c_data.get("state") or "").strip().lower() in ("pending", "rejected"):
                return False, "توقف تلقائياً: هذه القلعة معلّقة أو مرفوضة من الإدارة"

        owner_uid = str((c_data.get("user_id") if c_data else None) or getattr(bot, "user_id", "") or "").strip()
        if owner_uid:
            valid, reason = db.check_user_subscription_db(owner_uid)
            if not valid:
                return False, f"توقف تلقائياً: {reason}"

            if bot._manager is not None:
                owner = db.get_user(owner_uid)
                if owner and not db._is_admin_account(owner):
                    max_allowed = max(0, int(owner.get("max_castles") or 0))
                    owner_castles = db.get_user_castles_summary(owner_uid)
                    owner_emails = {
                        str(oc.get("email") or "").strip().lower()
                        for oc in owner_castles if oc.get("email")
                    }
                    owner_cids = {
                        str(oc.get("castle_id") or "").strip()
                        for oc in owner_castles if oc.get("castle_id")
                    }
                    self_email = str(bot.email or "").strip().lower()
                    self_cid = str(getattr(bot, "castle_id", "") or "").strip()
                    running_other_count = 0

                    for b_em, b in list(bot._manager.bots.items()):
                        if b is bot:
                            continue
                        norm_em = str(b_em or "").strip().lower()
                        b_cid = str(getattr(b, "castle_id", "") or "").strip()
                        if norm_em == self_email or (b_cid and self_cid and b_cid == self_cid):
                            continue
                        b_uid = str(getattr(b, "user_id", "") or "").strip()
                        belongs_to_owner = (
                            (b_uid and b_uid == owner_uid)
                            or norm_em in owner_emails
                            or (b_cid and b_cid in owner_cids)
                        )
                        if not belongs_to_owner:
                            continue
                        task = bot._manager.tasks.get(b_em)
                        if getattr(b, "is_running", False) or (task and not task.done()):
                            running_other_count += 1

                    if running_other_count >= max_allowed:
                        return False, f"توقف تلقائياً: وصلت للحد الأقصى من القلاع المسموح بها في باقتك ({max_allowed})"

        return True, ""
    except Exception as e:
        bot.log(f"⚠️ تعذر التحقق من أهلية الاشتراك في بداية الدورة: {e}")
        return True, ""
