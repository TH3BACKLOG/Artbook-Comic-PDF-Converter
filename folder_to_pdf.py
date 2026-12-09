#!/usr/bin/env python3
"""
Folder to High-Quality PDF Converter
Converts folders of images into high-quality PDFs named after the folder.
Supports Drag-and-Drop, CLI arguments, Interactive mode, and Real-time Progress Tracking.
"""

import os
import sys
import re
import time
import shutil
import logging
import hashlib
import threading
import argparse
from pathlib import Path
from collections import defaultdict
from PIL import Image, ImageOps

# Disable decompression bomb limits for large scans / foldouts
Image.MAX_IMAGE_PIXELS = None

APP_ROOT_DIR = Path(__file__).resolve().parent
EXCLUDED_SCAN_DIRS = {"__MACOSX", "__pycache__", "logs"}
PROTECTED_APP_FILENAMES = {
    "agents.md",
    "gemini.md",
    "readme.md",
    "requirements.txt",
    "settings.json",
    ".gitignore",
}
PROTECTED_APP_EXTS = {".py", ".pyw", ".bat", ".cmd", ".ps1"}


def is_protected_app_file(path: Path) -> bool:
    """Returns True if `path` is one of the converter studio's own code, script, config, or log files."""
    try:
        resolved = Path(path).resolve()
    except Exception:
        return False
    if resolved == APP_ROOT_DIR:
        return True
    if APP_ROOT_DIR in resolved.parents:
        rel_parts = resolved.relative_to(APP_ROOT_DIR).parts
        if not rel_parts:
            return True
        top_part = rel_parts[0]
        if top_part.startswith(".") or top_part in ("__pycache__", "logs", "models", "tools"):
            return True
        if len(rel_parts) == 1 and (
            resolved.name.lower() in PROTECTED_APP_FILENAMES
            or resolved.suffix.lower() in PROTECTED_APP_EXTS
        ):
            return True
    return False

# Supported image extensions
IMAGE_EXTENSIONS = {
    '.jpg', '.jpeg', '.png', '.webp', '.bmp', '.tif', '.tiff', '.jp2'
}

# Supported comic archive extensions
ARCHIVE_EXTENSIONS = {
    '.cbr', '.cbz', '.rar', '.zip', '.7z', '.cb7', '.tar', '.cbt'
}

# Optional lossless embedding via img2pdf if installed
try:
    import img2pdf
    logging.getLogger("img2pdf").setLevel(logging.ERROR)
    HAS_IMG2PDF = True
except ImportError:
    HAS_IMG2PDF = False

# Optional safe trash disposal via send2trash
try:
    import send2trash
    HAS_SEND2TRASH = True
except ImportError:
    HAS_SEND2TRASH = False


def print_cli_progress_bar(current: int, total: int, prefix: str = '', suffix: str = '', bar_length: int = 30):
    """
    Renders an ASCII/Unicode progress bar in the terminal:
    e.g. [████████████████░░░░░░░░] 60.0% (18/30) - Scan_018.jpg
    """
    if total <= 0:
        return
    fraction = min(1.0, max(0.0, current / total))
    percent = fraction * 100.0
    filled = int(round(bar_length * fraction))
    bar = '█' * filled + '░' * (bar_length - filled)
    
    # Print with carriage return \r to overwrite line
    sys.stdout.write(f"\r  {prefix}[{bar}] {percent:5.1f}% ({current}/{total}) {suffix}")
    sys.stdout.flush()
    if current >= total:
        sys.stdout.write("\n")
        sys.stdout.flush()


def natural_sort_key(s: str):
    """
    Sort strings containing numbers naturally:
    e.g. ['page1.jpg', 'page2.jpg', 'page10.jpg'] instead of ['page1', 'page10', 'page2'].
    """
    return [int(text) if text.isdigit() else text.lower() for text in re.split(r'(\d+)', str(s))]


def is_valid_image_file(path: Path) -> bool:
    """Check if the file is a supported image and not system/hidden junk or empty 0-byte file."""
    name = path.name
    # Filter out macOS resource forks, hidden files, and Thumbs.db
    if name.startswith('.') or name.startswith('._') or name.lower() == 'thumbs.db':
        return False
    if '__MACOSX' in path.parts:
        return False
    if path.suffix.lower() not in IMAGE_EXTENSIONS:
        return False
    try:
        if path.stat().st_size == 0:
            return False
    except Exception:
        return False
    return True


def get_image_files_in_folder(folder: Path) -> list[Path]:
    """Return all valid image files directly inside the given folder, naturally sorted."""
    if not folder.is_dir():
        return []
    
    images = []
    try:
        for entry in folder.iterdir():
            if entry.is_file() and is_valid_image_file(entry):
                images.append(entry)
    except Exception as e:
        print(f"  [!] Error reading directory '{folder.name}': {e}")
        return []

    images.sort(key=lambda p: natural_sort_key(p.name))
    return images


def find_image_folders(root: Path, recursive: bool = True) -> list[Path]:
    """
    Find directories that directly contain valid image files.
    If recursive=False, only checks immediate subdirectories of root.
    """
    image_folders = []
    
    # Check if root itself has images
    if get_image_files_in_folder(root):
        image_folders.append(root)

    if recursive:
        for dirpath, dirnames, _ in os.walk(root):
            # Skip hidden / macOS / internal cache & log dirs
            dirnames[:] = [d for d in dirnames if not d.startswith('.') and d not in EXCLUDED_SCAN_DIRS]
            p = Path(dirpath)
            if p != root and get_image_files_in_folder(p):
                image_folders.append(p)
    else:
        for item in root.iterdir():
            if item.is_dir() and not item.name.startswith('.') and item.name not in EXCLUDED_SCAN_DIRS:
                if get_image_files_in_folder(item):
                    image_folders.append(item)

    image_folders.sort(key=lambda p: natural_sort_key(p.name))
    return image_folders


def find_pdf_files(root: Path, recursive: bool = True) -> list[Path]:
    """
    Finds PDF files in directory, ignoring already translated companion PDFs.
    """
    pdfs = []
    if not root.is_dir():
        if root.is_file() and root.suffix.lower() == '.pdf':
            return [root]
        return []

    try:
        if recursive:
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if not d.startswith('.') and d not in EXCLUDED_SCAN_DIRS]
                for fn in filenames:
                    if fn.lower().endswith('.pdf'):
                        fl = fn.lower()
                        if "[english translated]" in fl or "[translated]" in fl:
                            continue
                        pdfs.append(Path(dirpath) / fn)
        else:
            for entry in root.iterdir():
                if entry.is_file() and entry.suffix.lower() == '.pdf':
                    fl = entry.name.lower()
                    if "[english translated]" in fl or "[translated]" in fl:
                        continue
                    pdfs.append(entry)
    except Exception:
        pass

    pdfs.sort(key=lambda p: natural_sort_key(p.name))
    return pdfs


def find_comic_archives(root: Path, recursive: bool = True) -> list[Path]:
    """
    Finds CBR, CBZ, and other supported comic archives in directory.
    """
    archives = []
    if not root.is_dir():
        if root.is_file() and root.suffix.lower() in ARCHIVE_EXTENSIONS:
            return [root]
        return []

    try:
        if recursive:
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if not d.startswith('.') and d not in EXCLUDED_SCAN_DIRS]
                for fn in filenames:
                    ext = Path(fn).suffix.lower()
                    if ext in ('.cbr', '.cbz', '.cb7', '.cbt'):
                        archives.append(Path(dirpath) / fn)
        else:
            for entry in root.iterdir():
                if entry.is_file() and entry.suffix.lower() in ('.cbr', '.cbz', '.cb7', '.cbt'):
                    archives.append(entry)
    except Exception:
        pass

    archives.sort(key=lambda p: natural_sort_key(p.name))
    return archives


def find_7z_binary() -> str | None:
    """Locates 7-Zip binary on Windows."""
    candidates = [
        shutil.which("7z"),
        r"C:\Program Files\7-Zip\7z.exe",
        r"C:\Program Files (x86)\7-Zip\7z.exe",
    ]
    for c in candidates:
        if c and Path(c).is_file():
            return str(c)
    return None


def find_unrar_binary() -> str | None:
    """Locates WinRAR unrar binary on Windows."""
    candidates = [
        shutil.which("unrar"),
        r"C:\Program Files\WinRAR\unrar.EXE",
        r"C:\Program Files (x86)\WinRAR\unrar.exe",
    ]
    for c in candidates:
        if c and Path(c).is_file():
            return str(c)
    return None


