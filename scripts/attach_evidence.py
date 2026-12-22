#!/usr/bin/env python3
"""attach_evidence.py — 给候选/人工复查条目补上「A/B 对照」与「数据对照表」。

解决的是报告里最要命的对账问题：
    只放一张图，读者知道"这图有问题"，但不知道"跟谁比出来的"；
    只写一句"24/24 逐位相等"，读者看不到是哪 24 个值、相等的是哪几格。

本脚本不改判定、不改等级、不新增结论，只把**已经算出来的东西**搬成可看的形态：
  1. `pair`：A/B 两侧的图路径 + 图号/页/面板/坐标 + 分值 + 方向
  2. `table`：数字类重复的逐行对照（相等格标红）

数据来源全部是 work/ 下已有产物，不重跑工具：
  - work/orb_batch.json      → eligible_flagged[]  : a, b, matches, orient, flag
  - work/kp.json             → 旧批次的特征点记录
  - work/g1c-filtered.json   → keep[]     : a, b（带 panels/ 前缀）
  - work/source_scan.json    → hits[]（逐行对照由 source_data_scan 生成）

用法：
    python scripts/attach_evidence.py \\
        --ledger <run>/ledger.json --run-dir <run> \\
        --out <run>/ledger.evidence.json

对应关系写在 `pair.pick` 里（cross_figure / same_figure / best_metric），
方便回头核对"为什么配这一对"。
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

PANEL_RE = re.compile(
    r"^(?P<fig>[A-Za-z]+\d*)_p(?P<page>\d+)_panel_(?P<panel>\d+)_(?P<box>y[\d-]+_x[\d-]+)\.(png|jpe?g|tif?f)$",
    re.I,
)


def parse_panel(name: str) -> dict | None:
    m = PANEL_RE.match(Path(name).name)
    if not m:
        return None
    return {
        "figure": m.group("fig"),
        "page": int(m.group("page")),
        "panel": m.group("panel"),
        "box": m.group("box").replace("_", " "),
    }


def side(path: str) -> dict:
    d = {"path": path, "panel_name": Path(path).name}
    d.update(parse_panel(path) or {})
    return d


def figure_key(s: dict) -> str:
    return str(s.get("figure") or "")


def load_pairs(run_dir: Path) -> list[dict]:
    """把通过守卫的产物统一成 {a,b,metric:{name,value,threshold},aux:{...},src}。"""
    out: list[dict] = []
    work = run_dir / "work"

    def _pick(*pats: str) -> Path | None:
        """产物名各轮不同（orb_batch / orb-v144 / orb_gray…）：先精确，再按模式找。"""
        for pat in pats:
            hits = sorted(x for x in work.glob(pat) if x.is_file())
            if hits:
                return hits[0]
        return None

    def read(path):
        return json.loads(path.read_text(encoding="utf-8")) if path else {}

    def key(row):
        return frozenset(Path(row[t]).name for t in ("a", "b"))

    gate = read(_pick("g1c-filtered.json", "*g1c*.json", "*filtered*.json"))
    if gate.get("status") == "UNPARSED-DOMINANT":
        return []
    keep = {key(p) for p in gate.get("keep", []) if p.get("a") and p.get("b")}
    data = read(_pick("orb_batch.json", "*orb*.json"))
    # Legacy batches can only be interpreted with the matching guard-kp file.
    kp = data.get("kp") or read(_pick("kp.json")).get("kp", {})
    limit = data.get("max_features", 500)
    for f in data.get("eligible_flagged", data.get("flagged", [])):
        if not f.get("a") or not f.get("b") or key(f) not in keep:
            continue
        counts = [kp.get(Path(f[t]).name) for t in ("a", "b")]
        if not all(isinstance(n, int) and 50 <= n < limit for n in counts):
            continue
        out.append({
            "a": f["a"], "b": f["b"],
            "metric": {"name": "ORB 匹配", "value": f.get("matches"),
                       "threshold": f">={data.get('strong', 30)} 人工复核"},
            "aux": {"orient": f.get("orient"), "kp_a": counts[0], "kp_b": counts[1]},
            "src": "orb_batch",
        })
    # G1.c is an allowlist, never a measurement. Gray dHash alone is insufficient.
    for row in gate.get("keep", []):
        if row.get("a") and row.get("b") and isinstance(row.get("dhash"), int) and 0 <= row["dhash"] < 16:
            out.append({"a": row["a"], "b": row["b"],
                        "metric": {"name": "dHash 距离", "value": row["dhash"], "threshold": "<16 强候选"},
                        "aux": {"ahash": row.get("ahash")}, "src": "dhash_parsed"})
    return out


def metric_rank(p: dict, prefer: list[str] | None = None) -> tuple:
    """排序：①跨图 ②对方图号是否出现在 location.figure 里 ③分值。"""
    a, b = side(p["a"]), side(p["b"])
    cross = 0 if (a.get("figure") and b.get("figure") and a["figure"] != b["figure"]) else 1
    pref = [x.lower() for x in (prefer or [])]
    other = b.get("figure", "").lower()
    hit = 0 if (pref and any(f in other or other in f for f in pref)) else 1
    m = p.get("metric") or {}
    val = m.get("value")
    try:
        val = float(val)
    except (TypeError, ValueError):
        val = 1e9
    if str(m.get("name", "")).startswith("ORB"):
        val = -val        # ORB 越大越像
    return (cross, hit, val)


def find_panel(rel_or_name: str, run_dir: Path) -> str | None:
    """把工具产物里的文件名解析成**真实相对路径**。

    工具输出里可能只是 basename（`EDFig2_p15_panel_026_....png`），
    也可能带 `panels/` 前缀，但都缺 `panels/<fig>_p<page>/` 这一层——
    直接拼 `panels/` + basename 会指向不存在的文件，报告里就只剩"资产缺失"。
    所以一律按磁盘实找，找不到就返回 None（由调用方诚实标注）。
    """
    name = Path(rel_or_name).name
    for cand in (run_dir / rel_or_name, run_dir / "panels" / rel_or_name):
        if cand.is_file():
            return cand.relative_to(run_dir).as_posix()
    hits = sorted((run_dir / "panels").glob(f"*/{name}"))
    if hits:
        return hits[0].relative_to(run_dir).as_posix()
    deep = sorted(run_dir.glob(f"**/{name}"))
    if deep:
        return deep[0].relative_to(run_dir).as_posix()
    return None


def pick_pair(needle: str, pairs: list[dict], run_dir: Path,
              prefer: list[str] | None = None) -> dict | None:
    base = Path(needle).name
    hits = [p for p in pairs
            if Path(p["a"]).name == base or Path(p["b"]).name == base]
    if not hits:
        return None
    hits.sort(key=lambda p: metric_rank(p, prefer))
    best = hits[0]
    # 统一成 a=needle，b=对方
    if Path(best["a"]).name != base:
        aux = dict(best.get("aux") or {})
        if "kp_a" in aux:
            aux["kp_a"], aux["kp_b"] = aux["kp_b"], aux["kp_a"]
        best = dict(best, a=best["b"], b=best["a"], aux=aux)
    a, b = side(best["a"]), side(best["b"])
    cross = bool(a.get("figure") and b.get("figure") and a["figure"] != b["figure"])
    note = ("跨图对照：两侧来自不同大图，非同源切片——这类最值得看。"
            if cross else
            "同图对照：两侧来自同一张大图的不同面板。若为正常图版切分，不构成复用。")
    whole = ""
    pa = find_panel(best["a"], run_dir)
    pb = find_panel(best["b"], run_dir)
    return {
        "a": dict(a, path=pa or best["a"]),
        "b": dict(b, path=pb or best["b"]),
        "metric": best.get("metric") or {},
        "aux": best.get("aux") or {},
        "src": best.get("src"),
        "pick": {"cross_figure": cross, "from": best.get("src"),
                 "n_candidates": len(hits),
                 "assets_found": bool(pa and pb)},
        "note": note,
    }


def _score_hit(h: dict) -> tuple:
    """排序：跨表逐位相等 > 固定差值/比例；同类型里看相等比例。"""
    kind = 2 if h.get("kind") in ("逐值一致","跨表逐位相等") else 1
    n = max(1, h.get("n") or len(h.get("rows") or []))
    return (kind, (h.get("eq") or 0) / n, n)


def _first_sentence(text: str, limit: int = 80) -> str:
    """把一段技术 note 压成一行标题：取第一个句号/分号前的内容。"""
    t = (text or "").strip().replace("\n", " ")
    cut = min([i for i in (t.find("。"), t.find("；"), t.find(";"), len(t)) if i > 0] or [len(t)])
    return (t[:cut] if cut <= limit else t[:limit] + "…").strip("。；; ")


def _from_candidate(c: dict) -> dict:
    """数值类候选 → 数据疑点卡片。

    候选里的表可能嵌在 `table` 字段下（执行者写法不统一），这里一律摊平到顶层，
    保证渲染器只认一套键。没表的只留文字说明，claim 取 note 首句。
    """
    tbl = c.get("table") if isinstance(c.get("table"), dict) else {}
    rows = tbl.get("rows") or c.get("rows") or []
    note = str(c.get("note") or "").strip()
    claim = str(c.get("claim") or "").strip() or _first_sentence(note) or "数值线索"
    out = {"claim": claim, **{k:c[k] for k in ("id","slot","review","evidence_level","location") if k in c}}
    if rows:
        out.update({
            "headers": tbl.get("headers") or c.get("headers") or ["#", "A", "B", "差值"],
            "rows": rows,
            "hit_cells": tbl.get("hit_cells") or c.get("hit_cells") or [],
            "hit_cols": tbl.get("hit_cols") or c.get("hit_cols") or [],
        })
        if tbl.get("caption"):
            out["caption"] = tbl["caption"]
    # claim 本身就是从 note 截出来的话，别再重复一遍
    if note and not note.startswith(claim[:20]):
        out["note"] = note
    return out


def build_data_tables(run_dir: Path, cap: int = 5) -> tuple[list[dict], int]:
    """从 work/source_scan.json 生成「数据疑点」用的逐行对照（相等格标红）。

    不依赖任何论文专用文件：只要 source_data_scan 跑过，任何论文都能出表。
    返回 (前 cap 条对照, 总命中数)——总数只用来写一句出处，不在报告里堆条目。
    """
    f = run_dir / "work" / "source_scan.json"
    if not f.is_file():
        return [], 0
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return [], 0
    hits = [h for h in (d.get("hits") or []) if h.get("rows")]
    if not hits:
        return [], 0
    hits.sort(key=_score_hit, reverse=True)

    out: list[dict] = []
    for h in hits[:cap]:
        kind = h.get("kind") or "重复"
        detail = h.get("detail") or ""
        sheet, col = h.get("sheet") or "", h.get("column") or ""
        locations = " ↔ ".join(h.get("locations", [])) or f"{h.get('file')} / {sheet} / {col}"
        steps = ["按坐标核对原始表、样本 ID 和缺失行。"]
        if kind == "高精度重复":
            steps.append("核查检测下限、默认填充值、舍入精度和技术重复。")
        elif kind in ("固定差值", "固定比例"):
            steps.append("核查单位换算、基线校正和派生公式。")
        else:
            steps.append("按样本键回查共享对照、排序和重复使用的测量结果。")
        out.append({
            "headers": h.get("headers") or ["#", "A", "B", "差值"],
            "rows": h["rows"],
            "hit_cells": h.get("hit_cells") or [],
            "hit_cols": h.get("hit_cols") or [],
            "claim": f"{kind}：{sheet} 的 {col} 列，{detail}" if (sheet or col) else f"{kind}：{detail}",
            "caption": f"仅为 L1 线索，最多展示 30 对。{locations}",
            "review": dict(materials=locations, steps=steps,
                           decision="有共享记录或已知换算依据时记录解释。对应关系不明时保留待核。"),
        })
    return out, len(hits)


def cap_of(s: dict) -> str:
    """对照弹窗里显示的图注：图号 · 页 · 面板 · 坐标（四样缺一不可）。"""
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


def clean_note(note: str, cross: bool) -> str:
    """跨图对照的条目，note 里常带"同图/同父图"字样（描述的是 A 侧自身来源）。

    渲染器会按这些词把条目当低价值折掉，于是真复用被埋。
    这里只做措辞修正：跨图时把误导词换掉，判定一个字不动。
    """
    if not cross or not note:
        return note
    for w in ("同父图小图元", "同父图", "同图切片", "同图"):
        if w in note:
            note = note.replace(w, "本侧源图内切片")
    return note


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ledger", required=True)
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--r-result",action="append",default=[])
    args = ap.parse_args()

    run_dir = Path(args.run_dir).resolve()
    led = json.loads(Path(args.ledger).read_text(encoding="utf-8"))
    from review import attach
    attach(led, run_dir)
    from review import attach_r, bind_tasks
    bind_tasks(led)
    attach_r(led,args.r_result)
    pairs = load_pairs(run_dir)

    n_pair = n_tab = 0
    for bucket in ("candidates", "manual_review", "findings"):
        for item in (led.get(bucket) or []):
            slot = str(item.get("slot") or "")
            # ① 图片类：找 A/B
            if slot.startswith("image."):
                if item.get("source") == "blot":
                    continue
                if item.get("pair"):
                    continue      # 已有 A/B（如 image_scan 的包含命中）→ 不覆盖，避免换成另一对
                needle = ""
                for im in (item.get("images") or []):
                    if im.get("path"):
                        needle = im["path"]
                        break
                if not needle:
                    loc = item.get("location") or {}
                    needle = str(loc.get("panel") or "")
                if needle:
                    loc = item.get("location") or {}
                    # location.figure 里的图号是执行者判断"跟谁比"的依据，优先按它配
                    prefer = re.findall(r"(?:ED)?Fig[_ ]?\d+", str(loc.get("figure") or ""))
                    pool = pairs
                    if slot == "image.geometric":
                        pool = [p for p in pool if p["src"] == "orb_batch"]
                    named = {Path(i["path"]).name for i in item.get("images") or [] if i.get("path")}
                    if len(named) >= 2:
                        pool = [p for p in pool if {Path(p["a"]).name, Path(p["b"]).name} == named]
                    elif len([p for p in pool if Path(needle).name in (Path(p["a"]).name, Path(p["b"]).name)]) > 1:
                        pool = []  # ambiguous partner, never pick by score
                    pr = pick_pair(needle, pool, run_dir, prefer)
                    if pr:
                        item["pair"] = pr
                        n_pair += 1
                        # 关键：把两侧都写进 images[]，现成渲染器即可并排显示
                        item["images"] = [
                            {"path": pr["a"]["path"], "side": "a",
                             "caption": "A · " + cap_of(pr["a"])},
                            {"path": pr["b"]["path"], "side": "b",
                             "caption": "B · " + cap_of(pr["b"])},
                        ]
                        item["images_note"] = None
                        item["note"] = clean_note(item.get("note") or "",
                                                  bool((pr.get("pick") or {}).get("cross_figure")))
                    else:
                        # 诚实：找不到比对对象就说找不到，不能拿单图冒充"对照"
                        item["pair_missing"] = "未找到唯一且通过守卫的配对。请核对原始记录和两侧文件名。"
    from blot_report import attach as attach_blot
    attach_blot(led, run_dir)
    tables, n_hits = build_data_tables(run_dir)

    # Keep unverified tables separate from findings without a proven location match.
    # 数值类候选：没有图、本来就不该出现在「候选清单」里；把它们连同说明搬进数据疑点
    cands = led.get("candidates") or []
    numeric = [c for c in cands if str(c.get("slot") or "").startswith(("num.", "table."))]
    if numeric:
        led["candidates"] = [c for c in cands if c not in numeric]
        # 不按位置猜测候选与表的对应关系。
        for c in numeric:
            led.setdefault("data_tables", []).append(_from_candidate(c))

    for t in tables:
        led.setdefault("data_tables", []).append(t)

    # 精确去重，同时去掉没有表也没有说明的空卡
    uniq, seen = [], set()
    for t in (led.get("data_tables") or []):
        rows = t.get("rows") or []
        # 同一批数看「行数 + 第一行内容」，不看表头——表头各轮写法不一
        key = json.dumps(t,sort_keys=True,ensure_ascii=False)
        if key in seen or (not rows and not (t.get("claim") or "").strip()):
            continue
        seen.add(key)
        uniq.append(t)
    led["data_tables"] = uniq
    n_tab = len(uniq)
    audit = run_dir / "work" / "source_scan.json"
    if audit.is_file():
        try:
            doc = json.loads(audit.read_text("utf8"))
        except (OSError, ValueError):
            doc = {}
            led["numeric_track"] = dict(status="PARTIAL", reason="表格扫描记录无法读取。")
        cov = doc.get("coverage")
        if cov:
            led["source_coverage"] = cov
            led["data_tables"] = [t for t in led["data_tables"] if t.get("source") != "table_coverage"]
            led["data_tables"].insert(0, {
                "source": "table_coverage",
                "claim": f"数字轨读取 {cov['sheets']} 张表，识别 {cov['numeric']} 个数值，{cov['measurement']} 个进入测量列。实际比较 {cov['compared']} 对，其中 {cov['aligned']} 对使用 ID。",
                "note": f"表扫描 {doc['status']}。分类不代表完成核验。请提供尚缺的全部原始表、样本映射及单位说明。"
            })
            if doc["status"] != "OK":
                led["numeric_track"] = dict(status="PARTIAL" if cov["measurement"] else "UNAVAILABLE",reason="表格扫描未完成，请查看 source_scan.json 中的错误和覆盖记录。")
    rebuild = run_dir / "work" / "rebuild.json"
    if rebuild.exists():
        result = json.loads(rebuild.read_text("utf8"))
        led["data_tables"] = [t for t in led["data_tables"] if t.get("source") != "rebuild"]
        if result["status"] != "OK":
            track = led.setdefault("numeric_track", {})
            if track.get("status") != "UNAVAILABLE":
                track["status"] = "PARTIAL"
            track["reason"] = (track.get("reason") or "") + " 部分图表或统计结果尚未复核。"
        coverage = result.get("coverage", {})
        if coverage:
            led["data_tables"].append(dict(source="rebuild",
                claim=f"图表复核 · 清单预期 {coverage['expected']} 项，映射 {coverage['mapped']} 项，图元数量完整 {coverage['plotted']} 项，R 返回统计摘要 {coverage['rebuilt']} 项。按比较项计数。",
                note="清单之外的图表不计入已核验范围。"))
        for item in result["panels"]:
            m = item.get("mapping", {})
            r = item.get("r", {})
            coords = " / ".join([m.get("file", ""), m.get("sheet", ""), *m.get("ranges", [])])
            details = [*item["signals"], *item["gaps"]]
            if item.get("pairing"):
                details.append(item["pairing"])
            if r.get("groups"):
                details.append("各组 n / 均值 / SEM　" + "，".join(
                    f"{g['n']} / {g['mean']:.5g} / {g['sem']:.5g}" for g in r["groups"]))
            if item.get("connections"):
                details.append("配对连接线 "+item["connections"]["status"])
            for c in r.get("contrasts",[]):
                details.append(f"组 {c['groups']} Bonferroni P={c['bonferroni']:.6g}")
            if "p" in r:
                details.append(f"{r['method']} 复算 P={r['p']:.6g}，发表 P {m.get('p','未给出')}")
            for i, check in enumerate(item.get("plot", {}).get("checks", []), 1):
                if check:
                    details.append(f"组 {i} 比对 {check['n']} 个图元，最大偏差 {check['max_error']:.4g}")
            if item.get("plot"):
                details.append(f"轴单位容差 {item['plot']['tolerance']:.4g}")
            label = "待复核" if item["signals"] else "材料不足" if item["gaps"] or item.get("pairing") else "已核对指定项目"
            led["data_tables"].append(dict(source="rebuild",
                claim=f"{item['panel']} · {label}。" + "。".join(details),
                review=dict(materials=coords.strip(" /") or "对应图的全部原始表和图号映射",
                  steps=["核对坐标轴、样本量、单位和配对键。","按图注核对检验方向、多重校正与舍入。"],
                  decision="只有排除绘图误差与分析口径差异后再评估。")))
    from acquisition_report import attach as attach_acquisition
    attach_acquisition(led,run_dir)
    if n_hits > len(tables):
        led.setdefault("data_tables", []).append({
            "claim": f"另有 {n_hits - len(tables)} 条待复核线索",
            "note": "完整清单见 work/source_scan.json；报告仅展示部分对照。",
        })

    Path(args.out).write_text(json.dumps(led, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"A/B 对照 {n_pair} 条 · 数据疑点对照 {n_tab} 条 · pairs 池 {len(pairs)} → {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
