# -*- coding: utf-8 -*-
"""只读汇总 v0.2（M1）项目产物：项目 / 数据版本 / 协议 / 合同 / 运行 / 有效候选 / 交付物。

严格只读：只打开并解析 JSON/JSONL 文件，不写任何文件、不启动训练、不导入工作台代码。
由 DSH Host 半通过 ctx.subprocess 调用，输出单个 JSON 对象。

用法：
    python m1_projects.py --root <仓库目录> [--projects-root <项目集合目录>]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

MAX_PROJECTS = 50
MAX_RUNS = 20
MAX_JSON_BYTES = 2 * 1024 * 1024
TOP_CANDIDATES = 3


class SummaryError(Exception):
    """可直接展示给使用者的错误。"""


def load_json(path: Path) -> dict | None:
    try:
        if not path.is_file() or path.stat().st_size > MAX_JSON_BYTES:
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def count_lines(path: Path) -> int | None:
    try:
        if not path.is_file() or path.stat().st_size > MAX_JSON_BYTES:
            return None
        with path.open("r", encoding="utf-8") as handle:
            return sum(1 for line in handle if line.strip())
    except OSError:
        return None


def git_evidence(module: object) -> dict[str, str] | None:
    if not isinstance(module, dict):
        return None
    commit, digest = module.get("git_sha"), module.get("source_sha256")
    if (isinstance(commit, str) and re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", commit)
            and isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest)):
        return {"git_sha": commit, "source_sha256": digest}
    return None


def summarize_run(run_dir: Path) -> dict | None:
    summary = load_json(run_dir / "run_summary.json")
    if summary is None:
        return None
    metrics = load_json(run_dir / "metrics.json") or {}
    primary = metrics.get("primary") or {}
    verification = load_json(run_dir / "verification.json") or {}
    validation = summary.get("validation") or {}
    projected = {
        "run_id": summary.get("run_id", run_dir.name),
        "status": summary.get("status"),
        "family": summary.get("family"),
        "primary_metric": summary.get("primary_metric"),
        "fold_mean": primary.get("fold_mean"),
        "dev": primary.get("dev", {}).get("value") if isinstance(primary.get("dev"), dict) else None,
        "direction": primary.get("direction"),
        "metric_version": metrics.get("metric_version"),
        "verified": bool(verification.get("ok")) or bool(validation.get("independently_verified")),
        "artifacts": len(summary.get("artifacts") or []),
        "started_at": summary.get("started_at"),
    }
    if "pooled_oof" in primary and type(primary["pooled_oof"]) in (int, float, type(None)):
        projected["pooled_oof"] = primary["pooled_oof"]
    task_type = summary.get("task_type")
    if task_type in ("regression", "binary", "multiclass"):
        projected["task_type"] = task_type
        labels = summary.get("class_labels")
        if isinstance(labels, list) and all(isinstance(label, str) for label in labels):
            projected["class_labels"] = labels
    roles = metrics.get("evaluation_roles")
    if isinstance(roles, dict) and roles.get("test") == "封存，仅最终评价使用":
        projected["evaluation_scope"] = {"oof": "train", "dev": "dev", "test": "sealed"}
    protocol_id = summary.get("protocol_id")
    if isinstance(protocol_id, str) and re.fullmatch(r"proto-[0-9a-f]+", protocol_id):
        projected["protocol_id"] = protocol_id
    assignments = summary.get("assignments_sha256")
    if isinstance(assignments, str) and re.fullmatch(r"[0-9a-f]{64}", assignments):
        projected["assignments_sha256"] = assignments
    for field in ("algorithm", "preprocessing_module"):
        evidence = git_evidence(summary.get(field))
        if evidence is not None:
            projected[field] = evidence
    return projected


def summarize_project(root: Path) -> dict | None:
    manifest = load_json(root / "project.json")
    if manifest is None:
        return None
    project_id = manifest.get("project_id") or root.name

    datasets = []
    for path in sorted((root / "data" / "datasets").glob("*.json")):
        record = load_json(path)
        if record is None:
            continue
        datasets.append({"dataset_id": record.get("dataset_id"), "row_count": record.get("row_count"),
                         "target": record.get("target"), "sha256": (record.get("sha256") or "")[:16],
                         "quality_errors": len([item for item in (record.get("quality") or [])
                                                if item.get("severity") == "error"]),
                         "quality_warnings": len([item for item in (record.get("quality") or [])
                                                 if item.get("severity") == "warning"])})

    protocols = []
    for path in sorted((root / "protocols").glob("proto-*.json")):
        if path.name.endswith(".leaderboard.json"):
            continue  # 榜单文件与协议文件同前缀，必须排除
        record = load_json(path)
        if record is None:
            continue
        board_path = path.with_name(path.stem + ".leaderboard.json")
        board = load_json(board_path) or {}
        entries = board.get("entries") or []
        valid = [row for row in entries if row.get("valid_candidate")]
        protocols.append({
            "protocol_id": record.get("protocol_id"),
            "strategy": record.get("strategy"),
            "folds": record.get("folds"),
            "roles": record.get("roles"),
            "content_sha256": (record.get("content_sha256") or "")[:16],
            "valid_candidates": len(valid),
            "history": len(entries),
            "top": [{"run_id": row.get("run_id"), "family": row.get("family"),
                     "fold_mean": row.get("fold_mean"), "dev": row.get("dev"),
                     "verified": bool((row.get("validation") or {}).get("independently_verified"))}
                    for row in valid[:TOP_CANDIDATES]],
        })

    contracts = []
    for path in sorted((root / "contracts").glob("contract-*.json")):
        record = load_json(path)
        if record is None:
            continue
        contracts.append({"contract_id": record.get("contract_id"), "status": record.get("status"),
                          "primary_metric": record.get("primary_metric"), "direction": record.get("direction"),
                          "approved_by": record.get("approved_by"), "approved_at": record.get("approved_at"),
                          "max_runs": (record.get("budget") or {}).get("max_runs")})

    runs = []
    for run_dir in sorted((root / "runs").glob("run-*"), reverse=True)[:MAX_RUNS]:
        item = summarize_run(run_dir)
        if item:
            runs.append(item)

    deliverables = []
    for path in sorted((root / "deliverables").glob("*")):
        if path.is_dir():
            package = load_json(path / "package_manifest.json")
            deliverables.append({"kind": "model-package", "name": path.name,
                                 "files": len((package or {}).get("files") or []),
                                 "sha256": ((package or {}).get("package_sha256") or "")[:16]})
        elif path.suffix == ".html":
            deliverables.append({"kind": "report", "name": path.name, "bytes": path.stat().st_size})

    return {
        "project_id": project_id,
        "name": manifest.get("name"),
        "status": manifest.get("status"),
        "created_at": manifest.get("created_at"),
        "datasets": datasets,
        "protocols": protocols,
        "contracts": contracts,
        "runs": runs,
        "events": count_lines(root / "events.jsonl"),
        "deliverables": deliverables,
    }


def collect(projects_root: Path) -> list[dict]:
    if not projects_root.is_dir():
        return []
    projects = []
    for entry in sorted(projects_root.iterdir()):
        if len(projects) >= MAX_PROJECTS:
            break
        if entry.is_dir():
            summary = summarize_project(entry)
            if summary:
                projects.append(summary)
    return projects


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True, help="仓库目录；默认从它的 projects/ 读取")
    parser.add_argument("--projects-root", default="")
    args = parser.parse_args()
    root = Path(args.root).expanduser().resolve()
    projects_root = Path(args.projects_root).expanduser().resolve() if args.projects_root.strip() else root / "projects"
    try:
        projects = collect(projects_root)
    except OSError as exc:
        raise SystemExit(json.dumps({"ok": False, "error": "read-failed", "message": str(exc)[:400]}, ensure_ascii=False))
    payload = {
        "ok": True,
        "readOnly": True,
        "projectsRoot": str(projects_root),
        "exists": projects_root.is_dir(),
        "projectCount": len(projects),
        "projects": projects,
        "note": None if projects else "该目录下没有工作台项目（先在本机用 python -m workbench 创建并运行一次）",
    }
    sys.stdout.write(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
