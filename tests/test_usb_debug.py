from desktop.usb_debug import exchange
from desktop.protocol import envelope
from desktop.core import LinkError
import pytest


class Transport:
    def send_command(self, request):
        self.request = request

    def receive_event(self):
        return envelope("DEVICE_STATUS", self.request["run_id"],
                        self.request["attempt_id"],
                        {"response_to": self.request["message_id"], "ready": True})


def test_debug_exchange():
    assert exchange(Transport(), "debug", "HELLO", 1)["ready"]


def test_debug_rejects_wrong_response():
    class Wrong(Transport):
        def receive_event(self):
            return envelope("DEVICE_STATUS", "other", payload={"response_to": "wrong"})
    with pytest.raises(LinkError):
        exchange(Wrong(), "debug", "PING", 1)


def test_root_shell_without_su(monkeypatch):
    from desktop.usb_debug import probe_root
    monkeypatch.setattr("desktop.usb_debug.run_adb", lambda *a, **kw: "uid=0(root)")
    assert probe_root("adb", "A")[0] == "ADB Shell 已获得 Root"


def test_root_unavailable_is_not_transport_failure(monkeypatch):
    from desktop.usb_debug import probe_root
    def command(*args, **kwargs):
        if "su" in args:
            raise LinkError("su not found")
        return "uid=2000(shell)"
    monkeypatch.setattr("desktop.usb_debug.run_adb", command)
    assert "未确认 Root" in probe_root("adb", "A")[0]


def test_debug_page_releases_and_reenables_actions(tmp_path):
    from PySide6.QtWidgets import QApplication, QComboBox
    from desktop.usb_debug import UsbDebugPage
    from desktop.adb import AdbDevice, AdbSnapshot
    from types import SimpleNamespace
    app = QApplication.instance() or QApplication([])
    serial = QComboBox()
    device = AdbDevice("A", 1)
    serial.addItem("A", device)
    snapshot = AdbSnapshot((device,))
    window = SimpleNamespace(serial=serial, worker=None, closing=False,
        adb_monitor=SimpleNamespace(release=lambda: snapshot),
        update_usb=lambda snapshot: None, set_busy=lambda busy: None)
    page = UsbDebugPage(window)
    for _ in range(2):
        page.worker = SimpleNamespace(deleteLater=lambda: None)
        page.refresh(False)
        assert not page.actions[-1].isEnabled()
        page.done()
        assert page.worker is None
        assert page.actions[-1].isEnabled()
        assert not page.stop_button.isEnabled()


def test_run_scope_events_allowed_and_foreign_events_rejected():
    from desktop.usb_debug import validate_debug_events
    events = [
        envelope("DEVICE_STATUS", "run", payload={"power_event": "RUN_START"}, seq=21),
        envelope("DEVICE_STATUS", "run", "trial", {"power_event": "ATTEMPT_START"}, seq=23),
        envelope("SATELLITE_STATUS", "run", "trial", {"satellites": []}, seq=24),
        envelope("ATTEMPT_RESULT", "run", "trial", {"status": "OBSERVED"}, seq=28),
        envelope("DEVICE_STATUS", "run", payload={"power_event": "RUN_END"}, seq=31),
    ]
    assert validate_debug_events(events, "run", "trial", 20) == 31
    for event in [envelope("SATELLITE_STATUS", "run", "other", seq=32),
                  envelope("DEVICE_STATUS", "other", seq=32),
                  envelope("DEVICE_STATUS", "run", seq=31),
                  envelope("PING", "run", seq=32)]:
        with pytest.raises(LinkError, match="身份或序列"):
            validate_debug_events([event], "run", "trial", 31)


