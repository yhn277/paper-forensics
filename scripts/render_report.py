#!/usr/bin/env python3
"""render_report.py — ledger.json → 单文件 HTML；先校验 schema，再 lint，后渲染。

为什么门禁放在渲染器里
----------------------
`redlines.md` 的 11 条检查如果只是文档，就等于没有。这里把它做成硬门禁：
缺 schema 必填键或 lint 有任何 FAIL → **不写 HTML**，退出码 2。
这样"出报告"这个动作本身就不可能绕过门禁。

2026-12-08 补的两处（COP1 阴性对照实测）：
  · 渲染前校验 `templates/ledger.schema.json` 的 required：实测 ledger 缺 `findings`
    键却照样吐出 1.6 MB 报告，字段漏写会静默通过（见 redlines.md D 节）。
  · lint 第 11 条「覆盖度守恒」：零结论时 1–10 号检查全是空集真值，
    8 个 slot 没跑也会被判 PASS；现在必须逐 slot 留痕并渲染覆盖度摘要。

用法
----
  python render_report.py --ledger runs/xxx/ledger.json --out-dir runs/xxx
  python render_report.py --ledger ... --lint-only
  python render_report.py --ledger ... --out-dir ... --no-embed   # 图片用相对路径
  python render_report.py --ledger ... --out-dir ... --issue-card # 额外出 issue-card.md

产物
----
  report-full.html   （默认）
  report-lite.html   （--lite 或默认都出）
  issue-card.md      （--issue-card）
"""

from __future__ import annotations

import argparse
import base64
import review
import acquisition_report
import hashlib
import html
import io
import json
import re
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL_ROOT = HERE.parent
TEMPLATE = SKILL_ROOT / "templates" / "report.html"
CSS_PATH = SKILL_ROOT / "assets" / "style.css"
SCHEMA_PATH = SKILL_ROOT / "templates" / "ledger.schema.json"

# G1.c / G1.d 命中标记：带这些标记的条目必须降级到 candidates[]（lint 第 4 条）
GUARD_STATUSES = {"SAME-SOURCE-ADJACENT", "KP-SATURATED", "OUT-OF-DOMAIN"}
TOOL_STATUSES = {"OK", "PARTIAL", "LOAD_FAILED", "NO_INPUT", "UNPARSED-DOMINANT"}
SKIP_STATUSES = {"UNAVAILABLE", "NO_CAPABILITY", "MISSING_ASSET", "OPTIONAL_MISSING", "PARTIAL"}
ALL_SLOT_STATUSES = {"RUN"} | SKIP_STATUSES

EVIDENCE_MAX_PX = 480     # 证据对照里内嵌图的长边上限（点开可看原图）
THUMB_MAX_PX = 360       # 候选缩略图的长边上限

SEV_CN = {"critical": "极高", "high": "高", "medium": "中", "low": "低"}
SEV_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}
SECTION_OF = {
    "image": "image", "image.duplicate": "image", "image.geometric": "image",
    "image.local_region": "image", "image.wb_band": "image",
    "image.channel_mislabel": "image", "image.splice": "image",
    "num": "data", "table": "data", "figure": "data",
}
DEFAULT_SECTIONS = [
    ("logic", "逻辑疑点"),
    ("image", "图片疑点"),
    ("data", "数据疑点"),
    ("other", "其他疑点"),
]

R1_PATTERNS = [
    r"不是一次简单的.{0,12}而是", r"不仅是.{0,12}更是", r"与其说.{0,12}不如说",
    r"从.{0,12}到.{0,12}的(跃迁|跨越|转变)",
    r"(标志着|意味着|折射出|昭示着|让我们看到)",
    r"为.{0,20}(奠定.{0,4}基础|提供.{0,6}范式|打开.{0,6}窗口)",
    r"(里程碑|重大突破|填补空白|首次实现)",
    r"(在当今.{0,10}背景下|随着.{0,20}的快速发展)",
    r"(值得关注的是|不难发现|显而易见|综上所述)",
]
QUAL_WORDS = ["造假", "篡改", "伪造", "捏造"]


# ------------------------------------------------------------------ 工具
def esc(s) -> str:
    return html.escape("" if s is None else str(s), quote=True)


def section_key(slot: str) -> str:
    if slot.startswith("logic"):
        return "logic"
    if slot.startswith("image"):
        return "image"
    if slot.startswith(("num", "table", "figure")):
        return "data"
    if slot.startswith(("ref", "pre")):
        return "logic" if slot.startswith("ref") else "other"
    return "other"


def sev_badge(sev: str) -> str:
    return f'<span class="sev sev-{esc(sev)}">{SEV_CN.get(sev, esc(sev))}</span>'


def text_of(ledger: dict) -> str:
    """把所有面向读者的文本拼起来，给 R1 扫描用。"""
    parts = [ledger.get("run", {}).get("paper", {}).get("title") or ""]
    for f in ledger.get("findings", []):
        for k in ("claim", "what_it_did", "why_suspicious"):
            parts.append(str(f.get(k) or ""))
        d = f.get("defense")
        if isinstance(d, dict):
            parts.extend(str(d.get(k) or "") for k in
                         ("expected_rebuttal", "hold_with", "cannot_answer"))
        elif d:
            # 类型写错（写成字符串）也要能扫到文本，不许让渲染器崩在 R1 上
            parts.append(str(d))
    for bucket in ("findings","candidates","manual_review","data_tables"):
        for row in ledger.get(bucket,[]):
            if row.get("review"):
                parts.append(json.dumps(row["review"],ensure_ascii=False))
    return "\n".join(parts)


# ------------------------------------------------------- schema 必填校验
def validate_schema(ledger: dict) -> list[str]:
    """渲染前的硬校验：缺必填键 / 类型不对 → 返回错误列表，调用方据此退出 2。

    只验 `required` 与容器类型，不引第三方 jsonschema（离线可跑）。
    `lint` 是渲染器回填产物，已从 required 移除，见 redlines.md D 节。
    """
    errs: list[str] = []
    try:
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    except Exception as e:
        return [f"读不到 schema：{SCHEMA_PATH.as_posix()}（{e}）"]

    for key in schema.get("required", []):
        if key not in ledger:
            errs.append(f"缺必填顶层键 `{key}`（0 条结论也要显式写 \"findings\": []）")
    for key in ("findings","candidates","slot_status","sections","manual_review","guard_events","data_tables","r_runs"):
        if key in ledger and not isinstance(ledger[key], list):
            errs.append(f"`{key}` 必须是数组，实际是 {type(ledger[key]).__name__}")

    if errs:
        return errs
    for key in ("findings","candidates","data_tables","manual_review","r_runs"):
        for i, row in enumerate(ledger.get(key, [])):
            if not isinstance(row,dict):
                errs.append(f"{key}[{i}] 必须为对象")
                continue
            rv=row.get("review",{})
            if "review" in row and (not isinstance(rv,dict) or not isinstance(rv.get("steps"),list)
                                    or not rv["steps"] or not all(isinstance(x,str) and x.strip() for x in rv["steps"])):
                errs.append(f"{key}[{i}].review.steps 必须为非空字符串数组")
    chain=ledger.get("logic_chain") or {}
    if not isinstance(chain,dict) or not isinstance(chain.get("weak_links",[]),list):
        return ["logic_chain.weak_links 必须是数组"]
    for w in chain.get("weak_links",[]):
        if isinstance(w,str):
            continue
        if not isinstance(w,dict) or not w.get("title"):
            errs.append("weak_links 对象必须有 title")
        elif "review" in w:
            rv=w["review"]
            if not isinstance(rv,dict) or not isinstance(rv.get("steps"),list) or not rv["steps"] or not all(isinstance(v,str) and v.strip() for v in rv["steps"]):
                errs.append("weak_links.review.steps 必须是非空字符串数组")
    if errs:
        return errs
    # 嵌套类型：写错要在 schema 阶段报清楚，不许让渲染器崩在 lint / 渲染里
    for i, f in enumerate(ledger.get("findings") or []):
        if not isinstance(f, dict):
            errs.append(f"`findings[{i}]` 必须是对象")
            continue
        d = f.get("defense")
        if d is not None and not isinstance(d, dict):
            errs.append(f"`findings[{i}].defense` 必须是对象"
                        f"（expected_rebuttal / hold_with / cannot_answer），实际是 {type(d).__name__}")
        if f.get("quant") is not None and not isinstance(f.get("quant"), list):
            errs.append(f"`findings[{i}].quant` 必须是数组")
    for i, c in enumerate(ledger.get("candidates") or []):
        if not isinstance(c, dict):
            errs.append(f"`candidates[{i}]` 必须是对象")

    run = ledger.get("run") or {}
    if not isinstance(run, dict):
        errs.append("`run` 必须是对象")
    else:
        for key in ("run_id", "mode", "paper", "started_at", "env"):
            if key not in run:
                errs.append(f"`run` 缺必填键 `{key}`")
    return errs


