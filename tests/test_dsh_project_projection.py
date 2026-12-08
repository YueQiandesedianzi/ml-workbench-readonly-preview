"""Stage 2 evidence in the DSH read-only project route."""

import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
import unittest


ADAPTER = Path(__file__).resolve().parents[1] / "plugins" / "deepseek-workbench" / "m1_projects.py"
summarize_run = runpy.run_path(str(ADAPTER))["summarize_run"]


def write_json(directory, name, value):
    (directory / name).write_text(json.dumps(value), encoding="utf-8")


class DshProjectProjectionTests(unittest.TestCase):
    def test_stage2_metrics_and_git_evidence_exclude_private_artifacts(self):
        algorithm = {"git_sha": "a" * 40, "source_sha256": "b" * 64, "module_path": "private/model.py"}
        with TemporaryDirectory() as folder:
            run = Path(folder)
            write_json(run, "run_summary.json", {
                "run_id": "run-1",
                "primary_metric": "balanced_accuracy",
                "task_type": "binary",
                "class_labels": ["High", "Low"],
                "protocol_id": "proto-abc",
                "assignments_sha256": "c" * 64,
                "algorithm": algorithm,
                "preprocessing_module": {"git_sha": "private/preprocessor", "source_sha256": "d" * 64},
                "artifacts": [{"path": "predictions.csv"}],
            })
            write_json(run, "metrics.json", {
                "primary": {"fold_mean": 0.7, "pooled_oof": 0.6, "dev": {"value": 0.5}},
                "evaluation_roles": {"test": "封存，仅最终评价使用"},
                "test": {"y_true": ["private-label"]},
            })
            write_json(run, "verification.json", {"ok": True})
            projected = summarize_run(run)

        self.assertEqual(projected["class_labels"], ["High", "Low"])
        self.assertEqual(projected["task_type"], "binary")
        self.assertEqual(projected["fold_mean"], 0.7)
        self.assertEqual(projected["pooled_oof"], 0.6)
        self.assertEqual(projected["dev"], 0.5)
        self.assertEqual(projected["protocol_id"], "proto-abc")
        self.assertEqual(projected["assignments_sha256"], "c" * 64)
        self.assertEqual(projected["algorithm"], {"git_sha": "a" * 40, "source_sha256": "b" * 64})
        self.assertEqual(projected["evaluation_scope"], {"oof": "train", "dev": "dev", "test": "sealed"})
        self.assertTrue(projected["verified"])
        self.assertEqual(projected["artifacts"], 1)
        self.assertNotIn("preprocessing_module", projected)
        self.assertNotIn("private", json.dumps(projected))
        self.assertNotIn("predictions.csv", json.dumps(projected))

    def test_legacy_run_keeps_fold_mean_and_dev(self):
        with TemporaryDirectory() as folder:
            run = Path(folder)
            write_json(run, "run_summary.json", {"run_id": "run-2", "primary_metric": "rmse"})
            write_json(run, "metrics.json", {"primary": {"fold_mean": 1.8, "dev": {"value": 2.0}}})
            projected = summarize_run(run)

        self.assertEqual(projected["fold_mean"], 1.8)
        self.assertEqual(projected["dev"], 2.0)
        self.assertNotIn("pooled_oof", projected)
        self.assertNotIn("evaluation_scope", projected)
