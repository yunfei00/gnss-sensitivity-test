"""Render the real Qt workbench and its pages using isolated, synthetic data."""
from argparse import ArgumentParser
from pathlib import Path
from threading import Event
from time import monotonic, sleep
from unittest.mock import patch

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication

from desktop import app as desktop_app
from desktop.adb import AdbSnapshot
from desktop.core import DeviceError
from desktop.mock import WorkflowMock
from desktop.theme import THEMES


def capture(output):
    output.mkdir(parents=True, exist_ok=True)
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(output / "preferences"))
    app = QApplication([])
    app.setStyle("Fusion")
    running, advance = Event(), Event()
    build = WorkflowMock.build

    def device_monitor(publish, stop, _adb):
        publish(AdbSnapshot())
        stop.wait()

    def wait(predicate):
        deadline = monotonic() + 15
        while not predicate():
            if monotonic() >= deadline:
                raise RuntimeError("Qt capture did not reach the requested state")
            app.processEvents()
            sleep(0.01)
        app.processEvents()

    def screenshot(name):
        app.processEvents()
        if not window.grab().save(str(output / (name + ".png"))):
            raise OSError("Cannot save " + name)

    def slow(stop, power):
        gss, phone = build(stop, power)
        prepare = phone.prepare
        def pause(mode):
            running.set()
            if not advance.wait(12):
                raise DeviceError("MOCK fixture timed out")
            return prepare(mode)
        phone.prepare = pause
        return gss, phone

    def broken(stop, power):
        gss, phone = build(stop, power)
        def preflight():
            raise DeviceError("MOCK · GSS7000 预检失败，未返回场景状态")
        gss.preflight = preflight
        return gss, phone

    with patch.object(desktop_app, "monitor_devices", device_monitor):
        window = desktop_app.MainWindow(output / "synthetic")
        window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        window.resize(1366, 768)
        window.show()
        window.nav_toggle.setChecked(True)
        window.mode.setCurrentIndex(1)
        page = window.stage45_page
        page.fields["folder"].setText(str(output / "synthetic"))
        page.quick_single.setChecked(True)
        page.count.setCurrentText("5")
        page.fields["target"].setText("-121")
        try:
            with patch.object(WorkflowMock, "build", slow):
                page.begin("quick")
                wait(running.is_set)
                screenshot("08-running")
                window.change_theme("space")
                window.tabs.setCurrentWidget(window.debug_page)
                assert page.worker is not None and window.stop.isEnabled()
                advance.set()
                wait(lambda: page.worker is None)
            window.tabs.setCurrentWidget(page)
            for index, key in enumerate(THEMES, 1):
                window.change_theme(key)
                screenshot(f"{index:02d}-{key}")
            window.tabs.setCurrentWidget(window.debug_page)
            window.debug_page.show_status({"model": "MOCK · Android", "android_version": "15", "app_version": "0.3.0", "ready": True})
            window.debug_page.set_value("phase", "MOCK · 卫星状态帧回放")
            for frame in range(8):
                satellites = [{"constellation": (index % 5) + 1, "svid": 3 + index,
                               "cn0_db_hz": 34 - index * 2 + (frame % 3), "used_in_fix": index < 4}
                              for index in range(7)]
                window.debug_page.show_event({"type": "SATELLITE_STATUS", "monotonic_ns": (frame + 10) * 10**9,
                                              "payload": {"satellites": satellites}})
            screenshot("05-phone")
            window.tabs.setCurrentWidget(window.gss_page)
            window.gss_page.show_response("current", 2, "MOCK_STATIC_GPS")
            window.gss_page.output.setPlainText("MOCK  TX  SC_NAME\nMOCK  RX  状态 2 · MOCK_STATIC_GPS")
            screenshot("06-instrument")
            window.tabs.setCurrentWidget(window.history_page)
            wait(lambda: bool(window.entries))
            screenshot("07-history")
            window.tabs.setCurrentWidget(page)
            with patch.object(WorkflowMock, "build", broken):
                page.begin("quick")
                wait(lambda: page.worker is None)
            screenshot("09-error")
            window.nav_toggle.setChecked(False)
            scale = window.devicePixelRatioF()
            window.resize(round(1366 / scale), round(768 / scale))
            screenshot("10-compact-1366")
            minimum_tests = ((1366, 768), (1600, 900), (1920, 1080), (2560, 1440))
            for width, height in minimum_tests:
                for dpi in (1, 1.25, 1.5, 2):
                    window.resize(round(width / dpi), round(height / dpi))
                    app.processEvents()
                    for widget in (window.nav_toggle, window.stop, page.config_view, page.attempts):
                        if not widget.isVisible() or widget.width() < 1 or widget.height() < 1:
                            raise AssertionError(f"Unavailable {widget}: {width}×{height} @ {dpi:g}")
        finally:
            advance.set()
            window.close()
            wait(lambda: not window.adb_monitor.isRunning() and window.history_scan is None)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    capture(parser.parse_args().output.resolve())