def extract_archive_images(archive_path: Path, dest_dir: Path) -> list[Path]:
    """
    Extracts all supported images from a CBR, CBZ, RAR, ZIP, or 7Z archive into dest_dir.
    Returns naturally sorted list of extracted image Paths.
    """
    import zipfile
    import tarfile
    import subprocess

    archive_path = Path(archive_path).resolve()
    dest_dir = Path(dest_dir).resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)

    # 1. Try zipfile (for CBZ / ZIP)
    if zipfile.is_zipfile(archive_path):
        try:
            with zipfile.ZipFile(archive_path, 'r') as zf:
                for member in zf.namelist():
                    ext = Path(member).suffix.lower()
                    if ext in IMAGE_EXTENSIONS and not member.startswith(('__MACOSX', '.')):
                        zf.extract(member, dest_dir)
            extracted = [p for p in dest_dir.rglob('*') if p.is_file() and is_valid_image_file(p)]
            if extracted:
                extracted.sort(key=lambda p: natural_sort_key(p.name))
                return extracted
        except Exception:
            pass

    # 2. Try tarfile (for CBT / TAR)
    if tarfile.is_tarfile(archive_path):
        try:
            with tarfile.open(archive_path, 'r:*') as tf:
                for member in tf.getmembers():
                    ext = Path(member.name).suffix.lower()
                    if ext in IMAGE_EXTENSIONS and not member.name.startswith(('__MACOSX', '.')):
                        tf.extract(member, dest_dir)
            extracted = [p for p in dest_dir.rglob('*') if p.is_file() and is_valid_image_file(p)]
            if extracted:
                extracted.sort(key=lambda p: natural_sort_key(p.name))
                return extracted
        except Exception:
            pass

    # 2b. Try pure-Python py7zr (for 7Z / CB7)
    if archive_path.suffix.lower() in ('.7z', '.cb7'):
        try:
            import py7zr
            with py7zr.SevenZipFile(archive_path, mode='r') as sz:
                targets = [
                    n for n in sz.getnames()
                    if Path(n).suffix.lower() in IMAGE_EXTENSIONS and not Path(n).name.startswith(('._', '.'))
                ]
                if targets:
                    sz.extract(path=dest_dir, targets=targets)
            extracted = [p for p in dest_dir.rglob('*') if p.is_file() and is_valid_image_file(p)]
            if extracted:
                extracted.sort(key=lambda p: natural_sort_key(p.name))
                return extracted
        except Exception:
            pass

    no_win_flag = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    # 3. Try 7-Zip (handles CBR/RAR, 7Z, CBZ, etc.)
    seven_z = find_7z_binary()
    if seven_z:
        try:
            cmd = [seven_z, "e", "-y", f"-o{dest_dir}", str(archive_path)]
            subprocess.run(cmd, capture_output=True, check=False, creationflags=no_win_flag)
            extracted = [p for p in dest_dir.iterdir() if p.is_file() and is_valid_image_file(p)]
            if extracted:
                extracted.sort(key=lambda p: natural_sort_key(p.name))
                return extracted
        except Exception:
            pass

    # 4. Fallback to WinRAR unrar if available
    unrar = find_unrar_binary()
    if unrar:
        try:
            cmd = [unrar, "e", "-y", str(archive_path), str(dest_dir) + "\\"]
            subprocess.run(cmd, capture_output=True, check=False, creationflags=no_win_flag)
            extracted = [p for p in dest_dir.iterdir() if p.is_file() and is_valid_image_file(p)]
            if extracted:
                extracted.sort(key=lambda p: natural_sort_key(p.name))
                return extracted
        except Exception:
            pass

    extracted = [p for p in dest_dir.rglob('*') if p.is_file() and is_valid_image_file(p)]
    extracted.sort(key=lambda p: natural_sort_key(p.name))
    return extracted


def format_size(num_bytes: int) -> str:
    """Format bytes into human-readable string."""
    for unit in ['B', 'KB', 'MB', 'GB']:
        if num_bytes < 1024.0:
            return f"{num_bytes:.2f} {unit}"
        num_bytes /= 1024.0
    return f"{num_bytes:.2f} TB"


def prepare_pillow_image(image_path: Path) -> Image.Image | None:
    """
    Opens an image, corrects EXIF orientation, and ensures compatibility with PDF.
    Transparent images (RGBA / P) are composited onto a pure white background.
    Always closes the underlying file handle immediately to prevent Windows file locks.
    Returns None if the image file is corrupt or unreadable.
    """
    try:
        with Image.open(image_path) as raw_img:
            raw_img.load()
            try:
                img = ImageOps.exif_transpose(raw_img)
            except Exception:
                img = raw_img.copy()
            if img is raw_img:
                img = raw_img.copy()

        # Handle color channels
        if img.mode in ('RGBA', 'LA') or (img.mode == 'P' and 'transparency' in img.info):
            rgba = img.convert('RGBA')
            bg = Image.new('RGB', rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.split()[3])
            rgba.close()
            img.close()
            return bg
        elif img.mode != 'RGB':
            rgb = img.convert('RGB')
            img.close()
            return rgb

        return img
    except Exception as e:
        print(f"  [!] Skipping unreadable/corrupt image '{image_path.name}': {e}")
        return None


def verify_pdf(pdf_path: Path, expected_pages: int | None = None) -> bool:
    """
    Verifies that a generated PDF file exists, is non-empty, and can be read/parsed.
    Optionally verifies that the document contains exactly `expected_pages`.
    """
    if not pdf_path or not pdf_path.exists() or pdf_path.stat().st_size == 0:
        return False

    # Attempt verification via pypdfium2 if available
    try:
        import pypdfium2 as pdfium
        doc = pdfium.PdfDocument(str(pdf_path))
        page_count = len(doc)
        doc.close()
        if expected_pages is not None and page_count != expected_pages:
            return False
        return page_count > 0
    except ImportError:
        pass
    except Exception:
        return False

    # Fallback verification via Pillow
    try:
        with Image.open(pdf_path) as im:
            n_frames = getattr(im, "n_frames", 1)
            if expected_pages is not None and n_frames != expected_pages:
                return False
            return n_frames > 0
    except Exception:
        return False


def get_pdf_estimated_dpi(pdf_path: Path, sample_pages: int = 3) -> int | None:
    """
    Estimates the effective DPI / PPI resolution of embedded full-page scans in a PDF.
    Returns estimated DPI (e.g. 100, 150, 200, 300) or None if indeterminate.
    """
    try:
        import pypdfium2 as pdfium
        doc = pdfium.PdfDocument(str(pdf_path))
        num_pages = len(doc)
        if num_pages == 0:
            doc.close()
            return None

        dpis = []
        check_count = min(sample_pages, num_pages)
        for i in range(check_count):
            page = doc[i]
            pw, ph = page.get_size()
            for obj in page.get_objects():
                if getattr(obj, 'type', None) == 3:  # FPDF_PAGEOBJ_IMAGE
                    try:
                        bounds = obj.get_bounds()
                        px = obj.get_px_size()
                        w_pt = bounds[2] - bounds[0]
                        h_pt = bounds[3] - bounds[1]
                        # If image occupies significant portion of page (>= 60%)
                        if w_pt > 0 and h_pt > 0 and px and (w_pt * h_pt) >= (0.6 * pw * ph):
                            dpi_x = (px[0] / w_pt) * 72.0
                            dpi_y = (px[1] / h_pt) * 72.0
                            dpis.append(max(dpi_x, dpi_y))
                    except Exception:
                        pass
        doc.close()
        if dpis:
            return round(sum(dpis) / len(dpis))
    except Exception:
        pass
    return None


def is_pdf_already_300_dpi(pdf_path: Path, threshold_dpi: int = 295) -> tuple[bool, str]:
    """
    Checks if a PDF is already 300 DPI or higher based on filename tag or embedded resolution.
    Returns (is_already_300, reason_description).
    """
    pdf_path = Path(pdf_path)

    # 1. Filename tag check
    if re.search(r'\[300\s*dpi\]', pdf_path.stem, re.IGNORECASE):
        return True, "Filename indicates [300 DPI]"

    # 2. Inherent image resolution check
    est_dpi = get_pdf_estimated_dpi(pdf_path)
    if est_dpi and est_dpi >= threshold_dpi:
        return True, f"Document images are already {est_dpi} DPI"

    return False, f"{est_dpi} DPI" if est_dpi else "Standard resolution"


