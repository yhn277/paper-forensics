"""Acquire public paper tables, log unavailable records and run the numerical route."""

import argparse, hashlib, json, re, sys, subprocess
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit, urlunsplit, unquote
import fetch_source_data as fetch
import repositories as repo
from check_env import _find_rscript

MB = 1024**2


def save(p, data):
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf8")
    tmp.replace(p)


def public(url):
    u = urlsplit(url)
    return urlunsplit((u.scheme, u.hostname or "", u.path, "", ""))


def reason(exc):
    return "HTTP " + str(exc.code) if hasattr(exc, "code") else type(exc).__name__


def meta(url):
    return fetch._get(url, timeout=15, limit=8 * MB)[1]


def records(keys):
    def one(item):
        (db, key), via = item
        row = dict(dataset=db + ":" + key, provider=db, key=key, via=via)
        try:
            files, notes = repo.resolve(db, key, meta)
            row.update(notes=notes, listed=len(files))
            return row, files
        except Exception as e:
            return dict(row, notes=["LIST_FAILED " + reason(e)], listed=None), []

    with ThreadPoolExecutor(3) as pool:
        return list(pool.map(one, keys.items()))


def paper(a):
    doi = a.doi
    text = ""
    if a.pdf:
        import fitz

        with fitz.open(a.pdf) as doc:
            first = doc[0].get_text()
            match = repo.DOI.search(first)
            if match:
                doi = match[0].rstrip(".,)")
            text = "\n".join(p.get_text() for p in doc)
            match = re.search(
                r"(?i)(?:^|\n)(?:data (?:and code )?availability|availability of data)[ \t]*\n(.{1,6000}?)($|\n(?:code availability|references|acknowledgements|reporting summary)\b)",
                text,
                re.S | re.I,
            )
            text = match[1] if match else ""
    if doi:
        doi = re.sub(r"^https?://(?:dx\.)?doi.org/", "", doi, flags=re.I).strip()
        if not repo.DOI.fullmatch(doi):
            raise ValueError("invalid DOI")
    url = a.url or (
        ("https://www.nature.com/articles/" + doi.split("/")[1])
        if doi and doi.startswith("10.1038/s41586-")
        else ("https://doi.org/" + doi if doi else None)
    )
    links = []
    issues = []
    if url:
        try:
            url, html = fetch.article_page(url)
            if fetch.access_status(url, html)["status"] == "PRIVATE":
                issues.append("PRIVATE")
            else:
                if not doi:
                    soup = repo.BeautifulSoup(html, "html.parser")
                    tag = soup.select_one('meta[name="citation_doi"]')
                    if tag and repo.DOI.fullmatch(tag.get("content", "")):
                        doi = tag["content"]
                links = fetch.links_from(html, url)
                text += "\n" + repo.availability(html)
        except Exception as exc:
            issues.append("ARTICLE_FAILED " + reason(exc))
    if a.statement:
        text += "\n" + a.statement.read_text("utf-8-sig")
    return doi, url, links, text, issues


