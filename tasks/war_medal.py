# -*- coding: utf-8 -*-
"""
tasks/war_medal.py — مهمة متجر وسام الحرب (War Medal Exchange)
══════════════════════════════════════════════════════════════════
تنجز مهمة النشاط اليومي رقم 27 بتبادل وسام الحرب مرة واحدة يومياً،
بأقل تكلفة موارد ممكنة وبأولوية (قمح -> خشب -> حديد -> صلب)،
مع حظر قطعي لأي استهلاك للذهب وحماية بنسبة 100% من الحظر.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple
from tasks.base_task import BaseTask, TaskResult

# ثوابت المهمة الرسمية
DAILY_QUEST_TYPE_MEDAL = "27"  # معرف مهمة متجر وسام الحرب بالنشاط اليومي
REQ_CASTLE_LEVEL = 30          # مستوى القلعة الأدنى لفتح المتجر رسمياً
BADGE_TYPE_COMMON = 1          # وسام الحرب العادي (badgeType = 1)
MAX_WEEKLY_AUTO_EXCHANGES = 15 # سقف الأمان الأسبوعي للبوت (أقصى تكلفة 7M قمح/خشب لحماية المخزون)
OFFICIAL_WEEKLY_LIMIT_COMMON = 5000  # الحد الأسبوعي الرسمي في badge_exchange_limit.lua (لمنع 410004)

# سلسلة أولويات الموارد (قمح -> خشب -> حديد -> صلب)
EXCHANGE_PRIORITIES = [
    (1002, 350000, "قمح"),
    (1003, 350000, "خشب"),
    (1004, 58330,  "حديد"),
    (1005, 14580,  "صلب"),
]

# جدول التكاليف الرسمي الكامل من badge_exchange.lua (badgeType=1، الصفوف 1..50): (قمح/خشب، حديد، صلب)
_RES_ID_TO_COST_COL: Dict[int, int] = {1002: 0, 1003: 0, 1004: 1, 1005: 2}
COMMON_BADGE_EXCHANGE_COSTS: Tuple[Tuple[int, int, int], ...] = (
    (350000, 58330, 14580),       (700000, 116660, 29165),      # 1, 2
    (1050000, 175000, 43750),     (1400000, 233330, 58330),     # 3, 4
    (1750000, 291660, 72915),     (2100000, 350000, 87500),     # 5, 6
    (2450000, 408330, 102080),    (2800000, 466660, 116665),    # 7, 8
    (3150000, 525000, 131250),    (3500000, 583330, 145830),    # 9, 10
    (4200000, 700000, 175000),    (4900000, 816660, 204165),    # 11, 12
    (5600000, 933330, 233330),    (6300000, 1050000, 262500),   # 13, 14
    (7000000, 1166660, 291665),   (8400000, 1400000, 350000),   # 15, 16
    (9800000, 1633330, 408330),   (11200000, 1866660, 466665),  # 17, 18
    (12600000, 2100000, 525000),  (14000000, 2333330, 583330),  # 19, 20
    (17500000, 2916660, 729165),  (21000000, 3500000, 875000),  # 21, 22
    (24500000, 4083330, 1020830), (28000000, 4666660, 1166665), # 23, 24
    (35000000, 5833330, 1458330), (42000000, 7000000, 1750000), # 25, 26
    (49000000, 8166660, 2041665), (56000000, 9333330, 2333330), # 27, 28
    (63000000, 10500000, 2625000),(70000000, 11666660, 2916665),# 29, 30
    (77000000, 12833330, 3208330),(84000000, 14000000, 3500000),# 31, 32
    (91000000, 15166660, 3791665),(98000000, 16333330, 4083330),# 33, 34
    (105000000, 17500000, 4375000),(112000000, 18666660, 4666665),# 35, 36
    (119000000, 19833330, 4958330),(126000000, 21000000, 5250000),# 37, 38
    (133000000, 22166660, 5541665),(140000000, 23333330, 5833330),# 39, 40
    (147000000, 24500000, 6125000),(154000000, 25666660, 6416665),# 41, 42
    (161000000, 26833330, 6708330),(168000000, 28000000, 7000000),# 43, 44
    (175000000, 29166660, 7291665),(182000000, 30333330, 7583330),# 45, 46
    (189000000, 31500000, 7875000),(196000000, 32666660, 8166665),# 47, 48
    (203000000, 33833330, 8458330),(210000000, 35000000, 8750000),# 49, 50
)


def get_common_badge_exchange_cost(res_id: int, cur_exchange_num: int) -> int:
    """التكلفة الرسمية للتبادل التالي من badge_exchange.lua (مطابق لـ badgeExchangeRead.lua:77-102)."""
    col = _RES_ID_TO_COST_COL.get(int(res_id))
    if col is None:
        return 0
    row_idx = min(max(0, int(cur_exchange_num)), len(COMMON_BADGE_EXCHANGE_COSTS) - 1)
    return COMMON_BADGE_EXCHANGE_COSTS[row_idx][col]


class WarMedalTask(BaseTask):
    """مهمة متجر وسام الحرب للنشاط اليومي"""
    name = "war_medal"

    async def run(self) -> TaskResult:
        # 1. فحص النشاط اليومي (0-Network Pre-flight)
        everyday_ctrl = self.get_ctrl("everydayTaskCtrl") or self.get_ctrl("everydayTask")
        if isinstance(everyday_ctrl, dict):
            event_info = everyday_ctrl.get("eventInfo", {})
            if isinstance(event_info, dict) and int(event_info.get(DAILY_QUEST_TYPE_MEDAL, 0) or 0) >= 1:
                self.log("ℹ️ مكتملة بالنشاط اليومي مسبقاً (1/1) — تم التجاوز بأمان (0-Network).")
                return TaskResult.skip("مكتملة بالنشاط اليومي مسبقاً (1/1)")

        # 2. فحص مستوى القلعة (0-Network Pre-flight)
        c_lv = self.castle_level
        if c_lv < REQ_CASTLE_LEVEL:
            self.log(f"ℹ️ غير متاحة (تتطلب قلعة مستوى {REQ_CASTLE_LEVEL} على الأقل، الحالي: Lv.{c_lv}) — تم التجاوز بأمان.")
            return TaskResult.skip(f"تتطلب قلعة مستوى {REQ_CASTLE_LEVEL} (الحالي: {c_lv})")

        # 3. اختيار المورد الأنسب وفق الجدول الرسمي (badge_exchange.lua) مع سقف الأمان الأسبوعي (0-Network)
        badge_ctrl = self.get_ctrl("badgeExchangeCtrl")
        cur_num = 0
        if isinstance(badge_ctrl, dict):
            ex_map = badge_ctrl.get("curExchangeNumMap")
            if isinstance(ex_map, dict):
                cur_num = max(0, int(ex_map.get(str(BADGE_TYPE_COMMON), 0) or 0))

        if cur_num >= OFFICIAL_WEEKLY_LIMIT_COMMON:
            self.log(f"ℹ️ بلوغ الحد الأسبوعي الرسمي للتبادل ({cur_num}/{OFFICIAL_WEEKLY_LIMIT_COMMON}) — تم التجاوز بأمان (0-Network).")
            return TaskResult.skip("بلوغ الحد الأسبوعي الرسمي للتبادل")

        if cur_num >= MAX_WEEKLY_AUTO_EXCHANGES:
            next_food_cost = get_common_badge_exchange_cost(1002, cur_num)
            self.log(
                f"ℹ️ تم التجاوز لحماية الموارد: عدّاد التبادل الأسبوعي مرتفع ({cur_num}/{MAX_WEEKLY_AUTO_EXCHANGES}، "
                f"تكلفة التبادل القادم {next_food_cost:,} قمح) — (0-Network)."
            )
            return TaskResult.skip(f"تجاوز سقف الأمان الأسبوعي ({cur_num}/{MAX_WEEKLY_AUTO_EXCHANGES})")

        res_dict = self.resources
        chosen_type = None
        chosen_cost = 0
        chosen_name = ""

        for res_id, _, name in EXCHANGE_PRIORITIES:
            req_cost = get_common_badge_exchange_cost(res_id, cur_num)
            avail = int(float(res_dict.get(str(res_id), 0) or 0))
            if req_cost > 0 and avail >= req_cost:
                chosen_type = res_id
                chosen_cost = req_cost
                chosen_name = name
                break

        if not chosen_type:
            self.log("⚠️ لا توجد موارد كافية للتبادل (قمح/خشب/حديد/صلب) — تم التجاوز لحماية الذهب والمخزون.")
            return TaskResult.skip("الموارد غير كافية للتبادل")

        # 4. إرسال أمر التبادل الرسمي (CMD 1067 / SubCMD 2)
        self.log(f"🪙 تبادل وسام الحرب مقابل {chosen_cost:,} {chosen_name}...")
        r = await self.safe_query("1067", "2", {
            "nType": chosen_type,
            "exchangeNum": 1,
            "badgeType": BADGE_TYPE_COMMON
        }, min_delay=0.4, max_delay=0.8)

        if not r or str(r.get("err", "0")) != "0":
            err_code = str(r.get("err", "unknown")) if r else "timeout"
            self.log(f"⚠️ تعذر تبادل وسام الحرب (كود السيرفر: {err_code}).")
            return TaskResult.fail(f"فشل السيرفر ({err_code})")

        # 5. مزامنة الذاكرة الحية فورياً (In-Memory State Sync)
        cur_ev_ctrl = self.get_ctrl("everydayTaskCtrl") or self.get_ctrl("everydayTask")
        if isinstance(cur_ev_ctrl, dict):
            ev_info = cur_ev_ctrl.setdefault("eventInfo", {})
            if isinstance(ev_info, dict):
                ev_info[DAILY_QUEST_TYPE_MEDAL] = max(int(ev_info.get(DAILY_QUEST_TYPE_MEDAL, 0) or 0), 1)

        badge_ctrl = self.get_ctrl("badgeExchangeCtrl")
        if isinstance(badge_ctrl, dict):
            srv_data = r.get("data") if isinstance(r.get("data"), dict) else {}
            srv_map = srv_data.get("curExchangeNumMap")
            if isinstance(srv_map, dict):
                badge_ctrl["curExchangeNumMap"] = dict(srv_map)
            else:
                ex_map = badge_ctrl.setdefault("curExchangeNumMap", {})
                if not isinstance(ex_map, dict):
                    ex_map = {}
                    badge_ctrl["curExchangeNumMap"] = ex_map
                ex_map[str(BADGE_TYPE_COMMON)] = cur_num + 1

        self.log(f"✅ تم إنجاز تبادل وسام الحرب بنجاح مقابل {chosen_name} (إنجاز النشاط اليومي 1/1).")
        return TaskResult.ok(f"تم تبادل وسام الحرب بنجاح ({chosen_name})")
