from dataclasses import replace
from threading import Event

import pytest

from desktop.core import DeviceError, LinkError
from desktop.stage4_fixed import TestPlan, run_task


class Gss:
    power = None
    stopped = False

    def preflight(self): return {"identity": "fixture"}
    def start_scenario(self, _): pass
    def set_power_dbm(self, value): self.power = value
    def verify_power_dbm(self, value): return self.power == value
    def safe_stop(self):
        self.stopped = True
        return True


class Phone:
    def __init__(self, verdicts=(), gss=None, passing_through=None):
        self.results = iter(verdicts)
        self.calls = 0
        self.prepared = 0
        self.gss = gss
        self.passing_through = passing_through
        self.stopped = False

    def preflight(self): return {"app_version": "fixture", "model": "fixture"}
    def prepare(self, mode):
        assert mode == "COLD"
        self.prepared += 1

    def attempt(self, reference, observation_s):
        self.calls += 1
        assert self.calls == self.prepared
        verdict = next(self.results, "PASS")
        if self.passing_through is not None and self.gss.power < self.passing_through:
            verdict = "FAIL"
        if verdict == "LOST":
            raise LinkError("USB lost")
        if verdict == "INVALID":
            return {"integrity": "INVALID", "reason": "bad frame"}
        return dict(status="OBSERVED", integrity="COMPLETE", source="GPS_PROVIDER",
                    t0_monotonic_ns=1, first_fix_elapsed_realtime_ns=1000000001,
                    latitude=reference["latitude"], longitude=reference["longitude"],
                    used_in_fix=8 if verdict == "PASS" else 2, satellite_elapsed_ns=1000000001,
                    satellite_association="POST_FIX_CALLBACK", visible_satellites=8)

    def stop_run(self):
        self.stopped = True
        return True


def plan(**changes):
    return replace(TestPlan(-120, 0, 0, "scene", "cal", settle_s=0), **changes)


@pytest.mark.parametrize("sequence,conclusion,valid,passed,failed", [
    (["PASS"] * 20, "PASS", 19, 19, 0),
    (["FAIL"] + ["PASS"] * 19, "PASS", 20, 19, 1),
    (["FAIL"] * 20, "FAIL", 2, 0, 2),
    (["PASS"] * 8 + ["FAIL"] + ["PASS"] * 5 + ["FAIL"], "FAIL", 15, 13, 2),
    (["PASS"] * 18 + ["FAIL", "FAIL"], "FAIL", 20, 18, 2),
])
def test_formal_stops_when_result_is_irrevocable(tmp_path, sequence, conclusion, valid, passed, failed):
    phone = Phone(sequence)
    gss = Gss()
    events = []
    result = run_task(plan(), gss, phone, tmp_path, notify=lambda kind, data: events.append((kind, data)))
    assert result["status"] == "FINISHED" and result["verdict"] == conclusion
    level, = result["levels"]
    assert level["valid"] == phone.calls == len(level["attempts"]) == valid
    assert level["passed"] == passed and level["failed"] == failed
    assert level["skipped_valid"] == 20 - valid
    assert level["success_rate"] == passed / valid
    assert level["completion_reason"] == ("PASS_TARGET_REACHED" if conclusion == "PASS" else "FAIL_LIMIT_REACHED")
    assert result["formal_sample_policy"] == {"maximum_valid": 20, "required_pass": 19,
                                             "failure_limit": 2, "early_decision": True}
    finished, = [data for kind, data in events if kind == "FORMAL_LEVEL"]
    assert finished["valid"] == valid and finished["verdict"] == conclusion
    assert phone.stopped and gss.stopped


def test_invalid_not_counted_towards_two_failures(tmp_path):
    phone = Phone(["FAIL", "INVALID", "PASS", "FAIL", "PASS"])
    result = run_task(plan(), Gss(), phone, tmp_path)
    level, = result["levels"]
    assert result["verdict"] == "FAIL"
    assert (level["valid"], level["failed"], level["invalid"], phone.calls) == (3, 2, 1, 4)
    assert level["skipped_valid"] == 17


