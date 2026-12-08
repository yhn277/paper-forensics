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
import json
import re
import subprocess
import sys
from pathlib import Path

# G1.c 默认参数，与 routing.yaml:constants 对齐
DEFAULT_GUTTER = 6
DEFAULT_GAP_TOL = 2
DEFAULT_ASPECT_MAX = 8
DEFAULT_SMALL_MAX = 200      # 同一主图内长边 <= 200 px 的小图元（刻度/图例/小图标）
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
    return {"kp": kp, "pairs": pairs,
            "n_pairs": len(pairs), "flagged": flagged,
            "n_flagged": len(flagged),
            "kp_min": min(kp.values()) if kp else None,
            "kp_max": max(kp.values()) if kp else None}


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
    return 1 if parsed["n_flagged"] else 0


def cmd_parse_dhash(args) -> int:
    txt = read_text(args.stdout)
    if txt is None:
        return 2
    parsed = parse_dhash(txt)
    out_json(parsed, args.out)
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
        if isinstance(obj, list):
            return [{"a": x[0], "b": x[1], "dhash": x[2] if len(x) > 2 else None}
                    for x in obj if isinstance(x, (list, tuple)) and len(x) >= 2]
        return obj.get("pairs") or obj.get("keep") or []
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
            dropped.append({**p, "guard_status": "SAME-SOURCE-ADJACENT",
                            "reason": why, "a_meta": a, "b_meta": b})
        else:
            keep.append(p)
    result = {
        "guard": "G1.c",
        "params": {"min_gutter_px": args.gutter, "gap_tolerance": args.gap_tol,
                   "gap_threshold_px": tol,
                   "gap_formula": "2 * min_gutter_px + gap_tolerance",
                   "aspect_max": args.aspect_max, "small_max_px": args.small_max},
        "n_in": len(pairs), "n_keep": len(keep), "n_dropped": len(dropped),
        "n_unparsed": unknown,
        "keep": keep, "dropped": dropped,
        "note": "dropped[] 必须写 candidates[]（source=kp_guard），不进 G2 的 ORB 队列",
    }
    out_json(result, args.out)
    brief(f"G1.c：{len(pairs)} 对 → 保留 {len(keep)} / 拦下 {len(dropped)}"
          f"（坐标解析失败 {unknown} 对，按保留处理）")
    return 0 if not dropped else 3


# --------------------------------------------------------------- G1.d
def cmd_guard_kp(args) -> int:
    txt = read_text(args.stdout)
    if txt is None:
        return 2
    parsed = parse_orb(txt)
    saturated = {k: v for k, v in parsed["kp"].items() if v >= args.max_features}
    low = {k: v for k, v in parsed["kp"].items() if v < 50}
    result = {
        "guard": "G1.d/KP-SATURATED",
        "max_features": args.max_features,
        "kp": parsed["kp"], "n_images": len(parsed["kp"]),
        "saturated": saturated, "kp_below_50": low,
        "verdict": "NO-DISCRIMINATIVE-POWER" if saturated else "OK",
        "note": ("逐图 kp 达到 nfeatures 上限，ORB 特征被截断，matches 不再反映内容重合度；"
                 "该次 ORB 结果不得进 findings[]（实测 7 主图 21 对 9 对假阳性）"
                 if saturated else "未发现 kp 饱和"),
    }
    out_json(result, args.out)
    brief(f"G1.d：{len(parsed['kp'])} 张图，饱和 {len(saturated)}，kp<50 {len(low)}")
    return 3 if (saturated or low) else 0


def cmd_guard_domain(args) -> int:
    """适用域粗判：只读图，不做取证。三通道均值接近 → 非荧光面板。"""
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
    result, counts = {}, {"FLUORESCENCE": 0, "OUT-OF-DOMAIN": 0, "UNKNOWN": 0}
    for f in files:
        try:
            with Image.open(f) as im:
                rgb = im.convert("RGB")
                means = ImageStat.Stat(rgb).mean
            spread = max(means) - min(means)
            # 荧光显微图通常有明显通道优势；中性色/等通道图多为箱线图、示意图、WB、照片
            status = "FLUORESCENCE" if spread >= args.min_spread else "OUT-OF-DOMAIN"
            result[f.name] = {"status": status, "channel_spread": round(spread, 2),
                              "means": [round(x, 1) for x in means]}
        except Exception as e:
            result[f.name] = {"status": "UNKNOWN", "error": str(e)[:120]}
        counts[result[f.name]["status"]] += 1
    out_json({"guard": "G1.d/OUT-OF-DOMAIN", "min_channel_spread": args.min_spread,
              "counts": counts, "panels": result,
              "note": "OUT-OF-DOMAIN / UNKNOWN 的 channel_check 标签只进 candidates[]"}, args.out)
    brief(f"G1.d 适用域：荧光 {counts['FLUORESCENCE']} / 越域 {counts['OUT-OF-DOMAIN']}"
          f" / 未知 {counts['UNKNOWN']}（阈值 spread>= {args.min_spread}）")
    return 0


