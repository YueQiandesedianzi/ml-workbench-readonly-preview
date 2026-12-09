# -*- coding: utf-8 -*-
"""v0.2 M1 端到端回归：真实训练 → 产物 → 榜单 → 模型包 → 独立预测 → 报告。

全部在临时目录中进行，不触碰仓库文件与既有只读基线。
"""
from __future__ import annotations

import csv
import json
import math
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from workbench import core, deliverables, runner  # noqa: E402


def make_csv(path: Path, rows: int = 240) -> None:
    rng = random.Random(7)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        writer = csv.writer(handle)
        writer.writerow(["x1", "x2", "cat", "batch", "y"])
        for index in range(rows):
            x1 = rng.uniform(-2, 2)
            x2 = rng.uniform(0, 3)
            cat = rng.choice(["a", "b", "c"])
            batch = f"batch-{index % 24:02d}"
            noise = rng.gauss(0, 0.08)
            y = 2.5 * x1 + 1.3 * x2 ** 2 + (0.7 if cat == "b" else -0.4) + noise
            writer.writerow([f"{x1:.6f}", f"{x2:.6f}", cat, batch, f"{y:.6f}"])


class M1EndToEndTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="workbench-m1-")
        base = Path(self.temp.name)
        self.csv = base / "data.csv"
        make_csv(self.csv)
        self.project = core.create_project(base / "projects", "回归演示")
        self.dataset = core.register_dataset(self.project, self.csv,
                                             {"batch": core.ROLE_GROUP, "y": core.ROLE_TARGET})
        self.protocol = core.freeze_split(self.project, self.dataset, strategy="group", folds=4,
                                          dev_ratio=0.25, test_ratio=0.25, seed=11)
        self.contract = core.propose_contract(self.project, {
            "dataset_id": self.dataset["dataset_id"], "target": "y", "protocol_id": self.protocol["protocol_id"],
            "primary_metric": "rmse", "direction": "minimize", "metric_version": 1,
            "budget": {"max_runs": 6, "wall_clock_minutes": 30, "max_parallel": 1},
            "executor": {"kind": "local-cpu", "threads": 1},
            "module_policy": "generated_allowed_after_check",
            "stop_criteria": {"target_value": None, "no_progress_rounds": 2},
        })
        self.contract = core.approve_contract(self.project, self.contract["contract_id"],
                                              approver="human-YQDSDZ", note="初始任务确认")

    def tearDown(self) -> None:
        self.temp.cleanup()

    # ---------- 数据与协议 ----------

    def test_dataset_registered_read_only_and_reported(self) -> None:
        raw = self.project.root / self.dataset["raw_path"]
        self.assertTrue(raw.is_file())
        self.assertNotEqual(raw.resolve(), self.csv.resolve())
        self.assertEqual(core.sha256_file(raw), self.dataset["sha256"])
        self.assertEqual(self.dataset["roles"]["batch"], core.ROLE_GROUP)
        self.assertEqual(self.dataset["roles"]["y"], core.ROLE_TARGET)

    def test_group_split_has_no_crossing_groups(self) -> None:
        assignments = core.load_assignments(self.project, self.protocol["protocol_id"])
        split_file = self.project.path("data", "splits", self.protocol["protocol_id"], "split_assignments.csv")
        self.assertEqual(core.sha256_file(split_file), self.protocol["assignments_sha256"])
        with split_file.open(encoding="utf-8", newline="") as handle:
            groups = {}
            for row in csv.DictReader(handle):
                groups.setdefault(row["group_id"], set()).add((row["role"], row["fold"]))
        self.assertTrue(all(len(placements) == 1 for placements in groups.values()))
        self.assertEqual({fold for placements in groups.values() for role, fold in placements if role == "train"},
                         {"1", "2", "3", "4"})
        self.assertEqual(sum(self.protocol["roles"].values()), len(assignments))

    def test_time_role_is_refused_instead_of_silently_randomised(self) -> None:
        csv_path = Path(self.temp.name) / "with_time.csv"
        with csv_path.open("w", encoding="utf-8", newline="\n") as handle:
            writer = csv.writer(handle)
            writer.writerow(["t", "x", "y"])
            for index in range(10):
                writer.writerow([f"2026-01-{index+1:02d}", index, index * 2])
        report = core.inspect_csv(csv_path, {"t": core.ROLE_TIME, "y": core.ROLE_TARGET})
        self.assertTrue(any(item["code"] == "time_dependent_unsupported" for item in report["blocking"]))
        with self.assertRaises(core.WorkbenchError):
            core.register_dataset(self.project, csv_path, {"t": core.ROLE_TIME, "y": core.ROLE_TARGET})

    # ---------- 合同 ----------

    def test_contract_direction_must_match_registry(self) -> None:
        with self.assertRaises(core.WorkbenchError) as ctx:
            core.propose_contract(self.project, {
                "dataset_id": self.dataset["dataset_id"], "target": "y", "protocol_id": self.protocol["protocol_id"],
                "primary_metric": "rmse", "direction": "maximize", "metric_version": 1,
                "budget": {"max_runs": 1, "wall_clock_minutes": 1, "max_parallel": 1},
                "executor": {"kind": "local-cpu"}, "module_policy": "none",
                "stop_criteria": {"target_value": None},
            })
        self.assertIn("方向", str(ctx.exception))

    def test_run_requires_approved_contract(self) -> None:
        draft = core.propose_contract(self.project, {
            "dataset_id": self.dataset["dataset_id"], "target": "y", "protocol_id": self.protocol["protocol_id"],
            "primary_metric": "rmse", "direction": "minimize", "metric_version": 1,
            "budget": {"max_runs": 1, "wall_clock_minutes": 1, "max_parallel": 1},
            "executor": {"kind": "local-cpu"}, "module_policy": "none",
            "stop_criteria": {"target_value": None},
        })
        self.assertEqual(draft["status"], "proposed")
        with self.assertRaises(core.WorkbenchError):
            runner.run_baseline(self.project, draft["contract_id"], self.protocol["protocol_id"], family="ridge")

    def test_run_rejects_other_protocol_even_on_same_dataset(self) -> None:
        other = core.freeze_split(self.project, self.dataset, strategy="group", folds=4, seed=42)
        with self.assertRaisesRegex(core.WorkbenchError, "protocol_id"):
            runner.run_baseline(self.project, self.contract["contract_id"], other["protocol_id"], family="ridge")
        self.assertEqual(list(self.project.path("runs").iterdir()), [])

    def test_run_rejects_modified_assignment(self) -> None:
        split_file = self.project.path("data", "splits", self.protocol["protocol_id"], "split_assignments.csv")
        split_file.write_bytes(split_file.read_bytes() + b"\n")
        with self.assertRaisesRegex(core.WorkbenchError, "分配哈希不一致"):
            runner.run_baseline(self.project, self.contract["contract_id"], self.protocol["protocol_id"], family="ridge")

    # ---------- 真实训练与产物 ----------

    def test_baseline_runs_produce_complete_artifacts(self) -> None:
        ridge = runner.run_baseline(self.project, self.contract["contract_id"], self.protocol["protocol_id"],
                                    family="ridge", params={"alpha": 0.5})
        run_dir = self.project.path("runs", ridge["run_id"])
        for name in ("request.json", "environment.json", "source_snapshot.json", "metrics.json",
                     "fold_metrics.csv", "predictions.csv", "model.joblib", "model_manifest.json",
                     "run_summary.json", "artifact_manifest.json", "stdout.log", "stderr.log"):
            self.assertTrue((run_dir / name).is_file(), name)
        metrics = core.read_json(run_dir / "metrics.json")
        self.assertEqual(metrics["primary"]["name"], "rmse")
        self.assertEqual(metrics["primary"]["direction"], "minimize")
        self.assertTrue(math.isfinite(metrics["primary"]["fold_mean"]))
        self.assertTrue(math.isfinite(metrics["primary"]["dev"]["value"]))
        self.assertEqual(metrics["primary"]["fold_defined_count"], 4)
        # 折均值与合并 OOF 是两种语义，都必须存在且可区分
        self.assertNotEqual(metrics["primary"]["fold_mean"], metrics["primary"]["pooled_oof"])
        manifest = core.read_json(run_dir / "artifact_manifest.json")
        self.assertGreaterEqual(len(manifest["artifacts"]), 10)
        for item in manifest["artifacts"]:
            self.assertEqual(core.sha256_file(run_dir / item["path"]), item["sha256"])
        snapshot = core.read_json(run_dir / "source_snapshot.json")
        self.assertEqual(len(snapshot["combined_sha256"]), 64)
        self.assertGreater(snapshot["file_count"], 0)

    def test_real_model_beats_dummy_on_dev(self) -> None:
        dummy = runner.run_baseline(self.project, self.contract["contract_id"], self.protocol["protocol_id"],
                                    family="dummy_mean")
        ridge = runner.run_baseline(self.project, self.contract["contract_id"], self.protocol["protocol_id"],
                                    family="ridge", params={"alpha": 0.3})
        self.assertLess(ridge["dev_value"], dummy["dev_value"],
                        "线性基线应当优于均值基线（合成数据包含线性信号）")

    def test_predictions_cover_oof_and_dev(self) -> None:
        summary = runner.run_baseline(self.project, self.contract["contract_id"], self.protocol["protocol_id"],
                                      family="ridge")
        with (self.project.path("runs", summary["run_id"]) / "predictions.csv").open("r", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        train_rows = [row for row in rows if row["role"] == "train"]
        dev_rows = [row for row in rows if row["role"] == "dev"]
        assignments = core.load_assignments(self.project, self.protocol["protocol_id"])
        self.assertEqual(len(train_rows), sum(1 for role in assignments.values() if role == "train"))
        self.assertEqual(len(dev_rows), sum(1 for role in assignments.values() if role == "dev"))
        self.assertTrue(all(row["fold"] for row in train_rows))
        self.assertFalse(any(row["role"] == "test" for row in rows))

    def test_candidates_use_identical_folds_when_model_seeds_differ(self) -> None:
        maps = []
        for family, seed in (("dummy_mean", 7), ("ridge", 212)):
            summary = runner.run_baseline(self.project, self.contract["contract_id"], self.protocol["protocol_id"],
                                          family=family, seed=seed)
            path = self.project.path("runs", summary["run_id"], "predictions.csv")
            with path.open(encoding="utf-8", newline="") as handle:
                maps.append({row["row_id"]: row["fold"] for row in csv.DictReader(handle) if row["role"] == "train"})
        self.assertEqual(maps[0], maps[1])

    # ---------- 复算、榜单与模型包 ----------

    def test_independent_verification_matches_recorded_metrics(self) -> None:
        summary = runner.run_baseline(self.project, self.contract["contract_id"], self.protocol["protocol_id"],
                                      family="ridge")
        report = runner.verify_run(self.project, summary["run_id"])
        self.assertTrue(report["ok"], report)
        self.assertTrue(report["fold_mean"]["ok"])
        self.assertAlmostEqual(report["fold_mean"]["recorded"], report["fold_mean"]["recomputed"], places=10)
        self.assertAlmostEqual(report["recorded"], report["recomputed"], places=10)
        updated = core.read_json(self.project.path("runs", summary["run_id"]) / "run_summary.json")
        self.assertTrue(updated["validation"]["independently_verified"])

    def test_leaderboard_filters_invalid_candidates(self) -> None:
        runner.run_baseline(self.project, self.contract["contract_id"], self.protocol["protocol_id"], family="ridge")
        board_path = self.project.path("protocols", f"{self.protocol['protocol_id']}.leaderboard.json")
        board = core.read_json(board_path)
        # 注入一条失败记录，验证过滤规则（模拟取消/失败运行进入历史但不得成为有效候选）
        board["entries"].append({"run_id": "run-failed-demo", "family": "ridge", "status": "failed",
                                 "primary_metric": "rmse", "direction": "minimize", "fold_mean": None,
                                 "dev": None, "validation": {"artifact_complete": False},
                                 "comparability": {}, "created_at": core.utc_now(),
                                 "valid_candidate": False})
        core.write_json(board_path, board)
        valid = runner.load_leaderboard(self.project, self.protocol["protocol_id"], valid_only=True)
        history = runner.load_leaderboard(self.project, self.protocol["protocol_id"], valid_only=False)
        self.assertTrue(all(row["valid_candidate"] for row in valid["entries"]))
        self.assertIn("run-failed-demo", [row["run_id"] for row in history["entries"]])

    def test_model_package_predicts_in_a_new_process(self) -> None:
        summary = runner.run_baseline(self.project, self.contract["contract_id"], self.protocol["protocol_id"],
                                      family="ridge")
        package = deliverables.export_model(self.project, summary["run_id"])
        package_dir = Path(package["package_dir"])
        example_csv = package_dir / "example_input.csv"
        with example_csv.open(encoding="utf-8", newline="") as handle:
            self.assertEqual(list(csv.reader(handle)), [
                ["x1", "x2", "cat"],
                ["1", "1", "example-1"],
                ["2", "2", "example-2"],
                ["3", "3", "example-3"],
            ])

        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"}
        standalone = subprocess.run([sys.executable, "predict.py", "--input", str(example_csv)],
                                    cwd=package_dir, capture_output=True, text=True, encoding="utf-8", env=env, timeout=180)
        self.assertEqual(standalone.returncode, 0, standalone.stderr)
        self.assertEqual(json.loads(standalone.stdout)["rows"], 3)

        # 由测试显式提供原始数据中的 dev 特征，独立比对归档预测。
        run_dir = self.project.path("runs", summary["run_id"])
        with (run_dir / "predictions.csv").open(encoding="utf-8", newline="") as handle:
            archived = [row for row in csv.DictReader(handle) if row["role"] == "dev"][:3]
        self.assertEqual(len(archived), 3)
        with self.csv.open(encoding="utf-8", newline="") as handle:
            source_rows = list(csv.DictReader(handle))
        features = core.read_json(package_dir / "model_manifest.json")["feature_columns"]
        prediction_input = Path(self.temp.name) / "verify_input.csv"
        with prediction_input.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(features)
            for prediction in archived:
                source_row = source_rows[int(prediction["row_id"].removeprefix("row-"))]
                writer.writerow([source_row[column] for column in features])

        result = subprocess.run([sys.executable, "-m", "workbench", "model.predict",
                                 "--package", str(package_dir), "--csv", str(prediction_input)],
                                cwd=ROOT, capture_output=True, text=True, encoding="utf-8", env=env, timeout=180)
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["rows"], 3)
        model_entry = next(item for item in package["files"] if item["name"] == "model.joblib")
        self.assertEqual(payload["model_sha256"], model_entry["sha256"])

        for expected, actual in zip(archived, payload["predictions"], strict=True):
            self.assertAlmostEqual(float(expected["y_pred"]), actual, places=9)

    def test_report_numbers_are_traceable(self) -> None:
        summary = runner.run_baseline(self.project, self.contract["contract_id"], self.protocol["protocol_id"],
                                      family="ridge")
        runner.verify_run(self.project, summary["run_id"])
        result = deliverables.build_report(self.project, self.protocol["protocol_id"])
        text = Path(result["report_path"]).read_text(encoding="utf-8")
        self.assertGreater(result["numbers"], 0)
        self.assertIn(f'data-run="{summary["run_id"]}"', text)
        self.assertIn('data-artifact="metrics.json"', text)
        self.assertIn("证据索引", text)
        self.assertIn(self.dataset["dataset_id"], text)

    @unittest.skipUnless(shutil.which("git"), "Git 不可用")
    def test_custom_algorithm_uses_committed_git_and_refuses_dirty_source(self) -> None:
        repo = Path(self.temp.name) / "source"
        repo.mkdir()
        source = repo / "forest.py"
        shutil.copyfile(ROOT / "workbench" / "algorithms" / "random_forest.py", source)
        git = ["git", "-C", str(repo)]
        subprocess.run(git + ["init", "-q"], check=True, capture_output=True)
        subprocess.run(git + ["add", "forest.py"], check=True, capture_output=True)
        subprocess.run(git + ["-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                             "commit", "-qm", "algorithm"], check=True, capture_output=True)
        commit = subprocess.check_output(git + ["rev-parse", "HEAD"], text=True).strip()
        blob = subprocess.check_output(git + ["cat-file", "blob", commit + ":forest.py"])
        summary = runner.run_baseline(self.project, self.contract["contract_id"], self.protocol["protocol_id"],
                                      family="custom", params={"n_estimators": 6}, algorithm_path=source,
                                      round_id="round-2", parent_round_id="round-1", changes=["model"])
        self.assertEqual(summary["algorithm"], {"git_sha": commit, "module_path": "forest.py",
                                                "source_sha256": core.sha256_bytes(blob), "source": "git",
                                                "api_version": 1})
        request = core.read_json(self.project.path("runs", summary["run_id"], "request.json"))
        self.assertEqual(request["algorithm"], summary["algorithm"])
        self.assertEqual(request["round_id"], "round-2")
        self.assertEqual(request["parent_round_id"], "round-1")
        self.assertEqual(request["changes"], ["model"])
        source.write_bytes(source.read_bytes() + b"\n# dirty\n")
        with self.assertRaisesRegex(core.WorkbenchError, "未提交改动"):
            runner.run_baseline(self.project, self.contract["contract_id"], self.protocol["protocol_id"],
                                family="custom", algorithm_path=source)

    def test_custom_bundle_via_cli_runs_without_git_and_verifies_manifest(self) -> None:
        bundle = Path(self.temp.name) / "bundle"
        bundle.mkdir()
        source = bundle / "forest.py"
        shutil.copyfile(ROOT / "workbench" / "algorithms" / "random_forest.py", source)
        manifest = bundle / "algorithm.json"
        core.write_json(manifest, {"git_sha": "a" * 40, "module_path": "forest.py",
                                   "source_sha256": core.sha256_file(source)})
        command = [sys.executable, "-B", "-m", "workbench", "run.submit", "--project", str(self.project.root),
                   "--contract", self.contract["contract_id"], "--protocol", self.protocol["protocol_id"],
                   "--algorithm-bundle", str(manifest), "--params", '{"n_estimators": 6}']
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        run_id = json.loads(result.stdout)["run_id"]
        summary = core.read_json(self.project.path("runs", run_id, "run_summary.json"))
        self.assertEqual(summary["algorithm"]["source"], "bundle")
        self.assertEqual(summary["algorithm"]["git_sha"], "a" * 40)
        self.assertTrue(runner.verify_run(self.project, run_id)["ok"])
        source.write_bytes(source.read_bytes() + b"\n# altered\n")
        with self.assertRaisesRegex(core.WorkbenchError, "源码与清单 SHA-256 不匹配"):
            runner.run_baseline(self.project, self.contract["contract_id"], self.protocol["protocol_id"],
                                family="custom", algorithm_bundle=manifest)


if __name__ == "__main__":
    unittest.main()
