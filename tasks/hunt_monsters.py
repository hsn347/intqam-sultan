# -*- coding: utf-8 -*-
"""
مهمة صيد الوحوش العادية والسحابية (HuntMonstersTask) — تعمل عبر MarchManagerTask وترث دواله بالكامل.

تدعم وضعين للتشغيل (يُحددان عبر config["mode"] أو --mode في الطرفية):
  1. mode="daily_tasks" : إنجاز مهمة الهجوم على الوحوش في النشاط اليومي، بحيث يرسل البوت
     العدد المتبقي فقط لإكمال المهمة اليومية (مع خصم فيالق الوحوش النشطة بالخارج حالياً،
     والانتظار دقيقتين إذا كانت الفيالق الشاغرة أقل من العدد المتبقي لإكمال الباقي).
  2. mode="hunt"        : هجوم لا نهائي ذكي على الوحوش العادية (1..40) أو السحابية (41..50)،
     ينتظر دقيقتين (120ث) عند نفاد الفيالق أو نقص الجنود *فقط* إذا كان هناك فيلق وحوش نشط
     بالخارج، ويخرج فوراً في أي من الحالات التالية:
       - انتهاء مهلة مدير المسيرات الكلية (self.max_duration_seconds() = 20 دقيقة افتراضياً).
       - انخفاض طاقة اللورد عن 10 (lordInfoCtrl["base"]["health"] < 10).
       - عدم العثور على وحش بالنوع والمستوى المحدد.
       - عجز القلعة عن بلوغ الحد الأدنى للقوة (عتبة 1.0x، بسقف تعبئة 2.0x) بسبب ضيق سعة الفيلق أو إغلاق المستوى.
       - نقص الجنود أو نفاد الفيالق مع عدم وجود أي فيلق وحوش نشط بالخارج (أي كل الفيالق
         التي بالخارج هي جمع موارد أو استكشاف أطلال أو حراسة كنز أو لا توجد فيالق).

أمثلة الاختبار المباشر من الطرفية:
  python tasks/hunt_monsters.py --email beetoo3@hotmail.com --mode daily_tasks --monster-type normal --level 15 --dry-run
  python tasks/hunt_monsters.py --email beetoo3@hotmail.com --mode hunt --monster-type normal --level 15
  python tasks/hunt_monsters.py --email beetoo3@hotmail.com --mode hunt --monster-type nebula --level 41 --dry-run
"""
from __future__ import annotations

import argparse
import asyncio
import inspect
import json
import os
import random
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from tasks.base_task import ConnectionCircuitBreakerError, TaskResult
from tasks.march_manager import MarchManagerTask

# ---------------------------------------------------------------------------
# ثوابت بروتوكول الهجوم على الوحوش الرسمية (worldMapFunction.lua, mapDef.lua)
# ---------------------------------------------------------------------------
MONSTER_ATTACK_MOVE_LINE_TYPE = 1   # gMapMoveLineType.moveLineTypeAttackLord (worldMapFunction.lua:294)
MONSTER_ATTACK_MATRIX_TYPE = 1      # gMapMoveLineMatrixType.moveLineMatrixTypeTroop (mapDef.lua:411)
SERVER_QUEUE_TYPE_KILL_NPC = 1      # gMapMoveLineServerType.moveLineTypeKillNpc (mapDef.lua:322)

MAP_TYPE_NORMAL_NPC = 6             # gMapObjTypeDef.mapObjTypeNpc (mapDef.lua:10)
MAP_TYPE_NEBULA_NPC = 56            # gMapObjTypeDef.nebulaNpc (mapDef.lua:56)

DEFAULT_COMBAT_MIN_WIN_RATIO = 1.0  # الحد الأدنى المقبول لنسبة القوة للهجوم دون النزول لمستوى أضعف
DEFAULT_COMBAT_MAX_WIN_RATIO = 2.0  # السقف الأعلى لتعبئة الجيش مقابل قوة الوحش
MIN_LORD_ENERGY = 10                # الخروج الفوري إذا كانت طاقة اللورد أقل من 10
DEFAULT_WAIT_INTERVAL_SEC = 120.0   # انتظار دقيقتين عند انشغال فيالق الوحوش
MIN_REMAINING_TIME_FOR_WAIT_SEC = 15.0
MAX_FIXED_SOLDIERS = 50_000_000     # أقصى قيمة مقبولة لخاصية «عدد الجنود المحدد»

DAILY_MONSTER_TASK_KEYS: Tuple[str, ...] = (
    "kill_monster",
    "attack_monster",
    "hunt_monster",
    "kill_monsters",
    "monster",
    "kill_npc",
)


