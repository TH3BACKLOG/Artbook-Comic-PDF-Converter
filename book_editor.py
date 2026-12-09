#!/usr/bin/env python3
"""
Book Editor & Visual Page Rearranger for Artbook & Comic PDF Converter.

Key Features:
1. Visual Page Grid: Scrollable gallery of page thumbnails with [★ COVER] & [🔚 BACK COVER] badges.
2. Drag & Reorder + Cross-PDF Drag & Drop:
   - Drag single or multi-selected pages within a PDF to reorder.
   - Drag pages directly from one open PDF Editor into another PDF Editor (side-by-side Split View
     or across separate BookEditor windows) with live insertion-slot preview & edge auto-scroll.
   - Drag pages outside any PDF window straight into Adobe Photoshop, Clip Studio Paint, Aseprite,
     File Explorer, or another app instance as lossless 300 DPI PNG files.
3. Inbound Drag-and-Drop Photos & PDFs: Drop images or PDFs at the exact hovered card slot.
4. Smooth Page Upscaling: Enhance blurry pages 2x smoothly in-place before compiling.
5. Photo Software PNG Integration: One-click export & launch of selected page(s) as lossless 300 DPI
   PNGs into Adobe Photoshop, Clip Studio Paint, or Aseprite.
6. Atomic Crash-Safe Saving: Uses pypdfium2 and img2pdf via atomic temp replacement.
"""

import gc
import io
import logging
import os
import re
import stat
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import List, Optional, Tuple, Union
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from PIL import Image, ImageTk

# Allow large artbook foldouts without DecompressionBombWarning
Image.MAX_IMAGE_PIXELS = None

# Project imports
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import dnd_helper
import upscale_helper

try:
    import pypdfium2 as pdfium
except ImportError:
    pdfium = None

try:
    import img2pdf
    logging.getLogger("img2pdf").setLevel(logging.ERROR)
except ImportError:
    img2pdf = None


SUPPORTED_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".jp2", ".gif"}

# Global registry of live BookEditor instances in the current process for direct cross-PDF drag-and-drop
_ACTIVE_EDITORS: List["_BookEditorBase"] = []
# Tracks active outbound Windows Shell OLE file drag metadata (source editor, page indices, move vs copy)
_ACTIVE_EXTERNAL_DRAG_INFO: Optional[dict] = None


def get_active_editors() -> List["_BookEditorBase"]:
    """Returns all currently alive BookEditor panels and windows."""
    alive: List[_BookEditorBase] = []
    for ed in list(_ACTIVE_EDITORS):
        try:
            if not ed._closed and ed.winfo_exists():
                alive.append(ed)
            else:
                _ACTIVE_EDITORS.remove(ed)
        except Exception:
            try:
                _ACTIVE_EDITORS.remove(ed)
            except ValueError:
                pass
    return alive


def find_editor_at_screen_pos(root_widget: tk.Misc, x_root: int, y_root: int) -> Optional["_BookEditorBase"]:
    """
    Finds which active BookEditor instance is visibly under screen coordinates (x_root, y_root),
    respecting window Z-order via winfo_containing first, with canvas bounds fallback.
    """
    editors = get_active_editors()
    if not editors:
        return None

    try:
        hit = root_widget.winfo_containing(x_root, y_root)
        w = hit
        while w is not None:
            if isinstance(w, _BookEditorBase) and w in editors:
                return w
            w = getattr(w, "master", None)
    except Exception:
        pass

    for ed in reversed(editors):
        try:
            cv = ed.canvas
            if not cv.winfo_exists() or not cv.winfo_viewable():
                continue
            cx = cv.winfo_rootx()
            cy = cv.winfo_rooty()
            cw = cv.winfo_width()
            ch = cv.winfo_height()
            if cx <= x_root <= cx + cw and cy <= y_root <= cy + ch:
                return ed
        except Exception:
            continue
    return None


def _natural_key(s: str):
    return [int(c) if c.isdigit() else c.lower() for c in re.split(r"(\d+)", s)]


def _atomic_replace_file(src_tmp: Path, dst_pdf: Path):
    """
    Atomically replaces dst_pdf with src_tmp on Windows, clearing Read-Only attributes
    if present and retrying briefly across transient Explorer / Defender / Indexer locks.
    """
    retry_delays = (0.0, 0.05, 0.10, 0.20, 0.35, 0.50)
    last_err: Optional[Exception] = None
    for delay in retry_delays:
        if delay > 0:
            time.sleep(delay)
        try:
            if dst_pdf.exists():
                try:
                    mode = dst_pdf.stat().st_mode
                    if not (mode & stat.S_IWRITE):
                        os.chmod(dst_pdf, mode | stat.S_IWRITE)
                except Exception:
                    pass
            os.replace(str(src_tmp), str(dst_pdf))
            return
        except PermissionError as err:
            last_err = err
            gc.collect()
    if last_err is not None:
        raise last_err


class PageItem:
    """Represents a single page within the book editor."""

    def __init__(
        self,
        source_type: str,  # 'pdf_page', 'image_file', 'pil_image'
        source_data: Union[Tuple[Path, int], Path, Image.Image],
        label: str = "",
        rotation: int = 0,
    ):
        self.source_type = source_type
        self.source_data = source_data
        self.label = label
        self.rotation = rotation  # 0, 90, 180, 270
        self.thumbnail_image: Optional[Image.Image] = None
        self.photo_image: Optional[ImageTk.PhotoImage] = None
        self.width = 0
        self.height = 0

    def get_pil_image(self, target_size: Optional[Tuple[int, int]] = None) -> Image.Image:
        """Loads and returns the PIL Image for this page, closing disk handles immediately."""
        img = None
        if self.source_type == "pdf_page" and pdfium:
            pdf_path, page_idx = self.source_data
            doc = pdfium.PdfDocument(str(pdf_path))
            try:
                page = doc.get_page(int(page_idx))
                try:
                    if target_size:
                        pw, ph = page.get_size()
                        scale = min(target_size[0] / max(1, pw), target_size[1] / max(1, ph))
                        bitmap = page.render(scale=scale)
                    else:
                        # 300 DPI equivalent (300 / 72 = 4.1667)
                        bitmap = page.render(scale=300.0 / 72.0)
                    try:
                        img = bitmap.to_pil()
                    finally:
                        bitmap.close()
                finally:
                    page.close()
            finally:
                doc.close()
        elif self.source_type == "image_file":
            with Image.open(str(self.source_data)) as raw_im:
                raw_im.load()
                img = raw_im.copy()
        elif isinstance(self.source_data, Image.Image):
            img = self.source_data.copy()

        if img is None:
            img = Image.new("RGB", (150, 200), color=(180, 180, 180))

        if self.rotation != 0:
            img = img.rotate(-self.rotation, expand=True)

        return img

    def export_to_png(self, book_stem: str, page_num: int, unique_tag: str = "", dpi: int = 300) -> Path:
        """Exports this page item (respecting rotation and upscaling) to a lossless 300 DPI PNG."""
        slug = f"{book_stem}_{unique_tag}".strip("_") if unique_tag else book_stem
        if self.source_type == "pdf_page" and self.rotation == 0 and pdfium:
            return dnd_helper.export_page_as_png(self.source_data, page_number=page_num, book_title=slug, dpi=dpi)
        if self.source_type == "image_file" and self.rotation == 0:
            return dnd_helper.export_page_as_png(self.source_data, page_number=page_num, book_title=slug, dpi=dpi)
        pil_img = self.get_pil_image()
        try:
            return dnd_helper.export_page_as_png(pil_img, page_number=page_num, book_title=slug, dpi=dpi)
        finally:
            pil_img.close()

    def clone_as_independent_png_item(self, src_book_stem: str, src_page_num: int) -> "PageItem":
        """
        Creates a standalone PageItem backed by a lossless 300 DPI PNG in DRAG_TEMP_DIR
        so dragging a page from PDF A into PDF B remains completely independent even if
        PDF A is subsequently reordered, overwritten, or closed.
        """
        unique_suffix = f"{int(time.time() * 1000) % 1000000}"
        png_path = self.export_to_png(src_book_stem, src_page_num, unique_tag=unique_suffix, dpi=300)
        new_label = f"{src_book_stem} p{src_page_num}"
        cloned = PageItem(
            source_type="image_file",
            source_data=png_path,
            label=new_label,
            rotation=0,
        )
        cloned.width = self.width
        cloned.height = self.height
        if self.thumbnail_image is not None:
            thumb = self.thumbnail_image.copy()
            if self.rotation != 0:
                thumb = thumb.rotate(-self.rotation, expand=True)
            cloned.thumbnail_image = thumb
        return cloned


