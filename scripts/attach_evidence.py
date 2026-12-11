#!/usr/bin/env python3
"""attach_evidence.py — 给候选/人工复查条目补上「A/B 对照」与「数据对照表」。

解决的是报告里最要命的对账问题：
    只放一张图，读者知道"这图有问题"，但不知道"跟谁比出来的"；
    只写一句"24/24 逐位相等"，读者看不到是哪 24 个值、相等的是哪几格。

本脚本不改判定、不改等级、不新增结论，只把**已经算出来的东西**搬成可看的形态：
  1. `pair`：A/B 两侧的图路径 + 图号/页/面板/坐标 + 分值 + 方向
  2. `table`：数字类重复的逐行对照（相等格标红）

数据来源全部是 work/ 下已有产物，不重跑工具：
  - work/orb_batch.json      → flagged[]  : a, b, matches, orient, flag
  - work/dhash_parsed.json   → pairs[]    : a, b, dhash, ahash, flag
  - work/g1c-filtered.json   → keep[]     : a, b（带 panels/ 前缀）
  - work/fig1c_vs_1f.json    → 两列数值 + n_equal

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
    """把三种产物统一成 {a,b,metric:{name,value,threshold},aux:{...},src}。"""
    out: list[dict] = []
    work = run_dir / "work"

    def _pick(*pats: str) -> Path | None:
        """产物名各轮不同（orb_batch / orb-v144 / orb_gray…）：先精确，再按模式找。"""
        for pat in pats:
            hits = sorted(x for x in work.glob(pat) if x.is_file())
            if hits:
                return hits[0]
        return None

    orb = _pick("orb_batch.json", "*orb*.json")
    if orb and orb.is_file():
        try:
            for f in (json.loads(orb.read_text(encoding="utf-8")).get("flagged") or []):
                if not (f.get("a") and f.get("b")):
                    continue
                out.append({
                    "a": str(f["a"]), "b": str(f["b"]),
                    "metric": {"name": "ORB 匹配", "value": f.get("matches"),
                               "threshold": ">=30 判变换后复用"},
                    "aux": {"orient": f.get("orient")},
                    "src": "orb_batch",
                })
        except Exception:
            pass

    dh = _pick("dhash_parsed.json", "*dhash*.json")
    if dh and dh.is_file():
        try:
            for p in (json.loads(dh.read_text(encoding="utf-8")).get("pairs") or []):
                if not (p.get("a") and p.get("b")):
                    continue
                d = p.get("dhash")
                if d is None or d > 32:          # 只留强/灰区下沿，全量 19 万对没有意义
                    continue
                out.append({
                    "a": str(p["a"]), "b": str(p["b"]),
                    "metric": {"name": "dHash 距离", "value": d, "threshold": "<16 强候选"},
                    "aux": {"ahash": p.get("ahash")},
                    "src": "dhash_parsed",
                })
        except Exception:
            pass

    g1c = _pick("g1c-filtered.json", "*g1c*.json", "*filtered*.json")
    if g1c and g1c.is_file():
        try:
            for p in (json.loads(g1c.read_text(encoding="utf-8")).get("keep") or []):
                if not (p.get("a") and p.get("b")):
                    continue
                out.append({
                    "a": str(p["a"]), "b": str(p["b"]),
                    "metric": {"name": "G1.c 过滤后保留", "value": p.get("slice_tol", "")},
                    "aux": {}, "src": "g1c_keep",
                })
        except Exception:
            pass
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
        best = dict(best, a=best["b"], b=best["a"])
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
        "pick": {"cross_figure": cross, "from": best.get("src"),
                 "n_candidates": len(hits),
                 "assets_found": bool(pa and pb)},
        "note": note,
    }


def build_num_table(run_dir: Path) -> dict | None:
    """从 work/source_scan.json 取最硬的一条跨表命中，做成逐行对照（相等格标红）。

    不再依赖某篇论文专用的 fig1c_vs_1f.json：只要 source_data_scan 跑过，任何论文都能出表。
    """
    f = run_dir / "work" / "source_scan.json"
    if not f.is_file():
        return None
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return None
    cands = [h for h in (d.get("hits") or []) if h.get("rows")]
    if not cands:
        return None

    def score(h: dict) -> tuple:
        kind = 1 if h.get("kind") == "跨表逐位相等" else 0
        n = max(1, h.get("n") or len(h.get("rows") or []))
        return (kind, (h.get("eq") or 0) / n)

    best = max(cands, key=score)
    return {
        "headers": best.get("headers") or ["#", "A", "B", "差值"],
        "rows": best["rows"],
        "hit_cells": best.get("hit_cells") or [],
        "hit_cols": best.get("hit_cols") or [],
        "caption": (f"{best.get('sheet')} 的 {best.get('column')} 列：{best.get('detail')}；"
                    f"相等单元格已标红。来源 source_data/（{best.get('file')}）。"
                    "整列数值完全搬移，通常不是笔误。"),
    }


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
    args = ap.parse_args()

    run_dir = Path(args.run_dir).resolve()
    led = json.loads(Path(args.ledger).read_text(encoding="utf-8"))
    pairs = load_pairs(run_dir)

    n_pair = n_tab = 0
    table_done = False
    for bucket in ("candidates", "manual_review", "findings"):
        for item in (led.get(bucket) or []):
            slot = str(item.get("slot") or "")
            # ① 图片类：找 A/B
            if slot.startswith("image."):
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
                    pr = pick_pair(needle, pairs, run_dir, prefer)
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
                        item["pair_missing"] = (
                            "该面板在本轮比对产物里没有配对记录（dHash / ORB / G1.c 均无此文件）。"
                            "说明它是单独抽出来看的，不是某对比较的产物——"
                            "此时分值无从复核，请按人工复查对待。"
                        )
            # ② 数字类：做对照表
            if slot.startswith("num.") or slot == "table.text_mismatch":
                if item.get("table"):
                    table_done = True
                    continue
                t = build_num_table(run_dir)
                if t:
                    item["table"] = t
                    n_tab += 1
                    table_done = True

    # 没有 num.* / table.* 条目时，源数据对照表独立成一节（不硬塞给某条图片候选）
    if not table_done:
        t = build_num_table(run_dir)
        if t:
            led["source_table"] = t
            n_tab += 1

    Path(args.out).write_text(json.dumps(led, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"A/B 对照 {n_pair} 条 · 数据对照表 {n_tab} 条 · pairs 池 {len(pairs)} → {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
