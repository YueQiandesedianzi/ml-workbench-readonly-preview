"""Read-only HTTP contract for the stage-one freeze summary."""

import hashlib
import json
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase
from unittest.mock import patch

from frontend import server


class PreflightPreviewTests(TestCase):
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

    def request(self, method, path, headers=None):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=5)
        try:
            conn.request(method, path, headers=headers or {})
            response = conn.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            conn.close()

    def test_assets_and_pending_report(self):
        status, _, body = self.request("GET", "/preflight")
        self.assertEqual(status, 200)
        page = body.decode("utf-8")
        self.assertIn("冻结预检", page)
        self.assertNotIn("案例回放", page)
        self.assertNotIn('role="tablist"', page)
        self.assertIn('id="task-directory"', page)
        self.assertIn(b'href="/workbench-shell.css"', body)
        self.assertIn(b'href="/workbench-shell.css"', self.request("GET", "/viscosity")[2])
        status, headers, _ = self.request("GET", "/workbench-shell.css")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "text/css; charset=utf-8")
        for path in ("/preflight.js", "/preflight.css", "/viscosity", "/api/cases"):
            self.assertEqual(self.request("GET", path)[0], 200)
        endpoint = "/api/workbench/preflight"
        with patch.object(server, "PREFLIGHT_REPORT", None):
            self.assertFalse(json.loads(self.request("GET", endpoint)[2])["configured"])
        with TemporaryDirectory() as directory:
            report_file = Path(directory).resolve() / "preflight.json"
            with patch.object(server, "PREFLIGHT_REPORT", report_file):
                result = json.loads(self.request("GET", endpoint)[2])
                self.assertTrue(result["configured"])
                self.assertFalse(result["ready"])

    def test_summary_endpoint_accepts_only_same_origin_and_fixed_report(self):
        document = {
            "schema_version": 1,
            "status": "awaiting_review",
            "training_runs": 0,
            "tasks": [{
                "id": "test",
                "title": "中文标签",
                "task_type": "binary",
                "labels": ["低", "高"],
                "freeze": {"inner_folds": [
                    {"fold": 1, "validation": {"rows": 4, "class_counts": {"低": 2, "高": 2}}},
                ]},
            }],
        }
        endpoint = "/api/workbench/preflight"
        with TemporaryDirectory() as directory:
            report_file = Path(directory).resolve() / "preflight.json"
            report_file.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
            with patch.object(server, "PREFLIGHT_REPORT", report_file):
                status, headers, body = self.request("GET", endpoint)
                self.assertEqual(status, 200)
                self.assertEqual(headers["Cache-Control"], "no-store")
                self.assertEqual(json.loads(body)["report"], document)
                self.assertEqual(self.request("GET", endpoint + "?file=other.json")[0], 404)
                self.assertEqual(self.request("GET", endpoint, {"Host": "example.net"})[0], 403)
                self.assertEqual(self.request("GET", endpoint, {"Origin": "https://example.net"})[0], 403)
                self.assertEqual(self.request("GET", endpoint, {"Sec-Fetch-Site": "cross-site"})[0], 403)
                self.assertEqual(self.request("POST", endpoint)[0], 405)
                report_file.write_text('{"schema_version": 0}', encoding="utf-8")
                self.assertEqual(self.request("GET", endpoint)[0], 503)

    def test_synthetic_source_download_requires_matching_report_and_digest(self):
        endpoint = "/api/workbench/synthetic-source"
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            raw = root / "sources" / "synthetic_pu_tensile.csv"
            raw.parent.mkdir()
            body = b"formulation_id,tensile_strength_mpa\nF01,25.4\n"
            raw.write_bytes(body)
            report = root / "preflight.json"
            document = {"schema_version": 1, "tasks": [{
                "id": "synthetic-pu-tensile",
                "source": {"path": "sources/synthetic_pu_tensile.csv",
                           "sha256": hashlib.sha256(body).hexdigest()},
            }]}
            with patch.object(server, "PREFLIGHT_REPORT", report):
                report.write_text(json.dumps(document), encoding="utf-8")
                self.assertEqual(self.request("GET", endpoint)[0], 404)
                document["data_kind"] = "synthetic"
                report.write_text(json.dumps(document), encoding="utf-8")
                self.assertEqual(self.request("GET", endpoint, {"Host": "example.net"})[0], 403)
                self.assertEqual(self.request("GET", endpoint + "?source=other.csv")[0], 404)
                status, headers, actual = self.request("GET", endpoint)
                self.assertEqual((status, actual), (200, body))
                self.assertEqual(headers["Content-Disposition"], 'attachment; filename="synthetic_pu_tensile.csv"')
                raw.write_bytes(b"unexpected replacement")
                self.assertEqual(self.request("GET", endpoint)[0], 503)
