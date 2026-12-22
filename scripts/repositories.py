"""Public repository discovery. Metadata and neutral tabular files only."""

import json, re
from urllib.parse import urlsplit, unquote, quote, urljoin, urlencode
from bs4 import BeautifulSoup

TABLE = re.compile(r"\.(?:xlsx|csv|tsv|zip|csv\.gz|tsv\.gz)$", re.I)
DOI = re.compile(r"10\.\d{4,9}/[-._;()/:a-z0-9]+", re.I)
PATTERNS = {
    "Zenodo": r"(?:10\.5281/zenodo\.|zenodo\.org/records?/)(\d+)",
    "Figshare": r"(?:10\.\d{4,9}/(?:[\w.-]+\.)?figshare\.|(?:[\w.-]+\.)?figshare\.com/articles/(?:[^/\s]+/)*?)(\d{4,})(?:\.v(\d+)|/(\d+))?",
    "Dryad": r"(10\.5061/dryad\.[\w-]+)",
    "Mendeley": r"(?:10\.17632/|data\.mendeley\.com/datasets/)([a-z0-9]{8,14})(?:[./](\d+))?",
    "OSF": r"(?:osf\.io/|10\.17605/osf\.io/)([a-z0-9]{5,8})\b",
    "GitHub": r"github\.com/([\w.-]+/[\w.-]+(?:/(?:tree|blob)/[\w./%+-]+)?)",
    "GEO": r"\b(GSE\d{3,})\b",
    "SRA": r"\b((?:[SED]R[PRX]|PRJ(?:NA|EB|DB))\d{3,})\b",
    "PRIDE": r"\b(PXD\d{5,})\b",
    "EGA": r"\b(EGA[SD]\d+)\b",
    "dbGaP": r"\b(phs\d{6,})\b",
}


def ids(text):
    result = []
    for db, pattern in PATTERNS.items():
        for m in re.finditer(pattern, unquote(text), re.I):
            key = m[1].rstrip("./")
            if db == "GitHub":
                key = re.sub(r"\.git$", "", key)
            elif db in ("Mendeley", "Figshare"):
                v = next((x for x in m.groups()[1:] if x), None)
                key = key.lower() + ("." + v if v else "")
            elif db in ("GEO", "SRA", "PRIDE", "EGA"):
                key = key.upper()
            else:
                key = key.lower()
            if (db, key) not in result:
                result.append((db, key))
    return result


def availability(html):
    soup = BeautifulSoup(html, "html.parser")
    # Restrict extraction to the article data statement, including cited data DOIs.
    chunks = []
    for tag in soup.find_all(["h2", "h3", "section", "div"]):
        heading = tag.get("data-title", "") or (
            tag.get_text(" ", strip=True) if tag.name in ("h2", "h3") else ""
        )
        if not re.match(
            r"^(?:availability of data|data (?:and code |and materials )?availability|data accessibility|数据可用性)",
            heading,
            re.I,
        ):
            continue
        node = (
            tag
            if tag.name in ("section", "div")
            else tag.find_parent("section") or tag.parent
        )
        chunks.append(node.get_text(" ", strip=True))
        for a in node.select("a[href]"):
            href = a["href"]
            if "#" in href:
                ref = soup.find(id=href.split("#")[-1])
                if ref and re.match(r"ref[-_]", ref.get("id", ""), re.I):
                    chunks.extend(b["href"] for b in ref.select('a[href*="doi.org/"]'))
            if href.startswith("https://"):
                chunks.append(href)
    return "\n".join(dict.fromkeys(chunks))


def related(doi, read):
    url = "https://api.datacite.org/dois?" + urlencode(
        {"query": "relatedIdentifiers.relatedIdentifier:" + doi, "page[size]": 25}
    )
    d = read(url)
    for item in d["data"]:
        a = item["attributes"]
        if a.get("types", {}).get("resourceTypeGeneral") != "Dataset":
            continue
        if any(
            str(x.get("relatedIdentifier", "")).lower() == doi.lower()
            and x.get("relationType")
            in (
                "IsSupplementTo",
                "IsSourceOf",
                "IsPartOf",
                "IsDocumentedBy",
                "IsDescribedBy",
            )
            for x in a.get("relatedIdentifiers", [])
        ):
            yield item["id"]


def file(name, url, size=None, checksum=None):
    return dict(
        name=name,
        url=url,
        size=int(size) if str(size).isdigit() else None,
        checksum=checksum,
    )


