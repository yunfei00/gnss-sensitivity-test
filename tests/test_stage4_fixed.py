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


@pytest.mark.parametrize("failed,conclusion", [(0,"PASS"), (1,"PASS"), (2,"FAIL"), (20,"FAIL")])
def test_all_twenty_valid_recorded(tmp_path, failed, conclusion):
    phone = Phone(["FAIL"] * failed)
    gss = Gss()
    result = run_task(plan(), gss, phone, tmp_path)
    assert result["status"] == "FINISHED" and result["verdict"] == conclusion
    level, = result["levels"]
    assert level["valid"] == phone.calls == 20
    assert level["passed"] == 20 - failed
    assert level["failed"] == failed
    assert phone.stopped and gss.stopped


@pytest.mark.parametrize("count", [1, 3, 5])
def test_quick_has_its_own_attempt_count(tmp_path, count):
    phone = Phone()
    result = run_task(plan(mode="quick", quick_count=count, power_dbm=-128.5), Gss(), phone, tmp_path)
    assert result["mode"] == "quick" and "verdict" not in result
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
