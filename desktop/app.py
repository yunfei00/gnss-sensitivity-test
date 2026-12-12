"""PySide6 operator console. Instrument work runs off the GUI thread."""
import os
import shutil
from pathlib import Path
from threading import Event, Lock

from dotenv import load_dotenv
from PySide6.QtCore import QSettings, QSignalBlocker, QThread, QUrl, Signal, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QComboBox, QFrame, QHBoxLayout,
                               QInputDialog, QMainWindow, QPushButton, QSplitter, QTabWidget, QTableWidgetItem, QTextBrowser, QSizePolicy,
                              QHeaderView, QToolButton, QMenu, QStyle,
                               QVBoxLayout, QWidget)

from . import __version__
from .usb_debug import UsbDebugPage
from .gss_debug import GssDebugPage
from .stage45_gui import Stage45Page
from .adb import AdbSnapshot, UsbRun, monitor_devices
from .presentation import quantity, reason_text, state_text
from .stage45_reports import beijing_time, MODES, render_stage45_html, write_stage45_html
from .satellite_cn0 import cn0_display
from .failure_screenshot import screenshot_path
from .cn0_history_gui import Cn0HistoryPanel
from .widgets import STYLE, card, label, table, screenshot_cell, bind_screenshot_column
from .theme import THEMES, apply_theme, current_theme
from .operator_views import MetricPlot, NumericItem, ResultControls, attempt_detail, color_item
from .history_views import HistoryScan, measured_series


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


