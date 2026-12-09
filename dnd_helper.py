#!/usr/bin/env python3
"""
Drag-and-Drop and External Creative App Integration Helper for Artbook & Comic PDF Converter.

Features:
1. Inbound Drop Target: Allows users to drag and drop external photos (JPG, PNG, WEBP, etc.)
   and PDFs from Windows File Explorer or another PDF window directly onto the main GUI,
   visual page editor, or comic reader.
2. Outbound Native Shell OLE Drag Source: Allows dragging single or multiple pages directly
   between PDFs or straight into Adobe Photoshop, Clip Studio Paint, Aseprite, or File Explorer
   as crisp, lossless 300 DPI PNG files.
3. Direct Creative App Launch (PNG Output): Auto-detects Adobe Photoshop, Clip Studio Paint,
   and Aseprite across drives, Steam libraries, and Windows Registry, automatically converting
   added/selected images or PDF pages into lossless PNGs before opening in photo software.
4. Safe Asset Export: Extracts pages and converts images to temporary lossless PNGs (or single-page
   PDFs when explicitly requested) inside DRAG_TEMP_DIR so original library scans are never overwritten.
"""

import io
import logging
import os
import re
import shutil
import string
import struct
import subprocess
import sys
import tempfile
import ctypes
from ctypes import wintypes
from pathlib import Path
from typing import Callable, Iterable, List, Optional, Tuple, Union
from PIL import Image

# Allow large artbook foldouts without DecompressionBombWarning
Image.MAX_IMAGE_PIXELS = None

# Import COM and Windows Shell libraries if available
try:
    import win32con
    import pythoncom
    from win32com.server import util
    WIN32_AVAILABLE = True
except ImportError:
    WIN32_AVAILABLE = False

try:
    from win32com.shell import shell as win32_shell
    WIN32_SHELL_AVAILABLE = True
except ImportError:
    win32_shell = None
    WIN32_SHELL_AVAILABLE = False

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
    logging.getLogger("img2pdf").setLevel(logging.ERROR)
except ImportError:
    img2pdf = None

# Windows shell32, user32, ole32 & kernel32 signatures (64-bit pointer safe)
shell32 = ctypes.windll.shell32
user32 = ctypes.windll.user32
ole32 = ctypes.windll.ole32
kernel32 = ctypes.windll.kernel32


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


IID_IDataObject_GUID = _GUID(
    0x0000010E, 0x0000, 0x0000, (ctypes.c_ubyte * 8)(0xC0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x46)
)
IID_IShellItemArray_GUID = _GUID(
    0xB63EA76D, 0x1F85, 0x456F, (ctypes.c_ubyte * 8)(0xA1, 0x9C, 0x48, 0x15, 0x9E, 0xFA, 0x85, 0x8B)
)
BHID_DataObject_GUID = _GUID(
    0xB8C0BD9F, 0xED24, 0x455C, (ctypes.c_ubyte * 8)(0x83, 0xE6, 0xD5, 0x39, 0x0C, 0x4F, 0xE8, 0xC4)
)

DROPEFFECT_NONE = 0
DROPEFFECT_COPY = 1
DROPEFFECT_MOVE = 2
DROPEFFECT_LINK = 4
DRAGDROP_S_DROP_HR = 0x00040100

shell32.DragAcceptFiles.argtypes = [wintypes.HWND, wintypes.BOOL]
shell32.DragAcceptFiles.restype = None
shell32.DragQueryFileW.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
shell32.DragQueryFileW.restype = wintypes.UINT
shell32.DragFinish.argtypes = [wintypes.HANDLE]
shell32.DragFinish.restype = None
shell32.ILCreateFromPathW.argtypes = [wintypes.LPCWSTR]
shell32.ILCreateFromPathW.restype = ctypes.c_void_p
shell32.ILFindLastID.argtypes = [ctypes.c_void_p]
shell32.ILFindLastID.restype = ctypes.c_void_p
shell32.ILFree.argtypes = [ctypes.c_void_p]
shell32.ILFree.restype = None
shell32.SHCreateDataObject.argtypes = [
    ctypes.c_void_p,
    wintypes.UINT,
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.c_void_p,
    ctypes.POINTER(_GUID),
    ctypes.POINTER(ctypes.c_void_p),
]
shell32.SHCreateDataObject.restype = ctypes.c_long
shell32.SHCreateShellItemArrayFromIDLists.argtypes = [
    wintypes.UINT,
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.POINTER(ctypes.c_void_p),
]
shell32.SHCreateShellItemArrayFromIDLists.restype = ctypes.c_long
shell32.SHDoDragDrop.argtypes = [
    wintypes.HWND,
    ctypes.c_void_p,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
]
shell32.SHDoDragDrop.restype = ctypes.c_long

