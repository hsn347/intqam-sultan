# -*- coding: utf-8 -*-
"""
core/palace_coordinator.py — منسّق التسريع المشترك لحشود القصر الملكي (PalaceRallyCoordinator)
══════════════════════════════════════════════════════════════════════════════════════════════
يمنع تصادم وتكرار استهلاك تسريعات المسيرة عند مشاركة أكثر من قلعة تعمل داخل نفس عملية
محرك البوتات (sultan-engine) في نفس حشد التحالف المتجه إلى القصر الملكي (599, 599):
  - قفل asyncio.Lock مستقل لكل (kingdom_id, main_rally_id) — بزمن استجابة 0ms داخل RAM.
  - حفظ آخر طابع تسريع وآخر وقت وصول متوقع للحشد؛ إذا كانت قلعة زميلة قد سرّعت الحشد
    للتو بما يكفي للتقدم على العدو، تتوقف القلاع الأخرى فوراً دون هدر.
  - إذا نفدت تسريعات القلعة الأولى أو بلغت سقفها (max_speedups_per_rally)، تحرّر القفل
    لتتولى القلعة المشاركة التالية إكمال السباق بسلاسة تامة.
  - تنظيف تلقائي (TTL = 600 ثانية) لكل سجل حشد منتهٍ لضمان عدم نمو الذاكرة أبداً.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple

_RALLY_STATE_TTL_SEC = 600.0


@dataclass
class RallyCoordinationState:
    """حالة التنسيق اللحظية لحشد واحد داخل المحرك."""
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    last_touch_ts: float = field(default_factory=time.monotonic)
    last_speedup_ts: float = 0.0
    last_speedup_by: str = ""
    expected_end_time: Optional[float] = None
    total_speedups: int = 0


class PalaceRallyCoordinator:
    """منسّق مركزي داخل العملية لمنع التزاحم والازدواجية بين القلاع المشاركة في نفس الحشد."""

    def __init__(self) -> None:
        self._rallies: Dict[Tuple[int, str], RallyCoordinationState] = {}

    def _prune_stale(self, now_mono: float) -> None:
        stale_keys = [
            key
            for key, st in self._rallies.items()
            if (now_mono - st.last_touch_ts) > _RALLY_STATE_TTL_SEC and not st.lock.locked()
        ]
        for key in stale_keys:
            self._rallies.pop(key, None)

    def get_state(self, kingdom_id: int, main_rally_id: str) -> RallyCoordinationState:
        """جلب (أو إنشاء) كائن التنسيق والقفل لحشد معيّن مع تنظيف تلقائي للسجلات القديمة."""
        now_mono = time.monotonic()
        if len(self._rallies) > 32:
            self._prune_stale(now_mono)
        key = (int(kingdom_id or 0), str(main_rally_id))
        state = self._rallies.get(key)
        if state is None:
            state = RallyCoordinationState(last_touch_ts=now_mono)
            self._rallies[key] = state
        else:
            state.last_touch_ts = now_mono
        return state

    def record_speedup(
        self,
        kingdom_id: int,
        main_rally_id: str,
        castle_uid: str,
        predicted_end_time: Optional[float] = None,
    ) -> None:
        """تسجيل نجاح تسريعة للحشد لتراها بقية القلاع المشاركة فور دخولها القفل."""
        st = self.get_state(kingdom_id, main_rally_id)
        st.last_speedup_ts = time.monotonic()
        st.last_speedup_by = str(castle_uid or "")
        st.total_speedups += 1
        if predicted_end_time is not None and predicted_end_time > 0:
            if st.expected_end_time is None or predicted_end_time < st.expected_end_time:
                st.expected_end_time = float(predicted_end_time)

    def clear_rally(self, kingdom_id: int, main_rally_id: str) -> None:
        """مسح سجل الحشد عند انتهائه أو اختفائه."""
        key = (int(kingdom_id or 0), str(main_rally_id))
        st = self._rallies.get(key)
        if st is not None and not st.lock.locked():
            self._rallies.pop(key, None)

    def reset_all(self) -> None:
        """تفريغ كافة السجلات (للاختبارات المعزولة فقط)."""
        self._rallies.clear()


# مثيل مشترك واحد لكل عملية محرك (sultan-engine)
_GLOBAL_COORDINATOR = PalaceRallyCoordinator()


def get_palace_coordinator() -> PalaceRallyCoordinator:
    return _GLOBAL_COORDINATOR
