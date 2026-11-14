# -*- coding: utf-8 -*-
"""冻结契约适配层（纯标准库）：让原型在 MMS 合同约束下切分与留痕。
另有阶段 3.1 的写回 CLI（`record-decision` / `rollback`），默认 dry-run、需显式 `--apply`。

设计原则：
  · 有合同才启用：不传 `--contract` 时原型行为与既有基线完全一致；
  · 训练前先跑快照自带的分组泄漏校验，校验失败直接拒绝运行；
  · 切分只来自冻结的 split_assignments.csv，原型不再自行随机切分；
  · 事件中只记录标识与哈希（contract_id / protocol_hash / assignments 哈希）；
  · 写回只追加、只记录人类决定，不判定门禁、不代写理由、不原地改写历史工件。

上游政策源：integrations/materials-modeling-skills/AGENTS.md
写回设计见：docs/方案-阶段3-写回.md
"""
from __future__ import annotations

import argparse
import csv
import getpass
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

REQUIRED_CONTRACT_FIELDS = (
    "contract_id", "protocol_id", "feature_set_id", "task_type", "targets",
    "row_id", "split_assignments", "group_keys", "forbidden_operations",
    "required_outputs", "status",
)
TRAIN_HINTS = ("train",)
EVAL_HINTS = ("test", "holdout", "blind", "external", "valid")

# ------------------------- 阶段 3.1：写回常量 -------------------------

WORKBENCH_NAME = "ml-workbench"
WORKBENCH_VERSION = "v0.1.0-readonly-preview"
DECISIONS_REL = "planning/decisions.jsonl"
MANIFEST_REL = "planning/research_manifest.json"
AUDIT_REL = ".workbench-audit.jsonl"
BACKUP_DIR_REL = ".workbench-backups"
LOCK_REL = ".workbench.lock"
ALLOWED_ACTIONS = ("continue", "redirect", "stop", "change_plan", "allocate_resources")
ACTOR_PATTERN = re.compile(r"^(human|researcher)[-_].+$")
MAX_REASON_CHARS = 2000
MAX_RECORD_BYTES = 4096
LOCK_STALE_SECONDS = 600
BACKUP_KEEP = 20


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


# ==================== 阶段 3.1：写回（默认 dry-run） ====================

class WritebackError(Exception):
    """写回失败；`code` 为约定的退出码：2 校验、3 锁、4 其他。"""

    def __init__(self, message: str, code: int = 2) -> None:
        super().__init__(message)
        self.code = code


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _os_user() -> str:
    try:
        return getpass.getuser()
    except Exception:  # 某些环境下没有可用用户名
        return os.environ.get("USERNAME") or os.environ.get("USER") or "unknown"


def resolve_write_project(raw: str | Path) -> Path:
    """写回目标必须是显式给出、含 research_manifest.json 的真实目录。"""
    if raw is None or not str(raw).strip():
        raise WritebackError("必须显式提供 --project <MMS 项目目录>。", 2)
    try:
        root = Path(raw).expanduser().resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise WritebackError(f"项目目录不可访问：{exc}", 2) from exc
    if not root.is_dir():
        raise WritebackError("--project 必须是目录。", 2)
    if not (root / MANIFEST_REL).is_file():
        raise WritebackError(f"项目目录缺少 {MANIFEST_REL}，拒绝写回。", 2)
    return root


def _target_path(root: Path, relative: str) -> Path:
    """只允许白名单内的项目内相对路径，拒绝穿越、绝对路径与符号链接。"""
    if relative not in (DECISIONS_REL,):
        raise WritebackError(f"未登记的写回目标：{relative}", 2)
    candidate = root / relative
    try:
        candidate.resolve(strict=False).relative_to(root)
    except (OSError, RuntimeError, ValueError) as exc:
        raise WritebackError("写回目标越出项目目录。", 2) from exc
    if candidate.is_symlink():
        raise WritebackError("写回目标不能是符号链接。", 2)
    return candidate


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_bytes(path: Path) -> bytes:
    return path.read_bytes() if path.is_file() else b""


