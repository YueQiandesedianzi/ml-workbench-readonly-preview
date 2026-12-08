"""Stage 2 session over an explicitly accepted set of frozen PU projects."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from contextlib import ExitStack, contextmanager
from pathlib import Path

from . import core
from .module_registry import ModuleRegistry

REPOSITORY = Path(__file__).resolve().parents[1]
TASK_TEMPLATES = ("regression", "classification", "preprocessing")
FORMAL_TIMEOUT = 150


def _identifier(value, label: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9-]{1,90}", value):
        raise core.WorkbenchError(f"{label}无效")
    return value


def _params(value, default=None) -> dict | None:
    if value is None:
        return default
    if not isinstance(value, dict):
        raise core.WorkbenchError("模块参数须为 JSON 对象。")
    return value


@contextmanager
def _worker_lock(path: Path):
    """One formal writer per stage 2 workspace, including across a server restart."""
    with path.open("a+b") as handle:
        if os.name == "nt":
            import msvcrt

            def acquire():
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)

            def release():
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            def acquire():
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)

            def release():
                fcntl.flock(handle, fcntl.LOCK_UN)
        try:
            acquire()
        except OSError as exc:
            raise core.WorkbenchError("另一个冻结任务正在运行，请等它完成后再试。") from exc
        try:
            yield
        finally:
            release()


class Stage2Workspace:
    def __init__(self, preflight: Path, state: Path, *, initialize: bool = True):
        self.preflight = preflight.resolve()
        self.state = state.resolve()
        if self.state.is_relative_to(self.preflight.parent):
            raise core.WorkbenchError("第 2 阶段的工作目录须位于冻结验收目录之外。")
        self.approval_path = self.state / "approved-preflight.json"
        self.runs_path = self.state / "runs"
        digest, _ = self._report()
        if not self.approval_path.exists() and initialize:
            core.write_json(self.approval_path, {
                "schema_version": 1, "preflight_sha256": digest, "approved_at": core.utc_now(),
            })
        self._approved_tasks()
        self.registry = ModuleRegistry(self.state / "modules")

    def _report(self) -> tuple[str, list[dict]]:
        try:
            payload = self.preflight.read_bytes()
            report = json.loads(payload)
        except (OSError, ValueError) as exc:
            raise core.WorkbenchError("第 1 阶段冻结报告不可读。") from exc
        tasks = report.get("tasks") if isinstance(report, dict) and report.get("schema_version") == 1 else None
        if (not isinstance(tasks, list) or not tasks
                or not all(isinstance(task, dict) and task.get("task_type") in core.TASK_TYPES for task in tasks)):
            raise core.WorkbenchError("冻结报告中没有支持的任务。")
        ids = [_identifier(task.get("id"), "冻结任务 ID") for task in tasks]
        if len(ids) != len(set(ids)):
            raise core.WorkbenchError("冻结报告中任务 ID 重复。")
        return core.sha256_bytes(payload), tasks

    def _approved_tasks(self) -> list[dict]:
        digest, tasks = self._report()
        approval = core.read_json(self.approval_path)
        if approval.get("preflight_sha256") != digest:
            raise core.WorkbenchError("冻结预检报告与本地验收时的摘要不一致。")
        return tasks

    def public_approval(self) -> dict | None:
        approval = core.read_json(self.approval_path)
        if core.sha256_file(self.preflight) != approval.get("preflight_sha256"):
            return None
        return {"status": "accepted", "at": approval["approved_at"]}

    def _task(self, task_id: str) -> dict:
        found = next((task for task in self._approved_tasks() if task["id"] == task_id), None)
        if found is None:
            raise core.WorkbenchError("未找到此冻结任务。")
        return found

    def _project(self, task: dict) -> tuple[core.Project, str]:
        artifacts, freeze = task["artifacts"], task["freeze"]
        projects = (self.preflight.parent / "projects").resolve()
        location = (self.preflight.parent / artifacts["project"]).resolve()
        if location.parent != projects:
            raise core.WorkbenchError("冻结任务的项目目录与验收报告不匹配。")
        project = core.open_project(location)
        protocol_id = _identifier(freeze.get("protocol_id"), "冻结协议 ID")
        protocol = core.load_protocol(project, protocol_id)
        dataset = core.load_dataset(project, _identifier(artifacts.get("dataset_id"), "数据 ID"))
        if (protocol.get("status") != "FROZEN"
                or protocol.get("dataset_id") != dataset["dataset_id"]
                or protocol.get("assignments_sha256") != freeze.get("assignments_sha256")
                or dataset.get("sha256") != artifacts.get("dataset_sha256")
                or dataset.get("task_type", "regression") != task["task_type"]):
            raise core.WorkbenchError("任务数据或划分已偏离验收时的冻结记录。")
        return project, protocol_id

    def catalog(self) -> dict:
        tasks = self._approved_tasks()
        runs = [core.read_json(path) for path in self.runs_path.glob("stage2-*.json")]
        return {
            "ready": True,
            "tasks": [
                {**{key: task[key] for key in ("id", "title", "task_type", "rows", "labels")},
                 "protocol_id": task["freeze"]["protocol_id"]}
                for task in tasks
            ],
            "templates": {kind: self.registry.template(kind) for kind in TASK_TEMPLATES},
            "drafts": self.registry.list_drafts(),
            "modules": self.registry.list_modules(),
            "runs": sorted(runs, key=lambda run: (run["started_at"], run["id"]), reverse=True),
        }

    def dispatch(self, operation: str, body: dict) -> dict:
        self._approved_tasks()
        if operation == "drafts":
            return {"draft": self.registry.upload(
                body.get("filename"), body.get("source"), body.get("task_type"),
                name=body.get("name"), params=_params(body.get("params")),
            )}
        if operation == "validate":
            return {"draft": self.registry.validate(
                _identifier(body.get("draft_id"), "草稿 ID"), _params(body.get("params")),
            )}
        if operation == "confirm":
            receipt = _identifier(body.get("validation_id"), "校验凭证")
            return {"module": self.registry.confirm(
                _identifier(body.get("draft_id"), "草稿 ID"), validation_id=receipt,
            )}
        if operation == "run":
            return {"run": self._submit(body)}
        raise core.WorkbenchError("未知的第 2 阶段操作。")

    def _submit(self, body: dict) -> dict:
        task = self._task(_identifier(body.get("task_id"), "任务 ID"))
        module = self.registry.get_module(_identifier(body.get("module_id"), "算法 ID"))
        expected = "regression" if task["task_type"] == "regression" else "classification"
        if module["task_type"] != expected:
            raise core.WorkbenchError("所选算法和冻结任务类型不匹配。")
        preprocessor = None
        if body.get("preprocessing_id"):
            preprocessor = self.registry.get_module(_identifier(body["preprocessing_id"], "预处理 ID"))
            if preprocessor["task_type"] != "preprocessing":
                raise core.WorkbenchError("所选模块不提供预处理。")
        job = {
            "task_id": task["id"],
            "module_id": module["id"],
            "params": self.registry.run_params(module["id"], _params(body.get("params"))),
            "preprocessing_id": preprocessor["id"] if preprocessor else None,
            "preprocessing_params": self.registry.run_params(
                preprocessor["id"], _params(body.get("preprocessing_params")),
            ) if preprocessor else None,
        }
        digest = core.sha256_bytes(json.dumps(job, sort_keys=True, ensure_ascii=False, allow_nan=False).encode("utf-8"))
        receipt = self.runs_path / f"stage2-{digest[:24]}.json"
        if receipt.is_file():
            project, protocol_id = self._project(task)
            core.load_assignments(project, protocol_id)
            dataset = core.load_dataset(project, task["artifacts"]["dataset_id"])
            if core.sha256_file(project.path(dataset["raw_path"])) != dataset["sha256"]:
                raise core.WorkbenchError("登记数据副本与冻结记录不一致。")
            return core.read_json(receipt)
        with tempfile.TemporaryDirectory(prefix="job-", dir=self.state) as directory:
            path = Path(directory) / "request.json"
            core.write_json(path, {
                "preflight": str(self.preflight), "state": str(self.state),
                "receipt": receipt.name, "job": job,
            })
            environment = {key: os.environ[key] for key in (
                "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LD_LIBRARY_PATH",
            ) if key in os.environ}
            environment.update(PYTHONIOENCODING="utf-8", PYTHONHASHSEED="0", OMP_NUM_THREADS="1",
                               OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1")
            try:
                result = subprocess.run(
                    [sys.executable, "-B", "-m", "workbench.stage2", str(path)],
                    cwd=REPOSITORY, env=environment, capture_output=True, encoding="utf-8",
                    errors="replace", timeout=FORMAL_TIMEOUT,
                )
            except subprocess.TimeoutExpired as exc:
                raise core.WorkbenchError("冻结任务运行超时。请检查模块参数后重新运行。") from exc
            if result.returncode or not receipt.is_file():
                error = Path(directory) / "error.json"
                reason = core.read_json(error)["error"] if error.is_file() else "训练进程未生成结果。"
                raise core.WorkbenchError(reason)
        return core.read_json(receipt)

    def _execute(self, job: dict, receipt: Path) -> None:
        from .runner import run_frozen_task

        with _worker_lock(self.state / "training.lock"):
            if receipt.is_file():
                return
            task = self._task(job["task_id"])
            project, protocol_id = self._project(task)
            module = self.registry.get_module(job["module_id"])
            preprocessor = self.registry.get_module(job["preprocessing_id"]) if job["preprocessing_id"] else None
            with ExitStack() as stack:
                bundle = stack.enter_context(self.registry.source_bundle(module["id"]))
                preprocessing = {}
                if preprocessor:
                    preprocessing = {
                        "preprocessing_bundle": stack.enter_context(self.registry.source_bundle(preprocessor["id"])),
                        "preprocessing_record": preprocessor,
                        "preprocessing_params": job["preprocessing_params"],
                    }
                result = run_frozen_task(
                    project, protocol_id, algorithm_bundle=bundle, algorithm_record=module,
                    params=job["params"], **preprocessing,
                )
            evidence = core.read_json(project.path("runs", result["run_id"], "metrics.json"))
            primary = evidence["primary"]
            oof = {evidence["selection_metric"]: primary.get("pooled_oof")}
            dev = {evidence["selection_metric"]: primary["dev"].get("value")}
            for name, metric in evidence["secondary"].items():
                oof[name] = metric.get("pooled_oof", metric.get("fold_mean"))
                dev[name] = metric["dev"].get("value")
            counts = {role["role"]: role["rows"] for role in task["freeze"]["roles"] if role["role"] in ("train", "dev")}
            core.write_json(receipt, {
                "id": result["run_id"], "started_at": result["started_at"], "task_id": task["id"],
                "module_id": module["id"], "protocol_id": protocol_id, "git_commit": module["git_commit"],
                "source_sha256": module["source_sha256"], "class_order": result.get("class_labels", []),
                "assignments_sha256": result["assignments_sha256"],
                "preprocessing_id": job["preprocessing_id"],
                "preprocessing_git_commit": preprocessor["git_commit"] if preprocessor else None,
                "params": job["params"], "preprocessing_params": job["preprocessing_params"],
                "metrics": {"oof": oof, "dev": dev}, "counts": counts,
            })


def _worker(path: Path) -> int:
    request = core.read_json(path)
    try:
        session = Stage2Workspace(Path(request["preflight"]), Path(request["state"]), initialize=False)
        session._execute(request["job"], session.runs_path / request["receipt"])
    except (core.WorkbenchError, ValueError) as exc:
        core.write_json(path.with_name("error.json"), {"error": str(exc)[:900]})
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(_worker(Path(sys.argv[1])))
