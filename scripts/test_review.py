"""Run with python -m unittest discover -s scripts -p 'test_*.py'."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
import sys
import page_map
from unittest.mock import patch
import numpy as np
import review
import render_report as report
from attach_evidence import _from_candidate
from fetch_source_data import access_status
import r_check

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapters"))


class ReviewTests(unittest.TestCase):
    def test_guard_migration_is_idempotent(self):
        led = dict(
            candidates=[dict(id="a", guard_status="LOW_KP"), dict(id="b")], findings=[]
        )
        review.separate(led)
        review.separate(led)
        self.assertEqual(
            (len(led["guard_events"]), led["candidates"][0]["id"]), (1, "b")
        )
        self.assertFalse(led["findings"])

    def test_coverage(self):
        led = dict(
            coverage=dict(requested=374, input_covered=374, usable=10, eligible=6),
            slot_status=[dict(slot="image.geometric", status="RUN")],
            counts=dict(slots_planned=1, slots_run=1, slots_skipped=0),
        )
        for _ in range(2):
            review.sync_coverage(led)
        self.assertEqual(led["counts"]["slots_run"], 0)
        self.assertEqual(led["slot_status"][0]["status"], "PARTIAL")
        self.assertIn("2.67%", review.metrics(led))
        self.assertEqual(review.coverage_status(dict(requested=0)), "NO_INPUT")
        led["orb_coverage"]["eligible"] = 11
        with self.assertRaises(ValueError):
            review.sync_coverage(led)

    def test_exact_binding_and_escaping(self):
        led = dict(
            data_tables=[
                dict(id="x", claim="first", rows=[[0, 1]]),
                dict(id="y", claim="second", rows=[[0, 2]]),
            ],
            manual_review=[dict(target_id="y", checklist=["<checkB>"])],
        )
        review.bind_tasks(led)
        html = report.render_data_tables(led)
        self.assertEqual(html.count('class="data-fact"'), 2)
        self.assertIn("&lt;checkB&gt;", html.split("second")[-1])
        self.assertNotIn("checkB", html.split("second")[0])
        self.assertFalse(led["manual_review"])
        led["manual_review"] = [dict(target_id="unknown", checklist=["bad"])]
        with self.assertRaises(ValueError):
            review.bind_tasks(led)

    def test_data_conversion(self):
        task = dict(steps=["check row"])
        c = _from_candidate(
            dict(id="C-001", slot="num.duplicate", review=task, note="x")
        )
        self.assertEqual(c["review"], task)
        self.assertIn("check row", report.render_data_tables(dict(data_tables=[c])))

    def test_both_reports(self):
        led = dict(
            logic_chain=dict(
                summary="summary",
                weak_links=[dict(title="why", review=dict(steps=["logic step"]))],
            ),
            candidates=[
                dict(
                    id="C-001",
                    slot="image.geometric",
                    note="photo",
                    review=dict(steps=["image step"]),
                )
            ],
            manual_review=[
                dict(slot="num.samplesize", title="n", checklist=["data step"])
            ],
            findings=[],
        )
        for page in (report.build_html(led, Path("."), True), report.render_lite(led)):
            for text in ["logic step", "image step", "data step"]:
                self.assertEqual(page.count(text), 1)
            self.assertNotIn("必须改的 3 处", page)
        self.assertEqual(report.section_key("logic.chain"), "logic")

    def test_source_status(self):
        a = access_status(
            "https://www.ncbi.nlm.nih.gov/geo",
            "currently private and is scheduled to be released on Dec 01, 2028.",
        )
        self.assertEqual(a["scheduled_release"], "Dec 01, 2028")
        self.assertEqual(
            access_status("https://linkinghub.elsevier.com/test", "")["status"],
            "REDIRECT_PAGE",
        )

    def test_reviewed_pages(self):
        m = json.loads(
            (
                Path(__file__).resolve().parents[1] / "examples" / "cop1-pages.json"
            ).read_text("utf8")
        )
        self.assertEqual(
            [
                (r["image_page"], r["caption_pages"][0])
                for r in m
                if r["image_page"] != r["caption_pages"][0]
            ],
            [(8, 9), (14, 15), (29, 30), (33, 34), (36, 37)],
        )
        self.assertEqual(m[5]["caption_pages"], [12, 13])
        with tempfile.TemporaryDirectory() as tmp:
            bbox = Path(tmp) / "bbox.html"
            bbox.write_text(
                "<html><page/><page><word>Figure</word><word>7.</word></page></html>"
            )
            row = dict(figure="7", image_page=1, caption_pages=[2])
            self.assertEqual(page_map.check(bbox, [row])["status"], "OK")
            row["caption_pages"] = [1]
            self.assertEqual(page_map.check(bbox, [row])["status"], "PARTIAL")

    def test_pdf_locator(self):
        xml = b'<html xmlns="http://www.w3.org/1999/xhtml"><page/><page><word>t(3)</word><word>=</word></page></html>'
        with patch("r_check.subprocess.run", return_value=SimpleNamespace(stdout=xml)):
            self.assertEqual(r_check.pages(Path("a.pdf")), ["", "t(3) ="])

    def test_statcheck_not_promoted(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "r.json"
            led = dict(findings=[])
            for status, rows in [
                ("NO_EXTRACTABLE_TESTS", []),
                ("PARTIAL", [dict(page="02", error=True, raw="test")]),
            ]:
                p.write_text(
                    json.dumps(
                        dict(
                            mode="statcheck",
                            status=status,
                            rows=rows,
                            locator="pdf_page",
                        )
                    ),
                    "utf8",
                )
                review.attach_r(led, [p, p])
            self.assertEqual(len(led["data_tables"]), 1)
            self.assertEqual(len(led["r_runs"]), 2)
            self.assertEqual(led["findings"], [])
            self.assertIn("NO_EXTRACTABLE_TESTS", review.r_summary(led))

    def test_spatial(self):
        try:
            import spatial
        except ImportError:
            self.skipTest("OpenCV not installed")
        im = np.random.default_rng(22).integers(0, 255, (156, 156, 3), dtype=np.uint8)
        blank = np.zeros_like(im)
        self.assertEqual(spatial.inspect_pair(im, blank)[0]["status"], "KP_GUARD")
        for b, mirror in [
            (im, False),
            (im[:, ::-1].copy(), True),
            (np.rot90(im).copy(), False),
        ]:
            row, plot = spatial.inspect_pair(im, b, mirror)
            self.assertGreater(row["inliers"], 20)
            self.assertIsNotNone(plot)
        masked, _ = spatial.inspect_pair(im, im, boxes=[[[0, 0, 156, 156]], []])
        self.assertEqual(masked["status"], "KP_GUARD")

    def test_design_and_mixed(self):
        if not r_check._find_rscript():
            self.skipTest("R not installed")
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "units.csv"
            rng = np.random.default_rng(35)
            lines = ["experiment_id,unit_id,observation_id,condition,outcome"]
            for e in range(3):
                for unit in range(8):
                    mu = unit % 2 + rng.normal()
                    for j in range(4):
                        lines.append(f"{e},{unit},{j},{unit%2},{mu+rng.normal()}")
            p.write_text("\n".join(lines), "utf8")
            args = SimpleNamespace(rscript=None, input=p, mode="design", sheet="")
            if r_check.execute(args)["status"] == "MISSING_ASSET":
                self.skipTest("jsonlite missing")
            args.mode = "mixed"
            result = r_check.execute(args)
            if result["status"] == "MISSING_ASSET":
                self.skipTest("nlme missing")
            self.assertEqual((result["n_units"], result["n_observations"]), (24, 96))
            self.assertIn("ci", result)
            p.write_text("\n".join(lines + [lines[-1]]), "utf8")
            self.assertEqual(r_check.execute(args)["status"], "CHECK_ROWS")

    def test_r_controls(self):
        if not r_check._find_rscript():
            self.skipTest("R not installed")
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "control.txt"
            args = SimpleNamespace(rscript=None, input=p, mode="statcheck", sheet="")
            p.write_text("t(20) = 2.50, p = .021. t(20) = 2.50, p = .420", "utf8")
            res = r_check.execute(args)
            if res["status"] == "MISSING_ASSET":
                self.skipTest("Optional R packages missing")
            self.assertEqual([x["error"] for x in res["rows"]], [False, True])
            p.write_text("*** p < .001", "utf8")
            self.assertEqual(r_check.execute(args)["status"], "NO_EXTRACTABLE_TESTS")
            p.write_text("", "utf8")
            self.assertEqual(r_check.execute(args)["status"], "NO_INPUT")
            args.input = Path(tmp) / "design.csv"
            args.mode = "design"
            args.input.write_text("id,value\n1,2", "utf8")
            self.assertEqual(r_check.execute(args)["status"], "MISSING_KEYS")
