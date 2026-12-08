from collections import Counter, defaultdict
import csv
from pathlib import Path
import tempfile
import unittest

from workbench import core, synthetic_pu


class TestSyntheticPU(unittest.TestCase):
    def test_repeatable_dataset_preserves_roles_and_frozen_groups(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = synthetic_pu.build_preflight(root / "first")
            second = synthetic_pu.build_preflight(root / "second")
            first_report, second_report = (core.read_json(path) for path in (first, second))
            task, repeat = first_report["tasks"][0], second_report["tasks"][0]
            self.assertEqual(first_report["data_kind"], "synthetic")
            self.assertEqual(first_report["training_runs"], 0)
            self.assertEqual(task["rows"], 180)
            self.assertEqual(task["duplicates"]["duplicate_group_count"], 60)
            self.assertEqual(task["duplicates"]["conflicting_target_groups"], 60)
            self.assertEqual(task["freeze"]["crossing_groups"], 0)
            self.assertEqual(len(task["freeze"]["inner_folds"]), 5)
            source_path = first.parent / task["source"]["path"]
            self.assertEqual(source_path.read_bytes(), (second.parent / repeat["source"]["path"]).read_bytes())
            assignment_path = first.parent / task["artifacts"]["assignments"]
            self.assertEqual(assignment_path.read_bytes(),
                             (second.parent / repeat["artifacts"]["assignments"]).read_bytes())
            self.assertEqual(core.sha256_file(source_path), task["source"]["sha256"])
            self.assertEqual(core.sha256_file(assignment_path), task["freeze"]["assignments_sha256"])

            project = core.open_project(first.parent / task["artifacts"]["project"])
            dataset = core.load_dataset(project, task["artifacts"]["dataset_id"])
            with assignment_path.open(encoding="utf-8", newline="") as handle:
                assignments = list(csv.DictReader(handle))
            by_group = defaultdict(set)
            for row in assignments:
                by_group[row["group_id"]].add((row["role"], row["fold"]))
            self.assertEqual(len(by_group), 60)
            self.assertTrue(all(len(placements) == 1 for placements in by_group.values()))
            self.assertEqual(Counter(row["role"] for row in assignments), {"train": 108, "dev": 36, "test": 36})
            self.assertTrue(all(not row["fold"] for row in assignments if row["role"] in ("dev", "test")))
            self.assertTrue(all("target_range" not in role for role in task["freeze"]["roles"] if role["role"] != "train"))
            self.assertEqual(dataset["roles"][synthetic_pu.POST_TEST_COPY], core.ROLE_IGNORE)
            self.assertEqual(dataset["roles"][synthetic_pu.GROUP], core.ROLE_GROUP)
            self.assertEqual(dataset["roles"][synthetic_pu.SAMPLE_ID], core.ROLE_ID)
            self.assertEqual(dataset["target_unit"], "MPa")
            rows = core.dataset_rows(project, dataset, verify_sha256=True)
            self.assertTrue(all(row[synthetic_pu.TARGET] == row[synthetic_pu.POST_TEST_COPY] for row in rows))
            self.assertEqual(sum(not row["cure_temp_c"] for row in rows), 21)

    def test_existing_output_remains_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            marker = root / "existing.csv"
            marker.write_text("keep this", encoding="utf-8")
            with self.assertRaises(core.WorkbenchError):
                synthetic_pu.build_preflight(root)
            self.assertEqual(list(root.iterdir()), [marker])
            self.assertEqual(marker.read_text(encoding="utf-8"), "keep this")
