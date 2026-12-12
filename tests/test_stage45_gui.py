from time import monotonic, sleep
from datetime import datetime, timedelta, timezone
import re

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QHeaderView, QScrollArea, QSplitter, QTableWidget

from desktop.adb import AdbDevice, AdbSnapshot
from desktop.app import MainWindow
from test_app import app, wait_for


def test_workbench_runs_quick_then_fixed_and_persists_parameters(tmp_path, monkeypatch, app):
    monkeypatch.setattr("desktop.app.monitor_devices", lambda publish, stop, *_: (
        publish(AdbSnapshot()), stop.wait()))
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "settings"))
    # Explicitly seed unconfigured values: QSettings can retain an earlier
    # test's settings in the same process even after setPath.
    settings = QSettings(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                         "GNSS-Sensitivity", "Workflow-v0.2")
    settings.setValue("host", "")
    settings.setValue("ephemeris_path", "")
    settings.setValue("folder", str(tmp_path / "output"))
    settings.setValue("report_roots", [])
    settings.setValue("search_precision", "0.5")
    # Reproduce the v0.3 persisted layout: error first, narrow sequence,
    # and the average column consuming the remaining width.
    legacy = QTableWidget(0, 13)
    legacy_header = legacy.horizontalHeader()
    legacy_header.moveSection(3, 0)
    legacy.setColumnWidth(0, 42)
    legacy_header.setStretchLastSection(True)
    settings.setValue("v030/workbench_columns", legacy_header.saveState())
    legacy.setColumnHidden(9, True)
    legacy_header.moveSection(legacy_header.visualIndex(10), 3)
    settings.setValue("v040/workbench_columns", legacy_header.saveState())
    settings.remove("v040/workbench_columns_cn0")
    settings.sync()
    window = MainWindow(tmp_path / "runs")
    window.mode.setCurrentIndex(1)
    page = window.stage45_page

    def wait_for_worker():
        limit = monotonic() + 12
        while page.worker is not None and monotonic() < limit:
            app.processEvents()
            sleep(0.01)
        assert page.worker is None

    try:
        # 1366×768 at 150% scale, with room for Windows chrome and taskbar.
        window.resize(900, 470)
        window.show()
        app.processEvents()
        assert window.tabs.currentWidget() is page
        assert window.height() == 470
        assert page.findChildren(QSplitter) == [page.workspace_splitter]
        assert page.workspace_splitter.orientation() == Qt.Orientation.Vertical
        assert page.config_view.isVisible() and page.page_view.isVisible()
        assert page.workspace_splitter.widget(0) is page.config_view
        assert page.config_view.width() == page.workspace_splitter.widget(1).width()
        assert page.environment_dialog.isAncestorOf(window.mode)
        assert window.stop.isVisible() and not window.stop.isEnabled()
        page.parameters_toggle.click()
        app.processEvents()
        assert not page.config_view.isVisible() and page.run_kind.isVisible()
        assert page.attempts.isVisible() and window.stop.isVisible()
        page.parameters_toggle.click()
        app.processEvents()
        assert page.config_view.isVisible()
        page.result_focus.click()
        app.processEvents()
        assert not page.environment_card.isVisible()
        assert not page.config_view.isVisible() and not page.report_bar.isVisible()
        assert page.attempts.isVisible() and window.stop.isVisible()
        page.result_focus.click()
        app.processEvents()
        assert page.environment_card.isVisible() and page.config_view.isVisible()
        assert page.report_bar.isVisible()
        assert all("CMW" not in window.tabs.tabText(i) for i in range(window.tabs.count()))
        assert not page.environment_dialog.isVisible() and not page.advanced_dialog.isVisible()
        assert page.attempts.isVisible()
        page.environment_toggle.click()
        app.processEvents()
        assert page.environment_dialog.isVisible()
        page.environment_dialog.accept()
        page.advanced_toggle.click()
        app.processEvents()
        assert page.advanced_dialog.isVisible()
        page.advanced_dialog.accept()
        page.test_tabs.setCurrentIndex(1)
        page.mode.setCurrentIndex(1)
        assert page.search_settings.isVisible()
        assert "min" not in page.fields and "max" not in page.fields
        assert page.fields["search_precision"].text() == "0.5"
        page.fields["search_precision"].setText("0.25")
        page.fields["search_precision"].editingFinished.emit()
        assert page.settings.value("search_precision") == "0.25"
        page.mode.setCurrentIndex(0)
        page.test_tabs.setCurrentIndex(0)
        app.processEvents()
        assert page.quick_stop.isVisible()
        assert page.attempts.height() >= 65
        assert page.attempts.isColumnHidden(7)
        assert not page.attempts.isColumnHidden(9)
        assert not page.attempts.isColumnHidden(11)
        assert page.attempts.isColumnHidden(12)
        page.attempts.setColumnHidden(7, False)
        assert page.attempts.columnWidth(7) >= 180
        assert page.attempts.columnWidth(8) >= max(165, page.attempts.fontMetrics().horizontalAdvance("2026-12-08 09:30:15") + 24)
        assert page.attempts.columnWidth(9) >= 280
        page.attempts.setColumnHidden(7, True)
        header = page.attempts.horizontalHeader()
        assert header.visualIndex(0) == 0
        assert header.logicalIndex(0) == 0
        assert page.attempts.horizontalHeaderItem(0).text() == "序号"
        assert not page.attempts.isColumnHidden(0)
        assert not header.isFirstSectionMovable()
        assert header.visualIndex(10) == header.visualIndex(5) + 1
        assert page.elapsed.x() < page.trial_elapsed.x() < page.power_label.x()
        assert page.power_label.objectName() == "currentTestPower"
        assert page.power_label.fontMetrics().height() > page.trial_elapsed.fontMetrics().height()
        for column in (0, 1, 2, 3, 4, 5, 6, 9, 10):
            title = page.attempts.horizontalHeaderItem(column).text()
            assert page.attempts.columnWidth(column) >= header.fontMetrics().horizontalAdvance(title) + 32
        assert page.attempts.columnWidth(0) >= 64
        assert not header.stretchLastSection()
        assert header.sectionResizeMode(12) == QHeaderView.ResizeMode.Interactive
        cn0_width = page.attempts.columnWidth(9)
        window.resize(1500, 700)
        app.processEvents()
        assert page.attempts.columnWidth(9) == cn0_width
        assert page.attempts.isColumnHidden(12)
        assert header.visualIndex(0) == 0
        assert page.workspace_splitter.orientation() == Qt.Orientation.Vertical
        assert page.config_view.width() == page.workspace_splitter.widget(1).width()
        window.resize(900, 470)
        app.processEvents()
        page.config_view.ensureWidgetVisible(page.quick_stop, 0, 0)
        assert page.config_view.viewport().rect().contains(page.quick_stop.mapTo(page.config_view.viewport(), page.quick_stop.rect().bottomRight()))
        page.fields["folder"].setText(str(tmp_path / "output"))
        quick_button = next(button for button in page.quick_actions if button.text() == "开始快速测试")
        page.fields["target"].setText("invalid")
        quick_button.click()
        assert page.worker is None
        assert "未启动" in page.quick_status.text()
        assert page.quick_status.isVisible()
        assert any(level == "ERROR" for level, _ in page.logs)
        page.fields["target"].setText("-121")
        assert page.step.isEditable() and page.count.isEditable()
        page.quick_sweep.setChecked(True)
        assert not page.quick_single.isChecked()
        page.quick_single.setChecked(True)
        assert not page.quick_sweep.isChecked()
        page.quick_single.setChecked(False)
        assert page.quick_sweep.isChecked()
        page.quick_single.setChecked(True)
        page.step.setEditText("1.5")
        assert page.step.currentText() == "1.5"
        assert page.quick_stop.text() == "停止快速测试"
        assert not page.quick_stop.isEnabled()
        assert {page.step.itemText(i) for i in range(page.step.count())} == {"5", "2", "1", "0.5"}
        page.count.setEditText("3")
        quick_button.click()
        assert page.worker is not None
        assert "已启动" in page.quick_status.text()
        assert not page.environment_dialog.isVisible() and not page.advanced_dialog.isVisible()
        assert page.attempts.isVisible()
        original = page.worker
        assert not page.formal.isEnabled()
        assert page.quick_stop.isEnabled()
        assert not page.config_view.isVisible()
        assert page.run_stop.isVisible() and page.run_stop.isEnabled()
        assert window.stop.isVisible() and window.stop.isEnabled()
        page.parameters_toggle.click()
        assert not quick_button.isEnabled()
        page.parameters_toggle.click()
        assert not page.config_view.isVisible()
        page.begin("fixed")
        assert page.worker is original
        assert "已有操作正在运行" in page.quick_status.text()
        wait_for_worker()
        assert not page.quick_stop.isEnabled()
        assert page.config_view.isVisible() and not page.run_stop.isVisible()
        assert page.attempts.rowCount() == 3 and "PASS 3" in page.counts.text()
        assert page.quick_status.text() == page.status.text()
        assert page.fields["start"].text() == "-121"
        report = page.report
        assert report.is_file()
        page.step.setCurrentText("5")
        page.adjust(1)
        wait_for_worker()
        assert page.current_power == -116
        page.adjust(-1)
        wait_for_worker()
        assert page.current_power == -121
        page.start_formal()
        wait_for_worker()
        assert page.attempts.rowCount() == 19 and page.progress.value() == 19
        assert page.attempts.item(0, 0).text() == "1"
        assert page.attempts.item(0, 3).text() == "9.00"
        assert page.attempts.horizontalHeaderItem(10).text() == "本次用时 s"
        assert float(page.attempts.item(0, 10).text()) >= 0
        assert page.trial_elapsed.text() == f"本次用时 {page.attempts.item(18, 10).text()} s（已结束）"
        assert page.elapsed.text().startswith("总用时 ")
        assert page.attempts.horizontalHeaderItem(8).text() == "北京时间"
        assert page.attempts.horizontalHeaderItem(9).text() == "C/N₀ (dB-Hz) ↓"
        assert not page.attempts.isColumnHidden(9)
        assert "-121" in page.power_label.text() and "dBm" in page.power_label.text()
        cn0 = page.attempts.item(0, 9)
        values = [float(v) for v in cn0.text().split(" / ")]
        assert len(values) == 8 and values == sorted(values, reverse=True)
        assert page.attempts.columnWidth(9) >= page.attempts.fontMetrics().horizontalAdvance(cn0.text()) + 24
        assert "G01" in cn0.toolTip() and "MOCK" in cn0.toolTip()
        timestamp = page.attempts.item(0, 8)
        assert timestamp.toolTip().endswith("+00:00")
        expected = datetime.fromisoformat(timestamp.toolTip()).astimezone(timezone(timedelta(hours=8)))
        assert timestamp.text() == expected.strftime("%Y-%m-%d %H:%M:%S")
        assert "固定功率测试完成" in page.status.text()
        assert "已完成" in window.state.text()
        assert report != page.report and report.is_file() and page.report.is_file()
        window.tabs.setCurrentWidget(window.history_page)
        wait_for(app, lambda: window.history.rowCount() == 2)
        assert window.history.rowCount() == 2
        assert re.fullmatch(r'\d{4}-\d{2}-\d{2}', page.report.parent.parent.name)
        assert 'GNSS 灵敏度测试' in window.report_preview.toPlainText()
        assert window.history_attempts.rowCount() == 19
        assert window.history_attempts.item(0, 8).text() == page.attempts.item(0, 10).text()
        assert window.history_attempts.item(0, 9).text() == page.attempts.item(0, 8).text()
        assert "卫星明细" in window.report_preview.toPlainText()
        assert "G01" in window.report_preview.toPlainText()
        assert window.report == page.report.resolve()
        assert window.open_report.isEnabled()
        assert window.open_folder.isEnabled()
        window.history.selectRow(1)
        assert window.report == report.resolve()
        assert window.history_attempts.rowCount() == 3
        assert '快速试验' in window.report_preview.toPlainText()
        window.history_mode.setCurrentIndex(window.history_mode.findData('fixed'))
        assert window.history.rowCount() == 1
        assert window.history_attempts.rowCount() == 19
        window.history_mode.setCurrentIndex(0)
        assert window.history.rowCount() == 2
        assert str((tmp_path / 'output').resolve()) in page.settings.value('report_roots')
        page.settings.sync()
        settings = QSettings(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                             "GNSS-Sensitivity", "Workflow-v0.2")
        assert settings.value("folder") == str(tmp_path / "output")
        assert settings.value("start") == "-121"
    finally:
        page.stop()
        wait_for_worker()
        window.close()
        deadline = monotonic() + 5
        while window.adb_monitor.isRunning() and monotonic() < deadline:
            app.processEvents()
            sleep(.01)


