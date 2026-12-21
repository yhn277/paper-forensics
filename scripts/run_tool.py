#!/usr/bin/env python3
"""run_tool.py — 外部取证脚本的调度/解析层（只解析，不实现取证算法）。

定位
----
paper-forensics 是「只调度、不执行」的总则。外部脚本（image_dup.py /
image_dup_orb.py / channel_check.py）有三个作业层问题：

  1. `image_dup.py` 恒返回 0，`image_dup_orb.py` 只有 flag 才返回 1
     → 退出码不能当作业状态；
  2. 灰区逐对起 CLI（实测 150 对 / 202 s，第 94 对被 120 s 超时 SIGTERM）；
  3. G1.c / G1.d 的判据散落在 gates.md 里，靠人记。

本脚本只做四件事，**不比对图像、不算哈希、不算 p 值**：
  · 把外部脚本的 stdout 解析成结构化 JSON；
  · 给统一且稳定的退出码；
  · 执行 G1.c（同源相邻切片）与 G1.d（kp 饱和 / 适用域）守卫；
  · 把 ORB 队列分块调度 + 断点续跑（仍是调外部脚本，不自己算 ORB）。

稳定退出码（给无头队列用，别再读外部脚本的退出码）
----------------------------------------------------
  0  完成，无 flag、无守卫拦截
  1  完成，有 flag（需要人复核）
  2  输入 / 命令 / 外部脚本错误（阻塞，重试前先修）
  3  守卫拦下：结果无判别力或越域，不得写进 findings[]

用法
----
  python scripts/run_tool.py parse-orb  --stdout work/orb_gray.txt --out work/orb.json
  python scripts/run_tool.py parse-dhash --stdout work/dhash_all.txt --out work/dhash.json
  python scripts/run_tool.py filter-adjacent --pairs work/gray_pairs.txt --out work/filtered.json
  python scripts/run_tool.py guard-kp --stdout work/orb_figures.txt --max-features 500
  python scripts/run_tool.py guard-domain --panels panels/ --out work/domain.json
  python scripts/run_tool.py orb-batch --pairs work/filtered.json --tool <IA>/image_dup_orb.py \
      --panels panels/ --state work/orb_state.json --out work/orb_batch.json --resume

所有子命令把结构化结果写 JSON（--out 指定；不给则打到 stdout），
人类可读摘要走 stderr。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# G1.c 默认参数，与 routing.yaml:constants 对齐
DEFAULT_GUTTER = 6
DEFAULT_GAP_TOL = 2
DEFAULT_ASPECT_MAX = 8
DEFAULT_SMALL_MAX = 200      # 同一主图内长边 <= 200 px 的小图元（刻度/图例/小图标）
DEFAULT_SLICE_TOL = 16       # 切片伪影容差：同图小图元/相邻切片且 dHash < 16 → 不进候选
DEFAULT_MAX_FEATURES = 500

IMG_EXT = r"(?:png|jpg|jpeg|tif|tiff|bmp)"
PANEL_RE = re.compile(
    rf"^(?P<parent>.+?)_panel_\d+_y(?P<y1>\d+)-(?P<y2>\d+)_x(?P<x1>\d+)-(?P<x2>\d+)\.{IMG_EXT}$",
    re.I,
)
KP_RE = re.compile(rf"(\S+\.{IMG_EXT})\s+kp=(\d+)", re.I)
ORB_PAIR_RE = re.compile(
    rf"^\s*(\S+\.{IMG_EXT})\s+(\S+\.{IMG_EXT})\s+(\d+)\s+(same|mirror)\s*(.*)$", re.I
)
DHASH_PAIR_RE = re.compile(
    rf"^\s*(\S+\.{IMG_EXT})\s+(\S+\.{IMG_EXT})\s+(\d+)\s+(\d+)\s*(.*)$", re.I
)
# image_dup_orb.py 对加载失败的图只往 stderr 写一行、然后 exit 0。
# 不识别它，"图全没读进来"与"读进来了但没命中"在 stdout 上完全同形（2026-12-09 实测）。
LOAD_FAIL_RE = re.compile(r"could not load\s+(.+?)\s+\(cv2\.imread returned None\)", re.I)


def out_json(obj, dest: str | None) -> None:
    text = json.dumps(obj, ensure_ascii=False, indent=2)
    if dest:
        p = Path(dest)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        print(f"[run_tool] 已写 {p.as_posix()}", file=sys.stderr)
    else:
        print(text)


def brief(msg: str) -> None:
    print(f"[run_tool] {msg}", file=sys.stderr)


def read_text(path: str) -> str | None:
    p = Path(path)
    if not p.is_file():
        brief(f"找不到输入文件：{p.as_posix()}")
        return None
    return p.read_text(encoding="utf-8", errors="replace")


# --------------------------------------------------------------- 解析
def parse_orb(txt: str) -> dict:
    kp = {m.group(1): int(m.group(2)) for m in KP_RE.finditer(txt)}
    pairs = []
    for line in txt.splitlines():
        m = ORB_PAIR_RE.match(line)
        if m:
            pairs.append({"a": m.group(1), "b": m.group(2),
                          "matches": int(m.group(3)), "orient": m.group(4),
                          "flag": m.group(5).strip()})
    flagged = [p for p in pairs if p["flag"] and "weak" not in p["flag"].lower()]
    load_failed = [m.group(1) for m in LOAD_FAIL_RE.finditer(txt)]
    # 调用级状态：区分「没跑成」与「跑了没命中」。三者不可混为一谈。
    if load_failed:
        status = "LOAD_FAILED" if not pairs else "PARTIAL"
    elif not kp and not pairs:
        status = "NO_INPUT"
    else:
        status = "OK"
    return {"kp": kp, "pairs": pairs,
            "n_pairs": len(pairs), "flagged": flagged,
            "n_flagged": len(flagged),
            "kp_min": min(kp.values()) if kp else None,
            "kp_max": max(kp.values()) if kp else None,
            "load_failed": load_failed, "n_load_failed": len(load_failed),
            "status": status, "passes": 1}


def parse_dhash(txt: str) -> dict:
    pairs = []
    for line in txt.splitlines():
        m = DHASH_PAIR_RE.match(line)
        if m:
            pairs.append({"a": m.group(1), "b": m.group(2),
                          "dhash": int(m.group(3)), "ahash": int(m.group(4)),
                          "flag": m.group(5).strip()})
    gray = [p for p in pairs if 16 <= p["dhash"] <= 60]
    return {"pairs": pairs, "n_pairs": len(pairs),
            "strong": sum(1 for p in pairs if p["dhash"] < 16),
            "gray": gray, "n_gray": len(gray),
            "far": sum(1 for p in pairs if p["dhash"] > 60)}


def cmd_parse_orb(args) -> int:
    txt = read_text(args.stdout)
    if txt is None:
        return 2
    parsed = parse_orb(txt)
    out_json(parsed, args.out)
    brief(f"ORB：{parsed['n_pairs']} 对，flag {parsed['n_flagged']} 对，"
          f"kp {parsed['kp_min']}–{parsed['kp_max']}")
    if parsed["n_load_failed"]:
        brief(f"✗ {parsed['n_load_failed']} 张图加载失败（cv2.imread returned None）"
              f"——本次 ORB 结果不完整，不得当作“无命中”")
        return 2
    if parsed["status"] == "NO_INPUT":
        brief("✗ stdout 里既无 kp 行也无配对行：参数错或图全未读入，不得当作“无命中”")
        return 2
    return 1 if parsed["n_flagged"] else 0


def cmd_parse_dhash(args) -> int:
    txt = read_text(args.stdout)
    if txt is None:
        return 2
    parsed = parse_dhash(txt)
    parsed["status"] = "OK" if parsed["n_pairs"] else "NO_INPUT"
    if args.near_out:
        out_json(dict(status=parsed["status"],
                      pairs=[p for p in parsed["pairs"] if p["dhash"] <= 60]), args.near_out)
    out_json(parsed, args.out)
    if not parsed["n_pairs"]:
        brief("无法解析任何 dHash 配对，请检查输入")
        return 2
    brief(f"dHash：{parsed['n_pairs']} 对，灰区 {parsed['n_gray']} 对需上 ORB（G2）")
    return 0


# --------------------------------------------------------------- G1.c
def panel_meta(name: str) -> dict | None:
    """从 panel_split 的文件名解析父图与像素边界；解析不出返回 None。"""
    m = PANEL_RE.match(Path(name).name)
    if not m:
        return None
    x1, x2 = int(m.group("x1")), int(m.group("x2"))
    y1, y2 = int(m.group("y1")), int(m.group("y2"))
    w, h = max(1, x2 - x1), max(1, y2 - y1)
    return {"parent": m.group("parent"), "x1": x1, "x2": x2,
            "y1": y1, "y2": y2, "w": w, "h": h,
            "aspect": round(max(w, h) / min(w, h), 2)}


def adjacent_reason(a: dict, b: dict, gap_tol: int, aspect_max: int,
                    small_max: int = DEFAULT_SMALL_MAX) -> str | None:
    """返回命中原因；None 表示不是同源相邻切片 / 小图元重复。"""
    for meta, label in ((a, "a"), (b, "b")):
        if meta["aspect"] > aspect_max:
            return (f"{label} 是极端窄条 {meta['w']}x{meta['h']} "
                    f"(aspect={meta['aspect']} > {aspect_max})，连续图被纵切的典型产物")
    if a["parent"] != b["parent"]:
        return None
    # 同一主图内的两个小图元（刻度、图例、小图标、重复 bar）：dHash 可低到 3–15，
    # 但那是同一张图里的重复图元，不构成跨图/跨面板复用。实测 5 对 ★★★ 全属此类。
    if max(a["w"], a["h"]) <= small_max and max(b["w"], b["h"]) <= small_max:
        return (f"同父图 {a['parent']} 内两个小图元 "
                f"({a['w']}x{a['h']} / {b['w']}x{b['h']}，长边 <= {small_max} px)，"
                "多为坐标轴/图例/刻度等重复图元，dHash 强候选不构成跨图复用")
    x_gap = max(0, max(a["x1"], b["x1"]) - min(a["x2"], b["x2"]))
    y_gap = max(0, max(a["y1"], b["y1"]) - min(a["y2"], b["y2"]))
    if x_gap <= gap_tol and y_gap <= gap_tol:
        return (f"同父图 {a['parent']} 且坐标相邻 "
                f"(x_gap={x_gap}, y_gap={y_gap} <= {gap_tol})，同一连续图的相邻切片")
    return None


def load_pairs(path: str) -> list[dict] | None:
    """支持两种输入：awk 产出的 `a b d` 三列，或 JSON（含 pairs / keep 数组）。"""
    txt = read_text(path)
    if txt is None:
        return None
    stripped = txt.lstrip()
    if stripped.startswith("{") or stripped.startswith("["):
        try:
            obj = json.loads(txt)
        except json.JSONDecodeError as e:
            brief(f"JSON 解析失败：{e}")
            return None
        if isinstance(obj, dict):
            if obj.get("status") in ("UNPARSED-DOMINANT", "NO_INPUT", "LOAD_FAILED"):
                brief("输入文件状态无效")
                return None
            obj = obj.get("keep", obj.get("pairs"))
        if not isinstance(obj, list):
            return None
        rows = []
        for x in obj:
            if isinstance(x, list) and len(x) >= 2:
                x = dict(a=x[0], b=x[1], dhash=x[2] if len(x)>2 else None)
            if not isinstance(x, dict) or not all(isinstance(x.get(t), str) and x[t] for t in ("a","b")):
                brief("图对字段缺失，停止处理")
                return None
            rows.append(x)
        return rows
    pairs = []
    for line in txt.splitlines():
        cols = line.split()
        if len(cols) >= 2:
            pairs.append({"a": cols[0], "b": cols[1],
                          "dhash": int(cols[2]) if len(cols) > 2 and cols[2].isdigit() else None})
    return pairs


def cmd_filter_adjacent(args) -> int:
    pairs = load_pairs(args.pairs)
    if pairs is None:
        return 2
    # 实测：panel_split 标称 gutter=6，但相邻面板实际间隙可达 9 px（幼苗两行 998x183）。
    # 用 2*gutter + tol 兜住；同父图 + 两轴间隙都小才拦，跨图/远距不误杀。
    tol = args.gutter * 2 + args.gap_tol
    keep, dropped, unknown = [], [], 0
    for p in pairs:
        a, b = panel_meta(p["a"]), panel_meta(p["b"])
        if not a or not b:
            # 解析不出坐标时不拦（宁可放过，也不误杀）；计数留痕
            unknown += 1
            keep.append(p)
            continue
        why = adjacent_reason(a, b, tol, args.aspect_max, args.small_max)
        if why:
            item = {**p, "guard_status": "SAME-SOURCE-ADJACENT",
                    "reason": why, "a_meta": a, "b_meta": b}
            # 切片伪影：同图内的小图元/相邻切片，dHash 又低于容差——这是切图与压缩带来的
            # 像素误差，不是「跨图复用」。默认不进候选清单，只在 guards.md 留档。
            if (("小图元" in why or "相邻切片" in why)
                    and isinstance(p.get("dhash"), int)
                    and p["dhash"] < args.slice_tolerance):
                item["noise"] = True
                item["noise_kind"] = "SLICE-ARTIFACT"
            dropped.append(item)
        else:
            keep.append(p)
    n_noise = sum(1 for d in dropped if d.get("noise"))
    result = {
        "guard": "G1.c",
        "params": {"min_gutter_px": args.gutter, "gap_tolerance": args.gap_tol,
                   "gap_threshold_px": tol,
                   "gap_formula": "2 * min_gutter_px + gap_tolerance",
                   "aspect_max": args.aspect_max, "small_max_px": args.small_max,
                   "slice_tolerance": args.slice_tolerance,
                   "max_unparsed_ratio": args.max_unparsed_ratio},
        "n_in": len(pairs), "n_keep": len(keep), "n_dropped": len(dropped),
        "n_noise": n_noise,
        "n_unparsed": unknown,
        "keep": keep, "dropped": dropped,
        "note": ("noise=true 的是切片伪影（同图小图元/相邻切片且 dHash < slice_tolerance），"
                 "**不进 candidates[]**，只在 guards.md 留档；其余 dropped 仍写 candidates[]"
                 "（source=kp_guard）"),
    }
    ratio = unknown / max(1, len(pairs))
    result["unparsed_ratio"] = round(ratio, 3)
    if ratio > args.max_unparsed_ratio:
        # 坐标解析不出来时本守卫等于没跑；放行 169 对会让 G1.c 静默失效
        result["status"] = "UNPARSED-DOMINANT"
        if args.gray_out:
            out_json(dict(status=result["status"], pairs=[]), args.gray_out)
        result["note"] = ("坐标解析失败占比超阈值：G1.c 实际未生效。"
                          "检查面板命名是否仍为 <parent>_panel_<i>_y<y1>-<y2>_x<x1>-<x2>.png")
        out_json(result, args.out)
        brief(f"✗ G1.c 未生效：坐标解析失败 {unknown}/{len(pairs)}（{ratio:.0%}）"
              f" > {args.max_unparsed_ratio:.0%}，不得把结果当“已过滤”")
        return 2
    result["status"] = "PARTIAL" if unknown else "OK"
    if args.gray_out:
        gray = [p for p in keep if isinstance(p.get("dhash"), int) and 16 <= p["dhash"] <= 60
                and panel_meta(p["a"]) and panel_meta(p["b"])]
        result["n_gray"] = len(gray)
        out_json(dict(status=result["status"], pairs=gray), args.gray_out)
    out_json(result, args.out)
    brief(f"G1.c：{len(pairs)} 对 → 保留 {len(keep)} / 拦下 {len(dropped)}"
          f"（其中切片伪影 {n_noise}，不进候选；坐标解析失败 {unknown} 对，按保留处理）")
    return 0 if not dropped else 3


# --------------------------------------------------------------- G1.d
def cmd_guard_kp(args) -> int:
    txt = read_text(args.stdout)
    if txt is None:
        return 2
    parsed = parse_orb(txt)
    if not parsed["kp"]:
        # 一张图都没读到 kp：守卫无输入。此时若判 OK，等于替一次失败的调用背书。
        out_json({"guard": "G1.d/KP-SATURATED", "verdict": "NO_INPUT",
                  "max_features": args.max_features,
                  "load_failed": parsed["load_failed"],
                  "n_load_failed": parsed["n_load_failed"],
                  "note": ("stdout 里没有任何 kp 行：图全未加载（cv2 非 ASCII 路径）"
                           "或参数错。守卫无法判定，不得当作 OK")}, args.out)
        brief(f"✗ 没有任何 kp 行（加载失败 {parsed['n_load_failed']} 张）："
              "守卫无输入，不得当 OK")
        return 2
    saturated = {k: v for k, v in parsed["kp"].items() if v >= args.max_features}
    low = {k: v for k, v in parsed["kp"].items() if v < 50}
    n_fail = parsed["n_load_failed"]
    # status / verdict 必须与退出码同向：旧版「有 kp<50 却写 verdict=OK」但 exit 3，
    # 只读 verdict 的消费方会把它当放行（2026-12-10 实测点出）。
    if n_fail:
        status = "PARTIAL"
    elif saturated or low:
        status = "DEGRADED"
    else:
        status = "OK"
    if saturated:
        verdict = "NO-DISCRIMINATIVE-POWER"
        note = ("逐图 kp 达到 nfeatures 上限，ORB 特征被截断，matches 不再反映内容重合度；"
                "该次 ORB 结果不得进 findings[]（实测 7 主图 21 对 9 对假阳性）")
    elif low:
        verdict = "KP-LOW"
        note = (f"{len(low)} 张图 kp<50：这些图上的 matches 是少数特征点反复凑出来的，"
                "不得单独当复用证据；引用 matches 必须同时写两侧 kp")
    else:
        verdict = "OK"
        note = "未发现 kp 饱和，也没有 kp<50 的图"
    result = {
        "guard": "G1.d/KP-SATURATED",
        "max_features": args.max_features,
        "kp": parsed["kp"], "n_images": len(parsed["kp"]),
        "saturated": saturated, "kp_below_50": low,
        "load_failed": parsed["load_failed"],
        "n_load_failed": n_fail,
        "status": status,
        "verdict": verdict,
        "note": note,
    }
    out_json(result, args.out)
    brief(f"G1.d：{len(parsed['kp'])} 张图，饱和 {len(saturated)}，kp<50 {len(low)}，"
          f"加载失败 {n_fail}；status={status} verdict={verdict}")
    if n_fail:
        brief("✗ 有图未加载，kp 覆盖不完整；先修路径再判定")
        return 2
    return 3 if (saturated or low) else 0


def cmd_guard_domain(args) -> int:
    """适用域粗判：只读图，不做取证。

    三重粗筛，任一不过即不可用：
      ① 短边 >= min_side  —— 排除 140x57 这类条带/切片；
      ② 长宽比 <= max_aspect —— 排除长条视野；
      ③ 通道均值差 >= min_spread —— 排除中性色（箱线图/示意图/WB/照片）。
    spread 落在 weak_ratio*min_spread ~ min_spread 之间标 WEAK：仍算不可用，但单独计数，
    提示可能是弱荧光、需人工确认。宁可错杀，不许把条带当显微图。
    """
    try:
        from PIL import Image, ImageStat
    except ImportError:
        brief("缺 Pillow，无法判适用域；一律按 OUT-OF-DOMAIN 处理（宁可错杀）")
        out_json({"guard": "G1.d/OUT-OF-DOMAIN", "error": "Pillow missing",
                  "verdict": "ALL_UNKNOWN"}, args.out)
        return 3
    p = Path(args.panels)
    files = sorted(p.rglob("*")) if p.is_dir() else [p]
    files = [f for f in files if f.is_file() and f.suffix.lower() in
             (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp")]
    if not files:
        brief(f"没有可读面板：{p.as_posix()}")
        return 2
    result = {}
    counts = {"FLUORESCENCE": 0, "WEAK": 0, "OUT-OF-DOMAIN": 0, "UNKNOWN": 0}
    weak_line = args.min_spread * args.weak_ratio
    for f in files:
        try:
            with Image.open(f) as im:
                w, h = im.size
                rgb = im.convert("RGB")
                means = ImageStat.Stat(rgb).mean
                hist = rgb.convert("L").histogram()
            spread = max(means) - min(means)
            aspect = max(w, h) / max(1, min(w, h))
            total = sum(hist) or 1
            dark_ratio = sum(hist[:60]) / total
            mean_gray = sum(i * c for i, c in enumerate(hist)) / total
            if min(w, h) < args.min_side:
                status, reason = "OUT-OF-DOMAIN", f"短边 {min(w, h)} px < {args.min_side}，非视野尺度"
            elif aspect > args.max_aspect:
                status, reason = ("OUT-OF-DOMAIN",
                                  f"长宽比 {aspect:.1f} > {args.max_aspect}，条带/切片而非视野")
            elif dark_ratio < args.min_dark_ratio:
                # 荧光显微图背景接近黑；平板照片/示意图/彩色照片背景是亮的。
                # 实测：酵母平板（-LW+X-α-Gal）spread 够高，但 dark_ratio 只有个位数。
                status, reason = ("OUT-OF-DOMAIN",
                                  f"暗像素(<60)占比 {dark_ratio:.0%} < {args.min_dark_ratio:.0%}，"
                                  f"背景偏亮（mean={mean_gray:.0f}），更像平板/示意图/照片")
            elif spread >= args.min_spread:
                status, reason = "FLUORESCENCE", None
            elif spread >= weak_line:
                status, reason = ("WEAK",
                                  f"spread {spread:.1f} 落在 {weak_line:.0f}–{args.min_spread:.0f}，弱荧光待人工确认")
            else:
                status, reason = "OUT-OF-DOMAIN", f"spread {spread:.1f} < {weak_line:.0f}，近中性色"
            item = {"status": status, "channel_spread": round(spread, 2),
                    "size": [w, h], "aspect": round(aspect, 2),
                    "dark_ratio": round(dark_ratio, 3), "mean_gray": round(mean_gray, 1),
                    "means": [round(x, 1) for x in means]}
            if reason:
                item["reason"] = reason
            result[f.name] = item
        except Exception as e:
            result[f.name] = {"status": "UNKNOWN", "error": str(e)[:120]}
        counts[result[f.name]["status"]] += 1
    out_json({"guard": "G1.d/OUT-OF-DOMAIN",
              "params": {"min_channel_spread": args.min_spread,
                         "weak_ratio": args.weak_ratio,
                         "min_side_px": args.min_side,
                         "max_aspect": args.max_aspect,
                         "min_dark_ratio": args.min_dark_ratio},
              "counts": counts, "n_usable": counts["FLUORESCENCE"],
              "panels": result,
              "note": ("只有 FLUORESCENCE 可进 channel_check；WEAK / OUT-OF-DOMAIN / UNKNOWN "
                       "的标签一律只进 candidates[]")}, args.out)
    brief(f"G1.d 适用域：可用 {counts['FLUORESCENCE']} / 弱 {counts['WEAK']}"
          f" / 越域 {counts['OUT-OF-DOMAIN']} / 未知 {counts['UNKNOWN']}"
          f"（spread>={args.min_spread}，短边>={args.min_side}，aspect<={args.max_aspect}，"
          f"暗占比>={args.min_dark_ratio:.0%}）")
    return 0


# --------------------------------------------------------------- 批量调度
def has_non_ascii(s: str) -> bool:
    return any(ord(c) > 127 for c in s)


def stage_ascii_root(root: Path) -> tuple[Path, Path | None]:
    """cv2.imread 在 Windows 上读不了非 ASCII 路径：返回 None，脚本仍 exit 0。

    把 --panels 复制到 %TEMP% 下的 ASCII 路径再跑，返回 (可用根, 临时根或 None)。
    只复制、不改内容；调用方负责 rmtree。
    """
    if not has_non_ascii(str(root.resolve())):
        return root, None
    tmp = Path(tempfile.mkdtemp(prefix="pf_ascii_"))
    if root.is_dir():
        dst = tmp / "panels"
        shutil.copytree(root, dst)
    else:
        dst = tmp / ("img" + root.suffix.lower())
        shutil.copy2(root, dst)
    brief(f"路径含非 ASCII 字符 → 已暂存到 {dst.as_posix()}（cv2 读不了中文路径）")
    return dst, tmp


def _orb_once(files: list[Path], tool: Path, args) -> dict:
    """调一次外部 ORB 脚本，返回 parse_orb 结果；超时/异常抛 RuntimeError。

    必须把 stderr 一起送进 parse_orb：`image_dup_orb.py:161` 把
    `could not load ... (cv2.imread returned None)` 写到 **stderr**，
    只读 stdout 会让批量路径的 LOAD_FAILED 恒为 0（2026-12-09 受控实验证实）。
    """
    cmd = [sys.executable, tool.as_posix(), *[q.as_posix() for q in files],
           "--strong", str(args.strong), "--weak", str(args.weak),
           "--max-features", str(args.max_features), "--ratio", str(args.ratio)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=args.timeout)
    except subprocess.TimeoutExpired as e:
        raise RuntimeError(f"超时 {args.timeout}s（{len(files)} 图）") from e
    except Exception as e:
        raise RuntimeError(f"调用失败：{e}") from e
    result = parse_orb((r.stdout or "") + "\n" + (r.stderr or ""))
    if r.returncode not in (0, 1) or result["n_load_failed"]:
        raise RuntimeError(f"ORB 失败，退出码 {r.returncode}，加载失败 {result['n_load_failed']}")
    result["kp"] = {Path(n).name: v for n, v in result["kp"].items()}
    if set(result["kp"]) != {q.name for q in files}:
        raise RuntimeError("ORB 未返回全部输入的 kp，拒绝记作已比较")
    return result


def _pair_key(p: dict) -> frozenset:
    """统一按 basename 配对：脚本 stdout 可能是绝对路径，wanted 是 basename。"""
    return frozenset((Path(p["a"]).name, Path(p["b"]).name))


def _merge_orb(a: dict, b: dict) -> dict:
    """正序 / 逆序两次结果合并：同一对取 matches 最大的一条。

    `image_dup_orb.py:match_pair` 是「以第一个参数为查询」的不对称实现：
    同一对图 (kp148, kp3) 正向 56、反向 0。不双向跑，matches 就取决于文件名排序，
    同一批数据换个命名就换个结论（2026-12-09 实测 56 → 0）。
    """
    best: dict[frozenset, dict] = {}
    for p in (a["pairs"] + b["pairs"]):
        k = _pair_key(p)
        if k not in best or p["matches"] > best[k]["matches"]:
            best[k] = p
    pairs = list(best.values())
    kp = dict(a["kp"])
    kp.update(b["kp"])
    flagged = [p for p in pairs if p["flag"] and "weak" not in p["flag"].lower()]
    failed = list(dict.fromkeys(a["load_failed"] + b["load_failed"]))
    if failed:
        status = "LOAD_FAILED" if not pairs else "PARTIAL"
    elif not kp and not pairs:
        status = "NO_INPUT"
    else:
        status = "OK"
    return {"kp": kp, "pairs": pairs, "n_pairs": len(pairs),
            "flagged": flagged, "n_flagged": len(flagged),
            "kp_min": min(kp.values()) if kp else None,
            "kp_max": max(kp.values()) if kp else None,
            "load_failed": failed, "n_load_failed": len(failed),
            "status": status, "passes": a.get("passes", 1) + b.get("passes", 1)}


def _orb_call(files: list[Path], tool: Path, args) -> dict:
    """默认双向：正序 + 逆序各跑一次，合并取 matches 最大。

    `matches` 是查询方向的函数，不是对称度量。单次运行只能说明「不少于这个数」；
    确认复用必须双向。`--one-way` 可以关掉（省一半时间，但结论要按「不少于」写）。
    """
    forward = _orb_once(files, tool, args)
    if getattr(args, "one_way", False) or len(files) < 2:
        return forward
    backward = _orb_once(list(reversed(files)), tool, args)
    return _merge_orb(forward, backward)


def pairs_fingerprint(pairs: list[dict]) -> str:
    """pairs 内容指纹：增删/改名会变，纯顺序变化不变。

    `--resume` 只看 `n_requested` 是不够的：两次输入对数相同（比如都是 94）时，
    旧 `pairs` 会被当成新结果复用（2026-12-09 实测：v1.2 的 matches=56 就是这么来的）。
    """
    keys = sorted(f"{Path(p['a']).name}\t{Path(p['b']).name}" for p in pairs)
    return hashlib.sha256("\n".join(keys).encode("utf-8")).hexdigest()[:16]


def file_fingerprint(p: Path) -> str:
    """外部脚本的内容指纹：换了版本就不许复用旧 state（只认 pairs 不够）。"""
    try:
        return hashlib.sha256(p.read_bytes()).hexdigest()[:16]
    except Exception:
        return "unreadable"


def kp_guard(pair, kp, limit):
    counts = [kp.get(Path(pair[k]).name) for k in ("a", "b")]
    if None in counts:
        return "NO_INPUT"
    if min(counts) < 50:
        return "LOW_KP"
    if max(counts) >= limit:
        return "KP-SATURATED"
    return "OK"


def cmd_orb_batch(args) -> int:
    """分块调外部 image_dup_orb.py，状态文件支持断点续跑。

    仍是「调度」：ORB 特征由外部脚本算，本脚本只负责分块、调用、解析、对齐。
    v1.2 起补三件事，否则「没跑成」会被记成「没命中」：
      · 非 ASCII 路径自动暂存到 %TEMP%（cv2.imread 对中文路径返回 None 且 exit 0）；
      · 分块后对跨块的目标对补跑，coverage.missing 必须为 0；
      · load_failed > 0 或 missing > 0 → 非 0 退出，不许当阴性。
    """
    pairs = load_pairs(args.pairs)
    if pairs is None:
        return 2
    tool = Path(args.tool)
    if not tool.is_file():
        brief(f"外部脚本不存在：{tool.as_posix()}（先跑 fetch_deps.py --yes）")
        return 2

    wanted = {frozenset((Path(p["a"]).name, Path(p["b"]).name)) for p in pairs}
    if any(len(key) != 2 for key in wanted) or args.chunk_size < 2:
        brief("图对两侧必须不同，chunk-size 至少为 2")
        return 2
    fp = pairs_fingerprint(pairs)
    tf = file_fingerprint(tool)
    root, tmp_root = stage_ascii_root(Path(args.panels))
    try:
        imgs = sorted({q for q in root.rglob("*") if q.is_file()
                       and q.suffix.lower() in (".png", ".jpg", ".jpeg", ".tif", ".tiff")})
        name_to_path = {q.name: q for q in imgs}
        targets = sorted({q for q in imgs if any(q.name in pair for pair in wanted)})
        if not targets:
            brief("目标图对里的文件在 --panels 下都找不到")
            return 2

        if len({p.name for p in targets}) != len(targets):
            brief("目标面板文件重名，无法按 basename 唯一匹配")
            return 2
        config = [args.strong, args.weak, args.ratio, args.max_features,
                  args.one_way, args.chunk_size,
                  [(f.name, file_fingerprint(f)) for f in targets]]
        cache_key = hashlib.sha256(json.dumps(config).encode()).hexdigest()
        kp = {}
        chunks = [targets[i:i + args.chunk_size]
                  for i in range(0, len(targets), args.chunk_size)]
        state_path = Path(args.state) if args.state else None
        done: dict[str, str] = {}
        collected: list[dict] = []
        compared: set[frozenset] = set()
        load_failed = 0

        def mark_compared(files: list[Path]) -> int:
            """ORB 只打印 >= weak 的配对；低于阈值的对不出现在 stdout，但确实比较过。

            所以「比较过」必须由调用入参记录，不能从输出反推——否则 89 对真阴性会被
            误报成「未比较」（2026-12-09 实测踩到）。
            返回本次新增的 wanted 对数：日志要能按「块内覆盖 + 补漏 = requested」对账
            （2026-12-10 实测：旧版只打输出对数，8+56≠77，运维无法自查）。
            """
            names = [f.name for f in files]
            before = len(compared)
            for i in range(len(names)):
                for j in range(i + 1, len(names)):
                    k = frozenset((names[i], names[j]))
                    if k in wanted:
                        compared.add(k)
            return len(compared) - before

        if state_path and state_path.is_file() and args.resume:
            try:
                st = json.loads(state_path.read_text(encoding="utf-8"))
                old_pf, old_tf = st.get("pairs_fingerprint"), st.get("tool_fingerprint")
                if old_pf == fp and old_tf == tf and st.get("cache_key") == cache_key:
                    kp.update(st["kp"])
                    done = st.get("done_chunks", {})
                    collected = st.get("pairs", [])
                    compared = {frozenset(x) for x in st.get("compared", [])}
                    brief(f"断点续跑：指纹匹配（pairs {fp} / tool {tf}），"
                          f"已完成 {len(done)}/{len(chunks)} 块，"
                          f"缓存 {len(collected)} 对 / 已比较 {len(compared)} 对")
                else:
                    brief(f"state 指纹不匹配（旧 pairs {old_pf or '无'} / 新 {fp}；"
                          f"旧 tool {old_tf or '无'} / 新 {tf}）→ 丢弃缓存，从头跑")
            except Exception as e:
                brief(f"state 读不了，从头跑：{e}")

        def save_state() -> None:
            if not state_path:
                return
            state_path.parent.mkdir(parents=True, exist_ok=True)
            state_path.write_text(json.dumps(
                {"pairs_fingerprint": fp, "tool_fingerprint": tf, "cache_key": cache_key, "kp": kp,
                 "n_requested": len(wanted), "done_chunks": done, "pairs": collected,
                 "compared": [sorted(x) for x in compared]},
                ensure_ascii=False, indent=2), encoding="utf-8")

        for idx, chunk in enumerate(chunks):
            key = str(idx)
            if len(chunk) < 2:
                continue
            if key in done and all(f.name in kp for f in chunk):
                mark_compared(chunk)
                continue
            try:
                parsed = _orb_call(chunk, tool, args)
            except RuntimeError as e:
                brief(f"块 {idx + 1}/{len(chunks)} {e}；已完成块已写入 state，加 --resume 续跑")
                return 2
            kp.update(parsed["kp"])
            added = mark_compared(chunk)
            collected.extend(parsed["pairs"])
            load_failed += parsed["n_load_failed"]
            done[key] = f"{len(chunk)} imgs / {parsed['n_pairs']} pairs"
            brief(f"块 {idx + 1}/{len(chunks)}：{len(chunk)} 图，覆盖 {added} 对"
                  f"（有输出 {parsed['n_pairs']}），加载失败 {parsed['n_load_failed']}")
            save_state()

        def pair_key(p: dict) -> frozenset:
            """脚本 stdout 里的路径可能是绝对路径，wanted 里是 basename：必须归一化再比。"""
            return frozenset((Path(p["a"]).name, Path(p["b"]).name))

        missing = sorted(wanted - compared, key=lambda s: sorted(s))
        if missing:
            brief(f"补漏：{len(missing)} 对跨块未比较，按图分组补跑")
            for i in range(0, len(missing), args.chunk_size):
                group = missing[i:i + args.chunk_size]
                names = {n for pair in group for n in pair}
                files = [name_to_path[n] for n in names if n in name_to_path]
                if len(files) < 2:
                    continue
                try:
                    parsed = _orb_call(files, tool, args)
                except RuntimeError as e:
                    brief(f"补漏组 {i // args.chunk_size + 1} {e}")
                    continue
                kp.update(parsed["kp"])
                added = mark_compared(files)
                collected.extend(parsed["pairs"])
                load_failed += parsed["n_load_failed"]
                brief(f"补漏组：{len(files)} 图，覆盖 {added} 对（有输出 {parsed['n_pairs']}）")
            # 补漏结果也要落盘：只存块内的话，resume 会把这几十对重跑一遍（实测 14.9 s）
            save_state()

        def dedupe(pairs: list[dict]) -> list[dict]:
            """分块与补漏会重复返回同一对：按 pair_key 去重，保留 matches 最大的一条。"""
            best: dict[frozenset, dict] = {}
            for p in pairs:
                k = pair_key(p)
                if k not in best or p["matches"] > best[k]["matches"]:
                    best[k] = p
            return list(best.values())

        unique = dedupe(collected)
        unresolved = sorted(wanted - compared, key=lambda s: sorted(s))
        hit = [p for p in unique if pair_key(p) in wanted]
        flagged = [p for p in hit if p["flag"] and "weak" not in p["flag"].lower()]
        for row in hit:
            row["kp_a"], row["kp_b"] = (kp.get(Path(row[t]).name) for t in ("a","b"))
            row["guard_status"] = kp_guard(row, kp, args.max_features)
        eligible = [p for p in flagged if p["guard_status"] == "OK"]
        guards = {}
        for key in wanted & compared:
            a, b = sorted(key)
            status = kp_guard({"a": a, "b": b}, kp, args.max_features)
            guards[status] = guards.get(status, 0) + 1
        cov = {"requested": len(wanted), "kp_status": guards,
               "usable": guards.get("OK", 0),
               "input_covered": len(wanted & compared),
               "output_pairs": len(hit),
               "below_threshold": len(wanted & compared) - len(hit),
               "missing": len(unresolved),
               "missing_pairs": [sorted(x) for x in unresolved[:20]]}
        from review import coverage_status
        cov.update(eligible=len(eligible), coverage_status=coverage_status(cov))
        out_json({"n_chunks": len(chunks), "n_targets": len(targets),
                  "n_pairs_returned": len(unique),
                  "n_pairs_returned_raw": len(collected),
                  "n_duplicates": len(collected) - len(unique),
                  "kp": kp, "eligible_flagged": eligible, "n_eligible_flagged": len(eligible),
                  "max_features": args.max_features, "strong": args.strong,
                  "n_pairs_requested": len(wanted),
                  "n_pairs_compared": cov["input_covered"],
                  "coverage": cov,
                  "bidirectional": not getattr(args, "one_way", False),
                  "orb_passes": 1 if getattr(args, "one_way", False) else 2,
                  "n_load_failed": load_failed,
                  "flagged": flagged, "n_flagged": len(flagged),
                  "pairs": hit, "done_chunks": done,
                  "status": "PARTIAL" if (unresolved or load_failed) else "OK"}, args.out)
        brief(f"orb-batch：目标 {len(wanted)} 对，输入覆盖 {cov['input_covered']} 对"
              f"（有输出 {cov['output_pairs']} / 低于阈值 {cov['below_threshold']}），"
              f"未比较 {len(unresolved)} 对，加载失败 {load_failed} 张，"
              f"输出 {len(unique)} 对（去重 {len(collected) - len(unique)}），flag {len(flagged)} 对"
              + ("，双向" if not getattr(args, "one_way", False) else "，单向（matches 只能当“不少于”）"))
        if load_failed:
            brief("✗ 有图加载失败：结果不完整，不得当作“无命中”")
            return 2
        brief(f"特征点合格 {cov['usable']}/{len(wanted)} 对，强匹配中可复核 {len(eligible)}/{len(flagged)} 对")
        if unresolved:
            brief(f"✗ {len(unresolved)} 对始终未比较（图缺失或补漏失败）：不得当作“无命中”")
            return 3
        return 1 if flagged else 0
    finally:
        if tmp_root is not None:
            shutil.rmtree(tmp_root, ignore_errors=True)


# --------------------------------------------------------------- CLI
def main() -> int:
    ap = argparse.ArgumentParser(description="paper-forensics 调度/解析层（只解析，不做取证算法）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("parse-orb", help="解析 image_dup_orb.py 的 stdout")
    p.add_argument("--stdout", required=True)
    p.add_argument("--out")
    p.set_defaults(func=cmd_parse_orb)

    p = sub.add_parser("parse-dhash", help="解析 image_dup.py 的 stdout")
    p.add_argument("--stdout", required=True)
    p.add_argument("--out")
    p.add_argument("--near-out", help="另存距离不超过 60 的图对供 G1.c 使用")
    p.set_defaults(func=cmd_parse_dhash)

    p = sub.add_parser("filter-adjacent", help="G1.c 同源相邻切片前置过滤")
    p.add_argument("--pairs", required=True, help="awk 三列 `a b d` 或 JSON pairs")
    p.add_argument("--out")
    p.add_argument("--gutter", type=int, default=DEFAULT_GUTTER)
    p.add_argument("--gap-tol", type=int, default=DEFAULT_GAP_TOL)
    p.add_argument("--aspect-max", type=int, default=DEFAULT_ASPECT_MAX)
    p.add_argument("--small-max", type=int, default=DEFAULT_SMALL_MAX,
                   help="同父图内长边 <= 此值判小图元重复（默认 200 px）")
    p.add_argument("--slice-tolerance", type=int, default=DEFAULT_SLICE_TOL,
                   help="切片伪影容差：同图小图元/相邻切片且 dHash 低于此值 → 标 noise，"
                        "不进候选清单（默认 16，与 dHash 强候选阈值一致）")
    p.add_argument("--max-unparsed-ratio", type=float, default=0.5,
                   help="坐标解析失败占比超过此值 → G1.c 视为未生效，退出码 2")
    p.add_argument("--gray-out", help="另存过滤后 16–60 灰区对")
    p.set_defaults(func=cmd_filter_adjacent)

    p = sub.add_parser("guard-kp", help="G1.d kp 饱和守卫")
    p.add_argument("--stdout", required=True)
    p.add_argument("--out")
    p.add_argument("--max-features", type=int, default=DEFAULT_MAX_FEATURES)
    p.set_defaults(func=cmd_guard_kp)

    p = sub.add_parser("guard-domain", help="G1.d channel_check 适用域守卫")
    p.add_argument("--panels", required=True)
    p.add_argument("--out")
    p.add_argument("--min-spread", type=float, default=25.0,
                   help="三通道均值差 >= 此值才可能是荧光图（v1.2 由 15 提到 25）")
    p.add_argument("--weak-ratio", type=float, default=0.6,
                   help="spread 落在 ratio*min_spread ~ min_spread 之间标 WEAK（仍不可用）")
    p.add_argument("--min-side", type=int, default=80,
                   help="短边 < 此值判条带/切片，直接 OUT-OF-DOMAIN")
    p.add_argument("--max-aspect", type=float, default=4.0,
                   help="长宽比 > 此值判条带/切片，直接 OUT-OF-DOMAIN")
    p.add_argument("--min-dark-ratio", type=float, default=0.20,
                   help="暗像素(灰度<60)占比 < 此值判背景偏亮（平板/示意图/照片），直接 OUT-OF-DOMAIN")
    p.set_defaults(func=cmd_guard_domain)

    p = sub.add_parser("orb-batch", help="ORB 灰区分块调度 + 断点续跑")
    p.add_argument("--pairs", required=True, help="filter-adjacent 输出的 keep[] JSON")
    p.add_argument("--tool", required=True, help="外部 image_dup_orb.py 绝对路径")
    p.add_argument("--panels", required=True)
    p.add_argument("--out")
    p.add_argument("--state")
    p.add_argument("--resume", action="store_true")
    p.add_argument("--one-way", action="store_true",
                   help="只跑正序（省一半时间；matches 会因参数顺序偏低，只能当“不少于这个数”）")
    p.add_argument("--chunk-size", type=int, default=12)
    p.add_argument("--strong", type=int, default=30)
    p.add_argument("--weak", type=int, default=12)
    p.add_argument("--max-features", type=int, default=DEFAULT_MAX_FEATURES)
    p.add_argument("--ratio", type=float, default=0.75)
    p.add_argument("--timeout", type=int, default=110)
    p.set_defaults(func=cmd_orb_batch)

    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
