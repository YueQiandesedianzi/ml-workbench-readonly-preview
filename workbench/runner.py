# -*- coding: utf-8 -*-
"""v0.2 基线执行器：折内预处理、真实训练、运行产物、有效候选榜单与独立复算。

约定（docs/v0.2-实施计划.md §4.4/§4.5）：
  · 所有预处理都在折内完成，绝不在全量数据上先做填空/标准化/编码；
  · 成功运行的产物必须齐全，否则只记历史、不进有效榜单；
  · 独立复算由单独命令在**新进程**里重跑推理并与已保存指标比对，不预先假定成功。
"""
from __future__ import annotations

import csv
import json
import platform
import time
import uuid
from pathlib import Path

from . import core
from . import metrics as metrics_module
from . import algorithms

FAMILIES = ("dummy_mean", "ridge", "random_forest", "hist_gradient_boosting")


class RunnerError(core.WorkbenchError):
    """执行相关错误。"""


def _imports():
    try:
        import joblib  # type: ignore
        import numpy as np  # type: ignore
        import pandas as pd  # type: ignore
        import sklearn  # type: ignore
        from sklearn.compose import ColumnTransformer  # type: ignore
        from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor  # type: ignore
        from sklearn.impute import SimpleImputer  # type: ignore
        from sklearn.linear_model import Ridge  # type: ignore
        from sklearn.pipeline import Pipeline  # type: ignore
        from sklearn.preprocessing import OneHotEncoder, StandardScaler  # type: ignore
        from sklearn.dummy import DummyRegressor  # type: ignore
    except ImportError as exc:  # pragma: no cover - 环境缺失时给出明确提示
        raise RunnerError("执行基线模型需要 numpy、pandas 与 scikit-learn：python -m pip install -r requirements.txt", 4) from exc
    return dict(joblib=joblib, np=np, pd=pd, sklearn=sklearn, ColumnTransformer=ColumnTransformer,
                HistGradientBoostingRegressor=HistGradientBoostingRegressor,
                RandomForestRegressor=RandomForestRegressor, SimpleImputer=SimpleImputer, Ridge=Ridge,
                Pipeline=Pipeline, OneHotEncoder=OneHotEncoder,
                StandardScaler=StandardScaler, DummyRegressor=DummyRegressor)