class ProjectLock:
    """项目级独占锁：拿不到即失败，不排队；超过 10 分钟的陈旧锁可回收。"""

    def __init__(self, root: Path) -> None:
        self.path = root / LOCK_REL
        self.acquired = False

    def __enter__(self) -> "ProjectLock":
        payload = json.dumps({"pid": os.getpid(), "os_user": _os_user(), "created_at": _now()}, ensure_ascii=False)
        try:
            handle = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            holder = self.path.read_text(encoding="utf-8", errors="replace").strip()
            age = datetime.now(timezone.utc).timestamp() - self.path.stat().st_mtime
            if age > LOCK_STALE_SECONDS:
                self.path.unlink(missing_ok=True)
                handle = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
                os.write(handle, (payload + "\n").encode("utf-8"))
                os.close(handle)
                self.acquired = True
                return self
            raise WritebackError(f"项目已被占用（{holder or '无持有者信息'}），稍后重试或清理 {LOCK_REL}。", 3)
        except OSError as exc:
            raise WritebackError(f"无法创建锁文件 {LOCK_REL}：{exc}", 4) from exc
        os.write(handle, (payload + "\n").encode("utf-8"))
        os.close(handle)
        self.acquired = True
        return self

    def __exit__(self, *exc_info) -> None:
        if self.acquired:
            self.path.unlink(missing_ok=True)


def _append_line(path: Path, line: str) -> None:
    """单行 O_APPEND 写入并 fsync，避免并发交错写坏 JSONL。"""
    data = (line.rstrip("\n") + "\n").encode("utf-8")
    handle = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o644)
    try:
        os.write(handle, data)
        os.fsync(handle)
    finally:
        os.close(handle)


def _append_audit(root: Path, entry: dict) -> dict:
    entry = {"ts": _now(), "audit_id": uuid.uuid4().hex[:12], "tool": {"name": WORKBENCH_NAME, "version": WORKBENCH_VERSION}, **entry}
    _append_line(root / AUDIT_REL, json.dumps(entry, ensure_ascii=False))
    return entry


def _backup(root: Path, target: Path) -> dict:
    """写入前快照目标文件；保留最近 BACKUP_KEEP 份。

    目录名带微秒与随机后缀：同一秒内的多次写回（例如写入后立刻回滚）不能互相覆盖，
    否则回滚会拿到被后续操作覆盖过的“写前”副本。
    """
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + "-" + uuid.uuid4().hex[:4]
    directory = root / BACKUP_DIR_REL / stamp
    directory.mkdir(parents=True, exist_ok=False)
    record = {"dir": str(directory.relative_to(root)), "file": target.name}
    if target.is_file():
        shutil.copy2(target, directory / target.name)
        record["existed"] = True
        record["bytes"] = target.stat().st_size
    else:
        record["existed"] = False
        (directory / f"{target.name}.absent").write_text("目标文件在写入前不存在\n", encoding="utf-8")
    backups = sorted((root / BACKUP_DIR_REL).glob("*"), reverse=True)
    for stale in backups[BACKUP_KEEP:]:
        shutil.rmtree(stale, ignore_errors=True)
    return record


def _existing_keys(path: Path) -> dict:
    keys = {}
    if not path.is_file():
        return keys
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("idempotency_key"):
            keys[row["idempotency_key"]] = row
    return keys


def _evidence_exists(root: Path, run_id: str) -> bool:
    """证据引用必须能在项目内的实验产物或事件日志中找到。"""
    if not run_id:
        return False
    if (root / "results" / "experiments" / f"{run_id}.json").is_file():
        return True
    for log in root.glob("events*.jsonl"):
        try:
            for line in log.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                event = json.loads(line)
                payload = event.get("payload") or {}
                if run_id in {payload.get("id"), payload.get("run_id")} or run_id in (payload.get("run_ids") or []):
                    return True
        except (OSError, ValueError):
            continue
    return False


