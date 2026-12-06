"""签发检测结论领域服务：签发、重签与更正都走领域校验。"""
from __future__ import annotations

from typing import Any

from app.services import custody, issuance
from app.services.base import BaseModuleService
from app.store import store


class DetectConclusionService(BaseModuleService):
    MODULE = "detect_conclusion"
    ENTITY = "检测结论"
    OPERATION_TERM = "签发结论"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "结论编号", "样品编号", "检测项目", "委托编号", "关联地块", "分析方法", "方法版本",
        "判定结论", "限值比较", "检出值", "标准限值", "签发人", "签发日期", "备注说明",
    ]
    REQUIRED_FIELDS = ["样品编号", "检测项目", "分析方法"]
    STATUS_ORDER = ["待签发", "已签发", "已被替代", "已更正"]
    ACTION_RULES = {"签发结论": "已签发", "重新签发": "已签发", "生成更正": "已更正"}
    NEGATIVE_ACTIONS: list[str] = []

    def list_entries(self, *, filters=None, keyword=None, status=None, page=1, size=20):
        rows, total = super().list_entries(
            filters=filters, keyword=keyword, status=status, page=1, size=1_000_000)
        return rows[(page - 1) * size:(page - 1) * size + size], total

    def describe_create_issues(self, issues: list[str]) -> str:
        return "；".join(issues)

    def create_entry(self, values: dict[str, Any]):
        with store.edit_many(self.MODULE, "detect_conclusion", "detect_result", "recheck_case", "retained_sample"):
            entry, message = issuance.issue(values)
            if entry is None:
                return None, [message]
            return entry, []

    def run_action(self, entry_id: int, action: str):
        with store.edit_many(self.MODULE, "detect_conclusion", "detect_result", "recheck_case", "retained_sample"):
            return self._run_action(entry_id, action)

    def _run_action(self, entry_id: int, action: str):
        entry = custody._find("detect_conclusion", entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在"
        if action == "签发结论":
            if entry.get("status") != "待签发":
                return None, f"结论 {entry.get('结论编号')} 当前为 {entry.get('status')}，不能再次签发"
            prepared, failures = issuance.validate(entry, entry_id=entry_id)
            if failures:
                return None, "；".join(failures)
            assert prepared is not None
            entry.update(prepared)
            entry["status"] = "已签发"
            entry["有效"] = True
            return entry, f"已签发检测结论 {entry.get('结论编号')}"
        if action == "重新签发":
            values = self._values_from_entry(entry)
            result, message = issuance.reissue(values)
            return result, message
        if action == "生成更正":
            if not entry.get("更正说明"):
                return None, "生成更正需要填写更正说明"
            prepared, failures = issuance.validate(self._values_from_entry(entry), entry_id=entry_id)
            if failures:
                return None, "；".join(failures)
            entry["更正回查"] = {
                "原报告id": entry.get("报告id"),
                "原结论编号": entry.get("结论编号"),
                "原方法版本": entry.get("方法版本"),
                "原检出值": entry.get("检出值"),
                "更正字段": entry.get("更正字段"),
                "更正说明": entry.get("更正说明"),
                "更正日期": custody.today(),
            }
            entry["status"] = "已更正"
            return entry, f"已为结论 {entry.get('结论编号')} 生成可回查的更正说明"
        return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

    @staticmethod
    def _values_from_entry(entry: dict[str, Any]) -> dict[str, Any]:
        """把结论记录还原成签发入参；重签沿用原来的方法、报告与冻结读数。"""
        values = {
            "样品编号": entry.get("样品编号"),
            "检测项目": entry.get("检测项目"),
            "委托编号": entry.get("委托编号"),
            "报告id": entry.get("报告id"),
            "分析方法": entry.get("分析方法"),
            "检出值": entry.get("检出值"),
            "检出值单位": entry.get("检出值单位"),
            "标准限值": entry.get("标准限值"),
            "标准限值单位": entry.get("标准限值单位"),
            "更正说明": entry.get("更正说明"),
            "更正字段": entry.get("更正字段"),
            "备注说明": entry.get("备注说明"),
            "允许重签": True,
        }
        # 重签沿用原报告的冻结读数；若记录号不一致，直接使用报告原值由校验兜底。
        report_id = entry.get("报告id")
        for row in custody._rows("detect_result"):
            if row.get("id") == report_id and str(row.get("样品编号")) == str(entry.get("样品编号")):
                # 报告原始读数优先，只有报告缺失字段时才用结论里的冻结值
                values["检出值"] = row.get("检出值") if str(row.get("检出值") or "").strip() else values["检出值"]
                values["标准限值"] = row.get("标准限值") if str(row.get("标准限值") or "").strip() else values["标准限值"]
        return values
