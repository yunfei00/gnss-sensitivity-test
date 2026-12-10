import pytest

from desktop.stage4_fixed import run_task
from desktop.stage5_sweep import next_power
from test_stage4_fixed import Gss, Phone, plan


@pytest.mark.parametrize("start, expected", [(-120, [-120, -121, -122, -121.5, -121.5]),
                                            (-124, [-124, -123, -122, -121, -121.5, -121.5])])
def test_search_two_directions(tmp_path, start, expected):
    gss = Gss()
    result = run_task(plan(mode="search", power_dbm=start), gss, Phone(gss=gss, passing_through=-121), tmp_path)
    assert result["confirmed_threshold_dbm"] == -121
    assert result["reason"] == "ADJACENT_BOUNDARY"
    assert result["search_bracket_width_db"] == 0.5
    assert result["search_fail_dbm"] == -121.5
    assert [item["power_dbm"] for item in result["levels"]] == expected
    assert all(item["valid"] == (19 if item["verdict"] == "PASS" else 2)
               for item in result["levels"])


@pytest.mark.parametrize("bounds, reason", [({"minimum_dbm":-121}, "POWER_BOUND_REACHED"),
                                           ({"maximum_levels":1}, "MAX_LEVELS_REACHED")])
def test_search_limit_does_not_invent_boundary(tmp_path, bounds, reason):
    result = run_task(plan(mode="search", **bounds), Gss(), Phone(), tmp_path)
    assert result["reason"] == reason
    assert result["confirmed_threshold_dbm"] is None
    assert result["weakest_tested_pass_dbm"] is not None


def test_completed_results_reused_and_contradiction_reported():
    assert next_power({-122:"FAIL", -123:"PASS"}, -123, -130, -110, 20) == (None, "NON_MONOTONIC")
    assert next_power({-124:"FAIL", -122:"FAIL"}, -122, -130, -110, 20) == (-121, None)
    assert next_power({-121:"PASS", -122:"FAIL"}, -121, -130, -110, 20) == (-121.5, None)
    assert next_power({-121:"PASS", -121.5:"FAIL"}, -121.5, -130, -110, 20) == (None, "ADJACENT_BOUNDARY")


def test_result_directory_not_overwritten(tmp_path):
    evidence = tmp_path / "existing"
    evidence.write_text("retain")
    with pytest.raises(FileExistsError):
        run_task(plan(mode="search"), Gss(), Phone(), tmp_path)
    assert evidence.read_text() == "retain"


@pytest.mark.parametrize("precision", [0.25, 0.5, 1.0, 0.3])
@pytest.mark.parametrize("start", [-120.5, -135.25])
def test_formal_fine_walk_fractional_powers(tmp_path, precision, start):
    threshold = -129.31
    gss = Gss()
    phone = Phone(gss=gss, passing_through=threshold)
    result = run_task(plan(mode="search", power_dbm=start, search_precision_db=precision),
                      gss, phone, tmp_path)
    assert result["status"] == "FINISHED" and result["reason"] == "ADJACENT_BOUNDARY"
    assert result["search_fail_dbm"] < threshold <= result["confirmed_threshold_dbm"]
    assert 0 < result["search_bracket_width_db"] <= precision
    powers = [level["power_dbm"] for level in result["levels"]]
    assert len(powers) <= 25
    assert all(powers.count(p) <= 2 for p in powers)
    assert powers[-1] == result["search_fail_dbm"]
    assert result["levels"][-1]["boundary_recheck"]
    assert all(-140 <= value <= -110 for value in powers)
    assert all(level["valid"] == (19 if level["verdict"] == "PASS" else 2)
               for level in result["levels"])
    assert phone.calls == sum(level["valid"] for level in result["levels"])


def test_formal_search_off_grid_bounds_and_invalid_precision():
    for value in (0, -0.5, float("nan"), 31, 0.00001):
        with pytest.raises(ValueError):
            plan(mode="search", search_precision_db=value)
    completed = {-120: "PASS", -121.1: "FAIL"}
    candidate, reason = next_power(completed, -121.1, -121.1, -110, 25, .5, -120)
    assert -121.1 < candidate < -120 and reason is None


