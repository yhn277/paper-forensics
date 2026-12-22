"""Cell-level table audit. Signals request review only; preserve file/sheet/coordinates."""

from collections import Counter, defaultdict
from decimal import Decimal
import csv, hashlib, math, re, zipfile, io
from pathlib import Path
from openpyxl import load_workbook
from openpyxl.utils import get_column_letter as letter

MAX_CELLS = 2_000_000
MAX_BYTES = 128 * 1024**2
MAX_PAIRS = 200_000
ID = re.compile(
    r"^(?:(?:animal|mouse|subject|unit|donor|patient|participant|sample|case|specimen)[ _-]*)?(?:id|identifier|code|number|no\.?)$|^(?:样本|患者|受试者)编号$",
    re.I,
)
AXIS = re.compile(
    r"^(?:days?|time|weeks?|months?|years?|minutes?|hours?|date|index|rank|row|wavelength|frequency \(hz\)|x axis|时间|日期|序号)(?:\s*\([^)]*\))?$",
    re.I,
)
EVENT = re.compile(
    r"^(?:censor\w*|event|status|survival status|group|sex|gender|batch|replicate|分组|批次)$",
    re.I,
)


def numeric(x):
    return type(x) in (int, float) and math.isfinite(x)


def number(x):
    try:
        if re.fullmatch(r"[+-]?0\d+", x.strip()):
            return x
        v = float(x)
        return v if math.isfinite(v) else x
    except ValueError:
        return x


def tables(name, data):
    if name.lower().endswith((".csv", ".tsv")):
        reader = csv.reader(
            io.StringIO(data.decode("utf-8-sig")),
            delimiter="\t" if name.lower().endswith(".tsv") else ",",
        )
        rows = []
        count = 0
        for r in reader:
            count += len(r)
            if count > MAX_CELLS:
                raise ValueError("table size limit")
            rows.append([number(x) if x.strip() else None for x in r])
        yield name, Path(name).stem, rows, 0
        return
    if name.lower().endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if sum(i.file_size for i in z.infolist()) > MAX_BYTES:
                raise ValueError("archive size limit")
            for i in z.infolist():
                if i.filename.lower().endswith(
                    (".xlsx", ".csv", ".tsv")
                ) and not i.filename.startswith("__MACOSX/"):
                    yield from tables(name + "::" + i.filename, z.read(i))
        return
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if sum(i.file_size for i in z.infolist()) > MAX_BYTES:
            raise ValueError("expanded workbook size limit")
        formulas = sum(
            len(re.findall(rb"<f(?:\s|>)", z.read(i)))
            for i in z.namelist()
            if re.fullmatch("xl/worksheets/sheet[0-9]+[.]xml", i)
        )
    wb = load_workbook(
        io.BytesIO(data), read_only=True, data_only=True, keep_links=False
    )
    try:
        for ws in wb:
            if (ws.max_row or 0) * (ws.max_column or 0) > MAX_CELLS:
                raise ValueError("sheet size limit")
            rows = []
            count = 0
            for row in ws.values:
                count += len(row)
                if count > MAX_CELLS:
                    raise ValueError("sheet size limit")
                rows.append(row)
            yield name, ws.title, rows, formulas
    finally:
        wb.close()


def at(row, j):
    return row[j] if 0 <= j < len(row) else None


def headers(rows, j, start):
    labels = []
    for r in rows[max(0, start - 6) : start]:
        v = at(r, j)
        if v is None and not any(numeric(x) for x in r):
            # Parent label for a merged/grouped header. Never collapse columns by name.
            v = next(
                (x for x in reversed(r[:j]) if isinstance(x, str) and x.strip()), None
            )
        if isinstance(v, str) and v.strip() and v.strip() not in labels:
            labels.append(v.strip())
    return labels


def role(label, v):
    if ID.fullmatch(label):
        return "identifier"
    if AXIS.fullmatch(label):
        return "axis"
    if EVENT.fullmatch(label) or set(v) <= {0, 1}:
        return "code"
    if len(v) < 4:
        return "short"
    if len(set(v)) < 4:
        return "low_diversity"
    if all(
        abs((y - x) - (v[1] - v[0])) <= 1e-12 * max(abs(y - x), abs(v[1] - v[0]))
        for x, y in zip(v, v[1:])
    ):
        return "grid"
    return "measurement"


def precision(x):
    return max(0, -Decimal(format(x, ".14g")).normalize().as_tuple().exponent)