def environment_record() -> dict:
    modules = _imports()
    np, sklearn = modules["np"], modules["sklearn"]
    return {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "numpy": np.__version__,
        "pandas": modules["pd"].__version__,
        "scikit_learn": sklearn.__version__,
        "joblib": modules["joblib"].__version__,
        "cpu_count": __import__("os").cpu_count(),
        "executor": "local-cpu",
        "thread_env": {key: __import__("os").environ.get(key) for key in
                       ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS")},
    }


def build_frame(rows: list[dict], numeric_columns: list[str], categorical_columns: list[str]):
    """把 CSV 行构造成 DataFrame：数值列显式转 float（失败即 NaN），类别列保持字符串。

    显式构造是为了避免把「看起来像数字」的列默默当成数值特征，也保证预测端与训练端 dtype 一致。
    """
    modules = _imports()
    pd = modules["pd"]
    frame = pd.DataFrame(index=range(len(rows)))
    for column in numeric_columns:
        series = pd.Series([row.get(column) for row in rows], dtype="object")
        frame[column] = pd.to_numeric(series, errors="coerce")
    for column in categorical_columns:
        frame[column] = pd.Series([row.get(column) for row in rows], dtype="object")
    return frame.iloc[:, :]


def build_pipeline(family: str, params: dict, numeric_columns: list[str], categorical_columns: list[str],
                   *, estimator_factory=None, seed: int = 42):
    modules = _imports()
    transformers = []
    if numeric_columns:
        transformers.append(("num", modules["Pipeline"]([
            ("impute", modules["SimpleImputer"](strategy="median")),
            ("scale", modules["StandardScaler"]()),
        ]), numeric_columns))
    if categorical_columns:
        transformers.append(("cat", modules["Pipeline"]([
            ("impute", modules["SimpleImputer"](strategy="most_frequent")),
            ("encode", modules["OneHotEncoder"](handle_unknown="ignore", sparse_output=False)),
        ]), categorical_columns))
    if family == "custom" and estimator_factory is not None:
        model = estimator_factory(params=dict(params), seed=seed)
        if not all(callable(getattr(model, method, None)) for method in ("fit", "predict")):
            raise RunnerError("自定义算法的 build_estimator 须返回支持 fit 和 predict 的估计器", 2)
    elif family == "dummy_mean":
        model = modules["DummyRegressor"](strategy="mean")
    elif family == "ridge":
        model = modules["Ridge"](alpha=float(params.get("alpha", 1.0)), random_state=None)
    elif family == "random_forest":
        model = modules["RandomForestRegressor"](
            n_estimators=int(params.get("n_estimators", 200)), max_depth=params.get("max_depth"),
            min_samples_leaf=int(params.get("min_samples_leaf", 1)), random_state=int(params.get("seed", 42)), n_jobs=1)
    elif family == "hist_gradient_boosting":
        model = modules["HistGradientBoostingRegressor"](
            learning_rate=float(params.get("learning_rate", 0.1)),
            max_depth=params.get("max_depth"), max_iter=int(params.get("max_iter", 200)),
            random_state=int(params.get("seed", 42)))
    else:
        raise RunnerError("未知模型家族：" + family, 2)
    preprocess = ("passthrough" if getattr(model, "workbench_input", None) == "raw_features"
                  else modules["ColumnTransformer"](transformers, remainder="drop"))
    return modules["Pipeline"]([("preprocess", preprocess), ("model", model)])


def _feature_frame(dataset: dict):
    roles = dataset["roles"]
    numeric = [c for c, role in roles.items() if role == core.ROLE_FEATURE and dataset["columns"][c] == "numeric"]
    categorical = [c for c, role in roles.items() if role == core.ROLE_FEATURE and dataset["columns"][c] != "numeric"]
    if not numeric and not categorical:
        raise RunnerError("没有可用特征列：请检查列角色声明", 2)
    return numeric, categorical


def _matrix(rows: list[dict], row_ids: list[str], dataset: dict, include_target: bool):
    numeric, categorical = _feature_frame(dataset)
    columns = numeric + categorical
    features = [{column: (row.get(column) or None) for column in columns} for row in rows]
    if not include_target:
        return features, numeric, categorical
    targets = []
    for row in rows:
        raw = row.get(dataset["target"], "")
        targets.append(float(raw))
    return features, targets, (numeric, categorical)


def _metric_block(name: str, y_true: list[float], y_pred: list[float]) -> dict:
    scored = metrics_module.score(name, y_true, y_pred)
    return scored


def _predict(pipeline, inputs, np) -> list[float]:
    predictions = np.asarray(pipeline.predict(inputs), dtype=float)
    if predictions.shape != (len(inputs),) or not np.isfinite(predictions).all():
        raise RunnerError("预测结果须为与样本逐行对应的一维有限数值", 2)
    return predictions.tolist()


def run_baseline(project: core.Project, contract_id: str, protocol_id: str, *, family: str,
                 params: dict | None = None, seed: int = 42, max_runs: int | None = None,
                 algorithm_path: str | Path | None = None, algorithm_bundle: str | Path | None = None,
                 round_id: str | None = None, parent_round_id: str | None = None,
                 changes: list | dict | None = None, algorithm_inputs: dict | None = None,
                 algorithm_input_provenance: dict | None = None) -> dict:
    """执行一次基线运行；返回 run_summary（含 run_id 与产物清单）。"""
    if params is not None and not isinstance(params, dict):
        raise RunnerError("算法参数必须是 JSON 对象", 2)
    params = dict(params or {})
    if family == "custom":
        if "seed" in params:
            raise RunnerError("自定义算法的种子须单独通过 seed 传入", 2)
    else:
        if family not in FAMILIES or algorithm_path is not None or algorithm_bundle is not None:
            raise RunnerError("请选择内置算法家族，或为 custom 提供已校验源码", 2)
        params.setdefault("seed", seed)
    if changes is not None and not isinstance(changes, (dict, list)):
        raise RunnerError("轮次变化必须是 JSON 列表或对象", 2)
    if algorithm_inputs is not None or algorithm_input_provenance is not None:
        if (family != "custom" or not isinstance(algorithm_inputs, dict)
                or not isinstance(algorithm_input_provenance, dict) or algorithm_inputs.keys() & params.keys()):
            raise RunnerError("算法补充输入需要自定义算法、来源记录，且参数名不能重复", 2)
    contract = core.require_approved(project, contract_id)
    if contract["protocol_id"] != protocol_id:
        raise RunnerError("提交的切分协议不是合同批准的 protocol_id", 2)
    protocol = core.load_protocol(project, protocol_id)
    if protocol.get("protocol_id") != protocol_id or protocol["dataset_id"] != contract["dataset_id"]:
        raise RunnerError("合同与协议指向不同数据集，拒绝执行", 2)
    if contract.get("approved_protocol_sha256") not in (None, protocol.get("content_sha256")):
        raise RunnerError("切分协议与批准时的哈希不一致", 2)
    dataset = core.load_dataset(project, contract["dataset_id"])
    if dataset["target"] != contract["target"]:
        raise RunnerError("数据目标列与批准的合同不一致", 2)
    rows = core.dataset_rows(project, dataset, verify_sha256=True)
    assignments, inner = core.load_training_split(project, protocol, dataset, rows)
    # Keep original row IDs for evidence, while the sealed targets never enter a model frame.
    registered = ((f"row-{index:05d}", row) for index, row in enumerate(rows))
    eligible = [(row_id, row) for row_id, row in registered if assignments[row_id] in ("train", "dev")]
    row_ids = [row_id for row_id, _ in eligible]

    runs = sorted(project.path("runs").glob("run-*"))
    budget = contract["budget"]
    limit = int(budget["max_runs"] if max_runs is None else max_runs)
    if len(runs) >= limit:
        raise RunnerError(f"已达到合同预算上限 max_runs={limit}", 2)

    train_idx = [i for i, rid in enumerate(row_ids) if assignments.get(rid) == "train"]
    dev_idx = [i for i, rid in enumerate(row_ids) if assignments.get(rid) == "dev"]
    if not train_idx or not dev_idx:
        raise RunnerError("切分缺少 train 或 dev 行", 2)

    modules = _imports()
    np = modules["np"]
    features, targets, (numeric, categorical) = _matrix(
        [row for _, row in eligible], row_ids, dataset, include_target=True,
    )
    X_all = build_frame(features, numeric, categorical)
    y_all = np.asarray(targets, dtype=float)

    run_metadata = {"protocol_sha256": protocol["content_sha256"],
                    "assignments_sha256": protocol["assignments_sha256"],
                    "dataset_sha256": dataset["sha256"]}
    for key, value in (("round_id", round_id), ("parent_round_id", parent_round_id), ("changes", changes)):
        if value is not None:
            run_metadata[key] = value
    estimator_factory = None
    if family == "custom":
        if contract["module_policy"] in ("none", "builtins_only"):
            raise RunnerError("当前合同仅允许内置算法", 2)
        estimator_factory, run_metadata["algorithm"] = algorithms.load_factory(algorithm_path, algorithm_bundle)
    if algorithm_input_provenance is not None:
        run_metadata["algorithm_inputs"] = algorithm_input_provenance
    fit_params = params | (algorithm_inputs or {})

    run_id = f"run-{uuid.uuid4().hex[:12]}"
    run_dir = project.path("runs", run_id)
    run_dir.mkdir(parents=True, exist_ok=False)
    started = time.time()
    started_at = core.utc_now()
    core.append_event(project.root, "run.submitted",
                      {"run_id": run_id, "family": family, "contract_id": contract_id,
                       "protocol_id": protocol_id, "dataset_id": dataset["dataset_id"], "seed": seed,
                       **run_metadata})
    core.write_json(run_dir / "request.json", {
        "schema_version": core.SCHEMA_VERSION, "run_id": run_id, "family": family, "params": params,
        "seed": seed, "contract_id": contract_id, "protocol_id": protocol_id,
        "dataset_id": dataset["dataset_id"], "primary_metric": contract["primary_metric"],
        "requested_at": started_at, **run_metadata,
    })

    folds = int(protocol["folds"])
    fold_rows, oof = [], []
    primary = contract["primary_metric"]
    secondaries = [name for name in ("mae", "r2") if name != primary]

    try:
        for fold_index in range(1, folds + 1):
            pipeline = build_pipeline(
                family, fit_params, numeric, categorical, estimator_factory=estimator_factory, seed=seed,
            )
            train_positions = [position for position in train_idx if inner[row_ids[position]] != fold_index]
            valid_positions = [position for position in train_idx if inner[row_ids[position]] == fold_index]
            pipeline.fit(X_all.iloc[train_positions], y_all[train_positions])
            y_pred = _predict(pipeline, X_all.iloc[valid_positions], np)
            y_true = [float(y_all[i]) for i in valid_positions]
            entry = {"fold": fold_index, "n_train": len(train_positions), "n_valid": len(valid_positions)}
            entry[primary] = metrics_module.score(primary, y_true, y_pred)["value"]
            for name in secondaries:
                entry[name] = metrics_module.score(name, y_true, y_pred)["value"]
            fold_rows.append(entry)
            for position, truth, prediction in zip(valid_positions, y_true, y_pred):
                oof.append({"row_id": row_ids[position], "role": "train", "fold": fold_index,
                            "y_true": truth, "y_pred": prediction, "residual": truth - prediction})

        pipeline = build_pipeline(
            family, fit_params, numeric, categorical, estimator_factory=estimator_factory, seed=seed,
        )
        pipeline.fit(X_all.iloc[train_idx], y_all[train_idx])
        dev_pred = _predict(pipeline, X_all.iloc[dev_idx], np)
        modules["joblib"].dump(pipeline, run_dir / "model.joblib")
    except Exception as exc:
        (run_dir / "stderr.log").write_text(str(exc) + "\n", encoding="utf-8")
        failed = {
            "schema_version": core.SCHEMA_VERSION, "run_id": run_id, "status": "failed",
            "family": family, "params": params, "seed": seed, "dataset_id": dataset["dataset_id"],
            "protocol_id": protocol_id, "contract_id": contract_id, "primary_metric": primary,
            "primary_value": None, "dev_value": None, "started_at": started_at,
            "duration_seconds": round(time.time() - started, 3),
            "validation": {"artifact_complete": False, "smoke_predicted": False, "independently_verified": False},
            "error": str(exc), "artifacts": [], **run_metadata,
        }
        core.write_json(run_dir / "run_summary.json", failed)
        core.append_event(project.root, "run.failed", failed)
        _update_leaderboard(project, protocol_id, contract, failed)
        raise RunnerError(f"运行 {run_id} 失败：{exc}", 2) from exc
    dev_true = [float(y_all[i]) for i in dev_idx]
    dev_rows = [{"row_id": row_ids[i], "role": "dev", "fold": None, "y_true": truth,
                 "y_pred": prediction, "residual": truth - prediction}
                for i, truth, prediction in zip(dev_idx, dev_true, dev_pred)]

    primary_summary = metrics_module.summarize(
        primary, [row[primary] for row in fold_rows], [row["y_true"] for row in oof], [row["y_pred"] for row in oof])
    dev_primary = metrics_module.score(primary, dev_true, dev_pred)
    metrics_payload = {
        "schema_version": core.SCHEMA_VERSION,
        "run_id": run_id,
        "primary": {**primary_summary, "dev": dev_primary},
        "secondary": {name: {
            "name": name,
            "direction": metrics_module.spec(name).direction,
            "metric_version": metrics_module.METRIC_VERSION,
            "fold_mean": metrics_module.fold_mean([row[name] for row in fold_rows]),
            "dev": metrics_module.score(name, dev_true, dev_pred),
        } for name in secondaries},
        "metric_version": metrics_module.METRIC_VERSION,
        "fold_count": folds,
        "selection_metric": primary,
        "evaluation_roles": {"fold": "train 内部交叉验证", "dev": "开发集（探索期指标）", "test": "封存，仅最终评价使用"},
        "computed_at": core.utc_now(),
    }

    core.write_json(run_dir / "environment.json", environment_record())
    snapshot = core.source_snapshot()
    if "algorithm" in run_metadata:
        snapshot["algorithm"] = run_metadata["algorithm"]
    core.write_json(run_dir / "source_snapshot.json", snapshot)
    core.write_json(run_dir / "metrics.json", metrics_payload)
    with (run_dir / "fold_metrics.csv").open("w", encoding="utf-8", newline="\n") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(fold_rows[0].keys()))
        writer.writeheader()
        writer.writerows(fold_rows)
    with (run_dir / "predictions.csv").open("w", encoding="utf-8", newline="\n") as handle:
        writer = csv.DictWriter(handle, fieldnames=["row_id", "role", "fold", "y_true", "y_pred", "residual"])
        writer.writeheader()
        writer.writerows(oof + dev_rows)
    feature_order = numeric + categorical
    model_manifest = {
        "schema_version": core.SCHEMA_VERSION, "run_id": run_id, "family": family, "params": params,
        "target": dataset["target"], "target_unit": dataset.get("target_unit"),
        "feature_columns": feature_order, "numeric_columns": numeric, "categorical_columns": categorical,
        "preprocessing": getattr(pipeline.named_steps["model"], "workbench_preprocessing",
                                 "ColumnTransformer(median+standardize | most_frequent+onehot) 在折内拟合"),
        "model_sha256": core.sha256_file(run_dir / "model.joblib"),
        "sklearn_version": modules["sklearn"].__version__,
        "created_at": core.utc_now(),
    }
    if "algorithm" in run_metadata:
        model_manifest["algorithm"] = run_metadata["algorithm"]
    core.write_json(run_dir / "model_manifest.json", model_manifest)
    for name, text in (("stdout.log", f"run {run_id} 完成；家族 {family}\n"),
                       ("stderr.log", "")):
        (run_dir / name).write_text(text, encoding="utf-8")

    run_summary = {
        "schema_version": core.SCHEMA_VERSION, "run_id": run_id, "status": "succeeded",
        "family": family, "params": params, "seed": seed,
        "dataset_id": dataset["dataset_id"], "protocol_id": protocol_id,
        "contract_id": contract_id, "primary_metric": primary,
        "primary_value": primary_summary["fold_mean"], "dev_value": dev_primary["value"],
        "started_at": started_at, "duration_seconds": round(time.time() - started, 3),
        "validation": {"artifact_complete": True, "smoke_predicted": True, "independently_verified": False},
        "artifacts": [], **run_metadata,
    }
    artifacts = []
    for path in sorted(run_dir.iterdir()):
        if path.is_file() and path.name not in ("artifact_manifest.json",):
            payload = path.read_bytes()
            artifacts.append({"artifact_id": f"{run_id}:{path.name}", "path": path.name,
                              "sha256": core.sha256_bytes(payload), "bytes": len(payload)})
    run_summary["artifacts"] = artifacts
    core.write_json(run_dir / "artifact_manifest.json",
                    {"schema_version": core.SCHEMA_VERSION, "run_id": run_id, "artifacts": artifacts,
                     "manifest_sha256": None, "created_at": core.utc_now()})
    core.write_json(run_dir / "run_summary.json", run_summary)

    core.append_event(project.root, "run.completed",
                      {"run_id": run_id, "status": "succeeded", "family": family,
                       "primary_metric": primary, "primary_value": primary_summary["fold_mean"],
                       "dev_value": dev_primary["value"], "artifacts": len(artifacts), **run_metadata})
    _update_leaderboard(project, protocol_id, contract, run_summary)
    return run_summary