ole32.OleInitialize.argtypes = [ctypes.c_void_p]
ole32.OleInitialize.restype = ctypes.c_long

user32.ReleaseCapture.argtypes = []
user32.ReleaseCapture.restype = wintypes.BOOL
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostThreadMessageW.restype = wintypes.BOOL
user32.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]
user32.GetCursorPos.restype = wintypes.BOOL
user32.WindowFromPoint.argtypes = [_POINT]
user32.WindowFromPoint.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int

kernel32.GetCurrentThreadId.argtypes = []
kernel32.GetCurrentThreadId.restype = wintypes.DWORD

LRESULT = ctypes.c_ssize_t

# Known executable locations
COMMON_PHOTOSHOP_PATHS = [
    r"C:\Program Files\Adobe\Adobe Photoshop 2027\Photoshop.exe",
    r"C:\Program Files\Adobe\Adobe Photoshop 2026\Photoshop.exe",
    r"C:\Program Files\Adobe\Adobe Photoshop 2025\Photoshop.exe",
    r"C:\Program Files\Adobe\Adobe Photoshop 2024\Photoshop.exe",
    r"C:\Program Files\Adobe\Adobe Photoshop 2023\Photoshop.exe",
    r"C:\Program Files\Adobe\Adobe Photoshop 2022\Photoshop.exe",
    r"C:\Program Files\Adobe\Adobe Photoshop (Beta)\Photoshop.exe",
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

# Re-entrancy guard for active OLE DoDragDrop modal loop
_OLE_DRAG_ACTIVE = False
_OLE_INITIALIZED = False


def _query_app_path_registry(exe_name: str) -> Optional[Path]:
    """Looks up an executable in Windows App Paths registry keys."""
    if winreg is None:
        return None
    subkey = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, subkey) as k:
                val, _ = winreg.QueryValueEx(k, "")
                if val:
                    p = Path(str(val).strip().strip('"'))
                    if p.is_file():
                        return p
        except Exception:
            pass
    return None


def find_photoshop_path() -> Optional[Path]:
    """Finds the local Adobe Photoshop executable path across PATH, Registry, and mounted drives."""
    which_hit = shutil.which("Photoshop") or shutil.which("photoshop")
    if which_hit and Path(which_hit).is_file():
        return Path(which_hit)

    for path_str in COMMON_PHOTOSHOP_PATHS:
        p = Path(path_str)
        if p.is_file():
            return p

    reg_hit = _query_app_path_registry("Photoshop.exe")
    if reg_hit:
        return reg_hit

    # Probe Program Files\Adobe across mounted drives
    adobe_dirs: List[Path] = []
    for letter in string.ascii_uppercase:
        drive_root = f"{letter}:\\"
        if os.path.exists(drive_root):
            for rel in (r"Program Files\Adobe", r"Program Files (x86)\Adobe", r"Adobe"):
                cand = Path(f"{letter}:\\{rel}")
                if cand.is_dir():
                    adobe_dirs.append(cand)

    for b in adobe_dirs:
        try:
            matches = sorted(b.glob("*/Photoshop.exe"), reverse=True)
            for exe in matches:
                if exe.is_file():
                    return exe
        except Exception:
            continue
    return None