def test_environment_uses_live_scenario_and_explicit_evidence(tmp_path, monkeypatch, app):
    monkeypatch.setattr("desktop.app.monitor_devices", lambda publish, stop, *_: (
        publish(AdbSnapshot()), stop.wait()))
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "settings"))
    settings = QSettings(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                         "GNSS-Sensitivity", "Workflow-v0.2")
    settings.setValue("scenario", "stale scenario")
    settings.sync()
    window = MainWindow(tmp_path / "runs")
    page = window.stage45_page
    try:
        assert page.fields["scenario"].isReadOnly()
        assert page.fields["scenario"].text() == ""
        assert page.fields["ephemeris_path"].isReadOnly()
        assert page.ephemeris_refresh.text() == "刷新星历"
        assert page.check_button.text() == "环境检查"
        assert page.advanced.isAncestorOf(page.fields["lat"])
        assert page.fields["lat"].maximumWidth() == 135
        assert page.fields["host"].maximumWidth() == 230
        assert "cold" not in page.fields
        assert not page.settings.contains("cold")
        assert "18765" not in page.phone_status.text()
        page.on_update("GSS", {"identity": "GSS7000", "scenario": ' "GPS static" ',
                               "state": 5, "checked_utc": "2026-12-07T00:00:00+00:00"})
        assert page.fields["scenario"].text() == "GPS static"
        assert "运行中" in page.gss_status.text()
        assert "GPS static" in page.environment_toggle.toolTip()
        assert any("当前仪表场景：GPS static" in line for _, line in page.logs)
        assert "连接检查 UTC" in page.check_time.text()
        assert page.time_sync_button.text() == "立即对齐时间"
        assert page.auto_time_sync.isChecked()
        page.on_update("PHONE", {"model": "test", "android_version": "15", "app_version": "0.1.0",
                                 "ready": True, "cellular_default_network": True, "wifi_connected": False})
        assert "Android 15" in page.phone_status.text()
        assert "采集服务已就绪" in page.phone_status.text()
        assert "LTE 制式待人工确认" in page.phone_status.text()
        page.on_update("PHONE_ERROR", "test error")
        assert "采集服务检查失败" in page.phone_status.text()
        assert "LTE 制式待人工确认" not in page.phone_status.text()
        assert page.phone_snapshot is None
        page.confirmed.setChecked(True)
        page.fields["time"].setText("2026-12-07 00:00:00")
        assert not page.confirmed.isChecked()
        assert page.fields["scenario"].text() == "GPS static"
        page.fields["host"].setText("example.invalid")
        assert page.fields["scenario"].text() == ""
        assert not page.established
    finally:
        window.close()
        deadline = monotonic() + 5
        while window.adb_monitor.isRunning() and monotonic() < deadline:
            app.processEvents()
            sleep(.01)


