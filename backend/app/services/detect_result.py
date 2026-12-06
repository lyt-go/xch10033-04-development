"""检测结果领域服务。

检测报告可以先把实际读数录入（报告的检出值和限值就在这里冻结），
再由「签发检测结论」按委托日期、分析方法和计量单位判定。检测报告本身
不写签发结论：签发后的判定只存在于结论台账，避免两份互相覆盖的依据。
"""
from __future__ import annotations

from typing import Any

from app.services import custody
from app.services.base import BaseModuleService
from app.services.units import MeasurementError, compare_measurements


class DetectResultService(BaseModuleService):
    MODULE = "detect_result"
    ENTITY = "检测报告"
    OPERATION_TERM = "开始检测"
    ACTION_HOLD = None
    LIST_FIELDS = ["样品编号", "检测项目", "分析方法", "检出值", "标准限值", "判定结论", "检测日期", "备注说明"]
    REQUIRED_FIELDS = ["样品编号", "检测项目", "分析方法"]
    STATUS_ORDER = ["待检测", "检测中", "已检出", "未检出", "需复检"]
    ACTION_RULES = {"开始检测": "检测中", "录入结果": "已检出", "判定结论": "未检出", "申请复检": "需复检"}
    NEGATIVE_ACTIONS: list[str] = []

    def _run_action(self, entry_id: int, action: str):
        entry = custody._find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action == "录入结果":
            # 报告读数先做单位核对并冻结，尚未签发时只给出报告层面的判定，
            # 签发结论要另外走「签发检测结论」。
            reading = str(entry.get("检出值") or "").strip()
            limit = str(entry.get("标准限值") or "").strip()
            if not reading:
                return None, f"报告 {entry_id} 缺少检出值，不能录入结果"
            try:
                comparison = compare_measurements(reading, limit)
            except MeasurementError as exc:
                return None, f"报告 {entry_id} 读数无法核对：{exc}"
            entry["报告判定"] = comparison.verdict
            entry["限值比较"] = comparison.limit_relation
            entry["归一检出值"] = comparison.reading_normalized
            entry["归一限值"] = comparison.limit_normalized
            entry["判定结论"] = comparison.verdict
            entry["status"] = "已检出"
            entry["pending"] = False
            entry["abnormal"] = comparison.exceed
            return entry, f"{self.ENTITY}已录入结果：{comparison.verdict}"
        if action in ("开始检测", "判定结论", "申请复检"):
            return super()._run_action(entry_id, action)
        return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        """登记报告时保留原始出入，报告本身的判定仍由签发环节确认。"""
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        reading = str(values.get("检出值") or "").strip()
        limit = str(values.get("标准限值") or "").strip()
        if reading and limit:
            try:
                compare_measurements(reading, limit)
            except MeasurementError as exc:
                return None, [f"检出值与限值无法核对：{exc}"]
        return super().create_entry(values)