def find_clip_studio_path() -> Optional[Path]:
    """Finds the local Clip Studio Paint executable path across PATH, Registry, and mounted drives."""
    which_hit = shutil.which("CLIPStudioPaint")
    if which_hit and Path(which_hit).is_file():
        return Path(which_hit)

    for path_str in COMMON_CSP_PATHS:
        p = Path(path_str)
        if p.is_file():
            return p

    reg_hit = _query_app_path_registry("CLIPStudioPaint.exe")
    if reg_hit:
        return reg_hit

    for letter in string.ascii_uppercase:
        drive_root = f"{letter}:\\"
        if os.path.exists(drive_root):
            for rel in (r"Program Files\CELSYS", r"Program Files (x86)\CELSYS"):
                b = Path(f"{letter}:\\{rel}")
                if b.is_dir():
                    try:
                        for exe in b.glob("**/CLIPStudioPaint.exe"):
                            if exe.is_file():
                                return exe
                    except Exception:
                        continue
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
    Hooks a Tkinter window or widget to accept dropped files (WM_DROPFILES)
    from Windows File Explorer or another PDF window using windnd
    (with a 64-bit pointer-safe ctypes fallback).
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


def _com_release(ptr_val: Optional[int]):
    """Calls IUnknown::Release() on a raw COM interface pointer."""
    if not ptr_val:
        return
    try:
        vtable_ptr = ctypes.cast(ptr_val, ctypes.POINTER(ctypes.c_void_p)).contents.value
        release_addr = ctypes.cast(vtable_ptr, ctypes.POINTER(ctypes.c_void_p))[2]
        RELEASE_FN = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)
        RELEASE_FN(release_addr)(ptr_val)
    except Exception:
        pass


def _create_shell_idataobject_ptr(resolved_paths: List[Path]) -> Optional[int]:
    """
    Builds a native Windows Explorer Shell IDataObject* for one or more files using 64-bit
    shell32 APIs (SHCreateDataObject for same-folder files, or SHCreateShellItemArrayFromIDLists
    across folders), enabling native Windows Explorer drag thumbnails and Desktop / Photoshop drops.
    """
    if not resolved_paths:
        return None

    parents = {p.parent for p in resolved_paths}
    if len(parents) == 1:
        folder_pidl = shell32.ILCreateFromPathW(str(next(iter(parents))))
        if not folder_pidl:
            return None
        file_pidls: List[int] = []
        try:
            child_ptrs = []
            for p in resolved_paths:
                fp = shell32.ILCreateFromPathW(str(p))
                if not fp:
                    return None
                file_pidls.append(fp)
                child_ptrs.append(shell32.ILFindLastID(fp))

            arr = (ctypes.c_void_p * len(child_ptrs))(*child_ptrs)
            pdo = ctypes.c_void_p()
            hr = shell32.SHCreateDataObject(
                folder_pidl,
                len(child_ptrs),
                arr,
                None,
                ctypes.byref(IID_IDataObject_GUID),
                ctypes.byref(pdo),
            )
            if hr >= 0 and pdo.value:
                return pdo.value
        finally:
            for fp in file_pidls:
                shell32.ILFree(fp)
            shell32.ILFree(folder_pidl)
        return None

    # Multi-folder fallback via IShellItemArray::BindToHandler(BHID_DataObject)
    full_pidls: List[int] = []
    psia = ctypes.c_void_p()
    try:
        for p in resolved_paths:
            fp = shell32.ILCreateFromPathW(str(p))
            if fp:
                full_pidls.append(fp)
        if not full_pidls:
            return None
        arr = (ctypes.c_void_p * len(full_pidls))(*full_pidls)
        hr = shell32.SHCreateShellItemArrayFromIDLists(len(full_pidls), arr, ctypes.byref(psia))
        if hr < 0 or not psia.value:
            return None

        # IShellItemArray::BindToHandler is vtable index 3
        vtable_ptr = ctypes.cast(psia.value, ctypes.POINTER(ctypes.c_void_p)).contents.value
        bind_addr = ctypes.cast(vtable_ptr, ctypes.POINTER(ctypes.c_void_p))[3]
        BIND_FN = ctypes.WINFUNCTYPE(
            ctypes.c_long,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.POINTER(_GUID),
            ctypes.POINTER(_GUID),
            ctypes.POINTER(ctypes.c_void_p),
        )
        pdo = ctypes.c_void_p()
        hr2 = BIND_FN(bind_addr)(
            psia.value,
            None,
            ctypes.byref(BHID_DataObject_GUID),
            ctypes.byref(IID_IDataObject_GUID),
            ctypes.byref(pdo),
        )
        if hr2 >= 0 and pdo.value:
            return pdo.value
    finally:
        if psia.value:
            _com_release(psia.value)
        for fp in full_pidls:
            shell32.ILFree(fp)
    return None


