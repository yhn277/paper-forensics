"""Review prompts and coverage. No evidence promotion or forensic inference."""

from html import escape
from pathlib import Path
import json

DEFAULTS = {
    "logic": (
        "论文主张、原文和对应图注",
        ["把主张与支持它的实验条件逐项对齐。", "核对对照组能否区分其他解释。"],
        "缺少关键对照时，记录该主张尚不能验证的范围。",
    ),
    "image": (
        "两侧原图、图注与采集信息",
        [
            "按图号和坐标定位两侧区域，先排除标签、比例尺和示意图。",
            "检查匹配是否覆盖连续组织，核对是否已注明共用对照或局部放大。",
        ],
        "只有零散匹配或拿不到原图时，保留为待核线索。",
    ),
    "data": (
        "原始记录、分组键与统计输出",
        [
            "按样本编号对齐原始行、图表与图注。",
            "检查单位、缺失值、舍入和重复测量，再按原方法复算。",
        ],
        "缺少原始行或检验单位时，记录缺口并暂停判断。",
    ),
    "other": (
        "原文与所引材料",
        ["定位原始出处并核对上下文。"],
        "原始出处不可得时保留待核状态。",
    ),
}
BLOCKED = {
    "SAME-SOURCE-ADJACENT",
    "LOW_KP",
    "KP-SATURATED",
    "OUT-OF-DOMAIN",
    "FLAT-IMAGE",
    "NO-DISCRIMINATIVE-POWER",
    "NO_INPUT",
    "WEAK",
    "UNKNOWN",
}


def separate(ledger):
    keep = []
    for row in ledger.get("candidates") or []:
        if row.get("guard_status") in BLOCKED or row.get("kp_status") in BLOCKED:
            ledger.setdefault("guard_events", []).append(row)
        else:
            keep.append(row)
    if "candidates" in ledger:
        ledger["candidates"] = keep


def coverage_status(c):
    n = c.get("requested", 0)
    if not n:
        return "NO_INPUT"
    return (
        "OK"
        if c.get("usable") == c.get("input_covered") == n and not c.get("missing")
        else "PARTIAL"
    )


def sync_coverage(led):
    c = led.get("orb_coverage") or led.get("coverage") or {}
    if (
        not isinstance(c, dict)
        or not {"requested", "input_covered", "usable"} <= c.keys()
    ):
        return
    if (
        not all(type(c[k]) is int for k in ("usable", "input_covered", "requested"))
        or not 0 <= c["usable"] <= c["input_covered"] <= c["requested"]
    ):
        raise ValueError("invalid ORB coverage")
    if "eligible" in c and (
        type(c["eligible"]) is not int or not 0 <= c["eligible"] <= c["usable"]
    ):
        raise ValueError("invalid eligible count")
    led["orb_coverage"] = dict(c, coverage_status=coverage_status(c))
    if coverage_status(c) == "OK":
        return
    for s in led.get("slot_status", []):
        if s.get("slot") == "image.geometric" and s.get("status") == "RUN":
            s.update(
                status="PARTIAL",
                reason=f"特征点合格 {c['usable']}/{c['requested']} 对。",
            )
            counts = led.get("counts") or {}
            if "slots_run" in counts and "slots_skipped" in counts:
                counts["slots_run"] -= 1
                counts["slots_skipped"] += 1


def metrics(led):
    c = led.get("orb_coverage") or {}
    n = c.get("requested", 0)
    if not n:
        return ""
    vals = [
        ("输入覆盖", f"{c['input_covered']} / {n}"),
        ("有效配对", f"{c['usable']} / {n} · {c['usable']/n:.2%}"),
        ("待核图对", str(c.get("eligible", "未记录"))),
        ("全篇 L2 及以上", str(len(led.get("findings", [])))),
    ]
    return (
        '<div class="pf-metrics">'
        + "".join(f"<div>{k}<b>{escape(v)}</b></div>" for k, v in vals)
        + '</div><p class="chapter-note">前 3 项仅统计 ORB。门禁记录另存，未计入待核图对。</p>'
    )


