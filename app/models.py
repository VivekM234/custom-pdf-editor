"""Data models for PDF text runs, edits, and font resolution."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class ResolvedFont:
    """Represents a font resolved for both PDF writing and Qt live rendering."""

    pdf_font_name: str
    clean_name: str
    display_family: str
    qt_family: str
    is_bold: bool = False
    is_italic: bool = False
    is_serif: bool = False
    is_mono: bool = False
    source: str = "system_exact"  # embedded_exact | system_exact | custom_file | style_fallback
    font_buffer: Optional[bytes] = None
    font_path: Optional[str] = None
    missing_chars: list[str] = field(default_factory=list)
    note: str = ""

    @property
    def source_badge(self) -> str:
        """Short user-facing label describing how this font was matched."""
        labels = {
            "embedded_exact": "Embedded PDF Font (Exact)",
            "system_exact": "Exact System Font Match",
            "custom_file": "Custom Font File",
            "style_fallback": "Style-Matched Fallback",
        }
        return labels.get(self.source, self.source)


@dataclass
class DocumentFontInfo:
    """Summary of a font embedded or referenced in a PDF document."""

    xref: int
    basefont: str
    clean_name: str
    ext: str
    font_type: str
    is_subset: bool
    has_usable_cmap: bool
    resolved_label: str = ""
    resolved_source: str = ""
    buffer: Optional[bytes] = None


@dataclass
class TextRun:
    """An editable contiguous text run on a single baseline inside a PDF page."""

    run_id: str
    page_index: int
    original_text: str
    bbox: tuple[float, float, float, float]
    redact_bbox: tuple[float, float, float, float]
    origin: tuple[float, float]
    font_name: str
    font_size: float
    color_rgb: tuple[int, int, int]
    flags: int
    direction: tuple[float, float] = (1.0, 0.0)
    ascender: float = 0.8
    descender: float = -0.2
    line_height: float = 0.0
    block_id: str = ""
    char_bboxes: list[tuple[float, float, float, float]] = field(default_factory=list)

    @property
    def is_italic(self) -> bool:
        return bool(self.flags & (1 << 1))

    @property
    def is_serif(self) -> bool:
        return bool(self.flags & (1 << 2))

    @property
    def is_mono(self) -> bool:
        return bool(self.flags & (1 << 3))

    @property
    def is_bold(self) -> bool:
        return bool(self.flags & (1 << 4)) or _name_implies_bold(self.font_name)


@dataclass
class TextEdit:
    """Represents a pending edit to an existing TextRun or a newly inserted text box."""

    edit_id: str
    page_index: int
    is_new: bool
    original_text: str
    new_text: str
    origin: tuple[float, float]
    bbox: tuple[float, float, float, float]
    font_name: str
    font_size: float
    color_rgb: tuple[int, int, int]
    is_bold: bool = False
    is_italic: bool = False
    is_serif: bool = False
    is_mono: bool = False
    deleted: bool = False
    run_id: Optional[str] = None
    redact_bbox: Optional[tuple[float, float, float, float]] = None
    custom_font_path: Optional[str] = None
    line_height: float = 0.0
    direction: tuple[float, float] = (1.0, 0.0)
    block_id: str = ""
    style_modified: bool = False
    resolved_font: Optional[ResolvedFont] = None

    @property
    def is_modified(self) -> bool:
        """Whether this edit actually changes the page compared to original."""
        if self.is_new:
            return bool(self.new_text.strip()) and not self.deleted
        if self.deleted:
            return True
        return (
            self.new_text != self.original_text
            or self.custom_font_path is not None
            or self.style_modified
        )


def _name_implies_bold(name: str) -> bool:
    low = name.lower()
    return any(tok in low for tok in ("bold", "heavy", "black", "demi", "semibold", "medi", "-bd"))