def test_environment_checks_independently_when_gss_fails(tmp_path, monkeypatch, app):
    from desktop.stage45_gui import WorkflowWorker

    def fail(*args, **kwargs):
        raise OSError("GSS offline")

    monkeypatch.setattr("desktop.stage45_gui.run_operation", fail)
    monkeypatch.setattr("desktop.stage45_gui.inspect_ephemeris", lambda path: {"validity": "COVERED", "status": "GPS_EPOCHS_READ"})
    worker = WorkflowWorker("check", {"host": "test", "port": "15650", "ephemeris_path": "fixed.rnx"},
                            False, object(), "adb", tmp_path, None)
    monkeypatch.setattr(worker, "probe_phone", lambda: {"ready": True, "active_attempt": None,
                         "cellular_default_network": True, "wifi_connected": False})
    updates = []
    completed = []
    worker.update.connect(lambda kind, data: updates.append(kind))
    worker.completed.connect(completed.append)
    worker.run()
    assert "GSS_ERROR" in updates and "EPHEMERIS" in updates
    assert completed == [{"status": "CHECKED", "ready": False, "gss_ready": False,
                          "phone_ready": True, "ephemeris_ready": True, "ephemeris_readable": True}]
    worker.usb = None
    worker.run()
    assert completed[-1]["phone_ready"] is False
    assert completed[-1]["ephemeris_ready"] is True


