import os
from dataclasses import asdict
from queue import Empty, Queue
from threading import get_ident
from time import monotonic, sleep

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QFrame
from desktop.adb import AdbDevice, AdbSnapshot
from desktop.app import MainWindow
from desktop.core import RunConfig
from desktop.widgets import EvidenceDialog


def wait_for(app, predicate, timeout=15):
    end = monotonic() + timeout
    while not predicate():
        assert monotonic() < end
        app.processEvents()
        sleep(0.01)
    app.processEvents()


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def console(tmp_path, monkeypatch, app):
    snapshots = Queue()
    thread_ids = []

    def monitor(publish, stop, _adb):
        thread_ids.append(get_ident())
        while not stop.is_set():
            try:
                publish(snapshots.get(timeout=0.05))
            except Empty:
                continue

    monkeypatch.setattr("desktop.app.monitor_devices", monitor)
    window = MainWindow(tmp_path)
    window.show()
    try:
        snapshots.put(AdbSnapshot())
        wait_for(app, lambda: "未发现" in window.usb_status.text())
        assert thread_ids and thread_ids[0] != get_ident()
        yield window, snapshots.put
    finally:
        if window.worker is not None:
            window.stop_run()
            wait_for(app, lambda: window.worker is None)
        window.close()
        wait_for(app, lambda: not window.adb_monitor.isRunning() and not window.isVisible())


def test_real_only_and_manual_refresh(console):
    window, _ = console
    assert window.mode.count() == 2
    assert window.tabs.currentWidget() is window.stage45_page
    assert not window.mock_mode
    assert not window.start.isEnabled()
    assert window.findChild(QFrame, "topbar") is None
    assert window.stage45_page.environment_dialog.isAncestorOf(window.mode)
    assert window.navigation.isAncestorOf(window.theme_button)
    assert window.stop.isVisible()
    assert not window.serial.isVisible() and not window.manual_usb.isVisible()
    window.usb_indicator.click()
    assert window.tabs.currentWidget() is window.device_page
    assert window.serial.isVisible() and window.manual_usb.isVisible()
    assert window.search_usb.isVisible() and window.usb_status.isVisible()
    assert window.stop.isVisible()
    window.search_usb.click()
    assert window.adb_monitor.stop.refresh.is_set()
    window.tabs.setCurrentWidget(window.stage45_page)
    assert not window.serial.isVisible()
    window.mode.setCurrentIndex(1)
    assert window.banner.isVisible() and "MOCK" in window.banner.text()
    window.mode.setCurrentIndex(0)
    assert not window.banner.isVisible()


def test_usb_discovery_selection_and_hotplug(app, console):
    window, publish = console
    assert not window.start.isEnabled()
    assert window.serial.placeholderText() == "未发现 USB 设备"

    denied = AdbDevice("U", 1, "UNAUTHORIZED")
    offline = AdbDevice("O", 2, "OFFLINE")
    publish(AdbSnapshot((denied, offline)))
    wait_for(app, lambda: "unauthorized" in window.usb_status.text())
    assert "offline" in window.usb_status.text()
    assert window.serial.count() == 0 and not window.start.isEnabled()

    a = AdbDevice("A", 3, model="Model A")
    b = AdbDevice("B", 4)
    publish(AdbSnapshot((a, b)))
    wait_for(app, lambda: window.serial.count() == 2)
    assert window.serial.currentIndex() == -1 and not window.start.isEnabled()
    window.serial.setCurrentIndex(1)
    assert window.serial.currentData() == b and window.start.isEnabled()
    assert window.usb_indicator.text() == "USB：已连接"
    publish(AdbSnapshot((b, a)))
    wait_for(app, lambda: window.serial.itemData(0) == b)
    assert window.serial.currentData() == b

    publish(AdbSnapshot((a,)))
    wait_for(app, lambda: window.serial.count() == 1)
    assert window.serial.currentData() == a and window.start.isEnabled()
    assert window.serial.currentText() == "A · Model A"
    assert window.usb_indicator.text() == "USB：Model A"

    publish(AdbSnapshot(error="ADB USB 扫描失败：命令超时"))
    wait_for(app, lambda: "超时" in window.usb_status.text())
    assert not window.start.isEnabled()


def test_real_config_requires_device(console):
    window, _ = console
    assert not window.start.isEnabled()
    assert [button.text() for _, button in window.nav_buttons] == ["测试工作台", "手机调试", "仪表调试", "历史与报告", "设备状态"]
    assert not window.tabs.tabBar().isVisible()
    assert not hasattr(window, "configuration")
    assert not hasattr(window, "resume")


