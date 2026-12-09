"""Native Qt per-attempt C/N0 chart for one historical report."""
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel,
                               QPushButton, QToolTip, QVBoxLayout, QWidget)

from .cn0_history import (attempt_plot_data, load_history, satellite_label,
                          satellite_runs, time_label)


class HistoryPlot(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(320, 270)
        self.points, self.keys = [], []
        self.selected = None
        self.columns = []
        self.plot_rect = None
        self.setMouseTracking(True)

    @staticmethod
    def color(key):
        return QColor.fromHsv((key[0] * 41 + key[1] * 137) % 360, 205, 205)

    def set_data(self, points, keys, selected):
        self.points, self.keys, self.selected = points, keys, selected
        self.columns = []
        self.plot_rect = None
        self.update()

    def mouseMoveEvent(self, event):
        pos = event.position()
        if not self.columns or self.plot_rect is None or not self.plot_rect.contains(pos):
            QToolTip.hideText()
            return
        index = min(range(len(self.columns)), key=lambda i: abs(self.columns[i] - pos.x()))
        point = self.points[index]
        text = [f"第 {point['number']} 次试验", f"北京时间：{time_label(point, full=True)}",
                f"结果：{point['status']} {point['reason']}"]
        keys = [self.selected] if self.selected is not None else self.keys
        for key in keys:
            value = point["values"].get(key)
            text.append(f"{satellite_label(key)}：{value:.1f} dB-Hz" if value is not None
                        else f"{satellite_label(key)}：无测量值")
        basis = {"ASSOCIATED_FRAME": "首次定位关联帧",
                 "LAST_STATUS_FRAME": "本轮最后状态帧"}.get(point["basis"])
        if basis:
            text.append("取值：" + basis)
        QToolTip.showText(event.globalPosition().toPoint(), "\n".join(text), self)

    def leaveEvent(self, event):
        QToolTip.hideText()
        super().leaveEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        fg = self.palette().windowText().color()
        p.fillRect(self.rect(), self.palette().base())
        p.setPen(fg)
        self.columns = []
        self.plot_rect = None
        keys = [k for k in self.keys if self.selected is None or k == self.selected]
        if not self.points:
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "本档暂无试验记录")
            return

        left, right, top = 45, self.width() - 15, 28
        legend_columns = max(1, min(6, (right - left) // 65))
        legend_rows = (len(keys) + legend_columns - 1) // legend_columns
        # Actual time labels are vertical, so 20 adjacent rounds fit without overlap.
        time_width = p.fontMetrics().horizontalAdvance("23:59:59") + 4
        bottom = self.height() - time_width - 42 - legend_rows * 18
        if bottom <= top + 10:
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "请放大图表或选择单颗卫星")
            return
        count = len(self.points)
        spacing = (right - left) / max(1, count)
        self.columns = [left + (i + 0.5) * spacing for i in range(count)]
        self.plot_rect = QRectF(left, top, right - left, bottom - top + time_width + 4)
        peak = max((v for point in self.points for k, v in point["values"].items() if k in keys), default=0)
        ymax = max(35, (int(peak / 5) + 1) * 5)
        y = lambda v: bottom - v / ymax * (bottom - top)

        p.drawText(5, 17, "C/N₀ (dB-Hz)")
        grid = QColor(fg)
        grid.setAlpha(45)
        for i in range(6):
            v = ymax * i / 5
            yy = y(v)
            p.setPen(grid)
            p.drawLine(QPointF(left, yy), QPointF(right, yy))
            p.setPen(fg)
            p.drawText(QRectF(0, yy - 9, left - 5, 18),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{v:g}")

        label_stride = max(1, int((p.fontMetrics().height() + 2) / spacing + 0.9999))
        for i, point in enumerate(self.points):
            xx = self.columns[i]
            p.setPen(grid)
            p.drawLine(QPointF(xx, top), QPointF(xx, bottom))
            status = point["status"]
            if status in ("FAIL", "INVALID"):
                pen = QPen(QColor("#dc2626" if status == "FAIL" else "#d97706"))
                pen.setStyle(Qt.PenStyle.DashLine)
                p.setPen(pen)
                p.drawLine(QPointF(xx, top), QPointF(xx, bottom))
            if i % label_stride == 0:
                p.setPen(fg)
                p.save()
                p.translate(xx, bottom + 4)
                p.rotate(90)
                p.drawText(QRectF(0, -8, time_width, 16),
                           Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, time_label(point))
                p.restore()
        axis_y = bottom + time_width + 7
        p.setPen(fg)
        p.drawText(QRectF(left, axis_y, right - left, 18),
                   Qt.AlignmentFlag.AlignHCenter, f"各次试验时间（北京时间）· {count} 次记录")
        if not keys:
            p.drawText(QRectF(left, top, right - left, bottom - top),
                       Qt.AlignmentFlag.AlignCenter, "本档无实测 C/N₀ 数据")

        p.setClipRect(QRectF(left, top - 4, right - left, bottom - top + 8))
        for key in keys:
            p.setPen(QPen(self.color(key), 1.8))
            for run in satellite_runs(self.points, key):
                previous = None
                for i, value in run:
                    current = QPointF(self.columns[i], y(value))
                    if previous is not None:
                        p.drawLine(previous, current)
                    p.drawEllipse(current, 2.5, 2.5)
                    previous = current
        p.setClipping(False)
        for i, key in enumerate(keys):
            xx = left + (i % legend_columns) * (right - left) / legend_columns
            yy = axis_y + 30 + (i // legend_columns) * 18
            p.setPen(QPen(self.color(key), 2))
            p.drawLine(QPointF(xx, yy - 4), QPointF(xx + 14, yy - 4))
            p.setPen(fg)
            p.drawText(QPointF(xx + 17, yy), satellite_label(key))


class Cn0HistoryPanel(QWidget):
    def __init__(self, parent=None, initial=None, *, allow_browse=True):
        super().__init__(parent)
        self.history = self.path = None
        self.data = ([], [])
        layout = QVBoxLayout(self)
        controls = QHBoxLayout()
        if allow_browse:
            browse = QPushButton("加载历史测试结果")
            browse.clicked.connect(self.browse)
            controls.addWidget(browse)
        self.power, self.satellite = QComboBox(), QComboBox()
        for caption, widget in (("功率档位", self.power), ("卫星", self.satellite)):
            controls.addWidget(QLabel(caption))
            controls.addWidget(widget)
        controls.addStretch()
        layout.addLayout(controls)
        self.info = QLabel()
        self.info.setTextFormat(Qt.TextFormat.PlainText)
        self.info.setWordWrap(True)
        layout.addWidget(self.info)
        self.plot = HistoryPlot()
        layout.addWidget(self.plot, 1)
        note = QLabel("每次试验一个位置，时间取报告中的北京时间；等距排列，不代表等时间间隔。"
                      "红虚线：FAIL（含超时）；橙虚线：INVALID；无值断线。悬停可查看详情。")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.power.currentIndexChanged.connect(self.refresh_data)
        self.satellite.currentIndexChanged.connect(self.refresh_plot)
        self.clear("请选择原测试目录中的 task.json。" if allow_browse else
                   "选择左侧历史记录查看卫星 C/N₀ 趋势。")
        if initial is not None and Path(initial).is_file():
            self.load(initial)

    def browse(self):
        start = str(self.path.parent) if self.path else ""
        name, _ = QFileDialog.getOpenFileName(self, "选择历史任务", start, "任务 JSON (task.json);;JSON (*.json)")
        if name:
            self.load(name)

    def clear(self, message="选择左侧历史记录查看卫星 C/N₀ 趋势。"):
        self.history = self.path = None
        self.data = ([], [])
        self.power.clear()
        self.satellite.clear()
        self.plot.set_data([], [], None)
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
        self.data = attempt_plot_data(trials)
        selected = self.satellite.currentData()
        had_selection = self.satellite.currentIndex() >= 0
        self.satellite.blockSignals(True)
        self.satellite.clear()
        for key in self.data[1]:
            self.satellite.addItem(satellite_label(key), key)
        self.satellite.addItem("全部卫星", None)
        index = self.satellite.findData(selected) if had_selection else 0
        self.satellite.setCurrentIndex(max(0, index))
        self.satellite.blockSignals(False)
        valid = sum(t["status"] in ("PASS", "FAIL") for t in trials)
        snapshots = sum(t["has_snapshot"] for t in trials)
        source = "MOCK 合成数据" if self.history["mock"] else "历史测试数据"
        self.info.setText(f"当前报告 · {source} · 原版本 {self.history['version']} · "
                          f"{len(trials)} 次记录 / {valid} 次有效 / {snapshots} 次有卫星状态帧")
        self.refresh_plot()

    def refresh_plot(self, *_):
        if self.history is not None:
            selected = self.satellite.currentData()
            if isinstance(selected, list):
                selected = tuple(selected)
            self.plot.set_data(*self.data, selected)


class Cn0HistoryDialog(QDialog):
    def __init__(self, parent=None, initial=None):
        super().__init__(parent)
        self.setWindowTitle("卫星 C/N₀ 趋势 · 历史结果")
        self.resize(980, 650)
        layout = QVBoxLayout(self)
        self.panel = Cn0HistoryPanel(self, initial)
        layout.addWidget(self.panel)