def test_readable_ephemeris_warning_does_not_become_automatic_pass(tmp_path, monkeypatch, app):
    from types import SimpleNamespace
    monkeypatch.setattr("desktop.app.monitor_devices", lambda publish, stop, *_: (
        publish(AdbSnapshot()), stop.wait()))
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "settings"))
    window = MainWindow(tmp_path / "runs")
    page = window.stage45_page
    try:
        page.worker = SimpleNamespace(usb=None, plan=None)
        page.complete({"status": "CHECKED", "ready": False, "gss_ready": True,
                       "phone_ready": True, "ephemeris_ready": False, "ephemeris_readable": True})
        assert page.established
        assert "有警告" in page.environment_status.text()
        assert "2项通过" in page.environment_status.text()
        assert "星历" in page.environment_summary.text()
        assert "仪表：通过　手机：通过　星历：警告" in page.ephemeris_summary_label.text()
        assert not page.confirmed.isChecked()
        page.phone_snapshot = {"ready": True, "cellular_default_network": False, "wifi_connected": True}
        page.complete({"status": "CHECKED", "ready": False, "gss_ready": True,
                       "phone_ready": False, "ephemeris_ready": True, "ephemeris_readable": True})
        assert not page.established
        assert "手机" in page.environment_summary.text()
        assert "手机：未通过" in page.ephemeris_summary_label.text()
        assert "/" not in page.ephemeris_summary_label.text()
        assert "/" not in page.environment_status.text()
        assert "蜂窝网络不是默认网络" in page.environment_check_detail.text()
        assert "Wi-Fi 已连接" in page.status.text()
        page.invalidate()
        assert page.environment_checks is None
    finally:
        page.worker = None
        window.close()
        deadline = monotonic() + 5
        while window.adb_monitor.isRunning() and monotonic() < deadline:
            app.processEvents()
            sleep(.01)