# ------------------------------------------------------------------ lint
def lint(ledger: dict, html_text: str | None = None) -> dict:
    items: list[dict] = []
    findings = ledger.get("findings", []) or []
    cands = ledger.get("candidates", []) or []

    def add(no, name, ok, detail, level="FAIL"):
        items.append({"no": no, "name": name, "status": "PASS" if ok else level, "detail": detail})

    # 1 定量证据
    bad = [f.get("id") for f in findings
           if not f.get("quant") or any(not all(k in q for k in ("name", "value", "threshold"))
                                        for q in f.get("quant", []))]
    add(1, "每条 finding 带定量证据（数值+阈值）", not bad,
        "全部合规" if not bad else f"缺定量证据：{', '.join(map(str, bad))}")

    # 2 升格合规
    bad = []
    for f in findings:
        if f.get("status") == "确认":
            if f.get("upgrade_basis") not in ("repeat_source", "author_admitted", "raw_metadata") \
                    or not f.get("upgrade_evidence"):
                bad.append(f.get("id"))
    add(2, "写“确认”必须满足三种升格情形之一", not bad,
        "全部为疑似" if not findings else ("全部合规" if not bad else f"应改回疑似：{', '.join(map(str, bad))}"))

    # 3 数组隔离
    l1 = [f.get("id") for f in findings if f.get("evidence_level") == "L1"]
    overlap = set(f.get("id") for f in findings) & set(c.get("id") for c in cands)
    add(3, "L1 不进 findings；candidates 与 findings 不重叠", not l1 and not overlap,
        ("L1 混入 findings：" + ", ".join(map(str, l1))) if l1 else
        ("id 重叠：" + ", ".join(sorted(map(str, overlap)))) if overlap else "隔离成立")

    # 4 kp + 平坦度 + 守卫状态 + 存疑标签
    bad = []
    for f in findings:
        ev = f.get("evidence") or {}
        # G1.c / G1.d 命中的条目不许出现在 findings[]（须降级到 candidates[]）
        if ev.get("guard_status") in GUARD_STATUSES:
            bad.append(f"{f.get('id')}(guard_status={ev['guard_status']}，须降级到 candidates[])")
        # G5：调用没跑成的条目不许进 findings[]（tool_status 可选，但写了就必须是 OK）
        ts = ev.get("tool_status")
        if ts is not None and ts not in TOOL_STATUSES:
            bad.append(f"{f.get('id')}(tool_status={ts} 不在枚举内)")
        elif ts not in (None, "OK"):
            bad.append(f"{f.get('id')}(tool_status={ts}，该次调用未跑成，不得进 findings[])")
        if not str(f.get("slot", "")).startswith("image."):
            continue
        kp = ev.get("kp")
        tool = str((f.get("skill") or {}).get("tool") or "").lower()
        if not isinstance(kp, int):
            bad.append(f"{f.get('id')}(缺 kp)")
        elif kp < 50:
            ok = (ev.get("kp_status") == "NO-DISCRIMINATIVE-POWER"
                  and "orb" not in tool and "orient" not in ev)
            if not ok:
                bad.append(f"{f.get('id')}(kp={kp} 但未按守卫边界标注)")
        if str(f.get("slot")) in ("image.duplicate", "image.local_region"):
            std, lv = ev.get("flatness_std"), ev.get("flatness_levels")
            if not isinstance(std, (int, float)) or std < 3 \
                    or not isinstance(lv, int) or lv < 5:
                bad.append(f"{f.get('id')}(平坦度未达线 std={std}, levels={lv})")
        if isinstance(kp, int) and (kp < 150 or ev.get("kp_status")) \
                and not f.get("human_judgement_required"):
            bad.append(f"{f.get('id')}(kp={kp}，缺 human_judgement_required 标签)")
    add(4, "image.* 带 kp/平坦度/守卫状态；kp<150 挂“存疑”标签", not bad,
        "无 image finding" if not any(str(f.get("slot", "")).startswith("image.") for f in findings)
        else ("全部合规" if not bad else "不合规：" + ", ".join(bad)))

    # 5 外部工具标注
    bad = [f.get("id") for f in findings
           if (f.get("skill") or {}).get("kind") == "external"
           and (f.get("skill") or {}).get("invocation") != "manual_run"]
    add(5, "external 工具标 manual_run", not bad,
        "无 external" if not any((f.get("skill") or {}).get("kind") == "external" for f in findings)
        else ("全部合规" if not bad else "缺 manual_run：" + ", ".join(map(str, bad))))

    # 6 lite 定性词
    bad = []
    for f in findings:
        blob = " ".join(str(f.get(k) or "") for k in ("claim", "why_suspicious"))
        has_qual = any(w in blob for w in QUAL_WORDS)
        confirmed = "确认" in blob and f.get("status") != "确认"
        if (has_qual or confirmed) and not (f.get("evidence_level") == "L3" and f.get("upgrade_basis")):
            bad.append(f.get("id"))
    add(6, "定性词必须有 L3 + 升格依据", not bad,
        "无定性词" if not bad and not findings else ("全部合规" if not bad else
        "需删词或降级：" + ", ".join(map(str, bad))), level="FAIL")

    # 8 结论有据（放在 7 前算，因为 7 依赖文本改写）
    ev_re = re.compile(r"(\d)|((Fig|Table|图|表)\s*[0-9A-Za-z])|([np]\s*=)|(doi|et al)", re.I)
    bad = [f.get("id") for f in findings
           if not ev_re.search(str(f.get("claim") or "") + str(f.get("why_suspicious") or ""))]
    add(8, "结论句含数值/图表号/条件/文献之一", not bad,
        "全部合规" if not bad else "缺证据指针：" + ", ".join(map(str, bad)))

    # 7 R1 黑名单
    t = text_of(ledger)
    hits, hit_pat = 0, []
    for p in R1_PATTERNS:
        n = len(re.findall(p, t))
        if n:
            hits += n
            hit_pat.append(f"{p}×{n}")
    add(7, "R1 黑名单零命中", hits == 0,
        f"命中 {hits} 处" + ("：" + "; ".join(hit_pat) if hit_pat else ""))

    # 9 零外链（渲染后检查）
    if html_text is not None:
        stripped = re.sub(r"<pre[\s\S]*?</pre>", "", html_text)
        stripped = re.sub(r"<code[\s\S]*?</code>", "", stripped)
        ext = re.findall(r'(?:src|href)\s*=\s*["\'](?:https?:)?//', stripped, re.I)
        ext += re.findall(r"<link\b", stripped, re.I)
        ext += re.findall(r"<script[^>]+src", stripped, re.I)
        add(9, "HTML 无外链 / 无 CDN", not ext, "无外链" if not ext else f"发现 {len(ext)} 处外链")
    else:
        add(9, "HTML 无外链 / 无 CDN", True, "渲染前跳过（由 --lint-only 之外调用时复检）", level="WARN")

    # 10 标注分离
    bad = []
    for f in findings:
        imgs = f.get("images") or {}
        orig, ann = imgs.get("original"), imgs.get("annotated")
        if orig and ann and Path(str(ann)) == Path(str(orig)):
            bad.append(f"{f.get('id')}(标注写回原图)")
        if f.get("annotations") and not orig:
            bad.append(f"{f.get('id')}(有标注无原图)")
    add(10, "标注为叠加层，原图未被改写", not bad,
        "无图片项" if not any((f.get("images") or {}).get("original") for f in findings)
        else ("全部合规" if not bad else "不合规：" + ", ".join(bad)))

    # 11 覆盖度守恒与降级留痕（2026-12-08；零结论时这一条才是真门禁）
    counts = ledger.get("counts") or {}
    planned, run_n, skip_n = (counts.get(k) for k in ("slots_planned", "slots_run", "slots_skipped"))
    ss = ledger.get("slot_status") or []
    degraded = (ledger.get("run") or {}).get("degraded") or []
    cov_bad: list[str] = []
    cov_notes: list[str] = []
    if all(isinstance(x, int) for x in (planned, run_n, skip_n)) and run_n + skip_n != planned:
        cov_bad.append(f"counts 不守恒：{run_n}+{skip_n} != {planned}")
    if isinstance(skip_n, int) and skip_n > 0 and not ss and not degraded:
        cov_bad.append("slots_skipped>0 但既无 slot_status[] 也无 run.degraded[]（静默跳过）")
    if ss:
        if isinstance(planned, int) and len(ss) != planned:
            cov_bad.append(f"slot_status 条数 {len(ss)} != slots_planned {planned}")
        names = [str(it.get("slot") or "").strip() for it in ss if isinstance(it, dict)]
        if not all(names) or len(set(names)) != len(names):
            cov_bad.append("slot 为空或重复")
        actual = sum(isinstance(it, dict) and it.get("status") == "RUN" for it in ss)
        if run_n != actual or skip_n != len(ss)-actual:
            cov_bad.append(f"逐项 RUN={actual}，与 counts 不符")
        for item in ss:
            if not isinstance(item, dict):
                cov_bad.append("slot_status 条目不是对象")
                continue
            st = item.get("status")
            if st not in ALL_SLOT_STATUSES:
                cov_bad.append(f"{item.get('slot')}: 非法 status {st}")
            elif st in SKIP_STATUSES and not str(item.get("reason") or "").strip():
                cov_bad.append(f"{item.get('slot')}: {st} 缺 reason")
        cov_notes.append(f"slot_status {len(ss)} 条逐 slot 留痕")
    elif degraded:
        cov_notes.append("仅有 run.degraded[] 散文留痕（建议补 slot_status[]）")
    if not findings and isinstance(skip_n, int) and skip_n > 0:
        cov_notes.append(f"0 条 L2 结论 + {skip_n} 个 slot 未完整执行 → 覆盖度摘要必渲染")
    add(11, "覆盖度守恒与降级留痕（零结论时防静默跳过）", not cov_bad,
        ("；".join(cov_notes) or "无降级项") if not cov_bad else "不合规：" + "; ".join(cov_bad))

    order = [11, 1, 3, 4, 2, 5, 8, 6, 7, 9, 10]
    items.sort(key=lambda x: order.index(x["no"]))
    verdict = "PASS" if all(i["status"] != "FAIL" for i in items) else "FAIL"
    return {"ran_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "items": items, "r1_hits": hits, "verdict": verdict,
            "findings_empty": not findings}


def print_lint(res: dict) -> None:
    if res.get("findings_empty"):
        print("注：findings 为空时，第 1–10 条是空集真值——PASS 只说明没有条目违反，"
              "不代表查过；真正在查覆盖度的是第 11 条。")
    print(f"{'#':<3}{'检查':<44}{'结果':<8}说明")
    print("-" * 110)
    for i in res["items"]:
        print(f"{i['no']:<3}{i['name']:<44}{i['status']:<8}{i['detail']}")
    print("-" * 110)
    print(f"lint 判定：{res['verdict']}（R1 命中 {res['r1_hits']} 处）")


# ------------------------------------------------------------------ 渲染
def resolve_img(p: str, base: Path) -> Path | None:
    if not p:
        return None
    q = Path(p)
    for cand in ([q] if q.is_absolute() else [base / q, base / ".." / q, SKILL_ROOT / q]):
        if cand.is_file():
            return cand.resolve()
    return None


