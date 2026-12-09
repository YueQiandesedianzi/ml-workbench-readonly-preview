"""沿用随机森林估计器，在自然对数尺度上拟合正黏度。"""
import numpy as np
from sklearn.compose import TransformedTargetRegressor

from workbench.algorithms.random_forest import build_estimator as build_forest


MODULE_API_VERSION = 1


def build_estimator(*, params, seed):
    """拟合 ln(η / (1 Pa·s))，预测自动经 exp 还原至 Pa·s。"""
    return TransformedTargetRegressor(
        regressor=build_forest(params=params, seed=seed),
        func=np.log,
        inverse_func=np.exp,
    )
