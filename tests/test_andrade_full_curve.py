import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd


@unittest.skipUnless(importlib.util.find_spec("openpyxl"), "openpyxl 未安装")
class FullCurveAndradeTests(unittest.TestCase):
    def test_fit_expands_only_current_training_formulations(self):
        from openpyxl import Workbook

        from workbench.algorithms import andrade, andrade_full_curve

        with TemporaryDirectory() as directory:
            workbook_path = Path(directory) / "curves.xlsx"
            workbook = Workbook()
            holdout = workbook.active
            holdout.title = "C_MLQ_4"
            holdout.append(["Invalid holdout header"])
            temperatures = [30, 38, 42, 51, 71, 84]
            for nco, activation in ((6, 1270), (8, 1100)):
                sheet = workbook.create_sheet(f"C_MLQ_{nco}")
                sheet.append(["Viscosity", "Temperature"])
                sheet.append(["Pa.s", "°C"])
                for temperature in temperatures:
                    viscosity = .003 * np.exp(activation / (temperature + 64))
                    sheet.append([float(viscosity), temperature])
            workbook.save(workbook_path)
            workbook.close()

            descriptors = [
                {"Iso": "MLQ", "Polyol": "C", "pNCO": nco, "PolyTg": -64,
                 "PPMW": 1000 - 100 * nco, "PolyTPSA": 20.5, "IsoISF": .001}
                for nco in (4, 6, 8)
            ]
            eligible = pd.DataFrame({
                "diisocyanate": ["MLQ"] * 3, "polyol": ["C"] * 3,
                "nco_wt_pct": [6, 8, 6], "temperature_c": [42, 51, 71],
            })
            model = andrade_full_curve.build_estimator(params={
                "descriptor_rows": descriptors, "curve_workbook": workbook_path,
            }, seed=42)
            with patch.object(andrade, "_fit_activation", wraps=andrade._fit_activation) as fit_activation:
                model.fit(eligible, [np.nan] * len(eligible))
                self.assertEqual(fit_activation.call_count, 2)
                for call in fit_activation.call_args_list:
                    np.testing.assert_array_equal(call.args[0], temperatures)
            self.assertEqual(model.training_curve_counts_, {"C_MLQ_6": 6, "C_MLQ_8": 6})
            self.assertEqual(model.training_curve_points_, 12)

            held_out = pd.DataFrame({
                "diisocyanate": ["MLQ", "MLQ"], "polyol": ["C", "C"],
                "nco_wt_pct": [4, 4], "temperature_c": [40, 50],
            })
            with patch.object(andrade_full_curve, "load_workbook") as loader:
                prediction = model.predict(held_out)
                loader.assert_not_called()
                self.assertGreater(prediction[0], prediction[1])
                self.assertGreater(prediction[1], 0)


if __name__ == "__main__":
    unittest.main()