def get_top_window_at_cursor() -> Tuple[int, str]:
    """Returns (root_hwnd, window_title) of the top-level window currently under the mouse cursor."""
    pt = _POINT()
    if not user32.GetCursorPos(ctypes.byref(pt)):
        return 0, ""
    hwnd = user32.WindowFromPoint(pt)
    if not hwnd:
        return 0, ""
    GA_ROOT = 2
    root_hwnd = user32.GetAncestor(hwnd, GA_ROOT) or hwnd
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(root_hwnd, buf, 512)
    return int(root_hwnd), buf.value


def get_desktop_dir() -> Path:
    """Resolves the user's true Windows Desktop folder (including OneDrive-redirected Desktops)."""
    if winreg is not None:
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
            ) as k:
                raw_val, _ = winreg.QueryValueEx(k, "Desktop")
                if raw_val:
                    expanded = Path(os.path.expandvars(str(raw_val)))
                    if expanded.is_dir():
                        return expanded
        except Exception:
            pass
    for cand in (
        Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop",
        Path(os.environ.get("OneDrive", "")) / "Desktop" if os.environ.get("OneDrive") else None,
        Path.home() / "Desktop",
    ):
        if cand is not None and cand.is_dir():
            return cand
    return Path.home() / "Desktop"


def copy_files_to_desktop(file_paths: Iterable[Union[str, Path]]) -> List[Path]:
    """
    Copies one or more files (such as exported lossless 300 DPI PNG pages) directly onto the
    user's Windows Desktop, automatically avoiding overwriting existing files.
    """
    desktop = get_desktop_dir()
    desktop.mkdir(parents=True, exist_ok=True)
    copied: List[Path] = []
    for p_in in file_paths:
        src = Path(p_in)
        if not src.is_file():
            continue
        dest = desktop / src.name
        if dest.exists():
            counter = 2
            while True:
                cand = desktop / f"{src.stem} ({counter}){src.suffix}"
                if not cand.exists():
                    dest = cand
                    break
                counter += 1
        shutil.copy2(src, dest)
        copied.append(dest)
    return copied


def is_ole_drag_active() -> bool:
    """Returns True while a modal Windows Shell SHDoDragDrop operation is currently running."""
    return _OLE_DRAG_ACTIVE


def start_file_drag(
    file_paths: List[Union[str, Path]],
    source_hwnd: Optional[int] = None,
) -> bool:
    """
    Initiates a native Windows Shell SHDoDragDrop operation on the active UI thread with
    DROPEFFECT_COPY so dragging a page out onto the Windows Desktop, File Explorer,
    Adobe Photoshop, Clip Studio Paint, Aseprite, or another PDF window shows a real
    Windows Explorer drag thumbnail and copies the lossless PNG file cleanly.

    Returns True if the user completed a drop onto a target.
    """
    global _OLE_DRAG_ACTIVE, _OLE_INITIALIZED
    if not file_paths or _OLE_DRAG_ACTIVE:
        return False

    resolved = [Path(p).resolve() for p in file_paths if p and Path(p).is_file()]
    if not resolved:
        return False

    _OLE_DRAG_ACTIVE = True
    pdo_ptr: Optional[int] = None
    try:
        if not _OLE_INITIALIZED:
            ole32.OleInitialize(None)
            _OLE_INITIALIZED = True

        pdo_ptr = _create_shell_idataobject_ptr(resolved)
        if not pdo_ptr:
            return False

        # Release Tkinter's mouse capture so Windows Shell SHDoDragDrop takes over cursor & drag preview
        try:
            user32.ReleaseCapture()
        except Exception:
            pass

        # If the user already released the left mouse button during high-DPI PNG export,
        # queue WM_LBUTTONUP immediately so SHDoDragDrop finishes without waiting for extra mouse movement.
        VK_LBUTTON = 0x01
        WM_LBUTTONUP = 0x0202
        if not (user32.GetAsyncKeyState(VK_LBUTTON) & 0x8000):
            tid = kernel32.GetCurrentThreadId()
            user32.PostThreadMessageW(tid, WM_LBUTTONUP, 0, 0)

        dw_effect = wintypes.DWORD(0)
        hr = shell32.SHDoDragDrop(
            wintypes.HWND(int(source_hwnd)) if source_hwnd else None,
            ctypes.c_void_p(pdo_ptr),
            None,  # NULL -> Windows Shell creates native C++ IDropSource + Explorer drag image!
            DROPEFFECT_COPY,
            ctypes.byref(dw_effect),
        )
        return bool(hr == DRAGDROP_S_DROP_HR and dw_effect.value != DROPEFFECT_NONE)
    except Exception as e:
        print(f"Error in Windows Shell SHDoDragDrop: {e}", file=sys.stderr)
        return False
    finally:
        if pdo_ptr:
            _com_release(pdo_ptr)
        _OLE_DRAG_ACTIVE = False


