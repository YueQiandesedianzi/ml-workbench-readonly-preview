"""受限 sklearn 模块的网页导入、样例验证与本地 Git 登记。"""
from __future__ import annotations

import ast
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import RLock
from uuid import uuid4

from . import core
from .algorithms import API_VERSION

MAX_SOURCE_BYTES = 64 * 1024
MAX_PARAMETERS = 24
IDENTIFIER = re.compile(r"[0-9a-f]{32}")
PARAMETER_NAME = re.compile(r"[a-zA-Z][a-zA-Z0-9_]{0,49}")
LOCK = RLock()
MAIN_REF = "refs/heads/main"

FOREST_PARAMETERS = "n_estimators max_depth min_samples_leaf min_samples_split max_features bootstrap random_state n_jobs"
CONSTRUCTORS = {
    "Ridge": ("linear_model", "regression", "alpha fit_intercept max_iter tol solver random_state"),
    "LinearRegression": ("linear_model", "regression", "fit_intercept positive n_jobs"),
    "LogisticRegression": ("linear_model", "classification", "C solver max_iter class_weight fit_intercept tol random_state n_jobs"),
    "RandomForestRegressor": ("ensemble", "regression", FOREST_PARAMETERS),
    "RandomForestClassifier": ("ensemble", "classification", FOREST_PARAMETERS + " class_weight"),
    "ExtraTreesRegressor": ("ensemble", "regression", FOREST_PARAMETERS),
    "ExtraTreesClassifier": ("ensemble", "classification", FOREST_PARAMETERS + " class_weight"),
    "HistGradientBoostingRegressor": ("ensemble", "regression", "learning_rate max_depth max_iter min_samples_leaf l2_regularization random_state"),
    "HistGradientBoostingClassifier": ("ensemble", "classification", "learning_rate max_depth max_iter min_samples_leaf l2_regularization class_weight random_state"),
    "SVR": ("svm", "regression", "C epsilon gamma kernel degree tol max_iter"),
    "SVC": ("svm", "classification", "C gamma kernel degree tol max_iter class_weight probability random_state"),
    "StandardScaler": ("preprocessing", "preprocessing", "with_mean with_std"),
    "RobustScaler": ("preprocessing", "preprocessing", "with_centering with_scaling unit_variance"),
    "MinMaxScaler": ("preprocessing", "preprocessing", "clip"),
    "PowerTransformer": ("preprocessing", "preprocessing", "method standardize"),
    "PolynomialFeatures": ("preprocessing", "preprocessing", "degree interaction_only include_bias"),
}

TEMPLATE_CONFIGS = {
    "regression": ("ridge.py", "linear_model", "Ridge", {"alpha": 1.0}, {}),
    "classification": ("logistic_regression.py", "linear_model", "LogisticRegression", {"C": 1.0}, {"max_iter": 300, "random_state": "seed"}),
    "preprocessing": ("standard_scaler.py", "preprocessing", "StandardScaler", {"with_mean": True, "with_std": True}, {}),
}

INTEGER_RANGES = {
    "n_estimators": (1, 600), "max_depth": (1, 64), "min_samples_leaf": (1, 1024),
    "min_samples_split": (2, 2048), "max_iter": (1, 10000), "degree": (1, 3),
    "random_state": (0, 2**32 - 1),
}
NUMBER_RANGES = {
    "alpha": (0, 1000000), "C": (0.000001, 1000000), "tol": (0.00000001, 1),
    "learning_rate": (0.000001, 1), "l2_regularization": (0, 1000000),
    "epsilon": (0, 1000000),
}
OPTION_VALUES = {
    "class_weight": {None, "balanced", "balanced_subsample"},
    "kernel": {"linear", "poly", "rbf", "sigmoid"},
    "method": {"yeo-johnson", "box-cox"},
    "solver": {"auto", "svd", "cholesky", "lsqr", "sparse_cg", "sag", "saga", "lbfgs",
               "liblinear", "newton-cg", "newton-cholesky"},
}
BOOLEAN_OPTIONS = {
    "bootstrap", "clip", "fit_intercept", "include_bias", "interaction_only", "positive",
    "probability", "standardize", "unit_variance", "with_centering", "with_mean", "with_scaling", "with_std",
}


class RegistryError(core.WorkbenchError):
    """网页模块登记失败。"""


def _error(message: str) -> RegistryError:
    return RegistryError(message, 2)


def _identifier(value: str) -> str:
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise _error("模块或草稿编号无效")
    return value


