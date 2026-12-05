"""Left sidebar with Page Thumbnails (and page operations) and Document Fonts list."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from app.models import DocumentFontInfo


class SidebarPanel(QWidget):
    """Left panel housing page thumbnails and document font diagnostics."""

    pageSelected = Signal(int)
    rotatePageRequested = Signal(int, int)   # (page_index, degrees)
    insertBlankRequested = Signal(int)       # (insert_at_index)
    duplicatePageRequested = Signal(int)
    deletePageRequested = Signal(int)
    movePageRequested = Signal(int, int)     # (from_idx, to_idx)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setMinimumWidth(205)
        self.setMaximumWidth(270)
        self._suppress_select = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 8, 6, 8)
        lay.setSpacing(6)

        self._tabs = QTabWidget()
        lay.addWidget(self._tabs)

        # --- Tab 1: Pages ---
        pages_tab = QWidget()
        p_lay = QVBoxLayout(pages_tab)
        p_lay.setContentsMargins(2, 6, 2, 2)
        p_lay.setSpacing(6)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(4)
        self._btn_add_page = QPushButton("+ Page")
        self._btn_add_page.setToolTip("Insert a blank page after the current page")
        self._btn_add_page.clicked.connect(self._on_insert_after)
        btn_row.addWidget(self._btn_add_page)

        self._btn_rot_page = QPushButton("Rotate")
        self._btn_rot_page.setToolTip("Rotate current page 90° clockwise")
        self._btn_rot_page.clicked.connect(self._on_rotate_current)
        btn_row.addWidget(self._btn_rot_page)

        self._btn_del_page = QPushButton("Delete")
        self._btn_del_page.setToolTip("Delete current page")
        self._btn_del_page.clicked.connect(self._on_delete_current)
        btn_row.addWidget(self._btn_del_page)
        p_lay.addLayout(btn_row)

        self._pages_list = QListWidget()
        self._pages_list.setViewMode(QListWidget.ViewMode.IconMode)
        self._pages_list.setIconSize(QSize(136, 176))
        self._pages_list.setGridSize(QSize(166, 204))
        self._pages_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self._pages_list.setMovement(QListWidget.Movement.Static)
        self._pages_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._pages_list.customContextMenuRequested.connect(self._show_page_menu)
        self._pages_list.currentRowChanged.connect(self._on_row_changed)
        p_lay.addWidget(self._pages_list, 1)

        self._tabs.addTab(pages_tab, "Pages")

        # --- Tab 2: Document Fonts ---
        fonts_tab = QWidget()
        f_lay = QVBoxLayout(fonts_tab)
        f_lay.setContentsMargins(2, 6, 2, 2)
        f_lay.setSpacing(6)

        hint = QLabel("Fonts detected in the open PDF and how edits match them:")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #8b95a5; font-size: 11px;")
        f_lay.addWidget(hint)

        self._fonts_list = QListWidget()
        f_lay.addWidget(self._fonts_list, 1)
        self._tabs.addTab(fonts_tab, "PDF Fonts")

    def set_thumbnails(
        self,
        thumbs: list[tuple[bytes, int, int, int]],
        current_page: int,
    ) -> None:
        """Populate page thumbnails."""
        self._suppress_select = True
        self._pages_list.clear()
        for idx, (rgb, w, h, stride) in enumerate(thumbs):
            qimg = QImage(rgb, w, h, stride, QImage.Format.Format_RGB888).copy()
            pix = QPixmap.fromImage(qimg)
            item = QListWidgetItem(QIcon(pix), f"Page {idx + 1}")
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self._pages_list.addItem(item)
        if 0 <= current_page < self._pages_list.count():
            self._pages_list.setCurrentRow(current_page)
        self._suppress_select = False

    def select_page(self, page_index: int) -> None:
        self._suppress_select = True
        if 0 <= page_index < self._pages_list.count():
            self._pages_list.setCurrentRow(page_index)
        self._suppress_select = False

    def set_document_fonts(self, fonts: list[DocumentFontInfo]) -> None:
        """Populate the PDF Fonts diagnostic tab."""
        self._fonts_list.clear()
        if not fonts:
            self._fonts_list.addItem("No embedded fonts in document yet.")
            return
        for info in fonts:
            embed_status = (
                "Embedded (Full)"
                if info.has_usable_cmap
                else ("Embedded (Subset)" if info.is_subset else "Unembedded / Type1")
            )
            text = (
                f"{info.clean_name}\n"
                f"  {embed_status} • {info.font_type}\n"
                f"  → {info.resolved_label}"
            )
            self._fonts_list.addItem(text)

    def _on_row_changed(self, row: int) -> None:
        if not self._suppress_select and row >= 0:
            self.pageSelected.emit(row)

    def _on_insert_after(self) -> None:
        cur = max(0, self._pages_list.currentRow())
        self.insertBlankRequested.emit(cur + 1)

    def _on_rotate_current(self) -> None:
        cur = self._pages_list.currentRow()
        if cur >= 0:
            self.rotatePageRequested.emit(cur, 90)

    def _on_delete_current(self) -> None:
        cur = self._pages_list.currentRow()
        if cur >= 0:
            self.deletePageRequested.emit(cur)

    def _show_page_menu(self, pos) -> None:
        item = self._pages_list.itemAt(pos)
        if item is None:
            return
        idx = self._pages_list.row(item)
        total = self._pages_list.count()
        menu = QMenu(self)
        act_rot_r = menu.addAction("Rotate 90° Clockwise")
        act_rot_l = menu.addAction("Rotate 90° Counter-Clockwise")
        menu.addSeparator()
        act_dup = menu.addAction("Duplicate Page")
        act_ins = menu.addAction("Insert Blank Page After")
        menu.addSeparator()
        act_up = menu.addAction("Move Up")
        act_up.setEnabled(idx > 0)
        act_dn = menu.addAction("Move Down")
        act_dn.setEnabled(idx < total - 1)
        menu.addSeparator()
        act_del = menu.addAction("Delete Page")
        act_del.setEnabled(total > 1)

        chosen = menu.exec(self._pages_list.mapToGlobal(pos))
        if chosen == act_rot_r:
            self.rotatePageRequested.emit(idx, 90)
        elif chosen == act_rot_l:
            self.rotatePageRequested.emit(idx, -90)
        elif chosen == act_dup:
            self.duplicatePageRequested.emit(idx)
        elif chosen == act_ins:
            self.insertBlankRequested.emit(idx + 1)
        elif chosen == act_up:
            self.movePageRequested.emit(idx, idx - 1)
        elif chosen == act_dn:
            self.movePageRequested.emit(idx, idx + 1)
        elif chosen == act_del:
            self.deletePageRequested.emit(idx)
