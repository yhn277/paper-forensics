"""End-to-end tests for the optional R workers and user-facing fallbacks."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import math
import subprocess
import tempfile
import unittest

import download_r
import r_check
import render_report
import review


class FallbackTests(unittest.TestCase):
    def test_no_download_if_present_or_offline(self):
        with patch.object(
            download_r, "_find_rscript", return_value="Rscript"
        ), patch.object(download_r, "fetch") as f:
            self.assertEqual(download_r.ensure(Path("."))["status"], "PRESENT")
            f.assert_not_called()
        with patch.object(download_r, "_find_rscript", return_value=None), patch.object(
            download_r, "fetch"
        ) as f:
            self.assertEqual(
                download_r.ensure(Path("."), offline=True)["status"], "OFFLINE"
            )
            f.assert_not_called()

    def test_mirrors_and_failure(self):
        def fake(url, path, limit):
            if "cran.r-project" in url:
                raise OSError("first mirror unavailable")
            if url.endswith("/"):
                path.write_text('<a href="R-4.6.2-win.exe">R</a>')
            else:
                path.write_bytes(b"MZ" + b"0" * 1024**2)

        with tempfile.TemporaryDirectory() as td, patch.object(
            download_r, "_find_rscript", return_value=None
        ), patch.object(
            download_r.platform, "system", return_value="Windows"
        ), patch.object(
            download_r.platform, "machine", return_value="AMD64"
        ), patch.object(
            download_r, "fetch", side_effect=fake
        ):
            state = download_r.ensure(Path(td))
            self.assertEqual(state["status"], "DOWNLOADED")
            self.assertFalse(state["installed"])
            path = Path(state["path"])
            path.write_bytes(b"existing")
            self.assertEqual(download_r.ensure(Path(td))["status"], "DOWNLOAD_FAILED")
            self.assertEqual(path.read_bytes(), b"existing")

    def test_macos_linux_artifacts(self):
        def fake(url, path, limit):
            path.write_text(
                '<a href="sonoma-arm64/base/R-4.6.2-arm64.pkg">R</a><a href="big-sur-x86_64/base/R-4.6.2-x86_64.pkg">R</a>'
            )

        with tempfile.TemporaryDirectory() as td, patch.object(
            download_r, "fetch", side_effect=fake
        ):
            for arch in ("arm64", "x86_64"):
                self.assertTrue(
                    download_r.artifact("", Path(td), "Darwin", arch)[0].endswith(
                        arch + ".pkg"
                    )
                )
            self.assertTrue(
                download_r.artifact("", Path(td), "Linux", "x86_64")[0].endswith(
                    ".tar.gz"
                )
            )

    def test_numeric_disclosure(self):
        led = dict(
            run=dict(mode="full"),
            findings=[],
            candidates=[],
            slot_status=[dict(slot="num.grim_pvalue", status="RUN")],
        )
        self.assertEqual(review.numeric_status(led), "UNAVAILABLE")
        for state in ("UNAVAILABLE", "PARTIAL", "RUN"):
            led["slot_status"] = [dict(slot="num.duplicate", status=state)]
            for page in (
                render_report.build_html(led, Path("."), True),
                render_report.render_lite(led),
            ):
                self.assertEqual(
                    page.count('id="numeric-request"'), int(state != "RUN")
                )
                self.assertEqual(review.TABLE_REQUEST in page, state != "RUN")
        self.assertFalse(review.numeric_notice(dict(run=dict(mode="quick"))))


class RealPackages(unittest.TestCase):
    def setUp(self):
        exe = r_check._find_rscript()
        if not exe:
            self.skipTest("Rscript missing")
        packages = 'c("jsonlite","nlme","readxl","emmeans","effectsize","metafor")'
        probe = subprocess.run(
            [
                exe,
                "--vanilla",
                "-e",
                f"quit(status=as.integer(!all(vapply({packages},requireNamespace,logical(1),quietly=TRUE))))",
            ],
            capture_output=True,
            timeout=60,
        )
        if probe.returncode:
            self.skipTest("optional R packages missing")
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def check_run(self, mode, path, sheet=""):
        row = r_check.execute(
            SimpleNamespace(mode=mode, input=path, sheet=sheet, rscript=None)
        )
        self.assertEqual(row["status"], "PARTIAL", row)
        self.assertEqual(row["warnings"], [])
        self.assertEqual(row["findings"], [])
        return row

    def test_xlsx_contrasts_and_g(self):
        try:
            import openpyxl
        except ImportError:
            self.skipTest("openpyxl missing")
        for groups in (2, 3):
            book = openpyxl.Workbook()
            sh = book.create_sheet("数据 表")
            sh.append(
                ["experiment_id", "unit_id", "observation_id", "condition", "outcome"]
            )
            for j in range(groups):
                for u in range(5):
                    for t, y in enumerate([-0.2, 0.2]):
                        sh.append(
                            ["E1", f"U{j}-{u}", str(t), "ABC"[j], u + 1 + 2 * j + y]
                        )
            path = self.folder / "sample.xlsx"
            book.save(path)
            book.close()
            res = self.check_run("mixed", path, "数据 表")
            self.assertEqual(
                (res["n_units"], res["n_observations"]), (5 * groups, 10 * groups)
            )
            pairs = res["contrasts"]
            expected = [-2] if groups == 2 else [-2, -4, -2]
            self.assertEqual(len(pairs), len(expected))
            for row, e in zip(pairs, expected):
                self.assertAlmostEqual(row["estimate"], e, places=5)
            if groups == 2:
                j8 = math.gamma(4) / (2 * math.gamma(3.5))
                self.assertAlmostEqual(
                    res["effect"][0]["Hedges_g"], -2 * j8 / math.sqrt(2.5), places=6
                )
            else:
                self.assertAlmostEqual(pairs[1]["p.value"], 0.00463404, delta=0.00002)
                self.assertAlmostEqual(
                    pairs[0]["p.value"], pairs[2]["p.value"], places=6
                )

    def test_reml(self):
        path = self.folder / "effects.csv"
        path.write_text("experiment_id,yi,vi\na,1,.25\nb,2,.25\nc,3,.25\n", "utf8")
        result = self.check_run("meta", path)
        self.assertEqual(result["k"], 3)
        self.assertAlmostEqual(result["estimate"], 2)
        self.assertAlmostEqual(result["tau2"], 0.75)
        for observed, expected in zip(
            result["ci"], [2 - 4.30265273 / math.sqrt(3), 2 + 4.30265273 / math.sqrt(3)]
        ):
            self.assertAlmostEqual(observed, expected, places=6)


if __name__ == "__main__":
    unittest.main()