def _params(params: dict | None) -> dict:
    if params is None:
        return {}
    if not isinstance(params, dict) or len(params) > MAX_PARAMETERS:
        raise _error("参数须为 JSON 对象，最多 24 项")
    for name, value in params.items():
        if not isinstance(name, str) or not PARAMETER_NAME.fullmatch(name):
            raise _error("参数名须由英文字母、数字或下划线组成")
        if value is not None and type(value) not in (str, bool, int, float):
            raise _error("参数值须为 JSON 字符串、布尔值、有限数值或 null")
        if (isinstance(value, str) and len(value) > 80) or (type(value) is int and abs(value) > 2**32):
            raise _error("参数值超出范围")
        if type(value) is float and not math.isfinite(value):
            raise _error("参数值须为有限数值")
    return dict(params)


def _literal(node: ast.expr):
    if not isinstance(node, (ast.Constant, ast.UnaryOp)):
        raise _error("构造参数须为常量、params.get() 或随机种子")
    try:
        result = ast.literal_eval(node)
    except (TypeError, ValueError) as exc:
        raise _error("模板中的参数须为标量常量") from exc
    return _params({"value": result})["value"]


def _validate_value(key: str, value) -> None:
    valid = False
    if key in INTEGER_RANGES:
        low, high = INTEGER_RANGES[key]
        valid = type(value) is int and low <= value <= high
        valid |= value is None and key in {"max_depth", "max_iter", "random_state"}
    elif key in NUMBER_RANGES:
        low, high = NUMBER_RANGES[key]
        valid = type(value) in (int, float) and low <= value <= high
    elif key in OPTION_VALUES:
        valid = value in OPTION_VALUES[key]
    elif key in BOOLEAN_OPTIONS:
        valid = type(value) is bool
    elif key == "n_jobs":
        valid = value is None or type(value) is int and value == 1
    elif key == "max_features":
        valid = value in (None, "sqrt", "log2") or type(value) in (float, int) and 0 < value <= 1
    elif key == "gamma":
        valid = value in ("scale", "auto") or type(value) in (float, int) and 0 < value <= 1000000
    if not valid:
        raise _error(f"{key} 的值超出模板允许的范围")


def _without_docstring(body: list[ast.stmt]) -> list[ast.stmt]:
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
        return body[1:]
    return body


def _factory(source: str, task_type: str, parameters: dict) -> tuple[str, str, dict, dict]:
    """Inspect the template and resolve its constructor without executing uploaded text."""
    try:
        program = _without_docstring(ast.parse(source.encode("utf-8")).body)
    except (SyntaxError, ValueError, RecursionError) as exc:
        raise _error(f"Python 语法检查失败：{exc}") from exc
    if len(program) != 3:
        raise _error("模块须依次包含单个 sklearn 导入、API 版本和构造函数")
    imported, api, entry = program
    if not isinstance(imported, ast.ImportFrom) or imported.level or len(imported.names) != 1:
        raise _error("使用 from sklearn.<组件> import <模块> 导入一个构造器")
    reference = imported.names[0]
    if reference.asname in {"MODULE_API_VERSION", "build_estimator", "params", "seed"}:
        raise _error("构造器别名不可与模板名称重复")
    if reference.name not in CONSTRUCTORS:
        raise _error("构造器未列入网页模板支持的 sklearn 模块")
    component, kind, accepted = CONSTRUCTORS[reference.name]
    if imported.module != f"sklearn.{component}" or kind != task_type:
        raise _error("导入路径或构造器任务类型与所选模块不一致")
    if (not isinstance(api, ast.Assign) or len(api.targets) != 1
            or not isinstance(api.targets[0], ast.Name) or api.targets[0].id != "MODULE_API_VERSION"
            or not isinstance(api.value, ast.Constant) or type(api.value.value) is not int
            or api.value.value != API_VERSION):
        raise _error(f"模板须声明 MODULE_API_VERSION = {API_VERSION}")
    if (not isinstance(entry, ast.FunctionDef) or entry.name != "build_estimator" or entry.decorator_list
            or entry.returns is not None or getattr(entry, "type_params", None)):
        raise _error("使用 build_estimator(*, params, seed) 作为模块入口")
    signature = entry.args
    if (signature.posonlyargs or signature.args or signature.defaults or signature.vararg or signature.kwarg
            or [arg.arg for arg in signature.kwonlyargs] != ["params", "seed"]
            or any(arg.annotation is not None for arg in signature.kwonlyargs)
            or any(value is not None for value in signature.kw_defaults)):
        raise _error("入口参数须为 build_estimator(*, params, seed)")
    body = _without_docstring(entry.body)
    if len(body) != 1 or not isinstance(body[0], ast.Return):
        raise _error("构造函数须直接返回已导入的 sklearn 模块")
    call = body[0].value
    if (not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name)
            or call.func.id != (reference.asname or reference.name) or call.args):
        raise _error("以显式关键字参数调用已导入的模块")

    kwargs, exposed = {}, {}
    for keyword in call.keywords:
        key, node = keyword.arg, keyword.value
        if key not in accepted.split() or key in kwargs:
            raise _error(f"模板不支持参数 {key or '**'}")
        if isinstance(node, ast.Name) and node.id == "seed" and key == "random_state":
            value = 42
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get"
              and isinstance(node.func.value, ast.Name) and node.func.value.id == "params"
              and len(node.args) == 2 and not node.keywords):
            param_name = _literal(node.args[0])
            if not isinstance(param_name, str) or not PARAMETER_NAME.fullmatch(param_name) or param_name in exposed:
                raise _error("params.get() 须使用不同的参数名和一个默认值")
            default = _literal(node.args[1])
            _validate_value(key, default)
            value = exposed[param_name] = parameters.get(param_name, default)
        else:
            value = _literal(node)
        _validate_value(key, value)
        kwargs[key] = value
    unknown = parameters.keys() - exposed.keys()
    if unknown:
        raise _error("模板未声明参数：" + "、".join(sorted(unknown)))
    return imported.module, reference.name, kwargs, exposed


