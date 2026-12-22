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
import gzip, hashlib, io, ipaddress, socket, zipfile, time
from concurrent.futures import ThreadPoolExecutor
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

UA = {"User-Agent": "Mozilla/5.0 (paper-forensics; source-data fetcher)"}
LIMIT = 128 * 1024**2
EXT = re.compile(r"\.(xlsx|zip|csv|tsv)$", re.I)


def check_url(url):
    u = urllib.parse.urlsplit(url)
    if (
        u.scheme != "https"
        or not u.hostname
        or u.username is not None
        or u.port not in (None, 443)
    ):
        raise ValueError("only public HTTPS downloads")
    if any(
        not ipaddress.ip_address(x[4][0]).is_global
        for x in socket.getaddrinfo(u.hostname, 443)
    ):
        raise ValueError("non-public destination")


class Redirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _get(url, timeout=45, limit=LIMIT):
    check_url(url)
    for attempt in range(3):
        try:
            with urllib.request.build_opener(Redirect).open(
                urllib.request.Request(url, headers=UA), timeout=timeout
            ) as r:
                if int(r.headers.get("Content-Length") or 0) > limit:
                    raise ValueError("response exceeds size limit")
                data = r.read(limit + 1)
                if not data or len(data) > limit:
                    raise ValueError("empty or oversized response")
                return r.geturl(), data
        except urllib.error.HTTPError as exc:
            if exc.code < 500 or attempt == 2:
                raise
            time.sleep(attempt + 1)
        except OSError:
            if attempt == 2:
                raise
            time.sleep(attempt + 1)


def article_page(doi_or_url):
    final, body = _get(
        doi_or_url if doi_or_url.startswith("http") else "https://doi.org/" + doi_or_url
    )
    return final, body.decode("utf8", "replace")


def links_from(html, page_url):
    from html.parser import HTMLParser

    links = set()

    class Links(HTMLParser):
        def handle_starttag(self, tag, attrs):
            if tag != "a":
                return
            url = urllib.parse.urljoin(page_url, dict(attrs).get("href") or "")
            if EXT.search(urllib.parse.urlsplit(url).path):
                links.add(urllib.parse.urldefrag(url)[0])

    Links().feed(html)
    return sorted(links)


def download(item, *, filename=None, checksum=None, limit=LIMIT, local=None):
    i, url, out, raw = item
    name = f"{i:03d}_" + re.sub(
        r"[^A-Za-z0-9_.-]",
        "_",
        (
            filename
            or urllib.parse.unquote(urllib.parse.urlsplit(url).path.split("/")[-1])
        )[-155:],
    )
    info = dict(
        file=name, url=url, source="external_candidate" if raw else "article_attachment"
    )
    try:
        if local is not None:
            with local.open("rb") as stream:
                final, data = url, stream.read(limit + 1)
            if len(data) > limit:
                raise ValueError("size limit")
            info["source"] = "user"
        else:
            final, data = _get(url, limit=limit) if limit != LIMIT else _get(url)
        info["received"] = len(data)
        info["transport_sha256"] = hashlib.sha256(data).hexdigest()
        if checksum:
            kind, expected = checksum.lower().split(":", 1)
            if kind == "gitsha1":
                got = hashlib.sha1(
                    b"blob " + str(len(data)).encode() + b"\0" + data
                ).hexdigest()
            elif kind in ("sha256", "md5", "sha1"):
                got = hashlib.new(kind, data).hexdigest()
            else:
                raise ValueError("unknown checksum")
            if got != expected:
                raise ValueError("checksum mismatch")
            info["verified"] = True
        if name.lower().endswith(".gz"):
            with gzip.GzipFile(fileobj=io.BytesIO(data)) as gz:
                data = gz.read(limit + 1)
            if len(data) > limit:
                raise ValueError("expanded size limit")
            name = name[:-3]
            info["file"] = name
        if name.lower().endswith(".txt") and b"\t" in data[:16384]:
            name = name[:-4] + ".tsv"
            info["file"] = name
        info.update(final_url=final, sha256=hashlib.sha256(data).hexdigest())
        if not EXT.search(name):
            if not zipfile.is_zipfile(io.BytesIO(data)):
                raise ValueError("unknown file type")
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                name += ".xlsx" if "xl/workbook.xml" in z.namelist() else ".zip"
            info["file"] = name
        if name.lower().endswith((".xlsx", ".zip")):
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                if sum(i.file_size for i in z.infolist()) > LIMIT:
                    raise ValueError("expanded size limit")
                if (
                    name.lower().endswith(".xlsx")
                    and "xl/workbook.xml" not in z.namelist()
                ):
                    raise ValueError("invalid workbook")
                if not any(
                    n.lower().endswith((".csv", ".tsv", ".xlsx", "workbook.xml"))
                    for n in z.namelist()
                ):
                    raise ValueError("no supported tables")
        else:
            first = data.decode("utf-8-sig").lstrip()
            if (
                first.startswith(("<", "{", "[", "version https://git-lfs"))
                or "\x00" in first
                or len(first.splitlines()) < 2
                or ("\t" if name.lower().endswith(".tsv") else ",") not in first
            ):
                raise ValueError("invalid delimited data")
        dest = out / name
        with dest.open("xb") as f:
            f.write(data)
        try:
            info.update(sheet_index(dest))
            if info.get("error"):
                dest.unlink()
        except Exception:
            dest.unlink()
            raise
        info["status"] = (
            "PARSE_FAILED"
            if info.get("error")
            else "PARSED" if info.get("sheets") else "DOWNLOADED_UNVERIFIED"
        )
    except Exception as exc:
        info.update(
            status="FETCH_FAILED",
            error=str(exc),
            http_status=getattr(exc, "code", None),
        )
    return info


