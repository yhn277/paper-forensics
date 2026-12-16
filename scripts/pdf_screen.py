"""Independent local PDF screening. Does not produce a full forensic ledger."""
import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import pypdfium2 as pdfium
from pypdfium2.raw import FPDF_PAGEOBJ_IMAGE

CAP = re.compile(r'(?im)^\s*(?:figure|fig\.?)\s+(S?\d+)[.:|]\s+')
REF = re.compile(r'(?i)\b(?:figures?|figs?\.?)\s+(S?\d+)')
DPI = 300


def extract(pdf, root):
    pages = []
    doc = pdfium.PdfDocument(pdf)
    for n, page in enumerate(doc, 1):
        text = page.get_textpage().get_text_bounded()
        labels = [m[1].upper() for m in CAP.finditer(text)]
        refs = [m[1].upper() for m in REF.finditer(CAP.sub('', text))]
        row = dict(page=n, chars=len(text.strip()), captions=labels, mentions=refs,
                   accessions=sorted(set(re.findall(r'\bGSE\d+\b', text))), objects=0, crops=0)
        pages.append(row)
        boxes = set()
        bitmap = None
        for obj in page.get_objects(filter=[FPDF_PAGEOBJ_IMAGE], max_depth=12):
            row['objects'] += 1
            if page.get_rotation() or page.get_bbox()[:2] != (0, 0):
                row['geometry_skipped'] = True
                continue
            x, y, right, top = obj.get_bounds()
            parent = obj.container
            while parent is not None:
                x, y, right, top = parent.get_matrix().on_rect(x, y, right, top)
                parent = parent.container
            w, h = page.get_size()
            box = tuple(round(v * DPI / 72) for v in
                        (max(0,x), max(0,h-top), min(w,right), min(h,h-y)))
            l, t, r, b = box
            if min(r-l, b-t) < 32 or box in boxes:
                continue
            boxes.add(box)
            if bitmap is None:
                bitmap = page.render(scale=DPI / 72)
                im = bitmap.to_pil()
            folder = root / 'panels' / f'P{n}'
            folder.mkdir(parents=True, exist_ok=True)
            name = f'P{n}_p{n}_panel_{len(boxes)}_y{t}-{b}_x{l}-{r}.png'
            im.crop(box).save(folder / name, compress_level=1)
        row['crops'] = len(boxes)
        if bitmap is not None:
            im.close()
            bitmap.close()
        page.close()
    doc.close()
    return pages


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('pdf', type=Path)
    ap.add_argument('out', type=Path, help='new directory')
    args = ap.parse_args()
    root = args.out.resolve()
    digest = hashlib.sha256(args.pdf.read_bytes()).hexdigest()
    root.mkdir(parents=True, exist_ok=False)
    pages = extract(args.pdf, root)
    labels = {s for p in pages for s in p['captions']}
    refs = {s for p in pages for s in p['mentions']}
    cmd = [sys.executable, str(Path(__file__).with_name('image_scan.py')),
           '--run-dir', str(root), '--cap', '1000']
    result = subprocess.run(cmd, capture_output=True, encoding='utf8', errors='replace')
    scan = {}
    if result.returncode == 0:
        scan = json.loads((root / 'work/image_scan.json').read_text('utf8'))
    meta = dict(sha256=digest, dpi=DPI, pages=pages, unmatched=sorted(refs-labels),
                no_direct_mention=sorted(labels-refs), scan=scan, exit_code=result.returncode,
                stdout=result.stdout, stderr=result.stderr, findings=[],
                scope='page groups, raster bounds, direct figure labels only')
    (root / 'screen.json').write_text(json.dumps(meta, ensure_ascii=False, indent=2), 'utf8')
    from screen_html import render
    (root / 'screen.html').write_text(render(meta, root), 'utf8')
    print(result.stdout, result.stderr)
    return result.returncode


if __name__ == '__main__':
    sys.exit(main())