@pytest.mark.parametrize("count", [1, 3, 5, 7, 10])
def test_quick_has_its_own_attempt_count(tmp_path, count):
    phone = Phone()
    result = run_task(plan(mode="quick", quick_count=count, power_dbm=-128.5), Gss(), phone, tmp_path)
    assert result["mode"] == "quick" and "verdict" not in result
    assert len(result["levels"]) == 1
    assert result["levels"][0]["power_dbm"] == -128.5
    assert len(result["levels"][0]["attempts"]) == count == phone.calls
    assert result["levels"][0]["attempts"][0]["visible_satellites"] == 8


def test_count_invalid_and_resume_valid_collection(tmp_path):
    phone = Phone(["INVALID", "FAIL", "INVALID"])
    result = run_task(plan(), Gss(), phone, tmp_path)
    assert result["verdict"] == "PASS"
    assert (result["levels"][0]["valid"], result["levels"][0]["invalid"], phone.calls) == (20, 2, 22)


@pytest.mark.parametrize("sequence, overrides, expected", [
    (["INVALID"] * 4, {}, 3),
    (["INVALID", "PASS", "INVALID", "PASS", "INVALID"], {"maximum_invalid": 3}, 5),
    (["PASS", "LOST"], {}, 2),
])
def test_device_abort_preserves_trials(tmp_path, sequence, overrides, expected):
    result = run_task(plan(**overrides), Gss(), Phone(sequence), tmp_path)
    assert result["status"] == "PAUSED"
    assert len(result["levels"][0]["attempts"]) == expected
    assert result["levels"][0]["attempts"][-1]["status"] == "INVALID"


def test_power_set_failure_has_invalid_record(tmp_path):
    class BrokenGss(Gss):
        def set_power_dbm(self, _):
            raise DeviceError("no response")
    phone = Phone()
    result = run_task(plan(), BrokenGss(), phone, tmp_path)
    assert result["status"] == "PAUSED" and phone.calls == 0
    assert result["levels"][0]["attempts"][0]["status"] == "INVALID"


@pytest.mark.parametrize("mode", ["quick", "fixed", "search"])
def test_stop_preserves_completed_data(tmp_path, mode):
    event = Event()
    def notify(kind, _):
        if kind == "ATTEMPT":
            event.set()
    result = run_task(plan(mode=mode, quick_count=5), Gss(), Phone(), tmp_path, event, notify)
    assert result["status"] == "STOPPED"
    assert result["levels"][0]["valid"] == 1


@pytest.mark.parametrize("step", [5, 2, 1, 0.5])
@pytest.mark.parametrize("start,threshold", [(-120,-125), (-130,-125.3), (-120,-120.0), (-120,-139.8)])
def test_quick_sweep_refines_to_half_db(tmp_path, step, start, threshold):
    gss = Gss()
    phone = Phone(gss=gss, passing_through=threshold)
    result = run_task(plan(mode="quick", power_dbm=start, quick_sweep=True, quick_step_db=step,
                           quick_count=3, maximum_levels=200), gss, phone, tmp_path)
    assert result["status"] == "FINISHED" and result["reason"] == "QUICK_BOUNDARY"
    assert result["quick_boundary_found"] is True
    assert result["quick_failed_dbm"] < threshold <= result["quick_candidate_dbm"]
    assert 0 < result["quick_bracket_width_db"] <= 0.5
    powers = [level["power_dbm"] for level in result["levels"]]
    assert len(powers) == len(set(powers))
    assert all(-140 <= power <= -110 for power in powers)
    assert result["confirmed_threshold_dbm"] is None
    assert phone.calls == 3 * len(powers)
    assert phone.stopped and gss.stopped


def test_quick_sweep_coarse_failure_refines_instead_of_stopping(tmp_path):
    gss = Gss()
    result = run_task(plan(mode="quick", quick_sweep=True, quick_step_db=5, maximum_levels=200),
                      gss, Phone(gss=gss, passing_through=-125), tmp_path)
    assert [level["power_dbm"] for level in result["levels"]] == [-120,-125,-130,-127,-126,-125.5]
    assert result["quick_candidate_dbm"] == -125
    assert result["quick_failed_dbm"] == -125.5


