"""委托、方法版本、复评号与保留样台账。

这些是检测结论签发、风险分级和复评核销共用的基础数据。`entrust`、
`sample_custody`、`analysis_method`、`retained_sample`、`recheck_case` 和
`detect_conclusion` 都存放在同一个内存/SQLite 仓库，但只有 `detect_conclusion`
作为「签发检测结论」模块对外提供列表和动作；其余台账只由服务层引用。
"""
from __future__ import annotations

from datetime import date
import re
from typing import Any

from app.store import store


def _rows(module: str) -> list[dict[str, Any]]:
    return store.rows(module)


def _find(module: str, entry_id: int) -> dict[str, Any] | None:
    return next((row for row in _rows(module) if row.get("id") == entry_id), None)


def register(module: str, entry: dict[str, Any]) -> dict[str, Any]:
    """在台账里追加一条记录并回填自增 id（调用方负责事务）。"""
    rows = _rows(module)
    if "id" not in entry:
        entry["id"] = max((int(row.get("id", 0)) for row in rows), default=0) + 1
    rows.append(entry)
    return entry


def as_list(value: object) -> list[str]:
    """把「总砷、六六六」或数组统一成去空白的项目列表。"""
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    return [item.strip() for item in re.split(r"[、,，;；/|]+", str(value or "")) if item.strip()]


def today() -> str:
    return date.today().isoformat()


# ========== 委托 ==========

def find_entrust(entrust_no: str) -> dict[str, Any] | None:
    return next(
        (row for row in _rows("entrust") if str(row.get("委托编号", "")) == str(entrust_no or "")),
        None,
    )


def entrust_projects(entrust_no: str) -> list[str]:
    entrust = find_entrust(entrust_no)
    return as_list((entrust or {}).get("检测项目"))


def entrust_authorized_on(entrust_no: str) -> str:
    entrust = find_entrust(entrust_no)
    return str((entrust or {}).get("委托日期", ""))


# ========== 样品与保留样 ==========

def find_sample(sample_no: str) -> dict[str, Any] | None:
    return next(
        (row for row in _rows("sample_custody") if str(row.get("样品编号", "")) == str(sample_no or "")),
        None,
    )


def sample_entrust(sample_no: str) -> str:
    sample = find_sample(sample_no) or {}
    return str(sample.get("委托编号", ""))


def sample_point(sample_no: str) -> dict[str, Any] | None:
    sample = find_sample(sample_no) or {}
    dispatch = next(
        (row for row in _rows("sample_dispatch") if row.get("样品编号") == sample_no),
        None,
    )
    point_no = sample.get("采样点位") or (dispatch or {}).get("采样点位", "")
    return next(
        (row for row in _rows("sample_point") if row.get("点位编号") == point_no),
        None,
    )


def sample_plot(sample_no: str) -> str:
    point = sample_point(sample_no) or {}
    return str(point.get("关联地块", ""))


def find_retained_sample(sample_no: str) -> dict[str, Any] | None:
    return next(
        (row for row in _rows("retained_sample") if str(row.get("样品编号", "")) == str(sample_no or "")),
        None,
    )


def retained_available(sample_no: str, required_grams: float | None = None) -> bool:
    record = find_retained_sample(sample_no)
    if not record:
        return False
    if str(record.get("status", "")) != "可用":
        return False
    if str(record.get("领取状态", "")) == "已领取":
        return False
    try:
        available = float(record.get("可用量g") or 0)
    except (TypeError, ValueError):
        return False
    # 留样量只作提示，不做硬门槛；是否足够由实验室领样时确认。
    return available > 0


# ========== 分析方法 ==========

def find_method(method_key: str) -> dict[str, Any] | None:
    return next(
        (row for row in _rows("analysis_method") if str(row.get("方法编号", "")) == str(method_key or "")),
        None,
    )


def method_for_project(project: str) -> list[dict[str, Any]]:
    return [
        row for row in _rows("analysis_method")
        if project in as_list(row.get("适用项目"))
    ]


def method_label(key: str) -> str:
    method = find_method(key)
    if not method:
        return str(key or "")
    return f"{method.get('方法编号', '')} {method.get('方法名称', '')}（{method.get('方法版本', '未登记版本')}）".strip()


def method_limit(method_key: str, project: str) -> str:
    """从方法限值文本里取出该项目的限值，例如「总砷 15 mg/kg」。"""
    method = find_method(method_key) or {}
    raw = str(method.get("方法限值", "") or "")
    for part in re.split(r"[；;。]+", raw):
        part = part.strip()
        if not part:
            continue
        if project in part:
            # 「总砷 15 mg/kg」只取数值和单位部分
            remainder = part.replace(project, "", 1).lstrip(" ：:=")
            return remainder or part
    return raw.strip()


def method_retest_required(method_key: str) -> bool:
    method = find_method(method_key) or {}
    return bool(method.get("复测要求"))


def method_retest_grams(method_key: str) -> float:
    method = find_method(method_key) or {}
    try:
        return float(method.get("复测用量g") or 0)
    except (TypeError, ValueError):
        return 0.0


def method_valid_on(method_key: str, on: str) -> tuple[bool, str]:
    method = find_method(method_key)
    if method is None:
        return False, f"分析方法「{method_key}」未登记方法版本"
    if not on:
        return False, "缺少检测日期，无法确认方法版本有效期"
    start = str(method.get("生效日期", "") or "")
    end = str(method.get("有效期至", "") or "")
    if start and on < start:
        return False, f"分析方法 {method_key} 自 {start} 生效，检测日期 {on} 早于生效日期"
    if end and on > end:
        return False, f"分析方法 {method_key} 已于 {end} 失效，检测日期 {on} 不在有效期内"
    return True, ""


def methods_overlap(left: str, right: str) -> bool:
    """两个方法版本的有效期是否存在并行区间。"""
    left_row = find_method(left) or {}
    right_row = find_method(right) or {}
    left_start = str(left_row.get("生效日期", "") or "")
    left_end = str(left_row.get("有效期至", "") or "9999-12-31")
    right_start = str(right_row.get("生效日期", "") or "")
    right_end = str(right_row.get("有效期至", "") or "9999-12-31")
    return max(left_start or "0000-01-01", right_start or "0000-01-01") <= min(left_end, right_end)


# ========== 复评号 ==========

def find_review(review_no: str) -> dict[str, Any] | None:
    return next(
        (row for row in _rows("recheck_case") if str(row.get("复评号", "")) == str(review_no or "")),
        None,
    )


def reviews_for_scope(entrust_no: str, project: str) -> list[dict[str, Any]]:
    return [
        row for row in _rows("recheck_case")
        if str(row.get("委托编号", "")) == str(entrust_no or "")
        and str(row.get("检测项目", "")) == str(project or "")
    ]


def reviews_for_plot(plot_no: str) -> list[dict[str, Any]]:
    return [row for row in _rows("recheck_case") if str(row.get("关联地块", "")) == str(plot_no or "")]
