"""Fold-local Andrade fits and Gaussian-process prediction of B."""
from __future__ import annotations

from collections import defaultdict

import numpy as np
from scipy.optimize import least_squares
from sklearn.base import BaseEstimator, RegressorMixin
from sklearn.gaussian_process import GaussianProcessRegressor
from sklearn.gaussian_process.kernels import ConstantKernel, RBF, WhiteKernel
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.utils.validation import check_is_fitted


MODULE_API_VERSION = 1
FORMULATION_COLUMNS = ("Iso", "Polyol", "pNCO")
DESCRIPTORS = ("PPMW", "PolyTPSA", "IsoISF")
WORKBOOK_COLUMNS = (*FORMULATION_COLUMNS, "PolyTg", *DESCRIPTORS)
PREDICTION_A = 0.001


def load_descriptors(workbook_path, allowed_keys):
    """Read only source-author descriptors for the eligible formulation keys."""
    from openpyxl import load_workbook

    wanted = set(allowed_keys)
    workbook = load_workbook(workbook_path, read_only=True, data_only=True)
    try:
        sheet = workbook["PhysicochemicalSpace"]
        header = next(sheet.iter_rows(max_row=1, values_only=True))
        positions = {name: header.index(name) for name in WORKBOOK_COLUMNS}
        left, right = min(positions.values()), max(positions.values())
        catalog = {}
        for cells in sheet.iter_rows(min_row=2, min_col=left + 1, max_col=right + 1, values_only=True):
            iso, polyol, nco = (cells[positions[column] - left] for column in FORMULATION_COLUMNS)
            if iso is None or polyol is None or nco is None:
                continue
            key = (str(iso), str(polyol), float(nco))
            if key not in wanted:
                continue
            if key in catalog:
                raise ValueError(f"物理化学工作表中配方重复：{key}")
            catalog[key] = dict(zip(FORMULATION_COLUMNS, key, strict=True))
            for column in ("PolyTg", *DESCRIPTORS):
                value = float(cells[positions[column] - left])
                if not np.isfinite(value):
                    raise ValueError(f"配方 {key} 的描述符 {column} 无效")
                catalog[key][column] = value
        if catalog.keys() != wanted:
            raise ValueError(f"物理化学工作表缺少配方：{sorted(wanted - catalog.keys())}")
        return [catalog[key] for key in sorted(catalog)]
    finally:
        workbook.close()


def _inverse_temperature(temperatures, glass_temperature):
    difference = temperatures - glass_temperature
    if not np.isfinite(difference).all() or np.any(difference <= 0):
        raise ValueError("Andrade 公式要求所有工作温度均高于对应配方的 PolyTg")
    return 1 / difference


def _fit_activation(temperatures, viscosity, glass_temperature):
    """Fit free A and nonnegative B by equal-weight least squares on the Pa·s scale."""
    if (len(set(temperatures)) < 2 or not np.isfinite(viscosity).all()
            or np.any(viscosity <= 0)):
        raise ValueError("Andrade 拟合需要至少两个不同温度和有限正黏度")
    scaled_inverse = 100 * _inverse_temperature(temperatures, glass_temperature)
    # Center at the coldest point so that the fitted exponent never overflows.
    centered = scaled_inverse - scaled_inverse.max()
    scaled_y = viscosity / viscosity.max()
    initial_b, initial_level = np.polyfit(centered, np.log(scaled_y), 1)

    def residual(parameters):
        level, activation = parameters
        return level * np.exp(activation * centered) - scaled_y

    def jacobian(parameters):
        level, activation = parameters
        factors = np.exp(activation * centered)
        return np.column_stack((factors, level * centered * factors))

    fit = least_squares(
        residual, [np.exp(initial_level), max(0.0, initial_b)], jac=jacobian,
        bounds=(0, np.inf), x_scale="jac", ftol=1e-12, xtol=1e-12, gtol=1e-12,
    )
    if not fit.success or not np.isfinite(fit.x).all():
        raise ValueError("Andrade 曲线参数拟合未收敛")
    return 100 * fit.x[1]


class AndradeRegressor(RegressorMixin, BaseEstimator):
    """Predict B from known composition descriptors, then reconstruct viscosity."""

    workbench_input = "raw_features"
    workbench_preprocessing = (
        "训练折内逐配方拟合 Andrade A/B，标准化 PPMW、PolyTPSA、IsoISF 后以高斯过程预测 B"
    )

    def __init__(self, *, descriptor_rows, seed):
        self.descriptor_rows = descriptor_rows
        self.seed = seed

    def _input_arrays(self, features):
        keys = [(str(iso), str(polyol), float(nco))
                for iso, polyol, nco in features.loc[:, ["diisocyanate", "polyol", "nco_wt_pct"]]
                .itertuples(index=False, name=None)]
        return keys, features["temperature_c"].to_numpy(dtype=float)

    def fit(self, X, y):
        keys, temperatures = self._input_arrays(X)
        viscosity = np.asarray(y, dtype=float)
        self.catalog_ = {tuple(row[column] for column in FORMULATION_COLUMNS): row for row in self.descriptor_rows}
        groups = defaultdict(list)
        for position, key in enumerate(keys):
            groups[key].append(position)
        x, activation = [], []
        for key, indices in sorted(groups.items()):
            row = self.catalog_[key]
            x.append([row[column] for column in DESCRIPTORS])
            activation.append(_fit_activation(temperatures[indices], viscosity[indices], row["PolyTg"]))
        kernel = (ConstantKernel(1, (1e-3, 1e3)) * RBF(1, (1e-3, 1e3))
                  + WhiteKernel(1e-3, (1e-5, 1e1)))
        self.regressor_ = make_pipeline(
            StandardScaler(), GaussianProcessRegressor(kernel=kernel, normalize_y=True, random_state=self.seed),
        )
        self.regressor_.fit(x, activation)
        return self

    def predict(self, X):
        check_is_fitted(self, "regressor_")
        keys, temperatures = self._input_arrays(X)
        rows = [self.catalog_[key] for key in keys]
        activation = self.regressor_.predict([[row[column] for column in DESCRIPTORS] for row in rows])
        if not np.isfinite(activation).all() or np.any(activation < 0):
            raise ValueError("GPR 产生了无效的 Andrade B 参数")
        glass_temperatures = np.array([row["PolyTg"] for row in rows])
        return PREDICTION_A * np.exp(activation * _inverse_temperature(temperatures, glass_temperatures))


def build_estimator(*, params, seed):
    """Create an unfitted estimator from vetted formulation descriptors."""
    if set(params) != {"descriptor_rows"} or not params["descriptor_rows"]:
        raise ValueError("Andrade 模块需要已核验的配方描述符表 descriptor_rows")
    return AndradeRegressor(descriptor_rows=params["descriptor_rows"], seed=seed)
