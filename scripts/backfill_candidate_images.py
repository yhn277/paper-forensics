#!/usr/bin/env python3
"""backfill_candidate_images.py — 把 candidates[].location.panel 解析成 images[]。

为什么单独一步：渲染器**不许** `split(" × ")` —— 那是隐式约定，换个分隔符就崩。
本脚本用正则从 `location.panel`（必要时 `note`）里提取 `*.png` 文件名，再按 run_dir 找资产：

  1. `panels/<Fig>/<name>` 或 `figures/<name>`   —— 优先。必须是工具真正比对过的那份像素，
     否则「作者点开看到的图」≠「工具判定的图」，证据链就断了。
  2. `figures/<parent>.png` 按文件名里的 `_y<y1>-<y2>_x<x1>-<x2>` 裁 —— 资产缺失时（PIL，不引 cv2），
     裁出的图存 `recovered/`，并在 `images[].recovered` 标 true。
  3. 都失败 → `images` 留空、写 `images_note`，报告照常出。

用法：
  python scripts/backfill_candidate_images.py --ledger <run>/ledger.json            # dry-run
  python scripts/backfill_candidate_images.py --ledger <run>/ledger.json --write    # 写回 ledger
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

IMG_NAME_RE = re.compile(r"([A-Za-z0-9_.\-]+\.(?:png|jpg|jpeg|tif|tiff))", re.I)
# note 里有时只写 `Fig1_p3_panel_000`（不带 .png、也不带坐标），也要能认出来
BARE_PANEL_RE = re.compile(
    r"([A-Za-z0-9_.\-]+_panel_\d+)(?![\w.\-])", re.I)
PANEL_RE = re.compile(
    r"^(?P<parent>.+?)_panel_\d+_y(?P<y1>\d+)-(?P<y2>\d+)_x(?P<x1>\d+)-(?P<x2>\d+)\.(?:png|jpg|jpeg|tif|tiff)$",
    re.I,
)


def names_from(text: str) -> list[str]:
    """按出现顺序去重，保留原文件名；裸面板名补 .png。"""
    out: list[str] = []
    for m in IMG_NAME_RE.finditer(text or ""):
        if m.group(1) not in out:
            out.append(m.group(1))
    stems = {x.rsplit(".", 1)[0] for x in out}
    for m in BARE_PANEL_RE.finditer(text or ""):
        n = m.group(1)
        if n not in stems:
            out.append(n + ".png")
            stems.add(n)
    return out


def find_asset(name: str, run_dir: Path) -> Path | None:
    """精确名优先；只给了 `Fig1_p3_panel_000` 这种前缀时，按 `<stem>_*` 找真实文件。"""
    stem = Path(name).stem
    for sub in ("panels", "figures"):
        base = run_dir / sub
        if not base.is_dir():
            continue
        exact = sorted(base.rglob(name))
        if exact:
            return exact[0]
        pref = sorted(base.rglob(stem + "_*"))
        if pref:
            return pref[0]
    return None


def recrop(name: str, run_dir: Path) -> Path | None:
    """按文件名里的像素坐标，从 figures/<parent>.png 重裁。失败返回 None。"""
    m = PANEL_RE.match(name)
    if not m:
        return None
    fig = run_dir / "figures" / f"{m.group('parent')}.png"
    if not fig.is_file():
        return None
    try:
        from PIL import Image
    except ImportError:
        return None
    x1, x2 = int(m.group("x1")), int(m.group("x2"))
    y1, y2 = int(m.group("y1")), int(m.group("y2"))
    out = run_dir / "recovered" / name
    out.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(fig) as im:
        w, h = im.size
        box = (max(0, x1), max(0, y1), min(w, x2), min(h, y2))
        if box[2] <= box[0] or box[3] <= box[1]:
            return None
        im.crop(box).save(out)
    return out


def rel(p: Path, run_dir: Path) -> str:
    try:
        return p.relative_to(run_dir).as_posix()
    except ValueError:
        return p.as_posix()


def images_ok(imgs, run_dir: Path) -> bool:
    """已有 images 且每个 path 都能在 run_dir 里找到，才算可用。

    不覆盖的原因：`location.panel` 可能只写了单图，而执行者已经手工补了 A/B 两条；
    无条件重建会把成对信息吃掉，候选行退化成单图、并排对比就没了（2026-12-10 实测）。
    """
    if not imgs:
        return False
    for im in imgs:
        p = (im or {}).get("path") or ""
        if not p or not (run_dir / p).is_file():
            return False
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description="回填 candidates[].images[]（不改判定）")
    ap.add_argument("--ledger", required=True)
    ap.add_argument("--run-dir", help="资产根目录，默认 ledger 所在目录")
    ap.add_argument("--write", action="store_true", help="写回 ledger（默认 dry-run）")
    ap.add_argument("--force", action="store_true",
                    help="已有可用 images 也重建（默认保留，避免吃掉手工补的 A/B）")
    args = ap.parse_args()

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    lp = Path(args.ledger)
    if not lp.is_file():
        print(f"找不到 ledger：{lp.as_posix()}")
        return 2
    run_dir = Path(args.run_dir) if args.run_dir else lp.resolve().parent
    ledger = json.loads(lp.read_text(encoding="utf-8"))
    cs = ledger.get("candidates") or []

    got = recrop_n = missing = kept = 0
    for c in cs:
        if images_ok(c.get("images"), run_dir) and not args.force:
            kept += 1
            continue
        loc = c.get("location") if isinstance(c.get("location"), dict) else {}
        names = names_from(loc.get("panel") or "") or names_from(c.get("note") or "")
        imgs: list[dict] = []
        for name in names[:2]:
            p = find_asset(name, run_dir)
            rec = False
            if p is None:
                p = recrop(name, run_dir)
                rec = p is not None
                if rec:
                    recrop_n += 1
            if p is None:
                missing += 1
                continue
            item = {"path": rel(p, run_dir), "caption": name,
                    "side": "a" if not imgs else "b"}
            if rec:
                item["recovered"] = True
            imgs.append(item)
        if imgs:
            c["images"] = imgs
            c.pop("images_note", None)
            got += 1
        else:
            c.pop("images", None)
            c["images_note"] = ("资产缺失：" + ", ".join(names)) if names else "location.panel 无可用文件名"

    print(f"候选 {len(cs)} 条：新建 {got} / 保留已有 {kept} / 无图 {len(cs) - got - kept}")
    print(f"  直接命中 {got - recrop_n} 条 · 重裁补齐 {recrop_n} 条 · 文件缺失 {missing} 个")
    if kept and not args.force:
        print("  已有可用 images 的条目未动（要重建加 --force）")

    if args.write:
        lp.write_text(json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"已写回：{lp.as_posix()}")
    else:
        print("DRY-RUN：未写文件。确认后加 --write。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
