"""White and blue theme shared by the whole application."""

from PyQt6 import QtGui, QtWidgets

PRIMARY = "#1a73e8"
PRIMARY_DARK = "#174ea6"
LIGHT = "#e8f0fe"
WHITE = "#ffffff"
TEXT = "#202124"
BORDER = "#dadce0"
RED = "#e63946"
GREEN = "#34a853"
AMBER = "#f29900"

STYLESHEET = f"""
QMainWindow, QWidget {{ background-color: {WHITE}; color: {TEXT}; }}
QGroupBox {{
    border: 1px solid {BORDER}; border-radius: 8px; margin-top: 1.2ex;
    font-weight: bold; background-color: {WHITE};
}}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 3px; color: {PRIMARY}; }}
QPushButton {{
    background-color: {PRIMARY}; color: white; border: none; border-radius: 4px;
    padding: 6px 16px; font-weight: bold;
}}
QPushButton:hover {{ background-color: {PRIMARY_DARK}; }}
QPushButton:disabled {{ background-color: {BORDER}; color: #9aa0a6; }}
QPushButton#recordButton {{ font-size: 16px; padding: 8px; }}
QPushButton#recordButton[recording="true"] {{ background-color: {RED}; }}
QComboBox, QLineEdit {{
    border: 1px solid {BORDER}; border-radius: 4px; padding: 5px; background-color: {WHITE};
    selection-background-color: {LIGHT}; selection-color: {TEXT};
}}
QComboBox:disabled, QLineEdit:disabled {{ color: #9aa0a6; }}
QComboBox::drop-down {{ border: none; width: 20px; }}
QProgressBar {{ border: 1px solid {BORDER}; border-radius: 4px; background-color: {WHITE};
    text-align: center; max-height: 10px; }}
QProgressBar::chunk {{ background-color: {PRIMARY}; }}
QMenuBar {{ background-color: {WHITE}; color: {TEXT}; }}
QMenuBar::item:selected, QMenu::item:selected {{ background-color: {LIGHT}; color: {TEXT}; }}
QMenu {{ background-color: {WHITE}; color: {TEXT}; border: 1px solid {BORDER}; }}
"""


def apply(app: QtWidgets.QApplication) -> None:
    app.setStyle("Fusion")
    pal = app.palette()
    roles = QtGui.QPalette.ColorRole
    for role, color in (
        (roles.Window, WHITE), (roles.WindowText, TEXT), (roles.Base, WHITE),
        (roles.AlternateBase, "#f8f9fa"), (roles.ToolTipBase, WHITE),
        (roles.ToolTipText, TEXT), (roles.Text, TEXT), (roles.Button, PRIMARY),
        (roles.ButtonText, WHITE), (roles.Highlight, PRIMARY), (roles.HighlightedText, WHITE),
    ):
        pal.setColor(role, QtGui.QColor(color))
    app.setPalette(pal)
    app.setStyleSheet(STYLESHEET)
