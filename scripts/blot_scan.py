"""Dispatch declared image-only audits. All results are unconfirmed."""

from pathlib import Path
import argparse, json, sys, hashlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from adapters.blot import run


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-dir", type=Path, required=True)
    ap.add_argument("--manifest", type=Path, required=True)
    a = ap.parse_args()
    root = a.run_dir.resolve()
    raw = a.manifest.read_bytes()
    plan = json.loads(raw.decode("utf-8-sig"))
    d = run(root, plan, root / "work" / "blot")
    d["manifest_sha256"] = hashlib.sha256(raw).hexdigest()
    d["mapping"] = plan
    (root / "work" / "blot.json").write_text(
        json.dumps(d, ensure_ascii=False, indent=1, allow_nan=False), "utf8"
    )
    print(
        d["status"],
        d["compared"],
        "pairs",
        len(d["hits"]),
        "L1",
        len(d["traces"]),
        "traces",
    )
    return 0 if d["status"] == "OK" else 3


if __name__ == "__main__":
    sys.exit(main())
