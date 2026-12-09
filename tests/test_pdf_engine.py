"""End-to-end tests for PDF text extraction, background-preserving edits, and GUI smoke test."""

from __future__ import annotations

import os
from pathlib import Path

import pymupdf

from app.models import TextEdit
from app.pdf_engine import PdfDocumentEngine, PdfPasswordRequiredError


def test_edit_existing_text_preserves_font_background_and_adjacent_lines(tmp_path: Path) -> None:
    src_pdf = tmp_path / "sample.pdf"
    out_pdf = tmp_path / "edited.pdf"

    doc = pymupdf.open()
    page = doc.new_page(width=450, height=260)
    # Colored banner behind text
    page.draw_rect(
        pymupdf.Rect(20, 20, 430, 220),
        color=(0.1, 0.2, 0.5),
        fill=(0.88, 0.94, 1.0),
    )
    page.insert_font(fontname="FGeo", fontfile=r"C:\Windows\Fonts\georgia.ttf")
    page.insert_font(fontname="FGeoB", fontfile=r"C:\Windows\Fonts\georgiab.ttf")

    # Tightly spaced lines (14pt font, 15.5pt line step)
    page.insert_text((40, 60), "Invoice #100", fontname="FGeoB", fontsize=14, color=(0.1, 0.1, 0.3))
    page.insert_text((40, 75.5), "Customer: Alice", fontname="FGeo", fontsize=14, color=(0.0, 0.0, 0.0))
    page.insert_text((40, 91.0), "Total: $250.00", fontname="FGeo", fontsize=14, color=(0.0, 0.0, 0.0))
    doc.save(str(src_pdf))
    doc.close()

    engine = PdfDocumentEngine()
    engine.open_file(str(src_pdf))
    runs = engine.get_page_runs(0)
    assert len(runs) == 3

    target_run = runs[0]
    assert "Invoice" in target_run.original_text
    assert target_run.is_bold is True

    edit = TextEdit(
        edit_id=target_run.run_id,
        page_index=0,
        is_new=False,
        original_text=target_run.original_text,
        new_text="Invoice #999",
        origin=target_run.origin,
        bbox=target_run.bbox,
        redact_bbox=target_run.redact_bbox,
        font_name=target_run.font_name,
        font_size=target_run.font_size,
        color_rgb=target_run.color_rgb,
        is_bold=target_run.is_bold,
        is_italic=target_run.is_italic,
        is_serif=target_run.is_serif,
        is_mono=target_run.is_mono,
        run_id=target_run.run_id,
        line_height=target_run.line_height,
        direction=target_run.direction,
    )
    engine.save_to_path(str(out_pdf), [edit])
    engine.close()

    reopened = pymupdf.open(str(out_pdf))
    p0 = reopened[0]
    full_txt = p0.get_text().replace("\xa0", " ")
    assert "Invoice #999" in full_txt
    assert "Invoice #100" not in full_txt
    assert "Customer: Alice" in full_txt
    assert "Total: $250.00" in full_txt
    # Colored background rectangle must remain intact
    assert len(p0.get_drawings()) == 1

    # Verify edited span still uses Georgia Bold at 14pt
    d = p0.get_text("dict")
    spans = [
        sp
        for b in d["blocks"]
        for l in b.get("lines", [])
        for sp in l.get("spans", [])
    ]
    edited_span = next(s for s in spans if "999" in s["text"])
    assert "georgia" in edited_span["font"].lower()
    assert abs(edited_span["size"] - 14.0) < 0.2
    reopened.close()


def test_subsetted_pdf_edit_with_new_glyphs(tmp_path: Path) -> None:
    src_pdf = tmp_path / "subset.pdf"
    out_pdf = tmp_path / "subset_edited.pdf"

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_font(fontname="FCal", fontfile=r"C:\Windows\Fonts\calibri.ttf")
    page.insert_text((60, 80), "Hello", fontname="FCal", fontsize=16)
    doc.subset_fonts()
    doc.save(str(src_pdf))
    doc.close()

    engine = PdfDocumentEngine()
    engine.open_file(str(src_pdf))
    runs = engine.get_page_runs(0)
    assert len(runs) == 1
    r0 = runs[0]

    edit = TextEdit(
        edit_id=r0.run_id,
        page_index=0,
        is_new=False,
        original_text=r0.original_text,
        new_text="Quick Zebra 42",
        origin=r0.origin,
        bbox=r0.bbox,
        redact_bbox=r0.redact_bbox,
        font_name=r0.font_name,
        font_size=r0.font_size,
        color_rgb=r0.color_rgb,
        is_bold=r0.is_bold,
        is_italic=r0.is_italic,
        run_id=r0.run_id,
        line_height=r0.line_height,
    )
    engine.save_to_path(str(out_pdf), [edit])
    engine.close()

    reopened = pymupdf.open(str(out_pdf))
    txt = reopened[0].get_text().replace("\xa0", " ")
    assert "Quick Zebra 42" in txt
    assert "Hello" not in txt
    reopened.close()