def _attempt_smoke(task_type: str, module: str, name: str, kwargs: dict) -> str:
    worker = Path(__file__).with_name("module_registry_worker.py")
    request = {"task_type": task_type, "module": module, "name": name, "kwargs": kwargs}
    env = {**os.environ, "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "MKL_NUM_THREADS": "1"}
    try:
        with TemporaryDirectory(prefix="workbench-module-check-") as folder:
            run = subprocess.run([sys.executable, "-I", "-B", str(worker)], cwd=folder, env=env,
                                 input=json.dumps(request).encode("utf-8"), capture_output=True, timeout=25)
        result = json.loads(run.stdout)
    except subprocess.TimeoutExpired as exc:
        raise _error("独立样本试跑超时") from exc
    except (OSError, ValueError) as exc:
        raise _error("无法启动独立样本试跑，请检查 scikit-learn 环境") from exc
    if run.returncode or not result.get("ok"):
        raise _error(result.get("detail", "独立样本试跑失败"))
    return result["detail"]


def _validation_id(draft: dict) -> str:
    payload = {key: draft[key] for key in ("id", "task_type", "source_sha256", "params")}
    return core.sha256_bytes(json.dumps(payload, sort_keys=True, allow_nan=False).encode("utf-8"))


def _git_env(index: Path | None = None) -> dict:
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0",
               GIT_AUTHOR_NAME="ML Workbench", GIT_AUTHOR_EMAIL="workbench@localhost",
               GIT_COMMITTER_NAME="ML Workbench", GIT_COMMITTER_EMAIL="workbench@localhost")
    if index is not None:
        env["GIT_INDEX_FILE"] = str(index)
    return env


def _git_command(args: list[str], payload: bytes | None = None, *, index: Path | None = None,
                 allowed_status: tuple[int, ...] = (0,)) -> subprocess.CompletedProcess:
    try:
        result = subprocess.run(["git", *args], input=payload, capture_output=True, env=_git_env(index), timeout=15)
    except (OSError, subprocess.SubprocessError) as exc:
        raise _error("本地 Git 不可用或操作超时") from exc
    if result.returncode not in allowed_status:
        raise _error("本地 Git 操作失败：" + result.stderr.decode("utf-8", "replace").strip()[:350])
    return result