def test_configured_environment_settings_stay_in_dialog(tmp_path, monkeypatch, app):
    monkeypatch.setattr("desktop.app.monitor_devices", lambda publish, stop, *_: (
        publish(AdbSnapshot()), stop.wait()))
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "settings"))
    settings = QSettings(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                         "GNSS-Sensitivity", "Workflow-v0.2")
    settings.setValue("host", "192.168.1.10")
    settings.setValue("ephemeris_path", str(tmp_path / "latest_gps.nav"))
    settings.sync()
    window = MainWindow(tmp_path / "runs")
    page = window.stage45_page
    try:
        assert not page.environment_dialog.isVisible()
        assert not page.advanced_dialog.isVisible()
        assert page.fields["host"].text() == "192.168.1.10"
        assert page.fields["ephemeris_path"].text().endswith("latest_gps.nav")
        window.show()
        page.environment_toggle.click()
        assert page.environment_dialog.isVisible()
        page.environment_dialog.accept()
        assert not page.environment_dialog.isVisible()
        assert page.fields["host"].text() == "192.168.1.10"
    finally:
        window.close()
        deadline = monotonic() + 5
        while window.adb_monitor.isRunning() and monotonic() < deadline:
            app.processEvents()
            sleep(.01)



def test_real_quick_failure_stop_and_restart_without_configuration_popup(tmp_path, monkeypatch, app):
    from threading import Event
    from desktop.stage45_gui import WorkflowWorker

    monkeypatch.setattr("desktop.app.monitor_devices", lambda publish, stop, *_: stop.wait())
    data = {"status": "GPS_EPOCHS_READ", "validity": "COVERED", "gps_prns": 8,
            "valid_gps_prns": 8, "file": "fixed.nav", "size_bytes": 10, "mtime_ns": 1}
    monkeypatch.setattr("desktop.stage45_gui.inspect_ephemeris", lambda path: dict(data))
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "settings"))
    settings = QSettings(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                         "GNSS-Sensitivity", "Workflow-v0.2")
    settings.clear()
    settings.sync()
    release = Event()
    calls = []

    def run(self):
        calls.append(self.action)
        if self.action == "quick":
            self.update.emit("ATTEMPT", {"status": "FAIL", "reason": "TIMEOUT", "number": 1,
                                         "power_dbm": -120, "utc": "2026-12-08T00:00:00+00:00"})
            while not release.wait(.02) and not self.cancel.is_set():
                pass
            self.completed.emit({"status": "STOPPED" if self.cancel.is_set() else "PAUSED",
                                 "reason": "USER_STOP" if self.cancel.is_set() else "INVALID_LIMIT"})

    monkeypatch.setattr(WorkflowWorker, "run", run)
    window = MainWindow(tmp_path / "runs")
    page = window.stage45_page
    try:
        window.show()
        device = AdbDevice("TEST", 10, model="test")
        window.adb_monitor.publish(AdbSnapshot((device,)))
        wait_for(app, lambda: window.serial.currentData() == device)
        for key, value in {"host": "test", "ephemeris_path": "fixed.nav", "lat": "0", "lon": "0",
                           "measured": "-120", "reference": "0", "low": "-140", "high": "-110",
                           "calibration": "test", "plane": "test", "folder": str(tmp_path / "output")}.items():
            page.fields[key].setText(value)
        page.fields["scenario"].setText("GPS static")
        wait_for(app, lambda: page.ephemeris_reader is None)
        page.established = True
        page.checked_device = device
        page.phone_checked_device = device
        page.confirmed.setChecked(True)
        page.quick_sweep.setChecked(True)
        quick = next(b for b in page.quick_actions if b.text() == "开始快速测试")
        assert page.confirmed.isVisible()
        assert "quick_min" not in page.fields
        quick.click()
        wait_for(app, lambda: page.attempts.rowCount() == 1)
        assert "dBm" in page.power_label.text()
        assert "第 1 轮" not in page.status.text()
        assert "第 1 轮" not in window.state.text()
        assert page.quick_stop.isEnabled() and not quick.isEnabled()
        assert page.worker.plan.quick_minimum_dbm == -140
        assert page.worker.plan.quick_maximum_dbm == -110
        release.set()
        wait_for(app, lambda: page.worker is None)
        assert quick.isEnabled() and not page.quick_stop.isEnabled()
        assert page.established and page.confirmed.isChecked()
        assert not page.environment_dialog.isVisible()
        release.clear()
        quick.click()
        wait_for(app, lambda: len(calls) == 2 and page.attempts.rowCount() == 1)
        assert page.quick_stop.isEnabled() and not quick.isEnabled()
        assert not page.config_view.isVisible()
        page.result_focus.click()
        app.processEvents()
        assert page.run_stop.isVisible() and window.stop.isEnabled()
        page.run_stop.click()
        assert not page.run_stop.isEnabled() and not window.stop.isEnabled()
        wait_for(app, lambda: page.worker is None)
        assert page.results_focused and not page.config_view.isVisible()
        page.result_focus.click()
        app.processEvents()
        assert page.config_view.isVisible()
        assert quick.isEnabled() and not page.quick_stop.isEnabled()
        assert page.established and page.confirmed.isChecked()
        # Model metadata refresh is not a new USB transport.
        window.adb_monitor.publish(AdbSnapshot((AdbDevice("TEST", 10, model="renamed"),)))
        wait_for(app, lambda: window.serial.currentData().model == "renamed")
        assert page.established and page.confirmed.isChecked()
        # Real environment invalidation remains effective, but must not cause modal loops.
        page.confirmed.setChecked(False)
        quick.click()
        assert page.worker is None
        assert "现场条件已确认" in page.status.text()
        assert not page.environment_dialog.isVisible()
        page.confirmed.setChecked(True)
        release.set()
        quick.click()
        wait_for(app, lambda: len(calls) == 3 and page.worker is None)
    finally:
        release.set()
        page.stop()
        wait_for(app, lambda: page.worker is None)
        window.close()
        wait_for(app, lambda: not window.adb_monitor.isRunning())