# Cache directory for extracted lossless PNGs / single-page PDFs for external app import & drag-drop
DRAG_TEMP_DIR = Path(tempfile.gettempdir()) / "ArtbookConverter_DragDrops"
DRAG_TEMP_DIR.mkdir(parents=True, exist_ok=True)


def _clean_title_slug(book_title: str) -> str:
    clean_title = "".join(c for c in str(book_title) if c.isalnum() or c in (" ", "_", "-")).strip()
    return clean_title if clean_title else "Book"


def _save_pil_as_png(pil_im: Image.Image, out_png_path: Path, dpi: int = 300) -> Path:
    """Saves a PIL image as a lossless PNG with explicit DPI metadata for Photoshop / CSP / Aseprite."""
    out_png_path.parent.mkdir(parents=True, exist_ok=True)
    save_im = pil_im
    close_after = False
    if save_im.mode not in ("RGB", "RGBA", "L", "LA", "P"):
        save_im = save_im.convert("RGBA" if "A" in save_im.mode else "RGB")
        close_after = True
    try:
        save_im.save(out_png_path, format="PNG", dpi=(dpi, dpi))
    finally:
        if close_after:
            save_im.close()
    return out_png_path


def export_page_as_png(
    source_item: Union[str, Path, bytes, Image.Image, tuple],
    page_number: Union[int, str] = 1,
    book_title: Union[str, int] = "Page",
    dpi: int = 300,
) -> Path:
    """
    Exports or converts a PDF page, raw image file (JPG/WEBP/BMP/TIFF/PNG), byte stream,
    or PIL Image into a lossless 300 DPI .png file inside DRAG_TEMP_DIR.

    Used whenever adding/dragging pages or converting images for photo software like
    Adobe Photoshop, Clip Studio Paint, Aseprite, or cross-PDF drag-and-drop, ensuring
    crisp raster import and protecting original library scans from accidental overwrites.
    """
    # Gracefully handle callers that pass (source, title_str, page_num_int)
    if isinstance(page_number, str) and not page_number.isdigit() and isinstance(book_title, int):
        page_number, book_title = book_title, page_number

    try:
        page_num_int = max(1, int(page_number))
    except Exception:
        page_num_int = 1

    clean_title = _clean_title_slug(str(book_title))
    out_png_path = DRAG_TEMP_DIR / f"{clean_title}_page_{page_num_int:03d}.png"
    scale = max(1.0, float(dpi) / 72.0)

    # 1. Existing PDF page tuple (pdf_path, page_idx)
    if isinstance(source_item, (list, tuple)) and len(source_item) == 2:
        src_pdf, page_idx = source_item
        if not pdfium:
            raise RuntimeError("pypdfium2 is required to render PDF pages to PNG.")
        src_doc = pdfium.PdfDocument(str(src_pdf))
        try:
            page = src_doc.get_page(int(page_idx))
            try:
                bitmap = page.render(scale=scale)
                try:
                    pil_im = bitmap.to_pil()
                finally:
                    bitmap.close()
                try:
                    _save_pil_as_png(pil_im, out_png_path, dpi=dpi)
                finally:
                    pil_im.close()
            finally:
                page.close()
        finally:
            src_doc.close()
        return out_png_path

    # 2. Existing PDF path
    if isinstance(source_item, (str, Path)) and str(source_item).lower().endswith(".pdf"):
        if not pdfium:
            raise RuntimeError("pypdfium2 is required to render PDF pages to PNG.")
        src_doc = pdfium.PdfDocument(str(source_item))
        try:
            idx = max(0, min(page_num_int - 1, len(src_doc) - 1))
            page = src_doc.get_page(idx)
            try:
                bitmap = page.render(scale=scale)
                try:
                    pil_im = bitmap.to_pil()
                finally:
                    bitmap.close()
                try:
                    _save_pil_as_png(pil_im, out_png_path, dpi=dpi)
                finally:
                    pil_im.close()
            finally:
                page.close()
        finally:
            src_doc.close()
        return out_png_path

    # 3. Existing image file path (convert JPG/WEBP/BMP/TIFF/etc. or stage PNG in DRAG_TEMP_DIR)
    if isinstance(source_item, (str, Path)) and Path(source_item).is_file():
        img_p = Path(source_item)
        if img_p.suffix.lower() == ".png":
            if img_p.resolve().parent == DRAG_TEMP_DIR.resolve():
                return img_p.resolve()
            shutil.copy2(img_p, out_png_path)
            return out_png_path
        with Image.open(img_p) as im:
            im.load()
            return _save_pil_as_png(im, out_png_path, dpi=dpi)

    # 4. Raw image bytes (e.g. from in-memory CBZ / 7z archive)
    if isinstance(source_item, (bytes, bytearray)):
        with Image.open(io.BytesIO(source_item)) as im:
            im.load()
            return _save_pil_as_png(im, out_png_path, dpi=dpi)

    # 5. In-memory PIL Image (e.g. rotated or AI-upscaled page)
    if isinstance(source_item, Image.Image):
        return _save_pil_as_png(source_item, out_png_path, dpi=dpi)

    raise ValueError(f"Unsupported source item for PNG export: {source_item}")