class ModuleRegistry:
    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
        self.git_dir = self.root / "modules.git"

    @contextmanager
    def _mutation_lock(self):
        with LOCK:
            try:
                handle = (self.root / "mutation.lock").open("a+b")
            except FileNotFoundError as exc:
                raise _error("找不到此草稿或已收录模块") from exc
            with handle:
                handle.seek(0)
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
                        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

                    def release():
                        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                try:
                    acquire()
                except OSError as exc:
                    raise _error("另一个进程正在校验或收录模块，请稍后重试") from exc
                try:
                    yield
                finally:
                    release()

    @staticmethod
    def template(task_type: str) -> dict:
        if not isinstance(task_type, str) or task_type not in TEMPLATE_CONFIGS:
            raise _error("请选择回归、分类或预处理模块")
        filename, namespace, name, params, constants = TEMPLATE_CONFIGS[task_type]
        keywords = [f'{key}=params.get({key!r}, {value!r})' for key, value in params.items()]
        keywords += [f"{key}={value!r}" if value != "seed" else f"{key}=seed" for key, value in constants.items()]
        source = (f'"""从轮次参数创建尚未拟合的 sklearn 模块。"""\n'
                  f"from sklearn.{namespace} import {name}\n\nMODULE_API_VERSION = {API_VERSION}\n\n\n"
                  f"def build_estimator(*, params, seed):\n    return {name}({', '.join(keywords)})\n")
        return {"filename": filename, "source": source, "params": params.copy(), "task_type": task_type,
                "constructors": [key for key, (_, kind, _) in CONSTRUCTORS.items() if kind == task_type]}

    def _path(self, collection: str, identifier: str) -> Path:
        return self.root / collection / f"{_identifier(identifier)}.json"

    def _read(self, collection: str, identifier: str) -> dict:
        path = self._path(collection, identifier)
        if not path.is_file():
            raise _error("找不到此草稿或已收录模块")
        return core.read_json(path)

    def _list(self, collection: str) -> list[dict]:
        return [core.read_json(path) for path in sorted((self.root / collection).glob("*.json"), reverse=True)]

    def upload(self, filename: str, source: str, task_type: str, *, name: str | None = None,
               params: dict | None = None) -> dict:
        if not isinstance(task_type, str) or task_type not in TEMPLATE_CONFIGS:
            raise _error("请选择回归、分类或预处理模块")
        if (not isinstance(filename, str)
                or not re.fullmatch(r"[^/\\:\x00-\x1f]{1,100}\.py", filename, flags=re.IGNORECASE)):
            raise _error("请上传单个 .py 文件")
        if not isinstance(source, str):
            raise _error("需要 UTF-8 编码的 Python 源码")
        try:
            source_bytes = source.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise _error("需要 UTF-8 编码的 Python 源码") from exc
        if not source_bytes.strip() or len(source_bytes) > MAX_SOURCE_BYTES:
            raise _error("源码须非空且不超过 64 KiB")
        display = name.strip() if isinstance(name, str) else ""
        if len(display) > 100:
            raise _error("模块显示名称最多 100 字")
        parameters = _params(params)
        try:
            _, _, _, parameters = _factory(source, task_type, parameters)
        except RegistryError:
            # Invalid templates remain previewable as drafts. The validation action reports the failure.
            pass
        draft_id = uuid4().hex
        draft = {"id": draft_id, "name": display or Path(filename).stem, "filename": filename,
                 "source": source, "task_type": task_type, "params": parameters,
                 "source_sha256": core.sha256_bytes(source_bytes), "status": "draft", "checks": []}
        core.write_json(self._path("drafts", draft_id), draft)
        return draft

    def get_draft(self, draft_id: str) -> dict:
        draft = self._read("drafts", draft_id)
        if draft["status"] == "registered" and "source" not in draft:
            draft["source"] = self.get_module(draft["module_id"])["source"]
        return draft

    def list_drafts(self) -> list[dict]:
        return [draft for draft in self._list("drafts") if draft["status"] != "registered"]

    def validate(self, draft_id: str, params: dict | None = None) -> dict:
        with self._mutation_lock():
            draft = self.get_draft(draft_id)
            if draft["status"] == "registered":
                raise _error("已收录的模块可在轮次中调整参数")
            parameters = _params(draft["params"] if params is None else params)
            draft.update(params=parameters, status="draft", checks=[])
            draft.pop("validation_id", None)
            checks = draft["checks"]
            step = "模板与参数检查"
            try:
                module, name, kwargs, defaults = _factory(draft["source"], draft["task_type"], parameters)
                checks.append({"label": step, "status": "pass", "detail": f"{name} · 模板 API {API_VERSION}"})
                step = "独立小样本试跑"
                detail = _attempt_smoke(draft["task_type"], module, name, kwargs)
                checks.append({"label": step, "status": "pass", "detail": detail})
                draft.update(status="validated", params=defaults)
                draft["validation_id"] = _validation_id(draft)
            except RegistryError as exc:
                checks.append({"label": step, "status": "fail", "detail": str(exc)})
            core.write_json(self._path("drafts", draft_id), draft)
            return draft

    def _git(self, *args: str, **options) -> subprocess.CompletedProcess:
        return _git_command(["--git-dir", str(self.git_dir), *args], **options)

    def _commit(self, source: bytes, digest: str) -> tuple[str, str]:
        manifest = self.git_dir / "HEAD"
        if not manifest.is_file():
            self.root.mkdir(parents=True, exist_ok=True)
            _git_command(["init", "--bare", "--initial-branch=main", str(self.git_dir)])
        module_path = f"modules/{digest}.py"
        for _ in range(3):
            head = self._git("rev-parse", "--verify", MAIN_REF, allowed_status=(0, 128)).stdout.decode("ascii").strip()
            if head:
                previous = self._git("log", "-1", "--format=%H", head, "--", module_path).stdout.decode("ascii").strip()
                if previous:
                    if self._git("cat-file", "blob", f"{previous}:{module_path}").stdout != source:
                        raise _error("Git 中的同名模块与审核源码不一致")
                    return previous, module_path
            with TemporaryDirectory(prefix="module-index-", dir=self.root) as temporary:
                index = Path(temporary) / "index"
                if head:
                    self._git("read-tree", head, index=index)
                blob = self._git("hash-object", "--no-filters", "-w", "--stdin", payload=source).stdout.decode("ascii").strip()
                self._git("update-index", "--add", "--cacheinfo", f"100644,{blob},{module_path}", index=index)
                tree = self._git("write-tree", index=index).stdout.decode("ascii").strip()
                parents = ["-p", head] if head else []
                commit = self._git("commit-tree", tree, *parents, "-m", f"Register module {digest[:12]}").stdout.decode("ascii").strip()
            if self._git("update-ref", MAIN_REF, commit, head or "0" * len(commit), allowed_status=(0, 128)).returncode == 0:
                return commit, module_path
        raise _error("本地 Git 正在处理其他模块，请重新确认当前草稿")

    def confirm(self, draft_id: str, *, validation_id: str | None = None) -> dict:
        with self._mutation_lock():
            draft = self._read("drafts", draft_id)
            if draft["status"] == "registered":
                return self.get_module(draft["module_id"])
            if draft["status"] != "validated":
                raise _error("请先通过模板检查和独立小样本试跑")
            approved = draft.get("validation_id")
            if approved != _validation_id(draft) or (validation_id is not None and validation_id != approved):
                raise _error("这份草稿的校验结果已变化，请核对最新参数后重新确认")
            source = draft["source"].encode("utf-8")
            digest = core.sha256_bytes(source)
            if digest != draft["source_sha256"]:
                raise _error("草稿源码已变化，请重新上传并校验")
            commit, path = self._commit(source, digest)
            record = {key: draft[key] for key in ("id", "name", "filename", "task_type", "params", "source_sha256")}
            record.update(git_commit=commit, git_sha=commit, module_path=path, api_version=API_VERSION, status="registered")
            core.write_json(self._path("modules", record["id"]), record)
            draft.update(status="registered", module_id=record["id"])
            draft.pop("source")
            core.write_json(self._path("drafts", draft_id), draft)
            return {**record, "source": source.decode("utf-8"), "checks": draft["checks"]}

    def _source(self, record: dict) -> bytes:
        commit, digest, path = record["git_sha"], record["source_sha256"], record["module_path"]
        if (not re.fullmatch(r"(?:[a-f0-9]{40}|[a-f0-9]{64})", commit) or not re.fullmatch(r"[a-f0-9]{64}", digest)
                or path != f"modules/{digest}.py"):
            raise _error("登记记录中的源码定位无效")
        source = self._git("cat-file", "blob", f"{commit}:{path}").stdout
        if core.sha256_bytes(source) != digest:
            raise _error("Git 中的源码与登记摘要不一致")
        return source

    def get_module(self, module_id: str) -> dict:
        record = self._read("modules", module_id)
        draft = self._read("drafts", module_id)
        return {**record, "source": self._source(record).decode("utf-8"), "checks": draft.get("checks", [])}

    def list_modules(self) -> list[dict]:
        return [self.get_module(record["id"]) for record in self._list("modules")]

    def run_params(self, module_id: str, params: dict | None = None) -> dict:
        record = self.get_module(module_id)
        proposed = record["params"] | _params(params)
        _, _, _, resolved = _factory(record["source"], record["task_type"], proposed)
        return resolved

    @contextmanager
    def source_bundle(self, module_id: str):
        record = self._read("modules", module_id)
        source = self._source(record)
        with TemporaryDirectory(prefix="workbench-module-source-") as folder:
            root = Path(folder)
            path = root / record["module_path"]
            path.parent.mkdir()
            path.write_bytes(source)
            manifest = root / "module.json"
            core.write_json(manifest, {key: record[key] for key in ("git_sha", "module_path", "source_sha256", "api_version")})
            yield manifest
