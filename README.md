# 📚 Artbook & Comic PDF Converter, Reader & Scanlation Suite

A high-performance Windows desktop application, dedicated comic/artbook reader, visual page editor, and CLI tool designed to convert folders of images and comic archives (`.cbr`, `.cbz`, `.rar`, `.7z`, `.zip`) into pristine, high-quality PDFs—plus **translate existing PDF files directly**.

Includes a **built-in Sumatra-style Comic & Artbook Reader**, **Visual Page Rearranger & Cover Editor**, **Aseprite / Photoshop / Clip Studio Integration**, **Smooth Edge-Preserving Page Upscaler**, **Duplicate Manager**, **Directory Filtering & File Separation**, and an **optional Japanese OCR & Scanlation Engine**.

---

## ✨ Features

- **⚡ Folder & Comic Archive (CBR/CBZ/7Z) to PDF Conversion**:
  - Automatically names output PDFs after their folder or archive (`<Folder_or_Archive_Name>.pdf`).
  - **Batch Conversion Modes**: Convert multiple folders into **Separate PDFs** (one PDF per folder, default) or **Combine into 1 PDF** (merge all selected folders in natural order).
  - Full support for `.cbr`, `.cbz`, `.rar`, `.zip`, `.7z`, `.cb7`, and image scan folders (`.jpg`, `.png`, `.webp`, `.bmp`, `.tif`, `.jp2`).
  - Natural alphanumeric page sorting (`Page 1, 2, ... 9, 10` instead of `1, 10, 2`).
  - Fixes EXIF rotation tags and RGBA/palette transparency; lossless `img2pdf` stream wrapping with zero chroma subsampling (`subsampling=0`).

- **📁 Directory Filtering, Separation & Subfolder Structure Preservation**:
  - **Directory / Subfolder Column & Filter Bar**: Filter discovered folders, archives, and PDFs by relative subfolder (`All Directories` or specific category folders), sort by directory, or select an entire directory in one click (`☑ Select Directory`).
  - **File & Folder Separation**: Isolate loose scan images from sibling subfolders (`📂 Separate Loose Images into Subfolder...`) or organize selected books/PDFs into categorized folders (`📁 Move Selected...`).
  - **Preserve Subfolder Hierarchy**: Mirror relative source subfolder paths inside custom output directories (`📁 Preserve subfolder directory structure in custom output` / `--preserve-dir-structure`).

- **📖 Built-in Comic & Artbook Reader (`reader.py` & `reader.bat`)**:
  - High-speed reader powered by `pypdfium2` & Pillow—reads `.pdf`, image folders, and `.zip`/`.cbz`/`.7z`/`.cb7` archives directly in memory without permanent disk extraction.
  - **Single & Double-Page Spreads**: Supports Western Left-to-Right and Manga Right-to-Left reading modes.
  - **Spread Alignment & Auto Landscape Splashes**: 1-click toolbar toggle (`★ Cover Alone`, `📖 1-2 Paired`, `📘 Cover + Back` / hotkeys `C` & `O`) to align facing pages, plus automatic standalone display for wide 2-page panorama scans.
  - **Smooth 2-Stage Zoom, Canvas Panning & Edge-Directed Upscaling**: LRU page caching, debounced 2-stage zoom (`BILINEAR` preview -> `LANCZOS` settle), click-and-drag zoomed panning, A/B `✨ Smooth Upscale` (`2x Smooth`, `2x Crisp`, `4x Ultra`, `Auto-Upscale`) with background next-page pre-upscaling, `👾 Aseprite` export, Text-to-Speech (`tts_helper.py`) narration with auto-flip, and Windows Explorer context-menu registration (`register_windows_reader.bat`).

- **✏️ Visual Page Rearranger & Cover Editor (`book_editor.py`) & Aseprite / Photoshop Integration (`dnd_helper.py`)**:
  - Multi-select (`Ctrl+Click`, `Shift+Click`, `Ctrl+A`, or marquee box drag) and drag & drop multiple pages at once with live insertion indicators and smooth cursor-following auto-scroll, or click `⭐ Set as Cover` / `🔚 Set as Back Cover`, rotate, smooth-upscale 2x, or delete.
  - Lock-free PDF editing & saving even while the PDF is open in the built-in Reader (`reader.py`).
  - Drop external photos or PDFs from Windows Explorer directly onto the grid to insert pages into existing PDFs.
  - One-click import of single or multi-selected pages/images as lossless PNGs into **Aseprite** (`👾 Aseprite`), **Sprite & Anatomy Studio** (`🧩 Sprite & Anatomy Studio`), or standalone PDFs into **Adobe Photoshop** and **Clip Studio Paint**.

- **✨ 300 DPI High-Resolution PDF Re-Rendering & Smart Pre-Detection**:
  - Re-render lower-resolution PDFs into crisp 300 DPI documents (`<Title> [300 DPI].pdf`) via `pypdfium2` + `img2pdf`.
  - Automatically detects existing 300 DPI scans to prevent redundant conversions.

- **🧹 Duplicate & Redundant File Manager**:
  - Multi-folder, recursive, and cross-folder scanning for lower-res PDFs superseded by `[300 DPI]` versions, already-converted archives/folders, and exact SHA-256 binary duplicates.
  - Safe disposal to the **Windows Recycle Bin** (`send2trash`) and strict **Subfolder Preservation Guard** when cleaning source scan folders.

