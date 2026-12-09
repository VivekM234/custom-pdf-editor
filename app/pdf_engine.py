"""PyMuPDF-powered PDF reading, clean text removal, exact-font writing, and rendering."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import math
import os
from typing import Optional

import pymupdf

from app.font_engine import FontResolver, SystemFontIndex, strip_subset_prefix
from app.models import DocumentFontInfo, ResolvedFont, TextEdit, TextRun


class PdfPasswordRequiredError(Exception):
    """Raised when opening an encrypted PDF that requires a password."""


@dataclass
class DetectedPdfStyle:
    """Auto-detected dominant or nearest typography style in an uploaded PDF."""

    font_name: str
    font_size: float
    color_rgb: tuple[int, int, int]
    flags: int
    line_height: float
    resolved: ResolvedFont


def _int_color_to_rgb(color_int: int) -> tuple[int, int, int]:
    """Convert PyMuPDF 24-bit integer sRGB color to (r, g, b) 0..255."""
    r = (color_int >> 16) & 0xFF
    g = (color_int >> 8) & 0xFF
    b = color_int & 0xFF
    return (r, g, b)


def _normalize_extracted_text(text: str) -> str:
    """Normalize non-breaking spaces from PDF text extraction into standard spaces."""
    return text.replace("\xa0", " ")


def _rects_overlap_1d(a0: float, a1: float, b0: float, b1: float) -> bool:
    return a0 < b1 and a1 > b0


def _clamp_redact_bboxes(runs: list[TextRun]) -> None:
    """Shrink each run's redact_bbox away from neighboring runs so redaction never clips adjacent lines."""
    for idx, run in enumerate(runs):
        x0, y0, x1, y1 = run.bbox
        w = max(1.0, x1 - x0)
        h = max(1.0, y1 - y0)

        # Gentle vertical inset avoids overlapping ascender/descender padding of adjacent lines
        v_inset = min(1.4, h * 0.12)
        rx0, ry0, rx1, ry1 = x0 + 0.15, y0 + v_inset, x1 - 0.15, y1 - v_inset
        if rx1 <= rx0:
            rx0, rx1 = x0, x1
        if ry1 <= ry0:
            ry0, ry1 = y0, y1

        rcx = (x0 + x1) * 0.5
        rcy = (y0 + y1) * 0.5

        for jdx, other in enumerate(runs):
            if idx == jdx:
                continue
            ox0, oy0, ox1, oy1 = other.bbox
            ocx = (ox0 + ox1) * 0.5
            ocy = (oy0 + oy1) * 0.5

            # Clamp vertically against runs above/below that share horizontal span
            if _rects_overlap_1d(rx0, rx1, ox0, ox1):
                if ocy < rcy and oy1 > ry0:
                    mid = max((oy1 + y0) * 0.5 + 0.15, oy1 + 0.05)
                    if mid < ry1 - 1.0:
                        ry0 = max(ry0, mid)
                elif ocy > rcy and oy0 < ry1:
                    mid = min((y1 + oy0) * 0.5 - 0.15, oy0 - 0.05)
                    if mid > ry0 + 1.0:
                        ry1 = min(ry1, mid)

            # Clamp horizontally against adjacent columns/spans on the same line
            if _rects_overlap_1d(ry0, ry1, oy0, oy1):
                if ocx < rcx and ox1 > rx0:
                    mid = max((ox1 + x0) * 0.5 + 0.1, ox1 + 0.05)
                    if mid < rx1 - 1.0:
                        rx0 = max(rx0, mid)
                elif ocx > rcx and ox0 < rx1:
                    mid = min((x1 + ox0) * 0.5 - 0.1, ox0 - 0.05)
                    if mid > rx0 + 1.0:
                        rx1 = min(rx1, mid)

        if rx1 <= rx0:
            rx0, rx1 = x0, x0 + w
        if ry1 <= ry0:
            ry0, ry1 = y0, y0 + h
        run.redact_bbox = (rx0, ry0, rx1, ry1)


