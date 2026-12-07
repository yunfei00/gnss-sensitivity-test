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
