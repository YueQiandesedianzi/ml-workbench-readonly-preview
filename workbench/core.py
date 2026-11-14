# -*- coding: utf-8 -*-
"""v0.2 核心：项目存储、数据检查、冻结切分、合同与有效候选榜单。

只依赖标准库；训练相关依赖留在 workbench/runner.py。
设计约束见 docs/v0.2-实施计划.md §4。
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import shutil
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = 1
ROLE_TARGET = "target"
ROLE_FEATURE = "feature"
ROLE_ID = "id"
ROLE_GROUP = "group"
ROLE_TIME = "time"
ROLE_IGNORE = "ignore"
ALL_ROLES = (ROLE_TARGET, ROLE_FEATURE, ROLE_ID, ROLE_GROUP, ROLE_TIME, ROLE_IGNORE)
FOLD_ROLES = {"train", "dev", "test"}
RUN_STATUSES = ("succeeded", "failed", "cancelled")


class WorkbenchError(Exception):
    """可直接展示给使用者的错误；`code` 为约定退出码。"""

    def __init__(self, message: str, code: int = 2) -> None:
        super().__init__(message)
        self.code = code


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def slugify(text: str, limit: int = 32) -> str:
    cleaned = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", "-", (text or "").strip()).strip("-")
    return (cleaned or "project")[:limit].lower()


def write_json(path: Path, payload: dict) -> None:
    """原子写 JSON：临时文件 + fsync + os.replace，读者永远看到完整文件。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    data = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def read_json(path: Path) -> dict:
    path = Path(path)
    if not path.is_file():
        raise WorkbenchError(f"文件不存在：{path.name}", 4)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise WorkbenchError(f"不是合法 JSON：{path.name}", 4) from exc


