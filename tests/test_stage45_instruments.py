import pytest

from desktop.core import DeviceError
from desktop.gss_calibration import GssCalibration
from desktop.stage45_instruments import GssCalibratedAdapter


def instrument(monkeypatch, *, version="6.00.02", remote=None, reading="-13",
               external=lambda *_: (-121, "verified bench reading")):
    commands = []
    def execute(host, port, end, items, expected, log, **kwargs):
        commands.extend(items)
        if items == ["SC_NAME"]:
            return 5, "loaded"
        if items == ["*IDN?"]:
            return 5, "fixture"
        if items == [remote]:
            return 5, reading
        return expected or 5, ""
    monkeypatch.setattr("desktop.stage45_instruments.run_operation", execute)
    cal = GssCalibration(version, -120, -10, "evidence", "antenna", -150, -100)
    return GssCalibratedAdapter("fixture", cal, confirm_power=external, power_query=remote), commands


def test_manually_loaded_scenario_never_reloaded_and_v6_uses_external_reading(monkeypatch):
    adapter, commands = instrument(monkeypatch)
    adapter.start_scenario("loaded")
    adapter.set_power_dbm(-121)
    assert adapter.verify_power_dbm(-121)
    assert adapter.power_evidence["source"] == "MANUAL_INDEPENDENT_CHECK"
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
