"""运行作者数据案例，发布轮次对比和可独立回放的复现包。"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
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
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from . import core, metrics, runner


PROJECT_NAME = "PU 预聚体黏度预测"
ALGORITHM = "workbench/algorithms/random_forest.py"
LOG_ALGORITHM = "workbench/algorithms/random_forest_log.py"
ANDRADE_ALGORITHM = "workbench/algorithms/andrade.py"
ANDRADE_FULL_ALGORITHM = "workbench/algorithms/andrade_full_curve.py"
ANDRADE_ALGORITHMS = {ANDRADE_ALGORITHM, ANDRADE_FULL_ALGORITHM}
ANDRADE_COMPARISON_ROUNDS = ("round-4", "round-5")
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
     "algorithm_path": ALGORITHM, "changes": {"算法": "岭回归 → 随机森林", "树数": 200, "叶节点最少样本": 2}},
)
ROUNDS += (
    {**ROUNDS[-1], "round_id": "round-3", "parent_round_id": "round-2", "label": "第 3 轮 · 随机森林（ln 黏度）",
     "algorithm_path": LOG_ALGORITHM, "changes": {"目标变换": "拟合 ln(黏度 / 1 Pa·s)，用 exp 还原到 Pa·s"}},
    {"round_id": "round-4", "parent_round_id": "round-3", "label": "第 4 轮 · Andrade–GPR",
     "family": "custom", "params": {}, "algorithm_path": ANDRADE_ALGORITHM,
     "changes": {"算法": "Andrade 曲线 + 高斯过程回归",
                 "曲线建模": "在训练配方内拟合 A/B，预测 B 后以 A=0.001 Pa·s 和 PolyTg 重建黏度",
                 "理化描述符": "PolyTPSA、PPMW、IsoISF", "GPR 核": "Constant × RBF + White"}},
)
ROUNDS += (
    {**ROUNDS[-1], "round_id": "round-5", "parent_round_id": "round-4",
     "label": "第 5 轮 · Andrade–GPR（完整曲线）", "algorithm_path": ANDRADE_FULL_ALGORITHM,
     "changes": {**ROUNDS[-1]["changes"],
                 "曲线建模": "仅用当前训练配方的完整原始曲线拟合 A/B，其余沿用第 4 轮"}},
)


def _git(*args: str) -> bytes:
    root = Path(__file__).resolve().parents[1]
    return subprocess.check_output(("git", "-C", str(root), *args))


def _committed_source() -> str:
    revision = _git("rev-parse", "HEAD").decode().strip()
    if _git("status", "--porcelain", "--untracked-files=all", "--", "workbench", "scripts/prepare_pu_viscosity.py"):
        raise core.WorkbenchError("请先提交案例执行代码，轮次须引用可以回放的 Git 提交", 2)
    return revision


def _role_scores(rows: list[dict]) -> dict:
    observed = [row["y_true"] for row in rows]
    predicted = [row["y_pred"] for row in rows]
    return {name: metrics.score(name, observed, predicted)["value"] for name in METRICS}


def _prediction_digest(rows: list[dict]) -> str:
    # Use stable ordering and strip sub-precision numerical noise before hashing predictions.
    lines = [f"{row['row_id']},{row['y_true']:.8f},{row['y_pred']:.8f}"
             for row in sorted(rows, key=lambda row: row["row_id"])]
    return core.sha256_bytes("\n".join(lines).encode("utf-8"))


def _andrade_inputs(project: core.Project, protocol: dict, source_dir: Path | None,
                    configs: list[dict] | tuple[dict, ...]) -> dict:
    paths = {config.get("algorithm_path") for config in configs} & ANDRADE_ALGORITHMS
    if not paths:
        return {}
    from scripts.prepare_pu_viscosity import SOURCE_SHA256
    from .algorithms import andrade

    if source_dir is None:
        raise core.WorkbenchError("Andrade 轮次需要 --source-dir 中的原版 FeatureSpaces.xlsx", 2)
    workbook = source_dir / "FeatureSpaces.xlsx"
    workbook_sha = core.sha256_file(workbook)
    if workbook_sha != SOURCE_SHA256[workbook.name]:
        raise core.WorkbenchError("Andrade 理化描述符工作簿与论文固定版本的 SHA-256 不一致", 2)
    dataset = core.load_dataset(project, protocol["dataset_id"])
    rows = core.dataset_rows(project, dataset, verify_sha256=True)
    assignment, _ = core.load_training_split(project, protocol, dataset, rows)
    keys = {(row["diisocyanate"], row["polyol"], float(row["nco_wt_pct"]))
            for index, row in enumerate(rows) if assignment[f"row-{index:05d}"] in ("train", "dev")}
    try:
        descriptors = andrade.load_descriptors(workbook, keys)
    except ValueError as exc:
        raise core.WorkbenchError(f"Andrade 理化描述符读取失败：{exc}", 2) from exc
    payload = json.dumps(descriptors, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    basic = {
        "algorithm_inputs": {"descriptor_rows": descriptors},
        "algorithm_input_provenance": {
            "workbook": workbook.name, "workbook_sha256": workbook_sha, "sheet": "PhysicochemicalSpace",
            "columns": ["Iso", "Polyol", "pNCO", "PolyTg", "PolyTPSA", "PPMW", "IsoISF"],
            "descriptor_rows_sha256": core.sha256_bytes(payload.encode("utf-8")),
            "formulations": len(keys), "roles": ["train", "dev"],
        },
    }
    inputs = {ANDRADE_ALGORITHM: basic} if ANDRADE_ALGORITHM in paths else {}
    if ANDRADE_FULL_ALGORITHM in paths:
        curve_workbook = (source_dir / "ViscTempData.xlsx").resolve()
        curve_sha = core.sha256_file(curve_workbook)
        if curve_sha != SOURCE_SHA256[curve_workbook.name]:
            raise core.WorkbenchError("Andrade 原始曲线工作簿与论文固定版本的 SHA-256 不一致", 2)
        inputs[ANDRADE_FULL_ALGORITHM] = {
            "algorithm_inputs": {**basic["algorithm_inputs"], "curve_workbook": curve_workbook},
            "algorithm_input_provenance": {
                **basic["algorithm_input_provenance"], "curve_workbook": curve_workbook.name,
                "curve_workbook_sha256": curve_sha, "curve_roles": ["train"],
            },
        }
    return inputs


def _run_round(project: core.Project, contract: dict, protocol: dict, config: dict,
               git_sha: str, *, bundle: Path | None = None, andrade_inputs: dict | None = None) -> tuple[dict, dict]:
    custom = config["family"] == "custom"
    algorithm_path = config.get("algorithm_path", ALGORITHM) if custom else None
    if algorithm_path == LOG_ALGORITHM:
        dataset = core.load_dataset(project, protocol["dataset_id"])
        rows = core.dataset_rows(project, dataset, verify_sha256=True)
        roles, _ = core.load_training_split(project, protocol, dataset, rows)
        train_targets = (float(row[dataset["target"]]) for index, row in enumerate(rows)
                         if roles[f"row-{index:05d}"] == "train")
        if any(not math.isfinite(value) or value <= 0 for value in train_targets):
            raise core.WorkbenchError("黏度取自然对数要求训练组目标为有限正数", 2)
    runtime = {}
    if algorithm_path in ANDRADE_ALGORITHMS:
        if andrade_inputs is None:
            raise core.WorkbenchError("Andrade 轮次缺少已校验的理化描述符", 2)
        runtime = andrade_inputs
    summary = runner.run_baseline(
        project, contract["contract_id"], protocol["protocol_id"], family=config["family"],
        params=config["params"], seed=protocol["seed"], round_id=config["round_id"],
        parent_round_id=config["parent_round_id"], changes=config["changes"],
        algorithm_path=Path(__file__).resolve().parents[1] / algorithm_path if custom and bundle is None else None,
        algorithm_bundle=bundle if custom else None,
        **runtime,
    )
    runner.verify_run(project, summary["run_id"], algorithm_bundle=bundle if custom else None)
    return _collect_round(project, protocol, config, summary, git_sha)


def _collect_round(project: core.Project, protocol: dict, config: dict, summary: dict,
                   git_sha: str) -> tuple[dict, dict]:
    run_id = summary["run_id"]
    run_dir = project.path("runs", run_id)
    parameters = dict(summary["params"])
    if config["family"] != "custom":
        parameters.pop("seed", None)
    if (summary["status"] != "succeeded" or summary["protocol_id"] != protocol["protocol_id"]
            or summary.get("dataset_sha256") is None or summary["dataset_id"] != protocol["dataset_id"]
            or summary.get("assignments_sha256") != protocol["assignments_sha256"]
            or summary.get("protocol_sha256") != protocol["content_sha256"]
            or summary["seed"] != protocol["seed"] or summary["family"] != config["family"]
            or parameters != config["params"] or summary.get("round_id") != config["round_id"]
            or summary.get("parent_round_id") != config["parent_round_id"]):
        raise core.WorkbenchError(f"轮次 {config['round_id']} 与登记配置或冻结协议不一致", 2)

    verification = core.read_json(run_dir / "verification.json")
    if not verification["ok"] or verification["model_sha256"] != verification["expected_model_sha256"]:
        raise core.WorkbenchError(f"轮次 {config['round_id']} 的留出集核验失败", 2)

    by_role = {"train": [], "dev": []}
    prediction_path = run_dir / "predictions.csv"
    expected_prediction = next((item["sha256"] for item in summary["artifacts"]
                                if item["path"] == prediction_path.name), None)
    if core.sha256_file(prediction_path) != expected_prediction:
        raise core.WorkbenchError(f"轮次 {config['round_id']} 的逐行预测校验失败", 2)
    with prediction_path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            by_role[row["role"]].append({"row_id": row["row_id"], "y_true": float(row["y_true"]),
                                        "y_pred": float(row["y_pred"])})
    if any(len(rows) != protocol["roles"][role] or len({row["row_id"] for row in rows}) != len(rows)
           for role, rows in by_role.items()):
        raise core.WorkbenchError(f"轮次 {config['round_id']} 的预测样本不完整", 2)
    source = summary.get("algorithm")
    if config["family"] == "custom" and (not source or source["git_sha"] != git_sha
                                         or source["module_path"] != config.get("algorithm_path", ALGORITHM)):
        raise core.WorkbenchError("算法来源与案例 Git 提交不一致", 2)
    input_provenance = summary.get("algorithm_inputs", {})
    if config.get("algorithm_path") in ANDRADE_ALGORITHMS and not input_provenance:
        raise core.WorkbenchError("Andrade 轮次缺少模型输入的来源记录", 2)
    if (config.get("algorithm_path") == ANDRADE_FULL_ALGORITHM
            and not input_provenance.get("curve_workbook_sha256")):
        raise core.WorkbenchError("完整曲线轮次缺少原始曲线的校验值", 2)
    scores = {role: _role_scores(rows) for role, rows in by_role.items()}
    model = core.read_json(run_dir / "model_manifest.json")
    run = {
        **config, "id": run_id, "git_commit": git_sha, "contract_id": summary["contract_id"],
        "preprocessing": model["preprocessing"],
        "algorithm": {"path": source["module_path"], "sha256": source["source_sha256"]} if source else None,
        "metrics": scores["train"], "dev_metrics": scores["dev"], "predictions": by_role["train"],
    }
    evidence = {
        "config": config, "run_id": run_id, "git_commit": git_sha, "contract_id": summary["contract_id"],
        "algorithm": run["algorithm"], "metrics": scores,
        "prediction_sha256": {role: _prediction_digest(rows) for role, rows in by_role.items()},
        "verified_holdout_rows": verification["rows"],
    }
    if input_provenance:
        run["algorithm_inputs"] = evidence["algorithm_inputs"] = input_provenance
    return run, evidence


def _verify_data(path: Path, provenance: dict) -> None:
    if core.sha256_file(path) != provenance["dataset"]["sha256"]:
        raise core.WorkbenchError("CSV 与论文数据制备记录中的 SHA-256 不一致", 2)


def run_case(csv_path: Path, provenance_path: Path, projects_root: Path, *, source_dir: Path | None = None) -> Path:
    git_sha = _committed_source()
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
    configs = ROUNDS if source_dir is not None else ROUNDS[:3]
    inputs = _andrade_inputs(project, protocol, source_dir, configs)
    contract = core.propose_contract(project, {
        "dataset_id": dataset["dataset_id"], "target": dataset["target"], "primary_metric": "rmse",
        "direction": "minimize", "metric_version": metrics.spec("rmse").metric_version,
        "budget": {"max_runs": len(configs), "wall_clock_minutes": 10, "max_parallel": 1},
        "executor": "local-sklearn", "protocol_id": protocol["protocol_id"],
        "module_policy": "git-tracked-module-api-v1", "stop_criteria": {"target_value": None},
    })
    contract = core.approve_contract(
        project, contract["contract_id"], approver="Codex",
        note="按用户指令执行首个真实案例。项目内比较使用同一冻结分组协议，最终测试集保留。",
    )
    completed = [_run_round(project, contract, protocol, config, git_sha,
                            andrade_inputs=inputs.get(config.get("algorithm_path")))
                 for config in configs]
    _publish_comparison(project, git_sha, provenance, dataset, protocol, contract, completed)
    return project.root


def extend_case(project_path: Path, *, source_dir: Path | None = None) -> Path:
    """在既有冻结协议中追加已配置的轮次，保留父轮记录。"""
    git_sha = _committed_source()
    project = core.open_project(project_path)
    with _case_update_lock(project):
        return _extend_locked(project, git_sha, source_dir)


@contextmanager
def _case_update_lock(project: core.Project):
    lock = project.path(".pu-viscosity-extend.lock")
    try:
        lock.touch(exist_ok=False)
    except FileExistsError as exc:
        raise core.WorkbenchError("已有进程正在更新 PU 黏度项目", 2) from exc
    try:
        yield
    finally:
        lock.unlink()


def _extend_locked(project: core.Project, git_sha: str, source_dir: Path | None) -> Path:
    comparison = core.read_json(project.path("deliverables", "comparison.json"))
    provenance = core.read_json(project.path("data", "source-provenance.json"))
    protocol = core.load_protocol(project, comparison["protocol"]["id"])
    dataset = core.load_dataset(project, protocol["dataset_id"])
    _verify_data(project.path(dataset["raw_path"]), provenance)
    summaries = {}
    round_ids = {config["round_id"] for config in ROUNDS}
    for run_dir in sorted(project.path("runs").glob("run-*")):
        summary_path = run_dir / "run_summary.json"
        if summary_path.is_file():
            summary = core.read_json(summary_path)
            round_id = summary.get("round_id")
            if (round_id in round_ids
                    and summary["protocol_id"] == protocol["protocol_id"] and summary["status"] == "succeeded"):
                if round_id in summaries:
                    raise core.WorkbenchError(f"同一冻结协议发现重复轮次 {round_id}", 2)
                summaries[round_id] = summary

    # Keep already registered Andrade rounds when refreshing an existing project without source files.
    latest = max((i for i, config in enumerate(ROUNDS, 1) if config["round_id"] in summaries), default=0)
    configs = ROUNDS if source_dir is not None else ROUNDS[:max(3, latest)]
    inputs = _andrade_inputs(project, protocol, source_dir,
                             [config for config in configs if config["round_id"] not in summaries])
    completed = []
    for index, config in enumerate(configs):
        summary = summaries.get(config["round_id"])
        if summary is not None:
            contract = core.require_approved(project, summary["contract_id"])
            snapshot = core.read_json(project.path("runs", summary["run_id"], "source_snapshot.json"))
            original_commit = snapshot["git"]["commit"]
            if not project.path("runs", summary["run_id"], "verification.json").is_file():
                runner.verify_run(project, summary["run_id"])
            item = _collect_round(project, protocol, config, summary, original_commit)
        elif index < 2:
            raise core.WorkbenchError(f"缺少分支所需的既有轮次 {config['round_id']}", 2)
        else:
            contract_payload = {field: contract[field] for field in core.CONTRACT_FIELDS}
            contract_payload["budget"] = {**contract["budget"], "max_runs": index + 1}
            contract = core.propose_contract(project, contract_payload)
            if contract["status"] != "approved":
                contract = core.approve_contract(
                    project, contract["contract_id"], approver="Codex",
                    note=f"按用户指令追加{config['label']}。沿用既有冻结协议，最终测试组保留。",
                )
            item = _run_round(project, contract, protocol, config, git_sha,
                              andrade_inputs=inputs.get(config.get("algorithm_path")))
        completed.append(item)
    _publish_comparison(project, git_sha, provenance, dataset, protocol, contract, completed)
    return project.root


def _publish_comparison(project: core.Project, git_sha: str, provenance: dict, dataset: dict,
                        protocol: dict, contract: dict, completed: list[tuple[dict, dict]]) -> None:
    from .viscosity_diagnostics import build_diagnostics

    runs = [run for run, _ in completed]
    if len({tuple(row["row_id"] for row in run["predictions"]) for run in runs}) != 1:
        raise core.WorkbenchError("轮次的折外预测顺序或样本不一致", 2)
    diagnostics = build_diagnostics(project, runs, dataset, protocol)
    destination = project.path("deliverables", "comparison.json")
    if destination.is_file():
        prior_pair = core.read_json(destination).get("diagnostics", {}).get("paired_residuals")
        if prior_pair and prior_pair.get("source") == _andrade_pair_source(protocol, completed):
            diagnostics["paired_residuals"] = prior_pair
    archive = _export(project, git_sha, provenance, dataset, protocol, contract,
                      [evidence for _, evidence in completed])
    comparison = {
        "schema_version": 1, "project": {"id": project.manifest["project_id"], "name": PROJECT_NAME},
        "paper": provenance["paper"], "dataset": provenance["dataset"],
        "protocol": {"id": protocol["protocol_id"], "strategy": protocol["strategy"], "folds": protocol["folds"],
                     "roles": protocol["roles"], "seed": protocol["seed"],
                     "assignments_sha256": protocol["assignments_sha256"]},
        "runs": runs, "comparison_role": "train_oof",
        "diagnostics": diagnostics,
        "reproduction": {"filename": archive.name, "sha256": core.sha256_file(archive)},
    }
    core.write_json(destination, comparison)


def _andrade_pair_source(protocol: dict, completed: list[tuple[dict, dict]]) -> dict:
    return {
        "protocol_id": protocol["protocol_id"], "assignments_sha256": protocol["assignments_sha256"],
        "runs": {run["round_id"]: {"id": run["id"], "train_oof_sha256": evidence["prediction_sha256"]["train"]}
                 for run, evidence in completed if run["round_id"] in ANDRADE_COMPARISON_ROUNDS},
    }


def diagnose_andrade(project_path: Path, source_dir: Path) -> Path:
    """Attach the paired OOF residual and parameter analysis to the existing comparison."""
    from .andrade_attribution import build_attribution
    from .andrade_residuals import build_paired_residuals
    from .viscosity_diagnostics import build_diagnostics

    project = core.open_project(project_path)
    comparison_path = project.path("deliverables", "comparison.json")
    with _case_update_lock(project):
        comparison = core.read_json(comparison_path)
        protocol = core.load_protocol(project, comparison["protocol"]["id"])
        dataset = core.load_dataset(project, protocol["dataset_id"])
        published = {run["round_id"]: run for run in comparison["runs"]}
        completed = []
        for config in ROUNDS:
            round_id = config["round_id"]
            if round_id not in ANDRADE_COMPARISON_ROUNDS:
                continue
            run = published.get(round_id)
            if run is None:
                raise core.WorkbenchError("需要已完成的第 4、5 轮才可诊断 Andrade 折外误差", 2)
            summary = core.read_json(project.path("runs", run["id"], "run_summary.json"))
            completed.append(_collect_round(project, protocol, config, summary, run["git_commit"]))
        paired = build_paired_residuals(build_diagnostics(project, [run for run, _ in completed], dataset, protocol))
        paired["source"] = _andrade_pair_source(protocol, completed)
        paired["attribution"] = build_attribution(project, protocol, source_dir)
        comparison["diagnostics"]["paired_residuals"] = paired
        core.write_json(comparison_path, comparison)
    return comparison_path


def _case_paths(dataset: dict, protocol: dict, contract_ids: list[str]) -> tuple[str, ...]:
    dataset_id, protocol_id = dataset["dataset_id"], protocol["protocol_id"]
    return (
        "project.json", f"data/datasets/{dataset_id}.json", f"protocols/{protocol_id}.json",
        f"data/splits/{protocol_id}/split_assignments.csv",
        *(f"contracts/{contract_id}.json" for contract_id in sorted(set(contract_ids))),
    )


def _export(project: core.Project, git_sha: str, provenance: dict, dataset: dict,
            protocol: dict, contract: dict, rounds: list[dict]) -> Path:
    source_archive = _git("archive", "--format=zip", "--prefix=source/", git_sha, "LICENSE",
                          "workbench", "scripts/prepare_pu_viscosity.py")
    archive = project.path("deliverables", ARCHIVE)
    contract_ids = sorted({record["contract_id"] for record in rounds})
    with tempfile.TemporaryDirectory(dir=archive.parent) as stage:
        temporary = Path(stage) / ARCHIVE
        with ZipFile(temporary, "w", compression=ZIP_DEFLATED) as target, ZipFile(io.BytesIO(source_archive)) as source:
            inventory = {}

            def add(path: str, payload: bytes) -> None:
                target.writestr(ZipInfo(path), payload, compress_type=ZIP_DEFLATED)
                inventory[path] = core.sha256_bytes(payload)

            def add_json(path: str, record: dict) -> None:
                add(path, (json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8"))

            for member in source.infolist():
                if not member.is_dir():
                    add(member.filename, source.read(member))
            for relative in _case_paths(dataset, protocol, contract_ids):
                add(f"case/project/{relative}", project.path(relative).read_bytes())
            add_json("case/data-provenance.json", provenance)
            add_json("case/rounds.json", {"rounds": rounds})
            for record in rounds:
                source_module = record["algorithm"]
                if source_module is None:
                    continue
                module_path, digest = source_module["path"], source_module["sha256"]
                original_blob = _git("cat-file", "blob", f"{record['git_commit']}:{module_path}")
                if inventory.get(f"source/{module_path}") != digest or core.sha256_bytes(original_blob) != digest:
                    raise core.WorkbenchError("复现包中的算法文件与轮次的原始 Git 源码不一致", 2)
                add_json(f"source/{record['config']['round_id']}.algorithm-bundle.json", {
                    "git_sha": record["git_commit"], "module_path": module_path, "source_sha256": digest,
                })
            lock = [f"{name}=={importlib.metadata.version(name)}" for name in DEPENDENCIES]
            add("requirements-lock.txt", ("\n".join(lock) + "\n").encode("utf-8"))
            model_paths = {row["config"].get("algorithm_path") for row in rounds}
            add("README.md", _readme(git_sha, provenance, model_paths=model_paths).encode("utf-8"))
            metadata = {
                "schema_version": 2, "git_sha": git_sha, "python": platform.python_version(),
                "dataset_id": dataset["dataset_id"], "protocol_id": protocol["protocol_id"],
                "contract_id": contract["contract_id"], "contract_ids": contract_ids, "files": inventory.copy(),
            }
            add_json("manifest.json", metadata)
        if not archive.is_file() or core.sha256_file(archive) != core.sha256_file(temporary):
            temporary.replace(archive)
    return archive


def _readme(git_sha: str, provenance: dict, *, model_paths: set[str | None]) -> str:
    include_andrade = bool(model_paths & ANDRADE_ALGORITHMS)
    source_flag = " --source-dir /path/to/workbooks" if include_andrade else ""
    descriptor_note = (
        "Andrade 轮次通过 `--source-dir` 读取固定版本 `FeatureSpaces.xlsx` 的理化描述符。"
        "第 4 轮在训练折内用每个配方的五个登记点拟合 A/B。"
        "工作簿中的 B 列不作为模型输入。\n\n"
    ) if include_andrade else ""
    if ANDRADE_FULL_ALGORITHM in model_paths:
        descriptor_note += (
            "第 5 轮使用 `ViscTempData.xlsx` 中每个训练配方的完整曲线拟合 A/B，"
            "沿用第 4 轮的 GPR、预测用 A、理化描述符及冻结验证划分。\n\n"
        )
    return f"""# PU 预聚体黏度案例复现包

