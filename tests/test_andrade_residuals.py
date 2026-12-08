"""Regression checks for frozen-OOF residual pairing and temperature attribution."""
import unittest

from workbench import core
from workbench.andrade_residuals import build_paired_residuals


def _diagnostics():
    observations = [
        {"row_id": "a50", "sample_id": "A@50C", "group_id": "A", "temperature_c": 51.7, "y_true": 10.0},
        {"row_id": "b40", "sample_id": "B@40C", "group_id": "B", "temperature_c": 40.1, "y_true": 10.0},
        {"row_id": "a40", "sample_id": "A@40C", "group_id": "A", "temperature_c": 40.2, "y_true": 10.0},
        {"row_id": "b_unknown", "sample_id": "B-extra", "group_id": "B", "temperature_c": 43.1, "y_true": 10.0},
    ]
    before = {"b_unknown": 10.0, "a40": 13.0, "a50": 12.0, "b40": 6.0}
    after = {"b40": 8.0, "a50": 11.0, "b_unknown": 10.0, "a40": 16.0}
    runs = {
        key: {"predictions": [{"row_id": row_id, "y_pred": prediction} for row_id, prediction in values.items()]}
        for key, values in (("round-4", before), ("round-5", after))
    }
    return {"roles": {"train_oof": {"observations": observations, "runs": runs}, "dev": None, "test": None}}


class PairedResidualTests(unittest.TestCase):
    def test_net_attribution_and_nominal_bins_use_paired_rows(self):
        result = build_paired_residuals(_diagnostics())
        self.assertEqual(result["role"], "train_oof")
        self.assertEqual(result["sse_before"], 29)
        self.assertEqual(result["sse_after"], 41)
        self.assertEqual(result["delta_sse"], 12)
        self.assertEqual(result["gross_group_increase_sse"], 24)
        self.assertEqual(result["gross_group_decrease_sse"], 12)
        self.assertEqual(result["highlighted_group_ids"], ["A"])
        leading = result["groups"][0]
        self.assertEqual(leading["net_delta_share"], 2)
        self.assertEqual(leading["gross_increase_share"], 1)
        self.assertEqual([point["row_id"] for point in leading["points"]], ["a40", "a50"])
        self.assertEqual(leading["points"][0]["residual_before"], -3)
        self.assertEqual(leading["points"][0]["residual_after"], -6)
        self.assertEqual([row["nominal_temperature_c"] for row in result["temperatures"]], [40, 50, None])
        self.assertEqual([row["delta_sse"] for row in result["temperatures"]], [15, -3, 0])
        self.assertEqual(result["sensitivity_without_first"]["count"], 2)
        self.assertAlmostEqual(result["sensitivity_without_first"]["rmse_before"], 8 ** .5)
        self.assertAlmostEqual(result["sensitivity_without_first"]["rmse_after"], 2 ** .5)

    def test_requires_same_frozen_prediction_ids(self):
        diagnostics = _diagnostics()
        records = diagnostics["roles"]["train_oof"]["runs"]["round-5"]["predictions"]
        records[0]["row_id"] = records[1]["row_id"]
        with self.assertRaisesRegex(core.WorkbenchError, "round-5"):
            build_paired_residuals(diagnostics)
