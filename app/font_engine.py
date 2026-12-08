"""Font indexing, PDF embedded font extraction, and exact font matching."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import pymupdf
from fontTools.ttLib import TTCollection, TTFont

from app.models import DocumentFontInfo, ResolvedFont

_SUBSET_PREFIX_RE = re.compile(r"^[A-Z]{6}\+")

# Common PDF Standard-14 and postscript aliases mapped to (family, bold, italic).
_PDF_FONT_ALIASES: dict[str, tuple[str, bool, bool]] = {
    "helvetica": ("Arial", False, False),
    "helvetica-bold": ("Arial", True, False),
    "helvetica-oblique": ("Arial", False, True),
    "helvetica-italic": ("Arial", False, True),
    "helvetica-boldoblique": ("Arial", True, True),
    "helvetica-bolditalic": ("Arial", True, True),
    "helveticaneue": ("Arial", False, False),
    "times-roman": ("Times New Roman", False, False),
    "times": ("Times New Roman", False, False),
    "timesroman": ("Times New Roman", False, False),
    "times-bold": ("Times New Roman", True, False),
    "times-italic": ("Times New Roman", False, True),
    "times-bolditalic": ("Times New Roman", True, True),
    "timesnewromanpsmt": ("Times New Roman", False, False),
    "timesnewromanps-boldmt": ("Times New Roman", True, False),
    "timesnewromanps-italicmt": ("Times New Roman", False, True),
    "timesnewromanps-bolditalicmt": ("Times New Roman", True, True),
    "courier": ("Courier New", False, False),
    "courier-bold": ("Courier New", True, False),
    "courier-oblique": ("Courier New", False, True),
    "courier-italic": ("Courier New", False, True),
    "courier-boldoblique": ("Courier New", True, True),
    "courier-bolditalic": ("Courier New", True, True),
    "couriernewpsmt": ("Courier New", False, False),
    "arialmt": ("Arial", False, False),
    "arial-boldmt": ("Arial", True, False),
    "arial-italicmt": ("Arial", False, True),
    "arial-bolditalicmt": ("Arial", True, True),
    "symbol": ("Segoe UI Symbol", False, False),
    "zapfdingbats": ("Segoe UI Symbol", False, False),
}


def strip_subset_prefix(font_name: str) -> str:
    """Remove the 6-letter PDF subset tag (e.g., 'ABCDEF+Calibri' -> 'Calibri')."""
    return _SUBSET_PREFIX_RE.sub("", font_name or "").strip()


def _normalize_token(text: str) -> str:
    """Lowercase alphanumeric normalization for fuzzy font name lookups."""
    return re.sub(r"[^a-z0-9]", "", text.lower())


def parse_font_style_from_name(name: str, use_aliases: bool = True) -> tuple[str, bool, bool]:
    """Infer base family name, bold, and italic flags from a PDF font name."""
    clean = strip_subset_prefix(name)
    low = clean.lower().replace(" ", "")
    if use_aliases and low in _PDF_FONT_ALIASES:
        return _PDF_FONT_ALIASES[low]

    is_bold = any(
        tok in low
        for tok in ("-bold", ",bold", "boldmt", "semibold", "demibold", "heavy", "black", "bold")
    )
    is_italic = any(
        tok in low for tok in ("italic", "oblique", "slant", "-it", "boldit", "italicmt")
    )

    # Strip common PS/style suffixes to get the clean family name.
    family = clean.split(",")[0]
    family = re.sub(
        r"[-_]?(BoldItalic|BoldOblique|BoldMT|ItalicMT|Bold|Italic|Oblique|Regular|Medium|SemiBold|Semibold|Light|Black|Heavy|PSMT|PS|MT)+$",
        "",
        family,
        flags=re.IGNORECASE,
    ).strip(" -_")
    # Split CamelCase like TimesNewRoman -> Times New Roman when appropriate
    if family and " " not in family and not family.isupper():
        spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", family)
        family = spaced
    return family or clean or "Arial", is_bold, is_italic


@dataclass
class SystemFontEntry:
    """Metadata for a single font face installed on the operating system."""

    family: str
    subfamily: str
    full_name: str
    postscript_name: str
    path: str
    face_index: int
    is_bold: bool
    is_italic: bool
    weight: int


class SystemFontIndex:
    """Indexes installed TrueType and OpenType fonts across Windows, macOS, and Linux."""

    def __init__(self, font_dirs: Optional[list[str]] = None, use_cache: bool = True) -> None:
        if font_dirs is None:
            font_dirs = self._default_font_dirs()
        self.font_dirs = [d for d in font_dirs if os.path.isdir(d)]
        self.use_cache = use_cache
        self.entries: list[SystemFontEntry] = []
        self._by_ps: dict[str, SystemFontEntry] = {}
        self._by_full: dict[str, SystemFontEntry] = {}
        self._by_family: dict[str, list[SystemFontEntry]] = {}
        self._face_bytes_cache: dict[tuple[str, int], bytes] = {}
        self._loaded = False

    @staticmethod
    def _default_font_dirs() -> list[str]:
        home = Path.home()
        if sys.platform == "win32":
            dirs = [r"C:\Windows\Fonts"]
            local_fonts = os.path.join(
                os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Windows", "Fonts"
            )
            if local_fonts:
                dirs.append(local_fonts)
            return dirs
        if sys.platform == "darwin":
            return [
                "/System/Library/Fonts",
                "/System/Library/Fonts/Supplemental",
                "/Library/Fonts",
                str(home / "Library" / "Fonts"),
            ]
        # Linux / BSD
        return [
            "/usr/share/fonts",
            "/usr/local/share/fonts",
            str(home / ".local" / "share" / "fonts"),
            str(home / ".fonts"),
        ]

    def ensure_loaded(self) -> None:
        """Load the font index from cache or scan font directories once."""
        if self._loaded:
            return
        cache_path = self._get_cache_path()
        signature = self._compute_dir_signature()
        if self.use_cache and cache_path.exists():
            try:
                payload = json.loads(cache_path.read_text(encoding="utf-8"))
                if payload.get("signature") == signature:
                    self.entries = [SystemFontEntry(**row) for row in payload["entries"]]
                    self._build_lookup_maps()
                    self._loaded = True
                    return
            except Exception:
                pass

        self._scan_directories()
        self._build_lookup_maps()
        self._loaded = True
        if self.use_cache:
            try:
                cache_path.parent.mkdir(parents=True, exist_ok=True)
                payload = {
                    "signature": signature,
                    "entries": [e.__dict__ for e in self.entries],
                }
                cache_path.write_text(json.dumps(payload), encoding="utf-8")
            except Exception:
                pass

    def _get_cache_path(self) -> Path:
        if sys.platform == "win32":
            base = Path(os.environ.get("LOCALAPPDATA") or Path.home())
        elif sys.platform == "darwin":
            base = Path.home() / "Library" / "Caches"
        else:
            base = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache"))
        return base / "CustomPdfEditor" / "font_index_v2.json"

    def _compute_dir_signature(self) -> str:
        parts = []
        for d in sorted(self.font_dirs):
            try:
                count = 0
                latest_mtime = os.path.getmtime(d)
                for root, _, files in os.walk(d):
                    for f in files:
                        if f.lower().endswith((".ttf", ".otf", ".ttc")):
                            count += 1
                    try:
                        latest_mtime = max(latest_mtime, os.path.getmtime(root))
                    except OSError:
                        pass
                parts.append(f"{d}:{count}:{latest_mtime:.0f}")
            except OSError:
                parts.append(d)
        return "|".join(parts)

    def _scan_directories(self) -> None:
        self.entries.clear()
        seen_paths: set[str] = set()
        for folder in self.font_dirs:
            for root, _, filenames in os.walk(folder):
                for fn in sorted(filenames):
                    ext = os.path.splitext(fn)[1].lower()
                    if ext not in (".ttf", ".otf", ".ttc"):
                        continue
                    path = os.path.abspath(os.path.join(root, fn))
                    if path in seen_paths:
                        continue
                    seen_paths.add(path)
                    try:
                        if ext == ".ttc":
                            col = TTCollection(path, lazy=True)
                            for idx, tt in enumerate(col.fonts):
                                entry = self._entry_from_ttfont(tt, path, idx)
                                if entry:
                                    self.entries.append(entry)
                        else:
                            tt = TTFont(path, lazy=True)
                            entry = self._entry_from_ttfont(tt, path, 0)
                            tt.close()
                            if entry:
                                self.entries.append(entry)
                    except Exception:
                        continue

    def _entry_from_ttfont(
        self, tt: TTFont, path: str, face_index: int
    ) -> Optional[SystemFontEntry]:
        if "name" not in tt:
            return None
        name_tbl = tt["name"]
        family = (
            name_tbl.getDebugName(16) or name_tbl.getDebugName(1) or ""
        ).strip()
        subfamily = (
            name_tbl.getDebugName(17) or name_tbl.getDebugName(2) or "Regular"
        ).strip()
        full_name = (name_tbl.getDebugName(4) or f"{family} {subfamily}").strip()
        ps_name = (name_tbl.getDebugName(6) or "").strip()
        if not family:
            return None

        weight = 400
        fs_sel = 0
        if "OS/2" in tt:
            try:
                weight = int(tt["OS/2"].usWeightClass)
                fs_sel = int(tt["OS/2"].fsSelection)
            except Exception:
                pass

        sub_low = subfamily.lower()
        is_bold = weight >= 600 or "bold" in sub_low or "black" in sub_low or "heavy" in sub_low
        is_italic = bool(fs_sel & 1) or "italic" in sub_low or "oblique" in sub_low
        return SystemFontEntry(
            family=family,
            subfamily=subfamily,
            full_name=full_name,
            postscript_name=ps_name,
            path=path,
            face_index=face_index,
            is_bold=is_bold,
            is_italic=is_italic,
            weight=weight,
        )

    def _build_lookup_maps(self) -> None:
        self._by_ps.clear()
        self._by_full.clear()
        self._by_family.clear()
        for entry in self.entries:
            if entry.postscript_name:
                self._by_ps.setdefault(_normalize_token(entry.postscript_name), entry)
            if entry.full_name:
                self._by_full.setdefault(_normalize_token(entry.full_name), entry)
            fam_key = _normalize_token(entry.family)
            self._by_family.setdefault(fam_key, []).append(entry)

    def list_families(self) -> list[str]:
        """Return sorted unique display family names available on the system."""
        self.ensure_loaded()
        seen = {}
        for entry in self.entries:
            seen.setdefault(entry.family.lower(), entry.family)
        return sorted(seen.values(), key=str.lower)

    def find_match(
        self,
        font_name: str,
        is_bold: Optional[bool] = None,
        is_italic: Optional[bool] = None,
    ) -> Optional[SystemFontEntry]:
        """Find the closest matching system font entry for a PDF or display font name."""
        self.ensure_loaded()
        clean = strip_subset_prefix(font_name)
        raw_fam, raw_b, raw_i = parse_font_style_from_name(clean, use_aliases=False)
        alias_fam, alias_b, alias_i = parse_font_style_from_name(clean, use_aliases=True)
        want_bold = (raw_b or alias_b) if is_bold is None else is_bold
        want_italic = (raw_i or alias_i) if is_italic is None else is_italic

        # 1. Exact PostScript or Full Name match (only when style wasn't explicitly overridden)
        norm_clean = _normalize_token(clean)
        if is_bold is None and is_italic is None:
            if norm_clean in self._by_ps:
                return self._by_ps[norm_clean]
            if norm_clean in self._by_full:
                return self._by_full[norm_clean]

        # 2. Family + style match (prefer exact unaliased family like Helvetica on macOS before alias)
        for candidate_family in (clean, raw_fam, alias_fam):
            fam_key = _normalize_token(candidate_family)
            if fam_key in self._by_family:
                return self._pick_best_variant(self._by_family[fam_key], want_bold, want_italic)

        # 3. Prefix / substring family match (e.g. "Calibri Light" vs "Calibri")
        alias_key = _normalize_token(alias_fam)
        if alias_key:
            for fam_key, group in self._by_family.items():
                if fam_key == alias_key or (len(alias_key) >= 4 and alias_key in fam_key):
                    return self._pick_best_variant(group, want_bold, want_italic)

        return None

    def _pick_best_variant(
        self, variants: list[SystemFontEntry], want_bold: bool, want_italic: bool
    ) -> SystemFontEntry:
        def score(entry: SystemFontEntry) -> tuple[int, int, int]:
            style_mismatch = int(entry.is_bold != want_bold) * 2 + int(
                entry.is_italic != want_italic
            )
            weight_target = 700 if want_bold else 400
            weight_diff = abs(entry.weight - weight_target)
            sub_penalty = 0 if entry.subfamily.lower() in ("regular", "bold", "italic", "bold italic") else 1
            return (style_mismatch, weight_diff, sub_penalty)

        return min(variants, key=score)

    def get_face_bytes(self, entry: SystemFontEntry) -> bytes:
        """Return standalone TTF/OTF bytes for a SystemFontEntry (extracting from TTC if needed)."""
        key = (entry.path, entry.face_index)
        if key in self._face_bytes_cache:
            return self._face_bytes_cache[key]

        if entry.path.lower().endswith(".ttc"):
            col = TTCollection(entry.path)
            tt = col.fonts[entry.face_index]
            buf = io.BytesIO()
            tt.save(buf)
            data = buf.getvalue()
        else:
            with open(entry.path, "rb") as fh:
                data = fh.read()
        self._face_bytes_cache[key] = data
        return data


def _font_has_usable_cmap_and_glyphs(
    font_bytes: bytes, ext: str, text: str
) -> tuple[bool, list[str]]:
    """Verify an extracted embedded font has a real Unicode cmap and all required glyphs."""
    if not font_bytes or ext not in ("ttf", "otf", "cff"):
        return False, []

    if ext in ("ttf", "otf"):
        try:
            tt = TTFont(io.BytesIO(font_bytes), lazy=True)
            cmap = tt.getBestCmap()
            tt.close()
            if not cmap:
                return False, []
        except Exception:
            return False, []

    try:
        mupdf_font = pymupdf.Font(fontbuffer=font_bytes)
    except Exception:
        return False, []

    missing: list[str] = []
    for ch in text:
        if ch.isspace():
            continue
        if mupdf_font.has_glyph(ord(ch)) <= 0:
            if ch not in missing:
                missing.append(ch)
    return len(missing) == 0, missing


def _inspect_embedded_font_names(font_bytes: bytes, ext: str) -> tuple[str, str]:
    """Read (family, postscript_name) from embedded TTF/OTF bytes if available."""
    if ext not in ("ttf", "otf") or not font_bytes:
        return "", ""
    try:
        tt = TTFont(io.BytesIO(font_bytes), lazy=True)
        name_tbl = tt.get("name")
        if name_tbl is None:
            tt.close()
            return "", ""
        fam = (name_tbl.getDebugName(16) or name_tbl.getDebugName(1) or "").strip()
        ps = (name_tbl.getDebugName(6) or "").strip()
        tt.close()
        return fam, ps
    except Exception:
        return "", ""


class QtFontRegistry:
    """Registers raw font buffers with QFontDatabase once and returns Qt family names."""

    def __init__(self) -> None:
        self._cache: dict[str, str] = {}

    def register_bytes(self, font_bytes: bytes, fallback_family: str = "Arial") -> str:
        """Register font bytes in Qt if a QGuiApplication exists; return Qt family name."""
        if not font_bytes:
            return fallback_family
        digest = hashlib.sha256(font_bytes).hexdigest()
        if digest in self._cache:
            return self._cache[digest]

        try:
            from PySide6.QtGui import QFontDatabase, QGuiApplication

            if QGuiApplication.instance() is None:
                return fallback_family
            font_id = QFontDatabase.addApplicationFontFromData(font_bytes)
            if font_id >= 0:
                families = QFontDatabase.applicationFontFamilies(font_id)
                if families:
                    self._cache[digest] = families[0]
                    return families[0]
        except Exception:
            pass
        return fallback_family


class FontResolver:
    """Resolves any PDF font name into an exact embedded buffer or matched system font."""

    def __init__(self, system_index: Optional[SystemFontIndex] = None) -> None:
        self.system_index = system_index or SystemFontIndex()
        self.qt_registry = QtFontRegistry()
        self._doc_fonts_by_name: dict[str, DocumentFontInfo] = {}
        self._doc_fonts_by_style: dict[tuple[str, bool, bool], DocumentFontInfo] = {}
        self._doc_fonts_list: list[DocumentFontInfo] = []

    def index_document(self, doc: pymupdf.Document) -> list[DocumentFontInfo]:
        """Extract and inspect all fonts referenced across pages of a PDF document."""
        self._doc_fonts_by_name.clear()
        self._doc_fonts_by_style.clear()
        self._doc_fonts_list.clear()
        seen_xrefs: set[int] = set()

        for page in doc:
            for font_tuple in page.get_fonts(full=True):
                xref = font_tuple[0]
                basefont = font_tuple[3] or font_tuple[4] or f"Font_{xref}"
                alias_name = font_tuple[4] or basefont
                if xref in seen_xrefs and xref > 0:
                    existing = next(
                        (f for f in self._doc_fonts_list if f.xref == xref), None
                    )
                    if existing:
                        self._doc_fonts_by_name.setdefault(alias_name, existing)
                        self._doc_fonts_by_name.setdefault(basefont, existing)
                    continue
                if xref > 0:
                    seen_xrefs.add(xref)

                ext = ""
                font_type = font_tuple[2] or ""
                buf: Optional[bytes] = None
                if xref > 0:
                    try:
                        _, ext, _, raw = doc.extract_font(xref)
                        if raw:
                            buf = raw
                    except Exception:
                        buf = None

                clean_name = strip_subset_prefix(basefont)
                is_subset = bool(_SUBSET_PREFIX_RE.match(basefont))
                usable_cmap, _ = _font_has_usable_cmap_and_glyphs(buf or b"", ext, "A")
                info = DocumentFontInfo(
                    xref=xref,
                    basefont=basefont,
                    clean_name=clean_name,
                    ext=ext or "none",
                    font_type=font_type,
                    is_subset=is_subset,
                    has_usable_cmap=usable_cmap,
                    buffer=buf,
                )
                preview = self.resolve(basefont, text="Sample", flags=0)
                info.resolved_label = preview.display_family
                info.resolved_source = preview.source_badge
                self._doc_fonts_list.append(info)
                self._doc_fonts_by_name[basefont] = info
                self._doc_fonts_by_name[clean_name] = info
                self._doc_fonts_by_name[alias_name] = info
                fam_b_i = parse_font_style_from_name(clean_name)
                self._doc_fonts_by_style.setdefault(
                    (_normalize_token(fam_b_i[0]), fam_b_i[1], fam_b_i[2]), info
                )
                if buf:
                    emb_fam, emb_ps = _inspect_embedded_font_names(buf, ext)
                    if emb_ps:
                        self._doc_fonts_by_name.setdefault(emb_ps, info)
                    if emb_fam:
                        self._doc_fonts_by_style.setdefault(
                            (_normalize_token(emb_fam), fam_b_i[1], fam_b_i[2]), info
                        )

        return list(self._doc_fonts_list)

    def resolve(
        self,
        pdf_font_name: str,
        text: str = "",
        flags: int = 0,
        is_bold: Optional[bool] = None,
        is_italic: Optional[bool] = None,
        family_override: Optional[str] = None,
        custom_font_path: Optional[str] = None,
    ) -> ResolvedFont:
        """Resolve a font for both PyMuPDF insertion and Qt live rendering."""
        is_serif = bool(flags & (1 << 2))
        is_mono = bool(flags & (1 << 3))
        parsed_fam, parsed_b, parsed_i = parse_font_style_from_name(pdf_font_name)
        want_bold = (
            is_bold if is_bold is not None else (bool(flags & (1 << 4)) or parsed_b)
        )
        want_italic = (
            is_italic if is_italic is not None else (bool(flags & (1 << 1)) or parsed_i)
        )

        # 1. Explicit custom font file selected by user
        if custom_font_path and os.path.isfile(custom_font_path):
            try:
                with open(custom_font_path, "rb") as fh:
                    raw = fh.read()
                fam, _ = _inspect_embedded_font_names(raw, Path(custom_font_path).suffix.lstrip(".").lower())
                disp = fam or Path(custom_font_path).stem
                qt_fam = self.qt_registry.register_bytes(raw, disp)
                return ResolvedFont(
                    pdf_font_name=pdf_font_name,
                    clean_name=disp,
                    display_family=disp,
                    qt_family=qt_fam,
                    is_bold=want_bold,
                    is_italic=want_italic,
                    is_serif=is_serif,
                    is_mono=is_mono,
                    source="custom_file",
                    font_buffer=raw,
                    font_path=custom_font_path,
                    note=f"Using custom font file {os.path.basename(custom_font_path)}",
                )
            except OSError:
                pass

        # 2. Explicit family override (user changed font in toolbar)
        if family_override:
            entry = self.system_index.find_match(
                family_override, is_bold=want_bold, is_italic=want_italic
            )
            if entry:
                raw = self.system_index.get_face_bytes(entry)
                qt_fam = self.qt_registry.register_bytes(raw, entry.family)
                return ResolvedFont(
                    pdf_font_name=pdf_font_name,
                    clean_name=entry.postscript_name or entry.full_name,
                    display_family=entry.full_name,
                    qt_family=qt_fam,
                    is_bold=entry.is_bold,
                    is_italic=entry.is_italic,
                    is_serif=is_serif,
                    is_mono=is_mono,
                    source="system_exact",
                    font_buffer=raw,
                    font_path=entry.path,
                    note=f"Matched installed font {entry.full_name}",
                )

        # 3. Try the embedded PDF font buffer directly when it has a full usable cmap & glyphs
        doc_info = self._find_doc_font(pdf_font_name)
        missing_from_embedded: list[str] = []
        embedded_family_hint = ""
        embedded_ps_hint = ""

        style_matches_embedded = (
            is_bold is None or is_bold == parsed_b
        ) and (
            is_italic is None or is_italic == parsed_i
        )

        if doc_info and doc_info.buffer and style_matches_embedded:
            usable, missing_from_embedded = _font_has_usable_cmap_and_glyphs(
                doc_info.buffer, doc_info.ext, text
            )
            if usable:
                embedded_family_hint, embedded_ps_hint = _inspect_embedded_font_names(
                    doc_info.buffer, doc_info.ext
                )
                disp = embedded_family_hint or doc_info.clean_name or parsed_fam
                qt_fam = self.qt_registry.register_bytes(doc_info.buffer, disp)
                return ResolvedFont(
                    pdf_font_name=pdf_font_name,
                    clean_name=doc_info.clean_name,
                    display_family=disp,
                    qt_family=qt_fam,
                    is_bold=want_bold,
                    is_italic=want_italic,
                    is_serif=is_serif,
                    is_mono=is_mono,
                    source="embedded_exact",
                    font_buffer=doc_info.buffer,
                    note="Using exact embedded font from PDF",
                )
            embedded_family_hint, embedded_ps_hint = _inspect_embedded_font_names(
                doc_info.buffer, doc_info.ext
            )

        # 4. Match exact installed system font (handles subsetted/unembedded/Base14 fonts)
        search_candidates = []
        if is_bold is None and is_italic is None:
            if embedded_ps_hint:
                search_candidates.append(embedded_ps_hint)
            search_candidates.append(pdf_font_name)
        if embedded_family_hint:
            search_candidates.append(embedded_family_hint)
        search_candidates.append(parsed_fam)

        for cand in search_candidates:
            entry = self.system_index.find_match(
                cand, is_bold=want_bold, is_italic=want_italic
            )
            if entry:
                raw = self.system_index.get_face_bytes(entry)
                qt_fam = self.qt_registry.register_bytes(raw, entry.family)
                reason = (
                    "PDF font is subsetted"
                    if (doc_info and doc_info.is_subset)
                    else "Matched PDF font on system"
                )
                return ResolvedFont(
                    pdf_font_name=pdf_font_name,
                    clean_name=strip_subset_prefix(pdf_font_name),
                    display_family=entry.full_name,
                    qt_family=qt_fam,
                    is_bold=entry.is_bold,
                    is_italic=entry.is_italic,
                    is_serif=is_serif,
                    is_mono=is_mono,
                    source="system_exact",
                    font_buffer=raw,
                    font_path=entry.path,
                    missing_chars=missing_from_embedded,
                    note=f"{reason}: {entry.full_name}",
                )

        # 5. Style-matched system fallback (Serif / Mono / Sans + Bold / Italic)
        if is_mono:
            fallback_candidates = ["Courier New", "Menlo", "Courier", "Liberation Mono", "DejaVu Sans Mono"]
        elif is_serif:
            fallback_candidates = ["Times New Roman", "Times", "Georgia", "Liberation Serif", "DejaVu Serif"]
        else:
            fallback_candidates = ["Arial", "Helvetica", "Helvetica Neue", "Liberation Sans", "DejaVu Sans"]

        entry = None
        for fb in fallback_candidates:
            entry = self.system_index.find_match(fb, is_bold=want_bold, is_italic=want_italic)
            if entry is not None:
                break
        fallback_fam = fallback_candidates[0]
        raw_fb = self.system_index.get_face_bytes(entry) if entry else None
        qt_fb = (
            self.qt_registry.register_bytes(raw_fb, entry.family)
            if (entry and raw_fb)
            else fallback_fam
        )
        return ResolvedFont(
            pdf_font_name=pdf_font_name,
            clean_name=strip_subset_prefix(pdf_font_name),
            display_family=entry.full_name if entry else fallback_fam,
            qt_family=qt_fb,
            is_bold=want_bold,
            is_italic=want_italic,
            is_serif=is_serif,
            is_mono=is_mono,
            source="style_fallback",
            font_buffer=raw_fb,
            font_path=entry.path if entry else None,
            missing_chars=missing_from_embedded,
            note=f"'{strip_subset_prefix(pdf_font_name)}' not installed; using style-matched {entry.full_name if entry else fallback_fam}",
        )

    def _find_doc_font(self, pdf_font_name: str) -> Optional[DocumentFontInfo]:
        if pdf_font_name in self._doc_fonts_by_name:
            return self._doc_fonts_by_name[pdf_font_name]
        clean = strip_subset_prefix(pdf_font_name)
        if clean in self._doc_fonts_by_name:
            return self._doc_fonts_by_name[clean]
        norm = _normalize_token(clean)
        for info in self._doc_fonts_list:
            if _normalize_token(info.clean_name) == norm:
                return info
        fam, b, i = parse_font_style_from_name(clean)
        return self._doc_fonts_by_style.get((_normalize_token(fam), b, i))
