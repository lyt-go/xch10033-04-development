"""签发检测结论：按委托日期、分析方法和计量单位判定，冻结判定依据。

每次签发都把当时的方法编号、方法版本、委托日期、实际读数和限值冻结在
结论记录里。已发出的报告不会被后来的方法切换或重签改写，重签只更新状态
和「当前有效」标记；更正说明只对原报告确实存在的错漏生成，并保留原报告
编号以便回查。

同一委托同一项目在方法并行期内，各方法各有一份签发依据；其中只有最新
签发的一份是「当前有效」，其余为「历史依据」，仍然是有效的原始检测依据，
但不再充当风险分级引用的当前结论。
"""
from __future__ import annotations

from typing import Any

from app.services import custody
from app.services.units import MeasurementError, compare_measurements, equivalent_values

ISSUED = "已签发"
REVOKED = "已被替代"
CURRENT = "当前有效"
HISTORICAL = "历史依据"


def _text(value: object) -> str:
    return str(value or "").strip()


def _truthy(value: object) -> bool:
    return value in (True, "true", "True", 1, "1", "是")


def all_conclusions() -> list[dict[str, Any]]:
    return custody._rows("detect_conclusion")


def signed_conclusions() -> list[dict[str, Any]]:
    return [row for row in all_conclusions() if row.get("status") == ISSUED]


def current_conclusion(entrust_no: str, project: str, exclude_id: int | None = None) -> dict[str, Any] | None:
    """同一委托同一项目唯一的一份当前有效结论。"""
    for row in signed_conclusions():
        if exclude_id is not None and row.get("id") == exclude_id:
            continue
        if _text(row.get("委托编号")) != _text(entrust_no):
            continue
        if _text(row.get("检测项目")) != _text(project):
            continue
        if row.get("当前有效"):
            return row
    return None


def conclusion_for_plot(plot_no: str, project: str, method_key: str = "") -> dict[str, Any] | None:
    for row in signed_conclusions():
        if _text(row.get("关联地块")) != _text(plot_no):
            continue
        if _text(row.get("检测项目")) != _text(project):
            continue
        if not row.get("当前有效"):
            continue
        if method_key and _text(row.get("分析方法")) != _text(method_key):
            continue
        return row
    return None


def conclusion_for_sample(sample_no: str, project: str) -> dict[str, Any] | None:
    for row in signed_conclusions():
        if _text(row.get("样品编号")) != _text(sample_no):
            continue
        if _text(row.get("检测项目")) != _text(project):
            continue
        if row.get("当前有效"):
            return row
    return None


def corrections() -> list[dict[str, Any]]:
    """更正记录要能顺着原报告编号回查。"""
    return [
        row for row in all_conclusions()
        if _text(row.get("更正说明")) and row.get("更正原报id") is not None
    ]


def _detect_report(report_id: int) -> dict[str, Any] | None:
    return next((row for row in custody._rows("detect_result") if row.get("id") == report_id), None)


def _with_unit(value: object, unit: object) -> str:
    text = _text(value)
    suffix = _text(unit)
    if not text:
        return text
    if suffix and not text.casefold().endswith(suffix.casefold()):
        return f"{text} {suffix}"
    return text


def _validate_correction(report: dict[str, Any] | None, values: dict[str, Any]) -> list[str]:
    """更正说明只允许针对原报告确实存在的字段错漏生成。"""
    if not _text(values.get("更正说明")):
        return []
    if report is None:
        return ["更正说明必须关联原报告，不能对空记录生成更正"]
    corrected_fields = custody.as_list(values.get("更正字段"))
    # 原报告里的真实字段名；也接受「检出值」这类报告字段的任意原名
    present = [name for name in corrected_fields if name in report]
    if not present:
        return ["更正说明缺少原报告中实际存在的错漏字段（更正字段），不能凭空生成更正"]
    wrong = _text(values.get("更正错误值") or values.get("原错误值"))
    if wrong:
        mismatched = [name for name in present if _text(report.get(name)) != wrong]
        if mismatched:
            return [f"更正依据中的错误值与报告原值不一致：{'、'.join(mismatched)}"]
    return []


