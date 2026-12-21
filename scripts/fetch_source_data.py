#!/usr/bin/env python3
"""fetch_source_data.py — 从论文页面抓 Source Data（xlsx/zip/csv），让数字轨不再「无 XLSX」。

问题背景（2026-12-11 实测）：一篇 Nature 论文，PDF 没附源数据，`num.duplicate` 等 4 个 slot
直接 UNAVAILABLE，而作者后来承认的 7 处表格数据问题一处都没查到。实际上那篇论文的
Source Data 就挂在期刊页上（Nature: `static-content.springer.com/esm/.../*.xlsx`），只是没人去抓。

用法：
  python scripts/fetch_source_data.py --doi 10.1038/s41586-024-07418-9 --run-dir <run>
  python scripts/fetch_source_data.py --url https://www.nature.com/articles/... --run-dir <run>

输出：
  <run>/source_data/*.xlsx|zip|csv
  <run>/source_data/source_data_index.json   # 文件 → sheet 名 → 猜测对应图号
退出码：0 有下载；3 页面里没有源数据链接；2 网络/解析失败。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

UA = {"User-Agent": "Mozilla/5.0 (paper-forensics; source-data fetcher)"}
SPRINGER_RE = re.compile(r"https?://static-content\.springer\.com/esm/[^\"']+\.(?:xlsx|zip)", re.I)
ANY_XLSX_RE = re.compile(r'href="([^"]+\.(?:xlsx|zip|csv))"', re.I)
SRC_HINT_RE = re.compile(r"(source[ _-]?data|MOESM|supplementary)", re.I)


def _get(url: str, timeout: int = 60) -> tuple[str, bytes]:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.geturl(), r.read()


def article_page(doi_or_url: str) -> tuple[str, str]:
    if doi_or_url.startswith("http"):
        final, body = _get(doi_or_url)
        return final, body.decode("utf-8", "replace")
    final, body = _get(f"https://doi.org/{doi_or_url}")
    return final, body.decode("utf-8", "replace")


def links_from(html: str, page_url: str) -> list[str]:
    found = sorted(set(SPRINGER_RE.findall(html)))
    if found:
        return found
    out = []
    for m in ANY_XLSX_RE.findall(html):
        absu = urllib.parse.urljoin(page_url, m)
        if SRC_HINT_RE.search(absu):
            out.append(absu)
    return sorted(set(out))


def sheet_index(path: Path) -> dict:
    """读 xlsx 的 sheet 名，猜每张表对应哪个图号（Sheet 名常就是 `Fig.1c`）。"""
    info = {"file": path.name, "bytes": path.stat().st_size, "sheets": [], "figures": []}
    if path.suffix.lower() != ".xlsx":
        return info
    try:
        import openpyxl
        wb = openpyxl.load_workbook(path, read_only=True)
        info["sheets"] = list(wb.sheetnames)
        wb.close()
    except Exception as e:
        info["error"] = f"{type(e).__name__}: {e}"
        return info
    for s in info["sheets"]:
        m = re.search(r"(fig(?:ure)?\.?\s*\d+[a-z]?)", s, re.I)
        if m:
            info["figures"].append(re.sub(r"\s+", "", m.group(1)).replace("igure", "").replace("ig", "ig"))
    info["figures"] = sorted(set(info["figures"]))
    return info


def access_status(page_url,html):
    text=re.sub(r"<[^>]*>"," ",html)
    text=" ".join(text.split())
    if re.search(r"currently private",text,re.I):
        date=re.search(r"released on ([A-Za-z]+ [0-9]{1,2}, [0-9]{4})",text,re.I)
        return dict(status="PRIVATE",scheduled_release=date.group(1) if date else None)
    if urllib.parse.urlparse(page_url).hostname=="linkinghub.elsevier.com":
        return dict(status="REDIRECT_PAGE")
    return dict(status="NO_LINK_FOUND")


def main() -> int:
    ap = argparse.ArgumentParser(description="抓期刊页上的 Source Data")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--doi")
    g.add_argument("--url")
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--limit", type=int, default=40)
    args = ap.parse_args()

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    run = Path(args.run_dir)
    out = run / "source_data"
    out.mkdir(parents=True, exist_ok=True)

    manifest=out/"source_data_index.json"
    if manifest.exists():
        ap.error("choose a new run directory for each source")
    try:
        page_url, html = article_page(args.doi or args.url)
    except Exception as e:
        manifest.write_text(json.dumps(dict(status="FETCH_FAILED",error=str(e))),"utf8")
        print(f"✗ 打不开论文页：{type(e).__name__}: {e}")
        return 2

    links = links_from(html, page_url)[: args.limit]
    access=access_status(page_url,html)
    if not links or access["status"]=="PRIVATE":
        manifest.write_text(json.dumps(dict(page=page_url,n_links=len(links),n_ok=0,files=[],**access),indent=2),"utf8")
        print(f"✗ 页面里没有源数据链接：{page_url}")
        print("  （有些期刊的 Source Data 需要订阅或登录，这种情况按 UNAVAILABLE 处理）")
        return 3

    index = []
    ok = 0
    for i, url in enumerate(links, 1):
        name = f"{i:03d}_" + re.sub(r"[^A-Za-z0-9_.-]", "_", urllib.parse.unquote(Path(urllib.parse.urlparse(url).path).name))
        dest = out / name
        try:
            _, body = _get(url, timeout=120)
            dest.write_bytes(body)
            info = sheet_index(dest)
            index.append(info)
            if info.get("error"):
                info["status"]="PARSE_FAILED"
                continue
            info["status"]="PARSED" if info.get("sheets") else "DOWNLOADED_UNVERIFIED"
            ok += 1
            print(f"  ✓ {name}  {info['bytes']} B  sheets={len(info['sheets'])}  {info['figures']}")
        except Exception as e:
            index.append(dict(file=name,status="FETCH_FAILED",error=str(e)))
            print(f"  ✗ {name}  失败：{type(e).__name__}: {e}")

    (out / "source_data_index.json").write_text(
        json.dumps({"page": page_url, "status": "PARSED" if ok==len(links) and all(i["status"]=="PARSED" for i in index) else "PARTIAL", "n_links": len(links), "n_ok": ok, "files": index},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n共 {len(links)} 个链接，下载成功 {ok} 个 → {out.as_posix()}")
    return 0 if ok==len(links) and all(i["status"]=="PARSED" for i in index) else 3


if __name__ == "__main__":
    sys.exit(main())
