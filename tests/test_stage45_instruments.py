import pytest

from desktop.core import DeviceError
from desktop.gss_calibration import GssCalibration
from desktop.stage45_instruments import GssCalibratedAdapter


def instrument(monkeypatch, *, version="6.00.02", remote=None, reading="-13"):
    commands = []
    def execute(host, port, end, items, expected, log, **kwargs):
        commands.extend(items)
        if items == ["SC_NAME"]:
            return 5, "loaded"
        if items == ["*IDN?"]:
            return 5, "fixture"
        if items == [remote]:
            return 5, reading
        return (expected[0] if isinstance(expected, tuple) else expected) or 5, ""
    monkeypatch.setattr("desktop.stage45_instruments.run_operation", execute)
    cal = GssCalibration(version, -120, -10, "evidence", "antenna", -150, -100)
    return GssCalibratedAdapter("fixture", cal, power_query=remote), commands


def test_manually_loaded_scenario_never_reloaded_and_v6_accepts_command_without_prompt(monkeypatch):
    adapter, commands = instrument(monkeypatch)
    adapter.start_scenario("loaded")
    adapter.set_power_dbm(-121)
    assert adapter.verify_power_dbm(-121)
    assert adapter.power_evidence["source"] == "COMMAND_ACCEPTED_NO_READBACK"
    assert adapter.power_evidence["target_dbm"] == -121
    assert adapter.power_evidence["actual_dbm"] is None
    assert not adapter.power_evidence["actual_power_verified"]
    assert adapter.verify_power_dbm(-121)
    with pytest.raises(DeviceError, match="不是实测功率"):
        adapter.read_power_dbm()
    assert any("POW_LEV,v1_a1,-11" in cmd for cmd in commands)
    assert not any(cmd.startswith("SC,") for cmd in commands)
    assert adapter.safe_stop()
    assert commands[-1] == "-,EN,1"


def test_remote_readback_is_calibrated_and_mismatch_rejected(monkeypatch):
    adapter, _ = instrument(monkeypatch, version="10.02.00", remote="approved-query")
    adapter.start_scenario("loaded")
    assert adapter.read_power_dbm()["actual_dbm"] == -123
    adapter.set_power_dbm(-121)
    with pytest.raises(DeviceError, match="读回不匹配"):
        adapter.verify_power_dbm(-121)


def test_wrong_scenario_cannot_be_started(monkeypatch):
    adapter, commands = instrument(monkeypatch)
    with pytest.raises(DeviceError, match="不一致"):
        adapter.start_scenario("other")
    assert "RU" not in commands and adapter.safe_stop()


def test_v6_rejects_unusable_power_query(monkeypatch):
    with pytest.raises(DeviceError):
        instrument(monkeypatch, remote="unsupported")



@pytest.mark.parametrize("initial,ended,transition", [
    (5, 7, ["-,EN,1", "-,RW"]),
    (5, 2, ["-,EN,1"]),
    (7, 7, ["-,RW"]),
    (2, 2, []),
])
def test_time_sync_state_aware_sequence(initial, ended, transition):
    from datetime import datetime, timezone
    from desktop.stage45_instruments import synchronize_scenario_time
    calls = []
    def run(commands, expected=None, cleanup=False, timeout=30):
        calls.extend(commands)
        if commands == ["SC_NAME"]:
            return initial, "loaded"
        if commands == ["-,EN,1"]:
            assert expected == (2, 7) and timeout == 5
            return ended, ""
        if commands == ["-,RW"]:
            assert expected == (2,) and timeout == 5
            return 2, ""
        if commands == ["STTIME"]:
            return 5, "07-DEC-2026 08:23:48"
        return expected or 2, ""
    evidence = synchronize_scenario_time(run, "loaded", "6.00.02",
        now=lambda: datetime(2026, 12, 7, 8, 23, 51, tzinfo=timezone.utc))
    assert calls == ["SC_NAME", *transition,
                     "START_TIME,07-DEC-2026 08:23:48,9 00:00:00",
                     "TR,0", "RU", "STTIME"]
    assert evidence["readback_beijing"] == "2026-12-07T16:23:48+08:00"
    assert evidence["initial_state"] == initial
    assert evidence["start_time_set_in_state"] == 2
    assert not evidence["current_simulation_time_verified"]


@pytest.mark.parametrize("initial,failing_command", [(5, "-,EN,1"), (7, "-,RW")])
def test_time_sync_transition_timeout_never_retries_or_starts(initial, failing_command):
    from desktop.stage45_instruments import synchronize_scenario_time
    calls = []
    def run(commands, expected=None, cleanup=False, timeout=30):
        calls.extend(commands)
        if commands == ["SC_NAME"]:
            return initial, "loaded"
        assert commands == [failing_command] and timeout == 5
        raise DeviceError("状态超时")
    with pytest.raises(DeviceError, match="超时"):
        synchronize_scenario_time(run, "loaded", "6.00.02")
    assert calls == ["SC_NAME", failing_command]


def test_time_sync_bad_readback_stops_rf():
    from datetime import datetime, timezone
    from desktop.stage45_instruments import synchronize_scenario_time
    calls = []
    def run(commands, expected=None, cleanup=False, timeout=30):
        calls.extend(commands)
        if commands == ["SC_NAME"]:
            return 2, "loaded"
        if commands in (["STTIME"], ["NULL"]):
            return 5, "07-DEC-2026 08:00:00"
        if commands == ["-,EN,1"]:
            assert cleanup
            return 7, ""
        if commands == ["-,RW"]:
            assert cleanup
            return 2, ""
        return expected or 2, ""
    with pytest.raises(DeviceError, match="STTIME 回读不匹配"):
        synchronize_scenario_time(run, "loaded", "6.00.02",
            now=lambda: datetime(2026, 12, 7, 8, 23, 48, tzinfo=timezone.utc))
    assert calls[-3:] == ["NULL", "-,EN,1", "-,RW"]
    calls.clear()
    with pytest.raises(DeviceError, match="未验证"):
        synchronize_scenario_time(run, "loaded", "10.02.00")
    assert not calls


@pytest.mark.parametrize("initial", [0, 1, 3, 4, 6])
def test_time_sync_rejects_unapproved_states(initial):
    from desktop.stage45_instruments import synchronize_scenario_time
    calls = []
    def run(commands, **kwargs):
        calls.extend(commands)
        return initial, "loaded"
    with pytest.raises(DeviceError, match="不允许"):
        synchronize_scenario_time(run, "loaded", "6.00.02")
    assert calls == ["SC_NAME"]


def test_command_only_rejects_changed_scenario_and_failed_set(monkeypatch):
    adapter, _ = instrument(monkeypatch)
    adapter.start_scenario("loaded")
    adapter.set_power_dbm(-121)
    monkeypatch.setattr(adapter, "_run", lambda *_: (5, "other"))
    assert not adapter.verify_power_dbm(-121)
    assert adapter.power_evidence is None
    def failed(commands):
        if commands == ["NULL"]:
            return 5, ""
        raise DeviceError("仪表拒绝功率指令")
    monkeypatch.setattr(adapter, "_run", failed)
    with pytest.raises(DeviceError, match="拒绝"):
        adapter.set_power_dbm(-122)
    assert adapter.power is None and adapter.power_evidence is None
