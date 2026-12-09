import unittest

import numpy as np
from sklearn.gaussian_process.kernels import ConstantKernel, RBF, WhiteKernel

from workbench.algorithms.andrade import PREDICTION_A
from workbench.andrade_attribution import _fit_curve, _fit_gp, _fixed_a_reference, _label_weights


class AndradeAttributionTests(unittest.TestCase):
    def test_curves_recover_known_free_parameters_and_fixed_reference(self):
        temperatures = np.array([40., 49.5, 60., 70.2, 80.])
        glass_temperature = -72.
        scale, activation = 0.0025, 1010.
        exponent = activation / (temperatures - glass_temperature)
        free_result = _fit_curve(temperatures, scale * np.exp(exponent), glass_temperature)
        self.assertAlmostEqual(free_result["a_pa_s"], scale, places=9)
        self.assertAlmostEqual(free_result["b_k"], activation, places=6)
        self.assertAlmostEqual(free_result["rmse_pa_s"], 0., places=7)
        reference = _fixed_a_reference(temperatures, PREDICTION_A * np.exp(exponent), glass_temperature)
        self.assertAlmostEqual(reference, activation, places=5)

    def test_frozen_kernel_predictive_weights_include_label_centering(self):
        x = np.array([[-1.0], [0.3], [1.4]])
        prediction_x = np.array([[-0.6], [1.9]])
        old = np.array([850., 1120., 1250.])
        new = np.array([850., 950., 1500.])
        kernel = ConstantKernel(1.2) * RBF(0.7) + WhiteKernel(0.05)
        gp4 = _fit_gp(x, old, seed=42, fixed_kernel=kernel)
        gp5 = _fit_gp(x, new, seed=42, fixed_kernel=gp4.kernel_)
        weights = _label_weights(gp4, prediction_x, x)
        np.testing.assert_allclose(weights.sum(axis=1), 1.)
        np.testing.assert_allclose(weights @ (new - old), gp5.predict(prediction_x) - gp4.predict(prediction_x))


if __name__ == "__main__":
    unittest.main()
