"""Dispatch the table adapter and preserve coverage even on incomplete runs."""

import argparse, json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from adapters.table_audit import scan, magnitude_log


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-dir", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--magnitude-log", type=Path)
    ap.add_argument("--precision-csv", type=Path)
    args = ap.parse_args()
    root = args.run_dir / "source_data"
    files = sorted(
        f
        for f in root.glob("*")
        if f.is_file() and f.suffix.lower() in (".xlsx", ".csv", ".tsv", ".zip")
    )
    if args.precision_csv:
        args.precision_csv.parent.mkdir(exist_ok=True, parents=True)
    index = root / "source_data_index.json"
    manifest = json.loads(index.read_text("utf8")) if index.exists() else {}
    groups = {
        i["file"]: i["dataset"]
        for i in manifest.get("files", [])
        if i.get("file") and i.get("dataset")
    }
    data = scan(files, args.precision_csv, groups)
    if index.exists():
        data["download_status"] = json.loads(index.read_text("utf8")).get("status")
        if data["download_status"] != "PARSED" and data["status"] == "OK":
            data["status"] = "PARTIAL"
    if args.magnitude_log:
        data["magnitude"] = magnitude_log(args.magnitude_log)
    args.out.parent.mkdir(exist_ok=True, parents=True)
    args.out.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf8")
    print(data["status"], data["coverage"], "L1", data["n_hits"])
    return 0 if data["status"] == "OK" else 3


if __name__ == "__main__":
    sys.exit(main())
