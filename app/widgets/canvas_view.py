"""Interactive PDF page canvas with cursor-level editing, paragraph block moving, and snapping guidelines."""

from __future__ import annotations

import math
from dataclasses import dataclass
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


@dataclass
class SnapGuide:
    """Visual alignment guideline rendered during dragging."""

    x1: float
    y1: float
    x2: float
    y2: float
    color: str = "#06b6d4"
    dashed: bool = False


def compute_snap_adjustment(
    moving_rect: QRectF,
    targets: list[tuple[QRectF, Optional[float]]],
    page_size: tuple[float, float],
    tolerance: float = 5.0,
    moving_baseline_y: Optional[float] = None,
) -> tuple[float, float, list[SnapGuide]]:
    """Compute magnetic (dx, dy) snap offsets and visual guidelines against page & block targets."""
    pw, ph = page_size
    best_dx = 0.0
    best_x_dist = tolerance + 1e-6
    best_x_guide: Optional[SnapGuide] = None

    best_dy = 0.0
    best_y_dist = tolerance + 1e-6
    best_y_guide: Optional[SnapGuide] = None

    m_left = moving_rect.left()
    m_right = moving_rect.right()
    m_cx = moving_rect.center().x()
    m_top = moving_rect.top()
    m_bottom = moving_rect.bottom()
    m_cy = moving_rect.center().y()

    # 1. Page center guidelines (magenta)
    page_cx = pw * 0.5
    if abs(m_cx - page_cx) <= best_x_dist:
        best_x_dist = abs(m_cx - page_cx)
        best_dx = page_cx - m_cx
        best_x_guide = SnapGuide(page_cx, 0.0, page_cx, ph, color="#ec4899", dashed=True)

    page_cy = ph * 0.5
    if abs(m_cy - page_cy) <= best_y_dist:
        best_y_dist = abs(m_cy - page_cy)
        best_dy = page_cy - m_cy
        best_y_guide = SnapGuide(0.0, page_cy, pw, page_cy, color="#ec4899", dashed=True)

    # 2. Target blocks / lines (cyan)
    for t_rect, t_base_y in targets:
        t_left = t_rect.left()
        t_right = t_rect.right()
        t_cx = t_rect.center().x()
        t_top = t_rect.top()
        t_bottom = t_rect.bottom()
        t_cy = t_rect.center().y()

        x_pairs = (
            (m_left, t_left),
            (m_right, t_right),
            (m_cx, t_cx),
            (m_left, t_right),
            (m_right, t_left),
        )
        for m_val, t_val in x_pairs:
            dist = abs(m_val - t_val)
            if dist < best_x_dist:
                best_x_dist = dist
                best_dx = t_val - m_val
                gy0 = min(m_top, t_top) - 10.0
                gy1 = max(m_bottom, t_bottom) + 10.0
                best_x_guide = SnapGuide(t_val, gy0, t_val, gy1, color="#06b6d4", dashed=False)

        y_pairs: list[tuple[float, float]] = [
            (m_top, t_top),
            (m_bottom, t_bottom),
            (m_cy, t_cy),
            (m_top, t_bottom),
            (m_bottom, t_top),
        ]
        if moving_baseline_y is not None and t_base_y is not None:
            y_pairs.append((moving_baseline_y, t_base_y))

        for m_val, t_val in y_pairs:
            dist = abs(m_val - t_val)
            if dist < best_y_dist:
                best_y_dist = dist
                best_dy = t_val - m_val
                gx0 = min(m_left, t_left) - 10.0
                gx1 = max(m_right, t_right) + 10.0
                best_y_guide = SnapGuide(gx0, t_val, gx1, t_val, color="#06b6d4", dashed=False)

    guides: list[SnapGuide] = []
    if best_x_guide is not None:
        # Adjust span for final snapped Y
        if best_x_guide.color == "#06b6d4":
            best_x_guide.y1 = min(best_x_guide.y1, m_top + best_dy - 10.0)
            best_x_guide.y2 = max(best_x_guide.y2, m_bottom + best_dy + 10.0)
        guides.append(best_x_guide)
    if best_y_guide is not None:
        if best_y_guide.color == "#06b6d4":
            best_y_guide.x1 = min(best_y_guide.x1, m_left + best_dx - 10.0)
            best_y_guide.x2 = max(best_y_guide.x2, m_right + best_dx + 10.0)
        guides.append(best_y_guide)

    return best_dx, best_dy, guides