def _windows_recycle_bin_fallback(resolved: Path) -> bool:
    """Native Windows SHFileOperationW Recycle Bin fallback if send2trash is unavailable."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        class SHFILEOPSTRUCTW(ctypes.Structure):
            _fields_ = [
                ("hwnd", wintypes.HWND),
                ("wFunc", wintypes.UINT),
                ("pFrom", wintypes.LPCWSTR),
                ("pTo", wintypes.LPCWSTR),
                ("fFlags", wintypes.WORD),
                ("fAnyOperationsAborted", wintypes.BOOL),
                ("hNameMappings", ctypes.c_void_p),
                ("lpszProgressTitle", wintypes.LPCWSTR),
            ]

        FO_DELETE = 0x0003
        FOF_SILENT = 0x0004
        FOF_NOCONFIRMATION = 0x0010
        FOF_ALLOWUNDO = 0x0040
        FOF_NOERRORUI = 0x0400

        op = SHFILEOPSTRUCTW()
        op.hwnd = None
        op.wFunc = FO_DELETE
        op.pFrom = str(resolved) + "\0\0"
        op.pTo = None
        op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_NOERRORUI | FOF_SILENT
        res = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
        return res == 0 and not op.fAnyOperationsAborted
    except Exception:
        return False


def safe_delete_path(target: Path, to_trash: bool = True) -> tuple[bool, str]:
    """
    Safely deletes a file or directory with built-in safety guards.
    Sends to Windows Recycle Bin if `to_trash=True` (via `send2trash` or native Windows Shell API),
    and only permanently deletes when `to_trash=False` is explicitly requested.
    Returns (success: bool, message: str).
    """
    try:
        resolved = Path(target).resolve()
        if not resolved.exists():
            return False, f"File or folder does not exist: {target}"

        # Safety guards: Never delete system, drive root, or protected workspace folders
        protected_names = {
            "Books", "0. Books", "0. Artbook-Comic-PDF-Converter", "0. Needs Conversion",
            "0. output", "0. Translated", "Windows", "Program Files", "System32",
            "Desktop", "Documents", "Downloads"
        }
        if (
            resolved == resolved.parent
            or resolved.name in protected_names
            or resolved.name.startswith(".git")
            or is_protected_app_file(resolved)
        ):
            return False, f"Safety guard prevented deletion of protected target: {resolved.name}"

        # Recycle bin mode (never silently permanently delete when to_trash=True)
        if to_trash:
            if HAS_SEND2TRASH:
                send2trash.send2trash(str(resolved))
                return True, f"Moved to Recycle Bin: {resolved.name}"
            if _windows_recycle_bin_fallback(resolved):
                return True, f"Moved to Recycle Bin: {resolved.name}"
            return False, f"Recycle Bin unavailable; refused permanent deletion of: {resolved.name}"
        else:
            if resolved.is_dir():
                shutil.rmtree(resolved)
            else:
                resolved.unlink()
            return True, f"Permanently deleted: {resolved.name}"
    except Exception as e:
        return False, f"Deletion failed for '{Path(target).name}': {e}"


def delete_source_folder(folder: Path, converted_images: list[Path] | None = None, to_trash: bool = True) -> bool:
    """
    Safely removes converted images and source folders after verified PDF creation.
    CRITICAL SUBFOLDER PRESERVATION GUARD:
    If the folder contains any subdirectories (such as other chapters, volumes, or books),
    this function will NEVER delete the folder itself or its subdirectories.
    Instead, it will safely delete only the converted image files directly inside this folder,
    preserving all nested subfolders and their contents.
    The folder itself is only deleted if it contains no remaining subdirectories or other files.
    """
    folder = Path(folder).resolve()
    if not folder.exists() or not folder.is_dir():
        return False

    # Check if folder contains any subdirectories
    try:
        has_subdirs = any(entry.is_dir() for entry in folder.iterdir())
    except Exception:
        has_subdirs = False

    if has_subdirs:
        # Protect subdirectories! Delete only the direct converted images
        images_to_delete = converted_images if converted_images else get_image_files_in_folder(folder)
        deleted_count = 0
        for img in images_to_delete:
            if img.exists() and img.is_file():
                s, _ = safe_delete_path(img, to_trash=to_trash)
                if s:
                    deleted_count += 1
        print(f"  [✓] Safely removed {deleted_count} source image(s); preserved folder '{folder.name}' and all subfolders.")
        return True
    else:
        # No subdirectories: safe to delete the folder
        success, msg = safe_delete_path(folder, to_trash=to_trash)
        if success:
            print(f"  [✓] Source folder {msg}")
        else:
            print(f"  [!] {msg}")
        return success


def normalize_book_stem(stem: str) -> str:
    """Normalizes a book filename stem by stripping tag suffixes like [300 DPI], [English Translated], etc."""
    s = re.sub(r'\s*\[300\s*dpi\]', '', stem, flags=re.IGNORECASE)
    s = re.sub(r'\s*\[.*?(translated|english).*?\]', '', s, flags=re.IGNORECASE)
    s = re.sub(r'[\s_\-]+', ' ', s).strip().lower()
    return s


def find_all_duplicates(
    search_dirs: list[Path] | Path,
    recursive: bool = True,
    include_related_dirs: bool = True,
    extra_dirs: list[Path] | None = None,
    check_300_dpi: bool = True,
    check_archives: bool = True,
    check_exact: bool = True,
    check_folders: bool = False
) -> list[dict]:
    """
    Scans directories and subfolders for duplicate / redundant items:
    1. Superseded lower-res PDFs (where <name> [300 DPI].pdf exists)
    2. Converted archives (where <archive_stem>.pdf exists across any scanned or related folder)
    3. Converted scan folders (where <folder_name>.pdf exists)
    4. Exact binary duplicate files (matching size & SHA-256)
    """
    if isinstance(search_dirs, (str, Path)):
        search_dirs = [Path(search_dirs)]

    target_paths = [Path(d).resolve() for d in search_dirs if Path(d).exists()]
    if not target_paths:
        return []

    # Gather related directories (0. output, 0. Translated, workspace root) for cross-folder matching
    all_scan_dirs = list(target_paths)
    if extra_dirs:
        for ed in extra_dirs:
            ed_path = Path(ed).resolve()
            if ed_path.exists() and ed_path not in all_scan_dirs:
                all_scan_dirs.append(ed_path)

    if include_related_dirs:
        related_candidates = set()
        for t in target_paths:
            # Check parent, siblings, and common output folders
            p = t if t.is_dir() else t.parent
            parents_to_check = [p, p.parent, p.parent.parent] if len(p.parents) >= 2 else [p, p.parent]
            for par in parents_to_check:
                if par and par.exists() and par.is_dir():
                    for rel_name in ("0. output", "0. Translated", "0. Needs Conversion"):
                        cand = par / rel_name
                        if cand.exists() and cand.is_dir():
                            related_candidates.add(cand.resolve())
                    # If par looks like Books workspace root
                    if (par / "0. output").exists() or (par / "0. Needs Conversion").exists() or (par / "0. Artbook-Comic-PDF-Converter").exists():
                        related_candidates.add(par.resolve())

        for rc in related_candidates:
            if rc not in all_scan_dirs:
                all_scan_dirs.append(rc)

    all_files = []
    all_subdirs = []
    seen_paths = set()

    for s_path in all_scan_dirs:
        if not s_path.exists():
            continue
        if s_path.is_file():
            if s_path not in seen_paths:
                seen_paths.add(s_path)
                all_files.append(s_path)
            continue

        file_iter = s_path.rglob('*') if recursive else s_path.glob('*')
        for p in file_iter:
            if '.git' in p.parts or '__pycache__' in p.parts or is_protected_app_file(p):
                continue
            if p.is_file() and p not in seen_paths:
                seen_paths.add(p)
                all_files.append(p)
            elif p.is_dir() and check_folders:
                all_subdirs.append(p)

    def is_in_target_scope(item_path: Path) -> bool:
        """Determines if a candidate duplicate is within the user's targeted search scope."""
        res = item_path.resolve()
        for tp in target_paths:
            if tp == res or tp in res.parents or (not recursive and res.parent == tp):
                return True
        return False

    results = []
    dupe_seen_paths = set()

    # Pre-index all PDFs for fast cross-folder matching
    all_pdfs = {p.resolve(): p for p in all_files if p.suffix.lower() == '.pdf'}
    all_pdfs_by_clean_stem = defaultdict(list)
    all_pdfs_by_exact_stem = defaultdict(list)
    for p in all_pdfs.values():
        if p.stat().st_size > 1024:
            clean = normalize_book_stem(p.stem)
            all_pdfs_by_clean_stem[clean].append(p)
            all_pdfs_by_exact_stem[p.stem.lower()].append(p)

    # 1. Superseded 300 DPI duplicates
    if check_300_dpi:
        for p in all_pdfs.values():
            if re.search(r'\[300\s*dpi\]', p.stem, re.IGNORECASE):
                base_name = re.sub(r'\s*\[300\s*dpi\]', '', p.stem, flags=re.IGNORECASE).strip().lower() + '.pdf'
                base_clean = normalize_book_stem(p.stem)
                for other in all_pdfs.values():
                    if other != p and other not in dupe_seen_paths:
                        # Match either by filename or normalized stem
                        matches = (other.name.lower() == base_name) or (normalize_book_stem(other.stem) == base_clean and not re.search(r'\[300\s*dpi\]', other.stem, re.IGNORECASE))
                        if matches and is_in_target_scope(other):
                            dupe_seen_paths.add(other)
                            results.append({
                                'id': str(other),
                                'type': 'superseded_300',
                                'type_label': 'Lower-Res PDF ([300 DPI] Exists)',
                                'duplicate_path': other,
                                'kept_path': p,
                                'duplicate_size': other.stat().st_size,
                                'duplicate_size_str': format_size(other.stat().st_size),
                                'kept_size': p.stat().st_size,
                                'kept_size_str': format_size(p.stat().st_size),
                                'details': f"Original PDF replaced by crisp 300 DPI version ({format_size(p.stat().st_size)})"
                            })

    # 2. Converted Comic Archives (CBR/CBZ/etc. where PDF exists across folders)
    if check_archives:
        for a in all_files:
            if a.suffix.lower() in ARCHIVE_EXTENSIONS and a not in dupe_seen_paths and is_in_target_scope(a):
                clean_stem = normalize_book_stem(a.stem)
                raw_stem = a.stem.lower()

                # Find match in clean or exact stems
                candidates = all_pdfs_by_clean_stem.get(clean_stem, []) or all_pdfs_by_exact_stem.get(raw_stem, [])
                if candidates:
                    # Prefer 300 DPI or largest PDF
                    candidates.sort(key=lambda x: (1 if '[300 dpi]' in x.name.lower() else 0, x.stat().st_size), reverse=True)
                    pdf_match = candidates[0]
                    dupe_seen_paths.add(a)
                    results.append({
                        'id': str(a),
                        'type': 'converted_archive',
                        'type_label': 'Comic Archive (PDF Exists)',
                        'duplicate_path': a,
                        'kept_path': pdf_match,
                        'duplicate_size': a.stat().st_size,
                        'duplicate_size_str': format_size(a.stat().st_size),
                        'kept_size': pdf_match.stat().st_size,
                        'kept_size_str': format_size(pdf_match.stat().st_size),
                        'details': f"Archive already compiled into '{pdf_match.name}'"
                    })

    # 3. Converted Folders (where <folder_name>.pdf exists across folders)
    if check_folders and all_subdirs:
        for f in all_subdirs:
            if f.name in ("0. Artbook-Comic-PDF-Converter", "0. Needs Conversion", "0. output", "0. Translated", "logs"):
                continue
            if not is_in_target_scope(f):
                continue
            clean_stem = normalize_book_stem(f.name)
            raw_stem = f.name.lower()
            candidates = all_pdfs_by_clean_stem.get(clean_stem, []) or all_pdfs_by_exact_stem.get(raw_stem, [])
            if candidates:
                candidates.sort(key=lambda x: (1 if '[300 dpi]' in x.name.lower() else 0, x.stat().st_size), reverse=True)
                pdf_match = candidates[0]
                f_size = sum(p.stat().st_size for p in f.rglob('*') if p.is_file())
                results.append({
                    'id': str(f),
                    'type': 'converted_folder',
                    'type_label': 'Scan Folder (PDF Exists)',
                    'duplicate_path': f,
                    'kept_path': pdf_match,
                    'duplicate_size': f_size,
                    'duplicate_size_str': format_size(f_size),
                    'kept_size': pdf_match.stat().st_size,
                    'kept_size_str': format_size(pdf_match.stat().st_size),
                    'details': f"Image folder already compiled into '{pdf_match.name}'"
                })

    # 4. Exact Binary File Duplicates (Matching Size & SHA-256)
    if check_exact:
        by_size = defaultdict(list)
        for p in all_files:
            if p not in dupe_seen_paths and p.is_file() and p.stat().st_size > 1024:
                by_size[p.stat().st_size].append(p)

        for size, plist in by_size.items():
            if len(plist) > 1:
                by_quick_hash = defaultdict(list)
                for p in plist:
                    try:
                        with open(p, 'rb') as fp:
                            h = hashlib.sha256(fp.read(1024 * 1024)).hexdigest()
                        by_quick_hash[h].append(p)
                    except Exception:
                        pass
                for qh, qlist in by_quick_hash.items():
                    if len(qlist) > 1:
                        full_hashes = defaultdict(list)
                        for p in qlist:
                            try:
                                h_full = hashlib.sha256(p.read_bytes()).hexdigest()
                                full_hashes[h_full].append(p)
                            except Exception:
                                pass
                        for fh, matched in full_hashes.items():
                            if len(matched) > 1:
                                # Pick kept item: prefer one outside target scope or first one
                                matched.sort(key=lambda x: (0 if is_in_target_scope(x) else -1, str(x)))
                                kept = matched[0]
                                for dup in matched[1:]:
                                    if dup not in dupe_seen_paths and is_in_target_scope(dup):
                                        dupe_seen_paths.add(dup)
                                        results.append({
                                            'id': str(dup),
                                            'type': 'exact_file',
                                            'type_label': 'Exact File Duplicate',
                                            'duplicate_path': dup,
                                            'kept_path': kept,
                                            'duplicate_size': dup.stat().st_size,
                                            'duplicate_size_str': format_size(dup.stat().st_size),
                                            'kept_size': kept.stat().st_size,
                                            'kept_size_str': format_size(kept.stat().st_size),
                                            'details': f"Identical SHA-256 checksum with '{kept.name}'"
                                        })

    return results


