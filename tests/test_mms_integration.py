# -*- coding: utf-8 -*-
"""MMS（materials-modeling-skills）集成的只读与契约回归测试。

默认只跑纯标准库部分（vendor 完整性、门禁视图、白名单、HTTP 边界）；
真实契约运行需要科学计算依赖，设置 WORKBENCH_RUN_CONTRACTS=1 后启用。
"""
from __future__ import annotations

import csv
import hashlib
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
from http.client import HTTPConnection

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
INTEGRATION = ROOT / "integrations" / "materials-modeling-skills"
RUN_CONTRACTS = os.environ.get("WORKBENCH_RUN_CONTRACTS") == "1"
CASE_FILES = (
    "events.jsonl", "events_sklearn.jsonl", "events_features.jsonl",
    "events_credit.jsonl", "events_meta.jsonl", "events_ensemble.jsonl",
)


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


SERVER = load_module("mms_test_server", ROOT / "frontend" / "server.py")
MMS = SERVER.MMS


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class VendorTests(unittest.TestCase):
    """快照必须与上游 MANIFEST.json 逐文件一致。"""

    def test_vendor_manifest_matches(self) -> None:
        if not INTEGRATION.is_dir():
            self.skipTest("integrations 快照未随仓库分发")
        manifest = json.loads((INTEGRATION / "MANIFEST.json").read_text(encoding="utf-8"))
        problems = []
        for item in manifest["files"]:
            path = INTEGRATION / item["path"]
            if not path.is_file() or sha256(path) != item["sha256"]:
                problems.append(item["path"])
        self.assertEqual(problems, [], "快照与 MANIFEST.json 不一致")

    def test_vendor_scripts_are_stdlib_only(self) -> None:
        if not INTEGRATION.is_dir():
            self.skipTest("integrations 快照未随仓库分发")
        for script in (INTEGRATION / "scripts").glob("*.py"):
            text = script.read_text(encoding="utf-8")
            self.assertNotIn("import jsonschema", text, script.name)


