"""运行作者数据案例，发布轮次对比和可独立回放的复现包。"""
from __future__ import annotations

import argparse
import csv
import importlib.metadata
import io
import json
import math
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

from . import core, metrics, runner


PROJECT_NAME = "PU 预聚体黏度预测"
ALGORITHM = "workbench/algorithms/random_forest.py"
ARCHIVE = "pu-viscosity-repro.zip"
METRICS = ("rmse", "mae", "r2")
DEPENDENCIES = (
    "numpy", "pandas", "scipy", "scikit-learn", "joblib", "threadpoolctl",
    "openpyxl", "et-xmlfile", "python-dateutil", "pytz", "tzdata", "six",
)
ROUNDS = (
    {"round_id": "round-1", "parent_round_id": None, "label": "第 1 轮 · Ridge 基线",
     "family": "ridge", "params": {"alpha": 1.0}, "changes": {"算法": "建立岭回归基线"}},
    {"round_id": "round-2", "parent_round_id": "round-1", "label": "第 2 轮 · 随机森林",
     "family": "custom", "params": {"n_estimators": 200, "min_samples_leaf": 2, "max_features": 1.0},
     "changes": {"算法": "岭回归 → 随机森林", "树数": 200, "叶节点最少样本": 2}},
)


def _git(*args: str) -> bytes:
    root = Path(__file__).resolve().parents[1]
    return subprocess.check_output(("git", "-C", str(root), *args))


def _role_scores(rows: list[dict]) -> dict:
    observed = [row["y_true"] for row in rows]
    predicted = [row["y_pred"] for row in rows]
    return {name: metrics.score(name, observed, predicted)["value"] for name in METRICS}


def _prediction_digest(rows: list[dict]) -> str:
    # Use stable ordering and strip sub-precision numerical noise before hashing predictions.
    lines = [f"{row['row_id']},{row['y_true']:.8f},{row['y_pred']:.8f}"
             for row in sorted(rows, key=lambda row: row["row_id"])]
    return core.sha256_bytes("\n".join(lines).encode("utf-8"))


def _run_round(project: core.Project, contract: dict, protocol: dict, config: dict,
               git_sha: str, *, bundle: Path | None = None) -> tuple[dict, dict]:
    custom = config["family"] == "custom"
    summary = runner.run_baseline(
        project, contract["contract_id"], protocol["protocol_id"], family=config["family"],
        params=config["params"], seed=protocol["seed"], round_id=config["round_id"],
        parent_round_id=config["parent_round_id"], changes=config["changes"],
        algorithm_path=ALGORITHM if custom and bundle is None else None,
        algorithm_bundle=bundle if custom else None,
    )
    run_id = summary["run_id"]
    verification = runner.verify_run(project, run_id, algorithm_bundle=bundle if custom else None)
    if not verification["ok"] or verification["model_sha256"] != verification["expected_model_sha256"]:
        raise core.WorkbenchError(f"轮次 {config['round_id']} 的留出集核验失败", 2)

    by_role = {"train": [], "dev": []}
    with project.path("runs", run_id, "predictions.csv").open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            by_role[row["role"]].append({"row_id": row["row_id"], "y_true": float(row["y_true"]),
                                        "y_pred": float(row["y_pred"])})
    if any(len(rows) != protocol["roles"][role] or len({row["row_id"] for row in rows}) != len(rows)
           for role, rows in by_role.items()):
        raise core.WorkbenchError(f"轮次 {config['round_id']} 的预测样本不完整", 2)
    source = summary.get("algorithm")
    if custom and (not source or source["git_sha"] != git_sha):
        raise core.WorkbenchError("算法来源与案例 Git 提交不一致", 2)
    scores = {role: _role_scores(rows) for role, rows in by_role.items()}
    run = {
        **config, "id": run_id, "git_commit": git_sha,
        "algorithm": {"path": source["module_path"], "sha256": source["source_sha256"]} if source else None,
        "metrics": scores["train"], "dev_metrics": scores["dev"], "predictions": by_role["train"],
    }
    evidence = {
        "config": config, "run_id": run_id, "algorithm": run["algorithm"], "metrics": scores,
        "prediction_sha256": {role: _prediction_digest(rows) for role, rows in by_role.items()},
        "verified_holdout_rows": verification["rows"],
    }
    return run, evidence


def _verify_data(path: Path, provenance: dict) -> None:
    if core.sha256_file(path) != provenance["dataset"]["sha256"]:
        raise core.WorkbenchError("CSV 与论文数据制备记录中的 SHA-256 不一致", 2)


