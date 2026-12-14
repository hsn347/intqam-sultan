# -*- coding: utf-8 -*-
"""
tasks/alliance_hunt.py — مهمة صيد التحالف اليومية (Alliance Hunt — 3 جولات يومياً)
══════════════════════════════════════════════════════════════════════════════════════

مطابقة 100% لسورس اللعبة الرسمي (game_file/src):
  - allianceHuntCtrl.lua   : CMD 2074 (1=Challenge, 2=Hit + clientData checksum, 5=Exit), NOTIFY 426
  - allianceHuntBattleView.lua : العد التنازلي (3s)، توقيت ظهور الفرائس (beginTime/100)،
                                 الرمي العادي/الخارق (NORMAL_ATTACK=1 / SUPER_ATTACK=2)،
                                 شريط الطاقة (5 إصابات رأس -> strafeStatus=1 لمدة 6 ثوانٍ)،
                                 إدارة الأسهم (25 سهم + 5 من الفريسة 1600)، والخروج النظيف.
  - allianceHuntPrey.lua   : سرعة ومدة عبور الفريسة (15 / (speed / 100)) ومنطق HP.
  - wholeDefine.lua        : HUNTING_MAX_TIMES=3, HUNTING_ROUND_TIME=90, HUNTING_MAX_ARROW=25.
  - gameConstantVarDef.lua : ALLIANCE_HUNT_CASTLE_LV_MIN=4.
  - nodeRankItem.lua       : فلترة الأبطال (استبعاد DEAD/CAPTURED و guideHistory).

الالتزام الدستوري الكامل:
  - المادة 1 (Zero-Query): 0 طلبات استعلام شبكية (استهداف الروبوت target=0 دون إرسال 2074/4).
  - المادة 2 (Read-Only): عدم تعديل conn.init_data يدوياً؛ التحديث حصراً عبر LiveMemoryEngine (NOTIFY 426 وردود 2074/1 و2074/5).
  - المادة 3 (دوال منظمة): تغليف كل قراءات الذاكرة الحية في دوال مستقلة بزمن 0ms.
  - المادة 6 (صفر طلب مرفوض): فحص مسبق كامل وتوقف فوري عند أي فشل تمهيدي.
  - المادة 9 (أمان الحظر): محاكاة بشرية واقعية بالكامل (توقيت ظهور الفرائس، تنوع الضربات والأخطاء الطبيعية، فواصل زمنية بشرية، checksum مطابق حرفياً).
  python tools/probe_monster_search_range.py --email LUCIFER@g4.coom --min-lv 10 --max-lv 15 --nebula
"""

from __future__ import annotations

import asyncio
import json
import random
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from tasks.base_task import BaseTask, TaskResult

# ════════════════════════════════════════════════════════════════════
# ثوابت البروتوكول واللعبة الرسمية (موثقة حرفياً من ملفات Lua)
# ════════════════════════════════════════════════════════════════════

CMD_ALLIANCE_HUNTING = "2074"        # gCmd.CMD_ALLIANCE_HUNTING_MODULE (cmdDef.lua:1905)
SUB_HUNT_CHALLENGE = "1"             # gCmd.REQ_ALLIANCE_HUNTING_CHALLEGE (cmdDef.lua:1906)
SUB_HUNT_HIT = "2"                   # gCmd.REQ_ALLIANCE_HUNTING_HIT (cmdDef.lua:1907)
SUB_HUNT_EXIT = "5"                  # gCmd.REQ_ALLIANCE_HUNTING_EXIT (cmdDef.lua:1910)

ALLIANCE_HUNT_CASTLE_LV_MIN = 4      # gameConstantVarDef.lua:188
HUNTING_MAX_TIMES_DEFAULT = 3        # wholeDefine.lua:874
HUNTING_ROUND_TIME = 90.0            # wholeDefine.lua:875 (ثانية)
HUNTING_STRAFE_MODE_TIME = 6.0       # wholeDefine.lua:876 (ثانية)
HUNTING_MAX_ARROW = 25               # wholeDefine.lua:877
HUNTING_MAX_ENERGY = 5               # wholeDefine.lua:878
HUNTING_DE_ENERGY_POINT = 3          # wholeDefine.lua:880