def match(a, b):
    if not (len(a) == len(b) and len(a) >= 4 and len(set(a)) >= 4 and len(set(b)) >= 4):
        return
    if a == b:
        return "逐值一致"
    if sorted(a) == sorted(b) and len(a) >= 6:
        return "重排后相同"
    if len(a) < 6:
        return
    eq = sum(x == y for x, y in zip(a, b))
    if eq >= max(6, math.ceil(0.85 * len(a))):
        return "局部相同"
    delta = a[0] - b[0]
    scale = max(max(map(abs, a)), max(map(abs, b)))
    if all(abs((x - y) - delta) <= 1e-10 * scale for x, y in zip(a, b)):
        return "固定差值"
    k = max(range(len(b)), key=lambda i: abs(b[i]))
    am = max(map(abs, a))
    ratio = a[k] / b[k]
    if math.isfinite(ratio) and all(
        abs(x - y * ratio) <= 1e-10 * am for x, y in zip(a, b)
    ):
        return "固定比例"


def coords(col):
    return f"{col['file']} / {col['sheet']} / {col['range']} / {col['label']}"


def hit(kind, a, b, indices, detail):
    rows = []
    equal = []
    for i, j in indices:
        if len(rows) >= 30:
            break
        x, y = a["values"][i], b["values"][j]
        if x == y:
            equal.extend([f"{len(rows)}:1", f"{len(rows)}:3"])
        rows.append([a["cells"][i], x, b["cells"][j], y])
    return dict(
        kind=kind,
        file=a["file"],
        sheet=a["sheet"] + " ↔ " + b["sheet"],
        column=a["label"],
        detail=detail,
        n=len(indices),
        locations=[coords(a), coords(b)],
        headers=["A 格", "A 值", "B 格", "B 值"],
        rows=rows,
        hit_cells=equal,
        evidence_level="L1",
    )


def magnitude_log(path):
    """Separate text extraction artifacts from review candidates. Never promote automatically."""
    result = []
    for block in path.read_text("utf8", errors="replace").split(
        "*** SCALE-MISMATCH FLAG"
    )[1:]:

        def field(pattern):
            m = re.search(pattern, block)
            return m[1].strip().casefold() if m else ""

        entity = field(r"entity:\s*'([^']+)'")
        unit = field(r"unit-near: ([^)]+)")
        header = field(r"header='([^']*)'")
        context = field(r"context: *([^\n]+)")
        reasons = []
        if not entity or entity not in context:
            reasons.append("entity_unverified")
        if (
            not unit
            or unit == "none"
            or not re.search(r"(?<!\w)" + re.escape(unit) + r"(?!\w)", header)
        ):
            reasons.append("unit_unverified")
        result.append(dict(raw=block.strip(), guards=reasons, review=not reasons))
    return result


