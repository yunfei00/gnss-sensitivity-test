import pytest
from desktop.gss_calibration import GssCalibration
from desktop.stage45_instruments import GssCalibratedAdapter
from desktop.core import DeviceError

@pytest.mark.parametrize("raw,expected", [("10", True), ("9", False), ("nan", False), ("inf", False)])
def test_readback(raw, expected):
    calibration = GssCalibration("6.00.02", -120, 10, "test", "DUT", -150, -110)
    device = GssCalibratedAdapter("localhost", calibration, confirm_power=lambda *_: "evidence", power_query="SITE_VERIFIED_QUERY")
    device.power = -120
    device._run = lambda commands, expected=None: (5, raw if commands == ["SITE_VERIFIED_QUERY"] else "")
    assert device.verify_power_dbm(-120) is expected
    if expected:
        device._run = lambda *args: (5, "8")
        assert not device.verify_power_dbm(-120)