def test_worker_full_debug_collect_with_real_run_level_events(tmp_path, monkeypatch):
    from desktop.usb_debug import DebugWorker
    from types import SimpleNamespace
    import json
    calls = []
    class Wire:
        def __init__(self, *args):
            self.run = self.attempt = None
            self.events = []
            self.active = None
        def connect(self): pass
        def disconnect(self): calls.append("disconnect")
        def send_command(self, request): self.request = request
        def receive_event(self):
            q = self.request
            kind, run, attempt = q["type"], q["run_id"], q["attempt_id"]
            calls.append(kind)
            if kind == "CONFIGURE_RUN":
                self.run = run
                self.events.append(envelope("DEVICE_STATUS", run, payload={"power_event": "RUN_START"}, seq=11))
            if kind == "START_ATTEMPT":
                self.attempt = attempt
                self.events.extend([
                    envelope("SATELLITE_STATUS", run, attempt, {"satellites": [{"cn0_db_hz": 22}]}, seq=12),
                    envelope("ATTEMPT_RESULT", run, attempt, {"status": "OBSERVED", "ttff_s": 2.5}, seq=13)])
            if kind == "STOP_RUN":
                self.run = None
                self.events.append(envelope("DEVICE_STATUS", run, payload={"power_event": "RUN_END"}, seq=14))
            data = {"response_to": q["message_id"], "ready": True, "instance_id": "phone",
                    "active_run": self.run, "active_attempt": None, "wake_lock_held": self.run is not None}
            if kind == "FETCH_EVENTS":
                data["events"] = [e for e in self.events if e["seq"] > q["payload"]["last_ack_seq"]]
            return envelope("DEVICE_STATUS", run, attempt, data)
    monkeypatch.setattr("desktop.usb_debug.AdbTransport", Wire)
    worker = DebugWorker(SimpleNamespace(check=lambda: None), "adb", "collect", tmp_path)
    phases, logs, telemetry = [], [], []
    worker.phase.connect(phases.append)
    worker.log.connect(logs.append)
    worker.telemetry.connect(telemetry.append)
    worker.run()
    assert phases[-1] == "定位成功 · 已确认停止"
    assert [e["type"] for e in telemetry] == ["SATELLITE_STATUS", "ATTEMPT_RESULT"]
    events = [json.loads(line) for line in next(tmp_path.glob("*.jsonl")).read_text(encoding="utf-8").splitlines()]
    assert [e["seq"] for e in events] == [11, 12, 13, 14]
    assert calls.count("ACK") == 2 and calls[-1] == "disconnect"
    assert not any("错误:" in line for line in logs)


def test_status_only_reports_verified_snapshot_without_configuring(tmp_path, monkeypatch):
    from desktop.usb_debug import DebugWorker
    from types import SimpleNamespace
    calls = []
    class Wire(Transport):
        def __init__(self, *args): pass
        def connect(self): calls.append("connect")
        def disconnect(self): calls.append("disconnect")
        def send_command(self, request):
            calls.append(request["type"])
            super().send_command(request)
        def receive_event(self):
            response = super().receive_event()
            response["payload"]["instance_id"] = "same"
            return response
    monkeypatch.setattr("desktop.usb_debug.AdbTransport", Wire)
    worker = DebugWorker(SimpleNamespace(check=lambda: None), "adb", "status", tmp_path)
    phases, logs = [], []
    worker.phase.connect(phases.append)
    worker.log.connect(logs.append)
    worker.run()
    assert calls == ["connect", "HELLO", "PING", "disconnect"]
    assert phases[-1] == "通信检查通过 · 定位就绪"
    assert any("检查快照" in line for line in logs)
    assert not list(tmp_path.glob("*.jsonl"))


def test_stop_drains_multiple_batches_even_when_stop_flag_set(tmp_path, monkeypatch):
    from desktop.usb_debug import DebugWorker
    from types import SimpleNamespace
    import json
    calls = []
    class Wire:
        def __init__(self, *args):
            self.events = []
            self.run = None
            self.attempt = None
        def connect(self): pass
        def disconnect(self): calls.append("disconnect")
        def send_command(self, request): self.request = request
        def receive_event(self):
            q = self.request
            kind, run, attempt = q["type"], q["run_id"], q["attempt_id"]
            calls.append(kind)
            if kind == "CONFIGURE_RUN":
                self.run = run
            if kind == "START_ATTEMPT":
                self.attempt = attempt
                worker.stop.set()
            if kind == "STOP_RUN":
                self.run = None
                self.events = [envelope("DEVICE_STATUS", run, payload={"power_event": "STATE_CHANGED"}, seq=i)
                               for i in range(1, 26)]
                self.events.append(envelope("ATTEMPT_RESULT", run, self.attempt,
                                            {"status": "INVALID", "reason": "USER_STOP"}, seq=26))
            data = {"response_to": q["message_id"], "ready": True, "instance_id": "phone",
                    "active_run": self.run, "active_attempt": None, "wake_lock_held": self.run is not None}
            if kind == "FETCH_EVENTS":
                data["events"] = [e for e in self.events if e["seq"] > q["payload"]["last_ack_seq"]][:24]
            return envelope("DEVICE_STATUS", run, attempt, data)
    monkeypatch.setattr("desktop.usb_debug.AdbTransport", Wire)
    worker = DebugWorker(SimpleNamespace(check=lambda: None), "adb", "collect", tmp_path)
    phases = []
    worker.phase.connect(phases.append)
    worker.run()
    assert phases[-1] == "用户停止 · 已确认停止"
    events = [json.loads(line) for line in next(tmp_path.glob("*.jsonl")).read_text(encoding="utf-8").splitlines()]
    assert [e["seq"] for e in events] == list(range(1, 27))
    assert calls.count("ACK") == 2
