"""Obtain R from CRAN if absent. Never launch the download or change system settings."""

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import tempfile
import urllib.request
from pathlib import Path

from check_env import _find_rscript

MIRRORS = ("https://cran.r-project.org/", "https://cloud.r-project.org/")


def fetch(url, path, limit):
    curl = shutil.which("curl")
    if curl:
        subprocess.run(
            [
                curl,
                "-q",
                "--fail",
                "--silent",
                "--show-error",
                "--location",
                "--proto",
                "=https",
                "--proto-redir",
                "=https",
                "--max-redirs",
                "4",
                "--connect-timeout",
                "12",
                "--max-time",
                "240",
                "--max-filesize",
                str(limit),
                "--output",
                str(path),
                url,
            ],
            check=True,
            timeout=250,
            capture_output=True,
        )
    else:
        with urllib.request.urlopen(url, timeout=45) as response, path.open(
            "wb"
        ) as out:
            if not response.geturl().startswith("https://"):
                raise ValueError("insecure redirect")
            while block := response.read(1024 * 1024):
                if out.tell() + len(block) > limit:
                    raise ValueError("oversize download")
                out.write(block)


def artifact(root, folder, system, machine):
    if system == "Linux":
        return "src/base/R-latest.tar.gz", b"\x1f\x8b"
    if system == "Windows" and machine in ("amd64", "x86_64", "arm64"):
        base, pattern, magic = "bin/windows/base/", r"R-\d+\.\d+\.\d+-win\.exe", b"MZ"
    elif system == "Darwin" and machine in ("arm64", "x86_64"):
        base, pattern, magic = (
            "bin/macosx/",
            rf"[a-zA-Z0-9_-]+/base/R-\d+\.\d+\.\d+-{machine}\.pkg",
            b"xar!",
        )
    else:
        raise ValueError(f"unsupported platform: {system} {machine}")
    page = folder / "index.html"
    fetch(root + base, page, 2 * 1024 * 1024)
    links = re.findall(
        r"""href=["']([^"']+)["']""", page.read_text("utf8", errors="replace"), re.I
    )
    for href in links:
        if re.fullmatch(pattern, href):
            return base + href, magic
    raise ValueError("CRAN did not list a matching installer")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def ensure(folder, offline=False):
    exe = _find_rscript()
    if exe:
        return dict(status="PRESENT", path=exe)
    if offline:
        return dict(status="OFFLINE")
    errors = []
    for mirror in MIRRORS:
        try:
            folder.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=folder) as t:
                tmp = Path(t)
                rel, magic = artifact(
                    mirror, tmp, platform.system(), platform.machine().lower()
                )
                target = folder / Path(rel).name
                data = tmp / "download.part"
                fetch(mirror + rel, data, 350 * 1024**2)
                with data.open("rb") as f:
                    if f.read(len(magic)) != magic or data.stat().st_size < 1024**2:
                        raise ValueError("unexpected content")
                sha = digest(data)
                if target.exists():
                    if not target.is_file() or digest(target) != sha:
                        raise ValueError(
                            "existing file differs; choose a new directory"
                        )
                else:
                    os.replace(data, target)
                return dict(
                    status="DOWNLOADED",
                    path=str(target.resolve()),
                    url=mirror + rel,
                    sha256=sha,
                    installed=False,
                )
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            errors.append(str(exc))
    return dict(status="DOWNLOAD_FAILED", errors=errors)


def announce(result):
    status = result["status"]
    if status == "DOWNLOADED":
        print(
            "本机缺少 R，已从 CRAN 下载，尚未安装。请核实来源并完成安装，再重跑环境检查。",
            result["path"],
        )
    elif status != "PRESENT":
        print("未检测到 R，本次 R 核查不可用。", status, result.get("errors", []))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out-dir", type=Path, required=True)
    result = ensure(p.parse_args().out_dir)
    announce(result)
    print(json.dumps(result, ensure_ascii=False))
    raise SystemExit(0 if result["status"] in ("PRESENT", "DOWNLOADED") else 3)
