import json
import pytest
from desktop.core import DeviceError
from desktop.stage45_phone import UsbGnssAdapter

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


def test_usb_rejects_cold_without_cellular_network(tmp_path):
    adapter = UsbGnssAdapter(None, "adb", tmp_path / "audit.sqlite", None,
                             startup_mode="COLD")
    adapter.phone = WirePhone()
    with pytest.raises(DeviceError, match="网络状态字段缺失"):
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
        assert evidence["cold_reset_verification"] == "NOT_VERIFIED"
        assert "field_cold_evidence" not in evidence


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


@pytest.mark.parametrize("network,cause", [
    ({"cellular_default_network": False, "wifi_connected": False}, "蜂窝数据不是默认网络"),
    ({"cellular_default_network": False, "wifi_connected": True}, "默认网络为 Wi-Fi"),
    ({"wifi_connected": False}, "网络状态字段缺失"),
    ({"cellular_default_network": True, "wifi_connected": "false"}, "网络状态字段缺失"),
])
def test_network_diagnostics_keeps_strict_gate(tmp_path, network, cause):
    logs = []
    adapter = UsbGnssAdapter(None, "adb", tmp_path / "audit.sqlite", None, log=logs.append)
    with pytest.raises(DeviceError, match=cause) as exc:
        adapter._require_cellular({**network, "app_version": "0.1.0"}, "辅助准备后")
    assert "辅助准备后" in str(exc.value)
    assert "cellular_default_network" in str(exc.value)
    assert "wifi_connected" in str(exc.value)
    assert "0.1.0" in str(exc.value)
    assert logs
    adapter._require_cellular({"cellular_default_network": True, "wifi_connected": False}, "辅助准备后")


def test_failed_network_after_preparation_is_audited(tmp_path, monkeypatch):
    logs = []
    adapter = UsbGnssAdapter(None, "adb", tmp_path / "audit.sqlite", None, log=logs.append,
                             startup_mode="COLD")
    good = {"cellular_default_network": True, "wifi_connected": False, "app_version": "0.1.0"}
    bad = {**good, "cellular_default_network": False}
    from desktop import stage45_phone
    clock = [0.0]
    statuses = iter([good, bad])
    monkeypatch.setattr(stage45_phone, "monotonic", lambda: clock[0])
    monkeypatch.setattr(adapter, "_idle_status", lambda mode, **kwargs: next(statuses, bad))
    monkeypatch.setattr(adapter, "_location", lambda mode, cleanup=False: str(mode))
    monkeypatch.setattr(adapter, "_shell", lambda *args: "")
    monkeypatch.setattr(adapter, "_wait_preparation", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    with pytest.raises(DeviceError, match="辅助准备后.*蜂窝数据不是默认网络.*网络恢复等待已达 30 秒"):
        adapter._auto_cold("COLD", "attempt", good)
    audit = json.loads(next(line.split(": ", 1)[1] for line in logs if line.startswith("启动准备审计: ")))
    assert audit["network_before"]["cellular_default_network"] is True
    assert audit["network_after"]["cellular_default_network"] is False
    recovery = audit["network_recovery"][-1]
    assert recovery["stage"] == "辅助准备后"
    assert recovery["elapsed_s"] == 30.0 and len(recovery["checks"]) == 16
    assert not recovery["recovered"]
    assert adapter.prepared is None
