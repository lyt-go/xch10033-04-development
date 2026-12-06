"""风险分级领域服务：评级结果确认污染事项时，必须关联有效签发检测结论。"""
from __future__ import annotations

from typing import Any

from app.services import recheck
from app.services.base import BaseModuleService
from app.store import store

CONFIRM_ACTIONS = ("管控建议", "复核确认")


class RiskGradeService(BaseModuleService):
    MODULE = "risk_grade"
    ENTITY = "分级结果"
    OPERATION_TERM = "风险评估"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "关联地块", "污染物种类", "污染程度", "污染项目", "检测方法", "签发结论编号",
        "风险等级", "管控建议", "评级人", "评级日期", "备注说明",
    ]
    REQUIRED_FIELDS = ["关联地块", "污染物种类", "污染程度"]
    STATUS_ORDER = ["待评级", "已评级", "低风险", "中风险", "高风险"]
    ACTION_RULES = {"风险评估": "已评级", "等级划分": "低风险", "管控建议": "中风险", "复核确认": "高风险"}
    NEGATIVE_ACTIONS: list[str] = []

    def run_action(self, entry_id: int, action: str):
        with store.edit_many(self.MODULE, "risk_grade", "recheck_case", "detect_conclusion"):
            return self._run_action(entry_id, action)

    def _run_action(self, entry_id: int, action: str):
        entry = self.find_entry(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        # 确认污染事项必须引用签发检测结论上的项目和对应方法，复评员才能
        # 顺着结论回查原始报告确认污染证据。
        if action in CONFIRM_ACTIONS:
            plot_no = str(entry.get("关联地块") or "").strip()
            project = str(entry.get("污染项目") or "").strip()
            method_key = str(entry.get("检测方法") or "").strip()
            if not plot_no:
                return None, "风险分级缺少关联地块，不能确认污染事项"
            if not project:
                return None, "确认污染事项需要选择具体的污染项目"
            ok, message = recheck.link_check(plot_no, project, method_key)
            if not ok:
                return None, message
            conclusion = recheck.validate_conclusion_link(plot_no, project, method_key)
            if conclusion is None:
                return None, f"地块 {plot_no} 项目「{project}」没有可引用的有效签发结论"
            entry["签发结论编号"] = conclusion.get("结论编号")
            entry["检测方法"] = conclusion.get("分析方法")
            entry["判定依据"] = conclusion.get("判定依据")
            entry["原始报告id"] = conclusion.get("报告id")
            review, review_message = self._ensure_review(entry, project, method_key)
            if review is None:
                return None, review_message
            entry["复评号"] = review.get("复评号")
        return super()._run_action(entry_id, action)

    def find_entry(self, entry_id: int) -> dict[str, Any] | None:
        return store.find(self.MODULE, entry_id)

    def _ensure_review(self, entry: dict[str, Any], project: str, method_key: str):
        plot_no = str(entry.get("关联地块") or "").strip()
        return recheck.ensure_case(
            plot_no, project, method_key,
            note=f"风险分级 {entry.get('id')} 确认污染事项后领取的复评申请",
        )