def test_quick_sweep_all_fail_stops_at_upper_bound_without_candidate(tmp_path):
    gss = Gss()
    result = run_task(plan(mode="quick", quick_sweep=True, quick_step_db=5,
                           quick_maximum_dbm=-110, maximum_levels=200),
                      gss, Phone(gss=gss, passing_through=-100), tmp_path)
    assert result["reason"] == "QUICK_NO_PASS"
    assert not result["quick_boundary_found"]
    assert result["quick_candidate_dbm"] is None
    assert [level["power_dbm"] for level in result["levels"]] == [-120,-115,-110]


def test_quick_sweep_invalid_retried_and_floor_not_crossed(tmp_path):
    gss = Gss()
    phone = Phone(["INVALID", "PASS"])
    result = run_task(plan(mode="quick", quick_sweep=True, quick_step_db=5,
                           quick_minimum_dbm=-122.5, maximum_levels=200), gss, phone, tmp_path)
    assert result["reason"] == "MIN_POWER_REACHED"
    assert [level["power_dbm"] for level in result["levels"]] == [-120,-122.5]
    assert result["quick_candidate_dbm"] == -122.5
    assert result["levels"][0]["invalid"] == 1
    assert result["levels"][0]["valid"] == 1


def test_quick_sweep_stop_prevents_next_level(tmp_path):
    event = Event()
    gss = Gss()
    phone = Phone()
    def notify(kind, data):
        if kind == "QUICK_LEVEL":
            event.set()
    result = run_task(plan(mode="quick", quick_sweep=True, maximum_levels=200), gss, phone, tmp_path, event, notify)
    assert result["status"] == "STOPPED"
    assert len(result["levels"]) == phone.calls == 1
    assert result["quick_candidate_dbm"] == -120
    assert gss.stopped and phone.stopped


def test_quick_search_continues_beyond_old_manual_floor(tmp_path):
    gss = Gss()
    phone = Phone(gss=gss, passing_through=-162.3)
    result = run_task(plan(mode="quick", power_dbm=-145, quick_sweep=True,
                           quick_step_db=5, quick_minimum_dbm=-180,
                           quick_maximum_dbm=-100, maximum_levels=200),
                      gss, phone, tmp_path)
    powers = [level["power_dbm"] for level in result["levels"]]
    assert -160 in powers and -165 in powers
    assert result["quick_boundary_found"] is True
    assert result["quick_candidate_dbm"] == -162
    assert result["quick_failed_dbm"] == -162.5
    assert all(-180 <= power <= -100 for power in powers)
    assert result["confirmed_threshold_dbm"] is None


def test_quick_all_pass_respects_actual_calibration_limit(tmp_path):
    gss = Gss()
    phone = Phone(gss=gss, passing_through=-190)
    result = run_task(plan(mode="quick", power_dbm=-145, quick_sweep=True,
                           quick_step_db=5, quick_minimum_dbm=-162.5,
                           quick_maximum_dbm=-100, maximum_levels=200),
                      gss, phone, tmp_path)
    powers = [level["power_dbm"] for level in result["levels"]]
    assert powers == [-145, -150, -155, -160, -162.5]
    assert result["reason"] == "MIN_POWER_REACHED"
    assert result["quick_boundary_found"] is False
    assert result["quick_candidate_dbm"] == -162.5
    assert result["confirmed_threshold_dbm"] is None


@pytest.mark.parametrize("mode", ["quick", "fixed", "search"])
@pytest.mark.parametrize("window", [60, 30])
def test_workflow_passes_observation_window_without_changing_ttff_threshold(tmp_path, mode, window):
    class LatePhone(Phone):
        def attempt(self, reference, observation_s):
            assert observation_s == window
            raw = super().attempt(reference, observation_s)
            raw["first_fix_elapsed_realtime_ns"] = 25_000_000_001
            raw["satellite_elapsed_ns"] = 25_000_000_001
            return raw

    assert plan().observation_s == 30
    result = run_task(plan(mode=mode, observation_s=window, maximum_levels=1),
                      Gss(), LatePhone(), tmp_path)
    level = result["levels"][0]
    assert level["failed"] == (1 if mode == "quick" else 2)
    assert all(row["status"] == "FAIL" and row["ttff_s"] == 25
               for row in level["attempts"])
    assert result["plan"]["observation_s"] == window