def append_event(project_root: Path, event_type: str, payload: dict) -> dict:
    """追加式事件：带 schema_version、序号与时间，便于 DSH 端实时投影。"""
    path = Path(project_root) / "events.jsonl"
    sequence = 0
    if path.is_file():
        with path.open("r", encoding="utf-8") as handle:
            sequence = sum(1 for line in handle if line.strip())
    event = {"schema_version": SCHEMA_VERSION, "seq": sequence + 1, "ts": utc_now(),
             "type": event_type, "payload": payload}
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(event, ensure_ascii=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    return event


@dataclass
class Project:
    root: Path
    manifest: dict

    @property
    def project_id(self) -> str:
        return self.manifest["project_id"]

    def path(self, *parts: str) -> Path:
        return self.root.joinpath(*parts)


def create_project(projects_root: str | Path, name: str, *, dataset_id: str | None = None) -> Project:
    root_base = Path(projects_root).expanduser().resolve()
    project_id = f"{slugify(name)}-{uuid.uuid4().hex[:8]}"
    root = root_base / project_id
    if root.exists():
        raise WorkbenchError(f"项目目录已存在：{root}", 2)
    for sub in ("data/raw", "data/splits", "contracts", "protocols", "runs", "modules", "deliverables"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "project_id": project_id,
        "name": name,
        "created_at": utc_now(),
        "profile": "generic-regression",
        "dataset_ids": [dataset_id] if dataset_id else [],
        "status": "created",
    }
    write_json(root / "project.json", manifest)
    append_event(root, "project.created", {"project_id": project_id, "name": name})
    return Project(root, manifest)


def open_project(path: str | Path) -> Project:
    root = Path(path).expanduser().resolve()
    manifest_path = root / "project.json"
    if not manifest_path.is_file():
        raise WorkbenchError(f"不是工作台项目（缺少 project.json）：{root}", 2)
    manifest = read_json(manifest_path)
    if manifest.get("schema_version") != SCHEMA_VERSION:
        raise WorkbenchError(f"项目 schema_version={manifest.get('schema_version')} 不受支持", 2)
    return Project(root, manifest)


def update_manifest(project: Project, **changes) -> dict:
    project.manifest.update(changes)
    project.manifest["updated_at"] = utc_now()
    write_json(project.root / "project.json", project.manifest)
    return project.manifest


# ------------------------- 数据检查 -------------------------

def _looks_numeric(values: list[str]) -> bool:
    seen = 0
    for value in values:
        if value is None or value.strip() == "":
            continue
        try:
            float(value)
        except ValueError:
            return False
        seen += 1
        if seen >= 50:
            break
    return seen > 0


def inspect_csv(csv_path: str | Path, roles: dict[str, str] | None = None) -> dict:
    """读取 CSV，推断列类型与角色，给出质量问题清单。不删除、不修复任何数据。"""
    path = Path(csv_path).expanduser().resolve()
    if not path.is_file():
        raise WorkbenchError(f"数据文件不存在：{path}", 2)
    roles = dict(roles or {})
    for column, role in roles.items():
        if role not in ALL_ROLES:
            raise WorkbenchError(f"列 {column} 的角色非法：{role}", 2)

    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise WorkbenchError("CSV 没有表头", 2)
        columns = list(reader.fieldnames)
        rows = list(reader)
    unknown_roles = [column for column in roles if column not in columns]
    if unknown_roles:
        raise WorkbenchError("角色声明引用了不存在的列：" + ", ".join(unknown_roles), 2)

    targets = [c for c in columns if roles.get(c) == ROLE_TARGET]
    if len(targets) != 1:
        raise WorkbenchError("首版要求且仅要求一个 target 列；当前：" + (", ".join(targets) or "无"), 2)
    target = targets[0]

    resolved = {c: roles.get(c, ROLE_FEATURE) for c in columns}
    types, quality = {}, []
    for column in columns:
        values = [row.get(column, "") for row in rows]
        missing = sum(1 for v in values if v is None or str(v).strip() == "")
        numeric = _looks_numeric(values)
        distinct = len({str(v).strip() for v in values if str(v).strip() != ""})
        types[column] = "numeric" if numeric else "categorical"
        if missing:
            quality.append({"severity": "warning", "code": "missing_values", "column": column,
                            "count": missing, "detail": f"{missing} 行缺失（占 {missing/max(1,len(rows)):.1%}）"})
        if distinct <= 1:
            quality.append({"severity": "warning", "code": "constant_column", "column": column,
                            "count": distinct, "detail": "取值恒定，作为特征没有信息量"})
        if not numeric and distinct > max(50, len(rows) // 2):
            quality.append({"severity": "info", "code": "high_cardinality", "column": column,
                            "count": distinct, "detail": "高基数类别列：需要显式编码策略，避免泄漏"})

    target_values, bad_target = [], 0
    for row in rows:
        raw = row.get(target, "")
        if raw is None or str(raw).strip() == "":
            bad_target += 1
            continue
        try:
            target_values.append(float(raw))
        except ValueError:
            bad_target += 1
    if bad_target:
        quality.append({"severity": "error", "code": "invalid_target", "column": target, "count": bad_target,
                        "detail": f"目标列有 {bad_target} 行缺失或无法解析为数值；不得静默删行，请先修数据或改目标"})

    duplicates = len(rows) - len({tuple(str(row.get(c, "")) for c in columns) for row in rows})
    if duplicates:
        quality.append({"severity": "warning", "code": "duplicate_rows", "column": None, "count": duplicates,
                        "detail": f"{duplicates} 行完全重复"})

    groups = [c for c in columns if resolved[c] == ROLE_GROUP]
    for column in groups:
        counts = {}
        for row in rows:
            counts[str(row.get(column, ""))] = counts.get(str(row.get(column, "")), 0) + 1
        if len(counts) < 2:
            quality.append({"severity": "error", "code": "insufficient_groups", "column": column, "count": len(counts),
                            "detail": "分组列取值少于 2 组，无法做分组切分"})
        elif min(counts.values()) < 2:
            quality.append({"severity": "warning", "code": "singleton_group", "column": column,
                            "count": sum(1 for v in counts.values() if v < 2),
                            "detail": "存在只有 1 行的组，分组评估会非常不稳定"})

    time_columns = [c for c in columns if resolved[c] == ROLE_TIME]
    if time_columns:
        quality.append({"severity": "error", "code": "time_dependent_unsupported", "column": time_columns[0],
                        "count": len(time_columns),
                        "detail": "检测到时间角色列：首版不支持时间验证，请移除时间角色或改用后续版本；不会静默改为随机划分"})

    return {
        "schema_version": SCHEMA_VERSION,
        "csv_path": str(path),
        "sha256": sha256_file(path),
        "row_count": len(rows),
        "columns": types,
        "roles": resolved,
        "target": target,
        "group_columns": groups,
        "time_columns": time_columns,
        "quality": quality,
        "blocking": [item for item in quality if item["severity"] == "error"],
    }


def register_dataset(project: Project, csv_path: str | Path, roles: dict[str, str] | None = None) -> dict:
    """把原始数据只读复制进项目，登记 dataset_id 与版本哈希。"""
    report = inspect_csv(csv_path, roles)
    if report["blocking"]:
        detail = "；".join(item["detail"] for item in report["blocking"])
        raise WorkbenchError("数据存在阻断性问题，拒绝登记：" + detail, 2)
    dataset_id = f"ds-{report['sha256'][:12]}"
    target_path = project.path("data", "raw", f"{dataset_id}.csv")
    if not target_path.exists():
        shutil.copy2(report["csv_path"], target_path)
    elif sha256_file(target_path) != report["sha256"]:
        raise WorkbenchError("已存在的原始副本与本次数据哈希不一致，拒绝覆盖", 2)
    record = {
        "schema_version": SCHEMA_VERSION,
        "dataset_id": dataset_id,
        "registered_at": utc_now(),
        "source_name": Path(report["csv_path"]).name,
        "raw_path": f"data/raw/{dataset_id}.csv",
        "row_count": report["row_count"],
        "columns": report["columns"],
        "roles": report["roles"],
        "target": report["target"],
        "group_columns": report["group_columns"],
        "time_columns": report["time_columns"],
        "quality": report["quality"],
        "sha256": report["sha256"],
    }
    write_json(project.path("data", "datasets", f"{dataset_id}.json"), record)
    if dataset_id not in project.manifest.get("dataset_ids", []):
        update_manifest(project, dataset_ids=sorted({*project.manifest.get("dataset_ids", []), dataset_id}),
                        status="dataset_registered", active_dataset_id=dataset_id)
    append_event(project.root, "dataset.registered",
                 {"dataset_id": dataset_id, "sha256": report["sha256"], "row_count": report["row_count"]})
    return record


def load_dataset(project: Project, dataset_id: str) -> dict:
    return read_json(project.path("data", "datasets", f"{dataset_id}.json"))


def dataset_rows(project: Project, dataset: dict) -> list[dict]:
    with (project.root / dataset["raw_path"]).open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


# ------------------------- 冻结切分 -------------------------

def freeze_split(project: Project, dataset: dict, *, strategy: str, contract_id: str = "pending",
                 seed: int = 42, folds: int = 5, dev_ratio: float = 0.2, test_ratio: float = 0.2) -> dict:
    """冻结 IID 或分组切分；写入协议与逐行分配，二者都不可被后续运行改写。"""
    if strategy not in ("iid", "group"):
        raise WorkbenchError("首版仅支持 iid 与 group 两种切分", 2)
    if not 0.0 <= dev_ratio < 1.0 or not 0.0 <= test_ratio < 1.0 or dev_ratio + test_ratio >= 1.0:
        raise WorkbenchError("dev_ratio + test_ratio 必须小于 1", 2)
    if folds < 2:
        raise WorkbenchError("folds 至少为 2", 2)

    rows = dataset_rows(project, dataset)
    if not rows:
        raise WorkbenchError("数据集为空", 2)
    row_ids = [f"row-{index:05d}" for index in range(len(rows))]
    group_column = dataset["group_columns"][0] if dataset["group_columns"] else None
    if strategy == "group" and not group_column:
        raise WorkbenchError("分组切分需要先声明 group 角色列", 2)

    import random  # 局部导入，保持核心模块轻量
    rng = random.Random(seed)

    if strategy == "iid":
        order = row_ids[:]
        rng.shuffle(order)
        total = len(order)
        test_count = int(round(total * test_ratio))
        dev_count = int(round(total * dev_ratio))
        assignment = {}
        for index, row_id in enumerate(order):
            assignment[row_id] = "test" if index < test_count else ("dev" if index < test_count + dev_count else "train")
        groups = {row_id: None for row_id in row_ids}
    else:
        by_group: dict[str, list[str]] = {}
        for row, row_id in zip(rows, row_ids):
            by_group.setdefault(str(row[group_column]), []).append(row_id)
        group_names = sorted(by_group)
        rng.shuffle(group_names)
        total_groups = len(group_names)
        test_groups = int(round(total_groups * test_ratio))
        dev_groups = int(round(total_groups * dev_ratio))
        assignment, groups = {}, {}
        for index, group in enumerate(group_names):
            role = "test" if index < test_groups else ("dev" if index < test_groups + dev_groups else "train")
            for row_id in by_group[group]:
                assignment[row_id] = role
                groups[row_id] = group

    for role in FOLD_ROLES:
        if not any(value == role for value in assignment.values()):
            raise WorkbenchError(f"切分后 {role} 角色为空，请调整比例或分组列", 2)
    if strategy == "group":
        crossing = {}
        for row_id, group in groups.items():
            crossing.setdefault(group, set()).add(assignment[row_id])
        leaked = [group for group, roles in crossing.items() if len(roles) > 1]
        if leaked:
            raise WorkbenchError("分组泄漏：同一组出现在多个角色中（" + ", ".join(leaked[:3]) + "）", 2)

    protocol_id = f"proto-{uuid.uuid4().hex[:10]}"
    protocol = {
        "schema_version": SCHEMA_VERSION,
        "protocol_id": protocol_id,
        "dataset_id": dataset["dataset_id"],
        "contract_id": contract_id,
        "created_at": utc_now(),
        "strategy": strategy,
        "seed": seed,
        "folds": folds,
        "dev_ratio": dev_ratio,
        "test_ratio": test_ratio,
        "group_column": group_column,
        "roles": {role: sum(1 for value in assignment.values() if value == role) for role in FOLD_ROLES},
        "row_count": len(row_ids),
        "status": "FROZEN",
    }
    protocol["content_sha256"] = sha256_bytes(json.dumps(
        {k: v for k, v in protocol.items() if k != "content_sha256"}, ensure_ascii=False, sort_keys=True).encode("utf-8"))

    split_dir = project.path("data", "splits", protocol_id)
    split_dir.mkdir(parents=True, exist_ok=True)
    write_json(project.path("protocols", f"{protocol_id}.json"), protocol)
    with (split_dir / "split_assignments.csv").open("w", encoding="utf-8", newline="\n") as handle:
        writer = csv.writer(handle)
        writer.writerow(["row_id", "group_id", "role"])
        for row_id in row_ids:
            writer.writerow([row_id, groups[row_id] or "", assignment[row_id]])

    append_event(project.root, "protocol.frozen",
                 {"protocol_id": protocol_id, "dataset_id": dataset["dataset_id"], "strategy": strategy,
                  "roles": protocol["roles"], "content_sha256": protocol["content_sha256"]})
    update_manifest(project, status="split_frozen", active_protocol_id=protocol_id)
    return protocol


def load_assignments(project: Project, protocol_id: str) -> dict[str, str]:
    path = project.path("data", "splits", protocol_id, "split_assignments.csv")
    if not path.is_file():
        raise WorkbenchError(f"协议 {protocol_id} 没有切分分配文件", 4)
    with path.open("r", encoding="utf-8", newline="") as handle:
        return {row["row_id"]: row["role"] for row in csv.DictReader(handle)}


def load_protocol(project: Project, protocol_id: str) -> dict:
    return read_json(project.path("protocols", f"{protocol_id}.json"))


# ------------------------- 合同（提出 / 批准） -------------------------

CONTRACT_FIELDS = ("dataset_id", "target", "primary_metric", "direction", "metric_version",
                   "budget", "executor", "protocol_id", "module_policy", "stop_criteria")


def propose_contract(project: Project, payload: dict) -> dict:
    """提出合同：内容寻址 + 不可覆盖；同一内容重复提出返回既有合同。"""
    missing = [field for field in CONTRACT_FIELDS if field not in payload]
    if missing:
        raise WorkbenchError("合同缺少字段：" + ", ".join(missing), 2)
    budget = payload.get("budget") or {}
    for key in ("max_runs", "wall_clock_minutes", "max_parallel"):
        if key not in budget:
            raise WorkbenchError(f"预算缺少 {key}", 2)
    if payload.get("direction") not in ("minimize", "maximize"):
        raise WorkbenchError("合同 direction 必须是 minimize 或 maximize", 2)
    from . import metrics as metrics_module  # 延迟导入避免循环

    definition = metrics_module.spec(payload["primary_metric"])
    if definition.direction != payload["direction"]:
        raise WorkbenchError(
            f"指标方向与注册表不一致：{payload['primary_metric']} 应为 {definition.direction}", 2)
    if payload["metric_version"] != definition.metric_version:
        raise WorkbenchError(f"metric_version 与注册表不一致：应为 {definition.metric_version}", 2)
    stop = payload.get("stop_criteria") or {}
    if "target_value" not in stop:
        raise WorkbenchError("停止准则必须显式声明 target_value（可为 null，表示只受预算约束）", 2)

    content = {field: payload[field] for field in CONTRACT_FIELDS}
    content_sha256 = sha256_bytes(json.dumps(content, ensure_ascii=False, sort_keys=True).encode("utf-8"))
    contract_id = f"contract-{content_sha256[:12]}"
    path = project.path("contracts", f"{contract_id}.json")
    if path.is_file():
        return read_json(path)
    contract = {"schema_version": SCHEMA_VERSION, "contract_id": contract_id, "created_at": utc_now(),
                "content_sha256": content_sha256, "status": "proposed",
                "approved_by": None, "approved_at": None, **content}
    write_json(path, contract)
    append_event(project.root, "contract.proposed",
                 {"contract_id": contract_id, "content_sha256": content_sha256,
                  "primary_metric": contract["primary_metric"], "direction": contract["direction"]})
    update_manifest(project, status="contract_proposed", active_contract_id=contract_id)
    return contract


def approve_contract(project: Project, contract_id: str, *, approver: str, approve: bool = True,
                     note: str = "", snapshot: bool = True) -> dict:
    """批准或驳回：记录批准人、时间、合同内容哈希与（可选）真实代码快照。"""
    if not approver or not approver.strip():
        raise WorkbenchError("批准人不能为空（关键节点必须由人确认）", 2)
    path = project.path("contracts", f"{contract_id}.json")
    contract = read_json(path)
    if contract.get("content_sha256") != sha256_bytes(json.dumps(
            {field: contract[field] for field in CONTRACT_FIELDS}, ensure_ascii=False, sort_keys=True).encode("utf-8")):
        raise WorkbenchError("合同内容与登记哈希不一致，拒绝批准", 2)
    contract.update({
        "status": "approved" if approve else "rejected",
        "approved_by": approver.strip(),
        "approved_at": utc_now(),
        "approval_note": note,
        "approval_scope": {"max_runs": contract["budget"]["max_runs"],
                           "wall_clock_minutes": contract["budget"]["wall_clock_minutes"]},
    })
    if snapshot:
        contract["source_snapshot_at_approval"] = source_snapshot()
    write_json(path, contract)
    append_event(project.root, "contract.approved" if approve else "contract.rejected",
                 {"contract_id": contract_id, "by": contract["approved_by"],
                  "content_sha256": contract["content_sha256"], "note": note})
    update_manifest(project, status="contract_approved" if approve else "contract_rejected")
    return contract


def require_approved(project: Project, contract_id: str) -> dict:
    contract = read_json(project.path("contracts", f"{contract_id}.json"))
    if contract.get("status") != "approved":
        raise WorkbenchError(f"合同 {contract_id} 尚未批准，拒绝执行", 2)
    return contract


def source_snapshot() -> dict:
    """真实源码快照：工作台包内文件的哈希；在 Git 仓库中额外记录提交与脏状态。"""
    package_root = Path(__file__).resolve().parent
    files = {}
    for path in sorted(package_root.rglob("*.py")):
        files[path.relative_to(package_root).as_posix()] = sha256_file(path)
    combined = sha256_bytes(json.dumps(files, sort_keys=True).encode("utf-8"))
    snapshot = {"kind": "workbench-package", "file_count": len(files), "files": files,
                "combined_sha256": combined, "captured_at": utc_now()}
    repo_root = package_root.parent
    if (repo_root / ".git").is_dir():
        import subprocess
        try:
            commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo_root, capture_output=True,
                                    text=True, encoding="utf-8", timeout=20).stdout.strip()
            dirty = subprocess.run(["git", "status", "--porcelain"], cwd=repo_root, capture_output=True,
                                   text=True, encoding="utf-8", timeout=20).stdout.strip()
            snapshot["git"] = {"commit": commit or None, "dirty": bool(dirty),
                               "dirty_files": len([line for line in dirty.splitlines() if line.strip()])}
        except (OSError, subprocess.SubprocessError):
            snapshot["git"] = {"commit": None, "dirty": None, "note": "git 调用失败"}
    return snapshot
