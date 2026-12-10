"""Native Qt per-attempt C/N0 chart for one historical report."""
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QGridLayout,
                               QHBoxLayout, QLabel, QPushButton, QScrollArea, QToolTip,
                               QVBoxLayout, QWidget)

from .cn0_history import (attempt_plot_data, load_history, parse_history, satellite_label,
                          satellite_runs, time_label)
from .theme import current_theme, semantic_color


class HistoryPlot(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(320, 270)
        self.points, self.keys = [], []
        self.selected = set()
        self.columns = []
        self.plot_rect = None
        self.setMouseTracking(True)

    @staticmethod
    def color(key):
        return QColor.fromHsv((key[0] * 41 + key[1] * 137) % 360, 205, 205)

    def set_data(self, points, keys, selected):
        self.points, self.keys = points, keys
        self.selected = set(keys if selected is None else selected)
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
        keys = [key for key in self.keys if key in self.selected]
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
        keys = [k for k in self.keys if k in self.selected]
        if not self.points:
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "本档暂无试验记录")
            return

        left, right, top = 45, self.width() - 15, 28
        # Actual time labels are vertical, so 20 adjacent rounds fit without overlap.
        time_width = p.fontMetrics().horizontalAdvance("23:59:59") + 4
        bottom = self.height() - time_width - 30
        if bottom <= top + 10:
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "请放大图表")
            return
        count = len(self.points)
        spacing = (right - left) / max(1, count)
        self.columns = [left + (i + 0.5) * spacing for i in range(count)]
        self.plot_rect = QRectF(left, top, right - left, bottom - top + time_width + 4)
        peak = max((v for point in self.points for k, v in point["values"].items() if k in self.keys), default=0)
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
                pen = QPen(semantic_color(current_theme(self), status))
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
                       Qt.AlignmentFlag.AlignCenter, "请选择要显示的卫星" if self.keys else "本档无实测 C/N₀ 数据")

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
        self.power = QComboBox()
        controls.addWidget(QLabel("功率档位"))
        controls.addWidget(self.power)
        controls.addStretch()
        self.selection_count = QLabel("卫星 0 / 0")
        controls.addWidget(self.selection_count)
        self.select_all = QPushButton("全选")
        self.clear_selection = QPushButton("清空")
        self.select_all.clicked.connect(lambda: self.set_all_satellites(True))
        self.clear_selection.clicked.connect(lambda: self.set_all_satellites(False))
        controls.addWidget(self.select_all)
        controls.addWidget(self.clear_selection)
        layout.addLayout(controls)
        self.info = QLabel()
        self.info.setTextFormat(Qt.TextFormat.PlainText)
        self.info.setWordWrap(True)
        layout.addWidget(self.info)
        # The colored checkbox strip doubles as the legend. Wrap in narrow panels
        # and scroll only when a report contains more than three rows of satellites.
        self.satellite_checks = {}
        self.satellite_columns = 0
        self.satellite_scroll = QScrollArea()
        self.satellite_scroll.setWidgetResizable(True)
        self.satellite_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.satellite_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.satellite_container = QWidget()
        self.satellite_grid = QGridLayout(self.satellite_container)
        self.satellite_grid.setContentsMargins(4, 2, 4, 2)
        self.satellite_grid.setHorizontalSpacing(10)
        self.satellite_grid.setVerticalSpacing(2)
        self.satellite_scroll.setWidget(self.satellite_container)
        layout.addWidget(self.satellite_scroll)
        self.plot = HistoryPlot()
        layout.addWidget(self.plot, 1)
        note = QLabel("每次试验一个位置，时间取报告中的北京时间；等距排列，不代表等时间间隔。"
                      "红虚线：FAIL（含超时）；橙虚线：INVALID；无值断线。悬停可查看详情。")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.power.currentIndexChanged.connect(self.refresh_data)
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
        self.rebuild_satellites([], set())
        self.plot.set_data([], [], set())
        self.refresh_selection_count()
        self.info.setText(message)

    def load(self, path, task=None):
        try:
            history = load_history(path) if task is None else parse_history(task)
        except (ValueError, OSError, TypeError, OverflowError) as exc:
            self.clear(f"加载失败：{exc}")
            return
        self.history, self.path = history, Path(path)
        # A new report starts with all available satellites selected.
        self.rebuild_satellites([], set())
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
        previous = self.selected_satellites()
        all_selected = previous == set(self.satellite_checks)
        selected = set(self.data[1]) if all_selected else previous.intersection(self.data[1])
        self.rebuild_satellites(self.data[1], selected)
        valid = sum(t["status"] in ("PASS", "FAIL") for t in trials)
        snapshots = sum(t["has_snapshot"] for t in trials)
        source = "MOCK 合成数据" if self.history["mock"] else "历史测试数据"
        self.info.setText(f"当前报告 · {source} · 原版本 {self.history['version']} · "
                          f"{len(trials)} 次记录 / {valid} 次有效 / {snapshots} 次有卫星状态帧")
        self.refresh_plot()

    def selected_satellites(self):
        return {key for key, check in self.satellite_checks.items() if check.isChecked()}

    def rebuild_satellites(self, keys, selected):
        for check in self.satellite_checks.values():
            self.satellite_grid.removeWidget(check)
            check.hide()
            check.deleteLater()
        self.satellite_checks = {}
        self.satellite_columns = 0
        for key in keys:
            check = QCheckBox(satellite_label(key), self.satellite_container)
            check.setChecked(key in selected)
            check.setStyleSheet(f"QCheckBox {{ color: {HistoryPlot.color(key).name()}; font-weight: 600; }}")
            check.setToolTip(f"{satellite_label(key)}：勾选显示该卫星 C/N₀ 曲线")
            check.toggled.connect(self.refresh_plot)
            self.satellite_checks[key] = check
        self.reflow_satellites()

    def reflow_satellites(self):
        count = len(self.satellite_checks)
        self.satellite_scroll.setVisible(bool(count))
        if not count:
            return
        # Respect actual font/DPI and the longest constellation label.
        width = max(check.sizeHint().width() for check in self.satellite_checks.values()) + 12
        columns = min(count, max(1, (self.width() - 48) // max(width, 76)))
        if columns == self.satellite_columns:
            return
        self.satellite_columns = columns
        for i, check in enumerate(self.satellite_checks.values()):
            self.satellite_grid.removeWidget(check)
            self.satellite_grid.addWidget(check, i // columns, i % columns)
        row_height = max(check.sizeHint().height() for check in self.satellite_checks.values()) + 2
        rows = (count + columns - 1) // columns
        self.satellite_scroll.setFixedHeight(min(rows, 3) * row_height + 6)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "satellite_checks"):
            self.reflow_satellites()

    def refresh_selection_count(self):
        count = len(self.satellite_checks)
        selected = len(self.selected_satellites())
        self.selection_count.setText(f"卫星 {selected} / {count}")
        self.select_all.setEnabled(selected < count)
        self.clear_selection.setEnabled(selected > 0)

    def set_all_satellites(self, checked):
        for check in self.satellite_checks.values():
            check.blockSignals(True)
            check.setChecked(checked)
            check.blockSignals(False)
        self.refresh_plot()

    def refresh_plot(self, *_):
        self.refresh_selection_count()
        if self.history is not None:
            self.plot.set_data(*self.data, self.selected_satellites())


class Cn0HistoryDialog(QDialog):
    def __init__(self, parent=None, initial=None):
        super().__init__(parent)
        self.setWindowTitle("卫星 C/N₀ 趋势 · 历史结果")
        self.resize(980, 650)
        layout = QVBoxLayout(self)
        self.panel = Cn0HistoryPanel(self, initial)
        layout.addWidget(self.panel)