def test_evidence_form_requires_explicit_safety_and_valid_readback(app):
    dialog = EvidenceDialog(None, "核对仪器", {"running": None, "power_dbm": None,
                                              "rf_off": None, "evidence": ""}, safety=True)
    dialog.submit()
    assert dialog.values is None
    assert "场景正在运行" in dialog.problem.text()
    dialog.fields["running"].setCurrentIndex(1)
    dialog.fields["power_dbm"].setText("NaN")
    dialog.submit()
    assert dialog.values is None
    assert "有限" in dialog.problem.text()
    dialog.fields["running"].setCurrentIndex(2)
    dialog.fields["power_dbm"].clear()
    dialog.fields["rf_off"].setCurrentIndex(1)
    dialog.fields["evidence"].setPlainText("现场日志编号 125")
    dialog.submit()
    assert dialog.values == {"running": False, "power_dbm": None, "rf_off": True, "evidence": "现场日志编号 125"}


def test_toolbar_always_uses_workbench(console, monkeypatch):
    window, _ = console
    calls = []
    monkeypatch.setattr(window.stage45_page, "start_formal", lambda: calls.append("formal"))
    window.mode.setCurrentIndex(1)
    window.tabs.setCurrentWidget(window.history_page)
    window.start_run()
    assert calls == ["formal"]
    assert window.tabs.currentWidget() is window.stage45_page


def test_history_cn0_tab_uses_selected_record(console, tmp_path, app):
    import json
    window, _ = console
    root = tmp_path / "history-fixture"
    for name, power in (("first", -140.5), ("second", -141)):
        folder = root / name
        folder.mkdir(parents=True)
        task = {"run_id": name, "mode": "quick", "mock": False, "status": "FINISHED",
                "started_utc": "2026-12-08T06:00:00Z", "software_version": "0.2.0",
                "levels": [{"power_dbm": power, "attempts": [
                    {"number": 1, "power_dbm": power, "status": "FAIL",
                     "reason": "TIMEOUT", "utc": "2026-12-08T06:01:00Z",
                     "raw": {"cn0_satellites": [{"constellation": 1, "svid": 3,
                                                 "cn0_db_hz": 19}]}}]}]}
        (folder / "task.json").write_text(json.dumps(task), encoding="utf-8")
    window.result_roots = {root}
    window.stage45_page.fields["folder"].setText(str(root))
    window.tabs.setCurrentWidget(window.history_page)
    window.report_tabs.setCurrentWidget(window.history_cn0)
    wait_for(app, lambda: len(window.entries) == 2)
    assert window.report_tabs.tabText(2) == "C/N₀ 趋势"
    assert len(window.entries) == 2
    for index in range(2):
        window.history.selectRow(index)
        directory, task = window.selected()
        assert window.history_cn0.path == directory / "task.json"
        assert window.history_cn0.power.currentData() == task["levels"][0]["power_dbm"]
        assert len(window.history_cn0.data[0]) == 1
        assert window.history_cn0.data[0][0]["values"] == {(1, 3): 19}
        assert window.history_cn0.satellite_checks[(1, 3)].text() == "G03"
        assert window.history_cn0.satellite_checks[(1, 3)].isChecked()
        assert not hasattr(window.history_cn0, "scope")
        assert not hasattr(window.history_cn0, "mode")
        # Exercise Qt painting, including the real time-axis labels.
        window.history_cn0.plot.resize(640, 350)
        window.history_cn0.plot.grab()
        assert len(window.history_cn0.plot.columns) == 1
    window.history_cn0.clear()
    assert window.history_cn0.path is None
    assert not window.history_cn0.plot.keys


def test_report_only_opens_referenced_local_failure_screenshots(console, tmp_path, monkeypatch):
    from PySide6.QtCore import QUrl
    window, _ = console
    folder = tmp_path / "task"
    shots = folder / "screenshots"
    shots.mkdir(parents=True)
    target = shots / "20261209_123000_B001_T001_-120dBm_FAIL.png"
    unrelated = shots / "unrelated.png"
    target.write_bytes(b"fixture")
    unrelated.write_bytes(b"fixture")
    task = {"levels": [{"attempts": [{"failure_screenshot": {"status": "SAVED",
             "path": "screenshots/" + target.name}}]}]}
    monkeypatch.setattr(window, "selected", lambda: (folder, task))
    opened = []
    monkeypatch.setattr(window, "open_path", opened.append)
    window.open_report_attachment(QUrl("screenshots/" + target.name))
    window.open_report_attachment(QUrl.fromLocalFile(str(unrelated)))
    window.open_report_attachment(QUrl("https://example.com/image.png"))
    assert opened == [target.resolve()]


