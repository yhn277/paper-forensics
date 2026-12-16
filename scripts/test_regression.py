import json
from pathlib import Path
import tempfile
import unittest
import subprocess
import sys
import attach_evidence
from run_tool import kp_guard
from figure_refs import normalize
import numpy as np
import image_scan as scan
from render_report import lint
from plan_routes import routes


class Regression(unittest.TestCase):
    def test_constant_window(self):
        rng = np.random.default_rng(42)
        img = np.full((200,220),255,np.float32)
        img[:40] = rng.integers(0,255,(40,220))
        t = rng.integers(0,255,(19,23)).astype(np.float32)
        self.assertLess(scan._ncc_map(img,t)[0],.94)
        img[120:139,150:173] = t
        score,x,y = scan._ncc_map(img,t)
        self.assertEqual((x,y),(150,120))
        self.assertGreater(score,.999)

    def test_ledger(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"ledger.json"
            p.write_text('{"candidates":[{"id":"IS-001"}],"findings":[]}')
            def side(x):
                return dict(path=x, page=1, figure=x, panel="1", box="test", w=40,h=40)
            def pair(x,y):
                return dict(a=side(x),b=side(y),kind="whole",ncc=.99)
            self.assertEqual(scan.merge_ledger(p,[pair("a","b"),pair("a","c"),pair("b","a")]),2)
            self.assertEqual(scan.merge_ledger(p,[pair("c","a")]),0)
            self.assertEqual(len({r["id"] for r in json.loads(p.read_text("utf8"))["candidates"]}),3)

    def test_counts(self):
        d=json.loads((Path(__file__).parents[1]/"examples/ledger-full.json").read_text("utf8"))
        self.assertEqual(lint(d)["verdict"],"PASS")
        d["counts"].update(slots_run=5,slots_skipped=1)
        self.assertEqual(lint(d)["verdict"],"FAIL")
        d["counts"].update(slots_run=4,slots_skipped=2)
        d["slot_status"][1]["slot"]=d["slot_status"][0]["slot"]
        self.assertEqual(lint(d)["verdict"],"FAIL")

    def test_ranges(self):
        self.assertEqual(normalize("Figures 4C–4E and Figure S4C–S4E"),
                         "Figures 4C–E and Supplementary Figure 4C–E")
        self.assertEqual(normalize("Figures 4C–5E, 22–27 °C"), "Figures 4C–5E, 22–27 °C")

    def test_kp(self):
        for n, verdict in [(3,"LOW_KP"),(49,"LOW_KP"),(50,"OK"),(499,"OK"),
                           (500,"KP-SATURATED"),(504,"KP-SATURATED")]:
            self.assertEqual(kp_guard(dict(a="x",b="y"),dict(x=148,y=n),500),verdict)
        self.assertEqual(kp_guard(dict(a="x",b="y"),{},500),"NO_INPUT")

    def test_evidence_pool(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root/"work"
            work.mkdir()
            rows = [dict(a="a",b=name,matches=62,orient="same",dhash=18) for name in "bcd"]
            (work/"orb_batch.json").write_text(json.dumps(dict(
                flagged=rows,kp=dict(a=148,b=3,c=160,d=220))))
            (work/"g1c-filtered.json").write_text(json.dumps(dict(keep=rows[:2],dropped=rows[2:])))
            pool = attach_evidence.load_pairs(root)
            self.assertEqual([p["b"] for p in pool],["c"])
            chosen = attach_evidence.pick_pair("c",pool,root)
            self.assertEqual(chosen["aux"]["kp_a"],160)
            self.assertEqual(chosen["aux"]["kp_b"],148)

    def test_no_duplicate_html(self):
        with tempfile.TemporaryDirectory() as tmp:
            html = Path(tmp)/"report.html"
            ledger = Path(tmp)/"ledger.json"
            ledger.write_text(json.dumps(dict(candidates=[dict(slot="image.geometric",pair={"a":{}})])))
            html.write_text('<main><section id="sec-evidence">native</section><!-- EVIDENCE-BEGIN -->old<!-- EVIDENCE-END --></main>')
            for _ in range(2):
                subprocess.run([sys.executable,str(Path(__file__).with_name("enrich_report.py")),
                                "--ledger",str(ledger),"--html",str(html)],check=True,capture_output=True)
                self.assertEqual(html.read_text(),'<main><section id="sec-evidence">native</section></main>')

    def test_gray_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            raw, gate, gray = [base/f for f in ("input.json", "gate.json", "gray.json")]
            raw.write_text(json.dumps([dict(a="Fig1_p1_panel_001_y0-150_x0-150.png",
                                            b=f"Fig{i}_p2_panel_002_y0-150_x0-150.png",
                                            dhash=d) for i,d in enumerate((15,16,60,61),2)]))
            subprocess.run([sys.executable,str(Path(__file__).with_name("run_tool.py")),
                            "filter-adjacent","--pairs",str(raw),"--out",str(gate),
                            "--gray-out",str(gray)],check=True,capture_output=True)
            self.assertEqual([r["dhash"] for r in json.loads(gray.read_text("utf8"))["pairs"]],[16,60])

    def test_plan(self):
        self.assertEqual(len(list(routes())),16)


if __name__=="__main__":
    unittest.main()