def ensure_png_for_photo_app(
    paths_or_items: Union[str, Path, Image.Image, tuple, Iterable[Union[str, Path, Image.Image, tuple]]],
    book_title: str = "Image",
    dpi: int = 300,
) -> List[Path]:
    """
    Ensures every provided file path, PDF page, or image is converted/output to a lossless .png
    file inside DRAG_TEMP_DIR before sending to photo software (Photoshop, Clip Studio Paint, Aseprite).
    """
    if isinstance(paths_or_items, (str, Path, bytes, Image.Image)) or (
        isinstance(paths_or_items, tuple) and len(paths_or_items) == 2
    ):
        items = [paths_or_items]
    else:
        items = list(paths_or_items)

    png_paths: List[Path] = []
    for idx, item in enumerate(items, 1):
        if item is None:
            continue
        if isinstance(item, (str, Path)):
            p = Path(item)
            if not p.is_file():
                continue
            ext = p.suffix.lower()
            if ext in (".ase", ".aseprite"):
                png_paths.append(p.resolve())
                continue
            title = p.stem if book_title == "Image" else book_title
            png_paths.append(export_page_as_png(p, page_number=idx, book_title=title, dpi=dpi))
        else:
            png_paths.append(export_page_as_png(item, page_number=idx, book_title=book_title, dpi=dpi))
    return png_paths


def export_page_as_single_pdf(
    source_item: Union[str, Path, Image.Image, tuple],
    page_number: int = 1,
    book_title: str = "Page",
) -> Path:
    """
    Extracts or converts a single page into a standalone .pdf file inside DRAG_TEMP_DIR.
    """
    clean_title = _clean_title_slug(book_title)
    out_pdf_path = DRAG_TEMP_DIR / f"{clean_title}_page_{page_number}.pdf"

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
            try:
                rgb_im.save(out_pdf_path, "PDF", resolution=300.0)
            finally:
                rgb_im.close()
            return out_pdf_path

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


