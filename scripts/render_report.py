#!/usr/bin/env python3
"""render_report.py — ledger.json → 单文件 HTML；先 lint，后渲染。

为什么 lint 放在渲染器里
------------------------
`redlines.md` 的 10 条检查如果只是文档，就等于没有。这里把它做成硬门禁：
lint 有任何 FAIL → **不写 HTML**，退出码 2。这样"出报告"这个动作本身
就不可能绕过门禁。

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
import hashlib
import html
import json
import re
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL_ROOT = HERE.parent
TEMPLATE = SKILL_ROOT / "templates" / "report.html"
CSS_PATH = SKILL_ROOT / "assets" / "style.css"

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
        d = f.get("defense") or {}
        parts.extend(str(d.get(k) or "") for k in ("expected_rebuttal", "hold_with", "cannot_answer"))
    return "\n".join(parts)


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

    # 4 kp + 平坦度 + 存疑标签
    bad = []
    for f in findings:
        if not str(f.get("slot", "")).startswith("image."):
            continue
        ev = f.get("evidence") or {}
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
    add(4, "image.* 带 kp/平坦度；kp<150 挂“存疑”标签", not bad,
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

    order = [1, 3, 4, 2, 5, 8, 6, 7, 9, 10]
    items.sort(key=lambda x: order.index(x["no"]))
    verdict = "PASS" if all(i["status"] != "FAIL" for i in items) else "FAIL"
    return {"ran_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "items": items, "r1_hits": hits, "verdict": verdict}


def print_lint(res: dict) -> None:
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


def img_tag(src: Path, embed: bool) -> str:
    if embed:
        mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                ".tif": "image/tiff", ".tiff": "image/tiff", ".svg": "image/svg+xml"}.get(
            src.suffix.lower(), "application/octet-stream")
        b64 = base64.b64encode(src.read_bytes()).decode("ascii")
        return f"data:{mime};base64,{b64}"
    return src.as_posix()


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

    三条任一即为真：
      1. ledger 显式写了 human_judgement_required；
      2. evidence.kp_status == NO-DISCRIMINATIVE-POWER；
      3. image.* 的 kp 落在 50–150 黄区（结论能用，但弱纹理可能漏检）。
    原则是"宁可错杀"：标了不影响结论，漏标会让读者高估证据。
    """
    ev = f.get("evidence") or {}
    kp = ev.get("kp")
    return bool(
        f.get("human_judgement_required")
        or ev.get("kp_status") == "NO-DISCRIMINATIVE-POWER"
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
            probe_subs.append(("比对图", f'<img src="{img_tag(p, embed)}" alt="比对图" '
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

    return f"""
<article class="finding" id="{fid}">
  <h3><span class="fid">{fid} · {esc(f.get('evidence_level'))}</span>{esc(f.get('claim'))}{sev_badge(sev)}{flag_badge() if needs_flag(f) else ''}</h3>

  <div class="block"><div class="label">原始材料</div>{render_source(f, base, embed)}</div>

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
</article>"""


def render_sections(ledger: dict, base: Path, embed: bool) -> str:
    findings = ledger.get("findings", []) or []
    declared = {s.get("key"): s for s in (ledger.get("sections") or [])}
    out = []
    for key, title in DEFAULT_SECTIONS:
        items = [f for f in findings if section_key(str(f.get("slot", ""))) == key]
        note = (declared.get(key) or {}).get("empty_note")
        if items:
            body = "".join(render_finding(f, base, embed) for f in
                           sorted(items, key=lambda x: SEV_ORDER.get(x.get("severity"), 9)))
            note_html = f'<div class="chapter-note">{esc(note)}</div>' if note else ""
        else:
            body = ""
            note_html = (f'<div class="empty">{esc(note)}</div>' if note else
                         '<div class="empty">无。本分节未检出达到 L2 的疑点；'
                         '这不等于“已排除”，检查范围见页脚环境与能力声明。</div>')
        out.append(f'<section class="chapter" id="sec-{key}"><h2>{esc(title)}</h2>{note_html}{body}</section>')
    return "\n".join(out)


def render_manual(ledger: dict, base: Path, embed: bool) -> str:
    """人工复查区：工具没有能力的项目，不写结论，把原图/原数据摆出来让读者自己看。"""
    items = ledger.get("manual_review") or []
    if not items:
        return ""
    cards = []
    for m in items:
        figs = []
        for im in (m.get("images") or []):
            src = resolve_img(im.get("path") or "", base)
            if not src:
                continue
            cap = im.get("caption")
            figs.append(f'<figure class="annot"><img src="{img_tag(src, embed)}" '
                        f'alt="{esc(cap or m.get("slot"))}" loading="lazy">'
                        + (f'<figcaption>{esc(cap)}</figcaption>' if cap else "") + "</figure>")
        tbl = ""
        t = m.get("table") or {}
        if t.get("rows"):
            head = "".join(f"<th>{esc(c)}</th>" for c in (t.get("headers") or []))
            body = "".join("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in row) + "</tr>"
                           for row in t["rows"])
            tbl = (f'<table class="data"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'
                   + (f'<div class="chapter-note">{esc(t.get("caption"))}</div>' if t.get("caption") else ""))
        checks = "".join(f"<li>{esc(x)}</li>" for x in (m.get("checklist") or []))
        cards.append(f"""
<article class="manual" id="{esc(m.get('id'))}">
  <h3><span class="fid">{esc(m.get('id'))} · 人工复查</span> · {esc(m.get('slot'))}{flag_badge()}</h3>
  <div class="block"><div class="label">为什么工具答不了</div><p>{esc(m.get('reason'))}</p></div>
  {''.join(figs)}
  {tbl}
  <div class="block"><div class="label">你可以这样看（不需要工具）</div><ol class="checklist">{checks}</ol></div>
</article>""")
    return ('<section class="chapter" id="sec-manual"><h2>人工复查（本工具无能力，请自行判断）</h2>'
            '<div class="chapter-note">以下项目本 skill 给不出定量证据。原图/原数据原样放在这里，'
            '不做标注、不下结论——判断权归读者。这是"我们查不了"，不是"我们查过没问题"。</div>'
            + "".join(cards) + "</section>")


def render_candidates(ledger: dict) -> str:
    cs = ledger.get("candidates", []) or []
    if not cs:
        return ""
    rows = "".join(
        f"<tr><td>{esc(c.get('id'))}</td><td>{esc(c.get('slot'))}</td>"
        f"<td>{esc(c.get('location', {}).get('figure') if isinstance(c.get('location'), dict) else '')}</td>"
        f"<td>{esc(c.get('note'))}</td><td><span class='tag'>{esc(c.get('source'))}</span></td></tr>"
        for c in cs)
    return (f'<section class="chapter" id="sec-candidates"><h2>候选清单（不构成疑点）</h2>'
            f'<div class="chapter-note">这些是未达 L2 的线索：只有定位、没有分值，'
            f'或来自前置筛查 / 人工清单。按规则不得写成“疑点”。</div>'
            f'<table class="cand"><thead><tr><th>编号</th><th>slot</th><th>位置</th>'
            f'<th>说明</th><th>来源</th></tr></thead><tbody>{rows}</tbody></table></section>')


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
            f'<div class="chapter-note">共 {len(findings)} 条 finding，按严重度分布；'
            f'候选清单不计入。</div></section>')


def render_toc(ledger: dict) -> str:
    lis = []
    for key, title in DEFAULT_SECTIONS:
        items = [f for f in (ledger.get("findings") or [])
                 if section_key(str(f.get("slot", ""))) == key]
        sub = "".join(
            f'<li><a href="#{esc(f.get("id"))}">{esc(f.get("id"))} · '
            f'{esc((f.get("claim") or "")[:36])}…</a>'
            + ('<span class="sev">存疑</span>' if needs_flag(f) else "") + "</li>"
            for f in sorted(items, key=lambda x: SEV_ORDER.get(x.get("severity"), 9)))
        lis.append(f'<li><a href="#sec-{key}">{esc(title)}</a>'
                   f'<span class="sev">（{len(items)}）</span>'
                   + (f'<ul class="toc-sub">{sub}</ul>' if sub else "") + "</li>")
    if ledger.get("manual_review"):
        lis.append(f'<li><a href="#sec-manual">人工复查（本工具无能力）</a>'
                   f'<span class="sev">（{len(ledger["manual_review"])}）</span></li>')
    if ledger.get("candidates"):
        lis.append(f'<li><a href="#sec-candidates">候选清单（不构成疑点）</a>'
                   f'<span class="sev">（{len(ledger["candidates"])}）</span></li>')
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


def render_lite(ledger: dict) -> str:
    """lite：四段，只有决策信息。R2/R3 照旧；R1/R4/R5 豁免。"""
    fs = sorted(ledger.get("findings") or [], key=lambda x: SEV_ORDER.get(x.get("severity"), 9))
    must = fs[:3]
    later = fs[3:6]

    def li(f):
        return (f'<li><a href="report-full.html#{esc(f.get("id"))}">'
                f'[{esc(f.get("id"))} · {SEV_CN.get(f.get("severity"), "?")}]</a> '
                f'{esc(f.get("claim"))}</li>')

    concl = (fs[0].get("claim") if fs else
             "无达到 L2 的疑点（不等于“已排除”；未覆盖范围见完整版页脚）")
    nxt = (ledger.get("next_actions") or
           ["向作者索取原始未裁剪图与源数据 XLSX（用于把“疑似”变成可复现证据）"])
    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>{esc((ledger.get('run') or {}).get('paper', {}).get('title') or '')} · 精简版</title>
<style>{CSS_PATH.read_text(encoding='utf-8')}</style></head><body><div class="page">
<h1>{(ledger.get('run') or {}).get('paper', {}).get('title') or '未命名'} · 精简版</h1>
<div class="chapter-note">四段决策版。每条带编号，点回完整版。语体：R2 证据挂载、R3 评价词后置照旧执行。</div>

<h2>必须改的 3 处</h2>
<ul>{''.join(li(f) for f in must) or '<li>无。</li>'}</ul>

<h2>建议查的 3 处</h2>
<ul>{''.join(li(f) for f in later) or '<li>无。</li>'}</ul>

<h2>一句话结论（保留“疑似”）</h2>
<p><strong>疑似</strong>：{esc(concl)}</p>

<h2>下一步</h2>
<ul>{''.join(f'<li>{esc(x)}</li>' for x in nxt)}</ul>

<footer><p>证据等级与完整实测见 <a href="report-full.html">完整版</a>。本报告为发表后质疑材料，不构成学术不端认定。</p></footer>
</div></body></html>"""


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


def build_html(ledger: dict, base: Path, embed: bool) -> str:
    tpl = TEMPLATE.read_text(encoding="utf-8")
    css = CSS_PATH.read_text(encoding="utf-8")
    fs = ledger.get("findings") or []
    footer_lines = [
        "证据等级：L2 = 定位 + 量化 + 可复现；L3 = 再加可交付证据链。",
        "免责声明：本报告为发表后质疑材料，不构成学术不端认定；所有结论默认“疑似”。",
        f"自检：命中 {ledger.get('lint', {}).get('r1_hits', 0)} 处 R1 句式，已改写。",
        f"环境：{esc((ledger.get('run') or {}).get('env', {}).get('verdict', '未检测'))}；"
        f"安装日志见 install.log；本报告生成于 {datetime.now().strftime('%Y-%m-%d %H:%M')}。",
        "语体边界：本报告语体适用于组会/结题/内部汇报，不适用于投稿正文。",
    ]
    footer = "".join(f"<p>{x}</p>" for x in footer_lines)
    repl = {
        "{{CSS}}": css,
        "{{JS}}": JS,
        "{{TITLE}}": esc((ledger.get("run") or {}).get("paper", {}).get("title") or "未命名论文"),
        "{{MODE}}": esc((ledger.get("run") or {}).get("mode") or ""),
        "{{META_ROWS}}": render_meta(ledger),
        "{{BANNERS}}": render_banners(ledger),
        "{{TOC}}": render_toc(ledger),
        "{{SECTIONS}}": render_sections(ledger, base, embed),
        "{{MANUAL}}": render_manual(ledger, base, embed),
        "{{CANDIDATES}}": render_candidates(ledger),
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

    html_text = build_html(ledger, base, not args.no_embed)

    # 第 9 条要在渲染后再验一次（此时才看得到真实输出）
    res2 = lint(ledger, html_text=html_text)
    if res2["verdict"] != "PASS":
        print("\n渲染后复检失败（外链或新增问题），未写出 HTML。")
        print_lint(res2)
        return 2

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
