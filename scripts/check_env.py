#!/usr/bin/env python3
"""check_env.py — paper-forensics 启动时的六层环境自检。

设计约束
--------
1. 本脚本必须在**坏环境**里也能跑起来：只依赖标准库 + 可选 PyYAML。
   环境全崩时它要能说出"崩在哪一层"，而不是自己也 import 失败。
2. 每条检查输出五元组 {layer, name, expected, actual, status}，
   外加 blocking / fix_cmd / blocks_slots。
3. status ∈ {OK, MISSING, DEGRADED, OPTIONAL_MISSING}
   - MISSING         缺，且该层要求必须有
   - DEGRADED        在，但版本/形态不达期望，可降级使用
   - OPTIONAL_MISSING 可选项没装，不影响主流程
4. 退出码：0 = 无阻塞；2 = 存在 blocking 失败（不许进入取证流程）。
   `--json` 时退出码语义不变，只是输出形态变了。

本机三个真实陷阱（写进代码，不写进 README 就算没写）
----------------------------------------------------
陷阱 1 · 双 Python
    `python`  = ~/.workbuddy/binaries/python/versions/3.13.12/python.exe
                （目录名叫 3.13.12，实际跑 `python -V` 是 3.13.14——2026-12-05 实测。
                  看目录名判断版本会错，必须读 sys.version_info）
    `pip`     = E:/miniconda3/Scripts/pip  → 装到 conda，`python` 根本 import 不到。
    所以本文件所有安装建议一律 `python -m pip`，永不用裸 `pip`。
    下面的 check_pip_owner() 就是把这个陷阱变成一条可复现的检查。

陷阱 2 · pypi 清华源在这台机器上是坏的
    裸 `pip install` 走配置里的清华源会报 "no matching distribution"。
    安装命令必须带兜底 `--index-url https://pypi.org/simple`（见 install_deps.py）。

陷阱 3 · GitHub release 下载被代理阻断（release-assets 502）
    需要 poppler 时不要走 GitHub release，走 conda-forge：
        conda install -c conda-forge poppler
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parent.parent
PATHS_YAML = SKILL_ROOT / "references" / "paths.yaml"

OK = "OK"
MISSING = "MISSING"
DEGRADED = "DEGRADED"
OPTIONAL_MISSING = "OPTIONAL_MISSING"

RECORDS: list[dict] = []


def rec(layer, name, expected, actual, status, blocking, fix_cmd="", **extra):
    """登记一条检查结果。extra 里可放 blocks_slots 等附加信息。"""
    r = {
        "layer": layer,
        "name": name,
        "expected": expected,
        "actual": actual,
        "status": status,
        "blocking": bool(blocking),
        "fix_cmd": fix_cmd,
    }
    r.update(extra)
    RECORDS.append(r)
    return r


def run(cmd: list[str], timeout: int = 10) -> tuple[int, str]:
    """跑一个外部命令，永远不抛异常，只返回 (rc, 合并输出)。"""
    try:
        p = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout,
            encoding="utf-8", errors="replace",
        )
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except FileNotFoundError:
        return 127, "not found"
    except subprocess.TimeoutExpired:
        return 124, "timeout"
    except Exception as exc:  # noqa: BLE001 - 自检脚本不允许因异常中断
        return 1, f"{type(exc).__name__}: {exc}"


# ---------------------------------------------------------------- L1 解释器
def check_l1() -> None:
    ver = platform.python_version()
    exe = sys.executable
    major, minor = sys.version_info[:2]
    if (major, minor) == (3, 13):
        status, blocking = OK, False
    elif (major, minor) >= (3, 10):
        status, blocking = DEGRADED, False
    else:
        status, blocking = MISSING, True
    rec(
        "L1", "python 解释器", "3.13.x", f"{ver} @ {exe}", status, blocking,
        "使用 WorkBuddy 自带解释器：~/.workbuddy/binaries/python/versions/3.13.12/python.exe",
        blocks_slots=["*"],
    )
    check_pip_owner()


def check_pip_owner() -> None:
    """陷阱 1：裸 pip 与 python -m pip 是否指向同一个 site-packages。"""
    rc_a, out_a = run([sys.executable, "-m", "pip", "--version"])
    rc_b, out_b = run(["pip", "--version"])
    a = out_a.strip().splitlines()[0] if rc_a == 0 and out_a.strip() else "unavailable"
    b = out_b.strip().splitlines()[0] if rc_b == 0 and out_b.strip() else "unavailable"
    # 从 "pip X from <path> (python 3.x)" 里抠路径
    def origin(s: str) -> str:
        m = re.search(r"from\s+(.+?)\s+\(python", s)
        return m.group(1).lower() if m else ""

    if rc_b != 0:
        rec("L1", "裸 pip 归属", "不应存在（或与解释器一致）", b, OK, False,
            "未安装裸 pip，无冲突", blocks_slots=[])
        return
    if origin(a) and origin(b) and origin(a) != origin(b):
        rec(
            "L1", "裸 pip 归属（双 Python 陷阱）",
            "裸 pip 与 python -m pip 同一 site-packages",
            f"python -m pip → {origin(a)} | pip → {origin(b)}",
            DEGRADED, False,
            '一律改用：python -m pip install --index-url https://pypi.org/simple <pkg>',
            blocks_slots=[],
            trap="裸 pip 装到 conda，python import 不到",
        )
    else:
        rec("L1", "裸 pip 归属", "同一 site-packages", "一致", OK, False, "", blocks_slots=[])


# ------------------------------------------------------- L2 系统二进制 poppler
POPPLER_BINS = ["pdftotext", "pdfimages", "pdftoppm"]


def check_l2() -> None:
    found, missing = {}, []
    for b in POPPLER_BINS:
        p = shutil.which(b)
        if p:
            found[b] = p
        else:
            missing.append(b)

    version = ""
    if "pdftotext" in found:
        _, out = run([found["pdftotext"], "-v"])
        m = re.search(r"pdftotext version (\d+\.\d+\.\d+)", out)
        version = m.group(1) if m else ""

    if missing:
        rec("L2", "poppler 三件套", "pdftotext/pdfimages/pdftoppm 均可执行",
            f"缺 {', '.join(missing)}", MISSING, True,
            "conda install -c conda-forge poppler  # 不要走 GitHub release，本机代理 502",
            blocks_slots=["取料层：全部 text/image slot"])
        return

    if not version:
        status = DEGRADED
        actual = "三个二进制在位；版本号解析失败"
    else:
        major = int(version.split(".")[0])
        status = OK if major >= 25 else DEGRADED
        actual = f"{version} @ {Path(found['pdftotext']).parent.as_posix()}"
    rec("L2", "poppler 三件套", ">= 25.0.0", actual, status, status == DEGRADED,
        "conda install -c conda-forge poppler",
        blocks_slots=["取料层：全部 text/image slot"])


# ------------------------------------------------------------ L3 Python 包
PKGS = [
    # (import 名, pip 名, 期望, 是否阻塞, 影响哪些 slot)
    ("cv2", "opencv-python-headless", "任意 4.x/5.x", True,
     ["image.duplicate", "image.geometric", "image.local_region"]),
    ("numpy", "numpy", ">= 1.26", True,
     ["image.*", "num.*"]),
    ("PIL", "Pillow", ">= 10", True,
     ["image.duplicate", "image.local_region", "image.channel_mislabel"]),
    ("bs4", "beautifulsoup4", ">= 4.12", True, ["num.duplicate"]),
    ("openpyxl", "openpyxl", ">= 3.1", True,
     ["num.decimal_signature", "num.unit_scale", "table.text_mismatch"]),
    ("scipy", "scipy", ">= 1.11（可选）", False,
     ["num.grim_pvalue 的手工复算辅助"]),
]


def check_l3() -> None:
    for mod, pkg, expect, blocking, slots in PKGS:
        try:
            m = importlib.import_module(mod)
            v = getattr(m, "__version__", "unknown")
            rec("L3", f"包 {mod}", expect, f"{v}", OK, False, "", blocks_slots=slots)
        except Exception as exc:  # noqa: BLE001
            status = MISSING if blocking else OPTIONAL_MISSING
            rec(
                "L3", f"包 {mod}", expect, f"import 失败：{type(exc).__name__}",
                status, blocking,
                f"python -m pip install --index-url https://pypi.org/simple {pkg}",
                blocks_slots=slots,
            )


# --------------------------------------------------------- L4 skill 资产在位
SKILL_ROOTS = [
    ("integrity-auditor", "IA"),
    ("research-integrity-auditor", "RIA"),
    ("geng-academic-fraud-detector", "GENG"),
    ("fact-checker-skill", "FC"),
    ("submission-audit", "SA"),
]

IA_SCRIPTS = [
    "image_dup.py", "image_dup_orb.py", "panel_split.py", "channel_check.py",
    "decimal_match.py", "magnitude_consistency.py", "xlsx_aggregate_consistency.py",
]


def load_yaml_min(path: Path) -> dict:
    """读 paths.yaml。优先 PyYAML；没装则用最小解析器（只认本文件用到的结构）。"""
    try:
        import yaml  # type: ignore
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:
        pass
    data: dict = {"roots": {}, "assets": []}
    section = None
    cur: dict = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].rstrip()
        if not line.strip():
            continue
        if line.startswith("roots:"):
            section = "roots"
            continue
        if line.startswith("assets:"):
            section = "assets"
            continue
        if section == "roots":
            m = re.match(r"\s{2}(\w+):\s*(.+)$", line)
            if m:
                v = m.group(2).strip()
                data["roots"][m.group(1)] = None if v in ("null", "~") else v.strip('"')
        elif section == "assets":
            m = re.match(r"\s{2}- id:\s*(\S+)", line)
            if m:
                if cur:
                    data["assets"].append(cur)
                cur = {"id": m.group(1)}
                continue
            m = re.match(r"\s{4}(path|kind|logical):\s*(.+)$", line)
            if m:
                v = m.group(2).strip()
                cur[m.group(1)] = None if v in ("null", "~") else v.strip('"')
    if cur:
        data["assets"].append(cur)
    return data


# ------------------------------------------- 路径解析（env / 搜索 / 本地覆盖）
def _expand(s: str) -> str:
    s = os.path.expanduser(os.path.expandvars(str(s)))
    return s.replace("<skill_root>", str(SKILL_ROOT))


def load_paths_min(path: Path) -> dict:
    """读 paths.yaml / paths.local.yaml。优先 PyYAML，没装则用最小解析器。

    支持 v0.2 结构：search_roots / layout / assets(root+rel) / roots(覆盖文件)。
    也兼容 v0.1 的 roots + assets(path)。
    """
    try:
        import yaml  # type: ignore
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:
        pass
    data: dict = {"search_roots": [], "layout": {}, "roots": {}, "assets": []}
    section, cur = None, None
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].rstrip()
        if not line.strip():
            continue
        if not line.startswith(" "):
            m = re.match(r"(skills_root_env|local_override|version):\s*(.+)$", line)
            if m:
                data[m.group(1)] = m.group(2).strip().strip('"').strip("'")
            head = line.strip()
            section = {"search_roots:": "search_roots", "layout:": "layout",
                       "assets:": "assets", "roots:": "roots"}.get(head)
            continue
        if section == "search_roots":
            m = re.match(r"\s*-\s*(.+)$", line)
            if m:
                data["search_roots"].append(m.group(1).strip().strip('"').strip("'"))
        elif section in ("layout", "roots"):
            m = re.match(r"\s+([A-Za-z0-9_]+):\s*(.+)$", line)
            if m:
                data[section][m.group(1)] = m.group(2).strip().strip('"').strip("'")
        elif section == "assets":
            m = re.match(r"\s*-\s*id:\s*(\S+)", line)
            if m:
                if cur:
                    data["assets"].append(cur)
                cur = {"id": m.group(1)}
                continue
            m = re.match(r"\s+(root|rel|kind|path|logical):\s*(.+)$", line)
            if m and cur is not None:
                cur[m.group(1)] = m.group(2).strip().strip('"').strip("'")
    if cur:
        data["assets"].append(cur)
    return data


def resolve_paths() -> dict:
    """把 layout 解析成真目录。返回 roots / assets / skills_root / searched。"""
    y = load_paths_min(PATHS_YAML) if PATHS_YAML.exists() else {}
    layout = y.get("layout") or {}
    roots: dict[str, Path] = {}

    ov_name = y.get("local_override") or "paths.local.yaml"
    ov = SKILL_ROOT / "references" / ov_name
    override_used = False
    if ov.exists():
        o = load_paths_min(ov)
        for k, v in (o.get("roots") or {}).items():
            p = Path(_expand(v))
            if p.is_dir():
                roots[k] = p
                override_used = True

    search: list[str] = []
    env_name = y.get("skills_root_env")
    if env_name and os.environ.get(env_name):
        search.append(os.environ[env_name])
    for s in (y.get("search_roots") or []):
        e = _expand(s)
        if e and e not in search:
            search.append(e)

    skills_root = None
    for base in search:
        b = Path(base)
        if not b.is_dir():
            continue
        if skills_root is None and any((b / rel).is_dir() for rel in layout.values()):
            skills_root = b
        for k, rel in layout.items():
            if k not in roots and (b / rel).is_dir():
                roots[k] = b / rel

    assets = []
    for a in (y.get("assets") or []):
        rid, root, rel = a.get("id", "?"), a.get("root"), a.get("rel")
        if root and rel and root in roots:
            p = roots[root] / rel
        elif a.get("path"):
            p = Path(_expand(a["path"]))
        else:
            p = None
        assets.append({"id": rid, "path": p, "exists": bool(p and p.is_file()), "meta": a})

    return {"roots": roots, "assets": assets, "skills_root": skills_root,
            "searched": search, "layout": layout, "override": override_used}


def check_l4() -> None:
    res = resolve_paths()
    roots = res["roots"]

    for name, key in SKILL_ROOTS:
        p = roots.get(key)
        if p:
            rec("L4", f"skill 根目录 {name}", "存在", p.as_posix(), OK, False, "", blocks_slots=[])
        else:
            rec("L4", f"skill 根目录 {name}", "存在",
                f"未找到（已搜索 {len(res['searched'])} 个根目录）", MISSING, False,
                "python scripts/fetch_deps.py --yes   # 自动 clone 五个依赖；或设 PF_SKILLS_ROOT",
                blocks_slots=[f"{name} 相关全部 slot"])

    ia_root = roots.get("IA")
    if ia_root:
        for s in IA_SCRIPTS:
            p = Path(ia_root) / "forensics_tools" / s
            if p.is_file() and p.stat().st_size > 0:
                rec("L4", f"脚本 {s}", "存在且非空", f"{p.stat().st_size} B", OK, False, "", blocks_slots=[])
            else:
                rec("L4", f"脚本 {s}", "存在且非空", "缺失/空文件", MISSING, False,
                    f"核对 {p.as_posix()}", blocks_slots=["对应 image/num slot"])

    if res["skills_root"]:
        how = "paths.local.yaml" if res["override"] else "env/搜索路径"
        rec("L4", "skills 根目录", "可解析", f"{res['skills_root'].as_posix()}（{how}）", OK, False, "",
            blocks_slots=[])
    else:
        rec("L4", "skills 根目录", "可解析", "未找到任何含 layout 的目录", MISSING, False,
            "python scripts/fetch_deps.py --yes", blocks_slots=["全部依赖"])

    # 期望值统计：让报告能写"7/7 脚本在位，5/5 skill 根在位"
    script_ok = sum(1 for r in RECORDS if r["layer"] == "L4" and r["name"].startswith("脚本") and r["status"] == OK)
    root_ok = sum(1 for r in RECORDS if r["layer"] == "L4" and r["name"].startswith("skill 根目录") and r["status"] == OK)
    rec("L4", "资产总览", "5 root / 7 script",
        f"{root_ok}/5 root / {script_ok}/7 script", OK if (root_ok == 5 and script_ok == 7) else DEGRADED,
        False, "", blocks_slots=[])


# ------------------------------------------------------------ L5 外部工具 R
R_PACKAGES = ("jsonlite","statcheck","nlme","readxl","emmeans","effectsize","metafor")


def check_l5() -> None:
    rscript = _find_rscript()
    if not rscript:
        rec("L5","Rscript","可选","Rscript 未找到",OPTIONAL_MISSING,False,
            "python scripts/download_r.py --out-dir r-downloads",blocks_slots=[])
        return
    expr = ('for(p in c("'+ '","'.join(R_PACKAGES) +'")) if(requireNamespace(p,quietly=TRUE)) '
            'cat(p,as.character(packageVersion(p)),sep="=",fill=TRUE)')
    rc, out = run([rscript,"--vanilla","-e",expr],timeout=60)
    found=dict(re.findall(r"(?m)^([a-zA-Z]+)=([0-9.]+)",out)) if not rc else {}
    for pkg in R_PACKAGES:
        rec("L5","R / "+pkg,"可选",found.get(pkg,"加载失败或未安装"),
            OK if pkg in found else OPTIONAL_MISSING,False,
            "" if pkg in found else f'Rscript -e \'install.packages("{pkg}",repos="https://cloud.r-project.org")\'',
            blocks_slots=[])


# --------------------------------------------------------- L6 路径解析实测
def check_l6() -> None:
    if not PATHS_YAML.exists():
        rec("L6", "paths.yaml", "存在", "文件不存在", MISSING, True,
            "先落 references/paths.yaml", blocks_slots=["全部路由"])
        return
    res = resolve_paths()
    assets = res["assets"]
    if not assets:
        rec("L6", "paths.yaml 解析", ">= 1 条", "0 条（解析失败？）", MISSING, True,
            "检查缩进或改用 PyYAML", blocks_slots=["全部路由"])
        return

    ok = [a for a in assets if a["exists"]]
    missing = [a for a in assets if not a["exists"]]
    rec("L6", "路径总览", "全部 stat 成功", f"{len(ok)}/{len(assets)} 条在位",
        OK if not missing else DEGRADED, len(ok) == 0,
        "python scripts/fetch_deps.py --yes" if missing else "",
        blocks_slots=["全部路由"] if len(ok) == 0 else [])

    # 只报"根已找到但文件缺"的；根缺失已在 L4 汇总，不重复刷屏
    for a in missing:
        if a["path"] is not None:
            rec("L6", f"路径 {a['id']}", "文件存在", f"stat 失败：{a['path'].as_posix()}",
                MISSING, False, "检查依赖版本或 paths.yaml 的 rel 路径", blocks_slots=[a["id"]])


# ----------------------------------------------------------------- 输出层
def dwidth(s: str) -> int:
    """显示宽度：CJK 全角算 2，其余算 1。表格用它对齐，len() 对不齐。"""
    import unicodedata
    return sum(2 if unicodedata.east_asian_width(c) in ("W", "F") else 1 for c in s)


def pad(s: str, n: int) -> str:
    s = str(s)
    while dwidth(s) > n:
        s = s[:-1]
    return s + " " * (n - dwidth(s))


def cut(s: str, n: int) -> str:
    s = str(s)
    if dwidth(s) <= n:
        return s
    out = ""
    for c in s:
        if dwidth(out + c) > n - 2:
            break
        out += c
    return out + ".."


def print_table() -> None:
    cols = [("层", 4), ("检查项", 30), ("期望", 24), ("实际", 40), ("状态", 17), ("阻塞", 5)]
    hdr = " ".join(pad(c, w) for c, w in cols)
    print(hdr)
    print("-" * dwidth(hdr))
    for r in RECORDS:
        vals = [r["layer"], r["name"], r["expected"], r["actual"], r["status"], str(r["blocking"])]
        print(" ".join(pad(cut(v, w), w) for v, (_, w) in zip(vals, cols)))
    print()
    counts: dict[str, int] = {}
    for r in RECORDS:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    print("汇总：" + "  ".join(f"{k}={v}" for k, v in sorted(counts.items())))

    hard, soft = [], []
    for r in RECORDS:
        if r["status"] in (MISSING, DEGRADED) and r.get("blocks_slots"):
            (hard if r["blocking"] else soft).extend(r["blocks_slots"])
    if hard:
        print("本次阻断（须先修）：" + "；".join(sorted(set(hard))))
    if soft:
        print("本次降级（不阻断整体）：" + "；".join(sorted(set(soft))))
    l4 = next((r for r in RECORDS if r["layer"] == "L4" and r["name"] == "资产总览"), None)
    if l4 and l4["status"] != OK:
        print("提示：依赖未齐 → python scripts/fetch_deps.py --yes   （先 dry-run 看一眼再加 --yes）")
    print()
    if any(r["blocking"] and r["status"] in (MISSING, DEGRADED) for r in RECORDS):
        print("判定：FAIL —— 存在阻塞项，不许进入取证流程。")
    else:
        print("判定：PASS —— 可进入取证流程；降级项须写进报告顶部横幅。")


def _find_rscript() -> str | None:
    """Rscript 可能不在 PATH（winget 装完当前会话未刷新）→ 再到默认安装目录找一遍。"""
    p = shutil.which("Rscript")
    if p:
        return p
    if os.name != "nt":
        mac=Path("/Library/Frameworks/R.framework/Resources/bin/Rscript")
        return str(mac) if mac.is_file() else None
    local=Path(os.environ.get("LOCALAPPDATA", "C:/"))/"Programs"
    for base in (local,os.environ.get("ProgramFiles") or r"C://Program Files",
                 os.environ.get("ProgramFiles(x86)") or r"C://Program Files (x86)"):
        root = Path(base) / "R"
        if not root.is_dir():
            continue
        for rdir in sorted(root.iterdir(), reverse=True):
            for cand in (rdir / "bin" / "Rscript.exe", rdir / "bin" / "x64" / "Rscript.exe"):
                if cand.is_file():
                    return str(cand)
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description="paper-forensics 六层环境自检")
    ap.add_argument("--json", action="store_true", help="输出 JSON（给 ledger 用）")
    ap.add_argument("--out", help="把 JSON 快照写到指定文件（报告环境段直接引用）")
    args = ap.parse_args()

    try:  # Windows 控制台默认 cp936，输出 UTF-8 才不炸
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    check_l1()
    check_l2()
    check_l3()
    check_l4()
    check_l5()
    check_l6()

    blocking_fail = any(r["blocking"] and r["status"] in (MISSING, DEGRADED) for r in RECORDS)
    payload = {
        "checked_at": __import__("datetime").datetime.now().astimezone().isoformat(timespec="seconds"),
        "python": platform.python_version(),
        "skill_root": SKILL_ROOT.as_posix(),
        "paths_yaml": PATHS_YAML.as_posix(),
        "records": RECORDS,
        "blocking_fail": blocking_fail,
        "verdict": "FAIL" if blocking_fail else "PASS",
    }

    if args.out:
        Path(args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print_table()
        if args.out:
            print(f"\nJSON 快照已写入：{Path(args.out).as_posix()}")

    return 2 if blocking_fail else 0


if __name__ == "__main__":
    sys.exit(main())
