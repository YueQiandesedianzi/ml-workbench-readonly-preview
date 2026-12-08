"""Post-hoc attribution of the round 4 to round 5 out-of-fold changes."""

from __future__ import annotations

import csv
import math
import warnings
from collections import defaultdict
from pathlib import Path

import numpy as np
from openpyxl import load_workbook
from scipy.linalg import cho_solve
from scipy.optimize import minimize_scalar
from sklearn.exceptions import ConvergenceWarning
from sklearn.gaussian_process import GaussianProcessRegressor
from sklearn.gaussian_process.kernels import ConstantKernel, RBF, WhiteKernel
from sklearn.preprocessing import StandardScaler

from scripts.prepare_pu_viscosity import SOURCE_SHA256, read_curve
from . import core
from .algorithms.andrade import (
    DESCRIPTORS,
    FORMULATION_COLUMNS,
    PREDICTION_A,
    _fit_activation,
    _inverse_temperature,
    load_descriptors,
)


def _fit_curve(temperature, viscosity, glass_temperature):
    b = _fit_activation(temperature, viscosity, glass_temperature)
    inverse = _inverse_temperature(temperature, glass_temperature)
    max_inverse = inverse.max()
    shape = np.exp(b * (inverse - max_inverse))
    cold_level = np.dot(shape, viscosity) / np.dot(shape, shape)
    a = cold_level * np.exp(-b * max_inverse)
    rmse = np.sqrt(np.mean((viscosity - cold_level * shape) ** 2))
    return {"a_pa_s": float(a), "b_k": float(b), "rmse_pa_s": float(rmse)}


def _fixed_a_reference(temperature, viscosity, glass_temperature):
    inverse = _inverse_temperature(temperature, glass_temperature)
    point_b = np.log(viscosity / PREDICTION_A) / inverse
    lo, hi = max(0., point_b.min()), max(0., point_b.max())
    if lo == hi:
        return float(lo)

    def loss(b):
        return np.sum((viscosity - PREDICTION_A * np.exp(b * inverse)) ** 2)

    fit = minimize_scalar(loss, bounds=(lo, hi), method="bounded", options={"xatol": 1e-10})
    if not fit.success:
        raise core.WorkbenchError("折外诊断的固定 A 参考曲线拟合未收敛", 2)
    return float(fit.x)


def _load_training(project, protocol):
    dataset = core.load_dataset(project, protocol["dataset_id"])
    rows = core.dataset_rows(project, dataset, verify_sha256=True)
    roles, folds = core.load_training_split(project, protocol, dataset, rows)
    training = defaultdict(list)
    for index, row in enumerate(rows):
        row_id = f"row-{index:05d}"
        if roles[row_id] == "train":
            training[row[protocol["group_column"]]].append({
                "row_id": row_id, "fold": folds[row_id],
                "key": (row["diisocyanate"], row["polyol"], float(row["nco_wt_pct"])),
                "temperature": float(row["temperature_c"]), "truth": float(row[dataset["target"]]),
            })
    return training


def _archived_round(project, training, run):
    known = {row["row_id"]: row for group in training.values() for row in group}
    path = project.path("runs", run["id"], "predictions.csv")
    predictions = {}
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if row["role"] != "train":
                continue
            row_id = row["row_id"]
            archived = known.get(row_id)
            y_pred = float(row["y_pred"])
            if (archived is None or row_id in predictions or str(archived["fold"]) != row["fold"]
                    or archived["truth"] != float(row["y_true"]) or not math.isfinite(y_pred) or y_pred <= 0):
                raise core.WorkbenchError(f"{run['round_id']} 的折外归档与冻结划分不一致：{row_id}", 2)
            predictions[row_id] = y_pred
    if predictions.keys() != known.keys():
        raise core.WorkbenchError(f"{run['round_id']} 的折外归档缺少预测", 2)
    return predictions, core.sha256_file(path)


