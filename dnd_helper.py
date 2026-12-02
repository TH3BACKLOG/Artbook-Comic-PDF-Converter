#!/usr/bin/env python3
"""
Drag-and-Drop and External Creative App Integration Helper for Artbook & Comic PDF Converter.

Features:
1. Inbound Drop Target: Allows users to drag and drop external photos (JPG, PNG, WEBP, etc.)
   and PDFs from Windows File Explorer directly onto the main GUI, visual page editor, or reader.
2. Outbound OLE Drag Source: Allows dragging pages directly from the reader/editor into Photoshop,
   Clip Studio Paint (as PDF), or Aseprite (as lossless PNG).
3. Direct Creative App Launch: Auto-detects Adobe Photoshop, Clip Studio Paint, and Aseprite
   (Standalone, Steam across drives, and Windows Registry) for one-click page/image importing.
4. Safe Asset Export: Extracts pages to temporary single-page PDFs or lossless PNGs so original
   library scans are never accidentally overwritten.
"""

import io
import os
import re
import shutil
import string
import struct
import subprocess
import sys
import tempfile
import threading
import ctypes
from ctypes import wintypes
from pathlib import Path
from typing import Callable, List, Optional, Tuple, Union
from PIL import Image

# Allow large artbook foldouts without DecompressionBombWarning
Image.MAX_IMAGE_PIXELS = None

# Import COM and Windows libraries if available
try:
    import win32con
    import pythoncom
    from win32com.server import util
    WIN32_AVAILABLE = True
except ImportError:
    WIN32_AVAILABLE = False

try:
    import winreg
except ImportError:
    winreg = None

try:
    import windnd
    WINDND_AVAILABLE = True
except ImportError:
    WINDND_AVAILABLE = False

try:
    import pypdfium2 as pdfium
except ImportError:
    pdfium = None

try:
    import img2pdf
except ImportError:
    img2pdf = None

# Windows shell32 & user32 signatures (64-bit pointer safe)
shell32 = ctypes.windll.shell32
user32 = ctypes.windll.user32

shell32.DragAcceptFiles.argtypes = [wintypes.HWND, wintypes.BOOL]
shell32.DragAcceptFiles.restype = None
shell32.DragQueryFileW.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
shell32.DragQueryFileW.restype = wintypes.UINT
shell32.DragFinish.argtypes = [wintypes.HANDLE]
shell32.DragFinish.restype = None

LRESULT = ctypes.c_ssize_t

# Known executable locations
COMMON_PHOTOSHOP_PATHS = [
    r"C:\Program Files\Adobe\Adobe Photoshop 2026\Photoshop.exe",
    r"C:\Program Files\Adobe\Adobe Photoshop 2025\Photoshop.exe",
    r"C:\Program Files\Adobe\Adobe Photoshop 2024\Photoshop.exe",
    r"C:\Program Files\Adobe\Adobe Photoshop 2023\Photoshop.exe",
    r"C:\Program Files\Adobe\Adobe Photoshop 2022\Photoshop.exe",
    r"C:\Program Files\Adobe\Adobe Photoshop CC 2019\Photoshop.exe",
    r"C:\Program Files (x86)\Adobe\Adobe Photoshop CS6\Photoshop.exe",
]

COMMON_CSP_PATHS = [
    r"C:\Program Files\CELSYS\CLIP STUDIO 1.5\CLIP STUDIO PAINT\CLIPStudioPaint.exe",
    r"C:\Program Files\CELSYS\CLIPStudioPaint\CLIPStudioPaint.exe",
    r"C:\Program Files (x86)\CELSYS\CLIP STUDIO 1.5\CLIP STUDIO PAINT\CLIPStudioPaint.exe",
]

COMMON_ASEPRITE_PATHS = [
    r"C:\Program Files\Aseprite\Aseprite.exe",
    r"C:\Program Files (x86)\Aseprite\Aseprite.exe",
    r"C:\Program Files (x86)\Steam\steamapps\common\Aseprite\Aseprite.exe",
    r"C:\Program Files\Steam\steamapps\common\Aseprite\Aseprite.exe",
]


def find_photoshop_path() -> Optional[Path]:
    """Finds the local Photoshop executable path if installed."""
    for path_str in COMMON_PHOTOSHOP_PATHS:
        p = Path(path_str)
        if p.exists() and p.is_file():
            return p
    for base in [r"C:\Program Files\Adobe", r"C:\Program Files (x86)\Adobe"]:
        b = Path(base)
        if b.exists():
            for exe in b.glob("**/Photoshop.exe"):
                if exe.is_file():
                    return exe
    return None


