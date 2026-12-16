"""Run submission-audit twice, preserving text, diagnostics and exit codes."""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

import check_env


def normalize(text):
    # Keep the range on the same figure. Never rewrite cross-figure ranges.
    text = re.sub(r"\b(S?\d+)([A-Z])\s*[-–]\s*\1([A-Z])\b", r"\1\2–\3", text)
    return re.sub(r"\b(Figures?|Figs?\.)[ \t]+S(?=\d)", r"Supplementary \1 ", text)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("text", type=Path)
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--tool", type=Path)
    args = ap.parse_args()
    tool = args.tool or next((a["path"] for a in check_env.resolve_paths()["assets"]
                             if a["id"] == "SA.check_figure_refs" and a["exists"]), None)
    if not tool or not tool.is_file():
        ap.error("missing SA.check_figure_refs")
    raw = args.text.read_text("utf-8-sig")
    out = args.out_dir
    out.mkdir(parents=True, exist_ok=False)
    normalized = normalize(raw)
    (out / "normalized.txt").write_text(normalized, "utf-8")
    results = {}
    for label, path in [("raw", args.text), ("normalized", out / "normalized.txt")]:
        r = subprocess.run([sys.executable, str(tool), str(path)], capture_output=True,
                           text=True, encoding="utf-8", errors="replace")
        (out / (label + ".stdout.txt")).write_text(r.stdout, "utf-8")
        (out / (label + ".stderr.txt")).write_text(r.stderr, "utf-8")
        labels = re.findall(r"^(?:Supplementary |Extended Data )?Fig\. \d+(?=:)", r.stdout, re.M)
        results[label] = dict(exit_code=r.returncode, labels=labels,
                              warnings=len(re.findall(r"(?im)^warning:", r.stderr + "\n" + r.stdout)))
    state = "OK" if all(v["labels"] and not v["warnings"] and v["exit_code"] == 0
                        for v in results.values()) else "PARTIAL"
    if not any(v["labels"] for v in results.values()):
        state = "NO_INPUT"
    record = dict(status=state, passes=results, manual_caption_check=True,
                  changed=raw != normalized, scope="Label collection only")
    (out / "status.json").write_text(json.dumps(record, indent=2), "utf-8")
    print(state, "原文与规范化结果均已保存，需人工对照图注。")
    return {"OK": 0, "PARTIAL": 3, "NO_INPUT": 2}[state]


if __name__ == "__main__":
    sys.exit(main())
