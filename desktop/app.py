"""PySide6 operator console. Instrument work runs off the GUI thread."""
import json
import os
import shutil
from pathlib import Path
from threading import Event, Lock

from dotenv import load_dotenv
from PySide6.QtCore import QSignalBlocker, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QComboBox, QFrame, QHBoxLayout,
                               QInputDialog, QMainWindow, QPushButton, QTabWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from . import __version__
from .usb_debug import UsbDebugPage
from .gss_debug import GssDebugPage
from .stage45_gui import Stage45Page
from .adb import AdbSnapshot, UsbRun, monitor_devices
from .presentation import quantity, reason_text, state_text
from .widgets import STYLE, card, label, table


class AdbMonitor(QThread):
    changed = Signal(object)

    def __init__(self, adb):
        super().__init__()
        self.adb = adb
        self.stop = Event()
        self.stop.refresh = Event()
        self.lock = Lock()
        self.snapshot = AdbSnapshot()
        self.usb = None

    def publish(self, snapshot):
        with self.lock:
            self.snapshot = snapshot
            if self.usb is not None:
                self.usb.observe(snapshot)
        self.changed.emit(snapshot)

    def claim(self, device):
        with self.lock:
            usb = UsbRun(device)
            usb.observe(self.snapshot)
            usb.check()
            self.usb = usb
            return usb

    def release(self):
        with self.lock:
            self.usb = None
            return self.snapshot

    def run(self):
        monitor_devices(self.publish, self.stop, self.adb)


HISTORY_COLUMNS = ("序号", "功率 (dBm)", "TTFF (s)", "误差 (m)", "解算卫星", "判定", "原因")