def test_formal_no_pass_never_confirms(tmp_path):
    gss = Gss()
    result = run_task(plan(mode="search"), gss, Phone(gss=gss, passing_through=-100), tmp_path)
    assert result["reason"] == "POWER_BOUND_REACHED"
    assert result["confirmed_threshold_dbm"] is None


@pytest.mark.parametrize("start,threshold,old_floor,old_ceiling", [
    (-158, -162.3, -160, -140),
    (-142, -136.3, -160, -140),
])
def test_formal_search_crosses_legacy_manual_boundaries(tmp_path, start, threshold, old_floor, old_ceiling):
    gss = Gss()
    phone = Phone(gss=gss, passing_through=threshold)
    result = run_task(plan(mode="search", power_dbm=start, minimum_dbm=-180, maximum_dbm=-100),
                      gss, phone, tmp_path)
    powers = [level["power_dbm"] for level in result["levels"]]
    assert min(powers) < old_floor or max(powers) > old_ceiling
    assert all(-180 <= power <= -100 for power in powers)
    assert result["reason"] == "ADJACENT_BOUNDARY"
    assert result["search_fail_dbm"] < threshold <= result["confirmed_threshold_dbm"]
    assert 0 < result["search_bracket_width_db"] <= .5
    assert all(level["valid"] == (19 if level["verdict"] == "PASS" else 2)
               for level in result["levels"])


def test_formal_all_pass_stops_at_calibration_floor_without_threshold(tmp_path):
    gss = Gss()
    result = run_task(plan(mode="search", power_dbm=-158, minimum_dbm=-163, maximum_dbm=-100),
                      gss, Phone(gss=gss, passing_through=-190), tmp_path)
    assert [level["power_dbm"] for level in result["levels"]] == [-158, -159, -160, -161, -162, -163]
    assert result["reason"] == "POWER_BOUND_REACHED"
    assert result["weakest_tested_pass_dbm"] == -163
    assert result["confirmed_threshold_dbm"] is None


@pytest.mark.parametrize("recheck_pass", [False, True])
def test_recheck_boundary_from_initial_failure(tmp_path, recheck_pass):
    class VisitingGss(Gss):
        def __init__(self):
            self.visits = {}
        def set_power_dbm(self, value):
            super().set_power_dbm(value)
            self.visits[value] = self.visits.get(value, 0) + 1

    class FluctuatingPhone(Phone):
        def attempt(self, reference, observation_s):
            power = self.gss.power
            self.passing_through = -160 if recheck_pass and self.gss.visits.get(-160, 0) >= 2 else -159.5
            return super().attempt(reference, observation_s)

    gss = VisitingGss()
    phone = FluctuatingPhone(gss=gss)
    result = run_task(plan(mode="search", power_dbm=-160, minimum_dbm=-180, maximum_dbm=-100),
                      gss, phone, tmp_path)
    levels = result["levels"]
    assert [level["power_dbm"] for level in levels[:4]] == [-160, -159, -159.5, -160]
    assert [level["verdict"] for level in levels[:3]] == ["FAIL", "PASS", "PASS"]
    assert levels[3]["boundary_recheck"] and levels[3]["power_visit"] == 2
    if recheck_pass:
        assert [level["power_dbm"] for level in levels[4:]] == [-160.5, -160.5]
        assert levels[3]["verdict"] == "PASS"
        assert result["search_unstable_powers_dbm"] == [-160]
        assert result["search_pass_dbm"] == -160
        assert result["reason"] == "UNSTABLE_BOUNDARY"
        assert result["confirmed_threshold_dbm"] is None
    else:
        assert len(levels) == 4 and levels[3]["verdict"] == "FAIL"
        assert result["confirmed_threshold_dbm"] == -159.5
        assert result["reason"] == "ADJACENT_BOUNDARY"


def test_recheck_counts_towards_batch_limit(tmp_path):
    gss = Gss()
    result = run_task(plan(mode="search", power_dbm=-160, minimum_dbm=-180, maximum_dbm=-100,
                           maximum_levels=3),
                      gss, Phone(gss=gss, passing_through=-159.5), tmp_path)
    assert len(result["levels"]) == 3
    assert result["reason"] == "MAX_LEVELS_REACHED"
    assert result["confirmed_threshold_dbm"] is None
