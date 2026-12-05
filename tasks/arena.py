# -*- coding: utf-8 -*-
"""
python tools/test_task_method.py --email zz4@jkl.com --task arena run
"""

from __future__ import annotations

import asyncio
import random
import time
from typing import Any, Callable, Dict, List, Optional

from tasks.base_task import BaseTask, TaskResult

# كود وحدة الأوامر الرسمية للحلبة
CMD_ARENA_MODULE = "2056"
REQ_ARENA_GROUND_STATE = "1"         # فتح الحلبة واستعلام الخصوم والترتيب
REQ_ARENA_SET_DEFEND = "4"           # تعيين تشكيلة الدفاع
REQ_ARENA_GET_REWARD = "5"           # استلام جوائز الترتيب التراكمية
REQ_ARENA_ARENA_CHALLENGE = "6"      # خوض التحدي القتالي ضد الخصم
REQ_ARENA_REFRESH_RIVAL = "9"        # تحديث قائمة الخصوم مجاناً

# أنواع الحلبات الرسمية (arenaDef.lua)
ARENA_TYPE_LOCAL = 1   # حلبة المملكة
ARENA_TYPE_GLOBAL = 2  # حلبة العالم

# ثوابت المهمة
DAILY_QUEST_TYPE_ARENA = "30"  # معرف مهمة تحدي الحلبة بالنشاط اليومي (4100030)
TARGET_DAILY_CHALLENGES = 3    # الحد الأقصى المطلوب لإنجاز النشاط اليومي بالكامل (15 نقطة)
MIN_REQ_CASTLE_LEVEL = 16      # مستوى القلعة / ساحة التدريب الأدنى لدخول الحلبة
MAX_ROBOT_REFRESH_ATTEMPTS = 3 # الحد الأقصى لمحاولات تحديث الخصوم للبحث عن روبوت لكل معركة
# حالات الأبطال المسموحة رسمياً في الحلبة (heroSelectBanner.lua:14-19, 56-59 / heroDef.lua:56-62)
# مسموح: NORMAL(1), BATTLE(4), DEFEND(5), ESCAPE(6) | محظور: DEAD(2), CAPTURED(3), GARRISON(7)
ARENA_ALLOWED_HERO_STATES = (1, 4, 5, 6)

# معايرة سعة الحلبة عند رفض السيرفر (errDef.lua: Err_ARENA_MAX_ARENA_ARMY = "853008"):
# محاولتان إضافيتان كحد أقصى بنسب أقل (88% ثم 78%) ثم تهدئة 3 ساعات لمنع تكرار الطلبات المرفوضة.
ARENA_ERR_MAX_ARMY = "853008"
ARENA_CAP_RETRY_FACTORS = (0.88, 0.78)
ARENA_CAP_COOLDOWN_SEC = 3 * 3600