def build_decision_record(root: Path, *, actor: str, decision: str, reason: str, action: str,
                          evidence_run_ids: list[str], idempotency_key: str,
                          ai_suggestion: str | None = None, target_gate: str | None = None) -> dict:
    """构造并校验一条人类决策记录；任何一条规则不满足即拒绝。"""
    actor = (actor or "").strip()
    reason = (reason or "").strip()
    decision = (decision or "").strip()
    idempotency_key = (idempotency_key or "").strip()
    ai_suggestion = (ai_suggestion or "").strip()

    if not ACTOR_PATTERN.match(actor):
        raise WritebackError("--actor 必须是人类身份（形如 human-xxx / researcher-xxx），不接受 AI 或空值。", 2)
    if not decision:
        raise WritebackError("--decision 不能为空。", 2)
    if len(reason) < 8:
        raise WritebackError("--reason 至少 8 个字符：决策必须有人类理由。", 2)
    if len(reason) > MAX_REASON_CHARS:
        raise WritebackError(f"--reason 超过 {MAX_REASON_CHARS} 字符上限。", 2)
    if ai_suggestion and reason == ai_suggestion:
        raise WritebackError("--reason 不能直接等于 AI 建议原文：人类理由需自行表述。", 2)
    if action not in ALLOWED_ACTIONS:
        raise WritebackError("--action 仅接受：" + " / ".join(ALLOWED_ACTIONS), 2)
    if not idempotency_key:
        raise WritebackError("--idempotency-key 必填，用于防止重复追加。", 2)
    if any(ord(char) < 32 and char != "\t" for char in reason):
        raise WritebackError("--reason 含控制字符。", 2)

    missing = [run_id for run_id in evidence_run_ids if not _evidence_exists(root, run_id)]
    if missing:
        raise WritebackError("证据引用在项目内不存在：" + ", ".join(missing), 2)

    record = {
        "ts": _now(),
        "actor": actor,
        "os_user": _os_user(),
        "decision": decision,
        "action": action,
        "reason": reason,
        "evidence": {"run_ids": list(evidence_run_ids), "artifacts": [
            f"results/experiments/{run_id}.json" for run_id in evidence_run_ids]},
        "idempotency_key": idempotency_key,
        "tool": {"name": WORKBENCH_NAME, "version": WORKBENCH_VERSION},
    }
    if target_gate:
        record["target_gate"] = target_gate
    if len(json.dumps(record, ensure_ascii=False).encode("utf-8")) > MAX_RECORD_BYTES:
        raise WritebackError(f"单条记录超过 {MAX_RECORD_BYTES} 字节上限。", 2)
    return record


def record_decision(root: Path, record: dict, *, apply: bool) -> dict:
    """追加一条决策；dry-run 时只预览。返回结果摘要。"""
    target = _target_path(root, DECISIONS_REL)
    key = record["idempotency_key"]
    existing = _existing_keys(target)
    if key in existing:
        return {"status": "noop", "reason": "idempotency_key 已存在，未重复追加",
                "target": DECISIONS_REL, "existing": existing[key]}
    if not apply:
        return {"status": "dry-run", "target": DECISIONS_REL, "record": record}

    line = json.dumps(record, ensure_ascii=False)
    with ProjectLock(root):
        before = _read_bytes(target)
        backup = _backup(root, target)
        _append_line(target, line)
        after = _read_bytes(target)
        entry = _append_audit(root, {
            "action": "record-decision",
            "status": "applied",
            "target": DECISIONS_REL,
            "actor": record["actor"], "os_user": record["os_user"],
            "idempotency_key": key,
            "before_sha256": _sha256_bytes(before), "after_sha256": _sha256_bytes(after),
            "bytes_before": len(before), "bytes_after": len(after),
            "backup": backup,
        })
    return {"status": "applied", "target": DECISIONS_REL, "record": record, "audit_id": entry["audit_id"],
            "backup": backup["dir"]}