- **🖥️ Modern Desktop GUI (`gui.py`)**:
  - **🌙 Dark Mode / ☀️ Light Mode** dynamic theme switching and automatic `settings.json` persistence.
  - Interactive sortable columns across all tables, dual real-time progress bars (Current Item & Overall Batch), and clean process cancellation.

- **🌐 Optional Japanese Translation & Scanlation (`translator.py`)**:
  - Direct PDF-to-PDF translation without manual extraction (`<Book_Title> [English Translated].pdf`) and/or Markdown/Text companion guides.
  - Supports EasyOCR, Tesseract, free Google Translate, and offline Vision AI via [Ollama](https://ollama.com) (`llama3.2-vision`).

- **🕹️ Universal Game Gallery, Sprite & Archive Ripper (`capcom_arc_extractor.py` & `capcom_extractor.bat`)**:
  - Pure-Python, strictly read-only game artbook, museum gallery, and sprite sheet extractor across multiple game engines — no external CLI tools required:
    - **Capcom `.ARC` / `.TEX`** (*Capcom Fighting Collection 1 & 2*, *Marvel vs. Capcom Fighting Collection*, *Ultimate Marvel vs. Capcom 3*)
    - **Digital Eclipse `.MBUNDLE` / `bplist00`** (*Street Fighter 30th Anniversary Collection* — 1,596 Museum, Pitch, Making-Of, Portrait & Sprite Viewer scans)
    - **DirectX `DX10` `.DDS` & Unity `UnityFS` `.BUNDLE` / `.ASSETS`** (*SHINOBI: Art of Vengeance* `7016×2480` Digital Artbook spreads + character/boss atlases, *NINJA GAIDEN: Ragebound* Hayabusa/Kumori/Boss sprites & cutscenes)
    - **Dimps `#EMB` / `#EMZ`** (*Super Street Fighter IV: Arcade Edition*), **Godot `.PCK`**, `.ZIP`/`.APK`, and **Universal Embedded `PNG`/`DDS`/`WEBP` Signature Carving** on custom `.pak`/`.pac`/`.pie`/`.wad`/`.bin` containers.
  - Auto-detects installed Steam games, previews full-color 4K–7K scans & transparent sprites live, sends previews to **👾 Aseprite** or **🧩 Sprite & Anatomy Studio**, and exports directly to lossless `.png` folders and/or 300 DPI `.pdf` artbooks.

---

## 🚀 Quick Start

### 1. Requirements
- Windows 10/11 (64-bit) with Python 3.10+
- Install dependencies:
  ```bash
  pip install -r requirements.txt
  ```

### 2. Launch Desktop GUI
Double-click **`start.bat`** or run:
```bash
python gui.py
```

### 3. Launch Standalone Reader
Double-click **`reader.bat`**, drag a book onto it, or register Windows Explorer integration via **`register_windows_reader.bat`**:
```bash
python reader.py "path/to/artbook.pdf"
```

### 4. CLI Usage Examples
Convert a single folder or batch-convert recursively while preserving subfolder structure:
```bash
python folder_to_pdf.py "path/to/my_book_folder"
python folder_to_pdf.py -a -r -o "D:\MyPDFs" --preserve-dir-structure
```

Translate an existing PDF or re-render to 300 DPI:
```bash
python folder_to_pdf.py "path/to/my_book.pdf" --translate --translate-mode both
python folder_to_pdf.py "path/to/my_book.pdf" --high-res
```

---

## 🛠️ Project Structure

```text
├── gui.py                        # Desktop GUI (Dark Mode, Dual Tabs, Directory Filters, Aseprite & Duplicate Manager)
├── folder_to_pdf.py              # Core PDF conversion, archive extraction, 300 DPI re-render & CLI
├── reader.py / reader.bat        # Built-in Comic & Artbook Reader (Spreads, 2-Stage Zoom/Pan, Smooth Upscale & Archive Streaming)
├── book_editor.py                # Visual Page Rearranger, Cover Editor & Multi-Page Aseprite/Photoshop Export
├── translator.py                 # Japanese OCR, Vision AI & In-Place Scanlation Engine
├── dnd_helper.py                 # 64-bit Windows Drag & Drop + Aseprite / Photoshop / Clip Studio Integration
├── tts_helper.py                 # Offline Text-to-Speech Narration Engine
├── upscale_helper.py             # Smooth Anti-Ringing Page Upscaler (OpenCV CIE-LAB, Tiled ONNX & Real-ESRGAN)
├── capcom_arc_extractor.py       # Universal Game Gallery, Sprite & Archive Ripper (.ARC, .MBUNDLE, Unity .BUNDLE, .DDS, #EMB, .PCK)
├── capcom_extractor.bat          # Standalone launcher for Game Gallery & Asset Ripper
├── start.bat                     # Interactive GUI launcher with diagnostics logging
├── convert_folders_to_pdf.bat    # Drag-and-drop quick folder converter
├── register_windows_reader.bat   # Windows Explorer context menu & file association setup
├── unregister_windows_reader.bat # Removes Windows Explorer reader associations
├── AGENTS.md / GEMINI.md         # Project architecture & agent guidelines
├── requirements.txt              # Python dependencies
└── README.md                     # Documentation
```

---

## 📜 License
MIT License. Free for personal and commercial use.