def convert_folder_to_pdf(
    folder: Path,
    output_dir: Path | None = None,
    overwrite: bool = False,
    quality: int = 100,
    page_callback=None,
    cancel_event: threading.Event | None = None,
    delete_source: bool = False
) -> Path | None:
    """
    Convert all images in `folder` to a PDF named `<folder.name>.pdf`.
    Saves in `output_dir` if provided, otherwise alongside `folder` (in folder.parent).
    Supports cancellation via `cancel_event` and opt-in source deletion after verification.
    """
    if cancel_event and cancel_event.is_set():
        return None

    folder = folder.resolve()
    image_paths = get_image_files_in_folder(folder)
    total_images = len(image_paths)

    if total_images == 0:
        print(f"[-] Skipped '{folder.name}': No supported images found.")
        return None

    # Destination PDF named exactly as the folder
    target_dir = output_dir.resolve() if output_dir else folder.parent
    target_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = target_dir / f"{folder.name}.pdf"

    if pdf_path.exists() and not overwrite:
        print(f"[-] Skipped '{folder.name}': PDF already exists ('{pdf_path.name}'). Use --overwrite to replace.")
        return pdf_path

    print(f"\n[+] Processing '{folder.name}' ({total_images} images)...")
    start_time = time.time()

    # Initial progress notify
    if page_callback:
        page_callback(0, total_images, f"Starting '{folder.name}'...")
    else:
        print_cli_progress_bar(0, total_images, prefix="Preparing: ")

    # Strategy 1: Try img2pdf if installed (100% byte-for-byte lossless embedding)
    if HAS_IMG2PDF:
        if cancel_event and cancel_event.is_set():
            return None
        try:
            if page_callback:
                page_callback(int(total_images * 0.5), total_images, "Embedding images losslessly via img2pdf...")
            with open(pdf_path, 'wb') as f:
                f.write(img2pdf.convert([str(p) for p in image_paths]))
            
            elapsed = time.time() - start_time
            size_str = format_size(pdf_path.stat().st_size)
            if page_callback:
                page_callback(total_images, total_images, f"Completed: {pdf_path.name}")
            else:
                print_cli_progress_bar(total_images, total_images, prefix="Completed: ")
            print(f"    ✓ Lossless PDF created via img2pdf in {elapsed:.1f}s: {pdf_path.name} ({size_str})")

            # Post-conversion verification & optional folder deletion
            if delete_source:
                if verify_pdf(pdf_path, expected_pages=total_images):
                    delete_source_folder(folder, converted_images=image_paths)
                else:
                    print(f"  [!] Verification failed for '{pdf_path.name}'. Preserving source folder '{folder.name}'.")

            return pdf_path
        except Exception:
            # Fall back to Pillow if img2pdf fails on an exotic/alpha format
            pass

    # Strategy 2: High-Quality Pillow conversion with per-page progress tracking
    try:
        if cancel_event and cancel_event.is_set():
            return None

        valid_imgs = []
        for idx, p in enumerate(image_paths, 1):
            if cancel_event and cancel_event.is_set():
                for im in valid_imgs:
                    im.close()
                if pdf_path.exists():
                    try:
                        pdf_path.unlink()
                    except Exception:
                        pass
                if page_callback:
                    page_callback(idx, total_images, "Cancelled by user.")
                print(f"\n  [!] Conversion of '{folder.name}' cancelled by user.")
                return None

            if page_callback:
                page_callback(idx, total_images, f"Page {idx}/{total_images}: {p.name}")
            else:
                print_cli_progress_bar(idx, total_images, prefix="Converting: ", suffix=p.name[:20])
            
            im = prepare_pillow_image(p)
            if im is not None:
                valid_imgs.append(im)

        if not valid_imgs:
            print(f"[-] No valid readable images found in '{folder.name}'.")
            return None

        if cancel_event and cancel_event.is_set():
            for im in valid_imgs:
                im.close()
            if pdf_path.exists():
                try:
                    pdf_path.unlink()
                except Exception:
                    pass
            return None

        if page_callback:
            page_callback(total_images, total_images, "Writing and compiling PDF...")

        try:
            first_img = valid_imgs[0]
            remaining_imgs = valid_imgs[1:] if len(valid_imgs) > 1 else []

            # Save as PDF with maximum quality (subsampling=0 preserves crisp text/lines)
            first_img.save(
                pdf_path,
                "PDF",
                resolution=100.0,
                save_all=True,
                append_images=remaining_imgs,
                quality=quality,
                subsampling=0
            )
        finally:
            # Close all opened images to free RAM immediately
            for im in valid_imgs:
                try:
                    im.close()
                except Exception:
                    pass

        elapsed = time.time() - start_time
        size_str = format_size(pdf_path.stat().st_size)
        
        if page_callback:
            page_callback(total_images, total_images, f"Saved ({size_str})")
        else:
            print_cli_progress_bar(total_images, total_images, prefix="Completed:  ", suffix=f"Done in {elapsed:.1f}s")

        print(f"    ✓ High-Quality PDF created in {elapsed:.1f}s: {pdf_path.name} ({size_str})")

        # Post-conversion verification & optional folder deletion
        if delete_source:
            if verify_pdf(pdf_path, expected_pages=len(valid_imgs)):
                delete_source_folder(folder, converted_images=image_paths)
            else:
                print(f"  [!] Verification failed for '{pdf_path.name}'. Preserving source folder '{folder.name}'.")

        return pdf_path

    except Exception as e:
        print(f"\n    [!] Error converting '{folder.name}': {e}")
        if pdf_path.exists():
            try:
                pdf_path.unlink()
            except Exception:
                pass
        return None


