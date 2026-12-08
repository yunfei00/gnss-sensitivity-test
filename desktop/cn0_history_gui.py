"""Offline native Qt plot for saved test results; no new package dependency."""
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel,
                               QPushButton, QVBoxLayout, QWidget)

from .cn0_history import BEIJING, load_history, plot_data, satellite_label


class HistoryPlot(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(320, 240)
        self.segments, self.markers, self.keys = [], [], []
        self.selected = None

    @staticmethod
    def color(key):
        # Stable across power levels, even when the set of satellites changes.
        return QColor.fromHsv((key[0] * 41 + key[1] * 137) % 360, 205, 205)

    def set_data(self, segments, markers, keys, selected):
        self.segments, self.markers, self.keys = segments, markers, keys
        self.selected = selected
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        fg = self.palette().windowText().color()
        p.fillRect(self.rect(), self.palette().base())
        p.setPen(fg)
        keys = [k for k in self.keys if self.selected is None or k == self.selected]
        times = [t for seg in self.segments for t, _ in seg] + [m[0] for m in self.markers]
        if not times or not keys:
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "本档无可绘制的卫星 C/N₀ 数据")
            return
        left, right, top = 58, self.width() - 22, 34
        legend_columns = max(2, min(6, (right - left) // 60))
        legend_rows = (len(keys) + legend_columns - 1) // legend_columns
        bottom = self.height() - 58 - legend_rows * 19
        if bottom <= top:
            return
        lo, hi = min(times), max(times)
        if hi == lo:
            lo, hi = lo - 1, hi + 1
        peak = max((v for seg in self.segments for _, vals in seg
                    for k, v in vals.items() if k in keys), default=0)
        ymax = max(35, (int(peak / 5) + 1) * 5)
        x = lambda t: left + (t - lo) / (hi - lo) * (right - left)
        y = lambda v: bottom - v / ymax * (bottom - top)
        p.drawText(8, 19, "C/N₀ (dB-Hz)")
        grid = QColor(fg)
        grid.setAlpha(45)
        for i in range(6):
            v = ymax * i / 5
            yy = y(v)
            p.setPen(grid)
            p.drawLine(QPointF(left, yy), QPointF(right, yy))
            p.setPen(fg)
            p.drawText(QRectF(0, yy - 9, left - 8, 18), Qt.AlignmentFlag.AlignRight, f"{v:g}")
        for i in range(5):
            t = lo + (hi - lo) * i / 4
            xx = x(t)
            p.setPen(grid)
            p.drawLine(QPointF(xx, top), QPointF(xx, bottom))
            p.setPen(fg)
            dt = datetime.fromtimestamp(t, BEIJING)
            p.drawText(QRectF(xx - 48, bottom + 3, 96, 34), Qt.AlignmentFlag.AlignHCenter,
                       dt.strftime("%m-%d\n%H:%M:%S"))
        p.drawText(QRectF(left, bottom + 35, right - left, 18),
                   Qt.AlignmentFlag.AlignHCenter, "北京时间")
        # FAIL (including timeout) and INVALID marks do not change C/N0.
        for t, status, reason, number in self.markers:
            if status in ("FAIL", "INVALID"):
                pen = QPen(QColor("#d97706" if status == "INVALID" else "#dc2626"))
                pen.setStyle(Qt.PenStyle.DashLine)
                p.setPen(pen)
                p.drawLine(QPointF(x(t), top), QPointF(x(t), bottom))
        p.setClipRect(QRectF(left - 4, top - 4, right - left + 8, bottom - top + 8))
        for key in keys:
            p.setPen(QPen(self.color(key), 1.7))
            for segment in self.segments:
                previous = None
                for t, values in segment:
                    value = values.get(key)
                    if value is None:
                        previous = None
                        continue
                    point = QPointF(x(t), y(value))
                    if previous is not None:
                        p.drawLine(previous, point)
                    p.drawEllipse(point, 2.2, 2.2)
                    previous = point
        p.setClipping(False)
        for i, key in enumerate(keys):
            xx = left + (i % legend_columns) * (right - left) / legend_columns
            yy = bottom + 63 + (i // legend_columns) * 19
            p.setPen(QPen(self.color(key), 2))
            p.drawLine(QPointF(xx, yy - 4), QPointF(xx + 14, yy - 4))
            p.setPen(fg)
            p.drawText(QPointF(xx + 17, yy), satellite_label(key))


class Cn0HistoryPanel(QWidget):
    def __init__(self, parent=None, initial=None, *, allow_browse=True):
        super().__init__(parent)
        self.history = None
        self.path = None
        layout = QVBoxLayout(self)
        controls = QHBoxLayout()
        if allow_browse:
            browse = QPushButton("加载历史测试结果")
            browse.clicked.connect(self.browse)
            controls.addWidget(browse)
        self.power = QComboBox()
        self.mode = QComboBox()
        self.mode.addItem("每轮快照", False)
        self.mode.addItem("逐帧时序", True)
        self.satellite = QComboBox()
        for caption, widget in (("功率档位", self.power), ("数据", self.mode)):
            controls.addWidget(QLabel(caption))
            controls.addWidget(widget)
        controls.addStretch()
        layout.addLayout(controls)
        satellite_controls = QHBoxLayout()
        satellite_controls.addWidget(QLabel("卫星"))
        satellite_controls.addWidget(self.satellite)
        satellite_controls.addStretch()
        layout.addLayout(satellite_controls)
        self.info = QLabel("请选择历史结果目录中的 task.json，无需连接仪表或手机。" if allow_browse
                           else "选择左侧历史记录查看卫星 C/N₀ 趋势。")
        self.info.setTextFormat(Qt.TextFormat.PlainText)
        self.info.setWordWrap(True)
        layout.addWidget(self.info)
        self.plot = HistoryPlot()
        layout.addWidget(self.plot, 1)
        note = QLabel("红虚线：FAIL（含超时）；橙虚线：INVALID。缺失卫星断线，不补零。"
                      "逐帧模式不跨试验连线；仅有快照时用试验结束时间显示。")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.power.currentIndexChanged.connect(self.refresh_data)
        self.mode.currentIndexChanged.connect(self.refresh_data)
        self.satellite.currentIndexChanged.connect(self.refresh_plot)
        if initial is not None and Path(initial).is_file():
            self.load(initial)

    def browse(self):
        start = str(self.path.parent) if self.path else ""
        name, _ = QFileDialog.getOpenFileName(self, "选择历史任务", start, "任务 JSON (task.json);;JSON (*.json)")
        if name:
            self.load(name)

    def clear(self, message="选择左侧历史记录查看卫星 C/N₀ 趋势。"):
        self.history = self.path = None
        self.data = ([], [], [])
        self.power.clear()
        self.satellite.clear()
        self.plot.set_data([], [], [], None)
        self.info.setText(message)

    def load(self, path):
        try:
            history = load_history(path)
        except (ValueError, OSError, TypeError, OverflowError) as exc:
            self.clear(f"加载失败：{exc}")
            return
        self.history, self.path = history, Path(path)
        self.power.blockSignals(True)
        self.power.clear()
        for power in sorted(history["levels"], reverse=True):
            self.power.addItem(f"{power:g} dBm", power)
        self.power.blockSignals(False)
        self.refresh_data()

    def refresh_data(self, *_):
        if self.history is None:
            return
        trials = self.history["levels"].get(self.power.currentData(), [])
        self.data = plot_data(trials, bool(self.mode.currentData()))
        selected = self.satellite.currentData()
        self.satellite.blockSignals(True)
        self.satellite.clear()
        self.satellite.addItem("全部", None)
        for key in self.data[2]:
            self.satellite.addItem(satellite_label(key), key)
        index = self.satellite.findData(selected)
        self.satellite.setCurrentIndex(max(0, index))
        self.satellite.blockSignals(False)
        n = sum(bool(t["events"]) for t in trials)
        snapshots = sum(t["has_snapshot"] for t in trials)
        source = ("MOCK 合成数据" if self.history["mock"] else "历史测试数据")
        self.info.setText(f"{self.path} · {source} · 原版本 {self.history['version']} · "
                          f"{len(trials)} 轮 / {n} 轮有原始事件 / {snapshots} 轮有快照"
                          + (" · " + self.history["note"] if self.history["note"] else ""))
        self.refresh_plot()

    def refresh_plot(self, *_):
        if self.history is not None and hasattr(self, "data"):
            self.plot.set_data(*self.data, self.satellite.currentData())


class Cn0HistoryDialog(QDialog):
    def __init__(self, parent=None, initial=None):
        super().__init__(parent)
        self.setWindowTitle("卫星 C/N₀ 趋势 · 历史结果")
        self.resize(980, 650)
        layout = QVBoxLayout(self)
        self.panel = Cn0HistoryPanel(self, initial)
        layout.addWidget(self.panel)