class PdfDocumentEngine:
    """Manages an open PDF document, text extraction, preview rendering, and saving."""

    def __init__(self, system_index: Optional[SystemFontIndex] = None) -> None:
        self.system_index = system_index or SystemFontIndex()
        self.font_resolver = FontResolver(self.system_index)
        self.doc: Optional[pymupdf.Document] = None
        self.file_path: Optional[str] = None
        self.doc_fonts: list[DocumentFontInfo] = []
        self._runs_cache: dict[int, list[TextRun]] = {}
        self._base_pdf_bytes: Optional[bytes] = None

    @property
    def is_open(self) -> bool:
        return self.doc is not None

    @property
    def page_count(self) -> int:
        return len(self.doc) if self.doc is not None else 0

    def open_file(self, path: str, password: Optional[str] = None) -> None:
        """Open a PDF from disk, authenticate if encrypted, and index its embedded fonts."""
        with open(path, "rb") as fh:
            data = fh.read()
        doc = pymupdf.open(stream=data, filetype="pdf")
        if doc.needs_pass:
            if not password or not doc.authenticate(password):
                doc.close()
                raise PdfPasswordRequiredError("This PDF is password-protected.")
        elif doc.is_encrypted:
            doc.authenticate("")

        self.close()
        self.doc = doc
        self._base_pdf_bytes = data
        self.file_path = os.path.abspath(path)
        self.doc_fonts = self.font_resolver.index_document(self.doc)
        self._runs_cache.clear()

    def create_blank(self, width: float = 612.0, height: float = 792.0) -> None:
        """Create a new single-page blank PDF document (Letter size by default)."""
        self.close()
        doc = pymupdf.open()
        doc.new_page(width=width, height=height)
        self.doc = doc
        self._base_pdf_bytes = doc.tobytes()
        self.file_path = None
        self.doc_fonts = []
        self._runs_cache.clear()

    def close(self) -> None:
        """Close the active document and clear caches."""
        if self.doc is not None:
            try:
                self.doc.close()
            except Exception:
                pass
        self.doc = None
        self.file_path = None
        self.doc_fonts = []
        self._runs_cache.clear()
        self._base_pdf_bytes = None

    def invalidate_page_cache(self, page_index: Optional[int] = None) -> None:
        """Clear cached text runs for one page or all pages."""
        if page_index is None:
            self._runs_cache.clear()
        else:
            self._runs_cache.pop(page_index, None)

    def get_page_size(self, page_index: int) -> tuple[float, float]:
        """Return (width, height) in PDF points for the given page."""
        assert self.doc is not None
        rect = self.doc[page_index].rect
        return (float(rect.width), float(rect.height))

    def get_page_runs(self, page_index: int) -> list[TextRun]:
        """Extract and cache merged same-style editable TextRuns for a page."""
        if page_index in self._runs_cache:
            return self._runs_cache[page_index]
        assert self.doc is not None
        page = self.doc[page_index]
        raw = page.get_text("rawdict", flags=pymupdf.TEXTFLAGS_DICT | pymupdf.TEXT_PRESERVE_WHITESPACE)

        runs: list[TextRun] = []
        run_counter = 0
        block_counter = 0

        # Collect line y-origins along with paragraph block IDs (splitting on large gaps/columns)
        line_entries: list[tuple[float, dict, str]] = []
        for block in raw.get("blocks", []):
            if block.get("type", 0) != 0:
                continue
            cur_block_id = f"p{page_index}_b{block_counter}"
            block_counter += 1
            prev_y: Optional[float] = None
            prev_sz = 12.0
            for line in block.get("lines", []):
                spans = line.get("spans", [])
                if not spans:
                    continue
                cur_y = float(spans[0]["origin"][1])
                cur_sz = float(spans[0].get("size", 12.0))
                if prev_y is not None:
                    dy = cur_y - prev_y
                    gap_limit = max(prev_sz, cur_sz) * 1.95
                    if dy > gap_limit or dy < -max(prev_sz, cur_sz) * 0.5:
                        cur_block_id = f"p{page_index}_b{block_counter}"
                        block_counter += 1
                line_entries.append((cur_y, line, cur_block_id))
                prev_y = cur_y
                prev_sz = cur_sz

        for line_idx, (_, line, line_block_id) in enumerate(line_entries):
            direction = tuple(float(v) for v in line.get("dir", (1.0, 0.0)))
            spans = line.get("spans", [])
            if not spans:
                continue

            # Estimate line height from next line in the same paragraph if close
            est_line_height = 0.0
            if line_idx + 1 < len(line_entries) and line_entries[line_idx + 1][2] == line_block_id:
                dy = line_entries[line_idx + 1][0] - line_entries[line_idx][0]
                first_sz = float(spans[0].get("size", 12.0))
                if first_sz * 0.8 <= dy <= first_sz * 2.2:
                    est_line_height = dy

            # Merge consecutive spans on this line that share identical style & small gap
            merged_groups: list[list[dict]] = []
            for sp in spans:
                chars = sp.get("chars", [])
                raw_txt = "".join(c.get("c", "") for c in chars)
                if not raw_txt or not raw_txt.strip():
                    # Keep pure-space span if it sits inside a group; skip standalone whitespace
                    if merged_groups:
                        prev_sp = merged_groups[-1][-1]
                        if _same_style_span(prev_sp, sp):
                            merged_groups[-1].append(sp)
                    continue
                if not merged_groups:
                    merged_groups.append([sp])
                    continue
                prev_sp = merged_groups[-1][-1]
                gap = float(sp["bbox"][0]) - float(prev_sp["bbox"][2])
                sz = float(sp.get("size", 12.0))
                same_baseline = abs(float(sp["origin"][1]) - float(prev_sp["origin"][1])) <= 1.2
                if _same_style_span(prev_sp, sp) and same_baseline and -sz * 0.45 <= gap <= sz * 0.9:
                    merged_groups[-1].append(sp)
                else:
                    merged_groups.append([sp])

            for group in merged_groups:
                text_parts: list[str] = []
                char_bboxes: list[tuple[float, float, float, float]] = []
                for idx_sp, sp in enumerate(group):
                    if idx_sp > 0:
                        prev_sp = group[idx_sp - 1]
                        gap = float(sp["bbox"][0]) - float(prev_sp["bbox"][2])
                        sz = float(sp.get("size", 12.0))
                        prev_txt = text_parts[-1] if text_parts else ""
                        cur_chars = "".join(c.get("c", "") for c in sp.get("chars", []))
                        if (
                            gap > sz * 0.22
                            and prev_txt
                            and not prev_txt.endswith((" ", "\xa0"))
                            and cur_chars
                            and not cur_chars.startswith((" ", "\xa0"))
                        ):
                            text_parts.append(" ")
                    for ch in sp.get("chars", []):
                        c_str = _normalize_extracted_text(ch.get("c", ""))
                        text_parts.append(c_str)
                        if c_str and not c_str.isspace() and "bbox" in ch:
                            cb = tuple(float(v) for v in ch["bbox"])
                            char_bboxes.append(cb)  # type: ignore[arg-type]

                full_text = "".join(text_parts).strip()
                if not full_text:
                    continue

                if char_bboxes:
                    bx0 = min(b[0] for b in char_bboxes)
                    by0 = min(b[1] for b in char_bboxes)
                    bx1 = max(b[2] for b in char_bboxes)
                    by1 = max(b[3] for b in char_bboxes)
                else:
                    bx0 = min(float(s["bbox"][0]) for s in group)
                    by0 = min(float(s["bbox"][1]) for s in group)
                    bx1 = max(float(s["bbox"][2]) for s in group)
                    by1 = max(float(s["bbox"][3]) for s in group)

                first = group[0]
                sz = float(first.get("size", 12.0))
                run_id = f"p{page_index}_r{run_counter}"
                run_counter += 1
                runs.append(
                    TextRun(
                        run_id=run_id,
                        page_index=page_index,
                        original_text=full_text,
                        bbox=(bx0, by0, bx1, by1),
                        redact_bbox=(bx0, by0, bx1, by1),
                        origin=(float(first["origin"][0]), float(first["origin"][1])),
                        font_name=str(first.get("font", "Helvetica")),
                        font_size=sz,
                        color_rgb=_int_color_to_rgb(int(first.get("color", 0))),
                        flags=int(first.get("flags", 0)),
                        direction=(direction[0], direction[1]),
                        ascender=float(first.get("ascender", 0.8)),
                        descender=float(first.get("descender", -0.2)),
                        line_height=est_line_height if est_line_height > 0 else sz * 1.22,
                        block_id=line_block_id,
                        char_bboxes=char_bboxes,
                    )
                )

        _clamp_redact_bboxes(runs)
        self._runs_cache[page_index] = runs
        return runs

    def resolve_font_for_run(
        self,
        run: TextRun,
        text: Optional[str] = None,
        is_bold: Optional[bool] = None,
        is_italic: Optional[bool] = None,
        family_override: Optional[str] = None,
        custom_font_path: Optional[str] = None,
    ) -> ResolvedFont:
        """Resolve the exact PDF/system font for a TextRun."""
        return self.font_resolver.resolve(
            pdf_font_name=run.font_name,
            text=text if text is not None else run.original_text,
            flags=run.flags,
            is_bold=is_bold,
            is_italic=is_italic,
            family_override=family_override,
            custom_font_path=custom_font_path,
        )

    def resolve_font_for_edit(
        self,
        edit: TextEdit,
        family_override: Optional[str] = None,
    ) -> ResolvedFont:
        """Resolve the font for a TextEdit (existing modified run or new text box)."""
        flags = 0
        if edit.is_italic:
            flags |= 1 << 1
        if edit.is_serif:
            flags |= 1 << 2
        if edit.is_mono:
            flags |= 1 << 3
        if edit.is_bold:
            flags |= 1 << 4
        return self.font_resolver.resolve(
            pdf_font_name=edit.font_name,
            text=edit.new_text,
            flags=flags,
            is_bold=edit.is_bold,
            is_italic=edit.is_italic,
            family_override=family_override,
            custom_font_path=edit.custom_font_path,
        )

    def render_page_rgb(
        self,
        page_index: int,
        scale: float = 1.5,
        redact_bboxes: Optional[list[tuple[float, float, float, float]]] = None,
    ) -> tuple[bytes, int, int, int]:
        """Render a page to raw RGB bytes, cleanly stripping any currently-edited original text."""
        assert self.doc is not None
        mat = pymupdf.Matrix(scale, scale)
        if redact_bboxes:
            tmp = pymupdf.open()
            tmp.insert_pdf(self.doc, from_page=page_index, to_page=page_index)
            tpage = tmp[0]
            for rb in redact_bboxes:
                tpage.add_redact_annot(pymupdf.Rect(rb), fill=None)
            tpage.apply_redactions(
                images=pymupdf.PDF_REDACT_IMAGE_NONE,
                graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                text=pymupdf.PDF_REDACT_TEXT_REMOVE,
            )
            pix = tpage.get_pixmap(matrix=mat, alpha=False)
            data = bytes(pix.samples)
            w, h, stride = pix.width, pix.height, pix.stride
            tmp.close()
            return data, w, h, stride

        pix = self.doc[page_index].get_pixmap(matrix=mat, alpha=False)
        return bytes(pix.samples), pix.width, pix.height, pix.stride

    def detect_primary_style(self) -> Optional[DetectedPdfStyle]:
        """Auto-detect the dominant font, size, and color used in the open PDF."""
        if self.doc is None or len(self.doc) == 0:
            return None

        weights: dict[tuple[str, float, tuple[int, int, int], int], int] = {}
        line_heights: dict[tuple[str, float, tuple[int, int, int], int], float] = {}
        scan_pages = min(len(self.doc), 8)
        for pidx in range(scan_pages):
            for run in self.get_page_runs(pidx):
                sz_rounded = round(run.font_size * 2.0) / 2.0
                key = (run.font_name, sz_rounded, run.color_rgb, run.flags)
                weights[key] = weights.get(key, 0) + max(1, len(run.original_text.strip()))
                line_heights.setdefault(key, run.line_height or run.font_size * 1.22)

        if not weights:
            return None

        best_key = max(weights, key=lambda k: weights[k])
        fname, fsize, color_rgb, flags = best_key
        resolved = self.font_resolver.resolve(fname, text="Sample", flags=flags)
        return DetectedPdfStyle(
            font_name=fname,
            font_size=fsize,
            color_rgb=color_rgb,
            flags=flags,
            line_height=line_heights[best_key],
            resolved=resolved,
        )

    def detect_style_at_point(
        self, page_index: int, x: float, y: float, max_distance: float = 96.0
    ) -> Optional[DetectedPdfStyle]:
        """Auto-detect the font of the nearest text run on the page, or document primary style."""
        if self.doc is None or not (0 <= page_index < len(self.doc)):
            return self.detect_primary_style()

        best_run: Optional[TextRun] = None
        best_dist = float("inf")
        for run in self.get_page_runs(page_index):
            x0, y0, x1, y1 = run.bbox
            dx = max(0.0, x0 - x, x - x1)
            dy = max(0.0, y0 - y, y - y1)
            dist = math.hypot(dx, dy)
            if dist < best_dist:
                best_dist = dist
                best_run = run

        if best_run is not None and best_dist <= max_distance:
            resolved = self.resolve_font_for_run(best_run)
            return DetectedPdfStyle(
                font_name=best_run.font_name,
                font_size=best_run.font_size,
                color_rgb=best_run.color_rgb,
                flags=best_run.flags,
                line_height=best_run.line_height or best_run.font_size * 1.22,
                resolved=resolved,
            )
        return self.detect_primary_style()

    def render_page_with_edits_rgb(
        self,
        page_index: int,
        edits: list[TextEdit],
        scale: float = 2.0,
        clip_rect: Optional[tuple[float, float, float, float]] = None,
    ) -> tuple[bytes, int, int, int]:
        """Render a single-page live PyMuPDF output preview with edits applied."""
        assert self.doc is not None
        tmp = pymupdf.open()
        tmp.insert_pdf(self.doc, from_page=page_index, to_page=page_index)
        tpage = tmp[0]

        page_edits = [ed for ed in edits if ed.page_index == page_index and ed.is_modified]
        self._apply_edits_to_page(tpage, page_edits, self.font_resolver)

        mat = pymupdf.Matrix(scale, scale)
        clip = pymupdf.Rect(clip_rect) if clip_rect is not None else None
        pix = tpage.get_pixmap(matrix=mat, clip=clip, alpha=False)
        data = bytes(pix.samples)
        w, h, stride = pix.width, pix.height, pix.stride
        tmp.close()
        return data, w, h, stride

    def _apply_edits_to_page(
        self,
        page: pymupdf.Page,
        page_edits: list[TextEdit],
        resolver: FontResolver,
    ) -> None:
        """Redact modified runs and draw replacement/new text onto a single PyMuPDF page."""
        has_redactions = False
        for ed in page_edits:
            if not ed.is_new and ed.redact_bbox is not None:
                page.add_redact_annot(pymupdf.Rect(ed.redact_bbox), fill=None)
                has_redactions = True

        if has_redactions:
            page.apply_redactions(
                images=pymupdf.PDF_REDACT_IMAGE_NONE,
                graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                text=pymupdf.PDF_REDACT_TEXT_REMOVE,
            )

        registered_fonts: dict[str, str] = {}
        for ed in page_edits:
            if ed.deleted or not ed.new_text:
                continue

            flags = 0
            if ed.is_italic:
                flags |= 1 << 1
            if ed.is_serif:
                flags |= 1 << 2
            if ed.is_mono:
                flags |= 1 << 3
            if ed.is_bold:
                flags |= 1 << 4

            resolved = resolver.resolve(
                pdf_font_name=ed.font_name,
                text=ed.new_text,
                flags=flags,
                is_bold=ed.is_bold,
                is_italic=ed.is_italic,
                custom_font_path=ed.custom_font_path,
            )

            font_key = self._ensure_page_font(
                page, resolved, registered_fonts, len(registered_fonts)
            )
            color_f = tuple(c / 255.0 for c in ed.color_rgb)
            line_h = ed.line_height if ed.line_height > 0 else ed.font_size * 1.22
            dx, dy = ed.direction
            angle_deg = math.degrees(math.atan2(-dy, dx))
            rot_int = int(round(angle_deg)) % 360
            is_cardinal = abs(angle_deg - round(angle_deg / 90.0) * 90.0) < 0.5
            rotate_arg = rot_int if is_cardinal else 0

            adv_x, adv_y = -dy * line_h, dx * line_h
            ox, oy = ed.origin
            for line_i, line_str in enumerate(ed.new_text.split("\n")):
                if not line_str:
                    continue
                pt = pymupdf.Point(ox + line_i * adv_x, oy + line_i * adv_y)
                morph_arg = None
                if not is_cardinal:
                    rad = math.radians(angle_deg)
                    c, s = math.cos(rad), math.sin(rad)
                    morph_arg = (pt, pymupdf.Matrix(c, -s, s, c, 0, 0))
                page.insert_text(
                    pt,
                    line_str,
                    fontname=font_key,
                    fontsize=ed.font_size,
                    color=color_f,
                    rotate=rotate_arg,
                    morph=morph_arg,
                )

    def render_thumbnail_rgb(
        self, page_index: int, target_width: int = 136
    ) -> tuple[bytes, int, int, int]:
        """Render a crisp page thumbnail scaled to target_width pixels."""
        assert self.doc is not None
        page = self.doc[page_index]
        scale = max(0.1, target_width / max(1.0, page.rect.width))
        pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
        return bytes(pix.samples), pix.width, pix.height, pix.stride

    def build_saved_bytes(self, edits: list[TextEdit]) -> bytes:
        """Apply all modified/new/deleted TextEdits onto a clean PDF copy and return PDF bytes."""
        assert self.doc is not None
        out_doc = pymupdf.open(stream=self.doc.tobytes(), filetype="pdf")
        out_resolver = FontResolver(self.system_index)
        out_resolver.index_document(out_doc)

        edits_by_page: dict[int, list[TextEdit]] = {}
        for ed in edits:
            if ed.is_modified:
                edits_by_page.setdefault(ed.page_index, []).append(ed)

        for page_idx, page_edits in edits_by_page.items():
            if not (0 <= page_idx < len(out_doc)):
                continue
            self._apply_edits_to_page(out_doc[page_idx], page_edits, out_resolver)

        result = out_doc.tobytes(garbage=3, deflate=True)
        out_doc.close()
        return result

    def _ensure_page_font(
        self,
        page: pymupdf.Page,
        resolved: ResolvedFont,
        cache: dict[str, str],
        counter: int,
    ) -> str:
        if resolved.font_buffer:
            digest = hashlib.sha256(resolved.font_buffer).hexdigest()
            if digest in cache:
                return cache[digest]
            key = f"FED{len(cache)}"
            page.insert_font(fontname=key, fontbuffer=resolved.font_buffer)
            cache[digest] = key
            return key
        if resolved.font_path and os.path.isfile(resolved.font_path):
            if resolved.font_path in cache:
                return cache[resolved.font_path]
            key = f"FED{len(cache)}"
            page.insert_font(fontname=key, fontfile=resolved.font_path)
            cache[resolved.font_path] = key
            return key
        # Ultimate fallback to PDF Base-14 font
        base_key = "helv"
        if resolved.is_mono:
            base_key = "cour"
        elif resolved.is_serif:
            base_key = "tiro"
        return base_key

    def save_to_path(self, path: str, edits: list[TextEdit]) -> None:
        """Apply pending edits, write to disk safely, and reload the saved document."""
        pdf_bytes = self.build_saved_bytes(edits)
        target = os.path.abspath(path)
        tmp_path = target + ".tmp_save"
        with open(tmp_path, "wb") as fh:
            fh.write(pdf_bytes)
        os.replace(tmp_path, target)

        self.close()
        self.doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        self._base_pdf_bytes = pdf_bytes
        self.file_path = target
        self.doc_fonts = self.font_resolver.index_document(self.doc)
        self._runs_cache.clear()

    # --- Page operations ---

    def rotate_page(self, page_index: int, delta_degrees: int) -> None:
        assert self.doc is not None
        page = self.doc[page_index]
        page.set_rotation((page.rotation + delta_degrees) % 360)
        self.invalidate_page_cache(page_index)

    def insert_blank_page(self, index: int) -> int:
        assert self.doc is not None
        ref = self.doc[min(index, len(self.doc) - 1)].rect if len(self.doc) else pymupdf.Rect(0, 0, 612, 792)
        self.doc.new_page(pno=index, width=ref.width, height=ref.height)
        self.invalidate_page_cache()
        return index

    def duplicate_page(self, page_index: int) -> int:
        assert self.doc is not None
        self.doc.fullcopy_page(page_index, to=page_index + 1)
        self.invalidate_page_cache()
        return page_index + 1

    def delete_page(self, page_index: int) -> None:
        assert self.doc is not None
        if len(self.doc) <= 1:
            raise ValueError("Cannot delete the only remaining page.")
        self.doc.delete_page(page_index)
        self.invalidate_page_cache()

    def move_page(self, from_index: int, to_index: int) -> None:
        assert self.doc is not None
        if from_index == to_index:
            return
        self.doc.move_page(from_index, to_index)
        self.invalidate_page_cache()


def _same_style_span(a: dict, b: dict) -> bool:
    return (
        a.get("font") == b.get("font")
        and abs(float(a.get("size", 0)) - float(b.get("size", 0))) < 0.25
        and int(a.get("color", 0)) == int(b.get("color", 0))
        and int(a.get("flags", 0)) == int(b.get("flags", 0))
    )
