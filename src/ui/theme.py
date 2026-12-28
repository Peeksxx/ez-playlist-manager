"""Colors, the style sheet and the title bar, for the Windows light and dark themes."""

import ctypes
import re
import sys

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication

LIGHT = dict(accent="#1d72e8", ground="#ffffff", text="#222222", muted="#6e6e6e", faint="#9a9a9a", border="#e4e4e4",
             strong="#d0d0d0", panel="#f5f5f4", hover="#f2f2f2", selection="#cfe0f8", good="#2e8546",
             warning="#956000", danger="#c4372f", scroll="#cfcfcf")
DARK = dict(accent="#5c9ff2", ground="#1e1e1e", text="#d4d4d4", muted="#8f8f8f", faint="#6f6f6f", border="#333333",
            strong="#454545", panel="#262626", hover="#2a2a2a", selection="#2b4a70", good="#5fb374",
            warning="#d9a441", danger="#e0685f", scroll="#4a4a4a")

SHEET = """
QWidget { color: @text; }
QMainWindow, QDialog, QStackedWidget, QScrollArea, QScrollArea > QWidget > QWidget { background: @ground; }
QLabel { background: transparent; }
QLabel[kind="small"], QLabel[kind="muted"], QLabel[kind="group"] { color: @muted; }
QLabel[kind="small"], QLabel[kind="group"] { font-size: 12px; }
QLabel[kind="title"] { font-size: 23px; font-weight: 600; }
QLabel[kind="heading"] { font-size: 17px; font-weight: 600; }
QLabel[kind="strong"] { font-weight: 600; }
QLabel[kind="good"] { color: @good; } QLabel[kind="danger"] { color: @danger; }
QLabel[kind="code"] { font-family: "Cascadia Mono", "Consolas"; font-size: 12px; background: @panel;
    border: 1px solid @border; border-radius: 3px; padding: 7px 10px; }

QPushButton { background: @ground; border: 1px solid @strong; border-radius: 3px; padding: 0 13px; min-height: 26px; }
QPushButton:hover { background: @hover; } QPushButton:pressed { background: @border; }
QPushButton:focus { border-color: @accent; }
QPushButton:disabled { color: @faint; border-color: @border; }
QPushButton[kind="main"] { font-weight: 600; }
QPushButton[kind="text"], QPushButton[kind="link"] { background: transparent; border: 1px solid transparent;
    color: @muted; padding: 0 9px; min-height: 24px; }
QPushButton[kind="text"]:hover { background: @hover; color: @text; }
QPushButton[kind="text"]:disabled { color: @faint; background: transparent; }
QPushButton[kind="link"] { color: @accent; padding: 0; min-height: 18px; text-align: left; }
QPushButton[kind="link"]:hover { text-decoration: underline; }
QPushButton[kind="text"]:focus, QPushButton[kind="link"]:focus { border-color: @accent; }
QPushButton::menu-indicator { image: none; width: 0; }

QLineEdit, QPlainTextEdit, QSpinBox, QComboBox { background: @ground; border: 1px solid @strong; border-radius: 3px;
    padding: 0 9px; min-height: 26px; selection-background-color: @selection; selection-color: @text;
    placeholder-text-color: @faint; }
QPlainTextEdit { padding: 6px 5px; }
QLineEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QComboBox:focus { border-color: @accent; }
QLineEdit:disabled, QSpinBox:disabled, QComboBox:disabled { color: @faint; background: @panel; }
QComboBox::drop-down { border: none; width: 24px; }
QComboBox QAbstractItemView { background: @ground; border: 1px solid @strong; outline: none; padding: 3px 0;
    selection-background-color: @selection; selection-color: @text; }
QComboBox QAbstractItemView::item { min-height: 26px; padding: 0 9px; }

QMenu { background: @ground; border: 1px solid @strong; padding: 4px 0; menu-scrollable: 1; }
QMenu::item { padding: 5px 28px 6px 14px; }
QMenu::item:selected { background: @hover; } QMenu::item:disabled { color: @faint; }
QMenu::item:checked { color: @accent; font-weight: 600; }
QMenu::indicator { width: 0; }
QMenu::separator { height: 1px; background: @border; margin: 4px 0; }
QToolTip { background: @ground; color: @text; border: 1px solid @strong; padding: 4px 7px; font-size: 12px; }

QTreeView, QListView { background: @ground; border: none; outline: none; }
QListView[kind="box"] { border: 1px solid @strong; border-radius: 3px; }
QListView[kind="box"]::item { min-height: 28px; padding: 0 6px; color: @text; }
QListView[kind="box"]::item:hover { background: @hover; }
QListView[kind="box"]::item:selected { background: @selection; }
QHeaderView { background: @panel; border: none; border-top: 1px solid @border; border-bottom: 1px solid @border; }
QHeaderView::section { background: @panel; color: @muted; border: none; font-size: 12px; padding: 0 8px; }
QHeaderView::section:hover { color: @text; }

QScrollBar:vertical { background: transparent; width: 12px; margin: 0; }
QScrollBar:horizontal { background: transparent; height: 12px; margin: 0; }
QScrollBar::handle { background: @scroll; border: 3px solid @ground; border-radius: 6px; }
QScrollBar::handle:vertical { min-height: 36px; } QScrollBar::handle:horizontal { min-width: 36px; }
QScrollBar::handle:hover { background: @faint; }
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page { background: none; border: none;
    width: 0; height: 0; }

QTabBar { background: transparent; }
QTabBar::tab { background: transparent; color: @muted; border: none; border-bottom: 2px solid transparent;
    padding: 0; margin-right: 20px; height: 37px; }
QTabBar::tab:hover { color: @text; }
QTabBar::tab:selected { color: @text; font-weight: 600; border-bottom-color: @accent; }
QTabBar::tab:focus { color: @accent; }

QSplitter::handle { background: @border; }
QFrame[kind="line"] { background: @border; border: none; }
QWidget[kind="bar"] { background: @panel; }
QWidget[kind="callout"] { background: @panel; border-left: 3px solid @warning; }
QWidget[kind="error"] { background: @panel; border-left: 3px solid @danger; }
"""


