"""从显式提供的 Git 提交或复现包加载可信回归模块。"""
from __future__ import annotations

import ast
import inspect
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath
from types import ModuleType

from .. import core

API_VERSION = 1


def _git(directory: Path, *args: str) -> bytes:
    try:
        return subprocess.run(["git", "-C", str(directory), *args], capture_output=True,
                              timeout=20, check=True).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise core.WorkbenchError("Git 中找不到算法模块的已提交版本或仓库不可用", 2) from exc


def _module_path(value: str) -> str:
    if not isinstance(value, str) or not value or "\\" in value or ":" in value:
        raise core.WorkbenchError("算法模块清单需要项目相对的 Python 路径", 2)
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or path.suffix != ".py" or path.as_posix() != value:
        raise core.WorkbenchError("算法模块路径须为项目内的 .py 文件", 2)
    return value


def _git_blob(root: Path, commit: str, module_path: str) -> bytes:
    entry = _git(root, "ls-tree", "-z", commit, "--", f":(literal){module_path}")
    if not entry.startswith((b"100644 blob ", b"100755 blob ")):
        raise core.WorkbenchError("算法必须是 Git 提交中的普通 .py 文件", 2)
    return _git(root, "cat-file", "blob", f"{commit}:{module_path}")


def _read_source(algorithm_path: str | Path | None, algorithm_bundle: str | Path | None,
                 expected: dict | None = None) -> tuple[bytes, dict]:
    if algorithm_bundle is not None:
        manifest_path = Path(algorithm_bundle).expanduser().resolve()
        manifest = core.read_json(manifest_path)
        if not isinstance(manifest, dict):
            raise core.WorkbenchError("算法包清单必须为 JSON 对象", 2)
        module_path = _module_path(manifest.get("module_path"))
        commit = manifest.get("git_sha")
        expected_digest = manifest.get("source_sha256")
        if not isinstance(commit, str) or not re.fullmatch(r"(?:[a-f0-9]{40}|[a-f0-9]{64})", commit):
            raise core.WorkbenchError("算法包清单需要完整 Git SHA", 2)
        if not isinstance(expected_digest, str) or not re.fullmatch(r"[a-f0-9]{64}", expected_digest):
            raise core.WorkbenchError("算法包清单需要源码 SHA-256", 2)
        path = manifest_path.parent / module_path
        resolved = path.resolve()
        if (not resolved.is_relative_to(manifest_path.parent) or path.is_symlink() or not resolved.is_file()
                or (algorithm_path is not None and Path(algorithm_path).expanduser().resolve() != resolved)):
            raise core.WorkbenchError("算法文件与包清单路径不匹配", 2)
        payload = resolved.read_bytes()
        if core.sha256_bytes(payload) != expected_digest:
            raise core.WorkbenchError("算法包源码与清单 SHA-256 不匹配", 2)
        source = "bundle"
    else:
        if algorithm_path is None:
            raise core.WorkbenchError("请显式提供已提交的算法模块或经校验的算法包", 2)
        path = Path(algorithm_path).expanduser()
        if path.is_symlink() or path.suffix != ".py" or (expected is None and not path.is_file()):
            raise core.WorkbenchError("算法路径须指向仓库内已提交的 .py 文件", 2)
        path = path.resolve()
        root = Path(_git(path.parent, "rev-parse", "--show-toplevel").decode("utf-8").rstrip("\r\n")).resolve()
        module_path = _module_path(path.relative_to(root).as_posix())
        commit = expected["git_sha"] if expected is not None else _git(root, "rev-parse", "HEAD").decode("ascii").strip()
        payload = _git_blob(root, commit, module_path)
        if expected is None:
            on_disk = path.read_bytes()
            if on_disk != payload and on_disk.replace(b"\r\n", b"\n") != payload.replace(b"\r\n", b"\n"):
                raise core.WorkbenchError("算法文件有未提交改动，请提交后重试", 2)
        source = "git"

    digest = core.sha256_bytes(payload)
    record = {"git_sha": commit, "module_path": module_path, "source_sha256": digest,
              "source": source, "api_version": API_VERSION}
    if expected is not None and any(record[key] != expected.get(key) for key in ("git_sha", "module_path", "source_sha256")):
        raise core.WorkbenchError("算法源码与原运行记录不一致", 2)
    return payload, record


def module_name(record: dict) -> str:
    return "_workbench_algorithm_" + record["source_sha256"]


def load_factory(algorithm_path: str | Path | None, algorithm_bundle: str | Path | None = None,
                 *, expected: dict | None = None):
    """检查模块 API 并执行经校验的源码。仅适用于操作者信任的代码。"""
    payload, record = _read_source(algorithm_path, algorithm_bundle, expected)
    filename = record["module_path"]
    name = module_name(record)
    try:
        syntax = ast.parse(payload, filename=filename)
        declares_api = any(isinstance(node, ast.Assign)
                           and any(isinstance(target, ast.Name) and target.id == "MODULE_API_VERSION" for target in node.targets)
                           and isinstance(node.value, ast.Constant) and type(node.value.value) is int
                           and node.value.value == API_VERSION for node in syntax.body)
        if not declares_api or not any(isinstance(node, ast.FunctionDef) and node.name == "build_estimator" for node in syntax.body):
            raise ValueError("需要 MODULE_API_VERSION = 1 和 build_estimator")
        module = sys.modules.get(name)
        if module is None:
            module = ModuleType(name)
            module.__file__ = filename
            sys.modules[name] = module
            exec(compile(syntax, filename, "exec"), module.__dict__)
        factory = module.build_estimator
        signature = inspect.signature(factory)
        signature.bind(params={}, seed=0)
        if module.MODULE_API_VERSION != API_VERSION or tuple(signature.parameters) != ("params", "seed") or any(
                item.kind != inspect.Parameter.KEYWORD_ONLY for item in signature.parameters.values()):
            raise ValueError("入口须为 build_estimator(*, params, seed)")
    except Exception as exc:
        sys.modules.pop(name, None)
        raise core.WorkbenchError("算法模块校验失败：" + str(exc), 2) from exc
    return factory, record