HIT_TYPE_NORMAL = 1                  # HUNTING_HIT_TYPE.NORMAL_ATTACK (wholeDefine.lua:885)
HIT_TYPE_SUPER = 2                   # HUNTING_HIT_TYPE.SUPER_ATTACK / Headshot (wholeDefine.lua:886)

TARGET_ROBOT_UID = 0                 # allianceHuntBattleView.lua:157-160 (uid==0 -> الروبوت، بدون 2074/4)
DEFAULT_MULTIPLE_TIMES = 1           # جولة فردية طبيعية

# سرعات الفرائس الرسمية من hunt_master_config.lua لحساب مدة بقاء الفريسة على الشاشة
# المدة الرسمية من allianceHuntPrey.lua:11,39 => 15.0 / (speed / 100.0)
PREY_SPEED_MAP: Dict[int, float] = {
    1600: 220.0,   # حياة 1، تعطي +5 أسهم
    1601: 100.0,   # حياة 2
    1602: 145.0,   # حياة 2
    1603: 170.0,   # حياة 2
    1604: 130.0,   # حياة 2
}
BASE_PREY_WALK_TIME = 15.0

# حالات البطل المستبعدة في صيد التحالف (nodeRankItem.lua:101-107)
# مسموح: NORMAL(0), BATTLE(1), DEFEND(2), ESCAPE(5) | مستبعد: DEAD(3), CAPTURED(4)
EXCLUDED_HERO_STATES: Set[int] = {3, 4}


def calc_alliance_hunt_checksum(hit_info: List[Dict[str, int]]) -> int:
    """
    حساب قيمة التحقق الرسمية المطابقة حرفياً لدالة allianceHuntCtrl:getCheckSum(hitInfo)
    في allianceHuntCtrl.lua:14-25 (مجموع قيم بايتات ASCII لنص JSON المضغوط).
    """
    raw = json.dumps(hit_info, ensure_ascii=False, separators=(",", ":"))
    return sum(raw.encode("utf-8"))


