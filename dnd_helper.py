#!/usr/bin/env python3
"""
Drag-and-Drop and External App Integration Helper for Artbook & Comic PDF Converter.

Features:
1. Inbound Drop Target: Allows users to drag and drop external photos (JPG, PNG, WEBP, etc.)
   from Windows File Explorer directly onto the visual page editor window or PDF reader.
2. Outbound OLE Drag Source: Allows dragging a page directly from the reader/editor into Photoshop
   or Clip Studio Paint as a standalone PDF document.
3. Direct App Launch: Auto-detects Photoshop (e.g. Adobe Photoshop 2025) and Clip Studio Paint
   and provides one-click launching of single-page PDFs.
4. Single-Page PDF Extraction: Ultra-fast extraction of any page into a temporary or saved PDF.
"""

import os
import sys
import tempfile
import struct
import subprocess
import threading
from pathlib import Path
from typing import Callable, List, Optional, Union
import ctypes
from ctypes import wintypes
import io
from PIL import Image

# Import COM and Windows libraries if available
try:
    import win32gui
    import win32con
    import pythoncom
    from win32com.server import util
    WIN32_AVAILABLE = True
except ImportError:
    WIN32_AVAILABLE = False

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

# Windows shell32 signatures for DragAcceptFiles and DragQueryFile
shell32 = ctypes.windll.shell32
shell32.DragQueryFileW.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
shell32.DragQueryFileW.restype = wintypes.UINT
shell32.DragFinish.argtypes = [wintypes.HANDLE]
shell32.DragFinish.restype = None

