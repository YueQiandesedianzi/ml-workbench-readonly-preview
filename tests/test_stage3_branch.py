"""Branch from a stored round without opening sealed observations."""
from __future__ import annotations

from contextlib import nullcontext
import csv
from importlib.util import find_spec
from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch

from workbench import core, stage2


class _SealedRow(dict):
    def __getitem__(self, key):
        if key in {"x", "y"}:
            raise AssertionError("A sealed feature or target reached the runner")
        return super().__getitem__(key)

    def get(self, key, default=None):
        if key in {"x", "y"}:
            raise AssertionError("A sealed feature or target reached the runner")
        return super().get(key, default)


@skipUnless(find_spec("sklearn"), "需要 scikit-learn 运行冻结分支")
class Stage3BranchTests(TestCase):
    def test_branch_preserves_parent_config_and_freeze_and_retries_idempotently(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            accepted = root / "accepted"
            project = core.create_project(accepted / "projects", "frozen-test")
            source = root / "data.csv"
            with source.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(("sample_group", "x", "y"))
                writer.writerows((f"g{i}", i, i * 2 + i % 3) for i in range(50))
            dataset = core.register_dataset(project, source, {"sample_group": core.ROLE_GROUP, "y": core.ROLE_TARGET})
            protocol = core.freeze_split(project, dataset, strategy="group", seed=17)
            protocol_id = protocol["protocol_id"]
            split_path = project.path("data", "splits", protocol_id, "split_assignments.csv")
            report = accepted / "preflight.json"
            assignments = core.load_assignments(project, protocol_id)
            core.write_json(report, {"schema_version": 1, "tasks": [{
                "id": "regression", "task_type": "regression", "title": "Regression", "rows": 50, "labels": [],
                "freeze": {"protocol_id": protocol_id, "assignments_sha256": protocol["assignments_sha256"],
                           "roles": [{"role": role, "rows": list(assignments.values()).count(role)}
                                     for role in ("train", "dev", "test")]},
                "artifacts": {"project": f"projects/{project.root.name}", "dataset_id": dataset["dataset_id"],
                              "dataset_sha256": dataset["sha256"]},
            }]})
            modules, bundles = {}, {}
            for module_id, kind, constructor, library, expr, defaults in (
                ("ridge", "regression", "Ridge", "linear_model", "Ridge(**params)", {"alpha": 0.9}),
                ("forest", "regression", "RandomForestRegressor", "ensemble",
                 "RandomForestRegressor(random_state=seed, n_jobs=1, **params)", {"n_estimators": 4}),
                ("standard", "preprocessing", "StandardScaler", "preprocessing", "StandardScaler(**params)",
                 {"with_mean": True}),
                ("robust", "preprocessing", "RobustScaler", "preprocessing", "RobustScaler(**params)", {}),
            ):
                path = root / module_id
                path.mkdir()
                module = path / "module.py"
                module.write_text(f"from sklearn.{library} import {constructor}\nMODULE_API_VERSION = 1\n"
                                  f"def build_estimator(*, params, seed):\n    return {expr}\n", encoding="utf-8")
                evidence = {"id": module_id, "task_type": kind, "git_sha": "a" * 40, "git_commit": "a" * 40,
                            "source_sha256": core.sha256_file(module), "module_path": module.name, "params": defaults}
                bundle = path / "manifest.json"
                core.write_json(bundle, evidence)
                modules[module_id], bundles[module_id] = evidence, bundle
            registry = Mock()
            registry.get_module.side_effect = modules.__getitem__
            registry.run_params.side_effect = lambda ident, params: modules[ident]["params"] | (params or {})
            registry.source_bundle.side_effect = lambda ident: nullcontext(bundles[ident])
            registry.list_modules.return_value = list(modules.values())
            registry.list_drafts.return_value = []
            registry.template.return_value = {}
            runner_launch = Mock(side_effect=lambda argv, **kwargs: CompletedProcess(argv, stage2._worker(Path(argv[-1]))))
            launcher = SimpleNamespace(run=runner_launch, TimeoutExpired=TimeoutExpired)
            rows = core.dataset_rows(project, dataset)
            protected_rows = [_SealedRow(row) if assignments[f"row-{i:05d}"] == "test" else row
                              for i, row in enumerate(rows)]
            with (patch.object(stage2, "ModuleRegistry", return_value=registry),
                  patch.object(stage2, "subprocess", launcher),
                  patch.object(core, "dataset_rows", return_value=protected_rows)):
                workspace = stage2.Stage2Workspace(report, root / "state")
                baseline = workspace.dispatch("run", {
                    "task_id": "regression", "module_id": "ridge", "params": {"alpha": 3.0},
                    "preprocessing_id": "standard", "preprocessing_params": {"with_mean": False},
                })["run"]
                parent_path, = workspace.runs_path.glob("stage2-*.json")
                # Model a historical Stage 2 receipt that predates the richer Stage 3 summary fields.
                for field in ("seed", "primary_metric", "protocol_sha256", "dataset_sha256"):
                    baseline.pop(field)
                core.write_json(parent_path, baseline)
                baseline_bytes = parent_path.read_bytes()

                request = {"parent_id": baseline["id"], "changed_slot": "algorithm", "module_id": "forest"}
                child = workspace.dispatch("branch", request)["run"]
                self.assertEqual(workspace.dispatch("branch", request)["run"], child)
                grandchild = workspace.dispatch("branch", {
                    "parent_id": child["id"], "changed_slot": "preprocessing", "module_id": "robust",
                })["run"]
                with self.assertRaisesRegex(core.WorkbenchError, "不同的源码"):
                    workspace.dispatch("branch", {**request, "module_id": "ridge"})
                with self.assertRaisesRegex(core.WorkbenchError, "只允许指定父轮次"):
                    workspace.dispatch("branch", {**request, "preprocessing_id": "robust"})
                self.assertEqual({run["id"] for run in workspace.catalog()["runs"]},
                                 {baseline["id"], child["id"], grandchild["id"]})

            self.assertEqual(runner_launch.call_count, 3)
            self.assertEqual(parent_path.read_bytes(), baseline_bytes)
            self.assertEqual((child["parent_id"], child["changed_slot"], child["preprocessing_params"]),
                             (baseline["id"], "algorithm", {"with_mean": False}))
            self.assertEqual((grandchild["parent_id"], grandchild["changed_slot"], grandchild["params"]),
                             (child["id"], "preprocessing", child["params"]))
            self.assertEqual(core.sha256_file(split_path), protocol["assignments_sha256"])
            base_request = core.read_json(project.path("runs", baseline["id"], "request.json"))
            for child_run in (child, grandchild):
                run_dir = project.path("runs", child_run["id"])
                child_request = core.read_json(run_dir / "request.json")
                for key in ("contract_id", "seed", "dataset_sha256", "protocol_id", "protocol_sha256", "assignments_sha256"):
                    self.assertEqual(child_request[key], base_request[key])
                with (run_dir / "predictions.csv").open(encoding="utf-8", newline="") as handle:
                    predictions = list(csv.DictReader(handle))
                self.assertEqual({row["row_id"] for row in predictions},
                                 {row for row, role in assignments.items() if role != "test"})
                self.assertEqual(child_request["changes"][0]["parent_id"], child_run["parent_id"])