def find_clip_studio_path() -> Optional[Path]:
    """Finds the local Clip Studio Paint executable path if installed."""
    for path_str in COMMON_CSP_PATHS:
        p = Path(path_str)
        if p.exists() and p.is_file():
            return p
    for base in [r"C:\Program Files\CELSYS", r"C:\Program Files (x86)\CELSYS"]:
        b = Path(base)
        if b.exists():
            for exe in b.glob("**/CLIPStudioPaint.exe"):
                if exe.is_file():
                    return exe
    return None


def find_aseprite_path() -> Optional[Path]:
    """
    Finds the local Aseprite executable path across:
    1. PATH / shutil.which
    2. Standard standalone & Steam install locations (across available drive letters)
    3. LocalAppData user installs
    4. Windows Registry (AsepriteFile file association & Steam App 431730)
    """
    which_hit = shutil.which("aseprite") or shutil.which("Aseprite")
    if which_hit and Path(which_hit).is_file():
        return Path(which_hit)

    candidates = list(COMMON_ASEPRITE_PATHS)
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        candidates.append(str(Path(local_app) / "Programs" / "Aseprite" / "Aseprite.exe"))
        candidates.append(str(Path(local_app) / "Aseprite" / "Aseprite.exe"))

    # Probe SteamLibrary folders across mounted drive letters
    for letter in string.ascii_uppercase:
        drive_root = f"{letter}:\\"
        if os.path.exists(drive_root):
            candidates.append(f"{letter}:\\SteamLibrary\\steamapps\\common\\Aseprite\\Aseprite.exe")
            candidates.append(f"{letter}:\\Steam\\steamapps\\common\\Aseprite\\Aseprite.exe")
            candidates.append(f"{letter}:\\Games\\Steam\\steamapps\\common\\Aseprite\\Aseprite.exe")
            candidates.append(f"{letter}:\\Aseprite\\Aseprite.exe")

    for path_str in candidates:
        try:
            p = Path(path_str)
            if p.is_file():
                return p
        except Exception:
            continue

    # Check Windows Registry (AsepriteFile association & Steam Uninstall entry)
    if winreg is not None:
        reg_cmd_keys = [
            (winreg.HKEY_CURRENT_USER, r"Software\Classes\AsepriteFile\shell\open\command"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Classes\AsepriteFile\shell\open\command"),
        ]
        for hive, subkey in reg_cmd_keys:
            try:
                with winreg.OpenKey(hive, subkey) as k:
                    val, _ = winreg.QueryValueEx(k, "")
                    if val:
                        m = re.search(r'"([^"]+Aseprite\.exe)"', str(val), re.IGNORECASE)
                        exe_str = m.group(1) if m else str(val).split()[0].strip('"')
                        p = Path(exe_str)
                        if p.is_file():
                            return p
            except Exception:
                pass

        steam_keys = [
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Steam App 431730"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\Steam App 431730"),
        ]
        for hive, subkey in steam_keys:
            try:
                with winreg.OpenKey(hive, subkey) as k:
                    loc, _ = winreg.QueryValueEx(k, "InstallLocation")
                    if loc:
                        p = Path(str(loc)) / "Aseprite.exe"
                        if p.is_file():
                            return p
            except Exception:
                pass

    return None


def extract_drop_files(hDrop) -> List[str]:
    """Extracts file paths from a Windows WM_DROPFILES handle."""
    count = shell32.DragQueryFileW(hDrop, 0xFFFFFFFF, None, 0)
    files = []
    for i in range(count):
        length = shell32.DragQueryFileW(hDrop, i, None, 0)
        buf = ctypes.create_unicode_buffer(length + 1)
        shell32.DragQueryFileW(hDrop, i, buf, length + 1)
        files.append(buf.value)
    shell32.DragFinish(hDrop)
    return files