def _validate_unique(entrust_no: str, project: str, method_key: str, entry_id: int | None,
                     values: dict[str, Any]) -> list[str]:
    """同方法重复签发会形成第二份当前结论；不同方法只在并行期内各留一份依据。"""
    current = current_conclusion(entrust_no, project, exclude_id=entry_id)
    if current is None:
        return []
    if _truthy(values.get("允许重签")):
        return []
    if _text(current.get("分析方法")) != method_key:
        if custody.methods_overlap(method_key, _text(current.get("分析方法"))):
            return []
        return [
            f"分析方法 {method_key} 与原结论所用 {current.get('分析方法')} 没有并行有效期，"
            f"不能另发第二份依据（现有结论 {current.get('结论编号')}）"
        ]
    return [
        f"委托 {entrust_no} 项目「{project}」已有 {method_key} 的当前有效结论"
        f"（{current.get('结论编号') or current.get('id')}），同一项目同一方法只能保留一份，请走重签"
    ]


def validate(values: dict[str, Any], entry_id: int | None = None) -> tuple[dict[str, Any] | None, list[str]]:
    """校验签发入参并返回冻结后的结论内容。"""
    errors: list[str] = []

    sample_no = _text(values.get("样品编号"))
    project = _text(values.get("检测项目"))
    report_id_raw = values.get("报告id")
    report_id: int | None = None
    report: dict[str, Any] | None = None

    if report_id_raw not in (None, "", "null"):
        try:
            report_id = int(report_id_raw)
        except (TypeError, ValueError):
            errors.append("报告id 不是有效编号")
    if sample_no and custody.find_sample(sample_no) is None:
        errors.append(f"样品编号 {sample_no} 未在样品流转台账登记")
    if report_id is not None:
        report = _detect_report(report_id)
        if report is None:
            errors.append(f"检测报告 {report_id} 不存在")
    if not project:
        errors.append("缺少检测项目")
    if report is not None:
        if _text(report.get("样品编号")) != sample_no:
            errors.append(
                f"报告 {report_id} 属于样品 {report.get('样品编号')}，与签发样品 {sample_no or '（未填写）'} 不一致"
            )
        if project and _text(report.get("检测项目")) != project:
            errors.append(f"报告 {report_id} 的检测项目是 {report.get('检测项目')}，与签发项目「{project}」不一致")
        if not _text(report.get("检出值")):
            errors.append(f"报告 {report_id} 尚未录入检出值，不能签发结论")
        if not _text(report.get("检测日期")):
            errors.append(f"报告 {report_id} 缺少检测日期，无法确认方法版本有效期")

    method_key = _text(values.get("分析方法")) or _text((report or {}).get("分析方法"))
    method = custody.find_method(method_key)
    if not method_key:
        errors.append("缺少分析方法")
    elif method is None:
        errors.append(f"分析方法「{method_key}」未登记方法版本，不能签发")
    else:
        applicable = custody.as_list(method.get("适用项目"))
        if project and project not in applicable:
            errors.append(
                f"分析方法 {method_key} 不适用于检测项目「{project}」（适用：{'、'.join(applicable) or '未登记'}）"
            )
        if report is not None and _text(report.get("分析方法")) != method_key:
            errors.append(
                f"报告 {report_id} 使用的分析方法是 {report.get('分析方法')}，与签发方法 {method_key} 不一致"
            )
        valid_date = _text((report or {}).get("检测日期")) or _text(values.get("检测日期"))
        ok, reason = custody.method_valid_on(method_key, valid_date)
        if not ok:
            errors.append(reason)
        if _text(method.get("受理状态")) in ("未受理", "待受理"):
            errors.append(f"分析方法 {method_key} 所在的委托尚未受理，不能签发")

    entrust_no = _text(values.get("委托编号")) or custody.sample_entrust(sample_no)
    entrust = custody.find_entrust(entrust_no) if entrust_no else None
    if not entrust_no:
        errors.append("缺少委托编号")
    elif entrust is None:
        errors.append(f"委托 {entrust_no} 未登记，无法按委托日期判定")
    else:
        authorized_on = custody.entrust_authorized_on(entrust_no)
        if not authorized_on:
            errors.append(f"委托 {entrust_no} 缺少委托日期")
        detect_on = _text((report or {}).get("检测日期")) or _text(values.get("检测日期"))
        if detect_on and authorized_on and detect_on < authorized_on:
            errors.append(f"检测日期 {detect_on} 早于委托日期 {authorized_on}，不能签发")
        if _text(entrust.get("受理状态")) in ("未受理", "待受理"):
            errors.append(f"委托 {entrust_no} 实验室尚未受理，不能签发")
        scope_projects = custody.entrust_projects(entrust_no)
        if project and scope_projects and project not in scope_projects:
            errors.append(
                f"委托 {entrust_no} 的检测项目范围不包含「{project}」（范围：{'、'.join(scope_projects)}）"
            )
        if method is not None:
            authorized = custody.as_list(method.get("授权委托"))
            if authorized and entrust_no not in authorized:
                errors.append(
                    f"分析方法 {method_key} 只对委托 {'、'.join(authorized)} 授权，不能用于委托 {entrust_no}"
                )

    # 计量单位先核对，再按报告冻结的限值判定；达到限值和超过限值必须分开。
    comparison = None
    reading = _with_unit(
        values.get("检出值") if _text(values.get("检出值")) else (report or {}).get("检出值"),
        _text(values.get("检出值单位")),
    )
    limit = _with_unit(
        values.get("标准限值") if _text(values.get("标准限值")) else (report or {}).get("标准限值"),
        _text(values.get("标准限值单位")),
    )
    if not reading:
        errors.append("缺少检出值")
    if not limit:
        errors.append("缺少标准限值")
    if reading and limit:
        try:
            comparison = compare_measurements(reading, limit)
        except MeasurementError as exc:
            errors.append(str(exc))
        else:
            report_limit = _text((report or {}).get("标准限值"))
            if report_limit and not equivalent_values(report_limit, limit):
                errors.append(
                    f"签发限值「{limit}」与报告 {report_id} 冻结的限值「{report_limit}」不等值，"
                    "不能用另一个分析方法的限值计算"
                )
            method_limit = custody.method_limit(method_key, project) if method else ""
            if method_limit and not equivalent_values(method_limit, limit):
                errors.append(
                    f"限值「{limit}」不是分析方法 {method_key} 针对「{project}」规定的限值「{method_limit}」，"
                    "不能拿另一分析方法的限值计算"
                )

    errors.extend(_validate_unique(entrust_no, project, method_key, entry_id, values))
    errors.extend(_validate_correction(report, values))

    if errors:
        return None, errors

    assert method is not None and comparison is not None and entrust is not None
    reading_source = report.get("检出值") if report is not None else values.get("检出值")
    limit_source = report.get("标准限值") if report is not None else values.get("标准限值")
    prepared: dict[str, Any] = {
        "样品编号": sample_no,
        "检测项目": project,
        "委托编号": entrust_no,
        "关联地块": custody.sample_plot(sample_no) or _text(values.get("关联地块")),
        "报告id": report_id,
        "分析方法": method_key,
        "方法名称": _text(method.get("方法名称")),
        "方法版本": _text(method.get("方法版本")),
        "委托日期": custody.entrust_authorized_on(entrust_no),
        "检测日期": _text((report or {}).get("检测日期")) or _text(values.get("检测日期")),
        "签发前的报告读数": _text(reading_source),
        "签发前的报告限值": _text(limit_source),
        "检出值": reading,
        "检出值单位": comparison.reading_unit,
        "标准限值": limit,
        "标准限值单位": comparison.limit_unit,
        "归一检出值": comparison.reading_normalized,
        "归一限值": comparison.limit_normalized,
        "计量基准": "mg/kg" if comparison.dimension == "mass" else "mg/L",
        "限值比较": comparison.limit_relation,
        "判定结论": comparison.verdict,
        "是否超标": comparison.exceed,
        "占限值比例": comparison.ratio,
        "委托项目范围": [project],
        "判定依据": f"{custody.method_label(method_key)}；委托日期 {custody.entrust_authorized_on(entrust_no)}",
        "更正说明": _text(values.get("更正说明")),
        "更正字段": custody.as_list(values.get("更正字段")),
        "更正原报id": report_id if _text(values.get("更正说明")) else None,
        "备注说明": _text(values.get("备注说明")) or "按委托日期、分析方法和计量单位判定后签发",
    }
    return prepared, []


