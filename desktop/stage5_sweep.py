"""Choose the next adjacent power from completed results within one task."""


def non_monotonic(completed):
    return any(weak < strong and a == "PASS" and b == "FAIL"
               for weak, a in completed.items() for strong, b in completed.items())


def next_power(completed, current, minimum, maximum, maximum_levels):
    if non_monotonic(completed):
        return None, "NON_MONOTONIC"
    if any(completed.get(power - 1) == "FAIL" for power, result in completed.items() if result == "PASS"):
        return None, "ADJACENT_BOUNDARY"
    if len(completed) >= maximum_levels:
        return None, "MAX_LEVELS_REACHED"
    step = -1 if "PASS" in completed.values() else 1
    candidate = current + step
    while candidate in completed:
        candidate += step
    if not minimum <= candidate <= maximum:
        return None, "POWER_BOUND_REACHED"
    return candidate, None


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