class MainWindow(QMainWindow):
    def __init__(self, root):
        super().__init__()
        self.root = Path(root)
        self.worker = None
        self.closing = False
        self.adb = os.environ.get("GNSS_ADB", "").strip() or "adb"
        self.adb_monitor = AdbMonitor(self.adb)
        self.adb_monitor.changed.connect(self.update_usb)
        self.adb_monitor.finished.connect(self.close)
        self.report = None
        self.entries = []
        self.result_roots = set()
        self.mock_mode = None
        self.setWindowTitle(f"GNSS 灵敏度测试 · 操作台 · v{__version__}")
        self.setMinimumSize(880, 440)
        work_area = self.screen().availableGeometry()
        self.resize(min(1240, work_area.width() - 32), min(820, work_area.height() - 56))
        self.setStyleSheet(STYLE)

        container = QWidget()
        container.setObjectName("workspace")
        self.setCentralWidget(container)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        header = QFrame()
        header.setObjectName("topbar")
        bar = QHBoxLayout(header)
        bar.setContentsMargins(24, 16, 24, 16)
        title = QVBoxLayout()
        title.setSpacing(3)
        title.addWidget(label("GNSS 灵敏度测试", "title"))
        self.state = label("待开始", "muted", wrap=True)
        title.addWidget(self.state)
        bar.addLayout(title, 1)
        self.banner = label("")
        self.banner.setObjectName("modeBadge")
        bar.addWidget(self.banner)
        layout.addWidget(header)

        body = QVBoxLayout()
        body.setContentsMargins(20, 14, 20, 16)
        body.setSpacing(10)
        layout.addLayout(body, 1)
        toolbar = QHBoxLayout()
        self.mode = QComboBox()
        self.mode.addItem("现场 · USB ADB")
        self.mode.addItem("MOCK · 合成环境")
        self.mode.setAccessibleName("测试模式")
        toolbar.addWidget(self.mode)
        self.serial = QComboBox()
        self.serial.setPlaceholderText("正在扫描 USB 设备…")
        self.serial.setAccessibleName("ADB USB 设备")
        self.serial.setMinimumWidth(205)
        toolbar.addWidget(self.serial, 1)
        self.search_usb = self.button("搜索 USB 设备", self.refresh_usb)
        self.manual_usb = self.button("输入序列号", self.choose_usb)
        toolbar.addWidget(self.search_usb)
        toolbar.addWidget(self.manual_usb)
        self.requested_serial = None
        self.start = self.button("开始测试", self.start_run, "primary")
        self.stop = self.button("安全停止", self.stop_run, "stop")
        toolbar.addWidget(self.start)
        toolbar.addWidget(self.stop)
        body.addLayout(toolbar)
        self.usb_status = label("正在扫描 USB 设备…", "muted", wrap=True)
        body.addWidget(self.usb_status)
        self.tabs = QTabWidget()
        body.addWidget(self.tabs, 1)
        self.build_stage45()
        self.build_history()
        self.debug_page = UsbDebugPage(self)
        self.tabs.addTab(self.debug_page, "设备调试")
        self.gss_page = GssDebugPage(self)
        self.tabs.addTab(self.gss_page, "GSS7000 调试")
        self.tabs.setCurrentWidget(self.stage45_page)

        self.mode.currentIndexChanged.connect(self.change_mode)
        self.serial.currentIndexChanged.connect(lambda: self.set_busy(self.worker is not None))
        self.change_mode()
        self.reload_history()
        self.set_busy(False)
        self.tabs.currentChanged.connect(self.tab_changed)
        self.adb_monitor.start()

    @staticmethod
    def button(name, action, role=None):
        button = QPushButton(name)
        if role:
            button.setProperty("role", role)
        button.clicked.connect(action)
        return button

    def build_stage45(self):
        self.stage45_page = Stage45Page(self)
        self.tabs.addTab(self.stage45_page, "测试工作台")

    def build_history(self):
        page = QWidget()
        panel = QVBoxLayout(page)
        panel.setContentsMargins(0, 10, 0, 0)
        panel.setSpacing(10)
        records, records_layout = card("历史运行")
        self.history = table(("开始时间 (UTC)", "模式", "状态", "最弱通过档", "运行 ID"))
        self.history.currentCellChanged.connect(self.select_history)
        records_layout.addWidget(self.history, 1)
        self.history_summary = label("暂无运行记录", "muted", wrap=True)
        records_layout.addWidget(self.history_summary)
        buttons = QHBoxLayout()
        self.open_report = self.button("打开 HTML 报告", self.show_report)
        self.open_folder = self.button("打开数据目录", self.show_folder)
        for button in (self.open_report, self.open_folder):
            buttons.addWidget(button)
        buttons.addStretch()
        records_layout.addLayout(buttons)
        panel.addWidget(records, 1)
        detail, detail_layout = card("选中运行的试验明细")
        self.history_attempts = table(HISTORY_COLUMNS)
        detail_layout.addWidget(self.history_attempts, 1)
        panel.addWidget(detail, 1)
        self.history_page = page
        self.tabs.addTab(page, "历史与报告")

    def tab_changed(self, *_):
        if self.tabs.currentWidget() is self.history_page:
            self.reload_history()
        else:
            self.set_busy(False)

    def show_state(self, state, reason=None):
        self.state.setProperty("state", state)
        self.state.setText(f"{state_text(state)} · {reason_text(reason)}" if reason else state_text(state))
        self.state.setToolTip(f"{state}: {reason}" if reason else state)

    def show_mode(self, mock):
        self.banner.setText("MOCK · 合成数据" if mock else "现场 · USB ADB")
        self.banner.setProperty("simulated", mock)
        self.banner.style().unpolish(self.banner)
        self.banner.style().polish(self.banner)

    def change_mode(self, *_):
        mock = self.mode.currentIndex() == 1
        self.mock_mode = mock
        self.stage45_page.invalidate()
        self.show_mode(mock)
        self.set_busy(self.worker is not None)

    def refresh_usb(self):
        self.usb_status.setText("正在搜索 USB 设备…")
        self.adb_monitor.stop.refresh.set()

    def choose_usb(self):
        serial, ok = QInputDialog.getText(self, "USB 序列号", "输入 adb devices 显示的序列号")
        if ok and serial.strip():
            self.requested_serial = serial.strip()
            self.refresh_usb()

    def update_usb(self, snapshot):
        self.usb_status.setToolTip(f"ADB: {shutil.which(self.adb) or self.adb}\n{snapshot.diagnostic}")
        if hasattr(self, 'debug_page') and self.debug_page.worker is not None:
            self.usb_status.setText(snapshot.description)
            return
        if self.stage45_page.worker is not None:
            usb = self.stage45_page.worker.usb
            if usb is not None and usb.lost.is_set():
                self.usb_status.setText(usb.reason)
            return

        selected = self.serial.currentData()
        devices = snapshot.selectable
        with QSignalBlocker(self.serial):
            self.serial.clear()
            self.serial.setPlaceholderText("请选择 USB 设备" if devices else "未发现 USB 设备")
            for device in devices:
                self.serial.addItem(device.label, device)
            index = next((i for i, device in enumerate(devices)
                          if selected and device.serial == selected.serial), -1)
            if self.requested_serial:
                index = next((i for i, device in enumerate(devices)
                              if device.serial == self.requested_serial), -1)
                self.serial.setCurrentIndex(index)
                if index >= 0:
                    self.requested_serial = None
            else:
                self.serial.setCurrentIndex(0 if len(devices) == 1 else index)
        self.usb_status.setText(snapshot.description)
        self.usb_status.show()
        if self.requested_serial:
            self.usb_status.setText(f"未确认指定 USB 设备 {self.requested_serial}；{snapshot.description}")
        self.set_busy(False)

    def set_busy(self, busy):
        debugging = hasattr(self, "debug_page") and self.debug_page.worker is not None
        gss_busy = hasattr(self, "gss_page") and self.gss_page.worker is not None
        stage45_busy = hasattr(self, "stage45_page") and self.stage45_page.worker is not None
        busy = busy or debugging or gss_busy or stage45_busy
        self.serial.setEnabled(not busy and (not self.mock_mode or self.tabs.currentWidget() is self.debug_page)
                               and self.serial.count() > 0)
        self.debug_page.refresh(gss_busy or stage45_busy)
        self.gss_page.refresh(debugging or stage45_busy)
        self.stage45_page.refresh(debugging or gss_busy)
        for widget in (self.mode, self.history, self.search_usb, self.manual_usb):
            widget.setEnabled(not busy)
        self.start.setEnabled(not busy and (self.mock_mode or self.serial.currentData() is not None))
        self.stop.setEnabled(debugging or stage45_busy)
        self.open_report.setEnabled(not busy and self.report is not None)
        self.open_folder.setEnabled(not busy and self.selected() is not None)

    def selected(self):
        row = self.history.currentRow()
        return self.entries[row] if 0 <= row < len(self.entries) else None

    def reload_history(self, preferred=None):
        prior = self.selected()
        preferred = preferred or (prior[1]["run_id"] if prior else None)
        folder = self.stage45_page.fields["folder"].text().strip() or "results/v0.2"
        self.result_roots.add(Path(folder).resolve())
        entries = []
        for root in self.result_roots:
            for path in root.glob("*/task.json"):
                try:
                    task = json.loads(path.read_text(encoding="utf-8"))
                    if not isinstance(task, dict) or not task.get("run_id") or not isinstance(task.get("levels"), list):
                        continue
                    entries.append((path.parent, task))
                except (OSError, ValueError):
                    continue
        self.entries = sorted(entries, key=lambda entry: entry[1].get("started_utc", ""), reverse=True)
        with QSignalBlocker(self.history):
            self.history.setRowCount(len(self.entries))
            for row, (_, task) in enumerate(self.entries):
                passed = task.get("quick_candidate_dbm") if task.get("mode") == "quick" else task.get("weakest_tested_pass_dbm")
                values = (task.get("started_utc", "")[:19].replace("T", " "),
                          ("MOCK · " if task.get("mock") else "现场 · ") + {"quick":"快速","fixed":"固定","search":"搜索"}.get(task.get("mode"), "未知"),
                          state_text(task.get("status")), quantity(passed, "dBm"), task["run_id"][:8])
                for column, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    item.setToolTip(task["run_id"] if column == 4 else value)
                    self.history.setItem(row, column, item)
            if self.entries:
                row = next((i for i, (_, task) in enumerate(self.entries) if task["run_id"] == preferred), 0)
                self.history.selectRow(row)
        self.select_history()

    def select_history(self, *_):
        selection = self.selected()
        self.report = None
        self.history_attempts.setRowCount(0)
        self.history_summary.setText("暂无运行记录" if not self.entries else "选择一条运行查看试验和报告")
        if selection is not None:
            directory, task = selection
            candidate = directory / "report.html"
            self.report = candidate if candidate.is_file() else None
            attempts = [item for level in task["levels"] for item in level.get("attempts", [])]
            self.history_attempts.setRowCount(len(attempts))
            for row, item in enumerate(attempts):
                values = (quantity(item.get("number")), quantity(item.get("power_dbm"), digits=1),
                          quantity(item.get("ttff_s"), digits=3), quantity(item.get("horizontal_error_m"), digits=2),
                          quantity(item.get("used_in_fix")), item.get("status", "—"), reason_text(item.get("reason")))
                for column, value in enumerate(values):
                    cell = QTableWidgetItem(value)
                    cell.setToolTip(value)
                    self.history_attempts.setItem(row, column, cell)
            self.history_summary.setText(f"{state_text(task.get('status'))} · {reason_text(task.get('reason'))} · {len(attempts)} 条试验记录")
        self.set_busy(False)

    def start_run(self):
        self.tabs.setCurrentWidget(self.stage45_page)
        self.stage45_page.start_formal()

    def stop_run(self):
        if self.stage45_page.worker is not None:
            self.stage45_page.stop()
        elif self.debug_page.worker is not None:
            self.debug_page.stop()

    def open_path(self, path):
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve()))):
            self.history_summary.setText(f"无法用系统默认程序打开 · {path}")

    def show_report(self):
        if self.report is not None:
            self.open_path(self.report)

    def show_folder(self):
        selection = self.selected()
        if selection is not None:
            self.open_path(selection[0])

    def closeEvent(self, event):
        self.closing = True
        if self.debug_page.worker is not None:
            self.debug_page.worker.stop.set()
            event.ignore()
        elif self.stage45_page.worker is not None:
            self.stage45_page.stop()
            event.ignore()
        elif self.gss_page.worker is not None:
            event.ignore()
        elif self.adb_monitor.isRunning():
            self.adb_monitor.stop.set()
            event.ignore()
        else:
            event.accept()


def launch():
    load_dotenv()
    app = QApplication([])
    app.setApplicationVersion(__version__)
    window = MainWindow(os.environ.get("GNSS_RESULTS_DIR", "results"))
    window.show()
    return app.exec()
