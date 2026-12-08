"""Desktop entry point for Custom PDF Editor (Windows, macOS, Linux)."""

from __future__ import annotations

import ctypes
import os
import sys
from typing import Optional

from PySide6.QtCore import QEvent
from PySide6.QtGui import QFileOpenEvent, QIcon
from PySide6.QtWidgets import QApplication

from app.main_window import MainWindow, resolve_asset_path
from app.theme import APP_STYLESHEET


class PdfEditorApplication(QApplication):
    """QApplication subclass handling macOS Finder FileOpen events."""

    def __init__(self, argv: list[str]) -> None:
        super().__init__(argv)
        self.main_window: Optional[MainWindow] = None
        self.pending_file: Optional[str] = None

    def event(self, ev: QEvent) -> bool:
        if ev.type() == QEvent.Type.FileOpen:
            file_ev = ev  # type: ignore[assignment]
            if isinstance(file_ev, QFileOpenEvent):
                path = file_ev.file()
                if path and os.path.isfile(path):
                    if self.main_window is not None:
                        self.main_window.open_pdf(path)
                    else:
                        self.pending_file = path
                    return True
        return super().event(ev)


def main() -> int:
    """Launch the Custom PDF Editor desktop application."""
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "CustomPdfEditor.Desktop.1"
            )
        except Exception:
            pass

    app = PdfEditorApplication(sys.argv)
    app.setApplicationName("Custom PDF Editor")
    app.setStyle("Fusion")
    app.setStyleSheet(APP_STYLESHEET)

    if sys.platform == "win32":
        ico = resolve_asset_path("app_icon.ico") or resolve_asset_path("app_icon.png")
    else:
        ico = resolve_asset_path("app_icon.png") or resolve_asset_path("app_icon.ico")
    if ico:
        app.setWindowIcon(QIcon(ico))

    initial_pdf = sys.argv[1] if len(sys.argv) > 1 else app.pending_file
    window = MainWindow(initial_file=initial_pdf)
    app.main_window = window
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
