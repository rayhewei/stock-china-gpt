"""Small CPU classifiers for one ticker and one horizon at a time.

Callers supply causal, flattened lag windows and enforce the train/evaluation
cutoffs. Set BLAS thread limits before the worker imports NumPy. No model,
scaler or learned parameter is shared between calls.
"""
from importlib import import_module

import numpy as np

if __package__:
    from .models import _logits
else:
    from models import _logits


FAMILIES = ('logistic', 'xgboost', 'lightgbm', 'catboost', 'temporal')
VARIANTS = (0, 1)
SEED = 723


class ModelUnavailable(ImportError):
    """The requested optional CPU package or one of its libraries is absent."""


def _sigmoid(z):
    return 1 / (1 + np.exp(-np.clip(z, -30, 30)))


def _temporal(x, y, future, variant):
    """A time-delay MLP. Train the hidden layer and readout with full-batch Adam."""
    rng = np.random.default_rng(SEED)
    width = (8, 16)[variant]
    # Each lag has its own weights. The last input column supplies the bias.
    x = np.column_stack((x, np.ones(len(x))))
    hidden = rng.normal(0, 1 / np.sqrt(x.shape[1]), (x.shape[1], width))
    readout = rng.normal(0, 1 / np.sqrt(width), width + 1)
    readout[-1] = np.log(y.mean() / (1 - y.mean()))
    params = (hidden, readout)
    first = [np.zeros_like(w) for w in params]
    second = [np.zeros_like(w) for w in params]
    for step in range(1, 25):
        h = np.tanh(x @ hidden)
        error = (_sigmoid(h @ readout[:-1] + readout[-1]) - y) / len(y)
        dh = (error[:, None] * readout[:-1]) * (1 - h*h)
        gradients = (x.T @ dh, np.append(h.T @ error, error.sum()))
        for w, m, v, g in zip(params, first, second, gradients):
            g[:-1] += .002 * w[:-1]
            m[:] = .9*m + .1*g
            v[:] = .999*v + .001*g*g
            w -= .025 * (m / (1 - .9**step)) / (np.sqrt(v / (1 - .999**step)) + 1e-8)
    return _sigmoid(np.tanh(future @ hidden[:-1] + hidden[-1]) @ readout[:-1] + readout[-1])


def _trees(family, x, y, future, variant):
    try:
        lib = import_module(family)
    except (ImportError, OSError) as exc:
        raise ModelUnavailable(f'Cannot load {family} CPU library: {exc}') from exc

    rounds, depth = ((24, 2), (36, 3))[variant]
    if family == 'xgboost':
        params = dict(objective='binary:logistic', device='cpu', tree_method='hist',
                      max_depth=depth, eta=.08, min_child_weight=4, max_bin=32,
                      seed=SEED, nthread=1, verbosity=0)
        data = lib.DMatrix(x, label=y, nthread=1)
        model = lib.train(params, data, num_boost_round=rounds)
        return model.inplace_predict(future)
    if family == 'lightgbm':
        params = dict(objective='binary', device_type='cpu', max_depth=depth,
                      learning_rate=.08, num_leaves=2**depth, max_bin=31, lambda_l2=2.,
                      deterministic=True, force_col_wise=True, seed=SEED, num_threads=1,
                      verbosity=-1)
        try:
            model = lib.train(params, lib.Dataset(x, label=y), num_boost_round=rounds)
            return model.predict(future, num_threads=1)
        except lib.basic.LightGBMError as exc:
            raise RuntimeError(f'LightGBM fit or prediction failed: {exc}') from exc
    model = lib.CatBoostClassifier(
        iterations=rounds, depth=depth, learning_rate=.08, border_count=32,
        loss_function='Logloss', task_type='CPU', thread_count=1, random_seed=SEED,
        bootstrap_type='No', random_strength=0, verbose=False, allow_writing_files=False)
    try:
        model.fit(x, y)
        return model.predict_proba(future, thread_count=1)[:, 1]
    except lib.CatBoostError as exc:
        raise RuntimeError(f'CatBoost fit or prediction failed: {exc}') from exc


def fit_predict(family, X, y, X_eval, variant=0):
    """Return uncalibrated positive-class probabilities, one per evaluation row."""
    if family not in FAMILIES or type(variant) is not int or variant not in VARIANTS:
        raise ValueError('Unknown CPU model or variant')
    x, y, future = [np.ascontiguousarray(a, dtype=np.float64) for a in (X, y, X_eval)]
    if (x.ndim != 2 or future.ndim != 2 or x.shape[1] != future.shape[1]
            or not x.size or y.shape != (len(x),) or not np.isfinite(x).all()
            or not np.isfinite(future).all()):
        raise ValueError('Expected matching finite two-dimensional lag features and one label per row')
    if not np.array_equal(np.unique(y), [0, 1]):
        raise ValueError('Expected both binary classes in training')
    if not len(future):
        return np.empty(0)
    if family in ('logistic', 'temporal'):
        center = x.mean(axis=0)
        scale = np.maximum(x.std(axis=0), 1e-6)
        x = np.clip((x - center) / scale, -4, 4)
        future = np.clip((future - center) / scale, -4, 4)
        if family == 'logistic':
            scores = _logits(np.vstack((x, future)), y, slice(0, len(x)), (30, 100)[variant])
            p = _sigmoid(scores[len(x):])
        else:
            p = _temporal(x, y, future, variant)
    else:
        p = _trees(family, x, y, future, variant)
    p = np.asarray(p, dtype=np.float64)
    if p.shape != (len(future),) or not np.isfinite(p).all() or ((p < 0) | (p > 1)).any():
        raise ValueError(f'Invalid probability vector from {family}')
    return p