def _group_curve_parameters(training, descriptor_path, raw_path, archived):
    keys = {group[0]["key"] for group in training.values()}
    descriptors = {
        tuple(row[column] for column in FORMULATION_COLUMNS): row
        for row in load_descriptors(descriptor_path, keys)
    }
    workbook = load_workbook(raw_path, read_only=True, data_only=True)
    records = []
    try:
        for group_id, observations in sorted(training.items(), key=lambda item: item[1][0]["key"]):
            descriptor = descriptors[observations[0]["key"]]
            tg = descriptor["PolyTg"]
            temperature = np.array([row["temperature"] for row in observations])
            truth = np.array([row["truth"] for row in observations])
            raw = read_curve(workbook[group_id])
            full_temperatures = np.array([t for _, t, _ in raw])
            full_truth = np.array([y for _, _, y in raw])
            inverse = _inverse_temperature(temperature, tg)
            archived_b = []
            for predictions in archived:
                estimates = np.log([predictions[row["row_id"]] / PREDICTION_A for row in observations]) / inverse
                if np.ptp(estimates) > 1e-7:
                    raise core.WorkbenchError(f"配方 {group_id} 的归档预测无法由唯一 Andrade B 重建", 2)
                archived_b.append(float(estimates.mean()))
            records.append({
                "group_id": group_id, "fold": observations[0]["fold"], "glass_transition_c": tg,
                "registered_point_count": len(observations), "complete_point_count": len(raw),
                "curve_fit_round4": _fit_curve(temperature, truth, tg),
                "curve_fit_round5": _fit_curve(full_temperatures, full_truth, tg),
                "b_reference_fixed_a": _fixed_a_reference(temperature, truth, tg),
                "b_pred_round4": archived_b[0], "b_pred_round5": archived_b[1],
                "_descriptors": [descriptor[name] for name in DESCRIPTORS],
                "_truth": truth, "_inverse": inverse,
            })
    finally:
        workbook.close()
    return records


def _fit_gp(x, target, seed, *, fixed_kernel=None):
    kernel = fixed_kernel
    if kernel is None:
        kernel = ConstantKernel(1, (1e-3, 1e3)) * RBF(1, (1e-3, 1e3)) + WhiteKernel(1e-3, (1e-5, 1e1))
    options = {"optimizer": None} if fixed_kernel is not None else {}
    gp = GaussianProcessRegressor(kernel=kernel, normalize_y=True, random_state=seed, **options)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", ConvergenceWarning)
        gp.fit(x, target)
    return gp


def _label_weights(gp, validation, training_features):
    # The mean-restoring term accounts for the training-label centering in normalize_y.
    weights = cho_solve((gp.L_, True), gp.kernel_(validation, training_features).T).T
    return weights + (1 - weights.sum(axis=1, keepdims=True)) / len(training_features)


def _attribute_folds(groups, protocol):
    fold_reports = []
    for fold in sorted({record["fold"] for record in groups}):
        train = [record for record in groups if record["fold"] != fold]
        holdout = [record for record in groups if record["fold"] == fold]
        features = [record["_descriptors"] for record in train]
        scale = StandardScaler().fit(features)
        x = scale.transform(features)
        validation = scale.transform([record["_descriptors"] for record in holdout])
        b4 = [record["curve_fit_round4"]["b_k"] for record in train]
        b5 = [record["curve_fit_round5"]["b_k"] for record in train]
        gp4 = _fit_gp(x, b4, protocol["seed"])
        gp5 = _fit_gp(x, b5, protocol["seed"])
        gp5on4 = _fit_gp(x, b5, protocol["seed"], fixed_kernel=gp4.kernel_)
        gp4on5 = _fit_gp(x, b4, protocol["seed"], fixed_kernel=gp5.kernel_)
        label_weights = _label_weights(gp4, validation, x)
        label_effects = label_weights * (np.array(b5) - b4)
        for record, old, new, frozen4, frozen5, weights, effects in zip(
            holdout, gp4.predict(validation), gp5.predict(validation),
            gp5on4.predict(validation), gp4on5.predict(validation), label_weights, label_effects, strict=True,
        ):
            if (not np.isclose(old, record["b_pred_round4"], rtol=1e-9, atol=1e-7)
                    or not np.isclose(new, record["b_pred_round5"], rtol=1e-9, atol=1e-7)):
                raise core.WorkbenchError(f"第 {fold} 折的 GPR B 未能重现归档预测：{record['group_id']}", 2)
            record.update({
                "b_pred_round5_labels_fixed_r4_kernel": float(frozen4),
                "b_pred_round4_labels_fixed_r5_kernel": float(frozen5),
            })
            if not np.isclose(effects.sum(), frozen4 - old, rtol=1e-8, atol=1e-6):
                raise core.WorkbenchError(f"第 {fold} 折的训练 B 变化未能重现固定核预测：{record['group_id']}", 2)
            record["training_label_contributions"] = sorted((
                {"group_id": neighbor["group_id"], "fixed_kernel_weight": float(weight),
                 "b_round4_k": old_label, "b_round5_k": new_label, "prediction_change_k": float(effect)}
                for neighbor, weight, old_label, new_label, effect in zip(train, weights, b4, b5, effects, strict=True)
            ), key=lambda item: -abs(item["prediction_change_k"]))
            truth, inverse = record.pop("_truth"), record.pop("_inverse")
            for scenario in ("round4", "round5", "round5_labels_fixed_r4_kernel", "round4_labels_fixed_r5_kernel"):
                prediction = PREDICTION_A * np.exp(record[f"b_pred_{scenario}"] * inverse)
                record[f"sse_{scenario}"] = float(np.sum((truth - prediction) ** 2))
            record["delta_sse"] = record["sse_round5"] - record["sse_round4"]
            for stage in ("round4", "round5"):
                record[f"b_error_{stage}"] = record[f"b_pred_{stage}"] - record["b_reference_fixed_a"]
        fold_reports.append({
            "fold": fold, "training_groups": len(train), "holdout_groups": [record["group_id"] for record in holdout],
            "round4_kernel": str(gp4.kernel_), "round5_kernel": str(gp5.kernel_),
            "round4_kernel_theta": gp4.kernel_.theta.tolist(), "round5_kernel_theta": gp5.kernel_.theta.tolist(),
        })
    return fold_reports


