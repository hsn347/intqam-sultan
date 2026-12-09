# -*- coding: utf-8 -*-
"""
tasks/palace_rally_speedup.py — مهمة تسريع حشود القصر الملكي لحظياً (PalaceRallySpeedupTask)
══════════════════════════════════════════════════════════════════════════════════════════════
مهمة قتالية فائقة السرعة (Event-Driven Real-Time) خاصة بحدث القصر الملكي (599, 599) في حرب المملكة:
  - وضع القتال الصافي (Palace-Only Combat Mode):
      عند تفعيل المهمة، تبقى القلعة متصلة بالبوابة باستمرار (مع النبض الرسمي 1037/1 كل 20ث)
      وتُعلّق المهام الدورية العادية مؤقتاً لمنع أي تزاحم على السوكت أثناء السباق.
  - استجابة حدثية لحظية (0ms Polling / ~0% CPU):
      تستمع مباشرة لإشعارات السيرفر الفورية عبر GameConnection._recv_loop:
        * NOTIFY_LOCAL_QUEUE_SYNC (202): طوابير قاعة الحرب وبرج المراقبة (local_queues_map).
        * NOTIFY_MAP_SYNC (201): طوابير قطاع خريطة القصر بعد تثبيت الكاميرا مرة واحدة بـ 1006/1000.
        * NOTIFY_BACKPACK_UPDATE (1): مزامنة رصيد تسريعات المسيرة لحظياً من السيرفر.
  - البروتوكول الرسمي المطابق 100% لسورس اللعبة:
      * القصر الملكي (mapDef.lua): إحداثي العميل (599,599) = خام السيرفر (600,600) | mapObjTypeCastale = 9.
      * الحشود المتحركة: status == 1 (Moving) | moveLineType == 7 أو queueType in (9, 14) | isMainQueue != False.
      * أمر التسريع (kingdomMapCtrl.lua:242-258):
          cmd="1007", subcmd="23", data={"queueId": target_qid, "itemId": 300301|300302, "mode": 1|0}
      * قائد الحشد يرسل mainQueue.id، والمشارك في الحشد يرسل mySlaveQueue.id (status == 2 Working)
        مع احترام isForbidSpeed == False (localUserQueueMgr.lua:202-209).
      * التسريع الذكي: 25% (300301) إذا كانت ضغطة واحدة تكفي للتقدم على العدو بهامش 2ث، وإلا 50% (300302).
      * خيار الشراء بالذهب (mode=0) معطّل افتراضياً لحماية الذهب.
      * تنسيق مشترك عبر PalaceRallyCoordinator لمنع تسريع قلعتين في نفس الحشد بالتزامن.
"""

from __future__ import annotations

import asyncio
import random
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from core.game_client import ConcurrentLoginError
from core.palace_coordinator import PalaceRallyCoordinator, get_palace_coordinator
from tasks.base_task import BaseTask, ConnectionCircuitBreakerError, TaskResult

# ═════════════════════════════════════════════════════════════════════════════
# ثوابت بروتوكول القصر الملكي والتسريع الرسمي (من mapDef.lua و kingdomMapCtrl.lua)
# ═════════════════════════════════════════════════════════════════════════════

# القصر الملكي: عميل (599, 599) + gPointClientPointPlus(1) = خام السيرفر (600, 600)، الحجم 3×3
PALACE_SERVER_X = 600
PALACE_SERVER_Y = 600
PALACE_COORD_MIN = 598
PALACE_COORD_MAX = 602
PALACE_MAP_OBJ_TYPE = 9  # gMapObjTypeDef.mapObjTypeCastale = 9

# حالات حرب القصر الملكي الرسمية (mapDef.lua:641-643: gKingdomWarStatusType)
KW_STATUS_CLOSE = 1              # مغلق (قبل فتح القصر)
KW_STATUS_IN_WAR = 2             # حرب القصر نشطة ومفتوحة الآن
KW_STATUS_RULE = 3               # فترة حماية / حكم الملك (سلام)
PALACE_PRE_WAR_WINDOW_SEC = 15 * 60   # نافذة الاستعداد قبل بداية الحدث (15 دقيقة)
PALACE_WAR_START_GRACE_SEC = 120.0    # مهلة سماح دقيقتين عند ثانية البداية انتظاراً لإشعار 300

# حالات وأنواع الطوابير الرسمية (mapDef.lua)
STATUS_RALLY = 0
STATUS_MOVING = 1
STATUS_WORKING = 2
STATUS_FINISHED = 3

MOVE_LINE_TYPE_MASS = 7          # gMapMoveLineType.moveLineTypeMass
MOVE_LINE_TYPE_RETURN = 8        # gMapMoveLineType.moveLineTypeReturn
QUEUE_TYPE_MASS = 9              # gMapMoveLineServerType.moveLineTypeMass
QUEUE_TYPE_RETURN = 10           # gMapMoveLineServerType.moveLineTypeReturn
QUEUE_TYPE_MASS_SLAVE = 13       # gMapMoveLineServerType.moveLineTypeMassSlave
QUEUE_TYPE_OCCUPY_MASS = 14      # gMapMoveLineServerType.moveLineTypeOccupyMass

# أدوات وأوضاع تسريع المسيرة الرسمية (speedUpReCallBuyPopView.lua & buildDef.lua)
ITEM_SPEED_25 = 300301           # تسريع المسيرة 25% (يبقي 75% من الوقت المتبقي)
ITEM_SPEED_50 = 300302           # تسريع المسيرة 50% (يبقي 50% من الوقت المتبقي)
FACTOR_SPEED_25 = 0.75
FACTOR_SPEED_50 = 0.50
MODE_GOLD = 0                    # BUILD_EXCHANGE_MODE.GOLD
MODE_TOOLS = 1                   # BUILD_EXCHANGE_MODE.TOOLS

# حد أدنى وقائي لرصيد الذهب عند تفعيل allow_gold (لمنع إرسال طلبات مرفوضة بذهب صفري)
MIN_GOLD_SPEED_25 = 200
MIN_GOLD_SPEED_50 = 500

# ضوابط السباق والأمان (توازن ذكي)
LEAD_MARGIN_SEC = 2.0            # هامش التقدم المستهدف قبل حشد العدو (2 ثانية)
MIN_REMAINING_TO_SPEED_SEC = 1.0 # لا داعي للتسريع إذا بقي أقل من ثانية واحدة للاصطدام
HUMAN_PACE_MIN_SEC = 0.15        # فاصل بشري سريع أدنى بعد استلام رد السيرفر
HUMAN_PACE_MAX_SEC = 0.30        # فاصل بشري سريع أقصى بعد استلام رد السيرفر
PREDICTED_END_HOLD_SEC = 2.5     # مهلة الاعتماد على وقت الوصول المتوقع لحين وصول حزمة UPDATE
DEFAULT_MAX_SPEEDUPS = 15
CONFIG_POLL_INTERVAL_SEC = 10.0  # فحص دوري خفيف لصلاحية الاشتراك وإعداد المهمة في DB

