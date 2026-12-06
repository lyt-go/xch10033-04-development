"""复评：风险分级确认污染事项后生成复评号，并核销为已结案或待补验。

复评员能否直接结案取决于签发检测结论所依据的方法：新方法签发结果若改变了
原报告的判定，或者原报告所在方法要求补验，就要转为待补验并领取保留样；
只有旧报告和新方法依据都在且允许直接结案时，复评员才可直接结案。

复评号是领取保留样的唯一凭证：待补验的复评号可以从该号领保存样，
每一次领取只登记一次，现场保留样不会被两个复评号重复领走。
"""
from __future__ import annotations

from typing import Any

from app.services import custody, issuance


def _text(value: object) -> str:
    return str(value or "").strip()


def case_for_plot_project(plot_no: str, project: str) -> dict[str, Any] | None:
    for row in custody._rows("recheck_case"):
        if _text(row.get("关联地块")) == _text(plot_no) and _text(row.get("检测项目")) == _text(project):
            return row
    return None


def ensure_case(plot_no: str, project: str, method_key: str = "", note: str = "") -> tuple[dict[str, Any] | None, str]:
    """风险分级确认污染事项后生成复评号；同一地块同一项目只追加一项复评。"""
    plot_no = _text(plot_no)
    project = _text(project)
    if not plot_no or not project:
        return None, "复评需要关联地块与检测项目"
    conclusion = issuance.conclusion_for_plot(plot_no, project, method_key)
    if conclusion is None:
        return None, (
            f"地块 {plot_no} 项目「{project}」没有有效签发检测结论"
            + (f"（方法 {method_key}）" if method_key else "")
            + "，不能生成复评"
        )
    existing = case_for_plot_project(plot_no, project)
    if existing is not None:
        return existing, f"地块 {plot_no} 项目「{project}」已有复评号 {existing.get('复评号')}，复用原复评"
    entry: dict[str, Any] = {
        "status": "待复评",
        "pending": True,
        "abnormal": bool(conclusion.get("是否超标")),
        "关联地块": plot_no,
        "检测项目": project,
        "委托编号": conclusion.get("委托编号", ""),
        "结论id": conclusion.get("id"),
        "结论编号": conclusion.get("结论编号", ""),
        "当前结论方法": conclusion.get("分析方法", ""),
        "样品编号": conclusion.get("样品编号", ""),
        "原方法": conclusion.get("分析方法", ""),
        "原方法版本": conclusion.get("方法版本", ""),
        "原结论判定": conclusion.get("判定结论", ""),
        "可领保留样": False,
        "领取人": "",
        "领取日期": "",
        "说明": note or "风险分级确认污染事项，需复评确认",
        "复评结论": "",
        "补验说明": "",
    }
    custody.register("recheck_case", entry)
    entry["复评号"] = f"RV-{int(entry['id']):04d}"
    return entry, f"已生成复评号 {entry['复评号']}"


def validate_conclusion_link(plot_no: str, project: str, method_key: str) -> dict[str, Any] | None:
    """风险分级确认污染事项时的关联校验：项目和方法都要落在有效签发结论上。"""
    return issuance.conclusion_for_plot(plot_no, project, method_key)


def link_check(plot_no: str, project: str, method_key: str) -> tuple[bool, str]:
    conclusion = validate_conclusion_link(plot_no, project, method_key)
    if conclusion is None:
        return False, (
            f"地块 {plot_no} 项目「{project}」"
            + (f"方法 {method_key}" if method_key else "")
            + " 没有可引用的有效签发检测结论"
        )
    if not issuance.signed_evidence_for(str(conclusion.get("委托编号")), project):
        return False, "签发结论没有保留原始检测依据，复评员无法据报告确认污染证据"
    return True, (
        f"已关联签发结论 {conclusion.get('结论编号')}（{conclusion.get('分析方法')}），"
        f"判定 {conclusion.get('判定结论')}，原始报告可回查"
    )


def direct_close_blocker(review_no: str) -> str:
    """返回不能直接结案的原因；空字符串表示可以结案。"""
    row = custody.find_review(review_no)
    if row is None:
        return f"复评号 {review_no} 不存在"
    if row.get("status") not in ("待复评", "复评中"):
        return f"复评号 {review_no} 当前状态为 {row.get('status')}，不能直接结案"
    project = _text(row.get("检测项目"))
    entrust_no = _text(row.get("委托编号"))
    plot_no = _text(row.get("关联地块"))
    current = issuance.current_conclusion(entrust_no, project)
    evidence = issuance.signed_evidence_for(entrust_no, project)
    if current is None or not evidence:
        return "没有当前有效的签发检测结论，复评员无法据报告确认污染证据"
    if current.get("id") != row.get("结论id"):
        # 重签后复评申请仍是同一个复评号，但需要按新结论重新核验
        return f"复评引用的结论已更新为 {current.get('结论编号')}，请按当前结论核验"
    original_method = _text(row.get("原方法"))
    if original_method and custody.method_retest_required(original_method):
        return f"原方法 {original_method} 的报告要求另行补验确认，不能直接结案"
    # 新方法签发结果改变原判定时，复评员不能直接结案，旧报告要另走补验。
    current_method = _text(current.get("分析方法"))
    if original_method and current_method and current_method != original_method:
        original_verdict = _text(row.get("原结论判定"))
        if original_verdict and current.get("判定结论") != original_verdict:
            return (
                f"新方法 {current_method} 的签发结论（{current.get('判定结论')}）与原方法"
                f" {original_method} 的判定（{original_verdict}）不一致，旧报告需另行补验确认"
            )
    if current.get("status") != issuance.ISSUED or not current.get("有效"):
        return "当前结论不在签发有效状态"
    if plot_no and _text(current.get("关联地块")) != plot_no:
        return "当前结论关联地块与复评地块不一致"
    return ""