def register_drop_target(widget, on_drop_callback: Callable[[List[str]], None]):
    """
    Hooks a Tkinter window or top-level widget to accept dropped files (WM_DROPFILES)
    from Windows File Explorer using windnd (with a 64-bit pointer-safe ctypes fallback).
    """
    def _safe_callback(files):
        clean_files = []
        for f in files:
            if isinstance(f, bytes):
                try:
                    clean_files.append(f.decode("utf-8"))
                except UnicodeDecodeError:
                    clean_files.append(f.decode("mbcs", errors="ignore"))
            else:
                clean_files.append(str(f))
        if clean_files:
            widget.after(10, lambda: on_drop_callback(clean_files))

    if WINDND_AVAILABLE:
        try:
            widget.update_idletasks()
            windnd.hook_dropfiles(widget, func=_safe_callback, force_unicode=True)
            return
        except Exception as err:
            print(f"windnd hook failed for {widget}: {err}", file=sys.stderr)

    # 64-bit pointer-safe ctypes fallback if windnd is unavailable
    try:
        widget.update_idletasks()
        hwnd = widget.winfo_id()
        is_64 = ctypes.sizeof(ctypes.c_void_p) == 8

        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

        if is_64:
            GetWindowLongPtr = user32.GetWindowLongPtrW
            SetWindowLongPtr = user32.SetWindowLongPtrW
        else:
            GetWindowLongPtr = user32.GetWindowLongW
            SetWindowLongPtr = user32.SetWindowLongW

        GetWindowLongPtr.argtypes = [wintypes.HWND, ctypes.c_int]
        GetWindowLongPtr.restype = ctypes.c_void_p
        SetWindowLongPtr.argtypes = [wintypes.HWND, ctypes.c_int, WNDPROC]
        SetWindowLongPtr.restype = ctypes.c_void_p

        CallWindowProc = user32.CallWindowProcW
        CallWindowProc.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        CallWindowProc.restype = LRESULT

        WM_DROPFILES = 0x0233
        GWL_WNDPROC = -4
        old_proc = GetWindowLongPtr(hwnd, GWL_WNDPROC)
        if not old_proc:
            return

        def py_drop_proc(h, msg, wp, lp):
            if msg == WM_DROPFILES:
                try:
                    files = extract_drop_files(wp)
                    if files:
                        widget.after(10, lambda f=files: on_drop_callback(f))
                except Exception as ex:
                    print(f"Error handling dropped files: {ex}", file=sys.stderr)
                return 0
            return CallWindowProc(old_proc, h, msg, wp, lp)

        cb_proc = WNDPROC(py_drop_proc)
        widget._dnd_cb_proc = cb_proc  # Retain reference to prevent GC
        shell32.DragAcceptFiles(hwnd, True)
        SetWindowLongPtr(hwnd, GWL_WNDPROC, cb_proc)
    except Exception as err:
        print(f"Failed to register drop target for widget {widget}: {err}", file=sys.stderr)


if WIN32_AVAILABLE:
    class DropSource:
        _com_interfaces_ = [pythoncom.IID_IDropSource]
        _public_methods_ = ['QueryContinueDrag', 'GiveFeedback']

        def QueryContinueDrag(self, fEscapePressed, grfKeyState):
            if fEscapePressed:
                return win32con.DRAGDROP_S_CANCEL
            if not (grfKeyState & win32con.MK_LBUTTON):
                return win32con.DRAGDROP_S_DROP
            return win32con.S_OK

        def GiveFeedback(self, dwEffect):
            return win32con.DRAGDROP_S_USEDEFAULTCURSORS

    class FileDataObject:
        _com_interfaces_ = [pythoncom.IID_IDataObject]
        _public_methods_ = [
            'GetData', 'GetDataHere', 'QueryGetData', 'GetCanonicalFormatEtc',
            'SetData', 'EnumFormatEtc', 'DAdvise', 'DUnadvise', 'EnumDAdvise'
        ]

        def __init__(self, file_paths: List[str]):
            self.file_paths = [str(Path(p).resolve()) for p in file_paths]

        def QueryGetData(self, formatetc):
            cf, target, aspect, index, tymed = formatetc
            if cf == win32con.CF_HDROP and (tymed & pythoncom.TYMED_HGLOBAL):
                return win32con.S_OK
            return win32con.DV_E_FORMATETC

        def GetData(self, formatetc):
            cf, target, aspect, index, tymed = formatetc
            if cf == win32con.CF_HDROP and (tymed & pythoncom.TYMED_HGLOBAL):
                offset = 20  # sizeof(DROPFILES)
                files_str = '\0'.join(self.file_paths) + '\0\0'
                encoded = files_str.encode('utf-16le')
                dropfiles_hdr = struct.pack('IIIIi', offset, 0, 0, 0, 1)
                raw = dropfiles_hdr + encoded
                return (win32con.CF_HDROP, None, pythoncom.DVASPECT_CONTENT, -1, pythoncom.TYMED_HGLOBAL, raw)
            return None


