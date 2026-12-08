import pytest
from desktop.core import DeviceError, LinkError, UserStop
from desktop.stage45_phone import UsbGnssAdapter


class FakePhone:
    def __init__(self, ready=True, active=None):
        self.ready, self.active = ready, active
    def command(self, kind):
        assert kind == "PING"
        return {"ready": self.ready, "active_attempt": self.active}


def test_automatic_hot_evidence_is_not_fabricated_cold_reset(tmp_path):
    adapter = UsbGnssAdapter(None, "adb", tmp_path/"audit.sqlite", None)
    adapter.phone = FakePhone()
    adapter.prepare("HOT")
    attempt, evidence = adapter.prepared
    assert attempt
    assert "AUTO_HOT" in evidence
    assert "not reset" in evidence


def test_automatic_hot_rejects_busy_or_not_ready(tmp_path):
    adapter = UsbGnssAdapter(None, "adb", tmp_path/"audit.sqlite", None)
    adapter.phone = FakePhone(active="another")
    with pytest.raises(DeviceError):
        adapter.prepare("HOT")
    adapter.phone = FakePhone(ready=False)
    with pytest.raises(DeviceError):
        adapter.prepare("HOT")
    with pytest.raises(DeviceError):
        adapter.prepare("COLD")


def test_heartbeat_accepts_intentional_location_off_but_rejects_session_loss(tmp_path, monkeypatch):
    import desktop.stage45_phone as module
    time = [10.0]
    monkeypatch.setattr(module, "monotonic", lambda: time[0])
    adapter = UsbGnssAdapter(None, "adb", tmp_path / "audit.sqlite", None)
    adapter.run_id, adapter.instance_id = "run", "instance"
    adapter.configured = adapter.monitor_power = True
    data = {"ready": False, "active_run": "run", "instance_id": "instance", "wake_lock_held": True}
    sent = []

    class Phone:
        def command(self, kind):
            sent.append(kind)
            return data

    adapter.phone = Phone()
    adapter.heartbeat()
    adapter.heartbeat()
    assert sent == ["PING"]
    with pytest.raises(DeviceError, match="未就绪"):
        adapter._idle_status("COLD")
    time[0] += 3
    data["wake_lock_held"] = False
    with pytest.raises(LinkError, match="WakeLock"):
        adapter.heartbeat()
    time[0] += 3
    data.update(instance_id="restarted", wake_lock_held=True)
    with pytest.raises(LinkError, match="实例"):
        adapter.heartbeat()
    assert set(sent) == {"PING"}


def test_display_evidence_requires_boundaries_and_exposes_transitions(tmp_path):
    adapter = UsbGnssAdapter(None, "adb", tmp_path / "audit.sqlite", None)
    adapter.monitor_power = True
    adapter.begin_sample()
    adapter.power_anchor = 100
    adapter.sample_attempt = "trial"
    adapter._append_power({"display_state": "ON"}, 99, "ATTEMPT_START")
    adapter._append_power({"display_state": "OFF"}, 101, "ATTEMPT_START")
    assert adapter.screen_evidence()["display"] == "UNKNOWN"
    adapter._append_power({"display_state": "OFF"}, 105, "ATTEMPT_END")
    adapter.sample_complete = True
    assert adapter.screen_evidence()["display"] == "OFF"
    adapter._event("DEVICE_STATUS", {"seq": 1, "attempt_id": "trial", "monotonic_ns": 104,
                  "utc_timestamp": "2026-12-07T00:00:00Z", "payload": {"display_state": "ON", "power_event": "INTERACTIVE_ON"}})
    evidence = adapter.screen_evidence()
    assert evidence["display"] == "MIXED"
    assert [item["elapsed_ns"] for item in evidence["states"]] == [101, 104, 105]


def test_legacy_phone_keeps_usb_v1_without_requiring_power_fields(tmp_path):
    adapter = UsbGnssAdapter(None, "adb", tmp_path / "audit.sqlite", None)
    adapter.configured = True
    adapter.phone = FakePhone()
    adapter.heartbeat()  # No additional command or power requirement for legacy protocol peers.
    assert adapter._idle_status("HOT")["ready"] is True
    assert adapter.screen_evidence()["display"] == "UNKNOWN"


