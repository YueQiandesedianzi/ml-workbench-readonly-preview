# -*- coding: utf-8 -*-
"""v0.2 指标注册表的回归测试：方向、聚合语义、不可定义值、榜单排序。"""
from __future__ import annotations

import importlib.util
import math
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


M = load_module("workbench_metrics", ROOT / "workbench" / "metrics.py")


class RegistryTests(unittest.TestCase):
    def test_declares_direction_and_version(self) -> None:
        snapshot = {item["name"]: item for item in M.registry_snapshot(unit="MPa")}
        self.assertEqual(set(snapshot), {"rmse", "mae", "r2"})
        self.assertEqual(snapshot["rmse"]["direction"], M.MINIMIZE)
        self.assertEqual(snapshot["mae"]["direction"], M.MINIMIZE)
        self.assertEqual(snapshot["r2"]["direction"], M.MAXIMIZE)
        self.assertEqual(snapshot["rmse"]["metric_version"], M.METRIC_VERSION)
        self.assertEqual(snapshot["rmse"]["unit"], "MPa")
        self.assertEqual(snapshot["rmse"]["evaluation_role"], "primary")

    def test_unknown_metric_rejected(self) -> None:
        self.assertRaises(M.MetricError, M.spec, "auc")

    def test_direction_drives_comparison(self) -> None:
        # RMSE 越小越好
        self.assertTrue(M.is_better("rmse", 0.8, 1.2))
        self.assertFalse(M.is_better("rmse", 1.3, 1.2))
        # R² 越大越好
        self.assertTrue(M.is_better("r2", 0.91, 0.85))
        self.assertFalse(M.is_better("r2", 0.80, 0.85))

    def test_none_is_never_better(self) -> None:
        self.assertFalse(M.is_better("r2", None, 0.5))
        self.assertFalse(M.is_better("r2", 0.9, None))

    def test_leaderboard_sort_respects_direction(self) -> None:
        rows = [{"run_id": "a", "rmse": 1.1}, {"run_id": "b", "rmse": 0.7},
                {"run_id": "c", "rmse": None}, {"run_id": "d", "rmse": 0.9}]
        ordered = [row["run_id"] for row in sorted(rows, key=M.sort_key("rmse"))]
        self.assertEqual(ordered, ["b", "d", "a", "c"])
        r2_rows = [{"run_id": "a", "r2": 0.5}, {"run_id": "b", "r2": 0.9}, {"run_id": "c", "r2": None}]
        self.assertEqual([row["run_id"] for row in sorted(r2_rows, key=M.sort_key("r2"))], ["b", "a", "c"])


class ScoringTests(unittest.TestCase):
    def test_values_match_hand_computation(self) -> None:
        y_true = [1.0, 2.0, 3.0, 4.0]
        y_pred = [1.5, 2.5, 2.5, 4.5]
        self.assertAlmostEqual(M.rmse(y_true, y_pred), math.sqrt((0.25 + 0.25 + 0.25 + 0.25) / 4))
        self.assertAlmostEqual(M.mae(y_true, y_pred), 0.5)
        self.assertAlmostEqual(M.r2(y_true, y_pred), 1 - 1.0 / 5.0)

    def test_r2_undefined_is_null_with_reason(self) -> None:
        result = M.score("r2", [3.0, 3.0, 3.0], [3.0, 2.0, 4.0])
        self.assertIsNone(result["value"])
        self.assertIn("常量", result["reason"])
        self.assertEqual(result["direction"], M.MAXIMIZE)

    def test_mismatched_or_empty_input_rejected(self) -> None:
        self.assertRaises(M.MetricError, M.rmse, [1.0, 2.0], [1.0])
        self.assertRaises(M.MetricError, M.rmse, [], [])
        self.assertRaises(M.MetricError, M.rmse, [1.0, None], [1.0, 2.0])
        self.assertRaises(M.MetricError, M.rmse, [1.0, float("nan")], [1.0, 2.0])

    def test_summary_keeps_fold_mean_and_pooled_oof_separate(self) -> None:
        summary = M.summarize("rmse", [0.9, 1.1, None], [1.0, 2.0, 3.0, 4.0], [1.5, 2.5, 2.5, 4.5])
        self.assertAlmostEqual(summary["fold_mean"], 1.0)
        self.assertEqual(summary["fold_count"], 3)
        self.assertEqual(summary["fold_defined_count"], 2)
        self.assertAlmostEqual(summary["pooled_oof"], 0.5)
        self.assertEqual(summary["metric_version"], M.METRIC_VERSION)
        # 两者语义不同：折均值 1.0 ≠ 合并 OOF 的 0.5，必须都保留
        self.assertNotEqual(summary["fold_mean"], summary["pooled_oof"])

    def test_summary_without_pooled_predictions(self) -> None:
        summary = M.summarize("r2", [0.5, None])
        self.assertIsNone(summary["pooled_oof"])
        self.assertIn("缺少", summary["pooled_oof_reason"])


if __name__ == "__main__":
    unittest.main()
