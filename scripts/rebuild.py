"""Run the panel audit. The manifest is local curated data, never executable R."""

import argparse, json, sys
from pathlib import Path
from check_env import _find_rscript

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from adapters.reconstruct import run, digest


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-dir", type=Path, required=True)
    ap.add_argument("--manifest", type=Path)
    ap.add_argument("--pdf", type=Path)
    ap.add_argument("--rscript")
    args = ap.parse_args()
    root = args.run_dir
    out = root / "work"
    out.mkdir(exist_ok=True, parents=True)
    if not args.manifest:
        doc = json.loads((out / "source_scan.json").read_text("utf8"))
        panels = []
        for row in doc["inventory"]:
            panels.append(
                dict(
                    panel=row["sheet"],
                    file=row["file"],
                    sheet=row["sheet"],
                    candidates=[
                        x["range"] for x in row["columns"] if x["role"] == "measurement"
                    ],
                    missing="待核对图号、独立样本、单位及检验设计",
                )
            )
        (out / "panel-draft.json").write_text(
            json.dumps(dict(expected=[], panels=panels), ensure_ascii=False, indent=2),
            "utf8",
        )
        return 3
    plan = json.loads(args.manifest.read_text("utf-8-sig"))
    result = run(root / "source_data", plan, args.pdf, args.rscript or _find_rscript())
    result["manifest_sha256"] = digest(args.manifest)
    (out / "rebuild.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False), "utf8"
    )
    print(
        result["status"],
        len(result["panels"]),
        sum(bool(p["signals"]) for p in result["panels"]),
        "L1",
    )
    return 0 if result["status"] == "OK" else 3


if __name__ == "__main__":
    sys.exit(main())
