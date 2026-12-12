"""Operator workbench. Each action runs on a worker with exclusive device ownership."""
from datetime import datetime, timezone
from pathlib import Path
from threading import Event
from time import monotonic
from uuid import uuid4

from PySide6.QtCore import QSettings, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QGridLayout, QHBoxLayout,
    QHeaderView, QLineEdit, QPlainTextEdit, QProgressBar, QPushButton, QSizePolicy, QStackedWidget,
    QSplitter, QTabBar, QTableWidgetItem, QVBoxLayout, QWidget,
)

from . import __version__
from .adb import run_adb
from .core import DeviceError, PASS_COUNT, SAMPLES, UserStop
from .gss_calibration import GssCalibration
from .gss_remote import STATES, run_operation
from .mock import WorkflowMock
from .phone import PhoneSession
from .presentation import quantity, reason_text, state_text
from .stage4_fixed import TaskStop, TestPlan, run_task, quick_step_value, quick_count_value
from .stage45_environment import inspect_ephemeris, normalize_scenario, ephemeris_description, check_display
from .stage45_instruments import GssCalibratedAdapter, synchronize_scenario_time
from .stage45_phone import UsbGnssAdapter
from .stage45_reports import MODES, export_stage45, dated_task_directory, beijing_time
from .satellite_cn0 import average_cn0, cn0_display
from .storage import Store
from .transports import AdbTransport
from .widgets import card, label, scroll, table, screenshot_cell, bind_screenshot_column
from .operator_views import NumericItem, ResultControls, color_item

CONNECTION = {"host": ("GSS7000 地址", ""), "scenario": ("当前仪表场景（自动）", "")}
MANUAL_ENV = {
    "time": ("场景时间 UTC（可选记录）", ""),
    "lat": ("参考纬度 (WGS84)", ""), "lon": ("参考经度 (WGS84)", ""),
}
ENV = {**CONNECTION, "ephemeris_path": ("星历文件（固定路径）", ""), **MANUAL_ENV,
       "port": ("TCP 端口", "15650")}
QUICK = {"target": ("起始/目标功率 (dBm)", "-120")}
START = {"start": ("起始功率 (dBm)", "-120")}
SEARCH = {"levels": ("最大档数", "25"), "search_precision": ("搜索精度 (dB)", "0.5")}
ADV = {
    "measured": ("参考实测功率 (dBm)", ""), "reference": ("对应参考值 (dB)", ""),
    "low": ("校准下限 (dBm)", ""), "high": ("校准上限 (dBm)", ""),
    "calibration": ("校准证据", ""), "plane": ("功率参考平面", ""),
    "query": ("经验证的标量 dB 查询（V10 可选）", ""),
    "tolerance": ("功率核验容差 (dB)", "0.1"), "settle": ("功率稳定等待 (s)", "2"),
    "observation": ("定位观察窗口 (s)", "30"), "off": ("定位关闭等待 (s)", "2"),
    "assist": ("辅助数据等待 (s)", "30"),
    "consecutive": ("连续 INVALID 上限", "3"), "invalid": ("单档 INVALID 上限", "8"),
    "timeout": ("任务超时 (s)", "7200"), "folder": ("结果目录", "results/v0.2"),
}


def migrate_observation_setting(settings):
    """Reduce the legacy 180-second saved window once; retain other settings."""
    marker = "observation_60s_migrated"
    if str(settings.value(marker, "false")).lower() == "true":
        return
    try:
        old = float(settings.value("observation", "30"))
    except (TypeError, ValueError):
        old = None
    if old == 180:
        settings.setValue("observation", "60")
    settings.setValue(marker, "true")
    settings.sync()


def build_plan(mode, v, mock=False):
    quick_sweep = mode == "quick" and bool(v.get("quick_sweep")) and not v.get("quick_single", False)
    # Real quick search uses the verified calibration envelope, not a manual floor.
    quick_floor, quick_ceiling = -140.0, -110.0
    if quick_sweep:
        quick_floor = -200.0 if mock else float(v["low"])
        quick_ceiling = max(-110.0, float(v["target"])) if mock else float(v["high"])
    # Formal search also uses calibrated bounds, ignoring legacy manual limits.
    formal_floor, formal_ceiling = -140.0, -110.0
    if mode == "search":
        formal_floor = -200.0 if mock else float(v["low"])
        formal_ceiling = max(-110.0, float(v["start"])) if mock else float(v["high"])
    return TestPlan(float(v["target" if mode == "quick" else "start"]),
                    float(v["lat"] or ("0" if mock else "")), float(v["lon"] or ("0" if mock else "")),
                    v["scenario"] or ("Mock static" if mock else ""),
                    v["calibration"] or ("Mock calibration" if mock else ""), mode=mode, mock=mock,
                    minimum_dbm=formal_floor,
                    maximum_dbm=formal_ceiling,
                    search_precision_db=float(v.get("search_precision", "0.5")) if mode == "search" else 0.5,
                    maximum_levels=int(v["levels"]) if mode == "search" else (200 if quick_sweep else 1),
                    quick_sweep=quick_sweep,
                    quick_step_db=quick_step_value(v.get("step", 1)) if quick_sweep else 1.0,
                    quick_minimum_dbm=quick_floor,
                    quick_maximum_dbm=quick_ceiling,
                    quick_count=quick_count_value(v["count"]) if mode == "quick" else 1, observation_s=float(v["observation"]),
                    settle_s=0 if mock else float(v["settle"]), task_timeout_s=float(v["timeout"]),
                    consecutive_invalid=int(v["consecutive"]), maximum_invalid=int(v["invalid"]))


