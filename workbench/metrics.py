# -*- coding: utf-8 -*-
"""指标注册表与评分函数（v0.2）。

规格要求（§5.3）：指标至少声明 name、direction、unit、evaluation_role、aggregation 与 metric_version；
RMSE/MAE 为 minimize、R² 为 maximize；同时保存折级结果与逐样本折外预测；
R² 不可定义时记录 null 与原因，不得静默填 0。

本模块只依赖标准库。回归使用数值，分类使用原始标签字符串。
"""
from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, asdict

METRIC_VERSION = 1
MINIMIZE = "minimize"
MAXIMIZE = "maximize"
REGRESSION_METRICS = ("rmse", "mae", "r2")
CLASSIFICATION_METRICS = ("balanced_accuracy", "accuracy", "macro_f1")


@dataclass(frozen=True)
class MetricSpec:
    name: str
    direction: str
    unit: str | None
    evaluation_role: str
    aggregation: str
    metric_version: int = METRIC_VERSION

    def as_dict(self) -> dict:
        return asdict(self)


class MetricError(ValueError):
    """指标输入不合法（长度不一致、空输入、非有限值等）。"""


def _check(y_true: list[float], y_pred: list[float]) -> tuple[list[float], list[float]]:
    if len(y_true) != len(y_pred):
        raise MetricError(f"真实值与预测值长度不一致：{len(y_true)} vs {len(y_pred)}")
    if not y_true:
        raise MetricError("评估集为空")
    true_values, pred_values = [], []
    for index, (a, b) in enumerate(zip(y_true, y_pred)):
        if a is None or b is None:
            raise MetricError(f"第 {index} 行存在空值：评估必须使用成对的真实值与预测值")
        fa, fb = float(a), float(b)
        if not math.isfinite(fa) or not math.isfinite(fb):
            raise MetricError(f"第 {index} 行存在非有限数值：{a!r} / {b!r}")
        true_values.append(fa)
        pred_values.append(fb)
    return true_values, pred_values


def rmse(y_true: list[float], y_pred: list[float]) -> float:
    true_values, pred_values = _check(y_true, y_pred)
    total = sum((a - b) ** 2 for a, b in zip(true_values, pred_values))
    return math.sqrt(total / len(true_values))


def mae(y_true: list[float], y_pred: list[float]) -> float:
    true_values, pred_values = _check(y_true, y_pred)
    return sum(abs(a - b) for a, b in zip(true_values, pred_values)) / len(true_values)


def r2(y_true: list[float], y_pred: list[float]) -> float | None:
    """决定系数；目标方差为 0 时不可定义，返回 None。"""
    true_values, pred_values = _check(y_true, y_pred)
    mean = sum(true_values) / len(true_values)
    total = sum((a - mean) ** 2 for a in true_values)
    if total == 0:
        return None
    residual = sum((a - b) ** 2 for a, b in zip(true_values, pred_values))
    return 1.0 - residual / total


def _label_counts(y_true: list[str], y_pred: list[str]) -> tuple[Counter, Counter, Counter]:
    if not y_true or len(y_true) != len(y_pred):
        raise MetricError("分类评估需要非空且逐行对应的真实与预测标签")
    if any(not isinstance(value, str) or not value.strip() for value in (*y_true, *y_pred)):
        raise MetricError("分类评估需要非空字符串标签")
    return Counter(y_true), Counter(y_pred), Counter(a for a, b in zip(y_true, y_pred) if a == b)


def accuracy(y_true: list[str], y_pred: list[str]) -> float:
    observed, _, correct = _label_counts(y_true, y_pred)
    return sum(correct.values()) / sum(observed.values())


def balanced_accuracy(y_true: list[str], y_pred: list[str]) -> float:
    observed, _, correct = _label_counts(y_true, y_pred)
    return sum(correct[label] / count for label, count in observed.items()) / len(observed)


def macro_f1(y_true: list[str], y_pred: list[str]) -> float:
    observed, predicted, correct = _label_counts(y_true, y_pred)
    support = observed + predicted
    return sum(2 * correct[label] / count for label, count in support.items()) / len(support)