class AllianceHuntTask(BaseTask):
    """
    مهمة صيد التحالف اليومية (3 جولات يومياً ضد الروبوت بسلوك بشري واقعي كامل).
    """

    name = "alliance_hunt"

    # ════════════════════════════════════════════════════════════════
    # 1. دوال قراءة الذاكرة الحية المصنّفة (0ms / Read-Only — المادة 3)
    # ════════════════════════════════════════════════════════════════

    def _get_hunt_ctrl(self) -> Optional[Dict[str, Any]]:
        """قراءة متحكم صيد التحالف من الذاكرة الحية فقط (0-Network)."""
        ctrl = self.get_ctrl("allianceHuntingCtrl")
        return ctrl if isinstance(ctrl, dict) and ctrl else None

    def _get_alliance_id(self) -> int:
        """التحقق من عضوية التحالف من الذاكرة الحية فقط (0-Network)."""
        alliance_ctrl = self.get_ctrl("allianceCtrl")
        if not isinstance(alliance_ctrl, dict) or not alliance_ctrl:
            return 0
        minfo = alliance_ctrl.get("memberinfo", {})
        if isinstance(minfo, dict):
            inner = minfo.get("minfo", {})
            if isinstance(inner, dict) and self._safe_int(inner.get("aid"), 0) > 0:
                return self._safe_int(inner.get("aid"), 0)
        ainfo = alliance_ctrl.get("allianceInfo", {})
        if isinstance(ainfo, dict):
            prop = ainfo.get("property", {})
            if isinstance(prop, dict) and self._safe_int(prop.get("aid"), 0) > 0:
                return self._safe_int(prop.get("aid"), 0)
        for sub_key in ("territoryData", "buildData"):
            sub_val = alliance_ctrl.get(sub_key, {})
            if isinstance(sub_val, dict) and self._safe_int(sub_val.get("aid"), 0) > 0:
                return self._safe_int(sub_val.get("aid"), 0)
        return self._safe_int(alliance_ctrl.get("aid"), 0)

    def _get_remaining_challenge_times(self) -> Tuple[int, int, int]:
        """
        حساب الجولات اليومية المتبقية من الذاكرة الحية (0ms):
        يعيد (remaining, used_times, max_times) مطابقاً لـ allianceHuntCtrl:getChanllengeTimes().
        """
        ctrl = self._get_hunt_ctrl()
        if not ctrl:
            return 0, 0, HUNTING_MAX_TIMES_DEFAULT
        max_times = self._safe_int(ctrl.get("maxHuntingTimes"), HUNTING_MAX_TIMES_DEFAULT)
        if max_times <= 0:
            max_times = HUNTING_MAX_TIMES_DEFAULT
        used_times = max(0, self._safe_int(ctrl.get("challengeTimes"), 0))
        remaining = max(0, max_times - used_times)
        return remaining, used_times, max_times

    def _get_guide_history(self) -> Set[int]:
        """قراءة قائمة الأبطال الذين شاركوا اليوم بالفعل (guideHistory) لمنع إعادة استخدامهم."""
        ctrl = self._get_hunt_ctrl()
        if not ctrl:
            return set()
        raw = ctrl.get("guideHistory")
        used: Set[int] = set()
        if isinstance(raw, list):
            for item in raw:
                hid = self._safe_int(item, 0)
                if hid > 0:
                    used.add(hid)
        elif isinstance(raw, dict):
            for k, v in raw.items():
                hid = self._safe_int(v if isinstance(v, (int, str)) else k, 0)
                if hid > 0:
                    used.add(hid)
        return used

    def _select_hunting_hero(self, extra_excluded: Set[int]) -> int:
        """
        اختيار بطل مؤهل لصيد التحالف من الذاكرة الحية (0ms) مطابقاً لـ nodeRankItem.lua:101-107:
        - يستبعد الأبطال بحالة DEAD أو CAPTURED.
        - يستبعد الأبطال الموجودين في guideHistory أو المستخدمين في جولات سابقة ضمن نفس الدورة.
        - يفضّل أعلى بطل متاح (أو يعيد 0 كبديل رسمي إذا لم يتوفر بطل مؤهل).
        """
        excluded = self._get_guide_history() | set(extra_excluded)

        # 1. محاولة الاستفادة من دالة BaseTask المركزية أولاً (المادة 8: إعادة استخدام الموجود)
        try:
            avail = self.get_available_heroes(hero_type="all", include_defend=True, detailed=False, sort=True)
            if isinstance(avail, list):
                for hid in avail:
                    hid_int = self._safe_int(hid, 0)
                    if hid_int > 0 and hid_int not in excluded:
                        return hid_int
        except Exception:
            pass

        # 2. قراءة مباشرة من heroSysCtrl / heroCtrl للأبطال في حالة معركة (BATTLE) المسموح بها أيضاً في الصيد
        hero_ctrl = self.get_ctrl("heroSysCtrl") or self.get_ctrl("heroCtrl")
        if not isinstance(hero_ctrl, dict):
            return 0
        hero_list = hero_ctrl.get("heroList")
        if not isinstance(hero_list, dict):
            return 0

        candidates: List[Tuple[int, int]] = []
        for k, h_info in hero_list.items():
            if not isinstance(h_info, dict):
                continue
            hid = self._safe_int(h_info.get("heroID", h_info.get("id", k)), 0)
            if hid <= 0 or hid in excluded:
                continue
            state = self._safe_int(h_info.get("state", h_info.get("status", 0)), 0)
            if state in EXCLUDED_HERO_STATES:
                continue
            lv = self._safe_int(h_info.get("lv", h_info.get("level", 1)), 1)
            candidates.append((lv, hid))

        if not candidates:
            return 0
        candidates.sort(key=lambda x: x[0], reverse=True)
        return candidates[0][1]

    # ════════════════════════════════════════════════════════════════
    # 2. التحقق القبلي الصارم (0-Network Pre-flight — المادتان 1 و6)
    # ════════════════════════════════════════════════════════════════

    async def can_run(self) -> Tuple[bool, str]:
        ok, reason = await super().can_run()
        if not ok:
            return False, reason

        if self._get_hunt_ctrl() is None:
            return False, "متحكم صيد التحالف (allianceHuntingCtrl) غير متوفر في الذاكرة الحية بعد (تخطي 0-Network)"

        if self.castle_level < ALLIANCE_HUNT_CASTLE_LV_MIN:
            return False, f"مستوى القلعة ({self.castle_level}) أقل من الحد الأدنى لصيد التحالف ({ALLIANCE_HUNT_CASTLE_LV_MIN})"

        in_cross, cross_reason = self.is_in_cross_war()
        if in_cross:
            return False, cross_reason or "القلعة داخل حرب عبر الممالك (صيد التحالف غير متاح)"

        if self._get_alliance_id() <= 0:
            return False, "القلعة غير منضمة إلى تحالف حالياً"

        remaining, used, max_times = self._get_remaining_challenge_times()
        if remaining <= 0:
            return False, f"تم استيفاء جولات صيد التحالف اليومية ({used}/{max_times})"

        return True, ""

    # ════════════════════════════════════════════════════════════════
    # 3. تنفيذ جولة صيد واحدة بسلوك بشري واقعي (المادتان 5 و9)
    # ════════════════════════════════════════════════════════════════

    @staticmethod
    def _extract_rsp(res: Optional[Dict[str, Any]]) -> Tuple[bool, str, Dict[str, Any]]:
        """استخراج حالة الرد وكود الخطأ وبيانات rspdata بأمان."""
        if not isinstance(res, dict):
            return False, "no_response", {}
        raw_err = res.get("err")
        if raw_err is None and isinstance(res.get("data"), dict):
            raw_err = res["data"].get("err")
        err_str = str(raw_err).strip() if raw_err is not None else "0"
        if err_str not in ("0", "", "None"):
            return False, err_str, {}

        if isinstance(res.get("rspdata"), dict):
            return True, "0", res["rspdata"]
        data_wrap = res.get("data")
        if isinstance(data_wrap, dict):
            if isinstance(data_wrap.get("rspdata"), dict):
                return True, "0", data_wrap["rspdata"]
            return True, "0", data_wrap
        return True, "0", res

    @staticmethod
    def _parse_generate_set(rspdata: Dict[str, Any]) -> List[Dict[str, Any]]:
        """تحويل generateSet الوارد من 2074/1 إلى قائمة مرتبة زمنياً حسب beginTime."""
        raw_set = rspdata.get("generateSet")
        if isinstance(raw_set, dict):
            raw_set = [v for _, v in sorted(raw_set.items(), key=lambda kv: int(kv[0]) if str(kv[0]).isdigit() else 999999)]
        if not isinstance(raw_set, list):
            return []

        preys: List[Dict[str, Any]] = []
        for idx_pos, item in enumerate(raw_set, start=1):
            if not isinstance(item, dict):
                continue
            prey_info = item.get("preyInfo") if isinstance(item.get("preyInfo"), dict) else {}
            gen_idx = int(item.get("generateIndex") or idx_pos)
            begin_sec = float(item.get("beginTime") or 0) / 100.0
            prey_id = int(prey_info.get("preyID") or 1601)
            hp = int(prey_info.get("hp") or (1 if prey_id == 1600 else 2))
            arrow_bonus = int(prey_info.get("arrowNum") or (5 if prey_id == 1600 else 0))
            speed = PREY_SPEED_MAP.get(prey_id, 130.0)
            walk_duration = BASE_PREY_WALK_TIME / (speed / 100.0)
            preys.append({
                "generateIndex": gen_idx,
                "beginSec": begin_sec,
                "endSec": begin_sec + walk_duration * 0.85,
                "preyID": prey_id,
                "hp": max(1, hp),
                "arrowNum": max(0, arrow_bonus),
            })

        preys.sort(key=lambda p: (p["beginSec"], p["generateIndex"]))
        return preys

    async def _play_single_round(self, round_num: int, total_rounds: int, hero_id: int) -> Tuple[bool, str]:
        """
        تنفيذ جولة صيد تحالف واحدة كاملة بالتسلسل الرسمي:
          1. 2074/1 (REQ_ALLIANCE_HUNTING_CHALLEGE)
          2. عد تنازلي بشري 3 ثوانٍ (allianceHuntBattleView:countDown)
          3. حلقة رمي متزامنة مع ظهور الفرائس (2074/2 + clientData checksum)
          4. 2074/5 (REQ_ALLIANCE_HUNTING_EXIT)
        """
        # 1. بدء الجولة ضد الروبوت (target=0)
        chal_payload = {
            "target": TARGET_ROBOT_UID,
            "heroID": int(hero_id),
            "multipleTimes": DEFAULT_MULTIPLE_TIMES,
        }
        chal_res = await self.safe_query(
            CMD_ALLIANCE_HUNTING,
            SUB_HUNT_CHALLENGE,
            chal_payload,
            min_delay=0.6,
            max_delay=1.4,
            action=f"بدء جولة صيد التحالف ({round_num}/{total_rounds})",
        )
        ok, err_code, rspdata = self._extract_rsp(chal_res)
        if not ok:
            self.log(f"⚠️ فشل بدء جولة صيد التحالف ({round_num}/{total_rounds}) بكود ({err_code}) — إيقاف فوري دون إرسال ضربات.")
            return False, f"challenge_err_{err_code}"

        preys = self._parse_generate_set(rspdata)
        if not preys:
            self.log("⚠️ رد 2074/1 لم يتضمن generateSet صالح — إنهاء الجولة بأمان.")
            await self.safe_query(
                CMD_ALLIANCE_HUNTING,
                SUB_HUNT_EXIT,
                {},
                min_delay=0.5,
                max_delay=1.0,
                action="إنهاء جولة صيد التحالف",
            )
            return True, "empty_generate_set"

        # 2. العد التنازلي الرسمي (3 ثوانٍ + هامش استجابة بشري)
        await asyncio.sleep(random.uniform(3.1, 3.8))

        # 3. حالة الجولة (مطابقة لـ allianceHuntBattleView:resetData)
        arrows = HUNTING_MAX_ARROW
        energy = 0
        de_energy = 0
        strafe_active = False
        strafe_end_mono = 0.0

        battle_start = time.monotonic()
        last_tick_mono = battle_start
        spawn_tick = 0.0
        # سقف بشري مريح أقل من 90 ثانية لتفادي انتهاء مؤقت السيرفر أثناء الإرسال
        round_time_cap = random.uniform(58.0, 74.0)

        hits_sent = 0
        kills = 0
        hit_failed = False

        while arrows > 0:
            now = time.monotonic()
            elapsed = now - battle_start
            if elapsed >= round_time_cap or elapsed >= (HUNTING_ROUND_TIME - 8.0):
                break

            # تحديث عداد ظهور الفرائس (سرعة 2x أثناء وضع الهيجان strafeStatus=1 وفق allianceHuntBattleView.lua:464-469)
            dt = now - last_tick_mono
            last_tick_mono = now
            dt_scale = 2.0 if strafe_active else 1.0
            spawn_tick += dt * dt_scale

            if strafe_active and now >= strafe_end_mono:
                strafe_active = False
                energy = 0
                de_energy = 0

            # البحث عن الفرائس الحية والظاهرة فعلياً على الشاشة الآن
            visible_alive = [
                p for p in preys
                if p["hp"] > 0 and p["beginSec"] <= spawn_tick <= p["endSec"]
            ]

            if not visible_alive:
                # التحقق هل توجد فرائس قادمة لاحقاً أم انتهت جميع الفرائس
                upcoming = [p for p in preys if p["hp"] > 0 and p["beginSec"] > spawn_tick]
                if not upcoming:
                    break
                next_wait = (upcoming[0]["beginSec"] - spawn_tick) / (2.0 if strafe_active else 1.0)
                # انتظار طبيعي حتى تدخل الفريسة الشاشة + زمن رد فعل بشري
                sleep_dur = min(max(0.25, next_wait + random.uniform(0.35, 0.75)), 3.0)
                if (time.monotonic() - battle_start) + sleep_dur >= round_time_cap:
                    break
                await asyncio.sleep(sleep_dur)
                continue

            # اختيار فريسة (تفضيل فريسة الأسهم 1600 أحياناً أو أقرب فريسة ظاهرة)
            arrow_preys = [p for p in visible_alive if p["preyID"] == 1600]
            if arrow_preys and arrows <= 15 and random.random() < 0.75:
                target_prey = arrow_preys[0]
            else:
                target_prey = random.choice(visible_alive[:3])

            strafe_status = 1 if strafe_active else 0

            # توزيع بشري واقعي للرمي: ~65% رأس، ~24% جسم، ~11% إخفاق طبيعي
            roll = random.random()
            if roll < 0.11:
                # إخفاق بشري طبيعي (index=0, hitType=1) مطابق لـ allianceHuntBattleView.lua:682-691
                hit_info = [{
                    "hitType": HIT_TYPE_NORMAL,
                    "index": 0,
                    "strafeStatus": strafe_status,
                }]
                is_miss = True
                is_headshot = False
            elif roll < 0.76:
                hit_info = [{
                    "hitType": HIT_TYPE_SUPER,
                    "index": int(target_prey["generateIndex"]),
                    "strafeStatus": strafe_status,
                }]
                is_miss = False
                is_headshot = True
            else:
                hit_info = [{
                    "hitType": HIT_TYPE_NORMAL,
                    "index": int(target_prey["generateIndex"]),
                    "strafeStatus": strafe_status,
                }]
                is_miss = False
                is_headshot = False

            # استهلاك السهم في الوضع العادي فقط (allianceHuntBattleView.lua:599)
            if not strafe_active:
                arrows -= 1

            checksum = calc_alliance_hunt_checksum(hit_info)
            hit_res = await self.safe_query(
                CMD_ALLIANCE_HUNTING,
                SUB_HUNT_HIT,
                hit_info,
                min_delay=0.0,
                max_delay=0.0,
                action=None,
                client_data=checksum,
            )
            hit_ok, hit_err, _ = self._extract_rsp(hit_res)
            if not hit_ok and hit_err != "no_response":
                self.log(f"⚠️ رفض السيرفر ضربة صيد التحالف (2074/2) بكود ({hit_err}) — إنهاء الجولة فوراً.")
                hit_failed = True
                break

            hits_sent += 1

            # تحديث حالة الفريسة والطاقة والأسهم محلياً للتحكم بسير الجولة فقط (لا يمس conn.init_data)
            if not is_miss:
                if is_headshot:
                    target_prey["hp"] = 0
                    if not strafe_active:
                        energy = min(HUNTING_MAX_ENERGY, energy + 1)
                        de_energy = 0
                else:
                    target_prey["hp"] = max(0, target_prey["hp"] - 1)
                    if not strafe_active:
                        de_energy += 1

                if target_prey["hp"] == 0:
                    kills += 1
                    if target_prey["arrowNum"] > 0:
                        arrows += target_prey["arrowNum"]
            else:
                if not strafe_active:
                    de_energy += 1

            # معالجة تفعيل أو تناقص شريط الطاقة (allianceHuntBattleView.lua:678-681, 705-710)
            if not strafe_active:
                if energy >= HUNTING_MAX_ENERGY:
                    strafe_active = True
                    strafe_end_mono = time.monotonic() + HUNTING_STRAFE_MODE_TIME
                elif de_energy >= HUNTING_DE_ENERGY_POINT:
                    energy = max(0, energy - 1)
                    de_energy = 0

            # فاصل تصويب بشري بين الرميات
            if arrows > 0:
                aim_delay = (
                    random.uniform(0.45, 0.85)
                    if strafe_active
                    else random.uniform(1.05, 1.95)
                )
                await asyncio.sleep(aim_delay)

        # 4. إنهاء الجولة بشكل رسمي نظيف (2074/5) لتسجيل النقاط وتحديث challengeTimes عبر إشعار السيرفر
        await asyncio.sleep(random.uniform(0.6, 1.3))
        exit_res = await self.safe_query(
            CMD_ALLIANCE_HUNTING,
            SUB_HUNT_EXIT,
            {},
            min_delay=0.2,
            max_delay=0.5,
            action=f"إنهاء جولة صيد التحالف ({round_num}/{total_rounds})",
        )
        exit_ok, exit_err, _ = self._extract_rsp(exit_res)
        if not exit_ok:
            self.log(f"⚠️ تعذر تأكيد إنهاء جولة صيد التحالف (2074/5) بكود ({exit_err}).")
            return False, f"exit_err_{exit_err}"

        self.log(
            f"🏹 [صيد التحالف] اكتملت الجولة ({round_num}/{total_rounds}) بنجاح "
            f"(البطل: {hero_id} | الضربات: {hits_sent} | القتلى: {kills} | السهام المتبقية: {arrows})."
        )
        return not hit_failed, "ok"

    # ════════════════════════════════════════════════════════════════
    # 4. نقطة التنفيذ الرئيسية (run)
    # ════════════════════════════════════════════════════════════════

    async def run(self) -> TaskResult:
        remaining, used_before, max_times = self._get_remaining_challenge_times()
        if remaining <= 0:
            return TaskResult.skip(
                f"تم استيفاء جولات صيد التحالف اليومية ({used_before}/{max_times})"
            )

        rounds_done = 0
        used_heroes_local: Set[int] = set()
        # تنفيذ الجولات المتبقية فقط (بحد أقصى 3 يومياً وفق maxHuntingTimes)
        target_rounds = min(remaining, max_times)

        for idx in range(1, target_rounds + 1):
            # إعادة التحقق الحي من الذاكرة قبل كل جولة إضافية (المادة 6)
            rem_now, _, _ = self._get_remaining_challenge_times()
            if rem_now <= 0:
                break

            hero_id = self._select_hunting_hero(used_heroes_local)
            if hero_id > 0:
                used_heroes_local.add(hero_id)

            round_ok, status = await self._play_single_round(idx, target_rounds, hero_id)
            if not round_ok:
                if rounds_done == 0:
                    return TaskResult.fail(
                        f"توقفت مهمة صيد التحالف عند الجولة {idx} ({status})"
                    )
                break

            rounds_done += 1

            # فاصل بشري بين الجولات (إغلاق نافذة النتيجة وبدء التحدي التالي)
            if idx < target_rounds:
                await asyncio.sleep(random.uniform(2.5, 4.8))

        return TaskResult.ok(
            f"أُنجزت {rounds_done} جولة من صيد التحالف اليومي بنجاح",
            data={"rounds_completed": rounds_done},
        )