class WorkflowWorker(QThread):
    message = Signal(str, str)
    update = Signal(str, object)
    completed = Signal(object)

    def __init__(self, action, values, mock, usb, adb, directory, plan):
        super().__init__()
        self.action, self.values, self.mock, self.usb, self.adb = action, values, mock, usb, adb
        self.directory, self.plan = directory, plan
        self.cancel = Event()
        self.stop = TaskStop(self.cancel, plan.task_timeout_s if plan else 120)
        self.phone_adapter = None

    def check(self):
        self.stop.check()
        if self.usb is not None:
            self.usb.check()
        if self.phone_adapter is not None:
            self.phone_adapter.heartbeat()

    def info(self, message):
        self.message.emit("INFO", message)

    def probe(self):
        v = self.values
        gss_ready = phone_ready = False
        self.stop.check()
        try:
            if not v["host"] or not 1 <= int(v["port"]) <= 65535:
                raise ValueError("请填写仪表 IP 地址及有效端口")
            state, identity = run_operation(v["host"], int(v["port"]), b"\n", ["*IDN?"], None,
                                            self.info, check=self.stop.check, command_timeout=8)
            state, scenario = run_operation(v["host"], int(v["port"]), b"\n", ["SC_NAME"], None,
                                            self.info, check=self.stop.check, command_timeout=8)
            scenario = normalize_scenario(scenario)
            allowed = (2, 4, 5, 7) if v.get("version") == "6.00.02" else (2, 4, 5)
            gss_ready = bool(identity and scenario and state in allowed)
            self.update.emit("GSS", {"identity": identity, "scenario": scenario, "state": state,
                                     "checked_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")})
        except Exception as exc:
            self.update.emit("GSS_ERROR", str(exc))
            self.message.emit("ERROR", "GSS7000: " + str(exc))
        self.stop.check()
        self.update.emit("PHONE_CHECKING", None)
        try:
            if self.usb is None:
                raise DeviceError(v.get("phone_claim_error") or "手机 USB 未连接或未授权")
            phone = self.probe_phone()
            phone_ready = bool(phone.get("ready") is True and phone.get("active_attempt") is None
                               and phone.get("cellular_default_network") is True
                               and phone.get("wifi_connected") is False)
        except Exception as exc:
            self.update.emit("PHONE_ERROR", str(exc))
            self.message.emit("ERROR", "手机: " + str(exc))
        self.stop.check()
        data = inspect_ephemeris(v["ephemeris_path"]) if v["ephemeris_path"] else None
        self.update.emit("EPHEMERIS", data)
        return {"gss_ready": gss_ready, "phone_ready": phone_ready,
                "ephemeris_ready": bool(data and data.get("validity") == "COVERED"),
                "ephemeris_readable": bool(data and data.get("status") == "GPS_EPOCHS_READ")}

    def probe_phone(self):
        transport = AdbTransport(self.usb, self.adb)
        with Store(":memory:") as store:
            from .core import RunConfig
            run = store.create_run(RunConfig(-120, 1))
            try:
                transport.connect()
                phone = PhoneSession(transport, store, run, lambda *_: None).command("HELLO")
                self.check()
                try:
                    phone["android_version"] = run_adb(
                        self.adb, "shell", "getprop", "ro.build.version.release", serial=self.usb.device.serial)
                except DeviceError as exc:
                    self.info("Android 版本读取失败: " + str(exc))
                self.check()
            finally:
                transport.disconnect()
        self.update.emit("PHONE", phone)
        return phone

    def run(self):
        v, action = self.values, self.action
        try:
            ephemeris = None
            if self.plan and not self.mock:
                ephemeris = inspect_ephemeris(v["ephemeris_path"])
                self.update.emit("EPHEMERIS", ephemeris)
                if not ephemeris or ephemeris.get("status") != "GPS_EPOCHS_READ":
                    raise DeviceError("星历文件不可读：" + ephemeris_description(ephemeris))
                if ephemeris_identity(ephemeris) != ephemeris_identity(v.get("checked_ephemeris")):
                    raise DeviceError("星历文件或有效性已变化，请重新核对现场条件")
            if action == "check":
                if self.mock:
                    self.update.emit("GSS", {"identity": "MOCK · GSS7000", "scenario": "Mock static",
                                             "state": 2, "checked_utc": None})
                    self.update.emit("PHONE", {"model": "MOCK", "app_version": "模拟", "ready": True,
                                               "cellular_default_network": True, "wifi_connected": False})
                checks = ({"gss_ready": True, "phone_ready": True, "ephemeris_ready": True, "ephemeris_readable": True}
                          if self.mock else self.probe())
                self.completed.emit({"status": "CHECKED", "ready": all(checks[k] for k in ("gss_ready", "phone_ready", "ephemeris_ready")), **checks})
                return
            if action == "time_sync":
                if self.mock:
                    current = datetime.now(timezone.utc)
                    evidence = {"source": "MOCK", "readback_utc": current.isoformat(),
                                "readback_beijing": current.astimezone().isoformat()}
                else:
                    def run(commands, expected=None, cleanup=False, timeout=30):
                        return run_operation(v["host"], int(v["port"]), b"\n", commands, expected,
                                             self.info, check=None if cleanup else self.stop.check,
                                             timeout=timeout, command_timeout=8)
                    evidence = synchronize_scenario_time(run, v["scenario"], v["version"], log=self.info)
                self.update.emit("TIME_SYNC", evidence)
                self.completed.emit({"status": "TIME_SYNCED", "evidence": evidence})
                return
            if action == "rf_stop":
                if not self.mock:
                    control = (v["host"], int(v["port"]), b"\n")
                    state, scenario = run_operation(*control, ["SC_NAME"], None, self.info, command_timeout=8)
                    if normalize_scenario(scenario) != v["scenario"] or state not in (2, 4, 5, 7):
                        raise DeviceError("无法核对待停止的场景，请在仪表本地停止 RF")
                    if state != 2:
                        run_operation(*control, ["-,EN,1"], 2, self.info, timeout=30, command_timeout=8)
                self.completed.emit({"status": "RF_STOPPED"})
                return
            if self.mock:
                gss, phone = WorkflowMock.build(self.stop, float(v["last"] or v["target"]))
            else:
                calibration = GssCalibration(v["version"], float(v["measured"]), float(v["reference"]),
                                             v["calibration"], v["plane"], float(v["low"]), float(v["high"]))
                gss = GssCalibratedAdapter(v["host"], calibration, int(v["port"]),
                                          log=self.info, power_query=v["query"] or None,
                                          tolerance_db=float(v["tolerance"]), check=self.check,
                                          auto_time_sync=bool(self.plan and v.get("auto_time_sync")))
                if self.plan:
                    off, assist = float(v["off"]), float(v["assist"])
                    if not 0 < off <= 30 or not 0 <= assist <= 300:
                        raise ValueError("冷启动等待配置超出范围")
                    calibration.to_reference_db(self.plan.power_dbm)
                    if self.plan.quick_sweep:
                        calibration.to_reference_db(self.plan.quick_minimum_dbm)
                        calibration.to_reference_db(self.plan.quick_maximum_dbm)
                    if self.plan.mode == "search":
                        calibration.to_reference_db(self.plan.minimum_dbm)
                        calibration.to_reference_db(self.plan.maximum_dbm)
                    phone = UsbGnssAdapter(self.usb, self.adb, self.directory / "phone-audit.sqlite",
                                           None, self.info, self.stop, startup_mode="COLD",
                                           observation_s=self.plan.observation_s,
                                           location_off_s=off, assistance_wait_s=assist,
                                           require_screen_off=True, notify=self.update.emit)
                    self.phone_adapter = phone
            if self.plan:
                evidence = {"ephemeris": v["ephemeris_path"] or None,
                            "ephemeris_metadata": ephemeris,
                            "ephemeris_loaded_source": "MOCK" if self.mock else "OPERATOR_CONFIRMED",
                            "scenario_time": v["time"] or None,
                            "scenario_time_source": "MOCK" if self.mock else
                                ("OPERATOR_RECORDED_UTC" if v["time"] else "OPERATOR_CONFIRMED_NOT_READ_BACK"),
                            "scenario_name_source": "MOCK" if self.mock else "SC_NAME_READBACK",
                            "gps_satellites": 8,
                            "source": "MOCK" if self.mock else "OPERATOR_CONFIRMED",
                            "network": "real SIM LTE (manual)" if not self.mock else "MOCK",
                            "connection_check": v.get("connection_check"),
                            "phone_check": v.get("phone_check"),
                            "cold_reset_verification": "MOCK" if self.mock else "NOT_VERIFIED",
                             "location_off_s": v["off"], "assistance_wait_s": v["assist"]}
                result = run_task(self.plan, gss, phone, self.directory, self.stop, self.update.emit, evidence)
                result["report"] = export_stage45(self.directory)[0]
            else:
                self.check()
                if action == "read":
                    if not self.mock and gss.inspect()["scenario"] != v["scenario"]:
                        raise DeviceError("当前场景与人工确认不一致")
                    reading = gss.read_power_dbm()
                else:
                    target = float(v["target"])
                    if not self.mock:
                        calibration.to_reference_db(target)
                        gss.use_operator_scenario(v["scenario"])
                    try:
                        gss.set_power_dbm(target)
                        self.stop.wait(0 if self.mock else float(v["settle"]))
                        self.check()
                        if not gss.verify_power_dbm(target):
                            raise DeviceError("设定功率未确认")
                        reading = gss.power_evidence
                    except Exception:
                        if not self.mock:
                            gss.owned = True
                            if not gss.safe_stop():
                                raise DeviceError("RF 安全停止未确认，请在仪表本地核验")
                        raise
                result = {"status": "POWER", "reading": reading}
            self.completed.emit(result)
        except Exception as exc:
            self.message.emit("ERROR", str(exc))
            self.completed.emit({"status": "PAUSED", "reason": str(exc)})


def ephemeris_identity(data):
    return tuple((data or {}).get(key) for key in ("file", "size_bytes", "mtime_ns", "validity"))


class EphemerisRead(QThread):
    completed = Signal(str, object)

    def __init__(self, path, parent):
        super().__init__(parent)
        self.path = path

    def run(self):
        self.completed.emit(self.path, inspect_ephemeris(self.path))


