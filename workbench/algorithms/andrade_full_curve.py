"""Fit Andrade A and B on the complete curves of this fit's formulations."""
from __future__ import annotations

import pandas as pd
from openpyxl import load_workbook

from scripts.prepare_pu_viscosity import read_curve
from workbench.algorithms.andrade import AndradeRegressor


MODULE_API_VERSION = 1


class FullCurveAndradeRegressor(AndradeRegressor):
    """Reuse the five-point estimator with complete training curves as fit inputs."""

    workbench_preprocessing = (
        "每个训练折仅用该折训练配方的完整原始曲线拟合 Andrade A/B，"
        "沿用 PPMW、PolyTPSA、IsoISF 的标准化和高斯过程回归"
    )

    def __init__(self, *, descriptor_rows, seed, curve_workbook):
        super().__init__(descriptor_rows=descriptor_rows, seed=seed)
        self.curve_workbook = curve_workbook

    def fit(self, X, y):
        keys, _ = self._input_arrays(X)
        features, viscosities, counts = [], [], {}
        workbook = load_workbook(self.curve_workbook, read_only=True, data_only=True)
        try:
            for iso, polyol, nco in sorted(set(keys)):
                sheet_name = f"{polyol}_{iso}_{nco:g}"
                try:
                    curve = read_curve(workbook[sheet_name])
                except KeyError as exc:
                    raise ValueError(f"原始黏度工作簿中缺少训练配方 {sheet_name}") from exc
                counts[sheet_name] = len(curve)
                for _, temperature, viscosity in curve:
                    features.append((iso, polyol, nco, temperature))
                    viscosities.append(viscosity)
        finally:
            workbook.close()

        raw_features = pd.DataFrame.from_records(
            features, columns=["diisocyanate", "polyol", "nco_wt_pct", "temperature_c"],
        )
        super().fit(raw_features, viscosities)
        self.training_curve_counts_ = counts
        self.training_curve_points_ = sum(counts.values())
        return self


def build_estimator(*, params, seed):
    """Create an unfitted estimator for the verified descriptor and curve sources."""
    if (set(params) != {"descriptor_rows", "curve_workbook"}
            or not params["descriptor_rows"] or not params["curve_workbook"]):
        raise ValueError("完整曲线 Andrade 模块需要理化描述符表和已核验的原始工作簿")
    return FullCurveAndradeRegressor(
        descriptor_rows=params["descriptor_rows"], seed=seed, curve_workbook=params["curve_workbook"],
    )