def cellular_status(connected):
    return {"ready": True, "active_attempt": None, "cellular_default_network": connected,
            "wifi_connected": False, "app_version": "0.2.0"}


def test_cellular_recovery_rechecks_and_keeps_audit(tmp_path, monkeypatch):
    import desktop.stage45_phone as module
    clock = [0.0]
    updates = []
    adapter = UsbGnssAdapter(None, "adb", tmp_path / "audit.sqlite", None,
                             notify=lambda kind, data: updates.append((kind, data)))
    monkeypatch.setattr(module, "monotonic", lambda: clock[0])
    monkeypatch.setattr(adapter, "_wait_preparation", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    statuses = iter([cellular_status(False), cellular_status(True)])
    monkeypatch.setattr(adapter, "_idle_status", lambda mode: next(statuses))
    audit = []
    status, recovered = adapter._wait_cellular(cellular_status(False), "辅助准备前", "COLD", audit)
    assert recovered and status["cellular_default_network"] is True
    assert clock[0] == 4
    assert [kind for kind, _ in updates] == ["CELLULAR_WAIT", "CELLULAR_WAIT", "CELLULAR_RECOVERED"]
    assert [item["elapsed_s"] for item in audit[0]["checks"]] == [0, 2, 4]


def test_cellular_timeout_does_not_bypass_validation(tmp_path, monkeypatch):
    import desktop.stage45_phone as module
    clock = [0.0]
    adapter = UsbGnssAdapter(None, "adb", tmp_path / "audit.sqlite", None)
    monkeypatch.setattr(module, "monotonic", lambda: clock[0])
    monkeypatch.setattr(adapter, "_wait_preparation", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    monkeypatch.setattr(adapter, "_idle_status", lambda mode: cellular_status(False))
    audit = []
    with pytest.raises(DeviceError, match="网络恢复等待已达 30 秒"):
        adapter._wait_cellular(cellular_status(False), "辅助准备前", "COLD", audit)
    assert clock[0] == 30
    assert len(audit[0]["checks"]) == 16
    assert not audit[0]["recovered"]


def test_cellular_wait_respects_stop_and_protocol_errors(tmp_path, monkeypatch):
    adapter = UsbGnssAdapter(None, "adb", tmp_path / "audit.sqlite", None)
    def stop(seconds):
        raise UserStop("USER_STOP")
    monkeypatch.setattr(adapter, "_wait_preparation", stop)
    with pytest.raises(UserStop):
        adapter._wait_cellular(cellular_status(False), "辅助准备前", "COLD", [])
    with pytest.raises(DeviceError, match="字段缺失"):
        adapter._wait_cellular({}, "辅助准备前", "COLD", [])


def test_cold_recovery_after_preparation_repeats_assistance_wait(tmp_path, monkeypatch):
    import json
    import desktop.stage45_phone as module
    clock = [0.0]
    waits, updates = [], []
    adapter = UsbGnssAdapter(None, "adb", tmp_path / "audit.sqlite", None,
                             startup_mode="COLD", notify=lambda kind, data: updates.append(kind))
    def wait(seconds):
        waits.append(seconds)
        clock[0] += seconds
    monkeypatch.setattr(module, "monotonic", lambda: clock[0])
    monkeypatch.setattr(adapter, "_wait_preparation", wait)
    monkeypatch.setattr(adapter, "_location", lambda mode: str(mode))
    monkeypatch.setattr(adapter, "_shell", lambda *args: "")
    statuses = iter([cellular_status(True), cellular_status(False), cellular_status(True), cellular_status(True)])
    monkeypatch.setattr(adapter, "_idle_status", lambda mode: next(statuses))
    evidence = json.loads(adapter._auto_cold("COLD", "attempt", cellular_status(True)))
    assert waits == [2, 30, 2, 30]
    assert evidence["network_recovery"][1]["recovered"]
    assert evidence["cellular_before"] and evidence["cellular_after"]
    assert "CELLULAR_ASSISTANCE_WAIT" in updates
