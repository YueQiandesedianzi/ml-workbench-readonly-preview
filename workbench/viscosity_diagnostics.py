"""Join frozen group assignments with saved predictions for PU viscosity plots."""
from __future__ import annotations

from collections import defaultdict
import csv
import math
from statistics import median

from . import core, metrics


def _role_report(observations: list[dict], predictions: list[dict]) -> dict:
    groups = defaultdict(list)
    for observation, prediction in zip(observations, predictions, strict=True):
        groups[observation["group_id"]].append((observation, prediction))
    squared_error = math.fsum(point["residual"] ** 2 for point in predictions)
    summaries = []
    for group_id, points in groups.items():
        observed = [row["y_true"] for row, _ in points]
        residuals = [prediction["residual"] for _, prediction in points]
        sse = math.fsum(value ** 2 for value in residuals)
        worst_observed, worst_predicted = max(points, key=lambda point: abs(point[1]["residual"]))
        remaining = len(predictions) - len(points)
        summaries.append({
            "group_id": group_id, "count": len(points), "sse": sse,
            "sse_share": sse / squared_error if squared_error else 0.0,
            "rmse": math.sqrt(sse / len(points)),
            "mae": math.fsum(abs(value) for value in residuals) / len(points),
            "mean_residual": math.fsum(residuals) / len(points),
            "min_observed": min(observed), "max_observed": max(observed), "median_observed": median(observed),
            "rmse_without_group": math.sqrt(max(0.0, squared_error - sse) / remaining) if remaining else None,
            "max_abs_error": {
                "row_id": worst_observed["row_id"], "sample_id": worst_observed["sample_id"],
                "temperature_c": worst_observed["temperature_c"], "y_true": worst_observed["y_true"],
                "y_pred": worst_predicted["y_pred"], "residual": worst_predicted["residual"],
                "sse_share": worst_predicted["residual"] ** 2 / squared_error if squared_error else 0.0,
            },
        })
    truth = [row["y_true"] for row in observations]
    predicted = [point["y_pred"] for point in predictions]
    scores = {name: metrics.score(name, truth, predicted)["value"] for name in ("rmse", "mae", "r2")}
    scores["median_ae"] = median(abs(point["residual"]) for point in predictions)
    return {
        "predictions": predictions, "groups": sorted(summaries, key=lambda item: (-item["sse"], item["group_id"])),
        "metrics": scores,
    }


def build_diagnostics(project: core.Project, runs: list[dict], dataset: dict, protocol: dict) -> dict:
    """Build aligned train OOF and development views. Keep the sealed test data out of the report."""
    rows = core.dataset_rows(project, dataset, verify_sha256=True)
    assignments, folds = core.load_training_split(project, protocol, dataset, rows)
    role_keys = {"train": "train_oof", "dev": "dev"}
    roles = {key: {"observations": [], "runs": {}} for key in role_keys.values()}
    observations = {}
    for index, row in enumerate(rows):
        row_id = f"row-{index:05d}"
        role = assignments[row_id]
        if role not in role_keys:
            continue
        point = {
            "row_id": row_id, "sample_id": row["sample_id"], "group_id": row[protocol["group_column"]],
            "temperature_c": float(row["temperature_c"]), "y_true": float(row[dataset["target"]]),
        }
        roles[role_keys[role]]["observations"].append(point)
        observations[row_id] = point

    for run in runs:
        by_row = {}
        path = project.path("runs", run["id"], "predictions.csv")
        with path.open(encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                row_id = row["row_id"]
                truth, prediction = float(row["y_true"]), float(row["y_pred"])
                if (row_id not in observations or row_id in by_row or row["role"] != assignments[row_id]
                        or row["fold"] != str(folds.get(row_id, ""))
                        or truth != observations[row_id]["y_true"] or not math.isfinite(prediction)):
                    raise core.WorkbenchError(f"轮次 {run['round_id']} 的预测不符合冻结划分：{row_id}", 2)
                by_row[row_id] = {"row_id": row_id, "y_pred": prediction, "residual": truth - prediction}
        if by_row.keys() != observations.keys():
            raise core.WorkbenchError(f"轮次 {run['round_id']} 缺少诊断预测", 2)
        for role in roles.values():
            points = role["observations"]
            role["runs"][run["round_id"]] = _role_report(points, [by_row[row["row_id"]] for row in points])

    for role in roles.values():
        observed = [row["y_true"] for row in role["observations"]]
        role.update({
            "rows": len(observed), "group_count": len({row["group_id"] for row in role["observations"]}),
            "min_observed": min(observed), "max_observed": max(observed), "median_observed": median(observed),
        })
    return {"residual_definition": "observed_minus_predicted", "roles": roles}
