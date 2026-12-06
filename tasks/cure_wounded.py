# -*- coding: utf-8 -*-
"""
tasks/cure_wounded.py — مهمة علاج المصابين بالخيمة الطبية (النشاط اليومي)
═══════════════════════════════════════════════════════════════════════════════
البروتوكول الشبكي للعبة:
  - CMD: "1005" (CMD_ARMY_MODULE)
  - SubCMD: "4" (REQ_CURE_WOUNDED_ARMY)
  - Payload: {"armyinfo": {"<army_id>": "<count>"}, "mode": "0"}

الميزات وصمامات الأمان:
  1. صفر استهلاك للذهب (0-Gold Guarantee):
     استخدام وضع الموارد العادية فقط (mode: "0" = OPERATE_MODE.NORMAL).
  2. فحص النشاط اليومي المسبق في الذاكرة (0-Network Pre-flight):
     التحقق من كائن everydayTaskCtrl.eventInfo لمهمة علاج المصابين (ID: 4100011 / Type: 11)؛
     فإذا كانت متممة بالكامل (5/5 = 500 جندي)، يتم التخطي فوراً بأقل من 0.01ms دون لمس السيرفر
     (حتى لو كان خيار علاج جميع المصابين مفعلاً، التزاماً بتوجيه المطور الصارم).
  3. حساب دقيق للجنود المتبقين لإتمام المهمة:
     في نمط النشاط اليومي ("daily")، يقوم البوت بحساب عدد الجنود المتبقي بالضبط للوصول إلى 500 جندي
     (المتبقي = (5 - المنجز) * 100) وعلاجهم دفعة واحدة لتوفير الموارد ووقت الخيمة.
  4. فحص طابور المشفى المسبق (Queue Busy Check):
     التحقق من عدم وجود طابور علاج نشط حالياً (QueueType: 1202).
  5. تحديث الذاكرة الحية فورياً فور نجاح الطلب (In-Memory State Sync).
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional, Tuple

from tasks.base_task import BaseTask, TaskResult

# ثوابت نظام الجيش والمشفى والنشاط اليومي في لعبة انتقام السلاطين
CMD_ARMY_MODULE = "1005"
REQ_CURE_WOUNDED_ARMY = "4"

# معرّفات مهمة علاج المصابين في جدول النشاط اليومي الرسمي (daily_reward_point_config.lua)
DAILY_QUEST_CURE_ID = "4100011"
DAILY_QUEST_CURE_TYPE = "11"
DAILY_QUEST_TOTAL_SOLDIERS = 500
DAILY_QUEST_STEP_SOLDIERS = 100
DAILY_QUEST_LIMIT_TIME = 5

# طابور المشفى في جدول اللعبة الرسمي (queueTypeDef.lua)
HOSPITAL_QUEUE_TYPE = 1202

# نمط التشغيل بدون ذهب (wholeDefine.lua: OPERATE_MODE.NORMAL = 0)
OPERATE_MODE_NORMAL = "0"

# معامل تكلفة الموارد لعلاج الجندي الواحد من سورس اللعبة الرسمي (constValue.lua:6 & armyLogic.lua:793)
# cost_per_soldier(rid) = costRes[rid] * 0.5 * (1 - skill_add - buff_add)
# استخدام 0.5 بدون افتراض خصومات يشكل حداً أعلى محافظاً مضموناً 100% يمنع رفض كود 2 (Err_RESOUCH_NOT_REACH).
UNIT_ARMY_CURE_COSTRES = 0.5

# جدول تكلفة التدريب الأساسية لجميع أنواع الجنود الـ 61 القابلة للعلاج في اللعبة
# مستخرج حرفياً من game_file/src/app/localtb/config_server/armyinfo.lua (مفتاح: army_id % 1000)
# الموارد: 1002 قمح | 1003 خشب | 1004 حديد | 1005 فضة | 1027 كريستال | 1620 كريستال النيزك | 1723 جوهر العلاج المذهب
ARMY_BASE_TRAIN_COSTS: Dict[int, Dict[int, int]] = {
    # المشاة (Infantry: 401..414)
    401: {1002: 60},
    402: {1002: 100},
    403: {1002: 120, 1003: 30},
    404: {1002: 170, 1004: 5},
    405: {1002: 170, 1003: 70, 1004: 10},
    406: {1002: 330, 1004: 20},
    407: {1002: 400, 1004: 30, 1005: 3},
    408: {1002: 440, 1003: 100, 1004: 40, 1005: 5},
    409: {1002: 510, 1003: 200, 1004: 50, 1005: 8},
    410: {1002: 640, 1003: 300, 1004: 70, 1005: 10},
    411: {1002: 800, 1003: 400, 1004: 100, 1005: 20},
    412: {1002: 1000, 1003: 500, 1004: 130, 1005: 30, 1027: 20},
    413: {1002: 1000, 1003: 500, 1004: 130, 1005: 30, 1027: 20, 1620: 8},
    414: {1002: 1000, 1003: 500, 1004: 130, 1005: 30, 1027: 20, 1723: 8},
    # الفرسان (Cavalry: 501..514)
    501: {1002: 60},
    502: {1002: 100},
    503: {1002: 150},
    504: {1002: 170, 1003: 20, 1004: 2},
    505: {1002: 230, 1003: 30, 1004: 7},
    506: {1002: 300, 1003: 60, 1004: 15},
    507: {1002: 340, 1003: 70, 1004: 20, 1005: 5},
    508: {1002: 400, 1003: 100, 1004: 35, 1005: 8},
    509: {1002: 550, 1003: 150, 1004: 40, 1005: 11},
    510: {1002: 700, 1003: 240, 1004: 50, 1005: 15},
    511: {1002: 850, 1003: 350, 1004: 70, 1005: 25},
    512: {1002: 1000, 1003: 460, 1004: 100, 1005: 40, 1027: 20},
    513: {1002: 1000, 1003: 460, 1004: 100, 1005: 40, 1027: 20, 1620: 8},
    514: {1002: 1000, 1003: 460, 1004: 100, 1005: 40, 1027: 20, 1723: 8},
    # الرماة (Archers: 601..614)
    601: {1002: 60},
    602: {1002: 90, 1003: 10},
    603: {1002: 130, 1003: 20},
    604: {1002: 170, 1003: 20, 1004: 2},
    605: {1002: 250, 1003: 25, 1004: 4},
    606: {1002: 340, 1003: 50, 1004: 10},
    607: {1002: 450, 1003: 60, 1004: 15, 1005: 2},
    608: {1002: 600, 1003: 110, 1004: 20, 1005: 3},
    609: {1002: 800, 1003: 150, 1004: 25, 1005: 4},
    610: {1002: 1000, 1003: 300, 1004: 30, 1005: 5},
    611: {1002: 1100, 1003: 400, 1004: 60, 1005: 15},
    612: {1002: 1300, 1003: 550, 1004: 90, 1005: 25, 1027: 20},
    613: {1002: 1300, 1003: 550, 1004: 90, 1005: 25, 1027: 20, 1620: 8},
    614: {1002: 1300, 1003: 550, 1004: 90, 1005: 25, 1027: 20, 1723: 8},
    # العربات / المنجنيق (Chariots: 701..714)
    701: {1002: 35, 1003: 25},
    702: {1002: 60, 1003: 40},
    703: {1002: 90, 1003: 60},
    704: {1002: 120, 1003: 72, 1004: 2},
    705: {1002: 170, 1003: 102, 1004: 5},
    706: {1002: 250, 1003: 150, 1004: 8},
    707: {1002: 310, 1003: 186, 1004: 11, 1005: 4},
    708: {1002: 420, 1003: 252, 1004: 14, 1005: 6},
    709: {1002: 570, 1003: 342, 1004: 17, 1005: 8},
    710: {1002: 780, 1003: 468, 1004: 20, 1005: 10},
    711: {1002: 950, 1003: 550, 1004: 50, 1005: 20},
    712: {1002: 1150, 1003: 680, 1004: 75, 1005: 30, 1027: 20},
    713: {1002: 1150, 1003: 680, 1004: 75, 1005: 30, 1027: 20, 1620: 8},
    714: {1002: 1150, 1003: 680, 1004: 75, 1005: 30, 1027: 20, 1723: 8},
    # القوات الخاصة (Special Troops: 906..910)
    906: {1002: 300, 1003: 300, 1004: 50, 1005: 25},
    907: {1002: 550, 1003: 550, 1004: 90, 1005: 40},
    908: {1002: 700, 1003: 700, 1004: 110, 1005: 50},
    909: {1002: 870, 1003: 870, 1004: 140, 1005: 70},
    910: {1002: 1080, 1003: 1080, 1004: 180, 1005: 90},
}


def get_army_base_train_cost(army_id: Any) -> Optional[Dict[int, int]]:
    """
    إرجاع قاموس تكلفة التدريب الأساسية لنوع جندي من جدول armyinfo.lua (0-Network).
    يدعم المعرفات الأساسية (401..714, 906..910) وجميع جنود النجمة/التعزيز عبر (army_id % 1000).
    يُرجع None للمعرّفات غير المعروفة حتى لا تُفترض مجانية أبداً.
    """
    aid = _safe_int(army_id, -1)
    if aid <= 0:
        return None
    return ARMY_BASE_TRAIN_COSTS.get(aid % 1000)


def _safe_int(val: Any, default: int = 0) -> int:
    """
    تحويل آمن لأي قيمة إلى عدد صحيح (يتعامل مع النصوص العشرية '1482.42', الأعداد العشرية، والقيم الفارغة).
    """
    try:
        if val is None:
            return default
        return int(float(val))
    except (ValueError, TypeError):
        return default


class CureWoundedTask(BaseTask):
    """
    مهمة علاج المصابين بالخيمة الطبية لإتمام النشاط اليومي (500 جندي) وحفظ الموارد.
    """
    name: str = "cure_wounded"

    def _get_daily_progress(self) -> Tuple[int, int]:
        """
        قراءة تقدم مهمة النشاط اليومي بالذاكرة الحية (0-Network):
        ترجع: (عدد المرات المنجزة 0-5، عدد الجنود المتبقي لإتمام 500 جندي).
        """
        everyday_ctrl = self.get_ctrl("everydayTaskCtrl") or self.get_ctrl("everydayTask")
        if not isinstance(everyday_ctrl, dict):
            return 0, DAILY_QUEST_TOTAL_SOLDIERS

        event_info = everyday_ctrl.get("eventInfo")
        if not isinstance(event_info, dict):
            return 0, DAILY_QUEST_TOTAL_SOLDIERS

        # فحص المعرف الكامل 4100011 أو النوع 11
        val = event_info.get(DAILY_QUEST_CURE_ID)
        if val is None:
            val = event_info.get(DAILY_QUEST_CURE_TYPE)
        if val is None:
            val = event_info.get(11)
        if val is None:
            val = event_info.get(4100011)

        completed_times = _safe_int(val, 0)
        completed_times = max(0, min(DAILY_QUEST_LIMIT_TIME, completed_times))
        remaining_soldiers = max(0, (DAILY_QUEST_LIMIT_TIME - completed_times) * DAILY_QUEST_STEP_SOLDIERS)
        return completed_times, remaining_soldiers

    def _check_single_queue_busy(self, q: Any) -> bool:
        """
        فحص ما إذا كان كائن الطابور نشطاً حالياً ومتبقياً فيه وقت (يدعم جميع صيغ بيانات اللعبة).
        """
        if not isinstance(q, dict):
            return False

        now = int(time.time())

        # 1. فحص وقت الانتهاء المباشر (finishTime / finishtime / endTime / endtime)
        finish = _safe_int(
            q.get("finishTime") or q.get("finishtime") or q.get("endTime") or q.get("endtime"), 0
        )
        if finish > now:
            return True

        # 2. فحص وقت البداية + المدة الإجمالية (startTime + totaltime)
        start = _safe_int(q.get("startTime") or q.get("starttime") or q.get("updated_at"), 0)
        total = _safe_int(q.get("totalTime") or q.get("totaltime") or q.get("ottime"), 0)
        if start > 0 and total > 0 and (start + total) > now:
            return True

        # 3. فحص الوقت المتبقي (lefttime / remainTime)
        left = _safe_int(q.get("leftTime") or q.get("lefttime") or q.get("remainTime"), 0)
        if left > 0:
            if start > 0:
                if (start + left) > now:
                    return True
            else:
                return True

        return False

    def _is_hospital_queue_busy(self) -> bool:
        """
        التحقق في الذاكرة الحية (0-Network) هل طابور علاج المصابين قيد العمل حالياً.
        يدعم جميع هياكل queueCtrl في اللعبة والبوت:
        - قائمة queues في queueCtrl['queues'] (الهيكل المعتمد في core/game_client.py)
        - مفتاح مباشر queueCtrl['1202']
        - قواميس متفرعة queueCtrl['queue'] أو queueCtrl['queueList']
        """
        queue_ctrl = self.get_ctrl("queueCtrl") or self.get_ctrl("queue")
        if not isinstance(queue_ctrl, dict):
            return False

        # 1. فحص المفتاح المباشر 1202 في queue_ctrl
        for key in (str(HOSPITAL_QUEUE_TYPE), HOSPITAL_QUEUE_TYPE):
            if key in queue_ctrl and isinstance(queue_ctrl[key], dict):
                if self._check_single_queue_busy(queue_ctrl[key]):
                    return True

        # 2. فحص قائمة وقواميس الطوابير (تشمل 'queues' المعتمدة في اللعبة)
        queues = (
            queue_ctrl.get("queues")
            or queue_ctrl.get("queue")
            or queue_ctrl.get("queueList")
        )
        if isinstance(queues, list):
            for q in queues:
                if isinstance(q, dict):
                    q_type = _safe_int(q.get("qtype") or q.get("type") or q.get("queuetype"), 0)
                    if q_type == HOSPITAL_QUEUE_TYPE and self._check_single_queue_busy(q):
                        return True
        elif isinstance(queues, dict):
            for q_k, q in queues.items():
                if isinstance(q, dict):
                    q_type = _safe_int(q.get("qtype") or q.get("type") or q.get("queuetype"), 0)
                    if (str(q_k) == str(HOSPITAL_QUEUE_TYPE) or q_type == HOSPITAL_QUEUE_TYPE) and self._check_single_queue_busy(q):
                        return True

        # 3. فحص شامل لكافة قيم كائن queue_ctrl كضمان احترافي (Zero-Leak)
        for k, v in queue_ctrl.items():
            if str(k) == str(HOSPITAL_QUEUE_TYPE) and isinstance(v, dict):
                if self._check_single_queue_busy(v):
                    return True
            elif isinstance(v, dict):
                q_type = _safe_int(v.get("qtype") or v.get("type") or v.get("queuetype"), 0)
                if q_type == HOSPITAL_QUEUE_TYPE and self._check_single_queue_busy(v):
                    return True

        return False

    def _sync_hospital_queue_busy(self, total_time: int = 600) -> None:
        """
        تسجيل حالة انشغال طابور المشفى في queueCtrl["1202"] بالذاكرة الحية (دون لمس قائمة مسيرات الخريطة queues).
        """
        queue_ctrl = self.get_ctrl("queueCtrl") or self.get_ctrl("queue")
        now = int(time.time())
        finish = now + total_time
        if isinstance(queue_ctrl, dict):
            queue_ctrl[str(HOSPITAL_QUEUE_TYPE)] = {
                "qtype": str(HOSPITAL_QUEUE_TYPE),
                "queuetype": str(HOSPITAL_QUEUE_TYPE),
                "starttime": now,
                "totaltime": total_time,
                "ottime": total_time,
                "finishTime": finish,
            }

    def _get_available_wounded(self) -> Dict[str, int]:
        """
        استخراج الجنود المصابين المتاحين في الخيمة الطبية من كائن armyCtrl.woundedArmy.
        """
        army_ctrl = self.get_ctrl("armyCtrl") or self.get_ctrl("army")
        if not isinstance(army_ctrl, dict):
            return {}

        wounded = army_ctrl.get("woundedArmy")
        if not isinstance(wounded, dict):
            return {}

        res: Dict[str, int] = {}
        for army_id, count_raw in wounded.items():
            cnt = _safe_int(count_raw, 0)
            if cnt > 0:
                res[str(army_id)] = cnt
        return res

    def _build_affordable_cure_batch(
        self,
        wounded: Dict[str, int],
        target_count: int,
    ) -> Tuple[Dict[str, str], int, str]:
        """
        بناء أقصى دفعة علاج مصابين تغطيها الموارد المتاحة في الذاكرة الحية (0-Network Read-Only).
        - يقرأ الأرصدة من self.get_resource_balance(rid) (التي تعادل cityCtrl:getResCount = العادي + الآمن).
        - يرتب أنواع الجنود تصاعدياً حسب أقل تكلفة علاج فعلية أولاً (بما في ذلك جنود النجمة 10000xxx).
        - يستخدم الحساب الصحيح الدقيق: ceil(take * train_cost / 2) <= budget  <=>  take <= (2 * budget) // train_cost.
        - لا يعدل أي قيمة في conn.init_data نهائياً.
        ترجع: (payload_army, collected_count, skip_reason)
        """
        res_map = self.resources
        if not isinstance(res_map, dict) or not res_map:
            return {}, 0, "city_resources_unavailable"

        # فرز أنواع الجرحى حسب أقل تكلفة فعلية أولاً (وتخطي أي معرّف غير معروف بأمان)
        known_candidates: List[Tuple[Tuple[int, int, int, int], str, Dict[int, int]]] = []
        unknown_ids: List[str] = []

        for army_id in wounded.keys():
            base_cost = get_army_base_train_cost(army_id)
            if not base_cost:
                unknown_ids.append(str(army_id))
                continue
            aid_int = _safe_int(army_id, 999999999)
            base_id = aid_int % 1000
            tier = base_id % 100
            sort_key = (sum(base_cost.values()), tier, base_id, aid_int)
            known_candidates.append((sort_key, str(army_id), base_cost))

        if unknown_ids:
            self.log(
                f"[CureWounded] ⚠️ معرّف جندي غير معروف في جدول التكلفة ({', '.join(unknown_ids[:5])}) -> تخطي آمن لتفادي رفض كود 2"
            )

        if not known_candidates:
            return {}, 0, "unknown_army_ids"

        known_candidates.sort(key=lambda item: item[0])

        # نسخة محلية مؤقتة لميزانية الموارد فقط (لا تلمس الذاكرة الحية إطلاقاً)
        remaining_budget: Dict[int, int] = {}
        payload_army: Dict[str, str] = {}
        collected_count = 0

        for _, army_id, base_cost in known_candidates:
            needed = target_count - collected_count
            if needed <= 0:
                break

            avail = wounded.get(army_id, 0)
            if avail <= 0:
                continue

            max_take = min(avail, needed)
            for rid, train_cost in base_cost.items():
                if train_cost <= 0:
                    continue
                if rid not in remaining_budget:
                    remaining_budget[rid] = self.get_resource_balance(rid)
                budget = remaining_budget[rid]
                if budget <= 0:
                    max_take = 0
                    break
                # ceil(take * train_cost / 2) <= budget  <=>  take <= (2 * budget) // train_cost
                affordable_for_res = (budget * 2) // train_cost
                if affordable_for_res < max_take:
                    max_take = affordable_for_res
                if max_take <= 0:
                    break

            if max_take <= 0:
                continue

            payload_army[army_id] = str(max_take)
            collected_count += max_take

            for rid, train_cost in base_cost.items():
                if train_cost <= 0:
                    continue
                spent_conservative = (max_take * train_cost + 1) // 2
                remaining_budget[rid] = max(0, remaining_budget[rid] - spent_conservative)

        if collected_count <= 0:
            return {}, 0, "insufficient_resources"

        return payload_army, collected_count, ""

    async def can_run(self) -> Tuple[bool, str]:
        """
        فحص شروط التشغيل المسبقة بالكامل في الذاكرة الحية (0-Network Pre-flight):
        - هل المهمة مفعلة بالواجهة وفق رغبة المستخدم؟
        - هل الاتصال نشط بالبوابة والذاكرة جاهزة؟
        - هل المهمة متممة مسبقاً في النشاط اليومي؟ (يتم التجاهل حتى لو كان علاج الكل مفعلاً)
        - هل طابور علاج المصابين بالمشفى قيد التشغيل؟
        - هل يوجد جنود مصابون في الخيمة الطبية؟
        """
        if not self.config.get("enabled", False):
            return False, "المهمة معطلة وفق رغبة المستخدم"

        if not self.conn or not getattr(self.conn, "is_connected", False):
            return False, "لا يوجد اتصال نشط بالبوابة"

        if not self.init_data:
            return False, "بيانات الذاكرة الحية غير متوفرة"

        # 1. شرط التجاهل الصارم: إذا كانت المهمة منجزة في النشاط اليومي يتم التجاهل حتى لو كان علاج الكل مفعلاً
        completed_times, remaining_soldiers = self._get_daily_progress()
        if completed_times >= DAILY_QUEST_LIMIT_TIME or remaining_soldiers <= 0:
            return False, f"مهمة علاج المصابين اليومية متممة بالكامل مسبقاً ({completed_times}/{DAILY_QUEST_LIMIT_TIME})"

        # 2. فحص طابور المشفى بالذاكرة: هل يعمل طابور علاج حالياً؟
        if self._is_hospital_queue_busy():
            return False, "طابور علاج المصابين بالمشفى قيد التشغيل حالياً"

        # 3. فحص توفر جنود مصابين بالذاكرة
        wounded = self._get_available_wounded()
        total_wounded = sum(wounded.values())
        if total_wounded <= 0:
            return False, "لا يوجد جنود مصابون في الخيمة الطبية حالياً"

        return True, ""

    async def run(self) -> TaskResult:
        """
        تنفيذ عملية علاج المصابين دفعة واحدة وفق النمط المحدد بدون أي استهلاك للذهب.
        """
        completed_times, remaining_soldiers = self._get_daily_progress()

        # تحقق إضافي من إتمام المهمة اليومية (حماية استباقية)
        if completed_times >= DAILY_QUEST_LIMIT_TIME or remaining_soldiers <= 0:
            self.log(f"[CureWounded] المهمة منجزة مسبقاً في النشاط اليومي ({completed_times}/{DAILY_QUEST_LIMIT_TIME}) -> إنهاء")
            return TaskResult.skip("Daily quest already completed (0-Network)")

        # فحص الطابور
        if self._is_hospital_queue_busy():
            self.log("[CureWounded] طابور العلاج في المشفى قيد التشغيل -> تأجيل للدورة القادمة")
            return TaskResult.skip("Hospital queue is busy")

        # جلب المصابين
        wounded = self._get_available_wounded()
        total_available = sum(wounded.values())
        if total_available <= 0:
            self.log("[CureWounded] لا يوجد جنود مصابون في الخيمة الطبية")
            return TaskResult.skip("No wounded soldiers available")

        # تحديد النمط: "daily" (إتمام المهمة اليومية فقط) أو "all" (علاج جميع المصابين)
        mode = str(self.config.get("mode", "daily")).lower().strip()
        if mode not in ("daily", "all"):
            mode = "daily"

        # حساب الحصة المطلوبة للعلاج (Target Quota)
        if mode == "daily":
            target_count = min(remaining_soldiers, total_available)
        else:
            target_count = total_available

        if target_count <= 0:
            return TaskResult.skip("No soldiers needed to cure")

        # فحص كفاية الموارد بالذاكرة الحية وبناء أقصى دفعة علاج ممكنة (0-Network Pre-flight)
        payload_army, collected_count, skip_reason = self._build_affordable_cure_batch(wounded, target_count)

        if not payload_army or collected_count <= 0:
            if skip_reason == "city_resources_unavailable":
                self.log("[CureWounded] ⏸️ بيانات موارد القلعة (cityCtrl.resList) غير متوفرة بالذاكرة بعد -> تخطي آمن (0-Network)")
                return TaskResult.skip("City resources not loaded in live memory (0-Network)")
            if skip_reason == "unknown_army_ids":
                self.log("[CureWounded] ⏸️ لا توجد أنواع جرحى معروفة التكلفة للعلاج الآمن -> تخطي (0-Network)")
                return TaskResult.skip("Unknown wounded army IDs skipped safely (0-Network)")
            self.log(
                f"[CureWounded] ⏸️ موارد القلعة غير كافية لعلاج أي جندي مصاب حالياً (المطلوب: {target_count}) -> تخطي آمن (0-Network)"
            )
            return TaskResult.skip("Insufficient resources for wounded cure (0-Network)")

        if collected_count < target_count:
            self.log(
                f"[CureWounded] 🧮 تقليص دفعة العلاج مسبقاً بـ 0-Network من {target_count} إلى {collected_count} جندي وفق الموارد المتاحة لتفادي رفض كود 2."
            )

        mode_label = f"النشاط اليومي ({collected_count} جندي متبقي)" if mode == "daily" else f"علاج الجميع ({collected_count} جندي)"
        self.log(f"[CureWounded] ⛺ بدء علاج {collected_count} جندي مصاب دفعة واحدة ({mode_label}) بدون ذهب...")

        # صياغة الحزمة الرسمية للعبة
        payload = {
            "armyinfo": payload_army,
            "mode": OPERATE_MODE_NORMAL,  # "0" = عادي بالموارد حصراً دون أي ذهب
        }

        # إرسال الطلب الشبكي الآمن
        res = await self.safe_query(
            CMD_ARMY_MODULE,
            REQ_CURE_WOUNDED_ARMY,
            payload,
        )

        if not res:
            self.log("[CureWounded] ⚠️ لم يتم استلام رد من السيرفر على طلب العلاج")
            return TaskResult.fail("No response from server for cure request")

        err = res.get("err")
        err_code = _safe_int(err, -1)

        if err_code != 0:
            # حالة 1: طابور المشفى مشغول حالياً على السيرفر (Err_ARMY_QUEUE_BUSY = 4002)
            if err_code == 4002:
                self.log(
                    "[CureWounded] ⏳ طابور علاج المصابين بالخيمة الطبية قيد التشغيل حالياً على السيرفر (كود 4002: Err_ARMY_QUEUE_BUSY). تأجيل للدورة القادمة."
                )
                self._sync_hospital_queue_busy(600)
                return TaskResult.skip("Hospital queue is busy (Err_ARMY_QUEUE_BUSY: 4002)")

            # حالة 2: نقص الموارد النادر على السيرفر (مثلاً صرف يدوي لحظي من اللاعب) -> توقف نظيف بدون إعادة إرسال
            elif err_code == 2:
                self.log(
                    f"[CureWounded] ⏸️ موارد القلعة على السيرفر غير كافية لعلاج {collected_count} جندي (كود 2: Err_RESOUCH_NOT_REACH) -> توقف نظيف دون إعادة إرسال."
                )
                return TaskResult.skip("Insufficient resources on server (Err_RESOUCH_NOT_REACH: 2)")
            else:
                self.log(f"[CureWounded] ⚠️ رفض السيرفر طلب العلاج (كود الخطأ: {err})")
                return TaskResult.fail(f"Server rejected cure request with err: {err}")

        # ══════════════════════════════════════════════════════════════════════
        # تحديث طابور المشفى محلياً (يُحدّث armyCtrl.woundedArmy تلقائياً عبر إشعار NOTIFY_ARMY 15)
        # ══════════════════════════════════════════════════════════════════════
        retdata = res.get("data", {}).get("retdata", {}) if isinstance(res.get("data"), dict) else {}
        total_time = _safe_int(retdata.get("lefttime") or retdata.get("totaltime"), 60)
        self._sync_hospital_queue_busy(total_time)

        steps_hint = collected_count // DAILY_QUEST_STEP_SOLDIERS
        self.log(f"[CureWounded] ✓ تم بدء علاج {collected_count} جندي مصاب بنجاح دفعة واحدة (الخطوات التقديرية: +{steps_hint}، المدة: {total_time}ث)")
        return TaskResult.ok(f"Successfully cured {collected_count} wounded soldiers in a single batch")

