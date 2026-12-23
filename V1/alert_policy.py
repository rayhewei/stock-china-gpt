"""Standing V1 objective and historical screen. No third-party dependencies."""

OBJECTIVE = (
    'Find tickers where at least one method achieves precision strictly above 90% '
    'on that ticker. Evaluate each ticker, method and horizon separately. '
    'Methods may differ or be shared. Results on other stocks cannot qualify, '
    'veto or pause a ticker. One eligible method suffices. Additional methods '
    'are optional corroboration. Never pool their wins or assume agreement '
    'improves precision. Measure that separately on frozen forward outcomes. '
    'Historical screening uses completed calls in 365 days, either at least 10 '
    'above 90% precision or at least 3 with no misses. This is not proof of '
    'future accuracy. Preserve execution, independent review and safety controls.'
)

STANDARD_MIN = 10
PERFECT_MIN = 3


def sample_gate(wins, n):
    """Accept counts or pandas Series. Use exact wins across the full sample."""
    standard = (n >= STANDARD_MIN) & (10 * wins > 9 * n)
    perfect = (n >= PERFECT_MIN) & (wins == n)
    return (wins <= n) & (standard | perfect)


def eligible_methods(base_names, registry):
    """Only released code may alert. Explicit administrative holds take precedence."""
    released = set(base_names) | {'challenger_'+key for key in registry['active']}
    return released - set(registry.get('paused', {}))


def alert_mask(live, eligible):
    return live.method.isin(eligible) & sample_gate(live.wins, live.n)