def convert_multiple_folders_to_single_pdf(
    folders: list[Path],
    output_pdf_path: Path,
    overwrite: bool = False,
    quality: int = 100,
    page_callback=None,
    cancel_event: threading.Event | None = None,
    delete_source: bool = False
) -> Path | None:
    """
    Combines all images from multiple folders in natural alphanumeric order into a single unified PDF.
    """
    if cancel_event and cancel_event.is_set():
        return None

    all_images = []
    folder_map = []
    for f in folders:
        f = Path(f).resolve()
        if f.is_dir():
            imgs = get_image_files_in_folder(f)
            if imgs:
                all_images.extend(imgs)
                folder_map.append((f, imgs))

    total_images = len(all_images)
    if total_images == 0:
        print("[-] Skipped: No images found across selected folders.")
        return None

    output_pdf_path = Path(output_pdf_path).resolve()
    output_pdf_path.parent.mkdir(parents=True, exist_ok=True)

    if output_pdf_path.exists() and not overwrite:
        print(f"[-] Skipped: Combined PDF already exists ('{output_pdf_path.name}').")
        return output_pdf_path

    print(f"\n[+] Combining {len(folders)} folders ({total_images} total images) into '{output_pdf_path.name}'...")
    start_time = time.time()

    if page_callback:
        page_callback(0, total_images, f"Preparing combined PDF: {output_pdf_path.name}")
    else:
        print_cli_progress_bar(0, total_images, prefix="Preparing: ")

    # Strategy 1: img2pdf
    if HAS_IMG2PDF:
        if cancel_event and cancel_event.is_set():
            return None
        try:
            if page_callback:
                page_callback(int(total_images * 0.5), total_images, f"Embedding {total_images} images losslessly via img2pdf...")
            with open(output_pdf_path, 'wb') as fp:
                fp.write(img2pdf.convert([str(p) for p in all_images]))

            elapsed = time.time() - start_time
            size_str = format_size(output_pdf_path.stat().st_size)
            if page_callback:
                page_callback(total_images, total_images, f"Completed: {output_pdf_path.name}")
            print(f"    ✓ Lossless Combined PDF created via img2pdf in {elapsed:.1f}s: {output_pdf_path.name} ({size_str})")

            if delete_source:
                if verify_pdf(output_pdf_path, expected_pages=total_images):
                    for f, imgs in folder_map:
                        delete_source_folder(f, converted_images=imgs)
            return output_pdf_path
        except Exception:
            pass

    # Strategy 2: Pillow fallback
    try:
        if cancel_event and cancel_event.is_set():
            return None

        valid_imgs = []
        for idx, p in enumerate(all_images, 1):
            if cancel_event and cancel_event.is_set():
                for im in valid_imgs:
                    im.close()
                if output_pdf_path.exists():
                    try:
                        output_pdf_path.unlink()
                    except Exception:
                        pass
                return None

            if page_callback:
                page_callback(idx, total_images, f"Page {idx}/{total_images}: {p.name}")
            else:
                print_cli_progress_bar(idx, total_images, prefix="Converting: ", suffix=p.name[:20])

            im = prepare_pillow_image(p)
            if im is not None:
                valid_imgs.append(im)

        if not valid_imgs:
            return None

        first_img = valid_imgs[0]
        remaining = valid_imgs[1:] if len(valid_imgs) > 1 else []

        save_kwargs = {
            "format": "PDF",
            "save_all": True,
            "append_images": remaining,
            "resolution": 100.0,
            "subsampling": 0
        }
        if quality < 100:
            save_kwargs["quality"] = quality

        first_img.save(output_pdf_path, **save_kwargs)

        for im in valid_imgs:
            try:
                im.close()
            except Exception:
                pass

        elapsed = time.time() - start_time
        size_str = format_size(output_pdf_path.stat().st_size)
        if page_callback:
            page_callback(total_images, total_images, f"Saved ({size_str})")

        if delete_source:
            if verify_pdf(output_pdf_path, expected_pages=len(valid_imgs)):
                for f, imgs in folder_map:
                    delete_source_folder(f, converted_images=imgs)

        return output_pdf_path
    except Exception as e:
        print(f"\n    [!] Error combining folders into '{output_pdf_path.name}': {e}")
        if output_pdf_path.exists():
            try:
                output_pdf_path.unlink()
            except Exception:
                pass
        return None


def convert_cbr_to_pdf(
    archive_path: Path,
    output_dir: Path | None = None,
    overwrite: bool = False,
    quality: int = 100,
    page_callback=None,
    cancel_event: threading.Event | None = None,
    delete_source: bool = False
) -> Path | None:
    """
    Converts a CBR, CBZ, or comic archive into a high-quality PDF.
    Extracts images to a temporary directory, sorts them naturally,
    and compiles into `<Archive_Stem>.pdf`.
    """
    import tempfile

    if cancel_event and cancel_event.is_set():
        return None

    archive_path = Path(archive_path).resolve()
    if not archive_path.is_file():
        print(f"[-] Skipped '{archive_path.name}': File not found.")
        return None

    target_dir = output_dir.resolve() if output_dir else archive_path.parent
    target_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = target_dir / f"{archive_path.stem}.pdf"

    if pdf_path.exists() and not overwrite:
        print(f"[-] Skipped '{archive_path.name}': PDF already exists ('{pdf_path.name}'). Use --overwrite to replace.")
        return pdf_path

    print(f"\n[+] Extracting archive '{archive_path.name}'...")
    if page_callback:
        page_callback(0, 1, f"Extracting '{archive_path.name}'...")

    with tempfile.TemporaryDirectory(prefix="cbr_extract_", ignore_cleanup_errors=True) as temp_dir_str:
        temp_dir = Path(temp_dir_str)
        image_paths = extract_archive_images(archive_path, temp_dir)
        total_images = len(image_paths)

        if total_images == 0:
            print(f"  [!] No valid images found in archive: {archive_path.name}")
            return None

        print(f"    Extracted {total_images} images. Compiling PDF...")

        if cancel_event and cancel_event.is_set():
            return None

        start_time = time.time()
        valid_imgs = []

        for idx, p in enumerate(image_paths, 1):
            if cancel_event and cancel_event.is_set():
                for im in valid_imgs:
                    im.close()
                if pdf_path.exists():
                    try:
                        pdf_path.unlink()
                    except Exception:
                        pass
                if page_callback:
                    page_callback(idx, total_images, "Cancelled by user.")
                return None

            if page_callback:
                page_callback(idx, total_images, f"Page {idx}/{total_images}: {p.name}")
            else:
                print_cli_progress_bar(idx, total_images, prefix="Converting CBR: ", suffix=p.name[:20])
            
            im = prepare_pillow_image(p)
            if im is not None:
                valid_imgs.append(im)

        if not valid_imgs:
            print(f"[-] No valid readable images could be loaded from '{archive_path.name}'.")
            return None

        if cancel_event and cancel_event.is_set():
            for im in valid_imgs:
                im.close()
            return None

        if page_callback:
            page_callback(total_images, total_images, "Writing and compiling PDF...")

        try:
            first_img = valid_imgs[0]
            remaining_imgs = valid_imgs[1:] if len(valid_imgs) > 1 else []

            first_img.save(
                pdf_path,
                "PDF",
                resolution=100.0,
                save_all=True,
                append_images=remaining_imgs,
                quality=quality,
                subsampling=0
            )
        finally:
            for im in valid_imgs:
                try:
                    im.close()
                except Exception:
                    pass

        elapsed = time.time() - start_time
        size_str = format_size(pdf_path.stat().st_size)

        if page_callback:
            page_callback(total_images, total_images, f"Saved ({size_str})")
        else:
            print_cli_progress_bar(total_images, total_images, prefix="Completed:  ", suffix=f"Done in {elapsed:.1f}s")

        print(f"    ✓ High-Quality PDF created from CBR in {elapsed:.1f}s: {pdf_path.name} ({size_str})")

        # Post-conversion verification & optional source deletion
        if delete_source:
            if verify_pdf(pdf_path, expected_pages=len(valid_imgs)):
                success, del_msg = safe_delete_path(archive_path, to_trash=True)
                if success:
                    print(f"  [✓] Source archive {del_msg}")
                else:
                    print(f"  [!] {del_msg}")
            else:
                print(f"  [!] Verification failed for '{pdf_path.name}'. Preserving source archive '{archive_path.name}'.")

        return pdf_path


