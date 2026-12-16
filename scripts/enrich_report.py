#!/usr/bin/env python3
"""enrich_report.py — 把 A/B 对照与数据对照表注入已生成的 report-full.html。

为什么是"后处理"而不是改渲染器：
    渲染器是稳定的核心，一改就要全文替换、回归全跑；而"证据怎么摆"是表现层的事。
    做成后处理，任何版本的 report-full.html 都能用，也不会因为一处样式改动牵动路由逻辑。

它只做三件事：
  1. 在候选清单之前插入一节「证据对照」，把 A/B 两图并排放好；
  2. 幂等：重复运行只替换这一节，不会叠加。

数值类的逐行对照**不在这里**——它归「数据疑点」，由 `render_report.py` 直接渲染。
v1.8.0 起渲染器已内置这一节，本脚本只用于给旧版 HTML 补节。

前置：`attach_evidence.py` 已把 `pair` 写进 ledger。

用法：
    python scripts/enrich_report.py --html <run>/report-full.html \\
        --ledger <run>/ledger.evidence.json
"""
from __future__ import annotations

import argparse
import base64
import html as H
import json
import re
from pathlib import Path

MARK_BEGIN = "<!-- EVIDENCE-BEGIN -->"
MARK_END = "<!-- EVIDENCE-END -->"

CSS = """
<style>
#sec-evidence .evi{margin:10px 0 14px;border:1px solid #e3ddd1;border-radius:6px;
 background:#fffdf9;padding:10px 12px;font-family:system-ui,-apple-system,"Segoe UI",sans-serif}
#sec-evidence .evi-head{display:flex;flex-wrap:wrap;gap:10px;align-items:baseline;
 font-size:12.5px;line-height:1.6;margin-bottom:8px}
#sec-evidence .evi-title{font-weight:700;color:#1b1a17}
#sec-evidence .ab-a{color:#1f5fbf}
#sec-evidence .ab-b{color:#a3231b}
#sec-evidence .evi-metric{font-family:ui-monospace,Consolas,monospace;color:#6b675f}
#sec-evidence .evi-metric b{color:#1b1a17}
#sec-evidence .evi-grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}
@media (max-width:720px){#sec-evidence .evi-grid{grid-template-columns:1fr}}
#sec-evidence .evi-side{margin:0;position:relative}
#sec-evidence .evi-side img{display:block;width:100%;height:auto;border:1px solid #e3ddd1;background:#fff}
#sec-evidence .side-tag{position:absolute;top:6px;left:6px;z-index:2;font:700 11px/1 system-ui;
 color:#fff;padding:4px 7px;border-radius:3px;letter-spacing:.04em}
#sec-evidence .evi-side.a .side-tag{background:#1f5fbf}
#sec-evidence .evi-side.b .side-tag{background:#a3231b}
#sec-evidence .evi-side figcaption{font:11.5px/1.55 ui-monospace,Consolas,monospace;
 color:#6b675f;margin-top:5px;word-break:break-all}
#sec-evidence .evi-side figcaption strong{color:#1b1a17;font-family:system-ui,sans-serif}
#sec-evidence .evi-foot{font-size:12px;line-height:1.6;color:#6b675f;margin-top:8px;
 padding-top:7px;border-top:1px dashed #e3ddd1}
#sec-evidence table.data{width:100%;border-collapse:collapse;
 font:12.5px/1.6 ui-monospace,Consolas,monospace}
#sec-evidence table.data th,#sec-evidence table.data td{border:1px solid #e3ddd1;padding:5px 8px;text-align:left}
#sec-evidence table.data th{background:#faf8f3;font-weight:600;font-family:system-ui,sans-serif}
#sec-evidence table.data td.hit{background:#fdeceb;color:#a3231b;font-weight:700}
#sec-evidence table.data caption{caption-side:top;text-align:left;
 font:12px/1.6 system-ui,sans-serif;color:#6b675f;padding:0 0 6px}
#sec-evidence .evi-note{font-size:12px;line-height:1.65;color:#6b675f;margin:6px 0 0}
@media print{#sec-evidence .evi{break-inside:avoid}}
</style>
"""


def esc(s) -> str:
    return H.escape(str(s or ""), quote=True)


def fig_label(s: dict) -> str:
    fig = str(s.get("figure") or "")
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


def img_uri(p: str, base: Path) -> str | None:
    f = (base / p) if not Path(p).is_absolute() else Path(p)
    if not f.is_file():
        f2 = base / "panels" / p
        if f2.is_file():
            f = f2
        else:
            hits = sorted(base.glob(f"**/{Path(p).name}"))
            if not hits:
                return None
            f = hits[0]
    mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}.get(
        f.suffix.lower(), "application/octet-stream")
    return f"data:{mime};base64," + base64.b64encode(f.read_bytes()).decode("ascii")


ORIENT = {"same": "同向", "mirror": "镜像翻转"}


