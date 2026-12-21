import unittest, tempfile, json, sys
from pathlib import Path
from check_env import _find_rscript

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from adapters.reconstruct import p_agrees, run
import openpyxl
from importlib.util import find_spec


class Rebuild(unittest.TestCase):
    def test_rounding(self):
        self.assertTrue(p_agrees(0.02334, "=0.023"))
        self.assertFalse(p_agrees(0.02366, "=0.023"))
        self.assertFalse(p_agrees(0.05, "<0.05"))
        self.assertTrue(p_agrees(0.05, "≤0.05"))

    def test_unavailable(self):
        d = run(Path("."), dict(expected=["X"], panels=[]), None, None)
        self.assertEqual(d["status"], "NO_INPUT")
        self.assertTrue(d["panels"][0]["gaps"])

    @unittest.skipUnless(
        _find_rscript() and find_spec("fitz") and find_spec("scipy"), "R and PDF extras"
    )
    def test_real_round_trip(self):
        import fitz

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            w = openpyxl.Workbook()
            data = [(1, 4), (3, 2), (4, 6), (6, 8)]
            doc = fitz.open()
            page = doc.new_page()
            for x, y in data:
                w.active.append([x, y])
                page.draw_line((30, 110 - 10 * x), (65, 110 - 10 * y))
                for a, b in ((30, x), (65, y)):
                    page.draw_circle((a, 110 - 10 * b), 1.5, fill=(1, 0, 0))
            w.save(root / "a.xlsx")
            doc.save(root / "a.pdf")
            doc.close()
            base = dict(
                file="a.xlsx",
                sheet="Sheet",
                basis="test",
                ranges=["A1:A4", "B1:B4"],
                method="paired",
                pair_basis="paired by row",
                n=[4, 4],
                p=">0.05",
                plot=dict(
                    page=1,
                    ticks=[[110, 0], [10, 10]],
                    bands=[[25, 35], [60, 70]],
                    connections=True,
                ),
            )
            cases = [
                {},
                dict(p="<0.001"),
                dict(n=[3, 4]),
                dict(pair_basis=""),
                dict(ranges=["A1:A5", "B1:B5"]),
                dict(plot={**base["plot"], "ticks": [[110, 0], [10, 12]]}),
                dict(reported=[dict(group=0, metric="mean", value="3.50")]),
                dict(reported=[dict(group=0, metric="mean", value="4.50")]),
            ]
            d = run(
                root,
                dict(
                    panels=[
                        dict({**base, **o}, panel=str(i)) for i, o in enumerate(cases)
                    ]
                ),
                root / "a.pdf",
                _find_rscript(),
            )
            self.assertEqual(
                [bool(p["signals"]) for p in d["panels"]],
                [False, True, True, False, False, True, False, True],
            )
            self.assertEqual(
                [bool(p["gaps"]) for p in d["panels"]],
                [False, False, False, True, True, False, False, False],
            )
            self.assertEqual(d["panels"][0]["connections"]["status"], "MATCH")
            self.assertEqual(d["findings"], [])

    def test_required_and_missing_sheet(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            w = openpyxl.Workbook()
            w.active.append([3])
            w.active.append([4])
            w.save(root / "a.xlsx")
            m = dict(
                panel="a",
                file="a.xlsx",
                sheet="Sheet",
                basis="test",
                ranges=["A1:A2"],
                n=[2],
                method="summary",
                required=[
                    dict(role="keys", file="key.csv"),
                    dict(role="raw", file="a.xlsx", sheet="raw"),
                ],
            )
            d = run(root, dict(expected=["a", "b"], panels=[m]), None, None)
            self.assertEqual(d["status"], "PARTIAL")
            self.assertEqual(d["coverage"]["unmatched"], ["b"])
            self.assertIn("缺少 keys", d["panels"][0]["gaps"])
            self.assertIn("缺少工作表 raw", d["panels"][0]["gaps"])
            self.assertIn("Rscript unavailable", d["panels"][0]["gaps"])

    def test_block_indices(self):
        from adapters.table_audit import scan

        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "a.csv"
            f.write_text("trial,observed\n1,9\n2,7\n3,5\n4,8\n,\n1,1\n2,4\n3,6\n4,3")
            d = scan([f])
            self.assertEqual(d["guards"]["index_candidate"], 1)
            self.assertEqual(d["coverage"]["measurement"], 8)

    @unittest.skipUnless(_find_rscript(), "Rscript")
    def test_r_methods(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            w = openpyxl.Workbook()
            for row in [(1, 7, 4), (4, 3, 8), (5, 8, 12), (3, 10, 7), (2, 11, 13)]:
                w.active.append(row)
            w.save(root / "a.xlsx")
            jobs = [
                dict(
                    panel=k,
                    file="a.xlsx",
                    sheet="Sheet",
                    ranges=["A1:A5", "B1:B5"],
                    n=[5, 5],
                    method=k,
                    pair_basis="row",
                    basis="control",
                    exact=False,
                    correct=True,
                )
                for k in [
                    "welch",
                    "student",
                    "paired",
                    "rank",
                    "signed",
                    "pearson",
                    "anova",
                ]
            ]
            jobs[-1].update(ranges=["A1:A5", "B1:B5", "C1:C5"], n=[5] * 3, family=3)
            d = run(root, dict(panels=jobs), None, _find_rscript())
            for p in d["panels"]:
                self.assertTrue(0 <= p["r"]["p"] <= 1, p)
            self.assertEqual(len(d["panels"][-1]["r"]["contrasts"]), 3)