class EditablePdfTextItem(QGraphicsTextItem):
    """Inline WYSIWYG text item positioned at the exact PDF baseline with blinking text cursor."""

    textChangedByUser = Signal(str, str)   # (edit_id, new_text)
    editingFinished = Signal(str, str)     # (edit_id, final_text)
    itemSelected = Signal(str)             # (edit_id)
    itemMoved = Signal(str, float, float)  # (edit_id, new_origin_x, new_origin_y)

    def __init__(
        self,
        edit: TextEdit,
        resolved: ResolvedFont,
        logical_dpi: float = 96.0,
        canvas_view: Optional["PdfCanvasView"] = None,
    ) -> None:
        super().__init__()
        self.edit_id = edit.edit_id
        self.block_id = edit.block_id or edit.edit_id
        self.logical_dpi = max(72.0, logical_dpi)
        self._canvas_view = canvas_view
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
        self.block_id = edit.block_id or edit.edit_id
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

    def scene_rect_tight(self) -> QRectF:
        """Return this item's bounding rect in scene coordinates."""
        return self.mapRectToScene(self.boundingRect())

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
            pen = QPen(QColor(59, 130, 246, 140), 0.75, Qt.PenStyle.SolidLine)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(rect.adjusted(-1.5, -0.5, 2.5, 0.5))

            # Blue handle: drag this line (with snapping)
            handle = QRectF(rect.left() - 1.5, rect.top() - 7.5, 14.0, 6.5)
            painter.setBrush(QColor(59, 130, 246, 215))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(handle, 1.5, 1.5)

            # Indigo handle beside it when part of a paragraph block: drag whole paragraph
            if self._canvas_view is not None and self._canvas_view.block_item_count(self.block_id) > 1:
                b_handle = QRectF(rect.left() + 14.5, rect.top() - 7.5, 22.0, 6.5)
                painter.setBrush(QColor(99, 102, 241, 220))
                painter.drawRoundedRect(b_handle, 1.5, 1.5)

            painter.restore()

            if not self.toPlainText():
                painter.save()
                hint_pen = QPen(QColor(148, 163, 184, 140), 0.75, Qt.PenStyle.DashLine)
                hint_pen.setCosmetic(True)
                painter.setPen(hint_pen)
                painter.drawLine(QPointF(0, self._ascent_offset), QPointF(48, self._ascent_offset))
                painter.restore()

        clean_opt = QStyleOptionGraphicsItem(option)
        clean_opt.state &= ~(
            QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_HasFocus
        )
        super().paint(painter, clean_opt, widget)

    def _is_on_drag_handle(self, local_pos: QPointF) -> bool:
        rect = self.boundingRect()
        handle = QRectF(rect.left() - 4.0, rect.top() - 10.0, 18.0, 10.0)
        return handle.contains(local_pos)

    def _is_on_block_handle(self, local_pos: QPointF) -> bool:
        if self._canvas_view is None or self._canvas_view.block_item_count(self.block_id) <= 1:
            return False
        rect = self.boundingRect()
        handle = QRectF(rect.left() + 14.0, rect.top() - 10.0, 24.0, 10.0)
        return handle.contains(local_pos)

    def mousePressEvent(self, event) -> None:
        self.itemSelected.emit(self.edit_id)
        if event.button() == Qt.MouseButton.LeftButton:
            if self._is_on_block_handle(event.pos()) and self._canvas_view is not None:
                self._canvas_view.begin_block_drag(self.block_id, event.scenePos())
                event.accept()
                return
            if self._is_on_drag_handle(event.pos()) or (
                event.modifiers() & Qt.KeyboardModifier.AltModifier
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
            raw_pos = self._drag_start_pos + delta
            if self._canvas_view is not None:
                bypass = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
                local_br = self.boundingRect()
                proposed_scene = QRectF(
                    raw_pos.x() + local_br.left(),
                    raw_pos.y() + local_br.top(),
                    local_br.width(),
                    local_br.height(),
                )
                dx_snap, dy_snap = self._canvas_view.apply_snap_guides(
                    proposed_scene,
                    exclude_block_id=None,
                    exclude_edit_ids={self.edit_id},
                    baseline_y=raw_pos.y() + self._ascent_offset,
                    bypass=bypass,
                )
                self.setPos(raw_pos.x() + dx_snap, raw_pos.y() + dy_snap)
            else:
                self.setPos(raw_pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._dragging_move:
            self._dragging_move = False
            self.setCursor(Qt.CursorShape.IBeamCursor)
            if self._canvas_view is not None:
                self._canvas_view.clear_snap_guides()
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
    """Zoomable, pannable PDF canvas supporting cursor editing, paragraph moving, and snapping."""

    runClicked = Signal(str, QPointF)           # (run_id, scene_pos)
    startWritingAt = Signal(float, float)       # (pdf_x, pdf_y)
    editSelected = Signal(str)                  # (edit_id)
    editTextChanged = Signal(str, str)          # (edit_id, new_text)
    editTextCommitted = Signal(str, str)        # (edit_id, final_text)
    editMoved = Signal(str, float, float)       # (edit_id, new_ox, new_oy)
    blockDragPrepare = Signal(str)              # (block_id) -> promote sibling runs
    blockMoved = Signal(str, float, float)      # (block_id, dx, dy)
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

        self._mode = "edit"  # edit | add | move_block | pan
        self._preview_mode = False
        self._zoom = 1.35
        self._page_size = (612.0, 792.0)
        self._runs: list[TextRun] = []
        self._hidden_run_ids: set[str] = set()
        self._edit_items: dict[str, EditablePdfTextItem] = {}
        self._selected_edit_id: Optional[str] = None
        self._hovered_run_id: Optional[str] = None
        self._hovered_block_id: Optional[str] = None

        self._paper_item: Optional[QGraphicsRectItem] = None
        self._pixmap_item: Optional[QGraphicsPixmapItem] = None
        self._hover_tint_item: Optional[QGraphicsRectItem] = None
        self._hover_line_item: Optional[QGraphicsLineItem] = None
        self._block_hover_item: Optional[QGraphicsRectItem] = None
        self._search_highlight_item: Optional[QGraphicsRectItem] = None
        self._snap_guide_items: list[QGraphicsLineItem] = []

        self._dragging_block_id: Optional[str] = None
        self._block_drag_start_scene = QPointF()
        self._block_drag_items: dict[str, QPointF] = {}
        self._block_drag_union = QRectF()
        self._block_drag_top_baseline: Optional[float] = None
        self._block_drag_last_delta = QPointF(0.0, 0.0)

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
        self.clear_snap_guides()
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
        elif mode == "move_block":
            self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        else:
            self.viewport().setCursor(Qt.CursorShape.ArrowCursor)

        # In move_block mode, disable text interaction so dragging anywhere inside a block works
        for item in self._edit_items.values():
            if self._preview_mode or mode == "move_block":
                item.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
                item.setCursor(
                    Qt.CursorShape.SizeAllCursor if mode == "move_block" else Qt.CursorShape.ArrowCursor
                )
            else:
                item.setTextInteractionFlags(Qt.TextInteractionFlag.TextEditorInteraction)
                item.setCursor(Qt.CursorShape.IBeamCursor)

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

    def block_item_count(self, block_id: str) -> int:
        """Return total visible runs + edit items belonging to a paragraph block."""
        if not block_id:
            return 0
        count = sum(
            1 for r in self._runs
            if r.run_id not in self._hidden_run_ids and (r.block_id or r.run_id) == block_id
        )
        count += sum(1 for it in self._edit_items.values() if it.block_id == block_id)
        return count

    def _get_block_rect(self, block_id: str) -> Optional[QRectF]:
        rects: list[QRectF] = []
        for r in self._runs:
            if r.run_id in self._hidden_run_ids:
                continue
            if (r.block_id or r.run_id) == block_id:
                x0, y0, x1, y1 = r.bbox
                rects.append(QRectF(x0, y0, x1 - x0, y1 - y0))
        for it in self._edit_items.values():
            if it.block_id == block_id:
                rects.append(it.scene_rect_tight())
        if not rects:
            return None
        union = rects[0]
        for rc in rects[1:]:
            union = union.united(rc)
        return union

    def _collect_snap_targets(
        self,
        exclude_block_id: Optional[str] = None,
        exclude_edit_ids: Optional[set[str]] = None,
    ) -> list[tuple[QRectF, Optional[float]]]:
        """Collect all non-dragged block/line bounding boxes on the page as snap targets."""
        excl_edits = exclude_edit_ids or set()
        grouped: dict[str, tuple[QRectF, Optional[float]]] = {}

        for r in self._runs:
            if r.run_id in self._hidden_run_ids:
                continue
            bid = r.block_id or r.run_id
            if exclude_block_id and bid == exclude_block_id:
                continue
            x0, y0, x1, y1 = r.bbox
            rc = QRectF(x0, y0, x1 - x0, y1 - y0)
            if bid not in grouped:
                grouped[bid] = (rc, r.origin[1])
            else:
                prev_rc, prev_base = grouped[bid]
                grouped[bid] = (prev_rc.united(rc), prev_base)

        for eid, it in self._edit_items.items():
            if eid in excl_edits:
                continue
            if exclude_block_id and it.block_id == exclude_block_id:
                continue
            rc = it.scene_rect_tight()
            base_y = it.current_origin()[1]
            # When moving a single item, snap against sibling lines & other blocks individually
            key = eid if exclude_block_id is None else it.block_id
            if key not in grouped:
                grouped[key] = (rc, base_y)
            else:
                prev_rc, prev_base = grouped[key]
                grouped[key] = (prev_rc.united(rc), prev_base)

        return list(grouped.values())

    def apply_snap_guides(
        self,
        moving_rect: QRectF,
        exclude_block_id: Optional[str] = None,
        exclude_edit_ids: Optional[set[str]] = None,
        baseline_y: Optional[float] = None,
        bypass: bool = False,
    ) -> tuple[float, float]:
        """Compute snapping offset for moving_rect and render live guide lines on canvas."""
        self.clear_snap_guides()
        if bypass:
            return 0.0, 0.0

        targets = self._collect_snap_targets(exclude_block_id, exclude_edit_ids)
        tol = 5.0 / max(0.6, self._zoom)
        dx, dy, guides = compute_snap_adjustment(
            moving_rect,
            targets,
            self._page_size,
            tolerance=tol,
            moving_baseline_y=baseline_y,
        )
        for g in guides:
            line = QGraphicsLineItem(g.x1, g.y1, g.x2, g.y2)
            pen = QPen(
                QColor(g.color),
                1.1,
                Qt.PenStyle.DashLine if g.dashed else Qt.PenStyle.SolidLine,
            )
            pen.setCosmetic(True)
            line.setPen(pen)
            line.setZValue(30)
            self._scene.addItem(line)
            self._snap_guide_items.append(line)
        return dx, dy

    def clear_snap_guides(self) -> None:
        for item in self._snap_guide_items:
            self._scene.removeItem(item)
        self._snap_guide_items.clear()

    def begin_block_drag(self, block_id: str, scene_pos: QPointF) -> None:
        """Promote all lines in block_id to movable items and start a synchronized drag."""
        self._clear_hover()
        self.blockDragPrepare.emit(block_id)

        items = [it for it in self._edit_items.values() if it.block_id == block_id]
        if not items:
            return

        self._dragging_block_id = block_id
        self._block_drag_start_scene = scene_pos
        self._block_drag_items = {it.edit_id: it.pos() for it in items}
        self._block_drag_last_delta = QPointF(0.0, 0.0)

        rects = [it.scene_rect_tight() for it in items]
        union = rects[0]
        for rc in rects[1:]:
            union = union.united(rc)
        self._block_drag_union = union
        self._block_drag_top_baseline = min(it.current_origin()[1] for it in items)
        self.viewport().setCursor(Qt.CursorShape.SizeAllCursor)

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
        self._snap_guide_items.clear()
        self._paper_item = None
        self._pixmap_item = None
        self._hover_tint_item = None
        self._hover_line_item = None
        self._block_hover_item = None
        self._search_highlight_item = None
        self._hovered_run_id = None
        self._hovered_block_id = None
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

        item = EditablePdfTextItem(
            edit, resolved, logical_dpi=self.logicalDpiY(), canvas_view=self
        )
        item.set_preview_mode(self._preview_mode)
        if self._mode == "move_block":
            item.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
            item.setCursor(Qt.CursorShape.SizeAllCursor)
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

    def _hit_test_block_id(self, scene_pos: QPointF) -> Optional[str]:
        for it in self._scene.items(scene_pos):
            if isinstance(it, EditablePdfTextItem):
                return it.block_id
        run = self._hit_test_run(scene_pos)
        if run is not None:
            return run.block_id or run.run_id
        # Also allow clicking inside the whitespace between lines of a paragraph block
        sx, sy = scene_pos.x(), scene_pos.y()
        seen: set[str] = set()
        for r in self._runs:
            bid = r.block_id or r.run_id
            if bid in seen:
                continue
            seen.add(bid)
            rc = self._get_block_rect(bid)
            if rc is not None and rc.adjusted(-3, -3, 3, 3).contains(sx, sy):
                return bid
        return None

    def _clear_hover(self) -> None:
        if self._hover_tint_item is not None:
            self._scene.removeItem(self._hover_tint_item)
            self._hover_tint_item = None
        if self._hover_line_item is not None:
            self._scene.removeItem(self._hover_line_item)
            self._hover_line_item = None
        if self._block_hover_item is not None:
            self._scene.removeItem(self._block_hover_item)
            self._block_hover_item = None
        self._hovered_run_id = None
        self._hovered_block_id = None
        self.setToolTip("")

    def _show_hover(self, run: TextRun) -> None:
        if self._hovered_run_id == run.run_id:
            return
        self._clear_hover()
        self._hovered_run_id = run.run_id
        x0, y0, x1, y1 = run.bbox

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

    def _show_block_hover(self, block_id: str) -> None:
        if self._hovered_block_id == block_id:
            return
        self._clear_hover()
        rc = self._get_block_rect(block_id)
        if rc is None:
            return
        self._hovered_block_id = block_id
        box = QGraphicsRectItem(rc.adjusted(-4.0, -3.0, 4.0, 3.0))
        pen = QPen(QColor("#6366f1"), 1.4, Qt.PenStyle.DashLine)
        pen.setCosmetic(True)
        box.setPen(pen)
        box.setBrush(QBrush(QColor(99, 102, 241, 22)))
        box.setZValue(12)
        self._scene.addItem(box)
        self._block_hover_item = box
        self.setToolTip("Drag to move paragraph block (snaps to alignment guides; hold Ctrl for freehand)")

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

            if self._mode == "move_block":
                bid = self._hit_test_block_id(scene_pos)
                if bid is not None:
                    self.begin_block_drag(bid, scene_pos)
                    event.accept()
                    return
                self._scene.clearFocus()
                self._scene.clearSelection()
                self._selected_edit_id = None
                self.selectionCleared.emit()
                return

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

        if self._dragging_block_id is not None:
            scene_pos = self.mapToScene(event.position().toPoint())
            raw_delta = scene_pos - self._block_drag_start_scene
            proposed_rect = self._block_drag_union.translated(raw_delta.x(), raw_delta.y())
            bypass = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
            base_y = (
                self._block_drag_top_baseline + raw_delta.y()
                if self._block_drag_top_baseline is not None
                else None
            )
            snap_dx, snap_dy = self.apply_snap_guides(
                proposed_rect,
                exclude_block_id=self._dragging_block_id,
                exclude_edit_ids=set(self._block_drag_items.keys()),
                baseline_y=base_y,
                bypass=bypass,
            )
            total_dx = raw_delta.x() + snap_dx
            total_dy = raw_delta.y() + snap_dy
            self._block_drag_last_delta = QPointF(total_dx, total_dy)

            for eid, start_pos in self._block_drag_items.items():
                item = self._edit_items.get(eid)
                if item is not None:
                    item.setPos(start_pos.x() + total_dx, start_pos.y() + total_dy)
            event.accept()
            return

        if not self._preview_mode and not self._space_down:
            scene_pos = self.mapToScene(event.position().toPoint())
            if self._mode == "move_block":
                bid = self._hit_test_block_id(scene_pos)
                if bid is not None:
                    self._show_block_hover(bid)
                    self.viewport().setCursor(Qt.CursorShape.SizeAllCursor)
                else:
                    self._clear_hover()
                    self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
            elif self._mode == "edit":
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

        if self._dragging_block_id is not None:
            bid = self._dragging_block_id
            dx = float(self._block_drag_last_delta.x())
            dy = float(self._block_drag_last_delta.y())
            self._dragging_block_id = None
            self._block_drag_items.clear()
            self.clear_snap_guides()
            self.set_mode(self._mode)
            self.blockMoved.emit(bid, dx, dy)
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
