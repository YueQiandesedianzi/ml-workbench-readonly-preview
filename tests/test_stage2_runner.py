"""Stage 2 keeps registered labels, frozen folds and preprocessing provenance."""
from __future__ import annotations

import csv
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from workbench import core, metrics, runner


class SealedRow(dict):
    def __getitem__(self, key):
        if key == "class":
            raise AssertionError("sealed target accessed")
        return super().__getitem__(key)

    def get(self, key, default=None):
        if key == "class":
            raise AssertionError("sealed target accessed")
        return super().get(key, default)


def example_bundle(root: Path, name: str, factory: str, task_type: str) -> tuple[Path, dict]:
    bundle_dir = root / name
    bundle_dir.mkdir()
    module = bundle_dir / "module.py"
    module.write_text(f"MODULE_API_VERSION = 1\n{factory}\n", encoding="utf-8")
    record = {"git_sha": "a" * 40, "module_path": module.name,
              "source_sha256": core.sha256_file(module), "task_type": task_type}
    manifest = bundle_dir / "manifest.json"
    core.write_json(manifest, record)
    return manifest, record


class ClassificationRunTests(unittest.TestCase):
    def test_frozen_multiclass_with_a_custom_preprocessor(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = core.create_project(root, "multiclass-run")
            csv_path = root / "observations.csv"
            labels = ["01", "1", "高"]
            with csv_path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(["group", "x", "class"])
                for label_index, label in enumerate(labels):
                    for index in range(14):
                        writer.writerow([f"g{label_index}-{index}", label_index * 100 + index, label])
            dataset = core.register_dataset(project, csv_path, {"group": core.ROLE_GROUP, "class": core.ROLE_TARGET},
                                            task_type="multiclass")
            protocol = core.freeze_split(project, dataset, strategy="stratified_group")
            assignments = core.load_assignments(project, protocol["protocol_id"])
            rows = core.dataset_rows(project, dataset, verify_sha256=True)
            protected_rows = [SealedRow(row) if assignments[f"row-{index:05d}"] == "test" else row
                              for index, row in enumerate(rows)]
            algorithm, algorithm_record = example_bundle(
                root, "model",
                "from sklearn.dummy import DummyClassifier\n"
                "def build_estimator(*, params, seed):\n"
                "    return DummyClassifier(strategy='most_frequent')",
                "classification",
            )
            preprocessor, preprocessing_record = example_bundle(
                root, "transform",
                "from sklearn.preprocessing import StandardScaler\n"
                "def build_estimator(*, params, seed):\n"
                "    return StandardScaler(**params)",
                "preprocessing",
            )
            split = project.path("data", "splits", protocol["protocol_id"], "split_assignments.csv")
            with patch.object(core, "dataset_rows", return_value=protected_rows):
                summary = runner.run_frozen_task(
                    project, protocol["protocol_id"], algorithm_bundle=algorithm, algorithm_record=algorithm_record,
                    preprocessing_bundle=preprocessor, preprocessing_record=preprocessing_record,
                    preprocessing_params={"with_mean": False},
                )
                verified = runner.verify_run(project, summary["run_id"], algorithm_bundle=algorithm,
                                             preprocessing_bundle=preprocessor)

            self.assertTrue(verified["ok"])
            self.assertEqual(summary["class_labels"], labels)
            self.assertEqual(summary["primary_metric"], "balanced_accuracy")
            self.assertAlmostEqual(summary["primary_value"], 1 / 3)
            self.assertEqual(summary["algorithm"]["git_sha"], algorithm_record["git_sha"])
            self.assertEqual(summary["preprocessing_module"]["params"], {"with_mean": False})
            self.assertEqual(core.sha256_file(split), protocol["assignments_sha256"])
            run_dir = project.path("runs", summary["run_id"])
            with (run_dir / "predictions.csv").open(encoding="utf-8", newline="") as handle:
                predictions = {row["row_id"]: row for row in csv.DictReader(handle)}
            self.assertEqual(set(predictions), {key for key, role in assignments.items() if role != "test"})
            self.assertEqual({row["y_true"] for row in predictions.values()}, set(labels))
            self.assertTrue(all(not row["residual"] for row in predictions.values()))
            oof = [row for row in predictions.values() if row["role"] == "train"]
            pooled = metrics.score("macro_f1", [row["y_true"] for row in oof], [row["y_pred"] for row in oof])
            self.assertEqual(core.read_json(run_dir / "metrics.json")["secondary"]["macro_f1"]["pooled_oof"],
                             pooled["value"])
            model = runner._imports()["joblib"].load(run_dir / "model.joblib")
            fitted_preprocessor = model.named_steps["custom_preprocess"]
            self.assertFalse(fitted_preprocessor.with_mean)
            self.assertEqual(fitted_preprocessor.n_samples_seen_, sum(role == "train" for role in assignments.values()))

    def test_classification_metrics_distinguish_label_strings_and_imbalance(self) -> None:
        actual = ["01", "01", "01", "1"]
        predicted = ["01", "01", "01", "01"]
        self.assertAlmostEqual(metrics.score("accuracy", actual, predicted)["value"], 0.75)
        self.assertAlmostEqual(metrics.score("balanced_accuracy", actual, predicted)["value"], 0.5)
        self.assertAlmostEqual(metrics.score("macro_f1", actual, predicted)["value"], 3 / 7)