# --------------------------------------------------------------- 批量调度
def cmd_orb_batch(args) -> int:
    """分块调外部 image_dup_orb.py，状态文件支持断点续跑。

    仍是「调度」：ORB 特征由外部脚本算，本脚本只负责把 N 张图分成块、
    一次调用、解析 stdout、把结果对齐回要求的图对。
    """
    pairs = load_pairs(args.pairs)
    if pairs is None:
        return 2
    tool = Path(args.tool)
    if not tool.is_file():
        brief(f"外部脚本不存在：{tool.as_posix()}（先跑 fetch_deps.py --yes）")
        return 2
    wanted = {(Path(p["a"]).name, Path(p["b"]).name) for p in pairs}
    wanted |= {(b, a) for a, b in wanted}
    root = Path(args.panels)
    imgs = sorted({q for q in root.rglob("*") if q.is_file()
                   and q.suffix.lower() in (".png", ".jpg", ".jpeg", ".tif", ".tiff")})
    # 只保留出现在目标图对里的文件，避免把无关面板塞进同一批
    targets = sorted({q for q in imgs if any(q.name in pair for pair in wanted)})
    if not targets:
        brief("目标图对里的文件在 --panels 下都找不到")
        return 2

    chunks = [targets[i:i + args.chunk_size] for i in range(0, len(targets), args.chunk_size)]
    state_path = Path(args.state) if args.state else None
    done: dict[str, str] = {}
    if state_path and state_path.is_file() and args.resume:
        try:
            done = json.loads(state_path.read_text(encoding="utf-8")).get("done_chunks", {})
            brief(f"断点续跑：已完成 {len(done)}/{len(chunks)} 块")
        except Exception as e:
            brief(f"state 读不了，从头跑：{e}")

    collected: list[dict] = []
    for idx, chunk in enumerate(chunks):
        key = str(idx)
        if key in done:
            continue
        cmd = [sys.executable, tool.as_posix(), *[q.as_posix() for q in chunk],
               "--strong", str(args.strong), "--weak", str(args.weak),
               "--max-features", str(args.max_features), "--ratio", str(args.ratio)]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=args.timeout)
            txt = r.stdout or ""
            parsed = parse_orb(txt)
            collected.extend(parsed["pairs"])
            done[key] = f"{len(chunk)} imgs / {parsed['n_pairs']} pairs"
            brief(f"块 {idx + 1}/{len(chunks)}：{len(chunk)} 图，{parsed['n_pairs']} 对")
            if state_path:
                state_path.parent.mkdir(parents=True, exist_ok=True)
                state_path.write_text(json.dumps({"done_chunks": done}, ensure_ascii=False, indent=2),
                                      encoding="utf-8")
        except subprocess.TimeoutExpired:
            brief(f"块 {idx + 1} 超时 {args.timeout}s；已完成块写入 state，加 --resume 续跑")
            return 2
        except Exception as e:
            brief(f"块 {idx + 1} 调用失败：{e}")
            return 2

    hit = [p for p in collected if (p["a"], p["b"]) in wanted or (p["b"], p["a"]) in wanted]
    flagged = [p for p in hit if p["flag"] and "weak" not in p["flag"].lower()]
    out_json({"n_chunks": len(chunks), "n_targets": len(targets),
              "n_pairs_returned": len(collected), "n_pairs_wanted": len(hit),
              "flagged": flagged, "n_flagged": len(flagged),
              "pairs": hit, "done_chunks": done}, args.out)
    brief(f"orb-batch 完成：{len(hit)} 对命中目标，flag {len(flagged)} 对")
    return 1 if flagged else 0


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
    p.set_defaults(func=cmd_parse_dhash)

    p = sub.add_parser("filter-adjacent", help="G1.c 同源相邻切片前置过滤")
    p.add_argument("--pairs", required=True, help="awk 三列 `a b d` 或 JSON pairs")
    p.add_argument("--out")
    p.add_argument("--gutter", type=int, default=DEFAULT_GUTTER)
    p.add_argument("--gap-tol", type=int, default=DEFAULT_GAP_TOL)
    p.add_argument("--aspect-max", type=int, default=DEFAULT_ASPECT_MAX)
    p.add_argument("--small-max", type=int, default=DEFAULT_SMALL_MAX,
                   help="同父图内长边 <= 此值判小图元重复（默认 200 px）")
    p.set_defaults(func=cmd_filter_adjacent)

    p = sub.add_parser("guard-kp", help="G1.d kp 饱和守卫")
    p.add_argument("--stdout", required=True)
    p.add_argument("--out")
    p.add_argument("--max-features", type=int, default=DEFAULT_MAX_FEATURES)
    p.set_defaults(func=cmd_guard_kp)

    p = sub.add_parser("guard-domain", help="G1.d channel_check 适用域守卫")
    p.add_argument("--panels", required=True)
    p.add_argument("--out")
    p.add_argument("--min-spread", type=float, default=15.0,
                   help="三通道均值差 >= 此值才可能是荧光图；保守取值")
    p.set_defaults(func=cmd_guard_domain)

    p = sub.add_parser("orb-batch", help="ORB 灰区分块调度 + 断点续跑")
    p.add_argument("--pairs", required=True, help="filter-adjacent 输出的 keep[] JSON")
    p.add_argument("--tool", required=True, help="外部 image_dup_orb.py 绝对路径")
    p.add_argument("--panels", required=True)
    p.add_argument("--out")
    p.add_argument("--state")
    p.add_argument("--resume", action="store_true")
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