def convert_pdf_to_high_dpi(
    pdf_path: Path,
    output_dir: Path | None = None,
    target_dpi: int = 300,
    quality: int = 100,
    overwrite: bool = False,
    page_callback=None,
    cancel_event: threading.Event | None = None,
    delete_source: bool = False,
    to_trash: bool = True
) -> Path | None:
    """
    Renders an existing PDF at high resolution (300 DPI by default) and recompiles
    into a crisp, high-clarity PDF: '<Title> [300 DPI].pdf'.
    Streams rendered pages through a temporary directory for flat RAM usage.
    """
    import tempfile

    if cancel_event and cancel_event.is_set():
        return None

    try:
        import pypdfium2 as pdfium
    except ImportError:
        print("  [!] pypdfium2 is required for high-DPI PDF re-rendering. Run 'pip install pypdfium2'.")
        return None

    pdf_path = Path(pdf_path).resolve()
    if not pdf_path.is_file():
        print(f"  [!] File not found: {pdf_path}")
        return None

    out_dir = Path(output_dir).resolve() if output_dir else pdf_path.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    out_pdf_path = out_dir / f"{pdf_path.stem} [{target_dpi} DPI].pdf"

    if not overwrite:
        # Check if 300 DPI version already exists in output folder
        if out_pdf_path.exists():
            print(f"[-] Skipped '{pdf_path.name}': High-DPI PDF already exists ('{out_pdf_path.name}'). Use --overwrite to replace.")
            if page_callback:
                page_callback(1, 1, f"Notice: 300 DPI PDF already exists ({out_pdf_path.name})")
            return out_pdf_path

        # Check if source PDF is already 300+ DPI
        already_300, reason = is_pdf_already_300_dpi(pdf_path, threshold_dpi=target_dpi - 5)
        if already_300:
            print(f"[-] Notice: '{pdf_path.name}' is already {target_dpi} DPI ({reason}). Skipped. Use --overwrite to re-render.")
            if page_callback:
                page_callback(1, 1, f"Notice: Already {target_dpi} DPI ({reason})")
            return pdf_path

    est_src_dpi = get_pdf_estimated_dpi(pdf_path)
    apply_smooth_refinement = bool(est_src_dpi is None or est_src_dpi < 220)
    try:
        import upscale_helper as _upscale_mod
    except ImportError:
        _upscale_mod = None

    doc = pdfium.PdfDocument(str(pdf_path))
    total_pages = len(doc)
    if total_pages == 0:
        doc.close()
        return None

    print(f"\n[+] Re-rendering '{pdf_path.name}' at {target_dpi} DPI ({total_pages} pages)...")
    start_time = time.time()
    scale = target_dpi / 72.0

    with tempfile.TemporaryDirectory(prefix="pdf_highres_", ignore_cleanup_errors=True) as temp_dir_str:
        temp_dir = Path(temp_dir_str)
        rendered_image_paths = []

        try:
            for idx in range(total_pages):
                if cancel_event and cancel_event.is_set():
                    doc.close()
                    if out_pdf_path.exists():
                        try:
                            out_pdf_path.unlink()
                        except Exception:
                            pass
                    if page_callback:
                        page_callback(idx, total_pages, "Cancelled by user.")
                    return None

                page_num = idx + 1
                if page_callback:
                    page_callback(page_num, total_pages, f"Rendering page {page_num}/{total_pages} at {target_dpi} DPI...")
                else:
                    print_cli_progress_bar(page_num, total_pages, prefix=f"Re-rendering {target_dpi} DPI: ")

                # Render page at 300 DPI and apply smooth anti-aliased refinement for low-DPI scans
                page_img = doc[idx].render(scale=scale).to_pil()
                if apply_smooth_refinement and _upscale_mod is not None:
                    try:
                        refined = _upscale_mod.enhance_comic_page(
                            page_img, scale=1.0, denoise=True, sharpen_lines=True, mode="smooth"
                        )
                        page_img.close()
                        page_img = refined
                    except Exception:
                        pass
                img_path = temp_dir / f"page_{idx:05d}.jpg"
                save_q = 98 if quality >= 95 else quality
                rgb_out = page_img.convert("RGB")
                rgb_out.save(img_path, "JPEG", quality=save_q, subsampling=0)
                rgb_out.close()
                rendered_image_paths.append(img_path)
                page_img.close()

            doc.close()

            if cancel_event and cancel_event.is_set():
                if out_pdf_path.exists():
                    try:
                        out_pdf_path.unlink()
                    except Exception:
                        pass
                return None

            if page_callback:
                page_callback(total_pages, total_pages, f"Compiling {target_dpi} DPI PDF...")

            # Strategy 1: Fast & lossless direct stream copy via img2pdf
            if HAS_IMG2PDF:
                with open(out_pdf_path, 'wb') as f:
                    f.write(img2pdf.convert([str(p) for p in rendered_image_paths]))
            else:
                # Strategy 2: High-Quality Pillow assembly with guaranteed cleanup
                first_img = None
                remaining_imgs = []
                try:
                    first_img = Image.open(rendered_image_paths[0])
                    remaining_imgs = [Image.open(p) for p in rendered_image_paths[1:]]

                    first_img.save(
                        out_pdf_path,
                        "PDF",
                        resolution=float(target_dpi),
                        save_all=True,
                        append_images=remaining_imgs,
                        quality=quality,
                        subsampling=0
                    )
                finally:
                    if first_img:
                        try:
                            first_img.close()
                        except Exception:
                            pass
                    for im in remaining_imgs:
                        try:
                            im.close()
                        except Exception:
                            pass

            elapsed = time.time() - start_time
            size_str = format_size(out_pdf_path.stat().st_size)
            if page_callback:
                page_callback(total_pages, total_pages, f"Saved {target_dpi} DPI PDF ({size_str})")
            else:
                print_cli_progress_bar(total_pages, total_pages, prefix="Completed: ", suffix=f"Done in {elapsed:.1f}s")
            print(f"    ✓ High-Resolution {target_dpi} DPI PDF created in {elapsed:.1f}s: {out_pdf_path.name} ({size_str})")

            # Post-conversion verification & optional original PDF deletion
            if delete_source and out_pdf_path.resolve() != pdf_path.resolve():
                if verify_pdf(out_pdf_path, expected_pages=total_pages):
                    success, del_msg = safe_delete_path(pdf_path, to_trash=to_trash)
                    if success:
                        print(f"    [✓] Original PDF {del_msg}")
                    else:
                        print(f"    [!] {del_msg}")
                else:
                    print(f"    [!] Verification failed for '{out_pdf_path.name}'. Preserving original PDF '{pdf_path.name}'.")

            return out_pdf_path

        except Exception as e:
            try:
                doc.close()
            except Exception:
                pass
            if out_pdf_path.exists():
                try:
                    out_pdf_path.unlink()
                except Exception:
                    pass
            print(f"\n  [!] Error re-rendering PDF '{pdf_path.name}': {e}")
            return None


def create_translated_pdf(
    folder: Path,
    output_dir: Path | None = None,
    overwrite: bool = False,
    quality: int = 100,
    src_lang: str = 'ja',
    dest_lang: str = 'en',
    engine: str = 'auto',
    ollama_model: str = '',
    page_callback: callable = None,
    cancel_event: threading.Event | None = None
) -> tuple[Path | None, list[dict]]:
    """
    Optional Scanlation Mode:
    Detects text on each page, translates it, replaces/inpaints the original text in-place,
    streams pages via temporary disk storage for flat RAM usage, and compiles into
    '<Folder_Name> [English Translated].pdf'.
    """
    import translator

    if cancel_event and cancel_event.is_set():
        return None, []

    folder = Path(folder)
    if not folder.is_dir():
        return None, []

    image_paths = get_image_files_in_folder(folder)
    if not image_paths:
        return None, []

    total_images = len(image_paths)
    target_dir = Path(output_dir) if output_dir else folder.parent
    target_dir.mkdir(parents=True, exist_ok=True)
    lang_tag = "English Translated" if dest_lang == "en" else f"{dest_lang.upper()} Translated"
    out_pdf_path = target_dir / f"{folder.name} [{lang_tag}].pdf"

    if out_pdf_path.exists() and not overwrite:
        if page_callback:
            page_callback(total_images, total_images, "Already exists (Skipped)")
        return out_pdf_path, []

    start_time = time.time()
    page_data = []

    with tempfile.TemporaryDirectory(prefix="folder_trans_", ignore_cleanup_errors=True) as temp_dir_str:
        temp_dir = Path(temp_dir_str)
        temp_jpgs: list[Path] = []

        try:
            for idx, img_path in enumerate(image_paths, 1):
                if cancel_event and cancel_event.is_set():
                    if out_pdf_path.exists():
                        try:
                            out_pdf_path.unlink()
                        except Exception:
                            pass
                    if page_callback:
                        page_callback(idx, total_images, "Cancelled by user.")
                    print(f"\n  [!] Translation of '{folder.name}' cancelled by user.")
                    return None, []

                if page_callback:
                    page_callback(idx, total_images, f"Translating page {idx}/{total_images}: {img_path.name}")
                else:
                    print_cli_progress_bar(idx, total_images, prefix="Translating: ", suffix=img_path.name[:20])

                scanned_img, data = translator.translate_and_typeset_image(
                    img_path,
                    src_lang=src_lang,
                    dest_lang=dest_lang,
                    engine=engine,
                    ollama_model=ollama_model,
                    page_name=img_path.name,
                )
                try:
                    tmp_file = temp_dir / f"page_{idx:05d}.jpg"
                    save_q = 98 if quality >= 95 else quality
                    scanned_img.convert("RGB").save(tmp_file, "JPEG", quality=save_q, subsampling=0)
                    temp_jpgs.append(tmp_file)
                    page_data.append(data)
                finally:
                    scanned_img.close()

            if cancel_event and cancel_event.is_set():
                return None, []

            if not temp_jpgs:
                return None, []

            if page_callback:
                page_callback(total_images, total_images, "Compiling Translated PDF...")

            if HAS_IMG2PDF:
                with open(out_pdf_path, "wb") as f:
                    f.write(img2pdf.convert([str(p) for p in temp_jpgs]))
            else:
                first_img = None
                remaining = []
                try:
                    first_img = Image.open(temp_jpgs[0])
                    remaining = [Image.open(p) for p in temp_jpgs[1:]]
                    first_img.save(
                        out_pdf_path,
                        "PDF",
                        resolution=200.0,
                        save_all=True,
                        append_images=remaining,
                        quality=quality,
                        subsampling=0,
                    )
                finally:
                    if first_img:
                        first_img.close()
                    for im in remaining:
                        im.close()

            elapsed = time.time() - start_time
            size_str = format_size(out_pdf_path.stat().st_size)
            if page_callback:
                page_callback(total_images, total_images, f"Translated PDF Saved ({size_str})")
            else:
                print_cli_progress_bar(total_images, total_images, prefix="Completed:  ", suffix=f"Done in {elapsed:.1f}s")

            return out_pdf_path, page_data

        except Exception as e:
            print(f"\n    [!] Error creating translated PDF for '{folder.name}': {e}")
            if out_pdf_path.exists():
                try:
                    out_pdf_path.unlink()
                except Exception:
                    pass
            return None, page_data


