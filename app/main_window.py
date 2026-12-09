"""Main desktop application window for the Custom PDF Editor."""

from __future__ import annotations

import copy
import os
import re
import uuid
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QStandardPaths, Qt, QTimer
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QCloseEvent,
    QDragEnterEvent,
    QDragMoveEvent,
    QDropEvent,
    QIcon,
    QKeySequence,
    QPixmap,
    QUndoCommand,
    QUndoStack,
)
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from app.models import ResolvedFont, TextEdit, TextRun
from app.pdf_engine import DetectedPdfStyle, PdfDocumentEngine, PdfPasswordRequiredError
from app.widgets.canvas_view import PdfCanvasView
from app.widgets.find_bar import FindReplaceBar
from app.widgets.inspector_panel import InspectorPanel
from app.widgets.sidebar_panel import SidebarPanel


def resolve_asset_path(filename: str) -> str:
    """Return absolute path to an asset in assets/ if it exists."""
    base = Path(__file__).resolve().parent.parent / "assets" / filename
    return str(base) if base.is_file() else ""


class TextEditSnapshotCommand(QUndoCommand):
    """Undoable command representing a before/after snapshot of a TextEdit."""

    def __init__(
        self,
        window: "MainWindow",
        edit_id: str,
        before: Optional[TextEdit],
        after: Optional[TextEdit],
        description: str,
    ) -> None:
        super().__init__(description)
        self._win = window
        self._edit_id = edit_id
        self._before = copy.deepcopy(before)
        self._after = copy.deepcopy(after)
        self._first_redo = True

    def redo(self) -> None:
        if self._first_redo:
            self._first_redo = False
            return
        self._win._apply_edit_snapshot(self._edit_id, copy.deepcopy(self._after))

    def undo(self) -> None:
        self._win._apply_edit_snapshot(self._edit_id, copy.deepcopy(self._before))


class BatchReplaceCommand(QUndoCommand):
    """Undoable command for Replace All operations across the PDF."""

    def __init__(
        self,
        window: "MainWindow",
        changes: list[tuple[str, Optional[TextEdit], Optional[TextEdit]]],
        description: str = "Replace All",
    ) -> None:
        super().__init__(description)
        self._win = window
        self._changes = [
            (eid, copy.deepcopy(b), copy.deepcopy(a)) for eid, b, a in changes
        ]
        self._first_redo = True

    def redo(self) -> None:
        if self._first_redo:
            self._first_redo = False
            return
        for eid, _, after in self._changes:
            self._win._apply_edit_snapshot(eid, copy.deepcopy(after), refresh=False)
        self._win._refresh_after_batch()

    def undo(self) -> None:
        for eid, before, _ in self._changes:
            self._win._apply_edit_snapshot(eid, copy.deepcopy(before), refresh=False)
        self._win._refresh_after_batch()