def test_trial_timer_resets_and_freezes(tmp_path, monkeypatch, app):
    from types import SimpleNamespace
    monkeypatch.setattr("desktop.app.monitor_devices", lambda publish, stop, *_: stop.wait())
    window = MainWindow(tmp_path / "runs")
    page = window.stage45_page
    now = [100.0]
    monkeypatch.setattr("desktop.stage45_gui.monotonic", lambda: now[0])
    try:
        page.started = 90.0
        page.trial_started = 95.0
        page.refresh_clock()
        assert page.elapsed.text() == "总用时 10 s"
        assert page.trial_elapsed.text() == "本次用时 5.0 s"
        page.trial_started = None
        page.trial_elapsed.setText("本次用时 5.2 s（已结束）")
        now[0] = 103.0
        page.refresh_clock()
        assert page.elapsed.text() == "总用时 13 s"
        assert page.trial_elapsed.text() == "本次用时 5.2 s（已结束）"
        page.trial_started = now[0]
        page.refresh_clock()
        assert page.trial_elapsed.text() == "本次用时 0.0 s"
    finally:
        window.close()
        wait_for(app, lambda: not window.adb_monitor.isRunning())


def test_quick_plan_uses_calibration_not_legacy_manual_floor():
    from desktop.stage45_gui import build_plan
    values = {"target": "-145", "start": "-120", "lat": "0", "lon": "0",
              "scenario": "GPS static", "calibration": "test", "quick_sweep": True,
              "low": "-180", "high": "-100", "step": "5", "count": "1",
              "observation": "30", "settle": "0", "timeout": "7200",
              "consecutive": "3", "invalid": "8",
              "quick_min": "-160", "quick_floor": "-160", "quick_ceiling": "-110"}
    result = build_plan("quick", values)
    assert result.power_dbm == -145
    assert result.quick_minimum_dbm == -180
    assert result.quick_maximum_dbm == -100
    mock = build_plan("quick", values, mock=True)
    assert mock.quick_minimum_dbm == -200
    assert mock.quick_maximum_dbm == -110
    values["target"] = "-181"
    import pytest
    with pytest.raises(ValueError):
        build_plan("quick", values)


