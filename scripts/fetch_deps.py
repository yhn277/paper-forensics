#!/usr/bin/env python3
"""fetch_deps.py — 自动拉取 paper-forensics 依赖的五个 skill。

为什么需要它
------------
本 skill 只做调度，取证脚本在别人家的 skill 里。别人 clone 下来时，
那五个 skill 一个都没有，check_env 会报 5/5 root 缺失、17/17 路径缺失。
本脚本把「找依赖」这件事变成一条命令。

用法
----
  python scripts/fetch_deps.py                     # dry-run：只打印计划
  python scripts/fetch_deps.py --yes               # 真正 clone
  python scripts/fetch_deps.py --root D:/skills    # 指定根目录（写入 $PF_SKILLS_ROOT 更方便）
  python scripts/fetch_deps.py --yes --force       # 已存在也重拉

默认根目录：环境变量 PF_SKILLS_ROOT → 否则 <skill_root>/_deps
（与 references/paths.yaml 的 search_roots 对齐，check_env 会自动找到）

安全护栏
--------
- 默认 dry-run，不带 --yes 不 clone（与 install_deps.py 一致）。
- 只 clone 到指定根目录，不碰系统目录、不改 PATH、不需要管理员。
- 用 --depth 1 + sparse-checkout，避免把整个 monorepo 拖下来。
- 装完逐个验证关键文件存在，再报告，不认 git 的退出码。
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parent.parent

# repo / 目标子目录 / sparse 路径（None=全量浅克隆）/ 验证文件（相对目标子目录）
# must_files：关键文件清单。只看 1 个 verify 会把「partial clone 没拉全」误判成已存在
# （2026-12-09 实测：forensics_tools/ 空目录、verify 文件缺失，但上层目录在）。
DEPS = [
    {
        "key": "IA", "name": "integrity-auditor",
        "repo": "https://github.com/ai4s-research/ai4s-skills.git",
        "subdir": "ai4s-skills", "sparse": ["skills/integrity-auditor"],
        "verify": "skills/integrity-auditor/forensics_tools/image_dup_orb.py",
        "must_files": [
            "skills/integrity-auditor/forensics_tools/image_dup.py",
            "skills/integrity-auditor/forensics_tools/image_dup_orb.py",
            "skills/integrity-auditor/forensics_tools/panel_split.py",
            "skills/integrity-auditor/forensics_tools/channel_check.py",
            "skills/integrity-auditor/forensics_tools/decimal_match.py",
            "skills/integrity-auditor/forensics_tools/magnitude_consistency.py",
            "skills/integrity-auditor/forensics_tools/xlsx_aggregate_consistency.py",
        ],
        "why": "图片/数字取证执行器（7 个 forensics_tools 脚本）",
    },
    {
        "key": "RIA", "name": "research-integrity-auditor",
        "repo": "https://github.com/cylqwe7855-alt/research-integrity-auditor.git",
        "subdir": "research-integrity-auditor", "sparse": None,
        "verify": "scripts/numeric_forensics.py",
        "why": "数字取证备用（云端，未发表稿禁用）",
    },
    {
        "key": "GENG", "name": "geng-academic-fraud-detector",
        "repo": "https://github.com/wooly99/geng-academic-fraud-detector.git",
        "subdir": "geng-academic-fraud-detector", "sparse": None,
        "verify": "SKILL.md",
        "why": "前置筛查（L1，只圈候选）",
    },
    {
        "key": "FC", "name": "fact-checker-skill",
        "repo": "https://github.com/Lego1997/fact-checker-skill.git",
        "subdir": "fact-checker-skill", "sparse": None,
        "verify": "SKILL.md",
        "why": "引用存在性判定（需联网）",
    },
    {
        "key": "SA", "name": "submission-audit",
        "repo": "https://github.com/Boom5426/Nature-Paper-Skills.git",
        "subdir": "Nature-Paper-Skills", "sparse": ["skills/core/submission-audit"],
        "verify": "skills/core/submission-audit/scripts/check_figure_refs.py",
        "must_files": [
            "skills/core/submission-audit/SKILL.md",
            "skills/core/submission-audit/scripts/check_figure_refs.py",
        ],
        "why": "图号引用归集（L2，不判存在性）",
    },
]


def run(cmd: list[str], timeout: int = 300) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace")
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except FileNotFoundError:
        return 127, "git 未安装"
    except subprocess.TimeoutExpired:
        return 124, f"timeout after {timeout}s"
    except Exception as exc:  # noqa: BLE001
        return 1, f"{type(exc).__name__}: {exc}"


def pick_root(arg: str | None) -> Path:
    if arg:
        return Path(arg).expanduser().resolve()
    env = os.environ.get("PF_SKILLS_ROOT")
    if env:
        return Path(env).expanduser().resolve()
    return (SKILL_ROOT / "_deps").resolve()


def state(dep: dict, root: Path) -> tuple[Path, bool]:
    """目录在 + verify 与 must_files 全部存在且非空，才算已就位。"""
    target = root / dep["subdir"]
    files = [dep["verify"]] + list(dep.get("must_files") or [])
    ok = all((target / f).is_file() and (target / f).stat().st_size > 0 for f in files)
    return target, ok


def missing_files(dep: dict, root: Path) -> list[str]:
    target = root / dep["subdir"]
    files = [dep["verify"]] + list(dep.get("must_files") or [])
    return [f for f in files
            if not ((target / f).is_file() and (target / f).stat().st_size > 0)]


def print_plan(root: Path) -> None:
    print("=" * 96)
    print("DRY-RUN · 依赖拉取计划（尚未执行任何 clone）")
    print("=" * 96)
    print(f"目标根目录：{root}")
    print(f"环境变量  ：PF_SKILLS_ROOT={os.environ.get('PF_SKILLS_ROOT') or '(未设置)'}")
    print()
    print(f"{'key':<6}{'skill':<32}{'状态':<12}仓库")
    print("-" * 96)
    for d in DEPS:
        target, ok = state(d, root)
        status = "已存在" if ok else ("部分缺失" if target.exists() else "待拉取")
        print(f"{d['key']:<6}{d['name']:<32}{status:<12}{d['repo']}")
        if not ok and target.exists():
            miss = missing_files(d, root)
            print(f"{'':<6}└ 缺 {len(miss)} 个关键文件（首个：{miss[0] if miss else '?'}）")
        if d["sparse"]:
            print(f"{'':<6}└ sparse: {', '.join(d['sparse'])}（避免整仓下载）")
    print("-" * 96)
    print("将执行的命令（示例）：")
    print(f'  git clone --depth 1 --filter=blob:none --sparse {DEPS[0]["repo"]} {root / DEPS[0]["subdir"]}')
    print(f'  git -C {root / DEPS[0]["subdir"]} sparse-checkout set {" ".join(DEPS[0]["sparse"])}')
    print()
    print("未执行任何 clone。确认后加 --yes。")
    print("拉完会提示写 paths.local.yaml（也可以设 PF_SKILLS_ROOT 后直接跑 check_env）。")


def clone_one(dep: dict, root: Path, force: bool) -> tuple[bool, str]:
    target, ok = state(dep, root)
    if ok and not force:
        return True, "已存在，跳过"
    if target.exists() and force:
        shutil.rmtree(target, ignore_errors=True)
    if target.exists() and not ok:
        # 目录在但验证文件不在：当作坏副本，换一个名字保留现场
        backup = target.with_name(target.name + f".broken.{int(time.time())}")
        try:
            target.rename(backup)
        except Exception:
            shutil.rmtree(target, ignore_errors=True)

    if dep["sparse"]:
        cmd = ["git", "clone", "--depth", "1", "--filter=blob:none", "--sparse",
               dep["repo"], str(target)]
    else:
        cmd = ["git", "clone", "--depth", "1", dep["repo"], str(target)]

    last = ""
    for attempt in (1, 2):          # 代理不稳，重试一次
        rc, out = run(cmd, timeout=600)
        last = out.strip().splitlines()[-1] if out.strip() else ""
        if rc == 0:
            break
        if attempt == 1:
            print(f"    第 1 次失败（{last}），5 秒后重试…")
            time.sleep(5)
    else:
        return False, f"clone 失败：{last}"

    if dep["sparse"]:
        rc2, out2 = run(["git", "-C", str(target), "sparse-checkout", "set", *dep["sparse"]])
        if rc2 != 0:
            return False, f"sparse-checkout 失败：{out2.strip().splitlines()[-1] if out2.strip() else ''}"

    _, ok = state(dep, root)
    if ok:
        return True, "已拉取"
    miss = missing_files(dep, root)
    return False, (f"clone 成功但 {len(miss)} 个关键文件缺失/为空（首个：{miss[0] if miss else '?'}）；"
                   f"可能是 partial clone（--filter=blob:none）没拉全，"
                   f"试 --force 重拉，或 git -C {target} checkout -- .")


def main() -> int:
    ap = argparse.ArgumentParser(description="拉取 paper-forensics 的五个依赖 skill")
    ap.add_argument("--yes", action="store_true", help="真正执行 clone（不带就是 dry-run）")
    ap.add_argument("--root", help="依赖根目录（默认 $PF_SKILLS_ROOT 或 <skill_root>/_deps）")
    ap.add_argument("--force", action="store_true", help="已存在也重拉")
    ap.add_argument("--only", help="只拉这些 key，逗号分隔（IA,RIA,GENG,FC,SA）")
    args = ap.parse_args()

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    if shutil.which("git") is None:
        print("git 未安装，无法自动拉取。请先装 git，或手动 clone 五个仓库到同一目录。")
        return 2

    root = pick_root(args.root)
    print_plan(root)
    if not args.yes:
        return 0

    root.mkdir(parents=True, exist_ok=True)
    print("\n" + "=" * 96)
    print(f"开始拉取到 {root}")
    print("=" * 96)

    only = [x.strip().upper() for x in args.only.split(",")] if args.only else None
    failed = []
    for d in DEPS:
        if only and d["key"] not in only:
            continue
        print(f"→ {d['name']}")
        ok, msg = clone_one(d, root, args.force)
        print(f"    {'OK' if ok else 'FAIL'}  {msg}")
        if not ok:
            failed.append((d["name"], msg))

    print("\n" + "-" * 96)
    total = len([d for d in DEPS if not only or d["key"] in only])
    ok_n = total - len(failed)
    print(f"结果：{ok_n}/{total} 个依赖就位")
    for name, msg in failed:
        print(f"  ✗ {name}: {msg}")

    if not failed:
        print("\n下一步（二选一）：")
        print(f'  A. 设环境变量：set PF_SKILLS_ROOT={root}   # PowerShell: $env:PF_SKILLS_ROOT="{root}"')
        print(f'  B. 写本地覆盖：python scripts/setup_paths.py --root "{root}" --write')
        print("然后跑：python scripts/check_env.py")
    return 0 if not failed else 2


if __name__ == "__main__":
    sys.exit(main())