def rollback(root: Path, audit_id: str, *, apply: bool) -> dict:
    """按 audit_id 从写前备份恢复目标文件，并把回滚本身写入审计。"""
    audit_path = root / AUDIT_REL
    if not audit_path.is_file():
        raise WritebackError("没有审计日志，无法回滚。", 4)
    entries = []
    for line in audit_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                entries.append(json.loads(line))
            except ValueError:
                continue
    match = next((item for item in entries if item.get("audit_id") == audit_id), None)
    if match is None:
        raise WritebackError(f"未找到 audit_id={audit_id} 的记录。", 4)
    if match.get("status") != "applied":
        raise WritebackError(f"该记录状态为 {match.get('status')}，无需回滚。", 4)

    relative = match.get("target")
    if relative != DECISIONS_REL:
        raise WritebackError("该记录的目标不在回滚白名单内。", 4)
    target = _target_path(root, relative)
    backup_dir = root / (match.get("backup") or {}).get("dir", "")
    backup_file = backup_dir / target.name
    existed = (match.get("backup") or {}).get("existed", True)

    if not apply:
        return {"status": "dry-run", "target": relative, "restore_from": str(backup_file.relative_to(root)),
                "expected_sha256": match.get("before_sha256")}

    with ProjectLock(root):
        if existed and not backup_file.is_file():
            raise WritebackError("写前备份缺失，拒绝回滚。", 4)
        current = _read_bytes(target)
        _backup(root, target)  # 回滚前也留一份当前状态
        if existed:
            restored = backup_file.read_bytes()
            temporary = target.with_name(target.name + ".rollback.tmp")
            temporary.write_bytes(restored)
            os.replace(temporary, target)
        else:
            target.unlink(missing_ok=True)
        entry = _append_audit(root, {
            "action": "rollback", "status": "rolled_back", "target": relative,
            "actor": f"human-{_os_user()}", "os_user": _os_user(),
            "rollback_of": audit_id,
            "restored_from": str(backup_file.relative_to(root)) if existed else None,
            "before_sha256": _sha256_bytes(current), "after_sha256": _sha256_bytes(_read_bytes(target)),
        })
    return {"status": "rolled_back", "target": relative, "audit_id": entry["audit_id"]}


def _cmd_record_decision(args: argparse.Namespace) -> int:
    root = resolve_write_project(args.project)
    record = build_decision_record(
        root, actor=args.actor, decision=args.decision, reason=args.reason, action=args.action,
        evidence_run_ids=args.evidence_run_id or [], idempotency_key=args.idempotency_key,
        ai_suggestion=args.ai_suggestion, target_gate=args.target_gate,
    )
    result = record_decision(root, record, apply=args.apply)
    if result["status"] == "applied":
        print(f"已追加决策到 {result['target']}（审计 {result['audit_id']}，备份 {result['backup']}）")
    elif result["status"] == "noop":
        print("幂等命中：" + result["reason"])
    else:
        print("dry-run：未写入任何文件。将要追加的内容：")
        print(json.dumps(result["record"], ensure_ascii=False, indent=2))
        print(f"目标：{result['target']}；确认无误后加 --apply 执行。")
    return 0


def _cmd_rollback(args: argparse.Namespace) -> int:
    root = resolve_write_project(args.project)
    result = rollback(root, args.audit_id, apply=args.apply)
    if result["status"] == "rolled_back":
        print(f"已按 {args.audit_id} 回滚 {result['target']}（本次审计 {result['audit_id']}）")
    else:
        print(f"dry-run：将用 {result['restore_from']} 恢复 {result['target']}"
              f"（期望 sha256 {result['expected_sha256'][:16]}…）；加 --apply 执行。")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="workbench_contract.py", description="契约模式与阶段 3.1 写回 CLI")
    sub = parser.add_subparsers(dest="command")

    record = sub.add_parser("record-decision", help="追加一条人类决策到 planning/decisions.jsonl")
    record.add_argument("--project", required=True, help="MMS 项目目录（必须含 planning/research_manifest.json）")
    record.add_argument("--actor", required=True, help="人类身份，形如 human-xxx")
    record.add_argument("--decision", required=True, help="决策名，如 method_chosen / inference_target_frozen")
    record.add_argument("--reason", required=True, help="人类理由，至少 8 个字符")
    record.add_argument("--action", default="continue", choices=list(ALLOWED_ACTIONS))
    record.add_argument("--evidence-run-id", action="append", default=[], help="可重复；必须在项目内可找到")
    record.add_argument("--idempotency-key", required=True)
    record.add_argument("--ai-suggestion", default=None, help="AI 建议原文；用于拒绝把建议直接当理由")
    record.add_argument("--target-gate", default=None, help="该决策对应的门禁，如 R5.5")
    record.add_argument("--apply", action="store_true", help="真正写入；缺省仅预览")
    record.set_defaults(func=_cmd_record_decision)

    undo = sub.add_parser("rollback", help="按 audit_id 回滚一次写回")
    undo.add_argument("--project", required=True)
    undo.add_argument("--audit-id", required=True)
    undo.add_argument("--apply", action="store_true")
    undo.set_defaults(func=_cmd_rollback)

    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    try:
        return args.func(args)
    except WritebackError as exc:
        print("写回失败：" + str(exc), file=sys.stderr)
        return exc.code


if __name__ == "__main__":
    raise SystemExit(main())