def test_formal_plan_uses_calibration_not_legacy_search_limits():
    from desktop.stage45_gui import build_plan
    import pytest
    values = {"target": "-145", "start": "-162", "lat": "0", "lon": "0",
              "scenario": "GPS static", "calibration": "test",
              "low": "-180", "high": "-100", "step": "5", "count": "1",
              "observation": "30", "settle": "0", "timeout": "7200",
              "consecutive": "3", "invalid": "8", "levels": "25",
              "search_precision": "0.5", "min": "-160", "max": "-140"}
    result = build_plan("search", values)
    assert result.power_dbm == -162
    assert (result.minimum_dbm, result.maximum_dbm) == (-180, -100)
    assert result.maximum_levels == 25 and result.search_precision_db == 0.5
    mock = build_plan("search", values, mock=True)
    assert (mock.minimum_dbm, mock.maximum_dbm) == (-200, -110)
    values["start"] = "-181"
    with pytest.raises(ValueError):
        build_plan("search", values)


def test_observation_default_and_legacy_migration(tmp_path):
    from desktop.stage45_gui import ADV, migrate_observation_setting
    assert ADV["observation"][1] == "30"
    fresh = QSettings(str(tmp_path / "fresh.ini"), QSettings.Format.IniFormat)
    migrate_observation_setting(fresh)
    assert not fresh.contains("observation")
    assert fresh.value("observation", ADV["observation"][1]) == "30"
    for value in ("180", "180.0", "30", "90", "60"):
        settings = QSettings(str(tmp_path / (value + ".ini")), QSettings.Format.IniFormat)
        settings.setValue("observation", value)
        migrate_observation_setting(settings)
        assert str(settings.value("observation")) == ("60" if float(value) == 180 else value)
        # The operator can deliberately choose a longer observation afterward.
        settings.setValue("observation", "180")
        migrate_observation_setting(settings)
        assert str(settings.value("observation")) == "180"


