"""Offline native Qt plot for saved test results; no new package dependency."""
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel,
                               QPushButton, QToolTip, QVBoxLayout, QWidget)

from .cn0_history import (BEIJING, beijing_day, day_window, history_days, load_history,
                          load_history_group, plot_data, satellite_label, trials_in_window)


class HistoryPlot(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(320, 240)
        self.segments, self.markers, self.keys = [], [], []
        self.selected = None
        self.window = None
        self.points = []
        self.setMouseTracking(True)

    @staticmethod
    def color(key):
        # Stable across power levels, even when the set of satellites changes.
        return QColor.fromHsv((key[0] * 41 + key[1] * 137) % 360, 205, 205)

    def set_data(self, segments, markers, keys, selected, window=None):
        self.segments, self.markers, self.keys = segments, markers, keys
        self.selected, self.window = selected, window
        self.points = []
        self.update()

    def mouseMoveEvent(self, event):
        pos = event.position()
        point = min(self.points, key=lambda q: (q[0] - pos.x()) ** 2 + (q[1] - pos.y()) ** 2,
                    default=None)
        if point is not None and (point[0] - pos.x()) ** 2 + (point[1] - pos.y()) ** 2 <= 100:
            _, _, t, key, value = point
            QToolTip.showText(event.globalPosition().toPoint(),
                              f"{datetime.fromtimestamp(t, BEIJING):%Y-%m-%d %H:%M:%S} 北京时间\n"
                              f"{satellite_label(key)} · {value:.1f} dB-Hz", self)
        else:
            QToolTip.hideText()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        fg = self.palette().windowText().color()
        p.fillRect(self.rect(), self.palette().base())
        p.setPen(fg)
        keys = [k for k in self.keys if self.selected is None or k == self.selected]
        times = [t for seg in self.segments for t, _ in seg] + [m[0] for m in self.markers]
        self.points = []
        if not times and self.window is None:
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "本档无可绘制的卫星 C/N₀ 数据")
            return
        left, right, top = 58, self.width() - 22, 34
        legend_columns = max(2, min(6, (right - left) // 60))
        legend_rows = (len(keys) + legend_columns - 1) // legend_columns
        bottom = self.height() - 58 - legend_rows * 19
        if bottom <= top:
            return
        lo, hi = self.window if self.window is not None else (min(times), max(times))
        if hi == lo:
            lo, hi = lo - 60, hi + 60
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
        tick_count = 7 if self.window is not None else 5
        for i in range(tick_count):
            t = lo + (hi - lo) * i / (tick_count - 1)
            xx = x(t)
            p.setPen(grid)
            p.drawLine(QPointF(xx, top), QPointF(xx, bottom))
            p.setPen(fg)
            dt = datetime.fromtimestamp(t, BEIJING)
            tick = ("24:00" if i == tick_count - 1 else dt.strftime("%H:%M")) if self.window else dt.strftime("%m-%d\n%H:%M:%S")
            p.drawText(QRectF(xx - 48, bottom + 3, 96, 34), Qt.AlignmentFlag.AlignHCenter, tick)
        axis = (datetime.fromtimestamp(lo, BEIJING).strftime("%Y-%m-%d") + " · 24小时") if self.window else "实际采集时间"
        p.drawText(QRectF(left, bottom + 35, right - left, 18),
                   Qt.AlignmentFlag.AlignHCenter, axis + "（北京时间）")
        if not keys:
            p.drawText(QRectF(left, top, right - left, bottom - top), Qt.AlignmentFlag.AlignCenter,
                       "本档无实测 C/N₀ 数据")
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
                    self.points.append((point.x(), point.y(), t, key, value))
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
        self.group = None
        self.single = None
        self.window = None
        self.allow_browse = allow_browse
        layout = QVBoxLayout(self)
        controls = QHBoxLayout()
        if allow_browse:
            browse = QPushButton("加载历史测试结果")
            browse.clicked.connect(self.browse)
            controls.addWidget(browse)
        self.power = QComboBox()
        self.mode = QComboBox()
        self.mode.addItem("每轮实际值", False)
        self.mode.addItem("逐帧实际值", True)
        self.satellite = QComboBox()
        for caption, widget in (("功率档位", self.power), ("数据", self.mode)):
            controls.addWidget(QLabel(caption))
            controls.addWidget(widget)
        controls.addStretch()
        layout.addLayout(controls)
        scope_controls = QHBoxLayout()
        self.scope = QComboBox()
        if not allow_browse:
            self.scope.addItem("当日全部记录 · 24小时", "day")
            self.scope.addItem("全部历史记录 · 实际时间", "all")
        self.scope.addItem("当前报告 · 实际时间", "single")
        if allow_browse:
            self.scope.addItem("当前报告 · 24小时", "day")
        self.day = QComboBox()
        scope_controls.addWidget(QLabel("范围"))
        scope_controls.addWidget(self.scope)
        scope_controls.addWidget(self.day)
        scope_controls.addStretch()
        layout.addLayout(scope_controls)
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
        note = QLabel("每个点为实际 C/N₀，鼠标悬停查看时间和数值。红虚线：FAIL；橙虚线：INVALID。"
                      "缺失不补零；逐帧不跨轮连线。跨报告汇总不代表测试环境相同。")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.power.currentIndexChanged.connect(self.refresh_data)
        self.mode.currentIndexChanged.connect(self.refresh_data)
        self.scope.currentIndexChanged.connect(self.refresh_scope)
        self.day.currentIndexChanged.connect(self.refresh_scope)
        self.satellite.currentIndexChanged.connect(self.refresh_plot)
        if initial is not None and Path(initial).is_file():
            self.load(initial)

    def browse(self):
        start = str(self.path.parent) if self.path else ""
        name, _ = QFileDialog.getOpenFileName(self, "选择历史任务", start, "任务 JSON (task.json);;JSON (*.json)")
        if name:
            self.load(name)

    def clear(self, message="选择左侧历史记录查看卫星 C/N₀ 趋势。"):
        self.history = self.path = self.single = self.group = None
        self.window = None
        self.data = ([], [], [])
        self.power.clear()
        self.satellite.clear()
        self.day.clear()
        self.plot.set_data([], [], [], None)
        self.info.setText(message)

    def load(self, path, *, paths=None, preferred_day=None):
        try:
            single = load_history(path)
        except (ValueError, OSError, TypeError, OverflowError) as exc:
            self.clear(f"加载失败：{exc}")
            return
        self.single, self.path = single, Path(path)
        self.group = load_history_group([path, *paths], mock=single["mock"]) if paths is not None else single
        days = history_days(self.group)
        own_days = history_days(single)
        self.day.blockSignals(True)
        self.day.clear()
        for day in days:
            self.day.addItem(day, day)
        wanted = preferred_day or (own_days[0] if own_days else None)
        self.day.setCurrentIndex(max(0, self.day.findData(wanted)))
        self.day.blockSignals(False)
        self.refresh_scope(preferred_power=max(single["levels"], default=None))

    def refresh_scope(self, *_, preferred_power=None):
        if self.single is None:
            return
        scope = self.scope.currentData()
        self.day.setEnabled(scope == "day")
        self.history = self.single if scope == "single" else self.group
        day = self.day.currentData()
        self.window = day_window(day) if scope == "day" and day else None
        selected = self.power.currentData() if preferred_power is None else preferred_power
        self.power.blockSignals(True)
        self.power.clear()
        for power, trials in sorted(self.history["levels"].items(), reverse=True):
            if self.window is None or trials_in_window(trials, self.window):
                self.power.addItem(f"{power:g} dBm", power)
        self.power.setCurrentIndex(max(0, self.power.findData(selected)))
        self.power.blockSignals(False)
        self.refresh_data()

    def refresh_data(self, *_):
        if self.history is None:
            return
        trials = trials_in_window(self.history["levels"].get(self.power.currentData(), []), self.window)
        self.data = plot_data(trials, bool(self.mode.currentData()), self.window)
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
        fallback = sum(t["has_snapshot"] and t["sample_time_source"] == "attempt_end" for t in trials)
        scope_text = "当前报告" if self.scope.currentData() == "single" else f"汇总 {self.history.get('count', 1)} 份历史记录"
        self.info.setText(f"{scope_text} · {source} · {len(trials)} 轮 / {n} 轮有原始事件 / {snapshots} 轮有快照"
                          + (f" · {fallback} 轮快照使用试验结束时间" if fallback else "")
                          + (" · " + self.history["note"] if self.history["note"] else ""))
        self.refresh_plot()

    def refresh_plot(self, *_):
        if self.history is not None and hasattr(self, "data"):
            self.plot.set_data(*self.data, self.satellite.currentData(), window=self.window)


class Cn0HistoryDialog(QDialog):
    def __init__(self, parent=None, initial=None):
        super().__init__(parent)
        self.setWindowTitle("卫星 C/N₀ 趋势 · 历史结果")
        self.resize(980, 650)
        layout = QVBoxLayout(self)
        self.panel = Cn0HistoryPanel(self, initial)
        layout.addWidget(self.panel)