def resolve(db, key, get):
    """Resolve fixed provider endpoints. Never load repository code."""
    files = []
    notes = []

    def read(url):
        return json.loads(get(url))

    def add(*args):
        files.append(file(*args))

    if db in ("EGA", "dbGaP"):
        return [], ["CONTROLLED"]
    if db == "Zenodo":
        d = read("https://zenodo.org/api/records/" + key)
        if d.get("access", {}).get("files") == "restricted":
            return [], ["CONTROLLED"]
        for f in d.get("files", []):
            add(
                f["key"],
                f["links"].get("content") or f["links"]["self"],
                f.get("size"),
                f.get("checksum"),
            )
    elif db == "Figshare":
        ident, _, v = key.partition(".")
        url = (
            "https://api.figshare.com/v2/articles/"
            + ident
            + ("/versions/" + v if v else "")
        )
        d = read(url)
        for f in d.get("files", []):
            add(
                f["name"],
                f["downloadUrl"] if "downloadUrl" in f else f["download_url"],
                f.get("size"),
                "md5:" + f["computed_md5"] if f.get("computed_md5") else None,
            )
    elif db == "Dryad":
        root = "https://datadryad.org"
        d = read(root + "/api/v2/datasets/" + quote("doi:" + key, safe=""))
        url = urljoin(root, d["_links"]["stash:version"]["href"] + "/files")
        for _ in range(5):
            d = read(url)
            for f in d["_embedded"]["stash:files"]:
                add(
                    f["path"],
                    urljoin(root, f["_links"]["stash:download"]["href"]),
                    f.get("size"),
                    (
                        f.get("digestType", "md5") + ":" + f["digest"]
                        if f.get("digest")
                        else None
                    ),
                )
            url = d["_links"].get("next", {}).get("href")
            if not url:
                break
            url = urljoin(root, url)
        else:
            notes.append("PAGE_LIMIT")
    elif db == "Mendeley":
        ident, _, v = key.partition(".")
        root = "https://data.mendeley.com/public-api/datasets/" + ident
        if not v:
            notes.append("VERSION_UNSPECIFIED")
        pending = ["root"]
        for _ in range(12):
            if not pending:
                break
            url = (
                root
                + "/files?"
                + urlencode(dict(version=v or "latest", folder_id=pending.pop(0)))
            )
            for f in read(url):
                if not f.get("content_details"):
                    pending.append(f["id"])
                    continue
                c = f["content_details"]
                add(
                    f["filename"],
                    c["download_url"],
                    c.get("size"),
                    "sha256:" + c["sha256_hash"] if c.get("sha256_hash") else None,
                )
        if pending:
            notes.append("PAGE_LIMIT")
    elif db == "GitHub":
        owner, repo, *rest = key.split("/")
        root = f"https://api.github.com/repos/{owner}/{repo}"
        if rest:
            if len(rest) < 2:
                raise ValueError("missing ref")
            ref = rest[1]
            pending = ["/".join(rest[2:])]
        else:
            ref = read(root)["default_branch"]
            pending = [""]
        for _ in range(12):
            if not pending:
                break
            path = pending.pop(0)
            listing = read(
                root
                + "/contents/"
                + quote(path, safe="/")
                + "?"
                + urlencode(dict(ref=ref))
            )
            if isinstance(listing, dict):
                listing = [listing]
            if len(listing) >= 1000:
                notes.append("TRUNCATED")
            for f in listing:
                if f["type"] == "dir":
                    pending.append(f["path"])
                elif f["type"] == "file" and f.get("download_url"):
                    add(
                        f["path"],
                        f["download_url"],
                        f.get("size"),
                        "gitsha1:" + f["sha"] if f.get("sha") else None,
                    )
        if pending:
            notes.append("PAGE_LIMIT")
    elif db == "OSF":
        pending = [f"https://api.osf.io/v2/nodes/{key}/files/osfstorage/"]
        for _ in range(12):
            if not pending:
                break
            d = read(pending.pop(0))
            if d["links"].get("next"):
                pending.append(d["links"]["next"])
            for f in d["data"]:
                a = f["attributes"]
                if a["kind"] == "folder":
                    pending.append(
                        f["relationships"]["files"]["links"]["related"]["href"]
                    )
                else:
                    sha = (a.get("extra") or {}).get("hashes", {}).get("sha256")
                    add(
                        a.get("materialized_path") or a["name"],
                        f["links"]["download"],
                        a.get("size"),
                        "sha256:" + sha if sha else None,
                    )
        if pending:
            notes.append("PAGE_LIMIT")
    elif db == "GEO":
        base = (
            "https://ftp.ncbi.nlm.nih.gov/geo/series/" + key[:-3] + "nnn/" + key + "/"
        )
        for folder in ("suppl/", "matrix/"):
            try:
                url = base + folder
                for a in BeautifulSoup(get(url), "html.parser").select("a[href]"):
                    name = a["href"]
                    if name.startswith(key) and "/" not in name:
                        add(name, urljoin(url, name))
            except Exception as exc:
                notes.append(
                    "LIST_FAILED "
                    + folder
                    + " "
                    + (
                        "HTTP " + str(exc.code)
                        if hasattr(exc, "code")
                        else type(exc).__name__
                    )
                )
    elif db == "SRA":
        u = "https://www.ebi.ac.uk/ena/portal/api/filereport?" + urlencode(
            dict(
                accession=key,
                result="read_run",
                fields="run_accession,fastq_bytes",
                limit=100,
                format="json",
            )
        )
        runs = read(u)
        for r in runs:
            n = sum(
                int(s) for s in (r.get("fastq_bytes") or "").split(";") if s.isdigit()
            )
            add(
                r["run_accession"] + ".fastq",
                "https://www.ebi.ac.uk/ena/browser/view/" + r["run_accession"],
                n or None,
            )
        notes.append("RUN_METADATA_ONLY")
        if len(runs) == 100:
            notes.append("PAGE_LIMIT")
    elif db == "PRIDE":
        for page in range(5):
            data = read(
                f"https://www.ebi.ac.uk/pride/ws/archive/v2/projects/{key}/files?pageSize=100&page={page}"
            )
            for f in data:
                u = next(
                    (
                        l["value"]
                        for l in f.get("publicFileLocations", [])
                        if l["value"].startswith(("ftp://", "https://"))
                    ),
                    None,
                )
                if u:
                    add(
                        f["fileName"],
                        u.replace("ftp://", "https://"),
                        f.get("fileSizeBytes"),
                        (
                            "sha1:" + f["checksum"]
                            if len(f.get("checksum") or "") == 40
                            else None
                        ),
                    )
            if len(data) < 100:
                break
        else:
            notes.append("PAGE_LIMIT")
    else:
        raise ValueError("unknown provider")
    if not files:
        notes.append("NO_FILES")
    return files, notes
