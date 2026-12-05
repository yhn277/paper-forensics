#!/usr/bin/env python3
"""setup_paths.py — 把依赖位置固化成 references/paths.local.yaml。

什么时候用
----------
- 依赖不在 search_roots 覆盖的目录里（比如放在 D:/lab/skills），每次靠环境变量麻烦；
- 想看一眼"当前到底解析到哪几个目录"。

用法
----
  python scripts/setup_paths.py --auto                 # 只探测并打印（不写文件）
  python scripts/setup_paths.py --root D:/lab/skills   # 按指定根目录探测
  python scripts/setup_paths.py --root D:/lab/skills --write
  python scripts/setup_paths.py --remove               # 删除本地覆盖，回到自动探测

写出的文件只含 roots（绝对路径），check_env.py 会优先读它；
删掉它即回到 env / search_roots 的自动解析，不破坏 paths.yaml。
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import check_env as ce  # noqa: E402  （同目录，复用解析器）

PATHS_YAML = ce.PATHS_YAML
OVERRIDE = ce.SKILL_ROOT / "references" / "paths.local.yaml"


def probe(root: Path | None) -> tuple[dict[str, Path], list[str]]:
    y = ce.load_paths_min(PATHS_YAML) if PATHS_YAML.exists() else {}
    layout = y.get("layout") or {}
    found: dict[str, Path] = {}
    missing: list[str] = []
    if root is not None:
        for k, rel in layout.items():
            p = root / rel
            (found.__setitem__(k, p) if p.is_dir() else missing.append(k))
    else:
        res = ce.resolve_paths()
        found = dict(res["roots"])
        missing = [k for k in layout if k not in found]
    return found, missing


def main() -> int:
    ap = argparse.ArgumentParser(description="生成/删除 references/paths.local.yaml")
    ap.add_argument("--root", help="依赖所在的 skills 根目录")
    ap.add_argument("--auto", action="store_true", help="用 paths.yaml 的 search_roots 自动探测")
    ap.add_argument("--write", action="store_true", help="写入 paths.local.yaml")
    ap.add_argument("--remove", action="store_true", help="删除 paths.local.yaml")
    args = ap.parse_args()

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    if args.remove:
        if OVERRIDE.exists():
            OVERRIDE.unlink()
            print(f"已删除：{OVERRIDE}")
        else:
            print("paths.local.yaml 不存在，无需删除。")
        return 0

    if not args.root and not args.auto:
        ap.error("需要 --root <dir> 或 --auto")

    root = Path(args.root).expanduser().resolve() if args.root else None
    found, missing = probe(root)

    print("=" * 80)
    print(f"探测根目录：{root if root else '（由 paths.yaml 的 search_roots 自动探测）'}")
    print("=" * 80)
    for k, p in sorted(found.items()):
        print(f"  {k:<6} OK    {p.as_posix()}")
    for k in missing:
        print(f"  {k:<6} 缺失   （跑 python scripts/fetch_deps.py --yes）")
    print("-" * 80)
    print(f"结果：{len(found)} 就位 / {len(missing)} 缺失")

    if missing:
        print("\n有依赖缺失，先补齐再 --write（否则会把不完整的路径写死）。")
        return 2

    if not args.write:
        print("\n未写文件。确认后加 --write。")
        return 0

    lines = [
        "# 由 scripts/setup_paths.py 生成，check_env.py 优先读本文件。",
        f"# 生成时间：{datetime.now().astimezone().isoformat(timespec='seconds')}",
        "# 删除本文件即回到 env / search_roots 自动探测（--remove）。",
        "version: 0.2",
        "roots:",
    ] + [f'  {k}: "{p.as_posix()}"' for k, p in sorted(found.items())]
    OVERRIDE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n已写入：{OVERRIDE}")
    print("现在可以跑：python scripts/check_env.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
