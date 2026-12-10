"""Independent real-phone USB diagnostics; never creates sensitivity results."""
import json
import re
from threading import Event
from time import monotonic
from uuid import uuid4

from PySide6.QtCore import QThread, Signal, QSettings, Qt
from PySide6.QtWidgets import QApplication, QComboBox, QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QPlainTextEdit, QLabel, QGridLayout, QSplitter, QLineEdit

from .adb import run_adb
from .core import LinkError
from .protocol import EVENTS, envelope, validate
from .transports import AdbTransport
from .widgets import card, label, scroll, table
from .operator_views import MetricPlot, fill_satellites
from .satellite_cn0 import average_cn0


def exchange(transport, run, kind, seq, attempt=None, payload=None):
    request = envelope(kind, run, attempt, payload, seq)
    transport.send_command(request)
    response = validate(transport.receive_event())
    data = response["payload"]
    if (response["run_id"] != run or response["attempt_id"] != attempt
            or response["seq"] != 0 or data.get("response_to") != request["message_id"]):
        raise LinkError("响应与请求不匹配")
    if response["type"] != "DEVICE_STATUS":
        raise LinkError(str(data.get("reason", "响应类型错误")))
    return data


def validate_debug_events(events, run, attempt, cursor):
    """Allow run-level power/status events, but never foreign trial telemetry."""
    if not isinstance(events, list):
        raise LinkError("事件列表无效")
    previous = cursor
    for event in events:
        validate(event)
        kind, event_attempt, seq = event["type"], event["attempt_id"], event["seq"]
        run_scope = event_attempt is None and kind in {"DEVICE_STATUS", "HEARTBEAT", "ERROR"}
        if (event["run_id"] != run or kind not in EVENTS
                or not (event_attempt == attempt or run_scope) or seq <= previous):
            raise LinkError(f"事件身份或序列错误：type={kind}, seq={seq}, "
                            f"cursor={previous}, run_id={event['run_id']}, attempt_id={event_attempt}")
        previous = seq
    return previous


def probe_root(adb, serial):
    identity = run_adb(adb, "shell", "id", serial=serial)
    if re.search(r"\buid=0\b", identity):
        return "ADB Shell 已获得 Root", identity
    try:
        elevated = run_adb(adb, "shell", "su", "-c", "id", serial=serial)
    except LinkError as exc:
        return "未确认 Root（基础定位仍可用）", f"{identity}\n{exc}"
    return ("su 已获得 Root" if re.search(r"\buid=0\b", elevated)
            else "未确认 Root"), f"{identity}\n{elevated}"