def run_case(csv_path: Path, provenance_path: Path, projects_root: Path) -> Path:
    git_sha = _git("rev-parse", "HEAD").decode().strip()
    source_paths = ["workbench", "scripts/prepare_pu_viscosity.py"]
    changed = _git("status", "--porcelain", "--untracked-files=all", "--", *source_paths)
    if changed:
        raise core.WorkbenchError("请先提交案例执行代码，轮次须引用可以回放的 Git 提交", 2)
    provenance = core.read_json(provenance_path)
    _verify_data(csv_path, provenance)
    source_dataset = provenance["dataset"]
    project = core.create_project(projects_root, PROJECT_NAME)
    roles = {column: core.ROLE_FEATURE for column in source_dataset["feature_columns"]}
    roles.update({source_dataset["id_column"]: core.ROLE_ID, source_dataset["target"]: core.ROLE_TARGET,
                  source_dataset["group_column"]: core.ROLE_GROUP})
    dataset = core.register_dataset(project, csv_path, roles)
    if dataset["row_count"] != source_dataset["rows"] or set(dataset["columns"]) != roles.keys():
        raise core.WorkbenchError("登记的样本数或字段与论文数据制备记录不一致", 2)
    core.write_json(project.path("data", "source-provenance.json"), provenance)
    protocol = core.freeze_split(project, dataset, strategy="group", seed=42, folds=5)
    contract = core.propose_contract(project, {
        "dataset_id": dataset["dataset_id"], "target": dataset["target"], "primary_metric": "rmse",
        "direction": "minimize", "metric_version": metrics.spec("rmse").metric_version,
        "budget": {"max_runs": len(ROUNDS), "wall_clock_minutes": 10, "max_parallel": 1},
        "executor": "local-sklearn", "protocol_id": protocol["protocol_id"],
        "module_policy": "git-tracked-module-api-v1", "stop_criteria": {"target_value": None},
    })
    contract = core.approve_contract(
        project, contract["contract_id"], approver="Codex",
        note="按用户指令执行首个真实案例。项目内比较使用同一冻结分组协议，最终测试集保留。",
    )
    completed = [_run_round(project, contract, protocol, config, git_sha) for config in ROUNDS]
    runs = [run for run, _ in completed]
    if [row["row_id"] for row in runs[0]["predictions"]] != [row["row_id"] for row in runs[1]["predictions"]]:
        raise core.WorkbenchError("轮次的折外预测顺序或样本不一致", 2)
    archive = _export(project, git_sha, provenance, dataset, protocol, contract,
                      [evidence for _, evidence in completed])
    comparison = {
        "schema_version": 1, "project": {"id": project.manifest["project_id"], "name": PROJECT_NAME},
        "paper": provenance["paper"], "dataset": source_dataset,
        "protocol": {"id": protocol["protocol_id"], "strategy": protocol["strategy"], "folds": protocol["folds"],
                     "roles": protocol["roles"], "seed": protocol["seed"]},
        "runs": runs, "comparison_role": "train_oof",
        "reproduction": {"filename": archive.name, "sha256": core.sha256_file(archive)},
    }
    core.write_json(project.path("deliverables", "comparison.json"), comparison)
    return project.root


def _case_paths(dataset: dict, protocol: dict, contract: dict) -> tuple[str, ...]:
    dataset_id, protocol_id, contract_id = dataset["dataset_id"], protocol["protocol_id"], contract["contract_id"]
    return (
        "project.json", f"data/datasets/{dataset_id}.json", f"protocols/{protocol_id}.json",
        f"data/splits/{protocol_id}/split_assignments.csv", f"contracts/{contract_id}.json",
    )


