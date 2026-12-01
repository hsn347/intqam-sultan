# -*- coding: utf-8 -*-
"""
core/castle_skin.py — تحديد مظهر القلعة الداخلي من الذاكرة الحية فقط (0-Network Check).

يطابق منطق اللعبة في dressCtrl + castleskin.lua + effectMainCityView.lua:
  1. يقرأ المظهر المُفعّل من conn.init_data['dressCtrl']['setting'] (gDressType.CASTLE = "1").
  2. يتحقق من عدم انتهاء صلاحية المظهر المؤقت عبر dressCtrl['list'][id]['stopTime'].
  3. يحوّل dressID إلى رقم المظهر Type، ويرقّي الافتراضي (1) إلى (3) عند وجود مبنى المعجزة/البرستيج.
  4. إذا كانت صورة المظهر غير متوفرة في الأصول المستخرجة الثابتة، يعود احتياطياً إلى 3 أو 1.
"""

from __future__ import annotations

import time
from typing import Any, Dict, FrozenSet, Optional

# أرقام المظاهر المستخرجة والمتوفرة فعلياً داخل dashboard/public/images/castles/inner/
AVAILABLE_SKIN_IMAGES: FrozenSet[int] = frozenset({
    0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19,
    20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37,
    38, 39, 40, 41, 42, 43, 44, 46, 47, 48, 50, 51, 52, 53, 54, 55, 56, 57,
    58, 59, 60, 61, 62, 63, 64, 65, 66, 68, 69, 70, 72, 73, 74, 75, 76, 79,
})