def run_interactive():
    """Interactive console menu when running without arguments."""
    print("=" * 65)
    print("        Folder to High-Quality PDF Converter")
    print("=" * 65)
    print(f"Engine: {'img2pdf (Lossless) + ' if HAS_IMG2PDF else ''}Pillow (High Quality 100%)")
    print(f"Current Working Directory: {Path.cwd()}")
    print("-" * 65)
    print("1. Convert all image folders in current directory (Direct subfolders)")
    print("2. Convert all image folders recursively (Includes deep subfolders)")
    print("3. Enter a custom folder path to convert")
    print("4. Translate existing PDF file(s)")
    print("5. Exit")
    print("-" * 65)

    choice = input("Enter your choice (1-5) [default: 1]: ").strip()
    if choice == '' or choice == '1':
        folders = find_image_folders(Path.cwd(), recursive=False)
        process_batch(folders)
    elif choice == '2':
        folders = find_image_folders(Path.cwd(), recursive=True)
        process_batch(folders)
    elif choice == '3':
        custom_path = input("Enter folder path: ").strip().strip('"').strip("'")
        p = Path(custom_path)
        if not p.exists() or not p.is_dir():
            print(f"[!] Invalid folder path: {custom_path}")
            return
        folders = find_image_folders(p, recursive=True)
        if not folders:
            print("[-] No folders containing supported images were found.")
            return
        process_batch(folders)
    elif choice == '4':
        pdf_path_str = input("Enter PDF file path to translate: ").strip().strip('"').strip("'")
        p = Path(pdf_path_str)
        if not p.exists() or not p.is_file():
            print(f"[!] Invalid PDF file path: {pdf_path_str}")
            return
        import translator
        print(f"\nTranslating '{p.name}'...")
        out_p, _ = translator.translate_pdf_file(p, mode="replace", overwrite=False)
        if out_p:
            print(f"[✓] Translated PDF saved to: {out_p}")
    elif choice == '5':
        print("Goodbye!")
        return
    else:
        print("[!] Invalid option selected.")


def process_batch(
    folders: list[Path],
    output_dir: Path | None = None,
    overwrite: bool = False,
    delete_source: bool = False,
    cancel_event: threading.Event | None = None,
    preserve_dir_structure: bool = False,
    root_dir: Path | None = None
):
    """Processes a list of folders, showing progress bars and a summary."""
    if not folders:
        print("[-] No image folders found to process.")
        return

    # Check for already-converted books
    existing_pdfs = []
    for f in folders:
        target_dir = resolve_output_dir(f, output_dir, preserve_dir_structure, root_dir)
        pdf_path = target_dir / f"{f.name}.pdf"
        if pdf_path.exists():
            existing_pdfs.append((f, pdf_path))

    if existing_pdfs and not overwrite:
        print(f"\n[!] Notice: {len(existing_pdfs)} of {len(folders)} book(s) already have converted PDFs:")
        for f, p in existing_pdfs[:10]:
            print(f"    - {f.name} -> {p.name}")
        if len(existing_pdfs) > 10:
            print(f"    ... and {len(existing_pdfs) - 10} more.")
        
        try:
            choice = input("\nOptions: [S]kip existing / [O]verwrite all / [C]ancel: ").strip().lower()
        except KeyboardInterrupt:
            print("\nOperation cancelled.")
            return

        if choice in ('c', 'cancel'):
            print("Operation cancelled.")
            return
        elif choice in ('o', 'overwrite'):
            overwrite = True
        else:
            print("Skipping existing converted books.")

    # Delete source confirmation if enabled
    if delete_source:
        print("\n" + "!" * 65)
        print("  WARNING: Source folder deletion (--delete-source) is ENABLED.")
        print("  Original scan folders will be PERMANENTLY deleted after verified PDF creation.")
        print("!" * 65)
        try:
            del_confirm = input("Are you absolutely sure you want to proceed with folder deletion? [y/N]: ").strip().lower()
        except KeyboardInterrupt:
            print("\nCancelled.")
            return
        if del_confirm not in ('y', 'yes'):
            print("Folder deletion aborted. Proceeding with conversion only (preserving source folders).")
            delete_source = False

    print(f"\nFound {len(folders)} folder(s) to convert:")
    for idx, f in enumerate(folders, 1):
        print(f"  {idx}. {f.name}")
    
    try:
        confirm = input("\nProceed with conversion? [Y/n]: ").strip().lower()
    except KeyboardInterrupt:
        print("\nCancelled.")
        return
    if confirm not in ('', 'y', 'yes'):
        print("Cancelled.")
        return

    total_start = time.time()
    converted_count = 0

    for idx, folder in enumerate(folders, 1):
        if cancel_event and cancel_event.is_set():
            print("\n[!] Batch processing cancelled by user.")
            break
        print(f"\n--- Book [{idx}/{len(folders)}]: {folder.name} ---")
        target_out = resolve_output_dir(folder, output_dir, preserve_dir_structure, root_dir)
        result = convert_folder_to_pdf(
            folder,
            output_dir=target_out,
            overwrite=overwrite,
            cancel_event=cancel_event,
            delete_source=delete_source
        )
        if result:
            converted_count += 1

    total_elapsed = time.time() - total_start
    print("\n" + "=" * 65)
    print(f"Conversion Complete! Successfully created {converted_count}/{len(folders)} PDF(s) in {total_elapsed:.1f}s.")
    print("=" * 65)


def resolve_output_dir(item: Path, base_output: Path | None, preserve_structure: bool = False, root_dir: Path | None = None) -> Path:
    """Resolves output directory for an item, optionally mirroring subfolder structure."""
    if not base_output:
        return item.parent
    if preserve_structure and root_dir:
        try:
            rel = item.parent.relative_to(root_dir)
            return (base_output / rel).resolve()
        except Exception:
            pass
    return Path(base_output).resolve()


