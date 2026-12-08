"""Generate and freeze a fictional polyurethane tensile-strength regression task."""

from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from pathlib import Path
import random
import tempfile

from . import core
from .public_pu_preflight import _fold_report


TASK_ID = "synthetic-pu-tensile"
TITLE = "模拟 PU 拉伸强度回归"
FILENAME = "synthetic_pu_tensile.csv"
GENERATION_SEED = 20261208
SPLIT_SEED = 42
FORMULATIONS = 60
REPLICATES = 3
FOLDS = 5
TARGET = "tensile_strength_mpa"
POST_TEST_COPY = "post_test_strength_copy_mpa"
SAMPLE_ID = "measurement_id"
GROUP = "formulation_id"
CURE_MODE = "post_cure_mode"
FEATURES = (
    "polyol_mn_g_mol",
    "hard_segment_pct",
    "nco_oh_ratio",
    "cure_temp_c",
    "cure_time_h",
    CURE_MODE,
)
COLUMNS = (SAMPLE_ID, GROUP, *FEATURES, TARGET, POST_TEST_COPY)


def _generate_rows() -> list[dict[str, str]]:
    """Invent formulation settings and three noisy strength readings per formulation."""
    rng = random.Random(GENERATION_SEED)
    rows = []
    for index in range(1, FORMULATIONS + 1):
        polyol_mn = rng.randrange(900, 2701, 50)
        hard_segment = rng.randrange(22, 49)
        ratio = rng.randrange(94, 113) / 100
        temperature = rng.randrange(65, 116)
        hours = rng.randrange(3, 17)
        cure_mode = rng.choice(("ambient", "oven"))
        # A teaching curve combines linear effects, a ratio optimum and a curing interaction.
        strength = (
            7.0 + 0.37 * (hard_segment - 22) - 0.0021 * (polyol_mn - 900)
            - 410 * (ratio - 1.04) ** 2 + 0.055 * (temperature - 65)
            + 0.1 * (hours - 3) + 0.012 * (hours - 3) * (temperature - 90)
            + (1.4 if cure_mode == "oven" else 0.0) + rng.gauss(0.0, 0.45)
        )
        formulation = f"PU-{index:03d}"
        inputs = dict(zip(FEATURES, (
            str(polyol_mn), str(hard_segment), f"{ratio:.2f}",
            "" if index % 8 == 0 else str(temperature), str(hours), cure_mode,
        ), strict=True))
        for replicate in range(1, REPLICATES + 1):
            measured = f"{max(1.0, strength + rng.gauss(0.0, 0.65)):.2f}"
            rows.append({
                SAMPLE_ID: f"{formulation}-{replicate}",
                GROUP: formulation,
                **inputs,
                TARGET: measured,
                POST_TEST_COPY: measured,
            })
    return rows


def _audit_inputs(rows: list[dict[str, str]]) -> tuple[dict, int]:
    groups = defaultdict(list)
    for row in rows:
        groups[tuple(row[column] for column in FEATURES)].append(row)
    if any(len({row[GROUP] for row in group}) != 1 for group in groups.values()):
        raise core.WorkbenchError("完全相同的输入出现在多个配方，当前分组无法防止重复样本泄漏。", 2)
    if any(all(row[column] == row[TARGET] for row in rows) for column in FEATURES):
        raise core.WorkbenchError("入模列完整复制了目标列。", 2)
    repeated = [group for group in groups.values() if len(group) > 1]
    duplicates = {
        "group_count": len(groups),
        "duplicate_group_count": len(repeated),
        "rows_in_duplicate_groups": sum(map(len, repeated)),
        "largest_group": max(map(len, groups.values())),
        "conflicting_target_groups": sum(len({row[TARGET] for row in group}) > 1 for group in repeated),
        "note": "每个配方有 3 次模拟测量。重复输入的目标值可以受人为测量噪声影响。",
    }
    copied = sum(row[POST_TEST_COPY] == row[TARGET] for row in rows)
    if copied != len(rows):
        raise core.WorkbenchError("用于演示泄漏的列应逐行复制目标值。", 2)
    return duplicates, copied