论文 DOI [{provenance['paper']['doi']}]({provenance['paper']['url']})

包内包含工作台执行提交 `{git_sha}` 的一份源码。
`case/rounds.json` 保留各轮执行提交、算法校验值和合同，轮次共用冻结协议。
作者工作簿、派生样本表和逐行真值由数据来源单独获取。
`case/data-provenance.json` 记录工作簿链接及哈希、清洗方法和数据哈希。

解压后使用 Python {platform.python_version()}，从复现包目录执行以下命令。

```text
python -m pip install -r requirements-lock.txt
cd source
python -m scripts.prepare_pu_viscosity --source-dir /path/to/workbooks --output-csv ../viscosity.csv --provenance ../prepared-provenance.json
python -m workbench.pu_viscosity replay --bundle-dir .. --csv ../viscosity.csv{source_flag} --out ../replayed-project
```

将两份从记录中固定链接获取的 Excel 工作簿放在 `/path/to/workbooks`。
如已取得相同 SHA-256 的派生 CSV，可直接回放。回放检查复现包文件和数据的哈希，
沿用冻结划分，独立运行各轮并核对指标及逐行预测摘要。
输出目录中的 `replay-verification.json` 记录核对结果。

{descriptor_note}训练组的折外预测用于对比。开发留出集单独复算，最终测试组保留。
结果是本工作台对真实数据的独立验证，源数据处理和验证切分见数据记录与冻结协议。
"""


def replay(bundle_root: Path, csv_path: Path, output: Path, *, source_dir: Path | None = None) -> Path:
    bundle_root = bundle_root.resolve()
    manifest = core.read_json(bundle_root / "manifest.json")
    if manifest.get("schema_version") not in (1, 2):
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
    contracts = {contract_id: core.require_approved(original, contract_id)
                 for contract_id in manifest.get("contract_ids", [manifest["contract_id"]])}
    reference = core.read_json(bundle_root / "case" / "rounds.json")["rounds"]
    configs = [row["config"] for row in reference]
    if any(config.get("algorithm_path") in ANDRADE_ALGORITHMS for config in configs) and source_dir is None:
        raise core.WorkbenchError("此复现包包含 Andrade 轮次，请通过 --source-dir 提供原版工作簿", 2)
    output.mkdir(parents=True)
    for relative in _case_paths(dataset, protocol, list(contracts)):
        path = output / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(original.path(relative), path)
    project = core.open_project(output)
    raw_path = project.path(dataset["raw_path"])
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(csv_path, raw_path)
    inputs = _andrade_inputs(project, protocol, source_dir, configs)
    for expected in reference:
        config = expected["config"]
        runtime = inputs.get(config.get("algorithm_path"))
        if runtime is not None and runtime["algorithm_input_provenance"] != expected.get("algorithm_inputs"):
            raise core.WorkbenchError(f"{config['label']} 的模型输入与复现记录不一致", 2)
    checks = []
    for expected in reference:
        config = expected["config"]
        contract = contracts[expected.get("contract_id", manifest["contract_id"])]
        bundle_name = ("algorithm-bundle.json" if manifest["schema_version"] == 1
                       else f"{config['round_id']}.algorithm-bundle.json")
        _, actual = _run_round(
            project, contract, protocol, config, expected.get("git_commit", manifest["git_sha"]),
            bundle=bundle_root / "source" / bundle_name, andrade_inputs=inputs.get(config.get("algorithm_path")),
        )
        scores_match = all(
            math.isclose(actual["metrics"][role][name], value, rel_tol=1e-9, abs_tol=1e-9)
            for role, scores in expected["metrics"].items() for name, value in scores.items()
        )
        checks.append({"round_id": actual["config"]["round_id"], "run_id": actual["run_id"],
                       "original_git_commit": actual["git_commit"], "contract_id": actual["contract_id"],
                       "metrics": actual["metrics"], "metrics_match": scores_match,
                       "predictions_match": actual["prediction_sha256"] == expected["prediction_sha256"],
                       "algorithm_match": actual["algorithm"] == expected["algorithm"],
                       "algorithm_inputs_match": actual.get("algorithm_inputs") == expected.get("algorithm_inputs")})
    passed = all(item["metrics_match"] and item["predictions_match"] and item["algorithm_match"]
                 and item["algorithm_inputs_match"] for item in checks)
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
    extend_parser = commands.add_parser("extend", help="沿用既有项目切分，追加未运行的分支")
    extend_parser.add_argument("--project", required=True, type=Path)
    diagnose_parser = commands.add_parser("diagnose-andrade", help="在总图登记第 4、5 轮折外误差拆解")
    diagnose_parser.add_argument("--project", required=True, type=Path)
    diagnose_parser.add_argument("--source-dir", required=True, type=Path, help="固定版本作者工作簿目录")
    replay_parser = commands.add_parser("replay", help="使用解压后的复现包重跑各轮并核对")
    replay_parser.add_argument("--bundle-dir", required=True, type=Path)
    replay_parser.add_argument("--csv", required=True, type=Path)
    replay_parser.add_argument("--out", required=True, type=Path)
    for command in (run_parser, extend_parser, replay_parser):
        command.add_argument("--source-dir", type=Path, help="Andrade 轮次的固定版本作者工作簿目录")
    args = parser.parse_args()
    try:
        if args.command == "run":
            print(run_case(args.csv, args.provenance, args.projects_root, source_dir=args.source_dir))
        elif args.command == "extend":
            print(extend_case(args.project, source_dir=args.source_dir))
        elif args.command == "diagnose-andrade":
            print(diagnose_andrade(args.project, args.source_dir))
        else:
            print(replay(args.bundle_dir, args.csv, args.out, source_dir=args.source_dir))
    except (core.WorkbenchError, OSError, subprocess.CalledProcessError) as exc:
        parser.exit(2, f"{exc}\n")


if __name__ == "__main__":
    main()