# أكواد الخطأ الرسمية من errDef.lua الخاصة بـ CMD 1007/23
_ERR_QUEUE_GONE = {"8001", "1010", "8030"}          # انتهى الحشد أو تغيرت حالته
_ERR_CANNOT_SPEED = {"8038", "1029", "8028", "8039", "1028"}  # ممنوع التسريع / ليس مشاركاً
_ERR_NO_TOOLS = {"1008"}                            # نفاد أدوات التسريع في الحقيبة
_ERR_NO_GOLD = {"3"}                                # نفاد الذهب

_WATCH_NOTIFY_IDS = (
    "202",
    "NOTIFY_LOCAL_QUEUE_SYNC",
    "LOCAL_QUEUE_SYNC",
    "201",
    "NOTIFY_MAP_SYNC",
    "MAP_SYNC",
    "300",
    "KW",
    "NOTIFY_KW",
    "NOTIFY_KW_UPDATE",
    "1",
    "NOTIFY_BACKPACK_UPDATE",
    "BACKPACK",
)


# ═════════════════════════════════════════════════════════════════════════════
# دوال مساعدة نقية للتحقق من الحشود وتوقيتاتها (0-Network / Read-Only)
# ═════════════════════════════════════════════════════════════════════════════

def _to_int(val: Any, default: int = 0) -> int:
    if val is None or isinstance(val, bool):
        return default
    try:
        return int(float(val))
    except (ValueError, TypeError):
        return default


def _to_float(val: Any, default: float = 0.0) -> float:
    if val is None or isinstance(val, bool):
        return default
    try:
        return float(val)
    except (ValueError, TypeError):
        return default


def _norm_id(val: Any) -> str:
    if val is None:
        return ""
    s = str(val).strip()
    return "" if s in ("", "0", "None", "null") else s


def _parse_ts_sec(val: Any) -> float:
    """تحويل طابع وقت السيرفر (ثوانٍ أو مللي ثانية) إلى ثوانٍ بدقة عائمة."""
    ts = _to_float(val, 0.0)
    if ts > 1e11:
        ts = ts / 1000.0
    return ts


def _is_bool_false(val: Any) -> bool:
    if val is False:
        return True
    if isinstance(val, (int, float)) and val == 0:
        return True
    if isinstance(val, str) and val.strip().lower() in ("false", "0"):
        return True
    return False


def _is_bool_true(val: Any) -> bool:
    if val is True:
        return True
    if isinstance(val, (int, float)) and val != 0:
        return True
    if isinstance(val, str) and val.strip().lower() in ("true", "1"):
        return True
    return False


def extract_queue_id(q: Dict[str, Any]) -> str:
    raw = q.get("id") if q.get("id") is not None else q.get("queueId")
    return _norm_id(raw)


def extract_from_uid(q: Dict[str, Any]) -> str:
    from_obj = q.get("from") if isinstance(q.get("from"), dict) else {}
    return _norm_id(q.get("uid") or from_obj.get("uid"))


def extract_from_aid(q: Dict[str, Any]) -> str:
    """مطابق لـ kingdomQueueObjCell:getAid() = self.alliance or self.from.aid (مع دعم بدائل teamId)."""
    from_obj = q.get("from") if isinstance(q.get("from"), dict) else {}
    for candidate in (
        q.get("alliance"),
        from_obj.get("aid"),
        q.get("aid"),
        q.get("leagueID"),
        q.get("teamId"),
        from_obj.get("teamId"),
    ):
        nid = _norm_id(candidate)
        if nid:
            return nid
    return ""


def extract_main_mass_id(q: Dict[str, Any]) -> str:
    """استخراج معرّف الحشد الرئيسي المرتبط بمسيرة مشارك تابعة (slave)."""
    data_obj = q.get("data") if isinstance(q.get("data"), dict) else {}
    for candidate in (
        data_obj.get("massId"),
        data_obj.get("orgMassId"),
        q.get("massId"),
        q.get("orgMassId"),
        q.get("mainId"),
    ):
        nid = _norm_id(candidate)
        if nid:
            return nid
    return ""


def is_queue_forbid_speed(q: Dict[str, Any]) -> bool:
    """مطابق لـ kingdomQueueObjCell:getIsForbidSpeed و isCanUseSpeedInQueue."""
    if _is_bool_true(q.get("isForbidSpeed")):
        return True
    data_obj = q.get("data") if isinstance(q.get("data"), dict) else {}
    return _is_bool_true(data_obj.get("isForbidSpeed"))


def is_palace_target(q: Dict[str, Any], my_kingdom_id: int = 0) -> bool:
    """
    التحقق بدقة 100% أن وجهة المسيرة/الحشد هي القصر الملكي في حرب المملكة العادية (599, 599):
      - تطابق رقم المملكة إن وُجد في الحزمة.
      - مطابقة to.mapType == 9 (mapObjTypeCastale) أو إحداثيات القصر (598..602) فقط
        (الأبراج الأربعة عند 595/604 عميل = 596/605 سيرفر، خارج النطاق تماماً).
    """
    if my_kingdom_id > 0:
        q_kid = _to_int(q.get("kingdomId") or q.get("mapId"), 0)
        if q_kid > 0 and q_kid != my_kingdom_id:
            return False

    to_obj = q.get("to") if isinstance(q.get("to"), dict) else {}
    data_obj = q.get("data") if isinstance(q.get("data"), dict) else {}

    to_map_type = _to_int(to_obj.get("mapType") or to_obj.get("objType"), 0)
    to_x = _to_int(to_obj.get("x"), -1)
    to_y = _to_int(to_obj.get("y"), -1)

    if to_x < 0 or to_y < 0:
        mx = _to_int(data_obj.get("massToX"), -1)
        my = _to_int(data_obj.get("massToY"), -1)
        if mx >= 0 and my >= 0:
            to_x, to_y = mx, my

    if to_map_type == PALACE_MAP_OBJ_TYPE:
        if to_x >= 0 and to_y >= 0:
            return PALACE_COORD_MIN <= to_x <= PALACE_COORD_MAX and PALACE_COORD_MIN <= to_y <= PALACE_COORD_MAX
        return True

    if to_map_type == 0 and to_x >= 0 and to_y >= 0:
        return PALACE_COORD_MIN <= to_x <= PALACE_COORD_MAX and PALACE_COORD_MIN <= to_y <= PALACE_COORD_MAX

    return False


def is_rally_main_queue(q: Dict[str, Any]) -> bool:
    """
    التحقق أن الطابور هو حشد رئيسي (وليس مسيرة فردية أو عودة أو مسيرة تابعة slave).
    مطابق لـ mapDef.lua و kingdomQueueObjCell:isMassMainQueue.
    """
    q_type = _to_int(q.get("queueType") if q.get("queueType") is not None else q.get("type"), 0)
    m_type = _to_int(q.get("moveLineType"), 0)

    # استبعاد مسيرات العودة والمسارات التابعة والهجمات الفردية
    if q_type in (QUEUE_TYPE_RETURN, QUEUE_TYPE_MASS_SLAVE) or m_type == MOVE_LINE_TYPE_RETURN:
        return False
    if _is_bool_false(q.get("isMainQueue")):
        return False

    return m_type == MOVE_LINE_TYPE_MASS or q_type in (QUEUE_TYPE_MASS, QUEUE_TYPE_OCCUPY_MASS)