class Stage45Page(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.worker = self.report = self.current_power = self.output = None
        self.established = False
        self.checked_device = None
        self.gss_snapshot = self.phone_snapshot = None
        self.phone_checked_device = None
        self.phone_check_error = False
        self.environment_checks = None
        self.logs = []
        self.fields = {}
        self.settings = QSettings(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                                  "GNSS-Sensitivity", "Workflow-v0.2")
        self.settings.remove("cold")
        migrate_observation_setting(self.settings)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 3, 0, 0)
        root.setSpacing(4)
        self.setStyleSheet('QPushButton { padding: 3px 8px; min-height: 18px; } QLineEdit, QComboBox { padding: 2px 5px; min-height: 20px; }')
        self.body_widget = QWidget()
        body = QVBoxLayout(self.body_widget)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(4)
        self.page_view = scroll(self.body_widget)
        root.addWidget(self.page_view)

        panel, content = card()
        self.environment_panel = panel
        content.setContentsMargins(8, 5, 8, 5)
        content.setSpacing(3)
        self.gss_status = label(f"桌面 v{__version__} · GSS7000 未验证", "muted", True)
        self.phone_status = label("手机：USB 待检测", "muted", True)
        self.phone_status.setToolTip("USB 设备发现与手机采集服务 HELLO 检查是两个独立状态；APP 端口 18765 由程序自动转发。")
        connection_row = QHBoxLayout()
        connection_row.addWidget(label("测试模式"))
        connection_row.addWidget(window.mode, 1)
        connection_row.addWidget(self.button("设备管理", window.show_devices))
        content.addLayout(connection_row)
        self.add_fields(content, {"host": CONNECTION["host"]}, compact=True)
        self.fields["scenario"] = QLineEdit(panel)
        self.fields["scenario"].setReadOnly(True)
        self.fields["scenario"].hide()
        self.gss_status.setParent(panel)
        self.gss_status.hide()
        self.phone_status.setParent(panel)
        self.phone_status.hide()
        self.phone_power = label("屏幕与后台状态待检查", "muted", True)
        self.phone_power.setParent(panel)
        self.phone_power.hide()
        self.check_time = label("连接检查时间 —", "muted", True)
        self.check_time.setParent(panel)
        self.check_time.hide()
        self.add_fields(content, {"ephemeris_path": ENV["ephemeris_path"]})
        files = QHBoxLayout()
        self.ephemeris_browse = self.button("浏览星历文件…", self.choose_ephemeris)
        self.ephemeris_refresh = self.button("刷新星历", self.ephemeris_summary)
        files.addWidget(self.ephemeris_browse)
        files.addWidget(self.ephemeris_refresh)
        path_grid = content.itemAt(content.count() - 1).layout()
        path_grid.addLayout(files, 0, 2)
        self.ephemeris_status = label("", "muted", True)
        self.ephemeris_status.setParent(panel)
        self.ephemeris_status.hide()
        self.ephemeris_data = None
        self.ephemeris_reader = None
        self.pending_ephemeris = False
        self.ephemeris_summary()
        self.environment_status = label("环境检查：待检查（仪表、手机、星历）", "heading", True)
        self.environment_status.setParent(panel)
        self.environment_status.hide()
        self.confirmed = QCheckBox("现场条件已确认")
        self.confirmed.setToolTip("已在仪表核对星历有效性、场景时间、静态真值及仅 8 颗 GPS；屏蔽箱、RF、真实 SIM LTE 已确认")

        self.check_button = self.button("环境检查", lambda: self.begin("check"))
        self.rf_stop = self.button("停止仪表 RF", lambda: self.begin("rf_stop"))
        self.rf_stop.setProperty("role", "stop")
        self.time_status = label("场景时间：待对齐", "muted", True)
        content.addWidget(self.time_status)
        self.auto_time_sync = QCheckBox("开始测试时自动对齐时间")
        self.auto_time_sync.setChecked(str(self.settings.value("auto_time_sync", "true")).lower() == "true")
        self.auto_time_sync.toggled.connect(lambda checked: self.settings.setValue("auto_time_sync", "true" if checked else "false"))
        self.time_sync_button = self.button("立即对齐时间", lambda: self.begin("time_sync"))
        content.addWidget(self.auto_time_sync)
        self.environment_check_detail = label("仪表、手机、星历：待检查", "muted", True)
        content.addWidget(self.environment_check_detail)
        self.environment_dialog = self.settings_window("测试环境设置", panel, 650, 400, scrollable=True)
        self.environment_toggle = self.button("环境设置", self.show_environment)
        env_card, env_body = card()
        self.environment_card = env_card
        env_body.setContentsMargins(7, 4, 7, 4)
        env_body.setSpacing(2)
        env_row = QHBoxLayout()
        self.environment_summary = self.compact_label("环境待检查")
        env_row.addWidget(self.environment_summary, 1)
        for widget in (self.environment_toggle, self.check_button, self.time_sync_button, self.rf_stop):
            env_row.addWidget(widget)
        env_body.addLayout(env_row)
        self.ephemeris_summary_label = self.compact_label("")
        env_details = QHBoxLayout()
        env_details.addWidget(self.ephemeris_summary_label, 1)
        env_details.addWidget(self.confirmed)
        env_body.addLayout(env_details)
        self.ephemeris_summary_label.hide()
        env_details.insertStretch(0, 1)
        tiles = QHBoxLayout()
        self.environment_tiles = {}
        for name in ("仪表", "手机", "LTE", "星历"):
            tile, fields = card(name)
            fields.setContentsMargins(7, 3, 7, 3)
            value = self.compact_label("未核验")
            fields.addWidget(value)
            tile.mouseReleaseEvent = lambda _event: self.show_environment()
            self.environment_tiles[name] = value
            tiles.addWidget(tile, 1)
        env_body.addLayout(tiles)
        body.addWidget(env_card)

        actions, actions_layout = card()
        actions_layout.setContentsMargins(7, 4, 7, 4)
        actions_layout.setSpacing(3)
        mode_row = QHBoxLayout()
        self.test_tabs = QTabBar()
        self.test_tabs.addTab("快速测试")
        self.test_tabs.addTab("正式测试")
        self.test_tabs.setExpanding(False)
        mode_row.addWidget(self.test_tabs)
        self.power_label = label("当前功率 — dBm")
        self.power_label.setObjectName("currentTestPower")
        self.power_label.setAccessibleName("当前测试功率")
        self.power_label.setToolTip("功率未确认")
        mode_row.addStretch(1)
        self.advanced_toggle = self.button("高级参数", self.show_advanced)
        mode_row.addWidget(self.advanced_toggle)
        actions_layout.addLayout(mode_row)
        self.test_stack = QStackedWidget()
        self.test_stack.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self.test_tabs.currentChanged.connect(self.test_stack.setCurrentIndex)
        actions_layout.addWidget(self.test_stack)
        actions_layout.addStretch(1)

        quick = QWidget()
        q = QVBoxLayout(quick)
        q.setContentsMargins(0, 0, 0, 0)
        q.setSpacing(3)
        self.step = self.combo("step", ["5", "2", "1", "0.5"], editable=True)
        self.count = self.combo("count", ["1", "3", "5"], editable=True)
        self.step.setToolTip("可直接输入或下拉选择初始步长，单位 dB")
        self.count.setToolTip("可直接输入或下拉选择每档测量次数（1～1000）")
        self.quick_sweep = QCheckBox("自动搜索 0.5 dB")
        self.quick_sweep.setChecked(str(self.settings.value("quick_sweep", "true")).lower() == "true")
        self.quick_single = QCheckBox("仅测试当前功率")
        self.quick_single.setToolTip("仅测量当前指定功率，执行次数栏设置的次数后停止，不搜索其他档位")
        self.quick_single.setChecked(not self.quick_sweep.isChecked())
        self.quick_sweep.toggled.connect(lambda checked: self.settings.setValue("quick_sweep", "true" if checked else "false"))
        self.quick_sweep.toggled.connect(lambda checked: self.quick_single.setChecked(not checked))
        self.quick_single.toggled.connect(lambda checked: self.quick_sweep.setChecked(not checked))
        fields_row = QHBoxLayout()
        fields_row.setSpacing(12)
        self.inline_fields(fields_row, QUICK, ("起始功率 (dBm)",))
        self.fields["target"].setToolTip("自动搜索不另设上下限，使用高级参数中的已校准功率范围。")
        self.field_group(fields_row, "步长", self.step)
        self.field_group(fields_row, "次数", self.count)
        fields_row.addStretch(1)
        q.addLayout(fields_row)
        options = QHBoxLayout()
        options.addWidget(self.quick_sweep)
        options.addWidget(self.quick_single)
        options.addStretch(1)
        q.addLayout(options)
        buttons = QGridLayout()
        self.quick_actions = []
        for title, action in (
            ("设置功率", lambda: self.begin("set")), ("读取功率", lambda: self.begin("read")),
            ("增加功率", lambda: self.adjust(1)), ("降低功率", lambda: self.adjust(-1)),
            ("转入正式起始档", self.transfer), ("开始快速测试", lambda: self.begin("quick")),
        ):
            button = self.button(title, action)
            self.quick_actions.append(button)
            if title == "开始快速测试":
                button.setProperty("role", "primary")
            index = len(self.quick_actions) - 1
            buttons.addWidget(button, index // 4, index % 4)
        self.quick_stop = self.button("停止快速测试", self.stop_quick)
        self.quick_stop.setProperty("role", "stop")
        self.quick_stop.setEnabled(False)
        buttons.addWidget(self.quick_stop, 1, 2, 1, 2)
        q.addLayout(buttons)
        self.quick_candidate = None
        self.quick_candidate_label = self.compact_label("快速候选通过档 —")
        q.addWidget(self.quick_candidate_label)
        self.recent = label("最近快速结果 —", "muted", True)
        self.recent.setParent(quick)
        self.recent.hide()
        self.test_stack.addWidget(quick)

        formal = QWidget()
        f = QVBoxLayout(formal)
        f.setContentsMargins(0, 0, 0, 0)
        f.setSpacing(3)
        formal_row = QHBoxLayout()
        self.mode = self.combo("mode", ["固定功率", "自动临界点搜索"])
        formal_row.addWidget(self.mode)
        self.inline_fields(formal_row, START, ("起始功率 (dBm)",))
        formal_row.addStretch(1)
        self.formal = self.button("开始正式测试", self.start_formal)
        self.formal.setProperty("role", "primary")
        self.stop_button = self.button("停止当前操作", self.stop)
        self.stop_button.setProperty("role", "stop")
        f.addLayout(formal_row)
        f.addWidget(label(f"最多 {SAMPLES} 次 / {PASS_COUNT} PASS 或 {SAMPLES - PASS_COUNT + 1} FAIL 即结束", "muted", True))
        self.search_settings = QWidget()
        search = QHBoxLayout(self.search_settings)
        search.setContentsMargins(0, 0, 0, 0)
        search.setSpacing(10)
        self.inline_fields(search, SEARCH, ("最大档数", "精度 (dB)"))
        self.fields["start"].setToolTip("正式搜索从起始功率独立判定，自动沿用高级参数的已校准功率范围。")
        self.fields["search_precision"].setToolTip("正式搜索先逐档1 dB试探，再按精度逐档细探；相邻失败档复测一次")
        search.addStretch(1)
        f.addWidget(self.search_settings)
        self.mode.currentIndexChanged.connect(lambda index: self.search_settings.setVisible(index == 1))
        self.search_settings.setVisible(self.mode.currentIndex() == 1)
        f.addStretch(1)
        formal_actions = QHBoxLayout()
        formal_actions.addWidget(self.formal)
        formal_actions.addWidget(self.stop_button)
        f.addLayout(formal_actions)
        self.test_stack.addWidget(formal)

        self.advanced, adv = card()
        adv.setContentsMargins(8, 5, 8, 5)
        adv.setSpacing(3)
        self.version = self.combo("version", ["6.00.02", "10.02.00"])
        form = QFormLayout()
        form.addRow("SimREPLAYplus 版本", self.version)
        adv.addLayout(form)
        self.add_fields(adv, {**MANUAL_ENV, "port": ENV["port"], **ADV}, two=True, compact=True)
        self.fields["time"].setPlaceholderText("可选：从仪表记录 UTC")
        self.advanced.setToolTip("参考坐标用于水平误差计算；冷启动准备自动执行并记录，底层 HAL 清理效果待实机验证。")
        self.advanced_dialog = self.settings_window("高级参数", self.advanced, 740, 440, scrollable=True)

        result, r = card()
        r.setContentsMargins(8, 5, 8, 5)
        r.setSpacing(3)
        result_title = QHBoxLayout()
        result_title.addWidget(label("实时试验结果", "heading"))
        result_title.addStretch(1)
        self.result_focus = self.button("最大化结果", self.toggle_result_focus)
        self.result_focus.setCheckable(True)
        result_title.addWidget(self.result_focus)
        r.addLayout(result_title)
        self.status = self.compact_label("待开始")
        self.quick_status = self.formal_status = self.status
        r.addWidget(self.status)
        self.counts = label("", "muted", True)
        self.elapsed = label("总用时 0 s", "muted")
        self.trial_elapsed = label("本次用时 —", "heading")
        self.trial_elapsed.setToolTip("本轮准备、冷启动等待、定位采集及结果核验的实际耗时，不是 TTFF")
        self.started = None
        self.trial_started = None
        self.progress = QProgressBar()
        self.progress.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.progress.setTextVisible(False)
        self.progress.setRange(0, SAMPLES)
        self.progress.setValue(0)
        stats = QHBoxLayout()
        r.addWidget(self.counts)
        stats.setSpacing(12)
        for widget in (self.elapsed, self.trial_elapsed, self.power_label, self.progress):
            stats.addWidget(widget)
        r.addLayout(stats)
        self.phase_line = label("等待任务", "muted", True)
        self.phase_info = None
        r.addWidget(self.phase_line)
        result_actions = QHBoxLayout()
        r.addLayout(result_actions)
        self.attempts = table(("序号", "目标 dBm", "TTFF s", "误差 m", "可见", "解算", "判定", "原因", "北京时间", "C/N₀ (dB-Hz) ↓", "本次用时 s", "手机截图", "平均 C/N₀"))
        header = self.attempts.horizontalHeader()
        self.attempts.setMinimumHeight(65)
        self.attempts.verticalHeader().setDefaultSectionSize(24)
        header.setMinimumSectionSize(56)
        # Keep compact metric columns independent of the viewport's spare width.
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.attempts.ensurePolished()
        self.ensure_result_widths()
        header.moveSection(header.visualIndex(10), header.visualIndex(5) + 1)
        header.moveSection(header.visualIndex(11), header.visualIndex(6) + 1)
        bind_screenshot_column(self.attempts, 11, lambda: self.output, self.open_path,
                               self.set_action_status)
        self.result_widths_initialized = False
        # v0.3 saved header geometry can put the error column first or
        # stretch the average C/N₀ column. Start v0.4 with a clean layout.
        # Restore per-satellite C/N₀ as the default; reset only the old live table layout.
        key = "v040/workbench_columns_cn0"
        if not self.settings.contains(key + "/follow"):
            self.settings.setValue(key + "/follow", self.settings.value(
                "v040/workbench_columns/follow",
                self.settings.value("v030/workbench_columns/follow", True, type=bool), type=bool))
        # Existing v0.4 layouts saved the screenshot column as hidden.
        # Restore that column once without resetting other column preferences.
        if not self.settings.value(key + "/screenshot_visible_migrated", False, type=bool):
            if saved := self.settings.value(key):
                if header.restoreState(saved):
                    self.attempts.setColumnHidden(11, False)
                    self.settings.setValue(key, header.saveState())
            self.settings.setValue(key + "/screenshot_visible_migrated", True)
        self.result_controls = ResultControls(self.attempts, result_actions, self.settings,
                                              key, 6, (7, 12))
        header.setStretchLastSection(False)
        header.setFirstSectionMovable(False)
        if header.visualIndex(0) != 0:
            header.moveSection(header.visualIndex(0), 0)
        details = self.button("试验详情", self.show_attempt_detail)
        result_actions.addWidget(details)
        result_actions.addStretch(1)
        r.addWidget(self.attempts, 1)
        # One full-width parameter area above a full-width result table.
        # Do not restore the v0.3 horizontal splitter orientation.
        self.parameters_expanded = True
        self.results_focused = False
        self.pre_run_expanded = True
        self.saved_config_height = self.settings.value("v040/config_height", 205, type=int)
        control_strip, strip_body = card()
        strip_body.setContentsMargins(7, 2, 7, 2)
        strip_row = QHBoxLayout()
        self.run_kind = label("快速测试", "heading")
        self.run_kind.hide()
        strip_row.addWidget(self.run_kind)
        strip_row.addStretch(1)
        self.parameters_toggle = self.button("收起参数", self.toggle_parameters)
        strip_row.addWidget(self.parameters_toggle)
        self.run_stop = self.button("停止当前操作", self.stop)
        self.run_stop.setProperty("role", "stop")
        self.run_stop.hide()
        strip_row.addWidget(self.run_stop)
        strip_body.addLayout(strip_row)
        body.addWidget(control_strip)
        self.test_tabs.currentChanged.connect(self.update_run_kind)
        self.workspace_splitter = QSplitter(Qt.Orientation.Vertical)
        self.workspace_splitter.setChildrenCollapsible(False)
        self.workspace_splitter.setHandleWidth(6)
        self.config_view = scroll(actions)
        self.config_view.setMinimumHeight(100)
        self.workspace_splitter.addWidget(self.config_view)
        self.workspace_splitter.addWidget(result)
        self.workspace_splitter.setStretchFactor(0, 0)
        self.workspace_splitter.setStretchFactor(1, 1)
        self.workspace_splitter.splitterMoved.connect(self.remember_config_height)
        body.addWidget(self.workspace_splitter, 1)

        reports, rep = card()
        self.report_bar = reports
        rep.setContentsMargins(6, 3, 6, 3)
        rep.setSpacing(3)
        files = QHBoxLayout()
        self.open_report = self.button("打开导出报告", lambda: self.open_path(self.report))
        self.open_folder = self.button("打开结果目录", lambda: self.open_path(self.output))
        files.addWidget(self.open_report)
        files.addWidget(self.open_folder)
        files.addWidget(self.button("C/N₀ 趋势 / 历史结果", self.open_cn0_history))
        files.insertStretch(0, 1)
        rep.addLayout(files)
        logs = QWidget()
        log_layout = QVBoxLayout(logs)
        self.log_filter = QComboBox()
        self.log_filter.addItems(["全部日志", "仅错误"])
        self.log_filter.currentIndexChanged.connect(self.render_logs)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMinimumHeight(150)
        log_layout.addWidget(self.log_filter)
        log_layout.addWidget(self.log_view)
        self.logs_dialog = self.settings_window("运行日志", logs, 850, 450)
        body.addWidget(reports)
        self.environment_status.setWordWrap(True)
        self.environment_status.setToolTip(self.environment_status.text())
        self.update_environment_header()

        self.clock = QTimer(self)
        self.clock.setInterval(500)
        self.clock.timeout.connect(self.refresh_clock)
        for key in ("host", "port"):
            self.fields[key].textChanged.connect(self.invalidate)
        for key in (*MANUAL_ENV, "calibration", "measured", "reference", "query", "plane", "low", "high", "tolerance"):
            self.fields[key].textChanged.connect(self.invalidate_confirmation)
        self.fields["ephemeris_path"].textChanged.connect(self.ephemeris_summary)
        self.fields["ephemeris_path"].textChanged.connect(self.invalidate_confirmation)
        self.fields["ephemeris_path"].textChanged.connect(lambda *_: self.environment_status.setText("星历路径已更改，请重新环境检查"))
        self.version.currentIndexChanged.connect(self.invalidate)
        self.fields["ephemeris_path"].textChanged.connect(lambda *_: self.update_environment_header())
        self.confirmed.toggled.connect(lambda _: self.update_environment_header())
        self.reset_counts()
        self.refresh(False)

    @staticmethod
    def button(text, action):
        widget = QPushButton(text)
        widget.clicked.connect(action)
        return widget

    @staticmethod
    def compact_label(text):
        widget = label(text, "muted")
        widget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        return widget

    def settings_window(self, title, content, width, height, scrollable=False):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.setWindowModality(Qt.WindowModality.WindowModal if title != "运行日志" else Qt.WindowModality.NonModal)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addWidget(scroll(content) if scrollable else content, 1)
        close = self.button("保存并关闭" if title != "运行日志" else "关闭", dialog.accept)
        if title != "运行日志":
            dialog.finished.connect(lambda _: self.save_parameters())
        layout.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)
        screen = self.screen().availableGeometry()
        dialog.resize(min(width, screen.width() - 40), min(height, screen.height() - 60))
        return dialog

    def showEvent(self, event):
        super().showEvent(event)
        if not self.result_widths_initialized:
            self.result_widths_initialized = True
            QTimer.singleShot(0, self.ensure_result_widths)
            QTimer.singleShot(0, self.restore_config_height)

    def remember_config_height(self, *_):
        if self.parameters_expanded and not self.results_focused:
            sizes = self.workspace_splitter.sizes()
            if sizes and sizes[0] > 0:
                self.saved_config_height = sizes[0]
                self.settings.setValue("v040/config_height", sizes[0])

    def restore_config_height(self):
        if self.parameters_expanded and not self.results_focused:
            available = self.workspace_splitter.height()
            height = min(max(100, self.saved_config_height), max(100, available - 175))
            self.workspace_splitter.setSizes([height, max(175, available - height)])

    def update_run_kind(self, *_):
        running = self.worker is not None and self.worker.plan is not None
        title = MODES.get(self.worker.action) if running else self.test_tabs.tabText(self.test_tabs.currentIndex())
        self.run_kind.setText(title or "测试")
        self.run_kind.setVisible(not self.parameters_expanded or self.results_focused)

    def apply_workspace_layout(self):
        expanded = self.parameters_expanded and not self.results_focused
        self.config_view.setVisible(expanded)
        self.parameters_toggle.setText("收起参数" if expanded else "展开参数")
        self.parameters_toggle.setEnabled(not self.results_focused)
        self.environment_card.setVisible(not self.results_focused)
        self.report_bar.setVisible(not self.results_focused)
        self.result_focus.setText("还原工作台" if self.results_focused else "最大化结果")
        self.result_focus.setChecked(self.results_focused)
        self.update_run_kind()
        if expanded:
            QTimer.singleShot(0, self.restore_config_height)

    def set_parameters_expanded(self, expanded):
        if not expanded:
            self.remember_config_height()
        self.parameters_expanded = expanded
        self.apply_workspace_layout()

    def toggle_parameters(self):
        self.set_parameters_expanded(not self.parameters_expanded)

    def toggle_result_focus(self):
        if not self.results_focused:
            self.remember_config_height()
        self.results_focused = not self.results_focused
        self.apply_workspace_layout()

    def ensure_result_widths(self):
        # The final Windows/DPI font may only be resolved after showing the widget.
        # Account for header padding and the sort indicator as well as cell text.
        header = self.attempts.horizontalHeader()
        header.setMinimumHeight(header.fontMetrics().height() + 16)
        metrics = self.attempts.fontMetrics()
        samples = {0: (64, "9999"), 1: (88, "-160.0"),
                   2: (72, "20.300"), 3: (76, "101.30"),
                   4: (56, "8"), 5: (56, "8"), 6: (72, "INVALID"),
                   7: (180, "观察窗口内未定位 · 卫星不足"),
                   8: (165, "2026-12-08 09:30:15"),
                   9: (280, "23.5 / 22.8 / 21.6 / 20.9 / 20.1 / 19.5 / 18.7 / 17.2"),
                   10: (100, "本次用时 s"), 11: (92, "查看截图"),
                   12: (100, "22.5")}
        for column, (minimum, text) in samples.items():
            if self.attempts.isColumnHidden(column):
                continue
            title = self.attempts.horizontalHeaderItem(column).text()
            required = max(minimum, metrics.horizontalAdvance(text) + 24,
                           header.fontMetrics().horizontalAdvance(title) + 32,
                           header.sectionSizeHint(column) + 8)
            self.attempts.setColumnWidth(column, required if not getattr(
                self, "result_widths_initialized", False) else max(
                    self.attempts.columnWidth(column), required))

    def refresh_clock(self):
        now = monotonic()
        if self.started is not None:
            self.elapsed.setText(f"总用时 {max(0, now - self.started):.0f} s")
        if self.trial_started is not None:
            self.trial_elapsed.setText(f"本次用时 {max(0, now - self.trial_started):.1f} s")
        if self.phase_info is not None:
            stage, detail, deadline = self.phase_info
            suffix = f" · 预计还需 {max(0, deadline - now):.0f} s" if deadline is not None else ""
            self.phase_line.setText(f"{stage} · {detail}{suffix}")

    def show_attempt_detail(self):
        cell = self.attempts.item(self.attempts.currentRow(), 0)
        if cell is None:
            self.set_action_status("请先选择一条试验记录")
            return
        data = cell.data(Qt.ItemDataRole.UserRole)
        from .operator_views import attempt_detail
        attempt_detail(self, data, self.output, self.open_path)

    def save_parameters(self):
        for key, field in self.fields.items():
            if key != "scenario":
                self.settings.setValue(key, field.text())
        self.settings.sync()

    def show_environment(self):
        if self.environment_toggle.isEnabled():
            self.environment_dialog.show()
            self.environment_dialog.raise_()

    def show_advanced(self):
        if self.advanced_toggle.isEnabled():
            self.advanced_dialog.show()
            self.advanced_dialog.raise_()

    def inline_fields(self, row, definitions, short_names):
        for (key, (name, default)), short_name in zip(definitions.items(), short_names):
            widget = QLineEdit(str(self.settings.value(key, default)))
            widget.setAccessibleName(name)
            widget.setToolTip(name)
            widget.setMinimumWidth(48)
            widget.setMaximumWidth(100)
            widget.editingFinished.connect(lambda key=key, widget=widget: self.settings.setValue(key, widget.text()))
            self.fields[key] = widget
            self.field_group(row, short_name, widget)

    @staticmethod
    def field_group(row, name, widget):
        group = QWidget()
        layout = QHBoxLayout(group)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        caption = label(name)
        caption.setBuddy(widget)
        layout.addWidget(caption)
        layout.addWidget(widget)
        row.addWidget(group)

    @staticmethod
    def same_usb(first, second):
        return (first is not None and second is not None
                and (first.serial, first.transport_id) == (second.serial, second.transport_id))

    def combo(self, key, options, *, editable=False):
        widget = QComboBox()
        widget.setEditable(editable)
        if editable:
            widget.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
            widget.setMinimumWidth(64)
            widget.setMaximumWidth(90)
        widget.addItems(options)
        widget.setCurrentText(str(self.settings.value(key, options[0])))
        widget.currentTextChanged.connect(lambda value: self.settings.setValue(key, value))
        return widget

    def add_fields(self, layout, definitions, two=False, compact=False):
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(3)
        if compact:
            grid.setAlignment(Qt.AlignmentFlag.AlignLeft)
        for index, (key, (name, default)) in enumerate(definitions.items()):
            widget = QLineEdit("" if key == "scenario" else str(self.settings.value(key, default)))
            widget.setAccessibleName(name)
            if key in ("scenario", "ephemeris_path"):
                widget.setReadOnly(True)
            if key == "scenario":
                widget.setPlaceholderText("点击连接检查后自动读取")
            else:
                widget.editingFinished.connect(lambda key=key, widget=widget: self.settings.setValue(key, widget.text()))
            self.fields[key] = widget
            row, column = divmod(index, 2 if two else 1)
            caption = label(name)
            if compact:
                widget.setMaximumWidth(230 if key in {"host", "time", "calibration", "plane", "query", "folder"} else 135)
                widget.setToolTip(name)
                caption.setToolTip(name)
            grid.addWidget(caption, row, column * 2)
            grid.addWidget(widget, row, column * 2 + 1)
        layout.addLayout(grid)

    def choose_ephemeris(self):
        current = self.fields["ephemeris_path"].text()
        path, _ = QFileDialog.getOpenFileName(self, "选择本地星历文件",
                                              str(Path(current).parent) if current else "",
                                              "星历文件 (*.rnx *.nav *.n *.??n *.gz);;所有文件 (*)")
        if path:
            self.fields["ephemeris_path"].setText(path)
            self.settings.setValue("ephemeris_path", path)

    def ephemeris_summary(self, *_):
        path = self.fields["ephemeris_path"].text().strip()
        self.settings.setValue("ephemeris_path", path)
        if not path:
            self.set_ephemeris_data(None)
            return
        self.ephemeris_status.setText("星历：正在读取")
        self.update_environment_header()
        if self.ephemeris_reader is not None:
            self.pending_ephemeris = True
            return
        reader = self.ephemeris_reader = EphemerisRead(path, self)
        reader.completed.connect(self.install_ephemeris_preview)
        reader.finished.connect(self.finish_ephemeris_preview)
        reader.start()

    def install_ephemeris_preview(self, path, data):
        if path == self.fields["ephemeris_path"].text().strip() and not self.window.closing:
            self.set_ephemeris_data(data)

    def finish_ephemeris_preview(self):
        reader, self.ephemeris_reader = self.ephemeris_reader, None
        reader.deleteLater()
        if self.window.closing:
            self.window.close()
        elif self.pending_ephemeris:
            self.pending_ephemeris = False
            self.ephemeris_summary()

    def set_ephemeris_data(self, data):
        old = self.ephemeris_data
        self.ephemeris_data = data
        detail = ephemeris_description(data)
        self.ephemeris_status.setToolTip(detail)
        validity = (data or {}).get("validity")
        start = (data or {}).get("valid_from_beijing")
        end = (data or {}).get("valid_until_beijing")
        state = {"COVERED": "有效", "EXPIRED": "过期", "NOT_YET_VALID": "尚未生效",
                 "INSUFFICIENT": "覆盖不足", "NOT_VERIFIED": "待核对"}.get(validity, "待核对")
        if start and end:
            start = datetime.fromisoformat(start).strftime("%m-%d %H:%M")
            end = datetime.fromisoformat(end).strftime("%m-%d %H:%M")
            self.ephemeris_status.setText(f"星历：{state} · {start} 至 {end}（北京时间）")
        elif not data:
            self.ephemeris_status.setText("星历：未选择")
        elif data.get("status") != "GPS_EPOCHS_READ":
            self.ephemeris_status.setText("星历：不可读")
        else:
            self.ephemeris_status.setText(f"星历：{state} · 有效期待核对")
        changed = ephemeris_identity(old) != ephemeris_identity(data)
        readable = bool(data and data.get("status") == "GPS_EPOCHS_READ")
        if hasattr(self, "confirmed") and (changed or not readable):
            self.confirmed.setChecked(False)
        if hasattr(self, "environment_status") and not self.window.mock_mode:
            if not readable:
                self.environment_status.setText("星历文件不可读，请检查路径或刷新")
            elif changed:
                self.environment_status.setText("星历已刷新，请重新环境检查并核对仪表场景时间")
        if hasattr(self, "established") and hasattr(self, "confirmed") and not self.window.mock_mode:
            if changed or not readable:
                self.established = False
                self.environment_checks = None
        self.update_environment_header()

    def update_environment_header(self):
        if not hasattr(self, "environment_toggle"):
            return
        detail = self.environment_status.text()
        if hasattr(self, "environment_tiles"):
            snapshot = self.phone_snapshot or {}
            values = {"仪表": self.gss_status.text(), "手机": self.phone_status.text(),
                      "LTE": "默认蜂窝网络 · 制式待确认" if snapshot.get("cellular_default_network") is True else "未核验或不可用",
                      "星历": self.ephemeris_status.text() or "未核验"}
            for name, value in values.items():
                self.environment_tiles[name].setText(value)
                self.environment_tiles[name].setToolTip(value)
        if hasattr(self.window, "instrument_indicator"):
            gss_verified = bool(self.gss_snapshot and self.fields["scenario"].text())
            self.window.instrument_indicator.setText("仪表：已读取" if gss_verified else "仪表：待核验")
            self.window.instrument_indicator.setToolTip(self.gss_status.text())
        summary = detail.split(" · ", 1)[0]
        summary = summary.replace("环境检查：", "").replace("环境检查 ", "")
        if summary.startswith("待检查"):
            summary = "待检查"
        if hasattr(self, "environment_summary"):
            checks = self.environment_checks
            self.environment_summary.setText("环境：" + summary + (" · 已确认" if self.confirmed.isChecked() else ""))
            self.environment_summary.setToolTip(detail)
            if checks:
                compact = "　".join(f"{name}：{state}" for name, state, _ in checks)
                failures = "；".join(f"{name}：{reason}" for name, state, reason in checks if state != "通过")
                self.ephemeris_summary_label.setText(compact + (" · " + failures if failures else " · " + self.ephemeris_status.text()))
                full = "\n".join(f"{name}：{state} — {reason}" for name, state, reason in checks)
                self.ephemeris_summary_label.setToolTip(full + "\n" + self.ephemeris_status.toolTip())
                self.environment_check_detail.setText(full)
            else:
                self.ephemeris_summary_label.setText(self.ephemeris_status.text())
                self.ephemeris_summary_label.setToolTip(self.ephemeris_status.toolTip())
                self.environment_check_detail.setText(detail)
        self.environment_status.setToolTip(detail)
        self.environment_toggle.setToolTip("\n".join([*(w.text() for w in (self.environment_status, self.gss_status, self.phone_status, self.phone_power, self.check_time, self.time_status)),
                                                     "场景：" + (self.fields["scenario"].text() or "未读取"),
                                                     self.ephemeris_status.toolTip()]))

    def invalidate_confirmation(self, *_):
        self.current_power = None
        self.confirmed.setChecked(False)
        self.show_test_power(None, "功率未确认")

    def invalidate(self, *_):
        self.established = False
        self.checked_device = None
        self.gss_snapshot = self.phone_snapshot = None
        self.phone_checked_device = None
        self.phone_check_error = False
        self.fields["scenario"].clear()
        self.invalidate_confirmation()
        self.gss_status.setText(f"桌面 v{__version__} · GSS7000 未验证")
        self.show_usb_pending()
        self.check_time.setText("连接检查时间 —")
        self.time_status.setText("场景时间：待对齐（STTIME 起始时间回读）")
        self.environment_checks = None
        self.environment_status.setText("环境检查：待检查（仪表、手机、星历）")
        self.update_environment_header()

    def show_usb_pending(self):
        device = self.window.serial.currentData()
        if self.window.mock_mode:
            self.phone_status.setText("手机：MOCK 模拟模式")
        elif device is None:
            self.phone_status.setText("手机：USB 未连接或未授权，请连接并允许 USB 调试")
        else:
            self.phone_status.setText(f"手机：USB 已连接 · {device.model or device.serial} · 采集服务待检查")

    def start_formal(self):
        self.begin(("fixed", "search")[self.mode.currentIndex()])

    def show_test_power(self, value, evidence, caption="当前功率"):
        self.power_label.setText(f"{caption} {quantity(value, 'dBm')}" if value is not None else f"{caption} — dBm")
        self.power_label.setToolTip(evidence)

    def set_action_status(self, message):
        self.status.setVisible(bool(message))
        self.status.setText(message)
        self.status.setToolTip(message)
        self.status.setProperty("role", "issue" if message.startswith(("未启动", "已暂停")) else "muted")
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def reject_start(self, message):
        detail = "未启动： " + str(message)
        self.set_action_status(detail)
        self.add_log("ERROR", detail)
        if not self.worker:
            self.window.show_state("PAUSED", detail)

    def begin(self, action):
        w = self.window
        if self.worker or w.worker or w.gss_page.worker or w.debug_page.worker:
            self.reject_start("已有操作正在运行，请等待结束或停止当前操作")
            return
        self.set_action_status("正在检查启动条件…")
        self.add_log("INFO", f"请求操作：{MODES.get(action, action)}")
        if action == "check":
            self.environment_dialog.hide()
            self.invalidate()
            self.environment_status.setText("正在检查仪表、手机及星历…")
            self.update_environment_header()
        v = {key: field.text().strip() for key, field in self.fields.items()}
        v.update(version=self.version.currentText(), count=self.count.currentText(),
                 last="" if self.current_power is None else str(self.current_power),
                 checked_ephemeris=self.ephemeris_data,
                 connection_check=self.gss_snapshot, phone_check=self.phone_snapshot,
                 auto_time_sync=self.auto_time_sync.isChecked(), quick_sweep=self.quick_sweep.isChecked(),
                 quick_single=self.quick_single.isChecked(), step=self.step.currentText())
        mock, plan, usb = w.mock_mode, None, None
        try:
            if not mock:
                device = w.serial.currentData()
                if action != "check":
                    if device is None and action != "rf_stop":
                        raise DeviceError("请先选择在线 USB 手机")
                    if not v["host"] or not 1 <= int(v["port"]) <= 65535:
                        raise ValueError("填写仪表地址和有效端口")
                if action in MODES:
                    if self.ephemeris_reader is not None:
                        raise DeviceError("正在读取星历，请等待读取完成")
                    data = self.ephemeris_data
                    if not data or data.get("status") != "GPS_EPOCHS_READ":
                        raise DeviceError("星历文件不可读：" + ephemeris_description(data))
                    if data.get("validity") != "COVERED":
                        self.add_log("INFO", "本地星历覆盖警告；需核对实际仪表场景时间：" + ephemeris_description(data))
                if action == "rf_stop" and not v["scenario"]:
                    raise ValueError("请先连接检查读取当前仪表场景；紧急情况在仪表本地停止 RF")
                if action not in ("check", "rf_stop"):
                    if not self.established or not v["scenario"]:
                        failures = "；".join(f"{name}：{reason}" for name, status, reason in (self.environment_checks or [])
                                             if status != "通过")
                        raise DeviceError("请点击主界面「环境检查」" + (" · " + failures if failures else "，核对仪表、手机和星历"))
                    if not self.same_usb(self.checked_device, device):
                        raise DeviceError("USB 设备已变化，请重新环境检查")
                    if not self.confirmed.isChecked():
                        raise DeviceError("请核对现场条件并勾选主界面「现场条件已确认」")
                if action in MODES:
                    missing = [MANUAL_ENV[k][0] for k in ("lat", "lon") if not v[k]]
                    if missing:
                        raise DeviceError("请在「高级参数」填写：" + "、".join(missing))
                if action not in ("check", "rf_stop", "time_sync"):
                    missing = [ADV[k][0] for k in ("measured", "reference", "low", "high", "calibration", "plane") if not v[k]]
                    if missing:
                        raise DeviceError("请在「高级参数」填写：" + "、".join(missing))
                    try:
                        calibration = GssCalibration(v["version"], float(v["measured"]), float(v["reference"]),
                                                     v["calibration"], v["plane"], float(v["low"]), float(v["high"]))
                        if action != "read":
                            calibration.to_reference_db(float(v["start" if action in ("fixed", "search") else "target"]))
                    except (ValueError, DeviceError) as exc:
                        raise DeviceError("高级参数：功率校准参数无效：" + str(exc)) from exc
            if action in MODES:
                plan = build_plan(action, v, mock)
                if plan.quick_sweep and not mock:
                    calibration.to_reference_db(plan.quick_minimum_dbm)
                    calibration.to_reference_db(plan.quick_maximum_dbm)
                if plan.mode == "search" and not mock:
                    calibration.to_reference_db(plan.minimum_dbm)
                    calibration.to_reference_db(plan.maximum_dbm)
            if action not in ("check", "rf_stop", "time_sync") and (
                    not 0 <= float(v["settle"]) <= 300 or not 0 <= float(v["tolerance"]) < 0.5):
                raise ValueError("功率稳定等待或核验容差无效")
            if not mock and action == "search" and v["query"] and float(v["tolerance"]) >= plan.search_precision_db / 2:
                raise ValueError("有功率回读时，核验容差必须小于搜索精度的一半")
            if not mock and action not in ("rf_stop", "time_sync"):
                if action == "check":
                    if device is not None:
                        try:
                            usb = w.adb_monitor.claim(device)
                        except Exception as exc:
                            v["phone_claim_error"] = str(exc)
                else:
                    usb = w.adb_monitor.claim(device)
        except Exception as exc:
            self.reject_start(str(exc) or type(exc).__name__)
            return
        for key in self.fields:
            if key != "scenario":
                self.settings.setValue(key, v[key])
        self.settings.sync()
        root = Path(v["folder"] or "results/v0.2").resolve()
        directory = dated_task_directory(root, action) if plan else root / str(uuid4())
        if plan:
            w.remember_report_root(root)
        self.worker = WorkflowWorker(action, v, mock, usb, w.adb, directory, plan)
        if plan:
            if action == "quick":
                self.quick_candidate = None
                self.quick_candidate_label.setText("快速候选通过档 —")
            self.report, self.output = None, directory
            self.current_power = None
            self.show_test_power(plan.power_dbm, "目标功率，待设置与核验", "目标功率")
            self.attempts.setRowCount(0)
            self.progress.setRange(0, plan.quick_count if action == "quick" else SAMPLES)
            self.reset_counts()
        self.worker.message.connect(self.add_log)
        self.worker.update.connect(self.on_update)
        self.worker.completed.connect(self.complete)
        self.worker.finished.connect(self.done)
        if action == "time_sync" or (plan and self.auto_time_sync.isChecked() and not mock):
            self.time_status.setText("场景时间：正在对齐…")
        self.set_action_status(f"{MODES.get(action, action)}：已启动，正在预检或操作仪表")
        self.environment_dialog.hide()
        self.advanced_dialog.hide()
        if plan:
            self.test_tabs.setCurrentIndex(0 if action == "quick" else 1)
            self.pre_run_expanded = self.parameters_expanded
            self.set_parameters_expanded(False)
            w.show_state("PRECHECK", MODES[action])
        if plan:
            self.started = monotonic()
            self.trial_started = None
            self.elapsed.setText("总用时 0 s")
            self.trial_elapsed.setText("本次用时 —")
            self.clock.start()
        w.set_busy(False)
        self.worker.start()

    def adjust(self, step):
        if self.current_power is None:
            self.set_action_status("请先设置功率或读取支持的仪表功率")
            return
        try:
            delta = quick_step_value(self.step.currentText())
        except ValueError as exc:
            self.reject_start(str(exc))
            return
        self.fields["target"].setText(f"{self.current_power + step * delta:g}")
        self.begin("set")

    def transfer(self):
        candidate = self.quick_candidate if self.quick_sweep.isChecked() else self.current_power
        if candidate is not None:
            value = f"{candidate:g}"
            self.fields["start"].setText(value)
            self.settings.setValue("start", value)

    def add_log(self, level, message):
        line = f"{datetime.now().isoformat(timespec='seconds')} {level} {message}"
        self.logs.append((level, line))
        if len(self.logs) > 4000:
            self.logs.pop(0)
        if not self.log_filter.currentIndex() or level == "ERROR":
            self.log_view.appendPlainText(line)
        if self.worker and self.worker.plan and self.worker.directory.exists():
            try:
                with (self.worker.directory / "commands.log").open("a", encoding="utf8") as stream:
                    stream.write(line + "\n")
            except OSError as exc:
                self.log_view.appendPlainText(str(exc))

    def render_logs(self, *_):
        self.log_view.setPlainText("\n".join(line for level, line in self.logs
                                            if not self.log_filter.currentIndex() or level == "ERROR"))

    def reset_counts(self):
        self.total = {"PASS": 0, "FAIL": 0, "INVALID": 0}
        self.progress.setFormat("%v/%m")
        self.paint_counts()

    def paint_counts(self):
        p, f, i = (self.total[key] for key in ("PASS", "FAIL", "INVALID"))
        rate = f"{p / (p + f):.1%}" if p + f else "—"
        self.counts.setText(f"有效 {p + f} · PASS {p} · FAIL {f} · INVALID {i} · 成功率 {rate}")
        quick = self.worker and self.worker.action == "quick"
        sweep = quick and self.worker.plan.quick_sweep
        self.progress.setValue(p + f + i if quick and not sweep else p + f)

    def on_update(self, kind, data):
        if kind == "GSS":
            self.gss_snapshot = dict(data)
            self.fields["scenario"].setText(normalize_scenario(data["scenario"]))
            allowed = (2, 4, 5, 7) if self.version.currentText() == "6.00.02" else (2, 4, 5)
            loaded = bool(data["identity"] and data["scenario"] and data["state"] in allowed)
            self.gss_status.setText(f"GSS7000：{'连接正常 · 场景已加载' if loaded else '场景未就绪'} · "
                                    f"{data['identity']} · {STATES.get(data['state'], '未知')} (状态 {data['state']})")
            self.check_time.setText(f"连接检查 UTC：{data.get('checked_utc') or 'MOCK'}")
            self.add_log("INFO", "当前仪表场景：" + self.fields["scenario"].text())
            self.add_log("INFO", self.gss_status.text() + " · 场景：" + self.fields["scenario"].text())
        elif kind == "TIME_SYNC":
            self.current_power = None
            self.show_test_power(None, "场景时间已对齐 · 功率待重新设置")
            self.time_status.setText("场景起始时间回读：" + data["readback_beijing"] +
                                     " · " + ("MOCK" if data["source"] == "MOCK" else "STTIME 已核验（北京时间）"))
        elif kind == "GSS_ERROR":
            self.gss_snapshot = None
            self.fields["scenario"].clear()
            self.gss_status.setText("GSS7000：检查失败 · " + str(data))
        elif kind == "EPHEMERIS":
            self.set_ephemeris_data(data)
        elif kind == "PHONE_CHECKING":
            self.phone_status.setText("手机：USB 已连接 · 正在检查采集服务…")
            self.phone_power.setText("屏幕与后台状态待检查")
        elif kind == "PHONE_ERROR":
            self.phone_check_error = True
            self.phone_checked_device = self.window.serial.currentData()
            self.phone_snapshot = None
            self.phone_status.setText("手机：采集服务检查失败 · " + str(data))
            self.phone_power.setText("TCP 未验证 · 后台状态未知")
        elif kind == "PHONE":
            self.phone_check_error = False
            self.phone_checked_device = self.window.serial.currentData()
            self.phone_snapshot = {key: data.get(key) for key in
                                   ("model", "android_version", "app_version", "ready", "active_attempt",
                                    "cellular_default_network", "wifi_connected")}
            network = "蜂窝默认网络 · LTE 制式待人工确认" if data.get("cellular_default_network") else "蜂窝数据未验证"
            wifi = {True: "已连接", False: "未连接"}.get(data.get("wifi_connected"), "未知")
            service = ("已有活动试验" if data.get("active_attempt") is not None else
                       "已就绪" if data.get("ready") is True else "未就绪")
            connection = "MOCK" if data.get("model") == "MOCK" else "USB 已连接"
            self.phone_status.setText(
                f"手机：{connection} · {data.get('model') or '手机'} · Android {data.get('android_version') or '未知'} · "
                f"APP {data.get('app_version') or '未知'} · 采集服务{service} · {network} · Wi-Fi {wifi}")
            if connection == "MOCK":
                self.phone_power.setText("MOCK · 无实机电源状态")
            elif data.get("screen_off_monitor") is True:
                self.on_update("PHONE_POWER", data)
            else:
                self.phone_power.setText("TCP 已响应 · 请升级至 Android APP v0.2.0 以启用灭屏自动化")
        elif kind == "PHONE_POWER":
            screen = {"ON": "开启", "OFF": "关闭", "AMBIENT": "息屏显示", "ON_SUSPEND": "挂起"}
            held = {True: "已持有", False: "未持有"}.get(data.get("wake_lock_held"), "未知")
            battery = data.get("battery_level")
            policies = [text for key, text in (("power_save_mode", "省电模式"), ("device_idle_mode", "Doze")) if data.get(key)]
            self.phone_power.setText(f"屏幕：{screen.get(data.get('display_state'), '未知')} · TCP 已响应 · "
                                     f"WakeLock {held} · 电量 {str(battery) + '%' if battery is not None else '未知'}"
                                     + (" · " + " / ".join(policies) if policies else ""))
        elif kind == "CELLULAR_WAIT":
            self.set_action_status(f"{data['stage']}：等待蜂窝网络恢复 {data['elapsed_s']:g}/{data['timeout_s']:g} s")
        elif kind == "CELLULAR_RECOVERED":
            self.set_action_status(f"{data['stage']}：蜂窝网络已恢复，继续本轮测试")
        elif kind == "CELLULAR_ASSISTANCE_WAIT":
            self.set_action_status(f"蜂窝网络已恢复，重新等待辅助数据 {data['seconds']:g} s")
        elif kind == "CELLULAR_TIMEOUT":
            self.set_action_status(f"{data['stage']}：蜂窝网络恢复超时，本轮无效")
        elif kind == "PHONE_LINK_ERROR":
            self.phone_power.setText("TCP 或任务收尾未确认 · " + str(data))
        elif kind == "PHASE":
            stage = {"POWER": "仪表与功率", "ALIGN": "场景时间", "CHECK": "设备检查", "LOCATION_OFF": "关闭定位",
                     "LOCATION_ON": "恢复定位", "DELETE_AID": "辅助数据清理", "NETWORK": "LTE 检查",
                     "ASSISTANCE": "等待辅助数据", "ACQUIRE": "定位采集", "RESULT": "结果判定", "SAVE": "保存结果",
                     "ROUND_DONE": "本轮已保存", "ERROR": "发生异常", "STOPPED": "任务停止", "FINISHED": "任务收尾"}
            wait = data.get("wait_s")
            self.phase_info = (stage.get(data["stage"], data["stage"]), data.get("detail", ""),
                               monotonic() + wait if wait is not None else None)
            self.refresh_clock()
        elif kind == "LEVEL":
            self.reset_counts()
        elif kind == "TRIAL":
            self.trial_started = data.get("started_monotonic", monotonic())
            self.refresh_clock()
            trial = f"{MODES[self.worker.action]} · {data['power_dbm']:g} dBm · 第 {data['number']} 轮"
            # The table already shows the trial number and the timer row shows power.
            # Retain the full context in logs without repeating it above the table.
            self.add_log("INFO", trial)
            if self.current_power is None:
                self.show_test_power(data["power_dbm"], "本轮目标功率，尚未核验", "目标功率")
            self.set_action_status("")
            self.window.show_state("RUNNING", MODES[self.worker.action])
        elif kind == "FORMAL_LEVEL":
            text = (f"本档 {data['power_dbm']:g} dBm · {data['verdict']} · "
                    f"实际有效 {data['valid']}/{SAMPLES} · PASS {data['passed']} · FAIL {data['failed']}"
                    + (f" · 提前结束，免测 {data['skipped_valid']} 次" if data["skipped_valid"] else " · 判定完成"))
            self.progress.setFormat(f"{data['verdict']} · 实测 {data['valid']}/{SAMPLES}")
            self.set_action_status(text)
            self.add_log("INFO", text)
        elif kind == "SEARCH_LEVEL":
            text = (f"正式搜索 · 通过档 {quantity(data['pass_dbm'], 'dBm')} · "
                    f"失败档 {quantity(data['fail_dbm'], 'dBm')}")
            if data["width_db"] is not None:
                text += f" · 区间 {data['width_db']:g} dB / 目标 {data['precision_db']:g} dB"
            if data["next_power_dbm"] is not None:
                text += (f" · {'复测失败档' if data.get('boundary_recheck') else '下一档'} "
                         f"{data['next_power_dbm']:g} dBm")
            if data.get("unstable_powers_dbm"):
                text += " · 存在复测波动"
            self.set_action_status(text)
            self.add_log("INFO", text)
        elif kind == "QUICK_LEVEL":
            self.quick_candidate = data["candidate_dbm"]
            width = data.get("width_db")
            next_power = data.get("next_power_dbm")
            self.quick_candidate_label.setText(
                f"通过档 {quantity(self.quick_candidate, 'dBm')} · 失败档 {quantity(data.get('failed_dbm'), 'dBm')}"
                + (f" · 区间 {width:g} dB" if width is not None else "")
                + (f" · 下一档 {next_power:g} dBm（步长 {data['next_step_db']:g} dB）" if next_power is not None else ""))
        elif kind == "POWER":
            self.current_power = data["power_dbm"]
            if (data.get("evidence") or {}).get("source") == "COMMAND_ACCEPTED_NO_READBACK":
                self.show_test_power(self.current_power, "本档指令已接受，未实测", "当前设定")
            else:
                self.show_test_power(self.current_power, "本档功率已核验")
        elif kind == "ATTEMPT":
            self.trial_started = None
            elapsed = data.get("elapsed_s")
            self.trial_elapsed.setText(f"本次用时 {elapsed:.1f} s（已结束）" if elapsed is not None else "本次用时 —")
            columns = ("number", "power_dbm", "ttff_s", "horizontal_error_m", "visible_satellites",
                       "used_in_fix", "status", "reason", "utc", "cn0", "elapsed_s")
            row = self.attempts.rowCount()
            self.attempts.insertRow(row)
            for index, key in enumerate(columns):
                raw = data.get(key)
                if key == "reason":
                    value = reason_text(raw)
                elif key == "utc":
                    value = beijing_time(raw)
                elif key == "cn0":
                    value = cn0_display(data.get("raw"))
                else:
                    value = quantity(raw, digits={"ttff_s": 3, "horizontal_error_m": 2, "elapsed_s": 1}.get(key))
                item = NumericItem(value, raw if type(raw) in (int, float) else None)
                item.setToolTip(cn0_display(data.get("raw"), detailed=True) if key == "cn0"
                                else value if key == "reason" else quantity(raw))
                if key not in {"reason", "utc", "cn0"}:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if key == "status":
                    color_item(self.attempts, item, value)
                if index == 0:
                    item.setData(Qt.ItemDataRole.UserRole, data)
                self.attempts.setItem(row, index, item)
                if key == "cn0" and not self.attempts.isColumnHidden(index):
                    width = self.attempts.fontMetrics().horizontalAdvance(value) + 24
                    if width > self.attempts.columnWidth(index):
                        self.attempts.setColumnWidth(index, width)
            self.attempts.setItem(row, 11, screenshot_cell(data))
            cn0 = average_cn0((data.get("raw") or {}).get("cn0_satellites"))
            self.attempts.setItem(row, 12, NumericItem(quantity(cn0, digits=1), cn0))
            self.result_controls.row_added(self.attempts.item(row, 0))
            self.total[data["status"]] += 1
            self.paint_counts()
            if self.worker.action == "quick":
                self.recent.setText(f"最近快速结果 {data['status']} · TTFF {quantity(data.get('ttff_s'), 's')}")

        self.update_environment_header()

    def complete(self, result):
        state = result["status"]
        if self.worker and self.worker.plan:
            self.phase_info = None
            self.phase_line.setText(f"{state_text(state)} · {result.get('failure_stage') + ' · ' if result.get('failure_stage') else ''}{reason_text(result.get('reason'))}")
        if state == "CHECKED":
            self.established = bool(result["ready"] or (result.get("gss_ready") and
                                    result.get("phone_ready") and result.get("ephemeris_readable")))
            self.checked_device = self.worker.usb.device if self.established and self.worker.usb else None
            checks = check_display(result, self.gss_snapshot, self.phone_snapshot, self.ephemeris_data,
                                   self.gss_status.text(), self.phone_status.text())
            self.environment_checks = checks
            count = sum(status == "通过" for _, status, _ in checks)
            state_text_value = "正常" if result["ready"] else "有警告" if self.established else "未通过"
            failed = "、".join(name for name, status, _ in checks if status != "通过")
            summary = f"环境检查 {state_text_value}（{count}项通过）"
            if failed:
                summary += f"：{failed}"
            details = "；".join(f"{name}：{status}（{reason}）" for name, status, reason in checks)
            self.environment_status.setText(summary + " · " + details)
            self.set_action_status(summary + (" · " + "；".join(reason for _, status, reason in checks if status != "通过") if failed else "")
                                   + (" · 请确认现场条件" if self.established and not self.confirmed.isChecked() else ""))
            self.add_log("INFO", self.environment_status.text())
            self.update_environment_header()
        elif state == "TIME_SYNCED":
            self.set_action_status("场景起始时间对齐完成，仪表运行中；不需要重新环境检查")
        elif state == "POWER":
            reading = result["reading"]
            if reading.get("source") == "COMMAND_ACCEPTED_NO_READBACK":
                self.current_power = reading["target_dbm"]
                self.show_test_power(self.current_power, "最近指令已接受，未实测", "当前设定")
            else:
                self.current_power = reading["actual_dbm"]
                self.show_test_power(self.current_power, f"最近功率已核验 · {reading['source']}")
            self.set_action_status("功率操作完成 · 查看仪表当前 RF 状态")
        elif state == "RF_STOPPED":
            self.current_power = None
            self.show_test_power(None, "RF 已停止")
            self.time_status.setText("场景时间：RF 已停止，下次启动重新对齐")
            self.set_action_status("GSS7000 场景已停止并复位")
        else:
            if self.worker.action == "time_sync" or (self.worker.plan and self.worker.values.get("auto_time_sync") and not self.worker.mock and not result.get("scenario_time_alignment")):
                self.time_status.setText("场景时间：未完成核验 · " + str(result.get("reason") or state))
            self.report = result.get("report")
            threshold = result.get("confirmed_threshold_dbm")
            boundary = f" · 确认临界点 {threshold:g} dBm" if threshold is not None else ""
            if result.get("reason") == "UNSTABLE_BOUNDARY":
                boundary += f" · 候选通过档 {quantity(result.get('search_pass_dbm'), 'dBm')} · 复测结果不稳定，未确认"
            verdict = (" · " + result["verdict"]) if result.get("verdict") else ""
            cleanup = (" · " + " / ".join(result["shutdown_issues"])) if result.get("shutdown_issues") else ""
            qualification = (" · HAL 冷启动清理待实机验证"
                             if result.get("environment", {}).get("cold_reset_verification") == "NOT_VERIFIED" else "")
            outcome = ""
            if self.worker.plan and self.worker.action == "quick":
                if state == "FINISHED" and not self.worker.plan.quick_sweep:
                    outcome = " · PASS" if self.total["PASS"] == self.worker.plan.quick_count else " · FAIL" if self.total["FAIL"] else " · INVALID"
                elif state == "PAUSED":
                    outcome = " · 快速测试已中止"
            if (self.worker.plan and self.worker.plan.mode == "search"
                    and result.get("reason") == "POWER_BOUND_REACHED"):
                bounds = self.worker.plan
                boundary += (f" · 允许范围 {bounds.minimum_dbm:g}～{bounds.maximum_dbm:g} dBm"
                             " · 临界点未确认")
            self.set_action_status(f"{state_text(state)}{verdict}{outcome} · {reason_text(result.get('reason'))}{boundary}{cleanup}{qualification}")
            self.add_log("ERROR" if state == "PAUSED" else "INFO", self.status.text())
            if result.get("shutdown_issues"):
                self.established = False
                self.confirmed.setChecked(False)
                self.environment_status.setText("安全停止未确认，请核对设备并重新环境检查")
                self.update_environment_header()
            if self.worker.plan:
                self.window.show_state(state, f"{MODES[self.worker.action]}{verdict}{boundary}" +
                                       (" · " + reason_text(result.get("reason")) if result.get("reason") else ""))
            if self.worker.action == "quick" and self.worker.plan and self.worker.plan.quick_sweep:
                self.quick_candidate = result.get("quick_candidate_dbm")
                failed = result.get("quick_failed_dbm")
                width = result.get("quick_bracket_width_db")
                found = state == "FINISHED" and result.get("quick_boundary_found") is True
                self.quick_candidate_label.setText(
                    ("快速临界区间已找到" if found else "快速临界区间未确认")
                    + f" · 通过档 {quantity(self.quick_candidate, 'dBm')} · 失败档 {quantity(failed, 'dBm')}"
                    + (f" · 区间 {width:g} dB" if width is not None else "") + "（非正式验收）")
                if not found and result.get("reason") in ("MIN_POWER_REACHED", "QUICK_NO_PASS"):
                    bounds = self.worker.plan
                    text = (f"已到达{'下限' if result['reason'] == 'MIN_POWER_REACHED' else '上限'}"
                            f"（允许范围 {bounds.quick_minimum_dbm:g}～{bounds.quick_maximum_dbm:g} dBm），"
                            "未形成通过/失败两侧边界；未确认灵敏度临界点。")
                    self.quick_candidate_label.setText(self.quick_candidate_label.text() + " · " + text)
                    self.add_log("INFO", text)
                if found and self.quick_candidate is not None:
                    self.transfer()
            elif (self.worker.action == "quick" and state == "FINISHED" and self.worker.plan
                  and self.total["PASS"] == self.worker.plan.quick_count):
                self.transfer()
            if self.worker.plan:
                if threshold is not None:
                    self.show_test_power(threshold, "正式测试已确认灵敏度临界点", "确认临界点")
                else:
                    self.show_test_power(self.current_power, "任务已结束 · 最近测试档位，不代表确认临界点", "最近档位")

    def stop_quick(self):
        if self.worker and self.worker.action == "quick":
            self.stop()

    def stop(self):
        if self.worker:
            self.worker.cancel.set()
            self.quick_stop.setEnabled(False)
            self.stop_button.setEnabled(False)
            self.run_stop.setEnabled(False)
            self.window.stop.setEnabled(False)
            self.set_action_status("正在安全停止")
            if self.worker.plan:
                self.window.show_state("STOPPING")

    def done(self):
        worker, self.worker = self.worker, None
        worker.deleteLater()
        if worker.plan:
            self.set_parameters_expanded(self.pre_run_expanded)
            self.refresh_clock()
            if self.trial_started is not None:
                self.trial_elapsed.setText("本次用时 —（未完成）")
            self.trial_started = self.started = None
        self.clock.stop()
        try:
            self.window.update_usb(self.window.adb_monitor.release())
            if worker.plan:
                self.window.reload_history(select_latest=True)
        except Exception as exc:
            self.add_log("ERROR", "任务已结束，刷新界面失败：" + str(exc))
        finally:
            self.window.set_busy(False)
        if self.window.closing:
            self.window.close()

    def open_cn0_history(self):
        from .cn0_history_gui import Cn0HistoryDialog
        initial = Path(self.output) / "task.json" if self.output else None
        dialog = Cn0HistoryDialog(self, initial)
        dialog.exec()

    @staticmethod
    def open_path(path):
        if path is not None and Path(path).exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).resolve())))

    def refresh(self, busy):
        ready = not busy and self.worker is None
        if ready:
            current = self.window.serial.currentData()
            if ((self.checked_device is not None and not self.same_usb(current, self.checked_device))
                    or (self.phone_checked_device is not None and not self.same_usb(current, self.phone_checked_device))):
                self.invalidate()
            if self.phone_snapshot is None and not self.phone_check_error:
                self.show_usb_pending()
        for widget in (*self.fields.values(), self.mode, self.version, self.step, self.count, self.quick_sweep, self.quick_single, self.confirmed,
                       self.ephemeris_browse, self.ephemeris_refresh,
                       self.check_button, self.rf_stop, self.auto_time_sync, self.time_sync_button, self.formal,
                       self.environment_toggle, self.advanced_toggle, self.test_tabs, *self.quick_actions):
            widget.setEnabled(ready)
        self.run_stop.setVisible(self.worker is not None)
        self.run_stop.setEnabled(bool(self.worker and not self.worker.cancel.is_set()))
        self.stop_button.setEnabled(bool(self.worker and not self.worker.cancel.is_set()))
        self.quick_stop.setEnabled(bool(self.worker and self.worker.action == "quick" and not self.worker.cancel.is_set()))
        self.open_report.setEnabled(self.report is not None)
        self.open_folder.setEnabled(self.output is not None)
