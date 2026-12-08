"""SimREPLAYplus control for a manually loaded, operator-verified scenario."""
import math
import re
from datetime import datetime, timezone, timedelta

from .core import DeviceError, verified_readback
from .gss_remote import run_operation
from .gss_versions import DIALECTS


MONTHS = "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split()
TIME_DURATION = "9 00:00:00"


def format_start_time(value):
    value = value.astimezone(timezone.utc)
    # Six-second boundary, independent of Windows locale.
    value = value.replace(second=value.second - value.second % 6, microsecond=0)
    return value, f"{value.day:02d}-{MONTHS[value.month-1]}-{value.year:04d} {value:%H:%M:%S}"


def parse_start_time(raw):
    # STTIME is the start epoch, not elapsed simulation time.
    pattern = (r'(?:STTIME\s*[,=:]\s*)?'
               r'(\d{1,2})-([A-Z]{3})-(\d{4})\s+(\d{2}):(\d{2}):(\d{2})'
               r'(?:\.0+)?(?:\s*,\s*\d+\s+\d{2}:\d{2}:\d{2})?')
    match = re.fullmatch(pattern, raw.strip().strip('"').upper())
    if not match:
        raise DeviceError("STTIME 返回格式未识别：" + raw)
    day, month, year, hour, minute, second = match.groups()
    try:
        return datetime(int(year), MONTHS.index(month)+1, int(day), int(hour), int(minute),
                        int(second), tzinfo=timezone.utc)
    except ValueError as exc:
        raise DeviceError("STTIME 日期无效：" + raw) from exc


def return_to_ready(run, state, *, cleanup=False):
    """V6: stop only when running; accept direct ready or rewind ended."""
    if state == 5:
        state, _ = run(["-,EN,1"], (2, 7), cleanup=cleanup, timeout=5)
    if state == 7:
        state, _ = run(["-,RW"], (2,), cleanup=cleanup, timeout=5)
    if state != 2:
        raise DeviceError(f"仪表未进入就绪态（状态 {state}），禁止继续设置时间")
    return state


def synchronize_scenario_time(run, scenario_id, version, *, now=None, log=lambda *_: None):
    """Use the operator-verified V6 sequence, without reloading the scenario."""
    if version != "6.00.02":
        raise DeviceError("当前版本未验证 START_TIME 对齐流程，请使用 V6 或手动对齐")
    now = now or (lambda: datetime.now(timezone.utc))
    state, raw_scenario = run(["SC_NAME"])
    if state not in (2, 5, 7) or raw_scenario.strip().strip('"').strip() != scenario_id:
        raise DeviceError(f"仪表当前场景不一致或状态 {state} 不允许时间对齐")
    initial_state = state
    start_attempted = False
    try:
        log(f"时间同步：当前仪表状态 {state}，按状态进入就绪")
        return_to_ready(run, state)
        target, formatted = format_start_time(now())
        command = f"START_TIME,{formatted},{TIME_DURATION}"
        state, _ = run([command])
        if state != 2:
            raise DeviceError(f"START_TIME 后未保持就绪态（状态 {state}），禁止启动")
        state, _ = run(["TR,0"])
        if state not in (2, 4):
            raise DeviceError(f"TR,0 后状态异常（状态 {state}），禁止启动")
        start_attempted = True
        run(["RU"], 5)
        state, raw = run(["STTIME"])
        actual = parse_start_time(raw)
        if state != 5 or actual != target:
            raise DeviceError(f"STTIME 回读不匹配或场景未运行：期望 {formatted}，实际 {raw}，状态 {state}")
        evidence = {"source": "STTIME_START_EPOCH_READBACK", "time_system": "UTC_ASSUMED",
                    "target_utc": target.isoformat(), "readback_utc": actual.isoformat(),
                    "readback_beijing": actual.astimezone(timezone(timedelta(hours=8))).isoformat(),
                    "duration": TIME_DURATION, "raw_sttime": raw, "state": state,
                    "initial_state": initial_state, "start_time_set_in_state": 2,
                    "checked_utc": now().isoformat(), "current_simulation_time_verified": False}
        log("场景起始时间对齐成功（STTIME 回读）: " + raw)
        return evidence
    except Exception as exc:
        if start_attempted:
            try:
                state, _ = run(["NULL"], cleanup=True)
                return_to_ready(run, state, cleanup=True)
            except Exception as cleanup:
                raise DeviceError(f"时间对齐失败: {exc}；RF 停止未确认，请在仪表本地核验: {cleanup}") from exc
        else:
            log("时间同步未启动场景；不自动重发 EN/RW，请核对仪表当前状态")
        raise