class ArenaTask(BaseTask):
    """مهمة تحدي الحلبة واستلام جوائز الترتيب التراكمية للنشاط اليومي"""
    name = "arena"
    alias = "arena_challenge"

    def __init__(
        self,
        conn: Any,
        log_func: Optional[Callable[[str], None]] = None,
        config: Optional[Dict[str, Any]] = None,
    ):
        super().__init__(conn, log_func, config)

    @property
    def is_active(self) -> bool:
        """المهمة اختيارية وتعتمد على تفعيل المستخدم لها في الواجهة."""
        return bool(self.config.get("enabled", False))

    def _has_defend_formation(self, arena_key: str) -> bool:
        """
        فحص الذاكرة الحية فقط (0ms / Read-Only) لمعرفة هل توجد تشكيلة دفاعية معينة
        في الحلبة المحددة (localArena أو globalArena) مطابقاً لشرط اللعبة الرسمي:
        ArenaMainViewPanel.lua:252 -> next(self.myInfo.armyInfo)
        """
        arena_ctrl = self.get_ctrl("playerArenaCtrl")
        if not isinstance(arena_ctrl, dict):
            return False
        arena_data = arena_ctrl.get(arena_key)
        if not isinstance(arena_data, dict):
            return False
        army_info = arena_data.get("armyInfo")
        if isinstance(army_info, list):
            entries = army_info
        elif isinstance(army_info, dict):
            entries = list(army_info.values())
        else:
            return False
        for item in entries:
            if isinstance(item, dict) and self._safe_int(item.get("num"), 0) > 0:
                return True
        return False

    def _get_arena_eligible_heroes(self, max_heroes: int) -> List[int]:
        """
        قراءة الأبطال المؤهلين للحلبة من الذاكرة الحية فقط (0ms / Read-Only)
        مطابقاً لمنطق اللعبة الرسمي في heroSelectBanner.lua (gHeroSelectBannerStyle.arena):
          - المصدر: heroSysCtrl.heroList
          - الحالات المسموحة: NORMAL(1), BATTLE(4), DEFEND(5), ESCAPE(6)
          - الحالات المستبعدة (تسبب 856008): DEAD(2), CAPTURED(3), GARRISON(7)
          - يختار حتى max_heroes (ولو توفر 4 أو 1 أو 0 فقط يُعيد المتاح بأمان).
        """
        hero_sys = self.get_ctrl("heroSysCtrl")
        if not isinstance(hero_sys, dict):
            return []
        raw_list = hero_sys.get("heroList")
        if isinstance(raw_list, dict):
            entries = list(raw_list.values())
        elif isinstance(raw_list, list):
            entries = raw_list
        else:
            return []

        eligible = []
        seen_ids = set()
        for h in entries:
            if not isinstance(h, dict):
                continue
            hid = self._safe_int(h.get("heroID") or h.get("id"), 0)
            if hid <= 0 or hid in seen_ids:
                continue
            state = self._safe_int(h.get("state"), 0)
            if state not in ARENA_ALLOWED_HERO_STATES:
                continue
            seen_ids.add(hid)
            quality = self._safe_int(h.get("quality"), 1)
            level = self._safe_int(h.get("level"), 1)
            exp = self._safe_int(h.get("level_exp") or h.get("exp"), 0)
            power = self.get_hero_power(hid, h) if hasattr(self, "get_hero_power") else 0
            eligible.append((power, quality, level, exp, -hid, hid))

        eligible.sort(reverse=True)
        return [item[-1] for item in eligible[:max(0, max_heroes)]]

    def _get_arena_all_soldiers(self, mgr: Any, live_mem: Dict[str, Any]) -> Dict[int, int]:
        """
        قراءة كامل جيش القلعة القابل للقتال من الذاكرة الحية فقط (0-Network / Read-Only)
        مطابقاً لـ ArenaTeamSetViewPanel.lua:290 (ARMY_OPTYPE.ALL_ARMY) و armyCtrl.lua:402-412:
          - الجنود داخل القلعة (armyCtrl.totalArmy) بدون فخاخ حصن الحرب (801-825).
          - + الجنود المنطلقين حالياً في مسيرات القلعة (local_queues -> from.army).
        """
        soldiers_map: Dict[int, int] = {}

        for s in mgr.get_available_soldiers():
            sid = self._safe_int(s.get("army_id"), 0)
            cnt = self._safe_int(s.get("count"), 0)
            if sid > 0 and cnt > 0:
                soldiers_map[sid] = soldiers_map.get(sid, 0) + cnt

        own_queues: Any = None
        mem_engine = getattr(self.conn, "memory_engine", None)
        if mem_engine is not None and hasattr(mem_engine, "get_own_local_queues"):
            try:
                own_queues = mem_engine.get_own_local_queues()
            except Exception:
                own_queues = None
        if own_queues is None:
            own_queues = live_mem.get("local_queues")

        q_list = list(own_queues.values()) if isinstance(own_queues, dict) else (own_queues if isinstance(own_queues, list) else [])
        for q in q_list:
            if not isinstance(q, dict):
                continue
            from_box = q.get("from")
            raw_army = from_box.get("army") if isinstance(from_box, dict) else q.get("army")
            if isinstance(raw_army, list):
                for item in raw_army:
                    if not isinstance(item, dict):
                        continue
                    sid = self._safe_int(item.get("id") or item.get("armyId"), 0)
                    num = self._safe_int(item.get("num") or item.get("count"), 0)
                    if sid > 0 and num > 0 and mgr.is_dispatchable_soldier_id(sid):
                        soldiers_map[sid] = soldiers_map.get(sid, 0) + num
            elif isinstance(raw_army, dict):
                for k_sid, v_num in raw_army.items():
                    sid = self._safe_int(k_sid, 0)
                    num = self._safe_int(v_num, 0)
                    if sid > 0 and num > 0 and mgr.is_dispatchable_soldier_id(sid):
                        soldiers_map[sid] = soldiers_map.get(sid, 0) + num

        return soldiers_map

    def _arena_cap_ratio(self) -> float:
        """
        معامل معايرة سعة الحلبة المحفوظ على الاتصال نفسه (يبقى عبر التحديث الساخن والدورات):
        1.0 افتراضياً، ويصغر فقط إذا رفض السيرفر العدد بكود 853008 ثم قبل نسبة أقل.
        """
        try:
            val = float(getattr(self.conn, "_arena_cap_ratio", 1.0) or 1.0)
        except (TypeError, ValueError):
            val = 1.0
        return min(1.0, max(0.5, val))

    def _build_arena_formation(
        self,
        my_arena_data: Dict[str, Any],
        cap_scale: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        بناء أقوى تشكيلة للحلبة (دفاع أو هجوم) من الذاكرة الحية فقط (0-Network / Read-Only):
          - اختيار أقوى الأبطال المؤهلين وفق حالات الحلبة الرسمية (1, 4, 5, 6).
          - حساب سعة الحلبة (is_arena=True يستثني برج السديم) مع استبعاد إضافة مهارات
            الأبطال (القلعة التي حُسبت معها رُفضت 853008 من السيرفر) ثم تطبيق معامل المعايرة.
          - ملء السعة بأقوى الجنود من كامل جيش القلعة (ALL_ARMY).
        """
        from tasks.march_manager import MarchManagerTask
        from tasks.march_capacity import calculate_march_capacity

        mgr = MarchManagerTask(self.conn, self.log)
        live_mem = mgr._get_live_snapshot()
        saved_army = my_arena_data.get("armyInfo", [])
        raw_arms = my_arena_data.get("armsInfo")
        raw_beasts = my_arena_data.get("divineBeastInfo")
        arms_info = list(raw_arms) if isinstance(raw_arms, list) else []
        divine_beast_info = list(raw_beasts) if isinstance(raw_beasts, list) else []
        saved_fc = self._safe_int(my_arena_data.get("fightCapacity"), 0)

        max_heroes = self.get_max_battle_hero_num() if hasattr(self, "get_max_battle_hero_num") else 5
        selected_hero_ids = self._get_arena_eligible_heroes(max_heroes)
        hero_info = [{"heroID": hid} for hid in selected_hero_ids]

        cap_res = calculate_march_capacity(live_mem, hero_ids=selected_hero_ids or None, is_arena=True)
        cap_full = self._safe_int(cap_res.get("total"), 0)
        hero_det = cap_res.get("hero_details") if isinstance(cap_res.get("hero_details"), dict) else {}
        hero_skill_add = sum(
            self._safe_int(h.get("skill_march_add"), 0)
            for h in (hero_det.get("heroes") or [])
            if isinstance(h, dict)
        )
        cap_base = max(self._safe_int(cap_res.get("base_without_heroes"), 0), cap_full - hero_skill_add)
        scale = self._arena_cap_ratio() if cap_scale is None else min(1.0, max(0.3, float(cap_scale)))
        arena_cap = int(cap_base * scale)

        all_soldiers_map = self._get_arena_all_soldiers(mgr, live_mem)
        enriched = []
        for sid, cnt in all_soldiers_map.items():
            if sid > 0 and cnt > 0:
                lv = sid % 100
                enriched.append((mgr._get_soldier_combat_power(sid, lv), lv, sid, cnt))
        enriched.sort(reverse=True)

        army_info: List[Dict[str, int]] = []
        remaining_cap = arena_cap
        dynamic_army_power = 0.0
        total_arena_soldiers = 0
        for unit_pwr, _lv, sid, cnt in enriched:
            if remaining_cap <= 0:
                break
            take = min(cnt, remaining_cap)
            if take > 0:
                army_info.append({"id": sid, "num": take})
                dynamic_army_power += take * unit_pwr
                total_arena_soldiers += take
                remaining_cap -= take

        # احتياطي: إذا لم يوجد جنود بالذاكرة لحظياً نستخدم التشكيلة المحفوظة مقصوصة على سعة الحلبة
        if not army_info and isinstance(saved_army, list) and len(saved_army) > 0:
            rem_saved = arena_cap if arena_cap > 0 else float("inf")
            for itm in saved_army:
                if rem_saved <= 0:
                    break
                if isinstance(itm, dict):
                    sid = self._safe_int(itm.get("id"), 0)
                    num = self._safe_int(itm.get("num"), 0)
                    take = int(min(num, rem_saved)) if sid > 0 and num > 0 else 0
                    if take > 0:
                        army_info.append({"id": sid, "num": take})
                        dynamic_army_power += take * mgr._get_soldier_combat_power(sid, sid % 100)
                        total_arena_soldiers += take
                        if rem_saved != float("inf"):
                            rem_saved -= take

        saved_army_power = 0.0
        if isinstance(saved_army, list):
            for itm in saved_army:
                if isinstance(itm, dict):
                    sid = self._safe_int(itm.get("id"), 0)
                    num = self._safe_int(itm.get("num"), 0)
                    saved_army_power += num * mgr._get_soldier_combat_power(sid, sid % 100)
        heroes_base_fc = max(0.0, float(saved_fc) - saved_army_power)
        my_dynamic_fc = int(max(saved_fc, dynamic_army_power + heroes_base_fc))

        bd = cap_res.get("breakdown") if isinstance(cap_res.get("breakdown"), dict) else {}
        bva = bd.get("buff_value_add") if isinstance(bd.get("buff_value_add"), dict) else {}
        attr_d = bd.get("attr_add") if isinstance(bd.get("attr_add"), dict) else {}
        base_val = self._safe_int(cap_res.get("base"), 0)
        base_add = self._safe_int(cap_res.get("add"), 0)
        hero_add_num = max(0, self._safe_int(cap_res.get("hero_total"), 0) - hero_skill_add)
        detail_c = {
            "base": base_val,
            "default": self._safe_int(bd.get("default"), 0),
            "tech_add": self._safe_int(bd.get("technology_flat"), 0),
            "buff_value_add": self._safe_int(bva.get("subtotal"), 0),
            "nebula_tower_add": 0,
            "attrValue": self._safe_int(attr_d.get("subtotal"), 0),
            "buff_add": self._safe_int(bd.get("percent_bonus_soldiers"), 0),
            "heroAddNum": hero_add_num,
            "godarmsadd": 0,
            "armyDivineBeastAddCount": 0,
            "total_add": base_add + hero_add_num,
            "total": arena_cap,
        }

        return {
            "army_info": army_info,
            "hero_info": hero_info,
            "selected_hero_ids": selected_hero_ids,
            "arms_info": arms_info,
            "divine_beast_info": divine_beast_info,
            "arena_cap": arena_cap,
            "cap_full": cap_full,
            "cap_base": cap_base,
            "scale": scale,
            "hero_skill_add": hero_skill_add,
            "hero_total": self._safe_int(cap_res.get("hero_total"), 0),
            "base_no_heroes": self._safe_int(cap_res.get("base_without_heroes"), 0),
            "total_soldiers": total_arena_soldiers,
            "my_dynamic_fc": my_dynamic_fc,
            "detail_c": detail_c,
        }

    async def _ensure_defend_formation(
        self,
        battle_type: int,
        arena_key: str,
        arena_name: str,
        my_arena_data: Dict[str, Any],
    ) -> tuple[bool, bool, Optional[Dict[str, Any]], int, str]:
        """
        التحقق من وجود تشكيلة دفاعية في الحلبة؛ وإن كانت فارغة يشكّل ويعيّن أقوى فيلق دفاعي
        تلقائياً عبر الأمر الرسمي REQ_ARENA_SET_DEFEND (CMD 2056 / SubCMD 4).
        يعيد: (is_ready, did_set_defense, formation_or_None, server_fc, error_or_skip_reason)
        """
        if self._has_defend_formation(arena_key):
            return True, False, None, self._safe_int(my_arena_data.get("fightCapacity"), 0), ""

        # تهدئة بعد استنفاد محاولات المعايرة بكود 853008: لا تُكرّر طلبات مرفوضة على السيرفر
        cooldown_until = float(getattr(self.conn, "_arena_cap_cooldown_until", 0.0) or 0.0)
        if cooldown_until > time.time():
            mins = int((cooldown_until - time.time()) // 60) + 1
            self.log(
                f"⏳ [الحلبة] تعيين الدفاع مؤجل لمدة ~{mins} دقيقة بعد رفض السيرفر المتكرر (853008) — لا طلبات إضافية."
            )
            return False, False, None, 0, "تعيين الدفاع مؤجل بعد رفض السيرفر (853008)"

        base_ratio = self._arena_cap_ratio()
        scales = [base_ratio] + [base_ratio * f for f in ARENA_CAP_RETRY_FACTORS]
        formation: Dict[str, Any] = {}
        for attempt, scale in enumerate(scales):
            formation = self._build_arena_formation(my_arena_data, cap_scale=scale)
            if not formation["army_info"] or formation["arena_cap"] <= 0:
                self.log(
                    f"ℹ️ لا توجد قوات بالقلعة لتشكيل فيلق دفاعي في {arena_name} — تم التجاوز بأمان (0-Network)."
                )
                return False, False, None, 0, "لا توجد قوات بالقلعة لتشكيل فيلق دفاعي في الحلبة"

            retry_note = f" [محاولة معايرة {attempt}/{len(scales) - 1}]" if attempt else ""
            self.log(
                f"🛡️ [الحلبة] لم تُعثر على تشكيلة دفاعية في {arena_name} — تعيين أقوى فيلق دفاعي تلقائياً{retry_note} "
                f"({formation['total_soldiers']:,}/{formation['arena_cap']:,} جندي | أبطال: {formation['selected_hero_ids']})..."
            )
            defend_payload = {
                "arenaType": battle_type,
                "armyInfo": formation["army_info"],
                "heroInfo": formation["hero_info"],
                "armsInfo": formation["arms_info"],
                "divineBeastInfo": formation["divine_beast_info"],
                "detail_c": formation["detail_c"],
                "bufflist_c": [],
            }
            r_def = await self.safe_query(
                CMD_ARENA_MODULE,
                REQ_ARENA_SET_DEFEND,
                defend_payload,
                min_delay=0.5,
                max_delay=1.0,
            )
            if r_def and str(r_def.get("err", "0")).strip() in ("", "0", "Err_None"):
                break

            err_code = str(r_def.get("err", "unknown")) if isinstance(r_def, dict) else "timeout"
            self.log(f"⚠️ [الحلبة] تعذر تعيين تشكيلة الدفاع في {arena_name} (كود السيرفر: {err_code}).")
            if err_code != ARENA_ERR_MAX_ARMY:
                return False, False, None, 0, f"فشل تعيين تشكيلة الدفاع ({err_code})"

            # رفض 853008 (Err_ARENA_MAX_ARENA_ARMY): العدد المرسل يتجاوز سقف السيرفر — تشخيص موجز ثم معايرة محدودة
            self.log(
                f"🔬 [الحلبة][تشخيص 853008] المرسَل={formation['arena_cap']:,} | السعة الكلية بمهارات الأبطال={formation['cap_full']:,} "
                f"| أساس بلا أبطال={formation['base_no_heroes']:,} | إضافة الأبطال={formation['hero_total']:,} "
                f"(منها مهارات={formation['hero_skill_add']:,}) | معامل={formation['scale']:.2f} | قلعة Lv.{self.castle_level}"
            )
            if attempt >= len(scales) - 1:
                setattr(self.conn, "_arena_cap_cooldown_until", time.time() + ARENA_CAP_COOLDOWN_SEC)
                self.log(
                    f"🛑 [الحلبة] استنفدت محاولات المعايرة الآمنة — إيقاف محاولات تعيين الدفاع لمدة "
                    f"{ARENA_CAP_COOLDOWN_SEC // 3600} ساعات لحماية الحساب."
                )
                return False, False, None, 0, f"فشل تعيين تشكيلة الدفاع ({err_code})"
            await asyncio.sleep(random.uniform(1.5, 3.0))

        # نجاح بعد معايرة: حفظ المعامل المقبول لكي تنجح الدورات القادمة من أول محاولة
        if formation.get("scale", 1.0) < base_ratio:
            setattr(self.conn, "_arena_cap_ratio", float(formation["scale"]))
            self.log(
                f"💾 [الحلبة] تم اعتماد معامل سعة معاير {formation['scale']:.2f} لهذه القلعة "
                f"(المقبول من السيرفر: {formation['arena_cap']:,})."
            )

        rsp_def = r_def.get("data", {}).get("rspdata") if isinstance(r_def.get("data"), dict) else None
        if not isinstance(rsp_def, dict):
            rsp_def = r_def.get("rspdata") if isinstance(r_def.get("rspdata"), dict) else {}
        server_fc = self._safe_int(rsp_def.get("fightCapacity"), formation["my_dynamic_fc"])

        self.log(
            f"✅ [الحلبة] تم تشكيل وتعيين الفيلق الدفاعي في {arena_name} بنجاح "
            f"(جنود: {formation['total_soldiers']:,}/{formation['arena_cap']:,} | قوة الدفاع: {server_fc:,})."
        )
        return True, True, formation, server_fc, ""

    async def run(self) -> TaskResult:
        # ═════════════════════════════════════════════════════════════════════
        # 1. الفحص القبلي من الذاكرة الحية (0-Network Pre-flight Checks)
        # ═════════════════════════════════════════════════════════════════════

        # أ. فحص مستوى القلعة
        c_lv = self.castle_level
        if c_lv < MIN_REQ_CASTLE_LEVEL:
            self.log(
                f"ℹ️ الحلبة غير متاحة (تتطلب قلعة مستوى {MIN_REQ_CASTLE_LEVEL} على الأقل، الحالي: Lv.{c_lv}) — تم التجاوز بأمان (0-Network)."
            )
            return TaskResult.skip(f"تتطلب قلعة مستوى {MIN_REQ_CASTLE_LEVEL} (الحالي: {c_lv})")

        # ب. فحص متحكم الحلبة في الذاكرة الحية
        arena_ctrl = self.get_ctrl("playerArenaCtrl")
        if not isinstance(arena_ctrl, dict):
            self.log("ℹ️ بيانات الحلبة غير متوفرة في الذاكرة الحية — تم التجاوز بأمان.")
            return TaskResult.skip("بيانات الحلبة غير متوفرة")

        # ج. تحديد نوع الحلبة المفضل وسلوك التبديل الذكي
        preferred_mode = str(self.config.get("arena_type", "kingdom")).lower()
        battle_type = ARENA_TYPE_LOCAL
        arena_key = "localArena"
        arena_name = "حلبة المملكة"

        if preferred_mode == "global":
            global_data = arena_ctrl.get("globalArena", {})
            if isinstance(global_data, dict) and int(global_data.get("arenaStatus", 0) or 0) == 1:
                battle_type = ARENA_TYPE_GLOBAL
                arena_key = "globalArena"
                arena_name = "حلبة العالم"
            else:
                self.log("ℹ️ حلبة العالم مغلقة حالياً (تفتح أيام الأحد) — التبديل التلقائي لحلبة المملكة لضمان إنجاز النشاط اليومي.")
                battle_type = ARENA_TYPE_LOCAL
                arena_key = "localArena"
                arena_name = "حلبة المملكة"

        my_arena_data = arena_ctrl.get(arena_key, {})
        if not isinstance(my_arena_data, dict) or not my_arena_data:
            self.log(f"ℹ️ بيانات {arena_name} غير متوفرة بالذاكرة — تم التجاوز بأمان.")
            return TaskResult.skip("بيانات نوع الحلبة غير متوفرة")

        # ═════════════════════════════════════════════════════════════════════
        # 2. استلام جوائز الترتيب التراكمية (كل 6 ساعات)
        # ═════════════════════════════════════════════════════════════════════
        auto_claim = bool(self.config.get("auto_claim_rewards", True))
        pending_rewards = my_arena_data.get("rewards", [])
        claimed_rank_rewards = False
        if auto_claim and isinstance(pending_rewards, list) and len(pending_rewards) > 0:
            self.log(f"🎁 استلام جوائز ترتيب {arena_name} التراكمية ({len(pending_rewards)} جولة متراكمة)...")
            r_reward = await self.safe_query(
                CMD_ARENA_MODULE,
                REQ_ARENA_GET_REWARD,
                {"arenaType": battle_type},
                min_delay=0.4,
                max_delay=0.8,
            )
            if r_reward and str(r_reward.get("err", "0")) == "0":
                claimed_rank_rewards = True
                self.log(f"✅ تم استلام جوائز ترتيب {arena_name} بنجاح.")
            else:
                err_code = str(r_reward.get("err", "unknown")) if r_reward else "timeout"
                self.log(f"⚠️ تعذر استلام جوائز الحلبة (كود السيرفر: {err_code}).")

        # ═════════════════════════════════════════════════════════════════════
        # 2.5 التحقق من تشكيلة الدفاع وتعيينها تلقائياً عند الغياب (2056/4)
        # ═════════════════════════════════════════════════════════════════════
        def_ready, did_set_defense, prepared_formation, server_def_fc, def_err = await self._ensure_defend_formation(
            battle_type=battle_type,
            arena_key=arena_key,
            arena_name=arena_name,
            my_arena_data=my_arena_data,
        )
        if not def_ready:
            if claimed_rank_rewards:
                return TaskResult.ok(
                    f"تم استلام جوائز ترتيب {arena_name} التراكمية (تخطي التحدي: {def_err})"
                )
            return TaskResult.skip(def_err)

        # إعادة قراءة بيانات الحلبة من الذاكرة الحية بعد تحديث LiveMemoryEngine._handle_cmd_2056
        if did_set_defense:
            refreshed_ctrl = self.get_ctrl("playerArenaCtrl")
            if isinstance(refreshed_ctrl, dict) and isinstance(refreshed_ctrl.get(arena_key), dict):
                my_arena_data = refreshed_ctrl[arena_key]

        # ═════════════════════════════════════════════════════════════════════
        # 3. فحص تقدم النشاط اليومي والمحاولات المتبقية (0-Network Pre-flight)
        # ═════════════════════════════════════════════════════════════════════
        arena_mode = str(self.config.get("mode", "daily") or "daily").lower().strip()
        if arena_mode not in ("daily", "per_cycle"):
            arena_mode = "daily"

        everyday_ctrl = self.get_ctrl("everydayTaskCtrl") or self.get_ctrl("everydayTask")
        cur_challenges = 0
        if isinstance(everyday_ctrl, dict):
            event_info = everyday_ctrl.get("eventInfo", {})
            if isinstance(event_info, dict):
                cur_challenges = int(event_info.get(DAILY_QUEST_TYPE_ARENA, 0) or 0)

        # في وضع daily فقط نتوقف عند اكتمال 3/3، أما في per_cycle ننفذ تحدياً واحداً كل دورة
        if arena_mode == "daily" and cur_challenges >= TARGET_DAILY_CHALLENGES:
            if did_set_defense or claimed_rank_rewards:
                parts = []
                if did_set_defense:
                    parts.append(f"تعيين الفيلق الدفاعي في {arena_name}")
                if claimed_rank_rewards:
                    parts.append(f"استلام جوائز ترتيب {arena_name} التراكمية")
                return TaskResult.ok(
                    f"تم {' و '.join(parts)} (تحديات النشاط اليومي مكتملة {cur_challenges}/{TARGET_DAILY_CHALLENGES})"
                )
            self.log(
                f"ℹ️ تم إنجاز تحديات الحلبة بالنشاط اليومي مسبقاً ({cur_challenges}/{TARGET_DAILY_CHALLENGES}) — تم التجاوز بأمان (0-Network)."
            )
            return TaskResult.skip(f"مكتملة بالنشاط اليومي مسبقاً ({cur_challenges}/{TARGET_DAILY_CHALLENGES})")

        remain_times = int(my_arena_data.get("remainTimes", 0) or 0)
        if remain_times <= 0:
            if did_set_defense or claimed_rank_rewards:
                parts = []
                if did_set_defense:
                    parts.append(f"تعيين الفيلق الدفاعي في {arena_name}")
                if claimed_rank_rewards:
                    parts.append(f"استلام جوائز ترتيب {arena_name} التراكمية")
                return TaskResult.ok(f"تم {' و '.join(parts)} (لا توجد محاولات تحدٍ متبقية اليوم)")
            self.log(f"ℹ️ لا توجد محاولات تحدٍ مجانية متبقية في {arena_name} اليوم — تم التجاوز بأمان (0-Network).")
            return TaskResult.skip("لا توجد محاولات مجانية متبقية")

        # فاصل بشري قصير بعد تعيين الدفاع قبل الانتقال لاستعلام الخصوم وخوض التحديات في نفس الدورة
        if did_set_defense:
            await asyncio.sleep(random.uniform(1.5, 2.5))

        # ═════════════════════════════════════════════════════════════════════
        # 3.5 بناء أقوى تشكيلة هجوم ديناميكياً (ملء 100% من سعة الحلبة عبر ALL_ARMY)
        # ═════════════════════════════════════════════════════════════════════
        formation = prepared_formation if prepared_formation is not None else self._build_arena_formation(my_arena_data)
        army_info = formation["army_info"]
        hero_info = formation["hero_info"]
        selected_hero_ids = formation["selected_hero_ids"]
        arms_info = formation["arms_info"]
        divine_beast_info = formation["divine_beast_info"]
        arena_cap = formation["arena_cap"]
        total_arena_soldiers = formation["total_soldiers"]
        arena_group = int(my_arena_data.get("arenaGroup", 1) or 1)
        live_fc = self._safe_int(my_arena_data.get("fightCapacity"), 0)
        my_dynamic_fc = max(formation["my_dynamic_fc"], server_def_fc, live_fc)

        if not army_info:
            self.log("ℹ️ لا توجد قوات متاحة ولا تشكيلة حلبة محفوظة — تم التجاوز بأمان.")
            return TaskResult.skip("لا توجد قوات لتشكيل جيش الحلبة")

        self.log(
            f"🛡️ [الحلبة] تجهيز أقوى تشكيلة هجوم: {total_arena_soldiers:,}/{arena_cap:,} جندي "
            f"| أبطال: {selected_hero_ids} | القوة التقديرية: {my_dynamic_fc:,}"
        )

        # ═════════════════════════════════════════════════════════════════════
        # 4. استعلام قائمة الخصوم (Ground State)
        # ═════════════════════════════════════════════════════════════════════
        self.log(
            f"⚔️ استعلام خصوم {arena_name} (المحاولات المتاحة: {remain_times}، المنجز بالنشاط: {cur_challenges}/{TARGET_DAILY_CHALLENGES})..."
        )
        r_ground = await self.safe_query(
            CMD_ARENA_MODULE,
            REQ_ARENA_GROUND_STATE,
            {"arenaType": battle_type},
            min_delay=0.5,
            max_delay=1.0,
        )
        if not r_ground or str(r_ground.get("err", "0")) != "0":
            err_code = str(r_ground.get("err", "unknown")) if r_ground else "timeout"
            self.log(f"⚠️ تعذر استعلام خصوم الحلبة (كود السيرفر: {err_code}).")
            return TaskResult.fail(f"فشل استعلام الخصوم ({err_code})")

        rspdata = r_ground.get("data", {}).get("rspdata") or r_ground.get("rspdata", {})
        enemy_list = rspdata.get("enemyInfo", [])
        if not enemy_list or not isinstance(enemy_list, list):
            self.log("⚠️ قائمة خصوم الحلبة فارغة — تم التجاوز.")
            return TaskResult.skip("قائمة الخصوم فارغة")

        # ═════════════════════════════════════════════════════════════════════
        # 5. حلقة التحديات (انتقاء خصم قابل للهزيمة حسابياً + إيقاف فوري عند أول هزيمة)
        # ═════════════════════════════════════════════════════════════════════
        MIN_ARENA_WIN_MARGIN = 1.15  # هامش أمان حسابي (+15% فوق قوة الخصم)
        success_battles = 0
        defeated_stop = False

        def _pick_beatable_target(enemies: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
            valid = [e for e in enemies if isinstance(e, dict)]
            if not valid:
                return None
            # 1) الأولوية القصوى لأضعف روبوت قابل للهزيمة
            robots = [
                e for e in valid
                if (e.get("robotFlag") is True or str(e.get("robotFlag", "")).lower() == "true")
            ]
            robots.sort(key=lambda e: int(e.get("fightCapacity", 0) or 0))
            for r in robots:
                r_pwr = int(r.get("fightCapacity", 0) or 0)
                if r_pwr <= 0 or my_dynamic_fc >= r_pwr * MIN_ARENA_WIN_MARGIN:
                    return r
            # 2) إن لم يوجد روبوت قابل للهزيمة، نختار أضعف خصم في القائمة بشرط تفوقنا الحسابي عليه
            valid.sort(key=lambda e: int(e.get("fightCapacity", 0) or 0))
            weakest = valid[0]
            w_pwr = int(weakest.get("fightCapacity", 0) or 0)
            if w_pwr <= 0 or my_dynamic_fc >= w_pwr * MIN_ARENA_WIN_MARGIN:
                return weakest
            return None

        max_battles_this_cycle = 1 if arena_mode == "per_cycle" else max(0, TARGET_DAILY_CHALLENGES - cur_challenges)
        battles_attempted_this_cycle = 0

        while battles_attempted_this_cycle < max_battles_this_cycle and remain_times > 0 and len(enemy_list) > 0:
            if not self.is_connected:
                self.log("⚡ [الحلبة] انقطع الاتصال ببوابة اللعبة — إيقاف التحديات فوراً.")
                break

            target = _pick_beatable_target(enemy_list)

            # إذا لم نجد خصماً قابلاً للهزيمة حسابياً، نحدث القائمة مجاناً حتى 3 محاولات
            refresh_attempts = 0
            while target is None and refresh_attempts < MAX_ROBOT_REFRESH_ATTEMPTS:
                if not self.is_connected:
                    break
                refresh_attempts += 1
                weakest_now = min(
                    (int(e.get("fightCapacity", 0) or 0) for e in enemy_list if isinstance(e, dict)),
                    default=0,
                )
                self.log(
                    f"🔄 جميع الخصوم الحاليين أقوى حسابياً (أضعف خصم: {weakest_now:,} | قوتنا: {my_dynamic_fc:,}) — "
                    f"تحديث قائمة الخصوم مجاناً ({refresh_attempts}/{MAX_ROBOT_REFRESH_ATTEMPTS})..."
                )
                r_refresh = await self.safe_query(
                    CMD_ARENA_MODULE,
                    REQ_ARENA_REFRESH_RIVAL,
                    {"arenaType": battle_type},
                    min_delay=0.8,
                    max_delay=1.5,
                )
                if r_refresh and str(r_refresh.get("err", "0")) == "0":
                    refresh_data = r_refresh.get("data", {}).get("rspdata") or r_refresh.get("rspdata", {})
                    refreshed_enemies = refresh_data.get("enemyInfo", [])
                    if refreshed_enemies and isinstance(refreshed_enemies, list):
                        enemy_list = refreshed_enemies
                        target = _pick_beatable_target(enemy_list)
                else:
                    self.log("⚠️ تعذر تحديث قائمة خصوم الحلبة من السيرفر.")
                    break

            if target is None:
                self.log(
                    f"🛡️ لم يُعثر على خصم يمكن هزيمته حسابياً بعد {refresh_attempts} تحديثات "
                    f"(قوتنا: {my_dynamic_fc:,}) — تخطي المهمة بأمان."
                )
                break

            target_power = int(target.get("fightCapacity", 0) or 0)
            target_uid = target.get("uid")
            if target_uid is not None:
                try:
                    target_uid = int(target_uid)
                except (ValueError, TypeError):
                    pass
            target_rank = int(target.get("rank", 0) or 0)
            target_nick = str(target.get("nickName", "خصم"))
            is_robot = target.get("robotFlag") is True or str(target.get("robotFlag", "")).lower() == "true"
            kind_lbl = "الروبوت" if is_robot else "الخصم"

            self.log(
                f"🗡️ بدء تحدي الحلبة ({cur_challenges + 1}/{TARGET_DAILY_CHALLENGES}) ضد {kind_lbl} [{target_nick}] "
                f"(الرتبة: #{target_rank} | قوة الخصم: {target_power:,} | قوتنا: {my_dynamic_fc:,})..."
            )
            challenge_payload = {
                "targetUid": target_uid,
                "targetRank": target_rank,
                "nickName": target_nick,
                "arenaType": battle_type,
                "arenaGroup": arena_group,
                "armyInfo": army_info,
                "heroInfo": hero_info,
                "armsInfo": arms_info,
                "divineBeastInfo": divine_beast_info,
            }

            r_fight = await self.safe_query(
                CMD_ARENA_MODULE,
                REQ_ARENA_ARENA_CHALLENGE,
                challenge_payload,
                min_delay=1.5,
                max_delay=2.8,
            )

            if not r_fight or str(r_fight.get("err", "0")) != "0":
                err_code = str(r_fight.get("err", "unknown")) if r_fight else "timeout"
                self.log(f"⚠️ فشل تنفيذ تحدي الحلبة (كود السيرفر: {err_code}).")
                break

            fight_rsp = r_fight.get("data", {}).get("rspdata") or r_fight.get("rspdata", {})
            b_win = bool(fight_rsp.get("bWin", False))
            new_rank = fight_rsp.get("rank", target_rank)
            server_remain = fight_rsp.get("remainTimes")
            new_enemies = fight_rsp.get("enemyInfo", [])

            remain_times = int(server_remain) if server_remain is not None else max(0, remain_times - 1)
            battles_attempted_this_cycle += 1
            cur_challenges += 1

            if not b_win:
                defeated_stop = True
                self.log(
                    f"🛑 هزيمة في الحلبة ضد [{target_nick}] (قوة الخصم: {target_power:,}) — "
                    f"إيقاف مهمة الحلبة بالكامل وتخطي باقي التحديات فوراً وفق قواعد الحماية."
                )
                break

            success_battles += 1
            self.log(
                f"✅ اكتمال التحدي: فوز ساحق 🏆 | الرتبة: #{new_rank} | "
                f"إنجاز النشاط اليومي: {cur_challenges}/{TARGET_DAILY_CHALLENGES} | المحاولات المتبقية: {remain_times}"
            )

            if new_enemies and isinstance(new_enemies, list):
                enemy_list = new_enemies

            if battles_attempted_this_cycle < max_battles_this_cycle and remain_times > 0:
                await asyncio.sleep(random.uniform(2.0, 3.5))

        if success_battles > 0:
            def_note = " (مع تعيين الدفاع تلقائياً)" if did_set_defense else ""
            stop_note = " (توقف بعد رصد هزيمة)" if defeated_stop else ""
            return TaskResult.ok(
                f"تم الفوز في {success_battles} تحديات بـ {arena_name}{def_note}{stop_note} ({cur_challenges}/{TARGET_DAILY_CHALLENGES})"
            )
        if did_set_defense or claimed_rank_rewards:
            parts = []
            if did_set_defense:
                parts.append(f"تعيين الفيلق الدفاعي في {arena_name}")
            if claimed_rank_rewards:
                parts.append(f"استلام جوائز ترتيب {arena_name} التراكمية")
            return TaskResult.ok(f"تم {' و '.join(parts)} وتخطي التحديات بأمان")
        if defeated_stop:
            return TaskResult.skip("تم إيقاف وتخطي مهمة الحلبة فوراً بعد رصد هزيمة في التحدي الأول")
        return TaskResult.skip("لم يتم تنفيذ أي تحديات في الحلبة (لا يوجد خصم قابل للهزيمة حسابياً)")