def open_images_in_photoshop(
    image_paths: Union[str, Path, Image.Image, tuple, List[Union[str, Path, Image.Image, tuple]]],
    book_title: str = "Image",
    dpi: int = 300,
) -> Tuple[bool, str]:
    """
    Converts/outputs one or more pages or images to lossless .png files and opens them
    directly in Adobe Photoshop (or the system default photo editor if Photoshop is not detected).
    """
    png_paths = ensure_png_for_photo_app(image_paths, book_title=book_title, dpi=dpi)
    if not png_paths:
        return False, "No valid images or pages were provided to open in Photoshop."

    ps_exe = find_photoshop_path()
    if ps_exe:
        try:
            subprocess.Popen([str(ps_exe), *[str(p) for p in png_paths]])
            return True, f"Opened {len(png_paths)} lossless PNG image(s) in Adobe Photoshop."
        except Exception as e:
            print(f"Failed to launch Photoshop directly: {e}", file=sys.stderr)

    try:
        for p in png_paths:
            os.startfile(str(p))
        return True, f"Exported {len(png_paths)} lossless PNG image(s) and opened in default photo editor."
    except Exception as e:
        return (
            False,
            f"Could not launch Photoshop automatically ({e}).\n\n"
            f"Lossless PNG(s) were saved to:\n{png_paths[0].parent}",
        )


def open_images_in_clip_studio(
    image_paths: Union[str, Path, Image.Image, tuple, List[Union[str, Path, Image.Image, tuple]]],
    book_title: str = "Image",
    dpi: int = 300,
) -> Tuple[bool, str]:
    """
    Converts/outputs one or more pages or images to lossless .png files and opens them
    directly in Clip Studio Paint (or default photo software if CSP is not detected).
    """
    png_paths = ensure_png_for_photo_app(image_paths, book_title=book_title, dpi=dpi)
    if not png_paths:
        return False, "No valid images or pages were provided to open in Clip Studio Paint."

    csp_exe = find_clip_studio_path()
    if csp_exe:
        try:
            subprocess.Popen([str(csp_exe), *[str(p) for p in png_paths]])
            return True, f"Opened {len(png_paths)} lossless PNG image(s) in Clip Studio Paint."
        except Exception as e:
            print(f"Failed to launch Clip Studio Paint directly: {e}", file=sys.stderr)

    try:
        for p in png_paths:
            os.startfile(str(p))
        return True, f"Exported {len(png_paths)} lossless PNG image(s) and opened in default photo editor."
    except Exception as e:
        return (
            False,
            f"Could not launch Clip Studio Paint automatically ({e}).\n\n"
            f"Lossless PNG(s) were saved to:\n{png_paths[0].parent}",
        )


def open_pdf_in_photoshop(path_or_item: Union[str, Path]) -> bool:
    """Backward-compatible helper that converts/exports to PNG and opens in Adobe Photoshop."""
    ok, _ = open_images_in_photoshop(path_or_item)
    return ok


def open_pdf_in_clip_studio(path_or_item: Union[str, Path]) -> bool:
    """Backward-compatible helper that converts/exports to PNG and opens in Clip Studio Paint."""
    ok, _ = open_images_in_clip_studio(path_or_item)
    return ok


def open_images_in_aseprite(
    image_paths: Union[str, Path, List[Union[str, Path]]]
) -> Tuple[bool, str]:
    """
    Converts any non-PNG / non-Aseprite inputs to lossless .png files and opens them directly in Aseprite.
    Returns (launched_ok, status_message).
    """
    if isinstance(image_paths, (str, Path)):
        raw_paths = [Path(image_paths)]
    else:
        raw_paths = [Path(p) for p in image_paths if p]

    staged_paths: List[Path] = []
    for idx, p in enumerate(raw_paths, 1):
        if not p.is_file():
            continue
        if p.suffix.lower() in (".ase", ".aseprite", ".gif"):
            staged_paths.append(p.resolve())
        else:
            staged_paths.append(export_page_as_png(p, page_number=idx, book_title=p.stem))

    if not staged_paths:
        return False, "No valid image files were provided to open in Aseprite."

    ase_exe = find_aseprite_path()
    if ase_exe:
        try:
            subprocess.Popen([str(ase_exe), *[str(p) for p in staged_paths]])
            return True, f"Imported {len(staged_paths)} PNG/sprite image(s) into Aseprite ({ase_exe.name})."
        except Exception as e:
            return False, f"Failed to launch Aseprite ({ase_exe}): {e}"

    return (
        False,
        "Aseprite executable was not found automatically.\n\n"
        f"Exported lossless PNG(s) are ready at:\n{staged_paths[0].parent}",
    )
