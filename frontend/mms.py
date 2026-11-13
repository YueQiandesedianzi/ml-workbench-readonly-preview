# -*- coding: utf-8 -*-
"""MMS 项目门禁的只读适配层（纯标准库）。

职责边界：
  · 只读取一个 materials-modeling-skills 项目目录中的 canonical 工件；
  · 只调用快照自带的校验脚本，不实现第二套门禁规则；
  · 不写入项目目录、不修改工件、不生成“通过”结论；
  · 所有对外字段都使用相对路径与哈希，不泄露本机绝对路径。

上游政策源：integrations/materials-modeling-skills/AGENTS.md
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INTEGRATION = ROOT / "integrations" / "materials-modeling-skills"
SCRIPTS = INTEGRATION / "scripts"

MAX_JSON_BYTES = 512 * 1024
MAX_ARTIFACT_BYTES = 2 * 1024 * 1024
MAX_VALIDATOR_OUTPUT = 2000
MAX_DECISIONS = 50
MAX_CSV_ROWS = 50
VALIDATOR_TIMEOUT = 20

# AGENTS.md「Canonical Artifacts」列出的探索/交付核心工件。
CANONICAL_ARTIFACTS = (
    "planning/research_manifest.json",
    "planning/session_config.json",
    "planning/decisions.jsonl",
    "data/registry/sample_registry.csv",
    "data/registry/lineage_graph.json",
    "planning/validation/split_protocol.json",
    "planning/validation/split_assignments.csv",
    "data/features/feature_manifest.json",
    "planning/model_execution_contract.json",
    "results/validation/benchmark_summary.json",
    "results/external_validation/external_validation_summary.json",
    "results/frozen/frozen_numbers.json",
    "claims/claim_evidence_matrix.json",
    "claims/mechanism_claim_audit.md",
)

GATES = ("R0", "R1", "R2", "R3", "R4", "R4.5", "R5", "R5.5", "R6", "R7", "R8", "R9", "R10", "R11")

GATE_TITLES = {
    "R0": "选题价值", "R1": "研究设计锁定", "R2": "数据谱系就绪", "R3": "验证协议冻结",
    "R4": "特征模式就绪", "R4.5": "执行合同就绪", "R5": "方法筛选", "R5.5": "人类选择方法",
    "R6": "代码与运行审查", "R7": "内部验证通过", "R8": "外部验证判定", "R9": "下一批实验批准",
    "R10": "claim 冻结", "R11": "终审通过",
}

CANONICAL_SET = frozenset(CANONICAL_ARTIFACTS)


class MmsError(Exception):
    """可以向界面展示的、已清洗的错误。"""


def _digest(path: Path) -> dict:
    h = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            h.update(chunk)
            size += len(chunk)
    return {"sha256": h.hexdigest(), "bytes": size}


def _sanitize(text: str, root: Path | None = None) -> str:
    """去掉可能的绝对路径与 traceback 片段，并限制长度。"""
    if not text:
        return ""
    cleaned = str(text)
    if root is not None:
        cleaned = cleaned.replace(str(root), "<project>")
    cleaned = cleaned.replace(str(ROOT), "<workbench>")
    cleaned = re.sub(r"Traceback \(most recent call last\):.*", "[traceback omitted]", cleaned, flags=re.S)
    cleaned = re.sub(r"[A-Za-z]:\\[^\s'\"]+", "<path>", cleaned)
    cleaned = cleaned.replace("\x00", " ")
    return cleaned.strip()[:MAX_VALIDATOR_OUTPUT]


def resolve_project(raw: str | None) -> Path | None:
    """把配置值解析为真实项目目录；空值表示未配置。"""
    if raw is None:
        return None
    value = str(raw).strip()
    if not value:
        return None
    try:
        root = Path(value).expanduser().resolve(strict=True)
    except (OSError, RuntimeError):
        raise MmsError("配置的 MMS 项目目录不存在或不可访问。")
    if not root.is_dir():
        raise MmsError("配置的 MMS 项目目录不是目录。")
    if root == ROOT:
        raise MmsError("MMS 项目目录不能是工作台自身。")
    return root


def _inside(root: Path, candidate: Path) -> bool:
    try:
        candidate.resolve(strict=True).relative_to(root)
        return True
    except (OSError, RuntimeError, ValueError):
        return False


def _read_json(path: Path) -> dict:
    if path.stat().st_size > MAX_JSON_BYTES:
        raise MmsError("工件超过只读预览的大小上限。")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise MmsError("工件不是合法 JSON：" + path.name) from exc
    if not isinstance(data, dict):
        raise MmsError("该工件的顶层结构不是对象，无法按 manifest 呈现。")
    return data


def _read_manifest(root: Path) -> dict | None:
    path = root / "planning" / "research_manifest.json"
    if not path.is_file():
        return None
    return _read_json(path)


def _artifact_allowlist(manifest: dict | None) -> set[str]:
    allowed = set(CANONICAL_SET)
    if manifest:
        declared = manifest.get("artifacts")
        if isinstance(declared, dict):
            for value in declared.values():
                if isinstance(value, str):
                    normalized = value.replace("\\", "/").strip()
                    if normalized and not normalized.startswith("/") and ".." not in Path(normalized).parts:
                        allowed.add(normalized)
    return allowed


def artifact_path(root: Path, name: str, manifest: dict | None = None) -> Path:
    """仅解析白名单内的项目内普通文件；拒绝穿越、符号链接与绝对路径。"""
    normalized = str(name or "").replace("\\", "/").strip()
    if not normalized or normalized.startswith("/") or ".." in Path(normalized).parts:
        raise MmsError("未登记的工件名。")
    if Path(normalized).is_absolute() or ":" in normalized:
        raise MmsError("未登记的工件名。")
    if normalized not in _artifact_allowlist(manifest):
        raise MmsError("未登记的工件名。")
    path = root / normalized
    if not _inside(root, path):
        raise MmsError("未登记的工件名。")
    if path.is_symlink() or not path.is_file():
        raise MmsError("工件不存在或不是普通文件。")
    if path.stat().st_size > MAX_ARTIFACT_BYTES:
        raise MmsError("工件超过只读预览的大小上限。")
    return path


def artifact_view(root: Path, name: str) -> dict:
    manifest = _read_manifest(root)
    path = artifact_path(root, name, manifest)
    digest = _digest(path)
    relative = path.relative_to(root).as_posix()
    suffix = path.suffix.lower()
    view = {"name": relative, **digest}
    if suffix == ".json":
        view["kind"] = "json"
        view["content"] = _read_json(path)
    elif suffix == ".jsonl":
        view["kind"] = "jsonl"
        view["content"] = _read_jsonl(path, limit=MAX_DECISIONS)
    elif suffix == ".csv":
        view["kind"] = "csv"
        view["content"] = _read_csv(path, limit=MAX_CSV_ROWS)
        view["truncated"] = view["content"].get("truncated", False)
    else:
        view["kind"] = "text"
        view["content"] = _sanitize(path.read_text(encoding="utf-8", errors="replace")[:20000], root)
    return view


def _read_jsonl(path: Path, limit: int = MAX_DECISIONS) -> list:
    rows = []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise MmsError("读取 JSONL 工件失败：" + path.name) from exc
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except ValueError:
            rows.append({"error": "该行不是合法 JSON"})
        if len(rows) >= limit:
            break
    return rows


def _read_csv(path: Path, limit: int = MAX_CSV_ROWS) -> dict:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise MmsError("读取 CSV 工件失败：" + path.name) from exc
    reader = csv.DictReader(io.StringIO(text))
    rows = []
    total = 0
    for row in reader:
        total += 1
        if len(rows) < limit:
            rows.append(row)
    return {"columns": list(reader.fieldnames or []), "rows": rows, "total_rows": total, "truncated": total > len(rows)}


def _run_script(script: Path, args: list[str], cwd: Path) -> dict:
    if not script.is_file():
        return {"ok": False, "output": "校验脚本缺失：" + script.name}
    env = {"PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    try:
        proc = subprocess.run(
            [sys.executable, "-B", str(script), *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=VALIDATOR_TIMEOUT,
            env={**os.environ, **env},
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "output": "校验脚本超时。"}
    except OSError:
        return {"ok": False, "output": "无法启动校验脚本。"}
    output = (proc.stdout or "") + (proc.stderr or "")
    return {"ok": proc.returncode == 0, "output": _sanitize(output, cwd), "exit_code": proc.returncode}


def run_validators(root: Path, manifest: dict | None, contract: dict | None) -> list[dict]:
    """只运行快照自带的三个校验脚本；缺失的输入不伪造结果。"""
    results = []
    if manifest is not None:
        results.append({"name": "research_manifest", **_run_script(SCRIPTS / "validate_research_manifest.py", ["planning/research_manifest.json"], root)})
    else:
        results.append({"name": "research_manifest", "ok": False, "output": "缺少 planning/research_manifest.json。"})

    contract_path = root / "planning" / "model_execution_contract.json"
    if contract is not None and contract_path.is_file():
        results.append({"name": "model_execution_contract", **_run_script(
            SCRIPTS / "validate_model_execution_contract.py", ["planning/model_execution_contract.json", "--root", "."], root)})
    elif contract is not None:
        results.append({"name": "model_execution_contract", "ok": False, "output": "合同文件缺失。"})

    if contract and isinstance(contract.get("group_keys"), list) and contract["group_keys"]:
        assignments = str(contract.get("split_assignments") or "")
        if assignments and (root / assignments).is_file():
            args = [assignments]
            for key in contract["group_keys"]:
                args.extend(["--group-key", str(key)])
            results.append({"name": "group_leakage", **_run_script(SCRIPTS / "check_group_leakage.py", args, root)})
        else:
            results.append({"name": "group_leakage", "ok": False, "output": "切分分配文件缺失，未执行分组泄漏校验。"})
    return results


def _gate_board(manifest: dict | None) -> dict:
    current = (manifest or {}).get("current_gate")
    if current not in GATES:
        return {"current": None, "items": [], "note": "manifest 未声明有效门禁。"}
    index = GATES.index(current)
    items = []
    for position, gate in enumerate(GATES):
        state = "crossed" if position < index else ("current" if position == index else "pending")
        items.append({
            "gate": gate,
            "title": GATE_TITLES[gate],
            "state": state,
            "label": {"crossed": "已越过（据 current_gate 推断）", "current": "当前门禁", "pending": "未到达"}[state],
        })
    return {
        "current": current,
        "items": items,
        "note": "门禁位置由 research_manifest.current_gate 推断，不等于已验收；验收结论以工件与校验输出为准。",
    }


def project_view(root: Path) -> dict:
    manifest = _read_manifest(root)
    contract = None
    contract_path = root / "planning" / "model_execution_contract.json"
    if contract_path.is_file():
        try:
            contract = _read_json(contract_path)
        except MmsError:
            contract = None

    artifacts = []
    declared = _artifact_allowlist(manifest)
    for name in sorted(declared):
        path = root / name
        exists = path.is_file() and _inside(root, path) and not path.is_symlink()
        entry = {"name": name, "exists": exists}
        if exists:
            try:
                entry.update(_digest(path))
            except OSError:
                entry["exists"] = False
        artifacts.append(entry)

    protocol = None
    protocol_path = root / "planning" / "validation" / "split_protocol.json"
    if protocol_path.is_file():
        try:
            raw = _read_json(protocol_path)
            protocol = {
                "protocol_id": raw.get("protocol_id"),
                "inference_target": raw.get("inference_target"),
                "status": raw.get("status"),
                "protocol_hash": raw.get("protocol_hash"),
                "outer_strategy": (raw.get("outer_split") or {}).get("strategy"),
                "group_keys": (raw.get("outer_split") or {}).get("group_keys"),
                "pipeline_scope": raw.get("pipeline_scope"),
            }
        except MmsError:
            protocol = {"error": "split_protocol.json 无法解析"}

    decisions = []
    decisions_path = root / "planning" / "decisions.jsonl"
    if decisions_path.is_file() and decisions_path.stat().st_size <= MAX_ARTIFACT_BYTES:
        for row in _read_jsonl(decisions_path, limit=MAX_DECISIONS):
            if isinstance(row, dict):
                decisions.append({
                    "ts": row.get("ts") or row.get("timestamp"),
                    "actor": row.get("actor") or row.get("by"),
                    "decision": row.get("decision") or row.get("action"),
                    "reason": row.get("reason"),
                })

    allowed = (manifest or {}).get("allowed") if isinstance((manifest or {}).get("allowed"), dict) else {}
    next_action = (manifest or {}).get("next_action") if isinstance((manifest or {}).get("next_action"), dict) else None
    blockers = (manifest or {}).get("blockers") if isinstance((manifest or {}).get("blockers"), list) else []

    return {
        "configured": True,
        "project": root.name,
        "source": "research_manifest.json 与项目内 canonical 工件",
        "manifest": {
            "present": manifest is not None,
            "project_id": (manifest or {}).get("project_id"),
            "domain_profile": (manifest or {}).get("domain_profile"),
            "mode": (manifest or {}).get("mode"),
            "current_gate": (manifest or {}).get("current_gate"),
            "status": (manifest or {}).get("status"),
            "inference_target": (manifest or {}).get("inference_target"),
            "updated_at": (manifest or {}).get("updated_at"),
        },
        "gates": _gate_board(manifest),
        "allowed": {key: bool(value) for key, value in allowed.items()},
        "blockers": [_sanitize(str(item), root) for item in blockers[:20]],
        "next_action": None if not next_action else {
            "owner": next_action.get("owner"),
            "skill": next_action.get("skill"),
            "reason": _sanitize(str(next_action.get("reason") or ""), root),
        },
        "protocol": protocol,
        "contract": None if contract is None else {
            "contract_id": contract.get("contract_id"),
            "protocol_id": contract.get("protocol_id"),
            "feature_set_id": contract.get("feature_set_id"),
            "task_type": contract.get("task_type"),
            "status": contract.get("status"),
            "group_keys": contract.get("group_keys"),
            "split_assignments": contract.get("split_assignments"),
            "allowed_model_families": contract.get("allowed_model_families"),
            "forbidden_operations": contract.get("forbidden_operations"),
        },
        "artifacts": artifacts,
        "decisions": decisions,
        "validators": run_validators(root, manifest, contract),
        "readonly": True,
    }
