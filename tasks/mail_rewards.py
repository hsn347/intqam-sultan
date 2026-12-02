# -*- coding: utf-8 -*-
"""
tasks/mail_rewards.py — مهمة جمع جوائز وتمييز أقسام البريد (MailRewardsTask)
═════════════════════════════════════════════════════════════════════════════
تفحص جميع أقسام البريد الثمانية الرسمية من الذاكرة الحية (`mailCtrl`) فقط
بزمن `0ms` و`0-Network`، وترسل أوامر «استلام الكل وتمييز كمقروءة» الرسمية
(`CMD 1015/25` للأقسام المفردة و`CMD 1015/27` لمجموعة التقارير) حصراً للأقسام
التي ثبت وجود جائزة غير مستلمة فيها (`extra` غير فارغ و`isGetExtra != 1`)
أو رسائل غير مقروءة (`newNum > 0`) لتصفير النقطة الحمراء `99+`.

الالتزام الكامل بالدستور الرسمي:
  - المادة (1): صفر استعلامات شبكية داخل المهمة (التهيئة مرة واحدة عند الدخول).
  - المادة (2): الذاكرة الحية للقراءة فقط؛ التحديث حصراً عبر `LiveMemoryEngine`.
  - المادة (5): مطابقة حرفية لـ `mailCtrl.lua` و`mailFunctions.lua` و`mail.lua`.
  - المادة (6): صفر طلبات مرفوضة؛ تخطٍ فوري لأي قسم خالٍ من الجوائز والرسائل غير المقروءة.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from tasks.base_task import BaseTask, ConnectionCircuitBreakerError, TaskResult

# ── أكواد وحدة البريد الرسمية (cmdDef.lua / mailCtrl.lua) ──
CMD_MAIL_MODULE = "1015"
REQ_VIEW_MAIL_AND_GET_EXTRA = "25"  # استلام الكل وتمييز كمقروءة لقسم مفرد
REQ_VIEW_MAIL_SET_LIST = "27"       # استلام الكل وتمييز كمقروءة لمجموعة تقارير
MAIL_PROTOCOL_VERSION = "1"

# الأقسام المفردة السبعة في getStaticTabList() (النظام والرسمي أولاً لاحتوائهما أغلب الجوائز)
SINGLE_MAIL_SECTIONS: Tuple[Tuple[int, str], ...] = (
    (17, "النظام"),
    (20, "الرسمي"),
    (2,  "التحالف"),
    (18, "المعارك"),
    (19, "المحادثات الجماعية"),
    (11, "التجسس"),
    (16, "المحفوظات"),
)

# مجموعة التقارير السبعة في gMailSetTypeFunc.getReportSetTypeList()
REPORT_MAIL_SET_TYPES: Tuple[int, ...] = (7, 8, 9, 10, 12, 13, 14)


class MailRewardsTask(BaseTask):
    """مهمة خلفية إلزامية لفحص وجمع جوائز جميع أقسام البريد عند توفرها فقط."""

    name = "mail_rewards"

    @property
    def is_active(self) -> bool:
        """مهمة خلفية إلزامية تعمل تلقائياً لجميع القلاع (مثل port و daily_quest)."""
        return True

    # ══════════════════════════════════════════════════════════════════
    # دوال قراءة الذاكرة الحية الخاصة بالبريد (0ms / Read-Only — المادة 3)
    # ══════════════════════════════════════════════════════════════════

    def _get_mail_ctrl(self) -> Optional[Dict[str, Any]]:
        """قراءة متحكم البريد `mailCtrl` بأمان من الذاكرة الحية دون أي طلب شبكي."""
        ctrl = self.get_ctrl("mailCtrl")
        if not isinstance(ctrl, dict) or not ctrl.get("initialized"):
            return None
        if not isinstance(ctrl.get("mails"), dict):
            return None
        return ctrl

    @staticmethod
    def _is_mail_unclaimed_reward(mail: Any) -> bool:
        """
        مطابقة حرفية لـ mail:hasExtra() و mail:isGetExtra() في mail.lua:39-48:
        تكون الرسالة حاملة لجائزة غير مستلمة فقط إذا كان `extra` غير فارغ و`isGetExtra != 1`.
        """
        if not isinstance(mail, dict):
            return False
        extra = mail.get("extra")
        has_extra = isinstance(extra, (list, dict)) and len(extra) > 0
        if not has_extra:
            return False
        raw_claimed = mail.get("isGetExtra", 0)
        if isinstance(raw_claimed, bool):
            return not raw_claimed
        try:
            return int(raw_claimed or 0) != 1
        except (ValueError, TypeError):
            return str(raw_claimed).strip() not in ("1", "true", "True")

    @staticmethod
    def _get_section_unread_count(mail_ctrl: Dict[str, Any], set_type: int) -> int:
        """قراءة عدد الرسائل غير المقروءة (`newNum`) لقسم محدد من `mailCtrl.numInfo` بزمن 0ms."""
        num_info = mail_ctrl.get("numInfo")
        if not isinstance(num_info, dict):
            return 0
        st_map = num_info.get(str(set_type))
        if not isinstance(st_map, dict):
            return 0
        key_entry = st_map.get("key")
        if isinstance(key_entry, dict):
            try:
                return max(0, int(key_entry.get("newNum", 0) or 0))
            except (ValueError, TypeError):
                return 0
        total = 0
        for sub in st_map.values():
            if isinstance(sub, dict):
                try:
                    total += max(0, int(sub.get("newNum", 0) or 0))
                except (ValueError, TypeError):
                    continue
        return total

    @classmethod
    def _find_actionable_sections(
        cls,
        mail_ctrl: Dict[str, Any],
    ) -> Tuple[List[Tuple[int, str, int, int]], List[int], int, int]:
        """
        فحص الذاكرة الحية (`mailCtrl.mails` و`mailCtrl.numInfo`) بزمن 0ms وتحديد الأقسام
        التي تحتوي جوائز غير مستلمة أو رسائل غير مقروءة فقط.
        يعيد: (single_targets[(st, label, unclaimed_cnt, unread_cnt)], report_set_types, total_unclaimed, total_unread)
        """
        unclaimed_by_set: Dict[int, int] = {}
        unread_mails_by_set: Dict[int, int] = {}
        mails_map = mail_ctrl.get("mails")
        if isinstance(mails_map, dict):
            for entry in mails_map.values():
                if not isinstance(entry, dict):
                    continue
                try:
                    st = int(entry.get("mailSetType", 0) or 0)
                except (ValueError, TypeError):
                    st = 0
                if st <= 0:
                    continue
                if cls._is_mail_unclaimed_reward(entry):
                    unclaimed_by_set[st] = unclaimed_by_set.get(st, 0) + 1
                try:
                    if int(entry.get("isView", 0) or 0) == 0:
                        unread_mails_by_set[st] = unread_mails_by_set.get(st, 0) + 1
                except (ValueError, TypeError):
                    pass

        single_targets: List[Tuple[int, str, int, int]] = []
        total_unclaimed = 0
        total_unread = 0
        for st, label_ar in SINGLE_MAIL_SECTIONS:
            unclaimed_cnt = unclaimed_by_set.get(st, 0)
            unread_cnt = max(cls._get_section_unread_count(mail_ctrl, st), unread_mails_by_set.get(st, 0))
            if unclaimed_cnt > 0 or unread_cnt > 0:
                single_targets.append((st, label_ar, unclaimed_cnt, unread_cnt))
                total_unclaimed += unclaimed_cnt
                total_unread += unread_cnt

        report_set_types: List[int] = []
        for st in REPORT_MAIL_SET_TYPES:
            unclaimed_cnt = unclaimed_by_set.get(st, 0)
            unread_cnt = max(cls._get_section_unread_count(mail_ctrl, st), unread_mails_by_set.get(st, 0))
            if unclaimed_cnt > 0 or unread_cnt > 0:
                report_set_types.append(st)
                total_unclaimed += unclaimed_cnt
                total_unread += unread_cnt

        return single_targets, report_set_types, total_unclaimed, total_unread

    @staticmethod
    def _is_success_response(resp: Any) -> Tuple[bool, str]:
        if not isinstance(resp, dict):
            return False, "NoResponse"
        err_raw = resp.get("err")
        if err_raw is None and isinstance(resp.get("data"), dict):
            err_raw = resp["data"].get("err")
        err_str = str(err_raw).strip() if err_raw is not None else "-1"
        return err_str in ("0", "Err_None"), err_str

    # ══════════════════════════════════════════════════════════════════
    # البوابة القبلية والتنفيذ (Pre-flight & Execution)
    # ══════════════════════════════════════════════════════════════════

    async def can_run(self) -> Tuple[bool, str]:
        if not self.conn or not getattr(self.conn, "is_connected", False):
            return False, "قاطع الاتصال: لا يوجد اتصال نشط بالبوابة"

        if not self.init_data:
            return False, "بيانات الذاكرة الحية غير متوفرة"

        mail_ctrl = self._get_mail_ctrl()
        if mail_ctrl is None:
            return False, "بيانات البريد غير مهيأة في الذاكرة الحية (تخطٍ آمن)"

        single_targets, report_set_types, _, _ = self._find_actionable_sections(mail_ctrl)
        if not single_targets and not report_set_types:
            return False, "لا توجد جوائز غير مستلمة أو رسائل غير مقروءة في أقسام البريد"

        return True, ""

    async def run(self) -> TaskResult:
        mail_ctrl = self._get_mail_ctrl()
        if mail_ctrl is None:
            return TaskResult.skip("بيانات البريد غير مهيأة في الذاكرة الحية")

        single_targets, report_set_types, total_unclaimed, total_unread = (
            self._find_actionable_sections(mail_ctrl)
        )
        if not single_targets and not report_set_types:
            return TaskResult.skip("لا توجد جوائز غير مستلمة أو رسائل غير مقروءة في أقسام البريد")

        self.log(
            f"📬 تم رصد بريد جاهز للاستلام/القراءة "
            f"(جوائز: {total_unclaimed} | غير مقروء: {total_unread} | "
            f"أقسام مفردة: {[s[0] for s in single_targets]} | تقارير: {report_set_types})."
        )

        claimed_sections: List[str] = []
        failed_sections: List[str] = []
        claimed_items_count = 0

        try:
            # 1. استلام وتمييز الأقسام المفردة المستحقة عبر CMD 1015 / SUBCMD 25
            for set_type, label_ar, unclaimed_cnt, unread_cnt in single_targets:
                if not self.conn or not getattr(self.conn, "is_connected", False):
                    raise ConnectionCircuitBreakerError("انقطع الاتصال أثناء جمع جوائز البريد")

                payload = {
                    "version": MAIL_PROTOCOL_VERSION,
                    "midArray": [],
                    "keys": ["key"],
                    "setType": set_type,
                }
                resp = await self.safe_query(
                    CMD_MAIL_MODULE,
                    REQ_VIEW_MAIL_AND_GET_EXTRA,
                    payload,
                    min_delay=0.6,
                    max_delay=1.2,
                    action=f"استلام وتمييز بريد {label_ar}",
                )
                ok, err_str = self._is_success_response(resp)
                if ok:
                    extras = (resp.get("data") or {}).get("allExtra") if isinstance(resp, dict) else None
                    if isinstance(extras, list):
                        claimed_items_count += len(extras)
                    detail = f"{unclaimed_cnt} جائزة" if unclaimed_cnt > 0 else f"{unread_cnt} غير مقروء"
                    claimed_sections.append(f"{label_ar} ({detail})")
                    self.log(f"✅ تم استلام وتمييز قسم {label_ar} (setType={set_type} | {detail}).")
                else:
                    failed_sections.append(f"{label_ar}:{err_str}")
                    self.log(
                        f"⚠️ تعذر استلام/تمييز قسم {label_ar} "
                        f"(setType={set_type} | err={err_str})."
                    )

            # 2. استلام وتمييز أقسام التقارير المستحقة إن وُجدت عبر CMD 1015 / SUBCMD 27
            if report_set_types:
                if not self.conn or not getattr(self.conn, "is_connected", False):
                    raise ConnectionCircuitBreakerError("انقطع الاتصال أثناء جمع جوائز تقارير البريد")

                payload = {
                    "version": MAIL_PROTOCOL_VERSION,
                    "key": "key",
                    "setTypes": list(report_set_types),
                }
                resp = await self.safe_query(
                    CMD_MAIL_MODULE,
                    REQ_VIEW_MAIL_SET_LIST,
                    payload,
                    min_delay=0.6,
                    max_delay=1.2,
                    action="استلام وتمييز تقارير البريد",
                )
                ok, err_str = self._is_success_response(resp)
                if ok:
                    extras = (resp.get("data") or {}).get("allExtra") if isinstance(resp, dict) else None
                    if isinstance(extras, list):
                        claimed_items_count += len(extras)
                    claimed_sections.append(f"التقارير ({report_set_types})")
                    self.log(f"✅ تم استلام وتمييز تقارير البريد (setTypes={report_set_types}).")
                else:
                    failed_sections.append(f"التقارير:{err_str}")
                    self.log(
                        f"⚠️ تعذر استلام/تمييز تقارير البريد "
                        f"(setTypes={report_set_types} | err={err_str})."
                    )
        except ConnectionCircuitBreakerError:
            raise
        except Exception as exc:
            if "ConcurrentLogin" in type(exc).__name__ or "ConnectionCircuitBreaker" in type(exc).__name__:
                raise
            self.log(f"❌ خطأ غير متوقع أثناء جمع جوائز البريد: {exc}")
            return TaskResult.fail(f"خطأ غير متوقع أثناء جمع جوائز البريد: {exc}")

        result_data = {
            "claimed_sections": claimed_sections,
            "failed_sections": failed_sections,
            "detected_reward_mails": total_unclaimed,
            "detected_unread_mails": total_unread,
            "claimed_items_count": claimed_items_count,
        }

        if claimed_sections:
            summary = f"تم استلام وتمييز البريد ({', '.join(claimed_sections)})"
            return TaskResult.ok(summary, data=result_data)

        return TaskResult(
            success=False,
            skipped=False,
            message=f"تعذر استلام/تمييز البريد ({', '.join(failed_sections)})",
            data=result_data,
        )