class Theme(QObject):
    changed = Signal()

    def start(self, app):
        app.setStyle("Fusion")
        font = QFont("Segoe UI")
        font.setPixelSize(13)
        app.setFont(font)
        self.app = app
        app.styleHints().colorSchemeChanged.connect(lambda _: self.apply())
        self.apply()

    def apply(self):
        self.dark = self.app.styleHints().colorScheme() == Qt.ColorScheme.Dark
        self.hex = DARK if self.dark else LIGHT
        for name, value in self.hex.items():
            setattr(self, name, QColor(value))
        palette = QPalette()
        role = QPalette.ColorRole
        for names, color in (((role.Window, role.Base, role.Button, role.ToolTipBase), self.ground),
                             ((role.WindowText, role.Text, role.ButtonText, role.ToolTipText, role.HighlightedText),
                              self.text), ((role.AlternateBase,), self.panel), ((role.PlaceholderText,), self.faint),
                             ((role.Highlight,), self.selection), ((role.Accent, role.Link), self.accent),
                             ((role.Mid, role.Dark), self.strong)):
            for name in names:
                palette.setColor(name, color)
        self.app.setPalette(palette)
        self.app.setStyleSheet(re.sub(r"@(\w+)", lambda found: self.hex[found[1]], SHEET))
        for window in QApplication.topLevelWidgets():
            if window.isWindow() and window.testAttribute(Qt.WidgetAttribute.WA_WState_Created):
                self.frame(window)
        self.changed.emit()

    def frame(self, window):
        """Color the Windows title bar like the rest of the window."""
        if sys.platform != "win32" or window.windowType() not in (Qt.WindowType.Window, Qt.WindowType.Dialog):
            return

        def number(color):
            return color.red() | color.green() << 8 | color.blue() << 16

        handle = ctypes.c_void_p(int(window.winId()))
        for attribute, value in ((20, int(self.dark)), (34, number(self.strong)), (35, number(self.ground)),
                                 (36, number(self.text))):
            value = ctypes.c_int(value)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(handle, attribute, ctypes.byref(value), 4)


theme = Theme()


def font(pixels=13, strong=False):
    made = QFont("Segoe UI")
    made.setPixelSize(pixels)
    made.setWeight(QFont.Weight.DemiBold if strong else QFont.Weight.Normal)
    return made


def glyphs(pixels=16):
    made = QFont()
    made.setFamilies(["Segoe Fluent Icons", "Segoe MDL2 Assets"])
    made.setPixelSize(pixels)
    return made
