"""Sealed, synthetic image comparison controls. Keep truth separate until scoring."""

from pathlib import Path
import argparse, json, hashlib, random, sys


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dump(file, x):
    file.write_text(json.dumps(x, indent=2), "utf8")


def generate(root, seed, stress=False):
    import numpy as np, cv2 as cv

    if root.exists():
        raise ValueError("use an empty new directory")
    root.mkdir(parents=True)
    rng = np.random.default_rng(seed)
    index = []
    labels = {}
    kinds = [
        "copy",
        "flip",
        "contrast",
        "scale",
        "local",
        "compressed",
        "independent",
        "similar",
        "same_shape",
        "common_noise",
        "nearby",
        "gradient",
    ] * 10
    random.Random(seed).shuffle(kinds)
    y, x = np.indices((64, 72))
    for i, kind in enumerate(kinds):

        def shape(cx, cy, s):
            return 172 - 94 * np.exp(-(((x - cx) / s) ** 4) - ((y - cy) / 8) ** 2)

        def noise():
            return rng.normal(0, 5, x.shape)

        def varied():
            return shape(rng.uniform(29, 43), rng.uniform(25, 39), rng.uniform(13, 25))

        a = varied() + noise()
        b = varied() + noise()
        if kind == "copy":
            b = a.copy()
        if kind == "flip":
            b = a[:, ::-1]
        if kind == "contrast":
            b = 0.7 * a + 22
        if kind == "scale":
            b = cv.resize(a, None, fx=0.85, fy=0.85)
        if kind == "local":
            b[10:54, 11:62] = a[10:54, 11:62]
        if kind == "compressed":
            b = cv.imdecode(
                cv.imencode(".jpg", a.astype("uint8"), [cv.IMWRITE_JPEG_QUALITY, 85])[
                    1
                ],
                0,
            )
        if kind in ("similar", "same_shape", "nearby"):
            t = shape(35, 30, 19)
            a = t + noise()
            b = (
                shape(35 + (kind == "nearby") * 3, 30, 19 + (kind == "similar") * 2)
                + noise()
            )
        if kind == "common_noise":
            n = noise()
            a = a + n
            b = b + n
        if kind == "gradient":
            a = a + 20 * x / 72
            b = b + 20 * x / 72
        if stress:
            if kind == "copy":
                b = np.roll(a, (5, -6), axis=(0, 1))
            if kind == "flip":
                b = cv.GaussianBlur(a[::-1, :], (3, 3), 0.8)
            if kind == "contrast":
                b = b + noise()
            if kind == "scale":
                b = cv.resize(a, None, fx=0.93, fy=0.93)
            if kind == "local":
                b = varied() + noise()
                b[19:45, 21:51] = a[19:45, 21:51]
            if kind == "compressed":
                b = cv.imdecode(
                    cv.imencode(
                        ".jpg", a.astype("uint8"), [cv.IMWRITE_JPEG_QUALITY, 50]
                    )[1],
                    0,
                )
            if kind in ("nearby", "same_shape", "similar", "independent", "gradient"):
                a = cv.GaussianBlur(a, (5, 5), 1.2)
                b = cv.GaussianBlur(b, (5, 5), 1.2)
            if kind == "common_noise":
                n = 2 * noise()
                a = varied() + n + noise()
                b = varied() + n + noise()
        key = f"case{i:03}"
        labels[key] = dict(
            kind=kind,
            positive=kind
            in ("copy", "flip", "contrast", "scale", "local", "compressed"),
        )
        for side, img in zip("ab", [a, b]):
            name = f"{key}{side}.png"
            if not cv.imwrite(str(root / name), np.clip(img, 0, 255).astype(np.uint8)):
                raise IOError(name)
            index.append(dict(file=name, sha256=sha(root / name)))
    dump(root / "truth.json", labels)
    dump(
        root / "index.json",
        dict(
            samples=index,
            stress=stress,
            seed=seed,
            truth_sha256=sha(root / "truth.json"),
        ),
    )


def lock(root):
    import cv2 as cv

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from adapters.blot import compare

    manifest = json.loads((root / "index.json").read_text("utf8"))
    if len(manifest["samples"]) % 2:
        raise ValueError("incomplete pairs")
    for i, f in enumerate(manifest["samples"]):
        if f["file"] != f"case{i//2:03}{'ab'[i%2]}.png":
            raise ValueError("invalid case sequence")
        if sha(root / f["file"]) != f["sha256"]:
            raise ValueError("sample changed")
    pred = {}
    for f in manifest["samples"][::2]:
        k = f["file"][:-5]
        pred[k] = compare(*(cv.imread(str(root / (k + s + ".png")), 0) for s in "ab"))
    dest = root / "predictions.json"
    if dest.exists() or (root / "lock.json").exists():
        raise ValueError("predictions already locked")
    dump(dest, pred)
    dump(
        root / "lock.json",
        dict(
            index=sha(root / "index.json"),
            predictions=sha(dest),
            adapter=sha(Path(__file__).resolve().parents[1] / "adapters" / "blot.py"),
        ),
    )
    print(sha(root / "lock.json"))


def score(root):
    lockdata = json.loads((root / "lock.json").read_text("utf8"))
    for f in ("index", "predictions"):
        if sha(root / (f + ".json")) != lockdata[f]:
            raise ValueError("locked file changed")
    if (
        sha(root / "truth.json")
        != json.loads((root / "index.json").read_text("utf8"))["truth_sha256"]
    ):
        raise ValueError("truth changed")
    truth = json.loads((root / "truth.json").read_text("utf8"))
    pred = json.loads((root / "predictions.json").read_text("utf8"))
    scores = {}
    for k, v in truth.items():
        group = scores.setdefault(
            v["kind"], dict(positive=v["positive"], total=0, review=0, unresolved=0)
        )
        group["total"] += 1
        group["review"] += int(pred[k]["status"] == "REVIEW")
        group["unresolved"] += int(pred[k]["status"] == "UNRESOLVED")
    dump(root / "score.json", scores)
    print(scores)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("stage", choices=["generate", "lock", "score"])
    p.add_argument("root", type=Path)
    p.add_argument("--seed", type=int, default=113)
    p.add_argument("--stress", action="store_true")
    a = p.parse_args()
    if a.stage == "generate":
        generate(a.root, a.seed, a.stress)
    elif a.stage == "lock":
        lock(a.root)
    else:
        score(a.root)
