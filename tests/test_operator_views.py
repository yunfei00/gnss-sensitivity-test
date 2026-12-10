import pytest

from desktop.core import DeviceError, LinkError
from desktop.history_views import measured_series
from desktop.stage45_phone import UsbGnssAdapter


@pytest.mark.parametrize(("fault", "message"), [(None, None), ("lock", "WakeLock"), ("instance", "实例"), ("link", "USB offline")])
def test_optional_progress_rejection_cannot_hide_a_real_device_fault(tmp_path, fault, message):
    calls, logs = [], []
    adapter = UsbGnssAdapter(None, "adb", tmp_path / "audit.sqlite", None, log=logs.append)
    adapter.configured = adapter.monitor_power = adapter.progress_supported = True
    adapter.instance_id, adapter.run_id = "instance", "run"

    class Phone:
        def command(self, kind, **kwargs):
            calls.append((kind, kwargs))
            if fault == "link":
                raise LinkError("USB offline")
            if kwargs:
                raise DeviceError("Unsupported progress field")
            return {"instance_id": "other" if fault == "instance" else "instance", "active_run": "run",
                    "wake_lock_held": fault != "lock", "ready": False}

    adapter.phone = Phone()
    if message:
        with pytest.raises(LinkError, match=message):
            adapter.progress("LOCATION_OFF")
    else:
        adapter.progress("LOCATION_OFF")
        assert not adapter.progress_supported
    assert len(calls) == (1 if fault == "link" else 2)
    assert any("LOCATION_OFF" in line for line in logs)


def test_report_charts_use_measured_denominators_and_missing_values():
    task = {"levels": [{"power_dbm": -130, "attempts": [
        {"status": "PASS", "ttff_s": 10}, {"status": "FAIL", "reason": "TIMEOUT"},
        {"status": "INVALID", "reason": "TRANSPORT_ERROR"}]}, {"power_dbm": -129, "attempts": []}]}
    assert measured_series(task, "rate")[0][0][1] == [(-130, 50), (-129, None)]
    assert measured_series(task, "ttff")[0][0][1] == [(-130, 10), (-129, None)]
    assert measured_series(task, "cn0")[0][0][1] == [(-130, None), (-129, None)]
    assert "TRANSPORT_ERROR" in measured_series(task, "reasons")[2]
