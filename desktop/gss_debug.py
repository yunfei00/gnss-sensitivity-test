"""Independent GSS7000 remote command workbench."""
from datetime import datetime
from pathlib import Path
from PySide6.QtCore import QThread, Signal, QSettings
from PySide6.QtWidgets import (QApplication, QWidget, QVBoxLayout, QHBoxLayout,
    QLineEdit, QComboBox, QPushButton, QLabel, QPlainTextEdit, QMessageBox, QDoubleSpinBox, QToolButton, QFrame)
from .gss_versions import DIALECTS
from .gss_remote import exchange, render_command, describe_response, XML_END, run_operation
from .gss_remote import STATES
from .widgets import card, label, scroll

OPERATIONS = (("identify", "型号 / 版本"), ("state", "查询状态"),
              ("current", "当前场景"), ("scenario", "加载场景"), ("trigger", "软件触发模式"), ("start", "启动场景"), ("stop", "停止场景"),
              ("power", "设置 GPS 功率（参考 dB）"), ("read_power", "读取功率"), ("time", "查询场景时间"))
DEFAULTS = {"identify": "*IDN?", "state": "NULL", "current": "SC_NAME",
            "scenario": "SC,{value}", "trigger": "TR,0", "start": "RU", "stop": "-,EN,1"}
ENDS = {"LF": b"\n", "CRLF": b"\r\n", "CR": b"\r", "无": b""}


class Probe(QThread):
    result = Signal(str)
    success = Signal(int, str)
    def __init__(self, args):
        super().__init__()
        self.args = args
    def run(self):
        try:
            if len(self.args) == 6:
                state, data = run_operation(*self.args[:5], self.result.emit)
                self.success.emit(state, data)
                self.result.emit("PASS: " + str(state) + " " + data)
                return
            raw = exchange(*self.args)
            self.result.emit("响应: " + raw)
            if self.args[4] == XML_END:
                self.result.emit(describe_response(raw))
        except Exception as exc:
            self.result.emit("FAIL / 未验证（执行状态可能未知）: " + str(exc))


class GssDebugPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.worker = None
        self.rf_active = False
        self.stop_pending = False
        self.settings = QSettings(QSettings.Format.IniFormat, QSettings.Scope.UserScope, "GNSS-Sensitivity", "GSS7000")
        legacy = QSettings("GNSS-Sensitivity", "GSS7000")
        for key in legacy.allKeys():
            if not self.settings.contains(key):
                self.settings.setValue(key, legacy.value(key))
        self.settings.sync()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        content = QWidget()
        content.setMinimumHeight(480)
        outer.addWidget(scroll(content))
        layout = QVBoxLayout(content)
        layout.addWidget(label("GSS7000 仪表控制", "heading"))
        layout.setSpacing(5)
        layout.setContentsMargins(8, 8, 8, 8)
        self.host = QLineEdit(str(self.settings.value("host", "")))
        self.port = QLineEdit(str(self.settings.value("port", "15650") or "15650"))
        self.tx, self.rx = QComboBox(), QComboBox()
        for box in (self.tx, self.rx):
            box.addItems(list(ENDS))
        self.rx.insertItem(0, "XML")
        self.rx.setCurrentIndex(0)
        self.tx.setCurrentText(str(self.settings.value("tx", "LF")))
        self.rx.setCurrentText(str(self.settings.value("rx", "XML")))
        self.version = QComboBox()
        self.version.addItems(list(DIALECTS))
        self.version.setCurrentText(str(self.settings.value("version", "6.00.02")))
        self.port.setMaximumWidth(85)
        self.version.setToolTip("SimREPLAYplus 软件版本，手动确认")
        def line(*items):
            row = QHBoxLayout()
            row.setSpacing(6)
            for item in items:
                if isinstance(item, str):
                    row.addWidget(QLabel(item))
                elif isinstance(item, tuple):
                    row.addWidget(*item)
                else:
                    row.addWidget(item)
            return row
        connection, connection_body = card("连接与仪表状态")
        connection_body.addLayout(line("IP / 主机", (self.host, 1), "端口", self.port, "版本", self.version))
        self.connection_state = label("未检查 · 按命令建立临时 TCP", "muted", True)
        self.identity = label("仪表身份、场景与起始时间待查询", "muted", True)
        connection_body.addWidget(self.connection_state)
        connection_body.addWidget(self.identity)
        layout.addWidget(connection)
        settings_row = line("发送结束符", self.tx, "响应结束符", self.rx)
        self.rx.setToolTip("无 = 不读回")
        settings_row.addStretch()
        self.advanced = QFrame()
        advanced_layout = QVBoxLayout(self.advanced)
        advanced_layout.setContentsMargins(0, 0, 0, 0)
        advanced_layout.setSpacing(4)
        advanced_layout.addLayout(settings_row)
        self.operation = QComboBox()
        for key, title in OPERATIONS:
            self.operation.addItem(title, key)
        self.template = QLineEdit()
        self.value = QLineEdit()
        self.operation.currentIndexChanged.connect(self.load_template)
        advanced_layout.addLayout(line("操作", self.operation, "参数", (self.value, 1)))
        self.value.setToolTip("场景完整路径 / GPS 参考 dB，非 dBm")
        row = QHBoxLayout()
        self.save = QPushButton("保存本地指令")
        self.save.clicked.connect(self.save_template)
        self.send = QPushButton("执行选定操作")
        self.send.clicked.connect(self.execute)
        row.addWidget(QLabel("模板"))
        row.addWidget(self.template, 1)
        row.addWidget(self.save)
        row.addWidget(self.send)
        advanced_layout.addLayout(row)
        self.raw = QLineEdit()
        self.raw.setPlaceholderText("输入单条已核对的原始指令")
        row = QHBoxLayout()
        row.addWidget(self.raw)
        self.raw_send = QPushButton("发送原始指令")
        self.raw_send.clicked.connect(lambda: self.submit(self.raw.text()))
        row.addWidget(self.raw_send)
        advanced_layout.addLayout(row)
        self.quick_buttons = {}
        def button(title, key):
            widget = QPushButton(title)
            widget.clicked.connect(lambda checked=False, k=key: self.quick(k))
            self.quick_buttons[key] = widget
            return widget
        connection_body.addLayout(line(button("检查状态", "state"), button("仪表信息", "identify"),
                              button("当前场景", "current"), button("场景时间", "time")))
        self.scenario_path = QLineEdit(str(self.settings.value("scenario_path", "")))
        self.scenario_path.setPlaceholderText("仪表上的场景完整路径")
        scenario, scenario_body = card("场景控制")
        scenario_body.addLayout(line((self.scenario_path, 1), button("加载", "scenario"),
                                    button("启动", "start"), button("停止并复位", "stop")))
        align = QPushButton("对齐工作台场景时间")
        align.clicked.connect(lambda: self.window.stage45_page.begin("time_sync"))
        scenario_body.addWidget(align)
        layout.addWidget(scenario)
        self.power = QDoubleSpinBox()
        self.power.setRange(-200, 100)
        self.power.setSuffix(" dB")
        self.power.setToolTip("GPS 全部卫星参考功率，非 dBm")
        self.svid = QLineEdit("23")
        self.svid.setMaximumWidth(55)
        self.svid.setToolTip("仅用于指定卫星功率读回，不影响全部 GPS 功率设置")
        power, power_body = card("功率控制 · 仪表参考 dB")
        power_body.addLayout(line(self.power, button("设置全部 GPS", "power"),
                                  "读回 SVID", self.svid, button("读取功率", "read_power")))
        self.power_status = QLabel("已确认设置值：未知（非仪表读回）")
        power_body.addWidget(self.power_status)
        self.power_context = label("目标 dBm 和校准推算在测试工作台显示；本页参考值使用 dB。", "muted", True)
        power_body.addWidget(self.power_context)
        layout.addWidget(power)
        self.advanced_toggle = QToolButton()
        self.advanced_toggle.setText("展开高级指令调试")
        self.advanced_toggle.setCheckable(True)
        self.advanced_toggle.toggled.connect(self.advanced.setVisible)
        self.advanced_toggle.toggled.connect(lambda expanded: self.advanced_toggle.setText(
            "收起高级指令调试" if expanded else "展开高级指令调试"))
        layout.addWidget(self.advanced_toggle)
        layout.addWidget(self.advanced)
        self.advanced.hide()
        self.output = QPlainTextEdit()
        self.output.setProperty("role", "terminal")
        self.output.setReadOnly(True)
        self.output.setMaximumBlockCount(2000)
        log_actions = QHBoxLayout()
        self.log_filter = QComboBox()
        self.log_filter.addItems(["全部通信", "仅 TX", "仅 RX", "仅异常"])
        self.log_filter.currentIndexChanged.connect(self.render_output)
        log_actions.addWidget(self.log_filter)
        copy = QPushButton("复制通信日志")
        copy.clicked.connect(lambda: QApplication.clipboard().setText(self.output.toPlainText()))
        log_actions.addWidget(copy)
        log_actions.addStretch(1)
        layout.addLayout(log_actions)
        self.lines = []
        layout.addWidget(self.output, 1)
        self.version.currentTextChanged.connect(self.version_changed)
        self.host.textChanged.connect(self.invalidate_power)
        self.port.textChanged.connect(self.invalidate_power)
        self.tx.currentTextChanged.connect(self.invalidate_power)
        self.version_changed()
        for widget in (self.host, self.port, self.scenario_path):
            widget.textChanged.connect(self.save_connection_settings)
        for widget in (self.tx, self.rx, self.version):
            widget.currentTextChanged.connect(self.save_connection_settings)
        self.save_connection_settings()

    def save_connection_settings(self, *_):
        for key, value in (("host", self.host.text()), ("port", self.port.text()),
                           ("scenario_path", self.scenario_path.text()),
                           ("tx", self.tx.currentText()), ("rx", self.rx.currentText()),
                           ("version", self.version.currentText())):
            self.settings.setValue(key, value)
        self.settings.sync()
        if self.settings.status() != QSettings.Status.NoError:
            self.append("配置保存失败: " + self.settings.fileName())

    def invalidate_power(self, *_):
        self.power_status.setText("已确认设置值：未知（非仪表读回）")

    def version_changed(self, *_):
        self.settings.setValue("version", self.version.currentText())
        self.invalidate_power()
        self.quick_buttons["read_power"].setEnabled(DIALECTS[self.version.currentText()].read_power)
        self.quick_buttons["read_power"].setToolTip("返回版本支持的卫星读回" if DIALECTS[self.version.currentText()].read_power
                                                    else "当前版本无已验证的远程功率查询")
        self.svid.setEnabled(DIALECTS[self.version.currentText()].read_power)
        self.load_template()

    def quick(self, key, confirmed=False):
        if self.worker is not None or self.window.worker is not None or self.window.stage45_page.worker is not None or self.window.debug_page.worker is not None:
            return
        try:
            host, port = self.host.text().strip(), int(self.port.text())
            if not host or not 1 <= port <= 65535:
                raise ValueError("无效地址或端口")
            dialect = DIALECTS[self.version.currentText()]
            commands = [DEFAULTS[key]] if key not in ("read_power", "time", "power") else []
            expected = None
            if key == "scenario":
                path = self.scenario_path.text().strip()
                if not path or any(c in path for c in '\\r\\n"'):
                    raise ValueError("请输入有效的仪表场景路径")
                commands = ['SC,"' + path + '"']
                expected = 2
            elif key == "start":
                commands, expected = ["TR,0", "RU"], 5
            elif key == "stop":
                expected = 2
            elif key == "power":
                commands = [render_command(dialect.power_template, self.power.value())]
            elif key == "read_power":
                svid = int(self.svid.text())
                commands = [dialect.power_query(svid)]
            elif key == "time":
                commands = [dialect.time_command]
            if not confirmed and key in ("scenario", "start", "stop", "power") and QMessageBox.question(self, "确认操作", "确认屏蔽环境、场景及功率单位后执行？") != QMessageBox.StandardButton.Yes:
                return
            self.invalidate_power()
            self.append("版本: " + dialect.version)
            self.worker = Probe((host, port, ENDS[self.tx.currentText()], commands, expected, True))
            self.connection_state.setText("正在通信…")
            self.worker.success.connect(lambda state, data: self.show_response(key, state, data))
            if key == "power":
                value = self.power.value()
                self.worker.success.connect(lambda state, data: self.power_status.setText(f"已确认设置值：{value:g} dB（非仪表读回）"))
            self.worker.result.connect(self.append)
            self.worker.finished.connect(self.done)
            self.window.set_busy(False)
            self.worker.start()
        except Exception as exc:
            self.append("FAIL: " + str(exc))

    def load_template(self):
        key = self.operation.currentData()
        dialect = DIALECTS[self.version.currentText()]
        default = dialect.time_command if key == "time" else DEFAULTS.get(key, "")
        if key == "power":
            default = dialect.power_template
            setting = "commands/" + dialect.version + "/power"
            if dialect.version == "6.00.02" and self.settings.value(setting) == "-,POW_LEV,v1,{value},GPS,23,0,0,1,1,1,1":
                self.settings.setValue(setting, default)
                self.settings.sync()
        if key == "read_power":
            default = dialect.power_query(23) if dialect.read_power else ""
        self.template.setText(str(self.settings.value("commands/" + dialect.version + "/" + key, "") or default))

    def save_template(self):
        self.settings.setValue("commands/" + self.version.currentText() + "/" + self.operation.currentData(), self.template.text())
        self.settings.setValue("host", self.host.text())
        self.settings.setValue("port", self.port.text())
        self.settings.setValue("tx", self.tx.currentText())
        self.settings.setValue("rx", self.rx.currentText())
        self.settings.sync()

    def execute(self):
        try:
            key = self.operation.currentData()
            if key == "read_power" and not DIALECTS[self.version.currentText()].read_power:
                raise ValueError("该版本不支持远程功率读回")
            value = self.value.text().strip() if key in ("scenario", "power") else None
            if value == "":
                raise ValueError("参数不能为空")
            if key == "power":
                import math
                if not math.isfinite(float(value)):
                    raise ValueError("功率必须是有限数值")
            self.submit(render_command(self.template.text(), value))
        except Exception as exc:
            self.append(str(exc))

    def append(self, message):
        line = datetime.now().isoformat(timespec="seconds") + " " + message
        kind = ("tx" if message.startswith(("TX", "发送")) else "rx" if message.startswith(("RX", "响应", "PASS"))
                else "error" if message.startswith("FAIL") else "note")
        self.lines.append((kind, line))
        if len(self.lines) > 2000:
            del self.lines[:-2000]
        if self.log_filter.currentIndex() in (0, ("note", "tx", "rx", "error").index(kind)):
            self.output.appendPlainText(line)
        if message.startswith("FAIL"):
            self.connection_state.setText("通信或操作异常 · " + message)
        elif message.startswith("响应:"):
            self.connection_state.setText("本次收到原始响应 · TCP 已释放")
        try:
            path = Path("results/gss-debug/commands.log")
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as stream:
                stream.write(line + "\n")
        except OSError as exc:
            self.output.appendPlainText("日志保存失败: " + str(exc))

    def render_output(self, index):
        kind = (None, "tx", "rx", "error")[index]
        self.output.setPlainText("\n".join(line for category, line in self.lines if kind is None or category == kind))

    def refresh(self, busy):
        self.setEnabled(not busy and self.worker is None)

    def submit(self, command):
        if self.worker is not None or self.window.worker is not None or self.window.stage45_page.worker is not None or self.window.debug_page.worker is not None:
            return
        try:
            port = int(self.port.text())
            if not 1 <= port <= 65535 or not self.host.text().strip():
                raise ValueError("请填写有效仪器地址及端口")
            if not command.strip() or "\n" in command or "\r" in command:
                raise ValueError("请输入单条指令")
            command.encode("ascii")
        except ValueError as exc:
            self.append(str(exc))
            return
        if QMessageBox.question(self, "确认仪器操作",
                "请确认 RF 屏蔽、指令含义及参数单位。\n发送: " + command) != QMessageBox.StandardButton.Yes:
            return
        self.invalidate_power()
        self.append("发送: " + command)
        self.worker = Probe((self.host.text().strip(), port, command,
                             ENDS[self.tx.currentText()], XML_END if self.rx.currentText() == "XML" else ENDS[self.rx.currentText()]))
        self.worker.result.connect(self.append)
        self.connection_state.setText("正在通信…")
        self.worker.finished.connect(self.done)
        self.window.set_busy(False)
        self.worker.start()

    def done(self):
        worker, self.worker = self.worker, None
        worker.deleteLater()
        if self.stop_pending:
            self.stop_pending = False
            self.quick("stop", confirmed=True)
            if self.worker is not None:
                return
        self.window.set_busy(self.window.worker is not None)
        if getattr(self.window, "closing", False):
            self.window.close()

    def show_response(self, key, state, data):
        if key in {"state", "current", "scenario", "start", "stop"}:
            self.rf_active = state in (4, 5, 7) if key != "stop" else state != 2
        self.connection_state.setText(f"最近通信 {datetime.now():%H:%M:%S} · 状态 {state} {STATES.get(state, '未知')} · 临时 TCP 已释放")
        if key in {"identify", "current", "time", "read_power"}:
            target = {"identify": "仪表身份", "current": "场景", "time": "场景起始时间", "read_power": "功率原始读回"}[key]
            self.identity.setText(f"{target} · {data or '无返回值'}")
            self.identity.setToolTip(self.identity.text())

    def safe_stop(self):
        if QMessageBox.question(self, "GSS7000 安全停止", "停止当前仪表场景并核对是否返回就绪状态？") != QMessageBox.StandardButton.Yes:
            return
        if self.worker is not None:
            self.stop_pending = True
            self.connection_state.setText("安全停止已排队 · 当前指令结束后执行")
        else:
            self.quick("stop", confirmed=True)
