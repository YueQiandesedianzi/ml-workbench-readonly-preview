from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
RUN_PROTOTYPES = "--run-prototypes" in sys.argv
# Replay metrics are recorded to four decimal places.
REPLAY_METRIC_TOLERANCE = 1e-4
FLOAT_ROUNDOFF = 1e-12
if RUN_PROTOTYPES:
    sys.argv.remove("--run-prototypes")

CASES = {
    "events.jsonl": (27, 3),
    "events_sklearn.jsonl": (18, 2),
    "events_features.jsonl": (27, 3),
    "events_credit.jsonl": (36, 4),
    "events_meta.jsonl": (42, 2),
    "events_ensemble.jsonl": (42, 3),
}
SCRIPTS = {
    "events.jsonl": "workbench_prototype.py",
    "events_sklearn.jsonl": "workbench_prototype_sklearn.py",
    "events_features.jsonl": "workbench_prototype_features.py",
    "events_credit.jsonl": "workbench_prototype_credit.py",
    "events_meta.jsonl": "workbench_prototype_meta.py",
    "events_ensemble.jsonl": "workbench_prototype_ensemble.py",
}

def load_server():
    path = ROOT / "frontend" / "server.py"
    spec = importlib.util.spec_from_file_location("readonly_workbench_server", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module

SERVER = load_server()

def parse_events(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()

def completed_runs(events: list[dict]) -> list[dict]:
    return [event["payload"] for event in events if event.get("type") == "run.completed"]

class PreviewTests(unittest.TestCase):
    def assert_replay_runs(self, case: str, expected: list[dict], actual: list[dict]) -> None:
        self.assertEqual(len(expected), len(actual))
        for expected_run, actual_run in zip(expected, actual):
            self.assertEqual(expected_run["config_snapshot"], actual_run["config_snapshot"])
            self.assertEqual(expected_run["seed"], actual_run["seed"])
            expected_metrics, actual_metrics = expected_run["metrics"], actual_run["metrics"]
            self.assertEqual(set(expected_metrics), set(actual_metrics))
            for key, expected_value in expected_metrics.items():
                actual_value = actual_metrics[key]
                if isinstance(expected_value, (int, float)) and not isinstance(expected_value, bool):
                    tolerance = REPLAY_METRIC_TOLERANCE
                    if (
                        case == "events_meta.jsonl" and key == "roc_auc" and expected_run["seed"] == 42
                        and expected_run["config_snapshot"] == {
                            "model": "gbm", "feat": "raw", "n_estimators": 80, "lr": 0.1, "max_depth": 5,
                        }
                    ):
                        # With the pinned libraries this AUC is 0.7692 on Windows and 0.7698 on Ubuntu.
                        tolerance = 6e-4
                    self.assertTrue(
                        math.isclose(
                            float(expected_value), float(actual_value),
                            rel_tol=1e-9, abs_tol=tolerance + FLOAT_ROUNDOFF,
                        ),
                        f"Metric {key}: expected {expected_value}, got {actual_value}",
                    )
                else:
                    self.assertEqual(expected_value, actual_value)

    def test_all_event_snapshots_and_run_links(self) -> None:
        total = 0
        for name, (expected_count, _) in CASES.items():
            with self.subTest(case=name):
                events = parse_events(ROOT / name)
                total += len(events)
                self.assertEqual(len(events), expected_count)
                self.assertTrue(all({"ts", "type", "payload"} <= set(event) for event in events))
                plans = {e["payload"]["id"] for e in events if e["type"] == "plan.proposed"}
                tasks = {e["payload"]["id"]: e["payload"] for e in events if e["type"] == "task.created"}
                runs = [e["payload"] for e in events if e["type"] == "run.completed"]
                self.assertTrue(runs)
                for run in runs:
                    self.assertIn(run["plan_id"], plans)
                    self.assertIn(run["task_id"], tasks)
                    self.assertTrue(run.get("hypothesis_id"))
                    self.assertEqual(run["hypothesis_id"], tasks[run["task_id"]]["input_contract"]["hypothesis_id"])
        self.assertEqual(total, 192)

    def test_reconstruct_all_cases(self) -> None:
        for name, (event_count, round_count) in CASES.items():
            with self.subTest(case=name):
                events = parse_events(ROOT / name)
                data = SERVER.reconstruct_case(events)
                self.assertEqual(data["events_count"], event_count)
                self.assertEqual(len(data["rounds"]), round_count)
                self.assertEqual(len(data["event_stream"]), event_count)
                self.assertIsNone(SERVER.current_open_plan(events))

    def test_local_markdown_assets_exist(self) -> None:
        documents = [ROOT / "README.md", ROOT / "docs" / "机器学习建模探索工作台-产品设计文档.md"]
        checked = 0
        for document in documents:
            text = document.read_text(encoding="utf-8")
            for link in re.findall(r"\[[^]]*\]\(([^)]+)\)|!\[[^]]*\]\(([^)]+)\)", text):
                target = next(item for item in link if item)
                if "://" in target or target.startswith("#"):
                    continue
                target = target.split("#", 1)[0].strip("<>")
                if not target:
                    continue
                with self.subTest(document=document.name, target=target):
                    self.assertTrue((document.parent / target).exists(), target)
                checked += 1
        self.assertGreaterEqual(checked, 4)

    def test_dump_reports_all_cases(self) -> None:
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        proc = subprocess.run(
            [sys.executable, "-B", str(ROOT / "frontend" / "server.py"), "--dump"],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
            env=env, timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for count, rounds in CASES.values():
            self.assertIn(f"events={count} rounds={rounds}", proc.stdout)
        self.assertEqual(proc.stdout.count("events="), 6)

    def test_frontend_has_no_write_controls_and_escapes_html(self) -> None:
        html = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
        javascript = (ROOT / "frontend" / "app.js").read_text(encoding="utf-8")
        self.assertNotIn('id="runBtn"', html)
        self.assertNotIn('id="planRationale"', html)
        for element_id in set(re.findall(r'\$\("#([A-Za-z0-9_]+)"\)', javascript)):
            self.assertIn(f'id="{element_id}"', html, f"Missing HTML element: {element_id}")
        self.assertNotIn("postAction", javascript)
        self.assertNotIn("/api/run", javascript)
        self.assertNotIn("/api/action", javascript)
        self.assertIn("function esc(value)", javascript)
        self.assertNotIn("$" + "{r.rationale || \"\"}", javascript)
        node = shutil.which("node")
        if node:
            start = javascript.index("function esc(value)")
            end = javascript.index("function fmt", start)
            helper = javascript[start:end]
            payload = '<img src=x onerror="alert(\'x\')">&'
            expected = "&lt;img src=x onerror=&quot;alert(&#39;x&#39;)&quot;&gt;&amp;"
            script = helper + "\nconst actual = esc(" + json.dumps(payload) + ");\n"
            script += "if (actual !== " + json.dumps(expected) + ") { throw new Error(actual); }\n"
            proc = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            check = subprocess.run([node, "--check", str(ROOT / "frontend" / "app.js")], capture_output=True, text=True, timeout=30)
            self.assertEqual(check.returncode, 0, check.stderr)

    def test_hash_deeplink_contract(self) -> None:
        """URL hash 深链：#case=<file> 载入对应案例，#project 进入门禁视图；非法值归一。"""
        javascript = (ROOT / "frontend" / "app.js").read_text(encoding="utf-8")
        for token in ("function parseHash", "function writeHash", 'raw === "project"',
                      '"case="', 'addEventListener("hashchange"', 'addEventListener("popstate"',
                      "history.pushState", "looksLikeCaseAnchor"):
            self.assertIn(token, javascript, f"missing deeplink piece: {token}")
        node = shutil.which("node")
        if not node:
            self.skipTest("node unavailable for the parseHash unit probe")
        start = javascript.index("function caseHash(file)")
        end = javascript.index("async function applyHashTarget", start)
        helper = javascript[start:end]
        script = (
            helper
            + "\nconst allCases = [{ file: 'events_credit.jsonl' }, { file: 'events_meta.jsonl' }];"
            + "\nlet viewMode = 'case'; let currentCase = null;"
            + "\nfunction expect(actual, expected, label) {"
            + "\n  const a = JSON.stringify(actual), b = JSON.stringify(expected);"
            + "\n  if (a !== b) throw new Error(label + ': got ' + a + ', want ' + b); }"
            + "\nlocation = { hash: '#case=' + encodeURIComponent('events_meta.jsonl') };"
            + "\nexpect(parseHash(), { view: 'case', file: 'events_meta.jsonl' }, 'valid case');"
            + "\nlocation = { hash: '#project' };"
            + "\nexpect(parseHash(), { view: 'project' }, 'project');"
            + "\nlocation = { hash: '#projects' };"
            + "\nexpect(parseHash(), null, 'project-like must be exact');"
            + "\nlocation = { hash: '#case=bogus.jsonl' };"
            + "\nexpect(parseHash(), null, 'unknown file');"
            + "\nexpect(looksLikeCaseAnchor(), true, 'unknown-but-shaped');"
            + "\nlocation = { hash: '#garbage' };"
            + "\nexpect(parseHash(), null, 'unrecognized');"
            + "\nexpect(looksLikeCaseAnchor(), false, 'garbage is not case');"
            + "\nlocation = { hash: '' };"
            + "\nexpect(parseHash(), null, 'empty');"
            + "\nexpect(normalizeAnchor(), '#case=events_credit.jsonl', 'defaults to first case');"
            + "\ncurrentCase = 'events_meta.jsonl';"
            + "\nexpect(normalizeAnchor(), '#case=events_meta.jsonl', 'follows current case');"
            + "\nviewMode = 'project';"
            + "\nexpect(normalizeAnchor(), '#project', 'follows project view');"
            + "\nconsole.log('parseHash probes ok');\n"
        )
        proc = subprocess.run([node, "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    @unittest.skipUnless(RUN_PROTOTYPES, "pass --run-prototypes for real isolated ML runs")
    def test_real_prototypes_in_temporary_directory(self) -> None:
        before = {name: sha256(ROOT / name) for name in CASES}
        with tempfile.TemporaryDirectory(prefix="workbench-release-test-") as temp:
            work = Path(temp)
            for script in SCRIPTS.values():
                shutil.copy2(ROOT / script, work / script)
            env = os.environ.copy()
            env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
            for name, (event_count, round_count) in CASES.items():
                with self.subTest(case=name):
                    proc = subprocess.run(
                        [sys.executable, "-B", str(work / SCRIPTS[name])], cwd=work,
                        capture_output=True, text=True, encoding="utf-8", errors="replace",
                        timeout=240, env=env,
                    )
                    self.assertEqual(proc.returncode, 0, (proc.stdout + proc.stderr)[-3000:])
                    generated = parse_events(work / name)
                    self.assertEqual(len(generated), event_count)
                    self.assertEqual(sum(e["type"] == "round.closed" for e in generated), round_count)
                    recorded = parse_events(ROOT / name)
                    self.assert_replay_runs(name, completed_runs(recorded), completed_runs(generated))
                    if name == "events_meta.jsonl":
                        self.assertEqual(
                            [event["payload"]["action"] for event in recorded if event["type"] == "decision.recorded"],
                            [event["payload"]["action"] for event in generated if event["type"] == "decision.recorded"],
                        )
                    print(f"isolated run passed: {name} ({event_count} events, {round_count} rounds)")
        for name, old_hash in before.items():
            self.assertEqual(sha256(ROOT / name), old_hash, f"Original log changed: {name}")

class ReadonlyHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.before = {name: sha256(ROOT / name) for name in CASES}
        cls.httpd = SERVER.ThreadingHTTPServer(("127.0.0.1", 0), SERVER.Handler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.httpd.server_address[1]}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=10)
        for name, old_hash in cls.before.items():
            if sha256(ROOT / name) != old_hash:
                raise AssertionError(f"HTTP test modified original log: {name}")

    def get(self, path: str, origin: str | None = None):
        headers = {"Origin": origin} if origin else {}
        return urlopen(Request(self.base_url + path, headers=headers), timeout=10)

    def test_get_routes_and_security_headers(self) -> None:
        with self.get("/api/cases", "https://untrusted.example") as response:
            cases = json.load(response)
            self.assertEqual(len(cases), 6)
            self.assertIsNone(response.headers.get("Access-Control-Allow-Origin"))
            self.assertIn("script-src 'self'", response.headers.get("Content-Security-Policy", ""))
            self.assertEqual(response.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertTrue(all(case["session_count"] == 0 for case in cases))
            self.assertEqual([case["rounds"] for case in cases], [3, 2, 3, 4, 2, 3])
        with self.get("/api/case?name=events.jsonl") as response:
            data = json.load(response)
            self.assertEqual(data["events_count"], 27)
            self.assertEqual(len(data["rounds"]), 3)
        with self.get("/") as response:
            html = response.read().decode("utf-8")
            self.assertIn("只读", html)
            self.assertIn("无写入接口", html)
        with self.assertRaises(HTTPError) as missing:
            self.get("/api/case?name=../../README.md")
        self.assertEqual(missing.exception.code, 404)

    def test_all_post_writes_are_disabled(self) -> None:
        payload = b'{"action":"propose_plan","rationale":"<img src=x onerror=alert(1)>"}'
        for route in ("/api/action?name=events.jsonl", "/api/run?name=events.jsonl"):
            with self.subTest(route=route):
                request = Request(self.base_url + route, data=payload, method="POST", headers={"Content-Type": "text/plain", "Origin": "https://untrusted.example"})
                with self.assertRaises(HTTPError) as rejected:
                    urlopen(request, timeout=10)
                self.assertEqual(rejected.exception.code, 405)
                self.assertEqual(rejected.exception.headers.get("Allow"), "GET")
                self.assertIsNone(rejected.exception.headers.get("Access-Control-Allow-Origin"))
                self.assertIn("只读演示", rejected.exception.read().decode("utf-8"))
        self.assertFalse(SERVER.SESSIONS.exists())

if __name__ == "__main__":
    unittest.main()
