"""Stage 1 classification data and frozen split behavior."""
from __future__ import annotations

import csv
from pathlib import Path
import tempfile
import unittest

from workbench import core


class FrozenClassificationTests(unittest.TestCase):
    def setUp(self) -> None:
        storage = tempfile.TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        self.root = Path(storage.name)
        self.data_path = self.root / "labels.csv"
        self.project = core.create_project(self.root, "分类预检")
        self.roles = {"input_key": core.ROLE_GROUP, "class": core.ROLE_TARGET}

    def write_csv(self, rows: list[tuple[str, str, str]]) -> None:
        with self.data_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["input_key", "x", "class"])
            writer.writerows(rows)

    def test_classification_preserves_labels_and_checks_required_count(self) -> None:
        self.write_csv([("g0", "0", "01"), ("g1", "1", "1"), ("g2", "2", "高")])
        report = core.inspect_csv(self.data_path, self.roles, task_type="multiclass")
        self.assertEqual(report["target_labels"], ["01", "1", "高"])
        self.assertEqual(report["columns"]["class"], "categorical")
        self.assertFalse(report["blocking"])
        with self.assertRaisesRegex(core.WorkbenchError, "恰好 2 个标签"):
            core.register_dataset(self.project, self.data_path, self.roles, task_type="binary")
        with self.assertRaisesRegex(core.WorkbenchError, "无法解析为数值"):
            core.register_dataset(self.project, self.data_path, self.roles)

    def test_grouped_folds_cover_classes_and_reproduce_assignments(self) -> None:
        labels = ("++", "+-", "-+", "--")
        examples = [(f"g{c}-{g}", str(g), label)
                    for c, label in enumerate(labels) for g in range(12) for _ in range(2)]
        # A duplicate input group can contain multiple labels.
        examples.extend([("mixed", "10", "++"), ("mixed", "10", "--")])
        self.write_csv(examples)
        data = core.register_dataset(self.project, self.data_path, self.roles, task_type="multiclass")
        protocols = [core.freeze_split(self.project, data, strategy="stratified_group", seed=91)
                     for _ in range(2)]
        first, second = protocols
        self.assertEqual(first["assignments_sha256"], second["assignments_sha256"])
        self.assertEqual(first["class_distribution"], second["class_distribution"])
        rows = core.dataset_rows(self.project, data, verify_sha256=True)
        roles, folds = core.load_training_split(self.project, first, data, rows)
        places = {}
        for index, row in enumerate(rows):
            row_id = f"row-{index:05d}"
            places.setdefault(row["input_key"], set()).add((roles[row_id], folds.get(row_id)))
        self.assertTrue(all(len(placements) == 1 for placements in places.values()))
        for support in first["class_distribution"].values():
            self.assertEqual(set(support), set(labels))
            self.assertTrue(all(support.values()))
        for fold in first["validation_folds"]:
            for split in ("train", "validation"):
                self.assertTrue(all(fold[split].values()))
                self.assertEqual(set(fold[split]), set(labels))

        split = self.project.path("data", "splits", first["protocol_id"], "split_assignments.csv")
        split.write_bytes(split.read_bytes() + b"\n")
        with self.assertRaisesRegex(core.WorkbenchError, "分配哈希不一致"):
            core.load_training_split(self.project, first, data, rows)

    def test_sparse_classes_block_before_writing_a_split(self) -> None:
        self.write_csv([(f"mostly-{n}", str(n), "常见") for n in range(30)]
                       + [(f"rare-{n}", str(n), "少见") for n in range(6)])
        data = core.register_dataset(self.project, self.data_path, self.roles, task_type="binary")
        with self.assertRaisesRegex(core.WorkbenchError, "少见.*6 个独立组.*至少需要 7 组"):
            core.freeze_split(self.project, data, strategy="stratified_group", folds=5)
        self.assertFalse(list(self.project.path("protocols").glob("*.json")))


if __name__ == "__main__":
    unittest.main()