def choose_smart_speedup(
    rem_friendly: float,
    rem_enemy: float,
    bag_25: int,
    bag_50: int,
    gold: int,
    allow_gold: bool,
    lead_margin: float = LEAD_MARGIN_SEC,
) -> Optional[Tuple[int, int, float]]:
    """
    اختيار التسريعة المثلى وفق السياسة الذكية المعتمدة:
      - الهدف: وصول حشدنا قبل حشد العدو بهامش `lead_margin` (افتراضي 2 ثانية).
      - إذا كانت تسريعة 25% (300301) تكفي وحدها لتحقيق التقدم → نفضّل 25% لتوفير تسريعات 50%.
      - وإلا → نفضّل 50% (300302) لأقصى سرعة ممكنة.
      - نستهلك أدوات الحقيبة (mode=1) أولاً دائماً؛ ولا نستخدم الذهب (mode=0) إلا إذا `allow_gold=True`.

    يُعيد: (item_id, mode, remaining_factor) أو None إذا لا حاجة أو لا توجد أدوات/ذهب.
    """
    if rem_friendly <= MIN_REMAINING_TO_SPEED_SEC:
        return None

    target_rem = max(0.5, rem_enemy - lead_margin)
    if rem_friendly <= target_rem:
        return None

    can_win_with_25 = (rem_friendly * FACTOR_SPEED_25) <= target_rem
    if can_win_with_25:
        order = (
            (ITEM_SPEED_25, FACTOR_SPEED_25, bag_25, MIN_GOLD_SPEED_25),
            (ITEM_SPEED_50, FACTOR_SPEED_50, bag_50, MIN_GOLD_SPEED_50),
        )
    else:
        order = (
            (ITEM_SPEED_50, FACTOR_SPEED_50, bag_50, MIN_GOLD_SPEED_50),
            (ITEM_SPEED_25, FACTOR_SPEED_25, bag_25, MIN_GOLD_SPEED_25),
        )

    # 1) الأولوية القصوى لأدوات الحقيبة (mode=1)
    for item_id, factor, count, _min_gold in order:
        if count > 0:
            return item_id, MODE_TOOLS, factor

    # 2) الشراء بالذهب (mode=0) فقط عند السماح الصريح وتوفر رصيد كافٍ
    if allow_gold:
        for item_id, factor, _count, min_gold in order:
            if gold >= min_gold:
                return item_id, MODE_GOLD, factor

    return None


# ═════════════════════════════════════════════════════════════════════════════
# كلاس المهمة (PalaceRallySpeedupTask)
# ═════════════════════════════════════════════════════════════════════════════

