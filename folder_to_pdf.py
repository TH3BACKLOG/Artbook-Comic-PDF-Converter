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
import threading
import argparse
from pathlib import Path
from PIL import Image, ImageOps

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
    HAS_IMG2PDF = True
except ImportError:
    HAS_IMG2PDF = False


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
            # Skip hidden / macOS dirs
            dirnames[:] = [d for d in dirnames if not d.startswith('.') and d != '__MACOSX']
            p = Path(dirpath)
            if p != root and get_image_files_in_folder(p):
                image_folders.append(p)
    else:
        for item in root.iterdir():
            if item.is_dir() and not item.name.startswith('.') and item.name != '__MACOSX':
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
                dirnames[:] = [d for d in dirnames if not d.startswith('.') and d != '__MACOSX']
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
                dirnames[:] = [d for d in dirnames if not d.startswith('.') and d != '__MACOSX']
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

    # 3. Try 7-Zip (handles CBR/RAR, 7Z, CBZ, etc.)
    seven_z = find_7z_binary()
    if seven_z:
        try:
            cmd = [seven_z, "e", "-y", f"-o{dest_dir}", str(archive_path)]
            subprocess.run(cmd, capture_output=True, check=False)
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
            subprocess.run(cmd, capture_output=True, check=False)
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
    Returns None if the image file is corrupt or unreadable.
    """
    try:
        img = Image.open(image_path)
        img.load()
        
        # Auto-orient based on EXIF tag (e.g. scanned books or phone photos)
        try:
            img = ImageOps.exif_transpose(img)
        except Exception:
            pass

        # Handle color channels
        if img.mode in ('RGBA', 'LA') or (img.mode == 'P' and 'transparency' in img.info):
            rgba = img.convert('RGBA')
            # Create pure white background
            bg = Image.new('RGB', rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.split()[3])
            return bg
        elif img.mode != 'RGB':
            return img.convert('RGB')
        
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


def delete_source_folder(folder: Path) -> bool:
    """
    Safely removes a source image folder after verified PDF creation.
    Guards against accidental deletion of root or protected workspace directories.
    """
    try:
        resolved = folder.resolve()
        # Safety guards: never delete root, system, or core workspace directories
        if resolved == resolved.parent or resolved.name in (
            "Books", "0. Artbook-Comic-PDF-Converter", "0. Needs Conversion", "0. output"
        ):
            print(f"  [!] Safety check prevented deletion of protected directory: {resolved}")
            return False
        shutil.rmtree(resolved)
        print(f"  [✓] Source folder deleted: {resolved.name}")
        return True
    except Exception as e:
        print(f"  [!] Failed to delete source folder '{folder.name}': {e}")
        return False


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
                    delete_source_folder(folder)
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

        # Close all opened images to free RAM immediately
        for im in valid_imgs:
            im.close()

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
                delete_source_folder(folder)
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

    with tempfile.TemporaryDirectory(prefix="cbr_extract_") as temp_dir_str:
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

        for im in valid_imgs:
            im.close()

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
                try:
                    archive_path.unlink()
                    print(f"  [✓] Source archive deleted: {archive_path.name}")
                except Exception as e:
                    print(f"  [!] Failed to delete source archive: {e}")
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
    cancel_event: threading.Event | None = None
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
            return None

        # Check if source PDF is already 300+ DPI
        already_300, reason = is_pdf_already_300_dpi(pdf_path, threshold_dpi=target_dpi - 5)
        if already_300:
            print(f"[-] Notice: '{pdf_path.name}' is already {target_dpi} DPI ({reason}). Skipped. Use --overwrite to re-render.")
            if page_callback:
                page_callback(1, 1, f"Notice: Already {target_dpi} DPI ({reason})")
            return None

    doc = pdfium.PdfDocument(str(pdf_path))
    total_pages = len(doc)
    if total_pages == 0:
        doc.close()
        return None

    print(f"\n[+] Re-rendering '{pdf_path.name}' at {target_dpi} DPI ({total_pages} pages)...")
    start_time = time.time()
    scale = target_dpi / 72.0

    with tempfile.TemporaryDirectory(prefix="pdf_highres_") as temp_dir_str:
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

                # Render page at 300 DPI
                page_img = doc[idx].render(scale=scale).to_pil()
                img_path = temp_dir / f"page_{idx:05d}.jpg"
                save_q = 98 if quality >= 95 else quality
                page_img.convert("RGB").save(img_path, "JPEG", quality=save_q, subsampling=0)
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

            first_img.close()
            for im in remaining_imgs:
                im.close()

            elapsed = time.time() - start_time
            size_str = format_size(out_pdf_path.stat().st_size)
            if page_callback:
                page_callback(total_pages, total_pages, f"Saved {target_dpi} DPI PDF ({size_str})")
            else:
                print_cli_progress_bar(total_pages, total_pages, prefix="Completed: ", suffix=f"Done in {elapsed:.1f}s")
            print(f"    ✓ High-Resolution {target_dpi} DPI PDF created in {elapsed:.1f}s: {out_pdf_path.name} ({size_str})")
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
    page_callback: callable = None,
    cancel_event: threading.Event | None = None
) -> tuple[Path | None, list[dict]]:
    """
    Optional Scanlation Mode:
    Detects text on each page, translates it, replaces/inpaints the original text in-place,
    and compiles into '<Folder_Name> [English Translated].pdf'.
    Supports cancellation via `cancel_event`.
    Returns (translated_pdf_path, page_translations_list).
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
    out_pdf_path = target_dir / f"{folder.name} [English Translated].pdf"

    if out_pdf_path.exists() and not overwrite:
        if page_callback:
            page_callback(total_images, total_images, "Already exists (Skipped)")
        return out_pdf_path, []

    start_time = time.time()
    translated_imgs = []
    page_data = []

    try:
        for idx, img_path in enumerate(image_paths, 1):
            if cancel_event and cancel_event.is_set():
                for im in translated_imgs:
                    try:
                        im.close()
                    except Exception:
                        pass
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

            # Typeset image and collect metadata
            scanned_img, data = translator.translate_and_typeset_image(
                img_path,
                src_lang=src_lang,
                dest_lang=dest_lang,
                engine=engine
            )
            translated_imgs.append(scanned_img)
            page_data.append(data)

        if cancel_event and cancel_event.is_set():
            for im in translated_imgs:
                try:
                    im.close()
                except Exception:
                    pass
            if out_pdf_path.exists():
                try:
                    out_pdf_path.unlink()
                except Exception:
                    pass
            return None, []

        if not translated_imgs:
            return None, []

        if page_callback:
            page_callback(total_images, total_images, "Compiling Translated PDF...")

        first_img = translated_imgs[0]
        remaining = translated_imgs[1:] if len(translated_imgs) > 1 else []

        first_img.save(
            out_pdf_path,
            "PDF",
            resolution=100.0,
            save_all=True,
            append_images=remaining,
            quality=quality,
            subsampling=0
        )

        # Free image memory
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
    cancel_event: threading.Event | None = None
):
    """Processes a list of folders, showing progress bars and a summary."""
    if not folders:
        print("[-] No image folders found to process.")
        return

    # Check for already-converted books
    existing_pdfs = []
    for f in folders:
        target_dir = output_dir.resolve() if output_dir else f.parent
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
        result = convert_folder_to_pdf(
            folder,
            output_dir=output_dir,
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

    args = parser.parse_args()
    output_dir = Path(args.output) if args.output else None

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
                convert_cbr_to_pdf(
                    arch_p,
                    output_dir=output_dir,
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
                        target_p = (output_dir if output_dir else p.parent) / f"{p.stem} [{target_dpi} DPI].pdf"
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
                    convert_pdf_to_high_dpi(
                        pdf_p,
                        output_dir=output_dir,
                        target_dpi=target_dpi,
                        quality=args.quality,
                        overwrite=args.overwrite,
                        page_callback=on_pdf_hi_prog
                    )
            else:
                import translator
                print(f"\nProcessing {len(pdf_targets)} PDF file(s) for translation...")
                for idx, pdf_p in enumerate(pdf_targets, 1):
                    print(f"\n--- PDF [{idx}/{len(pdf_targets)}]: {pdf_p.name} ---")
                    def on_pdf_prog(cur, tot, msg):
                        print_cli_progress_bar(cur, tot, prefix="Page: ", suffix=msg[:30])
                    try:
                        out_pdf, guide_data = translator.translate_pdf_file(
                            pdf_p,
                            output_dir=output_dir,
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
                convert_folder_to_pdf(
                    f,
                    output_dir=output_dir,
                    overwrite=args.overwrite,
                    quality=args.quality,
                    delete_source=delete_source
                )
                if args.translate:
                    create_translated_pdf(
                        f,
                        output_dir=output_dir,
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
        process_batch(folders, output_dir=output_dir, overwrite=args.overwrite, delete_source=delete_source)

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