def scan(files, precision_csv=None, groups=None):
    inventory = []
    columns = []
    hits = []
    errors = []
    sources = []
    events = []
    guards = Counter()
    for f in files:
        try:
            if f.stat().st_size > MAX_BYTES:
                raise ValueError("file size limit")
            data = f.read_bytes()
            sources.append(dict(file=f.name, sha256=hashlib.sha256(data).hexdigest()))
            before = len(inventory)
            for name, title, rows, formulas in tables(f.name, data):
                by = defaultdict(list)
                for i, row in enumerate(rows):
                    for j, x in enumerate(row):
                        if numeric(x):
                            by[j].append((i, x))
                record = dict(
                    file=name,
                    sheet=title,
                    numeric=sum(map(len, by.values())),
                    roles={},
                    columns=[],
                    workbook_formulas=formulas,
                )
                inventory.append(record)
                ids = []
                for i, row in enumerate(rows[:10]):
                    ids.extend(
                        (i, j)
                        for j, x in enumerate(row)
                        if isinstance(x, str) and ID.fullmatch(x.strip())
                    )
                for j, points in by.items():
                    chunks = [[]]
                    for i, x in points:
                        if (
                            chunks[-1]
                            and i > chunks[-1][-1][0] + 1
                            and any(
                                isinstance(at(rows[k], j), str)
                                and at(rows[k], j).strip()
                                for k in range(chunks[-1][-1][0] + 1, i)
                            )
                        ):
                            chunks.append([])
                        chunks[-1].append((i, x))
                    for chunk in chunks:
                        start = chunk[0][0]
                        end = chunk[-1][0]
                        lab = headers(rows, j, start)
                        values = [x for i, x in chunk]
                        category = role(lab[-1] if lab else "", values)
                        # Sequential indices reset at a blank group separator. Retain the
                        # column in the inventory, but do not treat IDs as replicates.
                        if (
                            category == "measurement"
                            and values[0] == 1
                            and values.count(1) > 1
                            and all(
                                y == x + 1 or (y == 1 and x >= 4 and k > i + 1)
                                for (i, x), (k, y) in zip(chunk, chunk[1:])
                            )
                        ):
                            category = "index_candidate"
                        if any(idx == j and h < start for h, idx in ids):
                            category = "identifier"
                        addr = [letter(j + 1) + str(i + 1) for i, x in chunk]
                        info = dict(
                            file=name,
                            sheet=title,
                            label=" / ".join(lab) or letter(j + 1),
                            range=addr[0] + ":" + addr[-1],
                            n=len(values),
                            role=category,
                            precision=dict(Counter(map(precision, values))),
                            cells=addr,
                        )
                        record["columns"].append(info)
                        record["roles"][category] = record["roles"].get(
                            category, 0
                        ) + len(values)
                        if category != "measurement":
                            guards[category] += 1
                            continue
                        key = None
                        if len(ids) == 1 and ids[0][0] < start:
                            ids_here = [at(rows[i], ids[0][1]) for i, x in chunk]
                            if all(
                                z is not None and str(z).strip() for z in ids_here
                            ) and len(set(ids_here)) == len(values):
                                key = ids_here
                        col = dict(info, values=values, keys=key)
                        columns.append(col)
                        # Single ties are descriptive. Repeated high precision blocks warrant review.
                        duplicates = [
                            (v, n)
                            for v, n in Counter(values).items()
                            if n >= 3 and precision(v) >= 4
                        ]
                        if duplicates:
                            pairs = []
                            for value, n in duplicates:
                                ix = [k for k, v in enumerate(values) if v == value]
                                pairs.extend((ix[0], k) for k in ix[1:])
                            hits.append(
                                hit(
                                    "高精度重复",
                                    col,
                                    col,
                                    pairs,
                                    "同列自然精度至少四位且同值至少三次，先核对检测下限。",
                                )
                            )
                        elif len(set(values)) < len(values):
                            guards["ordinary_ties"] += 1
            if len(inventory) == before:
                raise ValueError("no supported tables")
        except Exception as exc:
            errors.append(dict(file=f.name, reason=f"{type(exc).__name__}: {exc}"))
    if precision_csv:
        with precision_csv.open("w", encoding="utf8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["column", "digits", "value", "suffix"])
            for k, c in enumerate(columns, 1):
                c["audit_id"] = k
                for value in c["values"]:
                    digits = precision(value)
                    if 2 <= digits <= 8:
                        normalized = format(
                            Decimal(format(value, ".14g")).normalize(), "f"
                        )
                        writer.writerow([k, digits, normalized, normalized[-2:]])
        ids_iter = iter(range(1, len(columns) + 1))
        for record in inventory:
            for info in record["columns"]:
                if info["role"] == "measurement":
                    info["audit_id"] = next(ids_iter)
    compared = 0
    aligned = 0
    buckets = {}
    for col in columns:
        group = (groups or {}).get(col["file"].split("::")[0])
        buckets.setdefault(group, []).append(col)
    total = sum(len(v) * (len(v) - 1) // 2 for v in buckets.values())
    guards["different_datasets"] = len(columns) * (len(columns) - 1) // 2 - total
    for bucket in sorted(buckets.values(), key=len):
        for i, a in enumerate(bucket):
            for j in range(i + 1, len(bucket)):
                if compared >= MAX_PAIRS or len(hits) >= 5000:
                    break
                b = bucket[j]
                compared += 1
                x = a["values"]
                y = b["values"]
                if a["keys"] and b["keys"]:
                    ix = {v: k for k, v in enumerate(b["keys"])}
                    pairs = [(k, ix[v]) for k, v in enumerate(a["keys"]) if v in ix]
                    if len(pairs) < 4:
                        guards["no_shared_units"] += 1
                        continue
                    aligned += 1
                    how = "按唯一 ID 对齐"
                elif len(x) == len(y):
                    pairs = list(zip(range(len(x)), range(len(x))))
                    how = "按非空行顺序，尚未核实样本对应"
                else:
                    guards["unequal_length"] += 1
                    continue
                kind = match([x[k] for k, l in pairs], [y[l] for k, l in pairs])
                if not kind:
                    continue
                if kind == "重排后相同":
                    pairs = list(
                        zip(
                            sorted([k for k, l in pairs], key=x.__getitem__),
                            sorted([l for k, l in pairs], key=y.__getitem__),
                        )
                    )
                    how += "，另按值排序展示"
                hits.append(
                    hit(
                        kind,
                        a,
                        b,
                        pairs,
                        f"{how}，比较 {len(pairs)} 对。共享样本、单位换算和派生指标须人工排除。",
                    )
                )
            if compared >= MAX_PAIRS or len(hits) >= 5000:
                break
    if compared < total:
        errors.append(dict(reason="comparison or signal cap reached"))
    cells = sum(r["numeric"] for r in inventory)
    count = sum(c["n"] for c in columns)
    coverage = dict(
        numeric=cells,
        measurement=count,
        classified=sum(sum(r["roles"].values()) for r in inventory),
        sheets=len(inventory),
        eligible_columns=len(columns),
        considered=compared,
        possible=total,
        aligned=aligned,
        compared=compared - guards["no_shared_units"] - guards["unequal_length"],
    )
    return dict(
        status="NO_INPUT" if not count else "PARTIAL" if errors else "OK",
        n_files=len(files),
        sources=sources,
        coverage=coverage,
        inventory=inventory,
        guards=dict(guards),
        errors=errors,
        hits=hits,
        n_hits=len(hits),
        findings=[],
    )
