#!/usr/bin/env python3
"""
Artbook & Comic Reader (Sumatra PDF alternative) for Artbook & Comic PDF Converter.

Features:
1. Fast, high-fidelity PDF and comic archive reader powered by pypdfium2 and Pillow.
2. Single Page & Double Page Spread reading modes (Manga Right-to-Left & Western Left-to-Right).
3. Smooth Zoom & Pan: Debounced resize, instant interactive zoom + Lanczos settle, and drag-panning when zoomed.
4. Smooth AI Page Upscaling: Multi-mode edge-directed upscaling (2x Smooth, 2x Crisp, 4x Ultra, Auto-Upscale)
   for both single pages and double-page spreads.
5. External Creative App Integration: One-click export & launch into Aseprite, Adobe Photoshop,
   and Clip Studio Paint as lossless 300 DPI PNGs, plus native Shell OLE PNG drag-and-drop into
   photo software or other open PDFs.
"""

import contextlib
import io
import os
import re
import subprocess
import sys
import zipfile
import tempfile
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union
import tkinter as tk
from tkinter import ttk, messagebox
from PIL import Image, ImageTk

# Allow large artbook foldouts without DecompressionBombWarning
Image.MAX_IMAGE_PIXELS = None

# Project imports
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import dnd_helper
import tts_helper
import upscale_helper

try:
    import pypdfium2 as pdfium
except ImportError:
    pdfium = None

try:
    from book_editor import BookEditorWindow, get_active_editors as get_active_book_editors
except ImportError:
    BookEditorWindow = None
    get_active_book_editors = None

try:
    from folder_to_pdf import extract_archive_images, find_archive_tool
except ImportError:
    extract_archive_images = None
    find_archive_tool = None


SUPPORTED_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".jp2", ".gif"}


