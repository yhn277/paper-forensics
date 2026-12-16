#!/usr/bin/env python3
"""image_scan.py — 跨图「同源块」扫描：补 dHash 全比漏掉的那一类。

为什么需要它
------------
`image_dup.py` 做的是**整面板对整面板**的 dHash：把 A 缩到 16×16 和 B 缩到 16×16 比。
只要两处内容尺寸差得远、或者一边是整块另一边被切成了条，这一对就永远对不上
（2026-12-11 实测：论文里被指重复的一块 Y2H 平板，一边整块、一边被切成 8 条横条，
dHash 最小值到 40 以上，整条队列里没有任何一对命中）。

本脚本换一个粒度：**在一块图里找另一块图的像**（containment），三种情形都覆盖：
  1. 整块 ≈ 整块            → 32×32 缩略图相关系数（向量化，一次算完）
  2. 小块 ≈ 大块的一部分     → 多尺度滑窗归一化互相关（FFT 实现）
  3. 同一块被重切/缩放       → 上面两种任一中命中即可

三道门槛把噪声挡在外面（缺一条就会满屏假阳性）：
  - **结构**：梯度能量低的块（空白平板、纯色背景）不参与——它们跟谁都能"很像"；
  - **跨图**：同图内部的面板不报（那是图版切分，不是复用）；
  - **相关**：整块 0.94 / 包含 0.96，且要求结构能量两侧都达标。

用法：
    python scripts/image_scan.py --run-dir <run> --out <run>/work/image_scan.json
    python scripts/image_scan.py --run-dir <run> --write-ledger      # 直接并进 ledger.json

输出（work/image_scan.json）：
    {"n_panels": 621, "n_pairs": ..., "hits": [
        {"kind": "whole"|"contain", "a": {...}, "b": {...},
         "ncc": 0.972, "scale": 1.8, "grad": [12.4, 9.8], "axis": [x, y]}]}

注意：这是**线索**，不是结论。命中只说明"两块像素高度一致"，是否构成不当复用
仍要看原始图与实验记录——本脚本不写 findings，只写 candidates。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import numpy as np
from PIL import Image

PANEL_RE = re.compile(
    r"^(?P<fig>[A-Za-z]+\d*)_p(?P<page>\d+)_panel_(?P<panel>\d+)_"
    r"(?P<box>y[\d-]+_x[\d-]+)\.(png|jpe?g|tif?f)$",
    re.I,
)

THUMB = 32            # 整块比对的缩略图边长
GRAD_MIN = 4.0        # 梯度能量下限：低于此视为无结构（空白/纯色）
STD_MIN = 5.0         # 灰度标准差下限
NCC_WHOLE = 0.94      # 整块相关阈值
NCC_CONTAIN = 0.96    # 包含相关阈值（滑窗更容易凑高分，门槛要高）
MAX_CONTAIN = 300     # 最多做多少次包含搜索（按面积比排序取前 N）
CONTAIN_MAX_SIDE = 480  # 包含搜索前把大图压到这个长边，控成本
FRACS = (0.28, 0.38, 0.50, 0.65, 0.80)   # 模板宽度占大图宽度的比例


# ---------------------------------------------------------------- 读图


def _gray(p: Path) -> np.ndarray | None:
    try:
        im = Image.open(p).convert("L")
    except Exception:
        return None
    return np.asarray(im, dtype=np.float32)


def _grad_energy(a: np.ndarray) -> float:
    """平均梯度幅值（Sobel 的简化版）。空白平板 ≈ 0，真实条带/菌落 ≫ 5。"""
    if a.size == 0:
        return 0.0
    gx = np.abs(np.diff(a, axis=1)).mean() if a.shape[1] > 1 else 0.0
    gy = np.abs(np.diff(a, axis=0)).mean() if a.shape[0] > 1 else 0.0
    return float(gx + gy)


def _thumb(a: np.ndarray) -> np.ndarray:
    im = Image.fromarray(a.astype(np.uint8)).resize((THUMB, THUMB), Image.LANCZOS)
    v = np.asarray(im, dtype=np.float32).ravel()
    v -= v.mean()
    n = float(np.linalg.norm(v))
    return v / n if n else v


def collect(run_dir: Path, min_side: int) -> list[dict]:
    """收集候选块：优先 panels/，没有就用 figures/。"""
    roots = [run_dir / "panels"]
    if not any(p.is_dir() for p in roots):
        roots = [run_dir / "figures"]
    items: list[dict] = []
    for root in roots:
        if not root.is_dir():
            continue
        for p in sorted(root.rglob("*.png")):
            a = _gray(p)
            if a is None or min(a.shape) < min_side:
                continue
            std = float(a.std())
            grad = _grad_energy(a)
            if std < STD_MIN or grad < GRAD_MIN:
                continue
            m = PANEL_RE.match(p.name)
            items.append({
                "path": p.relative_to(run_dir).as_posix(),
                "figure": m["fig"] if m else (p.parent.name if p.parent != root else p.stem),
                "page": int(m.group("page")) if m else None,
                "panel": m.group("panel") if m else None,
                "box": (m.group("box").replace("_", " ") if m else None),
                "w": int(a.shape[1]), "h": int(a.shape[0]),
                "std": round(std, 2), "grad": round(grad, 2),
                "_v": _thumb(a),
            })
    return items


# ---------------------------------------------------------------- 两种比对


def whole_hits(items: list[dict], thr: float) -> list[dict]:
    """整块 ≈ 整块：一次矩阵乘算完全部跨图对。"""
    if len(items) < 2:
        return []
    V = np.stack([it["_v"] for it in items])
    C = V @ V.T
    fig = np.array([it["figure"] for it in items])
    cross = fig[:, None] != fig[None, :]
    np.fill_diagonal(cross, False)
    idx = np.where(cross & (C >= thr))
    seen: set[tuple[int, int]] = set()
    out = []
    for i, j in zip(*idx):
        key = (min(i, j), max(i, j))
        if key in seen:
            continue
        seen.add(key)
        out.append({"kind": "whole", "i": key[0], "j": key[1],
                    "ncc": round(float(C[key[0], key[1]]), 4)})
    out.sort(key=lambda h: -h["ncc"])
    return out


def _ncc_map(big: np.ndarray, tmpl: np.ndarray) -> tuple[float, int, int]:
    """归一化互相关图（FFT）。返回 (峰值, x, y)。tmpl 必须小于 big。"""
    bh, bw = big.shape
    th, tw = tmpl.shape
    if th >= bh or tw >= bw:
        return -1.0, 0, 0
    fh, fw = bh + 1, bw + 1
    # Keep FFT and centering in double precision, including the template.
    tmpl = tmpl.astype(np.float64)
    t = tmpl - tmpl.mean()
    tn = float(np.sqrt((t * t).sum()))
    if tn == 0:
        return -1.0, 0, 0

    # 先做**全局**归一化再算：像素值 200~250 时 sum_b2 - n·mean² 会吃掉有效位，
    # 相关系数能算出 5.4 这种不可能的数值。NCC 对整体线性变换不变，归一化不改变结果。
    B = big.astype(np.float64)
    bs = float(B.std())
    if bs == 0:
        return -1.0, 0, 0
    if bs > 0:
        B = (B - B.mean()) / bs
    ones = np.ones((th, tw), dtype=np.float64)
    sum_b = _conv(B, ones, fh, fw)                 # 窗口内和
    sum_b2 = _conv(B * B, ones, fh, fw)            # 窗口内平方和
    corr = _conv(B, t[::-1, ::-1], fh, fw)         # 窗口内 correlation

    n = th * tw
    mean_b = sum_b / n
    # Σ(B_w - mean)²；模板已去均值，故分子就是 corr 本身
    ss_b = np.maximum(sum_b2 - n * mean_b * mean_b, 0.0)
    denom = np.sqrt(ss_b) * tn
    with np.errstate(invalid="ignore", divide="ignore"):
        r = np.where((ss_b >= n * (STD_MIN / bs)**2) & (denom > 1e-6), corr / denom, -1.0)
    r = np.clip(np.nan_to_num(r, nan=-1.0, posinf=-1.0, neginf=-1.0), -1.0, 1.0)
    y, x = np.unravel_index(int(np.argmax(r)), r.shape)
    return float(r[y, x]), int(x), int(y)


def _conv(a: np.ndarray, k: np.ndarray, fh: int, fw: int) -> np.ndarray:
    """valid 卷积：用 FFT，返回形状 (fh-th+1, fw-tw+1)。"""
    from numpy.fft import irfft2, rfft2
    th, tw = k.shape
    ah, aw = a.shape
    H, W = ah + th - 1, aw + tw - 1
    Hf, Wf = 1 << (H - 1).bit_length(), 1 << (W - 1).bit_length()
    fa = rfft2(a, (Hf, Wf), axes=(0, 1))
    fk = rfft2(k, (Hf, Wf), axes=(0, 1))
    full = irfft2(fa * fk, (Hf, Wf), axes=(0, 1))
    out = full[th - 1:ah, tw - 1:aw]
    return out[:fh, :fw]


def contain_hits(items: list[dict], pairs: list[tuple[int, int]], thr: float, stats=None) -> list[dict]:
    """小块 ≈ 大块的一部分：按面积比排序，最多做 MAX_CONTAIN 次。"""
    out = []
    done = 0
    for i, j in pairs:
        if done >= MAX_CONTAIN:
            break
        a, b = items[i], items[j]
        area_a, area_b = a["w"] * a["h"], b["w"] * b["h"]
        big_i, small_i = (i, j) if area_a >= area_b else (j, i)
        big, small = items[big_i], items[small_i]
        ratio = (big["w"] * big["h"]) / max(1.0, small["w"] * small["h"])
        if ratio < 1.6:                       # 面积差不够大，整块比对已覆盖
            continue
        A = _gray(_RUN / big["path"])
        S = _gray(_RUN / small["path"])
        if A is None or S is None:
            continue
        # FFT 前把大图压到长边 ≤ 480：相关系数对分辨率不敏感，成本却差 16 倍
        k = min(1.0, CONTAIN_MAX_SIDE / max(A.shape))
        if k < 1.0:
            A = np.asarray(Image.fromarray(A.astype(np.uint8)).resize(
                (max(8, int(A.shape[1] * k)), max(8, int(A.shape[0] * k))), Image.LANCZOS),
                dtype=np.float32)
        bh, bw = A.shape
        best = (-1.0, 0, 0, 1.0)
        for frac in FRACS:
            # 模板宽度按大图宽度的比例给，一次覆盖「小块是大图的 1/4 ~ 4/5」
            w = max(12, int(bw * frac))
            h = max(12, int(round(w * S.shape[0] / max(1, S.shape[1]))))
            if h >= bh or w >= bw:
                continue
            t = np.asarray(Image.fromarray(S.astype(np.uint8)).resize((w, h), Image.LANCZOS),
                           dtype=np.float32)
            if t.std() < STD_MIN or _grad_energy(t) < GRAD_MIN:
                continue
            r, x, y = _ncc_map(A, t)
            if r > best[0]:
                # 坐标换回原始像素
                best = (r, int(x / k) if k else x, int(y / k) if k else y,
                        round(w / k / max(1.0, float(S.shape[1])), 3))
        if best[0] > -1 and stats is not None:
            stats["contain_tested"] += 1
        done += 1
        if best[0] >= thr:
            out.append({"kind": "contain", "i": big_i, "j": small_i,
                        "ncc": round(best[0], 4), "axis": [best[1], best[2]],
                        "scale": best[3]})
    out.sort(key=lambda h: -h["ncc"])
    return out


# ---------------------------------------------------------------- 输出


def to_records(items: list[dict], hits: list[dict], cap: int) -> list[dict]:
    recs = []
    for h in hits[:cap]:
        a, b = items[h["i"]], items[h["j"]]
        recs.append({
            "kind": h["kind"], "ncc": h["ncc"],
            "scale": h.get("scale"), "axis": h.get("axis"),
            "a": {k: a[k] for k in ("path", "figure", "page", "panel", "box", "w", "h", "grad")},
            "b": {k: b[k] for k in ("path", "figure", "page", "panel", "box", "w", "h", "grad")},
        })
    return recs


def merge_ledger(ledger_path: Path, recs: list[dict]) -> int:
    """把扫描命中并进 ledger.candidates（不动 findings，不写严重度结论）。"""
    led = json.loads(ledger_path.read_text(encoding="utf-8"))
    cands = led.setdefault("candidates", [])
    have = {tuple(sorted(i["path"] for i in c["images"]))
            for c in cands if c.get("source") == "image_scan" and len(c.get("images", [])) == 2}
    used = {c.get("id") for c in cands}
    n = serial = 0
    for r in recs:
        key = tuple(sorted((r["a"]["path"], r["b"]["path"])))
        if key in have:
            continue
        have.add(key)
        n += 1
        serial += 1
        while f"IS-{serial:03d}" in used:
            serial += 1
        cid = f"IS-{serial:03d}"
        cands.append({
            "id": cid,
            "slot": "image.duplicate",
            "evidence_level": "L1",
            "source": "image_scan",
            "note": (f"{'整块' if r['kind'] == 'whole' else '包含'}比对："
                     f"{r['a']['figure']} ↔ {r['b']['figure']}，"
                     f"相关系数 {r['ncc']:.3f}（{r['a']['w']}×{r['a']['h']} vs "
                     f"{r['b']['w']}×{r['b']['h']}）。像素高度一致，是否复用需看原图与实验记录。"),
            "images": [
                {"path": r["a"]["path"], "side": "a",
                 "caption": f"A · {_label(r['a'])}"},
                {"path": r["b"]["path"], "side": "b",
                 "caption": f"B · {_label(r['b'])}"},
            ],
            "pair": {
                "a": {**r["a"], "path": r["a"]["path"]},
                "b": {**r["b"], "path": r["b"]["path"]},
                "metric": {"name": "缩略图相关" if r["kind"] == "whole" else "包含相关",
                           "value": r["ncc"], "threshold": "≥0.94 整块 / ≥0.96 包含"},
                "aux": {"scale": r.get("scale"), "axis": r.get("axis")},
                "pick": {"cross_figure": True, "from": "image_scan",
                         "n_candidates": 1, "assets_found": True},
                "note": "两块像素高度一致；包含比对说明是小块整体出现在大块内部。",
            },
        })
    ledger_path.write_text(json.dumps(led, ensure_ascii=False, indent=2), encoding="utf-8")
    return n


def _label(side: dict) -> str:
    fig = str(side.get("figure") or "图号未定")
    parts = [fig]
    if side.get("page"):
        parts.append(f"p.{side['page']}")
    if side.get("panel"):
        parts.append(f"面板 {side['panel']}")
    if side.get("box"):
        parts.append(f"坐标 {side['box']}")
    return " · ".join(parts)


_RUN = Path(".")


def _selftest() -> int:
    """造一个「缩放后贴进另一张图」的用例，验证包含搜索确实能抓到。

    为什么自带测试：这条链路最容易在改参数时悄悄失效（阈值、归一化、降采样）。
    跑一次 3 秒，比事后解释「为什么没报」便宜得多。
    """
    import tempfile
    global _RUN
    tmp = Path(tempfile.mkdtemp(prefix="imgscan-selftest-"))
    (tmp / "panels" / "FigA_p1").mkdir(parents=True)
    (tmp / "panels" / "FigB_p2").mkdir(parents=True)

    rng = np.random.default_rng(7)
    h, w = 90, 260
    small = np.full((h, w), 235, np.uint8)
    for y0 in (10, 32, 54, 76):
        small[y0:y0 + 12, 8:w - 8] = rng.integers(30, 90, (12, w - 16)).astype(np.uint8)
    Image.fromarray(small).save(tmp / "panels" / "FigA_p1" / "FigA_p1_panel_000_y100-190_x10-270.png")

    big = np.full((520, 760), 248, np.uint8)
    big[300:300 + int(h * 1.9), 60:60 + int(w * 1.9)] = np.asarray(
        Image.fromarray(small).resize((int(w * 1.9), int(h * 1.9)), Image.LANCZOS))
    Image.fromarray(big).save(tmp / "panels" / "FigB_p2" / "FigB_p2_panel_003_y0-520_x0-760.png")

    _RUN = tmp
    items = collect(tmp, 32)
    pairs = [(0, 1)]
    hits = contain_hits(items, pairs, NCC_CONTAIN)
    ok = bool(hits) and hits[0]["ncc"] >= 0.90
    print(f"自检：{len(items)} 块 · 包含命中 {len(hits)} · "
          f"最高相关 {hits[0]['ncc'] if hits else 0:.3f} → {'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


def main() -> int:
    global _RUN
    ap = argparse.ArgumentParser(description="跨图同源块扫描（整块 + 包含）")
    ap.add_argument("--run-dir", required=False)
    ap.add_argument("--out", default=None)
    ap.add_argument("--min-side", type=int, default=32)
    ap.add_argument("--ncc-whole", type=float, default=NCC_WHOLE)
    ap.add_argument("--ncc-contain", type=float, default=NCC_CONTAIN)
    ap.add_argument("--cap", type=int, default=12, help="最多输出几条线索")
    ap.add_argument("--write-ledger", action="store_true",
                    help="把命中并进 <run>/ledger.json 的 candidates")
    ap.add_argument("--selftest", action="store_true", help="跑内置用例，确认扫描没退化")
    args = ap.parse_args()

    if args.selftest:
        return _selftest()

    if not args.run_dir:
        ap.error("--run-dir required for scans")
    run = Path(args.run_dir).resolve()
    _RUN = run
    items = collect(run, args.min_side)
    if len(items) < 2:
        print(f"可用块不足（{len(items)} 个）：检查 panels/ 或 figures/ 是否存在且非空白。")
        return 3

    whole = whole_hits(items, args.ncc_whole)
    # 整块没中、但面积比悬殊的，再试包含搜索
    cand_pairs = [(h["i"], h["j"]) for h in whole]
    if len(cand_pairs) < 50:
        by_area = sorted(range(len(items)), key=lambda k: -(items[k]["w"] * items[k]["h"]))
        for x in range(min(len(by_area), 80)):
            for y in range(len(by_area) - 1, -1, -1):
                i, j = by_area[x], by_area[y]
                if items[i]["figure"] != items[j]["figure"]:
                    cand_pairs.append((i, j))
                if len(cand_pairs) >= 200:
                    break
            if len(cand_pairs) >= 200:
                break
    # 同一对可能出现两次（整块命中 + 面积排序），去重后再做包含搜索
    cand_pairs = list(dict.fromkeys(tuple(sorted(p)) for p in cand_pairs))
    from collections import Counter
    groups = Counter(i["figure"] for i in items)
    pairs = (len(items)**2 - sum(v*v for v in groups.values())) // 2
    if not pairs:
        print("没有跨组配对")
        return 3
    stats = dict(n_pairs=pairs, contain_queued=len(cand_pairs), contain_tested=0,
                 whole_threshold=args.ncc_whole, contain_threshold=args.ncc_contain)
    contain = contain_hits(items, cand_pairs, args.ncc_contain, stats)

    hits = sorted(whole + contain, key=lambda h: -h["ncc"])
    recs = to_records(items, hits, args.cap)

    out = Path(args.out) if args.out else (run / "work" / "image_scan.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"n_panels": len(items), **stats, "total_hits": len(hits), "omitted": len(hits)-len(recs), "hits": recs},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"扫描 {len(items)} 块 · 整块命中 {len(whole)} · 包含命中 {len(contain)} "
          f"→ {out.as_posix()}")

    if args.write_ledger:
        lp = run / "ledger.json"
        if not lp.is_file():
            # 扫描本身是成功的，缺的只是落点；不要因为这一步让整轮记成"跑失败"
            print(f"未找到 {lp.as_posix()}：先写 ledger.json 再跑 --write-ledger。"
                  f"本轮命中已存在 {out.as_posix()}，可稍后用同一条命令补并。")
        else:
            n = merge_ledger(lp, recs)
            print(f"已并进 ledger.json：新增 {n} 条候选（IS-xxx）")
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    raise SystemExit(main())

