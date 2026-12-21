"""Local R bridge. Separate process state from evidence and extraction status."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import xml.etree.ElementTree as ET

from check_env import _find_rscript


def pages(path):
    if path.suffix.lower() == ".txt":
        return [path.read_text("utf-8-sig").replace("\f", " ")]
    if path.suffix.lower() != ".pdf":
        raise ValueError("expected PDF or UTF-8 TXT")
    raw = subprocess.run(
        ["pdftotext", "-bbox", str(path), "-"],
        timeout=150,
        capture_output=True,
        check=True,
    ).stdout
    root = ET.fromstring(raw)
    return [
        " ".join(w.text or "" for w in p.findall(".//{*}word"))
        for p in root.findall(".//{*}page")
    ]


def execute(a):
    exe = a.rscript or _find_rscript()
    if not exe:
        return dict(status="MISSING_ASSET", package="Rscript")
    with tempfile.TemporaryDirectory() as temp:
        source = a.input.resolve()
        if a.mode == "statcheck":
            texts = pages(source)
            source = Path(temp) / "pages.json"
            source.write_text(json.dumps(texts, ensure_ascii=False), "utf8")
        elif source.suffix.lower() not in (".csv", ".xlsx"):
            raise ValueError("expected CSV or XLSX")
        dest = Path(temp) / "r.json"
        worker = Path(__file__).resolve().parents[1] / "adapters" / "statistics.R"
        r = subprocess.run(
            [exe, "--vanilla", str(worker), a.mode, str(source), str(dest), a.sheet],
            capture_output=True,
            text=True,
            encoding="utf8",
            errors="replace",
            timeout=180,
        )
        if r.returncode or not dest.is_file():
            return dict(
                status="MISSING_ASSET" if "jsonlite" in r.stderr else "LOAD_FAILED",
                stderr=r.stderr,
            )
        result = json.loads(dest.read_text("utf8"))
        if a.mode == "statcheck":
            result["locator"] = (
                "pdf_page" if a.input.suffix.lower() == ".pdf" else "text_block"
            )
            result["n_pages_or_blocks"] = len(texts)
        return result


def main():
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=["statcheck", "design", "mixed", "meta"])
    p.add_argument("input", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--sheet", default="")
    p.add_argument("--rscript")
    a = p.parse_args()
    if a.out.exists():
        p.error("choose a new output")
    try:
        digest = hashlib.sha256(a.input.read_bytes()).hexdigest()
        result = execute(a)
        result.update(sha256=digest, sheet=a.sheet)
    except (OSError, ValueError, ET.ParseError, subprocess.SubprocessError) as e:
        result = dict(status="LOAD_FAILED", message=str(e))
    result.update(mode=a.mode, findings=[])
    result["execution_status"] = (
        "FAILED" if result["status"] in ("LOAD_FAILED", "MISSING_ASSET") else "OK"
    )
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with a.out.open("x", encoding="utf8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(result["status"])
    return 2 if result["execution_status"] == "FAILED" else 3


if __name__ == "__main__":
    raise SystemExit(main())
