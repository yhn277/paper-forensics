"""Map a curated panel manifest to PDF coordinates and explicit source cells."""

from pathlib import Path
import json, math, re, hashlib, subprocess, tempfile
from functools import lru_cache
from decimal import Decimal
import openpyxl, zipfile


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def p_agrees(p, claim):
    m = re.fullmatch(
        r"(<=|>=|<|>|=)(\d*\.?\d+(?:[Ee][+-]?\d+)?)",
        claim.replace(" ", "").replace("≤", "<=").replace("≥", ">="),
    )
    if not m:
        raise ValueError("invalid reported p")
    op, v = m.groups()
    t = Decimal(v)
    if op == "=" and v in ("0", "1"):
        return Decimal(str(p)) == t
    if not 0 <= t <= 1:
        raise ValueError("invalid probability")
    a = Decimal(str(p))
    return {
        "<": a < t,
        ">": a > t,
        "<=": a <= t,
        ">=": a >= t,
        "=": abs(a - t) <= Decimal(5).scaleb(t.as_tuple().exponent - 1),
    }[op]


def observed(paths, plot, groups, page=None):
    """Two linear tick anchors in PDF points. Extract filled circles or bars."""
    (y0, v0), (y1, v1) = plot["ticks"]
    if not y0 > y1 or v1 <= v0:
        raise ValueError("expected upright linear axis")
    scale = (v1 - v0) / (y0 - y1)
    tol = plot.get("tol_pt", 0.4)
    if not 0 < tol <= 2:
        raise ValueError("invalid tolerance")

    def val(y):
        return v0 + (y0 - y) * scale

    bands = plot["bands"]
    if (
        len(bands) != len(groups)
        or any(a >= b for a, b in bands)
        or any(b > c for (_, b), (c, _) in zip(bands, bands[1:]))
    ):
        raise ValueError("check x windows and order")
    result = []
    if plot.get("shape") == "raster_bars":
        import numpy as np

        pix = page.get_pixmap(alpha=False)
        im = np.frombuffer(pix.samples, dtype=np.uint8).reshape(
            pix.height, pix.width, pix.n
        )
        if y0 > pix.height or y1 < 0 or v0 != 0:
            raise ValueError("invalid bar axis")
    for left, right in bands:
        if plot.get("shape") == "raster_bars":
            if left < 0 or right > pix.width or right - left < 5:
                raise ValueError("invalid bar window")
            strip = im[math.ceil(y1) : round(y0), math.ceil(left) : int(right), :3]
            # Require support on both flanks to exclude caps and central points.
            width = max(2, strip.shape[1] // 4)
            ink = ((strip[:, :width].min(axis=2) < 235).mean(axis=1) > 0.5) & (
                (strip[:, -width:].min(axis=2) < 235).mean(axis=1) > 0.5
            )
            bottom = len(ink) - 2
            while bottom >= 0 and ink[bottom]:
                bottom -= 1
            if bottom < 0 or len(ink) - bottom < 5:
                result.append([])
            else:
                y = math.ceil(y1) + bottom + 1.5
                result.append([[(left + right) / 2, y, val(y)]])
            continue
        coords = []
        for path in paths:
            r = path["rect"]
            cx = (r.x0 + r.x1) / 2
            if path["fill"] is None or not left <= cx < right:
                continue
            if plot.get("shape", "points") == "points":
                if not (
                    0.5 <= r.width <= 12
                    and 0.8 <= r.height / r.width <= 1.2
                    and len(path["items"]) <= 6
                    and any(i[0] == "c" for i in path["items"])
                ):
                    continue
                y = (r.y0 + r.y1) / 2
            elif plot["shape"] == "bars":
                if abs(r.y1 - y0) > tol or r.width < 2 or r.height <= 0:
                    continue
                y = r.y0
            else:
                raise ValueError("unsupported shape")
            if y1 - tol <= y <= y0 + tol:
                coords.append([cx, y, val(y)])
        result.append(coords)
    return result, tol * scale, val


def pair_match(paths, plot, vals, val, tol):
    (a, b), (c, d) = plot["bands"]
    edges = []
    for path in paths:
        for item in path["items"]:
            if item[0] != "l":
                continue
            u, v = sorted(item[1:3], key=lambda pt: pt.x)
            if a <= u.x < b and c <= v.x < d:
                edges.append((val(u.y), val(v.y)))
    if not edges or len(edges) != len(vals[0]):
        return dict(status="UNRESOLVED", count=len(edges))
    from scipy.optimize import linear_sum_assignment

    cost = [[max(abs(i - x), abs(j - y)) for i, j in edges] for x, y in zip(*vals)]
    rows, cols = linear_sum_assignment([[int(z > tol) for z in row] for row in cost])
    bad = [int(i) for i, j in zip(rows, cols) if cost[i][j] > tol]
    return dict(status="REVIEW" if bad else "MATCH", unmatched=bad, edges=edges)


def extract(ws, addr):
    if not re.fullmatch(r"[A-Za-z]{1,3}[1-9][0-9]*:[A-Za-z]{1,3}[1-9][0-9]*", addr):
        raise ValueError("use bounded A1 range")
    x, y, u, v = openpyxl.utils.range_boundaries(addr)
    if (x != u and y != v) or x > u or y > v or u > ws.max_column or v > ws.max_row:
        raise ValueError("invalid or missing range " + addr)
    cells = list(ws[addr])
    if len(cells) == 1 and len(cells[0]) > 1:
        cells = [[c] for c in cells[0]]
    if not cells or any(len(r) != 1 for r in cells):
        raise ValueError("expected one column range")
    values = [r[0].value for r in cells]
    if not all(type(x) in (int, float) and math.isfinite(x) for x in values):
        raise ValueError("missing, text or uncached cell in " + addr)
    return values


def run(root, plan, pdf, rscript):
    @lru_cache(maxsize=4)
    def book(filename):
        if Path(filename).name != filename:
            raise ValueError("use local filename")
        f = root / filename
        if f.resolve().parent != root.resolve() or f.stat().st_size > 128 * 1024**2:
            raise ValueError("invalid file or size")
        with zipfile.ZipFile(f) as z:
            if sum(i.file_size for i in z.infolist()) > 128 * 1024**2:
                raise ValueError("expanded workbook limit")
        sources[filename] = digest(f)
        return openpyxl.load_workbook(f, data_only=True, keep_links=False)

    sources = {}
    panels = []
    jobs = []
    ready = []
    doc = None
    pdf_error = "未提供 PDF"
    if pdf:
        try:
            import fitz

            doc = fitz.open(pdf)
        except Exception as exc:
            pdf_error = str(exc)

    @lru_cache(maxsize=2)
    def drawings(page):
        if not pdf or not 1 <= page <= len(doc):
            raise ValueError("PDF page unavailable")
        return doc[page - 1].get_drawings()

    for m in plan["panels"]:
        p = dict(panel=m["panel"], gaps=[], signals=[], mapping=m)
        panels.append(p)
        try:
            for asset in m.get("required", []):
                file = asset.get("file", "")
                f = root / file
                if (
                    not file
                    or f.resolve().parent != root.resolve()
                    or not f.is_file()
                    or not f.stat().st_size
                ):
                    p["gaps"].append("缺少 " + asset["role"])
                elif asset.get("sheet") and asset["sheet"] not in book(file).sheetnames:
                    p["gaps"].append("缺少工作表 " + asset["sheet"])
                else:
                    sources[file] = digest(f)
            if m.get("missing"):
                raise ValueError(m["missing"])
            if not m.get("basis"):
                raise ValueError("method or mapping not documented")
            ws = book(m["file"])[m["sheet"]]
            vals = [extract(ws, addr) for addr in m["ranges"]]
            if m["method"] not in ("summary", "anova") and len(vals) != 2:
                raise ValueError("expected two groups")
            if m.get("family") is not None and (
                type(m["family"]) != int
                or m["family"] < max(1, len(m.get("contrasts", [])))
            ):
                raise ValueError("invalid family size")
            if not vals or len(vals) < 2 and m["method"] != "summary":
                raise ValueError("insufficient groups")
            if m["method"] in ("paired", "signed", "pearson") or m.get("plot", {}).get(
                "connections"
            ):
                if (
                    len(vals) != 2
                    or len(vals[0]) != len(vals[1])
                    or not m.get("pair_basis")
                ):
                    raise ValueError("unverified pairing")
                if "keys" in m:
                    keys = [[r[0].value for r in ws[k]] for k in m["keys"]]
                    if (
                        len(keys) != 2
                        or keys[0] != keys[1]
                        or len(keys[0]) != len(vals[0])
                        or None in keys[0]
                        or len(set(keys[0])) != len(keys[0])
                    ):
                        raise ValueError("pair keys missing or inconsistent")
            if m.get("method") in ("signed", "paired", "pearson") and not m.get("keys"):
                p["pairing"] = "按行配对，需核对原始样本键"
            if m.get("replicate_axis"):
                if len(vals) < 3 or len(set(map(len, vals))) != 1:
                    raise ValueError("replicate grid missing")
                for i in range(len(vals[0])):
                    if len({g[i] for g in vals}) >= 3 and all(
                        abs(g[i] - (sum(g) - g[i]) / (len(g) - 1))
                        <= 1e-6 * max(1, abs(g[i]))
                        for g in vals
                    ):
                        p["signals"].append(
                            f"第 {i+1} 个重复在全部时间点与其余重复的均值近似相同，核对汇总列"
                        )
            if m.get("n") is None:
                p["gaps"].append("未给出各组独立样本量")
            elif list(map(len, vals)) != m["n"]:
                p["signals"].append("样本量与图注不符，复核分析单位")
            if m["method"] in ("rank", "signed") and not all(
                type(m.get(k)) == bool for k in ("exact", "correct")
            ):
                raise ValueError("declare exact and correct")
            jobs.append(
                dict(
                    values=vals,
                    method=m["method"],
                    alternative=m.get("alternative", "two.sided"),
                    exact=m.get("exact"),
                    correct=m.get("correct"),
                    family=m.get("family"),
                )
            )
            ready.append((p, m, vals))
        except Exception as exc:
            p["gaps"].append(str(exc))
    if doc is not None:
        for p, m, vals in ready:
            try:
                plot = m.get("plot")
                if not plot:
                    raise ValueError("缺少可核验的图轴或绘图范围")
                paths = drawings(plot["page"])
                coords, tol, val = observed(paths, plot, vals, doc[plot["page"] - 1])
                p["plot"] = dict(points=coords, tolerance=tol, checks=[])
                for i, (group, pts) in enumerate(zip(vals, coords)):
                    if plot.get("shape") in ("bars", "raster_bars"):
                        group = [sum(group) / len(group)]
                    if len(group) != len(pts):
                        p["gaps"].append(
                            f"第 {i+1} 组图元 {len(pts)} / 期望 {len(group)}，检查遮挡或栅格化"
                        )
                        p["plot"]["checks"].append(None)
                        continue
                    delta = [
                        abs(a - b)
                        for a, b in zip(sorted(group), sorted(z[2] for z in pts))
                    ]
                    bad = sum(x > tol for x in delta)
                    p["plot"]["checks"].append(
                        dict(n=len(delta), max_error=max(delta), outside=bad)
                    )
                    if bad:
                        p["signals"].append(f"第 {i+1} 组 {bad} 个排序位置超出读图容差")
                if plot.get("caps"):
                    lo, hi = plot["caps"]
                    p["caps"] = []
                    for a, b in plot["bands"]:
                        lines = [
                            val((r.y0 + r.y1) / 2)
                            for path in paths
                            if (r := path["rect"]).height < 0.7
                            and lo <= r.width <= hi
                            and a <= r.x0
                            and r.x1 < b
                            and plot["ticks"][1][0] <= r.y0 <= plot["ticks"][0][0]
                        ]
                        p["caps"].append(sorted(lines))
                if plot.get("connections"):
                    pairs = pair_match(paths, plot, vals, val, tol)
                    p["connections"] = pairs
                    if pairs["status"] == "UNRESOLVED":
                        p["gaps"].append("无法完整提取连接线")
                    if pairs["status"] == "REVIEW":
                        p["signals"].append("配对连线与表中记录不一致")
            except Exception as exc:
                p["gaps"].append(str(exc))
    else:
        for p, m, vals in ready:
            p["gaps"].append(pdf_error)
    engine = None
    if jobs:
        try:
            if not rscript:
                raise ValueError("Rscript unavailable")
            with tempfile.TemporaryDirectory() as tmp:
                src = Path(tmp) / "jobs.json"
                dest = Path(tmp) / "out.json"
                src.write_text(json.dumps(jobs), "utf8")
                subprocess.run(
                    [
                        rscript,
                        "--vanilla",
                        str(Path(__file__).with_name("rebuild.R")),
                        str(src),
                        str(dest),
                    ],
                    check=True,
                    capture_output=True,
                    timeout=180,
                )
                obj = json.loads(dest.read_text("utf8"))
                engine = obj["engine"]
                results = obj["results"]
                if len(results) != len(jobs):
                    raise ValueError("R result count mismatch")
        except Exception as exc:
            results = [dict(error=str(exc))] * len(jobs)
        for (p, m, vals), res in zip(ready, results):
            p["r"] = res
            if res.get("error"):
                p["gaps"].append(res["error"])
                continue
            try:
                for i, ends in enumerate(p.get("caps", [])):
                    if len(ends) != 2:
                        p["gaps"].append("误差线端点无法唯一定位")
                        continue
                    g = res["groups"][i]
                    radius = g[m["plot"]["error"]]
                    if (
                        max(
                            abs(x - y)
                            for x, y in zip(
                                ends, [g["mean"] - radius, g["mean"] + radius]
                            )
                        )
                        > p["plot"]["tolerance"]
                    ):
                        p["signals"].append(f"组 {i+1} 误差线不符")
                for contrast in m.get("contrasts", []):
                    got = next(
                        c for c in res["contrasts"] if c["groups"] == contrast["groups"]
                    )
                    if not p_agrees(got["bonferroni"], contrast["p"]):
                        p["signals"].append(
                            f"Bonferroni {contrast['groups']} 复算 P 与发表值不符"
                        )
                if "p" in m:
                    if m.get("adjusted"):
                        raise ValueError("需核对多重校正，未与原始 P 比较")
                    if not p_agrees(res["p"], m["p"]):
                        p["signals"].append("复算 P 与发表值不符")
                elif m["method"] != "summary" and not m.get("contrasts"):
                    p["gaps"].append("未提供可比较的 P 值")
                for check in m.get("reported", []):
                    value = res["groups"][check["group"]][check["metric"]]
                    target = Decimal(str(check["value"]))
                    if abs(Decimal(str(value)) - target) > Decimal(5).scaleb(
                        target.as_tuple().exponent - 1
                    ):
                        p["signals"].append(
                            f"第 {check['group']+1} 组 {check['metric']} 不符"
                        )
            except Exception as exc:
                p["gaps"].append(str(exc))
    if doc is not None:
        doc.close()
    seen = {p["panel"] for p in panels}
    for k in plan.get("expected", []):
        if k not in seen:
            panels.append(dict(panel=k, gaps=["未匹配源表"], signals=[]))
    return dict(
        coverage=dict(
            expected=len(set(plan.get("expected", []))),
            mapped=len(ready),
            plotted=sum(
                bool(p.get("plot", {}).get("checks"))
                and all(x is not None for x in p["plot"]["checks"])
                for p in panels
            ),
            rebuilt=sum("groups" in p.get("r", {}) for p in panels),
            unmatched=sorted(
                set(plan.get("expected", [])) - {p["panel"] for p, _, _ in ready}
            ),
        ),
        status=(
            "NO_INPUT"
            if not ready
            else (
                "PARTIAL"
                if any(p["gaps"] or p.get("pairing") for p in panels)
                or not plan.get("expected")
                else "OK"
            )
        ),
        engine=engine,
        pdf=digest(pdf) if pdf and pdf.is_file() else None,
        sources=sources,
        panels=panels,
        findings=[],
    )
