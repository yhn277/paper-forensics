import gzip, json, tempfile, unittest
from unittest.mock import patch
from pathlib import Path
from urllib.error import HTTPError
import acquire_data as ac
import acquisition_report as report
import repositories as repo
import fetch_source_data as fs
from adapters.table_audit import scan

DATA = b"value,id\n3.1,1\n4.5,2\n6.8,3\n9.3,4\n13.0,5\n"
URL = "https://example.org/sample.csv"


class Acquisition(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p = Path(tmp.name)

    def test_discovery(self):
        html = '<section><h2>Data availability</h2><a href="#ref-1">1</a> GSE1234</section><p id="ref-1"><a href="https://doi.org/10.5281/zenodo.10080908">data</a></p> GSE9999'
        self.assertCountEqual(
            repo.ids(repo.availability(html)),
            [("GEO", "GSE1234"), ("Zenodo", "10080908")],
        )
        self.assertIn(("Figshare", "12345.3"), repo.ids("10.6084/m9.figshare.12345.v3"))
        self.assertIn(("Mendeley", "4rt6wxspxg.1"), repo.ids("10.17632/4rt6wxspxg.1"))
        self.assertEqual(
            repo.ids("PRJNA1234 PXD030061"),
            [("SRA", "PRJNA1234"), ("PRIDE", "PXD030061")],
        )

    def test_related(self):
        def result(k, typ="Dataset"):
            return dict(
                id=k,
                attributes=dict(
                    types=dict(resourceTypeGeneral=typ),
                    relatedIdentifiers=[
                        dict(relatedIdentifier=k, relationType="IsSupplementTo")
                    ],
                ),
            )

        self.assertEqual(
            list(
                repo.related(
                    "a",
                    lambda u: dict(
                        data=[result("a"), result("b"), result("a", "Software")]
                    ),
                )
            ),
            ["a"],
        )

    def test_providers(self):
        cases = {
            "Zenodo": [dict(files=[dict(key="a.csv", links=dict(self=URL))])],
            "Figshare": [dict(files=[dict(name="a.csv", downloadUrl=URL)])],
            "Dryad": [
                {"_links": {"stash:version": {"href": "/v"}}},
                {
                    "_embedded": {
                        "stash:files": [
                            {
                                "path": "a.csv",
                                "_links": {"stash:download": {"href": URL}},
                            }
                        ]
                    },
                    "_links": {},
                },
            ],
            "Mendeley": [
                [dict(filename="a.csv", content_details=dict(download_url=URL))]
            ],
            "GitHub": [
                dict(default_branch="main"),
                [dict(path="a.csv", type="file", download_url=URL)],
            ],
            "OSF": [
                dict(data=[], links=dict(next=URL)),
                dict(
                    data=[
                        dict(
                            attributes=dict(kind="file", name="a.csv"),
                            links=dict(download=URL),
                        )
                    ],
                    links={},
                ),
            ],
            "PRIDE": [[dict(publicFileLocations=[dict(value=URL)], fileName="a.csv")]],
        }
        for db, res in cases.items():
            with self.subTest(db=db):
                files, notes = repo.resolve(
                    db,
                    "abc/def" if db == "GitHub" else "12345.1",
                    lambda u: json.dumps(res.pop(0)),
                )
                self.assertEqual(files, [repo.file("a.csv", URL)])
                self.assertFalse(notes)
        self.assertEqual(
            len(
                repo.resolve(
                    "GEO",
                    "GSE123",
                    lambda u: b'<a href="GSE123.csv"></a>' if "suppl" in u else b"",
                )[0]
            ),
            1,
        )
        self.assertIn(
            "RUN_METADATA_ONLY",
            repo.resolve("SRA", "SRP123", lambda u: '[{"run_accession":"SRR123"}]')[1],
        )
        for k in ("EGA", "dbGaP"):
            self.assertEqual(repo.resolve(k, "x", None), ([], ["CONTROLLED"]))

    def test_validation(self):
        with patch.object(fs, "_get", return_value=(URL, gzip.compress(DATA))):
            self.assertEqual(
                fs.download((1, URL, self.p, True), checksum="md5:bad")["status"],
                "FETCH_FAILED",
            )
            d = fs.download((2, URL, self.p, True), filename="a.tsv.gz")
            self.assertEqual(d["status"], "FETCH_FAILED")
            d = fs.download((3, URL, self.p, True), filename="a.csv.gz")
            self.assertEqual((self.p / d["file"]).read_bytes(), DATA)
        with self.assertRaises(ValueError):
            fs.check_url("https://127.0.0.1/x")

    def test_groups(self):
        paths = [self.p / k for k in ("a.csv", "b.csv", "c.csv")]
        for p in paths:
            p.write_bytes(DATA)
        d = scan(paths, groups={"a.csv": "a", "b.csv": "b", "c.csv": "b"})
        self.assertEqual(d["guards"]["different_datasets"], 2)
        self.assertEqual(d["coverage"]["possible"], 1)
        self.assertEqual(d["n_hits"], 1)

    def invoke(self, run, *args):
        with patch(
            "sys.argv",
            ["acquire", "--run-dir", str(self.p / run), "--no-r", *map(str, args)],
        ):
            self.assertEqual(ac.main(), 3)
        doc = {}
        report.attach(doc, self.p / run)
        return doc

    def test_blocked_then_supplement(self):
        e = self.p / "e.json"
        e.write_text(
            json.dumps([dict(label="<script>", dataset="Direct", name="sample.csv")])
        )
        with patch.object(
            fs, "_get", side_effect=HTTPError(URL, 403, "Forbidden", {}, None)
        ):
            d = self.invoke("one", "--raw-url", URL + "?token=secret", "--expect", e)
        self.assertNotIn("secret", json.dumps(d))
        self.assertEqual(d["numeric_track"]["status"], "UNAVAILABLE")
        for lite in [True, False]:
            html = report.section(d, lite)
            self.assertIn("HTTP 403", html)
            self.assertIn("下一轮", html)
            self.assertNotIn("<script>", html)
        p = self.p / "sample.csv"
        p.write_bytes(DATA)
        with patch.object(fs, "_get", side_effect=AssertionError):
            d = self.invoke(
                "two", "--previous", self.p / "one", "--supplement", "Direct=" + str(p)
            )
            self.assertEqual(d["acquisition"]["expected"][0]["state"], "SCREENED")
            self.assertEqual(d["numeric_track"]["status"], "PARTIAL")
            d = self.invoke(
                "three",
                "--previous",
                self.p / "two",
                "--supplement",
                "Direct=" + str(p),
            )
            self.assertEqual(d["acquisition"]["totals"]["unique"], 1)
            self.assertIn("用户补交", report.section(d))

    def test_file_limit_and_checksum(self):
        with patch.object(
            ac,
            "records",
            return_value=[
                (
                    dict(
                        dataset="Zenodo:1234",
                        provider="Zenodo",
                        via="explicit",
                        listed=2,
                        notes=[],
                    ),
                    [
                        repo.file("bad.csv", URL, checksum="md5:bad"),
                        repo.file("extra.csv", URL + "2"),
                    ],
                )
            ],
        ), patch.object(fs, "_get", return_value=(URL, DATA)):
            d = self.invoke("cap", "--record", "10.5281/zenodo.1234", "--limit", "1")
            self.assertEqual(
                [f["status"] for f in d["acquisition"]["files"]],
                ["REJECTED", "FILE_LIMIT"],
            )
            self.assertFalse(list((self.p / "cap/source_data").glob("*.csv")))

    def test_pdf(self):
        import fitz

        with fitz.open() as f:
            f.new_page().insert_text(
                (30, 60),
                "10.1038/s41586-023-06900-0\nData availability\nGSE1234\nReferences\nGSE9999",
            )
            f.save(self.p / "a.pdf")
        from types import SimpleNamespace

        with patch.object(fs, "article_page", side_effect=OSError):
            doi, _, _, t, _ = ac.paper(
                SimpleNamespace(
                    doi=None, pdf=self.p / "a.pdf", url=None, statement=None
                )
            )
        self.assertEqual(doi, "10.1038/s41586-023-06900-0")
        self.assertEqual(repo.ids(t), [("GEO", "GSE1234")])
