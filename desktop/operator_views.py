"""Compact views reused for live samples, telemetry and historical statistics."""
from math import isfinite

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QMenu, QPlainTextEdit,
                               QPushButton, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget)

from .theme import current_theme, semantic_color
from .failure_screenshot import screenshot_path
from .satellite_cn0 import ranked_satellites


def color_item(table, item, role):
    item.setData(Qt.ItemDataRole.UserRole + 1, role)
    item.setForeground(semantic_color(current_theme(table), role))


class NumericItem(QTableWidgetItem):
    def __init__(self, text, value=None):
        super().__init__(text)
        self.value = value

    def __lt__(self, other):
        if isinstance(other, NumericItem) and (self.value is not None or other.value is not None):
            return (self.value is not None, self.value or 0) < (other.value is not None, other.value or 0)
        return super().__lt__(other)


class ResultControls:
    def __init__(self, table, layout, settings, key, verdict_column, hidden=()):
        self.table, self.verdict_column = table, verdict_column
        self.sorted = False
        header = table.horizontalHeader()
        header.setSectionsMovable(True)
        header.setSortIndicatorShown(True)
        header.setSectionsClickable(True)
        for column in hidden:
            table.setColumnHidden(column, True)
        if state := settings.value(key):
            header.restoreState(state)
        for signal in (header.sectionMoved, header.sectionResized, header.sortIndicatorChanged):
            signal.connect(lambda *_: settings.setValue(key, header.saveState()))
        def sort(column, order):
            self.sorted = True
            table.sortItems(column, order)
            self.apply()
        header.sortIndicatorChanged.connect(sort)
        self.filter = QComboBox()
        self.filter.addItems(["全部判定", "PASS", "FAIL", "INVALID"])
        self.filter.currentIndexChanged.connect(self.apply)
        layout.addWidget(self.filter)
        self.follow = QCheckBox("跟随最新")
        self.follow.setChecked(settings.value(key + "/follow", True, type=bool))
        self.follow.toggled.connect(lambda value: settings.setValue(key + "/follow", value))
        layout.addWidget(self.follow)
        button = QToolButton()
        button.setText("列设置")
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(button)
        for column in range(table.columnCount()):
            action = menu.addAction(table.horizontalHeaderItem(column).text())
            action.setCheckable(True)
            action.setChecked(not table.isColumnHidden(column))
            def visibility(visible, index=column):
                table.setColumnHidden(index, not visible)
                settings.setValue(key, header.saveState())
            action.toggled.connect(visibility)
        button.setMenu(menu)
        layout.addWidget(button)
        table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        table.customContextMenuRequested.connect(self.copy_menu)

    def apply(self, *_):
        wanted = self.filter.currentText()
        for row in range(self.table.rowCount()):
            item = self.table.item(row, self.verdict_column)
            self.table.setRowHidden(row, self.filter.currentIndex() > 0 and (item is None or item.text() != wanted))

    def row_added(self, item):
        if self.sorted:
            header = self.table.horizontalHeader()
            self.table.sortItems(header.sortIndicatorSection(), header.sortIndicatorOrder())
        self.apply()
        if self.follow.isChecked():
            self.table.scrollToItem(item)

    def copy_menu(self, position):
        row = self.table.rowAt(position.y())
        if row < 0:
            return
        menu = QMenu(self.table)
        copy = menu.addAction("复制本行")
        if menu.exec(self.table.viewport().mapToGlobal(position)) == copy:
            items = [self.table.item(row, column) for column in range(self.table.columnCount())
                     if not self.table.isColumnHidden(column)]
            QApplication.clipboard().setText("\t".join(item.text() if item else "" for item in items))


