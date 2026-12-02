import pytest
from desktop.stage45_instruments import GssCalibratedAdapter, RfControl
from desktop.gss_calibration import GssCalibration
from desktop.core import DeviceError

def test_rf_round_trip():
    c = GssCalibration("6.00.02", -120, 10, "test", "DUT", -150, -110)
    d = GssCalibratedAdapter("localhost", c, confirm_power=lambda *_: "test",
                             power_query="POWER?", rf_control=RfControl("OFF", "ON", "RF?", "0", "1"))
    d.owned = True
    calls = []
    def run(commands, expected=None):
        calls.extend(commands)
        if commands == ["RF?"]:
            return 5, "1" if "ON" in calls else "0"
        return 5, "10" if commands == ["POWER?"] else ""
    d._run = run
    d.suppress_rf()
    assert not d.verify_power_dbm(-120)
    d.restore_rf(-120)
    assert d.rf_suppressed is False
    assert calls.index("POWER?") < calls.index("ON")

def test_invalid_rf_profile():
    with pytest.raises(ValueError):
        RfControl("ON", "ON", "RF?", "0", "1")
