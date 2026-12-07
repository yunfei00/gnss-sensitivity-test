"""Regression coverage for P4/P5 GUI startup and observation settings."""
import csv
import json

import pytest

from desktop.core import DeviceError
from desktop.stage45_gui import build_plan
from desktop.stage45_phone import UsbGnssAdapter
from desktop.stage45_reports import export_stage45
from desktop.stage4_fixed import run_fixed_power
from desktop.stage5_sweep import run_sensitivity_sweep
from test_stage4_fixed import Gss, Phone


def values(**overrides):
    return dict(lat="0", lon="0", scenario="real-scenario",
                calibration="calibration-2026", min_power="-121", levels="2",
                startup_mode="COLD", observation_s="45.5", **overrides)


@pytest.mark.parametrize("mode", ["P4", "P5"])
def test_build_plan_propagates_settings(mode):
    plan = build_plan(mode, values())
    assert plan.startup_mode == "COLD"
    assert plan.observation_s == 45.5


@pytest.mark.parametrize("mode", ["P4", "P5"])
@pytest.mark.parametrize("key,value", [("startup_mode", "UNKNOWN"),
                                       ("observation_s", "20"),
                                       ("observation_s", "301"),
                                       ("observation_s", "nan")])
def test_build_plan_rejects_invalid_values(mode, key, value):
    with pytest.raises(ValueError):
        build_plan(mode, {**values(), key: value})


class RecordingPhone(Phone):
    def prepare(self, mode):
        assert mode == "COLD"

    def attempt(self, reference, observation_s):
        assert observation_s == 45.5
        return super().attempt(reference, observation_s)


class SweepGss(Gss):
    def set_power_dbm(self, value):
        assert value in (-120, -121)


@pytest.mark.parametrize("mode", ["P4", "P5"])
def test_parameters_reach_all_attempts_and_reports(tmp_path, mode):
    plan = build_plan(mode, values())
    if mode == "P4":
        result = run_fixed_power(plan, None, Gss(), RecordingPhone(),
                                 tmp_path / "fixed.json")
        records = [result]
    else:
        result = run_sensitivity_sweep(plan, None, SweepGss, RecordingPhone, tmp_path)
        records = [json.loads((tmp_path / item["file"]).read_text(encoding="utf-8"))
                   for item in result["levels"]]
        assert len(records) == 2
    assert result["status"] == "FINISHED"
    assert all(r["valid"] == 20 and r["passed"] == 20 for r in records)
    assert all(r["plan"]["startup_mode"] == "COLD" and
               r["plan"]["observation_s"] == 45.5 for r in records)
    _, csv_path = export_stage45(tmp_path)
    with csv_path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 20 * len(records)
    assert all(r["startup_mode"] == "COLD" and r["observation_s"] == "45.5"
               for r in rows)


class WirePhone:
    def __init__(self):
        self.calls = []
        self.attempt_id = None

    def command(self, kind, attempt_id=None, payload=None):
        self.calls.append((kind, attempt_id, payload))
        if kind == "START_ATTEMPT":
            self.attempt_id = attempt_id
        return {"ready": True, "active_attempt": None, "instance_id": "phone"}

    def drain(self, **kwargs):
        return [{"attempt_id": self.attempt_id, "type": "ATTEMPT_RESULT",
                 "payload": {"integrity": "COMPLETE"}}]


class Transport:
    def check_connection(self):
        pass


@pytest.mark.parametrize("mode", ["WARM"])
def test_usb_sends_selected_mode_and_observation(tmp_path, mode):
    adapter = UsbGnssAdapter(None, "adb", tmp_path / "audit.sqlite",
                            lambda actual: "verified " + actual,
                            startup_mode=mode, observation_s=45.5)
    adapter.phone = WirePhone()
    adapter.transport = Transport()
    adapter.instance_id = "phone"
    adapter.prepare(mode)
    assert adapter.attempt(None, 45.5) == {"integrity": "COMPLETE"}
    commands = {kind: payload for kind, _, payload in adapter.phone.calls}
    assert commands["PREPARE_ATTEMPT"]["startup_mode"] == mode
    assert commands["PREPARE_ATTEMPT"]["preparation_evidence"] == "verified " + mode
    assert commands["START_ATTEMPT"]["observation_s"] == 45.5


