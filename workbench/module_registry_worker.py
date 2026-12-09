"""在临时进程中用独立合成样本运行已解析的 sklearn 构造器。"""
from importlib import import_module
import json
import sys


def _check(request: dict) -> str:
    import numpy as np
    from sklearn.base import is_classifier, is_regressor

    constructor = getattr(import_module(request["module"]), request["name"])
    task_type = request["task_type"]

    def estimator():
        return constructor(**request["kwargs"])

    numeric = np.arange(1, 49, dtype=float).reshape(-1, 3)
    train, validation = numeric[:12], numeric[12:]
    if task_type == "preprocessing":
        transformer = estimator()
        transformer.fit(train)
        fit_matrix = np.asarray(transformer.transform(train), dtype=float)
        validation_matrix = np.asarray(transformer.transform(validation), dtype=float)
        if (fit_matrix.ndim != 2 or validation_matrix.ndim != 2
                or len(fit_matrix) != len(train) or len(validation_matrix) != len(validation)
                or not fit_matrix.shape[1] or fit_matrix.shape[1] != validation_matrix.shape[1]
                or not np.isfinite(fit_matrix).all() or not np.isfinite(validation_matrix).all()):
            raise ValueError("变换须保持样本行数并在两组输出相同列数的有限数值")
        return "合成样本：仅在拟合子集拟合，两组样本转换均成功。"

    if task_type == "regression":
        model = estimator()
        if not is_regressor(model):
            raise ValueError("模块须返回回归估计器")
        model.fit(train, train[:, 0] * 1.7 + train[:, 1] * 0.15)
        values = np.asarray(model.predict(validation))
        if values.shape != (len(validation),) or values.dtype.kind not in "iuf" or not np.isfinite(values).all():
            raise ValueError("回归输出须为与验证行逐一对应的有限数值")
        return "回归合成样本：拟合、预测与数值输出检查通过。"

    for labels in (["Low", "High"], ["甲", "乙", "丙"]):
        model = estimator()
        if not is_classifier(model):
            raise ValueError("模块须返回分类估计器")
        train_groups = np.repeat(np.arange(len(labels), dtype=float), 8)
        test_groups = np.repeat(np.arange(len(labels), dtype=float), 2)
        train_x = np.column_stack((train_groups * 4 + np.tile(np.linspace(0, 1, 8), len(labels)), train_groups + 1))
        test_x = np.column_stack((test_groups * 4 + np.tile([0.2, 0.8], len(labels)), test_groups + 1))
        model.fit(train_x, np.repeat(labels, 8))
        values = np.asarray(model.predict(test_x))
        if values.shape != (len(test_x),) or not set(values.tolist()).issubset(labels):
            raise ValueError("分类输出须为与验证行逐一对应的原始类别标签")
    return "二分类与多分类合成样本：拟合、预测与字符串类别检查通过。"


def main() -> None:
    try:
        request = json.load(sys.stdin)
        result = {"ok": True, "detail": _check(request)}
    except Exception as exc:
        result = {"ok": False, "detail": str(exc)[:500] or type(exc).__name__}
    # JSON escapes non-ASCII output so the console code page does not affect IPC.
    print(json.dumps(result))


if __name__ == "__main__":
    main()