class DebugWorker(QThread):
    log = Signal(str)
    status = Signal(dict)
    telemetry = Signal(dict)
    phase = Signal(str)

    def __init__(self, usb, adb, action, root, reference=None):
        super().__init__()
        self.usb, self.adb, self.action, self.root = usb, adb, action, root
        self.stop = Event()
        self.reference = reference

    def run(self):
        transport = AdbTransport(self.usb, self.adb)
        run, attempt = str(uuid4()), str(uuid4())
        seq = 0
        owned = False
        cleanup_needed = False
        outcome = None
        instance = None
        cursor = 0
        final_result_seen = False

        def command(kind, attempt=None, payload=None):
            nonlocal seq
            seq += 1
            self.usb.check()
            self.log.emit("TX " + kind)
            response = exchange(transport, run, kind, seq, attempt, payload)
            self.log.emit("RX " + kind)
            return response

        def fetch(out, *, limit=30, cleanup=False):
            nonlocal cursor, final_result_seen
            finished = None
            for _ in range(limit):
                events = command("FETCH_EVENTS", payload={"last_ack_seq": cursor}).get("events")
                next_cursor = validate_debug_events(events, run, attempt, cursor)
                if not events:
                    return finished
                for event in events:
                    # Persist original event unchanged, including run-level power evidence.
                    line = json.dumps(event, ensure_ascii=False)
                    out.write(line + "\n")
                    self.log.emit(line)
                    if event["attempt_id"] == attempt:
                        display = {**event, "payload": event["payload"].copy()}
                        if self.reference is None:
                            display["payload"].pop("horizontal_error_m", None)
                        self.telemetry.emit(display)
                        if event["type"] == "ATTEMPT_RESULT":
                            if final_result_seen:
                                raise LinkError("收到重复最终结果")
                            final_result_seen = True
                            finished = event["payload"]
                out.flush()
                cursor = next_cursor
                command("ACK", payload={"seq": cursor})
                if not cleanup and (finished is not None or self.stop.is_set()):
                    return finished
            raise LinkError("事件补传批次超限")

        try:
            self.usb.check()
            if self.action == "launch":
                self.log.emit(run_adb(self.adb, "shell", "am", "start", "-n",
                    "org.gnss.sensitivity/.MainActivity", serial=self.usb.device.serial))
                self.phase.emit("已发送打开 APP 请求")
                return
            if self.action == "root":
                result, evidence = probe_root(self.adb, self.usb.device.serial)
                self.status.emit({"shell_root": result})
                self.log.emit(evidence)
                self.phase.emit("ADB Root 检查结束")
                return
            self.phase.emit("正在连接采集服务")
            transport.connect()
            status = command("HELLO")
            self.status.emit(status)
            instance = status.get("instance_id")
            self.phase.emit("通信正常")
            self.log.emit("HELLO: " + json.dumps(status, ensure_ascii=False))
            if self.action == "status":
                ping = command("PING")
                self.status.emit(ping)
                self.log.emit("PING: " + json.dumps(ping, ensure_ascii=False))
                if not instance or ping.get("instance_id") != instance:
                    raise LinkError("HELLO/PING 服务实例不一致")
                self.phase.emit("通信检查通过 · 定位" + ("就绪" if ping.get("ready") is True else "未就绪"))
                self.log.emit("HELLO/PING 已验证，连接状态为本次检查快照；检查结束后释放临时连接。")
                return
            if (not instance or status.get("ready") is not True or status.get("active_attempt") is not None
                    or status.get("active_run") is not None or status.get("prepared_attempt") is not None
                    or status.get("manual_active") is True):
                raise LinkError("手机未就绪或已有任务：" + json.dumps({
                    key: status.get(key) for key in ("ready", "location_fault", "active_run",
                        "active_attempt", "prepared_attempt", "manual_active", "last_error", "instance_id")
                }, ensure_ascii=False))
            if self.stop.is_set():
                return
            self.root.mkdir(parents=True, exist_ok=True)
            path = self.root / ("usb-debug-" + run + ".jsonl")
            with path.open("x", encoding="utf-8") as out:
                cleanup_needed = True
                config = command("CONFIGURE_RUN", payload={"screen_off_monitor": True} if status.get("screen_off_monitor") is True else {})
                owned = True
                if config.get("instance_id") != instance or config.get("active_run") != run:
                    raise LinkError("调试任务配置后会话不一致")
                self.status.emit(config)
                command("PREPARE_ATTEMPT", attempt, {"startup_mode": "HOT",
                    "preparation_evidence": "USB diagnostic only; startup state not verified"})
                if self.stop.is_set():
                    return
                command("START_ATTEMPT", attempt, {"reference": self.reference,
                    "observation_s": 60, "satellite_tolerance_ms": 1500})
                self.phase.emit("正在定位采集")
                deadline = monotonic() + 70
                while not self.stop.is_set() and monotonic() < deadline:
                    finished = fetch(out)
                    if finished is not None:
                        state = finished.get("status")
                        outcome = {"OBSERVED": "定位成功", "FAIL": "定位失败",
                                   "INVALID": "采集无效"}.get(state, "未知结果")
                        self.phase.emit(outcome + " · 正在清理")
                        self.log.emit("采集结束：" + outcome + " · " + str(finished.get("reason") or "无原因"))
                        break
                    self.stop.wait(0.25)
                else:
                    outcome = "用户停止" if self.stop.is_set() else "诊断超时（未收到最终结果）"
                    self.phase.emit(outcome)
                    self.log.emit(outcome)
            self.log.emit("本地日志: " + str(path))
        except Exception as exc:
            outcome = "通信异常" if isinstance(exc, (LinkError, OSError)) else "操作失败"
            self.phase.emit(outcome)
            self.log.emit("错误: " + str(exc))
        finally:
            if cleanup_needed:
                try:
                    command("STOP_RUN")
                    final = command("GET_STATUS")
                    if (final.get("instance_id") != instance or final.get("active_attempt") is not None
                            or final.get("active_run") is not None or final.get("prepared_attempt") is not None
                            or final.get("wake_lock_held") is True):
                        raise LinkError("任务或采集仍活动，或服务实例变化")
                    self.status.emit(final)
                    # Include STOP_RUN audit and any cancelled attempt result after the original file closes.
                    if owned:
                        with path.open("a", encoding="utf-8") as out:
                            fetch(out, cleanup=True)
                    self.phase.emit((outcome or "用户停止") + " · 已确认停止")
                    self.log.emit("已确认本轮任务和采集停止，手机 USB 服务保留")
                except Exception as exc:
                    self.phase.emit((outcome or "操作结束") + " · 停止/归档未确认")
                    self.log.emit("停止/归档未确认，请检查手机: " + str(exc))
            try:
                transport.disconnect()
            except Exception as exc:
                self.log.emit("临时连接释放异常: " + str(exc))


