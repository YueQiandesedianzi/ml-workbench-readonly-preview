from __future__ import annotations

from copy import deepcopy
import hashlib
from http.client import HTTPConnection
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest


ROOT = Path(__file__).resolve().parents[1]
CASE_FILES = (
    "events.jsonl",
    "events_sklearn.jsonl",
    "events_features.jsonl",
    "events_credit.jsonl",
    "events_meta.jsonl",
    "events_ensemble.jsonl",
)


def load_server():
    path = ROOT / "frontend" / "server.py"
    spec = importlib.util.spec_from_file_location("readonly_regression_server", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


SERVER = load_server()


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ReadonlyRegressionTests(unittest.TestCase):
    """Adversarial checks for release completeness and the public read-only boundary."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.original_hashes = {name: sha256(ROOT / name) for name in CASE_FILES}
        cls.httpd = SERVER.ThreadingHTTPServer(("127.0.0.1", 0), SERVER.Handler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.port = cls.httpd.server_address[1]

    @classmethod
    def tearDownClass(cls) -> None:
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=10)
        for name, old_hash in cls.original_hashes.items():
            if sha256(ROOT / name) != old_hash:
                raise AssertionError(f"Regression tests modified original log: {name}")

    def request(self, method: str, path: str, body: bytes | None = None):
        connection = HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            connection.request(
                method,
                path,
                body=body,
                headers={"Origin": "https://untrusted.example", "Content-Type": "text/plain"},
            )
            response = connection.getresponse()
            return response.status, response.headers, response.read()
        finally:
            connection.close()

    def assert_safe_json_error(self, headers, body: bytes) -> None:
        self.assertEqual(json.loads(body), {"error": "not found"})
        self.assertIsNone(headers.get("Access-Control-Allow-Origin"))
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(headers.get("Referrer-Policy"), "no-referrer")
        self.assertIn("script-src 'self'", headers.get("Content-Security-Policy", ""))
        text = body.decode("utf-8", errors="replace")
        self.assertNotIn("Traceback", text)
        self.assertNotIn(str(ROOT), text)

    def test_missing_snapshot_is_not_returned_as_a_healthy_case(self) -> None:
        with tempfile.TemporaryDirectory(prefix="workbench-missing-http-") as temp:
            workspace = Path(temp)
            for name in CASE_FILES[1:]:
                shutil.copy2(ROOT / name, workspace / name)
            original_workspace = SERVER.WORKSPACE
            try:
                SERVER.WORKSPACE = workspace
                status, headers, body = self.request("GET", "/api/cases")
                self.assertIn(status, (200, 503))
                payload = json.loads(body)
                rows = payload if isinstance(payload, list) else payload.get("cases", [])
                cases = {case["file"]: case for case in rows}
                self.assertFalse(cases["events.jsonl"]["exists"])
                self.assertIsNone(headers.get("Access-Control-Allow-Origin"))
                self.assertNotIn("Traceback", body.decode("utf-8", errors="replace"))
                self.assertNotIn(str(ROOT), body.decode("utf-8", errors="replace"))

                status, headers, body = self.request("GET", "/api/case?name=events.jsonl")
                self.assertIn(status, (404, 503), body.decode("utf-8", errors="replace"))
                self.assertIsNone(headers.get("Access-Control-Allow-Origin"))
                self.assertNotIn("Traceback", body.decode("utf-8", errors="replace"))
                self.assertNotIn(str(ROOT), body.decode("utf-8", errors="replace"))
            finally:
                SERVER.WORKSPACE = original_workspace

    def test_dump_rejects_an_incomplete_release(self) -> None:
        with tempfile.TemporaryDirectory(prefix="workbench-missing-dump-") as temp:
            workspace = Path(temp)
            frontend = workspace / "frontend"
            frontend.mkdir()
            shutil.copy2(ROOT / "frontend" / "server.py", frontend / "server.py")
            # server.py 现在按路径加载同目录的只读门禁适配层。
            shutil.copy2(ROOT / "frontend" / "mms.py", frontend / "mms.py")
            for name in CASE_FILES[1:]:
                shutil.copy2(ROOT / name, workspace / name)
            env = os.environ.copy()
            env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
            proc = subprocess.run(
                [sys.executable, "-B", str(frontend / "server.py"), "--dump"],
                cwd=workspace,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                env=env,
            )
            output = proc.stdout + proc.stderr
            self.assertNotEqual(proc.returncode, 0, output)
            self.assertIn("events.jsonl", output)

    def test_reconstruct_does_not_mutate_source_events(self) -> None:
        events = [
            json.loads(line)
            for line in (ROOT / "events.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        original = deepcopy(events)
        first = SERVER.reconstruct_case(events)
        self.assertEqual(events, original)
        self.assertEqual(SERVER.reconstruct_case(events), first)

    def test_event_stream_matches_source_and_frontend_contract(self) -> None:
        """The ledger needs complete curated events, not only type/origin labels."""
        for name in CASE_FILES:
            with self.subTest(case=name):
                source = [
                    json.loads(line)
                    for line in (ROOT / name).read_text(encoding="utf-8").splitlines()
                    if line.strip()
                ]
                status, _, body = self.request("GET", "/api/case?name=" + name)
                self.assertEqual(status, 200)
                stream = json.loads(body)["event_stream"]
                self.assertEqual(len(stream), len(source))
                for actual, expected in zip(stream, source):
                    self.assertEqual(actual["type"], expected["type"])
                    self.assertEqual(actual["ts"], expected["ts"])
                    self.assertEqual(actual["origin"], expected.get("origin", "script"))
                    self.assertEqual(actual["payload"], expected["payload"])

    def test_static_and_api_allowlist_rejects_local_file_disclosure(self) -> None:
        paths = (
            "/README.md",
            "/frontend/server.py",
            "/events.jsonl",
            "/../README.md",
            "/%2e%2e/README.md",
            "/..%2fREADME.md",
            "/%2e%2e%5cREADME.md",
            "/api/case",
            "/api/case?name=",
            "/api/case?name=../../README.md",
            "/api/case?name=%2e%2e%2fREADME.md",
            "/api/case?name=events.jsonl%00",
            "/api/case?name=events.jsonl/..",
            "/api/case?name=%E0%A4%A",
            "/api/cases/..",
        )
        for path in paths:
            with self.subTest(path=path):
                status, headers, body = self.request("GET", path)
                self.assertEqual(status, 404)
                self.assert_safe_json_error(headers, body)

    def test_every_write_or_unimplemented_method_is_safe(self) -> None:
        marker = b"regression-marker-<img src=x onerror=alert(1)>"
        routes = ("/", "/api/cases", "/api/run?name=events.jsonl", "/not-a-route")
        for route in routes:
            for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "HEAD"):
                with self.subTest(method=method, route=route):
                    status, headers, body = self.request(method, route, marker)
                    self.assertEqual(status, 405 if method == "POST" else 501)
                    self.assertIsNone(headers.get("Access-Control-Allow-Origin"))
                    self.assertNotIn(marker, body)
                    if method == "POST":
                        self.assertEqual(headers.get("Allow"), "GET")
        self.assertFalse(SERVER.SESSIONS.exists())


if __name__ == "__main__":
    unittest.main()
