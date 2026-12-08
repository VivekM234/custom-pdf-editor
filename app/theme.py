"""Modern dark-slate desktop stylesheet and UI palette helpers."""

APP_STYLESHEET = """
QMainWindow, QDialog {
    background-color: #181a1f;
    color: #e6e9ef;
    font-family: -apple-system, "SF Pro Text", "Helvetica Neue", "Segoe UI", Arial, sans-serif;
    font-size: 13px;
}

QMenuBar {
    background-color: #1e2128;
    color: #e6e9ef;
    border-bottom: 1px solid #2c313c;
    padding: 2px 6px;
}
QMenuBar::item {
    padding: 5px 10px;
    border-radius: 4px;
    background: transparent;
}
QMenuBar::item:selected {
    background-color: #2f3542;
}

QMenu {
    background-color: #22262e;
    color: #e6e9ef;
    border: 1px solid #353b48;
    padding: 4px;
}
QMenu::item {
    padding: 6px 24px 6px 12px;
    border-radius: 4px;
}
QMenu::item:selected {
    background-color: #3b82f6;
    color: #ffffff;
}
QMenu::separator {
    height: 1px;
    background: #333945;
    margin: 4px 8px;
}

QToolBar {
    background-color: #1e2128;
    border-bottom: 1px solid #2c313c;
    spacing: 6px;
    padding: 4px 8px;
}
QToolBar::separator {
    width: 1px;
    background-color: #333945;
    margin: 4px 4px;
}

QToolButton, QPushButton {
    background-color: #262a33;
    color: #e6e9ef;
    border: 1px solid #353b48;
    border-radius: 5px;
    padding: 5px 10px;
    font-weight: 500;
}
QToolButton:hover, QPushButton:hover {
    background-color: #303642;
    border-color: #4b5565;
}
QToolButton:pressed, QPushButton:pressed {
    background-color: #1f242d;
}
QToolButton:checked {
    background-color: #2563eb;
    border-color: #3b82f6;
    color: #ffffff;
}
QToolButton:disabled, QPushButton:disabled {
    color: #6b7280;
    background-color: #1e2128;
    border-color: #282c34;
}

QPushButton#PrimaryBtn {
    background-color: #2563eb;
    border-color: #3b82f6;
    color: #ffffff;
    font-weight: 600;
}
QPushButton#PrimaryBtn:hover {
    background-color: #1d4ed8;
}
QPushButton#DangerBtn {
    background-color: #3b1f24;
    border-color: #7f1d1d;
    color: #fca5a5;
}
QPushButton#DangerBtn:hover {
    background-color: #991b1b;
    color: #ffffff;
}

QComboBox, QDoubleSpinBox, QSpinBox, QLineEdit {
    background-color: #15171c;
    color: #e6e9ef;
    border: 1px solid #353b48;
    border-radius: 5px;
    padding: 4px 8px;
    min-height: 22px;
}
QComboBox:focus, QDoubleSpinBox:focus, QSpinBox:focus, QLineEdit:focus {
    border-color: #3b82f6;
}
QComboBox::drop-down {
    border: none;
    width: 20px;
}
QComboBox QAbstractItemView {
    background-color: #22262e;
    color: #e6e9ef;
    selection-background-color: #2563eb;
    border: 1px solid #353b48;
}

QTabWidget::pane {
    border: none;
    background-color: #1b1e24;
}
QTabBar::tab {
    background-color: #16181d;
    color: #9aa4b2;
    padding: 7px 14px;
    border-bottom: 2px solid transparent;
    font-weight: 600;
}
QTabBar::tab:selected {
    color: #ffffff;
    background-color: #1b1e24;
    border-bottom: 2px solid #3b82f6;
}

QListWidget {
    background-color: #181b20;
    border: 1px solid #2a2e37;
    border-radius: 6px;
    outline: none;
    padding: 4px;
}
QListWidget::item {
    border-radius: 6px;
    padding: 6px;
    margin: 2px 0px;
    color: #dce1ea;
}
QListWidget::item:selected {
    background-color: #2563eb;
    color: #ffffff;
}
QListWidget::item:hover:!selected {
    background-color: #262b35;
}

QScrollArea {
    border: none;
    background: transparent;
}

QLabel#SectionHeader {
    font-size: 11px;
    font-weight: 700;
    color: #8b95a5;
    text-transform: uppercase;
    letter-spacing: 0.8px;
    padding-top: 6px;
}

QFrame#Card {
    background-color: #20242c;
    border: 1px solid #2e3440;
    border-radius: 8px;
}

QStatusBar {
    background-color: #181a1f;
    color: #9aa4b2;
    border-top: 1px solid #2c313c;
}

QSplitter::handle {
    background-color: #2c313c;
    width: 1px;
    height: 1px;
}
"""