def acquire(a):
    root = a.run_dir
    out = root / "source_data"
    work = root / "work"
    if (out.exists() and any(out.iterdir())) or (work.exists() and any(work.iterdir())):
        raise ValueError("use a new run directory")
    out.mkdir(parents=True, exist_ok=True)
    work.mkdir(exist_ok=True)
    if a.previous:
        return resume(a, out)
    doi, url, links, text, issues = paper(a)
    keys = {}
    for ref in a.record:
        found = repo.ids(ref)
        if not found:
            issues.append("UNKNOWN_RECORD")
        for k in found:
            keys[k] = "explicit"
    for k in repo.ids(text):
        keys.setdefault(k, "statement")
    if doi and not a.no_search:
        try:
            for value in repo.related(doi, lambda u: json.loads(meta(u))):
                found = repo.ids(value)
                if not found:
                    issues.append("UNSUPPORTED_DOI " + value)
                for k in found:
                    keys.setdefault(k, "DataCite")
        except Exception as exc:
            issues.append("SEARCH_FAILED " + reason(exc))
    if not text.strip():
        issues.append("NO_STATEMENT")
    if re.search(
        r"upon (?:reasonable )?request|on (?:reasonable )?request|from the corresponding author",
        text,
        re.I,
    ):
        issues.append("AUTHOR_REQUEST")
    if len(keys) > a.records:
        issues.extend(
            "RECORD_LIMIT " + db + ":" + key for db, key in list(keys)[a.records :]
        )
    candidates = []
    sources = []

    def include(group, items):
        sources.append(group)
        for f in items:
            candidates.append(dict(f, dataset=group["dataset"]))

    def direct(typ, urls):
        if urls:
            include(
                dict(
                    provider=typ,
                    dataset=typ,
                    listed=len(urls),
                    via="attachment" if typ == "Publisher" else "explicit",
                    notes=[],
                ),
                [repo.file(unquote(urlsplit(u).path.split("/")[-1]), u) for u in urls],
            )

    direct("Direct", a.raw_url)
    direct("Publisher", links)
    statement_urls = [u.rstrip(".,);") for u in re.findall(r"https://[^\s<>]+", text)]
    extra = [
        u
        for u in statement_urls
        if u not in links and repo.TABLE.search(urlsplit(u).path) and not repo.ids(u)
    ]
    if extra:
        include(
            dict(
                provider="Statement",
                dataset="Statement",
                listed=len(extra),
                via="statement",
                notes=[],
            ),
            [repo.file(unquote(urlsplit(u).path.split("/")[-1]), u) for u in extra],
        )
    for record, files in records(dict(list(keys.items())[: a.records])):
        include(record, files)
    entries = []
    todo = []
    seen = {}
    for f in candidates:
        original = f.pop("url")
        key = len(entries) + 1
        f["url"] = public(original)
        entries.append(f)
        if original in seen:
            f.update(status="DUPLICATE_LINK", duplicate_index=seen[original])
            continue
        seen[original] = key
        if not repo.TABLE.search(f["name"]) and not (
            f["dataset"].startswith("GEO:")
            and f["name"].lower().endswith((".txt.gz", ".txt"))
            and "series_matrix" not in f["name"]
        ):
            f.update(status="UNSUPPORTED")
            continue
        if (f.get("size") or 0) > a.file_mb * MB:
            f.update(status="OVERSIZE")
            continue
        if len(todo) >= a.limit:
            f.update(status="FILE_LIMIT")
            continue
        todo.append((key, original, f))
    if not candidates:
        issues.append("NO_FILES")
    budget = a.total_mb * MB
    hashes = {}

    def job(task):
        key, u, f, cap = task
        return fetch.download(
            (key, u, out, f["dataset"] != "Publisher"),
            filename=f["name"],
            checksum=f.get("checksum"),
            limit=cap,
        )

    with ThreadPoolExecutor(4) as pool:
        while todo:
            batch = []
            left = budget
            while todo and len(batch) < 4:
                i, u, f = todo[0]
                cap = (
                    a.file_mb * MB
                    if f["name"].lower().endswith(".gz")
                    else min(a.file_mb * MB, f["size"] or a.file_mb * MB)
                )
                if cap > left and batch:
                    break
                todo.pop(0)
                if (f["size"] or 0) > left or left <= 0:
                    f.update(status="BUDGET")
                    continue
                cap = min(cap, left)
                batch.append((i, u, f, cap))
                left -= cap
            for task, info in zip(batch, pool.map(job, batch)):
                i, u, f, cap = task
                budget -= max(info.get("received", 0), info.get("bytes", 0))
                if info.get("error"):
                    message = info["error"]
                    info["error"] = (
                        "HTTP " + str(info["http_status"])
                        if info.get("http_status")
                        else next(
                            (
                                t
                                for t in (
                                    "checksum mismatch",
                                    "size limit",
                                    "invalid delimited data",
                                    "no supported tables",
                                    "archive",
                                    "unsupported",
                                    "unknown file type",
                                    "non-public destination",
                                )
                                if t in message
                            ),
                            "request or parse failed",
                        )
                    )
                for field in ("url", "final_url"):
                    if field in info:
                        info[field] = public(info[field])
                if info["status"] == "FETCH_FAILED" and info.get("received"):
                    info["status"] = "REJECTED"
                f.update(info)
                if f["status"] in ("PARSED", "DOWNLOADED_UNVERIFIED"):
                    if f["sha256"] in hashes:
                        f.update(
                            status="DUPLICATE_CONTENT", duplicate_of=hashes[f["sha256"]]
                        )
                        (out / f["file"]).unlink()
                    else:
                        hashes[f["sha256"]] = f["file"]
    state = (
        "PARSED"
        if hashes
        and not issues
        and not any(x["notes"] for x in sources)
        and all(
            x["status"]
            in (
                "PARSED",
                "DOWNLOADED_UNVERIFIED",
                "DUPLICATE_LINK",
                "DUPLICATE_CONTENT",
            )
            for x in entries
        )
        else "PARTIAL" if hashes else "NO_INPUT"
    )
    manifest = dict(
        doi=doi,
        page=public(url) if url else None,
        status=state,
        records=sources,
        issues=issues,
        files=entries,
        n_ok=len(hashes),
        n_links=len(entries),
        statement_found=bool(text.strip()),
        search=bool(doi and not a.no_search),
    )
    save(out / "source_data_index.json", manifest)
    return manifest


