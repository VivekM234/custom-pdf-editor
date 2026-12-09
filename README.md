# Custom PDF Editor

A cross-platform desktop PDF editor for **Windows**, **macOS**, and **Linux** built with **Python**, **PySide6 (Qt 6)**, **PyMuPDF**, and **fontTools**.

## Key Features

- **Cursor-Level In-Place Editing**: Click at any character inside existing PDF text to place a blinking text cursor and edit character-by-character or word-by-word directly on the page.
- **Auto-Detected PDF Font**: Automatically detects the PDF's primary font (and nearest text style wherever you click) so you can double-click blank space—or use **Type Anywhere**—and immediately write in that same font.
- **Live Output Preview While Writing**:
  - Real-time WYSIWYG inline editing on the page (original text cleanly removed from the PDF content stream while preserving backgrounds, lines, and images).
  - A live **PyMuPDF Output Preview** card in the Inspector and a **Preview Output** toolbar toggle.
- **3-Tier Same-Font Resolution** (Windows, macOS, and Linux):
  1. **Embedded PDF Font (Exact)** when the PDF embeds a full font covering all typed glyphs.
  2. **Exact System Font Match** across `C:\Windows\Fonts`, macOS `/System/Library/Fonts` & `~/Library/Fonts`, and Linux `/usr/share/fonts`.
  3. **Custom Font File / Style Fallback** via `.ttf`/`.otf`/`.ttc` loading or Serif/Sans/Mono + Bold/Italic matching.
- **Move Paragraph Blocks & Snapping Guidelines**: Switch to **Move Blocks** (or click **Move Paragraph Block** in the Inspector) to drag entire multi-line paragraphs together while keeping line spacing consistent, with magnetic alignment guides for edges, centers, baselines, and page centerlines (hold `Ctrl` to bypass snapping).
- **Encrypted PDF Support, Drag & Drop, Find & Replace (`Ctrl+F` / `Cmd+F`), Page Management, and Undo / Redo**.

## Running on Windows

Double-click `launch.bat` (or `Custom PDF Editor.lnk`). On first run on a new PC, `launch.bat` automatically creates `.venv` and installs `requirements.txt`.

```powershell
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
.\.venv\Scripts\pythonw.exe main.py
```

## Running on macOS

Double-click `launch.command` in Finder (on first run, right-click → **Open** if macOS Gatekeeper asks, or run in Terminal):

```bash
chmod +x launch.command launch.sh
./launch.command
```

Or set up manually:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python main.py
```

## Running on Linux

```bash
chmod +x launch.sh launch.command
./launch.sh
```
