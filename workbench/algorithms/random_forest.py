"""PU 黏度案例接入的随机森林回归。"""
from sklearn.ensemble import RandomForestRegressor

MODULE_API_VERSION = 1


def build_estimator(*, params, seed):
    """从轮次参数构造尚未训练的估计器，由外层 Pipeline 在折内拟合。"""
    defaults = {"n_estimators": 200, "min_samples_leaf": 2, "max_features": 1.0}
    unknown = set(params) - defaults.keys()
    if unknown:
        raise ValueError("未识别的随机森林参数：" + ", ".join(sorted(unknown)))
    values = defaults | params
    for name in ("n_estimators", "min_samples_leaf"):
        if type(values[name]) is not int or values[name] < 1:
            raise ValueError(f"{name} 必须为正整数")
    features = values["max_features"]
    if type(features) not in (int, float) or not 0 < features <= 1:
        raise ValueError("max_features 必须为 (0, 1] 内的特征比例")
    return RandomForestRegressor(**values, random_state=seed, n_jobs=1)
