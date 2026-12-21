"""Validate reviewed page assignments against pdftotext -bbox. Never infer neighbors."""

from pathlib import Path
import argparse
import json
import re
import xml.etree.ElementTree as ET


def check(bbox, reviewed):
    pages = ET.parse(bbox).findall(".//{*}page")
    rows = []
    used = set()
    for entry in reviewed:
        label = entry["figure"]
        if label in used or not re.fullmatch(r"S?\d+", label):
            raise ValueError("invalid or duplicate figure ID")
        used.add(label)
        index = entry["image_page"]
        captions = entry["caption_pages"]
        if not captions or not all(
            isinstance(p, int) and 1 <= p <= len(pages) for p in [index, *captions]
        ):
            raise ValueError("page outside PDF")
        page = pages[captions[0] - 1]
        text = " ".join(w.text or "" for w in page.findall(".//{*}word"))
        match = re.search(
            r"\b(?:Figure|Fig\.)\s+" + re.escape(label) + r"\.(?!\d)", text
        )
        rows.append(
            dict(
                entry,
                caption_label_present=bool(match),
                cross_page=index != captions[0],
            )
        )
    return dict(
        status=(
            "OK"
            if rows and all(r["caption_label_present"] for r in rows)
            else "PARTIAL"
        ),
        scope="Only caption start labels checked. Image pages and continuations are manual.",
        rows=rows,
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    for name in ("bbox", "map", "out"):
        ap.add_argument(name, type=Path)
    args = ap.parse_args()
    result = check(args.bbox, json.loads(args.map.read_text("utf8")))
    with args.out.open("x", encoding="utf8") as out:
        json.dump(result, out, ensure_ascii=False, indent=2)
    raise SystemExit(0 if result["status"] == "OK" else 3)
