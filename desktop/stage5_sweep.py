"""Bounded power search: bracket first, then bisect on the configured resolution grid."""
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP


FORMAL_PRECISION_DB = 0.5
FORMAL_INITIAL_STEP_DB = 2.0


def non_monotonic(completed):
    return any(weak < strong and a == "PASS" and b == "FAIL"
               for weak, a in completed.items() for strong, b in completed.items())


def next_power(completed, current, minimum, maximum, maximum_levels,
               precision=FORMAL_PRECISION_DB, origin=None):
    """Only completed formal levels establish the boundary; never interpolate a PASS.

    Expand geometrically from a single-sided result; bisect a bracket on a
    decimal grid anchored to the starting power. Off-grid configured endpoints
    may be tested exactly when clipping, but the search never leaves bounds.
    """
    if non_monotonic(completed):
        return None, "NON_MONOTONIC"
    d = lambda value: Decimal(str(value))
    quantum = d(precision)
    if not quantum.is_finite() or quantum <= 0:
        raise ValueError("搜索精度必须为正有限值")
    anchor = d(next(iter(completed), current) if origin is None else origin)
    lo, hi, cur = map(d, (minimum, maximum, current))
    passed, failed = quick_bracket(completed)
    if passed is not None and failed is not None and d(passed) - d(failed) <= quantum:
        return None, "ADJACENT_BOUNDARY"
    if len(completed) >= maximum_levels:
        return None, "MAX_LEVELS_REACHED"
    if passed is None or failed is None:
        # 2, 4, 8, ... dB (rounded up to a whole resolution increment).
        initial = max(quantum, (d(FORMAL_INITIAL_STEP_DB) / quantum).to_integral_value(rounding=ROUND_CEILING) * quantum)
        step = initial * (2 ** max(0, len(completed) - 1))
        candidate = min(hi, cur + step) if passed is None else max(lo, cur - step)
    else:
        weak, strong = d(failed), d(passed)
        first = ((weak - anchor) / quantum).to_integral_value(rounding=ROUND_FLOOR) + 1
        last = ((strong - anchor) / quantum).to_integral_value(rounding=ROUND_CEILING) - 1
        midpoint = ((weak + strong) / 2 - anchor) / quantum
        index = min(last, max(first, midpoint.to_integral_value(rounding=ROUND_HALF_UP)))
        candidate = anchor + index * quantum
        if not weak < candidate < strong:
            raise ValueError("无法在通过/失败区间内生成新的搜索档位")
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