def _demote_or_revoke(entrust_no: str, project: str, new_method: str, keep_id: int | None) -> list[str]:
    """把同一委托项目的原当前结论降为历史依据或标记为已替代。

    方法并行期内另一方法仍在有效期内时，原报告仍然有效，只卸任「当前有效」；
    同一方法的重复签发则直接替代旧结论。
    """
    changes: list[str] = []
    for row in all_conclusions():
        if _text(row.get("委托编号")) != _text(entrust_no):
            continue
        if _text(row.get("检测项目")) != project:
            continue
        if keep_id is not None and row.get("id") == keep_id:
            continue
        if not row.get("当前有效"):
            continue
        row["当前有效"] = False
        old_method = _text(row.get("分析方法"))
        if old_method != new_method and custody.methods_overlap(new_method, old_method):
            row["status"] = ISSUED
            row["结论地位"] = HISTORICAL
            row["补验要求"] = "旧方法报告需另行补验确认"
            changes.append(HISTORICAL)
        else:
            row["status"] = REVOKED
            row["有效"] = False
            row["替代日期"] = custody.today()
            changes.append(REVOKED)
    return changes


def _append(prepared: dict[str, Any], values: dict[str, Any]) -> tuple[dict[str, Any], str]:
    entry: dict[str, Any] = {
        "status": ISSUED,
        "pending": False,
        "abnormal": bool(prepared["是否超标"]),
        "有效": True,
        "当前有效": True,
        "结论地位": CURRENT,
        "签发日期": _text(values.get("签发日期")) or custody.today(),
        "签发人": _text(values.get("签发人")) or "实验室签发岗",
    }
    entry.update(prepared)
    custody.register("detect_conclusion", entry)
    entry["结论编号"] = f"CLS-{int(entry['id']):04d}"
    return entry, f"已签发检测结论 {entry['结论编号']}：{entry['判定结论']}（{entry['限值比较']}）"


