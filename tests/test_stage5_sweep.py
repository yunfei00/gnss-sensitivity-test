import pytest

from desktop.stage4_fixed import run_task
from desktop.stage5_sweep import next_power
from test_stage4_fixed import Gss, Phone, plan


@pytest.mark.parametrize("start, expected", [(-120, [-120, -121, -122]), (-124, [-124, -123, -122, -121])])
def test_search_two_directions(tmp_path, start, expected):
    gss = Gss()
    result = run_task(plan(mode="search", power_dbm=start), gss, Phone(gss=gss, passing_through=-121), tmp_path)
    assert result["confirmed_threshold_dbm"] == -121
    assert result["reason"] == "ADJACENT_BOUNDARY"
    assert [item["power_dbm"] for item in result["levels"]] == expected
    assert all(item["valid"] == 20 for item in result["levels"])


@pytest.mark.parametrize("bounds, reason", [({"minimum_dbm":-121}, "POWER_BOUND_REACHED"),
                                           ({"maximum_levels":1}, "MAX_LEVELS_REACHED")])
def test_search_limit_does_not_invent_boundary(tmp_path, bounds, reason):
    result = run_task(plan(mode="search", **bounds), Gss(), Phone(), tmp_path)
    assert result["reason"] == reason
    assert result["confirmed_threshold_dbm"] is None
    assert result["weakest_tested_pass_dbm"] is not None


def test_completed_results_reused_and_contradiction_reported():
    assert next_power({-122:"FAIL", -123:"PASS"}, -123, -130, -110, 20) == (None, "NON_MONOTONIC")
    assert next_power({-121:"FAIL", -122:"FAIL"}, -122, -130, -110, 20) == (-120, None)
    assert next_power({-121:"PASS", -122:"FAIL"}, -121, -130, -110, 20) == (None, "ADJACENT_BOUNDARY")


def test_result_directory_not_overwritten(tmp_path):
    evidence = tmp_path / "existing"
    evidence.write_text("retain")
    with pytest.raises(FileExistsError):
        run_task(plan(mode="search"), Gss(), Phone(), tmp_path)
    assert evidence.read_text() == "retain"
