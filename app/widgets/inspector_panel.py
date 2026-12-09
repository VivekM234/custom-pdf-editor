"""Right inspector panel showing auto-detected font, typography controls, live PDF output preview, and pending edits."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import (
    QColorDialog,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.models import ResolvedFont, TextEdit


_BADGE_STYLES = {
    "embedded_exact": ("#064e3b", "#6ee7b7", "#10b981"),
    "system_exact": ("#1e3a8a", "#93c5fd", "#3b82f6"),
    "custom_file": ("#4c1d95", "#ddd6fe", "#8b5cf6"),
    "style_fallback": ("#78350f", "#fde68a", "#f59e0b"),
}


class InspectorPanel(QWidget):
    """Inspector sidebar for font resolution, live PDF output preview, and pending edits."""

    fontFamilyChanged = Signal(str)       # selected family name
    fontSizeChanged = Signal(float)       # new size in pt
    boldToggled = Signal(bool)
    italicToggled = Signal(bool)
    colorChanged = Signal(tuple)          # (r, g, b)
    customFontChosen = Signal(str)        # path to .ttf/.otf
    revertRequested = Signal(str)         # edit_id
    deleteRequested = Signal(str)         # edit_id
    pendingEditClicked = Signal(int, str) # (page_index, edit_id)
    startWritingModeRequested = Signal()
    moveBlockModeRequested = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setMinimumWidth(280)
        self.setMaximumWidth(350)
        self._current_edit_id: Optional[str] = None
        self._current_color = (0, 0, 0)
        self._updating_ui = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        outer.addWidget(scroll)

        body = QWidget()
        scroll.setWidget(body)
        root = QVBoxLayout(body)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(10)

        # --- Auto-Detected Document Font Card (shown when idle) ---
        lbl_title = QLabel("FONT & TEXT INSPECTOR")
        lbl_title.setObjectName("SectionHeader")
        root.addWidget(lbl_title)

        self._idle_card = QFrame()
        self._idle_card.setObjectName("Card")
        idle_lay = QVBoxLayout(self._idle_card)
        idle_lay.setContentsMargins(10, 10, 10, 10)
        idle_lay.setSpacing(8)

        self._detected_font_lbl = QLabel("Auto-Detected PDF Font: —")
        self._detected_font_lbl.setWordWrap(True)
        self._detected_font_lbl.setStyleSheet("font-weight: 600; color: #e2e8f0;")
        idle_lay.addWidget(self._detected_font_lbl)

        self._idle_hint = QLabel(
            "• Click any existing text to place a cursor right at that letter.\n"
            "• Double-click blank space (or click below) to start typing in the detected font."
        )
        self._idle_hint.setWordWrap(True)
        self._idle_hint.setStyleSheet("color: #9aa4b2; font-size: 12px;")
        idle_lay.addWidget(self._idle_hint)

        self._btn_write_detected = QPushButton("Start Writing in Detected Font")
        self._btn_write_detected.setObjectName("PrimaryBtn")
        self._btn_write_detected.clicked.connect(self.startWritingModeRequested)
        idle_lay.addWidget(self._btn_write_detected)
        root.addWidget(self._idle_card)

        # --- Active Edit Card ---
        self._card = QFrame()
        self._card.setObjectName("Card")
        card_lay = QVBoxLayout(self._card)
        card_lay.setContentsMargins(10, 10, 10, 10)
        card_lay.setSpacing(8)

        self._badge_lbl = QLabel("Exact Font Match")
        self._badge_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_lay.addWidget(self._badge_lbl)

        self._note_lbl = QLabel("")
        self._note_lbl.setWordWrap(True)
        self._note_lbl.setStyleSheet("color: #a6b0bf; font-size: 11px;")
        card_lay.addWidget(self._note_lbl)

        self._orig_font_lbl = QLabel("PDF Font: -")
        self._orig_font_lbl.setWordWrap(True)
        self._orig_font_lbl.setStyleSheet("color: #cbd5e1; font-size: 12px;")
        card_lay.addWidget(self._orig_font_lbl)

        # Live PyMuPDF Output Preview box
        prev_hdr = QLabel("LIVE PDF OUTPUT PREVIEW")
        prev_hdr.setObjectName("SectionHeader")
        card_lay.addWidget(prev_hdr)

        self._preview_frame = QFrame()
        self._preview_frame.setStyleSheet(
            "background-color: #ffffff; border: 1px solid #353b48; border-radius: 6px;"
        )
        prev_lay = QVBoxLayout(self._preview_frame)
        prev_lay.setContentsMargins(6, 6, 6, 6)
        self._preview_img_lbl = QLabel("Type to preview rendered PDF output")
        self._preview_img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._preview_img_lbl.setMinimumHeight(64)
        self._preview_img_lbl.setMaximumHeight(130)
        self._preview_img_lbl.setStyleSheet("color: #64748b; font-size: 11px; border: none;")
        prev_lay.addWidget(self._preview_img_lbl)
        card_lay.addWidget(self._preview_frame)

        # Family selector
        card_lay.addWidget(QLabel("Font Family:"))
        self._family_combo = QComboBox()
        self._family_combo.setEditable(False)
        self._family_combo.currentTextChanged.connect(self._on_family_changed)
        card_lay.addWidget(self._family_combo)

        # Size + Bold + Italic row
        row_style = QHBoxLayout()
        row_style.setSpacing(6)
        self._size_spin = QDoubleSpinBox()
        self._size_spin.setRange(4.0, 240.0)
        self._size_spin.setDecimals(1)
        self._size_spin.setSingleStep(0.5)
        self._size_spin.setSuffix(" pt")
        self._size_spin.valueChanged.connect(self._on_size_changed)
        row_style.addWidget(self._size_spin, 1)

        self._bold_btn = QPushButton("B")
        self._bold_btn.setCheckable(True)
        self._bold_btn.setFixedWidth(34)
        self._bold_btn.setStyleSheet("font-weight: 800;")
        self._bold_btn.toggled.connect(self._on_bold_toggled)
        row_style.addWidget(self._bold_btn)

        self._italic_btn = QPushButton("I")
        self._italic_btn.setCheckable(True)
        self._italic_btn.setFixedWidth(34)
        self._italic_btn.setStyleSheet("font-style: italic; font-weight: 600;")
        self._italic_btn.toggled.connect(self._on_italic_toggled)
        row_style.addWidget(self._italic_btn)
        card_lay.addLayout(row_style)

        # Color row
        row_col = QHBoxLayout()
        row_col.setSpacing(8)
        row_col.addWidget(QLabel("Color:"))
        self._color_btn = QPushButton("#000000")
        self._color_btn.clicked.connect(self._pick_color)
        row_col.addWidget(self._color_btn, 1)
        card_lay.addLayout(row_col)

        # Custom font file loader
        self._custom_font_btn = QPushButton("Load Custom .ttf / .otf Font...")
        self._custom_font_btn.clicked.connect(self._browse_custom_font)
        card_lay.addWidget(self._custom_font_btn)

        # Move Paragraph Block shortcut
        self._move_block_btn = QPushButton("✥ Move Paragraph Block")
        self._move_block_btn.setToolTip(
            "Switch to Move Blocks mode to drag this entire paragraph together with snapping guidelines"
        )
        self._move_block_btn.clicked.connect(self.moveBlockModeRequested)
        card_lay.addWidget(self._move_block_btn)

        # Revert & Delete row
        row_act = QHBoxLayout()
        row_act.setSpacing(6)
        self._revert_btn = QPushButton("Revert Original")
        self._revert_btn.clicked.connect(self._on_revert_clicked)
        row_act.addWidget(self._revert_btn)

        self._delete_btn = QPushButton("Delete Text")
        self._delete_btn.setObjectName("DangerBtn")
        self._delete_btn.clicked.connect(self._on_delete_clicked)
        row_act.addWidget(self._delete_btn)
        card_lay.addLayout(row_act)

        self._card.setVisible(False)
        root.addWidget(self._card)

        # --- Pending Edits Section ---
        lbl_edits = QLabel("PENDING EDITS")
        lbl_edits.setObjectName("SectionHeader")
        root.addWidget(lbl_edits)

        self._edits_list = QListWidget()
        self._edits_list.setMinimumHeight(140)
        self._edits_list.itemClicked.connect(self._on_edit_list_clicked)
        root.addWidget(self._edits_list, 1)

    def set_detected_font_summary(self, summary: str) -> None:
        self._detected_font_lbl.setText(summary)

    def set_available_families(self, families: list[str]) -> None:
        """Populate the font family dropdown with available system families."""
        self._updating_ui = True
        current = self._family_combo.currentText()
        self._family_combo.clear()
        self._family_combo.addItems(families)
        if current:
            idx = self._family_combo.findText(current, Qt.MatchFlag.MatchFixedString)
            if idx >= 0:
                self._family_combo.setCurrentIndex(idx)
        self._updating_ui = False

    def set_live_preview_image(
        self, rgb_bytes: bytes, w: int, h: int, stride: int
    ) -> None:
        """Display a live PyMuPDF-rendered crop of the active text edit."""
        if w <= 0 or h <= 0 or not rgb_bytes:
            return
        qimg = QImage(rgb_bytes, w, h, stride, QImage.Format.Format_RGB888).copy()
        pix = QPixmap.fromImage(qimg)
        max_w = max(200, self._preview_frame.width() - 14)
        scaled = pix.scaled(
            max_w,
            120,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self._preview_img_lbl.setPixmap(scaled)

    def show_edit(self, edit: Optional[TextEdit], resolved: Optional[ResolvedFont]) -> None:
        """Update the inspector controls to reflect the selected TextEdit."""
        if edit is None or resolved is None:
            self._current_edit_id = None
            self._card.setVisible(False)
            self._idle_card.setVisible(True)
            return

        self._updating_ui = True
        self._current_edit_id = edit.edit_id
        self._idle_card.setVisible(False)
        self._card.setVisible(True)

        bg, fg, border = _BADGE_STYLES.get(
            resolved.source, ("#1e3a8a", "#93c5fd", "#3b82f6")
        )
        self._badge_lbl.setText(resolved.source_badge)
        self._badge_lbl.setStyleSheet(
            f"background-color: {bg}; color: {fg}; border: 1px solid {border}; "
            "border-radius: 4px; padding: 4px 8px; font-weight: 700; font-size: 11px;"
        )
        self._note_lbl.setText(resolved.note)
        self._orig_font_lbl.setText(
            f"PDF Font: {edit.font_name}\nMatched: {resolved.display_family}"
        )

        fam_target = resolved.qt_family
        idx = self._family_combo.findText(fam_target, Qt.MatchFlag.MatchFixedString)
        if idx < 0:
            self._family_combo.insertItem(0, fam_target)
            idx = 0
        self._family_combo.setCurrentIndex(idx)

        self._size_spin.setValue(edit.font_size)
        self._bold_btn.setChecked(edit.is_bold)
        self._italic_btn.setChecked(edit.is_italic)

        self._current_color = edit.color_rgb
        self._update_color_swatch(edit.color_rgb)
        self._revert_btn.setEnabled(not edit.is_new and edit.is_modified)
        self._updating_ui = False

    def refresh_pending_edits(self, edits: list[TextEdit]) -> None:
        """Rebuild the pending edits list."""
        self._edits_list.clear()
        modified = [e for e in edits if e.is_modified]
        if not modified:
            placeholder = QListWidgetItem("No unsaved edits yet")
            placeholder.setFlags(Qt.ItemFlag.NoItemFlags)
            self._edits_list.addItem(placeholder)
            return

        for ed in modified:
            if ed.deleted:
                summary = f"P{ed.page_index + 1} [Deleted]: {ed.original_text[:28]}"
            elif ed.is_new:
                summary = f"P{ed.page_index + 1} [Added]: {ed.new_text.replace(chr(10), ' ')[:28]}"
            else:
                old_s = ed.original_text.replace("\n", " ")[:14]
                new_s = ed.new_text.replace("\n", " ")[:16]
                summary = f"P{ed.page_index + 1}: \"{old_s}\" → \"{new_s}\""
            item = QListWidgetItem(summary)
            item.setData(Qt.ItemDataRole.UserRole, (ed.page_index, ed.edit_id))
            if ed.edit_id == self._current_edit_id:
                item.setSelected(True)
            self._edits_list.addItem(item)

    def _update_color_swatch(self, rgb: tuple[int, int, int]) -> None:
        r, g, b = rgb
        hex_c = f"#{r:02x}{g:02x}{b:02x}"
        luma = 0.299 * r + 0.587 * g + 0.114 * b
        txt_col = "#111111" if luma > 140 else "#ffffff"
        self._color_btn.setText(hex_c.upper())
        self._color_btn.setStyleSheet(
            f"background-color: {hex_c}; color: {txt_col}; border: 1px solid #4b5565;"
        )

    def _on_family_changed(self, fam: str) -> None:
        if not self._updating_ui and fam:
            self.fontFamilyChanged.emit(fam)

    def _on_size_changed(self, val: float) -> None:
        if not self._updating_ui:
            self.fontSizeChanged.emit(float(val))

    def _on_bold_toggled(self, checked: bool) -> None:
        if not self._updating_ui:
            self.boldToggled.emit(checked)

    def _on_italic_toggled(self, checked: bool) -> None:
        if not self._updating_ui:
            self.italicToggled.emit(checked)

    def _pick_color(self) -> None:
        r, g, b = self._current_color
        col = QColorDialog.getColor(QColor(r, g, b), self, "Select Text Color")
        if col.isValid():
            rgb = (col.red(), col.green(), col.blue())
            self._current_color = rgb
            self._update_color_swatch(rgb)
            self.colorChanged.emit(rgb)

    def _browse_custom_font(self) -> None:
        import os
        import sys
        from pathlib import Path

        if sys.platform == "darwin":
            start_dir = "/Library/Fonts" if os.path.isdir("/Library/Fonts") else str(Path.home())
        elif sys.platform == "win32":
            start_dir = r"C:\Windows\Fonts"
        else:
            start_dir = "/usr/share/fonts" if os.path.isdir("/usr/share/fonts") else str(Path.home())

        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Font File",
            start_dir,
            "Font Files (*.ttf *.otf *.ttc);;All Files (*)",
        )
        if path:
            self.customFontChosen.emit(path)

    def _on_revert_clicked(self) -> None:
        if self._current_edit_id:
            self.revertRequested.emit(self._current_edit_id)

    def _on_delete_clicked(self) -> None:
        if self._current_edit_id:
            self.deleteRequested.emit(self._current_edit_id)

    def _on_edit_list_clicked(self, item: QListWidgetItem) -> None:
        data = item.data(Qt.ItemDataRole.UserRole)
        if data:
            page_idx, edit_id = data
            self.pendingEditClicked.emit(int(page_idx), str(edit_id))