def main():
    parser = argparse.ArgumentParser(
        description="Convert folders of images into high-quality PDFs named after the folder."
    )
    parser.add_argument(
        "inputs",
        nargs="*",
        help="One or more folders to convert (supports drag & drop)."
    )
    parser.add_argument(
        "-o", "--output",
        help="Custom output directory to save PDFs (default: saved alongside each folder)."
    )
    parser.add_argument(
        "--preserve-dir-structure",
        action="store_true",
        help="Replicate source subfolder directory hierarchy under the custom output directory."
    )
    parser.add_argument(
        "-r", "--recursive",
        action="store_true",
        help="Scan subdirectories recursively for folders containing images."
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Convert all image folders in the current directory."
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Overwrite existing PDF files if they already exist."
    )
    parser.add_argument(
        "--delete-source",
        action="store_true",
        help="Delete source image folders after successful, verified PDF conversion (opt-in)."
    )
    parser.add_argument(
        "--quality",
        type=int,
        default=100,
        help="Image quality (1-100, default: 100 for maximum clarity)."
    )
    parser.add_argument(
        "--translate",
        action="store_true",
        help="Enable optional Japanese translation."
    )
    parser.add_argument(
        "--translate-mode",
        choices=["replace", "guide", "both"],
        default="replace",
        help="Translation mode: 'replace' (scanlation), 'guide' (companion guide), or 'both'."
    )
    parser.add_argument(
        "--src-lang",
        default="ja",
        help="Source language code (default: ja)."
    )
    parser.add_argument(
        "--dest-lang",
        default="en",
        help="Target language code (default: en)."
    )
    parser.add_argument(
        "--engine",
        default="auto",
        help="Translation engine: 'auto' or 'ollama'."
    )
    parser.add_argument(
        "--dpi",
        type=int,
        default=200,
        help="Rendering resolution (DPI) for PDF translation or re-rendering (default: 200, use 300 for high-res)."
    )
    parser.add_argument(
        "--high-res", "--rerender",
        action="store_true",
        help="Re-render existing PDF(s) into high-resolution versions (300 DPI)."
    )
    parser.add_argument(
        "--delete-source-pdf",
        action="store_true",
        help="Delete original PDF after successful, verified 300 DPI conversion (moved to Recycle Bin by default)."
    )
    parser.add_argument(
        "--find-duplicates",
        action="store_true",
        help="Scan and list duplicate files (superseded lower-res PDFs, converted archives, exact duplicates)."
    )
    parser.add_argument(
        "--clean-duplicates",
        action="store_true",
        help="Scan and delete duplicate files (with confirmation, sent to Recycle Bin)."
    )
    parser.add_argument(
        "--permanent-delete",
        action="store_true",
        help="Permanently delete duplicate files instead of moving them to the Recycle Bin."
    )

    args = parser.parse_args()
    output_dir = Path(args.output) if args.output else None

    # Handle duplicate scan / clean commands
    if args.find_duplicates or args.clean_duplicates:
        search_dirs = [output_dir] if output_dir else [Path.cwd()]
        if args.inputs:
            search_dirs = [Path(p.strip('"\'')) for p in args.inputs]
        print(f"\n[+] Scanning for duplicate and redundant files in: {', '.join(str(d) for d in search_dirs)}...")
        dupes = find_all_duplicates(search_dirs, check_300_dpi=True, check_archives=True, check_exact=True)
        if not dupes:
            print("  ✓ No duplicate or redundant files found.")
            return

        print(f"\nFound {len(dupes)} duplicate/redundant item(s):")
        total_space = sum(d['duplicate_size'] for d in dupes)
        for idx, d in enumerate(dupes, 1):
            print(f"  [{idx}] {d['type_label']}: {d['duplicate_path'].name} ({d['duplicate_size_str']})")
            print(f"      Preserved: {d['kept_path'].name} ({d['kept_size_str']})")
            print(f"      Path: {d['duplicate_path']}")

        print(f"\nTotal Recoverable Disk Space: {format_size(total_space)}")

        if args.clean_duplicates:
            to_trash = not args.permanent_delete
            dest_mode = "Recycle Bin" if (to_trash and (HAS_SEND2TRASH or os.name == "nt")) else "PERMANENT DELETION"
            print(f"\nDisposal Mode: {dest_mode}")
            try:
                confirm = input(f"Proceed with deleting {len(dupes)} duplicate file(s)? [y/N]: ").strip().lower()
                if confirm in ('y', 'yes'):
                    deleted_count = 0
                    for d in dupes:
                        success, msg = safe_delete_path(d['duplicate_path'], to_trash=to_trash)
                        if success:
                            deleted_count += 1
                            print(f"  [✓] {msg}")
                        else:
                            print(f"  [!] {msg}")
                    print(f"\nDone! Safely removed {deleted_count}/{len(dupes)} duplicate file(s).")
                else:
                    print("Duplicate deletion cancelled by user.")
            except KeyboardInterrupt:
                print("\nOperation cancelled.")
        return

    # Safety confirmation if --delete-source specified via command-line
    delete_source = args.delete_source
    if delete_source:
        print("\n" + "!" * 65)
        print("  WARNING: --delete-source flag is active.")
        print("  Original scan folders will be PERMANENTLY deleted after verified PDF creation.")
        print("!" * 65)
        try:
            del_confirm = input("Confirm source folder deletion? [y/N]: ").strip().lower()
            if del_confirm not in ('y', 'yes'):
                print("Folder deletion aborted. Proceeding with conversion only.")
                delete_source = False
        except KeyboardInterrupt:
            print("\nOperation cancelled.")
            return

    # Case 1: Drag & drop or CLI arguments provided (Folders, CBR Archives, or PDF Files)
    if args.inputs:
        folder_targets = []
        archive_targets = []
        pdf_targets = []

        for item_str in args.inputs:
            p = Path(item_str.strip('"').strip("'"))
            if not p.exists():
                print(f"[!] Path does not exist: {p}")
                continue
            if p.is_file():
                ext = p.suffix.lower()
                if ext == '.pdf':
                    pdf_targets.append(p)
                elif ext in ARCHIVE_EXTENSIONS:
                    archive_targets.append(p)
            elif p.is_dir():
                if get_image_files_in_folder(p):
                    folder_targets.append(p)
                else:
                    sub_folders = find_image_folders(p, recursive=True)
                    folder_targets.extend(sub_folders)
                    sub_archives = find_comic_archives(p, recursive=True)
                    archive_targets.extend(sub_archives)
                    # Also look for PDFs in subfolders if requested
                    sub_pdfs = find_pdf_files(p, recursive=True)
                    if sub_pdfs and (args.translate or args.high_res):
                        pdf_targets.extend(sub_pdfs)

        # Process any Comic Archive targets (CBR, CBZ, etc.)
        if archive_targets:
            print(f"\nProcessing {len(archive_targets)} comic archive(s) (CBR/CBZ) to PDF...")
            for idx, arch_p in enumerate(archive_targets, 1):
                print(f"\n--- Archive [{idx}/{len(archive_targets)}]: {arch_p.name} ---")
                def on_arch_prog(cur, tot, msg):
                    print_cli_progress_bar(cur, tot, prefix="Page: ", suffix=msg[:30])
                target_out = resolve_output_dir(arch_p, output_dir, args.preserve_dir_structure, Path.cwd())
                convert_cbr_to_pdf(
                    arch_p,
                    output_dir=target_out,
                    overwrite=args.overwrite,
                    quality=args.quality,
                    page_callback=on_arch_prog,
                    delete_source=delete_source
                )

        # Process any PDF targets (Translation or High-DPI 300 Re-rendering)
        if pdf_targets:
            # If high-res / rerender requested
            if args.high_res or (not args.translate and args.dpi != 200):
                target_dpi = args.dpi if args.dpi != 200 else 300
                print(f"\nProcessing {len(pdf_targets)} PDF file(s) for {target_dpi} DPI high-resolution re-rendering...")

                # Proactive check for already-300 DPI files
                if not args.overwrite:
                    already_300 = []
                    for p in pdf_targets:
                        target_p = resolve_output_dir(p, output_dir, args.preserve_dir_structure, Path.cwd()) / f"{p.stem} [{target_dpi} DPI].pdf"
                        if target_p.exists():
                            already_300.append((p, f"[{target_dpi} DPI] output already exists"))
                        else:
                            is_300, reason = is_pdf_already_300_dpi(p, threshold_dpi=target_dpi - 5)
                            if is_300:
                                already_300.append((p, reason))

                    if already_300:
                        print(f"\n[!] Notice: {len(already_300)} of {len(pdf_targets)} PDF(s) are already {target_dpi} DPI:")
                        for p, reason in already_300[:10]:
                            print(f"    - {p.name} ({reason})")
                        if len(already_300) > 10:
                            print(f"    ... and {len(already_300) - 10} more.")

                        try:
                            choice = input(f"\nOptions: [S]kip already-{target_dpi} DPI / [O]verwrite all / [C]ancel: ").strip().lower()
                        except KeyboardInterrupt:
                            print("\nOperation cancelled.")
                            return
                        if choice in ('c', 'cancel'):
                            print("Operation cancelled.")
                            return
                        elif choice in ('o', 'overwrite'):
                            args.overwrite = True
                        else:
                            skip_set = {p for p, _ in already_300}
                            pdf_targets = [p for p in pdf_targets if p not in skip_set]
                            print(f"Skipping {len(already_300)} already-300 DPI PDF(s).")
                            if not pdf_targets:
                                print(f"[✓] All selected PDFs are already {target_dpi} DPI. Nothing to do!")
                                return

                for idx, pdf_p in enumerate(pdf_targets, 1):
                    print(f"\n--- PDF [{idx}/{len(pdf_targets)}]: {pdf_p.name} ---")
                    def on_pdf_hi_prog(cur, tot, msg):
                        print_cli_progress_bar(cur, tot, prefix=f"Page ({target_dpi} DPI): ", suffix=msg[:30])
                    target_out = resolve_output_dir(pdf_p, output_dir, args.preserve_dir_structure, Path.cwd())
                    convert_pdf_to_high_dpi(
                        pdf_p,
                        output_dir=target_out,
                        target_dpi=target_dpi,
                        quality=args.quality,
                        overwrite=args.overwrite,
                        page_callback=on_pdf_hi_prog,
                        delete_source=args.delete_source_pdf
                    )
            else:
                import translator
                print(f"\nProcessing {len(pdf_targets)} PDF file(s) for translation...")
                for idx, pdf_p in enumerate(pdf_targets, 1):
                    print(f"\n--- PDF [{idx}/{len(pdf_targets)}]: {pdf_p.name} ---")
                    def on_pdf_prog(cur, tot, msg):
                        print_cli_progress_bar(cur, tot, prefix="Page: ", suffix=msg[:30])
                    target_out = resolve_output_dir(pdf_p, output_dir, args.preserve_dir_structure, Path.cwd())
                    try:
                        out_pdf, guide_data = translator.translate_pdf_file(
                            pdf_p,
                            output_dir=target_out,
                            overwrite=args.overwrite,
                            quality=args.quality,
                            mode=args.translate_mode,
                            src_lang=args.src_lang,
                            dest_lang=args.dest_lang,
                            engine=args.engine,
                            dpi=args.dpi,
                            page_callback=on_pdf_prog
                        )
                        if out_pdf:
                            print(f"  [✓] Translated PDF saved: {out_pdf.name}")
                    except Exception as e:
                        print(f"  [!] Error translating '{pdf_p.name}': {e}")

        # Process any Folder targets
        if folder_targets:
            for idx, f in enumerate(folder_targets, 1):
                print(f"\n--- Book [{idx}/{len(folder_targets)}]: {f.name} ---")
                target_out = resolve_output_dir(f, output_dir, args.preserve_dir_structure, Path.cwd())
                convert_folder_to_pdf(
                    f,
                    output_dir=target_out,
                    overwrite=args.overwrite,
                    quality=args.quality,
                    delete_source=delete_source
                )
                if args.translate:
                    create_translated_pdf(
                        f,
                        output_dir=target_out,
                        overwrite=args.overwrite,
                        quality=args.quality,
                        src_lang=args.src_lang,
                        dest_lang=args.dest_lang,
                        engine=args.engine
                    )

        if not folder_targets and not archive_targets and not pdf_targets:
            print("[-] No image folders, comic archives, or PDF files found in provided arguments.")

    # Case 2: --all or --recursive flag specified without inputs
    elif args.all or args.recursive:
        folders = find_image_folders(Path.cwd(), recursive=args.recursive)
        process_batch(
            folders,
            output_dir=output_dir,
            overwrite=args.overwrite,
            delete_source=delete_source,
            preserve_dir_structure=args.preserve_dir_structure,
            root_dir=Path.cwd()
        )

    # Case 3: No arguments -> Run interactive menu
    else:
        run_interactive()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n\n[!] Operation cancelled by user.")
    except Exception as e:
        print(f"\n[!] Unexpected error: {e}")
