#!/usr/bin/env python3
"""source_data_scan.py — 源数据重复检测（`num.duplicate` 的降级版，不依赖外部脚本）。

背景（2026-12-11）：一篇 Nature 论文作者后来承认 7 处表格源数据重复，但我们上一版报告
`num.duplicate` 直接 UNAVAILABLE——因为「没随 PDF 附 xlsx」。实际上 Source Data 就挂在
期刊页上（见 fetch_source_data.py）。拿到之后，连 Fig.1c vs Fig.1f 的 24/24 逐位相等都能直接复现。

检测三类模式（都只出 L1 线索，不进 findings）：
  1. 同列内重复：一列数值里出现 ≥2 次完全相同的值（含"差 0"）
  2. 跨 sheet 同名列表逐位相等：如 Fig.1c 与 Fig.1f 的 Oscie1-1 列
  3. 跨 sheet 同名列表固定差值 / 固定比例（如恒为 -5..+6 的整数偏移、0.980392 比例）

用法：
  python scripts/source_data_scan.py --run-dir <run> --out work/source_scan.json
退出码：0 完成；2 目录不存在；3 没有可扫的 xlsx。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

MIN_CELLS = 3
EQ_TOL = 1e-9
EQ_RATIO = 0.8          # 逐位相等达到 80% 才报
DIFF_TOL = 1e-6
RATIO_MIN_N = 4         # 比值检测至少 4 对，避免 n=2 的巧合


def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _is_row_index(vals: list[float]) -> bool:
    """1,2,3… 这种行号列不是数据；跨 sheet 一定「全等」，报了全是噪音。"""
    return len(vals) >= 3 and all(abs(vals[i] - (vals[0] + i)) < 1e-9 for i in range(len(vals)))


def load_columns(path: Path) -> dict[str, dict[str, list[float]]]:
    """返回 {sheet: {列名: [数值...]}}；表头取前 5 行里第一个「≥2 个非空字符串」的行。"""
    try:
        import openpyxl
    except ImportError:
        return {}
    out: dict[str, dict[str, list[float]]] = {}
    try:
        wb = openpyxl.load_workbook(path, data_only=True)
    except Exception:
        return {}
    for s in wb.sheetnames:
        ws = wb[s]
        rows = list(ws.iter_rows(values_only=True))
        header = None
        for i, r in enumerate(rows[:6]):
            if sum(1 for c in r if isinstance(c, str) and c.strip()) >= 2:
                header = i
                break
        if header is None:
            continue
        names = [(str(c).strip() if c is not None else f"col{j}") for j, c in enumerate(rows[header])]
        cols: dict[str, list[float]] = {}
        for j, nm in enumerate(names):
            if re.fullmatch(r"col\d+", nm):
                continue          # 表头没识别出来，整列跳过
            vals = [rows[i][j] for i in range(header + 1, len(rows)) if j < len(rows[i]) and _num(rows[i][j])]
            vals = [round(float(v), 12) for v in vals]
            if len(vals) >= MIN_CELLS and not _is_row_index(vals):
                cols[nm] = vals
        if cols:
            out[s] = cols
    wb.close()
    return out


def _rows_payload(s1: str, s2: str, col: str, v1: list[float], v2: list[float],
                  n: int, cap: int = 30) -> dict:
    """给报告用的逐行对照：序号 / 两侧值 / 差值，相等格标出来。只取前 cap 行。"""
    m = min(n, cap)
    rows, hit = [], []
    for k in range(m):
        d = v1[k] - v2[k]
        eq = abs(d) < EQ_TOL
        rows.append([str(k + 1), f"{v1[k]:.9g}", f"{v2[k]:.9g}", "0" if eq else f"{d:.3g}"])
        if eq:
            hit += [f"{k}:1", f"{k}:2"]
    return {"headers": ["#", f"{s1} · {col}", f"{s2} · {col}", "差值"],
            "rows": rows, "hit_cells": hit, "hit_cols": []}


def scan_file(path: Path) -> list[dict]:
    data = load_columns(path)
    hits: list[dict] = []
    # ① 同列内重复值
    for sheet, cols in data.items():
        for nm, vals in cols.items():
            seen: dict[float, int] = {}
            for v in vals:
                seen[round(v, 6)] = seen.get(round(v, 6), 0) + 1
            dup = {k: c for k, c in seen.items() if c >= 2}
            if dup and len(vals) >= 4:
                hits.append({"kind": "重复值", "file": path.name, "sheet": sheet, "column": nm,
                             "n": len(vals), "detail": f"{len(dup)} 个值重复出现（最多 {max(dup.values())} 次）",
                             "values": sorted(dup)[:6]})
    # ②③ 跨 sheet 同名列
    flat = [(s, nm, vals) for s, cols in data.items() for nm, vals in cols.items()]
    for i in range(len(flat)):
        for j in range(i + 1, len(flat)):
            s1, n1, v1 = flat[i]
            s2, n2, v2 = flat[j]
            if s1 == s2 or n1 != n2:
                continue
            n = min(len(v1), len(v2))
            if n < MIN_CELLS:
                continue
            eq = sum(1 for k in range(n) if abs(v1[k] - v2[k]) < EQ_TOL)
            if eq >= EQ_RATIO * n:
                hits.append({"kind": "跨表逐位相等", "file": path.name, "sheet": f"{s1} ↔ {s2}",
                             "column": n1, "n": n, "eq": eq,
                             "detail": f"{eq}/{n} 个值逐位完全相同",
                             **_rows_payload(s1, s2, n1, v1, v2, n)})
                continue
            diffs = [round(v1[k] - v2[k], 9) for k in range(n)]
            if len(set(diffs)) <= 2:
                hits.append({"kind": "跨表固定差值", "file": path.name, "sheet": f"{s1} ↔ {s2}",
                             "column": n1, "n": n, "detail": f"差值恒为 {sorted(set(diffs))[:3]}",
                             **_rows_payload(s1, s2, n1, v1, v2, n)})
                continue
            if n >= RATIO_MIN_N and all(abs(v2[k]) > 1e-12 for k in range(n)):
                ratios = [round(v1[k] / v2[k], 6) for k in range(n)]
                if max(ratios) - min(ratios) < 1e-4:
                    hits.append({"kind": "跨表固定比例", "file": path.name, "sheet": f"{s1} ↔ {s2}",
                                 "column": n1, "n": n, "detail": f"比值恒为 {ratios[0]}"})
    return hits


def main() -> int:
    ap = argparse.ArgumentParser(description="源数据重复检测（L1）")
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    run = Path(args.run_dir)
    sd = run / "source_data"
    if not sd.is_dir():
        print(f"✗ 没有 source_data/：先跑 fetch_source_data.py（{sd.as_posix()}）")
        return 2
    xls = sorted(sd.glob("*.xlsx"))
    if not xls:
        print("✗ source_data/ 里没有 xlsx")
        return 3

    all_hits: list[dict] = []
    for p in xls:
        all_hits.extend(scan_file(p))

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"n_files": len(xls), "n_hits": len(all_hits), "hits": all_hits},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"扫了 {len(xls)} 个 xlsx，命中 {len(all_hits)} 条（L1，只进候选）")
    for h in all_hits[:12]:
        print(f"  · [{h['kind']}] {h['sheet']} / {h['column']}：{h['detail']}")
    if len(all_hits) > 12:
        print(f"  …… 其余 {len(all_hits) - 12} 条见 {out.as_posix()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