def start_file_drag(file_paths: List[str]):
    """
    Initiates a Windows OLE DoDragDrop operation with CF_HDROP.
    """
    if not WIN32_AVAILABLE or not file_paths:
        return

    def _do_drag():
        pythoncom.CoInitialize()
        try:
            ds = util.wrap(DropSource(), pythoncom.IID_IDropSource)
            do = util.wrap(FileDataObject(file_paths), pythoncom.IID_IDataObject)
            pythoncom.DoDragDrop(
                do,
                ds,
                win32con.DROPEFFECT_COPY | win32con.DROPEFFECT_LINK,
            )
        except Exception as e:
            print(f"Error in OLE DoDragDrop: {e}", file=sys.stderr)
        finally:
            pythoncom.CoUninitialize()

    t = threading.Thread(target=_do_drag, daemon=True)
    t.start()


# Cache directory for extracted single-page PDFs / PNGs for external app import & drag-drop
DRAG_TEMP_DIR = Path(tempfile.gettempdir()) / "ArtbookConverter_DragDrops"
DRAG_TEMP_DIR.mkdir(parents=True, exist_ok=True)


def _clean_title_slug(book_title: str) -> str:
    clean_title = "".join(c for c in book_title if c.isalnum() or c in (" ", "_", "-")).strip()
    return clean_title if clean_title else "Book"


def export_page_as_single_pdf(
    source_item: Union[str, Path, Image.Image, tuple],
    page_number: int = 1,
    book_title: str = "Page",
) -> Path:
    """
    Extracts or converts a single page into a standalone .pdf file
    specifically formatted for Photoshop and Clip Studio Paint drag-and-drop.
    """
    clean_title = _clean_title_slug(book_title)
    out_pdf_path = DRAG_TEMP_DIR / f"{clean_title}_page_{page_number}.pdf"

    # 1. Existing PDF page tuple
    if isinstance(source_item, (list, tuple)) and len(source_item) == 2:
        src_pdf, page_idx = source_item
        if pdfium:
            src_doc = pdfium.PdfDocument(str(src_pdf))
            new_doc = pdfium.PdfDocument.new()
            try:
                new_doc.import_pages(src_doc, [int(page_idx)])
                new_doc.save(str(out_pdf_path))
            finally:
                new_doc.close()
                src_doc.close()
            return out_pdf_path

    # 2. Existing PDF path
    if isinstance(source_item, (str, Path)) and str(source_item).lower().endswith(".pdf"):
        if pdfium:
            src_doc = pdfium.PdfDocument(str(source_item))
            new_doc = pdfium.PdfDocument.new()
            try:
                idx = max(0, min(page_number - 1, len(src_doc) - 1))
                new_doc.import_pages(src_doc, [idx])
                new_doc.save(str(out_pdf_path))
            finally:
                new_doc.close()
                src_doc.close()
            return out_pdf_path

    # 3. Existing Image file path
    if isinstance(source_item, (str, Path)) and Path(source_item).is_file():
        img_p = Path(source_item)
        if img2pdf:
            try:
                with open(img_p, "rb") as f:
                    pdf_bytes = img2pdf.convert(f.read())
                out_pdf_path.write_bytes(pdf_bytes)
                return out_pdf_path
            except Exception:
                pass
        with Image.open(img_p) as im:
            rgb_im = im.convert("RGB")
            rgb_im.save(out_pdf_path, "PDF", resolution=300.0)
            rgb_im.close()
            return out_pdf_path

    # 4. In-memory PIL Image
    if isinstance(source_item, Image.Image):
        rgb_im = source_item.convert("RGB")
        try:
            if img2pdf:
                buf = io.BytesIO()
                rgb_im.save(buf, format="JPEG", quality=98, subsampling=0)
                pdf_bytes = img2pdf.convert(buf.getvalue())
                out_pdf_path.write_bytes(pdf_bytes)
                return out_pdf_path
            rgb_im.save(out_pdf_path, "PDF", resolution=300.0)
            return out_pdf_path
        finally:
            rgb_im.close()

    raise ValueError(f"Unsupported source item for single-page PDF export: {source_item}")