def _update_leaderboard(project: core.Project, protocol_id: str, contract: dict, run_summary: dict) -> dict:
    """有效候选 = 运行成功 + 产物完整 + 协议/评分版本可比；其余只进历史。"""
    path = project.path("protocols", f"{protocol_id}.leaderboard.json")
    board = core.read_json(path) if path.is_file() else {"protocol_id": protocol_id, "entries": []}
    comparable = {
        "dataset_id": run_summary["dataset_id"],
        "protocol_id": protocol_id,
        "metric_version": metrics_module.METRIC_VERSION,
        "primary_metric": contract["primary_metric"],
        "contract_id": contract["contract_id"],
    }
    entry = {
        "run_id": run_summary["run_id"], "family": run_summary["family"], "params": run_summary["params"],
        "status": run_summary["status"], "primary_metric": contract["primary_metric"],
        "direction": contract["direction"], "fold_mean": run_summary["primary_value"],
        "dev": run_summary["dev_value"], "validation": run_summary["validation"],
        "comparability": comparable, "created_at": run_summary["started_at"],
    }
    entry["valid_candidate"] = bool(
        entry["status"] == "succeeded" and entry["validation"]["artifact_complete"]
        and entry["fold_mean"] is not None)
    board["entries"] = [row for row in board["entries"] if row["run_id"] != entry["run_id"]] + [entry]
    board["entries"].sort(key=lambda row: (not row["valid_candidate"], metrics_module.sort_key(contract["primary_metric"])(row)))
    board["updated_at"] = core.utc_now()
    board["valid_count"] = sum(1 for row in board["entries"] if row["valid_candidate"])
    board["history_count"] = len(board["entries"])
    core.write_json(path, board)
    return board