class PalaceRallySpeedupTask(BaseTask):
    """
    مهمة تسريع حشود التحالف المتجهة للقصر الملكي (599, 599) في حرب المملكة العادية
    بزمن استجابة لحظي (Event-Driven عبر إشعارات السوكت 202 و 201 بدون Polling).
    """

    name = "palace_rally_speedup"
    alias = "palace_speedup"

    def __init__(
        self,
        conn: Any,
        log_func: Optional[Callable[[str], None]] = None,
        config: Optional[Dict[str, Any]] = None,
        coordinator: Optional[PalaceRallyCoordinator] = None,
    ):
        super().__init__(conn, log_func, config)
        self.palace_cfg = self._extract_palace_config()
        self.coordinator = coordinator or get_palace_coordinator()
        self._speedups_used_by_rally: Dict[str, int] = {}
        self._blocked_rallies: Set[str] = set()
        self._logged_blocked_rallies: Set[str] = set()
        self._logged_empty_rallies: Set[str] = set()
        self._pending_item_spend: Dict[int, Tuple[int, float]] = {}
        self._exhausted_items_until: Dict[int, float] = {}
        self._gold_exhausted_until: float = 0.0
        self._last_seen_enemy_end: Dict[str, float] = {}
        self._last_palace_owned_state: Optional[bool] = None

    def _extract_palace_config(self) -> Dict[str, Any]:
        if not isinstance(self.config, dict):
            return {}
        if "palace_rally_speedup" in self.config and isinstance(self.config["palace_rally_speedup"], dict):
            return self.config["palace_rally_speedup"]
        tasks_d = self.config.get("tasks")
        if isinstance(tasks_d, dict) and isinstance(tasks_d.get("palace_rally_speedup"), dict):
            return tasks_d["palace_rally_speedup"]
        return self.config

    @property
    def allow_gold(self) -> bool:
        return bool(self.palace_cfg.get("allow_gold", False))

    @property
    def max_speedups_per_rally(self) -> int:
        raw = _to_int(self.palace_cfg.get("max_speedups_per_rally"), DEFAULT_MAX_SPEEDUPS)
        return max(1, min(50, raw))

    def get_my_alliance_id(self) -> str:
        """قراءة معرّف التحالف الحالي من الذاكرة الحية فقط (0-Network)."""
        alliance_ctrl = self.get_ctrl("allianceCtrl")
        if isinstance(alliance_ctrl, dict):
            info = alliance_ctrl.get("allianceInfo")
            if isinstance(info, dict):
                prop = info.get("property")
                if isinstance(prop, dict):
                    aid = _norm_id(prop.get("aid") or prop.get("id"))
                    if aid:
                        return aid
                aid = _norm_id(info.get("aid"))
                if aid:
                    return aid
            aid = _norm_id(alliance_ctrl.get("aid") or alliance_ctrl.get("allianceId"))
            if aid:
                return aid

        lord = self.get_ctrl("lordInfoCtrl")
        if isinstance(lord, dict):
            base = lord.get("base")
            if isinstance(base, dict):
                aid = _norm_id(base.get("aid") or base.get("allianceId") or base.get("alliance"))
                if aid:
                    return aid
        return ""

    def get_server_time_float(self) -> float:
        offset = 0.0
        if self.conn is not None:
            offset = _to_float(getattr(self.conn, "server_time_offset", 0.0), 0.0)
        return time.time() + offset

    def get_bag_item_count(self, item_id: int) -> int:
        """قراءة كمية أداة تسريع المسيرة من backpackCtrl في الذاكرة الحية (0-Network Read-Only)."""
        now_m = time.monotonic()
        if self._exhausted_items_until.get(item_id, 0.0) > now_m:
            return 0

        bp = self.get_ctrl("backpackCtrl")
        raw_count = 0
        id_str = str(item_id)

        if isinstance(bp, dict):
            direct = bp.get(id_str) or bp.get(item_id)
            if isinstance(direct, dict):
                raw_count = max(0, _to_int(direct.get("count", direct.get("num", 0)), 0))
            elif isinstance(direct, (int, float, str)):
                raw_count = max(0, _to_int(direct, 0))
            else:
                for sub_key in ("itemList", "items", "list", "data"):
                    sub = bp.get(sub_key)
                    if isinstance(sub, dict):
                        entry = sub.get(id_str) or sub.get(item_id)
                        if isinstance(entry, dict):
                            raw_count = max(0, _to_int(entry.get("count", entry.get("num", 0)), 0))
                            break
                        if isinstance(entry, (int, float, str)):
                            raw_count = max(0, _to_int(entry, 0))
                            break
                    elif isinstance(sub, list):
                        for entry in sub:
                            if isinstance(entry, dict) and str(entry.get("id", entry.get("itemID", entry.get("itemId", "")))) == id_str:
                                raw_count = max(0, _to_int(entry.get("count", entry.get("num", 0)), 0))
                                break
                        if raw_count > 0:
                            break
        elif isinstance(bp, list):
            for entry in bp:
                if isinstance(entry, dict) and str(entry.get("id", entry.get("itemID", entry.get("itemId", "")))) == id_str:
                    raw_count = max(0, _to_int(entry.get("count", entry.get("num", 0)), 0))
                    break

        # خصم محلي مؤقت (Read-Only دون تعديل init_data) لحين وصول NOTIFY_BACKPACK_UPDATE (1)
        pending_spent, spent_ts = self._pending_item_spend.get(item_id, (0, 0.0))
        if pending_spent > 0:
            if (now_m - spent_ts) > 3.0:
                self._pending_item_spend.pop(item_id, None)
                pending_spent = 0
            else:
                raw_count = max(0, raw_count - pending_spent)
        return raw_count

    def get_effective_gold(self) -> int:
        if self._gold_exhausted_until > time.monotonic():
            return 0
        return max(0, self.gold)

    def get_palace_controller_aid(self) -> str:
        """
        قراءة معرّف التحالف المسيطر حالياً على القصر الملكي (gPlaceId = 1) من الذاكرة الحية فقط (0-Network):
          1. أولوية أولى: kingdomMapCtrl._palaceOwnerLive (المحدَّث لحظياً عبر NOTIFY_KW_UPDATE 300 و NOTIFY_MAP_SYNC 201).
          2. أولوية ثانية: kingdomMapCtrl.warBuildingOwnerMap["1"] (المشحون لحظة الاتصال من السيرفر؛
             يحترم isIn == False وفق kingdomMapCell.lua:616 بمعنى عدم وجود حامية حالياً).
          3. أولوية ثالثة: كائن القصر الملكي (type == 9 عند 598..602) في kingdomMapCtrl.mapPieces.castle.leagueID.
        يُعيد "" إذا كان القصر فارغاً أو خارج حالة الحرب أو غير معروف.
        """
        km = self.get_ctrl("kingdomMapCtrl")
        if not isinstance(km, dict):
            return ""

        # 1) الحالة الحية المحدّثة فورياً من السيرفر (300 / 201)
        live_owner = km.get("_palaceOwnerLive")
        if isinstance(live_owner, dict):
            if _is_bool_false(live_owner.get("isIn")):
                return ""
            return _norm_id(live_owner.get("aid"))

        # 2) warBuildingOwnerMap["1"] المشحونة عند تسجيل الدخول (gPlaceId = 1 في mapDef.lua:647)
        owners = km.get("warBuildingOwnerMap")
        if isinstance(owners, dict):
            owner_1 = owners.get("1") if "1" in owners else owners.get(1)
            if isinstance(owner_1, dict):
                # مطابق لـ kingdomMapCell.lua:616: إذا كانت isIn = False صراحةً فالقصر غير محتَل بحامية حالياً
                if "isIn" in owner_1 and _is_bool_false(owner_1.get("isIn")):
                    return ""
                aid_v = _norm_id(owner_1.get("aid") or owner_1.get("teamId"))
                if aid_v:
                    return aid_v

        # 3) احتياطي: كائن القصر في mapPieces (worldMapCastle.lua:180-229)
        pieces = km.get("mapPieces")
        if isinstance(pieces, dict):
            my_kid_s = str(self.kingdom_id) if self.kingdom_id > 0 else ""
            kid_buckets = (
                [pieces.get(my_kid_s)] if (my_kid_s and my_kid_s in pieces) else list(pieces.values())
            )
            for kid_map in kid_buckets:
                if not isinstance(kid_map, dict):
                    continue
                for p_objs in kid_map.values():
                    if not isinstance(p_objs, dict):
                        continue
                    for obj in p_objs.values():
                        if not isinstance(obj, dict):
                            continue
                        if _to_int(obj.get("type") if obj.get("type") is not None else obj.get("mapType"), 0) != PALACE_MAP_OBJ_TYPE:
                            continue
                        ox = _to_int(obj.get("x"), -1)
                        oy = _to_int(obj.get("y"), -1)
                        if ox >= 0 and oy >= 0 and not (PALACE_COORD_MIN <= ox <= PALACE_COORD_MAX and PALACE_COORD_MIN <= oy <= PALACE_COORD_MAX):
                            continue
                        castle_d = obj.get("castle")
                        if isinstance(castle_d, dict):
                            war_st = _to_int(castle_d.get("warStatus"), 0)
                            if war_st in (1, 3):  # close / rule
                                return ""
                            return _norm_id(castle_d.get("leagueID") or castle_d.get("aid"))
        return ""

    def is_palace_controlled_by_my_alliance(self, my_aid: Optional[str] = None) -> bool:
        """التحقق الصارم (0-Network) أن المسيطر الفعلي على القصر الملكي حالياً هو تحالفنا فقط."""
        aid = _norm_id(my_aid) if my_aid is not None else self.get_my_alliance_id()
        if not aid:
            return False
        controller_aid = self.get_palace_controller_aid()
        return bool(controller_aid and controller_aid == aid)

    async def sync_kingdom_war_status_once(self) -> bool:
        """
        مزامنة حالة حرب القصر الملكي (CMD 1050 / SUBCMD 5 — REQ_KW_KING_DATA) مرة واحدة عند الدخول
        للقلاع المفعّلة فيها مهمة القصر فقط (مطابق لـ KWKingdomCtrl:initClientData).
        تحدّث LiveMemoryEngine تلقائياً: kingWarStatus و kingdomProtectTime و kingWarPhaseEndAt.
        """
        if not self.conn or not getattr(self.conn, "is_connected", False):
            return False
        try:
            resp = await self.conn.query("1050", "5", {}, timeout=4.0)
            if resp is None:
                self.log("⚠️ [القصر] انتهت مهلة التحقق من حالة حرب القصر (1050/5) — الدخول الاحتياطي لوضع القتال.")
                return False
            km = self.get_ctrl("kingdomMapCtrl")
            return isinstance(km, dict) and km.get("kingWarStatus") is not None
        except (ConcurrentLoginError, ConnectionCircuitBreakerError):
            raise
        except ConnectionResetError as exc:
            raise ConnectionCircuitBreakerError(f"انقطع اتصال البوابة أثناء فحص حالة حرب القصر: {exc}") from exc
        except Exception as exc:
            self.log(f"⚠️ [القصر] تعذر فحص حالة حرب القصر (1050/5): {exc} — الدخول الاحتياطي لوضع القتال.")
            return False

    def evaluate_palace_war_readiness(self) -> Tuple[str, Optional[float], str]:
        """
        تقييم فوري (0-Network) لحالة حدث القصر الملكي من الذاكرة الحية:
          - ("combat",   None,       reason): الحرب نشطة الآن (kingWarStatus == 2).
          - ("prewar",   None,       reason): الحرب تبدأ خلال ≤ 15 دقيقة (أو ضمن مهلة دقيقتين عند لحظة الفتح).
          - ("normal",   wake_at_ts, reason): الحدث غير نشط وتبقى > 15 دقيقة (أو بلا مؤقت) -> تشغيل المهام العادية.
          - ("failsafe", None,       reason): تعذر تحديد الحالة (kingWarStatus غير متوفر) -> دخول احتياطي للقتال.
        """
        km = self.get_ctrl("kingdomMapCtrl")
        if not isinstance(km, dict) or km.get("kingWarStatus") is None:
            return ("failsafe", None, "حالة حرب القصر غير مؤكدة — دخول احتياطي لوضع القتال حتى لا يفوت الحدث")

        war_st = _to_int(km.get("kingWarStatus"), 0)
        if war_st == KW_STATUS_IN_WAR:
            return ("combat", None, "حرب القصر الملكي نشطة ومفتوحة الآن (inWar)")

        if war_st in (KW_STATUS_CLOSE, KW_STATUS_RULE):
            phase_end = _to_float(km.get("kingWarPhaseEndAt"), 0.0)
            if phase_end > 0.0:
                now_ts = time.time()
                rem_sec = phase_end - now_ts
                if -PALACE_WAR_START_GRACE_SEC <= rem_sec <= float(PALACE_PRE_WAR_WINDOW_SEC):
                    mins_left = max(0, int(round(max(0.0, rem_sec) / 60.0)))
                    return (
                        "prewar",
                        None,
                        f"حرب القصر تبدأ خلال {mins_left} دقيقة (ضمن نافذة الاستعداد 15د) — دخول وضع القتال الصافي",
                    )
                if rem_sec > float(PALACE_PRE_WAR_WINDOW_SEC):
                    wake_at = phase_end - float(PALACE_PRE_WAR_WINDOW_SEC)
                    hrs = int(rem_sec // 3600)
                    mins = int((rem_sec % 3600) // 60)
                    dur_txt = f"{hrs}س {mins}د" if hrs > 0 else f"{mins}د"
                    return (
                        "normal",
                        wake_at,
                        f"حدث القصر غير نشط حالياً (متبقي {dur_txt} لبداية الحدث)",
                    )
            return ("normal", None, "حدث القصر غير نشط حالياً (فترة سلام/حماية)")

        return ("failsafe", None, f"حالة حرب قصر غير معتادة ({war_st}) — دخول احتياطي لوضع القتال")

    def _collect_all_known_queues(self) -> Dict[str, Dict[str, Any]]:
        """
        دمج موحّد بصفر استعلام شبكي لكل الطوابير المعروفة في الذاكرة الحية:
          1. kingdomMapCtrl.mapQueues (من NOTIFY_MAP_SYNC 201 — يغطي القصر حتى عند تبدل الملكية).
          2. LiveMemoryEngine.local_queues_map (من NOTIFY_LOCAL_QUEUE_SYNC 202 — بأولوية أعلى لأنه
             يحوي تفاصيل المسارات التابعة slave وحقل isForbidSpeed).
        """
        merged: Dict[str, Dict[str, Any]] = {}
        km = self.get_ctrl("kingdomMapCtrl")
        if isinstance(km, dict):
            mq = km.get("mapQueues")
            if isinstance(mq, dict):
                for qid, q in mq.items():
                    if isinstance(q, dict):
                        k = extract_queue_id(q) or _norm_id(qid)
                        if k:
                            merged[k] = q

        mem_engine = getattr(self.conn, "memory_engine", None)
        lmap = getattr(mem_engine, "local_queues_map", None) if mem_engine is not None else None
        if isinstance(lmap, dict):
            for qid, q in lmap.items():
                if isinstance(q, dict):
                    k = extract_queue_id(q) or _norm_id(qid)
                    if k:
                        # الحفاظ على أحدث statusEndTime إن كانت قناة 201 أسرع لحظة من 202 ضمن نفس الحالة (status)
                        prev = merged.get(k)
                        if isinstance(prev, dict):
                            prev_st = _to_int(prev.get("status"), -1)
                            cur_st = _to_int(q.get("status"), -1)
                            prev_end = _parse_ts_sec(prev.get("statusEndTime"))
                            cur_end = _parse_ts_sec(q.get("statusEndTime"))
                            if prev_st == cur_st and 0 < prev_end < cur_end:
                                combined = dict(q)
                                combined["statusEndTime"] = prev.get("statusEndTime")
                                merged[k] = combined
                            else:
                                merged[k] = q
                        else:
                            merged[k] = q
        else:
            # مسار احتياطي في حال الاختبارات التي تحقن local_queues / other_local_queues فقط في init_data
            init_d = getattr(self.conn, "init_data", {}) or {}
            for bucket_key in ("other_local_queues", "local_queues"):
                b_list = init_d.get(bucket_key)
                if isinstance(b_list, list):
                    for q in b_list:
                        if isinstance(q, dict):
                            k = extract_queue_id(q)
                            if k:
                                merged[k] = q

        return merged

    def _find_speedable_friendly_rallies(
        self,
        queues: Dict[str, Dict[str, Any]],
        my_uid: str,
        my_aid: str,
        my_kid: int,
        now_ts: float,
    ) -> List[Dict[str, Any]]:
        """
        إيجاد كافة حشود تحالفنا المتحركة حالياً (status == 1) نحو القصر الملكي والتي تستطيع
        هذه القلعة تسريعها نظامياً (كقائد للحشد أو كمشارك عبر mySlaveQueue بدون isForbidSpeed).
        """
        if not my_uid or not my_aid:
            return []

        # 1) فهرسة المسارات التابعة (slave) الخاصة بقلعتنا داخل الحشود النشطة
        # مطابق لـ localUserQueueMgr.lua:202-209 و localMassQueueMgr.lua:5-17
        my_slaves_by_main: Dict[str, str] = {}
        for qid, q in queues.items():
            if extract_from_uid(q) != my_uid:
                continue
            if _is_bool_true(q.get("isMainQueue")):
                continue
            q_type = _to_int(q.get("queueType") if q.get("queueType") is not None else q.get("type"), 0)
            m_type = _to_int(q.get("moveLineType"), 0)
            data_obj = q.get("data") if isinstance(q.get("data"), dict) else {}
            if q_type == QUEUE_TYPE_RETURN or m_type == MOVE_LINE_TYPE_RETURN or _is_bool_true(data_obj.get("isReturn")):
                continue
            if m_type != MOVE_LINE_TYPE_MASS and q_type != QUEUE_TYPE_MASS_SLAVE:
                continue
            # في localUserQueueMgr.lua:204 مسيرة المشارك تكون status == 2 (Working) داخل الحشد المتحرك
            if _to_int(q.get("status"), -1) != STATUS_WORKING:
                continue
            main_id = extract_main_mass_id(q)
            if main_id and main_id != qid:
                my_slaves_by_main[main_id] = qid

        candidates: List[Dict[str, Any]] = []
        for qid, q in queues.items():
            if qid in self._blocked_rallies:
                continue
            if not is_rally_main_queue(q):
                continue
            if _to_int(q.get("status"), -1) != STATUS_MOVING:
                continue
            if not is_palace_target(q, my_kingdom_id=my_kid):
                continue
            if extract_from_aid(q) != my_aid:
                continue

            end_ts = _parse_ts_sec(q.get("statusEndTime"))
            if end_ts <= now_ts:
                continue

            from_uid = extract_from_uid(q)
            if from_uid == my_uid:
                candidates.append({
                    "main_id": qid,
                    "speed_qid": qid,
                    "role": "leader",
                    "end_ts": end_ts,
                    "queue": q,
                })
            elif qid in my_slaves_by_main:
                if is_queue_forbid_speed(q):
                    if qid not in self._logged_blocked_rallies:
                        self._logged_blocked_rallies.add(qid)
                        self.log(f"🚫 [القصر] الحشد ({qid}) مفعّل فيه منع تسريع المشاركين (isForbidSpeed) — تم التخطي بأمان.")
                    continue
                candidates.append({
                    "main_id": qid,
                    "speed_qid": my_slaves_by_main[qid],
                    "role": "participant",
                    "end_ts": end_ts,
                    "queue": q,
                })

        # ترتيب الحشود الصديقة من الأقرب وصولاً إلى الأبعد
        candidates.sort(key=lambda item: item["end_ts"])
        return candidates

    def _find_earliest_enemy_rally(
        self,
        queues: Dict[str, Dict[str, Any]],
        my_aid: str,
        my_kid: int,
        now_ts: float,
    ) -> Optional[Dict[str, Any]]:
        """
        إيجاد أقرب حشد معادٍ متحرك (status == 1) متجه إلى القصر الملكي فقط
        (يستبعد تماماً الهجمات الفردية وحشود التجمع status == 0 ومسيرات العودة).
        """
        earliest: Optional[Dict[str, Any]] = None
        for qid, q in queues.items():
            if not is_rally_main_queue(q):
                continue
            if _to_int(q.get("status"), -1) != STATUS_MOVING:
                continue
            if not is_palace_target(q, my_kingdom_id=my_kid):
                continue
            q_aid = extract_from_aid(q)
            if q_aid and q_aid == my_aid:
                continue
            end_ts = _parse_ts_sec(q.get("statusEndTime"))
            if end_ts <= now_ts:
                continue
            if earliest is None or end_ts < earliest["end_ts"]:
                earliest = {
                    "id": qid,
                    "aid": q_aid,
                    "end_ts": end_ts,
                    "queue": q,
                }
        return earliest

    async def subscribe_palace_map_once(self) -> None:
        """
        تثبيت كاميرا الخريطة مرة واحدة فقط على قطاع القصر الملكي (600, 600) عبر CMD 1006/1000
        لضمان تدفق إشعارات NOTIFY_MAP_SYNC (201) حتى لو تبدّلت ملكية القصر مؤقتاً.
        """
        kid = self.kingdom_id
        if kid <= 0 or not self.conn or not getattr(self.conn, "is_connected", False):
            return
        payload = {
            "centerKid": kid,
            "centerX": PALACE_SERVER_X,
            "centerY": PALACE_SERVER_Y,
            "lod": 0,
        }
        try:
            await self.safe_query("1006", "1000", payload, min_delay=0.1, max_delay=0.25)
            self.log(f"🗺️ [القصر] تم تثبيت مراقبة قطاع القصر الملكي (599,599 | kid={kid}) بنجاح.")
        except (ConcurrentLoginError, ConnectionCircuitBreakerError):
            raise
        except Exception as exc:
            self.log(f"⚠️ [القصر] تعذر تثبيت كاميرا قطاع القصر (سيُعتمد على قناة 202 التلقائية): {exc}")

    async def evaluate_and_race_once(self) -> int:
        """
        تقييم فوري لسباق القصر (0-Network) وإطلاق التسريع الرسمي (1007/23) عند الحاجة فقط.
        يُعيد عدد التسريعات التي نُفذت بنجاح في هذا التقييم.
        """
        if not self.conn or not getattr(self.conn, "is_connected", False):
            return 0

        my_uid = self.uid
        my_aid = self.get_my_alliance_id()
        my_kid = self.kingdom_id
        if not my_uid or not my_aid:
            return 0

        # شرط إلزامي: يجب أن يكون المسيطر الفعلي على القصر الملكي حالياً هو تحالفنا
        is_ally_owner = self.is_palace_controlled_by_my_alliance(my_aid)
        if not is_ally_owner:
            if self._last_palace_owned_state is not False:
                self._last_palace_owned_state = False
                ctrl_aid = self.get_palace_controller_aid()
                owner_desc = f"تحالف آخر ({ctrl_aid})" if ctrl_aid else "فارغ / غير مسيطر عليه"
                self.log(f"⏸️ [القصر] القصر الملكي ليس تحت سيطرة تحالفنا حالياً ({owner_desc}) — إيقاف التسريع لحين سيطرة تحالفنا.")
            return 0
        if self._last_palace_owned_state is False:
            self.log("👑 [القصر] استعاد تحالفنا السيطرة على القصر الملكي — تفعيل جاهزية التسريع الفوري!")
        self._last_palace_owned_state = True

        now_ts = self.get_server_time_float()
        queues = self._collect_all_known_queues()
        if not queues:
            return 0

        enemy = self._find_earliest_enemy_rally(queues, my_aid, my_kid, now_ts)
        if not enemy:
            return 0

        # تسجيل رصد تسريع العدو لحظياً في السجل للتشخيص الواضح
        prev_e_end = self._last_seen_enemy_end.get(enemy["id"])
        if prev_e_end is not None and (prev_e_end - enemy["end_ts"]) >= 0.8:
            self.log(
                f"🚨 [القصر] رصد تسريع حشد معادٍ ({enemy['id']})! "
                f"انخفض وقت وصوله بـ {prev_e_end - enemy['end_ts']:.1f}ث (متبقي: {max(0.0, enemy['end_ts'] - now_ts):.1f}ث)"
            )
        self._last_seen_enemy_end[enemy["id"]] = enemy["end_ts"]
        if len(self._last_seen_enemy_end) > 64:
            self._last_seen_enemy_end = {
                k: v for k, v in self._last_seen_enemy_end.items() if v > now_ts - 60.0
            }

        friendly_list = self._find_speedable_friendly_rallies(queues, my_uid, my_aid, my_kid, now_ts)
        if not friendly_list:
            return 0

        total_sent = 0
        for fr in friendly_list:
            main_id = fr["main_id"]
            speed_qid = fr["speed_qid"]
            role = fr["role"]

            # فحص سريع قبل طلب القفل
            if fr["end_ts"] <= (enemy["end_ts"] - LEAD_MARGIN_SEC):
                continue

            coord_state = self.coordinator.get_state(my_kid, main_id)
            async with coord_state.lock:
                # حلقة تسريع آمنة تحت قفل الحشد حتى نتقدم على العدو أو نبلغ السقف/الحدود
                while self.conn and getattr(self.conn, "is_connected", False):
                    # إعادة التحقق الفوري من سيطرة تحالفنا على القصر قبل كل ضغطة تسريع
                    if not self.is_palace_controlled_by_my_alliance(my_aid):
                        if self._last_palace_owned_state is not False:
                            self._last_palace_owned_state = False
                            self.log("⏸️ [القصر] تغيرت سيطرة القصر الملكي أثناء السباق (لم يعد لتحالفنا) — إيقاف التسريع فوراً!")
                        break

                    now_ts = self.get_server_time_float()
                    fresh_queues = self._collect_all_known_queues()
                    fresh_enemy = self._find_earliest_enemy_rally(fresh_queues, my_aid, my_kid, now_ts)
                    if not fresh_enemy:
                        break

                    fresh_main = fresh_queues.get(main_id)
                    if not isinstance(fresh_main, dict) or _to_int(fresh_main.get("status"), -1) != STATUS_MOVING:
                        self.coordinator.clear_rally(my_kid, main_id)
                        break

                    live_end_ts = _parse_ts_sec(fresh_main.get("statusEndTime"))
                    if live_end_ts <= now_ts:
                        self.coordinator.clear_rally(my_kid, main_id)
                        break

                    # حماية ضد التسريع المزدوج أثناء تأخر وصول حزمة UPDATE عن رد 1007/23
                    effective_end_ts = live_end_ts
                    if (
                        coord_state.expected_end_time is not None
                        and (time.monotonic() - coord_state.last_speedup_ts) < PREDICTED_END_HOLD_SEC
                    ):
                        effective_end_ts = min(effective_end_ts, coord_state.expected_end_time)

                    rem_f = effective_end_ts - now_ts
                    rem_e = fresh_enemy["end_ts"] - now_ts

                    if rem_f <= max(0.5, rem_e - LEAD_MARGIN_SEC):
                        # حشدنا متقدم على العدو بهامش الأمان المطلوب!
                        break

                    used_here = self._speedups_used_by_rally.get(main_id, 0)
                    max_cap = self.max_speedups_per_rally
                    if used_here >= max_cap:
                        if main_id not in self._logged_empty_rallies:
                            self._logged_empty_rallies.add(main_id)
                            self.log(
                                f"🛑 [القصر] تم بلوغ سقف التسريعات ({used_here}/{max_cap}) للحشد ({main_id}) — التوقف لحماية الحقيبة."
                            )
                        break

                    bag_25 = self.get_bag_item_count(ITEM_SPEED_25)
                    bag_50 = self.get_bag_item_count(ITEM_SPEED_50)
                    cur_gold = self.get_effective_gold()
                    choice = choose_smart_speedup(
                        rem_friendly=rem_f,
                        rem_enemy=rem_e,
                        bag_25=bag_25,
                        bag_50=bag_50,
                        gold=cur_gold,
                        allow_gold=self.allow_gold,
                        lead_margin=LEAD_MARGIN_SEC,
                    )
                    if choice is None:
                        if rem_f > MIN_REMAINING_TO_SPEED_SEC and main_id not in self._logged_empty_rallies:
                            self._logged_empty_rallies.add(main_id)
                            self.log(
                                f"⚠️ [القصر] لا توجد تسريعات مسيرة متاحة للحشد ({main_id}) "
                                f"(25%={bag_25}, 50%={bag_50}, ذهب مسموح={self.allow_gold})."
                            )
                        break

                    item_id, mode, factor = choice
                    pct_label = "50%" if item_id == ITEM_SPEED_50 else "25%"
                    mode_label = "أداة" if mode == MODE_TOOLS else "ذهب"
                    payload = {
                        "queueId": speed_qid,
                        "itemId": int(item_id),
                        "mode": int(mode),
                    }

                    self.log(
                        f"⚡ [القصر] تسريع فوري للحشد ({main_id} | دور={role} | qid={speed_qid}) "
                        f"بـ {pct_label} ({mode_label}) | حشدنا={rem_f:.1f}ث مقابل العدو={rem_e:.1f}ث..."
                    )

                    try:
                        resp = await self.conn.query("1007", "23", payload, timeout=3.0)
                    except ConnectionResetError as exc:
                        raise ConnectionCircuitBreakerError(f"انقطع اتصال البوابة أثناء تسريع الحشد: {exc}") from exc
                    if resp is None:
                        self.log("⚠️ [القصر] انتهت مهلة استجابة 1007/23 (timeout) — توقف فوري دون إعادة إرسال عمياء.")
                        break

                    raw_err = resp.get("err")
                    err_s = "" if raw_err is None else str(raw_err).strip()
                    if err_s in ("", "0", "Err_None"):
                        total_sent += 1
                        self._speedups_used_by_rally[main_id] = used_here + 1
                        if mode == MODE_TOOLS:
                            prev_p, _ = self._pending_item_spend.get(item_id, (0, 0.0))
                            self._pending_item_spend[item_id] = (prev_p + 1, time.monotonic())
                        predicted_end = now_ts + (rem_f * factor)
                        self.coordinator.record_speedup(
                            my_kid,
                            main_id,
                            castle_uid=my_uid,
                            predicted_end_time=predicted_end,
                        )
                        self.log(
                            f"✅ [القصر] نجح تسريع {pct_label} ({used_here + 1}/{max_cap}) "
                            f"| الوصول المتوقع خلال ~{rem_f * factor:.1f}ث (العدو: {rem_e:.1f}ث)."
                        )
                        # فاصل بشري سريع (150-300ms) يسمح بوصول حزمة UPDATE الرسمية من السيرفر
                        await asyncio.sleep(round(random.uniform(HUMAN_PACE_MIN_SEC, HUMAN_PACE_MAX_SEC), 3))
                        continue

                    # معالجة أكواد الرفض الرسمية بدقة دون تكرار مشبوه
                    if err_s in _ERR_QUEUE_GONE:
                        self.log(f"ℹ️ [القصر] انتهى الحشد أو وصل فعلياً أثناء التسريع (كود {err_s}).")
                        self.coordinator.clear_rally(my_kid, main_id)
                        break
                    if err_s in _ERR_CANNOT_SPEED:
                        self._blocked_rallies.add(main_id)
                        self.log(f"🚫 [القصر] رفض السيرفر تسريع الحشد ({main_id}) (كود {err_s}) — تم استبعاد الحشد بأمان.")
                        break
                    if err_s in _ERR_NO_TOOLS and mode == MODE_TOOLS:
                        self._exhausted_items_until[item_id] = time.monotonic() + 5.0
                        self.log(f"⚠️ [القصر] نفدت أداة {pct_label} ({item_id}) في السيرفر (كود {err_s}) — تجربة البديل.")
                        await asyncio.sleep(0.12)
                        continue
                    if err_s in _ERR_NO_GOLD and mode == MODE_GOLD:
                        self._gold_exhausted_until = time.monotonic() + 10.0
                        self.log(f"⚠️ [القصر] الذهب غير كافٍ للشراء (كود {err_s}) — إيقاف محاولات الذهب مؤقتاً.")
                        break

                    self.log(f"⚠️ [القصر] رفض غير متوقع من السيرفر لأمر 1007/23 (كود {err_s}) — توقف آمن.")
                    break

        return total_sent

    async def can_run(self) -> Tuple[bool, str]:
        ok, reason = await super().can_run()
        if not ok:
            return False, reason
        if not self.palace_cfg.get("enabled", False):
            return False, "مهمة تسريع حشود القصر معطلة في الإعدادات"
        return True, ""

    async def run(self) -> TaskResult:
        """تنفيذ فحص فوري واحد (مفيد للاختبارات المباشرة، بينما الوضع الحي يعمل عبر run_live_watch)."""
        sent = await self.evaluate_and_race_once()
        return TaskResult.ok(f"تقييم سباق القصر: تم تنفيذ {sent} تسريعة", data={"speedups_sent": sent})

    async def run_live_watch(
        self,
        bot: Any,
        check_still_enabled_fn: Callable[[], bool],
    ) -> TaskResult:
        """
        وضع القتال الصافي (Palace-Only Combat Mode):
          - يثبّت كاميرا القصر مرة واحدة (1006/1000).
          - يربط مستمعاً حدثياً فورياً على إشعارات 202 و 201 و 1 في GameConnection._recv_loop.
          - ينتظر بصفر استهلاك معالج (asyncio.Event) ويستجيب خلال أجزاء من الثانية فور وصول أي تحديث.
          - يخرج فوراً عند تعطيل المهمة من اللوحة أو سحب الصلاحية أو إيقاف البوت أو انقطاع الاتصال.
        """
        if not self.conn or not getattr(self.conn, "is_connected", False):
            raise ConnectionCircuitBreakerError("انقطع الاتصال بالبوابة قبل دخول وضع القصر الحي")

        my_aid = self.get_my_alliance_id()
        if not my_aid:
            self.log("⚠️ [القصر] القلعة ليست منضمة لأي تحالف حالياً — بانتظار الانضمام أو إيقاف المهمة.")

        await self.subscribe_palace_map_once()

        wake_event = asyncio.Event()
        stop_event = getattr(bot, "_async_stop", None)
        bot_wake = getattr(bot, "_wake_event", None)

        def _on_socket_notify(parsed: Dict[str, Any], report: Dict[str, Any]) -> None:
            n_id = str(report.get("notify_id") or "").upper()
            if n_id in ("1", "NOTIFY_BACKPACK_UPDATE", "BACKPACK"):
                # السيرفر حدّث الحقيبة فعلياً -> تصفير الخصم المعلق المؤقت
                self._pending_item_spend.clear()
                self._exhausted_items_until.clear()
                return
            wake_event.set()

        self.conn.register_notify_listener(_WATCH_NOTIFY_IDS, _on_socket_notify)
        total_speedups = 0
        exit_reason = "disabled"
        last_cfg_check = time.monotonic()

        self.log(
            f"⚔️ [القصر] تم تفعيل وضع القتال الصافي بنجاح | مراقبة حية للقصر الملكي (599,599) "
            f"| سقف التسريعات={self.max_speedups_per_rally} | الذهب={'مسموح' if self.allow_gold else 'معطّل'}."
        )

        try:
            # تقييم أولي فوري عند الدخول (في حال وجود سباق جارٍ بالفعل لحظة الاتصال)
            total_speedups += await self.evaluate_and_race_once()

            while getattr(bot, "is_running", True):
                if getattr(bot, "_stop_event", None) is not None and bot._stop_event.is_set():
                    break
                if stop_event is not None and stop_event.is_set():
                    break

                if not self.conn or not getattr(self.conn, "is_connected", False):
                    if self.conn and getattr(self.conn, "is_other_device", False):
                        raise ConcurrentLoginError("تم رصد تسجيل دخول للقلعة من جهاز آخر أثناء مراقبة القصر")
                    raise ConnectionCircuitBreakerError("انقطع الاتصال بالبوابة أثناء مراقبة القصر الحية")

                # انتظار حدثي فائق الخفة (0% CPU) ينتهي فوراً عند أي حزمة 202/201/300 أو عند أمر إيقاف/تحديث إعدادات
                wait_tasks = [asyncio.create_task(wake_event.wait())]
                if stop_event is not None:
                    wait_tasks.append(asyncio.create_task(stop_event.wait()))
                if bot_wake is not None:
                    wait_tasks.append(asyncio.create_task(bot_wake.wait()))

                try:
                    _done, pending = await asyncio.wait(
                        wait_tasks,
                        timeout=5.0,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                finally:
                    for pt in wait_tasks:
                        if not pt.done():
                            pt.cancel()
                    await asyncio.gather(*wait_tasks, return_exceptions=True)

                if getattr(bot, "_stop_event", None) is not None and bot._stop_event.is_set():
                    break
                if stop_event is not None and stop_event.is_set():
                    break

                config_triggered = False
                if bot_wake is not None and bot_wake.is_set():
                    bot_wake.clear()
                    config_triggered = True

                now_mono = time.monotonic()
                if config_triggered or (now_mono - last_cfg_check) >= CONFIG_POLL_INTERVAL_SEC:
                    last_cfg_check = now_mono
                    if not check_still_enabled_fn():
                        self.log("🛑 [القصر] تم تعطيل مهمة القصر أو تغيرت الصلاحية — الخروج الآمن من وضع القتال الصافي.")
                        exit_reason = "disabled"
                        break
                    # تحديث الخيارات الحية (allow_gold / max_speedups_per_rally) فور تعديلها من اللوحة
                    self.config = bot.config
                    self.palace_cfg = self._extract_palace_config()

                if wake_event.is_set():
                    wake_event.clear()

                # فحص لحظي (0-Network) هل انتهى حدث القصر عبر إشعار NOTIFY_KW_UPDATE (300)
                readiness, next_wake_ts, _ready_reason = self.evaluate_palace_war_readiness()
                if readiness == "normal":
                    if next_wake_ts is not None:
                        bot._palace_next_wake_ts = next_wake_ts
                    self.log(
                        "🏁 [القصر] انتهى حدث القصر الملكي (فترة السلام) — الخروج التلقائي من وضع القتال "
                        "والعودة للمهام الدورية العادية (مع بقاء المهمة جاهزة للحدث القادم)."
                    )
                    exit_reason = "war_ended"
                    break

                total_speedups += await self.evaluate_and_race_once()
        finally:
            if self.conn is not None and hasattr(self.conn, "unregister_notify_listener"):
                self.conn.unregister_notify_listener(_on_socket_notify)

        return TaskResult.ok(
            f"انتهت جلسة مراقبة القصر الحية (إجمالي التسريعات المنفذة: {total_speedups})",
            data={"total_speedups": total_speedups, "exit_reason": exit_reason},
        )