def actions(item, kind):
    material, steps, stop = DEFAULTS.get(kind, DEFAULTS["other"])
    rv = item.get("review") or {}
    steps = rv.get("steps") or item.get("checklist") or item.get("how") or steps
    if isinstance(steps, str):
        steps = [steps]

    def safe(s):
        return escape(str(s))

    return (
        '<aside class="pf-review"><b>你可以这样复查</b><div>所需材料　'
        + safe(rv.get("materials") or material)
        + "</div><ol>"
        + "".join("<li>" + safe(x) + "</li>" for x in steps)
        + '</ol><div class="pf-stop">'
        + safe(rv.get("decision") or stop)
        + "</div></aside>"
    )


def attach(led, root):
    separate(led)
    path = root / "work" / "orb_batch.json"
    if path.is_file() and any(
        s.get("slot") == "image.geometric" and s.get("status") in ("RUN", "PARTIAL")
        for s in led.get("slot_status", [])
    ):
        obj = json.loads(path.read_text("utf8"))
        if obj.get("coverage") and obj.get("status") in ("OK", "PARTIAL"):
            led["orb_coverage"] = dict(
                obj["coverage"], eligible=len(obj.get("eligible_flagged", []))
            )
    sync_coverage(led)


def attach_r(led, paths):
    """Only flagged rows become review prompts. Never promote evidence."""
    for name in paths:
        res = json.loads(Path(name).read_text("utf8"))
        mode = res.get("mode")
        if mode not in {"statcheck", "design", "mixed", "meta"} or not res.get(
            "status"
        ):
            raise ValueError("unexpected R result")
        if mode == "statcheck" and res.get("locator") == "pdf_page":
            digest = led.get("run", {}).get("paper", {}).get("sha256")
            if digest and digest != res.get("sha256"):
                raise ValueError("R result and PDF digest differ")
        runs = led.setdefault("r_runs", [])
        if res in runs:
            continue
        runs.append(res)
        if mode == "statcheck":
            for row in res.get("rows", []):
                if row.get("error") is not True:
                    continue
                loc = "PDF p." if res.get("locator") == "pdf_page" else "文本块 "
                led.setdefault("data_tables", []).append(
                    dict(
                        claim="待核统计表达式 · " + loc + str(row.get("page", "?")),
                        note=row.get("raw", ""),
                        evidence_level="L1",
                        headers=["报告关系", "报告 p", "复算 p", "显著性判断改变"],
                        rows=[
                            [
                                row.get("p_comp"),
                                row.get("reported_p"),
                                row.get("computed_p"),
                                row.get("decision_error"),
                            ]
                        ],
                        review=dict(
                            materials="原始统计输出与对应图注",
                            steps=[
                                "逐字核对统计量和自由度。",
                                "检查单双尾、校正方式及舍入精度。",
                            ],
                            decision="提取错误或校正方法不一致时，不依据复算差异下结论。",
                        ),
                    )
                )
        elif res.get("status") == "PARTIAL":
            led.setdefault("manual_review", []).append(
                dict(
                    slot="num.samplesize",
                    title="R · " + mode,
                    reason=(
                        (
                            "独立单位数 "
                            + str(res.get("n_units"))
                            + "，观测数 "
                            + str(res.get("n_observations"))
                        )
                        if mode != "meta"
                        else "效应估计数 " + str(res.get("k"))
                    ),
                    checklist=[
                        "核对独立单位编号、组别和实验批次。",
                        "查看 R 输出中的区间、警告及缺失模块，确认模型假设。",
                    ],
                )
            )


def r_summary(ledger):
    rows = []
    for r in ledger.get("r_runs", []):
        status = r.get("status")
        text = {
            "NO_EXTRACTABLE_TESTS": "未提取到可复算的完整表达式，不能据此排除统计问题。",
            "NO_INPUT": "没有可读文本。",
            "MISSING_ASSET": "缺少运行依赖。",
            "LOAD_FAILED": "读取或执行失败。",
        }
        label = text.get(
            status,
            (
                "提取 " + str(r["n_extracted"]) + " 条，需人工核对。"
                if "n_extracted" in r
                else "复核输入和模型条件。"
            ),
        )
        rows.append(
            f'<p class="chapter-note">R · {escape(str(r.get("mode")))} · {escape(str(status))}　{escape(label)}</p>'
        )
    return "".join(rows)