def test_quick_single_overrides_search_and_accepts_custom_count_step():
    from desktop.stage45_gui import build_plan
    import pytest
    values = {"target": "-147", "start": "-120", "lat": "0", "lon": "0",
              "scenario": "GPS static", "calibration": "test", "quick_sweep": True,
              "quick_single": True, "low": "-180", "high": "-100", "step": "1.5", "count": "7",
              "observation": "30", "settle": "0", "timeout": "7200",
              "consecutive": "3", "invalid": "8", "levels": "25"}
    single = build_plan("quick", values)
    assert not single.quick_sweep and single.maximum_levels == 1
    assert single.power_dbm == -147 and single.quick_count == 7
    values["quick_single"] = False
    sweep = build_plan("quick", values)
    assert sweep.quick_sweep and sweep.quick_step_db == 1.5
    assert sweep.quick_count == 7 and sweep.maximum_levels == 200
    for invalid in ("0", "-1", "1.5", "abc", "1001"):
        with pytest.raises(ValueError):
            build_plan("quick", dict(values, count=invalid))
    for invalid in ("0", "-1", "nan", "inf", "abc", "0.00001"):
        with pytest.raises(ValueError):
            build_plan("quick", dict(values, step=invalid))
    # Unused quick inputs cannot prevent a formal test.
    assert build_plan("fixed", dict(values, count="bad", step="bad")).mode == "fixed"


def test_saved_workbench_screenshot_visibility_migrates_and_opens(tmp_path, monkeypatch, app):
    from types import SimpleNamespace
    monkeypatch.setattr("desktop.app.monitor_devices", lambda publish, stop, *_: stop.wait())
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "settings"))
    settings = QSettings(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                         "GNSS-Sensitivity", "Workflow-v0.2")
    key = "v040/workbench_columns_cn0"
    settings.remove(key)
    legacy = QTableWidget(0, 13)
    header = legacy.horizontalHeader()
    header.moveSection(10, 6)
    header.moveSection(11, 8)
    for column in (7, 11, 12):
        legacy.setColumnHidden(column, True)
    legacy.setColumnWidth(1, 145)
    settings.setValue(key, header.saveState())
    settings.setValue(key + "/follow", False)
    settings.sync()
    window = MainWindow(tmp_path / "runs")
    page = window.stage45_page
    try:
        assert not page.attempts.isColumnHidden(11)
        assert not page.attempts.isColumnHidden(9)
        assert page.attempts.isColumnHidden(12)
        assert page.attempts.columnWidth(1) >= 145
        assert not page.result_controls.follow.isChecked()
        assert page.settings.value(key + "/screenshot_visible_migrated", False, type=bool)
        page.output = tmp_path / "task"
        relative = "screenshots/20261212_B001_T001_-148dBm_FAIL.png"
        image = page.output / relative
        image.parent.mkdir(parents=True)
        # Local attachment fixture, not a real phone screenshot.
        image.write_bytes(b"test fixture")
        opened = []
        monkeypatch.setattr(page, "open_path", opened.append)
        page.worker = SimpleNamespace(action="fixed", plan=None)
        page.on_update("ATTEMPT", {"number": 1, "power_dbm": -148, "status": "FAIL",
                                  "reason": "TTFF", "failure_screenshot": {
                                      "status": "SAVED", "path": relative}})
        page.on_update("ATTEMPT", {"number": 2, "power_dbm": -148, "status": "INVALID",
                                  "failure_screenshot": {"status": "ERROR", "reason": "ADB timeout"}})
        assert page.attempts.item(0, 11).text() == "查看截图"
        assert page.attempts.item(1, 11).text() == "截图失败"
        assert page.attempts.item(1, 11).toolTip() == "ADB timeout"
        page.attempts.cellClicked.emit(0, 11)
        assert opened == [image.resolve()]
    finally:
        page.worker = None
        window.close()
        wait_for(app, lambda: not window.adb_monitor.isRunning())
