"""Bounded linear formal search and existing coarse/fine quick search."""
from decimal import Decimal


FORMAL_PRECISION_DB = 0.5
FORMAL_INITIAL_STEP_DB = 1.0


def non_monotonic(completed):
    return any(weak < strong and a == "PASS" and b == "FAIL"
               for weak, a in completed.items() for strong, b in completed.items())


def next_power(completed, current, minimum, maximum, maximum_levels,
               precision=FORMAL_PRECISION_DB, origin=None, *, fine=False):
    """Walk 1 dB until bracketed, then walk the configured fine step.
    
    origin remains accepted for compatibility; no expanding or midpoint grid.
    Rechecks are scheduled by the runner, which retains both batch records.
    """
    if non_monotonic(completed):
        return None, "NON_MONOTONIC"
    d = lambda value: Decimal(str(value))
    quantum = d(precision)
    if not quantum.is_finite() or quantum <= 0:
        raise ValueError("搜索精度必须为正有限值")
    lo, hi, cur = map(d, (minimum, maximum, current))
    passed, failed = quick_bracket(completed)
    if passed is not None and failed is not None and d(passed) - d(failed) <= quantum:
        return None, "ADJACENT_BOUNDARY"
    if len(completed) >= maximum_levels:
        return None, "MAX_LEVELS_REACHED"
    step = min(d(FORMAL_INITIAL_STEP_DB), quantum) if fine else d(FORMAL_INITIAL_STEP_DB)
    if passed is None:
        candidate = min(hi, cur + step)
    elif failed is None:
        candidate = max(lo, cur - step)
    else:
        candidate = d(passed) - min(quantum, d(FORMAL_INITIAL_STEP_DB))
    value = float(candidate)
    if not lo <= candidate <= hi or value == current or value in completed:
        return None, "POWER_BOUND_REACHED"
    return value, None


QUICK_PRECISION_DB = 0.5


def quick_bracket(completed):
    """Weakest PASS and strongest FAIL, assuming a monotonic boundary."""
    passed = min((p for p, v in completed.items() if v == "PASS"), default=None)
    failed = max((p for p, v in completed.items() if v == "FAIL"), default=None)
    return passed, failed


def next_quick_power(completed, current, minimum, maximum, initial_step, maximum_levels):
    """Bracket first, then refine with 5/2/1/0.5 dB steps to <=0.5 dB."""
    passed, failed = quick_bracket(completed)
    if non_monotonic(completed):
        return None, "NON_MONOTONIC", None
    if passed is not None and failed is not None:
        width = round(passed - failed, 8)
        if 0 < width <= QUICK_PRECISION_DB:
            return None, "QUICK_BOUNDARY", None
    if len(completed) >= maximum_levels:
        return None, "MAX_LEVELS_REACHED", None
    if passed is None:
        candidate = min(maximum, round(current + initial_step, 8))
        step = initial_step
        reason = "QUICK_NO_PASS"
    elif failed is None:
        candidate = max(minimum, round(current - initial_step, 8))
        step = initial_step
        reason = "MIN_POWER_REACHED"
    else:
        # A step no larger than half the bracket shrinks it efficiently.
        # If the bracket is between 0.5 and 1 dB, 0.5 remains strictly inside.
        step = next((s for s in (5, 2, 1, 0.5) if s <= width / 2), 0.5)
        candidate = round(passed - step, 8)
        reason = "NON_MONOTONIC"
        if not failed < candidate < passed:
            return None, reason, None
    if candidate == current or candidate in completed:
        return None, reason, None
    if not minimum <= candidate <= maximum:
        return None, "POWER_BOUND_REACHED", None
    return candidate, None, step
