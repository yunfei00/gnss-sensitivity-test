"""Real instrument adapters for P4/P5, with explicit safety and calibration gates.

The GSS power verification callback MUST check independent RF measurement
evidence. Remote XML status alone cannot prove absolute output power.
"""
from math import isfinite
from dataclasses import dataclass
from .core import DeviceError
from .cmw_remote import CmwSession
from .gss_remote import run_operation
from .gss_calibration import GssCalibration


class CmwLteAdapter:
    def __init__(self, host, port=5025, log=None):
        self.host, self.port = host, port
        self.log = log or (lambda *_: None)
        self.owned = False

    def _call(self, method, *args):
        with CmwSession(self.host, self.port, self.log) as session:
            session.check()
            return getattr(session, method)(*args)

    def preflight(self):
        identity = self._call("read", "*IDN?")
        if "CMW" not in identity.upper():
            raise DeviceError("连接的仪表不是已核对的 CMW500: " + identity)
        self.log("CMW500 身份: " + identity)

    def establish_lte(self):
        state = self._call("cell")
        if state == "OFF":
            self.owned = True  # Set before RF-changing command for cleanup.
            self._call("switch", "ON")
        elif state != "ON":
            raise DeviceError("CMW500 小区状态未知: " + state)
        self._call("wait_connected")
        self.log("CMW500 RRC CONN；NAS 注册仍需现场独立核对")

    def rrc_connected(self):
        return self._call("rrc") == "CONN"

    def safe_stop(self):
        if self.owned:
            result = self._call("switch", "OFF")
            self.owned = False
            return result == "OFF"
        return True


@dataclass(frozen=True)
class RfControl:
    off: str
    on: str
    query: str
    off_value: str
    on_value: str

    def __post_init__(self):
        for value in (self.off, self.on, self.query, self.off_value, self.on_value):
            if not value.strip() or any(c in value for c in "\r\n"):
                raise ValueError("RF 控制配置必须为非空单行")
        if self.off == self.on or self.query in (self.off, self.on) or self.off_value == self.on_value:
            raise ValueError("RF 开关及查询必须可区分")


class GssCalibratedAdapter:
    def __init__(self, host, calibration: GssCalibration, port=15650,
                 tx_end=b"\n", confirm_power=None, log=None,
                 power_query=None, readback_tolerance_db=0.1, rf_control=None):
        self.host, self.port, self.tx_end = host, port, tx_end
        self.calibration = calibration
        self.confirm_power = confirm_power
        self.power_query = power_query
        self.rf_control = rf_control
        self.rf_suppressed = None
        if not isfinite(readback_tolerance_db) or not 0 <= readback_tolerance_db <= 0.5:
            raise ValueError("功率回读容差必须在 0–0.5 dB")
        self.readback_tolerance_db = readback_tolerance_db
        self.log = log or (lambda *_: None)
        self.owned = False
        self.power = None
        self.confirmed = False

    def _run(self, commands, expected=None):
        return run_operation(self.host, self.port, self.tx_end, commands,
                             expected, self.log)

    def preflight(self):
        state, _ = self._run(["NULL"])
        if state not in (0, 2, 4, 5, 7):
            raise DeviceError("GSS7000 尚未加载就绪场景")

    def start_scenario(self, scenario_id):
        if not scenario_id or any(c in scenario_id for c in '\r\n"'):
            raise DeviceError("场景路径无效")
        # Stop a previous run and load the exact scenario supplied by operator.
        self.owned = True
        state, _ = self._run(["NULL"])
        if state in (4, 5, 7):
            self._run(["-,EN,1"], 2)
        self._run(['SC,"' + scenario_id + '"'], 2)
        self._run(["TR,0", "RU"], 5)

    def set_power_dbm(self, target):
        command = self.calibration.command(target)
        self.confirmed = False
        self.power = None
        state, _ = self._run([command])
        if state != 5:
            raise DeviceError("GSS7000 未处于运行状态")
        self.power = target
        self.log("设定目标: " + str(target) + " dBm；远程参考 dB 指令: " + command)

    def verify_power_dbm(self, target):
        if self.rf_suppressed is True:
            return False
        state, _ = self._run(["NULL"])
        if state != 5 or self.power != target:
            self.confirmed = False
            return False
        if self.power_query is not None:
            state, raw = self._run([self.power_query])
            try:
                actual = float(raw)
            except (TypeError, ValueError) as exc:
                raise DeviceError("功率回读不是已核验的标量 dB") from exc
            expected = self.calibration.to_reference_db(target)
            self.log(f"仪表功率回读: {actual} dB; 预期: {expected} dB")
            if state != 5 or not isfinite(actual) or abs(actual - expected) > self.readback_tolerance_db:
                self.confirmed = False
                return False
        if not self.confirmed:
            if self.confirm_power is None:
                raise DeviceError("缺少独立 RF 功率核验证据；不能把 V6 设定值视为读回")
            evidence = self.confirm_power(target, self.calibration)
            if not isinstance(evidence, str) or not evidence.strip():
                raise DeviceError("外部 RF 功率核验证据为空")
            self.log("独立功率核验: " + evidence)
            self.confirmed = True
        return True

    def _verify_rf(self, suppressed):
        if self.rf_control is None:
            raise DeviceError("未配置现场验证的 RF 开关指令")
        state, data = self._run([self.rf_control.query])
        expected = self.rf_control.off_value if suppressed else self.rf_control.on_value
        if state != 5 or data != expected:
            self.rf_suppressed = None
            raise DeviceError("RF 状态回读不一致")
        self.rf_suppressed = suppressed

    def suppress_rf(self):
        if not self.owned or self.rf_control is None:
            raise DeviceError("RF 抑制未配置或场景不受本任务控制")
        self.rf_suppressed = None
        self._run([self.rf_control.off], 5)
        self._verify_rf(True)

    def restore_rf(self, target):
        if not self.owned or self.rf_suppressed is not True:
            raise DeviceError("未确认 RF 已抑制")
        if self.power_query is None:
            raise DeviceError("恢复 RF 前必须配置功率回读")
        self.set_power_dbm(target)
        state, data = self._run([self.power_query])
        try:
            actual = float(data)
        except (ValueError, TypeError) as exc:
            raise DeviceError("恢复前功率回读无效") from exc
        if state != 5 or not isfinite(actual) or abs(actual - self.calibration.to_reference_db(target)) > self.readback_tolerance_db:
            raise DeviceError("恢复前功率未核验")
        self.rf_suppressed = None
        self._run([self.rf_control.on], 5)
        self._verify_rf(False)
        if not self.verify_power_dbm(target):
            raise DeviceError("恢复后功率未核验")

    def safe_stop(self):
        if not self.owned:
            return True
        state, _ = self._run(["-,EN,1"], 2)
        self.owned = False
        self.power = None
        self.confirmed = False
        return state == 2