class ProjectViewTests(unittest.TestCase):
    def setUp(self) -> None:
        self.project = FIXTURES / "mms_credit"
        if not (self.project / "planning" / "research_manifest.json").is_file():
            self.skipTest("缺少 MMS fixture")

    def test_view_is_artifact_derived(self) -> None:
        view = MMS.project_view(self.project)
        manifest = json.loads((self.project / "planning" / "research_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(view["manifest"]["current_gate"], manifest["current_gate"])
        self.assertEqual(view["manifest"]["status"], manifest["status"])
        self.assertEqual(view["blockers"], manifest["blockers"])
        self.assertEqual(view["next_action"]["skill"], manifest["next_action"]["skill"])
        self.assertTrue(view["readonly"])
        self.assertIn("不等于已验收", view["gates"]["note"])
        current = [item for item in view["gates"]["items"] if item["state"] == "current"]
        self.assertEqual([item["gate"] for item in current], [manifest["current_gate"]])

    def test_view_reports_validator_output(self) -> None:
        view = MMS.project_view(self.project)
        names = {item["name"]: item for item in view["validators"]}
        self.assertIn("research_manifest", names)
        self.assertTrue(names["research_manifest"]["ok"], names["research_manifest"]["output"])
        self.assertIn("group_leakage", names)
        self.assertTrue(names["group_leakage"]["ok"], names["group_leakage"]["output"])

    def test_view_does_not_leak_local_paths(self) -> None:
        view = MMS.project_view(self.project)
        text = json.dumps(view, ensure_ascii=False)
        self.assertNotIn(str(self.project.resolve()), text)
        self.assertNotIn(str(ROOT), text)

    def test_broken_manifest_is_reported_not_blessed(self) -> None:
        with tempfile.TemporaryDirectory(prefix="mms-broken-") as temp:
            workspace = Path(temp)
            shutil.copytree(self.project, workspace / "project")
            target = workspace / "project" / "planning" / "research_manifest.json"
            manifest = json.loads(target.read_text(encoding="utf-8"))
            manifest["allowed"]["model_training"] = True
            manifest["current_gate"] = "R2"
            target.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            view = MMS.project_view(workspace / "project")
            validator = {item["name"]: item for item in view["validators"]}["research_manifest"]
            self.assertFalse(validator["ok"])
            self.assertIn("model_training", validator["output"])

    def test_artifact_allowlist(self) -> None:
        manifest = json.loads((self.project / "planning" / "research_manifest.json").read_text(encoding="utf-8"))
        for bad in ("../README.md", "..\\README.md", "/etc/passwd", "C:/Windows/win.ini", "planning/", "nope.json"):
            with self.subTest(name=bad):
                self.assertRaises(MMS.MmsError, MMS.artifact_path, self.project, bad, manifest)
        good = MMS.artifact_path(self.project, "planning/research_manifest.json", manifest)
        self.assertTrue(good.is_file())
        big = MMS.artifact_view(self.project, "planning/validation/split_assignments.csv")
        self.assertEqual(big["kind"], "csv")
        self.assertTrue(big["truncated"])
        self.assertLessEqual(len(big["content"]["rows"]), 50)

    def test_artifact_view_shapes(self) -> None:
        protocol = MMS.artifact_view(self.project, "planning/validation/split_protocol.json")
        self.assertEqual(protocol["kind"], "json")
        self.assertEqual(protocol["content"]["status"], "FROZEN")
        decisions = MMS.artifact_view(self.project, "planning/decisions.jsonl")
        self.assertEqual(decisions["kind"], "jsonl")
        self.assertTrue(decisions["content"])
        registry = MMS.artifact_view(self.project, "data/registry/sample_registry.csv")
        self.assertEqual(registry["kind"], "csv")
        self.assertIn("row_id", registry["content"]["columns"])


class ProjectHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.project = FIXTURES / "mms_credit"
        if not (cls.project / "planning" / "research_manifest.json").is_file():
            raise unittest.SkipTest("缺少 MMS fixture")
        cls.original_projects = list(SERVER.PROJECTS)
        cls.original_hashes = {name: sha256(ROOT / name) for name in CASE_FILES if (ROOT / name).is_file()}
        cls.httpd = SERVER.ThreadingHTTPServer(("127.0.0.1", 0), SERVER.Handler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.port = cls.httpd.server_address[1]

    @classmethod
    def tearDownClass(cls) -> None:
        SERVER.PROJECTS[:] = cls.original_projects
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=10)
        for name, old in cls.original_hashes.items():
            if sha256(ROOT / name) != old:
                raise AssertionError(f"集成测试修改了原始日志：{name}")

    def request(self, method: str, path: str, body: bytes | None = None):
        connection = HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            connection.request(method, path, body=body, headers={"Origin": "https://untrusted.example"})
            response = connection.getresponse()
            return response.status, response.headers, response.read()
        finally:
            connection.close()

    def test_unconfigured_project_is_honest(self) -> None:
        SERVER.PROJECTS[:] = []
        status, headers, body = self.request("GET", "/api/project")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertFalse(payload["configured"])
        self.assertIsNone(headers.get("Access-Control-Allow-Origin"))

    def test_configured_project_view(self) -> None:
        SERVER.PROJECTS[:] = [str(self.project)]
        status, headers, body = self.request("GET", "/api/project")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertTrue(payload["configured"])
        project = payload["projects"][0]
        self.assertEqual(project["manifest"]["current_gate"], "R6")
        self.assertNotIn(str(ROOT), body.decode("utf-8", errors="replace"))
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        self.assertIn("script-src 'self'", headers.get("Content-Security-Policy", ""))

    def test_missing_project_does_not_expose_configured_directory(self) -> None:
        missing = self.project / "private-workstation-marker" / "absent-project"
        SERVER.PROJECTS[:] = [str(missing)]
        status, _, body = self.request("GET", "/api/project")
        self.assertEqual(status, 200)
        project = json.loads(body)["projects"][0]
        self.assertFalse(project["configured"])
        self.assertEqual(project["label"], "项目 1")
        self.assertNotIn(b"private-workstation-marker", body)

    def test_artifact_route_rejects_everything_else(self) -> None:
        SERVER.PROJECTS[:] = [str(self.project)]
        status, _, body = self.request("GET", "/api/project/artifact?name=planning/validation/split_protocol.json")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["content"]["status"], "FROZEN")
        for path in (
            "/api/project/artifact?name=../../README.md",
            "/api/project/artifact?name=%2e%2e%2fREADME.md",
            "/api/project/artifact?name=..%5cREADME.md",
            "/api/project/artifact?name=/etc/passwd",
            "/api/project/artifact?name=",
            "/api/project/artifact",
        ):
            with self.subTest(path=path):
                status, headers, body = self.request("GET", path)
                self.assertEqual(status, 404)
                self.assertNotIn("Traceback", body.decode("utf-8", errors="replace"))
                self.assertIsNone(headers.get("Access-Control-Allow-Origin"))

    def test_write_methods_stay_rejected(self) -> None:
        SERVER.PROJECTS[:] = [str(self.project)]
        for method, expected in (("POST", 405), ("PUT", 501), ("PATCH", 501), ("DELETE", 501), ("OPTIONS", 501)):
            with self.subTest(method=method):
                status, headers, _ = self.request(method, "/api/project", b"marker")
                self.assertEqual(status, expected)
                if method == "POST":
                    self.assertEqual(headers.get("Allow"), "GET")

    def test_project_view_is_read_only(self) -> None:
        before = {path: sha256(path) for path in sorted((self.project).rglob("*")) if path.is_file()}
        SERVER.PROJECTS[:] = [str(self.project)]
        self.request("GET", "/api/project")
        self.request("GET", "/api/project/artifact?name=planning/decisions.jsonl")
        self.request("POST", "/api/project", b"x")
        after = {path: sha256(path) for path in sorted((self.project).rglob("*")) if path.is_file()}
        self.assertEqual(before, after, "只读视图不得修改 fixture 项目")


class ContractFixtureTests(unittest.TestCase):
    def test_fixture_matches_prototype_row_ids(self) -> None:
        credit = load_module("contract_fixture_credit", ROOT / "workbench_prototype_credit.py")
        ids = credit.row_ids()
        path = FIXTURES / "mms_credit" / "planning" / "validation" / "split_assignments.csv"
        with path.open(newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(len(rows), len(ids))
        self.assertEqual(rows[0]["row_id"], ids[0])
        self.assertEqual(rows[-1]["row_id"], ids[-1])
        segments = {}
        for row in rows:
            segments.setdefault(row["segment_id"], set()).add(row["outer_role"])
        self.assertTrue(all(len(roles) == 1 for roles in segments.values()), "重名分组不得跨角色")

    def test_contract_helper_rejects_leaky_assignments(self) -> None:
        helper = load_module("contract_helper", ROOT / "workbench_contract.py")
        with tempfile.TemporaryDirectory(prefix="mms-leak-") as temp:
            project = Path(temp) / "project"
            shutil.copytree(FIXTURES / "mms_credit", project)
            assignments = project / "planning" / "validation" / "split_assignments.csv"
            with assignments.open(newline="", encoding="utf-8") as handle:
                rows = list(csv.DictReader(handle))
            flipped = 0
            for row in rows:
                if row["outer_role"] == "outer_test" and flipped < 5:
                    row["outer_role"] = "outer_train"
                    flipped += 1
            with assignments.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=["row_id", "segment_id", "outer_role"])
                writer.writeheader()
                writer.writerows(rows)
            contract = helper.load_contract(project / "planning" / "model_execution_contract.json")
            with self.assertRaises(helper.ContractError) as ctx:
                helper.check_group_leakage(contract)
            self.assertIn("group leakage", str(ctx.exception))

    def test_contract_helper_rejects_non_ready_contract(self) -> None:
        helper = load_module("contract_helper_ready", ROOT / "workbench_contract.py")
        with tempfile.TemporaryDirectory(prefix="mms-draft-") as temp:
            project = Path(temp) / "project"
            shutil.copytree(FIXTURES / "mms_credit", project)
            target = project / "planning" / "model_execution_contract.json"
            contract = json.loads(target.read_text(encoding="utf-8"))
            contract["status"] = "BLOCKED"
            target.write_text(json.dumps(contract, ensure_ascii=False), encoding="utf-8")
            with self.assertRaises(helper.ContractError) as ctx:
                helper.load_contract(target)
            self.assertIn("READY", str(ctx.exception))


class ContractRunTests(unittest.TestCase):
    """真实契约运行：默认跳过，WORKBENCH_RUN_CONTRACTS=1 时启用。"""

    @staticmethod
    def prototype_env() -> dict:
        env = os.environ.copy()
        env.update(
            PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", PYTHONIOENCODING="utf-8",
            WORKBENCH_MMS_ROOT=str(INTEGRATION),
        )
        return env

    def run_prototype(self, script: str, contract: Path, workspace: Path) -> subprocess.CompletedProcess:
        shutil.copy2(ROOT / script, workspace / script)
        shutil.copy2(ROOT / "workbench_contract.py", workspace / "workbench_contract.py")
        return subprocess.run(
            [sys.executable, "-B", str(workspace / script), "--contract", str(contract)],
            cwd=workspace, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=900, env=self.prototype_env(),
        )

    def test_credit_contract_run_records_stamp(self) -> None:
        if not RUN_CONTRACTS:
            self.skipTest("设置 WORKBENCH_RUN_CONTRACTS=1 以运行真实契约原型")
        with tempfile.TemporaryDirectory(prefix="mms-credit-run-") as temp:
            workspace = Path(temp)
            contract = FIXTURES / "mms_credit" / "planning" / "model_execution_contract.json"
            proc = self.run_prototype("workbench_prototype_credit.py", contract, workspace)
            self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
            events = [json.loads(line) for line in (workspace / "events_credit.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
            runs = [event["payload"] for event in events if event["type"] == "run.completed"]
            self.assertEqual(len(events), 36)
            self.assertEqual(len(runs), 4)
            self.assertEqual(runs[0]["contract"]["contract_id"], "credit-contract-v1")
            self.assertTrue(runs[0]["contract"]["split_assignments_sha256"])

    def test_credit_contract_run_refuses_leaky_split(self) -> None:
        if not RUN_CONTRACTS:
            self.skipTest("设置 WORKBENCH_RUN_CONTRACTS=1 以运行真实契约原型")
        with tempfile.TemporaryDirectory(prefix="mms-credit-leak-") as temp:
            workspace = Path(temp)
            project = workspace / "project"
            shutil.copytree(FIXTURES / "mms_credit", project)
            assignments = project / "planning" / "validation" / "split_assignments.csv"
            with assignments.open(newline="", encoding="utf-8") as handle:
                rows = list(csv.DictReader(handle))
            for row in rows[:2000]:
                if row["outer_role"] == "outer_test":
                    row["outer_role"] = "outer_train"
            with assignments.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=["row_id", "segment_id", "outer_role"])
                writer.writeheader()
                writer.writerows(rows)
            proc = self.run_prototype("workbench_prototype_credit.py", project / "planning" / "model_execution_contract.json", workspace)
            self.assertEqual(proc.returncode, 2, proc.stdout[-2000:])
            self.assertIn("group leakage", proc.stderr)
            self.assertFalse((workspace / "events_credit.jsonl").exists(), "拒绝运行不得留下事件日志")

    def test_ensemble_contract_run_uses_holdout(self) -> None:
        if not RUN_CONTRACTS:
            self.skipTest("设置 WORKBENCH_RUN_CONTRACTS=1 以运行真实契约原型")
        with tempfile.TemporaryDirectory(prefix="mms-ensemble-run-") as temp:
            workspace = Path(temp)
            contract = FIXTURES / "mms_ensemble" / "planning" / "model_execution_contract.json"
            proc = self.run_prototype("workbench_prototype_ensemble.py", contract, workspace)
            self.assertEqual(proc.returncode, 0, proc.stderr[-2000:])
            events = [json.loads(line) for line in (workspace / "events_ensemble.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
            runs = [event["payload"] for event in events if event["type"] == "run.completed"]
            self.assertEqual(len(events), 42)
            self.assertIn("roc_auc_holdout", runs[0]["metrics"])
            self.assertEqual(runs[0]["contract"]["contract_id"], "ensemble-contract-v1")
            claim = [event["payload"]["claim"] for event in events if event["type"] == "finding.proposed"][-1]
            self.assertIn("冻结留出集", claim)


if __name__ == "__main__":
    unittest.main()
