# Artbook & Comic PDF Converter - Project Memory & Agent Guidelines

## 1. Project Overview & Scope
- **Repository**: [TH3BACKLOG/Artbook-Comic-PDF-Converter](https://github.com/TH3BACKLOG/Artbook-Comic-PDF-Converter)
- **Local Directory**: `C:\Users\mwlab\Desktop\Books\0. Artbook-Comic-PDF-Converter`
- **Parent Library Workspace**: `C:\Users\mwlab\Desktop\Books`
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
- **Interactive Treeview Column Sorting**: All table columns (Name, Content/Pages, Status, Size) are sortable ascending/descending by clicking any column header. Clicking "Status" groups "Ready" books at the top.
- **Persistent Settings**: Automatically loads and saves user preferences to `settings.json` (theme, quality, DPI, overwrite, deletion preferences, directories, translation modes, and duplicate filters).
- **Dedicated Duplicate Manager (`DuplicateManagerWindow`)**: Modal dialog for deep multi-folder, recursive, and cross-folder duplicate scanning and safe Recycle Bin deletion.
- **Dynamic Action Button**: Automatically shifts between `🚀 Convert Selected Folders & CBRs to PDF` and `🌐 Translate Selected PDF Files` / `✨ Convert to 300 DPI PDF` based on active tab.
- **Dual Progress Bars**: Real-time per-page status (Current Item) and multi-item batch status (Overall Batch).
- **DPI Presets**: 200 DPI (Default / crisp & fast), 300 DPI (Ultra Sharp), 150 DPI (Compact).
- **Logging Hooks**: `sys.excepthook` and `threading.excepthook` intercept uncaught exceptions, log full tracebacks to `logs\error.log`, and present friendly UI alert dialogs.
- **Activity Log**: Appends operational events to `logs\activity.log`.

### `folder_to_pdf.py` (CLI & Core Logic)
- `find_image_folders(...)`: Discovers folders with valid image files.
- `find_comic_archives(...)`: Discovers `.cbr`, `.cbz`, `.rar`, `.7z` comic book archives.
- `find_pdf_files(...)`: Discovers existing PDFs, ignoring `[English Translated]` files.
- `convert_folder_to_pdf(...)`: Natural alphanumeric sorting, Pillow image optimization, RGB conversion, and PDF compilation.
- `convert_cbr_to_pdf(...)`: Comic archive extraction and conversion.
- `convert_pdf_to_high_dpi(...)`: 300 DPI re-rendering using `pypdfium2` and direct stream assembly via `img2pdf`.
- `find_all_duplicates(...)`: Scans directories and subfolders for superseded 300 DPI files, converted archives, converted folders, and exact SHA-256 binary duplicates, with cross-folder reference matching.
- `safe_delete_path(...)`: Protects root, workspace, and system directories, routing deleted files to the Windows Recycle Bin via `send2trash`.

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
