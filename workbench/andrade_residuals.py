"""Compare paired Andrade predictions on the frozen training OOF observations."""
from __future__ import annotations

from collections import defaultdict
from math import fsum, isfinite, sqrt
import re

from . import core


_NOMINAL_TEMPERATURE = re.compile(r"@(\d+)C$")


def _summarize(points: list[dict]) -> dict:
    count = len(points)
    sse_before = fsum(point["residual_before"] ** 2 for point in points)
    sse_after = fsum(point["residual_after"] ** 2 for point in points)
    return {
        "count": count,
        "sse_before": sse_before,
        "sse_after": sse_after,
        "delta_sse": fsum(point["delta_sse"] for point in points),
        "rmse_before": sqrt(sse_before / count) if count else None,
        "rmse_after": sqrt(sse_after / count) if count else None,
        "mean_residual_before": fsum(point["residual_before"] for point in points) / count if count else None,
        "mean_residual_after": fsum(point["residual_after"] for point in points) / count if count else None,
    }


def _predictions(run: dict, row_ids: set[str], label: str) -> dict[str, float]:
    records = run["predictions"]
    result = {record["row_id"]: record["y_pred"] for record in records}
    if (len(result) != len(records) or result.keys() != row_ids
            or any(not isfinite(value) for value in result.values())):
        raise core.WorkbenchError(f"{label} 折外预测与冻结样本无法一一对应", 2)
    return result


def build_paired_residuals(diagnostics: dict, *, before: str = "round-4", after: str = "round-5") -> dict:
    """Pair stored predictions by row and attribute paired SSE changes."""
    role = diagnostics.get("roles", {}).get("train_oof", {})
    observations = role.get("observations", [])
    runs = role.get("runs", {})
    if before == after or not observations or before not in runs or after not in runs:
        raise core.WorkbenchError("配对诊断需要两轮已有预测和同一套冻结折外样本", 2)
    row_ids = {point["row_id"] for point in observations}
    if len(row_ids) != len(observations):
        raise core.WorkbenchError("折外样本编号重复，无法配对诊断", 2)
    predicted_before = _predictions(runs[before], row_ids, before)
    predicted_after = _predictions(runs[after], row_ids, after)

    groups: dict[str, list[dict]] = defaultdict(list)
    temperature_buckets: dict[int | None, list[dict]] = defaultdict(list)
    for observation in observations:
        row_id, sample_id = observation["row_id"], observation["sample_id"]
        temperature, truth = observation["temperature_c"], observation["y_true"]
        if not isfinite(temperature) or not isfinite(truth):
            raise core.WorkbenchError(f"样本 {row_id} 的实测温度或黏度无效，无法配对诊断", 2)
        match = _NOMINAL_TEMPERATURE.search(sample_id)
        nominal = int(match[1]) if match else None
        first, second = predicted_before[row_id], predicted_after[row_id]
        residual_before, residual_after = truth - first, truth - second
        point = {
            "row_id": row_id,
            "sample_id": sample_id,
            "temperature_c": temperature,
            "nominal_temperature_c": nominal,
            "y_true": truth,
            "prediction_before": first,
            "prediction_after": second,
            "residual_before": residual_before,
            "residual_after": residual_after,
            "delta_sse": residual_after ** 2 - residual_before ** 2,
        }
        groups[observation["group_id"]].append(point)
        temperature_buckets[nominal].append(point)

    summary = _summarize([point for points in groups.values() for point in points])
    group_rows = [
        {"group_id": name, **_summarize(points), "points": sorted(points, key=lambda row: row["temperature_c"])}
        for name, points in groups.items()
    ]
    group_rows.sort(key=lambda row: (-row["delta_sse"], row["group_id"]))
    gross_increase = fsum(row["delta_sse"] for row in group_rows if row["delta_sse"] > 0)
    gross_decrease = fsum(-row["delta_sse"] for row in group_rows if row["delta_sse"] < 0)
    net_change = summary["delta_sse"]
    for row in group_rows:
        row["net_delta_share"] = row["delta_sse"] / net_change if net_change > 0 else None
        row["gross_increase_share"] = max(0.0, row["delta_sse"]) / gross_increase if gross_increase else 0.0

    highlighted = [row["group_id"] for row in group_rows if row["delta_sse"] > 0][:3]
    temperature_rows = []
    for key in sorted(temperature_buckets, key=lambda value: (value is None, value)):
        row = {"nominal_temperature_c": key, **_summarize(temperature_buckets[key])}
        row["net_delta_share"] = row["delta_sse"] / net_change if net_change > 0 else None
        temperature_rows.append(row)

    def sensitivity(excluded: list[str]) -> dict:
        remaining = [point for name, points in groups.items() if name not in excluded for point in points]
        return {"excluded_group_ids": excluded, **_summarize(remaining)}

    return {
        "role": "train_oof",
        "before": before,
        "after": after,
        "residual_definition": "observed_minus_predicted",
        **summary,
        "gross_group_increase_sse": gross_increase,
        "gross_group_decrease_sse": gross_decrease,
        "groups": group_rows,
        "temperatures": temperature_rows,
        "highlighted_group_ids": highlighted,
        "sensitivity_without_first": sensitivity(highlighted[:1]),
        "sensitivity": sensitivity(highlighted),
    }
