"""Unit tests for font indexing, embedded font extraction, and exact font matching."""

from __future__ import annotations

import os
import pymupdf

from app.font_engine import (
    FontResolver,
    SystemFontIndex,
    parse_font_style_from_name,
    strip_subset_prefix,
)


def test_strip_subset_and_parse_style() -> None:
    assert strip_subset_prefix("ABCDEF+Calibri-Bold") == "Calibri-Bold"
    assert strip_subset_prefix("Georgia") == "Georgia"

    fam, bold, italic = parse_font_style_from_name("XYZABC+TimesNewRomanPS-BoldItalicMT")
    assert fam == "Times New Roman"
    assert bold is True
    assert italic is True

    fam2, bold2, italic2 = parse_font_style_from_name("Helvetica-Oblique")
    assert fam2 == "Arial"
    assert bold2 is False
    assert italic2 is True


def test_system_font_index_matches_windows_fonts() -> None:
    idx = SystemFontIndex(use_cache=False)
    idx.ensure_loaded()
    assert len(idx.entries) > 20

    georgia_bold = idx.find_match("Georgia", is_bold=True, is_italic=False)
    assert georgia_bold is not None
    assert "georgia" in georgia_bold.family.lower()
    assert georgia_bold.is_bold is True


def test_font_resolver_uses_embedded_exact_when_full() -> None:
    georgia_path = r"C:\Windows\Fonts\georgia.ttf"
    assert os.path.isfile(georgia_path)

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_font(fontname="F0", fontfile=georgia_path)
    page.insert_text((50, 50), "Hello World", fontname="F0", fontsize=14)
    pdf_bytes = doc.tobytes()
    doc.close()

    doc2 = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    resolver = FontResolver(SystemFontIndex(use_cache=False))
    fonts = resolver.index_document(doc2)
    assert len(fonts) == 1
    assert fonts[0].has_usable_cmap is True

    resolved = resolver.resolve("Georgia", text="New Text 123")
    assert resolved.source == "embedded_exact"
    assert resolved.font_buffer is not None
    doc2.close()


def test_font_resolver_handles_subsetted_pdf_via_exact_system_match() -> None:
    calibri_path = r"C:\Windows\Fonts\calibri.ttf"
    assert os.path.isfile(calibri_path)

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_font(fontname="F0", fontfile=calibri_path)
    page.insert_text((50, 50), "Hello", fontname="F0", fontsize=14)
    doc.subset_fonts()
    pdf_bytes = doc.tobytes()
    doc.close()

    doc2 = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    resolver = FontResolver(SystemFontIndex(use_cache=False))
    fonts = resolver.index_document(doc2)
    assert len(fonts) == 1
    assert fonts[0].is_subset is True

    # User types characters ('Q', 'Z', 'x') not present in original "Hello"
    resolved = resolver.resolve(fonts[0].basefont, text="Quick Zebra")
    assert resolved.source == "system_exact"
    assert "calibri" in resolved.display_family.lower()
    assert resolved.font_buffer is not None
    doc2.close()


def test_cross_platform_font_dirs_and_nested_scan(monkeypatch, tmp_path) -> None:
    import sys

    monkeypatch.setattr(sys, "platform", "darwin")
    mac_dirs = SystemFontIndex._default_font_dirs()
    assert "/System/Library/Fonts" in mac_dirs
    assert "/System/Library/Fonts/Supplemental" in mac_dirs
    assert "/Library/Fonts" in mac_dirs

    monkeypatch.setattr(sys, "platform", "linux")
    linux_dirs = SystemFontIndex._default_font_dirs()
    assert "/usr/share/fonts" in linux_dirs

    # Verify nested subdirectory font scanning (used on macOS Supplemental & Linux)
    import shutil

    nested = tmp_path / "Supplemental"
    nested.mkdir()
    shutil.copy(r"C:\Windows\Fonts\georgia.ttf", nested / "georgia.ttf")
    idx = SystemFontIndex(font_dirs=[str(tmp_path)], use_cache=False)
    idx.ensure_loaded()
    match = idx.find_match("Georgia")
    assert match is not None
    assert "georgia" in match.family.lower()