def test_failed_and_invalid_screenshots_before_next_attempt_and_independent_of_verdict(tmp_path):
    import base64
    import json
    from desktop.failure_screenshot import screenshot_path
    png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jR1sAAAAASUVORK5CYII=")
    class ScreenshotPhone(Phone):
        def __init__(self):
            super().__init__(["PASS", "FAIL", "INVALID", "FAIL"])
            self.captures = []
        def capture_failure_screenshot(self):
            self.captures.append(self.calls)
            assert self.prepared == self.calls
            persisted = json.loads((tmp_path / "task.json").read_text(encoding="utf8"))
            assert len(persisted["levels"][0]["attempts"]) == self.calls
            if self.calls == 3:
                raise LinkError("截图失败")
            return png
    phone = ScreenshotPhone()
    result = run_task(plan(), Gss(), phone, tmp_path)
    level, = result["levels"]
    assert result["status"] == "FINISHED" and result["verdict"] == "FAIL"
    assert phone.captures == [2, 3, 4]
    assert (level["passed"], level["failed"], level["invalid"]) == (1, 2, 1)
    first, fail, invalid, last = level["attempts"]
    assert "failure_screenshot" not in first
    assert invalid["failure_screenshot"]["status"] == "ERROR"
    assert invalid["failure_screenshot"]["reason"] == "截图失败"
    for row in (fail, last):
        relative = screenshot_path(row)
        assert relative and f"_B001_T{row['number']:03d}_" in relative
        assert (tmp_path / relative).read_bytes() == png
        assert row["failure_screenshot"]["capture_utc"]
    assert len(list((tmp_path / "screenshots").iterdir())) == 2


def test_screenshot_skip_does_not_create_fake_images(tmp_path):
    result = run_task(plan(mode="quick"), Gss(), Phone(["FAIL"]), tmp_path)
    assert result["levels"][0]["attempts"][0]["failure_screenshot"]["status"] == "SKIPPED"
    assert not (tmp_path / "screenshots").exists()


def test_power_failure_also_records_screenshot(tmp_path):
    class BrokenGss(Gss):
        def set_power_dbm(self, _):
            raise DeviceError("no response")
    class ScreenshotPhone(Phone):
        def capture_failure_screenshot(self):
            return b"fixture"
    result = run_task(plan(), BrokenGss(), ScreenshotPhone(), tmp_path)
    row = result["levels"][0]["attempts"][0]
    assert result["status"] == "PAUSED" and row["status"] == "INVALID"
    assert row["failure_screenshot"]["status"] == "SAVED"
    assert (tmp_path / row["failure_screenshot"]["path"]).read_bytes() == b"fixture"


def test_quick_custom_initial_step_and_count_preserves_search(tmp_path):
    gss = Gss()
    result = run_task(plan(mode="quick", power_dbm=-147, quick_sweep=True, quick_count=2,
                           quick_step_db=1.5, quick_minimum_dbm=-180, quick_maximum_dbm=-100,
                           maximum_levels=200), gss, Phone(gss=gss, passing_through=-149), tmp_path)
    levels = result["levels"]
    assert [level["power_dbm"] for level in levels[:3]] == [-147, -148.5, -150]
    assert all(level["valid"] == 2 for level in levels)
    assert result["quick_boundary_found"] is True
    assert result["quick_candidate_dbm"] == -149


def test_real_task_progress_hooks_preserve_verdict_and_actual_number(tmp_path):
    phone = Phone()
    events = []
    phone.progress = lambda stage, **kwargs: events.append((stage, kwargs))
    phone.progress_context_for = lambda *args: events.append(("context", args))
    result = run_task(plan(mode="quick", quick_count=1), Gss(), phone, tmp_path)
    assert result["status"] == "FINISHED"
    assert result["levels"][0]["attempts"][0]["status"] == "PASS"
    stages = [stage for stage, _ in events]
    assert stages.index("POWER") < stages.index("RESULT") < stages.index("SAVE") < stages.index("ROUND_DONE") < stages.index("FINISHED")
    assert any(stage == "context" and args[1] == 1 for stage, args in events)
