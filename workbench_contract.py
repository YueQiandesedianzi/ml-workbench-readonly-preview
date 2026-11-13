# -*- coding: utf-8 -*-
"""冻结契约适配层（纯标准库）：让原型在 MMS 合同约束下切分与留痕。

设计原则：
  · 有合同才启用：不传 `--contract` 时原型行为与既有基线完全一致；
  · 训练前先跑快照自带的分组泄漏校验，校验失败直接拒绝运行；
  · 切分只来自冻结的 split_assignments.csv，原型不再自行随机切分；
  · 事件中只记录标识与哈希（contract_id / protocol_hash / assignments 哈希）。

上游政策源：integrations/materials-modeling-skills/AGENTS.md
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

REQUIRED_CONTRACT_FIELDS = (
    "contract_id", "protocol_id", "feature_set_id", "task_type", "targets",
    "row_id", "split_assignments", "group_keys", "forbidden_operations",
    "required_outputs", "status",
)
TRAIN_HINTS = ("train",)
EVAL_HINTS = ("test", "holdout", "blind", "external", "valid")


class ContractError(Exception):
    """契约缺失、不一致或校验失败；信息可直接打印给使用者。"""


def mms_scripts_dir() -> Path:
    """定位 vendor 快照的脚本目录；测试可通过环境变量指向真实快照。"""
    override = os.environ.get("WORKBENCH_MMS_ROOT")
    base = Path(override).expanduser().resolve() if override else Path(__file__).resolve().parent / "integrations" / "materials-modeling-skills"
    return base / "scripts"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_contract(contract_path: str | Path, root: str | Path | None = None) -> dict:
    path = Path(contract_path).expanduser()
    if not path.is_absolute():
        path = (Path.cwd() / path).resolve()
    if not path.is_file():
        raise ContractError(f"合同文件不存在：{path.name}")
    try:
        contract = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ContractError(f"合同不是合法 JSON：{path.name}") from exc
    if not isinstance(contract, dict):
        raise ContractError("合同的顶层结构必须是对象。")
    missing = [key for key in REQUIRED_CONTRACT_FIELDS if key not in contract]
    if missing:
        raise ContractError("合同缺少必需字段：" + ", ".join(missing))
    if contract.get("status") != "READY":
        raise ContractError(f"合同状态不是 READY：{contract.get('status')!r}；冻结后才能运行。")
    project_root = Path(root).expanduser().resolve() if root else path.parent.parent
    if not project_root.is_dir():
        raise ContractError("合同所属项目根目录不存在。")
    contract["_path"] = str(path)
    contract["_root"] = str(project_root)
    return contract


def assignments_path(contract: dict) -> Path:
    relative = str(contract.get("split_assignments") or "").replace("\\", "/").strip()
    if not relative or relative.startswith("/") or ".." in Path(relative).parts:
        raise ContractError("合同中的 split_assignments 必须是项目内的相对路径。")
    path = Path(contract["_root"]) / relative
    if not path.is_file():
        raise ContractError(f"冻结的切分分配不存在：{relative}")
    return path


def check_group_leakage(contract: dict) -> dict:
    """调用快照自带脚本；失败即拒绝运行，不返回“通过”。"""
    assignments = assignments_path(contract)
    script = mms_scripts_dir() / "check_group_leakage.py"
    if not script.is_file():
        raise ContractError("缺少分组泄漏校验脚本；请确认 integrations 快照完整。")
    argv = [sys.executable, "-B", str(script), str(assignments)]
    for key in contract.get("group_keys") or []:
        argv.extend(["--group-key", str(key)])
    role_column = contract.get("outer_role_column") or "outer_role"
    argv.extend(["--role-column", str(role_column)])
    proc = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
                          env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"})
    output = ((proc.stdout or "") + (proc.stderr or "")).strip()
    if proc.returncode != 0:
        raise ContractError("分组泄漏校验未通过，已拒绝运行：\n" + _sanitize(output, contract))
    return {"ok": True, "output": _sanitize(output, contract)}


def _sanitize(text: str, contract: dict) -> str:
    cleaned = text.replace(contract["_root"], "<project>").replace(contract["_path"], "<contract>")
    return cleaned.strip()[:2000]


def load_assignments(contract: dict) -> dict:
    path = assignments_path(contract)
    role_column = contract.get("outer_role_column") or "outer_role"
    row_column = str(contract.get("row_id") or "row_id")
    group_keys = [str(key) for key in contract.get("group_keys") or []]
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        columns = set(reader.fieldnames or [])
        for required in [row_column, role_column, *group_keys]:
            if required not in columns:
                raise ContractError(f"切分分配缺少列：{required}")
        rows = list(reader)
    if not rows:
        raise ContractError("切分分配为空。")
    return {
        "path": path,
        "row_column": row_column,
        "role_column": role_column,
        "group_keys": group_keys,
        "rows": rows,
        "roles": {row[row_column]: row[role_column] for row in rows},
    }


def frozen_split(assignments: dict, row_ids: list[str]) -> tuple[list[int], list[int]]:
    """按冻结的角色把行分成训练/评估索引；缺失或未覆盖即报错。"""
    roles = assignments["roles"]
    train, evaluate, unknown = [], [], []
    for index, row_id in enumerate(row_ids):
        role = roles.get(row_id)
        if role is None:
            unknown.append(row_id)
            continue
        lowered = role.lower()
        if any(hint in lowered for hint in TRAIN_HINTS):
            train.append(index)
        elif any(hint in lowered for hint in EVAL_HINTS):
            evaluate.append(index)
    if unknown:
        raise ContractError(f"切分分配未覆盖 {len(unknown)} 行，例如 {unknown[0]}；不得临时随机切分补齐。")
    if not train or not evaluate:
        raise ContractError("冻结切分必须同时包含训练角色与评估角色。")
    return train, evaluate


def contract_stamp(contract: dict) -> dict:
    """写入事件的最小合同留痕。"""
    stamp = {
        "contract_id": contract.get("contract_id"),
        "protocol_id": contract.get("protocol_id"),
        "feature_set_id": contract.get("feature_set_id"),
        "split_assignments": str(contract.get("split_assignments")),
        "split_assignments_sha256": sha256_file(assignments_path(contract))[:16],
    }
    protocol_file = Path(contract["_root"]) / "planning" / "validation" / "split_protocol.json"
    if protocol_file.is_file():
        try:
            protocol = json.loads(protocol_file.read_text(encoding="utf-8"))
            stamp["inference_target"] = protocol.get("inference_target")
            stamp["protocol_hash"] = protocol.get("protocol_hash") or sha256_file(protocol_file)[:16]
        except ValueError:
            stamp["protocol_hash"] = sha256_file(protocol_file)[:16]
    return stamp


def prepare(contract_path: str | Path | None, root: str | Path | None = None) -> dict | None:
    """一次性完成：加载合同 → 校验分组泄漏 → 读取分配。"""
    if contract_path is None:
        return None
    print("[contract] 冻结契约模式：训练前先校验分组泄漏。", flush=True)
    contract = load_contract(contract_path, root)
    result = check_group_leakage(contract)
    print("[contract] " + result["output"].splitlines()[-1], flush=True)
    assignments = load_assignments(contract)
    contract["_assignments"] = assignments
    contract["_stamp"] = contract_stamp(contract)
    print(f"[contract] 合同 {contract['contract_id']} · 协议 {contract.get('protocol_id')} · "
          f"分配 {assignments['path'].name}（{len(assignments['rows'])} 行）", flush=True)
    return contract