def load_leaderboard(project: core.Project, protocol_id: str, *, valid_only: bool = True) -> dict:
    path = project.path("protocols", f"{protocol_id}.leaderboard.json")
    if not path.is_file():
        return {"protocol_id": protocol_id, "entries": [], "valid_count": 0, "history_count": 0}
    board = core.read_json(path)
    rows = [row for row in board["entries"] if row["valid_candidate"]] if valid_only else board["entries"]
    return {**board, "entries": rows,
            "note": "valid_only=True 时只返回通过验证且协议可比的候选" if valid_only else "包含失败/取消/不可比记录"}


def _verify_oof(run_dir: Path, rows: dict, inner: dict[str, int], target: str,
                primary: str, recorded: float | None, tolerance: float) -> dict:
    """从留档的逐样本预测独立复算折均值，校验行与折来自同一个冻结协议。"""
    groups = {}
    seen = set()
    with (run_dir / "predictions.csv").open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if row["role"] != "train":
                continue
            row_id = row["row_id"]
            fold = inner.get(row_id)
            if (fold is None or row["fold"] != str(fold) or row_id in seen
                    or float(row["y_true"]) != float(rows[row_id][target])):
                return {"ok": False, "recorded": recorded, "recomputed": None}
            seen.add(row_id)
            groups.setdefault(fold, []).append((float(row["y_true"]), float(row["y_pred"])))
    scores = []
    for values in groups.values():
        observed, predicted = zip(*values)
        scores.append(metrics_module.score(primary, list(observed), list(predicted))["value"])
    recomputed = metrics_module.fold_mean(scores)
    return {
        "ok": seen == inner.keys() and recomputed is not None and recorded is not None
        and abs(recomputed - recorded) <= tolerance,
        "recorded": recorded, "recomputed": recomputed,
    }