def resume(a, out):
    """Offline follow-up. Revalidate retained bytes and keep the original run intact."""
    src = a.previous / "source_data"
    m = json.loads((src / "source_data_index.json").read_text("utf8"))
    seen = {}
    budget = a.total_mb * MB
    for f in m["files"]:
        if f["status"] not in ("PARSED", "DOWNLOADED_UNVERIFIED"):
            continue
        name = f["file"]
        if (
            Path(name).name != name
            or not fetch.EXT.search(name)
            or (src / name).is_symlink()
        ):
            raise ValueError("unsafe previous file")
        with (src / name).open("rb") as h:
            b = h.read(min(budget, a.file_mb * MB) + 1)
        if (
            len(b) > min(budget, a.file_mb * MB)
            or hashlib.sha256(b).hexdigest() != f["sha256"]
        ):
            raise ValueError("previous data changed or over limit")
        with (out / name).open("xb") as h:
            h.write(b)
        seen[f["sha256"]] = name
        budget -= len(b)
    for arg in a.supplement:
        dataset, _, path = arg.partition("=")
        local = Path(path)
        if not dataset or not local.is_file() or not repo.TABLE.search(local.name):
            raise ValueError("expected DATASET=local table path")
        rec = next((r for r in m["records"] if r["dataset"] == dataset), None)
        if not rec:
            rec = dict(
                dataset=dataset, provider="User", via="user", listed=None, notes=[]
            )
            m["records"].append(rec)
        rec["supplements"] = rec.get("supplements", 0) + 1
        old = next(
            (
                f
                for f in m["files"]
                if f["dataset"] == dataset and f["name"] == local.name
            ),
            {},
        )
        f = fetch.download(
            (len(m["files"]) + 1, "", out, True),
            filename=local.name,
            local=local,
            checksum=old.get("checksum"),
            limit=min(budget, a.file_mb * MB),
        )
        f.update(dataset=dataset, name=local.name, source="user")
        if f.get("error"):
            f["error"] = "local validation failed"
        m["files"].append(f)
        if f["status"] in ("PARSED", "DOWNLOADED_UNVERIFIED"):
            if f["sha256"] in seen:
                f.update(status="DUPLICATE_CONTENT", duplicate_of=seen[f["sha256"]])
                (out / f["file"]).unlink()
            else:
                seen[f["sha256"]] = f["file"]
                budget -= f["bytes"]
    m.update(n_ok=len(seen), status="PARTIAL" if seen else "NO_INPUT", followup=True)
    save(out / "source_data_index.json", m)
    return m


