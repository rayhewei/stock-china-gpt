"""Single-stock closing signals. Scores and cutoffs are frozen before 2026."""
import numpy as np
import pandas as pd

BASE_NAMES = ("breakout", "pullback", "reversal", "logistic")
HORIZON = 5


def _logits(x, y, train, penalty):
    """Ridge logistic regression via Newton iterations, with free intercept."""
    design = np.column_stack((np.ones(len(x)), x))
    a = design[train]
    target = y[train]
    beta = np.zeros(a.shape[1])
    ridge = penalty * np.eye(len(beta))
    ridge[0, 0] = 0
    for _ in range(12):
        p = 1 / (1 + np.exp(-np.clip(a @ beta, -30, 30)))
        grad = a.T @ (p - target) + ridge @ beta
        hessian = (a.T * (p * (1 - p))) @ a + ridge
        delta = np.linalg.solve(hessian, grad)
        beta -= delta
        if np.max(np.abs(delta)) < 1e-6:
            break
    return design @ beta


def _cutoff(score, y, train, valid, horizon=HORIZON):
    """Compare training quantiles by conservative validation precision."""
    best, cutoff = -1, np.inf
    for threshold in np.quantile(score[train], [.99, .975, .95, .90]):
        # Thin overlapping outcomes so one rally cannot count as five wins.
        last, n, hits = -horizon, 0, 0
        for i in np.flatnonzero(valid & (score >= threshold)):
            if i - last >= horizon:
                last = i
                n += 1
                hits += int(y[i])
        if n < 5 or not hits:
            continue
        # Wilson lower score (z=1), used for ranking only.
        quality = (hits + .5 - np.sqrt(hits * (1 - hits / n) + .25)) / (n + 1)
        if quality > best:
            best, cutoff = quality, threshold
    return cutoff


def _targets(o, h, l, v, end, horizon=HORIZON):
    """Buy on t+1, then test the highs on t+2 through the horizon (T+1)."""
    # Prices have three decimal places. Compare integers for strict thresholds.
    high = (h.iloc[:end] * 1000).round().rolling(horizon - 1).max().shift(-horizon)
    entry = (o.iloc[:end] * 1000).round().shift(-1)
    tradable = ((h.iloc[:end] > l.iloc[:end]) & (v.iloc[:end] > 0)).shift(-1, fill_value=False)
    y = np.zeros(len(o), dtype=bool)
    y[:end] = (tradable & (100 * high > (115 if horizon==10 else 110) * entry)).to_numpy()
    return y


def signals(df, seed=None, expression=None, *, candidates=None):
    from candles import PREFIX, detect, split
    if expression and expression.startswith(PREFIX):
        candidates = {f'challenger_{seed}':expression}
        seed = expression = None
    if not candidates or not any(src.startswith(PREFIX) for src in candidates.values()):
        return _signals(df,seed,expression,candidates=candidates)
    # Apply the pattern before overlap suppression. Compute each shared filter once.
    patterns = detect(df)
    parsed = {name:split(src) for name,src in candidates.items()}
    filters = {src:src for _,src in parsed.values() if src}
    base = _signals(df,candidates=filters)
    result = {name:base[name] for name in BASE_NAMES}
    eligible = pd.to_datetime(df.date).dt.year>=2026
    for name,(pattern,src) in parsed.items():
        mask = base[src] if src else eligible
        result[name] = mask & patterns[pattern] if pattern else mask
    return result


