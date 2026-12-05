"""Slide-down Find & Replace bar that preserves each matched text run's original font."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QWidget,
)


class FindReplaceBar(QFrame):
    """Inline Find & Replace bar for searching and replacing PDF text in its original font."""

    findNextRequested = Signal(str, bool)          # (query, case_sensitive)
    findPrevRequested = Signal(str, bool)
    replaceOneRequested = Signal(str, str, bool)   # (query, replacement, case_sensitive)
    replaceAllRequested = Signal(str, str, bool)
    closed = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        self.setVisible(False)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 6, 10, 6)
        lay.setSpacing(6)

        lay.addWidget(QLabel("Find:"))
        self._find_input = QLineEdit()
        self._find_input.setPlaceholderText("Search text in PDF...")
        self._find_input.setFixedWidth(190)
        self._find_input.returnPressed.connect(self._on_find_next)
        lay.addWidget(self._find_input)

        lay.addWidget(QLabel("Replace:"))
        self._replace_input = QLineEdit()
        self._replace_input.setPlaceholderText("Replacement (same font)...")
        self._replace_input.setFixedWidth(190)
        lay.addWidget(self._replace_input)

        self._case_chk = QCheckBox("Match Case")
        lay.addWidget(self._case_chk)

        btn_prev = QPushButton("Prev")
        btn_prev.clicked.connect(self._on_find_prev)
        lay.addWidget(btn_prev)

        btn_next = QPushButton("Next")
        btn_next.clicked.connect(self._on_find_next)
        lay.addWidget(btn_next)

        btn_rep = QPushButton("Replace")
        btn_rep.clicked.connect(self._on_replace_one)
        lay.addWidget(btn_rep)

        btn_all = QPushButton("Replace All")
        btn_all.clicked.connect(self._on_replace_all)
        lay.addWidget(btn_all)

        self._status_lbl = QLabel("")
        self._status_lbl.setStyleSheet("color: #9aa4b2; padding: 0 6px;")
        lay.addWidget(self._status_lbl)

        lay.addStretch(1)

        btn_close = QPushButton("✕")
        btn_close.setFixedWidth(28)
        btn_close.clicked.connect(self.close_bar)
        lay.addWidget(btn_close)

    def open_bar(self) -> None:
        self.setVisible(True)
        self._find_input.setFocus()
        self._find_input.selectAll()

    def close_bar(self) -> None:
        self.setVisible(False)
        self._status_lbl.setText("")
        self.closed.emit()

    def set_status(self, message: str) -> None:
        self._status_lbl.setText(message)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.close_bar()
            event.accept()
            return
        super().keyPressEvent(event)

    def _on_find_next(self) -> None:
        self.findNextRequested.emit(self._find_input.text(), self._case_chk.isChecked())

    def _on_find_prev(self) -> None:
        self.findPrevRequested.emit(self._find_input.text(), self._case_chk.isChecked())

    def _on_replace_one(self) -> None:
        self.replaceOneRequested.emit(
            self._find_input.text(),
            self._replace_input.text(),
            self._case_chk.isChecked(),
        )

    def _on_replace_all(self) -> None:
        self.replaceAllRequested.emit(
            self._find_input.text(),
            self._replace_input.text(),
            self._case_chk.isChecked(),
        )