class UsbDebugPage(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.worker = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        content = QWidget()
        content.setMinimumHeight(475)
        outer.addWidget(scroll(content))
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(5)
        layout.addWidget(label("手机定位监控", "heading"))
        self.settings = QSettings("GNSS", "SensitivityTest")
        reference_row = QHBoxLayout()
        self.ref_lat = QLineEdit(str(self.settings.value("usb_debug/reference_lat", "")))
        self.ref_lon = QLineEdit(str(self.settings.value("usb_debug/reference_lon", "")))
        for caption, field in (("参考纬度 (WGS84)", self.ref_lat), ("参考经度 (WGS84)", self.ref_lon)):
            reference_row.addWidget(QLabel(caption))
            field.setPlaceholderText("可留空")
            reference_row.addWidget(field)
        layout.addLayout(reference_row)
        row = QHBoxLayout()
        self.actions = []
        for title, action in (("打开 APP", "launch"), ("Root 检测", "root"),
                              ("检查连接状态", "status"), ("启动定位采集", "collect")):
            button = QPushButton(title)
            button.clicked.connect(lambda checked=False, a=action: self.begin(a))
            row.addWidget(button)
            self.actions.append(button)
        self.stop_button = QPushButton("停止采集")
        self.stop_button.clicked.connect(self.stop)
        row.addWidget(self.stop_button)
        layout.addLayout(row)
        self.values = {}
        overview = QHBoxLayout()
        for title, fields in (
            ("设备状态", (("phase", "运行状态"), ("model", "手机型号"),
                         ("android_version", "Android 版本"), ("app_version", "APP 版本"),
                         ("ready", "定位就绪"), ("shell_root", "ADB Root"),
                         ("serial", "USB 序列号"), ("adb", "ADB"), ("root", "APP Root"),
                         ("network", "LTE/网络"), ("wake_lock_held", "WakeLock"),
                         ("display_state", "屏幕"), ("last_error", "最近异常"))),
            ("实时定位", (("ttff_s", "TTFF (s)"), ("used_in_fix", "解算卫星"),
                         ("latitude", "纬度"), ("longitude", "经度"),
                         ("satellite_count", "可见信号数"), ("horizontal_error_m", "定位误差 (m)"), ("result", "采集结果"))),
        ):
            group, section = card(title)
            section.setContentsMargins(7, 5, 7, 5)
            grid = QGridLayout()
            for i, (key, caption) in enumerate(fields):
                value = QLabel("—")
                self.values[key] = value
                grid.addWidget(QLabel(caption), i // 2, (i % 2) * 2)
                grid.addWidget(value, i // 2, (i % 2) * 2 + 1)
            section.addLayout(grid)
            overview.addWidget(group, 1)
        layout.addLayout(overview)
        self.signal_stats = label("平均 —  ·  解算平均 —  ·  最强 —  ·  最弱 —", "muted")
        layout.addWidget(self.signal_stats)
        self.satellites = table(("卫星系统", "SVID", "C/N₀", "信号", "解算", "星历", "历书"))
        self.plot = MetricPlot()
        self.trend = []
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.satellites)
        split.addWidget(self.plot)
        split.setSizes([220, 145])
        layout.addWidget(split, 1)
        log_button = QPushButton("通信日志")
        log_button.setCheckable(True)
        layout.addWidget(log_button)
        self.log_panel = QWidget()
        logs = QVBoxLayout(self.log_panel)
        actions = QHBoxLayout()
        self.log_filter = QComboBox()
        self.log_filter.addItems(["全部日志", "仅错误", "命令", "响应", "GNSS 事件"])
        self.log_filter.currentIndexChanged.connect(self.render_logs)
        self.log_lines = []
        actions.addWidget(self.log_filter)
        for title, callback in (("清空显示", self.clear_logs), ("复制", self.copy_logs), ("打开日志目录", self.open_logs)):
            button = QPushButton(title)
            button.clicked.connect(callback)
            actions.addWidget(button)
        logs.addLayout(actions)
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setProperty("role", "terminal")
        self.output.setMaximumBlockCount(2000)
        logs.addWidget(self.output)
        layout.addWidget(self.log_panel, 1)
        self.log_panel.hide()
        log_button.toggled.connect(self.log_panel.setVisible)
        self.device_key = None

    def render_logs(self, *_):
        index = self.log_filter.currentIndex()
        prefixes = ((), ("错误", "停止/归档"), ("TX ",), ("RX ", "HELLO:", "PING:"), ("{",))
        self.output.setPlainText("\n".join(line for line in self.log_lines if not index or line.startswith(prefixes[index])))

    def append_log(self, text):
        self.log_lines.append(text)
        if len(self.log_lines) > 2000:
            del self.log_lines[:-2000]
        index = self.log_filter.currentIndex()
        prefixes = ((), ("错误", "停止/归档"), ("TX ",), ("RX ", "HELLO:", "PING:"), ("{",))
        if not index or text.startswith(prefixes[index]):
            self.output.appendPlainText(text)

    def clear_logs(self):
        self.log_lines.clear()
        self.output.clear()

    def copy_logs(self):
        QApplication.clipboard().setText(self.output.toPlainText())

    def open_logs(self):
        directory = self.window.root / "usb-debug"
        self.window.open_path(directory) if directory.is_dir() else self.append_log("尚无采集日志")

    def set_value(self, key, value):
        self.values[key].setText("—" if value is None else str(value))
        self.values[key].setToolTip(self.values[key].text())

    def show_status(self, status):
        for key in ("model", "android_version", "app_version", "root", "shell_root", "last_error"):
            if key in status:
                self.set_value(key, status[key])
        if "ready" in status:
            self.set_value("ready", "是" if status["ready"] is True else "否")
        if "cellular_default_network" in status:
            self.set_value("network", "蜂窝默认" if status["cellular_default_network"] is True else "非蜂窝默认")
        for key in ("wake_lock_held", "display_state"):
            if key in status:
                self.set_value(key, status[key])

    def show_event(self, event):
        data = event["payload"]
        kind = event["type"]
        if kind == "LOCATION_UPDATE" and (data.get("mock_location") or data.get("fresh") is False):
            return
        for key in ("latitude", "longitude", "ttff_s", "used_in_fix", "horizontal_error_m"):
            if key in data:
                value = data[key]
                if key in ("latitude", "longitude", "ttff_s", "horizontal_error_m") and isinstance(value, (int, float)):
                    value = f"{value:.3f}" if key in ("ttff_s", "horizontal_error_m") else f"{value:.6f}"
                self.set_value(key, value)
        if kind == "SATELLITE_STATUS":
            satellites = fill_satellites(self.satellites, data.get("satellites"))
            self.set_value("satellite_count", len(satellites))
            average = average_cn0(satellites)
            fixed = average_cn0([sat for sat in satellites if sat["used_in_fix"]])
            from .presentation import quantity
            values = [average, fixed, satellites[0]["cn0_db_hz"] if satellites else None,
                      satellites[-1]["cn0_db_hz"] if satellites else None]
            self.signal_stats.setText("  ·  ".join(f"{name} {quantity(value, digits=1)}" for name, value in
                                                   zip(("平均", "解算平均", "最强", "最弱"), values)))
            if isinstance(event.get("monotonic_ns"), int):
                now = event["monotonic_ns"] / 1e9
                self.trend = [(t, v) for t, v in self.trend if t >= now - 60]
                self.trend.append((now, average))
                points = []
                for time, value in self.trend:
                    if points and time - now - points[-1][0] > 2.5:
                        points.append((time - now, None))
                    points.append((time - now, value))
                self.plot.show_data([("LINK", points)], "最近 60 秒 · 平均 C/N₀ (dB-Hz)", (-60, 0))
        if kind == "ATTEMPT_RESULT":
            if "used_in_fix" not in data:
                self.set_value("used_in_fix", None)
            status, reason = data.get("status"), data.get("reason")
            result = {"OBSERVED": "定位成功", "FAIL": "定位失败", "INVALID": "本轮无效"}.get(status, "未知结果")
            self.set_value("result", f"{result} · {reason or '未知原因'}")

    def refresh(self, busy):
        device = self.window.serial.currentData()
        key = (device.serial, device.transport_id) if device else None
        if self.worker is None and key != self.device_key:
            self.device_key = key
            for field in self.values:
                self.set_value(field, None)
            self.satellites.setRowCount(0)
            self.plot.show_data([], "")
            if device:
                self.set_value("serial", device.serial)
                self.set_value("adb", device.state)
        for button in self.actions:
            button.setEnabled(not busy and self.worker is None and self.window.serial.currentData() is not None)
        self.stop_button.setEnabled(self.worker is not None and getattr(self.worker, "action", None) == "collect")

    def begin(self, action):
        if self.worker is not None or self.window.worker is not None or self.window.stage45_page.worker is not None:
            return
        if getattr(self.window, "gss_page", None) and self.window.gss_page.worker is not None:
            return
        reference = None
        try:
            if action == "collect":
                a, b = self.ref_lat.text().strip(), self.ref_lon.text().strip()
                if a or b:
                    try:
                        lat, lon = float(a), float(b)
                    except ValueError:
                        raise LinkError("请输入完整有效的参考经纬度，或两项均留空")
                    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                        raise LinkError("参考经纬度超出范围")
                    reference = {"latitude": lat, "longitude": lon}
                self.settings.setValue("usb_debug/reference_lat", a)
                self.settings.setValue("usb_debug/reference_lon", b)
            device = self.window.serial.currentData()
            if device is None:
                raise LinkError("请选择 USB 手机")
            usb = self.window.adb_monitor.claim(device)
        except LinkError as exc:
            self.output.appendPlainText(str(exc))
            return
        self.set_value("phase", {"status": "正在检查连接", "collect": "正在启动定位采集",
                                 "root": "正在检查 ADB Root", "launch": "正在打开 APP"}[action])
        if action == "collect":
            for field in ("ttff_s", "used_in_fix", "latitude", "longitude", "satellite_count", "horizontal_error_m", "result"):
                self.set_value(field, None)
            self.satellites.setRowCount(0)
            self.trend.clear()
            self.plot.show_data([], "")
        self.worker = DebugWorker(usb, self.window.adb, action, self.window.root / "usb-debug", reference)
        self.worker.log.connect(self.append_log)
        self.worker.status.connect(self.show_status)
        self.worker.telemetry.connect(self.show_event)
        self.worker.phase.connect(lambda value: self.set_value("phase", value))
        self.worker.finished.connect(self.done)
        self.window.set_busy(False)
        self.worker.start()

    def stop(self):
        if self.worker is not None:
            self.worker.stop.set()

    def done(self):
        worker, self.worker = self.worker, None
        worker.deleteLater()
        snapshot = self.window.adb_monitor.release()
        self.window.update_usb(snapshot)
        self.window.set_busy(self.window.worker is not None)
        self.refresh(self.window.worker is not None)
        if self.window.closing:
            self.window.close()
