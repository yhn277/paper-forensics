"""Optional OpenCV worker for spatial inspection of eligible ORB pairs only."""

import argparse
import hashlib
import json
from pathlib import Path

import cv2 as cv
import numpy as np


def inspect_pair(a, b, mirror=False, boxes=((), ())):
    """Mask rectangles use original pixel coordinates. Return points in that frame."""
    cv.setRNGSeed(42)
    orb = cv.ORB_create(nfeatures=500)
    features = []
    for i, im in enumerate((a, b)):
        h, w = im.shape[:2]
        mask = np.full((h, w), 255, np.uint8)
        for x, y, r, t in boxes[i]:
            if not (0 <= x < r <= w and 0 <= y < t <= h):
                raise ValueError("mask outside image")
            mask[y:t, x:r] = 0
        if i and mirror:
            im, mask = cv.flip(im, 1), cv.flip(mask, 1)
        features.append(orb.detectAndCompute(im, mask))
    (ka, da), (kb, db) = features
    result = dict(kp=[len(ka), len(kb)], mirror=mirror, masks=boxes)
    if min(result["kp"]) < 50 or max(result["kp"]) >= 500:
        return dict(result, status="KP_GUARD"), None

    def good(x, y):
        matcher = cv.BFMatcher(cv.NORM_HAMMING)
        return {
            (m.queryIdx, m.trainIdx)
            for m, n in matcher.knnMatch(x, y, k=2)
            if m.distance < 0.75 * n.distance
        }

    pairs = sorted(good(da, db) & {(j, i) for i, j in good(db, da)})
    pts = np.float32([[ka[i].pt, kb[j].pt] for i, j in pairs]).reshape(-1, 2, 2)
    flags = np.zeros(len(pts), bool)
    status = "TOO_FEW_POINTS"
    if len(pts) >= 4:
        matrix, keep = cv.estimateAffinePartial2D(
            pts[:, 0].copy(),
            pts[:, 1].copy(),
            method=cv.RANSAC,
            ransacReprojThreshold=3,
        )
        if matrix is not None and np.isfinite(matrix).all():
            flags = keep.ravel().astype(bool)
            status = "REVIEW" if flags.sum() >= 4 else "WEAK_GEOMETRY"
        else:
            status = "NO_MODEL"
    if mirror:
        pts[:, 1, 0] = b.shape[1] - 1 - pts[:, 1, 0]
    w = a.shape[1] + 24
    canvas = np.full((max(len(a), len(b)), w + b.shape[1], 3), 245, np.uint8)
    canvas[: len(a), : a.shape[1]] = a
    canvas[: len(b), w:] = b
    for index in np.argsort(flags):
        x, y = np.rint(pts[index]).astype(int)
        color = (60, 220, 45) if flags[index] else (0, 135, 255)
        u, v = tuple(x), tuple(y + [w, 0])
        cv.line(canvas, u, v, color, 1, cv.LINE_AA)
        for loc in (u, v):
            cv.circle(canvas, loc, 3, color, -1)
    return (
        dict(
            result,
            status=status,
            mutual=len(pts),
            inliers=int(flags.sum()),
            points=pts.tolist(),
            inlier_mask=flags.tolist(),
        ),
        canvas,
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ledger", type=Path)
    ap.add_argument("out", type=Path)
    args = ap.parse_args()
    base = args.ledger.resolve().parent
    if args.out.exists() or args.out.resolve().parent != base:
        ap.error("choose a new ledger beside the input")
    ledger = json.loads(args.ledger.read_text("utf8"))
    folder = base / (args.out.stem + "_plots")
    folder.mkdir(exist_ok=False)
    ok = bad = 0
    for i, item in enumerate(ledger.get("candidates", [])):
        pair = item.get("pair") or {}
        if item.get("slot") != "image.geometric" or not pair:
            continue
        item.pop("spatial", None)
        aux = pair.get("aux", {})
        if (
            item.get("guard_status", "OK") != "OK"
            or item.get("kp_status", "OK") != "OK"
            or pair.get("src") != "orb_batch"
            or aux.get("orient") not in ("same", "mirror")
            or not all(
                isinstance(aux.get(k), int) and 50 <= aux[k] < 500
                for k in ("kp_a", "kp_b")
            )
        ):
            item["spatial"] = {"status": "INELIGIBLE"}
            bad += 1
            continue
        try:
            paths = [(base / pair[k]["path"]).resolve() for k in "ab"]
            if not all(p.is_relative_to(base) for p in paths):
                raise ValueError("panels must be inside run directory")
            raw = [p.read_bytes() for p in paths]
            imgs = [
                cv.imdecode(np.frombuffer(x, np.uint8), cv.IMREAD_COLOR) for x in raw
            ]
            if any(im is None for im in imgs):
                raise ValueError("unreadable image")
            data, canvas = inspect_pair(
                *imgs, aux["orient"] == "mirror", item.get("mask_boxes", [[], []])
            )
            data.update(
                sha256=[hashlib.sha256(x).hexdigest() for x in raw],
                opencv=cv.__version__,
            )
            if canvas is not None:
                target = folder / f"pair-{i+1}.png"
                target.write_bytes(cv.imencode(".png", canvas)[1].tobytes())
                data["plot"] = target.relative_to(base).as_posix()
                ok += 1
            else:
                bad += 1
            item["spatial"] = data
        except (cv.error, OSError, KeyError, TypeError, ValueError, IndexError) as exc:
            bad += 1
            item["spatial"] = dict(status="LOAD_FAILED", reason=str(exc))
    ledger["spatial_run"] = dict(
        processed=ok,
        skipped=bad,
        status="PARTIAL" if bad else "OK" if ok else "NO_INPUT",
    )
    args.out.write_text(json.dumps(ledger, ensure_ascii=False, indent=2), "utf8")
    return 0 if ok and not bad else 3


if __name__ == "__main__":
    raise SystemExit(main())
