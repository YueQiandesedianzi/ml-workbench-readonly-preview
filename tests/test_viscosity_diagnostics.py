import csv
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from workbench import core
from workbench.viscosity_diagnostics import build_diagnostics


class ViscosityDiagnosticsTests(unittest.TestCase):
    def test_contributions_use_the_selected_split_and_exclude_sealed_rows(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = core.create_project(root, "viscosity fixture")
            data = root / "viscosity.csv"
            with data.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(["sample_id", "formulation_id", "temperature_c", "viscosity_pa_s"])
                for group in range(8):
                    for temperature in (40, 50):
                        writer.writerow([f"{group}@{temperature}", f"formulation-{group}", temperature, 20 + group])
            dataset = core.register_dataset(project, data, {
                "sample_id": "id", "formulation_id": "group", "temperature_c": "feature", "viscosity_pa_s": "target",
            })
            protocol = core.freeze_split(project, dataset, strategy="group", folds=2, dev_ratio=.25, test_ratio=.25)
            samples = core.dataset_rows(project, dataset)
            roles, folds = core.load_training_split(project, protocol, dataset, samples)
            dev_ids = [key for key, role in roles.items() if role == "dev"]
            errors = dict(zip(dev_ids[:2], (9, 12), strict=True))
            predictions = project.path("runs", "run-example", "predictions.csv")
            predictions.parent.mkdir()
            with predictions.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(["row_id", "role", "fold", "y_true", "y_pred"])
                for index, sample in enumerate(samples):
                    row_id = f"row-{index:05d}"
                    if roles[row_id] != "test":
                        truth = float(sample["viscosity_pa_s"])
                        writer.writerow([row_id, roles[row_id], folds.get(row_id, ""), truth, truth - errors.get(row_id, 0)])

            runs = [{"id": "run-example", "round_id": "round-1"}]
            result = build_diagnostics(project, runs, dataset, protocol)["roles"]
            self.assertEqual(set(result), {"train_oof", "dev"})
            self.assertEqual(result["train_oof"]["runs"]["round-1"]["metrics"]["rmse"], 0)
            dev = result["dev"]["runs"]["round-1"]
            self.assertEqual(dev["metrics"]["rmse"], 7.5)
            self.assertEqual(dev["groups"][0]["sse_share"], 1)
            self.assertEqual(dev["groups"][0]["rmse_without_group"], 0)
            self.assertEqual(dev["groups"][0]["max_abs_error"]["sse_share"], .64)
            test_id = next(key for key, role in roles.items() if role == "test")
            with predictions.open("a", newline="", encoding="utf-8") as handle:
                csv.writer(handle).writerow([test_id, "dev", "", 20, 20])
            with self.assertRaisesRegex(core.WorkbenchError, test_id):
                build_diagnostics(project, runs, dataset, protocol)


if __name__ == "__main__":
    unittest.main()