def _signals(df, seed=None, expression=None, *, candidates=None, horizon=HORIZON):
    """Return {name: Boolean Series} for chronological daily bars of one ticker.

    True at close t targets an entry at open t+1. Training uses 2015–2022
    and cutoff selection uses 2023–2025. For short IPO histories use the
    first 70% of pre-2026 bars for training and the rest for validation.
    The final five labels of each split are excluded. Insufficient history
    or no supported cutoff gives all False. A nonnegative integer seed adds
    one reproducible randomized feature model without altering base models.
    """
    names = BASE_NAMES + (() if seed is None else (f"challenger_{seed}",))
    if candidates:
        if seed is not None or expression is not None:
            raise ValueError('choose one candidate interface')
        names += tuple(candidates)
    result = {name: pd.Series(False, index=df.index, dtype=bool) for name in names}
    dates = pd.to_datetime(df["date"].astype(str))
    if dates.hasnans or not dates.is_monotonic_increasing or not dates.is_unique:
        raise ValueError("Expected unique daily dates in ascending order")
    d = df.loc[dates >= "2015-01-01"].reset_index(drop=True)
    year = dates[dates >= "2015-01-01"].dt.year.to_numpy()
    end = np.searchsorted(year, 2026)
    split = np.searchsorted(year, 2023)
    if end < 250 or end == len(d):
        return result
    if split < 250:
        split = int(.70 * end)

    o, h, l, c, v = (d[k].astype(float) for k in ("open", "high", "low", "close", "volume"))
    r = c.pct_change(fill_method=None)
    raw = np.column_stack([
        r, r.abs(), c / c.shift(5) - 1, c / c.shift(20) - 1,
        r.rolling(5).std(), r.rolling(20).std(),
        np.log1p(v) - np.log1p(v.shift().rolling(20).mean()),
        c / h.shift().rolling(20).max() - 1,
        (c - l) / (h - l).replace(0, np.nan).fillna(1),
        (h - l) / c.shift(), c / o - 1,
        r.rolling(10).max(), r.rolling(10).min(),
    ])
    idx = np.arange(len(d))
    usable = np.isfinite(raw).all(axis=1) & (v.to_numpy() > 0)
    train = usable & (idx + horizon < split)
    valid = usable & (idx >= split) & (idx + horizon < end)
    if train.sum() < 100 or valid.sum() < 50:
        return result

    y = _targets(o, h, l, v, end, horizon)
    if np.unique(y[train]).size < 2:
        return result

    ref = raw[train]
    x = np.clip((raw - ref.mean(0)) / ref.std(0).clip(min=1e-6), -4, 4)
    x[~usable] = 0
    day, _, week, month, fast, slow, volume, peak, finish, span, body, surge, drop = x.T
    activity = .6 * fast + .4 * slow
    scores = [
        activity + .7 * volume + .5 * peak + .4 * day + .2 * finish,
        activity + .6 * month + .6 * surge - .5 * day - .3 * week,
        activity - .5 * week - .4 * drop + .4 * finish + .3 * volume,
        _logits(x, y, train, 30),
    ]
    def candidate_score(source,features):
        from formula import score as formula_score
        if source.startswith('discover:'):
            from features import score as rolling_score
            return rolling_score(source,d)
        return formula_score(source,features)

    if candidates:
        scores.extend(candidate_score(source,x) for source in candidates.values())
    elif expression is not None:
        scores.append(candidate_score(expression,x))
    elif seed is not None:
        rng = np.random.default_rng(seed)
        # Random pairwise interactions plus a random subset of main effects.
        left, right = rng.integers(x.shape[1], size=(2, 8))
        subset = rng.choice(x.shape[1], 9, replace=False)
        features = np.column_stack((x[:, subset], x[:, left] * x[:, right]))
        scores.append(_logits(features, y, train, rng.uniform(20, 120)))

    breakout = None
    for name, score in zip(names, scores):
        finite = np.isfinite(score)
        if (train & finite).sum()<100 or (valid & finite).sum()<50:
            continue
        source = '' if name in BASE_NAMES else (candidates[name] if candidates else expression or '')
        if source.startswith('discover:') and ':breakout|' in source:
            ref = train & finite & breakout
            if ref.sum()<20:
                continue
            cutoff = np.quantile(score[ref],.8)
            finite = finite & breakout
        else:
            cutoff = _cutoff(score, y, train & finite, valid & finite, horizon)
        if name=='breakout':
            breakout = score>=cutoff
        result[name].iloc[len(df) - len(d):] = usable & finite & (idx >= end) & (score >= cutoff)
    return result