HISTORY_COLUMNS = ("序号", "功率 (dBm)", "TTFF (s)", "误差 (m)", "解算卫星", "判定", "原因", "C/N₀ (dB-Hz) ↓", "本次用时 (s)", "北京时间", "手机截图")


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
        self.history_tasks = []
        self.history_scan = None
        self.pending_scan = None
        self.mock_mode = None
        self.setWindowTitle(f"GNSS 灵敏度测试 · 操作台 · v{__version__}")
        self.setMinimumSize(660, 350)
        work_area = self.screen().availableGeometry()
        self.resize(min(1240, work_area.width() - 32), min(820, work_area.height() - 56))
        self.appearance = QSettings("GNSS-Sensitivity", "Desktop-v0.3")

        container = QWidget()
        container.setObjectName("workspace")
        self.setCentralWidget(container)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        # Keep the native Windows title bar; move controls into their own contexts.
        self.banner = label("")
        self.banner.setObjectName("modeBadge")
        self.theme_button = QToolButton()
        self.theme_button.setText("外观")
        self.theme_button.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_DesktopIcon))
        self.theme_button.setToolTip("切换外观主题")
        self.theme_button.setAccessibleName("选择外观主题")
        self.theme_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        theme_menu = QMenu(self.theme_button)
        for key, theme in THEMES.items():
            theme_menu.addAction(theme.name, lambda checked=False, name=key: self.change_theme(name))
        self.theme_button.setMenu(theme_menu)

        body = QVBoxLayout()
        body.setContentsMargins(6, 4, 6, 5)
        body.setSpacing(4)
        layout.addLayout(body, 1)
        self.mode = QComboBox()
        self.mode.addItem("现场 · USB ADB")
        self.mode.addItem("MOCK · 合成环境")
        self.mode.setAccessibleName("测试模式")
        self.serial = QComboBox()
        self.serial.setPlaceholderText("正在扫描 USB 设备…")
        self.serial.setAccessibleName("ADB USB 设备")
        self.serial.setMinimumWidth(110)
        self.search_usb = self.button("搜索 USB 设备", self.refresh_usb)
        self.manual_usb = self.button("输入序列号", self.choose_usb)
        self.requested_serial = None
        self.start = self.button("开始测试", self.start_run, "primary")
        self.stop = self.button("安全停止", self.stop_run, "stop")
        self.start.setParent(container)
        self.start.hide()
        self.usb_status = label("正在扫描 USB 设备…", "muted", True)
        self.usb_indicator = self.button("USB：待检测", self.show_devices)
        self.usb_indicator.setMaximumWidth(210)
        self.instrument_indicator = label("仪表：待核验", "muted")
        self.instrument_indicator.setToolTip("环境检查状态，不代表持续连接探测")
        self.tabs = QTabWidget()
        self.tabs.tabBar().hide()
        workspace = QHBoxLayout()
        self.navigation = QFrame()
        self.navigation.setObjectName("navigation")
        self.nav_layout = QVBoxLayout(self.navigation)
        self.nav_layout.setContentsMargins(3, 3, 3, 3)
        self.nav_toggle = QToolButton()
        self.nav_toggle.setText("☰")
        self.nav_toggle.setAccessibleName("展开或收起导航")
        self.nav_toggle.setCheckable(True)
        self.nav_toggle.toggled.connect(self.update_navigation)
        self.nav_layout.addWidget(self.nav_toggle)
        workspace.addWidget(self.navigation)
        workspace.addWidget(self.tabs, 1)
        body.addLayout(workspace, 1)
        self.build_stage45()
        stored_roots = self.stage45_page.settings.value("report_roots", [])
        if isinstance(stored_roots, str):
            stored_roots = [stored_roots] if stored_roots else []
        self.result_roots.update(Path(value).resolve() for value in (stored_roots or []))
        self.build_history()
        self.debug_page = UsbDebugPage(self)
        self.tabs.addTab(self.debug_page, "设备调试")
        self.gss_page = GssDebugPage(self)
        self.tabs.addTab(self.gss_page, "GSS7000 调试")
        self.device_page = QWidget()
        device_layout = QVBoxLayout(self.device_page)
        device_layout.addWidget(label("设备管理 · USB ADB", "heading"))
        device_card, device_body = card("选择测试手机")
        device_body.addWidget(label("单台已授权设备自动选中；多台设备请手动选择。测试运行时锁定设备。", "muted", True))
        device_row = QHBoxLayout()
        device_row.addWidget(self.serial, 1)
        device_row.addWidget(self.search_usb)
        device_body.addLayout(device_row)
        device_body.addWidget(self.usb_status)
        self.device_summary = label("等待 USB 扫描", "muted", True)
        self.device_summary.hide()  # Keep the existing diagnostic API without repeating the status.
        device_body.addWidget(self.device_summary)
        device_layout.addWidget(device_card)
        advanced_card, advanced_body = card("高级操作")
        advanced_body.addWidget(label("仅在自动发现不能确定目标时指定 ADB 序列号。", "muted", True))
        advanced_body.addWidget(self.manual_usb, alignment=Qt.AlignmentFlag.AlignLeft)
        device_layout.addWidget(advanced_card)
        device_layout.addStretch(1)
        self.tabs.addTab(self.device_page, "设备状态")
        self.nav_buttons = []
        for page, title, icon in (
            (self.stage45_page, "测试工作台", "SP_ComputerIcon"),
            (self.debug_page, "手机调试", "SP_DriveHDIcon"),
            (self.gss_page, "仪表调试", "SP_DriveNetIcon"),
            (self.history_page, "历史与报告", "SP_FileDialogDetailedView"),
            (self.device_page, "设备状态", "SP_MessageBoxInformation"),
        ):
            button = QToolButton()
            button.setText(title)
            button.setIcon(self.style().standardIcon(getattr(QStyle.StandardPixmap, icon)))
            button.setToolTip(title)
            button.setAccessibleName(title)
            button.setCheckable(True)
            button.clicked.connect(lambda _checked, p=page: self.tabs.setCurrentWidget(p))
            self.nav_layout.addWidget(button)
            self.nav_buttons.append((page, button))
        self.nav_layout.addStretch(1)
        self.nav_layout.addWidget(self.theme_button)
        self.tabs.setCurrentWidget(self.stage45_page)
        self.start.hide()
        shelf = QFrame()
        shelf.setObjectName("statusShelf")
        shelf_layout = QHBoxLayout(shelf)
        shelf_layout.setContentsMargins(7, 2, 7, 2)
        self.state = label("待开始", "muted")
        self.state.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        shelf_layout.addWidget(self.state, 1)
        shelf_layout.addWidget(self.banner)
        shelf_layout.addWidget(self.usb_indicator)
        shelf_layout.addWidget(self.instrument_indicator)
        shelf_layout.addWidget(self.button("运行日志", self.stage45_page.logs_dialog.show))
        shelf_layout.addWidget(self.stop)
        body.addWidget(shelf)
        self.nav_toggle.setChecked(self.appearance.value("v040/navigation", False, type=bool))
        self.update_navigation(self.nav_toggle.isChecked())
        self.change_theme(self.appearance.value("theme", "blue"))
        if geometry := self.appearance.value("geometry"):
            self.restoreGeometry(geometry)

        self.mode.currentIndexChanged.connect(self.change_mode)
        self.serial.currentIndexChanged.connect(lambda: self.set_busy(self.worker is not None))
        self.serial.currentIndexChanged.connect(lambda: self.update_usb_indicator())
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
        panel.setContentsMargins(0, 4, 0, 0)
        panel.setSpacing(5)
        controls = QHBoxLayout()
        self.history_date = QComboBox()
        self.history_date.addItem("全部日期", None)
        self.history_mode = QComboBox()
        self.history_mode.addItem("全部类型", None)
        for mode, title in MODES.items():
            self.history_mode.addItem(title, mode)
        controls.addWidget(self.history_date)
        controls.addWidget(self.history_mode)
        controls.addWidget(self.button("刷新报告", lambda: self.reload_history()))
        controls.addStretch()
        self.history_total = label("0 份报告", "muted")
        controls.addWidget(self.history_total)
        panel.addLayout(controls)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        records, records_layout = card("历史报告")
        records_layout.setContentsMargins(8, 6, 8, 6)
        self.history = table(("开始时间 (北京时间)", "类型", "状态", "候选 / 阈值", "手机型号", "耗时", "结果目录"))
        header = self.history.horizontalHeader()
        for column in (0, 1, 2, 3):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
        for column, width in enumerate((148, 96, 56, 83)):
            self.history.setColumnWidth(column, width)
        self.history.currentCellChanged.connect(self.select_history)
        for column in (4, 5, 6):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.history_columns = QMenu(self.history)
        layout_state = self.appearance.value("history/list_columns")
        for column in (4, 5, 6):
            self.history.setColumnHidden(column, True)
        if layout_state:
            header.restoreState(layout_state)
        for column in range(self.history.columnCount()):
            show = self.history_columns.addAction(self.history.horizontalHeaderItem(column).text())
            show.setCheckable(True)
            show.setChecked(not self.history.isColumnHidden(column))
            show.toggled.connect(lambda visible, col=column: self.set_history_column(col, visible))
        columns_button = QToolButton()
        columns_button.setText("列表字段")
        columns_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        columns_button.setMenu(self.history_columns)
        controls.insertWidget(3, columns_button)
        records_layout.addWidget(self.history, 1)
        splitter.addWidget(records)
        detail, detail_layout = card()
        detail_layout.setContentsMargins(8, 6, 8, 6)
        self.history_summary = label("暂无运行记录", "muted", wrap=True)
        detail_layout.addWidget(self.history_summary)
        self.report_tabs = QTabWidget()
        self.report_preview = QTextBrowser()
        self.report_preview.setOpenLinks(False)
        self.report_preview.setOpenExternalLinks(False)
        self.report_preview.anchorClicked.connect(self.open_report_attachment)
        self.report_tabs.addTab(self.report_preview, "报告预览")
        self.history_attempts = table(HISTORY_COLUMNS)
        history_header = self.history_attempts.horizontalHeader()
        history_header.setSectionResizeMode(10, QHeaderView.ResizeMode.ResizeToContents)
        history_header.moveSection(history_header.visualIndex(10), history_header.visualIndex(5) + 1)
        bind_screenshot_column(self.history_attempts, 10,
                               lambda: self.selected()[0] if self.selected() else None,
                               self.open_path, self.history_summary.setText)
        attempts_page = QWidget()
        attempts_layout = QVBoxLayout(attempts_page)
        attempts_layout.setContentsMargins(0, 4, 0, 0)
        attempt_actions = QHBoxLayout()
        self.history_result_controls = ResultControls(self.history_attempts, attempt_actions, self.appearance,
                                                     "history/attempt_columns", 5, (6, 7))
        attempt_actions.addWidget(self.button("试验详情", self.show_history_attempt))
        attempt_actions.addStretch(1)
        attempts_layout.addLayout(attempt_actions)
        attempts_layout.addWidget(self.history_attempts, 1)
        self.report_tabs.addTab(attempts_page, "试验明细")
        self.history_cn0 = Cn0HistoryPanel(allow_browse=False)
        self.report_tabs.addTab(self.history_cn0, "C/N₀ 趋势")
        statistics = QWidget()
        charts = QVBoxLayout(statistics)
        self.stat_kind = QComboBox()
        for key, text in (("rate", "档位通过率"), ("ttff", "TTFF 随功率"), ("distribution", "TTFF 分布"),
                          ("cn0", "C/N₀ 随功率"), ("reasons", "失败与无效原因")):
            self.stat_kind.addItem(text, key)
        charts.addWidget(self.stat_kind)
        self.stat_note = label("选择任务查看实测数据", "muted", True)
        charts.addWidget(self.stat_note)
        self.stat_plot = MetricPlot()
        charts.addWidget(self.stat_plot, 1)
        self.stat_kind.currentIndexChanged.connect(self.update_statistics)
        self.report_tabs.addTab(statistics, "档位与统计")
        self.report_tabs.currentChanged.connect(self.show_history_cn0)
        detail_layout.addWidget(self.report_tabs, 1)
        buttons = QHBoxLayout()
        self.open_report = self.button("浏览器打开报告", self.show_report)
        self.open_folder = self.button("打开数据目录", self.show_folder)
        for button in (self.open_report, self.open_folder):
            buttons.addWidget(button)
        buttons.addStretch()
        detail_layout.addLayout(buttons)
        splitter.addWidget(detail)
        splitter.setChildrenCollapsible(False)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([400, 650])
        if state := self.appearance.value("history/split"):
            splitter.restoreState(state)
        splitter.splitterMoved.connect(lambda *_: self.appearance.setValue("history/split", splitter.saveState()))
        panel.addWidget(splitter, 1)
        self.history_date.currentIndexChanged.connect(lambda _: self.filter_history())
        self.history_mode.currentIndexChanged.connect(lambda _: self.filter_history())
        self.history_page = page
        self.tabs.addTab(page, "历史与报告")

    def set_history_column(self, column, visible):
        self.history.setColumnHidden(column, not visible)
        self.appearance.setValue("history/list_columns", self.history.horizontalHeader().saveState())

    def show_history_attempt(self):
        selection = self.selected()
        cell = self.history_attempts.item(self.history_attempts.currentRow(), 0)
        if selection and cell:
            attempt_detail(self, cell.data(Qt.ItemDataRole.UserRole), selection[0], self.open_path)

    def update_statistics(self, *_):
        selection = self.selected()
        if selection is None:
            self.stat_plot.show_data([], "")
            self.stat_note.setText("选择任务查看实测数据")
            return
        kind = self.stat_kind.currentData()
        series, axis, text = measured_series(selection[1], kind)
        self.stat_note.setText(text)
        self.stat_plot.setVisible(kind != "reasons")
        self.stat_plot.show_data(series, axis)

    def tab_changed(self, *_):
        for page, button in self.nav_buttons:
            button.setChecked(self.tabs.currentWidget() is page)
        if self.tabs.currentWidget() is self.history_page:
            self.reload_history()
        self.set_busy(False)

    def change_theme(self, key):
        key = key if key in THEMES else "blue"
        apply_theme(self, key, STYLE)
        self.appearance.setValue("theme", key)
        if selection := self.selected():
            self.render_history_preview(*selection, keep_position=True)

    def update_navigation(self, expanded):
        self.appearance.setValue("v040/navigation", expanded)
        mode = Qt.ToolButtonStyle.ToolButtonTextBesideIcon if expanded else Qt.ToolButtonStyle.ToolButtonIconOnly
        self.theme_button.setToolButtonStyle(mode)
        for page, button in self.nav_buttons:
            button.setToolButtonStyle(mode)
            button.setChecked(self.tabs.currentWidget() is page)

    def show_state(self, state, reason=None):
        self.state.setProperty("state", state)
        self.state.setText(f"{state_text(state)} · {reason_text(reason)}" if reason else state_text(state))
        self.state.setToolTip(f"{state}: {reason}" if reason else state)

    def show_mode(self, mock):
        self.banner.setText("MOCK · 合成数据" if mock else "")
        self.banner.setVisible(mock)
        self.banner.setProperty("simulated", mock)
        self.banner.style().unpolish(self.banner)
        self.banner.style().polish(self.banner)

    def change_mode(self, *_):
        mock = self.mode.currentIndex() == 1
        self.mock_mode = mock
        self.stage45_page.invalidate()
        self.show_mode(mock)
        self.set_busy(self.worker is not None)

    def show_devices(self):
        self.stage45_page.environment_dialog.hide()
        self.tabs.setCurrentWidget(self.device_page)

    def refresh_usb(self):
        self.usb_status.setText("正在搜索 USB 设备…")
        self.usb_indicator.setText("USB：搜索中")
        self.adb_monitor.stop.refresh.set()

    def choose_usb(self):
        serial, ok = QInputDialog.getText(self, "USB 序列号", "输入 adb devices 显示的序列号")
        if ok and serial.strip():
            self.requested_serial = serial.strip()
            self.refresh_usb()

    def update_usb(self, snapshot):
        self.device_summary.setText(snapshot.description)
        self.usb_status.setToolTip(f"ADB: {shutil.which(self.adb) or self.adb}\n{snapshot.diagnostic}")
        self.usb_indicator.setToolTip(snapshot.description + "\n" + self.usb_status.toolTip())
        if hasattr(self, 'debug_page') and self.debug_page.worker is not None:
            self.usb_status.setText(snapshot.description)
            self.update_usb_indicator(snapshot)
            return
        if self.stage45_page.worker is not None:
            usb = self.stage45_page.worker.usb
            if usb is not None and usb.lost.is_set():
                self.usb_status.setText(usb.reason)
                self.usb_indicator.setText("USB：连接异常")
                self.usb_indicator.setToolTip(usb.reason)
            elif usb is not None:
                self.update_usb_indicator(snapshot)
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
        self.update_usb_indicator(snapshot)
        self.set_busy(False)

    def update_usb_indicator(self, snapshot=None):
        device = self.serial.currentData()
        if snapshot is not None and snapshot.error:
            self.usb_indicator.setText("USB：扫描异常")
        elif snapshot is not None and device is not None and not any(
                (d.serial, d.transport_id) == (device.serial, device.transport_id) for d in snapshot.selectable):
            self.usb_indicator.setText("USB：连接异常")
        elif device is not None:
            self.usb_indicator.setText("USB：" + (device.model or "已连接"))
        elif self.serial.count() > 0:
            self.usb_indicator.setText("USB：请选择手机")
        else:
            self.usb_indicator.setText("USB：未连接")
        self.usb_indicator.setToolTip(self.usb_status.text() + "\n" + self.usb_status.toolTip()
                                      + ("\n当前：" + device.label if device else ""))

    def set_busy(self, busy):
        debugging = hasattr(self, "debug_page") and self.debug_page.worker is not None
        gss_busy = hasattr(self, "gss_page") and self.gss_page.worker is not None
        stage45_busy = hasattr(self, "stage45_page") and self.stage45_page.worker is not None
        busy = busy or debugging or gss_busy or stage45_busy
        self.serial.setEnabled(not busy and self.serial.count() > 0)
        self.debug_page.refresh(gss_busy or stage45_busy)
        self.gss_page.refresh(debugging or stage45_busy)
        self.stage45_page.refresh(debugging or gss_busy)
        for widget in (self.mode, self.search_usb, self.manual_usb):
            widget.setEnabled(not busy)
        self.start.setEnabled(not busy and (self.mock_mode or self.serial.currentData() is not None))
        self.stop.setEnabled(debugging or (stage45_busy and not self.stage45_page.worker.cancel.is_set())
                             or gss_busy or self.gss_page.rf_active)
        self.open_report.setEnabled(self.selected() is not None)
        self.open_folder.setEnabled(self.selected() is not None)
        self.stop.setToolTip("停止测试工作台任务" if stage45_busy else "停止手机定位调试" if debugging else
                             "仪表场景停止并复位" if gss_busy or self.gss_page.rf_active else "当前没有可停止的任务")

    def selected(self):
        row = self.history.currentRow()
        return self.entries[row] if 0 <= row < len(self.entries) else None

    def remember_report_root(self, root):
        self.result_roots.add(Path(root).resolve())
        self.stage45_page.settings.setValue("report_roots", sorted(str(p) for p in self.result_roots))
        self.stage45_page.settings.sync()

    def reload_history(self, preferred=None, select_latest=False):
        prior = self.selected()
        preferred = preferred or (prior[1]["run_id"] if prior and not select_latest else None)
        folder = self.stage45_page.fields["folder"].text().strip() or "results/v0.2"
        self.remember_report_root(folder)
        if self.history_scan is not None:
            if (not select_latest and (self.pending_scan and self.pending_scan[1]
                                       or self.history_scan.select_latest)):
                return
            self.pending_scan = (preferred, select_latest)
            return
        worker = self.history_scan = HistoryScan(tuple(self.result_roots), preferred, self)
        worker.select_latest = select_latest
        worker.completed.connect(self.install_history)
        worker.finished.connect(self.history_scan_finished)
        worker.start()

    def history_scan_finished(self):
        worker, self.history_scan = self.history_scan, None
        worker.deleteLater()
        if self.closing:
            self.close()
        elif self.pending_scan is not None:
            pending, self.pending_scan = self.pending_scan, None
            self.reload_history(*pending)

    def install_history(self, entries, preferred):
        self.history_tasks = entries
        date = self.history_date.currentData()
        dates = sorted({beijing_time(task.get("started_utc"))[:10] for _, task in self.history_tasks
                        if beijing_time(task.get("started_utc")) != "—"}, reverse=True)
        with QSignalBlocker(self.history_date):
            self.history_date.clear()
            self.history_date.addItem("全部日期", None)
            for day in dates:
                self.history_date.addItem(day, day)
            index = self.history_date.findData(date)
            self.history_date.setCurrentIndex(max(index, 0))
        self.filter_history(preferred)

    def filter_history(self, preferred=None):
        date, mode = self.history_date.currentData(), self.history_mode.currentData()
        self.entries = [(directory, task) for directory, task in self.history_tasks
                        if (date is None or beijing_time(task.get("started_utc"))[:10] == date)
                        and (mode is None or task.get("mode") == mode)]
        self.history_total.setText(f"{len(self.entries)} / {len(self.history_tasks)} 份记录")
        with QSignalBlocker(self.history):
            self.history.clearContents()
            self.history.setRowCount(len(self.entries))
            for row, (directory, task) in enumerate(self.entries):
                passed = task.get("quick_candidate_dbm") if task.get("mode") == "quick" else task.get("confirmed_threshold_dbm")
                from .cn0_history import timestamp
                start, finish = (timestamp(task.get(key)) for key in ("started_utc", "finished_utc"))
                duration = (finish - start).total_seconds() if start and finish else None
                values = (beijing_time(task.get("started_utc")),
                          ("MOCK · " if task.get("mock") else "") + MODES.get(task.get("mode"), "未知"),
                          state_text(task.get("status")), quantity(passed, "dBm"),
                          (task.get("phone") or {}).get("model") or "未知", quantity(duration, "s", 1), str(directory))
                for column, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    item.setToolTip(f"{task['run_id']}\\n{directory}")
                    self.history.setItem(row, column, item)
            if self.entries:
                row = next((i for i, (_, task) in enumerate(self.entries) if task["run_id"] == preferred), 0)
                self.history.selectRow(row)
        self.select_history()

    def open_report_attachment(self, url):
        selection = self.selected()
        if selection is None:
            return
        # Allow only known local report attachments, including archived screenshots.
        directory, task = selection
        root = directory.resolve()
        if url.isRelative():
            url = QUrl.fromLocalFile(str(root / url.toString()))
        if url.isLocalFile():
            path = Path(url.toLocalFile()).resolve()
            if not path.is_file():
                return
            if path.parent == root and path.name in {"report.csv", "task.json"}:
                self.open_path(path)
            elif path.parent == root / "screenshots" and path.suffix == ".png":
                references = {screenshot_path(row) for level in task["levels"]
                              for row in level.get("attempts", [])}
                if path.relative_to(root).as_posix() in references:
                    self.open_path(path)

    def show_history_cn0(self, *_):
        if self.report_tabs.currentWidget() is not self.history_cn0:
            return
        selection = self.selected()
        if selection is None:
            self.history_cn0.clear()
        else:
            path = selection[0] / "task.json"
            if self.history_cn0.path != path:
                self.history_cn0.load(path, selection[1])

    def select_history(self, *_):
        selection = self.selected()
        self.history_cn0.clear()
        self.report = None
        self.history_attempts.setRowCount(0)
        self.report_preview.clear()
        self.report_preview.setHtml("<p>选择左侧历史记录查看报告。</p>")
        self.history_summary.setText("暂无运行记录" if not self.entries else "选择一条运行查看试验和报告")
        if selection is not None:
            directory, task = selection
            candidate = directory / "report.html"
            self.report = candidate if candidate.is_file() else None
            self.render_history_preview(directory, task)
            attempts = [item for level in task["levels"] for item in level.get("attempts", [])]
            self.history_attempts.setRowCount(len(attempts))
            for row, item in enumerate(attempts):
                values = (quantity(item.get("number")), quantity(item.get("power_dbm")),
                          quantity(item.get("ttff_s"), digits=3), quantity(item.get("horizontal_error_m"), digits=2),
                          quantity(item.get("used_in_fix")), item.get("status", "—"), reason_text(item.get("reason")),
                          cn0_display(item.get("raw")), quantity(item.get("elapsed_s"), digits=1), beijing_time(item.get("utc")))
                for column, value in enumerate(values):
                    numeric = (item.get("number"), item.get("power_dbm"), item.get("ttff_s"),
                               item.get("horizontal_error_m"), item.get("used_in_fix"))
                    cell = NumericItem(value, numeric[column] if column < len(numeric) else None)
                    if column == 0:
                        cell.setData(Qt.ItemDataRole.UserRole, item)
                    if column == 5:
                        color_item(self.history_attempts, cell, value)
                    cell.setToolTip(cn0_display(item.get("raw"), detailed=True) if column == 7 else value)
                    self.history_attempts.setItem(row, column, cell)
                self.history_attempts.setItem(row, 10, screenshot_cell(item))
            tally = {status: sum(row.get("status") == status for row in attempts) for status in ("PASS", "FAIL", "INVALID")}
            self.history_summary.setText(f"{state_text(task.get('status'))} · {reason_text(task.get('reason'))} · "
                                         f"有效 {tally['PASS']+tally['FAIL']} · PASS {tally['PASS']} / FAIL {tally['FAIL']} / INVALID {tally['INVALID']}\n"
                                         f"最弱已通过 {quantity(task.get('weakest_tested_pass_dbm'), 'dBm')} · "
                                         f"正式确认 {quantity(task.get('confirmed_threshold_dbm'), 'dBm')}")
        self.history_result_controls.apply()
        self.update_statistics()
        self.show_history_cn0()
        self.set_busy(False)

    def render_history_preview(self, directory, task, keep_position=False):
        scrollbar = self.report_preview.verticalScrollBar()
        previous = scrollbar.value() if keep_position else 0
        theme = current_theme(self)
        try:
            html = render_stage45_html(task, preview=True)
            for source, target in (("#17283e", theme.text), ("#e6eef7", theme.layer), ("#eef2f7", theme.surface),
                                   ("#f2f6fb", theme.layer), ("#142941", theme.header), ("#607185", theme.muted),
                                   ("color:#fff", f"color:{theme.text}")):
                html = html.replace(source, target)
            self.report_preview.setHtml(html)
            self.report_preview.document().setBaseUrl(QUrl.fromLocalFile(str(directory) + "/"))
            scrollbar.setValue(previous)
        except (ValueError, KeyError, TypeError):
            self.report_preview.setPlainText("报告无法预览，可查看试验明细或打开数据目录。")

    def start_run(self):
        self.tabs.setCurrentWidget(self.stage45_page)
        self.stage45_page.start_formal()

    def stop_run(self):
        if self.stage45_page.worker is not None:
            self.stage45_page.stop()
        elif self.debug_page.worker is not None:
            self.debug_page.stop()
        elif self.gss_page.worker is not None or self.gss_page.rf_active:
            self.gss_page.safe_stop()

    def open_path(self, path):
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve()))):
            self.history_summary.setText(f"无法用系统默认程序打开 · {path}")

    def show_report(self):
        selection = self.selected()
        if selection is not None:
            try:
                self.report = write_stage45_html(*selection)
                self.open_path(self.report)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                self.history_summary.setText("无法生成新版 HTML 报告：" + str(exc))

    def show_folder(self):
        selection = self.selected()
        if selection is not None:
            self.open_path(selection[0])

    def closeEvent(self, event):
        self.appearance.setValue("geometry", self.saveGeometry())
        self.closing = True
        if self.debug_page.worker is not None:
            self.debug_page.worker.stop.set()
            event.ignore()
        elif self.stage45_page.worker is not None:
            self.stage45_page.stop()
            event.ignore()
        elif self.gss_page.worker is not None:
            event.ignore()
        elif self.history_scan is not None:
            self.history_scan.requestInterruption()
            event.ignore()
        elif self.stage45_page.ephemeris_reader is not None:
            event.ignore()
        elif self.adb_monitor.isRunning():
            self.adb_monitor.stop.set()
            event.ignore()
        else:
            event.accept()


def launch():
    load_dotenv()
    app = QApplication([])
    app.setStyle("Fusion")
    app.setApplicationVersion(__version__)
    window = MainWindow(os.environ.get("GNSS_RESULTS_DIR", "results"))
    window.show()
    return app.exec()
