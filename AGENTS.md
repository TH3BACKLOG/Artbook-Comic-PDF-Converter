# Artbook & Comic PDF Converter - Project Memory & Agent Guidelines

## 1. Project Overview & Scope
- **Repository**: [TH3BACKLOG/Artbook-Comic-PDF-Converter](https://github.com/TH3BACKLOG/Artbook-Comic-PDF-Converter)
- **Local Directory**: `D:\Books\0. Artbook-Comic-PDF-Converter`
- **Parent Library Workspace**: `D:\Books`
- **Primary Function**:
  1. Batch convert image scan folders (JPG, PNG, WEBP, etc.) and comic book archives (`.cbr`, `.cbz`, `.rar`, `.7z`) into high-quality, perfectly paginated artbook/comic PDFs.
  2. Directly translate existing PDF artbooks/comics (Japanese/raw foreign scans) into English without requiring manual image extraction.
  3. Re-render existing lower-resolution PDFs into crisp 300 DPI high-detail documents via high-speed `img2pdf` stream assembly.
  4. Detect and safely clean up duplicate and redundant files across folders with Windows Recycle Bin recovery (`send2trash`).
  5. Optional translation engine: Speech bubble detection via OCR / Vision models, in-place text replacement/typesetting, and companion reading guides (`.md` / `.txt`).

---

## 2. Environment & System Specifics
- **OS**: Windows 10/11 64-bit
- **Python Executable**: `C:\Python314\python.exe` (Python 3.14.5)
- **CRITICAL WindowsApps Warning**:
  - `C:\Users\mwlab\AppData\Local\Microsoft\WindowsApps\python.exe` is a Microsoft Store alias stub that fails with `Access is denied.`
  - Always invoke `C:\Python314\python.exe` directly or use `py -3` in scripts, batch files, and commands.
- **Installed Dependencies**:
  - `pillow>=10.0.0` (v12.3.0 installed) with `Image.MAX_IMAGE_PIXELS = None`
  - `pypdfium2>=4.0.0` (v5.15.2 installed)
  - `img2pdf>=0.6.0` (v0.6.3 installed - fast direct JPEG/PNG stream packaging into PDF)
  - `send2trash>=2.0.0` (v2.2.0 installed - Windows Recycle Bin safe disposal)
  - `windnd>=1.0.0` (v1.0.7 installed - 64-bit Windows drag-and-drop subclassing)
  - `py7zr>=1.1.4` (v1.1.4 installed - 7-Zip in-memory extraction)
  - `onnxruntime>=1.32.0` (v1.32.0 installed - deep learning super-resolution)
  - `pyttsx3>=2.99` (v2.99 installed - offline speech synthesis)
  - Optional OCR/Vision: `easyocr` (PyTorch-based) or local Ollama vision models (e.g. `llama3.2-vision`, `minicpm-v`).

---

## 3. Architecture & File Breakdown

### `start.bat` (Interactive Launcher)
- Primary entry point for GUI.
- Uses explicit label jumping (`goto :FOUND_PYTHON`, `:LAUNCH_GUI`) to prevent CMD variable expansion syntax bugs.
- Bypasses WindowsApps stub by probing `C:\Python314\python.exe`, `py -3`, `py`, then system paths.
- Automatically initializes `logs\` directory.
- Logs launches to `logs\startup.log` and captures non-zero exit codes into `logs\error.log`.
- Pauses on failure so terminal errors remain visible to the user.

### `convert_folders_to_pdf.bat` (Quick Converter)
- Runs `folder_to_pdf.py` in interactive mode.
- Probes Python similarly to `start.bat`.

### `gui.py` (Desktop GUI)
- Built with Tkinter and ttk with full dynamic Dark Mode (`🌙 Dark Mode`) and Light Mode (`☀️ Light Mode`) switching.
- **Dual-Tab Notebook**:
  - `📁 Folders & Comic Archives (CBR/CBZ)`: Discovers image folders and comic archives, displays content counts, and compiles them to PDFs.
  - `📄 Existing PDF Files`: Discovers raw `.pdf` files in the library (excluding already translated companions) with an `➕ Add PDF File(s)...` manual picker.
- **Interactive Treeview Column Sorting**: All table columns (Name, Directory/Subfolder, Content/Pages, Status, Size) are sortable ascending/descending by clicking any column header. Clicking "Status" groups "Ready" books at the top.
- **Directory Filtering & File/Folder Separation**:
  - Top `📁 Directory Filter` toolbar on both Folders and PDFs tabs (`All Directories (N)` + discovered relative subfolders) with `Clear`, `☑ Select Directory`, and `📁 Move Selected...` buttons.
  - Right-click context menu & toolbar actions to isolate loose scan images into a subfolder (`📂 Separate N Loose Images into Subfolder...`) or move selected folders/files into categorized directories (`📁 Move Selected to Subfolder...`).
  - `📁 Preserve subfolder directory structure in custom output` toggle mirrors relative subfolder hierarchies inside custom output directories.
- **Persistent Settings**: Automatically loads and saves user preferences to `settings.json` (theme, quality, DPI, overwrite, deletion preferences, directories, translation modes, and duplicate filters).
- **Dedicated Duplicate Manager (`DuplicateManagerWindow`)**: Modal dialog for deep multi-folder, recursive, and cross-folder duplicate scanning and safe Recycle Bin deletion.
- **Dynamic Action Button & Batch Modes**: Toggle between `Separate PDFs (One PDF per folder - Default)` and `Combine into 1 PDF (Merge all selected folders)`. Shifts action button label and displays name customization dialogs.
- **Context Menu & Selection Safeguards**: Right-click context menu preserves multi-item selection sets and performs file-existence validation before launching Windows Explorer / Reader.
- **Dual Progress Bars**: Real-time per-page status (Current Item) and multi-item batch status (Overall Batch).
- **DPI Presets**: 200 DPI (Default / crisp & fast), 300 DPI (Ultra Sharp), 150 DPI (Compact).
- **Logging Hooks**: `sys.excepthook` and `threading.excepthook` intercept uncaught exceptions, log full tracebacks to `logs\error.log`, and present friendly UI alert dialogs.
- **Activity Log**: Appends operational events to `logs\activity.log`.
- **Windows Reader Setup**: Top-bar button to register `reader.bat` with Windows Explorer context menus and default file associations.

### `folder_to_pdf.py` (CLI & Core Logic)
- `find_image_folders(...)`: Discovers folders with valid image files.
- `find_comic_archives(...)`: Discovers `.cbr`, `.cbz`, `.rar`, `.7z` comic book archives.
- `find_pdf_files(...)`: Discovers existing PDFs, ignoring `[English Translated]` files.
- `convert_folder_to_pdf(...)`: Natural alphanumeric sorting, Pillow image optimization, RGB conversion, and PDF compilation.
- `convert_multiple_folders_to_single_pdf(...)`: Multi-folder merging into a single unified PDF with natural sorting and `img2pdf` stream packaging.
- `delete_source_folder(...)`: Subfolder preservation guard that checks `iterdir()` for subdirectories; deletes only converted images if subfolders exist to protect queued child jobs.
- `convert_cbr_to_pdf(...)`: Comic archive extraction and conversion.
- `convert_pdf_to_high_dpi(...)`: 300 DPI re-rendering using `pypdfium2` and direct stream assembly via `img2pdf`.
- `find_all_duplicates(...)`: Scans directories and subfolders for superseded 300 DPI files, converted archives, converted folders, and exact SHA-256 binary duplicates, with cross-folder reference matching.
- `safe_delete_path(...)`: Protects root, workspace, and system directories, routing deleted files to the Windows Recycle Bin via `send2trash`.
- `resolve_output_dir(...)`: Resolves destination directory for batch conversions, optionally mirroring relative subfolder structures (`--preserve-dir-structure`).

### `translator.py` (Translation Engine)
- **PDF Translation Pipeline**:
  - `get_pdf_page_count(pdf_path: Path) -> int`
  - `render_pdf_page_to_image(doc_or_path, page_idx, dpi=200) -> Image.Image`: High-speed memory rendering via `pypdfium2`.
  - `translate_pdf_file(...)`: Renders pages on demand, streams intermediate typeset images to `tempfile.TemporaryDirectory` (flat memory footprint), and outputs `<Book_Title> [English Translated].pdf` and/or companion guides.
- **Image Translation Pipeline**:
  - `translate_and_typeset_image(...)` & `translate_page(...)`: Accepts file paths (`Path`, `str`) or in-memory `PIL.Image.Image` objects directly.
  - OCR detection via EasyOCR or Ollama bounding box prompts.
  - In-place white-out bubble cleaning and centered autowrapped English typesetting with dynamic font scaling.

### `settings.json` (User Configuration)
- Automatically persists all user selections, quality presets, DPI, deletion settings, output directory paths, translation settings, and duplicate search configurations.

### `book_editor.py` (Visual Page Rearranger & Book Editor)
- Visual gallery of page thumbnails with `[★ COVER]` badge.
- Drag & drop reordering of pages directly within the grid.
- `⭐ Set as Cover (Move to First)` button: instantly sets any page as the cover.
- Inbound Windows Drag & Drop: Drag photos (JPG, PNG, WEBP, etc.) from Windows File Explorer directly onto the grid to insert them into the PDF.
- Photoshop & Clip Studio export: Drag pages out or click `🎨 Open Page in Photoshop (PDF)` to export standalone single-page PDFs.
- Lossless compilation & saving using `pypdfium2` and `img2pdf`.

### `reader.py` & `reader.bat` (Built-in Comic & Artbook Reader)
- Lightweight, high-speed reader (Sumatra PDF alternative) powered by `pypdfium2` and Pillow.
- Single page & double-page spread modes (Western Left-to-Right and Manga Right-to-Left).
- **Spread Alignment & Offset Controls**: 1-click toolbar button (`★ Cover Alone`, `📖 1-2 Paired`, `📘 Cover + Back`) and hotkey (`C` / `O`) to shift facing-page pairings if a book scan has an inside cover or doesn't count the front/back cover.
- **Auto Landscape Splashes**: Automatically detects wide 2-page panorama scans (`width > height * 1.15`) and displays them standalone so subsequent facing pages never drift out of alignment.
- Zoom presets: Fit Window, Fit Width, Fit Height, 100%, and mouse-wheel zoom.
- Interactive navigation: Arrow keys, Page Up/Down, bottom scrub slider, and thumbnail drawer.
- Outbound Photoshop PDF drag-and-drop: Drag the page canvas to drop the page into Photoshop.
- Standalone execution: Run directly from command line, double-click, or `reader.bat <path_to_book>`.
- Transparent in-memory archive reading: Reads `.pdf` documents directly from inside `.zip`, `.cbz`, `.7z`, and `.cb7` archives without permanent disk decompression.

### `register_windows_reader.bat` & `unregister_windows_reader.bat`
- Windows context menu and "Open With" registration without requiring administrator privileges (`HKCU`).
- Registers `📖 Open in Artbook & Comic Reader` on `.pdf`, `.cbz`, `.cbr`, `.7z`, and `.zip` files.
- Registers `reader.bat` in Windows application table for 1-click "Always use this app to open .pdf files".

### `tts_helper.py` (Text-to-Speech Engine)
- Background thread speech synthesis via Windows `System.Speech.Synthesis` with Play/Pause/Stop.
- Automatic textpage extraction via `pypdfium2` and fallback OCR for speech bubbles.
- `Auto-Flip (TTS)` automatically advances to the next page when narration finishes.

### `upscale_helper.py` (AI Page Upscaler & Enhancer)
- Restores blurry or low-resolution comic pages and line-art.
- High-fidelity Lanczos resampling + edge-preserving unsharp mask + micro-contrast line-art darkening.
- Integration hook for ONNX Runtime (`models/`) and standalone `realesrgan-ncnn-vulkan`.

### `dnd_helper.py` (Windows Drag & Drop & App Integration)
- Window subclassing and `WM_DROPFILES` hook via `ctypes` and `win32gui` for receiving photo drops.
- Windows OLE `DoDragDrop` implementation for exporting pages via `CF_HDROP`.
- Auto-detection and direct launch for Adobe Photoshop 2025 and Clip Studio Paint.
- Single-page PDF conversion and caching for Photoshop compatibility.

### `logs/` (Diagnostics)
- `startup.log`: Timestamped launches from `start.bat`.
- `activity.log`: Application events from GUI sessions.
- `error.log`: Detailed tracebacks from application crashes or batch failures.

---

## 4. Key Conventions & Rules
1. **Preserve Raw Assets**: Never delete or overwrite raw scans or un-translated original PDFs by default. All deletions must be explicit, opt-in, confirmed with dialogs, and route to the Windows Recycle Bin by default. Always create new PDFs or output translated companion files (`<Title> [English Translated].pdf`).
2. **Memory Safety & Stream Packaging**: Do NOT load entire high-resolution artbook PDFs into RAM simultaneously. Always stream rendered pages using `tempfile.TemporaryDirectory` with `ignore_cleanup_errors=True` and use `img2pdf` direct JPEG stream wrapping.
3. **Windows File Locks**: Always wrap opened PIL Image objects in explicit `try...finally` blocks to guarantee handles are closed before temporary directory disposal.
4. **Logging**: All tool operations, startup diagnostics, and errors are logged under `0. Artbook-Comic-PDF-Converter\logs\`.
5. **Repository Cleanliness**: The root `Books` directory is a media library. Only `0. Artbook-Comic-PDF-Converter` is tracked in git. Never commit binary `.pdf`, image folders, or `.log` files to the repository.

---

## 5. Core Features Implemented
1. **Process Cancellation**: Enable cancelling an in-progress conversion or translation batch at any point via a Cancel/Stop button in GUI and graceful signal in CLI, cleanly disposing of temporary working files.
2. **Post-Conversion Folder Deletion**: Added an explicit opt-in setting (with confirmation dialog) allowing the user to delete raw scan folders once their PDF has been verified and successfully compiled.
3. **Duplicate / Already-Converted Detection & Notifications**: If a destination directory already contains a converted PDF for a given book/folder, triggers a user prompt to offer overwrite, skip, or cancel options.
4. **Comic Book Archive Conversion (`.cbr`, `.cbz`, `.rar`, `.7z`)**: Convert `.cbr` and other comic book archive files directly into pristine PDFs, with automatic 7-Zip/UnRAR detection and corrupt/truncated file resiliency.
5. **300 DPI High-Resolution PDF Re-Rendering**: Convert existing lower-quality PDFs into crisp 300 DPI high-resolution PDFs via `pypdfium2` and `img2pdf` stream assembly with one click or CLI flag.
6. **300 DPI Pre-Detection & User Notification**: Automatically calculates embedded scan DPI from page bounding boxes and checks filename tags (`[300 DPI]`) to detect if a PDF is already in 300 DPI, prompting the user with Skip/Overwrite/Cancel options and preventing redundant conversions.
7. **Duplicate & Redundant File Detection and Safe Deletion**: Detects lower-res PDFs superseded by `[300 DPI]` versions, comic archives already converted to PDF, converted scan folders, and exact binary duplicates. Features an interactive GUI Duplicate Manager (`🧹 Find & Delete Duplicates...`), Windows Recycle Bin safe disposal (`send2trash`), direct right-click treeview deletion, and post-conversion original PDF auto-deletion (`--delete-source-pdf`).
8. **Dark Mode Overlay & Theme Switching**: Added a complete modern Dark Mode and Light Mode overlay toggleable via top bar button (`🌙 Dark Mode` / `☀️ Light Mode`). Styles all frames, labelframes, notebook tabs, treeviews, entry inputs, comboboxes, progress bars, and modals.
9. **Interactive Treeview Column Sorting**: All table columns (Folders, PDFs, and Duplicate Manager) are sortable ascending/descending by clicking any column header. Clicking "Status" groups "Ready" books at the top, Content/Pages sort numerically, and File Size sorts by exact byte size.
10. **Persistent Settings**: User configurations (Dark/Light mode, quality presets, DPI, overwrite, deletion preferences, output folder paths, translation options, and duplicate search filters) are automatically saved to `settings.json` and restored across sessions.
11. **Multi-Folder, Recursive & Cross-Folder Duplicate Scanning**: Duplicate deletion searches across other folders, supports deep recursive subfolder scanning (`☑ Search Subfolders Recursively`), cross-folder reference matching (`☑ Cross-Folder Matching` including `0. output` and `0. Translated`), and user-added custom search folders (`➕ Add Other Folder...`).
12. **Visual Page Rearranger & Cover Editor (`book_editor.py`)**: Drag & drop reordering, "Set as Cover (Move to First)" button, rotating, deleting, and dropping external photos (JPG, PNG, WEBP) directly from Windows Explorer into existing PDFs with instant compilation.
13. **Built-in Comic & Artbook Reader (`reader.py` & `reader.bat`)**: Sumatra-style dedicated reader supporting single/double page spreads (Western LTR and Manga RTL), fullscreen mode, smooth zooming, scrub bar, and collapsible thumbnail drawer.
14. **Direct Photoshop & Clip Studio Paint PDF Drag-and-Drop (`dnd_helper.py`)**: Real-time export of individual pages into standalone PDFs, enabling direct drag-and-drop into Photoshop and Clip Studio Paint, plus one-click launch integration.
15. **Transparent In-Memory Archive Reading**: Reads `.pdf` files directly from inside `.zip`, `.cbz`, `.7z`, and `.cb7` files without permanent disk extraction, saving disk space.
16. **Text-to-Speech (TTS) Book Narration (`tts_helper.py`)**: Offline speech synthesis with page text extraction, speech bubble support, play/pause controls, and automatic page flipping.
17. **AI Page Upscaling & Line-Art Enhancement (`upscale_helper.py`)**: Real-time sharpening, denoising, and 2x/4x super-resolution for blurry pages.
18. **Windows File Association & Context Menu Setup (`register_windows_reader.bat`)**: One-click registration for Windows Explorer right-click context menu and "Always use this app to open .pdf files".
19. **Batch Conversion Mode (Separate PDFs vs Combine into 1 PDF)**: Added dedicated mode selection in GUI (`Separate PDFs (One PDF per folder - Default)` vs `Combine into 1 PDF (Merge all selected folders)`), dynamic action button updates, and right-click context menu options.
20. **Subfolder Preservation Guard**: `delete_source_folder` strictly inspects folders for subdirectories, removing only direct image files and preserving child folders so parent folder conversion never deletes queued subfolders. Fixed thumbnail drawer `UnboundLocalError` in `reader.py`.
21. **Directory Filtering, Separation & Subfolder Structure Preservation**: Added `Directory / Subfolder` sortable columns and `📁 Directory Filter` toolbars (`Clear`, `☑ Select Directory`, `📁 Move Selected...`) on both Folders and PDFs tabs, right-click `📂 Separate Loose Images into Subfolder...` and `📁 Move Selected to Subfolder...` organizers, and `📁 Preserve subfolder directory structure in custom output` (`--preserve-dir-structure` in CLI).
22. **Smooth Edge-Directed Page Upscaling & Responsive Reader Zoom/Pan**: Upgraded `upscale_helper.py` with CIE-LAB pre-upscale bilateral chroma/noise cleanup, progressive Lanczos-4 scaling, anti-aliased contour smoothing, neighborhood-clamped halo-free sharpening, and tiled ONNX super-resolution; added LRU page caching, debounced 2-stage zoom/resize, zoomed canvas panning, spread upscaling, and `Auto-Upscale` in `reader.py`.
23. **Aseprite Image & Page Import (`dnd_helper.py`, `gui.py`, `reader.py`, `book_editor.py`)**: Automatic Aseprite detection (Steam libraries across drives, standalone paths, and Windows Registry), safe lossless PNG page/scan export, and one-click `👾 Aseprite` import across the main GUI, Comic Reader, and Visual Book Editor.
