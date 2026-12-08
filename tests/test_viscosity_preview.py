"""Read-only HTTP contract for the PU viscosity comparison view."""

import json
from hashlib import sha256
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from frontend import server


class ViscosityPreviewTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.thread = Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=2)

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.project = Path(directory.name).resolve()
        self.deliverables = self.project / "deliverables"
        self.deliverables.mkdir()
        project_patch = patch.object(server, "WORKBENCH_PROJECT", self.project)
        project_patch.start()
        self.addCleanup(project_patch.stop)

    def request(self, method, path, headers=None):
        connection = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=5)
        try:
            connection.request(method, path, headers=headers or {})
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def write_comparison(self, document):
        (self.deliverables / server.COMPARISON_FILE).write_text(json.dumps(document), encoding="utf-8")

    def write_fixture(self):
        archive = self.deliverables / server.REPRODUCTION_FILE
        source = b"# Synthetic HTTP fixture. Only displayed as text.\n"
        with ZipFile(archive, "w") as package:
            package.writestr(f"source/{server.REPRODUCTION_MODULE}", source)
            package.writestr("fixture.txt", "Synthetic HTTP fixture.\n")
        document = {
            "schema_version": 1,
            "project": {"id": "fixture", "name": "Synthetic fixture"},
            "dataset": {"rows": 1, "groups": 1, "unit": "Pa·s"},
            "protocol": {"id": "fixture", "strategy": "group", "folds": 2},
            "runs": [{
                "id": "fixture",
                "round_id": "round-2",
                "algorithm": {"path": server.REPRODUCTION_MODULE, "sha256": sha256(source).hexdigest()},
            }],
            "reproduction": {"filename": archive.name, "sha256": sha256(archive.read_bytes()).hexdigest()},
        }
        self.write_comparison(document)
        return document, archive, source

    def test_page_and_configuration_states(self):
        status, _, body = self.request("GET", "/viscosity")
        self.assertEqual(status, 200)
        self.assertIn("流程与轮次对照", body.decode())
        self.assertIn("最低温测点", body.decode())
        for path in ("/viscosity.js", "/viscosity.css", "/api/cases"):
            self.assertEqual(self.request("GET", path)[0], 200)
        with patch.object(server, "WORKBENCH_PROJECT", None):
            status, _, body = self.request("GET", "/api/workbench/comparison")
            self.assertEqual(status, 200)
            self.assertFalse(json.loads(body)["configured"])
        _, _, body = self.request("GET", "/api/workbench/comparison")
        self.assertTrue(json.loads(body)["configured"])
        self.assertFalse(json.loads(body)["ready"])

    def test_comparison_and_verified_download(self):
        document, archive, _ = self.write_fixture()
        status, headers, body = self.request("GET", "/api/workbench/comparison")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        payload = json.loads(body)
        self.assertEqual(payload["comparison"], document)
        self.assertTrue(payload["reproduction_available"])
        route = f"/api/workbench/{archive.name}"
        status, headers, body = self.request("GET", route)
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "application/zip")
        self.assertEqual(headers["Content-Disposition"], f'attachment; filename="{archive.name}"')
        self.assertEqual(body, archive.read_bytes())
        archive.write_bytes(b"changed since registration")
        self.assertEqual(self.request("GET", route)[0], 409)

    def test_source_is_verified_before_display(self):
        document, _, source = self.write_fixture()
        route = "/api/workbench/module-source"
        status, _, body = self.request("GET", route)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["source"].encode(), source)
        document["runs"][0]["algorithm"]["sha256"] = "0" * 64
        self.write_comparison(document)
        self.assertEqual(self.request("GET", route)[0], 409)

    def test_algorithm_selection_uses_registered_round_and_archive_member(self):
        document, archive, original = self.write_fixture()
        path = "workbench/algorithms/random_forest_log.py"
        transformed = b"# Synthetic log round fixture.\n"
        andrade_path = "workbench/algorithms/andrade.py"
        andrade = b"# Synthetic Andrade round fixture.\n"
        full_curve_path = "workbench/algorithms/andrade_full_curve.py"
        full_curve = b"# Synthetic complete curve round fixture.\n"
        with ZipFile(archive, "a") as package:
            package.writestr(f"source/{path}", transformed)
            package.writestr(f"source/{andrade_path}", andrade)
            package.writestr(f"source/{full_curve_path}", full_curve)
        document["reproduction"]["sha256"] = sha256(archive.read_bytes()).hexdigest()
        document["runs"].append({
            "id": "log-fixture", "round_id": "round-3",
            "algorithm": {"path": path, "sha256": sha256(transformed).hexdigest()},
        })
        document["runs"].append({
            "id": "andrade-fixture", "round_id": "round-4",
            "algorithm": {"path": andrade_path, "sha256": sha256(andrade).hexdigest()},
        })
        document["runs"].append({
            "id": "full-curve-fixture", "round_id": "round-5",
            "algorithm": {"path": full_curve_path, "sha256": sha256(full_curve).hexdigest()},
        })
        self.write_comparison(document)
        route = "/api/workbench/module-source"
        for suffix, expected in (("", original), ("?round_id=round-2", original), ("?round_id=round-3", transformed),
                                 ("?round_id=round-4", andrade), ("?round_id=round-5", full_curve)):
            status, _, body = self.request("GET", route + suffix)
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["source"].encode(), expected)
        for suffix in ("?round_id=", "?round_id=unknown", "?round_id=round-3&round_id=round-2"):
            self.assertEqual(self.request("GET", route + suffix)[0], 404)

    def test_routes_are_local_read_only_and_fixed(self):
        _, archive, _ = self.write_fixture()
        comparison_route = "/api/workbench/comparison"
        archive_route = f"/api/workbench/{archive.name}"
        self.assertEqual(self.request("POST", archive_route)[0], 405)
        for route in (comparison_route, archive_route, "/api/workbench/module-source"):
            self.assertEqual(self.request("GET", route, {"Host": "other.test"})[0], 403)
            self.assertEqual(self.request("GET", route, {"Sec-Fetch-Site": "cross-site"})[0], 403)
            self.assertEqual(self.request("GET", route + "?name=other.txt")[0], 404)
        (self.deliverables / "other.txt").write_text("fixture", encoding="utf-8")
        self.assertEqual(self.request("GET", "/api/workbench/other.txt")[0], 404)
        self.write_comparison({"schema_version": 2})
        self.assertEqual(self.request("GET", comparison_route)[0], 503)