def test_mainwindow_headless_smoke(tmp_path: Path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QPointF
    from PySide6.QtWidgets import QApplication
    from app.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    pdf_path = tmp_path / "gui_test.pdf"
    out_path = tmp_path / "gui_saved.pdf"
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_font(fontname="FGeo", fontfile=r"C:\Windows\Fonts\georgia.ttf")
    p.insert_text((50, 50), "Click Me", fontname="FGeo", fontsize=14)
    doc.save(str(pdf_path))
    doc.close()

    win = MainWindow()
    win.show()
    win.open_pdf(str(pdf_path))
    app.processEvents()
    assert win.engine.page_count == 1
    runs = win.engine.get_page_runs(0)
    assert len(runs) == 1

    # Verify auto-detected font banner matches Georgia 14pt
    assert win._primary_style is not None
    assert "georgia" in win._primary_style.resolved.display_family.lower()
    assert abs(win._primary_style.font_size - 14.0) < 0.2
    assert "Georgia" in win._detected_pill.text()

    # Simulate clicking inside the text run with real mouse + typing at cursor
    from PySide6.QtTest import QTest
    from PySide6.QtCore import Qt

    r = runs[0]
    cx = (r.bbox[0] + r.bbox[2]) / 2
    cy = (r.bbox[1] + r.bbox[3]) / 2
    vp_pt = win.canvas.mapFromScene(cx, cy)
    QTest.mouseClick(
        win.canvas.viewport(),
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
        vp_pt,
    )
    app.processEvents()

    # Cursor editing should insert at clicked character position, not overwrite whole line
    QTest.keyClicks(win.canvas.viewport(), "X")
    app.processEvents()
    edited_val = win._edits[r.run_id].new_text
    assert "X" in edited_val and "Click" in edited_val and edited_val != "X"

    # Trigger live PyMuPDF output preview render
    win._render_inspector_live_preview()
    assert win.inspector._preview_img_lbl.pixmap() is not None
    assert not win.inspector._preview_img_lbl.pixmap().isNull()

    # Simulate starting to write on blank space in auto-detected font
    win._on_start_writing_at(100.0, 200.0)
    app.processEvents()
    QTest.keyClicks(win.canvas.viewport(), "Added Note")
    app.processEvents()
    win._commit_current_focus()
    app.processEvents()

    # Test Preview Output toggle mode
    win._act_preview.setChecked(True)
    app.processEvents()
    assert win.canvas.preview_mode is True
    win._act_preview.setChecked(False)
    app.processEvents()

    assert win._perform_save(str(out_path)) is True
    assert win._is_dirty() is False

    reopened = pymupdf.open(str(out_path))
    saved_txt = reopened[0].get_text().replace("\xa0", " ")
    assert edited_val in saved_txt
    assert "Added Note" in saved_txt
    reopened.close()

    win.close()
    app.processEvents()


def test_encrypted_pdf_and_canvas_drop(tmp_path: Path) -> None:
    import pytest
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
    from PySide6.QtGui import QDropEvent
    from PySide6.QtWidgets import QApplication
    from app.main_window import MainWindow

    sec_pdf = tmp_path / "locked.pdf"
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_text((50, 50), "Secret Content", fontsize=12)
    doc.save(
        str(sec_pdf),
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        user_pw="open123",
        owner_pw="owner123",
    )
    doc.close()

    engine = PdfDocumentEngine()
    with pytest.raises(PdfPasswordRequiredError):
        engine.open_file(str(sec_pdf))
    engine.open_file(str(sec_pdf), password="open123")
    assert "Secret Content" in engine.get_page_runs(0)[0].original_text
    engine.close()

    # Verify dropping a PDF onto PdfCanvasView opens it in MainWindow
    open_pdf = tmp_path / "dropped.pdf"
    d2 = pymupdf.open()
    d2.new_page().insert_text((50, 50), "Dropped OK", fontsize=12)
    d2.save(str(open_pdf))
    d2.close()

    app = QApplication.instance() or QApplication([])
    win = MainWindow()
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(open_pdf))])
    ev = QDropEvent(
        QPointF(20, 20),
        Qt.DropAction.CopyAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    win.canvas.dropEvent(ev)
    app.processEvents()
    assert win.engine.is_open
    assert "Dropped OK" in win.engine.get_page_runs(0)[0].original_text
    win.close()
    app.processEvents()


def test_snap_guidelines_and_paragraph_block_move(tmp_path: Path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QPointF, QRectF
    from PySide6.QtWidgets import QApplication
    from app.main_window import MainWindow
    from app.widgets.canvas_view import compute_snap_adjustment

    # 1. Test magnetic snap math (left-edge alignment + page center)
    moving = QRectF(73.0, 202.0, 120.0, 40.0)
    targets = [(QRectF(70.0, 60.0, 150.0, 30.0), 80.0)]
    dx, dy, guides = compute_snap_adjustment(
        moving, targets, page_size=(600.0, 800.0), tolerance=5.0, moving_baseline_y=215.0
    )
    assert abs(dx - (-3.0)) < 1e-6
    assert any(g.color == "#06b6d4" and abs(g.x1 - 70.0) < 1e-6 for g in guides)

    # Page center snap (page_cx = 300.0 -> moving center = 298.0 => dx = +2.0)
    moving_center = QRectF(238.0, 380.0, 120.0, 40.0)
    dx_c, dy_c, guides_c = compute_snap_adjustment(
        moving_center, [], page_size=(600.0, 800.0), tolerance=5.0
    )
    assert abs(dx_c - 2.0) < 1e-6
    assert abs(dy_c - 0.0) < 1e-6
    assert len(guides_c) == 2
    assert all(g.color == "#ec4899" for g in guides_c)

    # 2. End-to-end paragraph edit + block move + undo/redo + save
    src_pdf = tmp_path / "para.pdf"
    out_pdf = tmp_path / "para_moved.pdf"
    doc = pymupdf.open()
    p = doc.new_page(width=600, height=800)
    p.insert_font(fontname="FGeo", fontfile=r"C:\Windows\Fonts\georgia.ttf")
    p.insert_text((60, 80), "Line One", fontname="FGeo", fontsize=12)
    p.insert_text((60, 95), "Line Two", fontname="FGeo", fontsize=12)
    p.insert_text((60, 110), "Line Three", fontname="FGeo", fontsize=12)
    p.insert_text((60, 300), "Footer Block", fontname="FGeo", fontsize=12)
    doc.save(str(src_pdf))
    doc.close()

    app = QApplication.instance() or QApplication([])
    win = MainWindow()
    win.open_pdf(str(src_pdf))
    runs = win.engine.get_page_runs(0)
    assert len(runs) == 4
    para_bid = runs[0].block_id
    assert para_bid == runs[1].block_id == runs[2].block_id
    assert runs[3].block_id != para_bid

    # Edit line 2 first
    win._on_run_clicked(runs[1].run_id, QPointF(70.0, 92.0))
    win._on_edit_text_changed(runs[1].run_id, "Line Two Edited")
    win._on_edit_text_committed(runs[1].run_id, "Line Two Edited")

    # Move entire paragraph block by (+50, +90)
    win._on_block_drag_prepare(para_bid)
    win._on_block_moved(para_bid, 50.0, 90.0)

    # All 3 paragraph lines must have shifted consistently
    assert abs(win._edits[runs[0].run_id].origin[0] - 110.0) < 0.1
    assert abs(win._edits[runs[0].run_id].origin[1] - 170.0) < 0.1
    assert abs(win._edits[runs[1].run_id].origin[1] - 185.0) < 0.1
    assert abs(win._edits[runs[2].run_id].origin[1] - 200.0) < 0.1
    assert win._edits[runs[1].run_id].new_text == "Line Two Edited"

    # Undo should revert the whole block move cleanly while preserving the text edit
    win._undo_stack.undo()
    assert abs(win._edits[runs[1].run_id].origin[1] - 95.0) < 0.1
    assert runs[0].run_id not in win._edits

    # Redo and save
    win._undo_stack.redo()
    assert win._perform_save(str(out_pdf)) is True

    reopened = pymupdf.open(str(out_pdf))
    new_runs = win.engine.get_page_runs(0)
    by_txt = {r.original_text: r for r in new_runs}
    assert abs(by_txt["Line One"].origin[0] - 110.0) < 0.2
    assert abs(by_txt["Line One"].origin[1] - 170.0) < 0.2
    assert abs(by_txt["Line Two Edited"].origin[1] - 185.0) < 0.2
    assert abs(by_txt["Line Three"].origin[1] - 200.0) < 0.2
    assert abs(by_txt["Footer Block"].origin[1] - 300.0) < 0.2
    reopened.close()
    win.close()
    app.processEvents()