# خريطة كاملة لمظاهر القلعة (dType == 1) من dress_config.lua و castleskin.lua -> Type
CASTLE_DRESS_TYPE_MAP: Dict[int, int] = {
    9002100: 1, 9002110: 2, 9002111: 2, 9002112: 2, 9002113: 2, 9002114: 2, 9002115: 2, 9002116: 2, 9002117: 2, 9002118: 4, 9002119: 24, 9002120: 24,
    9002121: 24, 9002122: 24, 9002123: 24, 9002124: 24, 9002125: 24, 9002126: 24, 9002127: 23, 9002128: 23, 9002129: 23, 9002130: 23, 9002131: 23, 9002132: 23,
    9002133: 23, 9002134: 23, 9002135: 4, 9002141: 16, 9002142: 16, 9002143: 16, 9002144: 16, 9002145: 16, 9002146: 21, 9002147: 21, 9002148: 21, 9002149: 21,
    9002150: 21, 9002151: 34, 9002152: 34, 9002153: 34, 9002154: 34, 9002155: 34, 9002156: 18, 9002157: 18, 9002158: 18, 9002159: 18, 9002160: 18, 9002161: 15,
    9002162: 15, 9002163: 15, 9002164: 15, 9002165: 15, 9002166: 7, 9002167: 7, 9002168: 7, 9002169: 7, 9002170: 7, 9002171: 7, 9002172: 2, 9002173: 11,
    9002174: 11, 9002175: 11, 9002176: 11, 9002177: 11, 9002178: 13, 9002179: 13, 9002180: 13, 9002181: 13, 9002182: 13, 9002183: 22, 9002184: 22, 9002185: 22,
    9002186: 22, 9002187: 12, 9002188: 12, 9002189: 12, 9002190: 12, 9002191: 14, 9002192: 14, 9002193: 14, 9002194: 14, 9002195: 5, 9002196: 5, 9002197: 5,
    9002198: 5, 9002199: 5, 9002582: 49, 9002801: 12, 9002802: 9, 9002803: 9, 9002804: 9, 9002805: 9, 9002806: 9, 9002807: 19, 9002808: 19, 9002809: 19,
    9002810: 19, 9002811: 19, 9002812: 30, 9002813: 33, 9002814: 33, 9002815: 33, 9002816: 33, 9002817: 33, 9002818: 8, 9002819: 8, 9002820: 8, 9002821: 8,
    9002822: 8, 9002823: 17, 9002824: 17, 9002825: 17, 9002826: 17, 9002827: 17, 9002828: 29, 9002829: 6, 9002830: 6, 9002831: 6, 9002832: 6, 9002833: 6,
    9002834: 27, 9002835: 27, 9002836: 27, 9002837: 27, 9002838: 10, 9002839: 10, 9002840: 10, 9002841: 10, 9002842: 28, 9002843: 28, 9002844: 28, 9002845: 28,
    9002846: 28, 9002847: 20, 9002848: 20, 9002849: 20, 9002850: 20, 9002851: 22, 9002852: 32, 9002853: 32, 9002854: 32, 9002855: 32, 9002856: 32, 9002857: 20,
    9002861: 37, 9002862: 37, 9002863: 27, 9002864: 2, 9002865: 38, 9002866: 38, 9002867: 38, 9002868: 38, 9002869: 38, 9002870: 39, 9002872: 40, 9002873: 40,
    9002874: 40, 9002875: 40, 9002876: 40, 9002877: 41, 9002878: 41, 9002879: 41, 9002880: 41, 9002881: 41, 9002882: 42, 9002883: 42, 9002884: 42, 9002885: 42,
    9002886: 42, 9002887: 43, 9002888: 43, 9002889: 43, 9002890: 43, 9002891: 43, 9002892: 44, 9002893: 44, 9002895: 44, 9002896: 45, 9002897: 45, 9002898: 45,
    9002899: 46, 9002900: 47, 9002901: 47, 9002902: 47, 9002903: 47, 9002904: 47, 9002905: 48, 9002906: 48, 9002907: 48, 9002908: 48, 9002909: 48, 9002910: 50,
    9002911: 50, 9002912: 50, 9002913: 50, 9002914: 50, 9002915: 51, 9002916: 51, 9002917: 51, 9002918: 51, 9002919: 51, 9002920: 52, 9002921: 52, 9002922: 52,
    9002923: 52, 9002924: 52, 9002929: 53, 9002930: 53, 9002931: 53, 9002932: 53, 9002933: 53, 9002934: 45, 9002935: 54, 9002936: 54, 9002937: 54, 9002938: 54,
    9002939: 54, 9003000: 55, 9003001: 55, 9003002: 55, 9003003: 55, 9003004: 55, 9003012: 56, 9003013: 56, 9003014: 56, 9003015: 56, 9003016: 56, 9003017: 59,
    9003018: 57, 9003019: 57, 9003020: 57, 9003021: 57, 9003022: 57, 9003023: 58, 9003024: 58, 9003025: 58, 9003026: 58, 9003027: 58, 9003028: 60, 9003029: 60,
    9003030: 60, 9003031: 60, 9003032: 60, 9003033: 61, 9003034: 61, 9003035: 61, 9003036: 61, 9003037: 61, 9003038: 63, 9003039: 63, 9003040: 63, 9003041: 63,
    9003042: 63, 9003043: 62, 9003044: 62, 9003045: 62, 9003046: 62, 9003047: 62, 9003048: 64, 9003049: 64, 9003050: 64, 9003051: 64, 9003052: 64, 9003053: 65,
    9003054: 65, 9003055: 65, 9003056: 65, 9003057: 65, 9003058: 66, 9003059: 66, 9003060: 66, 9003061: 66, 9003062: 66, 9003063: 67, 9003064: 67, 9003065: 67,
    9003066: 67, 9003067: 67, 9003068: 68, 9003069: 68, 9003070: 68, 9003071: 68, 9003072: 68, 9003073: 69, 9003074: 69, 9003075: 69, 9003076: 69, 9003077: 69,
    9003078: 70, 9003079: 70, 9003080: 70, 9003081: 70, 9003082: 70, 9003083: 71, 9003084: 71, 9003085: 71, 9003086: 71, 9003087: 71, 9003088: 72, 9003089: 72,
    9003090: 72, 9003091: 72, 9003092: 72, 9003093: 73, 9003094: 73, 9003095: 73, 9003096: 73, 9003097: 73, 9003098: 74, 9003099: 74, 9003100: 74, 9003101: 74,
    9003102: 74, 9003109: 75, 9003110: 75, 9003111: 75, 9003112: 75, 9003113: 75, 9003114: 77, 9003115: 77, 9003116: 77, 9003117: 77, 9003118: 77, 9003119: 78,
    9003120: 78, 9003121: 78, 9003122: 78, 9003123: 78, 9003124: 79, 9003125: 79, 9003126: 79, 9003127: 79, 9003128: 79, 9003129: 80, 9003130: 80, 9003131: 80,
    9003132: 80, 9003133: 80, 9003134: 81, 9003135: 81, 9003136: 81, 9003137: 81, 9003138: 81, 9003139: 82, 9003140: 82, 9003141: 82, 9003142: 82, 9003143: 82,
}