def img_tag(src: Path, embed: bool, max_px: int | None = None, quality: int = 82) -> str:
    """内嵌图片；给了 `max_px` 就先降采样再编码成 JPEG。

    为什么降：一篇论文几十组对照，原图直接 base64 能把报告推到几 MB——
    翻页卡、发邮件发不出去，读者也不需要在这个页面里数像素。
    页面里只要能看清"是不是同一块"，真要看原始像素就点开原图（本地文件，不经过报告）。
    """
    if not embed:
        return src.as_posix()
    if max_px and src.suffix.lower() in {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"}:
        try:
            from PIL import Image
            im = Image.open(src)
            if max(im.size) > max_px:
                im.thumbnail((max_px, max_px), Image.LANCZOS)
            if im.mode in ("RGBA", "LA", "P"):
                rgba = im.convert("RGBA")
                bg = Image.new("RGB", rgba.size, (255, 255, 255))
                bg.paste(rgba, mask=rgba.split()[-1])
                im = bg
            else:
                im = im.convert("RGB")
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=quality, optimize=True)
            return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
        except Exception:
            pass          # 读不了就退回原字节：宁可大一点，也不要坏图
    mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".tif": "image/tiff", ".tiff": "image/tiff", ".svg": "image/svg+xml"}.get(
        src.suffix.lower(), "application/octet-stream")
    b64 = base64.b64encode(src.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def svg_overlay(anns: list[dict], w: int, h: int) -> str:
    if not anns or not w or not h:
        return ""
    sw = max(2, round(w / 320))
    fs = max(12, w // 48)

    def label_svg(x: float, y: float, text: str) -> str:
        """标签带白色底衬：荧光图/噪声背景上裸文字读不清（实测）。"""
        tw = max(24, len(text) * fs * 0.62 + 8)
        return (f'<rect x="{x}" y="{y - fs - 4}" width="{tw}" height="{fs + 6}" '
                f'fill="#ffffff" fill-opacity="0.88" stroke="none"/>'
                f'<text x="{x + 3}" y="{y - 4}" fill="#1f5fbf" font-size="{fs}" '
                f'font-family="sans-serif">{text}</text>')

    parts = [f'<svg class="overlay" viewBox="0 0 {w} {h}" preserveAspectRatio="none">']
    for a in anns:
        t = a.get("type")
        label = esc(a.get("label") or "")
        if t == "box":
            parts.append(f'<rect x="{a.get("x",0)}" y="{a.get("y",0)}" width="{a.get("w",0)}" '
                         f'height="{a.get("h",0)}" fill="none" stroke="#1f5fbf" stroke-width="{sw}"/>')
            if label:
                parts.append(label_svg(a.get("x", 0), max(fs + 6, a.get("y", 0) - 6), label))
        elif t == "circle":
            parts.append(f'<ellipse cx="{a.get("x",0)}" cy="{a.get("y",0)}" rx="{a.get("w",0)/2}" '
                         f'ry="{a.get("h",0)/2}" fill="none" stroke="#1f5fbf" stroke-width="{sw}"/>')
        elif t == "arrow":
            x1, y1, x2, y2 = (a.get(k, 0) for k in ("x1", "y1", "x2", "y2"))
            parts.append(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="#1f5fbf" '
                         f'stroke-width="{sw}" marker-end="url(#ah)"/>')
        elif t == "label":
            parts.append(label_svg(a.get("x", 0), max(fs + 6, a.get("y", 0)), label))
    parts.append('<defs><marker id="ah" markerWidth="8" markerHeight="8" refX="6" refY="3" '
                 'orient="auto"><path d="M0,0 L6,3 L0,6 Z" fill="#1f5fbf"/></marker></defs></svg>')
    return "".join(parts)


def render_figure(f: dict, base: Path, embed: bool) -> str:
    imgs = f.get("images") or {}
    src = resolve_img(imgs.get("original") or "", base)
    if not src:
        return ""
    w, h = imgs.get("width"), imgs.get("height")
    if not (w and h):
        try:
            from PIL import Image
            with Image.open(src) as im:
                w, h = im.size
        except Exception:
            w = h = 0
    fid = f.get("id")
    url = img_tag(src, embed)
    overlay = svg_overlay(f.get("annotations") or [], int(w or 0), int(h or 0))
    tools = ""
    if overlay:
        tools = (f'<div class="annot-tools" data-for="{esc(fid)}">'
                 f'<button data-mode="ann" aria-pressed="true">标注图</button> '
                 f'<button data-mode="orig" aria-pressed="false">原图</button>'
                 f'<span style="color:#6b675f"> 蓝色为本次标注（叠加层），原图未改动</span></div>')
    return (f'<figure class="annot" data-fid="{esc(fid)}">'
            f'<img src="{url}" alt="{esc(f.get("claim"))}" loading="lazy">'
            f'{overlay}</figure>{tools}')


def render_source(f: dict, base: Path, embed: bool) -> str:
    s = f.get("source") or {}
    kind = s.get("kind")
    if kind == "text" and s.get("text"):
        txt = esc(s["text"])
        hl = s.get("highlight")
        if hl:
            txt = txt.replace(esc(hl), f"<mark>{esc(hl)}</mark>")
        return f'<blockquote class="src">{txt}</blockquote>'
    if kind == "table" and s.get("rows"):
        head = "".join(f"<th>{esc(c)}</th>" for c in s.get("headers", []))
        rows = []
        for ri, row in enumerate(s["rows"]):
            cells = []
            for ci, c in enumerate(row):
                hit = f"{ri}:{ci}" in (s.get("hit_cells") or []) or ci in (s.get("hit_cols") or [])
                cells.append(f'<td class="{"hit" if hit else ""}">{esc(c)}</td>')
            rows.append("<tr>" + "".join(cells) + "</tr>")
        return f'<table class="data"><thead><tr>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table>'
    if kind == "image":
        return render_figure(f, base, embed)
    fig = render_figure(f, base, embed)
    return fig or '<div class="empty">原始材料未随附（材料未提供）。</div>'


def needs_flag(f: dict) -> bool:
    """假安全感判定：命中即挂（存疑，需人工判断）。

    四条任一即为真：
      1. ledger 显式写了 human_judgement_required；
      2. evidence.kp_status == NO-DISCRIMINATIVE-POWER；
      3. image.* 的 kp 落在 50–150 黄区（结论能用，但弱纹理可能漏检）；
      4. evidence.guard_status 命中 G1.c / G1.d（同源相邻切片 / kp 饱和 / 越域）；
      5. evidence.tool_status 非 OK（G5：调用没跑成，结论不可用）。
    原则是"宁可错杀"：标了不影响结论，漏标会让读者高估证据。
    """
    ev = f.get("evidence") or {}
    kp = ev.get("kp")
    return bool(
        f.get("human_judgement_required")
        or ev.get("kp_status") == "NO-DISCRIMINATIVE-POWER"
        or ev.get("guard_status") in GUARD_STATUSES
        or ev.get("tool_status") not in (None, "OK")
        or (isinstance(kp, int) and kp < 150)
    )


def flag_badge() -> str:
    return '<span class="flag" title="本条的检测方法有已知漏检特性，请结合原图自行判断">存疑，需人工判断</span>'


def render_finding(f: dict, base: Path, embed: bool) -> str:
    fid = esc(f.get("id"))
    sev = f.get("severity", "medium")
    quant_rows = "".join(
        f"<tr><td>{esc(q.get('name'))}</td><td>{esc(q.get('value'))}"
        f"{(' ' + esc(q.get('unit'))) if q.get('unit') else ''}</td>"
        f"<td>{esc(q.get('threshold'))}</td></tr>"
        for q in (f.get("quant") or []))
    det = f.get("details") or {}
    skill = f.get("skill") or {}
    defense = f.get("defense") or {}
    path_id = esc(skill.get("path_id"))
    cmd = skill.get("command") or ""

    probe_subs = []
    if det.get("params"):
        probe_subs.append(("参数", f"<pre>{esc(json.dumps(det['params'], ensure_ascii=False, indent=2))}</pre>"))
    if det.get("raw_output"):
        probe_subs.append(("原始输出", f"<pre>{esc(det['raw_output'])}</pre>"))
    if det.get("compare_image"):
        p = resolve_img(det["compare_image"], base)
        if p:
            probe_subs.append(("比对图", f'<img src="{img_tag(p, embed, 900)}" alt="比对图" '
                                        f'style="max-width:100%;border:1px solid #e3ddd1">'))
    kp = (f.get("evidence") or {}).get("kp")
    if kp is not None:
        note = det.get("kp_note") or ""
        probe_subs.append(("kp 与守卫",
                           f"<p>逐图 kp：<strong>{esc(kp)}</strong>（硬线 {50}）</p>"
                           f"<p>{esc(note)}</p>" if note else
                           f"<p>逐图 kp：<strong>{esc(kp)}</strong>（硬线 50；≥50 才有判别力）</p>"))
    subs_html = "".join(
        f'<details class="sub"><summary>{esc(t)}</summary><div class="sub-body">{v}</div></details>'
        for t, v in probe_subs) or '<div class="sub-body">无附加实测数据。</div>'

    # 数值类 finding 自带逐行对照：把它们直接摆在结论旁边，读者不必翻别处
    tdata = f.get("table") if isinstance(f.get("table"), dict) else {}
    tbl_html = ""
    if _table_html(tdata):
        cap = str(tdata.get("caption") or "").strip()
        tbl_html = ('<div class="block"><div class="label">逐行对照（相等格标红）</div>'
                    + _table_html(tdata)
                    + (f'<div class="chapter-note">{esc(cap)}</div>' if cap else "")
                    + "</div>")

    return f"""
<article class="finding" id="{fid}">
  <h3><span class="fid">{fid} · {esc(f.get('evidence_level'))}</span>{esc(f.get('claim'))}{sev_badge(sev)}{flag_badge() if needs_flag(f) else ''}</h3>

  <div class="block"><div class="label">原始材料</div>{render_source(f, base, embed)}</div>

  {tbl_html}

  <div class="block"><div class="label">使用的 skill</div>
    <p>{esc(skill.get('name'))} · <code>{esc(skill.get('tool'))}</code>
    <span style="color:#6b675f">（路径 id：{path_id}，实际路径见 paths.yaml）</span></p>
    {f'<pre>{esc(cmd)}</pre>' if cmd else ''}
  </div>

  <div class="block"><div class="label">skill 做了什么</div><p>{esc(f.get('what_it_did'))}</p></div>

  <div class="block"><div class="label">判定为疑点的原因</div>
    <p>{esc(f.get('why_suspicious'))}</p>
    <table class="data"><thead><tr><th>指标</th><th>数值</th><th>阈值</th></tr></thead>
    <tbody>{quant_rows}</tbody></table>
  </div>

  <details class="probe">
    <summary>【实测】</summary>
    <div class="probe-body">{subs_html}</div>
  </details>

  <div class="block" style="margin-top:14px"><div class="label">预期反驳 / 我拿什么顶 / 我在哪失效</div>
    <table class="data"><tbody>
      <tr><th style="width:110px">作者会说</th><td>{esc(defense.get('expected_rebuttal'))}</td></tr>
      <tr><th>我拿什么顶</th><td>{esc(defense.get('hold_with'))}</td></tr>
      <tr><th>我在哪失效</th><td>{esc(defense.get('cannot_answer'))}</td></tr>
    </tbody></table>
  </div>
  {review.actions(f, section_key(f.get("slot","")))}
</article>"""


def review_cases(ledger, key, base, embed):
    cards = []
    if key=="logic":
        for index,w in enumerate((ledger.get("logic_chain") or {}).get("weak_links",[]),1):
            row=w if isinstance(w,dict) else {"title":w}
            cards.append(f'<article class="pf-case" id="weak-{index}"><h3>待核环节 · '+esc(row.get("title"))+'</h3>'+review.actions(row,key)+'</article>')
    for index,raw in enumerate(ledger.get("manual_review") or [],1):
        m=_norm_manual(raw)
        if section_key(m.get("slot") or "other")!=key or m.get("pair"):
            continue
        imgs=""
        for im in m.get("images") or []:
            src=resolve_img(im.get("path"),base)
            if src:
                imgs+=f'<img src="{img_tag(src,embed,900)}" alt="{esc(im.get("caption"))}">'
        cards.append(f'<article class="pf-case" id="manual-{index}"><h3>待核材料 · '+esc(m.get("title") or m.get("slot"))+'</h3><p>'+esc(m.get("reason"))+'</p>'+imgs+review.actions(m,key)+'</article>')
    if key!="image":
        for c in ledger.get("candidates",[]):
            if section_key(c.get("slot",""))==key and not c.get("table") and not c.get("pair"):
                cards.append(f'<article class="pf-case"><h3>待核线索 · {esc(c.get("id"))}</h3><p>{esc(c.get("note"))}</p>'+review.actions(c,key)+'</article>')
    if key=="image":
        cards.append(render_evidence(ledger,base,embed))
        for c in ledger.get("candidates",[]):
            if not c.get("pair") and c.get("slot","").startswith("image.") and (c.get("images") or c.get("review")):
                pics="".join(f'<img src="{img_tag(src,embed,None if c.get("source")=="blot" else 640)}" alt="{esc(im.get("caption"))}">' for im in c.get("images",[]) if (src:=resolve_img(im.get("path"),base)))
                cards.append(f'<article class="pf-case" id="case-{esc(c.get("id"))}"><h3>候选 · {esc(c.get("id"))}</h3><p>{esc(c.get("note"))}</p>'+pics+review.actions(c,key)+'</article>')
    return "".join(cards)


def render_sections(ledger: dict, base: Path, embed: bool) -> str:
    findings = ledger.get("findings", []) or []
    declared = {s.get("key"): s for s in (ledger.get("sections") or [])}
    out = []
    for key, title in DEFAULT_SECTIONS:
        items = [f for f in findings if section_key(str(f.get("slot", ""))) == key]
        note = (declared.get(key) or {}).get("empty_note")
        # 数值类线索（源数据逐行一致）归这一节，不另开「证据对照」
        extra = render_data_tables(ledger) if key == "data" else ""
        if key=="data":
            extra=acquisition_report.section(ledger)+review.numeric_notice(ledger,detail=True)+review.r_summary(ledger)+extra
        if items:
            body = "".join(render_finding(f, base, embed) for f in
                           sorted(items, key=lambda x: SEV_ORDER.get(x.get("severity"), 9)))
            note_html = f'<div class="chapter-note">{esc(note)}</div>' if note else ""
        elif extra:
            body = ""
            note_html = ""
        else:
            body = ""
            note_html = (f'<div class="empty">{esc(note)}</div>' if note else
                         '<div class="empty">无。本分节未检出达到 L2 的疑点；'
                         '这不等于“已排除”，检查范围见页脚环境与能力声明。</div>')
        if key=="data" and ledger.get("data_tables"):
            note_html = ('<div class="chapter-note">数据线索须结合原始记录复查。提供逐行数据时，'
                         '两侧并排、相等格标红，可自行核对，不必相信任何结论。</div>')
        out.append(f'<section class="chapter" id="sec-{key}"><h2>{esc(title)}</h2>'
                   f'{note_html}{body}{extra}{review_cases(ledger,key,base,embed)}</section>')
    return "\n".join(out)


def _norm_manual(m: dict) -> dict:
    """人工复查条目归一化：执行者常写 item / why / how，渲染器要 id / slot / reason / checklist。

    字段名对不上时旧代码照样渲染卡片，结果是「标题空、理由空、清单空」的三张空卡
    （2026-12-11 的 v1.7.0 实测）。这里只统一形状，不补内容——没写就是没写，
    由调用方决定要不要显示。
    """
    if not isinstance(m, dict):
        return {}
    title = str(m.get("title") or m.get("item") or "").strip()
    reason = str(m.get("reason") or m.get("why") or "").strip()
    how = m["how"] if m.get("how") is not None else m.get("checklist")
    if isinstance(how, str):
        how = [how]
    out = dict(m)
    out["id"] = str(m.get("id") or "").strip()
    out["title"] = title
    out["slot"] = str(m.get("slot") or title).strip()
    out["reason"] = reason
    out["checklist"] = [str(x).strip() for x in (how or []) if str(x).strip()]
    return out


def _table_html(t: dict, cap: int = 30) -> str:
    """逐行对照表：`hit_cells` 里的 "行:列" 标红；超过 cap 行只显示前 cap 行。"""
    rows = (t or {}).get("rows") or []
    if not rows:
        return ""
    heads = "".join(f"<th>{esc(c)}</th>" for c in (t.get("headers") or []))
    hit = {str(x) for x in (t.get("hit_cells") or [])}
    body = []
    for ri, row in enumerate(rows[:cap]):
        tds = []
        for ci, cell in enumerate(row):
            cls = ' class="hit"' if f"{ri}:{ci}" in hit else ""
            tds.append(f"<td{cls}>{esc(cell)}</td>")
        body.append("<tr>" + "".join(tds) + "</tr>")
    more = (f'<div class="chapter-note">整表 {len(rows)} 行，这里显示前 {cap} 行。</div>'
            if len(rows) > cap else "")
    return (f'<table class="zoom"><thead><tr>{heads}</tr></thead>'
            f'<tbody>{"".join(body)}</tbody></table>{more}')


def render_data_tables(ledger: dict) -> str:
    """数据疑点里的「逐行对照」卡：数值完全一致的那两列并排摆出来，相等格标红。

    来源统一（都是通用形状，不针对某篇论文的某个图号）：
      - `ledger["data_tables"][]`：`attach_evidence.py` 从 `work/source_scan.json` 生成
      - `candidates[]` 里 `num.*` / `table.*` 且自带 `table` 的条目
    没有表就不出这一节——不占版面，也不写「无」。
    """
    views: list[dict] = []
    for t in (ledger.get("data_tables") or []):
        if isinstance(t, dict):
            views.append(t)
    for c in (ledger.get("candidates") or []):
        if not str(c.get("slot") or "").startswith(("num.", "table.")):
            continue
        if isinstance(c.get("table"), dict) and c["table"].get("rows"):
            views.append({**c["table"],"claim":c.get("claim") or c.get("note"),"review":c.get("review")})

    cards: list[str] = []
    seen: set = set()
    for t in views:
        if not (t.get("rows") or t.get("claim")):
            continue
        key = json.dumps(t,sort_keys=True,ensure_ascii=False)
        if key in seen:
            continue
        seen.add(key)
        claim = str(t.get("claim") or "").strip() or "源数据两列数值逐行一致"
        note = str(t.get("note") or t.get("caption") or "").strip()
        n = len(cards) + 1
        cards.append(
            f'<article class="data-fact" id="DT-{n}">'
            f'<h3><span class="fid">DT-{n} · 待核线索</span>{esc(claim)}</h3>'
            + (f'<div class="chapter-note">{esc(note)}</div>' if note else "")
            + (_table_html(t) if t.get("rows") else "")
            + review.actions(t,"data")
            + "</article>")
    return "".join(cards)


ORIENT_CN = {"same": "同向", "mirror": "镜像翻转"}


def _fig_label(s: dict) -> str:
    """A/B 侧标签：图号 · 页 · 面板 · 坐标（有就写，缺就略）。"""
    fig = str(s.get("figure") or "").strip()
    m = re.match(r"^(ED)?Fig[_ ]?(\d+)$", fig)
    if m:
        fig = f"{'ED ' if m.group(1) else ''}Fig {m.group(2)}"
    parts = [fig or "图号未定"]
    if s.get("page"):
        parts.append(f"p.{s['page']}")
    if s.get("panel"):
        parts.append(f"面板 {s['panel']}")
    if s.get("box"):
        parts.append(f"坐标 {s['box']}")
    return " · ".join(parts)


def render_evidence(ledger: dict, base: Path, embed: bool) -> str:
    """证据对照：只放**图片**的 A/B 两处对号。

    数值类对照表已经进「数据疑点」（`render_data_tables`）——同一批数字不该在两个地方出现。
    判断只看 `pair` 与 slot 前缀，不看具体图号，任何论文同一套逻辑。
    """
    items = []
    for bucket in ("findings", "candidates", "manual_review"):
        for it in (ledger.get(bucket) or []):
            if not it.get("pair"):
                continue
            if str(it.get("slot") or "").startswith(("num.", "table.")):
                continue          # 数值类不在这里重复
            items.append(it)
    if not items:
        return ""
    cards = []
    for it in items:
        p = it["pair"]
        a, b = p.get("a") or {}, p.get("b") or {}
        sa, sb = resolve_img(a.get("path") or "", base), resolve_img(b.get("path") or "", base)
        title = " · ".join(x for x in (str(it.get("id") or ""), str(it.get("slot") or "")) if x)
        anchor="case-"+esc(it.get("id") or str(len(cards)+1))
        label="候选 · 不构成疑点" if it in (ledger.get("candidates") or []) else "证据对照"
        task=review.actions(it,"image") if it not in (ledger.get("findings") or []) else ""
        spatial=it.get("spatial") or {}
        plot=resolve_img(spatial.get("plot"),base)
        if spatial and not plot:
            task=f'<p>空间复核未生成定位图 · {esc(spatial.get("status"))}</p>'+task
        if plot:
            task=(f'<p>空间复核 · {esc(spatial.get("status"))} · 双向互选 {esc(spatial.get("mutual"))} · 几何内点 {esc(spatial.get("inliers"))}。绿色连线表示内点，橙色表示其余互选点。仅供定位。</p>'
                  f'<img class="pf-match" src="{img_tag(plot,embed,1500)}" alt="空间匹配点对照">'+task)
        if not (sa and sb):
            miss = "、".join([x for x, ok in (("A", sa), ("B", sb)) if not ok])
            cards.append(f'<div class="evi" id="{anchor}"><div class="evi-head">'
                         f'<span class="evi-title">{esc(title)}</span>'
                         f'<span class="evi-metric">{esc(miss)} 侧图像未取到，无法并排复核</span>'
                         f'</div>{task}</div>')
            continue
        m, aux = p.get("metric") or {}, p.get("aux") or {}
        def link(src):
            return img_tag(src,True) if embed else src.as_uri()

        bits = []
        if m.get("name"):
            bits.append(f'{esc(m["name"])} <b>{esc(m.get("value"))}</b>'
                        + (f' 阈值 {esc(m.get("threshold"))}' if m.get("threshold") else ""))
        for k, lb in (("matches", "ORB 匹配"), ("kp_a", "kp_A"), ("kp_b", "kp_B")):
            if aux.get(k) not in (None, ""):
                bits.append(f"{lb} <b>{esc(aux[k])}</b>")
        if aux.get("orient") not in (None, ""):
            bits.append(f'方向 <b>{esc(ORIENT_CN.get(str(aux["orient"]), aux["orient"]))}</b>')
        note = it.get("note") or it.get("reason") or p.get("note") or ""
        cards.append(
            f'<div class="evi" id="{anchor}"><div class="evi-head"><span class="evi-title">{label} · {esc(title)}</span>'
            f'<span class="evi-metric">A ↔ B · ' + (" · ".join(bits) or "无分值") + "</span></div>"
            f'<div class="evi-grid">'
            f'<figure class="evi-side a"><span class="side-tag">A</span>'
            f'<a href="{link(sa)}" download="{esc(sa.name)}" title="保存原始切块">'
            f'<img src="{img_tag(sa, embed, EVIDENCE_MAX_PX)}" alt="{esc(_fig_label(a))}" loading="lazy"></a>'
            f"<figcaption>{esc(_fig_label(a))}</figcaption></figure>"
            f'<figure class="evi-side b"><span class="side-tag">B</span>'
            f'<a href="{link(sb)}" download="{esc(sb.name)}" title="保存原始切块">'
            f'<img src="{img_tag(sb, embed, EVIDENCE_MAX_PX)}" alt="{esc(_fig_label(b))}" loading="lazy"></a>'
            f"<figcaption>{esc(_fig_label(b))}</figcaption></figure>"
            f"</div>"
            + (f'<div class="evi-foot">{esc(note)}</div>' if note else "")
            + task + "</div>")
    return ('<div id="sec-evidence"><h3>图片对照与复查</h3><p>点击 A 或 B 保存原始切块。匹配分数仅用于筛查。</p>' + "".join(cards) + '</div>')


def _panel_short(cap: str) -> str:
    m = re.search(r"(_panel_\d+)", cap or "")
    return m.group(1).lstrip("_") if m else Path(cap or "").stem[:20]


def _plain_note(note: str) -> str:
    """把技术 note 换成一句人话。认不出模式就返回空串，由调用方回退原文。

    读报告的多是作者/编辑，不是写脚本的人：`ORB matches=56 / kp=3` 对他们等于天书。
    这里只做「同一句意思换个说法」，不新增判断、不改结论。
    """
    n = note or ""
    # ① 同父图小图元（dHash 强候选被 G1.c 拦下）
    m = re.search(r"dHash=(\d+).*?同父图\s*([A-Za-z0-9_]+).*?[（(]([^）)]*)[）)]", n)
    if m and "同父图" in n:
        size = re.split(r"[，,/]", m.group(3))[0].strip()
        size = re.sub(r"(\d+)x(\d+)", r"\1×\2", size)
        return (f"同一幅图（{m.group(2)}）里切出来的两小块，每块只有 {size} 像素，"
                f"小得只可能是坐标轴、图例或刻度线。两块几乎一样（像素差 {m.group(1)}，"
                "越小越像），但同一幅图内部的重复图元不算跨图复用。")
    # ② 低 kp 一侧凑高 matches（按查询方向计）
    if "查询方向" in n or "query" in n:
        mm = re.search(r"matches=(\d+)", n)
        kp = re.findall(r"kp=(\d+)", n)
        return (f"这块图本身几乎认不出特征（只有 {kp[0] if kp else '极少'} 个），"
                f"却在比对里出现多次高匹配（最高 {mm.group(1) if mm else '?'}）。"
                "匹配数是拿另一侧去查询算的，不代表两边真有这么多共同点，不能当证据。")
    # ③ 镜像翻转后命中，但一侧 kp 太低
    if "ORB" in n and "kp=" in n:
        mm = re.search(r"matches=(\d+)", n)
        kp = [int(x) for x in re.findall(r"kp=(\d+)", n)]
        if mm and kp:
            return (f"两块图镜像翻转后能对上 {mm.group(1)} 个特征点，但其中一块只认得出 "
                    f"{min(kp)} 个特征（少于 50 个就没有可靠性），这次比对不作数，只登记为线索。")
    # ④ 整图级特征顶满（KP-SATURATED）
    if "KP-SATURATED" in n or "NO-DISCRIMINATIVE-POWER" in n:
        return ("整图比对时每张图的特征点都顶到了上限，参数失效，高分匹配全部作废——"
                "这不能说明「查过没有」，只能说明「这个参数下查不了」。")
    # ⑤ 通道错标检查越域
    if "OUT-OF-DOMAIN" in n or "channel_check" in n:
        return ("这张是平板照片或示意图，不是荧光显微图（背景偏亮），"
                "颜色通道的检查对它不适用；标签只作线索保留，不写入结论。")
    return ""


def _note_html(note: str) -> str:
    """说明列：人话在上，技术原文折叠在下；认不出模式就只显示原文。

    新版 note 由执行者直接写成「人话 ▶ 技术细节：...」，这里按分隔符拆；
    旧版纯技术串则由 `_plain_note` 改写。
    """
    if "▶ 技术细节" in note:
        plain, _, tech = note.partition("▶ 技术细节")
        tech = tech.strip("：: ")
        return (f'<div class="note-plain">{esc(plain.strip())}</div>'
                f'<details class="note-tech"><summary>技术细节</summary>'
                f'<div>{esc(tech)}</div></details>')
    plain = _plain_note(note)
    if not plain:
        return f'<div class="note-raw">{esc(note)}</div>'
    return (f'<div class="note-plain">{esc(plain)}</div>'
            f'<details class="note-tech"><summary>技术细节</summary>'
            f'<div>{esc(note)}</div></details>')


def _cand_meta(c: dict) -> list[list[str]]:
    """弹窗元数据条：能拿到哪个写哪个，拿不到写「未取」。"""
    note = c.get("note") or ""
    out = [["slot", str(c.get("slot") or "未取")],
           ["来源", str(c.get("source") or "未取")],
           ["证据级", str(c.get("evidence_level") or "未取")]]
    for label, pat in (("dHash", r"dHash=(\d+)"),
                       ("matches", r"matches=(\d+)"),
                       ("orient", r"orient=(same|mirror)"),
                       ("坐标间隙", r"x_gap=(\d+), y_gap=(\d+)"),
                       ("guard", r"(SAME-SOURCE-ADJACENT|KP-SATURATED|OUT-OF-DOMAIN)")):
        m = re.search(pat, note)
        if m:
            out.append([label, m.group(1) if m.lastindex == 1 else " / ".join(m.groups())])
    return out


def _is_slice_noise(c: dict, tol: int = 16) -> bool:
    """切片伪影：同一幅图内的小块/相邻切片，dHash 低于容差。

    这类是切图与压缩带来的像素误差，不是跨图复用；默认折叠，不进主表。
    `filter-adjacent --slice-tolerance` 会直接给 `noise: true`，老 ledger 则从 note 推断。
    """
    if c.get("noise") is True or c.get("noise_kind") == "SLICE-ARTIFACT":
        return True
    note = c.get("note") or ""
    m = re.search(r"dHash=(\d+)", note)
    if not m or int(m.group(1)) >= tol:
        return False
    return "同父图" in note and ("小图元" in note or "相邻切片" in note)


def _is_low_value_candidate(c: dict, min_matches: int = 30) -> bool:
    """低价值候选：文字/图例/坐标轴字形、同图切片、几乎无特征、匹配数没到判定线。

    判断顺序按「可信度」排：结构化字段 > 分值 > 中文关键词。
    只靠关键词会在执行者换个说法（"图例区" / 英文）时误杀真线索；
    反过来，分值已过线的条目也不再因为 note 里出现"同图"字样就被折掉。
    """
    if c.get("noise") is True:
        return True
    if str(c.get("evidence_level") or "").upper() in {"NOISE", "L0"}:
        return True

    n = c.get("matches")
    if n is None:
        m = re.search(r"matches=(\d+)", c.get("note") or "")
        n = int(m.group(1)) if m else None
    if n is not None:
        return int(n) < min_matches

    return any(w in (c.get("note") or "")
               for w in ("文字标签", "坐标轴", "图例", "同父图", "同图切片",
                         "几乎认不出特征", "资产缺失", "无可用图"))


def render_candidates(ledger: dict, base: Path, embed: bool, slice_tol: int = 16) -> str:
    """候选清单：位置列带缩略图 + 可点 chip，弹窗里并排看 A/B。

    图片只从 `images[]` 来（回填脚本负责把 location.panel 解析成它）——
    渲染器**不 split(" × ")**，避免依赖隐式分隔符。
    """
    cs = ledger.get("candidates", []) or []
    if not cs:
        return ""
    shown = []
    for c in cs:
        if not c.get("slot","").startswith("image.") or _is_low_value_candidate(c):
            continue
        # 一张图都取不到 = 读者无法复核，默认不构成线索（数值类的另有「数据疑点」一处）
        if not any(resolve_img(im.get("path") or "", base) for im in (c.get("images") or [])):
            continue
        shown.append(c)
    if not shown:
        return ('<section class="chapter" id="sec-candidates"><h2>候选清单（不构成疑点）</h2>'
                '<div class="empty">本轮没有可展示的图片候选。未覆盖的部分仍需核查。</div></section>')
    rows: list[str] = []
    data: dict[str, dict] = {}
    for c in shown:
        cid = str(c.get("id") or "")
        loc = c.get("location") if isinstance(c.get("location"), dict) else {}
        thumbs: list[str] = []
        payload: list[dict] = []
        for i, im in enumerate(c.get("images") or []):
            src = resolve_img(im.get("path") or "", base)
            if not src:
                continue
            side = im.get("side") or ("a" if i == 0 else "b")
            tid = f"t-{cid}-{side}"
            cap = im.get("caption") or src.name
            # caption 可能已写成「A · ED Fig 2 · p.15」，别再叠一个 A
            short = re.sub(r"^[AB]\s*[·:：]\s*", "", cap)
            thumbs.append(
                f'<div class="thumb-cell">'
                f'<button type="button" class="thumb" data-cand="{esc(cid)}" '
                f'data-side="{esc(side)}" title="点开看图：{esc(cap)}">'
                f'<img id="{esc(tid)}" src="{img_tag(src, embed, THUMB_MAX_PX)}" '
                f'data-path="{img_tag(src,True) if embed else esc(src.as_uri())}" alt="{esc(cap)}" loading="lazy"></button>'
                f'<span class="chip">{esc(side.upper())} · {esc(_panel_short(short))}</span></div>')
            payload.append({"key": tid, "caption": cap,
                            "note": "重裁（非比对原件）" if im.get("recovered") else ""})
        if not thumbs:
            continue          # 双保险：解析失败就不出这一行
        th = "".join(thumbs)
        fig = str(loc.get("figure") or "")
        data[cid] = {
            "title": " · ".join(x for x in (cid, c.get("slot"), fig) if x),
            "images": payload,
            "meta": _cand_meta(c),
            "note": c.get("note") or "",
            "note_plain": _plain_note(c.get("note") or ""),
            "side": fig,
        }
        rows.append(
            f'<tr data-cid="{esc(cid)}"><td>{esc(cid)}</td><td>{esc(c.get("slot"))}</td>'
            f'<td class="loc"><div class="thumbs">{th}</div>'
            f'<div class="locfig">{esc(fig)}</div></td>'
            f'<td>{_note_html(c.get("note") or "")} <a href="#case-{esc(cid)}">查看复查步骤</a></td>'
            f'<td><span class="tag">{esc(c.get("source"))}</span></td></tr>')

    js = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    body = (f'<table class="cand"><thead><tr><th>编号</th><th>slot</th><th>位置（可点开看图）</th>'
            f'<th>说明</th><th>来源</th></tr></thead><tbody>{"".join(rows)}</tbody></table>')
    return (f'<section class="chapter" id="sec-candidates"><h2>候选清单（不构成疑点）</h2>'
            # 默认收起：候选动辄几十条，展开会把报告拉长到读不完
            f'<details class="fold"><summary>{len(shown)} 条候选线索'
            f'（未达疑点标准，点击展开）</summary>'
            f'<div class="chapter-note">这些是未达 L2 的线索：只有定位、没有分值，'
            f'或来自前置筛查 / 人工清单。按规则不得写成“疑点”。'
            f'<strong>点缩略图可直接看工具比对过的那张图</strong>（跨图对并排 A/B）。</div>'
            f'{body}'
            # cand-data 必须先于弹窗脚本：脚本里要读它，顺序反了就永远拿到空对象
            f'<script type="application/json" id="cand-data">{js}</script>'
            f'{_cand_dialog()}'
            f'</details></section>')


def _cand_dialog() -> str:
    return """
<dialog id="cand-dlg" aria-modal="true" role="dialog" aria-labelledby="dlg-title">
  <header class="dlg-head"><h3 id="dlg-title"></h3>
    <button type="button" id="dlg-close" aria-label="关闭">×</button></header>
  <div id="dlg-grid" class="dlg-grid"></div>
  <dl id="dlg-meta" class="dlg-meta"></dl>
  <p id="dlg-note" class="dlg-note"></p>
  <p class="dlg-hint">缩略图长边最多 __THUMB_PX__px，可保存原始切块。</p>
  <footer class="dlg-foot">
    <button type="button" id="dlg-zoom">放大</button>
    <a id="dlg-dl" download="panel.png">保存切块</a>
  </footer>
</dialog>
<script>
(function () {
  var dlg = document.getElementById('cand-dlg');
  if (!dlg || !dlg.showModal) return;
  var store = document.getElementById('cand-data');
  var DATA = {};
  try { DATA = JSON.parse(store.textContent || '{}'); } catch (e) { DATA = {}; }
  var grid = document.getElementById('dlg-grid');
  var title = document.getElementById('dlg-title');
  var meta = document.getElementById('dlg-meta');
  var note = document.getElementById('dlg-note');
  var dl = document.getElementById('dlg-dl');
  var zoomBtn = document.getElementById('dlg-zoom');
  var lastFocus = null, zoomed = false;

  function open(id) {
    var d = DATA[id];
    if (!d) return;
    lastFocus = document.activeElement;
    title.textContent = d.title || id;
    grid.innerHTML = '';
    grid.classList.toggle('zoomed', false);
    zoomed = false;
    zoomBtn.textContent = '放大';
    (d.images || []).forEach(function (im) {
      var el = document.getElementById(im.key);
      var fig = document.createElement('figure');
      var img = document.createElement('img');
      if (el) img.src = el.src;
      img.alt = im.caption || '';
      var cap = document.createElement('figcaption');
      cap.textContent = (im.caption || '') + (im.note ? '（' + im.note + '）' : '');
      fig.appendChild(img); fig.appendChild(cap);
      grid.appendChild(fig);
    });
    meta.innerHTML = '';
    (d.meta || []).forEach(function (kv) {
      var dt = document.createElement('dt'); dt.textContent = kv[0];
      var dd = document.createElement('dd'); dd.textContent = kv[1] || '未取';
      meta.appendChild(dt); meta.appendChild(dd);
    });
    note.innerHTML = '';
    if (d.note_plain) {
      var np = document.createElement('p');
      np.className = 'np'; np.textContent = d.note_plain;
      note.appendChild(np);
      var det = document.createElement('details'); det.className = 'nt';
      var sm = document.createElement('summary'); sm.textContent = '技术细节';
      var rw = document.createElement('div'); rw.className = 'nr'; rw.textContent = d.note || '';
      det.appendChild(sm); det.appendChild(rw);
      note.appendChild(det);
    } else {
      note.textContent = d.note || '';
    }
    var first = document.querySelector('[data-cand="' + id + '"] img');
    var path = first && first.getAttribute('data-path');
    if (path) { dl.href = path; } else { dl.removeAttribute('href'); }
    dlg.showModal();
    document.body.classList.add('dlg-open');
    document.getElementById('dlg-close').focus();
  }
  function close() {
    dlg.close();
    document.body.classList.remove('dlg-open');
    if (lastFocus && lastFocus.focus) lastFocus.focus();
  }
  document.querySelectorAll('.thumb').forEach(function (b) {
    b.addEventListener('click', function () { open(b.getAttribute('data-cand')); });
  });
  document.getElementById('dlg-close').addEventListener('click', close);
  dlg.addEventListener('click', function (e) { if (e.target === dlg) close(); });
  dlg.addEventListener('close', function () { document.body.classList.remove('dlg-open'); });
  zoomBtn.addEventListener('click', function () {
    zoomed = !zoomed;
    grid.classList.toggle('zoomed', zoomed);
    zoomBtn.textContent = zoomed ? '适应窗口' : '放大';
  });
})();
</script>
""".replace("__THUMB_PX__", str(THUMB_MAX_PX))


def render_chart(findings: list[dict]) -> str:
    if not findings:
        return ""
    cnt = {}
    for f in findings:
        cnt[f.get("severity", "medium")] = cnt.get(f.get("severity", "medium"), 0) + 1
    total = max(cnt.values()) if cnt else 1
    rows = []
    for sev in ("critical", "high", "medium", "low"):
        n = cnt.get(sev, 0)
        pct = round(n / total * 100) if total else 0
        rows.append(f'<div class="row"><span>{SEV_CN[sev]}（{sev}）</span>'
                    f'<span class="bar s-{sev}"><span style="width:{pct}%"></span></span>'
                    f'<span>{n}</span></div>')
    return ('<section class="chapter" id="sec-summary"><h2>疑点汇总</h2>'
            f'<div class="chart">{"".join(rows)}</div>'
            f'<div class="chapter-note">共 {len(findings)} 条 L2 及以上疑点，按严重度分布。'
            f'候选清单不计入。</div></section>')


def render_toc(ledger: dict, base: Path | None = None) -> str:
    """目录：条目数必须和正文实际显示的一致，否则读者按目录找会落空。"""
    lis = []
    if ledger.get("counts") or ledger.get("slot_status") or ledger.get("orb_coverage"):
        lis.append('<li><a href="#sec-coverage">本次覆盖度</a></li>')
    for key, title in DEFAULT_SECTIONS:
        items = [f for f in (ledger.get("findings") or [])
                 if section_key(str(f.get("slot", ""))) == key]
        sub = "".join(
            f'<li><a href="#{esc(f.get("id"))}">{esc(f.get("id"))} · '
            f'{esc((f.get("claim") or "")[:36])}…</a>'
            + ('<span class="sev">存疑</span>' if needs_flag(f) else "") + "</li>"
            for f in sorted(items, key=lambda x: SEV_ORDER.get(x.get("severity"), 9)))
        lis.append(f'<li><a href="#sec-{key}">{esc(title)}</a>'
                   f'<span class="sev">（L2+ {len(items)}）</span>'
                   + (f'<ul class="toc-sub">{sub}</ul>' if sub else "") + "</li>")
    n_evi = sum(1 for b in ("findings", "candidates", "manual_review")
                for it in (ledger.get(b) or [])
                if it.get("pair") and not str(it.get("slot") or "").startswith(("num.", "table.")))
    if n_evi:
        lis.append(f'<li><a href="#sec-evidence">证据对照（A / B 两处对号）</a>'
                   f'<span class="sev">（{n_evi}）</span></li>')

    cands = [c for c in (ledger.get("candidates") or []) if c.get("slot","").startswith("image.") and not _is_low_value_candidate(c)]
    if base is not None:
        cands = [c for c in cands
                 if any(resolve_img(im.get("path") or "", base) for im in (c.get("images") or []))]
    if cands:
        lis.append(f'<li><a href="#sec-candidates">候选清单（不构成疑点）</a>'
                   f'<span class="sev">（{len(cands)}）</span></li>')
    return "\n".join(lis)


def render_meta(ledger: dict) -> str:
    r = ledger.get("run", {}) or {}
    p = r.get("paper", {}) or {}
    env = r.get("env") or {}
    rows = [
        ("期刊", p.get("journal")), ("DOI", p.get("doi")), ("作者", p.get("authors")),
        ("发表日期", p.get("published")), ("检测时间", r.get("started_at")),
        ("模式", r.get("mode")),
        ("使用的 skill", "、".join(s.get("name", "") for s in (r.get("skills_used") or []))),
        ("环境", f"python {env.get('python', '?')}；判定 {env.get('verdict', '?')}"),
    ]
    return "\n".join(f"      <tr><th>{esc(k)}</th><td>{esc(v or '材料未提供')}</td></tr>"
                     for k, v in rows)


def render_banners(ledger: dict) -> str:
    d = (ledger.get("run") or {}).get("degraded") or []
    if not d:
        return ""
    items = "".join(f"<div>· {esc(x.get('capability'))}：{esc(x.get('reason'))}</div>" for x in d)
    return (f'<div class="banner"><strong>本次存在降级能力，相关结论不可当作“已排除”。</strong>'
            f'{items}</div>')


def _coverage_rows(ledger: dict) -> list[tuple[str, str, str, str]]:
    """把覆盖度信息归一化成 (slot, status, reason, evidence_ref) 四元组。"""
    ss = ledger.get("slot_status") or []
    rows: list[tuple[str, str, str, str]] = []
    if ss:
        for item in ss:
            if isinstance(item, dict):
                rows.append((str(item.get("slot") or "?"), str(item.get("status") or "?"),
                             str(item.get("reason") or ""), str(item.get("evidence_ref") or "")))
        return rows
    # 兼容旧 ledger：从 run.degraded[] 反推
    for d in (ledger.get("run") or {}).get("degraded") or []:
        reason = str(d.get("reason") or "")
        for slot in (d.get("slots") or []):
            rows.append((str(slot), "UNAVAILABLE", reason, ""))
    if not rows and isinstance((ledger.get("counts") or {}).get("slots_skipped"), int) \
            and (ledger.get("counts") or {}).get("slots_skipped", 0) > 0:
        rows.append(("(未逐条登记)", "UNAVAILABLE", "见 run.degraded[] 散文，建议补 slot_status[]", ""))
    return rows


STATUS_PLAIN = {
    "NO_CAPABILITY": "本工具没有这项能力",
    "UNAVAILABLE": "缺源数据，做不了",
    "OPTIONAL_MISSING": "可选组件没装",
    "PARTIAL": "部分执行",
    "SKIPPED": "跳过",
    "OK": "已执行",
    "RUN": "已执行",
}
REF_PLAIN = {
    "env.json": "环境自检记录",
    "n_values.txt": "样本量抽录",
    "ref_sample.json": "参考文献抽样",
    "figure_refs.txt": "图号归集",
    "paper.txt": "论文全文",
    "channel_stdout.txt": "通道检查输出",
}


def _status_plain(st: str) -> str:
    return STATUS_PLAIN.get(st, st)


def _ref_plain(ref: str) -> str:
    """证据指针改成人话：读者不该为了看懂「为什么没查」去翻 yaml。"""
    if not ref:
        return "—"
    if ref.startswith("references/routing.yaml#"):
        return f"规则 {ref.split('#', 1)[1]}"
    name = Path(ref).name
    if name in REF_PLAIN:
        return REF_PLAIN[name]
    if ref.endswith((".json", ".txt", ".yaml", ".yml")):
        return f"见 {name}"
    return ref


def render_coverage(ledger: dict) -> str:
    """覆盖度摘要：零结论时把「查了几个 / 没查几个 / 为什么没查」摆到台面上。"""
    counts = ledger.get("counts") or {}
    findings = ledger.get("findings") or []
    planned, run_n, skip_n = (counts.get(k) for k in ("slots_planned", "slots_run", "slots_skipped"))
    rows = _coverage_rows(ledger)
    if not rows and not isinstance(planned, int):
        return '<section id="sec-coverage"><h2>覆盖度未记录</h2>'+review.metrics(ledger)+'</section>'

    skipped = [r for r in rows if r[1] in SKIP_STATUSES]
    partial_n = sum(1 for r in rows if r[1] == "PARTIAL")
    if isinstance(planned, int):
        rest_n = max(0, (skip_n or 0) - partial_n)
        summary = (f"{planned} 条计划路线（含预筛时一并计入），{run_n or 0} 完整执行 / {partial_n} 部分执行 / "
                   f"{rest_n} 未执行；本次 {len(findings)} 条达到 L2 的疑点。")
    else:
        summary = f"本次 {len(findings)} 条达到 L2 的疑点；覆盖度见下表。"
    table = ""
    if skipped:
        body = "".join(
            f"<tr><td>{esc(s)}</td><td><span class='cov-st'>{esc(_status_plain(st))}</span></td>"
            f"<td>{esc(reason)}</td><td>{esc(_ref_plain(ref))}</td></tr>"
            for s, st, reason, ref in skipped)
        table = ('<table class="cov"><thead><tr><th>未执行 / 降级的检查项</th><th>状态</th>'
                 '<th>原因</th><th>依据</th></tr></thead><tbody>' + body + '</tbody></table>')

    warn = ""
    if not findings:
        warn = ('<div class="cov-warn">本次 0 条达到 L2 的疑点。四个分节里的“无”只表示'
                '本工具在本篇上未产出可交付证据，<strong>不等于“已排除”</strong>；'
                '未执行的能力见下表，判断权归读者。</div>')
    gaps = review.metrics(ledger)
    return ('<section class="coverage" id="sec-coverage"><h2>本次覆盖度</h2>'
            f'<div class="chapter-note">{esc(summary)}</div>{warn}{table}{gaps}</section>')


def coverage_brief(ledger: dict) -> str:
    """lite 版覆盖度：零结论时不许把未跑的 slot 藏在两行「无」后面。"""
    counts = ledger.get("counts") or {}
    findings = ledger.get("findings") or []
    planned, run_n, skip_n = (counts.get(k) for k in ("slots_planned", "slots_run", "slots_skipped"))
    rows = _coverage_rows(ledger)
    skipped = [r for r in rows if r[1] in SKIP_STATUSES]
    partial_n = sum(1 for r in rows if r[1] == "PARTIAL")
    lines: list[str] = []
    if isinstance(planned, int):
        rest_n = max(0, (skip_n or 0) - partial_n)
        lines.append(f"<li><strong>覆盖度</strong>　{planned} 条计划路线，{run_n or 0} 完整执行 / "
                     f"{partial_n} 部分执行 / {rest_n} 未执行；本次 {len(findings)} 条 L2 疑点。</li>")
    for s, st, reason, _ref in skipped[:8]:
        lines.append(f"<li>{esc(s)} · {esc(st)}：{esc(reason)}</li>")
    if len(skipped) > 8:
        lines.append(f"<li>另有 {len(skipped) - 8} 项，见完整版覆盖度表。</li>")
    if not findings:
        lines.append("<li><strong>0 条 L2 结论不等于“已排除”</strong>；未覆盖范围见完整版「本次覆盖度」。</li>")
    if not lines:
        return ""
    return ('<h2>本次覆盖</h2><ul>' + "".join(lines) + '</ul>'
            '<p class="chapter-note">完整覆盖度表见 '
            '<a href="report-full.html#sec-coverage">完整版</a>。</p>')


def render_lite(ledger: dict) -> str:
    """lite：四段，只有决策信息。R2/R3 照旧；R1/R4/R5 豁免。"""
    fs = sorted(ledger.get("findings") or [], key=lambda x: SEV_ORDER.get(x.get("severity"), 9))
    title=esc(ledger.get("run",{}).get("paper",{}).get("title") or "未命名")
    blocks=[]
    for key,group in DEFAULT_SECTIONS:
        rows=[]
        def add(it,label,link):
            rows.append(f'<article class="pf-case"><a href="report-full.html#{esc(link)}">{esc(label)}</a>'+review.actions(it,key)+'</article>')
        for f in fs:
            if section_key(f.get("slot",""))==key:
                add(f,f.get("claim"),f.get("id"))
        if key=="logic":
            for index,w in enumerate((ledger.get("logic_chain") or {}).get("weak_links",[]),1):
                row=w if isinstance(w,dict) else {"title":w}
                add(row,"待核环节 · "+row.get("title",""),f"weak-{index}")
        if key=="data":
            rows.append(acquisition_report.section(ledger, lite=True))
            if review.numeric_notice(ledger): rows.append(review.numeric_notice(ledger,detail=True))
            if ledger.get("r_runs"): rows.append(review.r_summary(ledger))
            for i,t in enumerate(ledger.get("data_tables",[]),1):
                add(t,t.get("claim") or "数据对照",f"DT-{i}")
        for c in ledger.get("candidates",[]):
            if section_key(c.get("slot",""))==key and (key!="image" or c.get("pair") or c.get("images") or c.get("review")):
                add(c,"候选 "+c.get("id","")+" · "+c.get("note",""),"case-"+c.get("id","") if key=="image" else "sec-"+key)
        for index,m in enumerate(ledger.get("manual_review",[]),1):
            if section_key(m.get("slot") or "other")==key:
                add(m,"待核材料 · "+str(m.get("title") or m.get("item") or m.get("slot")),f"manual-{index}" if not m.get("pair") else "sec-evidence")
        blocks.append(f'<h2>{group}</h2>'+("".join(rows) or "<p>无可列条目。</p>"))
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title} · 精简版</title>
<style>{CSS_PATH.read_text(encoding='utf-8')}</style><body><div class="page"><h1>{title} · 精简版</h1>
<p>点击条目查看完整证据。候选与待核材料不计入 L2 疑点，所有条目都需人工复查。</p>
{review.numeric_notice(ledger)}{coverage_brief(ledger)}{review.metrics(ledger)}{"".join(blocks)}
<footer><a href="report-full.html">完整版</a> · 本报告不构成学术不端认定。</footer></div></body></html>"""


JS = r"""
document.querySelectorAll('.annot-tools').forEach(function (tools) {
  var fig = tools.parentElement.querySelector('figure.annot');
  if (!fig) return;
  tools.querySelectorAll('button').forEach(function (btn) {
    btn.addEventListener('click', function () {
      fig.classList.toggle('hide-overlay', btn.dataset.mode === 'orig');
      tools.querySelectorAll('button').forEach(function (b) {
        b.setAttribute('aria-pressed', String(b === btn));
      });
    });
  });
});
window.addEventListener('beforeprint', function () {
  document.querySelectorAll('details').forEach(function (d) {
    d.dataset.wasOpen = d.open ? '1' : '0';
    d.open = true;
  });
});
window.addEventListener('afterprint', function () {
  document.querySelectorAll('details').forEach(function (d) {
    if (d.dataset.wasOpen === '0') d.open = false;
  });
});
"""


CLAIM_STRENGTH = {"strong": "证据较强", "partial": "证据部分", "weak": "证据偏弱"}


def render_logic_chain(ledger: dict) -> str:
    """论文逻辑链：每次打假都要有一段「整套论证怎么走的」，即使没有逻辑疑点。

    数据来自 ledger.logic_chain（由执行者读全文归纳，不是脚本产出）。
    """
    lc = ledger.get("logic_chain")
    if not isinstance(lc, dict) or not (lc.get("summary") or lc.get("claims")):
        return ""
    claims = lc.get("claims") or []
    items = "".join(
        f'<li><span class="lc-claim">{esc(c.get("claim") or "")}</span>'
        f'<span class="lc-ev">{esc(c.get("evidence") or "")}</span>'
        f'<span class="lc-st" data-s="{esc(c.get("strength") or "")}">'
        f'{esc(CLAIM_STRENGTH.get(c.get("strength"), "未评"))}</span></li>'
        for c in claims)
    src = lc.get("source")
    src_note = f'<div class="chapter-note">来源：{esc(src)}。</div>' if src else ""
    return (f'<section class="chapter" id="sec-chain"><h2>论文逻辑链</h2>{src_note}'
            f'<div class="logic-card">'
            f'<div class="lc-row"><b>要回答的问题</b><span>{esc(lc.get("question") or "未记录")}</span></div>'
            f'<div class="lc-row"><b>用的手段</b><span>{esc(lc.get("method") or "未记录")}</span></div>'
            f'<div class="lc-row"><b>主张与证据</b><ol class="lc-claims">{items}</ol></div>'

            f'<div class="lc-sum"><b>整链一句话</b><p>{esc(lc.get("summary") or "")}</p></div>'
            f'</div></section>')


def build_html(ledger: dict, base: Path, embed: bool, slice_tol: int = 16) -> str:
    tpl = TEMPLATE.read_text(encoding="utf-8")
    css = CSS_PATH.read_text(encoding="utf-8")
    fs = ledger.get("findings") or []
    footer_lines = [
        "证据等级：L2 = 定位 + 量化 + 可复现；L3 = 再加可交付证据链。",
        "免责声明：本报告为发表后质疑材料，不构成学术不端认定；所有结论默认“疑似”。",
        f"自检：命中 {ledger.get('lint', {}).get('r1_hits', 0)} 处 R1 句式，已改写；"
        + ("0 条 findings 时 1–10 条为空集真值，覆盖度以第 11 条为准。"
           if not fs else "11 条 lint 全过。"),
        f"环境：{esc((ledger.get('run') or {}).get('env', {}).get('verdict', '未检测'))}；"
        f"本报告生成于 {datetime.now().strftime('%Y-%m-%d %H:%M')}。",
        "语体边界：本报告语体适用于组会/结题/内部汇报，不适用于投稿正文。",
    ]
    footer = "".join(f"<p>{x}</p>" for x in footer_lines)
    repl = {
        "{{CSS}}": css,
        "{{JS}}": JS,
        "{{TITLE}}": esc((ledger.get("run") or {}).get("paper", {}).get("title") or "未命名论文"),
        "{{MODE}}": esc((ledger.get("run") or {}).get("mode") or ""),
        "{{META_ROWS}}": render_meta(ledger),
        "{{BANNERS}}": review.numeric_notice(ledger)+render_banners(ledger),
        "{{COVERAGE}}": render_coverage(ledger),
        "{{LOGIC_CHAIN}}": render_logic_chain(ledger),
        "{{TOC}}": render_toc(ledger, base),
        "{{SECTIONS}}": render_sections(ledger, base, embed),
        "{{MANUAL}}": "",
        "{{EVIDENCE}}": "",
        "{{CANDIDATES}}": render_candidates(ledger, base, embed, slice_tol),
        "{{SUMMARY}}": render_chart(fs),
        "{{FOOTER}}": footer,
    }
    for k, v in repl.items():
        tpl = tpl.replace(k, v)
    return tpl


def main() -> int:
    ap = argparse.ArgumentParser(description="ledger.json → 单文件 HTML")
    ap.add_argument("--ledger", required=True)
    ap.add_argument("--out-dir", default=None)
    ap.add_argument("--no-embed", action="store_true", help="图片用相对路径（默认 base64 内嵌）")
    ap.add_argument("--slice-tolerance", type=int, default=16,
                    help="候选清单里 dHash 低于此值的同图切片伪影默认折叠（默认 16；"
                         "调小更严、调大折叠更多）")
    ap.add_argument("--lint-only", action="store_true")
    ap.add_argument("--issue-card", action="store_true")
    args = ap.parse_args()

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    lp = Path(args.ledger).resolve()
    if not lp.is_file():
        print(f"ledger 不存在：{lp.as_posix()}")
        return 3
    ledger = json.loads(lp.read_text(encoding="utf-8"))
    base = lp.parent

    errs = validate_schema(ledger)
    if not errs:
        try:
            review.separate(ledger)
            review.sync_coverage(ledger)
            review.bind_tasks(ledger)
        except (KeyError,ValueError,TypeError,AttributeError) as exc:
            errs.append(str(exc))
    if errs:
        print("ledger schema 校验失败（未写出任何 HTML）：")
        for e in errs:
            print(f"  · {e}")
        print('修复后重跑。0 条结论也要显式写 "findings": []。')
        return 2

    res = lint(ledger)
    print_lint(res)
    if args.lint_only:
        return 0 if res["verdict"] == "PASS" else 2
    if res["verdict"] != "PASS":
        print("\nlint 未通过，未写出任何 HTML。按上表修完后重跑。")
        return 2

    ledger.setdefault("lint", {}).update(res)
    out_dir = Path(args.out_dir).resolve() if args.out_dir else base
    out_dir.mkdir(parents=True, exist_ok=True)

    html_text = build_html(ledger, base, not args.no_embed, args.slice_tolerance)

    # 第 9 条要在渲染后再验一次（此时才看得到真实输出）
    res2 = lint(ledger, html_text=html_text)
    if res2["verdict"] != "PASS":
        print("\n渲染后复检失败（外链或新增问题），未写出 HTML。")
        print_lint(res2)
        return 2

    if review.numeric_notice(ledger):
        print("数字轨未完成或仅部分完成，不能据此排除数值问题。")
        print(review.TABLE_REQUEST)
    full = out_dir / "report-full.html"
    full.write_text(html_text, encoding="utf-8")
    lite = out_dir / "report-lite.html"
    lite.write_text(render_lite(ledger), encoding="utf-8")
    print(f"\n已写出：{full.as_posix()}（{full.stat().st_size/1024:.0f} KB）")
    print(f"已写出：{lite.as_posix()}（{lite.stat().st_size/1024:.0f} KB）")

    if args.issue_card:
        docs = SKILL_ROOT / "templates" / "issue-card.md"
        print(f"issue-card 模板：{docs.as_posix()}（按 finding 填字段后另存到 run_dir）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
