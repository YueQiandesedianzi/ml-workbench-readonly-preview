# -*- coding: utf-8 -*-
"""阶段 3.1 写回能力的回归测试：校验规则、幂等、锁、审计、回滚与默认只读。

只使用标准库；所有写回都发生在系统临时目录的项目副本中，不触碰仓库文件。
"""
from __future__ import annotations

import csv  # noqa: F401  （保持与其它测试一致的导入风格）
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "mms_credit"
RUN_ID = "49e3b91b1b2f"


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


WB = load_module("writeback_contract", ROOT / "workbench_contract.py")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class WritebackTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="workbench-writeback-")
        self.root = Path(self.temp.name) / "project"
        shutil.copytree(FIXTURE, self.root)
        (self.root / "results" / "experiments").mkdir(parents=True, exist_ok=True)
        (self.root / "results" / "experiments" / f"{RUN_ID}.json").write_text(
            json.dumps({"run_id": RUN_ID, "pr_auc": 0.2143}), encoding="utf-8")
        self.decisions = self.root / "planning" / "decisions.jsonl"
        self.original_decisions = self.decisions.read_bytes()
        self.audit = self.root / WB.AUDIT_REL

    def tearDown(self) -> None:
        self.temp.cleanup()

    def record(self, **overrides) -> dict:
        params = {
            "actor": "human-YQDSDZ", "decision": "method_chosen",
            "reason": "基线已验证，选择线性加多项式作为主方案", "action": "redirect",
            "evidence_run_ids": [RUN_ID], "idempotency_key": "key-1",
            "ai_suggestion": None, "target_gate": "R5.5",
        }
        params.update(overrides)
        return WB.build_decision_record(self.root, **params)

    # ---------- 默认只读 ----------

    def test_dry_run_writes_nothing(self) -> None:
        result = WB.record_decision(self.root, self.record(), apply=False)
        self.assertEqual(result["status"], "dry-run")
        self.assertEqual(self.decisions.read_bytes(), self.original_decisions)
        self.assertFalse(self.audit.exists())
        self.assertFalse((self.root / WB.BACKUP_DIR_REL).exists())
        self.assertFalse((self.root / WB.LOCK_REL).exists())

    def test_gitignore_covers_writeback_artifacts(self) -> None:
        text = (ROOT / ".gitignore").read_text(encoding="utf-8")
        for pattern in (".workbench-backups/", ".workbench-audit.jsonl", ".workbench.lock"):
            self.assertIn(pattern, text)

    # ---------- 正常写入 ----------

    def test_apply_appends_audits_and_backs_up(self) -> None:
        before_lines = self.decisions.read_text(encoding="utf-8").count("\n")
        result = WB.record_decision(self.root, self.record(), apply=True)
        self.assertEqual(result["status"], "applied")

        after = self.decisions.read_text(encoding="utf-8")
        self.assertEqual(after.count("\n"), before_lines + 1)
        appended = json.loads(after.strip().splitlines()[-1])
        self.assertEqual(appended["actor"], "human-YQDSDZ")
        self.assertEqual(appended["target_gate"], "R5.5")
        self.assertEqual(appended["tool"]["version"], WB.WORKBENCH_VERSION)
        self.assertTrue(appended["os_user"])
        self.assertTrue(appended["ts"].endswith("+00:00"))

        audit = [json.loads(line) for line in self.audit.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(len(audit), 1)
        entry = audit[0]
        self.assertEqual(entry["action"], "record-decision")
        self.assertEqual(entry["status"], "applied")
        self.assertEqual(entry["before_sha256"], hashlib.sha256(self.original_decisions).hexdigest())
        self.assertEqual(entry["after_sha256"], digest(self.decisions))
        self.assertEqual(entry["audit_id"], result["audit_id"])

        backup_file = self.root / entry["backup"]["dir"] / self.decisions.name
        self.assertTrue(backup_file.is_file())
        self.assertEqual(backup_file.read_bytes(), self.original_decisions)
        self.assertFalse((self.root / WB.LOCK_REL).exists())

    def test_same_idempotency_key_is_noop(self) -> None:
        WB.record_decision(self.root, self.record(), apply=True)
        lines = self.decisions.read_text(encoding="utf-8").count("\n")
        audit_lines = self.audit.read_text(encoding="utf-8").count("\n")
        result = WB.record_decision(self.root, self.record(), apply=True)
        self.assertEqual(result["status"], "noop")
        self.assertEqual(self.decisions.read_text(encoding="utf-8").count("\n"), lines)
        self.assertEqual(self.audit.read_text(encoding="utf-8").count("\n"), audit_lines)

    # ---------- 校验规则 ----------

    def test_validation_rules_reject_before_writing(self) -> None:
        cases = {
            "ai actor": {"actor": "ai-agent"},
            "empty actor": {"actor": ""},
            "short reason": {"reason": "太短"},
            "reason equals ai suggestion": {"reason": "由 AI 生成的建议原文", "ai_suggestion": "由 AI 生成的建议原文"},
            "unknown action": {"action": "auto_approve"},
            "missing key": {"idempotency_key": ""},
        }
        for label, overrides in cases.items():
            with self.subTest(label=label):
                with self.assertRaises(WB.WritebackError) as ctx:
                    self.record(**overrides)
                self.assertEqual(ctx.exception.code, 2)
        self.assertEqual(self.decisions.read_bytes(), self.original_decisions)
        self.assertFalse(self.audit.exists())

    def test_evidence_must_exist_in_project(self) -> None:
        with self.assertRaises(WB.WritebackError) as ctx:
            self.record(evidence_run_ids=["does-not-exist"])
        self.assertEqual(ctx.exception.code, 2)
        record = self.record(evidence_run_ids=[RUN_ID])
        self.assertEqual(record["evidence"]["artifacts"], [f"results/experiments/{RUN_ID}.json"])

    def test_oversized_reason_is_rejected(self) -> None:
        with self.assertRaises(WB.WritebackError) as ctx:
            self.record(reason="长" * (WB.MAX_REASON_CHARS + 1))
        self.assertEqual(ctx.exception.code, 2)

    def test_project_must_contain_manifest(self) -> None:
        without = Path(self.temp.name) / "empty"
        without.mkdir()
        with self.assertRaises(WB.WritebackError) as ctx:
            WB.resolve_write_project(without)
        self.assertEqual(ctx.exception.code, 2)

    # ---------- 锁 ----------

    def test_lock_conflict_reports_holder(self) -> None:
        lock = self.root / WB.LOCK_REL
        lock.write_text(json.dumps({"pid": 999999, "os_user": "someone"}), encoding="utf-8")
        with self.assertRaises(WB.WritebackError) as ctx:
            WB.record_decision(self.root, self.record(), apply=True)
        self.assertEqual(ctx.exception.code, 3)
        self.assertIn("someone", str(ctx.exception))
        self.assertEqual(self.decisions.read_bytes(), self.original_decisions)

    def test_stale_lock_is_reclaimed(self) -> None:
        lock = self.root / WB.LOCK_REL
        lock.write_text(json.dumps({"pid": 999999}), encoding="utf-8")
        old = time.time() - WB.LOCK_STALE_SECONDS - 60
        os.utime(lock, (old, old))
        result = WB.record_decision(self.root, self.record(), apply=True)
        self.assertEqual(result["status"], "applied")
        self.assertFalse(lock.exists())

    # ---------- 回滚 ----------

    def test_rollback_restores_bytes(self) -> None:
        applied = WB.record_decision(self.root, self.record(), apply=True)
        self.assertNotEqual(self.decisions.read_bytes(), self.original_decisions)
        result = WB.rollback(self.root, applied["audit_id"], apply=True)
        self.assertEqual(result["status"], "rolled_back")
        self.assertEqual(self.decisions.read_bytes(), self.original_decisions)
        entries = [json.loads(line) for line in self.audit.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(entries[-1]["action"], "rollback")
        self.assertEqual(entries[-1]["rollback_of"], applied["audit_id"])

    def test_rollback_dry_run_keeps_file(self) -> None:
        applied = WB.record_decision(self.root, self.record(), apply=True)
        changed = self.decisions.read_bytes()
        result = WB.rollback(self.root, applied["audit_id"], apply=False)
        self.assertEqual(result["status"], "dry-run")
        self.assertEqual(self.decisions.read_bytes(), changed)

    def test_rollback_unknown_audit_id(self) -> None:
        WB.record_decision(self.root, self.record(), apply=True)
        with self.assertRaises(WB.WritebackError) as ctx:
            WB.rollback(self.root, "ffffffffffff", apply=True)
        self.assertEqual(ctx.exception.code, 4)

    # ---------- CLI ----------

    def test_cli_dry_run_then_apply(self) -> None:
        script = ROOT / "workbench_contract.py"
        base = [sys.executable, "-B", str(script), "record-decision", "--project", str(self.root),
                "--actor", "human-YQDSDZ", "--decision", "method_chosen",
                "--reason", "基线已验证，选择线性加多项式作为主方案",
                "--action", "redirect", "--idempotency-key", "cli-key-1",
                "--evidence-run-id", RUN_ID]
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"}

        dry = subprocess.run(base, capture_output=True, text=True, encoding="utf-8", env=env, timeout=60)
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertIn("dry-run", dry.stdout)
        self.assertEqual(self.decisions.read_bytes(), self.original_decisions)

        applied = subprocess.run([*base, "--apply"], capture_output=True, text=True, encoding="utf-8", env=env, timeout=60)
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertIn("已追加决策", applied.stdout)

        bad = subprocess.run([*base, "--actor", "ai-agent", "--apply", "--idempotency-key", "cli-key-2"],
                             capture_output=True, text=True, encoding="utf-8", env=env, timeout=60)
        self.assertEqual(bad.returncode, 2)
        self.assertIn("人类身份", bad.stderr)

    def test_readonly_surface_has_no_writeback_hooks(self) -> None:
        """服务端仍不得暴露写回入口：默认只读边界保持不变。"""
        server = (ROOT / "frontend" / "server.py").read_text(encoding="utf-8")
        self.assertNotIn("record-decision", server)
        self.assertNotIn("workbench_contract", server)
        for path in ("/api/project/decision", "/api/writeback"):
            self.assertNotIn(path, server)


if __name__ == "__main__":
    unittest.main()
