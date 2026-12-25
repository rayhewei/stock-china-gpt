"""CPU model contracts. Native tree tests also run in a provisioned worker."""
from importlib.util import find_spec
import unittest
from unittest.mock import patch

import numpy as np

if __package__:
    from . import ticker_models as tm
else:
    import ticker_models as tm


class TickerModelTests(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(51)
        panel = rng.normal(size=(480, 10)).astype('float32')
        panel[:, 3] = 1  # A constant feature must not break training standardization.
        labels = (panel[:, 0] - panel[:, -1] > .4).astype('int8')
        self.x, self.y = panel[:400], labels[:400]
        self.future, self.labels = panel[400:], labels[400:]

    def check_family(self, family):
        predictions = []
        for variant in tm.VARIANTS:
            old = self.x.copy()
            p = tm.fit_predict(family, self.x, self.y, self.future, variant)
            self.assertEqual(p.shape, (len(self.future),))
            self.assertTrue(np.all((0 <= p) & (p <= 1)))
            self.assertGreater(p[self.labels == 1].mean(), p[self.labels == 0].mean() + .1)
            # A new extreme evaluation row cannot affect earlier predictions.
            longer = np.vstack((self.future, self.future[-1] * 1e5))
            again = tm.fit_predict(family, self.x, self.y, longer, variant)
            np.testing.assert_allclose(again[:-1], p, atol=1e-10, rtol=1e-7)
            np.testing.assert_array_equal(self.x, old)
            predictions.append(p)
        self.assertFalse(np.allclose(*predictions))

    def test_numpy_models_need_no_native_boosters(self):
        with patch.object(tm, 'import_module', side_effect=AssertionError):
            self.check_family('logistic')
            self.check_family('temporal')

    def test_missing_package_abstains_instead_of_substituting_a_model(self):
        for name in ('catboost', 'xgboost', 'lightgbm'):
            with patch.object(tm, 'import_module', side_effect=ImportError), self.assertRaisesRegex(
                    tm.ModelUnavailable, name):
                tm.fit_predict(name, self.x, self.y, self.future)

    def test_native_configs_request_one_cpu_thread(self):
        p = np.full(len(self.future), .3)
        with patch.object(tm, 'import_module') as loader:
            lib = loader.return_value
            lib.train.return_value.inplace_predict.return_value = p
            tm.fit_predict('xgboost', self.x, self.y, self.future)
            config = lib.train.call_args.args[0]
            self.assertEqual((config['device'], config['nthread']), ('cpu', 1))
            self.assertEqual(lib.DMatrix.call_args.kwargs['nthread'], 1)

            lib.train.return_value.predict.return_value = p
            tm.fit_predict('lightgbm', self.x, self.y, self.future)
            config = lib.train.call_args.args[0]
            self.assertEqual((config['device_type'], config['num_threads']), ('cpu', 1))
            self.assertEqual(lib.train.return_value.predict.call_args.kwargs['num_threads'], 1)

            cat = lib.CatBoostClassifier.return_value
            cat.predict_proba.return_value = np.column_stack((1 - p, p))
            np.testing.assert_array_equal(tm.fit_predict('catboost', self.x, self.y, self.future), p)
            config = lib.CatBoostClassifier.call_args.kwargs
            self.assertEqual((config['task_type'], config['thread_count']), ('CPU', 1))
            self.assertFalse(config['allow_writing_files'])
            self.assertEqual(cat.predict_proba.call_args.kwargs['thread_count'], 1)

    def test_invalid_input_and_output(self):
        for label in (np.ones_like(self.y), self.y[:-1], self.y*2, self.y[:, None]):
            with self.assertRaises(ValueError):
                tm.fit_predict('logistic', self.x, label, self.future)
        for name, variant in (('fake', 0), ('temporal', -1), ('logistic', True)):
            with self.assertRaises(ValueError):
                tm.fit_predict(name, self.x, self.y, self.future, variant)
        for future in (self.future[:, 1:], self.future[0], self.future * np.nan):
            with self.assertRaises(ValueError):
                tm.fit_predict('temporal', self.x, self.y, future)
        self.assertEqual(tm.fit_predict('temporal', self.x, self.y, self.future[:0]).size, 0)
        for bad in (np.zeros(3), np.full(len(self.future), np.nan), np.full(len(self.future), 1.1)):
            with patch.object(tm, '_trees', return_value=bad), self.assertRaises(ValueError):
                tm.fit_predict('catboost', self.x, self.y, self.future)

    @unittest.skipUnless(find_spec('xgboost'), 'optional xgboost wheel absent')
    def test_xgboost(self):
        self.check_family('xgboost')

    @unittest.skipUnless(find_spec('lightgbm'), 'optional lightgbm wheel absent')
    def test_lightgbm(self):
        self.check_family('lightgbm')

    @unittest.skipUnless(find_spec('catboost'), 'optional catboost wheel absent')
    def test_catboost(self):
        self.check_family('catboost')