def sheet_index(path: Path) -> dict:
    """读 xlsx 的 sheet 名，猜每张表对应哪个图号（Sheet 名常就是 `Fig.1c`）。"""
    info = {
        "file": path.name,
        "bytes": path.stat().st_size,
        "sheets": [],
        "figures": [],
    }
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
            info["figures"].append(
                re.sub(r"\s+", "", m.group(1)).replace("igure", "").replace("ig", "ig")
            )
    info["figures"] = sorted(set(info["figures"]))
    return info


def access_status(page_url, html):
    text = re.sub(r"<[^>]*>", " ", html)
    text = " ".join(text.split())
    if re.search(r"currently private", text, re.I):
        date = re.search(r"released on ([A-Za-z]+ [0-9]{1,2}, [0-9]{4})", text, re.I)
        return dict(status="PRIVATE", scheduled_release=date.group(1) if date else None)
    if urllib.parse.urlparse(page_url).hostname == "linkinghub.elsevier.com":
        return dict(status="REDIRECT_PAGE")
    return dict(status="NO_LINK_FOUND")


def main() -> int:
    ap = argparse.ArgumentParser(description="抓期刊页上的 Source Data")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--doi")
    g.add_argument("--url")
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--raw-url", action="append", default=[])
    ap.add_argument("--limit", type=int, default=40)
    args = ap.parse_args()

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    run = Path(args.run_dir)
    out = run / "source_data"
    out.mkdir(parents=True, exist_ok=True)

    manifest = out / "source_data_index.json"
    if any(out.iterdir()):
        ap.error("choose a new run directory for each source")
    page_url = args.url or "https://doi.org/" + args.doi
    try:
        page_url, html = article_page(args.doi or args.url)
        access = access_status(page_url, html)
        links = [] if access["status"] == "PRIVATE" else links_from(html, page_url)
    except Exception as e:
        access = dict(status="FETCH_FAILED", error=str(e))
        links = []
    urls = list(dict.fromkeys(args.raw_url + links))
    jobs = [
        (i, u, out, u in args.raw_url)
        for i, u in enumerate(urls[: max(args.limit, 0)], 1)
    ]
    with ThreadPoolExecutor(4) as pool:
        index = list(pool.map(download, jobs))
    ok = sum(i["status"] in ("PARSED", "DOWNLOADED_UNVERIFIED") for i in index)
    status = (
        access["status"]
        if not urls
        else (
            "PARSED"
            if ok == len(urls)
            and all(i["status"] == "PARSED" for i in index)
            and access["status"] == "NO_LINK_FOUND"
            else "PARTIAL"
        )
    )
    manifest.write_text(
        json.dumps(
            dict(
                page=page_url,
                page_access=access if not links else {"status": "LINKS_FOUND"},
                status=status,
                n_links=len(urls),
                n_ok=ok,
                files=index,
            ),
            ensure_ascii=False,
            indent=2,
        ),
        "utf8",
    )
    print(status, ok, "/", len(urls))
    if not ok:
        print("未取得可用表格，请提供全部相关原始表、样本编号及图表映射。")
    return 0 if status == "PARSED" else 2 if status == "FETCH_FAILED" else 3


if __name__ == "__main__":
    sys.exit(main())