def verify_run(project: core.Project, run_id: str, *, algorithm_path: str | Path | None = None,
               algorithm_bundle: str | Path | None = None) -> dict:
    """用模型重算 dev 预测，并从冻结内折的逐样本预测重算折均值。"""
    modules = _imports()
    run_dir = project.path("runs", run_id)
    summary = core.read_json(run_dir / "run_summary.json")
    metrics_payload = core.read_json(run_dir / "metrics.json")
    manifest = core.read_json(run_dir / "model_manifest.json")
    dataset = core.load_dataset(project, summary["dataset_id"])
    protocol = core.load_protocol(project, summary["protocol_id"])
    rows = core.dataset_rows(project, dataset, verify_sha256=True)
    if protocol.get("assignments_sha256"):
        assignments, inner = core.load_training_split(project, protocol, dataset, rows)
    else:
        assignments, inner = core.load_assignments(project, summary["protocol_id"]), {}
    row_ids = [f"row-{index:05d}" for index in range(len(rows))]
    dev = [(i, row) for i, row in enumerate(rows) if assignments.get(row_ids[i]) == "dev"]
    features = [{column: (row.get(column) or None) for column in manifest["feature_columns"]} for _, row in dev]
    y_true = [float(row[dataset["target"]]) for _, row in dev]
    frame = build_frame(features, manifest["numeric_columns"], manifest["categorical_columns"])
    algorithm = manifest.get("algorithm")
    if algorithm is not None and (algorithm_path is not None or algorithm_bundle is not None):
        algorithms.load_factory(algorithm_path, algorithm_bundle, expected=algorithm)
    model_path = run_dir / "model.joblib"
    model_digest = core.sha256_file(model_path)
    if model_digest != manifest["model_sha256"]:
        raise RunnerError("已保存模型与登记哈希不一致，无法复算", 2)
    try:
        model = modules["joblib"].load(model_path)
    except ModuleNotFoundError as exc:
        if algorithm is None or exc.name != algorithms.module_name(algorithm):
            raise
        source_path = Path(__file__).resolve().parents[1] / algorithm["module_path"]
        algorithms.load_factory(source_path, expected=algorithm)
        model = modules["joblib"].load(model_path)
    y_pred = _predict(model, frame, modules["np"])
    primary = summary["primary_metric"]
    recomputed = metrics_module.score(primary, y_true, y_pred)
    recorded = metrics_payload["primary"]["dev"]["value"]
    tolerance = 1e-9
    ok = (recomputed["value"] is not None and recorded is not None
          and abs(recomputed["value"] - recorded) <= tolerance)
    report = {"schema_version": core.SCHEMA_VERSION, "run_id": run_id, "verified_at": core.utc_now(),
              "primary_metric": primary, "recorded": recorded, "recomputed": recomputed["value"],
              "tolerance": tolerance, "ok": ok, "rows": len(dev),
              "model_sha256": model_digest,
              "expected_model_sha256": manifest["model_sha256"]}
    if inner:
        report["fold_mean"] = _verify_oof(run_dir, dict(zip(row_ids, rows)), inner, dataset["target"],
                                          primary, metrics_payload["primary"]["fold_mean"], tolerance)
        ok = ok and report["fold_mean"]["ok"]
        report["ok"] = ok
    core.write_json(run_dir / "verification.json", report)
    if ok:
        summary["validation"]["independently_verified"] = True
        core.write_json(run_dir / "run_summary.json", summary)
        _update_leaderboard(project, summary["protocol_id"],
                            core.read_json(project.path("contracts", f"{summary['contract_id']}.json")), summary)
    core.append_event(project.root, "run.verified", {"run_id": run_id, "ok": ok,
                                                     "recorded": recorded, "recomputed": recomputed["value"]})
    return report
