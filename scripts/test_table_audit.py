import unittest, tempfile, sys, zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from adapters.table_audit import scan, match, magnitude_log
from fetch_source_data import links_from, check_url

X = [5, 19, 12, 45, 8, 3, 9, 22]


class Tables(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def table(self, name, x=X, label="score"):
        p = self.root / name
        p.write_text(label + "\n" + "\n".join(map(str, x)), "utf8")
        return p

    def test_signals(self):
        for i, (y, kind) in enumerate(
            [
                (X, "逐值一致"),
                (X[::-1], "重排后相同"),
                (X[:-1] + [27], "局部相同"),
                ([v + 4 for v in X], "固定差值"),
                ([v * 3 for v in X], "固定比例"),
            ]
        ):
            with self.subTest(i=i):
                d = scan([self.table("a.csv"), self.table("b.csv", y)])
                self.assertEqual([h["kind"] for h in d["hits"]], [kind])
                self.assertEqual(d["findings"], [])
        self.assertEqual(scan([self.table("c.csv", X + [1.2345] * 3)])["n_hits"], 1)

    def test_excel_noise(self):
        self.assertFalse(
            scan([self.table("a.csv", X + [0.689999999999999] * 3)])["hits"]
        )

    def test_guards(self):
        for x, label in [
            ([0, 1] * 5, "a"),
            (range(8), "x"),
            (X, "time"),
            (X, "sample id"),
            (X, "status"),
            (X[:3], "a"),
            ([1, 2, 3] * 3, "a"),
        ]:
            with self.subTest(label=label):
                self.assertFalse(
                    scan(
                        [self.table("a.csv", x, label), self.table("b.csv", x, label)]
                    )["hits"]
                )
        self.assertFalse(scan([self.table("a.csv", X + [5])])["hits"])
        self.assertFalse(
            scan([self.table("a.csv"), self.table("b.csv", X + [5])])["hits"]
        )

    def test_id_and_headers(self):
        p = self.root / "a.tsv"
        q = self.root / "b.tsv"
        rows = [str(i) + "\t" + str(x) for i, x in enumerate(X)]
        for f, r in [(p, rows), (q, rows[::-1])]:
            f.write_text("id\tgroup A\n\tscore\n" + "\n".join(r), "utf8")
        d = scan([p, q])
        self.assertEqual(d["coverage"]["aligned"], 1)
        self.assertEqual(d["hits"][0]["rows"][0], ["B3", 5, "B10", 5])
        self.assertEqual(d["hits"][0]["column"], "group A / score")
        q.write_text("id\tscore\n" + "\n".join("z" + r for r in rows), "utf8")
        self.assertFalse(scan([p, q])["hits"])

    def test_archive_and_error(self):
        z = self.root / "x.zip"
        with zipfile.ZipFile(z, "w") as f:
            f.write(self.table("a.csv"), "data/a.csv")
        d = scan([z, self.table("bad.xlsx")])
        self.assertEqual(d["status"], "PARTIAL")
        self.assertEqual(d["coverage"]["measurement"], 8)
        self.assertEqual(scan([])["status"], "NO_INPUT")

    def test_links(self):
        self.assertEqual(
            len(
                links_from(
                    """<a href='/a.xlsx'></a><a href="raw.csv?a=2&amp;b=3">""",
                    "https://example.org",
                )
            ),
            2,
        )
        for url in ["http://example.org", "https://127.0.0.1"]:
            with self.assertRaises(ValueError):
                check_url(url)

    def test_units(self):
        p = self.root / "log"
        p.write_text(
            "*** SCALE-MISMATCH FLAG unit-near: mg) header='mass mg' entity: 'sample' context: sample value\n*** SCALE-MISMATCH FLAG unit-near: None) header='' entity: 'sample' context: author"
        )
        self.assertEqual([r["review"] for r in magnitude_log(p)], [True, False])

    def test_public_download(self):
        import hashlib
        from unittest.mock import patch
        from fetch_source_data import download

        url = "https://example.org/data.csv"
        data = b"key,value\nx,3\n"
        with patch("fetch_source_data._get", return_value=(url, data)):
            item = download((1, url, self.root, True))
        self.assertEqual(item["sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(item["source"], "external_candidate")
        with patch(
            "fetch_source_data._get", return_value=(url, b"<html>login,please</html>")
        ):
            self.assertEqual(
                download((2, url, self.root, True))["status"], "FETCH_FAILED"
            )
        self.assertFalse((self.root / "002_data.csv").exists())

    def test_report_coordinates(self):
        import json
        from attach_evidence import build_data_tables

        data = scan([self.table("left.csv"), self.table("right.csv")])
        (self.root / "work").mkdir()
        (self.root / "work" / "source_scan.json").write_text(json.dumps(data), "utf8")
        tables, n = build_data_tables(self.root)
        self.assertEqual(n, 1)
        for name in ("left.csv", "right.csv", "A2:A9"):
            self.assertIn(name, tables[0]["review"]["materials"])

    def test_cap(self):
        from unittest.mock import patch

        with patch("adapters.table_audit.MAX_PAIRS", 1):
            data = scan([self.table(str(i) + ".csv") for i in range(3)])
        self.assertEqual(data["status"], "PARTIAL")
        self.assertEqual(data["coverage"]["considered"], 1)