def summarize(manifest, scan):
    files = manifest["files"]
    items = {s["file"]: s["sha256"] for s in scan["sources"]}
    errors = {e.get("file") for e in scan["errors"]}
    totals = dict(unique=0, parsed=0, analysed=0, numeric=0, measurement=0)
    for f in files:
        if f["status"] not in ("PARSED", "DOWNLOADED_UNVERIFIED"):
            continue
        totals["unique"] += 1
        name = f["file"]
        if f["sha256"] != items.get(name):
            f["analysis"] = "HASH_MISMATCH"
            continue
        tables = [r for r in scan["inventory"] if r["file"].split("::")[0] == name]
        if name in errors or not tables:
            f["analysis"] = "PARSE_FAILED"
            continue
        totals["parsed"] += 1
        f["sheets_count"] = len(tables)
        f["numeric"] = sum(t["numeric"] for t in tables)
        f["measurement"] = sum(t["roles"].get("measurement", 0) for t in tables)
        f["analysis"] = "SCREENED" if f["measurement"] else "NO_ELIGIBLE_VALUES"
        totals["analysed"] += int(bool(f["measurement"]))
        for k in ("numeric", "measurement"):
            totals[k] += f[k]
    return dict(
        **manifest,
        totals=totals,
        scan_status=scan["status"],
        scan_errors=len(scan["errors"]),
        hits=scan["n_hits"],
        capped=any("cap reached" in e.get("reason", "") for e in scan["errors"]),
        coverage=scan["coverage"]
    )


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--doi")
    g.add_argument("--url")
    g.add_argument("--pdf", type=Path)
    g.add_argument("--previous", type=Path)
    ap.add_argument("--supplement", action="append", default=[])
    ap.add_argument("--statement", type=Path)
    ap.add_argument("--expect", type=Path)
    ap.add_argument("--record", action="append", default=[])
    ap.add_argument("--raw-url", action="append", default=[])
    ap.add_argument("--no-search", action="store_true")
    ap.add_argument("--no-r", action="store_true")
    ap.add_argument("--run-dir", type=Path, required=True)
    for k, n in [("records", 12), ("limit", 40), ("file-mb", 32), ("total-mb", 128)]:
        ap.add_argument("--" + k, type=int, default=n)
    a = ap.parse_args()
    if bool(a.previous) != bool(a.supplement) or (
        a.previous and (a.statement or a.record or a.raw_url)
    ):
        ap.error("use --previous with --supplement only, offline")
    if not any([a.previous, a.doi, a.url, a.pdf, a.statement, a.record, a.raw_url]):
        ap.error("missing input")
    if min(a.records, a.limit, a.file_mb, a.total_mb) < 1 or a.file_mb > 128:
        ap.error("invalid limit")
    work = a.run_dir / "work"
    try:
        m = acquire(a)
    except ValueError as e:
        ap.error(str(e))
    scripts = Path(__file__).resolve().parent
    dest = work / "source_scan.json"
    cmd = [
        sys.executable,
        str(scripts / "source_data_scan.py"),
        "--run-dir",
        str(a.run_dir),
        "--out",
        str(dest),
        "--precision-csv",
        str(work / "precision.csv"),
    ]
    result = subprocess.run(cmd)
    if result.returncode not in (0, 3):
        return 2
    summary = summarize(m, json.loads(dest.read_text("utf8")))
    summary["expected"] = []
    expected = []
    if a.previous:
        expected = json.loads((a.previous / "work/acquisition.json").read_text("utf8"))[
            "expected"
        ]
    if a.expect:
        expected = json.loads(a.expect.read_text("utf-8-sig"))
    if expected:
        for item in expected:
            matches = [
                f
                for f in summary["files"]
                if f["dataset"] == item["dataset"] and f["name"] == item["name"]
            ]
            state = (
                "SCREENED"
                if any(f.get("analysis") == "SCREENED" for f in matches)
                else next(
                    (f.get("analysis", f["status"]) for f in reversed(matches)),
                    "MISSING",
                )
            )
            summary["expected"].append(
                dict(
                    label=item["label"],
                    dataset=item["dataset"],
                    name=item["name"],
                    state=state,
                )
            )
    summary["r"] = "NOT_RUN"
    exe = _find_rscript()
    if not a.no_r and not exe:
        summary["r"] = "UNAVAILABLE"
    if not a.no_r and exe and summary["totals"]["analysed"]:
        try:
            subprocess.run(
                [
                    exe,
                    "--vanilla",
                    str(scripts.parent / "adapters" / "precision.R"),
                    str(work / "precision.csv"),
                    str(work / "precision.json"),
                ],
                check=True,
                timeout=180,
            )
            summary["r"] = "OK"
        except (OSError, subprocess.SubprocessError):
            summary["r"] = "FAILED"
    save(work / "acquisition.json", summary)
    print("Records", len(m["records"]), "Tables", summary["totals"], "R", summary["r"])
    if (
        m["status"] != "PARSED"
        or summary["scan_status"] != "OK"
        or summary["totals"]["analysed"] != m["n_ok"]
        or any(x["state"] != "SCREENED" for x in summary["expected"])
        or summary["r"] in ("FAILED", "UNAVAILABLE")
    ):
        from acquisition_report import label

        if a.previous:
            print("以下保留此前的访问记录。补交文件已重新核验，请确认来源和版本。")
            for f in summary["files"]:
                if f.get("source") == "user":
                    print(
                        "补交",
                        f["dataset"],
                        f["name"],
                        label(f.get("analysis", f["status"])),
                    )
        if summary["capped"]:
            print("达到比较或信号数量上限，部分列对未核验。")
        for issue in m["issues"]:
            print(label(issue))
        for rec in m["records"]:
            if rec["notes"]:
                print(rec["dataset"], ", ".join(map(label, rec["notes"])))
        covered = {
            (f["dataset"], f["name"])
            for f in summary["files"]
            if f.get("analysis") == "SCREENED"
        }
        for entry in m["files"]:
            if (entry["dataset"], entry["name"]) in covered:
                continue
            if entry["status"] in ("FETCH_FAILED", "PARSE_FAILED", "REJECTED"):
                print(
                    entry["dataset"],
                    entry["name"],
                    entry.get("error") or label(entry["status"]),
                )
        print(
            "本轮获取或核验存在缺口。请在下一轮补充可访问链接或全部相关原始表、分组键、图号对应关系及分析输出。"
        )
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