def test_usb_rejects_cold_without_evidence(tmp_path):
    adapter = UsbGnssAdapter(None, "adb", tmp_path / "audit.sqlite", None,
                             startup_mode="COLD")
    adapter.phone = WirePhone()
    with pytest.raises(DeviceError, match="蜂窝数据"):
        adapter.prepare("COLD")


@pytest.mark.parametrize("mode", ["COLD", "AGPS"])
def test_assisted_cold_preparation_order_and_evidence(tmp_path, mode, monkeypatch):
    from types import SimpleNamespace
    from desktop import stage45_phone
    actions = []
    state = {"location": "3"}

    def adb(adb, *args, serial=None):
        assert serial == "locked-device"
        actions.append(args)
        if args[:4] == ("shell", "settings", "put", "secure"):
            state["location"] = args[-1]
        elif args[:4] == ("shell", "settings", "get", "secure"):
            return state["location"]
        elif args == ("shell", "cmd", "location", "is-location-enabled"):
            return "false" if state["location"] == "0" else "true"
        return ""

    class CellularPhone(WirePhone):
        def command(self, kind, attempt_id=None, payload=None):
            actions.append(kind)
            return {**super().command(kind, attempt_id, payload),
                    "cellular_default_network": True, "wifi_connected": False}

    monkeypatch.setattr(stage45_phone, "run_adb", adb)
    usb = SimpleNamespace(device=SimpleNamespace(serial="locked-device"), check=lambda: None)
    adapter = UsbGnssAdapter(usb, "adb", tmp_path / "audit.sqlite", None,
                             startup_mode=mode, observation_s=45.5)
    adapter.phone = CellularPhone()
    adapter.transport = Transport()
    adapter.instance_id = "phone"
    monkeypatch.setattr(adapter, "_wait_preparation", lambda seconds: actions.append(seconds))
    for _ in range(2):
        actions.clear()
        adapter.prepare(mode)
        assert actions[0] == "PING"
        assert actions.index(("shell", "settings", "put", "secure", "location_mode", "0")) < actions.index(2.0)
        assert actions.index(2.0) < actions.index(("shell", "settings", "put", "secure", "location_mode", "3"))
        assert actions.index(("shell", "settings", "put", "secure", "location_mode", "3")) < actions.index(("shell", "cmd", "location", "providers", "send-extra-command", "gps", "delete_aiding_data")) < actions.index(30.0)
        assert actions[-1] == "PING"
        assert "START_ATTEMPT" not in actions
        adapter.attempt(None, 45.5)
        assert actions.index(30.0) < actions.index("PREPARE_ATTEMPT") < actions.index("START_ATTEMPT")
        evidence = json.loads(next(payload["preparation_evidence"] for kind, _, payload in reversed(adapter.phone.calls)
                                   if kind == "PREPARE_ATTEMPT"))
        assert evidence["procedure"] == "AUTO_" + mode
        assert evidence["aid_deletion"] == "REQUEST_SENT_HAL_UNVERIFIED"
        assert evidence["aid_download"] == "NOT_VERIFIED"


def test_cancellation_restores_location_before_start(tmp_path, monkeypatch):
    from threading import Event
    from desktop.core import UserStop
    adapter = UsbGnssAdapter(None, "adb", tmp_path / "audit.sqlite", None, stop=Event(),
                             startup_mode="AGPS")
    actions = []
    monkeypatch.setattr(adapter, "_location", lambda mode, cleanup=False: actions.append((mode, cleanup)))
    def cancel(seconds):
        adapter.stop.set()
        raise UserStop("USER_STOP")
    monkeypatch.setattr(adapter, "_wait_preparation", cancel)
    with pytest.raises(UserStop):
        adapter._auto_cold("AGPS", "attempt", {"cellular_default_network": True, "wifi_connected": False})
    assert actions == [(0, False), (3, True)]
    assert adapter.restore_location is False
    assert adapter.prepared is None
