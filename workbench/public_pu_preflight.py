"""Register the three public PU acceptance tasks and publish their frozen preflight."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from dataclasses import dataclass
import json
import math
from pathlib import Path
from statistics import median
import tempfile

from . import core


TG_FEATURES = (
    "SSA_MolLogP", "CHS", "SS_fr_C_O", "SSA_fr_unbrch_alkane", "HSA_FractionCSP3",
    "SSB_MolLogP", "SSB_fr_unbrch_alkane", "SSA_TPSA", "SSB_fr_C_O",
    "HS_NumValenceElectrons", "SSA_FractionCSP3", "SSB_FractionCSP3",
    "HS_LabuteASA", "Scanrate1", "HS_FractionCSP3", "HS_NumRotatableBonds",
    "SSA_NumRotatableBonds", "HS_fr_unbrch_alkane", "unbrach_alkane", "HS_MolLogP",
)
FOAM_FEATURES = (
    "DIPOCE", "DI_NCO", "PO_HV", "PO_f", "BA_Code", "BA_Mn", "PO_Phr", "BA_Phr",
    "FS_Phr", "Cata_Phr", "C_BA_MR", "R", "CHS", "A_Mix_T", "AB_Mix_T", "Cata_Code",
)
FOAM_CATEGORICAL = frozenset({"DIPOCE", "BA_Code", "Cata_Code"})
FOAM_EXCLUSIONS = {
    "AD": "实测密度，Density_Level 的标签来源；两个任务均采用配方与工艺输入。",
    "TC": "实测热导率，Quadrant 的标签来源。",
    "CS": "实测抗压强度，Quadrant 的标签来源。",
    "Quadrant": "抗压强度与热导率派生的象限标签。",
    "Region": "由象限映射的区域标签。",
    "Density_Level": "实测密度派生的等级标签。",
    "Region_Density": "区域和密度等级组合得到的派生标签。",
    "M_loss": "质量损失字段。此验收仅采用可确认的配方和工艺输入。",
    "Yield": "成泡产率字段。此验收仅采用可确认的配方和工艺输入。",
    "Q": "派生指标，未纳入本次配方与工艺输入清单。",
    "MCS": "泡孔结构字段，按验收输入边界排除。",
    "Closed_CC": "闭孔率字段，按验收输入边界排除。",
}
ROW_COLUMN = "__source_row"
GROUP_COLUMN = "__input_group"
SEED = 42
FOLDS = 5
DEV_RATIO = 0.2
TEST_RATIO = 0.2


@dataclass(frozen=True)
class Task:
    id: str
    title: str
    task_type: str
    filename: str
    target: str
    features: tuple[str, ...]
    unit: str | None = None


TASKS = (
    Task("tg-regression", "TPU 玻璃化转变温度回归", "regression", "DMA4.csv", "Tg", TG_FEATURES, "°C"),
    Task("density-binary", "硬质 PU 泡沫密度二分类", "binary", "classification_gopujian.csv",
         "Density_Level", FOAM_FEATURES),
    Task("quadrant-multiclass", "硬质 PU 泡沫四象限多分类", "multiclass", "classification_gopujian.csv",
         "Quadrant", FOAM_FEATURES),
)


def _read_sources(source_dir: Path) -> dict:
    manifest = core.read_json(source_dir / "source-manifest.json")
    records = manifest["datasets"]
    ordered = {entry["filename"]: entry for entry in records}
    if manifest.get("schema_version") != 1 or len(ordered) != len(records):
        raise core.WorkbenchError("来源清单格式或文件登记无效", 2)
    for name in {task.filename for task in TASKS}:
        record = ordered.get(name)
        if (not record or not record.get("git_sha") or not record.get("url")
                or core.sha256_file(source_dir / name) != record.get("sha256")):
            raise core.WorkbenchError(f"{name} 与固定来源版本的登记校验值不一致", 2)
    return ordered


def _cell(value: str, *, numeric: bool) -> str:
    value = value.strip()
    if numeric and value:
        try:
            number = float(value)
        except ValueError as exc:
            raise core.WorkbenchError(f"声明为数值的字段含有非数值内容：{value!r}", 2) from exc
        if not math.isfinite(number):
            raise core.WorkbenchError("数值字段出现非有限值", 2)
        return (0.0 if number == 0 else number).hex()
    return value


def _prepare(task: Task, original: Path, derived: Path) -> tuple[list[dict], list[dict], dict]:
    regression = task.task_type == "regression"
    allowed = set(task.features)
    with original.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        columns = reader.fieldnames or []
        rows = list(reader)
    expected = allowed | {task.target} if regression else allowed | FOAM_EXCLUSIONS.keys()
    if len(columns) != len(set(columns)) or set(columns) != expected or not rows:
        raise core.WorkbenchError(f"{task.title} 的原始表头与已审核的字段清单不一致", 2)
    if any(None in row or any(value is None for value in row.values()) for row in rows):
        raise core.WorkbenchError(f"{task.title} 有行宽与表头不一致", 2)

    excluded = [{"column": column, "reason": FOAM_EXCLUSIONS[column]}
                for column in columns if column != task.target and column not in allowed]
    targets = [_cell(row[task.target], numeric=regression) for row in rows]
    categorical = FOAM_CATEGORICAL if not regression else frozenset()
    values_by_column = {
        column: [_cell(row[column], numeric=column not in categorical) for row in rows]
        for column in task.features
    }
    for column, values in values_by_column.items():
        if all(targets) and values == targets:
            raise core.WorkbenchError(f"{task.title} 的输入列 {column} 完整复制了目标列", 2)
    proxy_flags = []
    if not regression:
        labels = set(targets)
        for column, values in values_by_column.items():
            value_count = len(set(values))
            if 1 < value_count <= 2 * len(labels) and all(values):
                mapping = defaultdict(set)
                for value, target in zip(values, targets, strict=True):
                    mapping[value].add(target)
                if all(len(members) == 1 for members in mapping.values()):
                    proxy_flags.append(column)

    points_by_group = defaultdict(list)
    with derived.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=[ROW_COLUMN, GROUP_COLUMN, *columns], lineterminator="\n")
        writer.writeheader()
        for index, row in enumerate(rows):
            vector = [values_by_column[column][index] for column in task.features]
            group = core.sha256_bytes(json.dumps(vector, ensure_ascii=False, separators=(",", ":")).encode())
            row.update({ROW_COLUMN: str(index + 1), GROUP_COLUMN: group})
            points_by_group[group].append(targets[index])
            writer.writerow(row)

    repeated = [targets for targets in points_by_group.values() if len(targets) > 1]
    duplicates = {
        "group_count": len(points_by_group), "duplicate_group_count": len(repeated),
        "rows_in_duplicate_groups": sum(map(len, repeated)),
        "largest_group": max(map(len, points_by_group.values())),
        "conflicting_target_groups": sum(len(set(values)) > 1 for values in repeated),
    }
    return rows, excluded, {"duplicates": duplicates, "proxy_flags": proxy_flags}


def _foam_label_check(task: Task, rows: list[dict]) -> dict:
    """Check the source label derivation as evidence for excluding those measurements."""
    fields = ("AD",) if task.task_type == "binary" else ("CS", "TC")
    observed = [tuple(float(row[column]) for column in fields) for row in rows]
    cuts = tuple(median(values) for values in zip(*observed, strict=True))
    if task.task_type == "binary":
        reconstructed = ["High" if values[0] > cuts[0] else "Low" for values in observed]
    else:
        reconstructed = ["".join("+" if value > cut else "-" for value, cut in zip(values, cuts, strict=True))
                         for values in observed]
    exact = sum(row[task.target] == value for row, value in zip(rows, reconstructed, strict=True))
    description = "、".join(f"{field} 的中位数 {cut:g}" for field, cut in zip(fields, cuts, strict=True))
    if exact != len(rows):
        raise core.WorkbenchError(f"{task.target} 与已核验的原表标签定义不符 ({exact}/{len(rows)})", 2)
    return {"label": "原表标签定义核对", "status": "pass",
            "detail": f"按 {description} 可核对原表 {exact}/{len(rows)} 条标签；用于定义标签的列排除在输入外。"}


def _fold_report(project: core.Project, dataset: dict, protocol: dict, rows: list[dict]) -> dict:
    roles, inner = core.load_training_split(project, protocol, dataset, rows)
    group_column = protocol["group_column"]
    group_locations = {}
    for index, row in enumerate(rows):
        row_id = f"row-{index:05d}"
        group = row[group_column]
        location = (roles[row_id], inner.get(row_id))
        if group_locations.setdefault(group, location) != location:
            raise core.WorkbenchError("相同输入组跨越冻结角色或内折", 2)
    labels = dataset.get("target_labels", [])

    def section(indices: list[int], *, show_target_range: bool = False) -> dict:
        counts = Counter(rows[index][dataset["target"]] for index in indices) if labels else {}
        result = {
            "rows": len(indices), "groups": len({rows[index][group_column] for index in indices}),
            "class_counts": {label: counts.get(label, 0) for label in labels},
        }
        if show_target_range and not labels and indices:
            observed = [float(rows[index][dataset["target"]]) for index in indices]
            result["target_range"] = [min(observed), max(observed)]
        return result

    by_role = defaultdict(list)
    by_fold = defaultdict(list)
    for index in range(len(rows)):
        row_id = f"row-{index:05d}"
        by_role[roles[row_id]].append(index)
        if row_id in inner:
            by_fold[inner[row_id]].append(index)
    roles_report = [{"role": role, **section(by_role[role], show_target_range=role == "train")}
                    for role in ("train", "dev", "test")]
    inner_folds = []
    train = set(by_role["train"])
    for fold in range(1, protocol["folds"] + 1):
        validation = by_fold[fold]
        fit = section(sorted(train - set(validation)), show_target_range=True)
        held_out = section(validation, show_target_range=True)
        inner_folds.append({"fold": fold, "fit": fit, "validation": held_out})
    return {
        "protocol_id": protocol["protocol_id"], "assignments_sha256": protocol["assignments_sha256"],
        "strategy": protocol["strategy"], "seed": protocol["seed"], "folds": protocol["folds"],
        "roles": roles_report, "inner_folds": inner_folds, "crossing_groups": 0, "status": protocol["status"],
    }


def _build_task(task: Task, source_dir: Path, source: dict, stage_dir: Path) -> dict:
    input_csv = stage_dir / "prepared" / f"{task.id}.csv"
    rows, excluded, findings = _prepare(task, source_dir / task.filename, input_csv)
    project = core.create_project(stage_dir / "projects", task.title)
    roles = {column: core.ROLE_FEATURE for column in task.features}
    roles.update({item["column"]: core.ROLE_IGNORE for item in excluded})
    roles.update({task.target: core.ROLE_TARGET, ROW_COLUMN: core.ROLE_ID, GROUP_COLUMN: core.ROLE_GROUP})
    categorical = tuple(sorted(FOAM_CATEGORICAL)) if task.task_type != "regression" else ()
    dataset = core.register_dataset(project, input_csv, roles, task_type=task.task_type, categorical=categorical)
    if task.unit is not None:
        dataset["target_unit"] = task.unit
        core.write_json(project.path("data", "datasets", f"{dataset['dataset_id']}.json"), dataset)
    strategy = "group" if task.task_type == "regression" else "stratified_group"
    protocol = core.freeze_split(project, dataset, strategy=strategy, seed=SEED, folds=FOLDS,
                                 dev_ratio=DEV_RATIO, test_ratio=TEST_RATIO)
    freeze = _fold_report(project, dataset, protocol, rows)
    labels = dataset.get("target_labels", [])
    checks = [
        {"label": "目标列隔离", "status": "pass",
         "detail": f"{task.target} 已登记为目标，输入列中未发现逐行等同目标的列。"},
        {"label": "输入列来源", "status": "pass" if labels else "warning",
         "detail": ("只接受配方和工艺输入。实测性能、派生标签及不明确的后测字段已排除。"
                    if labels else
                    "沿用作者已筛选的 20 个描述符。后续新设的特征筛选须在训练折内拟合。")},
    ]
    if labels:
        checks.append(_foam_label_check(task, rows))
    if findings["proxy_flags"]:
        checks.append({"label": "低基数代理列扫描", "status": "warning",
                       "detail": "本表中能由低基数输入唯一推回类别的候选列：" + "、".join(findings["proxy_flags"])})
    elif labels:
        checks.append({"label": "低基数代理列扫描", "status": "pass",
                       "detail": "未检出低基数输入在本表中逐值唯一映射到全部标签。"})
    if labels:
        all_splits = [*freeze["roles"], *(item[key] for item in freeze["inner_folds"] for key in ("fit", "validation"))]
        if any(any(count < 1 for count in item["class_counts"].values()) for item in all_splits):
            raise core.WorkbenchError(f"{task.title} 的冻结方案存在缺类", 2)
    result = {
        "id": task.id, "title": task.title, "task_type": task.task_type, "target": task.target,
        "target_unit": task.unit, "rows": len(rows), "features": list(task.features),
        "feature_count": len(task.features), "labels": labels, "source": source,
        "input_scope": ("发表数据表中已筛选的数值输入" if not labels else "可确认的配方和工艺字段"),
        "leakage": {"excluded": excluded, "checks": checks}, "duplicates": findings["duplicates"], "freeze": freeze,
        "data_quality": dataset["quality"],
        "feature_types": {column: dataset["columns"][column] for column in task.features},
        "artifacts": {
            "project": project.root.relative_to(stage_dir).as_posix(),
            "dataset_id": dataset["dataset_id"], "dataset_sha256": dataset["sha256"],
            "protocol": project.path("protocols", f"{protocol['protocol_id']}.json").relative_to(stage_dir).as_posix(),
            "assignments": project.path("data", "splits", protocol["protocol_id"], "split_assignments.csv")
            .relative_to(stage_dir).as_posix(),
        },
    }
    core.write_json(project.path("data", "public-task-definition.json"), result)
    return result


def build_preflight(source_dir: Path, output_dir: Path) -> Path:
    source_dir, output_dir = source_dir.resolve(), output_dir.resolve()
    sources = _read_sources(source_dir)
    if output_dir.exists():
        raise core.WorkbenchError("验收目录已存在。使用新的输出目录可保留原冻结划分", 2)
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="pu-stage1-", dir=output_dir.parent) as temp:
        stage = Path(temp) / "stage"
        (stage / "prepared").mkdir(parents=True)
        tasks = [_build_task(task, source_dir, sources[task.filename], stage) for task in TASKS]
        core.write_json(stage / "preflight.json", {
            "schema_version": 1, "stage": 1, "status": "awaiting_review", "training_runs": 0, "tasks": tasks,
            "notes": [
                "相同输入的分组按各任务实际选用的输入列计算。两张公开表的分组代表重复输入，不等同于实验批次。",
                "报告只显示人员验收所需的角色及各折汇总。原始逐行数据和划分文件保存在本地项目。",
            ],
        })
        stage.rename(output_dir)
    return output_dir / "preflight.json"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    try:
        print(build_preflight(args.source_dir, args.output_dir))
    except (core.WorkbenchError, OSError) as exc:
        parser.exit(2, f"{exc}\n")


if __name__ == "__main__":
    main()
