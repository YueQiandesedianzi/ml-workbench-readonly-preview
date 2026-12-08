import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
import pandas as pd

from workbench.algorithms import andrade
from workbench.runner import build_pipeline


class AndradeTests(unittest.TestCase):
    def test_curve_recovers_b_with_a_fitted_as_a_nuisance_parameter(self):
        temperatures = np.array([40, 50, 60, 70, 80])
        viscosity = .025 * np.exp(1400 / (temperatures - (-64)))
        self.assertAlmostEqual(andrade._fit_activation(temperatures, viscosity, -64), 1400.0, places=7)

    @unittest.skipUnless(importlib.util.find_spec("openpyxl"), "openpyxl 未安装")
    def test_workbook_inputs_omit_author_curve_targets_and_sealed_formulations(self):
        from openpyxl import Workbook

        with TemporaryDirectory() as temp:
            path = Path(temp) / "fixture.xlsx"
            workbook = Workbook()
            sheet = workbook.active
            sheet.title = "PhysicochemicalSpace"
            sheet.append(["B", *andrade.WORKBOOK_COLUMNS])
            sheet.append(["not an input", "MLQ", "C", 4, -64, 4000, 20.2, .001])
            sheet.append(["sealed", "MLQ", "C", 6, -64, "not read", 20.2, .001])
            workbook.save(path)
            workbook.close()
            rows = andrade.load_descriptors(path, {("MLQ", "C", 4.0)})
            self.assertEqual(len(rows), 1)
            self.assertEqual(set(rows[0]), set(andrade.WORKBOOK_COLUMNS))
            self.assertEqual(rows[0]["PPMW"], 4000)

    def test_pipeline_reconstructs_a_monotonic_temperature_curve_in_pa_s(self):
        rows, targets, descriptors = [], [], []
        for nco in (4, 6, 8, 10):
            descriptors.append({"Iso": "MLQ", "Polyol": "C", "pNCO": nco, "PolyTg": -64,
                                "PPMW": 100 * nco, "PolyTPSA": 20 + nco, "IsoISF": .001 * nco})
            if nco == 10:
                continue
            for temperature in (40, 50, 60, 70, 80):
                rows.append({"diisocyanate": "MLQ", "polyol": "C", "nco_wt_pct": nco,
                             "temperature_c": temperature})
                targets.append(.003 * np.exp((1000 + 20 * nco) / (temperature + 64)))
        pipeline = build_pipeline("custom", {"descriptor_rows": descriptors}, ["temperature_c", "nco_wt_pct"],
                                  ["diisocyanate", "polyol"], estimator_factory=andrade.build_estimator)
        pipeline.fit(pd.DataFrame(rows), targets)
        prediction = pipeline.predict(pd.DataFrame([
            {"diisocyanate": "MLQ", "polyol": "C", "nco_wt_pct": 10, "temperature_c": temperature}
            for temperature in (40, 60, 80)
        ]))
        self.assertGreater(prediction[0], prediction[1])
        self.assertGreater(prediction[1], prediction[2])
        self.assertGreater(prediction[2], 0)
        inferred_b = np.log(prediction / .001) * np.array([104, 124, 144])
        np.testing.assert_allclose(inferred_b, inferred_b[:1].repeat(3), rtol=1e-12)


if __name__ == "__main__":
    unittest.main()
