"""复评核销领域服务：原复评号可实际核销为已结案或待补验，待补验的号可领保存样。"""
from __future__ import annotations

from typing import Any

from app.services import custody, recheck
from app.services.base import BaseModuleService
from app.store import store


class RecheckCaseService(BaseModuleService):
    MODULE = "recheck_case"
    ENTITY = "复评申请"
    OPERATION_TERM = "开始复评"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "复评号", "关联地块", "检测项目", "委托编号", "结论编号", "样品编号",
        "原方法", "状态说明", "复评结论", "补验说明",
    ]
    REQUIRED_FIELDS = ["复评号", "关联地块", "检测项目"]
    STATUS_ORDER = ["待复评", "复评中", "待补验", "已结案", "已作废"]
    ACTION_RULES = {
        "提交复评": "复评中",
        "确认结案": "已结案",
        "转待补验": "待补验",
        "领取保留样": "待补验",
        "回到原审批": "待复评",
    }
    NEGATIVE_ACTIONS: list[str] = []

    def list_entries(self, *, filters=None, keyword=None, status=None, page=1, size=20):
        rows = custody._rows(self.MODULE)
        for field, expected in (filters or {}).items():
            if field in self.LIST_FIELDS:
                rows = [row for row in rows if expected.casefold() in str(row.get(field, "")).casefold()]
        if keyword:
            rows = [row for row in rows if keyword.casefold() in str(row.get("复评号", "")).casefold()]
        if status:
            rows = [row for row in rows if row.get("status") == status]
        total = len(rows)
        start = (page - 1) * size
        items = []
        for row in rows[start:start + size]:
            item = dict(row)
            item.setdefault("状态说明", row.get("说明", ""))
            items.append(item)
        return items, total

    def run_action(self, entry_id: int, action: str):
        with store.edit_many(self.MODULE, "recheck_case", "retained_sample", "detect_conclusion"):
            return self._run_action(entry_id, action)

    def _run_action(self, entry_id: int, action: str):
        entry = custody._find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在"
        review_no = str(entry.get("复评号") or "")
        if action == "确认结案":
            result, message = recheck.close_review(review_no, "已结案")
        elif action == "转待补验":
            result, message = recheck.close_review(review_no, "待补验")
        elif action == "领取保留样":
            result, message = recheck.claim_retained(review_no)
        elif action == "提交复评":
            result, message = recheck.submit_review(review_no)
        elif action == "回到原审批":
            if entry.get("status") == "待补验" and not entry.get("可领保留样"):
                result, message = recheck.reconfirm_review(review_no)
            else:
                result, message = recheck.reopen_for_method_change(review_no)
        else:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        return result, message

    def describe_create_issues(self, issues: list[str]) -> str:
        return "；".join(issues)

    def create_entry(self, values: dict[str, Any]):
        with store.edit_many(self.MODULE, "recheck_case", "detect_conclusion"):
            return self._create_entry(values)

    def _create_entry(self, values: dict[str, Any]):
        return recheck.ensure_case(
            str(values.get("关联地块") or ""),
            str(values.get("检测项目") or ""),
            str(values.get("检测方法") or ""),
            note=str(values.get("说明") or ""),
        )