class _BookEditorBase:
    """Shared implementation for standalone BookEditorWindow and embedded BookEditorPanel."""

    THUMB_WIDTH = 135
    THUMB_HEIGHT = 180
    CARD_PAD_X = 14
    CARD_PAD_Y = 18
    _is_embedded_panel = False

    def _init_editor(
        self,
        parent: tk.Misc,
        book_source: Union[str, Path],
        dark_mode: bool = True,
        on_save_callback: Optional[callable] = None,
        on_before_save_callback: Optional[callable] = None,
    ):
        self.parent = parent
        self.book_source = Path(book_source)
        self.dark_mode = dark_mode
        self.on_save_callback = on_save_callback
        self.on_before_save_callback = on_before_save_callback

        self.pages: List[PageItem] = []
        self.selected_indices: set[int] = set()
        self.last_selected_index: Optional[int] = None
        self.is_modified = False
        self._is_loading = False
        self._closed = False

        # Drag & auto-scroll state (intra-PDF, cross-PDF Move/Copy, and external Desktop/App PNG Copy)
        self.cross_pdf_move_mode = True  # Default: Move pages when dragging from one edited PDF to another
        self.dragged_card_index: Optional[int] = None
        self._collapse_selection_on_click: Optional[int] = None
        self.drag_start_x = 0
        self.drag_start_y = 0
        self._drag_mouse_xy: Tuple[int, int] = (0, 0)
        self._drag_screen_xy: Tuple[int, int] = (0, 0)
        self._drag_ctrl_held = False
        self.is_dragging = False
        self._hover_target_editor: Optional["_BookEditorBase"] = None
        self._external_drag_triggered = False
        self._is_marquee_selecting = False
        self._marquee_origin_canvas: Tuple[float, float] = (0.0, 0.0)
        self._marquee_base_selection: set[int] = set()
        self._autoscroll_after_id: Optional[str] = None
        self._resize_after_id: Optional[str] = None

        self.card_bounds: List[Tuple[int, int, int, int]] = []

        if self not in _ACTIVE_EDITORS:
            _ACTIVE_EDITORS.append(self)

        if not self._is_embedded_panel:
            self.title(f"Visual Page Rearranger & Cover Editor - {self.book_source.name}")
            self.minsize(720, 500)
            other_windows = [
                ed for ed in get_active_editors()
                if ed is not self and not ed._is_embedded_panel
            ]
            if other_windows:
                # Auto-tile both Edit windows side-by-side with Desktop margin visible for Desktop drag-copy!
                try:
                    sw = self.winfo_screenwidth()
                    sh = max(580, self.winfo_screenheight() - 95)
                    half_w = max(620, (sw - 60) // 2)
                    first_win = other_windows[0]
                    first_win.geometry(f"{half_w}x{sh}+12+16")
                    self.geometry(f"{half_w}x{sh}+{half_w + 28}+16")
                except Exception:
                    self.geometry("1100x740")
            else:
                self.geometry("1120x740")

        self._setup_theme()
        self._build_ui()
        self._load_book()

        if not self._is_embedded_panel:
            dnd_helper.register_drop_target(self, self.on_files_dropped)
            self.protocol("WM_DELETE_WINDOW", self._on_close)
        else:
            # Also register embedded panel directly so drops in Split View target the exact hovered PDF pane
            self.after(60, self._register_embedded_drop_target)

    def _register_embedded_drop_target(self):
        if not self._closed and self.winfo_exists() and hasattr(self, "canvas"):
            try:
                dnd_helper.register_drop_target(self.canvas, self.on_files_dropped)
            except Exception:
                pass

    def _setup_theme(self):
        if self.dark_mode:
            self.bg_color = "#1e1e1e"
            self.card_bg = "#252526"
            self.card_selected_bg = "#094771"
            self.card_cover_border = "#e5a00d"
            self.card_back_cover_border = "#14b8a6"
            self.card_border = "#3e3e42"
            self.text_color = "#cccccc"
            self.text_muted = "#888888"
            self.accent_color = "#007acc"
        else:
            self.bg_color = "#f3f3f3"
            self.card_bg = "#ffffff"
            self.card_selected_bg = "#cce8ff"
            self.card_cover_border = "#d48800"
            self.card_back_cover_border = "#0f766e"
            self.card_border = "#d0d0d0"
            self.text_color = "#111111"
            self.text_muted = "#666666"
            self.accent_color = "#005fb8"

        self.configure(bg=self.bg_color)

    def _build_ui(self):
        # 1. Top Control Bar
        top_bar = tk.Frame(self, bg=self.bg_color, pady=7, padx=10)
        top_bar.pack(side=tk.TOP, fill=tk.X)

        title_frame = tk.Frame(top_bar, bg=self.bg_color)
        title_frame.pack(side=tk.LEFT, fill=tk.X, expand=True)

        self.lbl_title = tk.Label(
            title_frame,
            text=f"Editing: {self.book_source.name}",
            font=("Segoe UI", 11, "bold"),
            bg=self.bg_color,
            fg=self.text_color,
            anchor="w",
        )
        self.lbl_title.pack(anchor="w")

        self.lbl_status = tk.Label(
            title_frame,
            text="Tip: Drag pages to another open PDF to MOVE them (Ctrl+Drag = Copy) • Drag to Desktop to COPY as lossless PNG!",
            font=("Segoe UI", 8),
            bg=self.bg_color,
            fg=self.text_muted,
            anchor="w",
        )
        self.lbl_status.pack(anchor="w")

        btn_box = tk.Frame(top_bar, bg=self.bg_color)
        btn_box.pack(side=tk.RIGHT)

        self.btn_save = tk.Button(
            btn_box,
            text="💾 Save / Compile PDF",
            command=self.save_pdf,
            font=("Segoe UI", 9, "bold"),
            bg="#2ea44f" if self.dark_mode else "#1f883d",
            fg="white",
            relief=tk.FLAT,
            padx=10,
            pady=4,
            cursor="hand2",
        )
        self.btn_save.pack(side=tk.RIGHT, padx=3)

        self.btn_save_as = tk.Button(
            btn_box,
            text="💾 Save As...",
            command=self.save_as_pdf,
            font=("Segoe UI", 9),
            bg="#3a3d41" if self.dark_mode else "#e0e0e0",
            fg=self.text_color,
            relief=tk.FLAT,
            padx=8,
            pady=4,
            cursor="hand2",
        )
        self.btn_save_as.pack(side=tk.RIGHT, padx=3)

        if not self._is_embedded_panel:
            self.btn_open_second = tk.Button(
                btn_box,
                text="📖⇄📖 Open 2nd PDF...",
                command=self.open_second_pdf_window,
                font=("Segoe UI", 9, "bold"),
                bg="#0284c7",
                fg="white",
                relief=tk.FLAT,
                padx=9,
                pady=4,
                cursor="hand2",
            )
            self.btn_open_second.pack(side=tk.RIGHT, padx=4)

        # 2. Page Manipulation Toolbar
        tool_bar = tk.Frame(self, bg=self.card_bg, pady=5, padx=8, bd=1, relief=tk.SOLID)
        tool_bar.pack(side=tk.TOP, fill=tk.X)

        self.btn_cover = tk.Button(
            tool_bar,
            text="⭐ Cover",
            command=self.set_selected_as_cover,
            font=("Segoe UI", 9, "bold"),
            bg="#b8860b",
            fg="white",
            relief=tk.FLAT,
            padx=7,
            pady=3,
            cursor="hand2",
        )
        self.btn_cover.pack(side=tk.LEFT, padx=2)

        self.btn_back_cover = tk.Button(
            tool_bar,
            text="🔚 Back Cover",
            command=self.set_selected_as_back_cover,
            font=("Segoe UI", 9, "bold"),
            bg="#0f766e",
            fg="white",
            relief=tk.FLAT,
            padx=7,
            pady=3,
            cursor="hand2",
        )
        self.btn_back_cover.pack(side=tk.LEFT, padx=2)

        self.btn_move_left = tk.Button(
            tool_bar,
            text="◀",
            command=lambda: self.move_selected(-1),
            font=("Segoe UI", 9, "bold"),
            bg="#3a3d41" if self.dark_mode else "#e0e0e0",
            fg=self.text_color,
            relief=tk.FLAT,
            padx=6,
            pady=3,
            cursor="hand2",
        )
        self.btn_move_left.pack(side=tk.LEFT, padx=2)

        self.btn_move_right = tk.Button(
            tool_bar,
            text="▶",
            command=lambda: self.move_selected(1),
            font=("Segoe UI", 9, "bold"),
            bg="#3a3d41" if self.dark_mode else "#e0e0e0",
            fg=self.text_color,
            relief=tk.FLAT,
            padx=6,
            pady=3,
            cursor="hand2",
        )
        self.btn_move_right.pack(side=tk.LEFT, padx=2)

        self.btn_add_photos = tk.Button(
            tool_bar,
            text="➕ Add Images / PDF...",
            command=self.prompt_add_photos,
            font=("Segoe UI", 9, "bold"),
            bg=self.accent_color,
            fg="white",
            relief=tk.FLAT,
            padx=8,
            pady=3,
            cursor="hand2",
        )
        self.btn_add_photos.pack(side=tk.LEFT, padx=3)

        self.btn_rotate = tk.Button(
            tool_bar,
            text="🔄 90°",
            command=self.rotate_selected,
            font=("Segoe UI", 9),
            bg="#3a3d41" if self.dark_mode else "#e0e0e0",
            fg=self.text_color,
            relief=tk.FLAT,
            padx=6,
            pady=3,
            cursor="hand2",
        )
        self.btn_rotate.pack(side=tk.LEFT, padx=2)

        self.btn_upscale = tk.Button(
            tool_bar,
            text="✨ Upscale 2x",
            command=self.upscale_selected_pages,
            font=("Segoe UI", 9, "bold"),
            bg="#6f42c1" if self.dark_mode else "#8250df",
            fg="white",
            relief=tk.FLAT,
            padx=7,
            pady=3,
            cursor="hand2",
        )
        self.btn_upscale.pack(side=tk.LEFT, padx=2)

        self.btn_delete = tk.Button(
            tool_bar,
            text="🗑️ Delete",
            command=self.delete_selected,
            font=("Segoe UI", 9),
            bg="#b32d2e" if self.dark_mode else "#d1242f",
            fg="white",
            relief=tk.FLAT,
            padx=6,
            pady=3,
            cursor="hand2",
        )
        self.btn_delete.pack(side=tk.LEFT, padx=2)

        self.btn_cross_mode = tk.Button(
            tool_bar,
            text="✂️ PDF⇄PDF: Move",
            command=self.toggle_cross_pdf_transfer_mode,
            font=("Segoe UI", 9, "bold"),
            bg="#d97706" if self.dark_mode else "#b45309",
            fg="white",
            relief=tk.FLAT,
            padx=7,
            pady=3,
            cursor="hand2",
        )
        self.btn_cross_mode.pack(side=tk.LEFT, padx=4)

        # Creative App Integration on Right (Lossless PNG output for Photoshop, Clip Studio & Aseprite)
        ps_box = tk.Frame(tool_bar, bg=self.card_bg)
        ps_box.pack(side=tk.RIGHT)

        self.btn_photoshop = tk.Button(
            ps_box,
            text="🎨 Photoshop (PNG)",
            command=self.open_selected_in_photoshop,
            font=("Segoe UI", 9, "bold"),
            bg="#001e36" if self.dark_mode else "#31a8ff",
            fg="#31a8ff" if self.dark_mode else "#ffffff",
            relief=tk.FLAT,
            padx=8,
            pady=3,
            cursor="hand2",
        )
        self.btn_photoshop.pack(side=tk.RIGHT, padx=2)

        self.btn_csp = tk.Button(
            ps_box,
            text="🖌️ Clip Studio (PNG)",
            command=self.open_selected_in_clip_studio,
            font=("Segoe UI", 9),
            bg="#3a3d41" if self.dark_mode else "#e0e0e0",
            fg=self.text_color,
            relief=tk.FLAT,
            padx=7,
            pady=3,
            cursor="hand2",
        )
        self.btn_csp.pack(side=tk.RIGHT, padx=2)

        self.btn_aseprite = tk.Button(
            ps_box,
            text="👾 Aseprite (PNG)",
            command=self.open_selected_in_aseprite,
            font=("Segoe UI", 9, "bold"),
            bg="#5c3d6e" if self.dark_mode else "#7d5295",
            fg="#ffffff",
            relief=tk.FLAT,
            padx=8,
            pady=3,
            cursor="hand2",
        )
        self.btn_aseprite.pack(side=tk.RIGHT, padx=2)

        # 3. Central Canvas with Scrollbar for Thumbnail Grid
        canvas_frame = tk.Frame(self, bg=self.bg_color)
        canvas_frame.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=6, pady=6)

        self.canvas = tk.Canvas(
            canvas_frame,
            bg=self.bg_color,
            highlightthickness=0,
            bd=0,
            yscrollincrement=1,
        )
        self.v_scrollbar = ttk.Scrollbar(canvas_frame, orient=tk.VERTICAL, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.v_scrollbar.set)

        self.v_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        # Canvas event bindings
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.canvas.bind("<ButtonPress-1>", self._on_canvas_press)
        self.canvas.bind("<B1-Motion>", self._on_canvas_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_canvas_release)
        self.canvas.bind("<Button-3>", self._on_canvas_right_click)
        self.canvas.bind("<Double-Button-1>", self._on_canvas_double_click)
        self.canvas.bind("<MouseWheel>", self._on_mousewheel)
        self.bind("<MouseWheel>", self._on_mousewheel)

        # Keyboard shortcuts
        self.bind("<Control-s>", lambda e: self.save_pdf())
        self.bind("<Control-a>", lambda e: self.select_all_pages())
        self.bind("<Delete>", lambda e: self.delete_selected())
        self.bind("<Left>", lambda e: self.move_selected(-1))
        self.bind("<Right>", lambda e: self.move_selected(1))

    def toggle_cross_pdf_transfer_mode(self):
        """Toggles whether dragging pages between two open PDFs Moves them (default) or Copies them."""
        self.cross_pdf_move_mode = not self.cross_pdf_move_mode
        if self.cross_pdf_move_mode:
            self.btn_cross_mode.config(
                text="✂️ PDF⇄PDF: Move",
                bg="#d97706" if self.dark_mode else "#b45309",
            )
            self.lbl_status.config(
                text="Cross-PDF Drag Mode: ✂️ MOVE (dragging pages to another edited PDF moves them; dragging to Desktop still copies PNG)."
            )
        else:
            self.btn_cross_mode.config(
                text="📋 PDF⇄PDF: Copy",
                bg="#15803d" if self.dark_mode else "#166534",
            )
            self.lbl_status.config(
                text="Cross-PDF Drag Mode: 📋 COPY (dragging pages to another edited PDF duplicates them without removing from source)."
            )
        # Keep sibling active editors synced to the same Move/Copy toggle for consistency
        for ed in get_active_editors():
            if ed is not self and ed.cross_pdf_move_mode != self.cross_pdf_move_mode:
                ed.cross_pdf_move_mode = self.cross_pdf_move_mode
                if hasattr(ed, "btn_cross_mode") and ed.btn_cross_mode.winfo_exists():
                    ed.btn_cross_mode.config(
                        text="✂️ PDF⇄PDF: Move" if self.cross_pdf_move_mode else "📋 PDF⇄PDF: Copy",
                        bg=("#d97706" if ed.dark_mode else "#b45309")
                        if self.cross_pdf_move_mode
                        else ("#15803d" if ed.dark_mode else "#166534"),
                    )

    def open_second_pdf_window(self):
        """Opens a second PDF or scan folder in a side-by-side BookEditorWindow for cross-PDF drag & drop."""
        initial_dir = self.book_source.parent if self.book_source.is_file() else self.book_source
        chosen = filedialog.askopenfilename(
            parent=self,
            initialdir=str(initial_dir) if initial_dir.exists() else None,
            title="Open 2nd PDF to Drag & Drop Pages Between Books",
            filetypes=[("PDF Documents", "*.pdf"), ("All Files", "*.*")],
        )
        if not chosen:
            return
        second_win = BookEditorWindow(
            self.parent,
            Path(chosen),
            dark_mode=self.dark_mode,
            on_save_callback=self.on_save_callback,
        )
        # Tile the two windows side-by-side if standalone
        try:
            sw = self.winfo_screenwidth()
            sh = max(600, self.winfo_screenheight() - 70)
            half_w = max(640, sw // 2 - 12)
            if not self._is_embedded_panel:
                self.geometry(f"{half_w}x{sh}+4+10")
            second_win.geometry(f"{half_w}x{sh}+{half_w + 12}+10")
            second_win.lift()
        except Exception:
            pass

    def _on_canvas_configure(self, event):
        if self._resize_after_id:
            try:
                self.after_cancel(self._resize_after_id)
            except Exception:
                pass
        self._resize_after_id = self.after(20, self.render_grid)

    def _on_mousewheel(self, event):
        if self.canvas.winfo_exists():
            self.canvas.yview_scroll(int(-65 * (event.delta / 120)), "units")

    def select_all_pages(self):
        if self.pages:
            self.selected_indices = set(range(len(self.pages)))
            self.last_selected_index = 0
            self.render_grid()
            self.lbl_status.config(text=f"Selected all {len(self.pages)} pages.")

    def _load_book(self):
        """Loads pages from PDF or folder in background thread."""
        self._is_loading = True
        self.btn_save.config(state=tk.DISABLED, text="⏳ Loading...")
        self.btn_save_as.config(state=tk.DISABLED)
        self.lbl_status.config(text="Loading pages and generating previews...")
        self.update_idletasks()

        def _worker():
            pages = []
            if self.book_source.is_file() and self.book_source.suffix.lower() == ".pdf":
                if pdfium:
                    try:
                        doc = pdfium.PdfDocument(str(self.book_source))
                        try:
                            for i in range(len(doc)):
                                if self._closed:
                                    break
                                p = PageItem(
                                    source_type="pdf_page",
                                    source_data=(self.book_source, i),
                                    label=f"Page {i + 1}",
                                )
                                page_obj = doc.get_page(i)
                                try:
                                    pw, ph = page_obj.get_size()
                                    p.width, p.height = int(pw), int(ph)
                                    scale = min(self.THUMB_WIDTH / max(1, pw), self.THUMB_HEIGHT / max(1, ph))
                                    bitmap = page_obj.render(scale=scale)
                                    try:
                                        p.thumbnail_image = bitmap.to_pil()
                                    finally:
                                        bitmap.close()
                                finally:
                                    page_obj.close()
                                pages.append(p)
                        finally:
                            doc.close()
                    except Exception as err:
                        err_msg = str(err)
                        if not self._closed:
                            try:
                                self.after(
                                    0,
                                    lambda m=err_msg: messagebox.showerror("Error Loading PDF", m)
                                    if self.winfo_exists()
                                    else None,
                                )
                            except Exception:
                                pass
            elif self.book_source.is_dir():
                img_files = sorted(
                    [
                        p for p in self.book_source.iterdir()
                        if p.is_file()
                        and p.suffix.lower() in SUPPORTED_IMAGE_EXTS
                        and not p.name.startswith((".", "._"))
                    ],
                    key=lambda x: _natural_key(x.name),
                )
                if not img_files:
                    img_files = sorted(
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
                        key=lambda x: _natural_key(str(x.relative_to(self.book_source))),
                    )
                for f in img_files:
                    if self._closed:
                        break
                    p = PageItem(source_type="image_file", source_data=f, label=f.name)
                    try:
                        with Image.open(f) as im:
                            im.load()
                            p.width, p.height = im.size
                            thumb = im.copy()
                            thumb.thumbnail((self.THUMB_WIDTH, self.THUMB_HEIGHT))
                            p.thumbnail_image = thumb
                    except Exception:
                        pass
                    pages.append(p)

            def _done():
                self._is_loading = False
                if self._closed or not self.winfo_exists():
                    return
                self.btn_save.config(state=tk.NORMAL, text="💾 Save / Compile PDF")
                self.btn_save_as.config(state=tk.NORMAL)
                self.pages = pages
                if self.pages:
                    self.selected_indices = {0}
                    self.last_selected_index = 0
                self.lbl_status.config(
                    text=(
                        f"Loaded {len(self.pages)} pages. Drag cards to reorder, drag onto another open PDF to copy pages across books, "
                        "or drag out to Photoshop/CSP as lossless PNG."
                    )
                )
                self.render_grid()

            try:
                if not self._closed:
                    self.after(0, _done)
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def render_grid(self):
        """Draws thumbnail cards on canvas in responsive grid."""
        if not self.canvas.winfo_exists():
            return
        self.canvas.delete("all")
        self.card_bounds.clear()

        canvas_width = self.canvas.winfo_width()
        if canvas_width <= 50:
            canvas_width = 1000

        col_width = self.THUMB_WIDTH + self.CARD_PAD_X * 2
        cols = max(1, canvas_width // col_width)
        start_x = max(10, (canvas_width - (cols * col_width)) // 2)
        row_max_h = self.THUMB_HEIGHT + self.CARD_PAD_Y * 2 + 35

        if not self.pages:
            self.canvas.create_text(
                canvas_width // 2,
                120,
                text="Drop images or pages from another PDF here",
                font=("Segoe UI", 11, "bold"),
                fill=self.text_muted,
            )

        for idx, page in enumerate(self.pages):
            col = idx % cols
            row = idx // cols

            card_x1 = start_x + col * col_width + self.CARD_PAD_X
            card_y1 = 15 + row * row_max_h
            card_x2 = card_x1 + self.THUMB_WIDTH
            card_y2 = card_y1 + self.THUMB_HEIGHT + 35

            self.card_bounds.append((card_x1 - 5, card_y1 - 5, card_x2 + 5, card_y2 + 5))

            is_selected = idx in self.selected_indices
            is_cover = idx == 0
            is_back_cover = len(self.pages) > 1 and idx == len(self.pages) - 1

            bg = self.card_selected_bg if is_selected else self.card_bg
            if is_cover:
                border_color = self.card_cover_border
            elif is_back_cover:
                border_color = self.card_back_cover_border
            elif is_selected:
                border_color = self.accent_color
            else:
                border_color = self.card_border
            border_width = 3 if (is_cover or is_back_cover or is_selected) else 1

            self.canvas.create_rectangle(
                card_x1 - 4,
                card_y1 - 4,
                card_x2 + 4,
                card_y2 + 4,
                fill=bg,
                outline=border_color,
                width=border_width,
                tags=(f"card_{idx}", "card"),
            )

            if page.thumbnail_image:
                if not page.photo_image or page.rotation != getattr(page, "_cached_rot", None):
                    img = page.thumbnail_image
                    if page.rotation != 0:
                        img = img.rotate(-page.rotation, expand=True)
                    page.photo_image = ImageTk.PhotoImage(img)
                    page._cached_rot = page.rotation

                img_x = card_x1 + (self.THUMB_WIDTH - page.photo_image.width()) // 2
                img_y = card_y1 + 22 + (self.THUMB_HEIGHT - page.photo_image.height()) // 2
                self.canvas.create_image(
                    img_x,
                    img_y,
                    anchor=tk.NW,
                    image=page.photo_image,
                    tags=(f"card_{idx}", "card"),
                )

            if is_cover:
                badge_text = "★ COVER (Page 1)"
                badge_color = "#e5a00d"
            elif is_back_cover:
                badge_text = f"🔚 BACK COVER (Page {idx + 1})"
                badge_color = self.card_back_cover_border
            else:
                badge_text = f"Page {idx + 1}"
                badge_color = self.accent_color if is_selected else self.text_color

            self.canvas.create_text(
                card_x1 + 4,
                card_y1 + 4,
                text=badge_text,
                anchor=tk.NW,
                font=("Segoe UI", 9, "bold"),
                fill=badge_color,
                tags=(f"card_{idx}", "card"),
            )

            lbl_text = page.label if page.label else f"{page.width}x{page.height}"
            if len(lbl_text) > 16:
                lbl_text = lbl_text[:14] + "…"
            self.canvas.create_text(
                card_x1 + self.THUMB_WIDTH // 2,
                card_y2 - 8,
                text=lbl_text,
                anchor=tk.S,
                font=("Segoe UI", 8),
                fill=self.text_muted,
                tags=(f"card_{idx}", "card"),
            )

        total_rows = (len(self.pages) + cols - 1) // cols if self.pages else 1
        total_height = 20 + total_rows * row_max_h + 30
        self.canvas.configure(scrollregion=(0, 0, canvas_width, total_height))

    def _get_card_at_pos(self, x: int, y: int) -> Optional[int]:
        canvas_x = self.canvas.canvasx(x)
        canvas_y = self.canvas.canvasy(y)
        for idx, (x1, y1, x2, y2) in enumerate(self.card_bounds):
            if x1 <= canvas_x <= x2 and y1 <= canvas_y <= y2:
                return idx
        return None

    def _get_drop_slot_at_pos(self, x: int, y: int) -> Tuple[int, Optional[Tuple[float, float, float]]]:
        """
        Determines the exact page insertion slot (0 .. len(self.pages)) for cursor (x, y)
        and returns (slot_index, (line_x, line_y1, line_y2)).
        """
        if not self.card_bounds:
            return 0, None
        cx = self.canvas.canvasx(x)
        cy = self.canvas.canvasy(y)

        best_idx = 0
        best_score = float("inf")
        for idx, (x1, y1, x2, y2) in enumerate(self.card_bounds):
            if y1 <= cy <= y2:
                dy = 0.0
            else:
                dy = min(abs(cy - y1), abs(cy - y2)) * 4.0
            if x1 <= cx <= x2:
                dx = 0.0
            else:
                dx = min(abs(cx - x1), abs(cx - x2))
            score = dy + dx
            if score < best_score:
                best_score = score
                best_idx = idx

        x1, y1, x2, y2 = self.card_bounds[best_idx]
        mid_x = (x1 + x2) / 2.0
        if cx <= mid_x:
            return best_idx, (x1 - 3, y1, y2)
        return best_idx + 1, (x2 + 3, y1, y2)

    def _clear_cross_editor_visuals(self):
        if self._hover_target_editor is not None:
            try:
                if not self._hover_target_editor._closed and self._hover_target_editor.canvas.winfo_exists():
                    self._hover_target_editor.canvas.delete("drag_indicator")
            except Exception:
                pass
            self._hover_target_editor = None

    def _stop_autoscroll(self):
        if self._autoscroll_after_id is not None:
            try:
                self.after_cancel(self._autoscroll_after_id)
            except Exception:
                pass
            self._autoscroll_after_id = None

    def _ensure_autoscroll_running(self):
        if self._autoscroll_after_id is None and not self._closed and self.winfo_exists():
            self._autoscroll_after_id = self.after(25, self._autoscroll_tick)

    def _autoscroll_tick(self):
        self._autoscroll_after_id = None
        if self._closed or not self.winfo_exists() or not self.canvas.winfo_exists():
            return
        if not (self.is_dragging or self._is_marquee_selecting):
            return

        # Determine which editor's canvas should auto-scroll (self or hovered cross-PDF target editor)
        active_ed = self._hover_target_editor if (self.is_dragging and self._hover_target_editor is not None) else self
        if active_ed._closed or not active_ed.canvas.winfo_exists():
            return

        if active_ed is self:
            mx, my = self._drag_mouse_xy
        else:
            sx, sy = self._drag_screen_xy
            mx = sx - active_ed.canvas.winfo_rootx()
            my = sy - active_ed.canvas.winfo_rooty()

        ch = max(1, active_ed.canvas.winfo_height())
        edge_zone = 65
        scroll_px = 0

        if 0 <= my < edge_zone or (-20 <= my < 0 and active_ed is self):
            intensity = min(3.2, (edge_zone - max(0, my)) / 20.0)
            top_frac, _ = active_ed.canvas.yview()
            if top_frac > 0.0:
                scroll_px = -max(3, int(round(intensity * 13)))
        elif ch - edge_zone < my <= ch + 20:
            intensity = min(3.2, (min(ch + 20, my) - (ch - edge_zone)) / 20.0)
            _, bot_frac = active_ed.canvas.yview()
            if bot_frac < 1.0:
                scroll_px = max(3, int(round(intensity * 13)))

        if scroll_px != 0:
            active_ed.canvas.yview_scroll(scroll_px, "units")
            if self.is_dragging:
                if active_ed is self:
                    self._update_drag_visuals(mx, my)
                else:
                    self._update_cross_editor_drag_visuals(active_ed, mx, my)
            elif self._is_marquee_selecting:
                self._update_marquee_visuals(mx, my)

        self._autoscroll_after_id = self.after(25, self._autoscroll_tick)

    def _scroll_card_into_view(self, idx: int):
        if not (0 <= idx < len(self.card_bounds)) or not self.canvas.winfo_exists():
            return
        self.update_idletasks()
        sr = self.canvas.cget("scrollregion")
        if not sr:
            return
        parts = [float(v) for v in str(sr).split()]
        if len(parts) != 4 or parts[3] <= 0:
            return
        total_h = parts[3]
        ch = max(1, self.canvas.winfo_height())
        if total_h <= ch:
            return
        _, y1, _, y2 = self.card_bounds[idx]
        top_y = self.canvas.canvasy(0)
        bot_y = top_y + ch
        if y1 < top_y + 10:
            self.canvas.yview_moveto(max(0.0, (y1 - 15) / total_h))
        elif y2 > bot_y - 10:
            self.canvas.yview_moveto(min(1.0, (y2 - ch + 15) / total_h))

    def _on_canvas_press(self, event):
        idx = self._get_card_at_pos(event.x, event.y)
        self.drag_start_x = event.x
        self.drag_start_y = event.y
        self._drag_mouse_xy = (event.x, event.y)
        self._drag_screen_xy = (event.x_root, event.y_root)
        self.is_dragging = False
        self._external_drag_triggered = False
        self._clear_cross_editor_visuals()
        self._is_marquee_selecting = False
        self._collapse_selection_on_click = None

        ctrl_held = bool(event.state & 0x0004)
        shift_held = bool(event.state & 0x0001)

        if idx is not None:
            self.dragged_card_index = idx
            if shift_held and self.last_selected_index is not None:
                lo, hi = sorted((self.last_selected_index, idx))
                if ctrl_held:
                    self.selected_indices.update(range(lo, hi + 1))
                else:
                    self.selected_indices = set(range(lo, hi + 1))
                self.render_grid()
            elif ctrl_held:
                if idx in self.selected_indices and len(self.selected_indices) > 1:
                    self.selected_indices.remove(idx)
                else:
                    self.selected_indices.add(idx)
                self.last_selected_index = idx
                self.render_grid()
            else:
                if idx in self.selected_indices and len(self.selected_indices) > 1:
                    # Keep multi-selection intact in case user starts dragging the group!
                    self._collapse_selection_on_click = idx
                else:
                    self.selected_indices = {idx}
                    self.last_selected_index = idx
                    self.render_grid()
        else:
            self.dragged_card_index = None
            self._is_marquee_selecting = True
            self._marquee_origin_canvas = (self.canvas.canvasx(event.x), self.canvas.canvasy(event.y))
            self._marquee_base_selection = set(self.selected_indices) if (ctrl_held or shift_held) else set()
            if not (ctrl_held or shift_held) and self.selected_indices:
                self.selected_indices.clear()
                self.render_grid()
            self._ensure_autoscroll_running()

    def _on_canvas_right_click(self, event):
        idx = self._get_card_at_pos(event.x, event.y)
        if idx is not None and idx not in self.selected_indices:
            self.selected_indices = {idx}
            self.last_selected_index = idx
            self.render_grid()
        if not self.selected_indices:
            return

        sel_cnt = len(self.selected_indices)
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(
            label=f"🖥️ Copy {sel_cnt} Selected Page(s) to Desktop (PNG)",
            command=self.copy_selected_to_desktop,
        )
        menu.add_command(
            label=f"🎨 Open {sel_cnt} Selected Page(s) in Photoshop (PNG)",
            command=self.open_selected_in_photoshop,
        )
        menu.add_command(
            label=f"🖌️ Open {sel_cnt} Selected Page(s) in Clip Studio Paint (PNG)",
            command=self.open_selected_in_clip_studio,
        )
        menu.add_command(
            label=f"👾 Import {sel_cnt} Selected Page(s) to Aseprite (PNG)",
            command=self.open_selected_in_aseprite,
        )
        menu.add_command(
            label=f"💾 Export {sel_cnt} Selected Page(s) as PNG File(s)...",
            command=self.export_selected_pages_to_png_folder,
        )

        # Quick Move / Copy to Other Open PDF actions when another PDF editor is open!
        other_editors = [ed for ed in get_active_editors() if ed is not self]
        if other_editors:
            menu.add_separator()
            for other in other_editors:
                menu.add_command(
                    label=f"✂️ Move {sel_cnt} Page(s) to '{other.book_source.name}'",
                    command=lambda target=other: self.move_selected_pages_to_editor(target),
                )
                menu.add_command(
                    label=f"📥 Copy {sel_cnt} Page(s) to '{other.book_source.name}'",
                    command=lambda target=other: self.copy_selected_pages_to_editor(target),
                )

        menu.add_separator()
        menu.add_command(label="⭐ Set as Cover (Move to Page 1)", command=self.set_selected_as_cover)
        menu.add_command(label="🔚 Set as Back Cover (Move to Last Page)", command=self.set_selected_as_back_cover)
        menu.add_command(label="✨ Smooth Upscale 2x", command=self.upscale_selected_pages)
        menu.add_command(label="🔄 Rotate 90°", command=self.rotate_selected)
        menu.add_separator()
        menu.add_command(label="🗑️ Delete Selected Page(s)", command=self.delete_selected)
        menu.tk_popup(event.x_root, event.y_root)

    def _update_drag_visuals(self, x: int, y: int):
        self.canvas.delete("drag_indicator")
        _slot_idx, line_coords = self._get_drop_slot_at_pos(x, y)
        if line_coords is not None:
            lx, ly1, ly2 = line_coords
            self.canvas.create_line(
                lx, ly1, lx, ly2,
                fill="#00ffcc", width=4, tags="drag_indicator",
            )
            self.canvas.create_oval(
                lx - 5, ly1 - 4, lx + 5, ly1 + 6,
                fill="#00ffcc", outline="", tags="drag_indicator",
            )
        cnt = len(self.selected_indices)
        cx = self.canvas.canvasx(x)
        cy = self.canvas.canvasy(y)
        badge_lbl = (
            f"📄 Moving {cnt} pages"
            if cnt > 1
            else f"📄 Moving Page {(min(self.selected_indices) + 1) if self.selected_indices else 1}"
        )
        tid = self.canvas.create_text(
            cx + 18,
            cy + 14,
            text=badge_lbl,
            anchor=tk.NW,
            font=("Segoe UI", 9, "bold"),
            fill="#ffffff",
            tags="drag_indicator",
        )
        bbox = self.canvas.bbox(tid)
        if bbox:
            bg_id = self.canvas.create_rectangle(
                bbox[0] - 6, bbox[1] - 3, bbox[2] + 6, bbox[3] + 3,
                fill="#007acc", outline="#00ffcc", width=1, tags="drag_indicator",
            )
            self.canvas.tag_lower(bg_id, tid)

    def _is_effective_cross_pdf_move(self, ctrl_held: Optional[bool] = None) -> bool:
        if ctrl_held is None:
            ctrl_held = self._drag_ctrl_held
        if ctrl_held:
            return False
        return bool(self.cross_pdf_move_mode)

    def _update_cross_editor_drag_visuals(self, target_ed: "_BookEditorBase", tx: int, ty: int):
        """Draws a live Move (amber) or Copy (green) insertion indicator on the target PDF editor."""
        if not target_ed.canvas.winfo_exists():
            return
        target_ed.canvas.delete("drag_indicator")
        slot_idx, line_coords = target_ed._get_drop_slot_at_pos(tx, ty)
        is_move = self._is_effective_cross_pdf_move()
        line_col = "#f59e0b" if is_move else "#22c55e"
        box_fill = "#b45309" if is_move else "#15803d"
        box_outline = "#fcd34d" if is_move else "#4ade80"

        if line_coords is not None:
            lx, ly1, ly2 = line_coords
            target_ed.canvas.create_line(
                lx, ly1, lx, ly2,
                fill=line_col, width=5, tags="drag_indicator",
            )
            target_ed.canvas.create_oval(
                lx - 6, ly1 - 5, lx + 6, ly1 + 7,
                fill=line_col, outline="#ffffff", width=1, tags="drag_indicator",
            )
        cnt = len(self.selected_indices)
        cx = target_ed.canvas.canvasx(tx)
        cy = target_ed.canvas.canvasy(ty)
        if is_move:
            badge_lbl = f"✂️ Move {cnt} page(s) to Page {slot_idx + 1}  (Ctrl = Copy)"
        else:
            badge_lbl = f"📥 Copy {cnt} page(s) to Page {slot_idx + 1}"
        tid = target_ed.canvas.create_text(
            cx + 16,
            cy + 14,
            text=badge_lbl,
            anchor=tk.NW,
            font=("Segoe UI", 9, "bold"),
            fill="#ffffff",
            tags="drag_indicator",
        )
        bbox = target_ed.canvas.bbox(tid)
        if bbox:
            bg_id = target_ed.canvas.create_rectangle(
                bbox[0] - 7, bbox[1] - 4, bbox[2] + 7, bbox[3] + 4,
                fill=box_fill, outline=box_outline, width=2, tags="drag_indicator",
            )
            target_ed.canvas.tag_lower(bg_id, tid)

    def _update_marquee_visuals(self, x: int, y: int):
        ox, oy = self._marquee_origin_canvas
        cx = self.canvas.canvasx(x)
        cy = self.canvas.canvasy(y)
        rx1, ry1 = min(ox, cx), min(oy, cy)
        rx2, ry2 = max(ox, cx), max(oy, cy)

        hit = set(self._marquee_base_selection)
        for idx, (bx1, by1, bx2, by2) in enumerate(self.card_bounds):
            if not (bx2 < rx1 or bx1 > rx2 or by2 < ry1 or by1 > ry2):
                hit.add(idx)

        if hit != self.selected_indices:
            self.selected_indices = hit
            self.render_grid()

        self.canvas.delete("marquee_rect")
        self.canvas.create_rectangle(
            rx1, ry1, rx2, ry2,
            outline="#00b4ff", width=2, dash=(5, 3), tags="marquee_rect",
        )

    def _is_screen_pos_outside_all_editor_windows(self, x_root: int, y_root: int, margin: int = 2) -> bool:
        """Returns True as soon as cursor leaves all active BookEditor toplevel windows (e.g. onto Desktop)."""
        checked_tops = set()
        for ed in get_active_editors():
            try:
                top = ed.winfo_toplevel()
                if top in checked_tops or not top.winfo_exists() or not top.winfo_viewable():
                    continue
                checked_tops.add(top)
                wx = top.winfo_rootx()
                wy = top.winfo_rooty()
                ww = top.winfo_width()
                wh = top.winfo_height()
                if (wx - margin) <= x_root <= (wx + ww + margin) and (wy - margin) <= y_root <= (wy + wh + margin):
                    return False
            except Exception:
                continue
        return True

    def _remove_moved_indices(self, moved_indices: List[int], target_name: str = "other PDF"):
        """Removes pages that were moved into another PDF editor, updating selection and modified flag."""
        if self._closed or not self.winfo_exists():
            return
        valid = sorted({i for i in moved_indices if 0 <= i < len(self.pages)}, reverse=True)
        if not valid:
            return
        for idx in valid:
            self.pages.pop(idx)

        if self.pages:
            next_sel = min(min(valid), len(self.pages) - 1)
            self.selected_indices = {next_sel}
            self.last_selected_index = next_sel
        else:
            self.selected_indices.clear()
            self.last_selected_index = None

        self.is_modified = True
        self.render_grid()
        self.lbl_status.config(
            text=f"✂️ Moved {len(valid)} page(s) out to '{target_name}' ({len(self.pages)} remaining). Click Save to update this PDF."
        )

    def _start_outbound_png_ole_drag(self):
        """
        Exports selected page(s) to lossless 300 DPI PNG files and hands off the active drag
        gesture to Windows Shell SHDoDragDrop:
        - Dropping onto Windows Desktop / File Explorer / Photoshop COPIES the lossless PNG(s)
          while keeping all pages in this PDF intact.
        - Dropping onto another open BookEditor window (even across a Desktop gap or second process)
          inserts the page(s) into that PDF and MOVES them out of this PDF (unless in Copy mode / Ctrl).
        """
        global _ACTIVE_EXTERNAL_DRAG_INFO
        if self._external_drag_triggered or dnd_helper.is_ole_drag_active():
            return

        indices = sorted(i for i in self.selected_indices if 0 <= i < len(self.pages))
        if not indices:
            return

        should_move_if_editor = self._is_effective_cross_pdf_move()
        self._external_drag_triggered = True
        self._stop_autoscroll()
        self.canvas.delete("drag_indicator")
        self._clear_cross_editor_visuals()
        self.is_dragging = False
        self.dragged_card_index = None

        try:
            self.lbl_status.config(
                text=f"📤 Dragging {len(indices)} lossless 300 DPI PNG page(s) — drop on Desktop to Copy, or onto another PDF to Move..."
            )
            self.update_idletasks()
            png_paths = self._export_indices_to_temp_pngs(indices)
            if not png_paths:
                return

            try:
                src_hwnd = int(self.winfo_toplevel().winfo_id())
            except Exception:
                src_hwnd = None

            drag_info = {
                "source": self,
                "indices": list(indices),
                "move": should_move_if_editor,
                "handled_by_editor": False,
            }
            _ACTIVE_EXTERNAL_DRAG_INFO = drag_info
            try:
                dropped = dnd_helper.start_file_drag(png_paths, source_hwnd=src_hwnd)
            finally:
                # Keep drag_info alive briefly so queued WM_DROPFILES (after(10, ...)) on a target editor sees it
                self.after(180, lambda info=drag_info: self._clear_external_drag_info(info))

            if dropped and self.winfo_exists():
                # Check if dropped onto a separate OS process running BookEditorWindow
                drop_hwnd, drop_title = dnd_helper.get_top_window_at_cursor()
                if (
                    not drag_info["handled_by_editor"]
                    and should_move_if_editor
                    and drop_hwnd
                    and src_hwnd
                    and drop_hwnd != src_hwnd
                    and "Visual Page Rearranger & Cover Editor" in drop_title
                ):
                    target_lbl = drop_title.split(" - ", 1)[-1] if " - " in drop_title else "2nd PDF"
                    self.after(40, lambda idx_list=list(indices), tl=target_lbl: self._remove_moved_indices(idx_list, tl))
                elif not drag_info["handled_by_editor"]:
                    self.lbl_status.config(
                        text=f"🖥️ Copied {len(png_paths)} lossless 300 DPI PNG image(s) to Desktop / target app!"
                    )
            elif self.winfo_exists():
                self.lbl_status.config(text="Drag cancelled.")
        except Exception as err:
            if self.winfo_exists():
                self.lbl_status.config(text=f"Drag export error: {err}")
        finally:
            self._external_drag_triggered = False

    def _clear_external_drag_info(self, info: dict):
        global _ACTIVE_EXTERNAL_DRAG_INFO
        if _ACTIVE_EXTERNAL_DRAG_INFO is info:
            _ACTIVE_EXTERNAL_DRAG_INFO = None

    def _on_canvas_drag(self, event):
        if self._external_drag_triggered or dnd_helper.is_ole_drag_active():
            return

        self._drag_mouse_xy = (event.x, event.y)
        self._drag_screen_xy = (event.x_root, event.y_root)
        self._drag_ctrl_held = bool(event.state & 0x0004)

        if self._is_marquee_selecting:
            self._update_marquee_visuals(event.x, event.y)
            self._ensure_autoscroll_running()
            return

        if self.dragged_card_index is None:
            return

        dist = ((event.x - self.drag_start_x) ** 2 + (event.y - self.drag_start_y) ** 2) ** 0.5
        if dist > 8 and not self.is_dragging:
            self.is_dragging = True
            self._collapse_selection_on_click = None
            if self.dragged_card_index not in self.selected_indices:
                self.selected_indices = {self.dragged_card_index}
            self._ensure_autoscroll_running()

        if not self.is_dragging:
            return

        # Alt+Drag immediately starts an external lossless PNG drag (e.g. to Desktop or Photoshop)
        alt_held = bool(event.state & 0x20000)
        if alt_held and dist > 14:
            self._start_outbound_png_ole_drag()
            return

        target_ed = find_editor_at_screen_pos(self, event.x_root, event.y_root)
        if target_ed is not None and target_ed is not self:
            # Hovering over another open PDF Editor (Split View or second BookEditorWindow)!
            self.canvas.delete("drag_indicator")
            if self._hover_target_editor is not None and self._hover_target_editor is not target_ed:
                self._clear_cross_editor_visuals()
            self._hover_target_editor = target_ed
            tx = event.x_root - target_ed.canvas.winfo_rootx()
            ty = event.y_root - target_ed.canvas.winfo_rooty()
            self._update_cross_editor_drag_visuals(target_ed, tx, ty)
            return

        # Cursor left all BookEditor windows (e.g., dragged onto Desktop, File Explorer, or Photoshop)
        if target_ed is None and self._is_screen_pos_outside_all_editor_windows(event.x_root, event.y_root):
            self._start_outbound_png_ole_drag()
            return

        # Default: dragging within this PDF editor
        self._clear_cross_editor_visuals()
        self._update_drag_visuals(event.x, event.y)

    def transfer_selected_pages_to_editor(
        self,
        target_ed: "_BookEditorBase",
        insert_slot: Optional[int] = None,
        move: Optional[bool] = None,
    ):
        """
        Moves (default) or Copies currently selected page(s) from this PDF into target_ed
        as independent lossless 300 DPI PNG pages.
        """
        if target_ed is self or target_ed._closed or not target_ed.winfo_exists():
            return
        moving_indices = sorted(i for i in self.selected_indices if 0 <= i < len(self.pages))
        if not moving_indices:
            return

        if move is None:
            move = self._is_effective_cross_pdf_move()

        if insert_slot is None:
            insert_slot = (
                max(target_ed.selected_indices) + 1
                if target_ed.selected_indices
                else len(target_ed.pages)
            )
        insert_slot = max(0, min(insert_slot, len(target_ed.pages)))

        verb = "Moving" if move else "Copying"
        self.lbl_status.config(text=f"📤 {verb} {len(moving_indices)} page(s) to '{target_ed.book_source.name}'...")
        self.update_idletasks()

        cloned_items: List[PageItem] = []
        src_stem = self.book_source.stem
        for idx in moving_indices:
            cloned_items.append(self.pages[idx].clone_as_independent_png_item(src_stem, idx + 1))

        for offset, item in enumerate(cloned_items):
            target_ed.pages.insert(insert_slot + offset, item)

        target_ed.selected_indices = set(range(insert_slot, insert_slot + len(cloned_items)))
        target_ed.last_selected_index = insert_slot
        target_ed.is_modified = True
        target_ed.render_grid()
        target_ed._scroll_card_into_view(insert_slot)

        cnt = len(cloned_items)
        if move:
            self._remove_moved_indices(moving_indices, target_name=target_ed.book_source.name)
            target_ed.lbl_status.config(
                text=f"✂️ Moved {cnt} page(s) from '{self.book_source.name}' to Page {insert_slot + 1}! Click Save on both PDFs."
            )
        else:
            target_ed.lbl_status.config(
                text=f"📥 Copied {cnt} page(s) from '{self.book_source.name}' to Page {insert_slot + 1}! Click Save to compile."
            )
            self.lbl_status.config(
                text=f"📤 Copied {cnt} page(s) into '{target_ed.book_source.name}' (at Page {insert_slot + 1})."
            )

    def move_selected_pages_to_editor(
        self,
        target_ed: "_BookEditorBase",
        insert_slot: Optional[int] = None,
    ):
        """Moves currently selected page(s) from this PDF into target_ed (removing them from this PDF)."""
        self.transfer_selected_pages_to_editor(target_ed, insert_slot=insert_slot, move=True)

    def copy_selected_pages_to_editor(
        self,
        target_ed: "_BookEditorBase",
        insert_slot: Optional[int] = None,
    ):
        """Copies currently selected page(s) from this PDF into target_ed without removing from this PDF."""
        self.transfer_selected_pages_to_editor(target_ed, insert_slot=insert_slot, move=False)

    def _on_canvas_release(self, event):
        self._stop_autoscroll()
        self.canvas.delete("drag_indicator")
        self.canvas.delete("marquee_rect")
        self._drag_ctrl_held = bool(event.state & 0x0004)

        if self._external_drag_triggered:
            self._external_drag_triggered = False
            self.is_dragging = False
            self.dragged_card_index = None
            return

        if self._is_marquee_selecting:
            self._is_marquee_selecting = False
            if self.selected_indices:
                self.last_selected_index = min(self.selected_indices)
                self.lbl_status.config(text=f"Selected {len(self.selected_indices)} page(s).")
            return

        if self.is_dragging and self.dragged_card_index is not None and self.selected_indices:
            # Check if released over ANOTHER open PDF Editor!
            target_ed = find_editor_at_screen_pos(self, event.x_root, event.y_root)
            if target_ed is not None and target_ed is not self:
                tx = event.x_root - target_ed.canvas.winfo_rootx()
                ty = event.y_root - target_ed.canvas.winfo_rooty()
                insert_slot, _ = target_ed._get_drop_slot_at_pos(tx, ty)
                do_move = self._is_effective_cross_pdf_move(ctrl_held=bool(event.state & 0x0004))
                self._clear_cross_editor_visuals()
                self.transfer_selected_pages_to_editor(target_ed, insert_slot=insert_slot, move=do_move)
            else:
                self._clear_cross_editor_visuals()
                insert_slot, _ = self._get_drop_slot_at_pos(event.x, event.y)
                moving_indices = sorted(i for i in self.selected_indices if 0 <= i < len(self.pages))
                if moving_indices:
                    moving_set = set(moving_indices)
                    moving_items = [self.pages[i] for i in moving_indices]
                    remaining_items = [p for i, p in enumerate(self.pages) if i not in moving_set]
                    dest_pos = sum(1 for i in range(min(insert_slot, len(self.pages))) if i not in moving_set)
                    new_pages = remaining_items[:dest_pos] + moving_items + remaining_items[dest_pos:]

                    if [id(p) for p in new_pages] != [id(p) for p in self.pages]:
                        self.pages = new_pages
                        self.selected_indices = set(range(dest_pos, dest_pos + len(moving_items)))
                        self.last_selected_index = dest_pos
                        self.is_modified = True
                        self.render_grid()
                        if len(moving_items) == 1:
                            self.lbl_status.config(text=f"Moved page to Page {dest_pos + 1}.")
                        else:
                            self.lbl_status.config(
                                text=f"Moved {len(moving_items)} pages to Pages {dest_pos + 1}–{dest_pos + len(moving_items)}."
                            )
        elif self._collapse_selection_on_click is not None:
            self.selected_indices = {self._collapse_selection_on_click}
            self.last_selected_index = self._collapse_selection_on_click
            self.render_grid()

        self._clear_cross_editor_visuals()
        self.is_dragging = False
        self.dragged_card_index = None
        self._collapse_selection_on_click = None

    def _on_canvas_double_click(self, event):
        idx = self._get_card_at_pos(event.x, event.y)
        if idx is not None and idx < len(self.pages):
            self.preview_page(idx)

    def preview_page(self, idx: int):
        page = self.pages[idx]
        preview_win = tk.Toplevel(self)
        preview_win.title(f"Page {idx + 1} Preview - {page.label}")
        preview_win.geometry("720x920")
        preview_win.configure(bg=self.bg_color)

        img = page.get_pil_image()
        img.thumbnail((700, 880), Image.Resampling.LANCZOS)
        photo = ImageTk.PhotoImage(img)

        lbl = tk.Label(preview_win, image=photo, bg=self.bg_color)
        lbl.image = photo
        lbl.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

    # --- Actions ---

    def set_selected_as_cover(self):
        if not self.selected_indices:
            messagebox.showinfo("Select a Page", "Please click on a page card first to set it as cover.", parent=self)
            return

        moving = sorted(i for i in self.selected_indices if 0 <= i < len(self.pages))
        if not moving:
            return
        if moving == list(range(len(moving))):
            messagebox.showinfo("Already Cover", "Selected page(s) are already at the front cover position.", parent=self)
            return

        moving_set = set(moving)
        front_items = [self.pages[i] for i in moving]
        rest_items = [p for i, p in enumerate(self.pages) if i not in moving_set]
        self.pages = front_items + rest_items
        self.selected_indices = set(range(len(front_items)))
        self.last_selected_index = 0
        self.is_modified = True
        self.render_grid()
        self.canvas.yview_moveto(0.0)
        self.lbl_status.config(text="Moved selected page(s) to Front Cover (Page 1)!")

    def set_selected_as_back_cover(self):
        if not self.selected_indices:
            messagebox.showinfo("Select a Page", "Please click on a page card first to set it as the back cover.", parent=self)
            return

        moving = sorted(i for i in self.selected_indices if 0 <= i < len(self.pages))
        if not moving:
            return
        n = len(self.pages)
        target_range = list(range(n - len(moving), n))
        if moving == target_range:
            messagebox.showinfo("Already Back Cover", "Selected page(s) are already at the back cover position.", parent=self)
            return

        moving_set = set(moving)
        back_items = [self.pages[i] for i in moving]
        rest_items = [p for i, p in enumerate(self.pages) if i not in moving_set]
        self.pages = rest_items + back_items
        self.selected_indices = set(target_range)
        self.last_selected_index = n - 1
        self.is_modified = True
        self.render_grid()
        self.canvas.yview_moveto(1.0)
        self.lbl_status.config(text=f"Moved selected page(s) to Back Cover (Page {n})!")

    def move_selected(self, delta: int):
        if not self.selected_indices or delta == 0:
            return
        valid = sorted(i for i in self.selected_indices if 0 <= i < len(self.pages))
        if not valid:
            return

        new_sel = set(valid)
        changed = False
        if delta < 0:
            for idx in valid:
                if idx > 0 and (idx - 1) not in new_sel:
                    self.pages[idx - 1], self.pages[idx] = self.pages[idx], self.pages[idx - 1]
                    new_sel.remove(idx)
                    new_sel.add(idx - 1)
                    changed = True
        else:
            for idx in reversed(valid):
                if idx < len(self.pages) - 1 and (idx + 1) not in new_sel:
                    self.pages[idx + 1], self.pages[idx] = self.pages[idx], self.pages[idx + 1]
                    new_sel.remove(idx)
                    new_sel.add(idx + 1)
                    changed = True

        if changed:
            self.selected_indices = new_sel
            self.last_selected_index = min(new_sel) if delta < 0 else max(new_sel)
            self.is_modified = True
            self.render_grid()
            self._scroll_card_into_view(self.last_selected_index)

    def rotate_selected(self):
        if not self.selected_indices:
            return
        for idx in self.selected_indices:
            if 0 <= idx < len(self.pages):
                self.pages[idx].rotation = (self.pages[idx].rotation + 90) % 360
        self.is_modified = True
        self.render_grid()

    def upscale_selected_pages(self):
        """Smoothly upscales selected page(s) 2x in background thread and updates them in-place."""
        if not self.selected_indices:
            messagebox.showinfo("Select Page(s)", "Please select one or more pages to upscale.", parent=self)
            return

        indices = sorted(i for i in self.selected_indices if 0 <= i < len(self.pages))
        if not indices:
            return

        self.btn_upscale.config(state=tk.DISABLED, text="⏳ Upscaling...")
        self.lbl_status.config(text=f"✨ Smoothly upscaling {len(indices)} selected page(s) (2x)...")
        self.update_idletasks()

        def _worker():
            updated = 0
            err_msg = None
            for idx in indices:
                try:
                    p = self.pages[idx]
                    src_img = p.get_pil_image()
                    try:
                        enhanced = upscale_helper.upscale_page_image(src_img, scale=2, model_name="smooth")
                    finally:
                        src_img.close()
                    thumb = enhanced.copy()
                    thumb.thumbnail((self.THUMB_WIDTH, self.THUMB_HEIGHT), Image.Resampling.LANCZOS)
                    p.source_type = "pil_image"
                    p.source_data = enhanced
                    p.rotation = 0
                    p.width, p.height = enhanced.size
                    p.thumbnail_image = thumb
                    p.photo_image = None
                    if "[2x]" not in p.label:
                        p.label = f"{p.label} [2x]".strip()
                    updated += 1
                except Exception as err:
                    err_msg = str(err)

            def _done():
                self.btn_upscale.config(state=tk.NORMAL, text="✨ Upscale 2x")
                if updated:
                    self.is_modified = True
                    self.render_grid()
                    self.lbl_status.config(text=f"✨ Smoothly upscaled {updated} page(s) 2x! Click Save to compile.")
                elif err_msg:
                    messagebox.showerror("Upscale Error", err_msg, parent=self)

            if self.winfo_exists():
                self.after(0, _done)

        threading.Thread(target=_worker, daemon=True).start()

    def delete_selected(self):
        if not self.selected_indices:
            return
        if len(self.pages) <= len(self.selected_indices):
            messagebox.showwarning("Cannot Delete", "The book must contain at least one page.", parent=self)
            return

        confirm = messagebox.askyesno(
            "Delete Page(s)",
            f"Are you sure you want to delete {len(self.selected_indices)} page(s) from the book?",
            parent=self,
        )
        if not confirm:
            return

        for idx in sorted(self.selected_indices, reverse=True):
            if 0 <= idx < len(self.pages):
                self.pages.pop(idx)

        self.selected_indices.clear()
        if self.pages:
            self.selected_indices = {0}
        self.is_modified = True
        self.render_grid()

    def _compute_drop_insert_index_from_pointer(self) -> int:
        """Computes exact insertion index from the current mouse cursor if hovering over self.canvas."""
        try:
            px, py = self.winfo_pointerxy()
            if self.canvas.winfo_exists() and self.canvas.winfo_viewable():
                cx = self.canvas.winfo_rootx()
                cy = self.canvas.winfo_rooty()
                cw = self.canvas.winfo_width()
                ch = self.canvas.winfo_height()
                if cx <= px <= cx + cw and cy <= py <= cy + ch and self.card_bounds:
                    slot, _ = self._get_drop_slot_at_pos(px - cx, py - cy)
                    return max(0, min(slot, len(self.pages)))
        except Exception:
            pass
        return (max(self.selected_indices) + 1) if self.selected_indices else len(self.pages)

    def on_files_dropped(self, file_paths: List[str], insert_at: Optional[int] = None):
        drag_info = _ACTIVE_EXTERNAL_DRAG_INFO
        # Ignore accidental self-drop when an outbound OLE drag is released back onto the same PDF editor
        if drag_info is not None and drag_info.get("source") is self:
            return

        if insert_at is None:
            insert_at = self._compute_drop_insert_index_from_pointer()
        insert_at = max(0, min(insert_at, len(self.pages)))
        start_slot = insert_at
        added_count = 0

        for p_str in file_paths:
            p = Path(p_str)
            if p.is_file():
                ext = p.suffix.lower()
                if ext in SUPPORTED_IMAGE_EXTS:
                    try:
                        # Clone/convert dropped images into unique lossless PNG copies in DRAG_TEMP_DIR
                        # so source files remain unlocked and independent
                        unique_tag = f"drop_{int(time.time() * 1000) % 1000000}"
                        staged_png = dnd_helper.export_page_as_png(
                            p,
                            page_number=added_count + 1,
                            book_title=f"{p.stem}_{unique_tag}",
                        )

                        with Image.open(staged_png) as im:
                            im.load()
                            w, h = im.size
                            thumb = im.copy()
                            thumb.thumbnail((self.THUMB_WIDTH, self.THUMB_HEIGHT))
                        item = PageItem(source_type="image_file", source_data=staged_png, label=p.name)
                        item.width, item.height = w, h
                        item.thumbnail_image = thumb
                        self.pages.insert(insert_at, item)
                        insert_at += 1
                        added_count += 1
                    except Exception as err:
                        print(f"Error loading dropped image {p}: {err}", file=sys.stderr)
                elif ext == ".pdf" and pdfium:
                    try:
                        doc = pdfium.PdfDocument(str(p))
                        try:
                            for i in range(len(doc)):
                                page_obj = doc.get_page(i)
                                try:
                                    pw, ph = page_obj.get_size()
                                    scale = min(self.THUMB_WIDTH / max(1, pw), self.THUMB_HEIGHT / max(1, ph))
                                    bitmap = page_obj.render(scale=scale)
                                    try:
                                        thumb_pil = bitmap.to_pil()
                                    finally:
                                        bitmap.close()
                                finally:
                                    page_obj.close()
                                item = PageItem(
                                    source_type="pdf_page",
                                    source_data=(p, i),
                                    label=f"{p.stem} p{i + 1}",
                                )
                                item.width, item.height = int(pw), int(ph)
                                item.thumbnail_image = thumb_pil
                                self.pages.insert(insert_at, item)
                                insert_at += 1
                                added_count += 1
                        finally:
                            doc.close()
                    except Exception as err:
                        print(f"Error loading dropped PDF {p}: {err}", file=sys.stderr)

        if added_count > 0:
            self.selected_indices = set(range(start_slot, start_slot + added_count))
            self.last_selected_index = start_slot
            self.is_modified = True
            self.render_grid()
            self._scroll_card_into_view(start_slot)

            # If this drop came from another open BookEditor window across a Desktop gap, complete the MOVE!
            if drag_info is not None and drag_info.get("source") is not None and drag_info.get("source") is not self:
                drag_info["handled_by_editor"] = True
                src_ed = drag_info["source"]
                if drag_info.get("move"):
                    src_ed._remove_moved_indices(drag_info.get("indices", []), target_name=self.book_source.name)
                    self.lbl_status.config(
                        text=f"✂️ Moved {added_count} page(s) from '{src_ed.book_source.name}' to Page {start_slot + 1}! Click Save on both PDFs."
                    )
                    return

            self.lbl_status.config(
                text=f"📥 Inserted {added_count} page(s) at Page {start_slot + 1}! Click Save to compile."
            )

    def prompt_add_photos(self):
        files = filedialog.askopenfilenames(
            parent=self,
            title="Select Images or PDFs to Insert into Book",
            filetypes=[
                ("Image & PDF Files", "*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.tiff;*.tif;*.gif;*.pdf"),
                ("All Files", "*.*"),
            ],
        )
        if files:
            insert_pos = (max(self.selected_indices) + 1) if self.selected_indices else len(self.pages)
            self.on_files_dropped(list(files), insert_at=insert_pos)

    # --- Aseprite, Photoshop & Clip Studio Integration (Lossless PNG Output) ---

    def _get_selected_or_first_indices(self) -> List[int]:
        if not self.pages:
            return []
        indices = sorted(i for i in self.selected_indices if 0 <= i < len(self.pages))
        return indices if indices else [0]

    def _export_indices_to_temp_pngs(self, indices: List[int]) -> List[Path]:
        png_paths: List[Path] = []
        stem = self.book_source.stem
        for idx in indices:
            png_paths.append(self.pages[idx].export_to_png(stem, idx + 1, dpi=300))
        return png_paths

    def copy_selected_to_desktop(self):
        """Copies all selected page(s) as lossless 300 DPI .png files directly onto the Windows Desktop."""
        indices = self._get_selected_or_first_indices()
        if not indices:
            return
        try:
            png_paths = self._export_indices_to_temp_pngs(indices)
            copied = dnd_helper.copy_files_to_desktop(png_paths)
            if copied:
                names = ", ".join(p.name for p in copied[:2]) + ("…" if len(copied) > 2 else "")
                self.lbl_status.config(
                    text=f"🖥️ Copied {len(copied)} lossless 300 DPI PNG image(s) to Desktop ({names})!"
                )
        except Exception as err:
            messagebox.showerror("Copy to Desktop Error", str(err), parent=self)

    def open_selected_in_aseprite(self):
        """Exports all selected page(s) as lossless 300 DPI PNGs and imports them directly into Aseprite."""
        indices = self._get_selected_or_first_indices()
        if not indices:
            return
        try:
            png_paths = self._export_indices_to_temp_pngs(indices)
            ok, msg = dnd_helper.open_images_in_aseprite(png_paths)
            if ok:
                self.lbl_status.config(text=f"👾 {msg}")
            else:
                messagebox.showinfo("Aseprite PNG Export", msg, parent=self)
        except Exception as err:
            messagebox.showerror("Aseprite Import Error", str(err), parent=self)

    def open_selected_in_photoshop(self):
        """Converts/exports all selected page(s) as lossless 300 DPI PNGs and opens them in Adobe Photoshop."""
        indices = self._get_selected_or_first_indices()
        if not indices:
            return
        try:
            png_paths = self._export_indices_to_temp_pngs(indices)
            ok, msg = dnd_helper.open_images_in_photoshop(png_paths, book_title=self.book_source.stem)
            if ok:
                self.lbl_status.config(text=f"🎨 {msg}")
            else:
                messagebox.showinfo("Photoshop PNG Export", msg, parent=self)
        except Exception as err:
            messagebox.showerror("Photoshop Export Error", str(err), parent=self)

    def open_selected_in_clip_studio(self):
        """Converts/exports all selected page(s) as lossless 300 DPI PNGs and opens them in Clip Studio Paint."""
        indices = self._get_selected_or_first_indices()
        if not indices:
            return
        try:
            png_paths = self._export_indices_to_temp_pngs(indices)
            ok, msg = dnd_helper.open_images_in_clip_studio(png_paths, book_title=self.book_source.stem)
            if ok:
                self.lbl_status.config(text=f"🖌️ {msg}")
            else:
                messagebox.showinfo("Clip Studio PNG Export", msg, parent=self)
        except Exception as err:
            messagebox.showerror("Clip Studio Export Error", str(err), parent=self)

    def export_selected_pages_to_png_folder(self):
        """Exports selected page(s) as lossless 300 DPI .png files to a user-chosen folder."""
        indices = self._get_selected_or_first_indices()
        if not indices:
            return
        initial_dir = self.book_source.parent if self.book_source.is_file() else self.book_source
        if len(indices) == 1:
            idx = indices[0]
            out_file = filedialog.asksaveasfilename(
                parent=self,
                title="Export Page as Lossless PNG...",
                initialdir=str(initial_dir) if initial_dir.exists() else None,
                initialfile=f"{self.book_source.stem}_page_{idx + 1:03d}.png",
                filetypes=[("PNG Image", "*.png")],
                defaultextension=".png",
            )
            if not out_file:
                return
            pil_im = self.pages[idx].get_pil_image()
            try:
                pil_im.save(out_file, format="PNG", dpi=(300, 300))
            finally:
                pil_im.close()
            self.lbl_status.config(text=f"💾 Exported Page {idx + 1} as lossless PNG: {Path(out_file).name}")
        else:
            out_dir = filedialog.askdirectory(
                parent=self,
                title=f"Select Destination Folder for {len(indices)} Lossless PNG Pages",
                initialdir=str(initial_dir) if initial_dir.exists() else None,
            )
            if not out_dir:
                return
            dest = Path(out_dir)
            for idx in indices:
                out_p = dest / f"{self.book_source.stem}_page_{idx + 1:03d}.png"
                pil_im = self.pages[idx].get_pil_image()
                try:
                    pil_im.save(out_p, format="PNG", dpi=(300, 300))
                finally:
                    pil_im.close()
            self.lbl_status.config(text=f"💾 Exported {len(indices)} pages as lossless 300 DPI PNGs to '{dest.name}'.")

    # --- Saving & Compiling ---

    def save_pdf(self):
        if self._is_loading:
            return
        if self.book_source.is_file() and self.book_source.suffix.lower() == ".pdf":
            self._compile_to_pdf(self.book_source)
        else:
            self.save_as_pdf()

    def save_as_pdf(self):
        if self._is_loading:
            return
        initial_name = f"{self.book_source.stem} [Updated].pdf"
        initial_dir = self.book_source.parent if self.book_source.is_file() else self.book_source
        out_path = filedialog.asksaveasfilename(
            parent=self,
            title="Save Compiled PDF As...",
            initialdir=str(initial_dir) if initial_dir.exists() else None,
            initialfile=initial_name,
            filetypes=[("PDF Document", "*.pdf")],
            defaultextension=".pdf",
        )
        if out_path:
            self._compile_to_pdf(Path(out_path))

    def _compile_to_pdf(self, target_pdf: Path):
        """Compiles current pages in exact order to target PDF via atomic temp replacement."""
        if not self.pages:
            messagebox.showwarning("Empty Book", "No pages to save.", parent=self)
            return

        self.btn_save.config(state=tk.DISABLED, text="Saving PDF...")
        self.btn_save_as.config(state=tk.DISABLED)
        self.lbl_status.config(text="Compiling pages into PDF...")
        self.update_idletasks()

        def _worker():
            temp_files: List[Path] = []
            tmp_target_pdf: Optional[Path] = None
            opened_docs = {}
            new_doc = None
            final_target = Path(target_pdf)
            try:
                if not pdfium:
                    raise RuntimeError("pypdfium2 is required to compile PDF documents.")

                new_doc = pdfium.PdfDocument.new()
                for page in self.pages:
                    if page.source_type == "pdf_page" and page.rotation == 0:
                        src_path, orig_idx = page.source_data
                        if src_path not in opened_docs:
                            opened_docs[src_path] = pdfium.PdfDocument(str(src_path))
                        new_doc.import_pages(opened_docs[src_path], [int(orig_idx)])
                    else:
                        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
                            tmp_pdf_path = Path(tmp.name)
                        temp_files.append(tmp_pdf_path)

                        # Preserve lossless PNG streams directly via img2pdf when unrotated PNG file
                        wrote_direct_stream = False
                        if (
                            img2pdf
                            and page.source_type == "image_file"
                            and page.rotation == 0
                            and Path(page.source_data).is_file()
                            and Path(page.source_data).suffix.lower() in (".png", ".jpg", ".jpeg")
                        ):
                            try:
                                raw_bytes = Path(page.source_data).read_bytes()
                                tmp_pdf_path.write_bytes(img2pdf.convert(raw_bytes))
                                wrote_direct_stream = True
                            except Exception:
                                wrote_direct_stream = False

                        if not wrote_direct_stream:
                            img = page.get_pil_image()
                            try:
                                rgb = img.convert("RGB")
                                try:
                                    if img2pdf:
                                        buf = io.BytesIO()
                                        rgb.save(buf, format="PNG", dpi=(300, 300))
                                        tmp_pdf_path.write_bytes(img2pdf.convert(buf.getvalue()))
                                    else:
                                        rgb.save(tmp_pdf_path, "PDF", resolution=300.0)
                                finally:
                                    rgb.close()
                            finally:
                                img.close()

                        page_doc = pdfium.PdfDocument(str(tmp_pdf_path))
                        try:
                            new_doc.import_pages(page_doc, [0])
                        finally:
                            page_doc.close()

                final_target.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(
                    dir=str(final_target.parent),
                    prefix=f".{final_target.stem}_",
                    suffix=".tmp.pdf",
                    delete=False,
                ) as out_tmp:
                    tmp_target_pdf = Path(out_tmp.name)

                new_doc.save(str(tmp_target_pdf))
                new_doc.close()
                new_doc = None

                for doc in opened_docs.values():
                    doc.close()
                opened_docs.clear()
                gc.collect()

                # Notify any parent Reader window to release open PDF handles before replacing
                if self.on_before_save_callback and self.winfo_exists():
                    pre_evt = threading.Event()

                    def _run_pre_save():
                        try:
                            self.on_before_save_callback(final_target)
                        except Exception:
                            pass
                        finally:
                            pre_evt.set()

                    self.after(0, _run_pre_save)
                    pre_evt.wait(timeout=2.0)

                user_cancelled = False
                while True:
                    try:
                        if tmp_target_pdf.parent.resolve() != final_target.parent.resolve():
                            final_target.parent.mkdir(parents=True, exist_ok=True)
                            with tempfile.NamedTemporaryFile(
                                dir=str(final_target.parent),
                                prefix=f".{final_target.stem}_",
                                suffix=".tmp.pdf",
                                delete=False,
                            ) as moved_tmp:
                                staged_tmp = Path(moved_tmp.name)
                            staged_tmp.write_bytes(tmp_target_pdf.read_bytes())
                            tmp_target_pdf.unlink(missing_ok=True)
                            tmp_target_pdf = staged_tmp

                        _atomic_replace_file(tmp_target_pdf, final_target)
                        tmp_target_pdf = None
                        break
                    except PermissionError as perm_err:
                        if self._closed or not self.winfo_exists():
                            raise perm_err

                        prompt_evt = threading.Event()
                        choice_holder: dict = {"action": "abort", "new_path": None}

                        def _prompt_locked(locked_path=final_target):
                            try:
                                retry = messagebox.askretrycancel(
                                    "PDF Open in Another Program",
                                    f"Cannot overwrite '{locked_path.name}' because it is currently open in another "
                                    f"window or PDF viewer (such as an open Reader window, Microsoft Edge, Adobe Acrobat, "
                                    f"or Windows Explorer's Preview Pane).\n\n"
                                    f"• Close the other viewer window and click 'Retry' to overwrite '{locked_path.name}' immediately.\n"
                                    f"• Or click 'Cancel' to save your compiled book as a new PDF file without losing your changes.",
                                    parent=self,
                                )
                                if retry:
                                    choice_holder["action"] = "retry"
                                else:
                                    alt_out = filedialog.asksaveasfilename(
                                        parent=self,
                                        title="Save Compiled PDF As New File...",
                                        initialdir=str(locked_path.parent),
                                        initialfile=f"{locked_path.stem} [Updated].pdf",
                                        filetypes=[("PDF Document", "*.pdf")],
                                        defaultextension=".pdf",
                                    )
                                    if alt_out:
                                        choice_holder["action"] = "save_as"
                                        choice_holder["new_path"] = Path(alt_out)
                                    else:
                                        choice_holder["action"] = "abort"
                            finally:
                                prompt_evt.set()

                        self.after(0, _prompt_locked)
                        prompt_evt.wait()

                        if choice_holder["action"] == "retry":
                            continue
                        elif choice_holder["action"] == "save_as" and choice_holder["new_path"] is not None:
                            final_target = choice_holder["new_path"]
                            continue
                        else:
                            user_cancelled = True
                            break

                if user_cancelled:
                    def _cancelled():
                        if not self.winfo_exists():
                            return
                        self.btn_save.config(state=tk.NORMAL, text="💾 Save / Compile PDF")
                        self.btn_save_as.config(state=tk.NORMAL)
                        self.lbl_status.config(
                            text="Save cancelled — close any external viewer holding the PDF and click Save again."
                        )

                    if not self._closed:
                        self.after(0, _cancelled)
                    return

                def _success(saved_path=final_target):
                    if not self.winfo_exists():
                        return
                    self.book_source = saved_path
                    if not self._is_embedded_panel:
                        self.title(f"Visual Page Rearranger & Cover Editor - {saved_path.name}")
                    self.lbl_title.config(text=f"Editing: {saved_path.name}")
                    for idx, p in enumerate(self.pages):
                        old_rot = p.rotation
                        if p.source_type == "pil_image" and isinstance(p.source_data, Image.Image):
                            try:
                                p.source_data.close()
                            except Exception:
                                pass
                        if old_rot != 0 and p.thumbnail_image is not None:
                            p.thumbnail_image = p.thumbnail_image.rotate(-old_rot, expand=True)
                            p.photo_image = None
                        p.source_type = "pdf_page"
                        p.source_data = (saved_path, idx)
                        p.rotation = 0
                        p._cached_rot = 0

                    self.btn_save.config(state=tk.NORMAL, text="💾 Save / Compile PDF")
                    self.btn_save_as.config(state=tk.NORMAL)
                    self.is_modified = False
                    self.render_grid()
                    self.lbl_status.config(text=f"Successfully saved: {saved_path.name}")
                    messagebox.showinfo(
                        "Save Complete",
                        f"PDF successfully compiled and saved to:\n{saved_path}",
                        parent=self,
                    )
                    if self.on_save_callback:
                        self.on_save_callback(saved_path)

                if not self._closed:
                    self.after(0, _success)

            except Exception as err:
                err_msg = str(err)

                def _fail(m=err_msg):
                    if not self.winfo_exists():
                        return
                    self.btn_save.config(state=tk.NORMAL, text="💾 Save / Compile PDF")
                    self.btn_save_as.config(state=tk.NORMAL)
                    messagebox.showerror("Error Saving PDF", m, parent=self)

                if not self._closed:
                    self.after(0, _fail)
            finally:
                if new_doc is not None:
                    try:
                        new_doc.close()
                    except Exception:
                        pass
                for doc in opened_docs.values():
                    try:
                        doc.close()
                    except Exception:
                        pass
                if tmp_target_pdf and tmp_target_pdf.exists():
                    try:
                        tmp_target_pdf.unlink(missing_ok=True)
                    except Exception:
                        pass
                for tmp_p in temp_files:
                    try:
                        tmp_p.unlink(missing_ok=True)
                    except Exception:
                        pass

        threading.Thread(target=_worker, daemon=True).start()

    def _unregister_editor(self):
        self._stop_autoscroll()
        self._clear_cross_editor_visuals()
        self._closed = True
        try:
            if self in _ACTIVE_EDITORS:
                _ACTIVE_EDITORS.remove(self)
        except ValueError:
            pass

    def _on_close(self):
        if self.is_modified:
            confirm = messagebox.askyesnocancel(
                "Unsaved Changes",
                "You have unsaved changes to the page order. Do you want to save before closing?",
                parent=self,
            )
            if confirm is True:
                self.save_pdf()
                return
            elif confirm is None:
                return
        self._unregister_editor()
        self.destroy()


class BookEditorWindow(_BookEditorBase, tk.Toplevel):
    """Visual Page Rearranger & Book Editor standalone window."""

    _is_embedded_panel = False

    def __init__(
        self,
        parent: tk.Misc,
        book_source: Union[str, Path],
        dark_mode: bool = True,
        on_save_callback: Optional[callable] = None,
        on_before_save_callback: Optional[callable] = None,
    ):
        tk.Toplevel.__init__(self, parent)
        self._init_editor(
            parent,
            book_source,
            dark_mode=dark_mode,
            on_save_callback=on_save_callback,
            on_before_save_callback=on_before_save_callback,
        )

    def destroy(self):
        self._unregister_editor()
        super().destroy()


class BookEditorPanel(_BookEditorBase, tk.Frame):
    """Embeddable Visual Page Rearranger & Book Editor panel for inside a top-level Notebook tab."""

    _is_embedded_panel = True

    def __init__(
        self,
        parent: tk.Misc,
        book_source: Union[str, Path],
        dark_mode: bool = True,
        on_save_callback: Optional[callable] = None,
        on_before_save_callback: Optional[callable] = None,
    ):
        tk.Frame.__init__(self, parent)
        self._init_editor(
            parent,
            book_source,
            dark_mode=dark_mode,
            on_save_callback=on_save_callback,
            on_before_save_callback=on_before_save_callback,
        )
        if self.winfo_exists() and hasattr(self, "canvas") and self.canvas.winfo_exists():
            self.canvas.bind("<ButtonPress-1>", lambda _e: self.focus_set(), add="+")

    def destroy(self):
        self._unregister_editor()
        super().destroy()
