"""Desktop entry point for Custom PDF Editor."""

from __future__ import annotations

import ctypes
import sys
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from app.main_window import MainWindow, resolve_asset_path
from app.theme import APP_STYLESHEET


def main() -> int:
    """Launch the Custom PDF Editor desktop application."""
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "CustomPdfEditor.Desktop.1"
            )
        except Exception:
            pass

    app = QApplication(sys.argv)
    app.setApplicationName("Custom PDF Editor")
    app.setStyle("Fusion")
    app.setStyleSheet(APP_STYLESHEET)

    ico = resolve_asset_path("app_icon.ico") or resolve_asset_path("app_icon.png")
    if ico:
        app.setWindowIcon(QIcon(ico))

    initial_pdf = sys.argv[1] if len(sys.argv) > 1 else None
    window = MainWindow(initial_file=initial_pdf)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
