"""HTML view of acquisition coverage. Never infer article completeness from downloads."""

from html import escape
from collections import Counter
import json

LABELS = {
    "REJECTED": "已接收，验证未通过或格式超限",
    "UNAVAILABLE": "R 不可用",
    "attachment": "期刊附件",
    "statement": "数据声明",
    "explicit": "用户指定",
    "user": "用户补交",
    "size limit": "传输或解包超限，请提供拆分表格",
    "no supported tables": "未发现支持的表格，请导出 CSV 或 XLSX",
    "checksum mismatch": "文件校验不符，请核对仓库版本",
    "invalid delimited data": "表格内容无效",
    "local validation failed": "本地文件验证失败",
    "request or parse failed": "请求或解析失败",
    "Publisher": "期刊表格附件",
    "Direct": "指定直链",
    "Statement": "声明中的直链",
    "CONTROLLED": "受控访问",
    "NO_FILES": "未找到文件",
    "NO_STATEMENT": "未识别数据可用性声明",
    "RUN_METADATA_ONLY": "仅运行记录",
    "DUPLICATE_LINK": "重复链接",
    "DUPLICATE_CONTENT": "相同文件已去重",
    "OVERSIZE": "文件过大",
    "UNSUPPORTED": "非支持表格或仅有元数据",
    "BUDGET": "超出总量",
    "FILE_LIMIT": "文件数上限",
    "PAGE_LIMIT": "分页上限",
    "RECORD_LIMIT": "记录数上限",
    "PARSE_FAILED": "解析失败",
    "FETCH_FAILED": "下载失败",
    "AUTHOR_REQUEST": "部分材料需向作者申请",
    "NO_ELIGIBLE_VALUES": "未识别测量列",
    "SCREENED": "已筛查测量列",
    "HASH_MISMATCH": "文件缺失或哈希不符",
    "MISSING": "未取得",
    "PRIVATE": "未公开",
    "TRUNCATED": "返回记录可能截断",
    "OK": "完成",
    "FAILED": "失败",
    "NOT_RUN": "未运行",
    "VERSION_UNSPECIFIED": "未注明版本",
    "SEARCH_FAILED": "关联检索失败",
    "ARTICLE_FAILED": "论文页面读取失败",
    "LIST_FAILED": "文件清单获取失败",
    "UNSUPPORTED_DOI": "暂不支持该数据 DOI",
    "UNKNOWN_RECORD": "无法解析指定编号",
}


def label(s):
    if s in LABELS:
        return LABELS[s]
    first, _, rest = s.partition(" ")
    return LABELS.get(first, first) + (" " + rest if rest else "")


def attach(ledger, root):
    f = root / "work" / "acquisition.json"
    if not f.exists():
        return
    d = json.loads(f.read_text("utf8"))
    ledger["acquisition"] = d
    t = d["totals"]
    if (
        d["status"] != "PARSED"
        or d["r"] in ("FAILED", "UNAVAILABLE")
        or d["scan_status"] != "OK"
        or t["analysed"] != t["unique"]
        or any(i["state"] != "SCREENED" for i in d["expected"])
    ):
        track = ledger.setdefault("numeric_track", {})
        if track.get("status") != "UNAVAILABLE":
            track["status"] = "PARTIAL" if t["analysed"] else "UNAVAILABLE"
        track.setdefault(
            "reason",
            "数据获取或表格核验存在缺口。请提供尚缺的全部原始表格、样本键及统计输出。",
        )


def grid(headers, rows):
    def esc(v):
        return escape(str(v))

    return (
        '<div style="overflow:auto"><table style="width:100%;text-align:left;min-width:520px"><thead><tr>'
        + "".join("<th>" + esc(x) + "</th>" for x in headers)
        + "</tr></thead><tbody>"
        + "".join(
            "<tr>"
            + "".join(
                '<td style="padding:5px;overflow-wrap:anywhere">' + esc(v) + "</td>"
                for v in row
            )
            + "</tr>"
            for row in rows
        )
        + "</tbody></table></div>"
    )


