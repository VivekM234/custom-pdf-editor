"""Interactive PDF page canvas with inline cursor-level same-font text editing."""

from __future__ import annotations

import math
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
    QTextCursor,
    QTransform,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QGraphicsItem,
    QGraphicsLineItem,
    QGraphicsPixmapItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsTextItem,
    QGraphicsView,
    QStyle,
    QStyleOptionGraphicsItem,
    QWidget,
)

from app.models import ResolvedFont, TextEdit, TextRun


class EditablePdfTextItem(QGraphicsTextItem):
    """Inline WYSIWYG text item positioned at the exact PDF baseline with blinking text cursor."""

    textChangedByUser = Signal(str, str)   # (edit_id, new_text)
    editingFinished = Signal(str, str)     # (edit_id, final_text)
    itemSelected = Signal(str)             # (edit_id)
    itemMoved = Signal(str, float, float)  # (edit_id, new_origin_x, new_origin_y)

    def __init__(self, edit: TextEdit, resolved: ResolvedFont, logical_dpi: float = 96.0) -> None:
        super().__init__()
        self.edit_id = edit.edit_id
        self.logical_dpi = max(72.0, logical_dpi)
        self._suppress_signal = True
        self._text_before_focus = edit.new_text
        self._dragging_move = False
        self._drag_start_scene = QPointF()
        self._drag_start_pos = QPointF()
        self._ascent_offset = 0.0
        self._preview_mode = False

        self.document().setDocumentMargin(0.0)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsFocusable, True)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextEditorInteraction)
        self.setCursor(Qt.CursorShape.IBeamCursor)
        self.setZValue(20)

        self.apply_edit_style(edit, resolved, preserve_cursor=False)
        self._suppress_signal = False
        self.document().contentsChanged.connect(self._on_contents_changed)

    def set_preview_mode(self, enabled: bool) -> None:
        self._preview_mode = enabled
        self.setTextInteractionFlags(
            Qt.TextInteractionFlag.NoTextInteraction
            if enabled
            else Qt.TextInteractionFlag.TextEditorInteraction
        )
        self.update()

    def apply_edit_style(
        self, edit: TextEdit, resolved: ResolvedFont, preserve_cursor: bool = True
    ) -> None:
        """Apply exact font, size, color, baseline position, and rotation from TextEdit."""
        self._suppress_signal = True
        cursor_pos = self.textCursor().position() if preserve_cursor else 0

        qfont = QFont(resolved.qt_family)
        qfont.setPointSizeF(edit.font_size * (72.0 / self.logical_dpi))
        qfont.setBold(edit.is_bold)
        qfont.setItalic(edit.is_italic)
        qfont.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
        self.setFont(qfont)

        r, g, b = edit.color_rgb
        self.setDefaultTextColor(QColor(r, g, b))

        if self.toPlainText() != edit.new_text:
            self.setPlainText(edit.new_text)

        # Compute exact baseline ascent of line 0 so item sits directly on PDF baseline
        block = self.document().begin()
        layout = block.layout()
        ascent = QFontMetricsF(qfont).ascent()
        if layout is not None and layout.lineCount() > 0 and layout.lineAt(0).ascent() > 0:
            ascent = layout.lineAt(0).ascent()

        self._ascent_offset = ascent
        self.setPos(edit.origin[0], edit.origin[1] - ascent)

        dx, dy = edit.direction
        angle_deg = math.degrees(math.atan2(-dy, dx))
        if abs(angle_deg) > 0.2:
            self.setTransformOriginPoint(0.0, ascent)
            self.setRotation(-angle_deg)
        else:
            self.setRotation(0.0)

        if preserve_cursor:
            cur = self.textCursor()
            cur.setPosition(min(cursor_pos, len(self.toPlainText())))
            self.setTextCursor(cur)

        self._suppress_signal = False

    def current_origin(self) -> tuple[float, float]:
        """Return the PDF baseline origin (x, y) corresponding to this item's current pos."""
        return (float(self.pos().x()), float(self.pos().y() + self._ascent_offset))

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionGraphicsItem,
        widget: Optional[QWidget] = None,
    ) -> None:
        rect = self.boundingRect()
        is_active = (self.hasFocus() or self.isSelected()) and not self._preview_mode

        if is_active:
            painter.save()
            # Keep outline ultra-light so the blinking cursor and text remain crisp
            pen = QPen(QColor(59, 130, 246, 140), 0.75, Qt.PenStyle.SolidLine)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(rect.adjusted(-1.5, -0.5, 2.5, 0.5))

            # Subtle drag handle on top-left corner for repositioning
            handle = QRectF(rect.left() - 1.5, rect.top() - 7.0, 14.0, 6.0)
            painter.setBrush(QColor(59, 130, 246, 200))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(handle, 1.5, 1.5)
            painter.restore()

            # Hint placeholder guide if box is currently empty
            if not self.toPlainText():
                painter.save()
                hint_pen = QPen(QColor(148, 163, 184, 140), 0.75, Qt.PenStyle.DashLine)
                hint_pen.setCosmetic(True)
                painter.setPen(hint_pen)
                painter.drawLine(QPointF(0, self._ascent_offset), QPointF(48, self._ascent_offset))
                painter.restore()

        # Clear Qt's built-in dashed focus box while keeping the blinking text cursor!
        clean_opt = QStyleOptionGraphicsItem(option)
        clean_opt.state &= ~(
            QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_HasFocus
        )
        super().paint(painter, clean_opt, widget)

    def _is_on_drag_handle(self, local_pos: QPointF) -> bool:
        rect = self.boundingRect()
        handle = QRectF(rect.left() - 4.0, rect.top() - 10.0, 20.0, 10.0)
        return handle.contains(local_pos)

    def mousePressEvent(self, event) -> None:
        self.itemSelected.emit(self.edit_id)
        if event.button() == Qt.MouseButton.LeftButton and (
            self._is_on_drag_handle(event.pos())
            or (event.modifiers() & Qt.KeyboardModifier.AltModifier)
        ):
            self._dragging_move = True
            self._drag_start_scene = event.scenePos()
            self._drag_start_pos = self.pos()
            self.setCursor(Qt.CursorShape.SizeAllCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._dragging_move:
            delta = event.scenePos() - self._drag_start_scene
            self.setPos(self._drag_start_pos + delta)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._dragging_move:
            self._dragging_move = False
            self.setCursor(Qt.CursorShape.IBeamCursor)
            ox, oy = self.current_origin()
            self.itemMoved.emit(self.edit_id, ox, oy)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def focusInEvent(self, event) -> None:
        self._text_before_focus = self.toPlainText()
        self.itemSelected.emit(self.edit_id)
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        final_txt = self.toPlainText()
        if final_txt != self._text_before_focus:
            self.editingFinished.emit(self.edit_id, final_txt)
        self._text_before_focus = final_txt

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.clearFocus()
            event.accept()
            return
        super().keyPressEvent(event)

    def _on_contents_changed(self) -> None:
        if self._suppress_signal:
            return
        self.textChangedByUser.emit(self.edit_id, self.toPlainText())


class PdfCanvasView(QGraphicsView):
    """Zoomable, pannable PDF canvas supporting cursor-level in-place editing and writing."""

    runClicked = Signal(str, QPointF)           # (run_id, scene_pos)
    startWritingAt = Signal(float, float)       # (pdf_x, pdf_y)
    editSelected = Signal(str)                  # (edit_id)
    editTextChanged = Signal(str, str)          # (edit_id, new_text)
    editTextCommitted = Signal(str, str)        # (edit_id, final_text)
    editMoved = Signal(str, float, float)       # (edit_id, new_ox, new_oy)
    deleteRequested = Signal(str)               # (edit_id)
    zoomChanged = Signal(float)                 # (new_zoom)
    selectionCleared = Signal()
    pdfFileDropped = Signal(str)                # (local_path)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.setRenderHints(
            QPainter.RenderHint.Antialiasing
            | QPainter.RenderHint.TextAntialiasing
            | QPainter.RenderHint.SmoothPixmapTransform
        )
        self.setBackgroundBrush(QBrush(QColor("#111317")))
        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)

        self._mode = "edit"  # edit | add | pan
        self._preview_mode = False
        self._zoom = 1.35
        self._page_size = (612.0, 792.0)
        self._runs: list[TextRun] = []
        self._hidden_run_ids: set[str] = set()
        self._edit_items: dict[str, EditablePdfTextItem] = {}
        self._selected_edit_id: Optional[str] = None
        self._hovered_run_id: Optional[str] = None

        self._paper_item: Optional[QGraphicsRectItem] = None
        self._pixmap_item: Optional[QGraphicsPixmapItem] = None
        self._hover_tint_item: Optional[QGraphicsRectItem] = None
        self._hover_line_item: Optional[QGraphicsLineItem] = None
        self._search_highlight_item: Optional[QGraphicsRectItem] = None

        self._panning = False
        self._pan_start = QPointF()
        self._space_down = False

        self._apply_zoom_transform()

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def zoom(self) -> float:
        return self._zoom

    @property
    def preview_mode(self) -> bool:
        return self._preview_mode

    def set_preview_mode(self, enabled: bool) -> None:
        self._preview_mode = enabled
        self._clear_hover()
        for item in self._edit_items.values():
            item.set_preview_mode(enabled)
        if enabled:
            self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        else:
            self.set_mode(self._mode)

    def set_mode(self, mode: str) -> None:
        self._mode = mode
        self._clear_hover()
        if self._preview_mode:
            self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        elif mode == "pan":
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
        elif mode == "add":
            self.viewport().setCursor(Qt.CursorShape.IBeamCursor)
        else:
            self.viewport().setCursor(Qt.CursorShape.ArrowCursor)

    def set_zoom(self, zoom: float) -> None:
        clamped = max(0.25, min(4.5, zoom))
        if abs(clamped - self._zoom) < 0.001:
            return
        self._zoom = clamped
        self._apply_zoom_transform()
        self.zoomChanged.emit(self._zoom)

    def fit_width(self) -> None:
        vw = max(100, self.viewport().width() - 48)
        pw = max(1.0, self._page_size[0])
        self.set_zoom(vw / pw)

    def fit_page(self) -> None:
        vw = max(100, self.viewport().width() - 48)
        vh = max(100, self.viewport().height() - 48)
        pw, ph = max(1.0, self._page_size[0]), max(1.0, self._page_size[1])
        self.set_zoom(min(vw / pw, vh / ph))

    def _apply_zoom_transform(self) -> None:
        dpi_scale = self._zoom * (self.logicalDpiX() / 72.0)
        self.setTransform(QTransform.fromScale(dpi_scale, dpi_scale))

    def render_scale_for_pixmap(self) -> float:
        """Compute supersampled render scale for crisp page backgrounds."""
        dpr = self.devicePixelRatioF()
        dpi_scale = self._zoom * (self.logicalDpiX() / 72.0)
        return max(2.0, min(5.0, dpi_scale * dpr))

    def load_page(
        self,
        page_size: tuple[float, float],
        rgb_bytes: bytes,
        img_w: int,
        img_h: int,
        stride: int,
        render_scale: float,
        runs: list[TextRun],
        edits: list[tuple[TextEdit, ResolvedFont]],
        preserve_focus_edit_id: Optional[str] = None,
    ) -> None:
        """Populate the scene with the page background, runs, and active edit items."""
        self._scene.clear()
        self._edit_items.clear()
        self._paper_item = None
        self._pixmap_item = None
        self._hover_tint_item = None
        self._hover_line_item = None
        self._search_highlight_item = None
        self._hovered_run_id = None
        self._page_size = page_size
        self._runs = runs
        self._hidden_run_ids = {
            ed.run_id for ed, _ in edits if ed.run_id and ed.is_modified
        }

        pw, ph = page_size
        self._scene.setSceneRect(-28, -28, pw + 56, ph + 56)

        shadow = QGraphicsRectItem(4, 5, pw, ph)
        shadow.setBrush(QBrush(QColor(0, 0, 0, 110)))
        shadow.setPen(Qt.PenStyle.NoPen)
        shadow.setZValue(0)
        self._scene.addItem(shadow)

        self._paper_item = QGraphicsRectItem(0, 0, pw, ph)
        self._paper_item.setBrush(QBrush(QColor("#ffffff")))
        self._paper_item.setPen(QPen(QColor("#2c313c"), 0.5))
        self._paper_item.setZValue(1)
        self._scene.addItem(self._paper_item)

        self.update_background_pixmap(rgb_bytes, img_w, img_h, stride, render_scale)

        if not self._preview_mode:
            for ed, resolved in edits:
                if ed.deleted:
                    continue
                self.add_or_update_edit_item(ed, resolved)

            if preserve_focus_edit_id and preserve_focus_edit_id in self._edit_items:
                self.focus_edit_item(preserve_focus_edit_id)

    def update_background_pixmap(
        self, rgb_bytes: bytes, img_w: int, img_h: int, stride: int, render_scale: float
    ) -> None:
        """Replace only the rendered PDF background image without disturbing edit items."""
        qimg = QImage(rgb_bytes, img_w, img_h, stride, QImage.Format.Format_RGB888).copy()
        pix = QPixmap.fromImage(qimg)
        if self._pixmap_item is None:
            self._pixmap_item = QGraphicsPixmapItem(pix)
            self._pixmap_item.setTransformationMode(
                Qt.TransformationMode.SmoothTransformation
            )
            self._pixmap_item.setZValue(2)
            self._scene.addItem(self._pixmap_item)
        else:
            self._pixmap_item.setPixmap(pix)
        self._pixmap_item.setScale(1.0 / max(0.1, render_scale))

    def set_hidden_run_ids(self, hidden_ids: set[str]) -> None:
        self._hidden_run_ids = set(hidden_ids)

    def add_or_update_edit_item(
        self, edit: TextEdit, resolved: ResolvedFont, preserve_cursor: bool = True
    ) -> Optional[EditablePdfTextItem]:
        if edit.deleted or self._preview_mode:
            self.remove_edit_item(edit.edit_id)
            return None
        if edit.edit_id in self._edit_items:
            item = self._edit_items[edit.edit_id]
            item.apply_edit_style(edit, resolved, preserve_cursor=preserve_cursor)
            return item

        item = EditablePdfTextItem(edit, resolved, logical_dpi=self.logicalDpiY())
        item.set_preview_mode(self._preview_mode)
        item.itemSelected.connect(self._on_item_selected)
        item.textChangedByUser.connect(self.editTextChanged)
        item.editingFinished.connect(self.editTextCommitted)
        item.itemMoved.connect(self.editMoved)
        self._scene.addItem(item)
        self._edit_items[edit.edit_id] = item
        return item

    def remove_edit_item(self, edit_id: str) -> None:
        item = self._edit_items.pop(edit_id, None)
        if item is not None:
            self._scene.removeItem(item)
        if self._selected_edit_id == edit_id:
            self._selected_edit_id = None

    def focus_edit_item(self, edit_id: str, scene_click_pos: Optional[QPointF] = None) -> None:
        item = self._edit_items.get(edit_id)
        if item is None:
            return
        self._selected_edit_id = edit_id
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        item.setSelected(True)
        item.setFocus(Qt.FocusReason.MouseFocusReason)
        if scene_click_pos is not None:
            local_pt = item.mapFromScene(scene_click_pos)
            pos_idx = item.document().documentLayout().hitTest(
                local_pt, Qt.HitTestAccuracy.FuzzyHit
            )
            if pos_idx >= 0:
                cur = item.textCursor()
                cur.setPosition(pos_idx)
                item.setTextCursor(cur)
        else:
            cur = item.textCursor()
            cur.movePosition(QTextCursor.MoveOperation.End)
            item.setTextCursor(cur)

    def highlight_search_bbox(self, bbox: Optional[tuple[float, float, float, float]]) -> None:
        if self._search_highlight_item is not None:
            self._scene.removeItem(self._search_highlight_item)
            self._search_highlight_item = None
        if bbox is None:
            return
        x0, y0, x1, y1 = bbox
        rect_item = QGraphicsRectItem(x0 - 2, y0 - 2, (x1 - x0) + 4, (y1 - y0) + 4)
        pen = QPen(QColor("#f59e0b"), 1.5)
        pen.setCosmetic(True)
        rect_item.setPen(pen)
        rect_item.setBrush(QBrush(QColor(245, 158, 11, 50)))
        rect_item.setZValue(15)
        self._scene.addItem(rect_item)
        self._search_highlight_item = rect_item
        self.centerOn((x0 + x1) * 0.5, (y0 + y1) * 0.5)

    def _on_item_selected(self, edit_id: str) -> None:
        self._selected_edit_id = edit_id
        self.editSelected.emit(edit_id)

    def _hit_test_run(self, scene_pos: QPointF) -> Optional[TextRun]:
        sx, sy = scene_pos.x(), scene_pos.y()
        for run in self._runs:
            if run.run_id in self._hidden_run_ids:
                continue
            x0, y0, x1, y1 = run.bbox
            if (x0 - 2.0) <= sx <= (x1 + 2.0) and (y0 - 2.0) <= sy <= (y1 + 2.0):
                return run
        return None

    def _clear_hover(self) -> None:
        if self._hover_tint_item is not None:
            self._scene.removeItem(self._hover_tint_item)
            self._hover_tint_item = None
        if self._hover_line_item is not None:
            self._scene.removeItem(self._hover_line_item)
            self._hover_line_item = None
        self._hovered_run_id = None
        self.setToolTip("")

    def _show_hover(self, run: TextRun) -> None:
        if self._hovered_run_id == run.run_id:
            return
        self._clear_hover()
        self._hovered_run_id = run.run_id
        x0, y0, x1, y1 = run.bbox

        # Subtle underline + faint tint instead of an intrusive block box
        tint = QGraphicsRectItem(x0 - 1.0, y0 - 0.5, (x1 - x0) + 2.0, (y1 - y0) + 1.0)
        tint.setPen(Qt.PenStyle.NoPen)
        tint.setBrush(QBrush(QColor(56, 189, 248, 22)))
        tint.setZValue(10)
        self._scene.addItem(tint)
        self._hover_tint_item = tint

        by = run.origin[1] + 1.5
        line = QGraphicsLineItem(x0, by, x1, by)
        pen = QPen(QColor(56, 189, 248, 175), 1.2)
        pen.setCosmetic(True)
        line.setPen(pen)
        line.setZValue(11)
        self._scene.addItem(line)
        self._hover_line_item = line

        self.setToolTip(f"{run.font_name} • {run.font_size:.1f} pt\nClick at any character to edit")

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.MiddleButton or (
            event.button() == Qt.MouseButton.LeftButton
            and (self._mode == "pan" or self._space_down)
        ):
            self._panning = True
            self._pan_start = event.position()
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return

        if self._preview_mode:
            super().mousePressEvent(event)
            return

        if event.button() == Qt.MouseButton.LeftButton:
            scene_pos = self.mapToScene(event.position().toPoint())
            for it in self._scene.items(scene_pos):
                if isinstance(it, EditablePdfTextItem):
                    self.setFocus(Qt.FocusReason.MouseFocusReason)
                    super().mousePressEvent(event)
                    return

            if self._mode == "edit":
                run = self._hit_test_run(scene_pos)
                if run is not None:
                    self._clear_hover()
                    self.runClicked.emit(run.run_id, scene_pos)
                    event.accept()
                    return
                self._scene.clearFocus()
                self._scene.clearSelection()
                self._selected_edit_id = None
                self.selectionCleared.emit()
            elif self._mode == "add":
                pw, ph = self._page_size
                if 0 <= scene_pos.x() <= pw and 0 <= scene_pos.y() <= ph:
                    self.startWritingAt.emit(float(scene_pos.x()), float(scene_pos.y()))
                    event.accept()
                    return

        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if (
            not self._preview_mode
            and event.button() == Qt.MouseButton.LeftButton
            and self._mode == "edit"
            and not self._space_down
        ):
            scene_pos = self.mapToScene(event.position().toPoint())
            over_edit = any(
                isinstance(it, EditablePdfTextItem) for it in self._scene.items(scene_pos)
            )
            if not over_edit and self._hit_test_run(scene_pos) is None:
                pw, ph = self._page_size
                if 0 <= scene_pos.x() <= pw and 0 <= scene_pos.y() <= ph:
                    self.startWritingAt.emit(float(scene_pos.x()), float(scene_pos.y()))
                    event.accept()
                    return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._panning:
            delta = event.position() - self._pan_start
            self._pan_start = event.position()
            self.horizontalScrollBar().setValue(
                self.horizontalScrollBar().value() - int(delta.x())
            )
            self.verticalScrollBar().setValue(
                self.verticalScrollBar().value() - int(delta.y())
            )
            event.accept()
            return

        if not self._preview_mode and self._mode == "edit" and not self._space_down:
            scene_pos = self.mapToScene(event.position().toPoint())
            over_edit = any(
                isinstance(it, EditablePdfTextItem) for it in self._scene.items(scene_pos)
            )
            if over_edit:
                self._clear_hover()
                self.viewport().setCursor(Qt.CursorShape.IBeamCursor)
            else:
                run = self._hit_test_run(scene_pos)
                if run is not None:
                    self._show_hover(run)
                    self.viewport().setCursor(Qt.CursorShape.IBeamCursor)
                else:
                    self._clear_hover()
                    self.viewport().setCursor(Qt.CursorShape.ArrowCursor)

        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._panning:
            self._panning = False
            self.set_mode(self._mode)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            delta = event.angleDelta().y()
            factor = 1.12 if delta > 0 else (1.0 / 1.12)
            self.set_zoom(self._zoom * factor)
            event.accept()
            return
        super().wheelEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Space and not isinstance(
            self._scene.focusItem(), EditablePdfTextItem
        ):
            self._space_down = True
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()
            return
        if (
            event.key() == Qt.Key.Key_Delete
            and self._selected_edit_id
            and not isinstance(self._scene.focusItem(), EditablePdfTextItem)
        ):
            self.deleteRequested.emit(self._selected_edit_id)
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Space and self._space_down:
            self._space_down = False
            self.set_mode(self._mode)
            event.accept()
            return
        super().keyReleaseEvent(event)

    def dragEnterEvent(self, event) -> None:
        if self._extract_dropped_pdf(event):
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        if self._extract_dropped_pdf(event):
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def dropEvent(self, event) -> None:
        path = self._extract_dropped_pdf(event)
        if path:
            event.acceptProposedAction()
            self.pdfFileDropped.emit(path)
            return
        super().dropEvent(event)

    @staticmethod
    def _extract_dropped_pdf(event) -> Optional[str]:
        if not event.mimeData().hasUrls():
            return None
        for url in event.mimeData().urls():
            path = url.toLocalFile()
            if path and path.lower().endswith(".pdf"):
                return path
        return None