def render_pair(item: dict, base: Path) -> str:
    p = item.get("pair") or {}
    a, b = p.get("a") or {}, p.get("b") or {}
    sa, sb = img_uri(a.get("path") or "", base), img_uri(b.get("path") or "", base)
    if not (sa and sb):
        miss = "B" if sa else ("A" if sb else "A、B")
        return ('<div class="evi"><div class="evi-head"><span class="evi-title">'
                '<span class="ab-a">A</span> ↔ <span class="ab-b">B</span> 对照</span></div>'
                f'<div class="evi-foot">{miss} 侧图像未取到（资产缺失），'
                '无法并排对照——分值也因此不可自行复核。</div></div>')
    m, aux = p.get("metric") or {}, p.get("aux") or {}
    bits = []
    if m.get("name"):
        bits.append(f'{esc(m["name"])} <b>{esc(m.get("value"))}</b>'
                    + (f' 阈值 {esc(m.get("threshold"))}' if m.get("threshold") else ""))
    for k, lb in (("matches", "ORB 匹配"), ("kp_a", "kp_A"), ("kp_b", "kp_B")):
        if aux.get(k) not in (None, ""):
            bits.append(f'{lb} <b>{esc(aux[k])}</b>')
    if aux.get("orient") not in (None, ""):
        bits.append(f'方向 <b>{esc(ORIENT.get(str(aux["orient"]), aux["orient"]))}</b>')
    note = p.get("note") or ""

    def side(sd, src, cls, tag):
        return (f'<figure class="evi-side {cls}"><span class="side-tag">{tag}</span>'
                f'<img src="{src}" alt="{esc(fig_label(sd))}" loading="lazy">'
                f'<figcaption>{esc(fig_label(sd))}</figcaption></figure>')

    title = esc(item.get("id") or "") + " · " + esc(item.get("slot") or "")
    return (f'<div class="evi"><div class="evi-head"><span class="evi-title">{title}</span>'
            f'<span class="evi-metric">A ↔ B · ' + (" · ".join(bits) or "无分值") + '</span></div>'
            f'<div class="evi-grid">{side(a, sa, "a", "A")}{side(b, sb, "b", "B")}</div>'
            + (f'<div class="evi-foot">{esc(note)}</div>' if note else "") + '</div>')


def render_table(t: dict) -> str:
    if not (t and t.get("rows")):
        return ""
    heads = "".join(f"<th>{esc(c)}</th>" for c in (t.get("headers") or []))
    hit = set(t.get("hit_cells") or [])
    body = []
    for ri, row in enumerate(t["rows"]):
        tds = []
        for ci, c in enumerate(row):
            cls = ' class="hit"' if f"{ri}:{ci}" in hit else ""
            tds.append(f"<td{cls}>{esc(c)}</td>")
        body.append("<tr>" + "".join(tds) + "</tr>")
    cap = t.get("caption")
    caphtml = f"<caption>{esc(str(cap).replace('**', ''))}</caption>" if cap else ""
    return (f'<table class="data">{caphtml}<thead><tr>{heads}</tr></thead>'
            f'<tbody>{"".join(body)}</tbody></table>')


def build_section(led: dict, base: Path) -> str:
    """只做图片 A/B。数值类的逐行对照表归「数据疑点」，由 render_report 直接渲染——
    同一批数字出现在两节里，读者会以为是两处问题。"""
    items = []
    for bucket in ("findings", "candidates", "manual_review"):
        for it in (led.get(bucket) or []):
            if not it.get("pair"):
                continue
            if str(it.get("slot") or "").startswith(("num.", "table.")):
                continue
            items.append(it)
    if not items:
        return ""
    parts = ['<section class="chapter" id="sec-evidence"><h2>证据对照（A / B 两处对号）</h2>'
             f'<details class="fold"><summary>{len(items)} 组图片对照'
             '（点击展开，A/B 并排逐组核对）</summary>'
             f'<div class="chapter-note">本节只搬运本轮已算出的图片比对：{len(items)} 组。'
             '分值、方向、坐标均来自工具原始输出，未做二次判断。</div>']
    for it in items:
        parts.append(render_pair(it, base))
    parts.append("</details></section>")
    return "\n".join(parts)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--html", required=True)
    ap.add_argument("--ledger", required=True)
    args = ap.parse_args()

    hp, lp = Path(args.html).resolve(), Path(args.ledger).resolve()
    led = json.loads(lp.read_text(encoding="utf-8"))
    base = lp.parent
    original = hp.read_text(encoding="utf-8")
    doc = re.sub(re.escape(MARK_BEGIN) + r".*?" + re.escape(MARK_END), "", original, flags=re.S)
    if re.search(r"""<section\b[^>]*\bid=["']sec-evidence["']""", doc):
        if doc != original:
            hp.write_text(doc, encoding="utf-8")
        print("已保留渲染器自带的证据对照。账本变更请重新渲染。")
        return 0
    sec = build_section(led, base)
    if not sec:
        if doc != original:
            hp.write_text(doc, encoding="utf-8")
        print("ledger 里没有 pair/table，未改动 HTML。")
        return 0

    block = MARK_BEGIN + CSS + sec + MARK_END
    if block in original and original.count(MARK_BEGIN) == 1:
        return 0

    anchor = '<section class="chapter" id="sec-candidates"'
    if anchor in doc:
        doc = doc.replace(anchor, block + "\n" + anchor, 1)
    elif "</main>" in doc:
        doc = doc.replace("</main>", block + "\n</main>", 1)
    else:
        doc = doc.replace("</body>", block + "\n</body>", 1)

    hp.write_text(doc, encoding="utf-8")
    print(f"已注入证据对照：{doc.count('class=\"evi\"')} 组图对照 → {hp.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