class GssCalibratedAdapter:
    def __init__(self, host, calibration, port=15650, tx_end=b"\n",
                 log=None, *, power_query=None, tolerance_db=0.1,
                 check=lambda: None, auto_time_sync=False):
        self.host, self.port, self.tx_end = host, port, tx_end
        self.calibration = calibration
        self.log = log or (lambda *_: None)
        self.check = check
        self.auto_time_sync = auto_time_sync
        self.time_evidence = None
        if power_query and not DIALECTS[calibration.version].read_power:
            raise DeviceError("此版本不支持远程功率读回，请清空查询配置")
        self.power_query = power_query
        self.tolerance_db = tolerance_db
        self.owned = False
        self.power = None
        self.power_evidence = None

    def _run(self, commands, expected=None, cleanup=False, timeout=30):
        return run_operation(self.host, self.port, self.tx_end, commands, expected, self.log,
                             check=None if cleanup else self.check, command_timeout=8, timeout=timeout)

    def inspect(self):
        state, identity = self._run(["*IDN?"])
        state, scenario = self._run(["SC_NAME"])
        allowed = (2, 5, 7) if self.auto_time_sync else (2, 4, 5)
        if not identity.strip() or not scenario.strip() or state not in allowed:
            raise DeviceError("仪表未返回可用身份或已加载场景")
        return {"identity": identity, "scenario": scenario.strip().strip('"'), "state": state,
                "version": self.calibration.version, "host": self.host, "port": self.port,
                "calibration": vars(self.calibration).copy(),
                "satellite_count_source": "MANUAL_CONFIRMATION_REQUIRED"}

    def preflight(self):
        return self.inspect()

    def start_scenario(self, scenario_id):
        status = self.inspect()
        if status["scenario"] != scenario_id:
            raise DeviceError("仪表当前场景与人工确认名称不一致，请在原厂软件核对")
        self.scenario = scenario_id
        if self.auto_time_sync:
            # The synchronization routine handles cleanup once RU has been sent.
            # Do not reissue EN/RW after a failed transition.
            self.owned = False
            self.time_evidence = None
            self.time_evidence = synchronize_scenario_time(self._run, scenario_id, self.calibration.version, log=self.log)
            self.owned = True
            return
        self.owned = True
        if status["state"] != 5:
            self._run(["TR,0", "RU"], 5)

    def use_operator_scenario(self, scenario_id):
        """Accept RF already started by the operator, without starting or reloading it."""
        status = self.inspect()
        if status["state"] != 5 or status["scenario"] != scenario_id:
            raise DeviceError("请在原厂软件运行已核对的场景后再调功率")
        self.scenario = scenario_id

    def set_power_dbm(self, target):
        command = self.calibration.command(target)
        self.power = self.power_evidence = None
        state, _ = self._run(["NULL"])
        if state != 5:
            raise DeviceError("请先运行已核验的静态场景")
        state, _ = self._run([command])
        if state != 5:
            raise DeviceError("GSS7000 未保持运行状态")
        self.power = target
        if not self.power_query:
            self.power_evidence = {"source": "COMMAND_ACCEPTED_NO_READBACK",
                "target_dbm": target, "reference_db": self.calibration.to_reference_db(target),
                "actual_dbm": None, "actual_power_verified": False,
                "command": command, "command_accepted": True}
        self.log(f"目标 {target:g} dBm；指令参考值 {self.calibration.to_reference_db(target):g} dB")

    def read_power_dbm(self, target=None):
        if self.power_query:
            state, raw = self._run([self.power_query])
            try:
                db = float(raw)
            except (TypeError, ValueError) as exc:
                raise DeviceError("查询未返回已核实的单个参考 dB 值") from exc
            if state != 5 or not math.isfinite(db):
                raise DeviceError("仪表运行状态或参考 dB 读回无效")
            actual = self.calibration.measured_output_dbm + db - self.calibration.command_reference_db
            return {"actual_dbm": actual, "reference_db": db, "source": "REMOTE_REFERENCE_DB_CALIBRATED"}
        raise DeviceError("当前不支持远程功率读回；最近设定值不是实测功率")

    def verify_power_dbm(self, target):
        state, scenario = self._run(["SC_NAME"])
        if state != 5 or self.power != target or scenario.strip().strip('"') != self.scenario:
            self.power_evidence = None
            return False
        if self.power_query:
            reading = self.read_power_dbm(target)
            verified_readback(reading["actual_dbm"], target, self.tolerance_db)
            self.power_evidence = reading
            return True
        return bool(self.power_evidence and self.power_evidence.get("command_accepted") is True
                    and self.power_evidence.get("target_dbm") == target)

    def safe_stop(self):
        if not self.owned:
            return True
        if self.calibration.version == "6.00.02":
            state, _ = self._run(["NULL"], cleanup=True)
            state = return_to_ready(self._run, state, cleanup=True)
        else:
            state, _ = self._run(["-,EN,1"], 2, cleanup=True)
        self.owned = False
        self.power = self.power_evidence = None
        return state == 2