class _ComicReaderBase:
    """Shared implementation for both standalone ComicReaderWindow and embedded ComicReaderPanel."""

    RAW_CACHE_MAX = 12
    _is_embedded_panel = False

    def _init_reader(
        self,
        parent: tk.Misc,
        book_source: Union[str, Path],
        dark_mode: bool = True,
        initial_page: int = 0,
    ):
        self.parent = parent
        self.book_source = Path(book_source)
        self.dark_mode = dark_mode
        self.current_page = max(0, initial_page)

        # Reader state
        self.spread_mode = "single"  # "single" or "double"
        self.spread_offset = "cover_alone"  # "cover_alone", "paired", or "cover_and_back"
        self.cover_alone_in_spread = True
        self.reading_direction = "ltr"  # "ltr" (left-to-right default: lower page on left) or "rtl" (manga)
        self._spread_groups_cache: Optional[Tuple[Tuple[int, str], List[List[int]]]] = None
        self.zoom_mode = "fit_window"  # "fit_window", "fit_width", "fit_height", "100%", "custom"
        self.zoom_factor = 1.0
        self.is_fullscreen = False
        self.show_sidebar = False

        # TTS & Smooth Upscale State
        self.narrator: Optional[tts_helper.BookTTSNarrator] = None
        self._upscaled_cache: Dict[int, Image.Image] = {}
        self._upscale_bypass: set[int] = set()
        self.upscale_mode = "smooth"
        self.upscale_scale = 2
        self.auto_upscale_var = tk.BooleanVar(value=False)
        self._upscaling_in_flight: set[int] = set()
        self._temp_cleanup_dir: Optional[tempfile.TemporaryDirectory] = None

        # Data sources & LRU caches for smooth navigation/zoom
        self.pdf_doc: Optional["pdfium.PdfDocument"] = None  # In-memory archive PDFs only
        self._disk_pdf_path: Optional[Path] = None
        self._disk_pdf_sig: Optional[Tuple[int, int]] = None
        self._archive_pdf_list: List[str] = []
        self._archive_pdf_index: int = 0
        self._archive_pdf_kind: str = ""  # "zip" or "7z"
        self.image_entries: List[Union[Path, bytes, Image.Image]] = []
        self.total_pages = 0
        self.page_labels: List[str] = []
        self._raw_page_cache: "OrderedDict[int, Image.Image]" = OrderedDict()
        self._page_dims_cache: Dict[int, Tuple[int, int]] = {}
        self._sidebar_photos: List[ImageTk.PhotoImage] = []

        # Rendered display cache & debounce handles
        self.cached_display_photo: Optional[ImageTk.PhotoImage] = None
        self.cached_page_image: Optional[Image.Image] = None
        self._composed_key = None
        self._last_canvas_size: Tuple[int, int] = (0, 0)
        self._resize_after_id: Optional[str] = None
        self._hq_settle_after_id: Optional[str] = None
        self._is_zoomed_scrollable = False

        # Drag / Pan state
        self.drag_start_x = 0
        self.drag_start_y = 0
        self._did_pan_or_drag = False
        self._drag_out_started = False

        if not self._is_embedded_panel:
            self.title(f"Artbook & Comic Reader - {self.book_source.name}")
            self.geometry("1180x860")
            self.minsize(640, 460)

        self._setup_theme()
        self._build_ui()
        if not self._is_embedded_panel:
            dnd_helper.register_drop_target(self, self._on_reader_files_dropped)
            self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._load_book()

    def _setup_theme(self):
        if self.dark_mode:
            self.bg_color = "#181818"
            self.canvas_bg = "#111111"
            self.bar_bg = "#222222"
            self.btn_bg = "#333333"
            self.btn_active_bg = "#007acc"
            self.text_color = "#e0e0e0"
            self.text_muted = "#888888"
            self.accent_color = "#007acc"
        else:
            self.bg_color = "#f0f0f0"
            self.canvas_bg = "#e6e6e6"
            self.bar_bg = "#ffffff"
            self.btn_bg = "#e0e0e0"
            self.btn_active_bg = "#005fb8"
            self.text_color = "#111111"
            self.text_muted = "#555555"
            self.accent_color = "#005fb8"

        self.configure(bg=self.bg_color)

    def _build_ui(self):
        # 1. Top Navigation & Tool Bar
        self.top_bar = tk.Frame(self, bg=self.bar_bg, pady=4, padx=8, bd=1, relief=tk.SOLID)
        self.top_bar.pack(side=tk.TOP, fill=tk.X)

        # Left controls: Sidebar toggle & Book Title
        left_box = tk.Frame(self.top_bar, bg=self.bar_bg)
        left_box.pack(side=tk.LEFT)

        self.btn_sidebar = tk.Button(
            left_box,
            text="📑 Thumbnails",
            command=self.toggle_sidebar,
            font=("Segoe UI", 9),
            bg=self.btn_bg,
            fg=self.text_color,
            relief=tk.FLAT,
            padx=7,
            pady=3,
            cursor="hand2",
        )
        self.btn_sidebar.pack(side=tk.LEFT, padx=2)

        self.lbl_title = tk.Label(
            left_box,
            text=self.book_source.name[:28] + ("…" if len(self.book_source.name) > 28 else ""),
            font=("Segoe UI", 10, "bold"),
            bg=self.bar_bg,
            fg=self.text_color,
        )
        self.lbl_title.pack(side=tk.LEFT, padx=8)

        # Multi-PDF archive switcher (shown automatically when a .zip or .7z contains 2+ PDFs)
        self.archive_pdf_var = tk.StringVar(value="")
        self.cmb_archive_pdf = ttk.Combobox(
            left_box,
            textvariable=self.archive_pdf_var,
            state="readonly",
            width=26,
        )
        self.cmb_archive_pdf.bind("<<ComboboxSelected>>", self._on_archive_pdf_selected)

        # Center controls: Page Navigation
        center_box = tk.Frame(self.top_bar, bg=self.bar_bg)
        center_box.pack(side=tk.LEFT, expand=True)

        self.btn_prev = tk.Button(
            center_box,
            text="◀ Prev",
            command=self.prev_page,
            font=("Segoe UI", 9, "bold"),
            bg=self.btn_bg,
            fg=self.text_color,
            relief=tk.FLAT,
            padx=7,
            pady=3,
            cursor="hand2",
        )
        self.btn_prev.pack(side=tk.LEFT, padx=3)

        self.ent_page = tk.Entry(
            center_box,
            width=5,
            justify="center",
            font=("Segoe UI", 10, "bold"),
            bg=self.bg_color,
            fg=self.text_color,
            insertbackground=self.text_color,
        )
        self.ent_page.pack(side=tk.LEFT, padx=2)
        self.ent_page.bind("<Return>", lambda e: self._jump_to_page_input())

        self.lbl_page_total = tk.Label(
            center_box,
            text="/ 0",
            font=("Segoe UI", 10),
            bg=self.bar_bg,
            fg=self.text_color,
        )
        self.lbl_page_total.pack(side=tk.LEFT, padx=3)

        self.btn_next = tk.Button(
            center_box,
            text="Next ▶",
            command=self.next_page,
            font=("Segoe UI", 9, "bold"),
            bg=self.btn_bg,
            fg=self.text_color,
            relief=tk.FLAT,
            padx=7,
            pady=3,
            cursor="hand2",
        )
        self.btn_next.pack(side=tk.LEFT, padx=3)

        # Right controls: Layout, Zoom, Upscale, Edit, TTS, Aseprite & Photoshop
        right_box = tk.Frame(self.top_bar, bg=self.bar_bg)
        right_box.pack(side=tk.RIGHT)

        self.btn_spread = tk.Button(
            right_box,
            text="📄 Single",
            command=self.toggle_spread_mode,
            font=("Segoe UI", 9),
            bg=self.btn_bg,
            fg=self.text_color,
            relief=tk.FLAT,
            padx=6,
            pady=3,
            cursor="hand2",
        )
        self.btn_spread.pack(side=tk.LEFT, padx=2)

        self.btn_spread_offset = tk.Button(
            right_box,
            text="★ Cover Alone",
            command=self.cycle_spread_offset,
            font=("Segoe UI", 9),
            bg=self.btn_bg,
            fg=self.text_color,
            relief=tk.FLAT,
            padx=6,
            pady=3,
            cursor="hand2",
            state=tk.DISABLED,
        )
        self.btn_spread_offset.pack(side=tk.LEFT, padx=2)

        self.btn_direction = tk.Button(
            right_box,
            text="📖 LTR →",
            command=self.toggle_direction,
            font=("Segoe UI", 9),
            bg=self.btn_bg,
            fg=self.text_color,
            relief=tk.FLAT,
            padx=6,
            pady=3,
            cursor="hand2",
        )
        self.btn_direction.pack(side=tk.LEFT, padx=2)

        self.btn_zoom = tk.Button(
            right_box,
            text="🔍 Fit Window",
            command=self.cycle_zoom_mode,
            font=("Segoe UI", 9),
            bg=self.btn_bg,
            fg=self.text_color,
            relief=tk.FLAT,
            padx=6,
            pady=3,
            cursor="hand2",
        )
        self.btn_zoom.pack(side=tk.LEFT, padx=2)

        self.btn_fullscreen = tk.Button(
            right_box,
            text="⛶",
            command=self.toggle_fullscreen,
            font=("Segoe UI", 9, "bold"),
            bg=self.btn_bg,
            fg=self.text_color,
            relief=tk.FLAT,
            padx=6,
            pady=3,
            cursor="hand2",
        )
        self.btn_fullscreen.pack(side=tk.LEFT, padx=2)

        self.btn_edit = tk.Button(
            right_box,
            text="✏️ Edit",
            command=self.open_book_editor,
            font=("Segoe UI", 9, "bold"),
            bg="#2ea44f" if self.dark_mode else "#1f883d",
            fg="white",
            relief=tk.FLAT,
            padx=7,
            pady=3,
            cursor="hand2",
        )
        self.btn_edit.pack(side=tk.LEFT, padx=2)

        # Smooth AI Upscale Button (left-click toggles/runs, right-click opens preset menu)
        self.btn_upscale = tk.Button(
            right_box,
            text="✨ Smooth Upscale",
            command=self.upscale_current_page,
            font=("Segoe UI", 9, "bold"),
            bg="#6f42c1" if self.dark_mode else "#8250df",
            fg="white",
            relief=tk.FLAT,
            padx=7,
            pady=3,
            cursor="hand2",
        )
        self.btn_upscale.pack(side=tk.LEFT, padx=2)
        self.btn_upscale.bind("<Button-3>", self._show_upscale_menu)

        self.btn_tts = tk.Button(
            right_box,
            text="🔊 TTS",
            command=self.toggle_tts,
            font=("Segoe UI", 9, "bold"),
            bg="#d29922" if self.dark_mode else "#bf8700",
            fg="black" if self.dark_mode else "white",
            relief=tk.FLAT,
            padx=7,
            pady=3,
            cursor="hand2",
        )
        self.btn_tts.pack(side=tk.LEFT, padx=2)

        # Aseprite Direct Import Button (PNG)
        self.btn_aseprite = tk.Button(
            right_box,
            text="👾 Aseprite",
            command=self.open_current_in_aseprite,
            font=("Segoe UI", 9, "bold"),
            bg="#5c3d6e" if self.dark_mode else "#7d5295",
            fg="#ffffff",
            relief=tk.FLAT,
            padx=7,
            pady=3,
            cursor="hand2",
        )
        self.btn_aseprite.pack(side=tk.LEFT, padx=2)

        # Photoshop Launch Button (Lossless PNG)
        self.btn_photoshop = tk.Button(
            right_box,
            text="🎨 Photoshop (PNG)",
            command=self.open_current_in_photoshop,
            font=("Segoe UI", 9, "bold"),
            bg="#001e36" if self.dark_mode else "#31a8ff",
            fg="#31a8ff" if self.dark_mode else "#ffffff",
            relief=tk.FLAT,
            padx=7,
            pady=3,
            cursor="hand2",
        )
        self.btn_photoshop.pack(side=tk.LEFT, padx=2)

        # 2. Main Center Body (Thumbnail Sidebar + Canvas)
        self.body_frame = tk.Frame(self, bg=self.canvas_bg)
        self.body_frame.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        self.sidebar_frame = tk.Frame(self.body_frame, bg=self.bar_bg, width=170)
        self.sidebar_canvas = tk.Canvas(self.sidebar_frame, bg=self.bar_bg, highlightthickness=0, width=160)
        self.sidebar_scroll = ttk.Scrollbar(self.sidebar_frame, orient=tk.VERTICAL, command=self.sidebar_canvas.yview)
        self.sidebar_canvas.configure(yscrollcommand=self.sidebar_scroll.set)

        self.sidebar_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.sidebar_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.canvas = tk.Canvas(
            self.body_frame,
            bg=self.canvas_bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
            xscrollincrement=1,
            yscrollincrement=1,
        )
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        # 3. Bottom Scrub Bar & Status
        self.bottom_bar = tk.Frame(self, bg=self.bar_bg, pady=3, padx=12, bd=1, relief=tk.SOLID)
        self.bottom_bar.pack(side=tk.BOTTOM, fill=tk.X)

        self.slider_var = tk.DoubleVar(value=1.0)
        self.scrub_slider = ttk.Scale(
            self.bottom_bar,
            from_=1,
            to=100,
            orient=tk.HORIZONTAL,
            variable=self.slider_var,
            command=self._on_slider_scrub,
        )
        self.scrub_slider.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=8)

        self.chk_auto_upscale = tk.Checkbutton(
            self.bottom_bar,
            text="Auto-Upscale",
            variable=self.auto_upscale_var,
            command=self._on_toggle_auto_upscale,
            bg=self.bar_bg,
            fg=self.text_color,
            selectcolor=self.bg_color,
            activebackground=self.bar_bg,
            activeforeground=self.text_color,
            font=("Segoe UI", 8),
            cursor="hand2",
        )
        self.chk_auto_upscale.pack(side=tk.LEFT, padx=4)

        self.tts_auto_flip_var = tk.BooleanVar(value=True)
        self.chk_auto_flip = tk.Checkbutton(
            self.bottom_bar,
            text="Auto-Flip (TTS)",
            variable=self.tts_auto_flip_var,
            bg=self.bar_bg,
            fg=self.text_color,
            selectcolor=self.bg_color,
            activebackground=self.bar_bg,
            activeforeground=self.text_color,
            font=("Segoe UI", 8),
            cursor="hand2",
        )
        self.chk_auto_flip.pack(side=tk.LEFT, padx=4)

        self.lbl_footer = tk.Label(
            self.bottom_bar,
            text="Tip: Drag page out to another PDF or Photoshop (as PNG) • Click edges to flip • Ctrl+Wheel = Zoom",
            font=("Segoe UI", 8),
            bg=self.bar_bg,
            fg=self.text_muted,
        )
        self.lbl_footer.pack(side=tk.RIGHT, padx=8)

        # Canvas Events
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.canvas.bind("<ButtonPress-1>", self._on_canvas_press)
        self.canvas.bind("<B1-Motion>", self._on_canvas_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_canvas_release)
        self.canvas.bind("<ButtonPress-2>", self._on_pan_start)
        self.canvas.bind("<B2-Motion>", self._on_pan_move)
        self.canvas.bind("<Button-3>", self._show_canvas_context_menu)
        self.canvas.bind("<MouseWheel>", self._on_mousewheel)

        # Global Keyboard Navigation
        self.bind("<Right>", lambda e: self._on_key_right())
        self.bind("<Left>", lambda e: self._on_key_left())
        self.bind("<d>", lambda e: self._on_key_right())
        self.bind("<a>", lambda e: self._on_key_left())
        self.bind("<space>", lambda e: self.next_page())
        self.bind("<Shift-space>", lambda e: self.prev_page())
        self.bind("<Prior>", lambda e: self.prev_page())
        self.bind("<Next>", lambda e: self.next_page())
        self.bind("<Home>", lambda e: self.jump_to_page(0))
        self.bind("<End>", lambda e: self.jump_to_page(self.total_pages - 1))
        self.bind("<f>", lambda e: self.toggle_fullscreen())
        self.bind("<F11>", lambda e: self.toggle_fullscreen())
        self.bind("<Escape>", lambda e: self.exit_fullscreen())
        self.bind("<Control-c>", lambda e: self.copy_page_to_clipboard())
        self.bind("<u>", lambda e: self.upscale_current_page())
        self.bind("<c>", lambda e: self.cycle_spread_offset())
        self.bind("<o>", lambda e: self.cycle_spread_offset())
        self.bind("<FocusIn>", self._on_window_focus_in)

    def _on_canvas_configure(self, event):
        new_size = (event.width, event.height)
        if new_size == self._last_canvas_size:
            return
        self._last_canvas_size = new_size
        if self._resize_after_id:
            try:
                self.after_cancel(self._resize_after_id)
            except Exception:
                pass
        self._resize_after_id = self.after(16, lambda: self.render_current_view(fast_preview=True))

    @staticmethod
    def _get_file_sig(path: Path) -> Optional[Tuple[int, int]]:
        try:
            st = path.stat()
            return (st.st_mtime_ns, st.st_size)
        except Exception:
            return None

    @contextlib.contextmanager
    def _borrow_pdf_doc(self):
        """Yields an open PdfDocument while ensuring disk handles are closed immediately."""
        if self.pdf_doc is not None:
            yield self.pdf_doc
            return
        if self._disk_pdf_path is not None and pdfium and self._disk_pdf_path.is_file():
            doc = pdfium.PdfDocument(str(self._disk_pdf_path))
            try:
                yield doc
            finally:
                doc.close()
            return
        yield None

    def _release_pdf_handles(self):
        """Releases any open in-memory or disk PDF document handles."""
        if self.pdf_doc is not None:
            try:
                self.pdf_doc.close()
            except Exception:
                pass
            self.pdf_doc = None

    def _on_reader_files_dropped(self, file_paths: List[str]):
        """Opens a dropped PDF, comic archive, or folder in the standalone Reader window."""
        for p_str in file_paths:
            p = Path(p_str)
            if p.exists():
                self.book_source = p
                self.current_page = 0
                if not self._is_embedded_panel:
                    self.title(f"Artbook & Comic Reader - {self.book_source.name}")
                self.lbl_title.config(
                    text=self.book_source.name[:28] + ("…" if len(self.book_source.name) > 28 else "")
                )
                self._upscaled_cache.clear()
                self._upscale_bypass.clear()
                self._load_book()
                if self.show_sidebar:
                    self._populate_sidebar_thumbnails()
                break

    def _on_window_focus_in(self, event):
        """Auto-reloads disk PDF if it was modified externally while the Reader was open."""
        if event.widget is not self or self._disk_pdf_path is None:
            return
        new_sig = self._get_file_sig(self._disk_pdf_path)
        if new_sig is not None and self._disk_pdf_sig is not None and new_sig != self._disk_pdf_sig:
            self._upscaled_cache.clear()
            self._upscale_bypass.clear()
            self._load_book()

    @staticmethod
    def _natural_sort_key(text: str):
        return [int(c) if c.isdigit() else c.lower() for c in re.split(r'(\d+)', text)]

    @staticmethod
    def _is_valid_archive_member(name: str, exts: set) -> bool:
        if not name or name.endswith(("/", "\\")):
            return False
        norm = name.replace("\\", "/")
        parts = [pt for pt in norm.split("/") if pt]
        if any(pt == "__MACOSX" or pt.startswith("._") for pt in parts):
            return False
        return Path(norm).suffix.lower() in exts

    def _populate_pdf_doc_state(self, raw_pdf_bytes: bytes, title_text: str):
        """Loads raw PDF bytes into pypdfium2 and pre-caches page dimensions for fast spread layout."""
        self._release_pdf_handles()
        self.pdf_doc = pdfium.PdfDocument(raw_pdf_bytes)
        self.total_pages = len(self.pdf_doc)
        self._page_dims_cache.clear()
        for i in range(self.total_pages):
            try:
                pw, ph = self.pdf_doc.get_page_size(i)
                self._page_dims_cache[i] = (int(pw * 2), int(ph * 2))
            except Exception:
                pass
        self.page_labels = [f"Page {i + 1}" for i in range(self.total_pages)]
        self.lbl_title.config(text=title_text)

    @staticmethod
    def _list_7z_members(archive_path: Path) -> Tuple[List[str], bool]:
        """
        Lists all member paths inside a .7z/.cb7 archive.
        Returns (names, used_cli_fallback).
        """
        try:
            import py7zr
            with py7zr.SevenZipFile(archive_path, mode="r") as sz:
                return list(sz.getnames()), False
        except Exception:
            pass

        tool_info = find_archive_tool() if find_archive_tool else None
        if not tool_info or tool_info[0] != "7z":
            raise RuntimeError("Could not read 7z archive via py7zr and 7-Zip CLI is not installed.")
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        proc = subprocess.run(
            [tool_info[1], "l", "-slt", "-ba", str(archive_path)],
            capture_output=True,
            text=True,
            errors="replace",
            creationflags=creationflags,
        )
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip() or proc.stdout.strip() or "7z list failed.")
        names: List[str] = []
        for line in proc.stdout.splitlines():
            if line.startswith("Path = "):
                val = line[len("Path = "):].strip()
                if val:
                    names.append(val)
        return names, True

    @staticmethod
    def _extract_7z_member_bytes(archive_path: Path, member_name: str, prefer_cli: bool = False) -> bytes:
        """Extracts a single member from a .7z/.cb7 archive into memory (py7zr with 7z CLI fallback)."""
        if not prefer_cli:
            try:
                import py7zr
                with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
                    with py7zr.SevenZipFile(archive_path, mode="r") as sz:
                        sz.extract(path=td, targets=[member_name])
                    target_file = Path(td) / member_name
                    if target_file.is_file():
                        return target_file.read_bytes()
            except Exception:
                pass

        tool_info = find_archive_tool() if find_archive_tool else None
        if not tool_info or tool_info[0] != "7z":
            raise RuntimeError(f"Failed to extract '{member_name}' from 7z archive.")
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            proc = subprocess.run(
                [tool_info[1], "x", "-y", f"-o{td}", str(archive_path), member_name],
                capture_output=True,
                text=True,
                errors="replace",
                creationflags=creationflags,
            )
            if proc.returncode != 0:
                raise RuntimeError(proc.stderr.strip() or proc.stdout.strip() or "7z extract failed.")
            cand = Path(td) / member_name
            if cand.is_file():
                return cand.read_bytes()
            # Fallback: find matching extracted file by basename
            matches = [p for p in Path(td).rglob("*") if p.is_file() and p.name.lower() == Path(member_name).name.lower()]
            if matches:
                return matches[0].read_bytes()
            raise FileNotFoundError(f"Extracted member '{member_name}' not found.")

    def _update_archive_pdf_switcher(self):
        """Shows or hides the multi-PDF switcher combobox in the Reader top bar."""
        if not hasattr(self, "cmb_archive_pdf"):
            return
        if len(self._archive_pdf_list) > 1:
            total_pdfs = len(self._archive_pdf_list)
            labels = [
                f"📄 {i + 1}/{total_pdfs}: {Path(n).name}"
                for i, n in enumerate(self._archive_pdf_list)
            ]
            self.cmb_archive_pdf["values"] = labels
            idx = max(0, min(self._archive_pdf_index, total_pdfs - 1))
            self.archive_pdf_var.set(labels[idx])
            if not self.cmb_archive_pdf.winfo_ismapped():
                self.cmb_archive_pdf.pack(side=tk.LEFT, padx=(4, 6))
        else:
            if self.cmb_archive_pdf.winfo_ismapped():
                self.cmb_archive_pdf.pack_forget()

    def _on_archive_pdf_selected(self, _event=None):
        """Switches to another embedded PDF inside the currently open .zip or .7z archive."""
        if not self._archive_pdf_list or not pdfium:
            return
        idx = self.cmb_archive_pdf.current()
        if idx < 0 or idx >= len(self._archive_pdf_list) or idx == self._archive_pdf_index:
            return
        member_name = self._archive_pdf_list[idx]
        try:
            if self._archive_pdf_kind == "zip":
                with zipfile.ZipFile(self.book_source, "r") as zf:
                    raw_pdf_bytes = zf.read(member_name)
            elif self._archive_pdf_kind == "7z":
                raw_pdf_bytes = self._extract_7z_member_bytes(self.book_source, member_name)
            else:
                return
            self._archive_pdf_index = idx
            self.current_page = 0
            self._raw_page_cache.clear()
            self._upscaled_cache.clear()
            self._upscale_bypass.clear()
            self._spread_groups_cache = None
            self._composed_key = None
            title = f"{self.book_source.stem[:20]} [{Path(member_name).stem[:14]}]"
            self._populate_pdf_doc_state(raw_pdf_bytes, title)
            self.lbl_page_total.config(text=f"/ {self.total_pages}")
            self.render_current_view()
            if self.show_sidebar:
                self._populate_sidebar_thumbnails()
        except Exception as err:
            messagebox.showerror("Error Switching Embedded PDF", str(err))

    def _load_book(self):
        """Loads pages from PDF, Folder, or Comic/Archive file (CBZ, ZIP, 7Z, CB7, CBR, RAR)."""
        self._release_pdf_handles()
        self._disk_pdf_path = None
        self._disk_pdf_sig = None
        self._archive_pdf_list = []
        self._archive_pdf_index = 0
        self._archive_pdf_kind = ""
        self.image_entries.clear()
        self.page_labels.clear()
        self.total_pages = 0
        self._raw_page_cache.clear()
        self._page_dims_cache.clear()
        self._spread_groups_cache = None
        self._composed_key = None
        self._update_archive_pdf_switcher()
        ext = self.book_source.suffix.lower()

        if self.book_source.is_file() and ext == ".pdf":
            if pdfium:
                try:
                    doc = pdfium.PdfDocument(str(self.book_source))
                    try:
                        self.total_pages = len(doc)
                        for i in range(self.total_pages):
                            try:
                                pw, ph = doc.get_page_size(i)
                                self._page_dims_cache[i] = (int(pw * 2), int(ph * 2))
                            except Exception:
                                pass
                    finally:
                        doc.close()
                    self._disk_pdf_path = self.book_source
                    self._disk_pdf_sig = self._get_file_sig(self.book_source)
                    self.page_labels = [f"Page {i + 1}" for i in range(self.total_pages)]
                except Exception as err:
                    messagebox.showerror("Error Opening PDF", str(err))
                    self.destroy()
                    return

        elif self.book_source.is_file() and ext in (".cbz", ".zip"):
            try:
                with zipfile.ZipFile(self.book_source, "r") as zf:
                    all_names = zf.namelist()
                    pdf_names = sorted(
                        [n for n in all_names if self._is_valid_archive_member(n, {".pdf"})],
                        key=self._natural_sort_key,
                    )
                    if pdf_names and pdfium:
                        self._archive_pdf_list = pdf_names
                        self._archive_pdf_index = 0
                        self._archive_pdf_kind = "zip"
                        raw_pdf_bytes = zf.read(pdf_names[0])
                        title = f"{self.book_source.stem[:20]} [{Path(pdf_names[0]).stem[:14]}]"
                        self._populate_pdf_doc_state(raw_pdf_bytes, title)
                        self._update_archive_pdf_switcher()
                    else:
                        namelist = sorted(
                            [n for n in all_names if self._is_valid_archive_member(n, SUPPORTED_IMAGE_EXTS)],
                            key=self._natural_sort_key,
                        )
                        for name in namelist:
                            self.image_entries.append(zf.read(name))
                            self.page_labels.append(Path(name).name)
                        self.total_pages = len(self.image_entries)
            except Exception as err:
                messagebox.showerror("Error Opening Archive", str(err))
                self.destroy()
                return

        elif self.book_source.is_file() and ext in (".7z", ".cb7"):
            try:
                all_names, used_cli = self._list_7z_members(self.book_source)
                pdf_names = sorted(
                    [n for n in all_names if self._is_valid_archive_member(n, {".pdf"})],
                    key=self._natural_sort_key,
                )
                img_names = sorted(
                    [n for n in all_names if self._is_valid_archive_member(n, SUPPORTED_IMAGE_EXTS)],
                    key=self._natural_sort_key,
                )
                if pdf_names and pdfium:
                    self._archive_pdf_list = pdf_names
                    self._archive_pdf_index = 0
                    self._archive_pdf_kind = "7z"
                    raw_pdf_bytes = self._extract_7z_member_bytes(
                        self.book_source, pdf_names[0], prefer_cli=used_cli
                    )
                    title = f"{self.book_source.stem[:20]} [{Path(pdf_names[0]).stem[:14]}]"
                    self._populate_pdf_doc_state(raw_pdf_bytes, title)
                    self._update_archive_pdf_switcher()
                elif img_names:
                    if not used_cli:
                        try:
                            import py7zr
                            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
                                with py7zr.SevenZipFile(self.book_source, mode="r") as sz:
                                    sz.extract(path=td, targets=img_names)
                                for name in img_names:
                                    img_path = Path(td) / name
                                    if img_path.is_file():
                                        self.image_entries.append(img_path.read_bytes())
                                        self.page_labels.append(img_path.name)
                                self.total_pages = len(self.image_entries)
                        except Exception:
                            used_cli = True
                    if used_cli and self.total_pages == 0 and extract_archive_images:
                        self._temp_cleanup_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
                        td_path = Path(self._temp_cleanup_dir.name)
                        extracted = extract_archive_images(self.book_source, td_path)
                        for p in extracted:
                            self.image_entries.append(p)
                            self.page_labels.append(p.name)
                        self.total_pages = len(self.image_entries)
            except Exception as err:
                messagebox.showerror("Error Opening 7z Archive", str(err))
                self.destroy()
                return

        elif self.book_source.is_file() and ext in (".cbr", ".rar"):
            try:
                if extract_archive_images:
                    self._temp_cleanup_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
                    td_path = Path(self._temp_cleanup_dir.name)
                    extracted = extract_archive_images(self.book_source, td_path)
                    for p in extracted:
                        self.image_entries.append(p)
                        self.page_labels.append(p.name)
                    self.total_pages = len(self.image_entries)
                else:
                    raise RuntimeError("Archive extractor module not available.")
            except Exception as err:
                messagebox.showerror("Error Opening CBR Archive", str(err))
                self.destroy()
                return

        elif self.book_source.is_dir():
            def _nat_rel_key(path_obj: Path):
                try:
                    rel_s = str(path_obj.relative_to(self.book_source))
                except Exception:
                    rel_s = path_obj.name
                return [int(c) if c.isdigit() else c.lower() for c in re.split(r'(\d+)', rel_s)]

            files = sorted(
                [
                    p for p in self.book_source.iterdir()
                    if p.is_file()
                    and p.suffix.lower() in SUPPORTED_IMAGE_EXTS
                    and not p.name.startswith((".", "._"))
                ],
                key=_nat_rel_key,
            )
            if not files:
                files = sorted(
                    [
                        p for p in self.book_source.rglob("*")
                        if p.is_file()
                        and p.suffix.lower() in SUPPORTED_IMAGE_EXTS
                        and not p.name.startswith((".", "._"))
                        and not any(
                            part.startswith(".") or part in ("__MACOSX", "__pycache__", "logs")
                            for part in p.relative_to(self.book_source).parts
                        )
                    ],
                    key=_nat_rel_key,
                )
            for p in files:
                self.image_entries.append(p)
                try:
                    rel_lbl = str(p.relative_to(self.book_source))
                except Exception:
                    rel_lbl = p.name
                self.page_labels.append(rel_lbl)
            self.total_pages = len(self.image_entries)

        elif self.book_source.is_file() and ext in SUPPORTED_IMAGE_EXTS:
            self.image_entries.append(self.book_source)
            self.page_labels.append(self.book_source.name)
            self.total_pages = 1

        if self.total_pages == 0:
            messagebox.showwarning("Empty Document", "No pages or images found in this book.")
            self.destroy()
            return

        self.scrub_slider.config(to=max(1, self.total_pages))
        self.lbl_page_total.config(text=f"/ {self.total_pages}")
        self.jump_to_page(self.current_page)

    def _get_page_dimensions(self, page_idx: int) -> Optional[Tuple[int, int]]:
        """Fast O(1) page dimension check without decoding full PDF bitmaps."""
        if not (0 <= page_idx < self.total_pages):
            return None
        if page_idx in self._page_dims_cache:
            return self._page_dims_cache[page_idx]

        dims = None
        if self.pdf_doc is not None or self._disk_pdf_path is not None:
            try:
                with self._borrow_pdf_doc() as doc:
                    if doc is not None:
                        page = doc.get_page(page_idx)
                        try:
                            pw, ph = page.get_size()
                            dims = (int(pw * 2), int(ph * 2))
                        finally:
                            page.close()
            except Exception:
                pass
        elif self.image_entries:
            entry = self.image_entries[page_idx]
            try:
                if isinstance(entry, bytes):
                    with Image.open(io.BytesIO(entry)) as im:
                        dims = im.size
                elif isinstance(entry, Path):
                    with Image.open(entry) as im:
                        dims = im.size
                elif isinstance(entry, Image.Image):
                    dims = entry.size
            except Exception:
                pass

        if dims:
            self._page_dims_cache[page_idx] = dims
        return dims

    def _get_raw_page_pil_image(self, page_idx: int) -> Optional[Image.Image]:
        """Loads and caches the un-upscaled PIL Image for a page, closing file handles immediately."""
        if not (0 <= page_idx < self.total_pages):
            return None

        if page_idx in self._raw_page_cache:
            self._raw_page_cache.move_to_end(page_idx)
            return self._raw_page_cache[page_idx]

        img: Optional[Image.Image] = None
        if self.pdf_doc is not None or self._disk_pdf_path is not None:
            with self._borrow_pdf_doc() as doc:
                if doc is not None:
                    page = doc.get_page(page_idx)
                    try:
                        bitmap = page.render(scale=2.0)
                        try:
                            img = bitmap.to_pil()
                        finally:
                            bitmap.close()
                    finally:
                        page.close()
        elif self.image_entries:
            entry = self.image_entries[page_idx]
            if isinstance(entry, bytes):
                with Image.open(io.BytesIO(entry)) as raw_im:
                    raw_im.load()
                    img = raw_im.copy()
            elif isinstance(entry, Path):
                with Image.open(entry) as raw_im:
                    raw_im.load()
                    img = raw_im.copy()
            elif isinstance(entry, Image.Image):
                img = entry.copy()

        if img is not None:
            self._page_dims_cache[page_idx] = img.size
            self._raw_page_cache[page_idx] = img
            while len(self._raw_page_cache) > self.RAW_CACHE_MAX:
                self._raw_page_cache.popitem(last=False)
        return img

    def _get_page_pil_image(self, page_idx: int) -> Optional[Image.Image]:
        """Returns the active PIL Image (upscaled if available & enabled, otherwise raw)."""
        if not (0 <= page_idx < self.total_pages):
            return None
        if page_idx in self._upscaled_cache and page_idx not in self._upscale_bypass:
            return self._upscaled_cache[page_idx]
        return self._get_raw_page_pil_image(page_idx)

    def _is_wide_page(self, page_idx: int) -> bool:
        dims = self._get_page_dimensions(page_idx)
        return bool(dims and dims[0] > dims[1] * 1.15)

    def _get_spread_groups(self) -> List[List[int]]:
        """Builds non-overlapping spread groups across the book respecting cover offset and wide panoramas."""
        cache_key = (self.total_pages, self.spread_offset)
        if self._spread_groups_cache is not None and self._spread_groups_cache[0] == cache_key:
            return self._spread_groups_cache[1]

        N = self.total_pages
        if N <= 0:
            return []

        groups: List[List[int]] = []
        start_idx = 0
        end_limit = N

        if self.spread_offset in ("cover_alone", "cover_and_back"):
            groups.append([0])
            start_idx = 1

        reserve_back = (self.spread_offset == "cover_and_back" and N > 1)
        if reserve_back:
            end_limit = N - 1

        i = start_idx
        while i < end_limit:
            if self._is_wide_page(i):
                groups.append([i])
                i += 1
            elif (i + 1 < end_limit) and not self._is_wide_page(i + 1):
                groups.append([i, i + 1])
                i += 2
            else:
                groups.append([i])
                i += 1

        if reserve_back:
            groups.append([N - 1])

        self._spread_groups_cache = (cache_key, groups)
        return groups

    def get_pages_for_current_view(self) -> List[int]:
        """Calculates the exact list of page indices to display together in the active view."""
        if self.total_pages == 0:
            return []

        if self.spread_mode != "double":
            return [self.current_page]

        curr = max(0, min(self.current_page, self.total_pages - 1))
        for grp in self._get_spread_groups():
            if curr in grp:
                return list(grp)
        return [curr]

    def _update_upscale_button_state(self, pages_to_show: List[int]):
        all_upscaled = bool(pages_to_show) and all(
            (p in self._upscaled_cache and p not in self._upscale_bypass) for p in pages_to_show
        )
        if any(p in self._upscaling_in_flight for p in pages_to_show):
            self.btn_upscale.config(text="⏳ Upscaling...", state=tk.DISABLED)
        elif all_upscaled:
            self.btn_upscale.config(
                text=f"✨ Upscaled {self.upscale_scale}x ✓",
                state=tk.NORMAL,
                bg="#2ea44f" if self.dark_mode else "#1f883d",
            )
        else:
            self.btn_upscale.config(
                text="✨ Smooth Upscale",
                state=tk.NORMAL,
                bg="#6f42c1" if self.dark_mode else "#8250df",
            )

    def render_current_view(self, fast_preview: bool = False):
        """Renders single page or double page spread onto canvas with smooth caching."""
        if self.total_pages == 0 or not self.canvas.winfo_exists():
            return

        canvas_w = max(100, self.canvas.winfo_width())
        canvas_h = max(100, self.canvas.winfo_height())

        pages_to_show = self.get_pages_for_current_view()
        if not pages_to_show:
            return

        self.current_page = pages_to_show[0]
        self._update_upscale_button_state(pages_to_show)

        # Build cache key so zooming/resizing does not re-compose spreads
        up_flags = tuple((p in self._upscaled_cache and p not in self._upscale_bypass, id(self._upscaled_cache.get(p))) for p in pages_to_show)
        comp_key = (tuple(pages_to_show), self.reading_direction, up_flags)

        if comp_key != self._composed_key or self.cached_page_image is None:
            pil_images = []
            for p_idx in pages_to_show:
                img = self._get_page_pil_image(p_idx)
                if img:
                    pil_images.append(img)

            if not pil_images:
                return

            if len(pil_images) == 2:
                left_img, right_img = pil_images[0], pil_images[1]
                if self.reading_direction == "rtl":
                    left_img, right_img = pil_images[1], pil_images[0]

                target_h = max(left_img.height, right_img.height)
                if left_img.height != target_h:
                    new_w = int(left_img.width * (target_h / left_img.height))
                    left_img = left_img.resize((new_w, target_h), Image.Resampling.LANCZOS)
                if right_img.height != target_h:
                    new_w = int(right_img.width * (target_h / right_img.height))
                    right_img = right_img.resize((new_w, target_h), Image.Resampling.LANCZOS)

                combined_w = left_img.width + right_img.width
                combined_img = Image.new("RGB", (combined_w, target_h), color=(20, 20, 20))
                combined_img.paste(left_img, (0, 0))
                combined_img.paste(right_img, (left_img.width, 0))
                final_img = combined_img
            else:
                final_img = pil_images[0]

            self.cached_page_image = final_img
            self._composed_key = comp_key
        else:
            final_img = self.cached_page_image

        orig_w, orig_h = final_img.size
        scale_w = canvas_w / orig_w
        scale_h = canvas_h / orig_h

        if self.zoom_mode == "fit_window":
            scale = min(scale_w, scale_h) * 0.98
        elif self.zoom_mode == "fit_width":
            scale = scale_w * 0.98
        elif self.zoom_mode == "fit_height":
            scale = scale_h * 0.98
        elif self.zoom_mode == "100%":
            scale = 1.0
        else:
            scale = self.zoom_factor

        disp_w = max(10, int(orig_w * scale))
        disp_h = max(10, int(orig_h * scale))
        self._is_zoomed_scrollable = (disp_w > canvas_w + 8) or (disp_h > canvas_h + 8)

        # Use fast BILINEAR during interactive drag/zoom, then settle with high-order LANCZOS
        resample_filter = Image.Resampling.BILINEAR if fast_preview else Image.Resampling.LANCZOS
        if disp_w == orig_w and disp_h == orig_h:
            disp_img = final_img
        else:
            disp_img = final_img.resize((disp_w, disp_h), resample_filter)

        self.cached_display_photo = ImageTk.PhotoImage(disp_img)

        self.canvas.delete("all")
        x = max(0, (canvas_w - disp_w) // 2)
        y = max(0, (canvas_h - disp_h) // 2)
        self.canvas.create_image(x, y, anchor=tk.NW, image=self.cached_display_photo, tags="page")
        self.canvas.configure(
            scrollregion=(0, 0, max(canvas_w, disp_w), max(canvas_h, disp_h)),
            cursor="fleur" if self._is_zoomed_scrollable else "hand2",
        )

        self.ent_page.delete(0, tk.END)
        if len(pages_to_show) == 2:
            if self.reading_direction == "rtl":
                self.ent_page.insert(0, f"{pages_to_show[1] + 1}←{pages_to_show[0] + 1}")
            else:
                self.ent_page.insert(0, f"{pages_to_show[0] + 1}-{pages_to_show[1] + 1}")
        else:
            self.ent_page.insert(0, str(pages_to_show[0] + 1))
        self.slider_var.set(pages_to_show[0] + 1)

        if fast_preview:
            if self._hq_settle_after_id:
                try:
                    self.after_cancel(self._hq_settle_after_id)
                except Exception:
                    pass
            self._hq_settle_after_id = self.after(90, lambda: self.render_current_view(fast_preview=False))

        # Trigger background auto-upscale if enabled
        if self.auto_upscale_var.get():
            self._maybe_auto_upscale(pages_to_show)

    # --- Navigation ---

    def next_page(self):
        pages = self.get_pages_for_current_view()
        if not pages:
            return
        next_p = max(pages) + 1
        if next_p < self.total_pages:
            self.jump_to_page(next_p)

    def prev_page(self):
        pages = self.get_pages_for_current_view()
        if not pages:
            return
        prev_p = max(0, min(pages) - 1)
        self.jump_to_page(prev_p)

    def jump_to_page(self, page_idx: int):
        if hasattr(self, "narrator") and self.narrator and self.narrator.is_speaking:
            self.narrator.stop()
            self.btn_tts.config(
                text="🔊 TTS",
                bg="#d29922" if self.dark_mode else "#bf8700",
                fg="black" if self.dark_mode else "white",
            )
        self.current_page = max(0, min(page_idx, self.total_pages - 1))
        self.render_current_view()

    def _jump_to_page_input(self):
        try:
            raw = self.ent_page.get().strip().replace("←", "-")
            parts = [int(tok.strip()) for tok in raw.split("-") if tok.strip().isdigit()]
            if parts:
                self.jump_to_page(min(parts) - 1)
            else:
                self.render_current_view()
        except Exception:
            self.render_current_view()

    def _on_slider_scrub(self, val):
        page_idx = int(float(val)) - 1
        if page_idx != self.current_page:
            self.current_page = max(0, min(page_idx, self.total_pages - 1))
            self.render_current_view(fast_preview=True)

    def _on_key_right(self):
        if self.reading_direction == "rtl":
            self.prev_page()
        else:
            self.next_page()

    def _on_key_left(self):
        if self.reading_direction == "rtl":
            self.next_page()
        else:
            self.prev_page()

    def _on_pan_start(self, event):
        self.canvas.scan_mark(event.x, event.y)

    def _on_pan_move(self, event):
        self.canvas.scan_dragto(event.x, event.y, gain=1)

    def _on_canvas_press(self, event):
        self.drag_start_x = event.x
        self.drag_start_y = event.y
        self._did_pan_or_drag = False
        self._drag_out_started = False
        if self._is_zoomed_scrollable:
            self.canvas.scan_mark(event.x, event.y)

    def _on_canvas_drag(self, event):
        if self._drag_out_started or dnd_helper.is_ole_drag_active():
            return
        dist = ((event.x - self.drag_start_x) ** 2 + (event.y - self.drag_start_y) ** 2) ** 0.5
        if dist < 6:
            return
        self._did_pan_or_drag = True

        # Shift/Ctrl/Alt+Drag always drags page out as lossless PNG; normal drag pans when zoomed in
        shift_held = bool(event.state & 0x0001)
        ctrl_held = bool(event.state & 0x0004)
        alt_held = bool(event.state & 0x20000)
        if self._is_zoomed_scrollable and not (shift_held or ctrl_held or alt_held):
            self.canvas.scan_dragto(event.x, event.y, gain=1)
        elif dist > 22:
            self._drag_out_started = True
            self.drag_current_page_as_png()

    def _on_canvas_release(self, event):
        self._drag_out_started = False
        if self._did_pan_or_drag:
            self._did_pan_or_drag = False
            return
        w = self.canvas.winfo_width()
        if event.x < w * 0.28:
            self._on_key_left()
        elif event.x > w * 0.72:
            self._on_key_right()

    def _on_mousewheel(self, event):
        if event.state & 0x0004:  # Ctrl held: Smooth zoom in / out
            if self.zoom_mode != "custom":
                # Anchor custom zoom smoothly from current effective scale
                if self.cached_page_image:
                    cw = max(100, self.canvas.winfo_width())
                    ch = max(100, self.canvas.winfo_height())
                    ow, oh = self.cached_page_image.size
                    if self.zoom_mode == "fit_window":
                        self.zoom_factor = min(cw / ow, ch / oh) * 0.98
                    elif self.zoom_mode == "fit_width":
                        self.zoom_factor = (cw / ow) * 0.98
                    elif self.zoom_mode == "fit_height":
                        self.zoom_factor = (ch / oh) * 0.98
                    else:
                        self.zoom_factor = 1.0
            if event.delta > 0:
                self.zoom_factor = min(6.0, self.zoom_factor * 1.14)
            else:
                self.zoom_factor = max(0.15, self.zoom_factor / 1.14)
            self.zoom_mode = "custom"
            self.btn_zoom.config(text=f"🔍 {int(self.zoom_factor * 100)}%")
            self.render_current_view(fast_preview=True)
        elif self._is_zoomed_scrollable and self.zoom_mode in ("fit_width", "100%", "custom"):
            self.canvas.yview_scroll(int(-40 * (event.delta / 120)), "units")
        else:
            if event.delta < 0:
                self.next_page()
            else:
                self.prev_page()

    # --- Layout & Zoom Toggles ---

    def toggle_spread_mode(self):
        if self.spread_mode == "single":
            self.spread_mode = "double"
            self.btn_spread.config(text="📖 Double")
            if hasattr(self, "btn_spread_offset"):
                self.btn_spread_offset.config(state=tk.NORMAL)
            self.lbl_footer.config(
                text=f"Double Page Spread mode ({self.spread_offset.replace('_', ' ').title()}). Press 'C' or 'O' to shift alignment."
            )
        else:
            self.spread_mode = "single"
            self.btn_spread.config(text="📄 Single")
            if hasattr(self, "btn_spread_offset"):
                self.btn_spread_offset.config(state=tk.DISABLED)
            self.lbl_footer.config(text="Single Page mode enabled.")
        self.render_current_view()

    def cycle_spread_offset(self):
        if self.spread_mode != "double":
            self.toggle_spread_mode()
            return

        modes = ["cover_alone", "paired", "cover_and_back"]
        cur_idx = modes.index(self.spread_offset) if self.spread_offset in modes else 0
        self.spread_offset = modes[(cur_idx + 1) % len(modes)]
        self.cover_alone_in_spread = (self.spread_offset != "paired")

        self._update_spread_offset_button()
        self.render_current_view()

        descriptions = {
            "cover_alone": "Spread Alignment: Front Cover Alone [Page 1], then [Pages 2-3], [Pages 4-5]...",
            "paired": "Spread Alignment: All Pages Paired [Pages 1-2], [Pages 3-4]... (No cover offset)",
            "cover_and_back": "Spread Alignment: Both Front and Back Covers Alone",
        }
        self.lbl_footer.config(text=descriptions.get(self.spread_offset, ""))

    def _update_spread_offset_button(self):
        if not hasattr(self, "btn_spread_offset"):
            return
        labels = {
            "cover_alone": "★ Cover Alone",
            "paired": "📖 1-2 Paired",
            "cover_and_back": "📘 Cover + Back",
        }
        self.btn_spread_offset.config(text=labels.get(self.spread_offset, "★ Cover Alone"))

    def toggle_direction(self):
        if self.reading_direction == "rtl":
            self.reading_direction = "ltr"
            self.btn_direction.config(text="📖 LTR →")
            self.lbl_footer.config(text="Reading Direction: Left-to-Right (Lower page on Left, Higher page on Right).")
        else:
            self.reading_direction = "rtl"
            self.btn_direction.config(text="📖 RTL ←")
            self.lbl_footer.config(text="Reading Direction: Manga Right-to-Left (Lower page on Right, Higher page on Left).")
        self.render_current_view()

    def cycle_zoom_mode(self):
        modes = ["fit_window", "fit_width", "fit_height", "100%"]
        cur_idx = modes.index(self.zoom_mode) if self.zoom_mode in modes else -1
        next_mode = modes[(cur_idx + 1) % len(modes)]
        self.zoom_mode = next_mode
        labels = {
            "fit_window": "🔍 Fit Window",
            "fit_width": "🔍 Fit Width",
            "fit_height": "🔍 Fit Height",
            "100%": "🔍 100%",
        }
        self.btn_zoom.config(text=labels.get(next_mode, "🔍 Fit"))
        self.render_current_view()

    def toggle_fullscreen(self):
        self.is_fullscreen = not self.is_fullscreen
        top_win = self.winfo_toplevel()
        try:
            top_win.attributes("-fullscreen", self.is_fullscreen)
        except Exception:
            pass
        if self.is_fullscreen:
            self.top_bar.pack_forget()
            self.bottom_bar.pack_forget()
        else:
            self.top_bar.pack(side=tk.TOP, fill=tk.X, before=self.body_frame)
            self.bottom_bar.pack(side=tk.BOTTOM, fill=tk.X)
        self.after(40, self.render_current_view)

    def exit_fullscreen(self):
        if self.is_fullscreen:
            self.toggle_fullscreen()

    def toggle_sidebar(self):
        self.show_sidebar = not self.show_sidebar
        if self.show_sidebar:
            self.sidebar_frame.pack(side=tk.LEFT, fill=tk.Y, before=self.canvas)
            self._populate_sidebar_thumbnails()
        else:
            self.sidebar_frame.pack_forget()

    def _populate_sidebar_thumbnails(self):
        """Loads thumbnail drawer asynchronously, creating Tk PhotoImages safely on the main thread."""
        self.sidebar_canvas.delete("all")
        self._sidebar_photos.clear()
        thumb_w, thumb_h = 130, 175
        item_spacing = thumb_h + 25

        def _worker():
            total_thumbs = min(60, self.total_pages)
            for idx in range(total_thumbs):
                if not self.winfo_exists() or not self.show_sidebar:
                    return
                raw_img = self._get_raw_page_pil_image(idx)
                if raw_img:
                    thumb_copy = raw_img.copy()
                    thumb_copy.thumbnail((thumb_w, thumb_h), Image.Resampling.BILINEAR)
                    y_pos = 10 + idx * item_spacing

                    def _draw(i=idx, pil_t=thumb_copy, pos=y_pos):
                        if self.sidebar_canvas.winfo_exists():
                            photo = ImageTk.PhotoImage(pil_t)
                            self._sidebar_photos.append(photo)
                            item = self.sidebar_canvas.create_image(15, pos, anchor=tk.NW, image=photo)
                            self.sidebar_canvas.create_text(
                                15, pos + thumb_h + 4,
                                text=f"Page {i + 1}",
                                anchor=tk.NW,
                                fill=self.text_color,
                                font=("Segoe UI", 8),
                            )
                            def _on_thumb_press(ev, p_i=i):
                                self._thumb_drag_origin = (ev.x, ev.y, p_i, False)

                            def _on_thumb_motion(ev, p_i=i):
                                orig = getattr(self, "_thumb_drag_origin", None)
                                if not orig or orig[3] or dnd_helper.is_ole_drag_active():
                                    return
                                ox, oy, idx_p, _ = orig
                                if ((ev.x - ox) ** 2 + (ev.y - oy) ** 2) ** 0.5 > 14:
                                    self._thumb_drag_origin = (ox, oy, idx_p, True)
                                    self.drag_specific_pages_as_png([idx_p])

                            def _on_thumb_release(_ev, p_i=i):
                                orig = getattr(self, "_thumb_drag_origin", None)
                                self._thumb_drag_origin = None
                                if not orig or not orig[3]:
                                    self.jump_to_page(p_i)

                            self.sidebar_canvas.tag_bind(item, "<ButtonPress-1>", _on_thumb_press)
                            self.sidebar_canvas.tag_bind(item, "<B1-Motion>", _on_thumb_motion)
                            self.sidebar_canvas.tag_bind(item, "<ButtonRelease-1>", _on_thumb_release)

                    self.after(0, _draw)

            total_h = 10 + total_thumbs * item_spacing + 20

            def _update_scroll():
                if self.sidebar_canvas.winfo_exists():
                    self.sidebar_canvas.configure(scrollregion=(0, 0, 160, total_h))

            if self.winfo_exists():
                self.after(0, _update_scroll)

        threading.Thread(target=_worker, daemon=True).start()

    # --- Smooth AI Page Upscaler ---

    def _show_upscale_menu(self, event):
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(
            label="✨ Smooth Artbook 2x (Anti-Aliased, Zero Halos)",
            command=lambda: self._run_upscale_preset(scale=2, mode="smooth"),
        )
        menu.add_command(
            label="🖋️ Crisp Line-Art / Manga 2x",
            command=lambda: self._run_upscale_preset(scale=2, mode="anime_crisp"),
        )
        menu.add_command(
            label="🔬 Ultra Smooth 4x Super-Resolution",
            command=lambda: self._run_upscale_preset(scale=4, mode="smooth"),
        )
        menu.add_separator()
        menu.add_checkbutton(
            label="⚡ Auto-Upscale Pages While Reading",
            variable=self.auto_upscale_var,
            command=self._on_toggle_auto_upscale,
        )
        menu.add_command(
            label="↩ Reset Current Page to Original",
            command=self._reset_current_upscale,
        )
        menu.tk_popup(event.x_root, event.y_root)

    def _on_toggle_auto_upscale(self):
        if self.auto_upscale_var.get():
            pages = self.get_pages_for_current_view()
            self._maybe_auto_upscale(pages)
            self.lbl_footer.config(text="⚡ Auto-Upscale enabled: pages will smoothly enhance in the background.")
        else:
            self.lbl_footer.config(text="Auto-Upscale disabled.")

    def _reset_current_upscale(self):
        for p in self.get_pages_for_current_view():
            self._upscale_bypass.add(p)
        self.render_current_view()
        self.lbl_footer.config(text="Showing original un-upscaled page resolution.")

    def _run_upscale_preset(self, scale: int, mode: str):
        self.upscale_scale = scale
        self.upscale_mode = mode
        pages = self.get_pages_for_current_view()
        for p in pages:
            self._upscaled_cache.pop(p, None)
            self._upscale_bypass.discard(p)
        self._start_upscale_for_pages(pages, prefetch_only=False)

    def upscale_current_page(self):
        """Toggles or runs smooth upscaling for all visible page(s) in the current view."""
        pages = self.get_pages_for_current_view()
        if not pages:
            return

        # Toggle between upscaled and original for instant A/B visual comparison
        if all(p in self._upscaled_cache for p in pages):
            if any(p in self._upscale_bypass for p in pages):
                for p in pages:
                    self._upscale_bypass.discard(p)
                self.render_current_view()
                self.lbl_footer.config(text="✨ Restored cached smooth upscaled view.")
            else:
                for p in pages:
                    self._upscale_bypass.add(p)
                self.render_current_view()
                self.lbl_footer.config(text="Showing original page (click ✨ Smooth Upscale again to re-apply).")
            return

        for p in pages:
            self._upscale_bypass.discard(p)
        self._start_upscale_for_pages(pages, prefetch_only=False)

    def _maybe_auto_upscale(self, visible_pages: List[int]):
        needed = [p for p in visible_pages if p not in self._upscaled_cache and p not in self._upscaling_in_flight and p not in self._upscale_bypass]
        if needed:
            self._start_upscale_for_pages(needed, prefetch_only=False)
        else:
            # Prefetch next page quietly in background
            nxt = max(visible_pages) + 1
            if nxt < self.total_pages and nxt not in self._upscaled_cache and nxt not in self._upscaling_in_flight:
                self._start_upscale_for_pages([nxt], prefetch_only=True)

    def _start_upscale_for_pages(self, target_pages: List[int], prefetch_only: bool = False):
        raw_inputs: List[Tuple[int, Image.Image]] = []
        for p in target_pages:
            if p in self._upscaling_in_flight:
                continue
            raw_im = self._get_raw_page_pil_image(p)
            if raw_im is not None:
                self._upscaling_in_flight.add(p)
                raw_inputs.append((p, raw_im.copy()))

        if not raw_inputs:
            return

        if not prefetch_only:
            self.btn_upscale.config(text="⏳ Upscaling...", state=tk.DISABLED)
            label_pages = ", ".join(str(p + 1) for p, _ in raw_inputs)
            self.lbl_footer.config(
                text=f"✨ Smoothly upscaling Page {label_pages} ({self.upscale_scale}x {self.upscale_mode})..."
            )
            self.update_idletasks()

        scale = self.upscale_scale
        mode = self.upscale_mode

        def _worker():
            last_dims = None
            err_text = None
            for p_idx, src_im in raw_inputs:
                try:
                    enhanced = upscale_helper.upscale_page_image(src_im, scale=scale, model_name=mode)
                    self._upscaled_cache[p_idx] = enhanced
                    last_dims = enhanced.size
                except Exception as err:
                    err_text = str(err)
                finally:
                    src_im.close()
                    self._upscaling_in_flight.discard(p_idx)

            if self.winfo_exists():
                self.after(
                    0,
                    lambda d=last_dims, e=err_text, pf=prefetch_only: self._on_upscale_finished(d, e, pf),
                )

        threading.Thread(target=_worker, daemon=True).start()

    def _on_upscale_finished(
        self,
        dims: Optional[Tuple[int, int]],
        err_msg: Optional[str],
        prefetch_only: bool,
    ):
        if err_msg and not prefetch_only:
            self.lbl_footer.config(text=f"Upscale notice: {err_msg}")
        elif dims and not prefetch_only:
            self.lbl_footer.config(
                text=f"✨ Smoothly upscaled to {dims[0]}x{dims[1]} ({self.upscale_scale}x {self.upscale_mode})! Ctrl+Wheel to inspect."
            )
        self.render_current_view()

    # --- Text to Speech (TTS) Narration ---

    def toggle_tts(self):
        if hasattr(self, "narrator") and self.narrator and self.narrator.is_speaking:
            self.narrator.stop()
            self.btn_tts.config(
                text="🔊 TTS",
                bg="#d29922" if self.dark_mode else "#bf8700",
                fg="black" if self.dark_mode else "white",
            )
            self.lbl_footer.config(text="TTS Narration stopped.")
            return

        text = ""
        if self.pdf_doc is not None or self._disk_pdf_path is not None:
            with self._borrow_pdf_doc() as doc:
                if doc is not None:
                    text = tts_helper.extract_text_from_pdf_page(doc, self.current_page)
                    if self.spread_mode == "double" and self.current_page + 1 < self.total_pages:
                        text2 = tts_helper.extract_text_from_pdf_page(doc, self.current_page + 1)
                        if text2:
                            text = f"{text}. {text2}"

        if not text.strip():
            try:
                import translator
                img = self._get_page_pil_image(self.current_page)
                if img and hasattr(translator, "ocr_detect_boxes"):
                    bubbles = translator.ocr_detect_boxes(img)
                    text = " ".join([b.get("text", "") for b in bubbles if b.get("text")])
            except Exception:
                pass

        if not text.strip():
            text = f"Page {self.current_page + 1}. No embedded text found on this page."

        self.btn_tts.config(text="⏹ Stop", bg="#d73a49", fg="white")
        self.lbl_footer.config(text=f"🔊 Reading Page {self.current_page + 1} aloud...")

        def _on_page_finished():
            if self.winfo_exists():
                self.after(0, self._on_tts_page_finished)

        self.narrator = tts_helper.BookTTSNarrator(on_page_finished=_on_page_finished)
        self.narrator.speak_text(text, page_num=self.current_page + 1)

    def _on_tts_page_finished(self):
        self.btn_tts.config(
            text="🔊 TTS",
            bg="#d29922" if self.dark_mode else "#bf8700",
            fg="black" if self.dark_mode else "white",
        )
        if getattr(self, "tts_auto_flip_var", None) and self.tts_auto_flip_var.get():
            if self.current_page < self.total_pages - 1:
                self.next_page()
                self.after(350, self.toggle_tts)

    # --- External Creative App Integration (Lossless PNG for Photoshop, Clip Studio & Aseprite) ---

    def _show_canvas_context_menu(self, event):
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label="🖥️ Copy Page to Desktop (PNG)", command=self.copy_current_page_to_desktop)
        menu.add_command(label="🎨 Open Page in Photoshop (PNG)", command=self.open_current_in_photoshop)
        menu.add_command(label="🖌️ Open Page in Clip Studio Paint (PNG)", command=self.open_current_in_clip_studio)
        menu.add_command(label="👾 Import Page to Aseprite (PNG)", command=self.open_current_in_aseprite)
        menu.add_command(label="📋 Copy Page Image to Clipboard (Ctrl+C)", command=self.copy_page_to_clipboard)

        if get_active_book_editors is not None:
            open_editors = [
                ed for ed in get_active_book_editors()
                if ed.book_source.resolve() != self.book_source.resolve()
            ]
            if open_editors:
                menu.add_separator()
                for ed in open_editors:
                    menu.add_command(
                        label=f"📥 Add Current Page to '{ed.book_source.name}'",
                        command=lambda target_ed=ed: self._send_current_page_to_book_editor(target_ed),
                    )

        menu.add_separator()
        menu.add_command(
            label="✨ Smooth Upscale Page 2x",
            command=lambda: self._run_upscale_preset(scale=2, mode="smooth"),
        )
        menu.add_command(
            label="🖋️ Crisp Line-Art Upscale 2x",
            command=lambda: self._run_upscale_preset(scale=2, mode="anime_crisp"),
        )
        menu.add_command(
            label="↩ Reset Page to Original Resolution",
            command=self._reset_current_upscale,
        )
        menu.tk_popup(event.x_root, event.y_root)

    def _send_current_page_to_book_editor(self, target_ed):
        """Exports the current view page(s) as lossless 300 DPI PNGs and inserts them into target_ed."""
        try:
            png_paths = self._export_current_to_temp_pngs()
            if png_paths and not getattr(target_ed, "_closed", True) and target_ed.winfo_exists():
                insert_pos = (max(target_ed.selected_indices) + 1) if target_ed.selected_indices else len(target_ed.pages)
                target_ed.on_files_dropped([str(p) for p in png_paths], insert_at=insert_pos)
                self.lbl_footer.config(
                    text=f"📥 Added {len(png_paths)} page(s) as lossless PNG into '{target_ed.book_source.name}'!"
                )
        except Exception as err:
            messagebox.showerror("Add Page Error", str(err), parent=self)

    def _export_pages_to_temp_pngs(self, pages: List[int]) -> List[Path]:
        """Exports specific page index(es) to lossless 300 DPI .png files for Photoshop, CSP, Aseprite & Cross-PDF DnD."""
        out_paths: List[Path] = []
        for p_idx in pages:
            if p_idx in self._upscaled_cache and p_idx not in self._upscale_bypass:
                png_p = dnd_helper.export_page_as_png(
                    self._upscaled_cache[p_idx],
                    page_number=p_idx + 1,
                    book_title=self.book_source.stem,
                )
            elif (
                (self.pdf_doc is not None or self._disk_pdf_path is not None)
                and self.book_source.suffix.lower() == ".pdf"
                and self.book_source.is_file()
            ):
                png_p = dnd_helper.export_page_as_png(
                    (self.book_source, p_idx),
                    page_number=p_idx + 1,
                    book_title=self.book_source.stem,
                    dpi=300,
                )
            else:
                img = self._get_page_pil_image(p_idx)
                png_p = dnd_helper.export_page_as_png(
                    img,
                    page_number=p_idx + 1,
                    book_title=self.book_source.stem,
                )
            out_paths.append(png_p)
        return out_paths

    def _export_current_to_temp_pngs(self) -> List[Path]:
        """Exports active page(s) in current view to lossless 300 DPI .png files."""
        pages = self.get_pages_for_current_view() or [self.current_page]
        return self._export_pages_to_temp_pngs(pages)

    def open_current_in_aseprite(self):
        """Exports active page(s) as lossless PNG and opens directly in Aseprite."""
        try:
            png_paths = self._export_current_to_temp_pngs()
            ok, msg = dnd_helper.open_images_in_aseprite(png_paths)
            if ok:
                self.lbl_footer.config(text=f"👾 {msg}")
            else:
                messagebox.showinfo("Aseprite Export", msg, parent=self)
        except Exception as err:
            messagebox.showerror("Aseprite Import Error", str(err), parent=self)

    def open_current_in_photoshop(self):
        """Exports active page(s) as lossless 300 DPI PNG and opens directly in Adobe Photoshop."""
        try:
            png_paths = self._export_current_to_temp_pngs()
            ok, msg = dnd_helper.open_images_in_photoshop(png_paths, book_title=self.book_source.stem)
            if ok:
                self.lbl_footer.config(text=f"🎨 {msg}")
            else:
                messagebox.showinfo("Photoshop PNG Export", msg, parent=self)
        except Exception as err:
            messagebox.showerror("Photoshop Error", str(err), parent=self)

    def open_current_in_clip_studio(self):
        """Exports active page(s) as lossless 300 DPI PNG and opens directly in Clip Studio Paint."""
        try:
            png_paths = self._export_current_to_temp_pngs()
            ok, msg = dnd_helper.open_images_in_clip_studio(png_paths, book_title=self.book_source.stem)
            if ok:
                self.lbl_footer.config(text=f"🖌️ {msg}")
            else:
                messagebox.showinfo("Clip Studio PNG Export", msg, parent=self)
        except Exception as err:
            messagebox.showerror("Clip Studio Error", str(err), parent=self)

    def copy_current_page_to_desktop(self):
        """Copies active page(s) as lossless 300 DPI .png file(s) directly onto the Windows Desktop."""
        try:
            png_paths = self._export_current_to_temp_pngs()
            copied = dnd_helper.copy_files_to_desktop(png_paths)
            if copied:
                names = ", ".join(p.name for p in copied[:2])
                self.lbl_footer.config(text=f"🖥️ Copied lossless 300 DPI PNG to Desktop: {names}")
        except Exception as err:
            messagebox.showerror("Copy to Desktop Error", str(err), parent=self)

    def drag_specific_pages_as_png(self, pages: List[int]):
        """Initiates Windows Shell drag-and-drop with lossless 300 DPI PNG(s) for Desktop, Photoshop, or other PDFs."""
        try:
            self.lbl_footer.config(text="📤 Dragging lossless 300 DPI PNG — drop on Desktop to Copy or onto another PDF!")
            self.update_idletasks()
            png_paths = self._export_pages_to_temp_pngs(pages)
            try:
                src_hwnd = int(self.winfo_toplevel().winfo_id())
            except Exception:
                src_hwnd = None
            dropped = dnd_helper.start_file_drag([str(p) for p in png_paths], source_hwnd=src_hwnd)
            if dropped and self.winfo_exists():
                self.lbl_footer.config(text=f"🖥️ Copied / dropped {len(png_paths)} lossless PNG page(s)!")
            elif self.winfo_exists():
                self.lbl_footer.config(text="PNG drag cancelled.")
        except Exception as err:
            print(f"Error during PNG drag: {err}", file=sys.stderr)

    def drag_current_page_to_photoshop(self):
        """Initiates Windows OLE drag-and-drop outputting lossless 300 DPI PNG(s) for Photoshop/CSP/PDFs."""
        self.drag_current_page_as_png()

    def drag_current_page_as_png(self):
        """Initiates Windows OLE drag-and-drop with lossless 300 DPI PNG(s) for Photoshop / other PDFs."""
        pages = self.get_pages_for_current_view() or [self.current_page]
        self.drag_specific_pages_as_png(pages)

    def copy_page_to_clipboard(self):
        """Copies current page image to clipboard."""
        if self.cached_page_image:
            try:
                import win32clipboard
                output = io.BytesIO()
                self.cached_page_image.convert("RGB").save(output, "BMP")
                data = output.getvalue()[14:]
                output.close()
                win32clipboard.OpenClipboard()
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardData(win32clipboard.CF_DIB, data)
                win32clipboard.CloseClipboard()
                self.lbl_footer.config(text="Page image copied to clipboard (Ctrl+V into Aseprite/Photoshop/CSP)!")
            except Exception as e:
                self.lbl_footer.config(text=f"Clipboard: {e}")

    # --- Book Editor Link ---

    def open_book_editor(self):
        if BookEditorWindow:
            def _on_before_save(_target_path):
                self._release_pdf_handles()

            def _on_save(new_target_path):
                self._release_pdf_handles()
                self._upscaled_cache.clear()
                self._upscale_bypass.clear()
                self.book_source = Path(new_target_path)
                if not self._is_embedded_panel:
                    self.title(f"Artbook & Comic Reader - {self.book_source.name}")
                self.lbl_title.config(
                    text=self.book_source.name[:28] + ("…" if len(self.book_source.name) > 28 else "")
                )
                self._load_book()
                if self.show_sidebar:
                    self._populate_sidebar_thumbnails()

            editor = BookEditorWindow(
                self,
                self.book_source,
                dark_mode=self.dark_mode,
                on_save_callback=_on_save,
                on_before_save_callback=_on_before_save,
            )
            editor.focus_set()

    def _on_close(self):
        if hasattr(self, "narrator") and self.narrator:
            try:
                self.narrator.stop()
            except Exception:
                pass
        if self.pdf_doc:
            try:
                self.pdf_doc.close()
            except Exception:
                pass
        if hasattr(self, "_temp_cleanup_dir") and self._temp_cleanup_dir:
            try:
                self._temp_cleanup_dir.cleanup()
            except Exception:
                pass
        self._raw_page_cache.clear()
        self._upscaled_cache.clear()
        self._sidebar_photos.clear()
        self.destroy()
        if not self._is_embedded_panel and self.master and isinstance(self.master, tk.Tk):
            try:
                if not self.master.winfo_viewable():
                    self.master.destroy()
            except Exception:
                pass


class ComicReaderWindow(_ComicReaderBase, tk.Toplevel):
    """Modern Comic & Artbook Reader Window (standalone Toplevel)."""

    _is_embedded_panel = False

    def __init__(
        self,
        parent: tk.Misc,
        book_source: Union[str, Path],
        dark_mode: bool = True,
        initial_page: int = 0,
    ):
        tk.Toplevel.__init__(self, parent)
        self._init_reader(parent, book_source, dark_mode=dark_mode, initial_page=initial_page)


class ComicReaderPanel(_ComicReaderBase, tk.Frame):
    """Embeddable Comic & Artbook Reader Panel for inside a top-level Notebook tab."""

    _is_embedded_panel = True

    def __init__(
        self,
        parent: tk.Misc,
        book_source: Union[str, Path],
        dark_mode: bool = True,
        initial_page: int = 0,
    ):
        tk.Frame.__init__(self, parent)
        self._init_reader(parent, book_source, dark_mode=dark_mode, initial_page=initial_page)
        if self.winfo_exists() and hasattr(self, "canvas") and self.canvas.winfo_exists():
            self.canvas.bind("<ButtonPress-1>", lambda _e: self.focus_set(), add="+")


if __name__ == "__main__":
    import argparse
    import json

    parser = argparse.ArgumentParser(description="Artbook & Comic Reader (Sumatra Alternative)")
    parser.add_argument("book", nargs="?", default=None, help="Path to PDF, CBR, CBZ, ZIP, 7Z, or image folder")
    parser.add_argument("--page", type=int, default=1, help="Initial page number (1-based)")
    parser.add_argument("--dark", action="store_true", help="Force dark mode theme")
    parser.add_argument("--light", action="store_true", help="Force light mode theme")
    args = parser.parse_args()

    dark_mode = True
    settings_path = SCRIPT_DIR / "settings.json"
    if settings_path.is_file():
        try:
            with open(settings_path, "r", encoding="utf-8") as f:
                s = json.load(f)
                dark_mode = s.get("dark_mode", True)
        except Exception:
            pass

    if args.dark:
        dark_mode = True
    elif args.light:
        dark_mode = False

    target_book = args.book
    if not target_book:
        root_picker = tk.Tk()
        root_picker.withdraw()
        from tkinter import filedialog
        target_book = filedialog.askopenfilename(
            title="Open Comic, Artbook, or PDF",
            filetypes=[
                ("All Supported Books", "*.pdf;*.cbr;*.cbz;*.zip;*.7z;*.cb7;*.rar"),
                ("PDF Documents (*.pdf)", "*.pdf"),
                ("Comic Book Archives (*.cbr, *.cbz, *.7z, *.zip)", "*.cbr;*.cbz;*.zip;*.7z;*.cb7;*.rar"),
                ("All Files (*.*)", "*.*"),
            ]
        )
        root_picker.destroy()

    if target_book and Path(target_book).exists():
        app_root = tk.Tk()
        app_root.withdraw()
        reader_app = ComicReaderWindow(
            app_root,
            Path(target_book),
            dark_mode=dark_mode,
            initial_page=max(0, args.page - 1),
        )
        app_root.mainloop()