def _build_task(stage: Path) -> dict:
    rows = _generate_rows()
    duplicates, copied = _audit_inputs(rows)
    source_path = stage / "sources" / FILENAME
    source_path.parent.mkdir()
    with source_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

    project = core.create_project(stage / "projects", TITLE)
    roles = dict.fromkeys(FEATURES, core.ROLE_FEATURE)
    roles.update({SAMPLE_ID: core.ROLE_ID, GROUP: core.ROLE_GROUP, TARGET: core.ROLE_TARGET,
                  POST_TEST_COPY: core.ROLE_IGNORE})
    dataset = core.register_dataset(project, source_path, roles, task_type="regression", categorical=(CURE_MODE,))
    dataset["target_unit"] = "MPa"
    core.write_json(project.path("data", "datasets", f"{dataset['dataset_id']}.json"), dataset)
    protocol = core.freeze_split(project, dataset, strategy="group", seed=SPLIT_SEED, folds=FOLDS,
                                 dev_ratio=0.2, test_ratio=0.2)
    freeze = _fold_report(project, dataset, protocol, rows)
    freeze["group_column"] = GROUP
    freeze["note"] = "按配方分组。一次性冻结训练、开发验证和封存测试，并在训练组内划分 5 折。"

    source = {
        "filename": FILENAME,
        "path": source_path.relative_to(stage).as_posix(),
        "sha256": core.sha256_file(source_path),
        "seed": GENERATION_SEED,
        "generator": "workbench.synthetic_pu",
    }
    report = {
        "id": TASK_ID, "title": TITLE, "task_type": "regression", "target": TARGET, "target_unit": "MPa",
        "rows": len(rows), "features": list(FEATURES), "feature_count": len(FEATURES), "labels": [],
        "project_id": project.project_id, "source": source,
        "input_scope": "按模拟配方和工艺生成的特征。测量编号、配方编号和后测强度副本均排除在模型输入外。",
        "leakage": {
            "excluded": [
                {"column": SAMPLE_ID, "reason": "测量标识，仅用于区分样本。"},
                {"column": GROUP, "reason": "配方标识，仅用于分组切分。"},
                {"column": POST_TEST_COPY, "reason": "后测字段，完整复制目标。"},
            ],
            "checks": [
                {"label": "目标列隔离", "status": "pass", "detail": "入模特征中未发现逐行等于目标的列。"},
                {"label": "后测字段排除", "status": "pass",
                 "detail": f"模拟后测字段与目标逐行相同（{copied}/{len(rows)}），已标记为忽略。"},
                {"label": "重复输入分组", "status": "pass",
                 "detail": f"完全相同的入模特征均归属同一配方，共 {duplicates['group_count']} 组。"},
            ],
        },
        "duplicates": duplicates,
        "data_quality": dataset["quality"],
        "feature_types": {column: dataset["columns"][column] for column in FEATURES},
        "freeze": freeze,
        "artifacts": {
            "project": project.root.relative_to(stage).as_posix(),
            "dataset_id": dataset["dataset_id"],
            "dataset_sha256": dataset["sha256"],
            "protocol": project.path("protocols", f"{protocol['protocol_id']}.json").relative_to(stage).as_posix(),
            "assignments": project.path("data", "splits", protocol["protocol_id"], "split_assignments.csv")
            .relative_to(stage).as_posix(),
        },
    }
    core.write_json(project.path("data", "synthetic-task-definition.json"), report)
    return report


def build_preflight(output_dir: Path) -> Path:
    """Create an independent synthetic project and a Stage 1 report in a new directory."""
    selected = output_dir.expanduser()
    if selected.exists() or selected.is_symlink():
        raise core.WorkbenchError("验收目录已存在，请选择新目录。", 2)
    output_dir = selected.resolve()
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="pu-synthetic-", dir=output_dir.parent) as temporary:
        stage = Path(temporary) / "stage"
        stage.mkdir()
        task = _build_task(stage)
        core.write_json(stage / "preflight.json", {
            "schema_version": 1, "stage": 1, "status": "awaiting_review", "training_runs": 0,
            "data_kind": "synthetic", "tasks": [task],
            "notes": [
                "全部数据由固定种子和人为设定的关系生成，仅用于演练建模流程。",
                "每个配方保留 3 次测量，温度缺失按配方设置。分组切分将同一配方的重复测量留在同一侧。",
                "训练和开发验证读取各自划分，封存测试样本留待最终评价。",
            ],
        })
        stage.rename(output_dir)
    return output_dir / "preflight.json"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    try:
        print(build_preflight(args.output_dir))
    except (core.WorkbenchError, OSError) as exc:
        parser.exit(2, f"{exc}\n")


if __name__ == "__main__":
    main()