def _export(project: core.Project, git_sha: str, provenance: dict, dataset: dict,
            protocol: dict, contract: dict, rounds: list[dict]) -> Path:
    source_archive = _git("archive", "--format=zip", "--prefix=source/", git_sha, "LICENSE",
                          "workbench", "scripts/prepare_pu_viscosity.py")
    archive = project.path("deliverables", ARCHIVE)
    with tempfile.TemporaryDirectory(dir=archive.parent) as stage:
        temporary = Path(stage) / ARCHIVE
        with ZipFile(temporary, "w", compression=ZIP_DEFLATED) as target, ZipFile(io.BytesIO(source_archive)) as source:
            inventory = {}

            def add(path: str, payload: bytes) -> None:
                target.writestr(path, payload)
                inventory[path] = core.sha256_bytes(payload)

            def add_json(path: str, record: dict) -> None:
                add(path, (json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8"))

            for member in source.infolist():
                if not member.is_dir():
                    add(member.filename, source.read(member))
            for relative in _case_paths(dataset, protocol, contract):
                add(f"case/project/{relative}", project.path(relative).read_bytes())
            add_json("case/data-provenance.json", provenance)
            add_json("case/rounds.json", {"rounds": rounds})
            add_json("source/algorithm-bundle.json", {
                "git_sha": git_sha, "module_path": ALGORITHM,
                "source_sha256": inventory[f"source/{ALGORITHM}"],
            })
            lock = [f"{name}=={importlib.metadata.version(name)}" for name in DEPENDENCIES]
            add("requirements-lock.txt", ("\n".join(lock) + "\n").encode("utf-8"))
            add("README.md", _readme(git_sha, provenance).encode("utf-8"))
            add_json("manifest.json", {
                "schema_version": 1, "git_sha": git_sha, "python": platform.python_version(),
                "dataset_id": dataset["dataset_id"], "protocol_id": protocol["protocol_id"],
                "contract_id": contract["contract_id"], "files": inventory.copy(),
            })
        temporary.replace(archive)
    return archive


def _readme(git_sha: str, provenance: dict) -> str:
    return f"""# PU 预聚体黏度案例复现包

论文 DOI [{provenance['paper']['doi']}]({provenance['paper']['url']})

工作台算法及执行代码的 Git 提交为 `{git_sha}`，包内包含该提交的一份源码。
作者工作簿、派生样本表和逐行真值由数据来源单独获取。
`case/data-provenance.json` 记录工作簿链接及哈希、清洗方法和数据哈希。

解压后使用 Python {platform.python_version()}，从复现包目录执行以下命令。

```text
python -m pip install -r requirements-lock.txt
cd source
python -m scripts.prepare_pu_viscosity --source-dir /path/to/workbooks --output-csv ../viscosity.csv --provenance ../prepared-provenance.json
python -m workbench.pu_viscosity replay --bundle-dir .. --csv ../viscosity.csv --out ../replayed-project
```

将两份从记录中固定链接获取的 Excel 工作簿放在 `/path/to/workbooks`。
如已取得相同 SHA-256 的派生 CSV，可直接回放。回放检查复现包文件和数据的哈希，
沿用冻结划分，独立运行两轮并核对指标及逐行预测摘要。
输出目录中的 `replay-verification.json` 记录核对结果。

训练组的折外预测用于对比。开发留出集单独复算，最终测试组保留。
结果是本工作台对真实数据的独立验证，源数据处理和验证切分见数据记录与冻结协议。
"""


def replay(bundle_root: Path, csv_path: Path, output: Path) -> Path:
    bundle_root = bundle_root.resolve()
    manifest = core.read_json(bundle_root / "manifest.json")
    if manifest.get("schema_version") != 1:
        raise core.WorkbenchError("复现包版本不受支持", 2)
    for relative, digest in manifest["files"].items():
        path = (bundle_root / relative).resolve()
        if bundle_root not in path.parents or core.sha256_file(path) != digest:
            raise core.WorkbenchError(f"复现包文件哈希不一致：{relative}", 2)
    if Path(__file__).resolve().parent != bundle_root / "source" / "workbench":
        raise core.WorkbenchError("请切换到复现包的 source 目录并运行包内代码", 2)
    provenance = core.read_json(bundle_root / "case" / "data-provenance.json")
    _verify_data(csv_path, provenance)
    original = core.open_project(bundle_root / "case" / "project")
    dataset = core.load_dataset(original, manifest["dataset_id"])
    protocol = core.load_protocol(original, manifest["protocol_id"])
    contract = core.require_approved(original, manifest["contract_id"])
    reference = core.read_json(bundle_root / "case" / "rounds.json")["rounds"]
    output.mkdir(parents=True)
    for relative in _case_paths(dataset, protocol, contract):
        path = output / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(original.path(relative), path)
    project = core.open_project(output)
    raw_path = project.path(dataset["raw_path"])
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(csv_path, raw_path)
    checks = []
    for expected in reference:
        _, actual = _run_round(
            project, contract, protocol, expected["config"], manifest["git_sha"],
            bundle=bundle_root / "source" / "algorithm-bundle.json",
        )
        scores_match = all(
            math.isclose(actual["metrics"][role][name], value, rel_tol=1e-9, abs_tol=1e-9)
            for role, scores in expected["metrics"].items() for name, value in scores.items()
        )
        checks.append({"round_id": actual["config"]["round_id"], "run_id": actual["run_id"],
                       "metrics": actual["metrics"], "metrics_match": scores_match,
                       "predictions_match": actual["prediction_sha256"] == expected["prediction_sha256"],
                       "algorithm_match": actual["algorithm"] == expected["algorithm"]})
    passed = all(item["metrics_match"] and item["predictions_match"] and item["algorithm_match"] for item in checks)
    core.write_json(project.path("replay-verification.json"), {
        "ok": passed, "git_sha": manifest["git_sha"], "dataset_sha256": dataset["sha256"], "rounds": checks,
    })
    if not passed:
        raise core.WorkbenchError("有轮次回放核对失败，详情见 replay-verification.json", 2)
    return project.root


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run_parser = commands.add_parser("run", help="登记数据、冻结协议、运行并导出")
    run_parser.add_argument("--csv", required=True, type=Path)
    run_parser.add_argument("--provenance", required=True, type=Path)
    run_parser.add_argument("--projects-root", required=True, type=Path)
    replay_parser = commands.add_parser("replay", help="使用解压后的复现包重跑两轮并核对")
    replay_parser.add_argument("--bundle-dir", required=True, type=Path)
    replay_parser.add_argument("--csv", required=True, type=Path)
    replay_parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    try:
        if args.command == "run":
            print(run_case(args.csv, args.provenance, args.projects_root))
        else:
            print(replay(args.bundle_dir, args.csv, args.out))
    except (core.WorkbenchError, OSError, subprocess.CalledProcessError) as exc:
        parser.exit(2, f"{exc}\n")


if __name__ == "__main__":
    main()
