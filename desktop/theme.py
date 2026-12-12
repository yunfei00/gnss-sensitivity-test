"""Shared desktop color and typography tokens."""
from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette


@dataclass(frozen=True)
class Theme:
    name: str
    background: str
    surface: str
    layer: str
    border: str
    text: str
    muted: str
    accent: str
    on_accent: str
    header: str
    header_end: str
    selected: str
    success: str
    danger: str
    caution: str
    signal: str


THEMES = {
    "blue": Theme("专业蓝", "#EDF3FB", "#FFFFFF", "#E4EDF9", "#C9D8EB", "#17283E", "#50647B", "#2468C9", "#FFFFFF", "#153C79", "#255691", "#D8E8FF", "#008A69", "#A93232", "#795006", "#286DBA"),
    "space": Theme("深空黑", "#080F1C", "#121E2E", "#19293D", "#344860", "#E4EDF7", "#A2B5CB", "#38BDF8", "#071728", "#102238", "#183654", "#24415A", "#38D9A9", "#FF9999", "#FFD391", "#78BEFF"),
    "white": Theme("极简白", "#F3F4F6", "#FFFFFF", "#E9EBEF", "#D1D5DB", "#171B22", "#606977", "#374151", "#FFFFFF", "#303946", "#4D5867", "#DFE4EA", "#16785F", "#A63337", "#795006", "#2368A7"),
    "sakura": Theme("樱雾粉", "#FFF3F7", "#FFFFFF", "#FAE6EE", "#E2C1CB", "#41273A", "#77546B", "#A92E68", "#FFFFFF", "#A42F65", "#C35B83", "#F6DCE7", "#13785E", "#A32E43", "#795006", "#387DC5"),
}


def current_theme(widget):
    while widget is not None:
        if (key := widget.property("themeKey")) in THEMES:
            return THEMES[key]
        widget = widget.parentWidget()
    return THEMES["blue"]


def semantic_color(theme, role):
    return QColor({"PASS": theme.success, "FAIL": theme.danger, "INVALID": theme.caution,
                   "LINK": theme.signal}.get(role, theme.text))


def apply_theme(window, key, base_style):
    theme = THEMES[key]
    window.setProperty("themeKey", key)
    palette = QPalette()
    for name, color in {
        "Window": theme.background, "Base": theme.surface, "AlternateBase": theme.layer,
        "Text": theme.text, "WindowText": theme.text, "ButtonText": theme.text,
        "Button": theme.surface, "Highlight": theme.selected, "HighlightedText": theme.text,
        "ToolTipBase": theme.surface, "ToolTipText": theme.text, "Link": theme.signal,
    }.items():
        palette.setColor(getattr(QPalette.ColorRole, name), QColor(color))
    window.setPalette(palette)
    tokens = {
        "#eef2f7": theme.background, "#17283e": theme.text, "#50647b": theme.muted,
        "#9d3328": theme.danger, "#ffffff": theme.surface, "#d6e0eb": theme.border,
        "#142941": theme.header, "#c7d7eb": "#F8EDF5", "#29435f": theme.header_end,
        "#425870": theme.muted, "#e5ecf4": theme.layer, "#dbeafe": theme.selected,
        "#154685": theme.text, "#9fc1e9": theme.accent, "#abbcd0": theme.border,
        "#e9f2fc": theme.layer, "#5886b9": theme.accent, "#1956a5": theme.accent,
        "#134887": theme.accent, "#d1a29b": theme.border, "#e7edf4": theme.layer,
        "#64778e": theme.muted, "#d4dee9": theme.border, "#bedbfa": theme.selected,
        "#2266b2": theme.accent, "#edf2f7": theme.layer, "#f2f6fb": theme.layer,
        "#dfe8f1": theme.border, "#d7e9fd": theme.selected, "#e6eef7": theme.layer,
        "#263e59": theme.text, "#dbe5f1": theme.layer, "#2774c4": theme.accent,
    }
    import re
    style = re.sub(r"#[0-9a-f]{6}\b|\bwhite\b", lambda match: tokens.get(match[0], theme.surface), base_style)
    window.setStyleSheet(style + f"""
        QFrame#topbar {{ background: qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 {theme.header},stop:1 {theme.header_end}); }}
        QFrame#topbar QLabel {{ color:#FFFFFF; }}
        QFrame#topbar QLabel#modeBadge {{ color:#FFFFFF; background:{theme.header}; padding:4px 8px; }}
        QLabel#modeBadge[simulated="true"] {{ color:{theme.on_accent}; background:{theme.accent}; padding:3px 7px; border-radius:5px; }}
        QFrame#statusShelf QPushButton {{ padding:3px 7px; min-height:18px; }}
        QLabel#currentTestPower {{ color:{theme.signal}; font-size:22px; font-weight:700; }}
        QFrame#navigation, QFrame#statusShelf {{ background:{theme.layer}; border:1px solid {theme.border}; }}
        QToolButton {{ background:{theme.surface}; color:{theme.text}; border:1px solid {theme.border}; padding:4px 7px; border-radius:5px; }}
        QFrame#navigation QToolButton {{ text-align:left; padding:8px 6px; border-radius:5px; }}
        QFrame#navigation QToolButton:checked {{ background:{theme.selected}; border-left:3px solid {theme.accent}; font-weight:700; }}
        QToolButton:hover, QMenu::item:selected {{ background:{theme.selected}; }}
        QPushButton[role="primary"] {{ color:{theme.on_accent}; }}
        QPushButton[role="primary"]:disabled {{ color:{theme.muted}; }}
        QTabBar::tab {{ padding:4px 9px; }}
        QFrame[role="card"] {{ border-radius:7px; }}
        QMenu, QComboBox QAbstractItemView, QToolTip, QTextBrowser {{ background:{theme.surface}; color:{theme.text}; }}
        QScrollBar:vertical, QScrollBar:horizontal {{ background:{theme.layer}; }}
        QScrollBar::handle {{ background:{theme.border}; border-radius:4px; min-height:20px; min-width:20px; }}
        QScrollBar::add-line, QScrollBar::sub-line {{ width:0; height:0; }}
        QScrollBar::add-page, QScrollBar::sub-page {{ background:transparent; }}
        QSplitter::handle {{ background:{theme.border}; }}
        QPlainTextEdit[role="terminal"] {{ font-family:Consolas, monospace; }}
        QProgressBar[signalRole="PASS"]::chunk {{ background:{theme.success}; }}
        QProgressBar[signalRole="LINK"]::chunk {{ background:{theme.signal}; }}
    """)
    from PySide6.QtWidgets import QTableWidget
    for table in window.findChildren(QTableWidget):
        for row in range(table.rowCount()):
            for column in range(table.columnCount()):
                item = table.item(row, column)
                if item and (role := item.data(Qt.ItemDataRole.UserRole + 1)):
                    item.setForeground(semantic_color(theme, role))
    window.update()