def _format_hhmmss(seconds: int) -> str:
    secs = max(0, int(seconds))
    h, rem = divmod(secs, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


class HuntMonstersTask(MarchManagerTask):
    """
    مهمة صيد الوحوش المستقلة (العادية والسحابية):
    ترث من MarchManagerTask وتستدعي دواله مباشرة:
      - search_best_monster
      - build_combat_army_formation
      - has_available_march / get_available_marches_count
      - get_daily_march_tasks_status
      - _iter_my_active_queues / _get_castle_coords_and_kingdom
      - max_duration_seconds
      - confirm_target / release_target
    """

    name: str = "hunt_monsters"
    alias: str = "hunt"

    def __init__(
        self,
        conn: Any,
        log_func: Optional[Callable[[str], None]] = None,
        config: Optional[Dict[str, Any]] = None,
    ):
        if isinstance(log_func, dict) and config is None:
            config = log_func
            log_func = None
        super().__init__(conn, log_func, config)
        self.name = "hunt_monsters"

    # ------------------------------------------------------------------
    # أدوات مساعدة داخلية (0-Network)
    # ------------------------------------------------------------------

    @staticmethod
    def _safe_int(val: Any, default: int = 0) -> int:
        try:
            return int(float(val))
        except Exception:
            return default

    def _get_mode(self) -> str:
        raw = str(self.config.get("mode", "hunt")).strip().lower()
        if raw in ("daily", "daily_tasks", "daily_quest", "يومي", "النشاط_اليومي"):
            return "daily_tasks"
        return "hunt"

    def _get_monster_type(self) -> str:
        raw = str(self.config.get("monster_type", "normal")).strip().lower()
        if raw in ("nebula", "nebula_monster", "cloud", "سحابي", "سحابية"):
            return "nebula"
        return "normal"

    def _get_target_type_key(self, monster_type: str) -> str:
        """مفتاح النوع المستخدم في build_combat_army_formation و exclude_manager."""
        return "nebula_monster" if monster_type == "nebula" else "monster"

    @staticmethod
    def _protocol_monster_type_for_level(level: int) -> str:
        """تحديد البروتوكول الرسمي تلقائياً حسب مستوى الوحش: 1..40 عادي (mapType=6)، 41..50 سحابي (mapType=56)."""
        return "nebula" if int(level) >= 41 else "normal"

    @staticmethod
    def _monster_type_label(monster_type: str) -> str:
        return "الوحوش السحابية" if monster_type == "nebula" else "الوحوش العادية"

    def _resolve_live_target_ceiling(
        self,
        allow_nebula: bool,
        requested_cap: Optional[int],
    ) -> Tuple[int, Dict[str, Any]]:
        """
        حساب السقف الأعلى المفتوح فعلياً من الذاكرة الحية (0-Network) على السلم الموحّد 1..50:
          - allow_nebula=False (الوحوش العادية أو النشاط اليومي): سقف 1..40.
          - allow_nebula=True  (بطاقة وحوش السحاب): سلم موحّد 1..50 (ينزل تلقائياً إلى <= 40 عند أي مانع للسحاب).
        """
        info = self.get_unified_monster_unlock_info(allow_nebula=allow_nebula)
        if not info.get("castle_unlocked", True):
            return 0, info
        max_cap = 50 if allow_nebula else 40
        unlocked_max = max(1, min(max_cap, self._safe_int(info.get("max_allowed_level"), max_cap)))
        if requested_cap is None:
            return unlocked_max, info
        clamped_req = max(1, min(max_cap, int(requested_cap)))
        return min(clamped_req, unlocked_max), info

    def get_lord_energy(self) -> Optional[int]:
        """قراءة طاقة اللورد الحية من الذاكرة (lordInfoCtrl.base.health) بدون شبكة."""
        snap = self._get_live_snapshot()
        lord_ctrl = snap.get("lordInfoCtrl")
        if not isinstance(lord_ctrl, dict):
            return None
        base = lord_ctrl.get("base")
        if not isinstance(base, dict) or "health" not in base:
            return None
        return self._safe_int(base.get("health"), 0)

    def _count_active_monster_marches(self) -> int:
        """
        عدّ فيالق الهجوم على الوحوش النشطة حالياً بالخارج (ذاهبة أو عائدة) من الذاكرة الحية.
        في سورس اللعبة (worldMapFunction.lua:497-498): كل من الوحوش العادية (6) والسحابية (56)
        تعمل تحت queueType == 1 (moveLineTypeKillNpc) وعند العودة تصبح queueType == 10 مع الأصل في from.
        """
        count = 0
        npc_map_types = (str(MAP_TYPE_NORMAL_NPC), str(MAP_TYPE_NEBULA_NPC))
        for q, _ in self._iter_my_active_queues():
            q_type = self._safe_int(q.get("queueType") if q.get("queueType") is not None else q.get("type"), -1)
            org_q_type = self._safe_int(q.get("orgQueueType"), -1)
            if q_type == SERVER_QUEUE_TYPE_KILL_NPC or (q_type == 10 and org_q_type == SERVER_QUEUE_TYPE_KILL_NPC):
                count += 1
                continue
            matched_npc = False
            for loc_key in ("to", "from"):
                loc_info = q.get(loc_key) if isinstance(q.get(loc_key), dict) else {}
                if str(loc_info.get("mapType") or "") in npc_map_types:
                    matched_npc = True
                    break
                loc_id = str(loc_info.get("id") or (q.get("toId") if loc_key == "to" else "") or "")
                if loc_id:
                    parts = loc_id.split("-")
                    if len(parts) >= 3 and parts[2] in npc_map_types:
                        matched_npc = True
                        break
            if matched_npc:
                count += 1
        return count

    def _has_active_monster_march(self) -> bool:
        """هل يوجد فيلق وحوش نشط بالخارج حالياً (وليس جمعاً أو أطلالاً أو حراسة كنز)؟"""
        return self._count_active_monster_marches() > 0

    def _get_daily_monster_remaining(self) -> Tuple[bool, int, str]:
        """
        فحص حالة مهمة قتل الوحوش في النشاط اليومي (0-Network).
        يعيد: (is_done, remaining_count, summary_text)
        """
        try:
            daily_status = self.get_daily_march_tasks_status()
        except Exception:
            daily_status = {}

        if not isinstance(daily_status, dict) or not daily_status:
            return True, 0, "لا توجد بيانات نشاط يومي متاحة لهذه القلعة."

        matched_info: Optional[Dict[str, Any]] = None
        for key in DAILY_MONSTER_TASK_KEYS:
            if isinstance(daily_status.get(key), dict):
                matched_info = daily_status[key]
                break
        if matched_info is None:
            for k, v in daily_status.items():
                if isinstance(v, dict) and ("monster" in str(k).lower() or "npc" in str(k).lower()):
                    matched_info = v
                    break

        if not matched_info or matched_info.get("available") is False:
            return True, 0, "مهمة الهجوم على الوحوش غير متوفرة في النشاط اليومي لهذه القلعة."

        done = bool(matched_info.get("done") or matched_info.get("completed"))
        if done:
            return True, 0, "مهمة قتل الوحوش اليومية منجزة بالفعل."

        if "remaining" in matched_info:
            rem = max(0, self._safe_int(matched_info.get("remaining"), 0))
        else:
            target = self._safe_int(matched_info.get("target") or matched_info.get("max") or 1, 1)
            current = self._safe_int(matched_info.get("current") or matched_info.get("progress") or 0, 0)
            rem = max(0, target - current)

        if rem <= 0:
            return True, 0, "مهمة قتل الوحوش اليومية منجزة بالفعل."
        return False, rem, f"المتبقي لإنجاز مهمة الوحوش اليومية: {rem}"

    @staticmethod
    def _extract_err_code(resp: Any) -> str:
        if not isinstance(resp, dict):
            return "NO_RESPONSE"
        err = resp.get("err")
        if err is None:
            err = resp.get("code")
        if err is None or str(err).strip() in ("0", "", "None", "Err_None"):
            return "0"
        return str(err).strip()

    @staticmethod
    def _build_monster_instance_id(target: Dict[str, Any], monster_type: str, level: int) -> str:
        existing = str(target.get("instance_id") or target.get("instanceID") or target.get("id") or "").strip()
        if existing and "-" in existing:
            return existing
        tx = int(target.get("x", -1))
        ty = int(target.get("y", -1))
        map_type = MAP_TYPE_NEBULA_NPC if monster_type == "nebula" else MAP_TYPE_NORMAL_NPC
        npc_id = int(target.get("npc_id") or target.get("npcId") or (3000 + int(level)))
        return f"{tx + 1}-{ty + 1}-{map_type}-0-{npc_id}"

    async def _safe_release_target(
        self,
        target: Dict[str, Any],
        target_type_key: str,
    ) -> None:
        """تحرير الهدف من exclude_manager بأمان مع دعم await."""
        tid = target.get("target_id") or f"{target.get('x', -1)},{target.get('y', -1)}"
        kid = target.get("kingdom_id")
        try:
            sig = inspect.signature(self.release_target)
            kwargs: Dict[str, Any] = {}
            if "kingdom_id" in sig.parameters and kid is not None:
                kwargs["kingdom_id"] = kid
            if "target_type" in sig.parameters:
                kwargs["target_type"] = target_type_key
            res = self.release_target(tid, **kwargs)
            if inspect.isawaitable(res):
                await res
        except Exception:
            pass

    async def _safe_confirm_target(
        self,
        target: Dict[str, Any],
        target_type_key: str,
    ) -> None:
        """تأكيد الهدف في exclude_manager بأمان مع دعم await."""
        tid = target.get("target_id") or f"{target.get('x', -1)},{target.get('y', -1)}"
        kid = target.get("kingdom_id")
        try:
            sig = inspect.signature(self.confirm_target)
            kwargs: Dict[str, Any] = {}
            if "kingdom_id" in sig.parameters and kid is not None:
                kwargs["kingdom_id"] = kid
            if "target_type" in sig.parameters:
                kwargs["target_type"] = target_type_key
            res = self.confirm_target(tid, **kwargs)
            if inspect.isawaitable(res):
                await res
        except Exception:
            pass

    async def _call_search_best_monster(
        self,
        monster_type: str,
        level: int,
        search_min_level: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        """استدعاء مرن لـ search_best_monster يتوافق مع توقيع الدالة في MarchManagerTask."""
        fn: Any = self.search_best_monster
        try:
            params = inspect.signature(fn).parameters
        except Exception:
            params = {}

        kwargs: Dict[str, Any] = {}
        if "monster_type" in params:
            kwargs["monster_type"] = monster_type
        elif "kind" in params:
            kwargs["kind"] = monster_type

        if "level" in params:
            kwargs["level"] = level
        elif "target_level" in params:
            kwargs["target_level"] = level
        elif "max_level" in params:
            kwargs["max_level"] = level
            if "min_level" in params:
                kwargs["min_level"] = level

        if "max_distance" in params and "max_distance" in self.config:
            kwargs["max_distance"] = float(self.config["max_distance"])

        if search_min_level is not None and "search_min_level" in params:
            kwargs["search_min_level"] = int(search_min_level)

        res = await fn(**kwargs)
        if not isinstance(res, dict):
            return None
        if "target" in res or "monster" in res:
            if res.get("success") is False:
                return None
            inner = res.get("target") or res.get("monster")
            return inner if isinstance(inner, dict) else None
        return res

    # ------------------------------------------------------------------
    # التحقق المسبق (0-Network)
    # ------------------------------------------------------------------

    async def can_run(self) -> Tuple[bool, str]:
        if not self.is_active:
            return False, "مهمة صيد الوحوش معطلة في الإعدادات."

        if not hasattr(self, "build_combat_army_formation"):
            return False, "الدالة build_combat_army_formation غير موجودة في MarchManagerTask؛ أضفها أولاً إلى march_manager.py."

        unlock_info = self.get_unified_monster_unlock_info(allow_nebula=False)
        if not unlock_info["castle_unlocked"]:
            return False, f"ميزة البحث عن الوحوش غير مفتوحة بعد لمستوى القلعة الحالي ({unlock_info['castle_level']} < 2)."

        min_energy = self._safe_int(self.config.get("min_energy", MIN_LORD_ENERGY), MIN_LORD_ENERGY)
        energy = self.get_lord_energy()
        if energy is not None and energy < min_energy:
            return False, f"طاقة اللورد الحالية ({energy}) أقل من الحد الأدنى المطلوب ({min_energy})."

        mode = self._get_mode()
        if mode == "daily_tasks":
            is_done, rem, reason = self._get_daily_monster_remaining()
            if is_done or rem <= 0:
                return False, reason

        has_slot = self.has_available_march(require_soldiers=False)
        has_monster_out = self._has_active_monster_march()
        if not has_slot and not has_monster_out:
            return False, "لا يوجد فيلق شاغر حالياً، وكل الفيالق بالخارج ليست لصيد الوحوش."

        if not self.get_available_soldiers() and not has_monster_out:
            return False, "لا يوجد جنود متاحون في القلعة ولا يوجد فيلق وحوش بالخارج."

        return True, "جاهز لتنفيذ مهمة صيد الوحوش."

    # ------------------------------------------------------------------
    # إرسال مسيرة الهجوم الرسمية (CMD 1007/2)
    # ------------------------------------------------------------------

    async def dispatch_monster_march(
        self,
        target: Dict[str, Any],
        formation: Dict[str, Any],
        monster_type: str,
        level: int,
    ) -> Dict[str, Any]:
        """
        إرسال مسيرة هجوم رسمية على وحش عادي أو سحابي عبر CMD 1007/2:
          moveLineType = 1 (moveLineTypeAttackLord)
          matrixType   = 1 (moveLineMatrixTypeTroop)
        مع إدارة دورة حياة الاستبعاد (confirm_target عند النجاح، release_target عند الفشل).
        """
        tx = self._safe_int(target.get("x"), -1)
        ty = self._safe_int(target.get("y"), -1)
        if tx < 0 or ty < 0:
            return {"ok": False, "err": "INVALID_TARGET", "reason": "إحداثيات الوحش غير صالحة."}

        _, _, kingdom_id = self._get_castle_coords_and_kingdom()
        instance_id = self._build_monster_instance_id(target, monster_type, level)
        target_type_key = self._get_target_type_key(monster_type)

        raw_army = formation.get("army") or {}
        if isinstance(raw_army, dict):
            army_payload = [{"id": int(aid), "num": int(cnt)} for aid, cnt in raw_army.items() if int(cnt) > 0]
        else:
            army_payload = list(raw_army)

        raw_heroes = formation.get("hero_ids") or []
        hero_payload = [
            h if isinstance(h, dict) else {"heroID": int(h)}
            for h in raw_heroes
        ]

        payload = {
            "moveLineType": MONSTER_ATTACK_MOVE_LINE_TYPE,
            "matrixType": MONSTER_ATTACK_MATRIX_TYPE,
            "data": {
                "to": {
                    "x": tx,
                    "y": ty,
                    "id": instance_id,
                },
                "army": army_payload,
                "heroInfo": hero_payload,
                "armsInfo": [],
                "divineBeastInfo": [],
                "mapId": int(kingdom_id),
                "isDuel": False,
                "isForbidSpeed": False,
                "data": {},
            },
        }

        prev_qids = {
            str(q_live.get("id") or q_live.get("queueId") or "").strip()
            for q_live, _ in self._iter_my_active_queues()
            if str(q_live.get("id") or q_live.get("queueId") or "").strip()
        }
        resp = await self.safe_query("1007", "2", payload, min_delay=0.5, max_delay=1.1)
        err = self._extract_err_code(resp)
        if err != "0":
            await self._safe_release_target(target, target_type_key)
            return {
                "ok": False,
                "err": err,
                "reason": f"رفض السيرفر إرسال مسيرة الهجوم على الوحش (err={err}).",
                "raw": resp,
            }

        await self._safe_confirm_target(target, target_type_key)
        if hasattr(self, "_wait_for_new_queue_sync"):
            await self._wait_for_new_queue_sync(prev_qids, timeout=2.0)

        return {
            "ok": True,
            "err": "0",
            "target": {"x": tx, "y": ty, "id": instance_id, "level": level, "type": monster_type},
            "total_soldiers": formation["total_soldiers"],
            "hero_ids": formation["hero_ids"],
            "win_ratio": formation.get("win_ratio"),
        }

    # ------------------------------------------------------------------
    # حلقة الانتظار الذكي (دقيقتين مع احترام مهلة الـ 20 دقيقة)
    # ------------------------------------------------------------------

    async def _wait_for_monster_march_return(
        self,
        deadline: float,
        wait_interval: float,
        wait_reason: str,
        is_soldier_shortage: bool = False,
    ) -> Tuple[bool, str, str]:
        """
        ينتظر دقيقتين (أو المتبقي من مهلة مدير المسيرات إن كان أقل) بشرط وجود فيلق وحوش نشط بالخارج.
        يعيد: (should_continue, stop_reason, manager_signal)
        """
        if (
            not self.is_connected
            or getattr(self.conn, "is_other_device", False)
            or getattr(self.conn, "is_sealed", False)
        ):
            return False, "انقطع الاتصال ببوابة اللعبة — إيقاف الصيد.", "ABORT_DISCONNECTED"

        if not self._has_active_monster_march():
            sig, _ = self.evaluate_march_block_signal(
                require_soldiers=True,
                soldier_shortage=is_soldier_shortage,
            )
            final_sig = (
                sig
                if sig in ("ABORT_MARCHES_FULL", "ABORT_SOLDIER_SHORTAGE", "ABORT_DISCONNECTED")
                else "CONTINUE"
            )
            return (
                False,
                f"{wait_reason} ولا يوجد أي فيلق وحوش نشط بالخارج (الفيالق الأخرى جمع/أطلال/حراسة كنز) — إيقاف المهمة.",
                final_sig,
            )

        remaining = deadline - time.monotonic()
        if remaining < MIN_REMAINING_TIME_FOR_WAIT_SEC:
            return False, "انتهت مهلة مهمة مدير المسيرات (20 دقيقة) — إيقاف المهمة.", "ABORT_TIME_EXPIRED"

        sleep_sec = min(wait_interval, remaining)
        active_monsters = self._count_active_monster_marches()
        self.log(
            f"⏳ [صيد الوحوش] {wait_reason} — يوجد {active_monsters} فيلق وحوش بالخارج؛ "
            f"انتظار حتى عودة الفيلق (بحد أقصى {int(sleep_sec)}ث | المتبقي من المهلة: {_format_hhmmss(int(remaining))})."
        )
        wait_until = min(deadline, time.monotonic() + sleep_sec)
        while time.monotonic() < wait_until:
            if (
                not self.is_connected
                or getattr(self.conn, "is_other_device", False)
                or getattr(self.conn, "is_sealed", False)
            ):
                return False, "انقطع الاتصال ببوابة اللعبة أثناء الانتظار — إيقاف الصيد.", "ABORT_DISCONNECTED"
            # الاستيقاظ فوراً بمجرد عودة أحد فيالق الوحوش إلى القلعة (0-Network)
            if self._count_active_monster_marches() < active_monsters:
                await asyncio.sleep(random.uniform(1.0, 2.0))
                break
            await asyncio.sleep(min(1.0, max(0.0, wait_until - time.monotonic())))

        if time.monotonic() >= deadline:
            return False, "انتهت مهلة مهمة مدير المسيرات (20 دقيقة) — إيقاف المهمة.", "ABORT_TIME_EXPIRED"
        return True, "", "CONTINUE"

    # ------------------------------------------------------------------
    # محرك التنفيذ الرئيسي للوضعين (daily_tasks & hunt)
    # ------------------------------------------------------------------

    async def run(self) -> TaskResult:
        mode = self._get_mode()
        monster_type = self._get_monster_type()
        allow_nebula = (mode != "daily_tasks") and (monster_type == "nebula")
        form_target_type = "unified_monster" if allow_nebula else "monster"
        auto_downgrade = bool(self.config.get("auto_downgrade", True))

        max_cap = 50 if allow_nebula else 40
        def _parse_cfg_lv(val: Any) -> Optional[int]:
            if val is None or str(val).strip().lower() in ("", "0", "auto", "none"):
                return None
            n = self._safe_int(val, 0)
            return max(1, min(max_cap, n)) if n > 0 else None

        cfg_min_lv = _parse_cfg_lv(self.config.get("monster_min_level"))
        cfg_max_lv = _parse_cfg_lv(self.config.get("monster_max_level"))
        # توافق عكسي كامل مع الإعداد القديم monster_level إذا لم يُحدد النطاق الجديد
        if cfg_min_lv is None and cfg_max_lv is None:
            legacy_lv = _parse_cfg_lv(self.config.get("monster_level"))
            cfg_min_lv = legacy_lv
            cfg_max_lv = legacy_lv
        elif cfg_min_lv is not None and cfg_max_lv is not None and cfg_min_lv > cfg_max_lv:
            cfg_min_lv, cfg_max_lv = cfg_max_lv, cfg_min_lv

        requested_min: Optional[int] = cfg_min_lv
        requested_cap: Optional[int] = cfg_max_lv

        req_level, unlock_info = self._resolve_live_target_ceiling(allow_nebula, requested_cap)
        if not unlock_info["castle_unlocked"]:
            msg = f"ميزة البحث عن الوحوش غير مفتوحة بعد لمستوى القلعة الحالي ({unlock_info['castle_level']} < 2)."
            self.log(f"⏭️ [صيد الوحوش] {msg}")
            return TaskResult(success=False, skipped=True, message=msg)

        min_win_ratio = float(self.config.get("min_win_ratio", DEFAULT_COMBAT_MIN_WIN_RATIO))
        raw_max_ratio = self.config.get("max_win_ratio", DEFAULT_COMBAT_MAX_WIN_RATIO)
        max_win_ratio: Optional[float] = float(raw_max_ratio) if raw_max_ratio is not None else None
        strategy = str(self.config.get("strategy", "max_power")).strip().lower()
        combat_buff_factor = float(self.config.get("combat_buff_factor", 1.0))
        min_energy = self._safe_int(self.config.get("min_energy", MIN_LORD_ENERGY), MIN_LORD_ENERGY)
        wait_interval = float(self.config.get("wait_interval_sec", DEFAULT_WAIT_INTERVAL_SEC))
        dry_run = bool(self.config.get("dry_run", False))
        max_soldier_level_enabled = bool(self.config.get("max_soldier_level_enabled", False))
        raw_max_slv = self._safe_int(self.config.get("max_soldier_level", 10), 10)
        max_soldier_level = max(1, min(14, raw_max_slv)) if max_soldier_level_enabled else None
        # الحد الأدنى لمستوى الوحدات: ضمن خيار «نطاق مستوى الوحدات» الواحد (يتبع مفتاح تفعيله)، للهجوم اللانهائي فقط
        min_soldier_level_enabled = max_soldier_level_enabled and mode != "daily_tasks"
        raw_min_slv = self._safe_int(self.config.get("min_soldier_level", 1), 1)
        min_soldier_level = max(1, min(14, raw_min_slv)) if min_soldier_level_enabled else None

        # خاصية «عدد الجنود المحدد» (الهجوم اللانهائي فقط): هجوم فوري بالعدد المحدد دون فحص ضمان القتل ولا نزول تلقائي
        fixed_soldiers_count: Optional[int] = None
        if bool(self.config.get("fixed_soldiers_enabled", False)) and mode != "daily_tasks":
            raw_fixed = self._safe_int(self.config.get("fixed_soldiers_count"), 0)
            if raw_fixed > 0:
                fixed_soldiers_count = min(MAX_FIXED_SOLDIERS, raw_fixed)
            else:
                self.log("⚠️ [صيد الوحوش] خاصية «عدد الجنود المحدد» مفعّلة لكن العدد غير صالح — تم تجاهلها واستخدام التشكيل التلقائي.")

        def _build_formation(**kw: Any) -> Dict[str, Any]:
            """تشكيلة العدد الثابت عند تفعيل الخاصية، وإلا التشكيلة القتالية التلقائية دون أي تغيير."""
            if fixed_soldiers_count is None:
                return self.build_combat_army_formation(**kw)
            return self.build_fixed_soldiers_formation(
                target_count=fixed_soldiers_count,
                target_type=kw.get("target_type", "monster"),
                level=kw.get("level", 1),
                combat_buff_factor=kw.get("combat_buff_factor", 1.0),
                max_soldier_level=kw.get("max_soldier_level"),
                min_soldier_level=kw.get("min_soldier_level"),
            )

        max_dur = max(0.0, float(self.config.get("max_duration_sec", self.max_duration_seconds)))
        if max_dur <= 2.0:
            msg = "انتهت مهلة مهمة مدير المسيرات (20 دقيقة) قبل بدء صيد الوحوش."
            return TaskResult(
                success=False,
                skipped=True,
                message=msg,
                data={"mode": mode, "monster_type": monster_type, "sent_count": 0, "stop_reason": msg, "manager_signal": "ABORT_TIME_EXPIRED"},
            )
        deadline = time.monotonic() + max_dur

        daily_needed: Optional[int] = None
        if mode == "daily_tasks":
            is_done, rem, status_msg = self._get_daily_monster_remaining()
            if is_done or rem <= 0:
                self.log(f"⏭️ [صيد الوحوش - يومي] {status_msg}")
                return TaskResult(success=False, skipped=True, message=status_msg)
            in_flight = self._count_active_monster_marches()
            daily_needed = max(0, rem - in_flight)
            if daily_needed <= 0:
                msg = f"يوجد بالفعل {in_flight} فيلق وحوش نشط بالخارج يكفي لإكمال المتبقي ({rem}) من المهمة اليومية."
                self.log(f"⏭️ [صيد الوحوش - يومي] {msg}")
                return TaskResult(success=False, skipped=True, message=msg)

        if allow_nebula and not unlock_info["nebula_unlocked"]:
            self.log(
                f"ℹ️ [صيد الوحوش - السلم الموحّد] {unlock_info['nebula_block_reason']} — "
                f"الانتقال التلقائي إلى أعلى وحش عادي مفتوح ({req_level}) للصعود نحو السحاب."
            )
        elif requested_cap is not None and req_level < requested_cap:
            self.log(
                f"🔓 [صيد الوحوش] المستوى المطلوب ({requested_cap}) غير مفتوح بعد — "
                f"البدء بأعلى مستوى مفتوح حالياً ({req_level}) مع الصعود التلقائي."
            )

        type_label = "السلم الموحّد (1–50)" if allow_nebula else "الوحوش العادية"
        mode_label = f"النشاط اليومي (المطلوب إرسال: {daily_needed})" if mode == "daily_tasks" else "الهجوم اللانهائي"
        energy_now = self.get_lord_energy()
        ratio_label = (
            f"{min_win_ratio:.2f}×–{max_win_ratio:.2f}×"
            if max_win_ratio is not None
            else f"≥ {min_win_ratio:.2f}×"
        )
        cap_label = f" | سقف الوحدات: ≤ T{max_soldier_level}" if max_soldier_level is not None else ""
        if min_soldier_level is not None:
            cap_label += f" | حد أدنى للوحدات: ≥ T{min_soldier_level}"
        if fixed_soldiers_count is not None:
            ratio_label = "بدون ضمان قتل"
            cap_label += f" | عدد ثابت: {fixed_soldiers_count:,} جندي"
        self.log(
            f"⚔️ [صيد الوحوش] الوضع: {mode_label} | النوع: {type_label} | المستوى: {req_level} | "
            f"نطاق القوة: {ratio_label}{cap_label} | طاقة اللورد: {energy_now if energy_now is not None else 'غير معروفة'} | "
            f"الفيالق الشاغرة: {self.get_available_marches_count()}"
        )

        sent_marches: List[Dict[str, Any]] = []
        stop_reason = ""
        manager_signal = "CONTINUE"
        base_target_level = req_level
        current_level = base_target_level
        consecutive_dispatch_errors = 0

        while True:
            if (
                not self.is_connected
                or getattr(self.conn, "is_other_device", False)
                or getattr(self.conn, "is_sealed", False)
            ):
                stop_reason = "انقطع الاتصال ببوابة اللعبة — إيقاف صيد الوحوش."
                manager_signal = "ABORT_DISCONNECTED"
                break

            # 1) فحص مهلة مدير المسيرات الكلية (20 دقيقة)
            if time.monotonic() >= deadline:
                stop_reason = "انتهت مهلة مهمة مدير المسيرات (20 دقيقة)."
                manager_signal = "ABORT_TIME_EXPIRED"
                break

            # 2) فحص اكتمال العدد المطلوب في وضع daily_tasks
            if daily_needed is not None and len(sent_marches) >= daily_needed:
                stop_reason = f"تم إرسال العدد المطلوب ({daily_needed}) لإنجاز مهمة الوحوش اليومية."
                break

            # 3) فحص طاقة اللورد (< 10 خروج فوري)
            energy_now = self.get_lord_energy()
            if energy_now is not None and energy_now < min_energy:
                stop_reason = f"انخفضت طاقة اللورد ({energy_now}) عن الحد الأدنى ({min_energy}) — إيقاف الصيد."
                break

            # 4) فحص توفر فيلق شاغر
            if not dry_run and not self.has_available_march(require_soldiers=False):
                should_cont, reason, sig = await self._wait_for_monster_march_return(
                    deadline=deadline,
                    wait_interval=wait_interval,
                    wait_reason="نفدت الفيالق الشاغرة",
                    is_soldier_shortage=False,
                )
                if not should_cont:
                    stop_reason = reason
                    manager_signal = sig
                    break
                current_level = base_target_level
                continue

            # 4.5) تحديث السقف الأعلى المفتوح لحظياً من الذاكرة الحية (0-Network) للصعود التلقائي داخل نفس الدورة
            live_ceiling, _ = self._resolve_live_target_ceiling(allow_nebula, requested_cap)
            if live_ceiling != base_target_level:
                if live_ceiling > base_target_level:
                    self.log(
                        f"🆙 [صيد الوحوش] تم فتح مستوى أعلى في الذاكرة الحية "
                        f"({base_target_level} → {live_ceiling}) — الترقية التلقائية للهدف!"
                    )
                    if current_level >= base_target_level:
                        current_level = live_ceiling
                else:
                    self.log(
                        f"🔒 [صيد الوحوش] تغيّر السقف المفتوح حالياً "
                        f"({base_target_level} → {live_ceiling}) — التكيف الآمن تلقائياً."
                    )
                    current_level = min(current_level, live_ceiling)
                base_target_level = live_ceiling

            # 5) التشكيل القتالي التلقائي الذكي (0-Network | نطاق 1.0× إلى 2.0×) لجميع الأوضاع دون الاعتماد على التشكيلة المحفوظة
            formation = _build_formation(
                target_type=form_target_type,
                level=current_level,
                strategy=strategy,
                min_win_ratio=min_win_ratio,
                max_win_ratio=max_win_ratio,
                combat_buff_factor=combat_buff_factor,
                max_soldier_level=max_soldier_level,
                min_soldier_level=min_soldier_level,
            )

            if not formation.get("ok") or not formation.get("can_kill"):
                err_code = str(formation.get("error_code", "UNKNOWN"))
                rec_lv = self._safe_int(formation.get("recommended_max_level"), 0)

                if err_code == "TARGET_LEVEL_LOCKED":
                    max_unlocked = self._safe_int(formation.get("max_unlocked_level"), rec_lv)
                    if max_unlocked > 0 and max_unlocked < current_level:
                        self.log(
                            f"🔓 [صيد الوحوش] المستوى المطلوب ({current_level}) غير مفتوح بعد — "
                            f"سيتم الهجوم تلقائياً بأعلى مستوى مفتوح في القلعة: {max_unlocked}."
                        )
                        base_target_level = max_unlocked
                        current_level = max_unlocked
                        continue

                # احترام الحد الأدنى المختار من المستخدم إذا كان مفتوحاً بالفعل؛ أما إذا كان أعلى من السقف المفتوح فيعامل كصعود تلقائي
                eff_floor_for_downgrade = (
                    requested_min
                    if (requested_min is not None and requested_min <= base_target_level)
                    else 1
                )
                if auto_downgrade and rec_lv >= eff_floor_for_downgrade and rec_lv < current_level:
                    self.log(
                        f"📉 [صيد الوحوش] لا يمكن قتل مستوى {current_level} بشكل مؤكد — "
                        f"نزول تلقائي إلى المستوى الموصى به: {rec_lv}."
                    )
                    current_level = rec_lv
                    continue

                if err_code in ("NO_AVAILABLE_SOLDIERS", "INSUFFICIENT_SOLDIERS", "INSUFFICIENT_CAPACITY"):
                    if not dry_run and self._has_active_monster_march():
                        should_cont, reason, sig = await self._wait_for_monster_march_return(
                            deadline=deadline,
                            wait_interval=wait_interval,
                            wait_reason="الجنود الأقوياء حالياً بالخارج والمتبقي في القلعة لا يكفي للقتل المؤكد ضمن سعة الفيلق",
                            is_soldier_shortage=True,
                        )
                        if not should_cont:
                            stop_reason = reason
                            manager_signal = sig
                            break
                        current_level = base_target_level
                        continue
                    blk_sig, _ = self.evaluate_march_block_signal(require_soldiers=True, soldier_shortage=True)
                    manager_signal = (
                        blk_sig
                        if blk_sig in ("ABORT_MARCHES_FULL", "ABORT_SOLDIER_SHORTAGE", "ABORT_DISCONNECTED")
                        else "CONTINUE"
                    )
                    stop_reason = (
                        f"{formation.get('reason', 'لا يوجد جنود كافون للقتل المؤكد.')} "
                        + (
                            "(لا يوجد فيلق وحوش بالخارج)."
                            if fixed_soldiers_count is not None
                            else f"(أعلى مستوى مؤكد حالياً: {rec_lv} | لا يوجد فيلق وحوش بالخارج)."
                        )
                    )
                    break

                stop_reason = (
                    f"{formation.get('reason', 'تعذر قتل الهدف بشكل مؤكد.')} "
                    f"(أعلى مستوى موصى به: {rec_lv})."
                )
                break

            # 6) البحث عن أفضل وحش بالبروتوكول الرسمي المطابق لمستوى الهدف (1..40 عادي | 41..50 سحابي)
            eff_monster_type = self._protocol_monster_type_for_level(current_level)
            eff_type_label = self._monster_type_label(eff_monster_type)
            eff_search_min: Optional[int] = None
            if requested_min is not None:
                if requested_min >= current_level:
                    # الحد الأدنى المطلوب أعلى من السقف المفتوح/المتاح حالياً → صيد أعلى مستوى مفتوح للصعود التلقائي
                    eff_search_min = current_level
                else:
                    proto_floor = 41 if eff_monster_type == "nebula" else 1
                    eff_search_min = max(proto_floor, requested_min)
            target = await self._call_search_best_monster(
                monster_type=eff_monster_type,
                level=current_level,
                search_min_level=eff_search_min,
            )
            if not target:
                stop_reason = f"لم يتم العثور على وحش ({eff_type_label}) مستوى {current_level} على الخريطة — إيقاف الصيد."
                break

            tx = self._safe_int(target.get("x"), -1)
            ty = self._safe_int(target.get("y"), -1)
            found_lv = self._safe_int(target.get("level"), current_level)
            dist = float(target.get("distance") or 0.0)
            found_monster_type = self._protocol_monster_type_for_level(found_lv)
            found_target_key = self._get_target_type_key(found_monster_type)
            found_type_label = self._monster_type_label(found_monster_type)

            if found_lv != current_level:
                formation = _build_formation(
                    target_type=form_target_type,
                    level=found_lv,
                    strategy=strategy,
                    min_win_ratio=min_win_ratio,
                    max_win_ratio=max_win_ratio,
                    combat_buff_factor=combat_buff_factor,
                    max_soldier_level=max_soldier_level,
                    min_soldier_level=min_soldier_level,
                )
                if not formation.get("ok") or not formation.get("can_kill"):
                    await self._safe_release_target(target, found_target_key)
                    stop_reason = formation.get(
                        "reason",
                        f"الوحش المكتشف مستوى {found_lv} لا يمكن قتله بشكل مؤكد.",
                    )
                    break

            if dry_run:
                self.log(
                    f"🧪 [DRY-RUN] جاهز لمهاجمة {found_type_label} مستوى {found_lv} في ({tx}, {ty}) "
                    f"(المسافة: {dist:.1f}) | جنود: {formation['total_soldiers']:,} | "
                    f"أبطال: {formation['hero_ids']} | نسبة القوة: {formation['win_ratio']:.2f}× ({formation.get('tier')})"
                )
                sent_marches.append({
                    "dry_run": True,
                    "target": {"x": tx, "y": ty, "level": found_lv, "type": found_monster_type},
                    "total_soldiers": formation["total_soldiers"],
                    "hero_ids": formation["hero_ids"],
                    "win_ratio": formation["win_ratio"],
                })
                stop_reason = "اكتملت محاكاة --dry-run بنجاح."
                break

            # 7) تأخير بشري خفيف ثم الإرسال الرسمي عبر CMD 1007/2
            await asyncio.sleep(random.uniform(0.35, 0.85))
            branch_totals: Dict[str, int] = {}
            for _aid, _cnt in (formation.get("army") or {}).items():
                _bname = {4: "مشاة", 5: "فرسان", 6: "رماة", 7: "عربات", 9: "نخبة"}.get((int(_aid) % 1000) // 100, "جندي")
                branch_totals[_bname] = branch_totals.get(_bname, 0) + int(_cnt)
            branch_summary = " + ".join(f"{k}: {v:,}" for k, v in branch_totals.items())
            self.log(
                f"🚀 [صيد الوحوش] إرسال {formation['total_soldiers']:,} جندي [{branch_summary}] "
                f"(أبطال: {formation['hero_ids']}) نحو {found_type_label} مستوى {found_lv} في ({tx}, {ty}) | "
                f"نسبة القوة: {formation['win_ratio']:.2f}×"
            )
            dispatch_res = await self.dispatch_monster_march(
                target=target,
                formation=formation,
                monster_type=found_monster_type,
                level=found_lv,
            )

            if not dispatch_res.get("ok"):
                consecutive_dispatch_errors += 1
                self.log(f"⚠️ [صيد الوحوش] {dispatch_res.get('reason')}")
                if consecutive_dispatch_errors >= 3:
                    stop_reason = f"توقف بعد 3 إخفاقات إرسال متتالية ({dispatch_res.get('reason')})."
                    break
                await asyncio.sleep(random.uniform(1.0, 2.0))
                continue

            consecutive_dispatch_errors = 0
            sent_marches.append(dispatch_res)
            self.log(
                f"✅ [صيد الوحوش] انطلق الفيلق #{len(sent_marches)} نحو ({tx}, {ty})."
            )
            # إعادة تجربة المستوى الأعلى المستهدف في المحاولة التالية (0-Network) حتى يعود الفيلق القوي لأعلى مستوى فور عودته
            current_level = base_target_level

            await asyncio.sleep(random.uniform(0.6, 1.3))

        if sent_marches:
            msg = f"تم إرسال {len(sent_marches)} فيلق لصيد {type_label}. ({stop_reason})"
            self.log(f"🏁 [صيد الوحوش] {msg}")
            return TaskResult(
                success=True,
                message=msg,
                data={
                    "mode": mode,
                    "monster_type": monster_type,
                    "sent_count": len(sent_marches),
                    "marches": sent_marches,
                    "stop_reason": stop_reason,
                    "manager_signal": manager_signal,
                },
            )

        self.log(f"⏭️ [صيد الوحوش] {stop_reason}")
        return TaskResult(
            success=False,
            skipped=True,
            message=stop_reason or "لم يتم إرسال أي فيلق صيد.",
            data={
                "mode": mode,
                "monster_type": monster_type,
                "sent_count": 0,
                "stop_reason": stop_reason,
                "manager_signal": manager_signal,
            },
        )


# ===========================================================================
# مشغّل الطرفية للاختبار المباشر (مطابق 100% لـ gather_resources.py)
# ===========================================================================

async def _run_cli_live(args: argparse.Namespace) -> int:
    from core.game_client import (
        AccountSession,
        GameConnection,
        SessionCache,
        async_login,
        get_account_device_profile,
        sdk_login,
    )

    email = args.email.strip()
    password = args.password.strip() if args.password else None

    user_id, session_id, matched_email = SessionCache.get_account(email)
    if not user_id or not session_id:
        if not password:
            try:
                import core.database as db
                c_data = db.get_castle_by_id(email)
                if c_data and c_data.get("password"):
                    password = c_data["password"]
            except Exception:
                pass
        if password:
            prof = get_account_device_profile(email)
            auth_res = sdk_login(email, password, device_id=prof["deviceId"])
            if not auth_res.get("success"):
                print(f"[-] فشلت المصادقة: {auth_res.get('error_msg')}")
                return 1
            user_id = auth_res["userId"]
            session_id = auth_res["sessionId"]
            matched_email = email
            SessionCache.set_account(
                email, user_id, session_id,
                device_id=prof["deviceId"], model=prof["model"], os_version=prof["osVersion"],
            )
        else:
            print(f"[-] الحساب '{email}' غير موجود في session_cache.json؛ مرّر كلمة المرور عبر -p.")
            return 1

    account = AccountSession(
        email=matched_email or email,
        user_id=str(user_id),
        session_id=str(session_id),
        password=password,
    )
    creds = await async_login(account)
    if not creds:
        print("[-] فشلت المصادقة مع خادم تسجيل الدخول.")
        return 1

    conn = GameConnection(account, creds)
    try:
        if not await conn.connect():
            print("[-] فشل الاتصال ببوابة اللعبة.")
            return 1

        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            if getattr(conn, "is_other_device", False) or getattr(conn, "is_sealed", False):
                return 1
            if conn.memory_engine.is_memory_ready()[0]:
                break
            await asyncio.sleep(0.15)

        sync_deadline = time.monotonic() + 5.0
        while time.monotonic() < sync_deadline:
            if getattr(conn.memory_engine, "local_queues_synced", False):
                break
            await asyncio.sleep(0.15)
        await asyncio.sleep(0.2)

        cfg = {
            "enabled": True,
            "mode": args.mode,
            "monster_type": args.monster_type,
            "monster_level": args.level,
            "min_win_ratio": args.win_ratio,
            "max_win_ratio": args.max_win_ratio,
            "strategy": args.strategy,
            "combat_buff_factor": args.buff_factor,
            "auto_downgrade": args.auto_downgrade,
            "min_energy": args.min_energy,
            "wait_interval_sec": args.wait_sec,
            "max_duration_sec": args.max_minutes * 60.0,
            "dry_run": args.dry_run,
        }
        task = HuntMonstersTask(conn, config=cfg)
        result = await task.safe_execute()

        print("\n" + "=" * 66)
        if args.json:
            print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
        else:
            icon = "✅" if result.success else ("⏭️" if result.skipped else "❌")
            print(f"  {icon} {result.message}")
        print("=" * 66 + "\n")
        return 0 if (result.success or result.skipped) else 1
    finally:
        await conn.close()


def _main() -> None:
    if sys.platform == "win32":
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    parser = argparse.ArgumentParser(description="اختبار مهمة صيد الوحوش العادية والسحابية (HuntMonstersTask) مباشرة.")
    parser.add_argument("--email", required=True, help="إيميل الحساب")
    parser.add_argument("--password", "-p", default="", help="كلمة المرور (اختياري إذا كانت في session_cache)")
    parser.add_argument("--mode", default="hunt", choices=["hunt", "daily_tasks"], help="وضع الصيد: hunt (لا نهائي) أو daily_tasks (النشاط اليومي)")
    parser.add_argument("--monster-type", default="normal", choices=["normal", "nebula"], help="نوع الوحش: normal (1..40) أو nebula (41..50)")
    parser.add_argument("--level", type=int, default=None, help="مستوى الوحش المستهدف (افتراضي 15 للوحوش العادية، 41 للسحابية)")
    parser.add_argument("--win-ratio", type=float, default=DEFAULT_COMBAT_MIN_WIN_RATIO, help="الحد الأدنى لنسبة القوة للهجوم (افتراضي 1.0)")
    parser.add_argument("--max-win-ratio", type=float, default=DEFAULT_COMBAT_MAX_WIN_RATIO, help="السقف الأعلى لتعبئة الجيش مقابل قوة الوحش (افتراضي 2.0)")
    parser.add_argument("--strategy", default="max_power", choices=["max_power", "exact_threshold", "strict_overkill"], help="استراتيجية تشكيل الجيش")
    parser.add_argument("--buff-factor", type=float, default=1.0, help="معامل بوف القلعة القتالي (افتراضي 1.0)")
    parser.add_argument("--auto-downgrade", action="store_true", help="النزول تلقائياً لأعلى مستوى موصى به إذا عجز الفيلق عن المستوى المطلوب")
    parser.add_argument("--min-energy", type=int, default=MIN_LORD_ENERGY, help="الحد الأدنى لطاقة اللورد قبل التوقف (افتراضي 10)")
    parser.add_argument("--wait-sec", type=float, default=DEFAULT_WAIT_INTERVAL_SEC, help="مدة الانتظار بالثواني عند انشغال فيالق الوحوش (افتراضي 120)")
    parser.add_argument("--max-minutes", type=float, default=20.0, help="المهلة القصوى بالدقائق (افتراضي 20)")
    parser.add_argument("--dry-run", action="store_true", help="محاكاة التشكيل والبحث بدون إرسال الفيلق فعلياً")
    parser.add_argument("--json", action="store_true", help="عرض النتيجة بصيغة JSON")
    args = parser.parse_args()
    sys.exit(asyncio.run(_run_cli_live(args)))


if __name__ == "__main__":
    _main()