def build_attribution(project: core.Project, protocol: dict, source_dir: Path) -> dict:
    """Diagnose archived Andrade OOF outputs using only the outer training formulations."""
    training = _load_training(project, protocol)
    all_runs = core.read_json(project.path("deliverables", "comparison.json"))["runs"]
    rounds = {run["round_id"]: run for run in all_runs}
    if not {"round-4", "round-5"} <= rounds.keys():
        raise core.WorkbenchError("Andrade 归因需要第 4、5 轮的归档预测", 2)
    archive_pairs = [_archived_round(project, training, rounds[rid]) for rid in ("round-4", "round-5")]
    descriptor_path = source_dir / "FeatureSpaces.xlsx"
    raw_path = source_dir / "ViscTempData.xlsx"
    workbooks = {p.name: core.sha256_file(p) for p in (descriptor_path, raw_path)}
    if workbooks != SOURCE_SHA256:
        raise core.WorkbenchError("Andrade 归因的工作簿与论文固定版本校验值不一致", 2)
    groups = _group_curve_parameters(training, descriptor_path, raw_path, [pred for pred, _ in archive_pairs])
    folds = _attribute_folds(groups, protocol)
    n_rows = sum(record["registered_point_count"] for record in groups)
    overall = {"group_count": len(groups), "point_count": n_rows}
    for stage in ("round4", "round5", "round5_labels_fixed_r4_kernel", "round4_labels_fixed_r5_kernel"):
        sse = math.fsum(record[f"sse_{stage}"] for record in groups)
        overall[f"sse_{stage}"] = sse
        overall[f"rmse_{stage}"] = math.sqrt(sse / n_rows)
    for stage in ("round4", "round5"):
        errors = [record[f"b_error_{stage}"] for record in groups]
        overall[f"b_bias_{stage}"] = math.fsum(errors) / len(errors)
        overall[f"b_mae_{stage}"] = math.fsum(abs(e) for e in errors) / len(errors)
    overall["label_change_sse"] = overall["sse_round5_labels_fixed_r4_kernel"] - overall["sse_round4"]
    overall["kernel_refit_sse"] = overall["sse_round5"] - overall["sse_round5_labels_fixed_r4_kernel"]
    for record in groups:
        record.pop("_descriptors")
    return {
        "scope": "train_oof", "fixed_a_pa_s": PREDICTION_A, "overall": overall, "folds": folds,
        "groups": sorted(groups, key=lambda record: (-record["delta_sse"], record["group_id"])),
        "provenance": {"protocol_id": protocol["protocol_id"], "workbook_digests": workbooks,
                       "round4_prediction_sha256": archive_pairs[0][1], "round5_prediction_sha256": archive_pairs[1][1]},
    }
