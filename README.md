# Custom PDF Editor

A native Windows desktop PDF editor built with **Python**, **PySide6 (Qt 6)**, **PyMuPDF**, and **fontTools**.

## Key Features

- **Cursor-Level In-Place Editing**: Click at any character inside existing PDF text to place a blinking text cursor and edit character-by-character or word-by-word directly on the page.
- **Auto-Detected PDF Font**: Upon opening any PDF, the editor automatically detects the document's primary font (and the nearest text's font/size/color wherever you click) so you can double-click blank space—or use **Type Anywhere**—and immediately write in that same font.
- **Live Output Preview While Writing**:
  - Real-time WYSIWYG inline editing directly on the page (original text cleanly removed from the PDF stream while preserving backgrounds, lines, and images).
  - A live **PyMuPDF Output Preview** panel in the Inspector that renders the actual PDF output as you type.
  - A **Preview Output** toolbar toggle to inspect the clean final page without editing guides.
- **3-Tier Same-Font Resolution**:
  1. **Embedded PDF Font (Exact)** when the PDF embeds a full font covering all typed glyphs.
  2. **Exact System Font Match** for subsetted or unembedded PDF fonts (`Calibri`, `Georgia`, `Times New Roman`, `Arial`, `Helvetica`, etc.).
  3. **Custom Font File / Style Fallback** via `.ttf`/`.otf` loading or Serif/Sans/Mono + Bold/Italic matching.
- **Find & Replace (`Ctrl+F`)**, **Page Management**, and **Undo / Redo (`Ctrl+Z` / `Ctrl+Y`)**.

## Launching the Program

Double-click `Custom PDF Editor.lnk` or `launch.bat` in `C:\Users\vivek\.gemini\antigravity\scratch\pdf-editor`, or run:

```powershell
& "C:\Users\vivek\.gemini\antigravity\scratch\pdf-editor\.venv\Scripts\pythonw.exe" "C:\Users\vivek\.gemini\antigravity\scratch\pdf-editor\main.py"
```