def export_page_as_png(
    source_item: Union[str, Path, Image.Image, tuple],
    page_number: int = 1,
    book_title: str = "Page",
    dpi: int = 300,
) -> Path:
    """
    Exports a page or image to a lossless .png file inside DRAG_TEMP_DIR
    specifically suited for importing into Aseprite (which requires raster/sprite
    formats rather than PDF, and preserves raw library scans from accidental edits).
    """
    clean_title = _clean_title_slug(book_title)
    out_png_path = DRAG_TEMP_DIR / f"{clean_title}_page_{page_number:03d}.png"
    scale = max(1.0, float(dpi) / 72.0)

    # 1. Existing PDF page tuple (pdf_path, page_idx)
    if isinstance(source_item, (list, tuple)) and len(source_item) == 2:
        src_pdf, page_idx = source_item
        if not pdfium:
            raise RuntimeError("pypdfium2 is required to render PDF pages for Aseprite.")
        src_doc = pdfium.PdfDocument(str(src_pdf))
        try:
            page = src_doc[int(page_idx)]
            pil_im = page.render(scale=scale).to_pil()
            try:
                pil_im.save(out_png_path, "PNG")
            finally:
                pil_im.close()
        finally:
            src_doc.close()
        return out_png_path

    # 2. Existing PDF path
    if isinstance(source_item, (str, Path)) and str(source_item).lower().endswith(".pdf"):
        if not pdfium:
            raise RuntimeError("pypdfium2 is required to render PDF pages for Aseprite.")
        src_doc = pdfium.PdfDocument(str(source_item))
        try:
            idx = max(0, min(page_number - 1, len(src_doc) - 1))
            pil_im = src_doc[idx].render(scale=scale).to_pil()
            try:
                pil_im.save(out_png_path, "PNG")
            finally:
                pil_im.close()
        finally:
            src_doc.close()
        return out_png_path

    # 3. Existing image file path (copy/convert to temp PNG so original raw asset is preserved)
    if isinstance(source_item, (str, Path)) and Path(source_item).is_file():
        img_p = Path(source_item)
        if img_p.suffix.lower() == ".png":
            shutil.copy2(img_p, out_png_path)
            return out_png_path
        with Image.open(img_p) as im:
            im.load()
            im.save(out_png_path, "PNG")
            return out_png_path

    # 4. In-memory PIL Image (e.g. rotated or AI-upscaled page)
    if isinstance(source_item, Image.Image):
        source_item.save(out_png_path, "PNG")
        return out_png_path

    raise ValueError(f"Unsupported source item for PNG export: {source_item}")


def open_pdf_in_photoshop(pdf_path: Union[str, Path]) -> bool:
    """Opens the specified PDF directly in Adobe Photoshop."""
    ps_exe = find_photoshop_path()
    if ps_exe:
        try:
            subprocess.Popen([str(ps_exe), str(Path(pdf_path).resolve())])
            return True
        except Exception as e:
            print(f"Failed to launch Photoshop directly: {e}", file=sys.stderr)

    try:
        os.startfile(str(Path(pdf_path).resolve()))
        return True
    except Exception as e:
        print(f"Failed to open PDF: {e}", file=sys.stderr)
        return False


def open_pdf_in_clip_studio(pdf_path: Union[str, Path]) -> bool:
    """Opens the specified PDF directly in Clip Studio Paint."""
    csp_exe = find_clip_studio_path()
    if csp_exe:
        try:
            subprocess.Popen([str(csp_exe), str(Path(pdf_path).resolve())])
            return True
        except Exception as e:
            print(f"Failed to launch Clip Studio Paint directly: {e}", file=sys.stderr)

    try:
        os.startfile(str(Path(pdf_path).resolve()))
        return True
    except Exception as e:
        print(f"Failed to open in CSP: {e}", file=sys.stderr)
        return False


def open_images_in_aseprite(
    image_paths: Union[str, Path, List[Union[str, Path]]]
) -> Tuple[bool, str]:
    """
    Opens one or more image files (.png, .jpg, .webp, .gif, .aseprite, etc.) directly in Aseprite.
    Returns (launched_ok, status_message).
    """
    if isinstance(image_paths, (str, Path)):
        paths = [Path(image_paths).resolve()]
    else:
        paths = [Path(p).resolve() for p in image_paths if p]

    paths = [p for p in paths if p.is_file()]
    if not paths:
        return False, "No valid image files were provided to open in Aseprite."

    ase_exe = find_aseprite_path()
    if ase_exe:
        try:
            subprocess.Popen([str(ase_exe), *[str(p) for p in paths]])
            return True, f"Imported {len(paths)} image(s) into Aseprite ({ase_exe.name})."
        except Exception as e:
            return False, f"Failed to launch Aseprite ({ase_exe}): {e}"

    return (
        False,
        "Aseprite executable was not found automatically.\n\n"
        f"Exported lossless PNG(s) are ready at:\n{paths[0].parent}"
    )