def attempt_detail(parent, row, directory, open_path):
    import json
    from .widgets import table

    dialog = QDialog(parent)
    dialog.setWindowTitle(f"试验详情 · 第 {row.get('number', '—')} 轮")
    dialog.resize(600, 420)
    layout = QVBoxLayout(dialog)
    details = QPlainTextEdit()
    details.setReadOnly(True)
    raw = row.get("raw") or {}
    evidence = {key: value for key, value in raw.items() if key != "cn0_satellites"}
    evidence.update(reason=row.get("reason"), status=row.get("status"), ttff_s=row.get("ttff_s"),
                    horizontal_error_m=row.get("horizontal_error_m"))
    details.setPlainText(json.dumps(evidence, ensure_ascii=False, indent=2))
    sats = table(("星座", "SVID", "C/N₀ (dB-Hz)", "信号", "解算", "星历", "历书"))
    fill_satellites(sats, raw.get("cn0_satellites"))
    layout.addWidget(sats)
    layout.addWidget(details)
    relative = screenshot_path(row)
    if directory is not None and relative:
        candidate = (directory / relative).resolve()
        if candidate.is_file() and candidate.is_relative_to(directory.resolve()):
            screenshot = QPushButton("查看本轮手机截图")
            screenshot.clicked.connect(lambda: open_path(candidate))
            layout.addWidget(screenshot)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dialog.show()


def fill_satellites(table, records):
    from PySide6.QtWidgets import QProgressBar
    satellites = ranked_satellites(records)
    table.setRowCount(len(satellites))
    names = {1: "GPS", 2: "SBAS", 3: "GLONASS", 4: "QZSS", 5: "北斗", 6: "Galileo", 7: "NavIC"}
    flags = {True: "有", False: "无", None: "未知"}
    for row, sat in enumerate(satellites):
        value = sat["cn0_db_hz"]
        role = "PASS" if sat["used_in_fix"] else "LINK"
        values = (names.get(sat["constellation"], str(sat["constellation"])), sat["svid"],
                  f"{value:.1f}", "", "是" if sat["used_in_fix"] else "否",
                  flags[sat.get("has_ephemeris")], flags[sat.get("has_almanac")])
        for column, text in enumerate(values):
            item = QTableWidgetItem(str(text))
            if column in (2, 4):
                color_item(table, item, role)
            table.setItem(row, column, item)
        bar = table.cellWidget(row, 3)
        if bar is None:
            bar = QProgressBar()
            table.setCellWidget(row, 3, bar)
        bar.setRange(0, 65)
        bar.setValue(round(min(value, 65)))
        bar.setTextVisible(False)
        bar.setProperty("signalRole", role)
        bar.style().unpolish(bar)
        bar.style().polish(bar)
    return satellites


class MetricPlot(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(132)
        self.series = []
        self.axis = ""
        self.xrange = None
        self.setAccessibleName("实测指标图")

    def show_data(self, series, axis, xrange=None):
        self.series, self.axis, self.xrange = series, axis, xrange
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        theme = current_theme(self)
        p.fillRect(self.rect(), QColor(theme.surface))
        p.setPen(QColor(theme.text))
        values = [(x, y) for _, points in self.series for x, y in points if y is not None and isfinite(y)]
        if not values:
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "暂无实测数据")
            return
        xs, ys = zip(*values)
        xmin, xmax = self.xrange or (min(xs), max(xs))
        ymin, ymax = min(ys), max(ys)
        if xmin == xmax:
            xmin, xmax = xmin - 0.5, xmax + 0.5
        if ymin == ymax:
            ymin, ymax = ymin - 1, ymax + 1
        left, right, top, bottom = 50, self.width() - 20, 15, self.height() - 35
        if right <= left or bottom <= top:
            return
        for step in range(5):
            height = bottom - step * (bottom - top) / 4
            p.setPen(QColor(theme.border))
            p.drawLine(QPointF(left, height), QPointF(right, height))
            p.setPen(QColor(theme.muted))
            p.drawText(QPointF(4, height + 4), f"{ymin + step * (ymax - ymin) / 4:.1f}")
        p.drawText(QPointF(left, bottom + 16), f"{xmin:g}")
        p.drawText(QPointF(right - 27, bottom + 16), f"{xmax:g}")
        p.drawText(QPointF(left + (right - left) / 3, bottom + 30), self.axis)
        for role, points in self.series:
            p.setPen(QPen(semantic_color(theme, role), 1.8))
            previous = None
            for x, y in points:
                if y is None or not isfinite(y):
                    previous = None
                    continue
                point = QPointF(left + (x - xmin) * (right - left) / (xmax - xmin),
                                bottom - (y - ymin) * (bottom - top) / (ymax - ymin))
                if previous is not None:
                    p.drawLine(previous, point)
                p.drawEllipse(point, 2.6, 2.6)
                previous = point