def close_review(review_no: str, conclusion: str, note: str = "", claimant: str = "") -> tuple[dict[str, Any] | None, str]:
    """把复评号实际核销为已结案或待补验。"""
    row = custody.find_review(review_no)
    if row is None:
        return None, f"复评号 {review_no} 不存在"
    if row.get("status") not in ("待复评", "复评中"):
        return None, f"复评号 {review_no} 当前状态为 {row.get('status')}，不能核销"
    if conclusion not in ("已结案", "待补验"):
        return None, "复评只能核销为已结案或待补验"

    if conclusion == "已结案":
        blocker = direct_close_blocker(review_no)
        if blocker:
            return None, f"复评号 {review_no} 不能直接结案：{blocker}"
        row["status"] = "已结案"
        row["pending"] = False
        row["abnormal"] = False
        row["复评结论"] = note or "依据有效签发结论直接结案"
        row["可领保留样"] = False
        return row, f"复评号 {review_no} 已结案"

    method_key = _text(row.get("原方法"))
    sample_no = _text(row.get("样品编号"))
    if not custody.retained_available(sample_no):
        return None, (
            f"复评号 {review_no} 的样品 {sample_no} 没有可用保留样，不能转为待补验"
        )
    row["status"] = "待补验"
    row["pending"] = True
    row["abnormal"] = True
    row["补验说明"] = note or "原报告需另行补验确认"
    row["可领保留样"] = True
    row["待补验方法"] = _text(row.get("当前结论方法")) or method_key
    return row, f"复评号 {review_no} 已核销为待补验，可凭该号领取保留样"


def claim_retained(review_no: str, claimant: str = "") -> tuple[dict[str, Any] | None, str]:
    """待补验的复评号领取保留样；同一份保留样只能被领取一次。"""
    row = custody.find_review(review_no)
    if row is None:
        return None, f"复评号 {review_no} 不存在"
    if row.get("status") != "待补验":
        return None, f"复评号 {review_no} 不是待补验状态，不能领取保留样"
    if not row.get("可领保留样"):
        return None, f"复评号 {review_no} 的保留样已领取或不可再领"
    sample_no = _text(row.get("样品编号"))
    retained = custody.find_retained_sample(sample_no)
    if retained is None:
        return None, f"样品 {sample_no} 没有保留样台账记录"
    if _text(retained.get("领取状态")) == "已领取" or not custody.retained_available(sample_no):
        return None, f"保留样 {sample_no} 已被领取或不可用，现场保留样不能重复领样"
    retained["领取状态"] = "已领取"
    retained["领取关联复评"] = review_no
    retained["领取人"] = claimant or _text(row.get("领取人"))
    retained["领取日期"] = custody.today()
    row["可领保留样"] = False
    row["领取人"] = retained["领取人"]
    row["领取日期"] = retained["领取日期"]
    return row, f"复评号 {review_no} 已领取保留样 {sample_no}"


def submit_review(review_no: str) -> tuple[dict[str, Any] | None, str]:
    """提交当前复评后回到原审批流程，由复评员查看能否结案；仍是同一个复评号。"""
    row = custody.find_review(review_no)
    if row is None:
        return None, f"复评号 {review_no} 不存在"
    if row.get("status") not in ("待复评",):
        return None, f"复评号 {review_no} 当前为 {row.get('status')}，不能重复提交"
    row["status"] = "复评中"
    row["pending"] = True
    row["提交日期"] = custody.today()
    row["提交说明"] = "提交当前复评，回到原审批查看能否结案"
    return row, f"复评号 {review_no} 已提交，回到原审批查看结案条件"


def reopen_for_method_change(review_no: str) -> tuple[dict[str, Any] | None, str]:
    """方法交接后，已结案的复评仍可回到原审批流程重新查看；不生成新复评号。"""
    row = custody.find_review(review_no)
    if row is None:
        return None, f"复评号 {review_no} 不存在"
    if row.get("status") not in ("已结案", "待补验"):
        return None, f"复评号 {review_no} 当前为 {row.get('status')}，无需重新打开"
    row["status"] = "待复评"
    row["pending"] = True
    row["重开原因"] = "方法交接后重新核验"
    return row, f"复评号 {review_no} 已回到原审批流程重新核验"


def reconfirm_review(review_no: str) -> tuple[dict[str, Any] | None, str]:
    """待补验/待复评的复评号在拿到保留样后重新核验结案条件。"""
    row = custody.find_review(review_no)
    if row is None:
        return None, f"复评号 {review_no} 不存在"
    if row.get("status") not in ("待补验", "已结案"):
        return None, f"复评号 {review_no} 当前为 {row.get('status')}，不能直接重开"
    if row.get("status") == "待补验" and row.get("可领保留样"):
        return None, f"复评号 {review_no} 仍需先领取保留样"
    row["status"] = "待复评"
    row["pending"] = True
    row["重开原因"] = "保留样已领，重新核验结案条件"
    return row, f"复评号 {review_no} 已重新打开审批"