KING_CASTLE_DRESS_ID = 9002582
MIRACLE_BID = 301


def _has_miracle_building(init_data: Dict[str, Any]) -> bool:
    """التحقق من بناء المعجزة (bid 301) ضمن مدينة اللاعب بالذاكرة الحية."""
    city = init_data.get("cityCtrl")
    if not isinstance(city, dict):
        return False
    blist = city.get("blist")
    if not isinstance(blist, list):
        return False
    for b in blist:
        if not isinstance(b, dict):
            continue
        binfo = b.get("binfo") if isinstance(b.get("binfo"), dict) else b
        if str(binfo.get("bid", "")) == str(MIRACLE_BID):
            return True
    return False


def _pick_equipped_castle_dress_id(dress_ctrl: Any) -> Optional[int]:
    """استخراج dressID النشط لمظهر القلعة من dressCtrl['setting'] مع التحقق من الصلاحية."""
    if not isinstance(dress_ctrl, dict):
        return None
    setting = dress_ctrl.get("setting")
    dlist = dress_ctrl.get("list") if isinstance(dress_ctrl.get("list"), dict) else {}
    now_ts = int(time.time())

    candidates = []
    if isinstance(setting, dict):
        # gDressType.CASTLE == "1"
        for k in ("1", 1):
            if setting.get(k) is not None:
                candidates.append(setting.get(k))
        for v in setting.values():
            candidates.append(v)
    elif isinstance(setting, list):
        candidates.extend(setting)

    for raw_did in candidates:
        try:
            did = int(raw_did)
        except (TypeError, ValueError):
            continue
        if did not in CASTLE_DRESS_TYPE_MAP:
            continue
        entry = dlist.get(str(did)) or dlist.get(did)
        if isinstance(entry, dict):
            stop_t = int(entry.get("stopTime") or 0)
            if stop_t > 0 and stop_t < now_ts:
                continue
        return did
    return None


def _extract_castle_level(init_data: Dict[str, Any], fallback_level: int = 1) -> int:
    """قراءة مستوى القصر (bid == 101) من cityCtrl['blist'] بالذاكرة الحية."""
    city = init_data.get("cityCtrl")
    if not isinstance(city, dict):
        return int(fallback_level or 1)
    c_lv = int(city.get("level", fallback_level or 1) or fallback_level or 1)
    blist = city.get("blist")
    if isinstance(blist, list):
        for b in blist:
            if not isinstance(b, dict):
                continue
            binfo = b.get("binfo") if isinstance(b.get("binfo"), dict) else b
            if str(binfo.get("bid", "")) == "101":
                try:
                    return int(binfo.get("lv", c_lv) or c_lv)
                except (TypeError, ValueError):
                    break
    return c_lv


def resolve_castle_skin_model(init_data: Any, castle_level: Optional[int] = None) -> Optional[int]:
    """
    حساب رقم المظهر الداخلي للقلعة (1..79) من الذاكرة الحية بدون أي طلبات شبكية.
    تُرجع None إذا لم تكتمل بيانات القلعة بعد (قلعة جديدة أو اتصال لم يكتمل).
    """
    if not isinstance(init_data, dict) or not init_data:
        return None
    if "cityCtrl" not in init_data and "dressCtrl" not in init_data:
        return None

    resolved_lv = int(castle_level) if castle_level is not None else _extract_castle_level(init_data, 1)
    has_miracle = _has_miracle_building(init_data) or resolved_lv >= 31
    default_model = 3 if has_miracle else 1

    did = _pick_equipped_castle_dress_id(init_data.get("dressCtrl"))
    if did is None or did == KING_CASTLE_DRESS_ID:
        return default_model

    model = CASTLE_DRESS_TYPE_MAP.get(did, 1)
    if model in (0, 1):
        return default_model
    if model in AVAILABLE_SKIN_IMAGES:
        return model
    return default_model
