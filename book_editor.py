#!/usr/bin/env python3
"""
Book Editor & Visual Page Rearranger for Artbook & Comic PDF Converter.

Key Features:
1. Visual Page Grid: Scrollable gallery of page thumbnails with [★ COVER] badge.
2. Drag & Reorder: Drag pages within the grid or use 'Set as Cover', 'Move Left', 'Move Right'.
3. Inbound Drag-and-Drop Photos: Drag images from Windows File Explorer directly onto the grid
   to insert them into the PDF at any position.
4. Smooth Page Upscaling: Enhance blurry pages 2x smoothly in-place before compiling.
5. External Creative App Integration: One-click import of selected page(s) into Aseprite (PNG),
   Adobe Photoshop (PDF), or Clip Studio Paint (PDF).
6. Atomic Crash-Safe Saving: Uses pypdfium2 and img2pdf via atomic temp replacement.
"""

import gc
import io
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
except ImportError:
    img2pdf = None


SUPPORTED_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tiff", ".gif"}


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
                        bitmap = page.render(scale=2.5)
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

        # Drag & auto-scroll state within grid
        self.dragged_card_index: Optional[int] = None
        self._collapse_selection_on_click: Optional[int] = None
        self.drag_start_x = 0
        self.drag_start_y = 0
        self._drag_mouse_xy: Tuple[int, int] = (0, 0)
        self.is_dragging = False
        self._is_marquee_selecting = False
        self._marquee_origin_canvas: Tuple[float, float] = (0.0, 0.0)
        self._marquee_base_selection: set[int] = set()
        self._autoscroll_after_id: Optional[str] = None
        self._resize_after_id: Optional[str] = None

        self.card_bounds: List[Tuple[int, int, int, int]] = []

        if not self._is_embedded_panel:
            self.title(f"Visual Page Rearranger & Cover Editor - {self.book_source.name}")
            self.geometry("1160x760")
            self.minsize(880, 550)

        self._setup_theme()
        self._build_ui()
        self._load_book()

        if not self._is_embedded_panel:
            dnd_helper.register_drop_target(self, self.on_files_dropped)
            self.protocol("WM_DELETE_WINDOW", self._on_close)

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
        top_bar = tk.Frame(self, bg=self.bg_color, pady=8, padx=12)
        top_bar.pack(side=tk.TOP, fill=tk.X)

        title_frame = tk.Frame(top_bar, bg=self.bg_color)
        title_frame.pack(side=tk.LEFT, fill=tk.X, expand=True)

        self.lbl_title = tk.Label(
            title_frame,
            text=f"Editing: {self.book_source.name}",
            font=("Segoe UI", 12, "bold"),
            bg=self.bg_color,
            fg=self.text_color,
            anchor="w",
        )
        self.lbl_title.pack(anchor="w")

        self.lbl_status = tk.Label(
            title_frame,
            text="Tip: Drag & drop photos from Explorer onto this window to add them. Right-click a card for Aseprite/Photoshop.",
            font=("Segoe UI", 9),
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
            font=("Segoe UI", 10, "bold"),
            bg="#2ea44f" if self.dark_mode else "#1f883d",
            fg="white",
            relief=tk.FLAT,
            padx=12,
            pady=4,
            cursor="hand2",
        )
        self.btn_save.pack(side=tk.RIGHT, padx=4)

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
        self.btn_save_as.pack(side=tk.RIGHT, padx=4)

        # 2. Page Manipulation Toolbar
        tool_bar = tk.Frame(self, bg=self.card_bg, pady=6, padx=10, bd=1, relief=tk.SOLID)
        tool_bar.pack(side=tk.TOP, fill=tk.X)

        self.btn_cover = tk.Button(
            tool_bar,
            text="⭐ Set as Cover",
            command=self.set_selected_as_cover,
            font=("Segoe UI", 9, "bold"),
            bg="#b8860b",
            fg="white",
            relief=tk.FLAT,
            padx=9,
            pady=3,
            cursor="hand2",
        )
        self.btn_cover.pack(side=tk.LEFT, padx=3)

        self.btn_back_cover = tk.Button(
            tool_bar,
            text="🔚 Set as Back Cover",
            command=self.set_selected_as_back_cover,
            font=("Segoe UI", 9, "bold"),
            bg="#0f766e",
            fg="white",
            relief=tk.FLAT,
            padx=9,
            pady=3,
            cursor="hand2",
        )
        self.btn_back_cover.pack(side=tk.LEFT, padx=3)

        self.btn_move_left = tk.Button(
            tool_bar,
            text="◀ Left",
            command=lambda: self.move_selected(-1),
            font=("Segoe UI", 9),
            bg="#3a3d41" if self.dark_mode else "#e0e0e0",
            fg=self.text_color,
            relief=tk.FLAT,
            padx=7,
            pady=3,
            cursor="hand2",
        )
        self.btn_move_left.pack(side=tk.LEFT, padx=2)

        self.btn_move_right = tk.Button(
            tool_bar,
            text="▶ Right",
            command=lambda: self.move_selected(1),
            font=("Segoe UI", 9),
            bg="#3a3d41" if self.dark_mode else "#e0e0e0",
            fg=self.text_color,
            relief=tk.FLAT,
            padx=7,
            pady=3,
            cursor="hand2",
        )
        self.btn_move_right.pack(side=tk.LEFT, padx=2)

        self.btn_add_photos = tk.Button(
            tool_bar,
            text="➕ Add Pages...",
            command=self.prompt_add_photos,
            font=("Segoe UI", 9, "bold"),
            bg=self.accent_color,
            fg="white",
            relief=tk.FLAT,
            padx=9,
            pady=3,
            cursor="hand2",
        )
        self.btn_add_photos.pack(side=tk.LEFT, padx=4)

        self.btn_rotate = tk.Button(
            tool_bar,
            text="🔄 Rotate 90°",
            command=self.rotate_selected,
            font=("Segoe UI", 9),
            bg="#3a3d41" if self.dark_mode else "#e0e0e0",
            fg=self.text_color,
            relief=tk.FLAT,
            padx=7,
            pady=3,
            cursor="hand2",
        )
        self.btn_rotate.pack(side=tk.LEFT, padx=2)

        self.btn_upscale = tk.Button(
            tool_bar,
            text="✨ Smooth Upscale 2x",
            command=self.upscale_selected_pages,
            font=("Segoe UI", 9, "bold"),
            bg="#6f42c1" if self.dark_mode else "#8250df",
            fg="white",
            relief=tk.FLAT,
            padx=8,
            pady=3,
            cursor="hand2",
        )
        self.btn_upscale.pack(side=tk.LEFT, padx=3)

        self.btn_delete = tk.Button(
            tool_bar,
            text="🗑️ Delete",
            command=self.delete_selected,
            font=("Segoe UI", 9),
            bg="#b32d2e" if self.dark_mode else "#d1242f",
            fg="white",
            relief=tk.FLAT,
            padx=7,
            pady=3,
            cursor="hand2",
        )
        self.btn_delete.pack(side=tk.LEFT, padx=2)

        # Creative App Integration on Right (Aseprite, Photoshop, Clip Studio)
        ps_box = tk.Frame(tool_bar, bg=self.card_bg)
        ps_box.pack(side=tk.RIGHT)

        self.btn_photoshop = tk.Button(
            ps_box,
            text="🎨 Photoshop (PDF)",
            command=self.open_selected_in_photoshop,
            font=("Segoe UI", 9, "bold"),
            bg="#001e36" if self.dark_mode else "#31a8ff",
            fg="#31a8ff" if self.dark_mode else "#ffffff",
            relief=tk.FLAT,
            padx=8,
            pady=3,
            cursor="hand2",
        )
        self.btn_photoshop.pack(side=tk.RIGHT, padx=3)

        self.btn_csp = tk.Button(
            ps_box,
            text="🖌️ Clip Studio",
            command=self.open_selected_in_clip_studio,
            font=("Segoe UI", 9),
            bg="#3a3d41" if self.dark_mode else "#e0e0e0",
            fg=self.text_color,
            relief=tk.FLAT,
            padx=7,
            pady=3,
            cursor="hand2",
        )
        self.btn_csp.pack(side=tk.RIGHT, padx=3)

        self.btn_aseprite = tk.Button(
            ps_box,
            text="👾 Import to Aseprite",
            command=self.open_selected_in_aseprite,
            font=("Segoe UI", 9, "bold"),
            bg="#5c3d6e" if self.dark_mode else "#7d5295",
            fg="#ffffff",
            relief=tk.FLAT,
            padx=9,
            pady=3,
            cursor="hand2",
        )
        self.btn_aseprite.pack(side=tk.RIGHT, padx=3)

        # 3. Central Canvas with Scrollbar for Thumbnail Grid
        canvas_frame = tk.Frame(self, bg=self.bg_color)
        canvas_frame.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=8, pady=8)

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

        # Canvas event bindings (window-scoped MouseWheel rather than global bind_all)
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
                                self.after(0, lambda m=err_msg: messagebox.showerror("Error Loading PDF", m) if self.winfo_exists() else None)
                            except Exception:
                                pass
            elif self.book_source.is_dir():
                img_files = sorted(
                    [p for p in self.book_source.iterdir() if p.suffix.lower() in SUPPORTED_IMAGE_EXTS],
                    key=lambda x: _natural_key(x.name),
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
                        f"Loaded {len(self.pages)} pages. Page 1 = COVER, Last Page = BACK COVER. "
                        "Ctrl/Shift+Click or drag empty space to multi-select, then drag to move together."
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

        for idx, page in enumerate(self.pages):
            col = idx % cols
            row = idx // cols

            card_x1 = start_x + col * col_width + self.CARD_PAD_X
            card_y1 = 15 + row * row_max_h
            card_x2 = card_x1 + self.THUMB_WIDTH
            card_y2 = card_y1 + self.THUMB_HEIGHT + 35

            self.card_bounds.append((card_x1 - 5, card_y1 - 5, card_x2 + 5, card_y2 + 5))

            is_selected = idx in self.selected_indices
            is_cover = (idx == 0)
            is_back_cover = (len(self.pages) > 1 and idx == len(self.pages) - 1)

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
                card_x1 - 4, card_y1 - 4, card_x2 + 4, card_y2 + 4,
                fill=bg, outline=border_color, width=border_width,
                tags=(f"card_{idx}", "card")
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
                self.canvas.create_image(img_x, img_y, anchor=tk.NW, image=page.photo_image, tags=(f"card_{idx}", "card"))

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
                card_x1 + 4, card_y1 + 4,
                text=badge_text,
                anchor=tk.NW,
                font=("Segoe UI", 9, "bold"),
                fill=badge_color,
                tags=(f"card_{idx}", "card")
            )

            lbl_text = page.label if page.label else f"{page.width}x{page.height}"
            if len(lbl_text) > 16:
                lbl_text = lbl_text[:14] + "…"
            self.canvas.create_text(
                card_x1 + self.THUMB_WIDTH // 2, card_y2 - 8,
                text=lbl_text,
                anchor=tk.S,
                font=("Segoe UI", 8),
                fill=self.text_muted,
                tags=(f"card_{idx}", "card")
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

        # Find closest card by vertical row band first, then horizontal distance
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

        mx, my = self._drag_mouse_xy
        ch = max(1, self.canvas.winfo_height())
        edge_zone = 65
        scroll_px = 0

        if my < edge_zone:
            intensity = min(3.2, (edge_zone - my) / 20.0)
            top_frac, _ = self.canvas.yview()
            if top_frac > 0.0:
                scroll_px = -max(3, int(round(intensity * 13)))
        elif my > ch - edge_zone:
            intensity = min(3.2, (my - (ch - edge_zone)) / 20.0)
            _, bot_frac = self.canvas.yview()
            if bot_frac < 1.0:
                scroll_px = max(3, int(round(intensity * 13)))

        if scroll_px != 0:
            self.canvas.yview_scroll(scroll_px, "units")
            if self.is_dragging:
                self._update_drag_visuals(mx, my)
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
        self.is_dragging = False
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
            label=f"👾 Import {sel_cnt} Selected Page(s) to Aseprite (PNG)",
            command=self.open_selected_in_aseprite,
        )
        menu.add_command(label="🎨 Open Page in Photoshop (PDF)", command=self.open_selected_in_photoshop)
        menu.add_command(label="🖌️ Open Page in Clip Studio Paint", command=self.open_selected_in_clip_studio)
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
        slot_idx, line_coords = self._get_drop_slot_at_pos(x, y)
        if line_coords is not None:
            lx, ly1, ly2 = line_coords
            self.canvas.create_line(
                lx, ly1, lx, ly2,
                fill="#00ffcc", width=4, tags="drag_indicator"
            )
            self.canvas.create_oval(
                lx - 5, ly1 - 4, lx + 5, ly1 + 6,
                fill="#00ffcc", outline="", tags="drag_indicator"
            )
        cnt = len(self.selected_indices)
        cx = self.canvas.canvasx(x)
        cy = self.canvas.canvasy(y)
        badge_lbl = f"📄 Moving {cnt} pages" if cnt > 1 else f"📄 Moving Page {(min(self.selected_indices) + 1) if self.selected_indices else 1}"
        tid = self.canvas.create_text(
            cx + 18, cy + 14,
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
                fill="#007acc", outline="#00ffcc", width=1, tags="drag_indicator"
            )
            self.canvas.tag_lower(bg_id, tid)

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
            outline="#00b4ff", width=2, dash=(5, 3), tags="marquee_rect"
        )

    def _on_canvas_drag(self, event):
        self._drag_mouse_xy = (event.x, event.y)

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

        if self.is_dragging:
            self._update_drag_visuals(event.x, event.y)

    def _on_canvas_release(self, event):
        self._stop_autoscroll()
        self.canvas.delete("drag_indicator")
        self.canvas.delete("marquee_rect")

        if self._is_marquee_selecting:
            self._is_marquee_selecting = False
            if self.selected_indices:
                self.last_selected_index = min(self.selected_indices)
                self.lbl_status.config(text=f"Selected {len(self.selected_indices)} page(s).")
            return

        if self.is_dragging and self.dragged_card_index is not None and self.selected_indices:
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
                self.btn_upscale.config(state=tk.NORMAL, text="✨ Smooth Upscale 2x")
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

    def on_files_dropped(self, file_paths: List[str]):
        added_count = 0
        insert_at = min(self.selected_indices) + 1 if self.selected_indices else len(self.pages)

        for p_str in file_paths:
            p = Path(p_str)
            if p.is_file():
                ext = p.suffix.lower()
                if ext in SUPPORTED_IMAGE_EXTS:
                    try:
                        with Image.open(p) as im:
                            im.load()
                            w, h = im.size
                            thumb = im.copy()
                            thumb.thumbnail((self.THUMB_WIDTH, self.THUMB_HEIGHT))
                        item = PageItem(source_type="image_file", source_data=p, label=p.name)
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
                                pw, ph = page_obj.get_size()
                                scale = min(self.THUMB_WIDTH / max(1, pw), self.THUMB_HEIGHT / max(1, ph))
                                bitmap = page_obj.render(scale=scale)
                                item = PageItem(
                                    source_type="pdf_page",
                                    source_data=(p, i),
                                    label=f"{p.stem} p{i+1}",
                                )
                                item.width, item.height = int(pw), int(ph)
                                item.thumbnail_image = bitmap.to_pil()
                                self.pages.insert(insert_at, item)
                                insert_at += 1
                                added_count += 1
                        finally:
                            doc.close()
                    except Exception as err:
                        print(f"Error loading dropped PDF {p}: {err}", file=sys.stderr)

        if added_count > 0:
            self.is_modified = True
            self.render_grid()
            self.lbl_status.config(text=f"Successfully inserted {added_count} new page(s) into book!")

    def prompt_add_photos(self):
        files = filedialog.askopenfilenames(
            parent=self,
            title="Select Photos to Add to PDF",
            filetypes=[
                ("Image & PDF Files", "*.jpg;*.jpeg;*.png;*.webp;*.bmp;*.tiff;*.pdf"),
                ("All Files", "*.*"),
            ],
        )
        if files:
            self.on_files_dropped(list(files))

    # --- Aseprite, Photoshop & Clip Studio Integration ---

    def _get_active_page_idx(self) -> int:
        return min(self.selected_indices) if self.selected_indices else 0

    def open_selected_in_aseprite(self):
        """Exports all selected page(s) as lossless PNGs and imports them directly into Aseprite."""
        if not self.pages:
            return
        indices = sorted(i for i in self.selected_indices if 0 <= i < len(self.pages))
        if not indices:
            indices = [0]

        try:
            png_paths: List[Path] = []
            for idx in indices:
                page = self.pages[idx]
                if page.source_type == "pdf_page" and page.rotation == 0 and pdfium:
                    png_p = dnd_helper.export_page_as_png(page.source_data, idx + 1, self.book_source.stem, dpi=300)
                elif page.source_type == "image_file" and page.rotation == 0:
                    png_p = dnd_helper.export_page_as_png(page.source_data, idx + 1, self.book_source.stem)
                else:
                    pil_img = page.get_pil_image()
                    try:
                        png_p = dnd_helper.export_page_as_png(pil_img, idx + 1, self.book_source.stem)
                    finally:
                        pil_img.close()
                png_paths.append(png_p)

            ok, msg = dnd_helper.open_images_in_aseprite(png_paths)
            if ok:
                self.lbl_status.config(text=f"👾 {msg}")
            else:
                messagebox.showinfo("Aseprite Export", msg, parent=self)
        except Exception as err:
            messagebox.showerror("Aseprite Import Error", str(err), parent=self)

    def open_selected_in_photoshop(self):
        if not self.pages:
            return
        idx = self._get_active_page_idx()
        page = self.pages[idx]
        try:
            pdf_path = self._export_page_to_temp_pdf(page, idx + 1)
            opened = dnd_helper.open_pdf_in_photoshop(pdf_path)
            if opened:
                self.lbl_status.config(text=f"🎨 Sent Page {idx + 1} to Photoshop as PDF.")
            else:
                messagebox.showinfo("Exported", f"Page {idx + 1} exported to PDF:\n{pdf_path}", parent=self)
        except Exception as err:
            messagebox.showerror("Photoshop Export Error", str(err), parent=self)

    def open_selected_in_clip_studio(self):
        if not self.pages:
            return
        idx = self._get_active_page_idx()
        page = self.pages[idx]
        try:
            pdf_path = self._export_page_to_temp_pdf(page, idx + 1)
            opened = dnd_helper.open_pdf_in_clip_studio(pdf_path)
            if opened:
                self.lbl_status.config(text=f"🖌️ Sent Page {idx + 1} to Clip Studio Paint.")
        except Exception as err:
            messagebox.showerror("Clip Studio Export Error", str(err), parent=self)

    def _export_page_to_temp_pdf(self, page: PageItem, page_num: int) -> Path:
        if page.source_type == "pdf_page" and page.rotation == 0 and pdfium:
            return dnd_helper.export_page_as_single_pdf(page.source_data, page_num, self.book_source.stem)
        pil_img = page.get_pil_image()
        try:
            return dnd_helper.export_page_as_single_pdf(pil_img, page_num, self.book_source.stem)
        finally:
            pil_img.close()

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
                        img = page.get_pil_image()
                        try:
                            with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
                                tmp_pdf_path = Path(tmp.name)
                            temp_files.append(tmp_pdf_path)

                            rgb = img.convert("RGB")
                            try:
                                if img2pdf:
                                    buf = io.BytesIO()
                                    rgb.save(buf, format="JPEG", quality=96, subsampling=0)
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
                            # Cross-directory / cross-drive Save As fallback: stage in final_target.parent first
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
                        self.lbl_status.config(text="Save cancelled — close any external viewer holding the PDF and click Save again.")

                    if not self._closed:
                        self.after(0, _cancelled)
                    return

                def _success(saved_path=final_target):
                    if not self.winfo_exists():
                        return
                    # Re-point in-memory page items to the newly saved PDF so subsequent saves
                    # in the same editor session use the updated page order cleanly.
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
                    messagebox.showinfo("Save Complete", f"PDF successfully compiled and saved to:\n{saved_path}", parent=self)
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
        self._stop_autoscroll()
        self._closed = True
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
        if hasattr(self, "canvas"):
            self.canvas.bind("<ButtonPress-1>", lambda _e: self.focus_set(), add="+")
