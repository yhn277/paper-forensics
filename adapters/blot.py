"""Image-only comparison of declared regions. Never infer intent."""

import math, hashlib, re
from pathlib import Path
from functools import lru_cache
from itertools import combinations
import cv2 as cv
import numpy as np

LIMIT = 5000
SKIP = "UNRESOLVED"
MIN_RAW = 0.965
MIN_HP = 0.59


def crop(a, box):
    x, y, r, b = box
    if not all(type(v) == int for v in box) or not (
        0 <= x < r <= a.shape[1] and 0 <= y < b <= a.shape[0]
    ):
        raise ValueError("invalid ROI")
    return a[y:b, x:r]


def transforms(a):
    for name, view in [
        ("direct", a),
        ("horizontal", a[:, ::-1]),
        ("vertical", a[::-1]),
        ("180", a[::-1, ::-1]),
    ]:
        yield name, np.ascontiguousarray(view)


def hp(a):
    return a - cv.GaussianBlur(a, (0, 0), 1.1)


def corr(a, b):
    x = a - a.mean()
    y = b - b.mean()
    return float(np.sum(x * y) / max(1e-8, np.linalg.norm(x) * np.linalg.norm(y)))


def compare(a, b):
    """Match central patch then verify spatially distributed fine structure."""
    if min(*a.shape, *b.shape) < 24 or min(a.std(), b.std()) < 4:
        return dict(status=SKIP, reason="尺寸或灰度变化不足")
    if max(a.size, b.size) > 1000000:
        return dict(status=SKIP, reason="泳道区域过大")
    a = a.astype(np.float32)
    b = b.astype(np.float32)
    high = hp(b)
    best = None
    for flip, img in transforms(a):
        for k in (1, 0.85, 0.925, 1.075, 1.15):
            t = cv.resize(img, None, fx=k, fy=k)
            h, w = t.shape
            y, x = h // 5, w // 5
            ref = t[y : h - y, x : w - x]
            detail = hp(t)[y : h - y, x : w - x]
            h, w = ref.shape
            if (
                h > b.shape[0]
                or w > b.shape[1]
                or min(h, w) < 14
                or ref.std() < 4
                or detail.std() < 0.45
            ):
                continue
            raw = cv.matchTemplate(b, ref, cv.TM_CCOEFF_NORMED)
            tex = cv.matchTemplate(high, detail, cv.TM_CCOEFF_NORMED)
            _, score, _, (u, v) = cv.minMaxLoc(raw + 0.35 * tex)
            if best and best["score"] >= score:
                continue
            area = high[v : v + h, u : u + w]
            parts = [
                corr(
                    detail[j : j + h // 2, i : i + w // 2],
                    area[j : j + h // 2, i : i + w // 2],
                )
                for j in (0, h // 2)
                for i in (0, w // 2)
            ]
            good = (
                raw[v, u] >= MIN_RAW
                and tex[v, u] >= MIN_HP
                and sum(z > 0.25 for z in parts) >= 3
            )
            best = dict(
                status="REVIEW" if good else "NO_SIGNAL",
                score=score,
                raw=float(raw[v, u]),
                texture=float(tex[v, u]),
                quarters=parts,
                flip=flip,
                scale=k,
                target=[u, v, u + w, v + h],
                source_scaled=[x, y, x + w, y + h],
            )
    if best:
        # Smooth independent bands can share a broad correlation peak.
        # Require a local maximum in the Laplacian at the same displacement.
        z = dict(transforms(a))[best["flip"]]
        t = cv.resize(z, None, fx=best["scale"], fy=best["scale"])
        ref = crop(cv.Laplacian(t, cv.CV_32F), best["source_scaled"])
        target = cv.Laplacian(b, cv.CV_32F)
        l, top, r, end = best["target"]
        base = corr(ref, target[top:end, l:r])
        adjacent = [
            corr(ref, target[top + j : end + j, l + i : r + i])
            for i, j in ((1, 0), (-1, 0), (0, 1), (0, -1))
            if l + i >= 0
            and top + j >= 0
            and r + i <= b.shape[1]
            and end + j <= b.shape[0]
        ]
        best["peak_drop"] = base - sum(adjacent) / len(adjacent) if adjacent else None
        if best["status"] == "REVIEW" and (not adjacent or best["peak_drop"] < 0.12):
            best["status"] = "NO_SIGNAL"
            best["guard"] = "diffuse_peak"
    return best or dict(status=SKIP, reason="无可用细节或尺度不兼容")


def locate(panel, scan):
    """Find the published crop on a declared scan, in coordinates of that scan."""
    if panel.std() < 5 or min(panel.shape) < 10 or max(panel.size, scan.size) > 4000000:
        return dict(status=SKIP, reason="缺乏可定位纹理或尺寸超限")
    choices = []
    for flip, im in transforms(panel):
        for width in np.unique(
            np.rint(
                np.linspace(max(16, scan.shape[1] * 0.25), scan.shape[1], 61)
            ).astype(int)
        ):
            width = int(width)
            height = round(width * im.shape[0] / im.shape[1])
            if not 10 <= height <= scan.shape[0]:
                continue
            t = cv.resize(im, (width, height), interpolation=cv.INTER_LINEAR)
            if t.std() < 4:
                continue
            r = cv.matchTemplate(scan, t, cv.TM_CCOEFF_NORMED)
            for _ in range(2):
                _, m, _, (x, y) = cv.minMaxLoc(r)
                choices.append((m, flip, [x, y, x + width, y + height]))
                r[
                    max(0, y - height // 2) : y + height // 2 + 1,
                    max(0, x - width // 2) : x + width // 2 + 1,
                ] = -1
    if not choices:
        return dict(status=SKIP, reason="无兼容尺度")
    score, mode, box = max(choices)

    def other(box2):
        x, y, r, b = box
        u, v, s, t = box2
        inter = max(0, min(r, s) - max(x, u)) * max(0, min(b, t) - max(y, v))
        return inter < 0.45 * ((r - x) * (b - y) + (s - u) * (t - v) - inter)

    runner = max([m for m, f, b in choices if other(b)], default=-1)
    return dict(
        status="LOCATED" if score >= 0.88 and score - runner >= 0.05 else SKIP,
        ncc=score,
        flip=mode,
        box=box,
        alternative=runner,
    )


def density(im, region):
    roi = crop(im, region["signal"])
    bg = crop(im, region["background"])
    if overlap(region["signal"], region["background"]):
        raise ValueError("背景与测量区重叠")
    if (
        min(roi.size, bg.size) < 25
        or max(np.mean((x == 0) | (x == 255)) for x in (roi, bg)) > 0.05
    ):
        raise ValueError("面积不足或灰度截断")
    value = float((np.median(bg) - roi.astype(float)).sum())
    if value <= 0:
        raise ValueError("无正的暗带积分")
    return value


def overlap(a, b):
    return max(a[0], b[0]) < min(a[2], b[2]) and max(a[1], b[1]) < min(a[3], b[3])


def run(root, plan, out):
    root = root.resolve()
    out.mkdir(exist_ok=True, parents=True)
    sources = {}
    rows = []
    gaps = []
    regions = {}
    hits = []
    traces = []
    metrics = []
    skipped = []
    blocked = 0
    count = 0

    def local(name):
        path = (root / name).resolve()
        if (
            not path.is_relative_to(root)
            or not path.is_file()
            or path.stat().st_size > 256 * 1024**2
        ):
            raise ValueError("文件不可用或超限")
        if name not in sources:
            sources[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        return path

    @lru_cache(maxsize=12)
    def load(name, page, index):
        path = local(name)
        if path.suffix.lower() == ".pdf":
            import fitz

            with fitz.open(path) as doc:
                if type(page) != int or not 1 <= page <= len(doc):
                    raise ValueError("invalid page")
                pg = doc[page - 1]
                if index is not None:
                    info = pg.get_image_info(xrefs=True)
                    if not 0 <= index < len(info) or not info[index]["xref"]:
                        raise ValueError("invalid embedded image")
                    x = info[index]
                    if x["width"] * x["height"] > 24000000:
                        raise ValueError("oversize scan")
                    pix = fitz.Pixmap(doc, x["xref"])
                    if pix.alpha:
                        pix = fitz.Pixmap(pix, 0)
                    pix = fitz.Pixmap(fitz.csGRAY, pix)
                else:
                    if pg.rect.get_area() * 9 > 24000000:
                        raise ValueError("oversize page")
                    pix = pg.get_pixmap(
                        matrix=fitz.Matrix(3, 3), colorspace=fitz.csGRAY
                    )
                return np.frombuffer(pix.samples, np.uint8).reshape(
                    pix.height, pix.width
                )
        from PIL import Image

        with Image.open(path) as im:
            if im.width * im.height > 24000000 or im.mode not in ("L", "RGB", "RGBA"):
                raise ValueError("需要 8 位图像")
            return np.asarray(im.convert("L"))

    def get(item):
        return load(item["file"], item.get("page"), item.get("index"))

    def save(a):
        data = cv.imencode(".png", a)[1].tobytes()
        file = out / (hashlib.sha256(data).hexdigest() + ".png")
        file.write_bytes(data)
        return str(file.relative_to(root).as_posix())

    for row in plan["strips"]:
        name = row["id"]
        if name in regions:
            raise ValueError("duplicate strip id")
        try:
            src = get(row)
            boxes = row["lanes"]
            if not boxes or any(overlap(a, b) for a, b in combinations(boxes, 2)):
                raise ValueError("泳道缺失或重叠")
            for box in boxes:
                crop(src, box)
            regions[name] = row
            rows.append(dict(id=name, count=len(boxes), shape=list(src.shape)))
            if "published" in row:
                pub = row["published"]
                small = crop(get(pub), pub["box"])
                m = locate(small, src)
                if m["status"] != "LOCATED":
                    gaps.append([name, "无法唯一回溯，需核对原图坐标与长宽比"])
                traces.append(dict(id=name, **m))
        except Exception as e:
            gaps.append([name, str(e)])

    def pairs():
        for name, row in regions.items():
            for i, j in combinations(range(len(row["lanes"])), 2):
                yield name, i, name, j
        for a, b in plan.get("cross", []):
            if a == b or a not in regions or b not in regions:
                gaps.append([str((a, b)), "跨图配对不可用"])
                continue
            for i in range(len(regions[a]["lanes"])):
                for j in range(len(regions[b]["lanes"])):
                    yield a, i, b, j

    for a, i, b, j in pairs():
        if count >= LIMIT:
            gaps.append(["cap", "超过比较上限"])
            break
        count += 1
        left, right = regions[a], regions[b]
        x, y = left["lanes"][i], right["lanes"][j]
        if all(
            left.get(k) == right.get(k) for k in ["file", "page", "index"]
        ) and overlap(x, y):
            skipped.append([a, i, b, j, "同一图像重叠区域"])
            continue
        first, second = crop(get(left), x), crop(get(right), y)
        match = compare(first, second)
        if match.get("guard"):
            blocked += 1
        if match["status"] == SKIP:
            skipped.append([a, i, b, j, match["reason"]])
        elif match["status"] == "REVIEW":
            hits.append(
                dict(
                    a=a,
                    b=b,
                    lanes=[i + 1, j + 1],
                    boxes=[x, y],
                    images=[save(first), save(second)],
                    **match
                )
            )
    for m in plan.get("density", []):
        try:
            import openpyxl, zipfile

            if not m.get("basis") or not m.get("linear"):
                raise ValueError("缺少线性曝光或定量依据")
            file = local(m["file"])
            with zipfile.ZipFile(file) as z:
                if sum(x.file_size for x in z.infolist()) > 128 * 1024**2:
                    raise ValueError("workbook limit")
            wb = openpyxl.load_workbook(
                file, read_only=True, data_only=True, keep_links=False
            )
            try:
                ws = wb[m["sheet"]]
                values = []
                reported = []
                for obs in m["observations"]:

                    def measure(key):
                        r = obs[key]
                        return density(get(regions[r["id"]]), r)

                    num = measure("band")
                    den = measure("control") if "control" in obs else 1
                    values.append(num / den)
                    if not re.fullmatch(r"[A-Z]{1,3}[1-9]\d{0,6}", obs["cell"]):
                        raise ValueError("invalid cell")
                    value = ws[obs["cell"]].value
                    if type(value) not in (float, int) or not math.isfinite(value):
                        raise ValueError("无有效数值")
                    reported.append(value)
            finally:
                wb.close()
            if len(values) < 3:
                raise ValueError("至少需三条对应记录")
            baseline = m.get("reference")
            if baseline is not None:
                if not 1 <= baseline <= len(values):
                    raise ValueError("invalid reference")
                values = [x / values[baseline - 1] for x in values]
            tol = m["tolerance"]
            if not math.isfinite(tol) or tol < 0:
                raise ValueError("invalid tolerance")
            bad = [
                o["cell"]
                for x, y, o in zip(values, reported, m["observations"])
                if abs(x - y) > tol
            ]
            metrics.append(
                dict(
                    id=m["id"],
                    computed=values,
                    reported=reported,
                    outside=bad,
                    status="REVIEW" if bad else "COMPATIBLE",
                )
            )
        except Exception as e:
            gaps.append([m["id"], str(e)])
    if not plan.get("density"):
        gaps.append(["density", "未提供线性灰度与源表对应关系"])
    if not traces:
        gaps.append(["trace", "缺少发表图与扫描件配对"])
    return dict(
        status="PARTIAL" if gaps or skipped or not count else "OK",
        sources=sources,
        strips=rows,
        compared=count - len(skipped),
        diffuse_peaks=blocked,
        skipped=skipped,
        hits=hits,
        traces=traces,
        density=metrics,
        gaps=gaps,
        findings=[],
    )