def test_attempt_table_screenshot_click_resolves_exact_task_and_missing_file(app, tmp_path):
    from desktop.widgets import table, screenshot_cell, bind_screenshot_column
    widget = table(("判定", "手机截图"))
    widget.setRowCount(4)
    relative = "screenshots/20261209_B001_T001_-160dBm_FAIL.png"
    for name in ("a", "b"):
        (tmp_path / name / "screenshots").mkdir(parents=True)
        (tmp_path / name / relative).write_bytes(name.encode())
    selected = [tmp_path / "a"]
    opened, errors = [], []
    bind_screenshot_column(widget, 1, lambda: selected[0], opened.append, errors.append)
    widget.setItem(0, 1, screenshot_cell({"failure_screenshot": {"status": "SAVED", "path": relative}}))
    widget.setItem(1, 1, screenshot_cell({"status": "PASS"}))
    widget.setItem(2, 1, screenshot_cell({"failure_screenshot": {"status": "ERROR", "reason": "ADB 超时"}}))
    widget.setItem(3, 1, screenshot_cell({"failure_screenshot": {"status": "SAVED", "path": "../private.png"}}))
    assert widget.item(0, 1).text() == "查看截图"
    assert widget.item(2, 1).text() == "截图失败"
    assert widget.item(2, 1).toolTip() == "ADB 超时"
    widget.cellClicked.emit(0, 1)
    selected[0] = tmp_path / "b"
    widget.cellClicked.emit(0, 1)
    for i in (1, 2, 3):
        widget.cellClicked.emit(i, 1)
    assert opened == [(tmp_path / "a" / relative).resolve(), (tmp_path / "b" / relative).resolve()]
    (tmp_path / "b" / relative).unlink()
    widget.cellClicked.emit(0, 1)
    assert len(opened) == 2 and "不存在" in errors[0]
    widget.close()


def test_cn0_satellite_checkboxes_multi_select_and_stable_colors(app, tmp_path):
    import json
    from desktop.cn0_history_gui import Cn0HistoryPanel, HistoryPlot
    path = tmp_path / "task.json"
    def row(svids):
        return {"number": 1, "status": "PASS", "utc": "2026-12-09T04:00:00Z",
                "raw": {"cn0_satellites": [{"constellation": 1, "svid": svid, "cn0_db_hz": 20+svid}
                                          for svid in svids]}}
    path.write_text(json.dumps({"levels": [{"power_dbm": -145, "attempts": [row([1, 3, 7])]},
                                           {"power_dbm": -146, "attempts": [row([3, 7, 8])]}]}), encoding="utf8")
    panel = Cn0HistoryPanel(initial=path)
    panel.resize(700, 500)
    panel.show()
    app.processEvents()
    try:
        assert set(panel.satellite_checks) == {(1, 1), (1, 3), (1, 7)}
        assert panel.plot.selected == set(panel.satellite_checks)
        for key, check in panel.satellite_checks.items():
            assert HistoryPlot.color(key).name() in check.styleSheet()
        panel.clear_selection.click()
        assert not panel.plot.selected
        assert not panel.clear_selection.isEnabled()
        panel.satellite_checks[(1, 3)].click()
        panel.satellite_checks[(1, 7)].click()
        assert panel.plot.selected == {(1, 3), (1, 7)}
        assert panel.plot.keys == [(1, 1), (1, 3), (1, 7)]
        panel.plot.grab()
        assert len(panel.plot.columns) == 1
        panel.power.setCurrentIndex(1)
        assert panel.plot.selected == {(1, 3), (1, 7)}
        assert set(panel.satellite_checks) == {(1, 3), (1, 7), (1, 8)}
        panel.select_all.click()
        assert panel.plot.selected == set(panel.satellite_checks)
        panel.power.setCurrentIndex(0)
        assert panel.plot.selected == set(panel.satellite_checks)
        panel.clear_selection.click()
        panel.power.setCurrentIndex(1)
        assert not panel.plot.selected
        panel.load(path)
        assert panel.plot.selected == set(panel.satellite_checks)
        panel.clear()
        assert not panel.satellite_checks and not panel.plot.selected
        assert not panel.select_all.isEnabled()
    finally:
        panel.close()