FUNCTIONS = {"rmse": rmse, "mae": mae, "r2": r2, "accuracy": accuracy,
             "balanced_accuracy": balanced_accuracy, "macro_f1": macro_f1}


def _r2_undefined_reason(y_true: list[float]) -> str:
    if len(set(y_true)) == 1:
        return "评估集目标为常量，总平方和为 0，R² 不可定义"
    return "R² 不可定义"


REGISTRY: dict[str, MetricSpec] = {
    "rmse": MetricSpec("rmse", MINIMIZE, None, "primary", "fold_mean"),
    "mae": MetricSpec("mae", MINIMIZE, None, "secondary", "fold_mean"),
    "r2": MetricSpec("r2", MAXIMIZE, None, "secondary", "fold_mean"),
    "balanced_accuracy": MetricSpec("balanced_accuracy", MAXIMIZE, None, "primary", "fold_mean"),
    "accuracy": MetricSpec("accuracy", MAXIMIZE, None, "secondary", "fold_mean"),
    "macro_f1": MetricSpec("macro_f1", MAXIMIZE, None, "secondary", "fold_mean"),
}


def spec(name: str, unit: str | None = None) -> MetricSpec:
    """取指标声明；可为目标列补充单位。"""
    if name not in REGISTRY:
        raise MetricError("未注册的指标：" + name)
    base = REGISTRY[name]
    return base if unit is None else MetricSpec(base.name, base.direction, unit, base.evaluation_role, base.aggregation)


def registry_snapshot(unit: str | None = None) -> list[dict]:
    return [spec(name, unit).as_dict() for name in REGRESSION_METRICS]


def score(name: str, y_true: list[float] | list[str], y_pred: list[float] | list[str]) -> dict:
    """单次评分；返回 {name, direction, value, reason, metric_version}。

    value 为 None 时 reason 必须非空（例如常量目标下的 R²）。
    """
    definition = spec(name)
    value = FUNCTIONS[name](y_true, y_pred)
    reason = None
    if value is None:
        reason = _r2_undefined_reason([float(v) for v in y_true])
    return {"name": name, "direction": definition.direction, "value": value,
            "reason": reason, "metric_version": definition.metric_version}


def is_better(name: str, candidate: float | None, reference: float | None) -> bool:
    """按 direction 比较两个指标值；任一方为 None（不可定义）时一律返回 False。"""
    if candidate is None or reference is None:
        return False
    definition = spec(name)
    return candidate < reference if definition.direction == MINIMIZE else candidate > reference


def sort_key(name: str):
    """给榜单排序用的 key 函数：distance = 越大越好，空值排最后。"""
    definition = spec(name)
    sign = 1.0 if definition.direction == MINIMIZE else -1.0

    def key(row: dict) -> tuple[int, float]:
        value = row.get(name)
        if value is None:
            return (1, 0.0)
        return (0, sign * float(value))

    return key


def fold_mean(values: list[float]) -> float | None:
    """各折均值；全部为 None 时返回 None（不填 0）。"""
    usable = [float(v) for v in values if v is not None]
    if not usable:
        return None
    return sum(usable) / len(usable)


def summarize(name: str, fold_values: list[float | None], pooled_y_true: list[float] | list[str] | None = None,
              pooled_y_pred: list[float] | list[str] | None = None) -> dict:
    """同时给出「各折均值」与「合并 OOF 预测上的总体指标」，两者语义不同不得混用。"""
    definition = spec(name)
    result = {
        "name": name,
        "direction": definition.direction,
        "metric_version": definition.metric_version,
        "aggregation": definition.aggregation,
        "fold_mean": fold_mean(fold_values),
        "fold_values": list(fold_values),
        "pooled_oof": None,
        "pooled_oof_reason": None,
        "fold_count": len(fold_values),
        "fold_defined_count": len([v for v in fold_values if v is not None]),
    }
    if pooled_y_true is not None and pooled_y_pred is not None and pooled_y_true:
        scored = score(name, pooled_y_true, pooled_y_pred)
        result["pooled_oof"] = scored["value"]
        result["pooled_oof_reason"] = scored["reason"]
    else:
        result["pooled_oof_reason"] = "缺少合并 OOF 预测，未计算总体指标"
    return result