class MainWindow(QMainWindow):
    """Primary desktop window orchestrating PDF viewing, cursor-level same-font editing, and live preview."""

    def __init__(self, initial_file: Optional[str] = None) -> None:
        super().__init__()
        self.setWindowTitle("Custom PDF Editor")
        self.resize(1380, 880)
        self.setAcceptDrops(True)

        ico_path = resolve_asset_path("app_icon.ico") or resolve_asset_path("app_icon.png")
        if ico_path:
            self.setWindowIcon(QIcon(ico_path))

        self.engine = PdfDocumentEngine()
        self._edits: dict[str, TextEdit] = {}
        self._primary_style: Optional[DetectedPdfStyle] = None
        self._last_dir = (
            QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
            or str(Path.home())
        )
        self._current_page = 0
        self._selected_edit_id: Optional[str] = None
        self._active_editing_id: Optional[str] = None
        self._active_drag_block_id: Optional[str] = None
        self._pre_drag_snapshots: dict[str, Optional[TextEdit]] = {}
        self._snapshot_before_typing: Optional[TextEdit] = None
        self._page_structure_dirty = False
        self._undo_stack = QUndoStack(self)
        self._undo_stack.cleanChanged.connect(self._update_window_title)

        self._search_matches: list[tuple[int, str, tuple[float, float, float, float]]] = []
        self._search_cursor = -1

        self._live_preview_timer = QTimer(self)
        self._live_preview_timer.setSingleShot(True)
        self._live_preview_timer.setInterval(120)
        self._live_preview_timer.timeout.connect(self._render_inspector_live_preview)

        self._build_ui()
        self._build_menus_and_toolbar()

        QTimer.singleShot(50, self._warmup_system_fonts)
        if initial_file and os.path.isfile(initial_file):
            QTimer.singleShot(100, lambda: self.open_pdf(initial_file))

    def _warmup_system_fonts(self) -> None:
        self.engine.system_index.ensure_loaded()
        self.inspector.set_available_families(self.engine.system_index.list_families())

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.find_bar = FindReplaceBar()
        self.find_bar.findNextRequested.connect(lambda q, cs: self._find_step(q, cs, 1))
        self.find_bar.findPrevRequested.connect(lambda q, cs: self._find_step(q, cs, -1))
        self.find_bar.replaceOneRequested.connect(self._replace_current)
        self.find_bar.replaceAllRequested.connect(self._replace_all)
        self.find_bar.closed.connect(lambda: self.canvas.highlight_search_bbox(None))
        outer.addWidget(self.find_bar)

        self._stack = QStackedWidget()
        outer.addWidget(self._stack, 1)

        # Page 0: Welcome Screen
        welcome = QWidget()
        w_lay = QVBoxLayout(welcome)
        w_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)

        card = QFrame()
        card.setObjectName("Card")
        card.setFixedWidth(480)
        c_lay = QVBoxLayout(card)
        c_lay.setContentsMargins(32, 32, 32, 32)
        c_lay.setSpacing(14)

        png_path = resolve_asset_path("app_icon.png")
        if png_path:
            icon_lbl = QLabel()
            icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            icon_lbl.setPixmap(
                QPixmap(png_path).scaled(
                    72,
                    72,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )
            c_lay.addWidget(icon_lbl)

        title = QLabel("Custom PDF Editor")
        title.setStyleSheet("font-size: 24px; font-weight: 700; color: #f8fafc;")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        c_lay.addWidget(title)

        subtitle = QLabel(
            "Automatically detects the font in your PDF so you can click anywhere "
            "and edit text directly with a live cursor and real-time output preview."
        )
        subtitle.setWordWrap(True)
        subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        subtitle.setStyleSheet("color: #9aa4b2; font-size: 13px; line-height: 1.4;")
        c_lay.addWidget(subtitle)

        btn_open = QPushButton("Open PDF File...")
        btn_open.setObjectName("PrimaryBtn")
        btn_open.setMinimumHeight(38)
        btn_open.clicked.connect(self._action_open)
        c_lay.addWidget(btn_open)

        btn_new = QPushButton("Create Blank PDF")
        btn_new.setMinimumHeight(36)
        btn_new.clicked.connect(self._action_new_blank)
        c_lay.addWidget(btn_new)

        drop_hint = QLabel("Tip: Drag and drop any .pdf file onto this window to open it.")
        drop_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        drop_hint.setStyleSheet("color: #6b7280; font-size: 11px; padding-top: 4px;")
        c_lay.addWidget(drop_hint)

        w_lay.addWidget(card)
        self._stack.addWidget(welcome)

        # Page 1: Workspace Splitter
        splitter = QSplitter(Qt.Orientation.Horizontal)

        self.sidebar = SidebarPanel()
        self.sidebar.pageSelected.connect(self._go_to_page)
        self.sidebar.rotatePageRequested.connect(self._rotate_page)
        self.sidebar.insertBlankRequested.connect(self._insert_blank_page)
        self.sidebar.duplicatePageRequested.connect(self._duplicate_page)
        self.sidebar.deletePageRequested.connect(self._delete_page)
        self.sidebar.movePageRequested.connect(self._move_page)
        splitter.addWidget(self.sidebar)

        self.canvas = PdfCanvasView()
        self.canvas.runClicked.connect(self._on_run_clicked)
        self.canvas.startWritingAt.connect(self._on_start_writing_at)
        self.canvas.editSelected.connect(self._on_edit_selected)
        self.canvas.editTextChanged.connect(self._on_edit_text_changed)
        self.canvas.editTextCommitted.connect(self._on_edit_text_committed)
        self.canvas.editMoved.connect(self._on_edit_moved)
        self.canvas.blockDragPrepare.connect(self._on_block_drag_prepare)
        self.canvas.blockMoved.connect(self._on_block_moved)
        self.canvas.deleteRequested.connect(self._on_delete_requested)
        self.canvas.zoomChanged.connect(self._on_zoom_changed)
        self.canvas.selectionCleared.connect(self._on_selection_cleared)
        self.canvas.pdfFileDropped.connect(self._handle_dropped_pdf)
        splitter.addWidget(self.canvas)

        self.inspector = InspectorPanel()
        self.inspector.fontFamilyChanged.connect(self._on_inspector_family)
        self.inspector.fontSizeChanged.connect(self._on_inspector_size)
        self.inspector.boldToggled.connect(self._on_inspector_bold)
        self.inspector.italicToggled.connect(self._on_inspector_italic)
        self.inspector.colorChanged.connect(self._on_inspector_color)
        self.inspector.customFontChosen.connect(self._on_inspector_custom_font)
        self.inspector.revertRequested.connect(self._on_revert_requested)
        self.inspector.deleteRequested.connect(self._on_delete_requested)
        self.inspector.pendingEditClicked.connect(self._jump_to_edit)
        self.inspector.startWritingModeRequested.connect(self._activate_write_mode)
        self.inspector.moveBlockModeRequested.connect(self._activate_move_block_mode)
        splitter.addWidget(self.inspector)

        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 0)
        self._stack.addWidget(splitter)

        # Status bar
        self._status_page_lbl = QLabel("No document open")
        self._status_zoom_lbl = QLabel("135%")
        self.statusBar().addWidget(self._status_page_lbl, 1)
        self.statusBar().addPermanentWidget(self._status_zoom_lbl)

    def _build_menus_and_toolbar(self) -> None:
        menu_bar = self.menuBar()

        # File Menu
        m_file = menu_bar.addMenu("&File")
        self._act_new = QAction("&New Blank PDF", self, shortcut=QKeySequence.StandardKey.New)
        self._act_new.triggered.connect(self._action_new_blank)
        m_file.addAction(self._act_new)

        self._act_open = QAction("&Open PDF...", self, shortcut=QKeySequence.StandardKey.Open)
        self._act_open.triggered.connect(self._action_open)
        m_file.addAction(self._act_open)

        m_file.addSeparator()
        self._act_save = QAction("&Save", self, shortcut=QKeySequence.StandardKey.Save)
        self._act_save.triggered.connect(self._action_save)
        self._act_save.setEnabled(False)
        m_file.addAction(self._act_save)

        self._act_save_as = QAction("Save &As...", self, shortcut=QKeySequence("Ctrl+Shift+S"))
        self._act_save_as.triggered.connect(self._action_save_as)
        self._act_save_as.setEnabled(False)
        m_file.addAction(self._act_save_as)

        m_file.addSeparator()
        act_exit = QAction("E&xit", self, shortcut=QKeySequence.StandardKey.Quit)
        act_exit.triggered.connect(self.close)
        m_file.addAction(act_exit)

        # Edit Menu
        m_edit = menu_bar.addMenu("&Edit")
        self._act_undo = self._undo_stack.createUndoAction(self, "&Undo")
        self._act_undo.setShortcut(QKeySequence.StandardKey.Undo)
        m_edit.addAction(self._act_undo)

        self._act_redo = self._undo_stack.createRedoAction(self, "&Redo")
        self._act_redo.setShortcut(QKeySequence("Ctrl+Y"))
        m_edit.addAction(self._act_redo)

        m_edit.addSeparator()
        self._act_find = QAction("&Find && Replace...", self, shortcut=QKeySequence.StandardKey.Find)
        self._act_find.triggered.connect(self._open_find_bar)
        self._act_find.setEnabled(False)
        m_edit.addAction(self._act_find)

        # View Menu
        m_view = menu_bar.addMenu("&View")
        act_zoom_in = QAction("Zoom &In", self, shortcut=QKeySequence.StandardKey.ZoomIn)
        act_zoom_in.triggered.connect(lambda: self.canvas.set_zoom(self.canvas.zoom * 1.15))
        m_view.addAction(act_zoom_in)

        act_zoom_out = QAction("Zoom &Out", self, shortcut=QKeySequence.StandardKey.ZoomOut)
        act_zoom_out.triggered.connect(lambda: self.canvas.set_zoom(self.canvas.zoom / 1.15))
        m_view.addAction(act_zoom_out)

        act_fit_w = QAction("Fit &Width", self, shortcut=QKeySequence("Ctrl+1"))
        act_fit_w.triggered.connect(self.canvas.fit_width)
        m_view.addAction(act_fit_w)

        act_fit_p = QAction("Fit &Page", self, shortcut=QKeySequence("Ctrl+0"))
        act_fit_p.triggered.connect(self.canvas.fit_page)
        m_view.addAction(act_fit_p)

        # Clean Toolbar
        tb = QToolBar("Main Toolbar")
        tb.setMovable(False)
        self.addToolBar(tb)

        tb.addAction(self._act_open)
        tb.addAction(self._act_save)
        tb.addAction(self._act_save_as)
        tb.addSeparator()
        tb.addAction(self._act_undo)
        tb.addAction(self._act_redo)
        tb.addSeparator()

        mode_grp = QActionGroup(self)
        mode_grp.setExclusive(True)

        self._act_mode_edit = QAction("Cursor Edit", self)
        self._act_mode_edit.setCheckable(True)
        self._act_mode_edit.setChecked(True)
        self._act_mode_edit.setToolTip(
            "Click any letter in existing PDF text to edit with a cursor; double-click blank space to write"
        )
        self._act_mode_edit.triggered.connect(lambda: self._switch_tool_mode("edit"))
        mode_grp.addAction(self._act_mode_edit)
        tb.addAction(self._act_mode_edit)

        self._act_mode_add = QAction("Type Anywhere", self)
        self._act_mode_add.setCheckable(True)
        self._act_mode_add.setToolTip(
            "Click anywhere on the page to start typing immediately in the PDF's detected font"
        )
        self._act_mode_add.triggered.connect(lambda: self._switch_tool_mode("add"))
        mode_grp.addAction(self._act_mode_add)
        tb.addAction(self._act_mode_add)

        self._act_mode_move = QAction("Move Blocks", self)
        self._act_mode_move.setCheckable(True)
        self._act_mode_move.setToolTip(
            "Drag entire paragraphs/blocks together with snapping guidelines (hold Ctrl for freehand)"
        )
        self._act_mode_move.triggered.connect(lambda: self._switch_tool_mode("move_block"))
        mode_grp.addAction(self._act_mode_move)
        tb.addAction(self._act_mode_move)

        self._act_mode_pan = QAction("Pan", self)
        self._act_mode_pan.setCheckable(True)
        self._act_mode_pan.setToolTip("Drag to pan around the page (or hold Space)")
        self._act_mode_pan.triggered.connect(lambda: self._switch_tool_mode("pan"))
        mode_grp.addAction(self._act_mode_pan)
        tb.addAction(self._act_mode_pan)

        tb.addSeparator()

        self._act_preview = QAction("Preview Output", self)
        self._act_preview.setCheckable(True)
        self._act_preview.setEnabled(False)
        self._act_preview.setToolTip("Preview the exact saved PDF output with editing guides hidden")
        self._act_preview.toggled.connect(self._on_preview_toggled)
        tb.addAction(self._act_preview)

        tb.addAction(self._act_find)
        tb.addSeparator()

        act_prev_pg = QAction("◀", self)
        act_prev_pg.setToolTip("Previous page")
        act_prev_pg.triggered.connect(lambda: self._go_to_page(self._current_page - 1))
        tb.addAction(act_prev_pg)

        act_next_pg = QAction("▶", self)
        act_next_pg.setToolTip("Next page")
        act_next_pg.triggered.connect(lambda: self._go_to_page(self._current_page + 1))
        tb.addAction(act_next_pg)

        tb.addSeparator()
        tb.addAction(act_zoom_out)
        tb.addAction(act_zoom_in)
        tb.addAction(act_fit_w)

        spacer = QWidget()
        spacer.setFixedWidth(8)
        tb.addWidget(spacer)

        self._detected_pill = QLabel("")
        self._detected_pill.setStyleSheet(
            "background-color: #1e293b; color: #93c5fd; border: 1px solid #334155; "
            "border-radius: 5px; padding: 3px 9px; font-size: 12px; font-weight: 600;"
        )
        self._detected_pill.setVisible(False)
        tb.addWidget(self._detected_pill)

    def _switch_tool_mode(self, mode: str) -> None:
        if self._act_preview.isChecked():
            self._act_preview.setChecked(False)
        self.canvas.set_mode(mode)

    def _activate_write_mode(self) -> None:
        self._act_mode_add.setChecked(True)
        self._switch_tool_mode("add")
        self.statusBar().showMessage(
            "Click anywhere on the page to start typing in the detected PDF font", 4000
        )

    def _activate_move_block_mode(self) -> None:
        self._commit_current_focus()
        self._act_mode_move.setChecked(True)
        self._switch_tool_mode("move_block")
        self.statusBar().showMessage(
            "Drag any paragraph block to reposition it neatly with snapping guidelines (hold Ctrl to bypass snap)",
            5000,
        )

    def _on_preview_toggled(self, enabled: bool) -> None:
        if enabled:
            self._commit_current_focus()
        self.canvas.set_preview_mode(enabled)
        self._load_current_page()

    # --- Document Lifecycle ---

    def _confirm_discard_if_dirty(self) -> bool:
        if not self._is_dirty():
            return True
        resp = QMessageBox.question(
            self,
            "Unsaved Changes",
            "You have unsaved edits in the current PDF. Save before continuing?",
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
        )
        if resp == QMessageBox.StandardButton.Cancel:
            return False
        if resp == QMessageBox.StandardButton.Save:
            return self._action_save()
        return True

    def _is_dirty(self) -> bool:
        if not self.engine.is_open:
            return False
        return self._page_structure_dirty or any(e.is_modified for e in self._edits.values())

    def _update_window_title(self) -> None:
        if not self.engine.is_open:
            self.setWindowTitle("Custom PDF Editor")
            return
        name = os.path.basename(self.engine.file_path) if self.engine.file_path else "Untitled.pdf"
        star = " *" if self._is_dirty() else ""
        self.setWindowTitle(f"{name}{star} — Custom PDF Editor")

    def _action_open(self) -> None:
        if not self._confirm_discard_if_dirty():
            return
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Open PDF File",
            self._last_dir,
            "PDF Files (*.pdf *.PDF);;All Files (*)",
        )
        if path:
            self._last_dir = os.path.dirname(path)
            self.open_pdf(path)

    def _action_new_blank(self) -> None:
        if not self._confirm_discard_if_dirty():
            return
        self.engine.create_blank()
        self._reset_document_state()

    def open_pdf(self, path: str) -> None:
        if not path or not os.path.isfile(path):
            QMessageBox.warning(
                self, "File Not Found", f"Could not find PDF file:\n{path}"
            )
            return

        password: Optional[str] = None
        while True:
            try:
                self.engine.open_file(path, password=password)
                break
            except PdfPasswordRequiredError:
                pwd, ok = QInputDialog.getText(
                    self,
                    "Password Required",
                    f"Enter password to open {os.path.basename(path)}:",
                    QLineEdit.EchoMode.Password,
                )
                if not ok:
                    return
                password = pwd
            except Exception as exc:
                QMessageBox.critical(
                    self, "Failed to Open PDF", f"Could not open PDF:\n{exc}"
                )
                return

        self._last_dir = os.path.dirname(os.path.abspath(path))
        self._reset_document_state()

    def _refresh_detected_font_banner(self) -> None:
        self._primary_style = self.engine.detect_primary_style()
        if self._primary_style is None:
            self._detected_pill.setVisible(False)
            self.inspector.set_detected_font_summary(
                "No selectable text layer detected (scanned or blank PDF). "
                "Use Type Anywhere or double-click to write."
            )
            return
        st = self._primary_style
        label = f"{st.resolved.display_family} • {st.font_size:.1f} pt"
        self._detected_pill.setText(f"PDF Font: {label}")
        self._detected_pill.setVisible(True)
        self.inspector.set_detected_font_summary(f"Auto-Detected Font:\n{label}")

    def _reset_document_state(self) -> None:
        self._edits.clear()
        self._current_page = 0
        self._selected_edit_id = None
        self._active_editing_id = None
        self._snapshot_before_typing = None
        self._page_structure_dirty = False
        self._undo_stack.clear()

        self._act_save.setEnabled(True)
        self._act_save_as.setEnabled(True)
        self._act_find.setEnabled(True)
        self._act_preview.setEnabled(True)
        self._act_preview.setChecked(False)
        self.canvas.set_preview_mode(False)
        self._stack.setCurrentIndex(1)

        self._warmup_system_fonts()
        self._refresh_detected_font_banner()
        self._refresh_sidebar()
        self._load_current_page()
        self.inspector.show_edit(None, None)
        self.inspector.refresh_pending_edits([])
        self._update_window_title()

    def _action_save(self) -> bool:
        if not self.engine.is_open:
            return False
        if not self.engine.file_path:
            return self._action_save_as()
        return self._perform_save(self.engine.file_path)

    def _action_save_as(self) -> bool:
        if not self.engine.is_open:
            return False
        default_dir = self.engine.file_path or os.path.join(self._last_dir, "edited.pdf")
        path, _ = QFileDialog.getSaveFileName(
            self, "Save PDF As", default_dir, "PDF Files (*.pdf *.PDF);;All Files (*)"
        )
        if not path:
            return False
        if not path.lower().endswith(".pdf"):
            path += ".pdf"
        return self._perform_save(path)

    def _perform_save(self, target_path: str) -> bool:
        self._commit_current_focus()
        saved_page = self._current_page
        try:
            self.engine.save_to_path(target_path, list(self._edits.values()))
        except Exception as exc:
            QMessageBox.critical(self, "Save Failed", f"Could not save PDF:\n{exc}")
            return False

        self._edits.clear()
        self._selected_edit_id = None
        self._active_editing_id = None
        self._snapshot_before_typing = None
        self._page_structure_dirty = False
        self._undo_stack.clear()
        self._current_page = min(saved_page, max(0, self.engine.page_count - 1))

        self._refresh_detected_font_banner()
        self._refresh_sidebar()
        self._load_current_page()
        self.inspector.show_edit(None, None)
        self.inspector.refresh_pending_edits([])
        self._update_window_title()
        self.statusBar().showMessage(f"Saved to {target_path}", 4000)
        return True

    def _commit_current_focus(self) -> None:
        scene_focus = self.canvas.scene().focusItem()
        if scene_focus is not None:
            scene_focus.clearFocus()

    # --- Rendering & Page Loading ---

    def _refresh_sidebar(self) -> None:
        if not self.engine.is_open:
            return
        thumbs = [
            self.engine.render_thumbnail_rgb(i) for i in range(self.engine.page_count)
        ]
        self.sidebar.set_thumbnails(thumbs, self._current_page)
        self.sidebar.set_document_fonts(self.engine.doc_fonts)

    def _is_active_or_dragged_edit(self, ed: TextEdit) -> bool:
        if ed.is_modified or ed.edit_id == self._active_editing_id:
            return True
        if self._active_drag_block_id and (ed.block_id or ed.edit_id) == self._active_drag_block_id:
            return True
        return False

    def _current_page_redact_bboxes(self) -> list[tuple[float, float, float, float]]:
        bboxes: list[tuple[float, float, float, float]] = []
        for ed in self._edits.values():
            if ed.page_index != self._current_page or ed.is_new or ed.redact_bbox is None:
                continue
            if self._is_active_or_dragged_edit(ed):
                bboxes.append(ed.redact_bbox)
        return bboxes

    def _load_current_page(self, preserve_focus_id: Optional[str] = None) -> None:
        if not self.engine.is_open:
            return
        pidx = self._current_page
        runs = self.engine.get_page_runs(pidx)
        page_size = self.engine.get_page_size(pidx)
        rscale = self.canvas.render_scale_for_pixmap()

        if self.canvas.preview_mode:
            rgb, w, h, stride = self.engine.render_page_with_edits_rgb(
                pidx, list(self._edits.values()), scale=rscale
            )
            page_edits_with_fonts: list[tuple[TextEdit, ResolvedFont]] = []
        else:
            redacts = self._current_page_redact_bboxes()
            rgb, w, h, stride = self.engine.render_page_rgb(
                pidx, scale=rscale, redact_bboxes=redacts or None
            )
            page_edits_with_fonts = []
            for ed in self._edits.values():
                if ed.page_index != pidx:
                    continue
                if self._is_active_or_dragged_edit(ed):
                    resolved = self._resolve_for_edit(ed)
                    ed.resolved_font = resolved
                    page_edits_with_fonts.append((ed, resolved))

        self.canvas.load_page(
            page_size=page_size,
            rgb_bytes=rgb,
            img_w=w,
            img_h=h,
            stride=stride,
            render_scale=rscale,
            runs=runs,
            edits=page_edits_with_fonts,
            preserve_focus_edit_id=preserve_focus_id,
        )
        self.sidebar.select_page(pidx)
        self._status_page_lbl.setText(
            f"Page {pidx + 1} of {self.engine.page_count}  •  "
            f"{len(runs)} editable text lines"
        )

    def _refresh_page_background(self) -> None:
        if not self.engine.is_open:
            return
        pidx = self._current_page
        rscale = self.canvas.render_scale_for_pixmap()
        if self.canvas.preview_mode:
            rgb, w, h, stride = self.engine.render_page_with_edits_rgb(
                pidx, list(self._edits.values()), scale=rscale
            )
        else:
            redacts = self._current_page_redact_bboxes()
            rgb, w, h, stride = self.engine.render_page_rgb(
                pidx, scale=rscale, redact_bboxes=redacts or None
            )
        self.canvas.update_background_pixmap(rgb, w, h, stride, rscale)
        hidden = {
            ed.run_id
            for ed in self._edits.values()
            if ed.page_index == pidx
            and ed.run_id
            and self._is_active_or_dragged_edit(ed)
        }
        self.canvas.set_hidden_run_ids(hidden)

    def _schedule_live_preview(self) -> None:
        if self.engine.is_open and self._selected_edit_id:
            self._live_preview_timer.start()

    def _render_inspector_live_preview(self) -> None:
        if not self.engine.is_open or not self._selected_edit_id:
            return
        ed = self._edits.get(self._selected_edit_id)
        if ed is None or ed.deleted or ed.page_index != self._current_page:
            return

        # Compute a tight clip region around the edited text on the PDF page
        pw, ph = self.engine.get_page_size(self._current_page)
        ox, oy = ed.origin
        bx0, by0, bx1, by1 = ed.bbox
        est_w = max(bx1 - bx0, len(ed.new_text.split("\n")[0]) * ed.font_size * 0.65, 110.0)
        line_count = max(1, ed.new_text.count("\n") + 1)
        lh = ed.line_height if ed.line_height > 0 else ed.font_size * 1.22
        clip = (
            max(0.0, min(ox, bx0) - 14.0),
            max(0.0, min(oy - ed.font_size * 1.1, by0) - 10.0),
            min(pw, ox + est_w + 24.0),
            min(ph, oy + (line_count - 0.5) * lh + 16.0),
        )
        if clip[2] <= clip[0] + 4.0 or clip[3] <= clip[1] + 4.0:
            return

        # Temporarily evaluate this edit in preview even if user just started typing
        preview_copy = copy.deepcopy(ed)
        preview_copy.style_modified = True
        all_edits = [
            preview_copy if e.edit_id == ed.edit_id else e for e in self._edits.values()
        ]
        rgb, w, h, stride = self.engine.render_page_with_edits_rgb(
            self._current_page, all_edits, scale=2.2, clip_rect=clip
        )
        self.inspector.set_live_preview_image(rgb, w, h, stride)

    def _resolve_for_edit(
        self, ed: TextEdit, family_override: Optional[str] = None
    ) -> ResolvedFont:
        return self.engine.resolve_font_for_edit(ed, family_override=family_override)

    def _go_to_page(self, page_index: int) -> None:
        if not self.engine.is_open:
            return
        if not (0 <= page_index < self.engine.page_count):
            return
        if page_index == self._current_page:
            return
        self._commit_current_focus()
        self._prune_unmodified_active()
        self._current_page = page_index
        self._selected_edit_id = None
        self._load_current_page()
        self.inspector.show_edit(None, None)

    def _on_zoom_changed(self, new_zoom: float) -> None:
        self._status_zoom_lbl.setText(f"{int(round(new_zoom * 100))}%")
        if self.engine.is_open:
            self._refresh_page_background()

    # --- Inline Cursor Editing Handlers ---

    def _on_run_clicked(self, run_id: str, scene_pos) -> None:
        self._commit_current_focus()
        self._prune_unmodified_active()

        runs = self.engine.get_page_runs(self._current_page)
        run = next((r for r in runs if r.run_id == run_id), None)
        if run is None:
            return

        edit = self._edits.get(run_id)
        if edit is None:
            edit = self._make_edit_from_run(run)
            self._edits[edit.edit_id] = edit

        self._active_editing_id = edit.edit_id
        self._selected_edit_id = edit.edit_id
        self._snapshot_before_typing = copy.deepcopy(edit) if edit.is_modified else None

        resolved = self._resolve_for_edit(edit)
        edit.resolved_font = resolved

        self._refresh_page_background()
        self.canvas.add_or_update_edit_item(edit, resolved, preserve_cursor=False)
        self.canvas.focus_edit_item(edit.edit_id, scene_click_pos=scene_pos)
        self.inspector.show_edit(edit, resolved)
        self._schedule_live_preview()

    def _on_start_writing_at(self, pdf_x: float, pdf_y: float) -> None:
        """Auto-detect the PDF font at/near (pdf_x, pdf_y) and place a live typing cursor."""
        self._commit_current_focus()
        self._prune_unmodified_active()

        detected = self.engine.detect_style_at_point(self._current_page, pdf_x, pdf_y)
        if detected is not None:
            font_name = detected.font_name
            font_size = detected.font_size
            color_rgb = detected.color_rgb
            is_bold = bool(detected.flags & (1 << 4)) or detected.resolved.is_bold
            is_italic = bool(detected.flags & (1 << 1)) or detected.resolved.is_italic
            is_serif = bool(detected.flags & (1 << 2))
            is_mono = bool(detected.flags & (1 << 3))
            line_height = detected.line_height
        else:
            font_name = "Arial"
            font_size = 12.0
            color_rgb = (0, 0, 0)
            is_bold = is_italic = is_serif = is_mono = False
            line_height = 14.5

        edit_id = f"new_{uuid.uuid4().hex[:8]}"
        edit = TextEdit(
            edit_id=edit_id,
            page_index=self._current_page,
            is_new=True,
            original_text="",
            new_text="",
            origin=(pdf_x, pdf_y),
            bbox=(pdf_x, pdf_y - font_size, pdf_x + 60.0, pdf_y + 4.0),
            font_name=font_name,
            font_size=font_size,
            color_rgb=color_rgb,
            is_bold=is_bold,
            is_italic=is_italic,
            is_serif=is_serif,
            is_mono=is_mono,
            line_height=line_height,
            block_id=edit_id,
        )
        resolved = self._resolve_for_edit(edit)
        edit.resolved_font = resolved
        self._edits[edit_id] = edit
        self._active_editing_id = edit_id
        self._selected_edit_id = edit_id
        self._snapshot_before_typing = None

        self.canvas.add_or_update_edit_item(edit, resolved, preserve_cursor=False)
        self.canvas.focus_edit_item(edit_id)
        self.inspector.show_edit(edit, resolved)
        self.inspector.refresh_pending_edits(list(self._edits.values()))
        self._schedule_live_preview()

        # Return to Cursor Edit mode cleanly after placing cursor
        self._act_mode_edit.setChecked(True)
        self.canvas.set_mode("edit")

    def _on_edit_selected(self, edit_id: str) -> None:
        edit = self._edits.get(edit_id)
        if edit is None:
            return
        self._selected_edit_id = edit_id
        if self._active_editing_id != edit_id:
            self._prune_unmodified_active()
            self._active_editing_id = edit_id
            self._snapshot_before_typing = copy.deepcopy(edit) if edit.is_modified else None
        resolved = edit.resolved_font or self._resolve_for_edit(edit)
        self.inspector.show_edit(edit, resolved)
        self._schedule_live_preview()

    def _on_edit_text_changed(self, edit_id: str, new_text: str) -> None:
        edit = self._edits.get(edit_id)
        if edit is None:
            return
        edit.new_text = new_text
        prev_qt = edit.resolved_font.qt_family if edit.resolved_font else ""
        resolved = self._resolve_for_edit(edit)
        edit.resolved_font = resolved
        if resolved.qt_family != prev_qt:
            self.canvas.add_or_update_edit_item(edit, resolved, preserve_cursor=True)
        self.inspector.show_edit(edit, resolved)
        self.inspector.refresh_pending_edits(list(self._edits.values()))
        self._update_window_title()
        self._schedule_live_preview()

    def _on_edit_text_committed(self, edit_id: str, final_text: str) -> None:
        edit = self._edits.get(edit_id)
        if edit is None:
            if self._active_editing_id == edit_id:
                self._active_editing_id = None
            return

        edit.new_text = final_text
        if edit.is_new and not final_text.strip():
            before = self._snapshot_before_typing
            self._edits.pop(edit_id, None)
            self.canvas.remove_edit_item(edit_id)
            if before is not None:
                self._undo_stack.push(
                    TextEditSnapshotCommand(self, edit_id, before, None, "Clear Empty Text")
                )
        elif edit.is_modified:
            before = self._snapshot_before_typing
            if before is None or before.new_text != edit.new_text:
                label = "Add Text" if edit.is_new else "Edit Text"
                self._undo_stack.push(
                    TextEditSnapshotCommand(self, edit_id, before, edit, label)
                )
        else:
            before = self._snapshot_before_typing
            self._edits.pop(edit_id, None)
            self.canvas.remove_edit_item(edit_id)
            if before is not None:
                self._undo_stack.push(
                    TextEditSnapshotCommand(self, edit_id, before, None, "Revert Text")
                )

        if self._active_editing_id == edit_id:
            self._active_editing_id = None
        self._snapshot_before_typing = None
        self._refresh_page_background()
        self.inspector.refresh_pending_edits(list(self._edits.values()))
        self._update_window_title()

    def _on_edit_moved(self, edit_id: str, ox: float, oy: float) -> None:
        edit = self._edits.get(edit_id)
        if edit is None:
            return
        before = copy.deepcopy(edit)
        edit.origin = (ox, oy)
        edit.style_modified = True
        self._undo_stack.push(
            TextEditSnapshotCommand(self, edit_id, before, edit, "Move Text")
        )
        self.inspector.refresh_pending_edits(list(self._edits.values()))
        self._update_window_title()
        self._schedule_live_preview()

    def _on_block_drag_prepare(self, block_id: str) -> None:
        """Promote all runs in a paragraph block to movable items before dragging."""
        self._commit_current_focus()
        self._prune_unmodified_active()
        self._active_drag_block_id = block_id
        self._pre_drag_snapshots.clear()

        pidx = self._current_page
        for run in self.engine.get_page_runs(pidx):
            if (run.block_id or run.run_id) != block_id:
                continue
            existing = self._edits.get(run.run_id)
            if existing is not None:
                if existing.deleted:
                    continue
                self._pre_drag_snapshots[existing.edit_id] = (
                    copy.deepcopy(existing) if existing.is_modified else None
                )
            else:
                ed = self._make_edit_from_run(run)
                self._edits[ed.edit_id] = ed
                self._pre_drag_snapshots[ed.edit_id] = None
                resolved = self._resolve_for_edit(ed)
                ed.resolved_font = resolved
                self.canvas.add_or_update_edit_item(ed, resolved, preserve_cursor=False)

        for ed in self._edits.values():
            if ed.page_index == pidx and not ed.deleted and (ed.block_id or ed.edit_id) == block_id:
                self._pre_drag_snapshots.setdefault(
                    ed.edit_id, copy.deepcopy(ed) if ed.is_modified else None
                )

        self._refresh_page_background()

    def _on_block_moved(self, block_id: str, dx: float, dy: float) -> None:
        """Commit synchronized paragraph block move with a single undoable command."""
        self._active_drag_block_id = None
        pidx = self._current_page
        moved_any = abs(dx) > 0.05 or abs(dy) > 0.05

        if not moved_any:
            for eid, before in list(self._pre_drag_snapshots.items()):
                ed = self._edits.get(eid)
                if ed is not None and before is None and not ed.is_modified:
                    self._edits.pop(eid, None)
                    self.canvas.remove_edit_item(eid)
            self._pre_drag_snapshots.clear()
            self._refresh_page_background()
            return

        changes: list[tuple[str, Optional[TextEdit], Optional[TextEdit]]] = []
        for ed in list(self._edits.values()):
            if ed.page_index != pidx or ed.deleted:
                continue
            if (ed.block_id or ed.edit_id) != block_id:
                continue
            before = self._pre_drag_snapshots.get(
                ed.edit_id, copy.deepcopy(ed) if ed.is_modified else None
            )
            ed.origin = (ed.origin[0] + dx, ed.origin[1] + dy)
            ed.style_modified = True
            changes.append((ed.edit_id, before, ed))

        self._pre_drag_snapshots.clear()
        if changes:
            self._undo_stack.push(
                BatchReplaceCommand(self, changes, description="Move Paragraph Block")
            )
        self._refresh_page_background()
        self.inspector.refresh_pending_edits(list(self._edits.values()))
        self._update_window_title()
        self._schedule_live_preview()

    def _on_selection_cleared(self) -> None:
        self._prune_unmodified_active()
        self._selected_edit_id = None
        self.inspector.show_edit(None, None)

    def _prune_unmodified_active(self) -> None:
        if not self._active_editing_id:
            return
        aid = self._active_editing_id
        self._active_editing_id = None
        ed = self._edits.get(aid)
        if ed is not None and not ed.is_modified:
            self._edits.pop(aid, None)
            self.canvas.remove_edit_item(aid)
            self._refresh_page_background()

    # --- Inspector Controls ---

    def _update_selected_style(self, mutator, label: str) -> None:
        if not self._selected_edit_id:
            return
        edit = self._edits.get(self._selected_edit_id)
        if edit is None:
            return
        before = copy.deepcopy(edit)
        mutator(edit)
        edit.style_modified = True
        resolved = self._resolve_for_edit(edit)
        edit.resolved_font = resolved
        self._undo_stack.push(
            TextEditSnapshotCommand(self, edit.edit_id, before, edit, label)
        )
        self.canvas.add_or_update_edit_item(edit, resolved, preserve_cursor=True)
        self.inspector.show_edit(edit, resolved)
        self.inspector.refresh_pending_edits(list(self._edits.values()))
        self._refresh_page_background()
        self._update_window_title()
        self._schedule_live_preview()

    def _on_inspector_family(self, family: str) -> None:
        def _mut(ed: TextEdit) -> None:
            ed.font_name = family
            ed.custom_font_path = None
        self._update_selected_style(_mut, "Change Font")

    def _on_inspector_size(self, size: float) -> None:
        def _mut(ed: TextEdit) -> None:
            ed.font_size = size
            ed.line_height = size * 1.22
        self._update_selected_style(_mut, "Change Font Size")

    def _on_inspector_bold(self, bold: bool) -> None:
        def _mut(ed: TextEdit) -> None:
            ed.is_bold = bold
        self._update_selected_style(_mut, "Toggle Bold")

    def _on_inspector_italic(self, italic: bool) -> None:
        def _mut(ed: TextEdit) -> None:
            ed.is_italic = italic
        self._update_selected_style(_mut, "Toggle Italic")

    def _on_inspector_color(self, rgb: tuple[int, int, int]) -> None:
        def _mut(ed: TextEdit) -> None:
            ed.color_rgb = rgb
        self._update_selected_style(_mut, "Change Text Color")

    def _on_inspector_custom_font(self, path: str) -> None:
        def _mut(ed: TextEdit) -> None:
            ed.custom_font_path = path
        self._update_selected_style(_mut, "Load Custom Font")

    def _on_revert_requested(self, edit_id: str) -> None:
        edit = self._edits.get(edit_id)
        if edit is None or edit.is_new:
            return
        before = copy.deepcopy(edit)
        self._edits.pop(edit_id, None)
        if self._active_editing_id == edit_id:
            self._active_editing_id = None
        if self._selected_edit_id == edit_id:
            self._selected_edit_id = None
        self._undo_stack.push(
            TextEditSnapshotCommand(self, edit_id, before, None, "Revert Text")
        )
        self.canvas.remove_edit_item(edit_id)
        self._refresh_page_background()
        self.inspector.show_edit(None, None)
        self.inspector.refresh_pending_edits(list(self._edits.values()))
        self._update_window_title()

    def _on_delete_requested(self, edit_id: str) -> None:
        edit = self._edits.get(edit_id)
        if edit is None:
            return
        before = copy.deepcopy(edit)
        if edit.is_new:
            self._edits.pop(edit_id, None)
            after = None
        else:
            edit.deleted = True
            after = edit

        if self._active_editing_id == edit_id:
            self._active_editing_id = None
        if self._selected_edit_id == edit_id:
            self._selected_edit_id = None

        self._undo_stack.push(
            TextEditSnapshotCommand(self, edit_id, before, after, "Delete Text")
        )
        self.canvas.remove_edit_item(edit_id)
        self._refresh_page_background()
        self.inspector.show_edit(None, None)
        self.inspector.refresh_pending_edits(list(self._edits.values()))
        self._update_window_title()

    def _jump_to_edit(self, page_index: int, edit_id: str) -> None:
        if page_index != self._current_page:
            self._go_to_page(page_index)
        ed = self._edits.get(edit_id)
        if ed and not ed.deleted:
            self._selected_edit_id = edit_id
            self.canvas.focus_edit_item(edit_id)
            resolved = ed.resolved_font or self._resolve_for_edit(ed)
            self.inspector.show_edit(ed, resolved)
            self._schedule_live_preview()

    def _apply_edit_snapshot(
        self, edit_id: str, snapshot: Optional[TextEdit], refresh: bool = True
    ) -> None:
        if snapshot is None:
            self._edits.pop(edit_id, None)
            if self._active_editing_id == edit_id:
                self._active_editing_id = None
            if self._selected_edit_id == edit_id:
                self._selected_edit_id = None
            self.canvas.remove_edit_item(edit_id)
        else:
            self._edits[edit_id] = snapshot
            if snapshot.page_index == self._current_page:
                if snapshot.deleted:
                    self.canvas.remove_edit_item(edit_id)
                else:
                    resolved = self._resolve_for_edit(snapshot)
                    snapshot.resolved_font = resolved
                    self.canvas.add_or_update_edit_item(snapshot, resolved, preserve_cursor=False)
        if refresh:
            self._refresh_after_batch()

    def _refresh_after_batch(self) -> None:
        self._refresh_page_background()
        ed = self._edits.get(self._selected_edit_id) if self._selected_edit_id else None
        if ed and not ed.deleted:
            resolved = ed.resolved_font or self._resolve_for_edit(ed)
            self.inspector.show_edit(ed, resolved)
            self._schedule_live_preview()
        else:
            self.inspector.show_edit(None, None)
        self.inspector.refresh_pending_edits(list(self._edits.values()))
        self._update_window_title()

    # --- Page Operations ---

    def _rotate_page(self, page_index: int, degrees: int) -> None:
        self._commit_current_focus()
        self.engine.rotate_page(page_index, degrees)
        self._page_structure_dirty = True
        self._refresh_sidebar()
        if page_index == self._current_page:
            self._load_current_page()
        self._update_window_title()

    def _insert_blank_page(self, insert_at: int) -> None:
        self._commit_current_focus()
        idx = self.engine.insert_blank_page(insert_at)
        for ed in self._edits.values():
            if ed.page_index >= idx:
                ed.page_index += 1
        self._page_structure_dirty = True
        self._current_page = idx
        self._refresh_sidebar()
        self._load_current_page()
        self.inspector.refresh_pending_edits(list(self._edits.values()))
        self._update_window_title()

    def _duplicate_page(self, page_index: int) -> None:
        self._commit_current_focus()
        new_idx = self.engine.duplicate_page(page_index)
        for ed in self._edits.values():
            if ed.page_index >= new_idx:
                ed.page_index += 1
        self._page_structure_dirty = True
        self._current_page = new_idx
        self._refresh_sidebar()
        self._load_current_page()
        self._update_window_title()

    def _delete_page(self, page_index: int) -> None:
        if self.engine.page_count <= 1:
            QMessageBox.information(self, "Cannot Delete", "A PDF must have at least one page.")
            return
        self._commit_current_focus()
        self.engine.delete_page(page_index)
        to_remove = [eid for eid, ed in self._edits.items() if ed.page_index == page_index]
        for eid in to_remove:
            self._edits.pop(eid, None)
        for ed in self._edits.values():
            if ed.page_index > page_index:
                ed.page_index -= 1
        self._page_structure_dirty = True
        self._current_page = min(page_index, self.engine.page_count - 1)
        self._selected_edit_id = None
        self._refresh_sidebar()
        self._load_current_page()
        self.inspector.show_edit(None, None)
        self.inspector.refresh_pending_edits(list(self._edits.values()))
        self._update_window_title()

    def _move_page(self, from_idx: int, to_idx: int) -> None:
        if from_idx == to_idx:
            return
        self._commit_current_focus()
        self.engine.move_page(from_idx, to_idx)
        for ed in self._edits.values():
            if ed.page_index == from_idx:
                ed.page_index = to_idx
            elif from_idx < to_idx and from_idx < ed.page_index <= to_idx:
                ed.page_index -= 1
            elif to_idx < from_idx and to_idx <= ed.page_index < from_idx:
                ed.page_index += 1
        self._page_structure_dirty = True
        self._current_page = to_idx
        self._refresh_sidebar()
        self._load_current_page()
        self.inspector.refresh_pending_edits(list(self._edits.values()))
        self._update_window_title()

    # --- Find & Replace ---

    def _open_find_bar(self) -> None:
        if self.engine.is_open:
            self.find_bar.open_bar()

    def _collect_search_matches(
        self, query: str, case_sensitive: bool
    ) -> list[tuple[int, str, tuple[float, float, float, float]]]:
        if not query or not self.engine.is_open:
            return []
        needle = query if case_sensitive else query.lower()
        matches: list[tuple[int, str, tuple[float, float, float, float]]] = []
        for pidx in range(self.engine.page_count):
            for run in self.engine.get_page_runs(pidx):
                ed = self._edits.get(run.run_id)
                if ed and ed.deleted:
                    continue
                txt = ed.new_text if ed else run.original_text
                hay = txt if case_sensitive else txt.lower()
                if needle in hay:
                    matches.append((pidx, run.run_id, run.bbox))
            for ed in self._edits.values():
                if ed.page_index == pidx and ed.is_new and not ed.deleted:
                    hay = ed.new_text if case_sensitive else ed.new_text.lower()
                    if needle in hay:
                        matches.append((pidx, ed.edit_id, ed.bbox))
        return matches

    def _find_step(self, query: str, case_sensitive: bool, direction: int) -> None:
        matches = self._collect_search_matches(query, case_sensitive)
        if not matches:
            self.find_bar.set_status("No matches")
            self.canvas.highlight_search_bbox(None)
            return
        self._search_matches = matches
        self._search_cursor = (self._search_cursor + direction) % len(matches)
        pidx, _, bbox = matches[self._search_cursor]
        if pidx != self._current_page:
            self._go_to_page(pidx)
        self.canvas.highlight_search_bbox(bbox)
        self.find_bar.set_status(f"{self._search_cursor + 1} / {len(matches)}")

    def _make_edit_from_run(self, run: TextRun) -> TextEdit:
        return TextEdit(
            edit_id=run.run_id,
            page_index=run.page_index,
            is_new=False,
            original_text=run.original_text,
            new_text=run.original_text,
            origin=run.origin,
            bbox=run.bbox,
            redact_bbox=run.redact_bbox,
            font_name=run.font_name,
            font_size=run.font_size,
            color_rgb=run.color_rgb,
            is_bold=run.is_bold,
            is_italic=run.is_italic,
            is_serif=run.is_serif,
            is_mono=run.is_mono,
            run_id=run.run_id,
            line_height=run.line_height,
            direction=run.direction,
            block_id=run.block_id or run.run_id,
        )

    def _replace_text_preserving_case(
        self, text: str, query: str, replacement: str, case_sensitive: bool
    ) -> str:
        if case_sensitive:
            return text.replace(query, replacement)
        return re.sub(re.escape(query), lambda _: replacement, text, flags=re.IGNORECASE)

    def _replace_current(self, query: str, replacement: str, case_sensitive: bool) -> None:
        matches = self._collect_search_matches(query, case_sensitive)
        if not matches:
            self.find_bar.set_status("No matches")
            return
        if not (0 <= self._search_cursor < len(matches)):
            self._search_cursor = 0
        pidx, target_id, _ = matches[self._search_cursor]
        if pidx != self._current_page:
            self._go_to_page(pidx)

        ed = self._edits.get(target_id)
        before = copy.deepcopy(ed)
        if ed is None:
            run = next(
                (r for r in self.engine.get_page_runs(pidx) if r.run_id == target_id),
                None,
            )
            if run is None:
                return
            ed = self._make_edit_from_run(run)
            self._edits[ed.edit_id] = ed

        ed.new_text = self._replace_text_preserving_case(
            ed.new_text, query, replacement, case_sensitive
        )
        resolved = self._resolve_for_edit(ed)
        ed.resolved_font = resolved
        self._undo_stack.push(
            TextEditSnapshotCommand(self, ed.edit_id, before, ed, "Replace Text")
        )
        self._refresh_after_batch()
        self.canvas.add_or_update_edit_item(ed, resolved, preserve_cursor=False)
        self._find_step(query, case_sensitive, 1)

    def _replace_all(self, query: str, replacement: str, case_sensitive: bool) -> None:
        matches = self._collect_search_matches(query, case_sensitive)
        if not matches:
            self.find_bar.set_status("No matches")
            return

        changes: list[tuple[str, Optional[TextEdit], Optional[TextEdit]]] = []
        for pidx, target_id, _ in matches:
            ed = self._edits.get(target_id)
            before = copy.deepcopy(ed)
            if ed is None:
                run = next(
                    (r for r in self.engine.get_page_runs(pidx) if r.run_id == target_id),
                    None,
                )
                if run is None:
                    continue
                ed = self._make_edit_from_run(run)
                self._edits[ed.edit_id] = ed
            ed.new_text = self._replace_text_preserving_case(
                ed.new_text, query, replacement, case_sensitive
            )
            ed.resolved_font = self._resolve_for_edit(ed)
            changes.append((ed.edit_id, before, ed))

        if changes:
            self._undo_stack.push(BatchReplaceCommand(self, changes))
            self._load_current_page()
            self.inspector.refresh_pending_edits(list(self._edits.values()))
            self._update_window_title()
            self.find_bar.set_status(f"Replaced {len(changes)} item(s)")
            self.canvas.highlight_search_bbox(None)

    # --- Drag & Drop / Window Close ---

    @staticmethod
    def _extract_dropped_pdf(event) -> Optional[str]:
        if not event.mimeData().hasUrls():
            return None
        for url in event.mimeData().urls():
            path = url.toLocalFile()
            if path and path.lower().endswith(".pdf") and os.path.isfile(path):
                return path
        return None

    def _handle_dropped_pdf(self, path: str) -> None:
        if self._confirm_discard_if_dirty():
            self.open_pdf(path)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if self._extract_dropped_pdf(event):
            event.acceptProposedAction()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        if self._extract_dropped_pdf(event):
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        path = self._extract_dropped_pdf(event)
        if path:
            event.acceptProposedAction()
            self._handle_dropped_pdf(path)

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._confirm_discard_if_dirty():
            self.engine.close()
            event.accept()
        else:
            event.ignore()