def bind_tasks(ledger):
    """Move only explicitly identified review actions to the parent record."""
    items = [
        x for k in ("findings", "candidates", "data_tables") for x in ledger.get(k, [])
    ]
    items.extend(
        w
        for w in (ledger.get("logic_chain") or {}).get("weak_links", [])
        if isinstance(w, dict)
    )
    remaining = []
    for m in ledger.get("manual_review", []):
        target = m.get("target_id")
        if not target:
            remaining.append(m)
            continue
        matches = [x for x in items if x.get("id") == target]
        if len(matches) != 1:
            raise ValueError(
                f"manual_review.target_id {target} must identify exactly one item"
            )
        row = matches[0]
        details = m.get("review", {}).copy()
        steps = details.get("steps") or m.get("checklist") or m.get("how") or []
        if isinstance(steps, str):
            steps = [steps]
        prior = row.get("review") or {}
        if not steps:
            raise ValueError(f"Missing steps for {target}")
        details["steps"] = list(dict.fromkeys([*prior.get("steps", []), *steps]))
        row["review"] = {**prior, **details}
        row.setdefault("review_sources", []).append(m)
    if "manual_review" in ledger:
        ledger["manual_review"] = remaining


TABLE_REQUEST = (
    "请提供本篇论文所有相关数据表格，包括正文和补充材料中每张图、每张表的源数据，"
    "逐样本原始记录、分组与批次对应表、独立重复编号、处理后的汇总表及统计检验输出。"
    "请保留全部工作表、列名、单位、公式和缺失值标记，并注明对应图号和面板。"
    "优先提交 XLSX 或 CSV，也可提供可访问的下载链接。涉及个人信息时请先去标识化。"
)


def numeric_status(ledger):
    """Raw data coverage is independent of PDF-only p-value extraction."""
    explicit = ledger.get("numeric_track") or {}
    if explicit.get("status") in ("UNAVAILABLE", "NOT_PLANNED"):
        return explicit["status"]
    slots = [
        s
        for s in ledger.get("slot_status", [])
        if str(s.get("slot", "")).startswith(("num.", "table."))
        and s.get("slot") != "num.grim_pvalue"
    ]
    if not slots:
        if explicit.get("status") in ("RUN", "PARTIAL"):
            return explicit["status"]
        return (
            "UNAVAILABLE"
            if ledger.get("run", {}).get("mode") == "full"
            else "NOT_PLANNED"
        )
    if (
        all(s.get("status") == "RUN" for s in slots)
        and explicit.get("status") != "PARTIAL"
    ):
        return "RUN"
    if any(s.get("status") in ("RUN", "PARTIAL") for s in slots):
        return "PARTIAL"
    return "UNAVAILABLE"


def numeric_notice(ledger, detail=False):
    state = numeric_status(ledger)
    if state not in ("UNAVAILABLE", "PARTIAL"):
        return ""
    msg = (
        "数字轨未完成，原始数值尚未核验。"
        if state == "UNAVAILABLE"
        else "数字轨仅部分完成，仍有数据待核验。"
    )
    reason = (ledger.get("numeric_track") or {}).get("reason")
    if not detail:
        return (
            '<div class="banner"><strong>' + msg + "</strong> "
            '<a href="#numeric-request">请提供所有相关数据表格，查看清单</a></div>'
        )
    return (
        '<aside class="pf-review" id="numeric-request"><b>'
        + msg
        + "</b>"
        + ("<p>" + escape(str(reason)) + "</p>" if reason else "")
        + "<p>仅凭 PDF 或统计表达式检查无法排除源数据问题。</p>"
        + "<p>"
        + TABLE_REQUEST
        + "</p></aside>"
    )