def _reconcile_reviews(entrust_no: str, project: str, conclusion_id: int, method_key: str) -> None:
    """重签只更新原复评号引用的当前结论，不另生成第二项复评。"""
    for row in custody.reviews_for_scope(entrust_no, project):
        if row.get("status") in ("已结案", "已作废"):
            continue
        row["结论id"] = conclusion_id
        row["当前结论方法"] = method_key
        if custody.method_retest_required(str(row.get("原方法") or "")):
            row["需补验候选"] = True


def reissue(values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """重签同一项目：新结论成为当前有效，原结论按方法并行情况降级或替代。"""
    prepared, errors = validate({**values, "允许重签": True})
    if errors:
        return None, "；".join(errors)
    assert prepared is not None
    entry, message = _append(prepared, values)
    _demote_or_revoke(prepared["委托编号"], prepared["检测项目"], prepared["分析方法"], keep_id=entry["id"])
    _reconcile_reviews(prepared["委托编号"], prepared["检测项目"], entry["id"], prepared["分析方法"])
    return entry, message


def issue(values: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """签发一份新结论；同委托同项目已有当前结论时要求走重签。"""
    report_id = values.get("报告id")
    if report_id not in (None, "", "null"):
        try:
            report_ident = int(report_id)
        except (TypeError, ValueError):
            return None, "报告id 不是有效编号"
        existing = [
            row for row in all_conclusions()
            if row.get("报告id") == report_ident and row.get("status") == ISSUED
        ]
        if existing and not _truthy(values.get("允许重签")):
            return None, (
                f"报告 {report_ident} 已有有效签发结论 {existing[-1].get('结论编号')}，"
                "请通过重签更新"
            )
    prepared, errors = validate(values)
    if errors:
        return None, "；".join(errors)
    assert prepared is not None
    if not _truthy(values.get("允许重签")):
        current = current_conclusion(prepared["委托编号"], prepared["检测项目"])
        # 方法并行期内另一分析方法可以另行签发一份原始检测依据；
        # 同一方法的重复签发才必须走重签。
        if current is not None and _text(current.get("分析方法")) == _text(prepared["分析方法"]):
            return None, (
                f"委托 {prepared['委托编号']} 项目「{prepared['检测项目']}」已有 {prepared['分析方法']} 的"
                f"当前有效结论（{current.get('结论编号')}），请通过重签更新而不是另发一份"
            )
        if current is not None and not custody.methods_overlap(prepared["分析方法"], _text(current.get("分析方法"))):
            return None, (
                f"分析方法 {prepared['分析方法']} 与原结论所用 {current.get('分析方法')} 没有并行有效期，"
                "不能另发第二份依据"
            )
    entry, message = _append(prepared, values)
    if not _truthy(values.get("允许重签")):
        _demote_or_revoke(prepared["委托编号"], prepared["检测项目"], prepared["分析方法"], keep_id=entry["id"])
    _reconcile_reviews(prepared["委托编号"], prepared["检测项目"], entry["id"], prepared["分析方法"])
    return entry, message


def signed_evidence_for(entrust_no: str, project: str) -> list[dict[str, Any]]:
    """同一委托项目下全部仍具签发效力的原始检测依据（当前有效 + 历史依据）。"""
    return [
        row for row in signed_conclusions()
        if _text(row.get("委托编号")) == _text(entrust_no)
        and _text(row.get("检测项目")) == _text(project)
        and row.get("有效")
    ]


def mark_retest_required(entrust_no: str, project: str, reason: str = "") -> None:
    for row in custody.reviews_for_scope(entrust_no, project):
        if row.get("status") in ("待复评",):
            row["需补验候选"] = True
            row["补验原因"] = reason or "新方法签发结果影响直接结案"
