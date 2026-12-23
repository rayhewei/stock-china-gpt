"""Shared screens for completed predictions. Also usable by the stdlib Slack job."""

STANDARD_MIN = 10
PERFECT_MIN = 3


def sample_gate(wins, n):
    """Accept counts or pandas Series. Use exact wins across the full sample."""
    standard = (n >= STANDARD_MIN) & (10 * wins > 9 * n)
    perfect = (n >= PERFECT_MIN) & (wins == n)
    return (wins <= n) & (standard | perfect)


def method_gate(dates, lower95):
    return (dates >= 30) & (lower95 > .90)


def alert_mask(live, eligible):
    return (live.method.isin(eligible)
            & sample_gate(live.wins, live.n)
            & method_gate(live.dates_method, live.lower95_method))
