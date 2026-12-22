import sys, unittest, tempfile, json
from pathlib import Path
import numpy as np, cv2 as cv, openpyxl

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from adapters.blot import run, compare, crop, locate, density
import blot_report


class BlotTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.rng = np.random.default_rng(456)
        self.pic = self.rng.integers(40, 190, (96, 160), dtype="uint8")

    def test_duplicate(self):
        for variant in [
            self.pic[::-1],
            self.pic[:, ::-1],
            self.pic[::-1, ::-1],
            cv.resize(self.pic, None, fx=0.85, fy=0.85),
        ]:
            self.assertEqual(compare(self.pic, variant)["status"], "REVIEW")
        self.assertEqual(
            compare(
                self.pic, self.rng.integers(40, 190, self.pic.shape, dtype="uint8")
            )["status"],
            "NO_SIGNAL",
        )

    def test_invalid(self):
        self.assertEqual(compare(self.pic, self.pic[:12])["status"], "UNRESOLVED")
        self.assertEqual(compare(self.pic, self.pic * 0)["status"], "UNRESOLVED")
        with self.assertRaises(ValueError):
            crop(self.pic, [-1, 0, 2, 3])

    def test_location(self):
        q = self.pic[12:58, 15:95]
        self.assertEqual(locate(q, self.pic)["box"], [15, 12, 95, 58])
        self.assertEqual(locate(q, self.pic)["status"], "LOCATED")
        self.assertEqual(
            locate(q, np.hstack([self.pic, self.pic]))["status"], "UNRESOLVED"
        )

    def test_access(self):
        row = dict(id="r", file="../other.png", lanes=[[0, 0, 60, 60]])
        d = run(self.root, dict(strips=[row]), self.root / "work")
        self.assertEqual(d["status"], "PARTIAL")
        self.assertFalse(d["sources"])

    def test_clipping(self):
        with self.assertRaises(ValueError):
            density(
                self.pic * 0, dict(signal=[1, 1, 11, 11], background=[1, 12, 11, 22])
            )
        with self.assertRaises(ValueError):
            density(self.pic, dict(signal=[1, 1, 11, 11], background=[1, 2, 11, 12]))

    def test_gray_table(self):
        pic = np.full((96, 160), 180, dtype=np.uint8)
        w = openpyxl.Workbook()
        m = dict(
            id="d",
            basis="test linear integral",
            linear=True,
            reference=1,
            tolerance=0.01,
            file="m.xlsx",
            sheet="Sheet",
            observations=[],
        )
        row = dict(id="r", file="r.png", lanes=[])
        for i, x in enumerate([0, 50, 100]):
            w.active.append([i + 1 if i < 2 else 2.2])
            pic[10:20, x : x + 10] = 180 - 30 * (i + 1)
            pic[50:60, x : x + 10] = 160
            row["lanes"].append([x, 0, x + 50, 90])

            def band(y):
                return dict(
                    id="r",
                    signal=[x, y, x + 10, y + 10],
                    background=[x, y + 12, x + 10, y + 22],
                )

            m["observations"].append(
                dict(cell=f"A{i+1}", band=band(10), control=band(50))
            )
        cv.imwrite(str(self.root / "r.png"), pic)
        w.save(self.root / "m.xlsx")

        def check():
            return run(self.root, dict(strips=[row], density=[m]), self.root / "work")

        d = check()
        self.assertEqual(d["density"][0]["computed"], [1, 2, 3])
        self.assertEqual(d["density"][0]["outside"], ["A3"])
        self.assertEqual(d["findings"], [])
        m["linear"] = False
        self.assertFalse(check()["density"])

    def test_report(self):
        cv.imwrite(str(self.root / "r.png"), np.hstack([self.pic, self.pic]))
        row = dict(id="r", file="r.png", lanes=[[0, 0, 160, 96], [160, 0, 320, 96]])
        plan = dict(strips=[row])
        d = run(self.root, plan, self.root / "work" / "blot")
        (self.root / "work" / "blot.json").write_text(
            json.dumps(dict(d, mapping=plan)), "utf8"
        )
        ledger = {}
        for _ in range(2):
            blot_report.attach(ledger, self.root)
        self.assertEqual(len(ledger["candidates"]), 1)
        self.assertEqual(ledger["candidates"][0]["evidence_level"], "L1")
        self.assertEqual(len(ledger["candidates"][0]["images"]), 2)
