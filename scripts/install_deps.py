#!/usr/bin/env python3
"""install_deps.py — 缺什么装什么，但**默认什么都不装**。

为什么要有这个文件
------------------
check_env.py 说"缺 cv2"，下一步不该是"直接 pip install"。用户机器上的安装动作
必须满足三条：可预览、可拒绝、可复现。所以本脚本默认 dry-run，只打印计划。

七条护栏（对应任务书 6.2，逐条可查）
------------------------------------
1. 先 dry-run：列包名、版本、源、体积、目标解释器；没有 --yes 就停在这里。
2. 只在解释器层面装：系统级（管理员/重启/替换二进制）一律不自动做，只给命令。
3. 源要能切换：pypi.org → 机器默认源 → 手动命令，逐级兜底。
4. 只用 `python -m pip`，永不用裸 `pip`（本机裸 pip 指向 conda，见陷阱 1）。
5. 装完必须 import 复验，不认 pip 退出码。
6. 写 install.log（JSONL）：时间、命令原文、源、结果、耗时。
7. 失败明确降级：打印"哪些 slot 变 UNAVAILABLE"，不静默继续。

本机陷阱（与 check_env.py 同一份事实）
--------------------------------------
陷阱 1 · 双 Python：`pip` = E:/miniconda3/Scripts/pip，`python` = WorkBuddy 自带 3.13。
          裸 pip 装完 import 不到。→ 全部走 `python -m pip`。
陷阱 2 · pypi 清华源在这台机器上报 "no matching distribution"。→ 首选 pypi.org。
陷阱 3 · GitHub release 被代理阻断（502）。→ poppler 走 conda-forge，不下载 release。

退出码
------
0  dry-run 完成（未安装）或安装后复验全绿
2  安装失败 / 复验失败 / 需要人工处理
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL_ROOT = HERE.parent
LOG_PATH = SKILL_ROOT / "install.log"

# pip 名 / import 名 / 用途 / 影响的 slot / wheel 典型体积（MB，估算）
PIP_DEPS = [
    ("opencv-python-headless", "cv2", "图片几何变换、局部复用、通道判定",
     ["image.duplicate", "image.geometric", "image.local_region"], 55),
    ("numpy", "numpy", "全部图片类脚本的矩阵运算；数字扫描的数值计算",
     ["image.*", "num.*"], 18),
    ("Pillow", "PIL", "dHash/aHash、面板切分、通道取像素",
     ["image.duplicate", "image.local_region", "image.channel_mislabel"], 3),
    ("openpyxl", "openpyxl", "读取 Source Data XLSX（尾数签名、量级、聚合）",
     ["num.decimal_signature", "num.unit_scale", "table.text_mismatch"], 1),
    ("scipy", "scipy", "p 值手工复算的辅助（可选，非阻塞）",
     ["num.grim_pvalue"], 45),
]

# 系统级依赖：永不自作主张安装
SYSTEM_DEPS = [
    {
        "name": "poppler (pdftotext / pdfimages / pdftoppm)",
        "why": "取料层：PDF 转文本、抽图、按页渲染",
        "auto": False,
        "reason": "会替换系统级二进制；且本机 GitHub release 被代理阻断",
        "cmd": "conda install -c conda-forge poppler",
    },
    {
        "name": "R + statcheck",
        "why": "num.grim_pvalue 的批量模式（单条可人工复算）",
        "auto": False,
        "reason": "需要 CRAN 联网与 R 环境；非阻塞",
        "cmd": 'Rscript -e \'install.packages("statcheck", repos="https://cloud.r-project.org")\'',
    },
]

SOURCES = [
    ("https://pypi.org/simple", "pypi.org（推荐：本机配置的清华源已证实损坏）"),
    (None, "机器默认源（pip config，可能是坏源，仅作兜底）"),
]


def probe() -> list[dict]:
    """当前缺什么。只信 import，不信 pip list。"""
    import importlib
    out = []
    for pip_name, mod, why, slots, mb in PIP_DEPS:
        try:
            m = importlib.import_module(mod)
            out.append({"pip": pip_name, "mod": mod, "why": why, "slots": slots,
                        "mb": mb, "installed": True, "version": getattr(m, "__version__", "?")})
        except Exception:
            out.append({"pip": pip_name, "mod": mod, "why": why, "slots": slots,
                        "mb": mb, "installed": False, "version": None})
    return out


def print_plan(missing: list[dict], only: list[str] | None) -> None:
    print("=" * 96)
    print("DRY-RUN · 安装计划（尚未执行任何安装）")
    print("=" * 96)
    print(f"目标解释器：{sys.executable}")
    print(f"版本      ：{sys.version.split()[0]}")
    print(f"日志将写入：{LOG_PATH.as_posix()}")
    print()

    if missing:
        print(f"{'包':<26}{'版本':<12}{'体积(估)':<10}装到哪 / 为什么")
        print("-" * 96)
        total = 0
        for d in missing:
            if only and d["mod"] not in only and d["pip"] not in only:
                continue
            total += d["mb"]
            print(f"{d['pip']:<26}{'latest':<12}{'~' + str(d['mb']) + ' MB':<10}"
                  f"{d['why']}")
        print("-" * 96)
        print(f"合计约 {total} MB（wheel 典型体积，非精确下载量）")
        print()
        print("将依次尝试的源：")
        for i, (url, note) in enumerate(SOURCES, 1):
            print(f"  {i}. {note}" + (f"  →  {url}" if url else ""))
        print()
        print("将执行的命令形如：")
        print(f'  "{sys.executable}" -m pip install --index-url https://pypi.org/simple <pkg>')
        print()
    else:
        print("Python 侧无缺失。")

    print("不自动安装、只给命令的项：")
    for s in SYSTEM_DEPS:
        print(f"  - {s['name']}")
        print(f"      为什么不自装：{s['reason']}")
        print(f"      手动命令    ：{s['cmd']}")
    print()
    print("禁止自动安装的情形（命中任一条 → 只给指引）：需要管理员/重启、"
          "需要 license/token、需要上传用户数据、会替换系统级二进制。")
    print()
    print("未执行任何安装。确认无误后加 --yes；quick / defense 模式不要自动装。")


def pip_install_one(dep: dict, log: list[dict]) -> bool:
    """装一个包：源逐个试，成功即停。返回是否成功（以 import 为准）。"""
    for url, note in SOURCES:
        cmd = [sys.executable, "-m", "pip", "install", "--no-input", dep["pip"]]
        if url:
            cmd += ["--index-url", url]
        t0 = time.time()
        print(f"  → {dep['pip']}  源={note}")
        print(f"    {' '.join(cmd)}")
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=900,
                               encoding="utf-8", errors="replace")
            rc, out = p.returncode, (p.stdout or "") + (p.stderr or "")
        except subprocess.TimeoutExpired:
            rc, out = 124, "timeout after 900s"
        dt = round(time.time() - t0, 1)

        ok = False
        if rc == 0:
            ok = verify_import(dep["mod"])
        entry = {
            "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
            "package": dep["pip"], "module": dep["mod"], "source": url or "default",
            "command": " ".join(cmd), "rc": rc, "seconds": dt,
            "import_ok": ok, "tail": out.strip().splitlines()[-3:] if out.strip() else [],
        }
        log.append(entry)
        print(f"    rc={rc}  {dt}s  import={'OK' if ok else 'FAIL'}")
        if ok:
            return True
        if rc != 0:
            print("    失败尾部：" + " | ".join(entry["tail"]))
    return False


def verify_import(mod: str) -> bool:
    """独立子进程复验，避免当前进程的 sys.modules 假阳性。"""
    p = subprocess.run([sys.executable, "-c", f"import {mod}"],
                       capture_output=True, text=True, timeout=120)
    return p.returncode == 0


def print_r_plan() -> None:
    """R + statcheck 的安装计划：只打印，不执行。

    为什么不自动装：R 装完约 300 MB，要写注册表 / 改 PATH，可能要管理员权限；
    换来的只是 num.grim_pvalue 一个 slot。skill 的定位是「只调度」，不替用户管系统运行时。
    """
    print("=" * 96)
    print("R + statcheck 安装计划（只打印，不执行）")
    print("=" * 96)
    print("为什么不自装：R 装完约 300 MB，要写注册表 / 改 PATH，可能要管理员权限；")
    print("              换来的只是 num.grim_pvalue 一个 slot，收益与风险不匹配。")
    print("              无头部署时，装 R 属于运维，不属于 skill。")
    print()
    print("步骤 1 · 装 R（按平台选一条）")
    print("  Windows : winget install RProject.R")
    print("            或从 https://cran.r-project.org/bin/windows/base/ 下载安装包")
    print("  macOS   : brew install r")
    print("  Linux   : sudo apt install r-base   （或 sudo dnf install R）")
    print()
    print("步骤 2 · 装 statcheck")
    print('  Rscript -e \'install.packages("statcheck", repos="https://cloud.r-project.org")\'')
    print()
    print("步骤 3 · 验证")
    print('  Rscript -e \'library(statcheck); packageVersion("statcheck")\'')
    print()
    print("装完后重跑 check_env.py：num.grim_pvalue 会从 OPTIONAL_MISSING 变为 OK。")
    print("不想装 R：该 slot 保持 OPTIONAL_MISSING，报告覆盖度会写明原因，不影响其余 13 个 slot。")
    print()


def main() -> int:
    ap = argparse.ArgumentParser(description="paper-forensics 依赖安装（默认 dry-run）")
    ap.add_argument("--yes", action="store_true", help="真正执行安装（不带就是 dry-run）")
    ap.add_argument("--only", help="只处理这些包，逗号分隔（pip 名或 import 名）")
    ap.add_argument("--with-r", action="store_true",
                    help="额外打印 R + statcheck 的安装计划（只打印，永不自动执行）")
    args = ap.parse_args()

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    deps = probe()
    missing = [d for d in deps if not d["installed"]]
    only = [s.strip() for s in args.only.split(",")] if args.only else None

    print_plan(missing, only)
    if args.with_r:
        print_r_plan()

    if not args.yes:
        return 0

    if not missing:
        print("\n无需安装。")
        return 0

    print("=" * 96)
    print("开始安装（--yes 已确认）")
    print("=" * 96)
    log: list[dict] = []
    failed: list[dict] = []
    for d in missing:
        if only and d["mod"] not in only and d["pip"] not in only:
            continue
        if not pip_install_one(d, log):
            failed.append(d)

    # 统一复验（任务书 6.2：python -c "import cv2,numpy,PIL,openpyxl" 必须全绿）
    core = "cv2,numpy,PIL,openpyxl"
    p = subprocess.run([sys.executable, "-c", f"import {core}"],
                       capture_output=True, text=True, timeout=120)
    core_ok = p.returncode == 0
    print(f"\n核心复验 import {core} → {'OK' if core_ok else 'FAIL'}")

    LOG_PATH.write_text(
        "\n".join(json.dumps(e, ensure_ascii=False) for e in log) + "\n",
        encoding="utf-8",
    )
    print(f"install.log 已追加 {len(log)} 条：{LOG_PATH.as_posix()}")

    if failed or not core_ok:
        print("\n降级声明（必须写进报告顶部横幅）：")
        for d in failed:
            print(f"  - {d['pip']} 未装上 → 以下 slot 标 UNAVAILABLE：" + "、".join(d["slots"]))
        return 2

    print("\n全部装好，复验通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
