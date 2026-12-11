# Artbook & Comic PDF Converter - Project Memory & Agent Guidelines

## 1. Project Overview & Scope
- **Repository**: [TH3BACKLOG/Artbook-Comic-PDF-Converter](https://github.com/TH3BACKLOG/Artbook-Comic-PDF-Converter)
- **Local Directory**: `D:\Books\0. Artbook-Comic-PDF-Converter`
- **Parent Library Workspace**: `D:\Books` (with companion studio at `D:\Books\Sprites`)
- **Primary Function**:
  1. Batch convert image scan folders (JPG, PNG, WEBP, etc.) and comic book archives (`.cbr`, `.cbz`, `.rar`, `.7z`) into high-quality, perfectly paginated artbook/comic PDFs.
  2. Directly translate existing PDF artbooks/comics (Japanese/raw foreign scans) into English without requiring manual image extraction.
  3. Re-render existing lower-resolution PDFs into crisp 300 DPI high-detail documents via high-speed `img2pdf` stream assembly with anti-aliased edge refinement.
  4. Detect and safely clean up duplicate and redundant files across folders with Windows Recycle Bin recovery (`send2trash` + native `SHFileOperationW` fallback).
  5. Smooth edge-directed AI/OpenCV page upscaling (`upscale_helper.py`) and one-click external art editor integration for **Aseprite**, **Adobe Photoshop**, and **Clip Studio Paint** (`dnd_helper.py`).
  6. Optional translation engine: Speech bubble detection via OCR / Vision models, in-place text replacement/typesetting, and companion reading guides (`.md` / `.txt`).

---

## 2. Environment & System Specifics
- **OS**: Windows 10/11 64-bit
- **Python Executable**: `C:\Python314\python.exe` (Python 3.14)
- **CRITICAL WindowsApps Warning**:
  - `C:\Users\mwlab\AppData\Local\Microsoft\WindowsApps\python.exe` is a Microsoft Store alias stub that fails with `Access is denied.`
  - Always invoke `C:\Python314\python.exe` directly or use `py -3` in scripts, batch files, and commands.
- **Installed Dependencies**:
  - `pillow>=10.0.0` (v12.3.0 installed) with `Image.MAX_IMAGE_PIXELS = None`
  - `pypdfium2>=4.0.0` (v5.15.2 installed)
  - `img2pdf>=0.6.0` (v0.6.3 installed - fast direct JPEG/PNG stream packaging into PDF)
  - `opencv-python-headless>=4.8.0` (v5.1.0.95 installed - CIE-LAB bilateral denoising, anti-ringing Lanczos-4 & contour smoothing)
  - `numpy>=1.24.0` (v2.4.6 installed - vectorized neighborhood envelope clamping & tiled feathering)
  - `send2trash>=2.0.0` (v2.2.0 installed - Windows Recycle Bin safe disposal)
  - `windnd>=1.0.0` (v1.0.7 installed - 64-bit Windows drag-and-drop subclassing)
  - `py7zr>=1.1.4` (v1.1.4 installed - 7-Zip in-memory extraction)
  - `onnxruntime>=1.17.0` (v1.29.0 installed - tiled deep learning super-resolution)
  - `pywin32` (v311 installed - Windows OLE / shell integration)
  - `pyttsx3>=2.99` (optional; Windows `System.Speech.Synthesis` used natively)
  - Optional OCR/Vision: `easyocr` (v1.7.2 PyTorch-based) or local Ollama vision models (e.g. `llama3.2-vision`, `minicpm-v`).
- **External Art Tools Detected**:
  - **Aseprite**: Installed via Steam at `F:\SteamLibrary\steamapps\common\Aseprite\Aseprite.exe` (auto-detected across `PATH`, Program Files, LocalAppData, Steam libraries `A:`–`Z:`, and Registry `AsepriteFile` / `Steam App 431730`). Requires lossless `.png` raster exports rather than `.pdf`.
  - **Adobe Photoshop / Clip Studio Paint**: Auto-detected across `PATH`, Windows Registry (`App Paths`), and mounted drives `A:`–`Z:`; all actions, conversions, and drag-and-drop exports automatically output lossless 300 DPI `.png` files into `DRAG_TEMP_DIR`.

---

## 3. Architecture & File Breakdown

### `start.bat` (Interactive Launcher) & `install_tools.py` (Portable Tool Bootstrapper)
- Primary entry point for GUI; fully portable when copied or freshly cloned to another Windows PC/laptop.
- Uses explicit label jumping (`goto :FOUND_PYTHON`, `:CHECK_TOOLS`, `:LAUNCH_GUI`) to prevent CMD variable expansion syntax bugs.
- Bypasses WindowsApps stub by probing `C:\Python314\python.exe`, `py -3`, `py`, then system paths.
- Auto-verifies/installs core packages (`PIL`, `pypdfium2`, `img2pdf`, `send2trash`, `windnd`, `py7zr`, `numpy`, `opencv-python-headless`).
- Checks `tools\FModel\FModel.exe` and `tools\vgmstream\vgmstream-cli.exe` on startup: skips immediately if present, or automatically downloads them via `install_tools.py --non-blocking` (pure stdlib, graceful offline fallback) and prepends both folders to `PATH` for the session.
- Automatically initializes `logs\` directory and auto-truncates oversized `logs\error.log` files (`> 10 MB`).
- Logs launches to `logs\startup.log`, captures non-zero exit codes into `logs\error.log`, and pauses on failure.

### `convert_folders_to_pdf.bat` (Quick Converter)
- Runs `folder_to_pdf.py` in interactive mode.
- Probes `C:\Python314\python.exe`, `py -3`, `py`, then `PATH` identically to `start.bat` to avoid the WindowsApps stub.

### `gui.py` (Unified Top-Tabbed Studio GUI)
- Built with Tkinter and ttk (`Program.TNotebook`) with dynamic Dark Mode (`🌙 Dark`) and Light Mode (`☀️ Light`) switching, compact 1-row global header, slim shared dual-progress footer, and collapsible `📋 Activity Log` drawer.
- **7 Top-Level Program Switcher Tabs (`self.program_notebook`)**:
  1. `📚 PDF Converter`: Sub-tabs for `📁 Scan Folders & Comic Archives (CBR/CBZ)` and `📄 Existing PDFs (300 DPI & Library)` alongside a clean `PDF Compilation & Output Settings` panel (`Separate PDFs` vs `Combine into 1 Master PDF`, quality presets, subfolder preservation, and opt-in Recycle Bin cleanup).
  2. `🌐 Translator`: Full Book, Manga & Artbook Translator Studio with live Engine Diagnostics badges (`Windows Native OCR`, `Cloud Translate`, and auto-discovered local `Ollama` models), 1-click `▶ Start Ollama` & `🧪 Test Translator`, book/PDF/folder queue, **Live Side-by-Side Original vs. English Scanlated Page Preview**, and batch scanlation/guide generation.
  3. `📖 Comic Reader`: Hosts `ComicReaderPanel` (`reader.py`) directly inside the tab with a library book dropdown, file/folder pickers, `↗ Pop Out Window`, and Windows default PDF/CBZ association setup.
  4. `✏️ Page Editor`: Hosts `BookEditorPanel` (`book_editor.py`) directly inside the tab with a book/folder selector, **1-click `📖⇄📖 Split View (2nd PDF)` side-by-side dual-PDF mode** for dragging & dropping pages directly from one PDF to another, inbound drag-and-drop page insertion, and `↗ Pop Out Window`.
  5. `🕹️ Game & Steam Ripper`: Lazy-loaded 2-subtab ripper studio hosting **🎮 Steam Library Ripper** (`steam_asset_ripper.SteamLibraryRipperPanel` — all installed Steam games across every drive for Music, Artwork & Spritesheets with 1-click handoff to Live Gallery Viewer) and **🖼️ Live Gallery & Sprite Viewer** (`capcom_arc_extractor.CapcomArcExtractorWindow` + `↗ Pop Out Window`).
  6. `🧹 Duplicate Cleaner`: Lazy-loaded embedded `DuplicateManagerWindow` right inside the tab (plus `↗ Pop Out Window`).
  7. `🧩 Sprite & Art Apps`: Direct launcher cards for **Sprite & Anatomy Studio** (`D:\Books\Sprites\sprite_anatomy_studio.py` — Splitter & Builder modes), **Aseprite**, **Adobe Photoshop**, and **Clip Studio Paint**.
- **Interactive Treeview Column Sorting & Directory Filtering**: Sortable columns across all tables, subfolder filter comboboxes, `📂 Separate Loose Images into Subfolder...`, and `📁 Move Selected to Subfolder...`.
- **Persistent Settings & Drive Validation**: Saves user preferences (including `ollama_model` and `show_log`) to `settings.json` and validates drive-letter anchors via `_resolve_validated_custom_out()`.
- **Logging Hooks**: `install_exception_hooks()` is invoked inside `main()` (never at module import time) to route uncaught UI/thread exceptions to `logs\error.log`. Operational events append to `logs\activity.log`.

### `folder_to_pdf.py` (CLI & Core Logic)
- `find_image_folders(...)`: Discovers folders with valid image files.
- `find_comic_archives(...)`: Discovers `.cbr`, `.cbz`, `.rar`, `.7z` comic book archives.
- `find_pdf_files(...)`: Discovers existing PDFs, ignoring `[English Translated]` files.
- `prepare_pillow_image(...)` & `convert_folder_to_pdf(...)`: Natural alphanumeric sorting, EXIF transpose, RGB conversion with immediate handle closure, and lossless `img2pdf` stream compilation.
- `convert_multiple_folders_to_single_pdf(...)`: Multi-folder merging into a single unified PDF with natural sorting and `img2pdf` stream packaging.
- `delete_source_folder(...)`: Subfolder preservation guard that checks `iterdir()` for subdirectories; deletes only converted images if subfolders exist to protect queued child jobs.
- `convert_cbr_to_pdf(...)`: Comic archive extraction and conversion (with pure-Python `py7zr` `.7z`/`.cb7` extraction and windowless `CREATE_NO_WINDOW` 7-Zip/UnRAR execution).
- `convert_pdf_to_high_dpi(...)`: 300 DPI re-rendering using `pypdfium2` and direct stream assembly via `img2pdf`, applying smooth 1.0x anti-aliased edge refinement via `upscale_helper` for low-DPI (`<220 DPI`) source scans.
- `find_all_duplicates(...)`: Scans directories and subfolders for superseded 300 DPI files, converted archives, converted folders, and exact SHA-256 binary duplicates, with cross-folder reference matching and automatic `is_protected_app_file(...)` exclusion of application source, config, documentation, and log files.
- `safe_delete_path(...)`: Protects root, workspace, system directories, and core studio application files (`is_protected_app_file`), routing deleted files to the Windows Recycle Bin via `send2trash` with a native Windows `SHFileOperationW` (`FOF_ALLOWUNDO`) fallback so `to_trash=True` never permanently deletes files.
- `resolve_output_dir(...)`: Resolves destination directory for batch conversions, optionally mirroring relative subfolder structures (`--preserve-dir-structure`).

### `translator.py` (Translation Engine)
- **Built-in Windows 10/11 Native WinRT OCR (`_WindowsOcrBridge`)**:
  - Zero-install persistent background PowerShell WinRT stream worker (`Windows.Media.Ocr.OcrEngine`, `CREATE_NO_WINDOW`) supporting installed Windows language packs (`ja`, `en-US`, `fr-FR`, etc.) at ~40ms/page, with katakana `ー` normalization and automatic fallback to `EasyOCR` or `Tesseract` if installed.
  - `_cluster_ocr_lines_into_blocks(...)`: Merges adjacent horizontal caption lines and vertical Japanese manga columns into unified speech-bubble bounding boxes.
- **Multi-Backend Translation & Ollama Auto-Discovery**:
  - `auto` (Windows Native OCR + batched Google Translate `free_translate_batch` + MyMemory & offline Ollama fallback), `ollama_ocr` (100% offline Windows Native OCR + local Ollama LLM such as `qwen3:8b` / `llama3.1:8b` with `<think>` tag stripping), and `ollama` (full-page Vision AI).
  - `list_local_ollama_models()`, `ensure_ollama_running()`, and `get_translator_diagnostics()` auto-discover installed Ollama models from `~/.ollama/models/manifests` and `/api/tags`.
- **PDF & Folder Scanlation Pipeline**:
  - `translate_pdf_file(...)` & `folder_to_pdf.create_translated_pdf(...)`: Stream rendered/scanlated pages through `tempfile.TemporaryDirectory` + `img2pdf` for flat RAM usage, median-perimeter background inpainting, contrast-stroked autowrapped typesetting, and companion `.md`/`.txt` reading guides.

### `settings.json` (User Configuration)
- Automatically persists all user selections, quality presets, DPI, deletion settings, output directory paths, translation settings, and duplicate search configurations. Ignored by git.

### `book_editor.py` (Visual Page Rearranger & Book Editor)
- Exports both standalone `BookEditorWindow(tk.Toplevel)` and embeddable `BookEditorPanel(tk.Frame)` (hosted inside the `✏️ Page Editor` top tab).
- Visual gallery of page thumbnails with `[★ COVER (Page 1)]` and `[🔚 BACK COVER (Page N)]` badges and multi-selection (`Shift+Click`, `Ctrl+Click`, `Ctrl+A`, and empty-space rubber-band marquee drag).
- Multi-page drag & drop and `◀ Left` / `▶ Right` block reordering with live cyan insertion-slot indicators, floating page-count drag badge, cursor-following smooth edge **auto-scroll**, and window-scoped `<MouseWheel>` scrolling.
- `⭐ Set as Cover` (Move to First), `🔚 Set as Back Cover` (Move to Last), and `✨ Smooth Upscale 2x` page enhancement buttons & right-click menu actions.
- **Cross-PDF Page Move & Copy (`_ACTIVE_EDITORS`, `_ACTIVE_EXTERNAL_DRAG_INFO`)**: Clicking `✏️ Edit Pages` on a 1st PDF and then `✏️ Edit Pages` on a 2nd PDF automatically opens both PDFs side-by-side in Split View (and standalone `BookEditorWindow`s auto-tile side-by-side). Dragging single or multi-selected pages from one edited PDF onto another **Moves** them by default (`✂️ PDF⇄PDF: Move`, removing them from the source PDF and inserting independent lossless 300 DPI `.png` pages at the exact hovered slot in the target PDF; hold `Ctrl+Drag` or click `✂️ PDF⇄PDF: Move` -> `📋 PDF⇄PDF: Copy` to duplicate instead), even across a Desktop gap between separate windows.
- **Drag & Copy PNG to Windows Desktop & Photo Software**: Dragging selected page cards outside the editor window onto the **Windows Desktop** (or right-clicking `🖥️ Copy Selected Page(s) to Desktop (PNG)`), File Explorer, **Adobe Photoshop**, **Clip Studio Paint**, or **Aseprite** copies lossless 300 DPI `.png` files via native 64-bit Windows Shell `SHCreateDataObject` + `SHDoDragDrop` (`DROPEFFECT_COPY`) with Explorer drag thumbnails while keeping all source PDF pages intact.
- **External Photo Software PNG Export**: `🎨 Photoshop (PNG)`, `🖌️ Clip Studio (PNG)`, and `👾 Aseprite (PNG)` buttons & right-click card menu actions export single or multi-selected pages as lossless 300 DPI `.png` files to `DRAG_TEMP_DIR` (plus `💾 Export Selected Page(s) as PNG File(s)...`).
- Lock-hardened atomic lossless compilation & saving (`_atomic_replace_file`) using `pypdfium2`, `img2pdf`, Read-Only attribute clearing, transient lock retries, interactive Retry / Save-As lock recovery, and post-save page re-indexing so interrupted writes or open viewers never corrupt or lose edits.

### `reader.py` & `reader.bat` (Built-in Comic & Artbook Reader)
- Exports both standalone `ComicReaderWindow(tk.Toplevel)` and embeddable `ComicReaderPanel(tk.Frame)` (hosted inside the `📖 Comic Reader` top tab).
- Lightweight, high-speed reader (Sumatra PDF alternative) powered by `pypdfium2` and Pillow.
- **Lock-Free Disk PDF Viewing & Auto-Reload**: Opens and closes `pypdfium2` disk handles on demand (`_borrow_pdf_doc`) so `.pdf` files are never locked on disk while open in the Reader, and automatically reloads on `<FocusIn>` if edited externally.
- **Fast Caching & Smooth Zoom/Pan**:
  - Pre-populated `O(1)` PDF page dimension queries (`_get_page_dimensions`) without decoding bitmaps.
  - LRU raw page render cache (`_raw_page_cache`) and cached spread composition.
  - Debounced `<Configure>` window resize and 2-stage zoom (`BILINEAR` immediate interactive preview -> crisp `LANCZOS` settle after 90ms).
  - Click-and-drag canvas panning when zoomed in (`> 102%`).
- Single page & double-page spread modes defaulting to **Left-to-Right (`📖 LTR →`, lower page on left, higher page on right)** with 1-click toggle to **Manga Right-to-Left (`📖 RTL ←`)**.
- **Spread Alignment & Auto Landscape Splashes**: 1-click toolbar button (`★ Cover Alone`, `📖 1-2 Paired`, `📘 Cover + Back`) and hotkey (`C` / `O`), using sequential non-overlapping spread grouping so wide 2-page panorama scans (`width > height * 1.15`) stand alone without shifting subsequent page pairs.
- **Smooth Upscaling & Background Pre-Upscaling**:
  - `✨ Smooth Upscale` A/B toggle button (`U` key) supporting both single pages and double-page spreads.
  - Right-click preset menu on the upscale button (`2x Smooth`, `2x Crisp`, `4x Ultra`, `Auto-Upscale`) and background next-page pre-upscaling.
- **External App & Cross-PDF PNG Export**: `🎨 Photoshop (PNG)` and `👾 Aseprite` buttons, canvas right-click context menu (`Open in Photoshop (PNG)`, `Open in Clip Studio Paint (PNG)`, `Add Current Page to '<Open PDF>'`), and native Windows Shell OLE lossless 300 DPI `.png` drag-out from both the main page canvas and thumbnail sidebar directly into Photoshop, Clip Studio Paint, Aseprite, or another open PDF.
- **Transparent In-Memory Archive Reading (Single & Multi-PDF `.zip`/`.7z`)**: Reads single or multiple `.pdf` documents and images directly from inside `.zip`, `.cbz`, `.7z`, and `.cb7` archives without permanent disk decompression (`py7zr` with automatic `7z.exe` CLI fallback, `__MACOSX` filtering, pre-cached page dimensions, and an automatic top-bar PDF switcher dropdown when an archive contains 2+ PDFs).

### `register_windows_reader.bat` & `unregister_windows_reader.bat`
- Windows context menu and "Open With" registration without requiring administrator privileges (`HKCU`).
- Registers `📖 Open in Artbook & Comic Reader` on `.pdf`, `.cbz`, `.cbr`, `.7z`, and `.zip` files (with properly escaped CMD symbols `-^>`).
- Registers `reader.bat` in Windows application table for 1-click "Always use this app to open .pdf files".

### `tts_helper.py` (Text-to-Speech Engine)
- Background thread speech synthesis via Windows `System.Speech.Synthesis` (`CREATE_NO_WINDOW`) with Play/Pause/Stop.
- Automatic textpage extraction via `pypdfium2` and fallback OCR via `translator.detect_text_bubbles`.
- `Auto-Flip (TTS)` automatically advances to the next page when narration finishes.

### `upscale_helper.py` (Smooth Edge-Directed Page Upscaler & Enhancer)
- 3-tier super-resolution and line-art restoration pipeline (`smooth`, `anime_crisp`, and `gentle` presets):
  1. **Standalone `realesrgan-ncnn-vulkan` CLI** (if installed) executed windowlessly (`CREATE_NO_WINDOW`) with closed temp file handles.
  2. **Tiled ONNX Runtime Super-Resolution (`_run_onnx_tiled_upscale`)**: Discovers `.onnx` models in `models/`, caches `InferenceSession` instances, and processes 256px tiles with 24px 2D raised-cosine feathered blending to eliminate tile seams and OOM errors.
  3. **OpenCV (`cv2`) + NumPy Edge-Directed Pipeline**: CIE-LAB pre-upscale bilateral chroma & JPEG mosquito-noise cleanup -> progressive **Anti-Ringing Lanczos-4** (`src_min`/`src_max` 3x3 neighborhood envelope clamping for zero bright/dark overshoot halos) -> bilateral contour anti-aliasing -> neighborhood-clamped sub-pixel line sharpening. Preserves RGBA alpha channels cleanly.

### `dnd_helper.py` (Windows Drag & Drop & External Art App Integration)
- Inbound `WM_DROPFILES` support via `windnd` (primary) and 64-bit safe `ctypes` `LONG_PTR`/`WNDPROC` subclassing fallback (`GetWindowLongPtrW`, `SetWindowLongPtrW`, `CallWindowProcW`, `DragAcceptFiles` with explicit 64-bit `argtypes`/`restype`).
- Outbound UI-thread native 64-bit Windows Shell `SHCreateDataObject` / `SHCreateShellItemArrayFromIDLists` + `SHDoDragDrop` (`DROPEFFECT_COPY`) with `ReleaseCapture()`, providing native Windows Explorer drag thumbnails and Desktop / Explorer / Photoshop `.png` copying (`start_file_drag`, `copy_files_to_desktop`, `get_desktop_dir`).
- Auto-detection and lossless 300 DPI `.png` conversion/launch (`export_page_as_png`, `ensure_png_for_photo_app`) for **Adobe Photoshop** (`open_images_in_photoshop`), **Clip Studio Paint** (`open_images_in_clip_studio`), and **Aseprite** (`open_images_in_aseprite`).

### `capcom_arc_extractor.py` & `capcom_extractor.bat` (Universal Game Gallery, Sprite & Archive Ripper)
- Pure-Python, strictly read-only multi-engine game artwork, digital artbook, and sprite extractor + live viewer requiring zero external CLI/modding binaries:
  - **Capcom MT Framework (`.arc` / `.tex`)**: `ARC\x00` v7+ zlib streams and `TEX\x00` v154–v163+ (`BC7` & `BC3` Full-Range BT.601 YCbCr `BM_HQ`, `BC7` RGBA, `BC1`–`BC4`, `RGBA8`/`BGRA8`), mapping `g00`–`g10` museum galleries to human-readable game titles (*Capcom Fighting Collection 1 & 2*, *Marvel vs. Capcom Fighting Collection*, *Ultimate Marvel vs. Capcom 3*).
  - **Digital Eclipse (`.mbundle` / custom `bplist00`)**: Streaming offset-table parser supporting both Apple 32-byte and Digital Eclipse 26-byte `bplist00` trailers without loading multi-GB bundles into RAM; links `Timeline.plist`, `Gallery.plist`, and `Localization-en.strings` (*Street Fighter 30th Anniversary Collection* — 1,596 Museum, Pitch, Making-Of, Portrait & Sprite Viewer scans).
  - **DirectX `.dds` / `.ktx` / `.tga` & Hybrid DLC Artbooks**: Decodes legacy and `DX10` `BC1`–`BC7` textures (*SHINOBI: Art of Vengeance* `7016×2480` Digital Artbook spreads).
  - **Unity Engine (`.bundle` / `.unity3d` `UnityFS` v6–v8 LZ4/LZMA & `.assets` + `.resS`)**: Fast `<0.25s` header discovery + LRU-cached `SerializedFile` `Texture2D` decoding (`RGBA32`, `RGB24`, `ARGB32`, `BGRA32`, `RGB565`, `RGBA4444`, `RGBAHalf`, `DXT1`/`BC1`, `DXT5`/`BC3`, `BC4`, `BC5`, `BC7`) with automatic bottom-up row flip (*NINJA GAIDEN: Ragebound*, *SHINOBI: Art of Vengeance*, etc.).
  - **Studio Saizensen (`.memfs` / `.membody`, `.rtex`, `.rani`, `.rscn`)**: Pure-Python `RSON` `.memfs` index parser, `RZ` zlib stream + `RTEX` texture decoder (`RGBA8`, `RGB8`, `RGB565`, `BC1/DXT1`, `BC3/DXT5`), `.rscn` 3D stage/effect texture scanner (including Training Stage `m0000.rscn`), and lazy LRU-cached `RANI` 8-bit RLE + ARGB256 fighter/effect sprite sheet decoder (*Blade Strangers* — 3D Stage Textures, Story Portraits, Backgrounds, Cut-Ins, UI, and 11,300+ Fighter & Effect Sprite frames).
  - **Dimps `#EMB` / `#EMZ`, Godot `.pck` (`GDPC`), `.zip`/`.apk`, and Universal Signature Carver** (`PNG`, `DDS`, `WEBP` carving on unknown `.pak`/`.pac`/`.pie`/`.wad`/`.bin` containers).
- Integrated into `gui.py` via the top-bar `🕹️ Game Gallery & Asset Ripper` button and main-window drag-and-drop, with live artwork preview, Aseprite/Sprite Studio handoff, and 1-click export to lossless PNG folders and/or 300 DPI Artbook PDFs.

### `steam_asset_ripper.py` & `steam_asset_ripper.bat` (Universal Steam Library Music, Artwork & Spritesheet Ripper)
- Pure-Python, strictly read-only CLI and interactive Steam Library asset extractor that discovers **all** installed Steam games across every drive via `libraryfolders.vdf`, `appmanifest_*.acf`, `steamapps/music` Soundtracks, and `appcache/librarycache` official artwork:
  - **Music & Audio Extraction**: Extracts loose audio (`.ogg`, `.wav`, `.mp3`, `.flac`, `.m4a`, `.opus`, `.mid`, Capcom `.sngw` -> `.ogg`), FMOD Sound Banks (`.bank`/`.fsb` `FSB5` -> `.wav`/`.mp3`/`.fsb`), Wwise Sound Banks & Packs (`.bnk` `BKHD/DIDX/DATA` & `.pck` `AKPK` -> `.wem`/`.wav`), CRIWARE (`AFS2` `.awb` -> `.hca`/`.adx`), Capcom `.arc` audio, Godot `.pck`, Ren'Py `.rpa`, `.zip`/`.7z`/`.apk`, and universal embedded audio signature carving (`OggS`, `RIFF WAVE`, `MThd` MIDI) with Music vs. SFX separation and optional `--convert-audio wav|ogg|mp3` via `vgmstream-cli` or `ffmpeg`.
  - **Artwork & Spritesheet Extraction**: Pulls Steam Library Cache Hero/Logo/Capsule art, loose images, Ren'Py `.rpa` images, and delegates to `capcom_arc_extractor.py`'s full multi-engine scanner (Unity, Capcom MT, Digital Eclipse, Studio Saizensen, Godot, DDS, signature carver). Automatically classifies extracted images into `Artwork/` vs `Spritesheets/` using path heuristics plus power-of-two/alpha-transparency analysis, deduplicates via SHA-256, and supports `--make-pdf` 300 DPI Artbook PDF compilation.

### `logs/` (Diagnostics)
- `startup.log`: Timestamped launches from `start.bat`.
- `activity.log`: Application events from GUI sessions.
- `error.log`: Detailed tracebacks from application crashes or batch failures (auto-trimmed above 10 MB by `start.bat`).

---

## 4. Key Conventions & Rules
1. **Preserve Raw Assets**: Never delete or overwrite raw scans or un-translated original PDFs by default. All deletions must be explicit, opt-in, confirmed with dialogs, and route to the Windows Recycle Bin by default (`send2trash` + `SHFileOperationW` fallback). Always create new PDFs or output translated companion files (`<Title> [English Translated].pdf`).
2. **External App Export Safety & PNG Output**: External photo-editor exports and drag-outs (`export_page_as_png`, `ensure_png_for_photo_app` for Adobe Photoshop, Clip Studio Paint, and Aseprite) must always convert/output lossless 300 DPI `.png` temporary copies into `DRAG_TEMP_DIR` so saving inside an external editor never overwrites raw library files.
3. **Memory Safety & Stream Packaging**: Always set `Image.MAX_IMAGE_PIXELS = None`. Do NOT load entire high-resolution artbook PDFs into RAM simultaneously; stream rendered pages using `tempfile.TemporaryDirectory` with `ignore_cleanup_errors=True` and `img2pdf` direct stream wrapping.
4. **Windows File Locks**: Always wrap opened PIL `Image` and `pypdfium2` objects in explicit `try...finally` blocks to guarantee handles are closed before temporary directory disposal or atomic `os.replace`.
5. **Logging**: All tool operations, startup diagnostics, and errors are logged under `0. Artbook-Comic-PDF-Converter\logs\`. Install global exception hooks inside `gui.main()`, never at module import time.
6. **Repository Cleanliness**: The parent `0. Books` directory is a media library. Only `0. Artbook-Comic-PDF-Converter` is tracked in git. Never commit binary `.pdf`, image folders, `settings.json`, or `.log` files to the repository.
7. **Mandatory Memory Update, Commit & Push**: Any time the project is updated (code, scripts, bug fixes, or documentation), you MUST update project memory (`AGENTS.md` and `GEMINI.md`, plus `README.md` for user-facing changes) and always `git commit` and `git push` the changes to `origin/main` before finishing.

---

## 5. Core Features Implemented
1. **Process Cancellation**: Cancel in-progress conversion or translation batches at any point via GUI Cancel/Stop button or CLI signal, cleanly disposing of temporary working files.
2. **Post-Conversion Folder Deletion**: Explicit opt-in setting (with confirmation dialog) allowing safe Recycle Bin cleanup of raw scan folders after verified PDF compilation.
3. **Duplicate / Already-Converted Detection & Notifications**: Prompts with Overwrite, Skip, or Cancel when destination PDFs already exist.
4. **Comic Book Archive Conversion (`.cbr`, `.cbz`, `.rar`, `.7z`)**: Converts comic archives directly into pristine PDFs with automatic 7-Zip/UnRAR detection and corrupt-file resiliency.
5. **300 DPI High-Resolution PDF Re-Rendering**: Converts lower-quality PDFs into crisp 300 DPI PDFs via `pypdfium2`, anti-aliased edge refinement (`<220 DPI` sources), and `img2pdf` stream assembly.
6. **300 DPI Pre-Detection & User Notification**: Calculates embedded scan DPI from page bounding boxes and checks `[300 DPI]` tags to prevent redundant conversions.
7. **Duplicate & Redundant File Detection and Safe Deletion**: Detects superseded lower-res PDFs, converted archives/folders, and exact SHA-256 duplicates via `DuplicateManagerWindow`, routing deletions to the Windows Recycle Bin (`send2trash` + `SHFileOperationW` fallback).
8. **Dark Mode Overlay & Theme Switching**: Dynamic Dark Mode (`🌙 Dark Mode`) and Light Mode (`☀️ Light Mode`) across all frames, tabs, treeviews, inputs, progress bars, and modals.
9. **Interactive Treeview Column Sorting**: Ascending/descending sorting across all table columns (Name, Directory/Subfolder, Content/Pages, Status, Byte Size).
10. **Persistent Settings & Drive Validation**: Saves user preferences to `settings.json` and validates drive-letter anchors on startup and pre-batch runs to avoid stale-drive `[WinError 3]` errors.
11. **Multi-Folder, Recursive & Cross-Folder Duplicate Scanning**: Recursive subfolder scanning, cross-folder reference matching (`0. output`, `0. Translated`), and custom search folders.
12. **Visual Page Rearranger & Cover Editor (`book_editor.py`)**: Drag & drop reordering, multi-select, `⭐ Set as Cover`, `✨ Smooth Upscale 2x`, inbound photo drops, and atomic PDF compilation.
13. **Built-in Comic & Artbook Reader (`reader.py` & `reader.bat`)**: Sumatra-style reader with Western LTR / Manga RTL spreads, spread offset alignment, auto landscape splashes, `O(1)` page dimension lookup, LRU caching, 2-stage zoom, and zoomed canvas panning.
14. **Direct Photoshop & Clip Studio Paint PDF Drag-and-Drop (`dnd_helper.py`)**: Real-time single-page PDF export, OLE `CF_HDROP` drag-out, and one-click launch integration.
15. **Transparent In-Memory Archive Reading**: Reads `.pdf` and image streams directly from `.zip`, `.cbz`, `.7z`, and `.cb7` archives without permanent disk extraction.
16. **Text-to-Speech (TTS) Book Narration (`tts_helper.py`)**: Offline speech synthesis with `pypdfium2` text extraction, OCR bubble fallback (`detect_text_bubbles`), Play/Pause/Stop controls, and `Auto-Flip (TTS)`.
17. **Smooth Edge-Directed Page Upscaling (`upscale_helper.py`)**: 3-tier upscaler (Real-ESRGAN Vulkan CLI, tiled ONNX Runtime with feathered overlap, and OpenCV CIE-LAB bilateral denoise + Anti-Ringing Lanczos-4 + halo-free contour smoothing) with Reader A/B toggle, presets (`2x Smooth`, `2x Crisp`, `4x Ultra`, `Auto-Upscale`), spread upscaling, and background pre-upscaling.
18. **Windows File Association & Context Menu Setup (`register_windows_reader.bat`)**: Admin-free `HKCU` registration for Windows Explorer right-click context menu and "Open With" associations.
19. **Batch Conversion Mode (Separate PDFs vs Combine into 1 PDF)**: Dedicated GUI batch mode selector and CLI support for per-folder PDFs or unified multi-folder PDFs.
20. **Subfolder Preservation Guard**: `delete_source_folder` preserves child subdirectories when cleaning parent folders so queued subfolder jobs are never lost.
21. **Directory Filtering, Separation & Subfolder Structure Preservation**: Sortable `Directory / Subfolder` columns, `📁 Directory Filter` toolbars, `📂 Separate Loose Images into Subfolder...`, `📁 Move Selected...`, and `--preserve-dir-structure`.
22. **Aseprite Image & Page Import (`dnd_helper.py`, `gui.py`, `reader.py`, `book_editor.py`)**: Automatic Aseprite path discovery (Steam libraries across drives, standalone paths, and Registry), safe lossless PNG page/scan export, `Ctrl+Drag` PNG drag-out, and one-click `👾 Aseprite` import across the GUI, Reader, and Visual Book Editor.
23. **64-Bit Stability & Diagnostics Hardening**: Fixed 64-bit `ctypes` `WNDPROC` pointer truncation in `dnd_helper.py`, Python 3 exception closure captures across UI threads, deferred exception hook installation, and automatic `> 10 MB` `logs\error.log` trimming in `start.bat`.
24. **Lock-Free PDF Viewing & Hardened Atomic Saving (`reader.py`, `book_editor.py`)**: On-demand `pypdfium2` handle borrowing (`_borrow_pdf_doc`) with `<FocusIn>` external-modification auto-reload in `reader.py`, paired with Read-Only clearing, transient lock retries, Retry/Save-As lock recovery, and post-save page re-indexing in `book_editor.py`.
25. **Multi-Page Drag Reordering, Cursor Auto-Scroll & Back Cover (`book_editor.py`)**: Added `[🔚 BACK COVER]` badge & `🔚 Set as Back Cover` action, marquee box selection, multi-page drag-and-drop & `◀ Left`/`▶ Right` block movement, and smooth viewport edge auto-scrolling while dragging.
26. **Unified Sprite & Anatomy Studio Integration (`gui.py` + `D:\Books\Sprites\sprite_anatomy_studio.py`)**: Integrated 1-click toolbar & context-menu launch into the companion 3-tab Sprite & Anatomy Studio (Anatomy/Sprite Photo Splitter with border-flood BG removal & grid slicing, Sprite Sheet `.PNG`/`.JSON` + 300 DPI PDF Builder, and Weapons Fighter / 3D Loomis Head Generators).
27. **Universal Game Gallery, Sprite & Archive Ripper (`capcom_arc_extractor.py`, `capcom_extractor.bat`, `gui.py`)**: Pure-Python, read-only multi-format game extractor & live previewer supporting Capcom `.arc`/`.tex` (*CFC 1 & 2*, *MvC*, *UMvC3*), Digital Eclipse `.mbundle`/`bplist00` (*Street Fighter 30th Anniversary Collection*), DirectX `DX10` `.dds` (*SHINOBI: Art of Vengeance* 7016×2480 Digital Artbook), Unity `UnityFS` `.bundle`/`.assets` (*NINJA GAIDEN: Ragebound*, *SHINOBI*), Dimps `#EMB`/`#EMZ` (*SSFIV: AE*), Godot `.pck`, and universal embedded `PNG`/`DDS`/`WEBP` signature carving with 1-click PNG + 300 DPI Artbook PDF export.
28. **Unified Top-Tabbed Studio UI & Zero-Install Windows Native OCR + Ollama Translator (`gui.py`, `translator.py`, `reader.py`, `book_editor.py`, `capcom_arc_extractor.py`)**: Redesigned `gui.py` with 7 top-level program tabs (`📚 PDF Converter`, `🌐 Translator`, `📖 Comic Reader`, `✏️ Page Editor`, `🕹️ Game Gallery Ripper`, `🧹 Duplicate Cleaner`, `🧩 Sprite & Art Apps`), embeddable panels (`ComicReaderPanel`, `BookEditorPanel`, embedded Ripper & Duplicate Manager), collapsible Activity Log drawer, persistent Windows 10/11 WinRT Native OCR bridge (`ja`, `en-US`, `fr-FR`) with speech-bubble clustering, batched Google Translate, and auto-discovered local Ollama LLM translation (`qwen3:8b`, `llama3.1:8b`, etc.) with live side-by-side page scanlation preview.
29. **Cross-PDF Page Move/Copy, Desktop PNG Drag-Copy & Lossless PNG Photo-App Output (`dnd_helper.py`, `book_editor.py`, `reader.py`, `gui.py`, `capcom_arc_extractor.py`)**: Clicking `✏️ Edit Pages` on two PDFs automatically opens both side-by-side in Split View (with `💾 Save Both PDFs` and auto-tiling for floating `BookEditorWindow`s); dragging pages between two edited PDFs **Moves** them by default (`✂️ PDF⇄PDF: Move`, `Ctrl+Drag` or toggle to Copy); dragging pages out onto the **Windows Desktop** (or right-clicking `🖥️ Copy to Desktop (PNG)`) **Copies** lossless 300 DPI `.png` files via native 64-bit `SHCreateDataObject` + `SHDoDragDrop` (`DROPEFFECT_COPY`); and all **Adobe Photoshop**, **Clip Studio Paint**, and **Aseprite** exports/drag-outs output lossless 300 DPI `.png` files.
30. **Duplicate Cleaner App-File Safety, Nested/`.jp2`/`.tif` Folder Reader Support & Clean Error Logging (`folder_to_pdf.py`, `reader.py`, `book_editor.py`, `gui.py`, `tts_helper.py`, `requirements.txt`)**: Added `is_protected_app_file(...)` guards in `find_all_duplicates(...)` and `safe_delete_path(...)` so studio source/memory/config files (`AGENTS.md`, `GEMINI.md`, `.py`, `.bat`, `logs/`) are never flagged or deleted; added `.tif`/`.jp2` support, recursive subfolder scan fallback, and `winfo_exists()` empty-folder destruction guards for embedded `ComicReaderPanel` and `BookEditorPanel`; added pure-Python `py7zr` `.7z`/`.cb7` extraction & `CREATE_NO_WINDOW` in `extract_archive_images(...)`; added explicit `try...finally` `pypdfium2` textpage closure in `tts_helper.py`; quieted benign `img2pdf` `/SMask` stderr warnings; and added `pywin32` to `requirements.txt`.
31. **Sequenced Character Move Sprite Sheet Builder, Master Character Sheet, Stage Separation, Game Access Diagnostics & FModel/vgmstream Integration (`steam_asset_ripper.py`, `gui.py`, `start.bat`, `.gitignore`)**: Added `assemble_sequenced_spritesheets(...)` to auto-group and bottom-center align sequential character animation/move frames into Spriters-Resource-style transparent PNG move strips plus a stacked `<Character>_MASTER_SHEET.png` (`Spritesheets/`), separated `Stages/` backgrounds/skyboxes/3D stage textures, added XACT `.xwb` (`WBND`) & `.xwma`, Digital Eclipse `.mbundle`, and Unity `.bundle` `FSB5` audio extractors plus extensionless PNG/audio magic-header sniffing, fixed `py7zr` 1.1.4 `.extract()` and `make_pdf` output path handling, added per-game `analyze_game_access(...)` diagnostics, integrated `tools\vgmstream\vgmstream-cli.exe` (auto-converting `.wem`/`.fsb`/`.hca`/`.adx`/`.xwma` -> `.wav` by default) and `tools\FModel\FModel.exe` (1-click `🔓 Launch FModel (UE4/UE5)` button), and redesigned `SteamLibraryRipperPanel` to mirror `CapcomArcExtractorWindow`.