# Known executable locations
COMMON_PHOTOSHOP_PATHS = [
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


def find_photoshop_path() -> Optional[Path]:
    """Finds the local Photoshop executable path if installed."""
    for path_str in COMMON_PHOTOSHOP_PATHS:
        p = Path(path_str)
        if p.exists() and p.is_file():
            return p
    # Search in Program Files\Adobe for any Photoshop.exe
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
    from Windows File Explorer using windnd (64-bit safe Windows hook).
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

    # 64-bit safe ctypes fallback if windnd is not available
    try:
        import platform
        widget.update_idletasks()
        hwnd = widget.winfo_id()
        is_64 = platform.architecture()[0] == "64bit"

        if is_64:
            GetWindowLong = ctypes.windll.user32.GetWindowLongPtrW
            SetWindowLong = ctypes.windll.user32.SetWindowLongPtrW
            argtype = ctypes.c_uint64
        else:
            GetWindowLong = ctypes.windll.user32.GetWindowLongW
            SetWindowLong = ctypes.windll.user32.SetWindowLongW
            argtype = ctypes.wintypes.DWORD

        prototype = ctypes.WINFUNCTYPE(argtype, argtype, argtype, argtype, argtype)
        WM_DROPFILES = 0x0233
        GWL_WNDPROC = -4

        def py_drop_proc(h, msg, wp, lp):
            if msg == WM_DROPFILES:
                try:
                    count = shell32.DragQueryFileW(wp, 0xFFFFFFFF, None, 0)
                    files = []
                    for i in range(count):
                        length = shell32.DragQueryFileW(wp, i, None, 0)
                        buf = ctypes.create_unicode_buffer(length + 1)
                        shell32.DragQueryFileW(wp, i, buf, length + 1)
                        files.append(buf.value)
                    shell32.DragFinish(wp)
                    if files:
                        widget.after(10, lambda: on_drop_callback(files))
                except Exception as ex:
                    print(f"Error handling dropped files: {ex}", file=sys.stderr)
                return 0
            return ctypes.windll.user32.CallWindowProcW(old_proc, h, msg, wp, lp)

        cb_proc = prototype(py_drop_proc)
        # Keep reference to prevent GC
        widget._dnd_cb_proc = cb_proc
        shell32.DragAcceptFiles(hwnd, True)
        old_proc = GetWindowLong(hwnd, GWL_WNDPROC)
        SetWindowLong(hwnd, GWL_WNDPROC, cb_proc)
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
                offset = 20 # sizeof(DROPFILES)
                files_str = '\0'.join(self.file_paths) + '\0\0'
                encoded = files_str.encode('utf-16le')
                dropfiles_hdr = struct.pack('IIIIi', offset, 0, 0, 0, 1)
                raw = dropfiles_hdr + encoded
                return (win32con.CF_HDROP, None, pythoncom.DVASPECT_CONTENT, -1, pythoncom.TYMED_HGLOBAL, raw)
            return None


def start_file_drag(file_paths: List[str]):
    """
    Initiates a Windows OLE DoDragDrop operation with CF_HDROP.
    Blocks during the drag-and-drop interaction, then releases.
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


# Cache directory for extracted single-page PDFs for drag/drop to Photoshop
DRAG_TEMP_DIR = Path(tempfile.gettempdir()) / "ArtbookConverter_DragDrops"
DRAG_TEMP_DIR.mkdir(parents=True, exist_ok=True)


def export_page_as_single_pdf(
    source_item: Union[str, Path, Image.Image, tuple],
    page_number: int = 1,
    book_title: str = "Page",
) -> Path:
    """
    Extracts or converts a single page into a standalone .pdf file
    specifically formatted for Photoshop and Clip Studio Paint drag-and-drop.

    source_item can be:
    - (pdf_path, page_idx) tuple
    - str or Path pointing to an image or PDF
    - PIL.Image object
    """
    # Clean book title for filename
    clean_title = "".join(c for c in book_title if c.isalnum() or c in (" ", "_", "-")).strip()
    if not clean_title:
        clean_title = "Book"
    out_pdf_path = DRAG_TEMP_DIR / f"{clean_title}_page_{page_number}.pdf"

    # 1. Existing PDF page tuple
    if isinstance(source_item, (list, tuple)) and len(source_item) == 2:
        src_pdf, page_idx = source_item
        if pdfium:
            src_doc = pdfium.PdfDocument(str(src_pdf))
            new_doc = pdfium.PdfDocument.new()
            new_doc.import_pages(src_doc, [int(page_idx)])
            new_doc.save(str(out_pdf_path))
            new_doc.close()
            src_doc.close()
            return out_pdf_path

    # 2. Existing PDF path
    if isinstance(source_item, (str, Path)) and str(source_item).lower().endswith(".pdf"):
        if pdfium:
            src_doc = pdfium.PdfDocument(str(source_item))
            new_doc = pdfium.PdfDocument.new()
            # If whole pdf has 1 page or export first page
            idx = max(0, min(page_number - 1, len(src_doc) - 1))
            new_doc.import_pages(src_doc, [idx])
            new_doc.save(str(out_pdf_path))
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
        # Fallback with PIL
        with Image.open(img_p) as im:
            rgb_im = im.convert("RGB")
            rgb_im.save(out_pdf_path, "PDF", resolution=300.0)
            return out_pdf_path

    # 4. In-memory PIL Image
    if isinstance(source_item, Image.Image):
        rgb_im = source_item.convert("RGB")
        if img2pdf:
            buf = io.BytesIO()
            rgb_im.save(buf, format="JPEG", quality=98)
            pdf_bytes = img2pdf.convert(buf.getvalue())
            out_pdf_path.write_bytes(pdf_bytes)
            return out_pdf_path
        rgb_im.save(out_pdf_path, "PDF", resolution=300.0)
        return out_pdf_path

    raise ValueError(f"Unsupported source item for single-page PDF export: {source_item}")


def open_pdf_in_photoshop(pdf_path: Union[str, Path]) -> bool:
    """Opens the specified PDF directly in Adobe Photoshop."""
    ps_exe = find_photoshop_path()
    if ps_exe:
        try:
            subprocess.Popen([str(ps_exe), str(Path(pdf_path).resolve())])
            return True
        except Exception as e:
            print(f"Failed to launch Photoshop directly: {e}", file=sys.stderr)

    # Fallback to system default or explorer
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