def section(ledger, lite=False):
    d = ledger.get("acquisition")
    if not d:
        return ""
    t = d["totals"]
    report = ['<section id="data-acquisition"><h3>数据获取完整性</h3>']
    report.append(
        f"<p>去重后留存 <b>{int(t['unique'])}</b> 份表格文件，解析 {int(t['parsed'])} 份，{int(t['analysed'])} 份含可筛查测量列。测量列数值 {int(t['measurement'])} / 已读数值 {int(t['numeric'])}。R 尾数诊断 {escape(label(d['r']))}。</p>"
    )
    report.append(
        "<p>下表仅统计已发现的记录。公开附件、引用数据及原始记录可能重叠。独立文件按首次出现的来源计数，获得文件不代表已复现论文。</p>"
    )
    cov = d.get("coverage", {})
    if "possible" in cov:
        report.append(
            f"<p>同一数据集内候选列对 {int(cov['possible'])}，检查 {int(cov['considered'])}，实际比较 {int(cov['compared'])}。"
            + ("触发比较或线索数量上限，剩余部分未核验。" if d.get("capped") else "")
            + "</p>"
        )
    blocked = [
        r["dataset"]
        for r in d["records"]
        if any(n.startswith(("LIST_FAILED", "CONTROLLED")) for n in r["notes"])
    ]
    if blocked or any(
        x.startswith(("ARTICLE_FAILED", "PRIVATE", "SEARCH_FAILED"))
        for x in d["issues"]
    ):
        report.append(
            "<p><b>本轮自动访问受限</b>　"
            + escape("、".join(blocked) or "论文页面或关联检索")
            + "。无法确认相应记录的完整清单，相关图表仍待核验。下一轮可提供公开链接或获准分享的原始表格及图号映射。</p>"
        )
    if d["issues"]:
        report.append("<p>" + escape("；".join(map(label, d["issues"]))) + "</p>")
    if d.get("followup"):
        report.append(
            "<p>本轮离线复核保留此前访问失败记录。用户补交件单独标记，请确认来源与版本后再判断缺口是否补齐。</p>"
        )
    gaps = [
        [f["dataset"], f["name"], label(f.get("error") or f["status"])]
        for f in d["files"]
        if f["status"] in ("FETCH_FAILED", "PARSE_FAILED", "REJECTED")
        and not any(
            x.get("analysis") == "SCREENED"
            and x["name"] == f["name"]
            and x["dataset"] == f["dataset"]
            for x in d["files"]
        )
    ]
    if gaps:
        report.append(grid(["未取得或校验失败", "下一轮可补交文件", "原因"], gaps))
    rows = []
    for r in d["records"]:
        items = [f for f in d["files"] if f["dataset"] == r["dataset"]]
        reasons = Counter(
            label(f.get("analysis", f["status"]))
            for f in items
            if f.get("analysis") != "SCREENED"
        )
        notes = [label(x) for x in r["notes"]] + [
            f"{k} ×{v}" for k, v in reasons.items()
        ]
        rows.append(
            [
                label(r["dataset"]),
                label(r["via"])
                + (
                    " · 用户补交 " + str(r["supplements"])
                    if r.get("supplements")
                    else ""
                ),
                r["listed"] if r["listed"] is not None else "未知",
                sum(bool(f.get("received")) for f in items),
                sum("analysis" in f for f in items),
                sum("sheets_count" in f for f in items),
                sum(f.get("analysis") == "SCREENED" for f in items),
                " · ".join(notes) or "已列文件有测量列",
            ]
        )
    report.append(
        grid(
            ["来源", "依据", "列出", "接收", "留存", "解析", "筛查", "缺口或说明"], rows
        )
    )
    if d["expected"]:
        report.append(
            grid(
                ["预期材料", "来源", "文件", "执行状态"],
                [
                    [x["label"], x["dataset"], x["name"], label(x["state"])]
                    for x in d["expected"]
                ],
            )
        )
    else:
        report.append("<p>尚无独立的应交材料清单，全文原始数据完整率未知。</p>")
    if not lite:
        items = [
            [
                f["dataset"] + (" · 用户补交" if f.get("source") == "user" else ""),
                f["name"],
                label(f.get("analysis", f["status"])),
                f.get("measurement", "—"),
                f.get("error", f.get("sha256", "")[:12]),
            ]
            for f in d["files"][:200]
        ]
        report.append(
            "<details><summary>文件明细 · 最多 200 行，完整记录见 work/acquisition.json</summary>"
            + grid(["来源", "文件", "状态", "测量值", "失败原因或 SHA-256 前缀"], items)
            + "</details>"
        )
    report.append(
        "<p>请核对数据集版本、样本来源和图号映射。如自动访问受限或有缺失，相关数据未完成核验。下一轮可补交获准分享的全部相关原始表、去标识化样本键、处理记录及统计输出，或提供公开链接。请勿发送账号、密码或访问令牌。</p></section>"
    )
    return "".join(report)
