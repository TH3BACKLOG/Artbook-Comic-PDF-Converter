#!/usr/bin/env python3
"""
Artbook & Comic Reader (Sumatra PDF alternative) for Artbook & Comic PDF Converter.

Features:
1. Fast, high-fidelity PDF and comic archive reader powered by pypdfium2 and Pillow.
2. Single Page & Double Page Spread reading modes (with Manga Right-to-Left and Western Left-to-Right).
3. Dynamic Zoom: Fit Window, Fit Width, Fit Height, 1:1, or smooth zoom.
4. Drag-and-Drop to Photoshop & Clip Studio Paint: Drag the page canvas directly into Photoshop
   (automatically exported as a single-page PDF on the fly).
5. Quick Navigation: Keyboard shortcuts (Arrows, Space, PageUp/Down, F for fullscreen),
   bottom scrub bar slider, and collapsible thumbnail sidebar drawer.
6. Direct Edit Link: One click to launch the Visual Page Rearranger & Book Editor.
"""

import os
import sys
import io
import re
import zipfile
import tempfile
import threading
from pathlib import Path
from typing import List, Optional, Tuple, Union
import tkinter as tk
from tkinter import ttk, messagebox
from PIL import Image, ImageTk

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
    from book_editor import BookEditorWindow
except ImportError:
    BookEditorWindow = None

try:
    from folder_to_pdf import extract_archive_images, natural_sort_key
except ImportError:
    extract_archive_images = None
    natural_sort_key = None


SUPPORTED_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tiff", ".gif"}


class ComicReaderWindow(tk.Toplevel):
    """Modern Comic & Artbook Reader Window."""

    def __init__(
        self,
        parent: tk.Tk,
        book_source: Union[str, Path],
        dark_mode: bool = True,
        initial_page: int = 0,
    ):
        super().__init__(parent)
        self.parent = parent
        self.book_source = Path(book_source)
        self.dark_mode = dark_mode
        self.current_page = max(0, initial_page)

        # Reader state
        self.spread_mode = "single"  # "single" or "double"
        self.spread_offset = "cover_alone"  # "cover_alone", "paired", or "cover_and_back"
        self.cover_alone_in_spread = True
        self.reading_direction = "rtl"  # "rtl" (manga) or "ltr" (western)
        self.zoom_mode = "fit_window"  # "fit_window", "fit_width", "fit_height", "custom"
        self.zoom_factor = 1.0
        self.is_fullscreen = False
        self.show_sidebar = False

        # TTS & AI Upscale State
        self.narrator: Optional[tts_helper.BookTTSNarrator] = None
        self._upscaled_cache = {}
        self._temp_cleanup_dir: Optional[tempfile.TemporaryDirectory] = None

        # Data sources
        self.pdf_doc: Optional[pdfium.PdfDocument] = None
        self.image_entries: List[Union[Path, bytes, Image.Image]] = []
        self.total_pages = 0
        self.page_labels: List[str] = []

        # Rendered cache
        self.cached_display_photo: Optional[ImageTk.PhotoImage] = None
        self.cached_page_image: Optional[Image.Image] = None

        # Drag state for Photoshop PDF drag-out
        self.drag_start_x = 0
        self.drag_start_y = 0

        self.title(f"Artbook & Comic Reader - {self.book_source.name}")
        self.geometry("1150x850")
        self.minsize(600, 450)

        self._setup_theme()
        self._build_ui()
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
        self.top_bar = tk.Frame(self, bg=self.bar_bg, pady=4, padx=10, bd=1, relief=tk.SOLID)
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
            padx=8,
            pady=3,
            cursor="hand2",
        )
        self.btn_sidebar.pack(side=tk.LEFT, padx=3)

        self.lbl_title = tk.Label(
            left_box,
            text=self.book_source.name[:35] + ("…" if len(self.book_source.name) > 35 else ""),
            font=("Segoe UI", 10, "bold"),
            bg=self.bar_bg,
            fg=self.text_color,
        )
        self.lbl_title.pack(side=tk.LEFT, padx=10)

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
            padx=8,
            pady=3,
            cursor="hand2",
        )
        self.btn_prev.pack(side=tk.LEFT, padx=4)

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
        self.lbl_page_total.pack(side=tk.LEFT, padx=4)

        self.btn_next = tk.Button(
            center_box,
            text="Next ▶",
            command=self.next_page,
            font=("Segoe UI", 9, "bold"),
            bg=self.btn_bg,
            fg=self.text_color,
            relief=tk.FLAT,
            padx=8,
            pady=3,
            cursor="hand2",
        )
        self.btn_next.pack(side=tk.LEFT, padx=4)

        # Right controls: Layout, Zoom, Photoshop & Edit
        right_box = tk.Frame(self.top_bar, bg=self.bar_bg)
        right_box.pack(side=tk.RIGHT)

        # Single / Double spread toggle
        self.btn_spread = tk.Button(
            right_box,
            text="📄 Single",
            command=self.toggle_spread_mode,
            font=("Segoe UI", 9),
            bg=self.btn_bg,
            fg=self.text_color,
            relief=tk.FLAT,
            padx=8,
            pady=3,
            cursor="hand2",
        )
        self.btn_spread.pack(side=tk.LEFT, padx=3)

        # Spread Alignment / Cover Offset toggle
        self.btn_spread_offset = tk.Button(
            right_box,
            text="★ Cover Alone",
            command=self.cycle_spread_offset,
            font=("Segoe UI", 9),
            bg=self.btn_bg,
            fg=self.text_color,
            relief=tk.FLAT,
            padx=8,
            pady=3,
            cursor="hand2",
            state=tk.DISABLED,
        )
        self.btn_spread_offset.pack(side=tk.LEFT, padx=3)

        # Reading direction (RTL / LTR)
        self.btn_direction = tk.Button(
            right_box,
            text="📖 RTL (Manga)",
            command=self.toggle_direction,
            font=("Segoe UI", 9),
            bg=self.btn_bg,
            fg=self.text_color,
            relief=tk.FLAT,
            padx=8,
            pady=3,
            cursor="hand2",
        )
        self.btn_direction.pack(side=tk.LEFT, padx=3)

        # Zoom Mode Button
        self.btn_zoom = tk.Button(
            right_box,
            text="🔍 Fit Window",
            command=self.cycle_zoom_mode,
            font=("Segoe UI", 9),
            bg=self.btn_bg,
            fg=self.text_color,
            relief=tk.FLAT,
            padx=8,
            pady=3,
            cursor="hand2",
        )
        self.btn_zoom.pack(side=tk.LEFT, padx=3)

        # Fullscreen Toggle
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
        self.btn_fullscreen.pack(side=tk.LEFT, padx=3)

        # Edit Pages Button (Opens Book Editor)
        self.btn_edit = tk.Button(
            right_box,
            text="✏️ Edit / Rearrange",
            command=self.open_book_editor,
            font=("Segoe UI", 9, "bold"),
            bg="#2ea44f" if self.dark_mode else "#1f883d",
            fg="white",
            relief=tk.FLAT,
            padx=8,
            pady=3,
            cursor="hand2",
        )
        self.btn_edit.pack(side=tk.LEFT, padx=3)

        # AI Upscale Button
        self.btn_upscale = tk.Button(
            right_box,
            text="✨ AI Upscale",
            command=self.upscale_current_page,
            font=("Segoe UI", 9, "bold"),
            bg="#6f42c1" if self.dark_mode else "#8250df",
            fg="white",
            relief=tk.FLAT,
            padx=8,
            pady=3,
            cursor="hand2",
        )
        self.btn_upscale.pack(side=tk.LEFT, padx=3)

        # Text to Speech Narration Button
        self.btn_tts = tk.Button(
            right_box,
            text="🔊 Read Aloud",
            command=self.toggle_tts,
            font=("Segoe UI", 9, "bold"),
            bg="#d29922" if self.dark_mode else "#bf8700",
            fg="black" if self.dark_mode else "white",
            relief=tk.FLAT,
            padx=8,
            pady=3,
            cursor="hand2",
        )
        self.btn_tts.pack(side=tk.LEFT, padx=3)

        # Photoshop Drag & Launch Button
        self.btn_photoshop = tk.Button(
            right_box,
            text="🎨 Photoshop (PDF)",
            command=self.open_current_in_photoshop,
            font=("Segoe UI", 9, "bold"),
            bg="#001e36" if self.dark_mode else "#31a8ff",
            fg="#31a8ff" if self.dark_mode else "#ffffff",
            relief=tk.FLAT,
            padx=8,
            pady=3,
            cursor="hand2",
        )
        self.btn_photoshop.pack(side=tk.LEFT, padx=3)

        # 2. Main Center Body (Thumbnail Sidebar + Canvas)
        self.body_frame = tk.Frame(self, bg=self.canvas_bg)
        self.body_frame.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        # Sidebar Drawer for thumbnails (initially hidden)
        self.sidebar_frame = tk.Frame(self.body_frame, bg=self.bar_bg, width=170)
        self.sidebar_canvas = tk.Canvas(self.sidebar_frame, bg=self.bar_bg, highlightthickness=0, width=160)
        self.sidebar_scroll = ttk.Scrollbar(self.sidebar_frame, orient=tk.VERTICAL, command=self.sidebar_canvas.yview)
        self.sidebar_canvas.configure(yscrollcommand=self.sidebar_scroll.set)

        self.sidebar_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.sidebar_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        # Main Page Canvas
        self.canvas = tk.Canvas(
            self.body_frame,
            bg=self.canvas_bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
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
        self.scrub_slider.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=10)

        # TTS Auto Flip Checkbox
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
        self.chk_auto_flip.pack(side=tk.LEFT, padx=6)

        self.lbl_footer = tk.Label(
            self.bottom_bar,
            text="Tip: Click left/right to flip • C/O = Shift Spread Alignment • Drag page to Photoshop • F = Fullscreen",
            font=("Segoe UI", 8),
            bg=self.bar_bg,
            fg=self.text_muted,
        )
        self.lbl_footer.pack(side=tk.RIGHT, padx=10)

        # Canvas Events
        self.canvas.bind("<Configure>", lambda e: self.render_current_view())
        self.canvas.bind("<ButtonPress-1>", self._on_canvas_click)
        self.canvas.bind("<B1-Motion>", self._on_canvas_drag)
        self.canvas.bind("<MouseWheel>", self._on_mousewheel)

        # Global Keyboard Navigation
        self.bind("<Right>", lambda e: self._on_key_right())
        self.bind("<Left>", lambda e: self._on_key_left())
        self.bind("<d>", lambda e: self._on_key_right())
        self.bind("<a>", lambda e: self._on_key_left())
        self.bind("<space>", lambda e: self.next_page())
        self.bind("<Shift-space>", lambda e: self.prev_page())
        self.bind("<Prior>", lambda e: self.prev_page())  # Page Up
        self.bind("<Next>", lambda e: self.next_page())   # Page Down
        self.bind("<Home>", lambda e: self.jump_to_page(0))
        self.bind("<End>", lambda e: self.jump_to_page(self.total_pages - 1))
        self.bind("<f>", lambda e: self.toggle_fullscreen())
        self.bind("<F11>", lambda e: self.toggle_fullscreen())
        self.bind("<Escape>", lambda e: self.exit_fullscreen())
        self.bind("<Control-c>", lambda e: self.copy_page_to_clipboard())
        self.bind("<c>", lambda e: self.cycle_spread_offset())
        self.bind("<o>", lambda e: self.cycle_spread_offset())

    def _load_book(self):
        """Loads pages from PDF, Folder, or Comic/Archive file (CBZ, ZIP, 7Z, CBR, RAR)."""
        ext = self.book_source.suffix.lower()

        # 1. Standalone PDF Document
        if self.book_source.is_file() and ext == ".pdf":
            if pdfium:
                try:
                    self.pdf_doc = pdfium.PdfDocument(str(self.book_source))
                    self.total_pages = len(self.pdf_doc)
                    self.page_labels = [f"Page {i + 1}" for i in range(self.total_pages)]
                except Exception as err:
                    messagebox.showerror("Error Opening PDF", str(err))
                    self.destroy()
                    return

        # 2. ZIP and CBZ Archives (May contain images OR archived PDF documents)
        elif self.book_source.is_file() and ext in (".cbz", ".zip"):
            try:
                zf = zipfile.ZipFile(self.book_source, "r")
                # Check for archived PDF files first (transparent archive reading)
                pdf_names = sorted(
                    [n for n in zf.namelist() if Path(n).suffix.lower() == ".pdf" and not Path(n).name.startswith("._")],
                    key=lambda x: [int(c) if c.isdigit() else c.lower() for c in re.split(r'(\d+)', x)]
                )
                if pdf_names and pdfium:
                    raw_pdf_bytes = zf.read(pdf_names[0])
                    self.pdf_doc = pdfium.PdfDocument(raw_pdf_bytes)
                    self.total_pages = len(self.pdf_doc)
                    self.page_labels = [f"Page {i + 1}" for i in range(self.total_pages)]
                    self.lbl_title.config(text=f"{self.book_source.stem[:25]} [{Path(pdf_names[0]).stem[:15]}]")
                    zf.close()
                else:
                    namelist = sorted(
                        [n for n in zf.namelist() if Path(n).suffix.lower() in SUPPORTED_IMAGE_EXTS and not Path(n).name.startswith("._")],
                        key=lambda x: [int(c) if c.isdigit() else c.lower() for c in re.split(r'(\d+)', x)]
                    )
                    for name in namelist:
                        self.image_entries.append(zf.read(name))
                        self.page_labels.append(Path(name).name)
                    self.total_pages = len(self.image_entries)
                    zf.close()
            except Exception as err:
                messagebox.showerror("Error Opening Archive", str(err))
                self.destroy()
                return

        # 3. 7-Zip & CB7 Archives (May contain images OR archived PDF documents)
        elif self.book_source.is_file() and ext in (".7z", ".cb7"):
            try:
                import py7zr
                with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
                    with py7zr.SevenZipFile(self.book_source, mode="r") as sz:
                        all_names = sz.getnames()
                        pdf_names = sorted(
                            [n for n in all_names if Path(n).suffix.lower() == ".pdf" and not Path(n).name.startswith("._")],
                            key=lambda x: [int(c) if c.isdigit() else c.lower() for c in re.split(r'(\d+)', x)]
                        )
                        img_names = sorted(
                            [n for n in all_names if Path(n).suffix.lower() in SUPPORTED_IMAGE_EXTS and not Path(n).name.startswith("._")],
                            key=lambda x: [int(c) if c.isdigit() else c.lower() for c in re.split(r'(\d+)', x)]
                        )
                        if pdf_names and pdfium:
                            sz.extract(path=td, targets=[pdf_names[0]])
                            raw_pdf_bytes = (Path(td) / pdf_names[0]).read_bytes()
                            self.pdf_doc = pdfium.PdfDocument(raw_pdf_bytes)
                            self.total_pages = len(self.pdf_doc)
                            self.page_labels = [f"Page {i + 1}" for i in range(self.total_pages)]
                            self.lbl_title.config(text=f"{self.book_source.stem[:25]} [{Path(pdf_names[0]).stem[:15]}]")
                        elif img_names:
                            sz.extract(path=td, targets=img_names)
                            for name in img_names:
                                img_path = Path(td) / name
                                if img_path.is_file():
                                    self.image_entries.append(img_path.read_bytes())
                                    self.page_labels.append(img_path.name)
                            self.total_pages = len(self.image_entries)
            except Exception as err:
                messagebox.showerror("Error Opening 7z Archive", str(err))
                self.destroy()
                return

        # 4. CBR & RAR Comic Archives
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

        # 5. Image Scans Directory
        elif self.book_source.is_dir():
            files = sorted(
                [p for p in self.book_source.iterdir() if p.suffix.lower() in SUPPORTED_IMAGE_EXTS],
                key=lambda x: [int(c) if c.isdigit() else c.lower() for c in re.split(r'(\d+)', x.name)]
            )
            for p in files:
                self.image_entries.append(p)
                self.page_labels.append(p.name)
            self.total_pages = len(self.image_entries)

        if self.total_pages == 0:
            messagebox.showwarning("Empty Document", "No pages or images found in this book.")
            self.destroy()
            return

        self.scrub_slider.config(to=self.total_pages)
        self.lbl_page_total.config(text=f"/ {self.total_pages}")
        self.jump_to_page(self.current_page)

    def _get_page_pil_image(self, page_idx: int) -> Optional[Image.Image]:
        """Loads and returns the high-quality PIL Image for a given page index."""
        if not (0 <= page_idx < self.total_pages):
            return None

        # Return cached AI-upscaled image if present
        if hasattr(self, "_upscaled_cache") and page_idx in self._upscaled_cache:
            return self._upscaled_cache[page_idx]

        if self.pdf_doc:
            page = self.pdf_doc.get_page(page_idx)
            # High-resolution rendering: 2.0x scale (crisp 144-200 DPI display)
            bitmap = page.render(scale=2.0)
            return bitmap.to_pil()
        elif self.image_entries:
            entry = self.image_entries[page_idx]
            if isinstance(entry, bytes):
                return Image.open(io.BytesIO(entry))
            elif isinstance(entry, Path):
                return Image.open(entry)
            elif isinstance(entry, Image.Image):
                return entry.copy()
        return None

    def get_pages_for_current_view(self) -> List[int]:
        """
        Calculates the exact list of page indices to display together in the active view:
        - In Single mode: [current_page]
        - In Double mode:
          * Handles wide landscape splash pages (displayed alone, not squished)
          * 'cover_alone': Page 0 alone, then [1,2], [3,4], [5,6]...
          * 'paired': [0,1], [2,3], [4,5]... (for books with no cover or 2-page cover)
          * 'cover_and_back': Page 0 alone, inside spreads [1,2], [3,4]..., and back cover alone
        """
        if self.total_pages == 0:
            return []

        is_spread = (self.spread_mode == "double")

        if not is_spread:
            return [self.current_page]

        curr = self.current_page
        N = self.total_pages

        # Check if current page is already a wide / landscape two-page splash
        img_curr = self._get_page_pil_image(curr)
        if img_curr and img_curr.width > img_curr.height * 1.15:
            return [curr]

        if self.spread_offset == "cover_alone":
            if curr == 0:
                return [0]
            # Odd pages start the spread
            p1 = curr if (curr % 2 == 1) else (curr - 1)
            p2 = p1 + 1 if (p1 + 1 < N) else None

        elif self.spread_offset == "paired":
            # Even pages start the spread: 0-1, 2-3, 4-5...
            p1 = curr if (curr % 2 == 0) else (curr - 1)
            p2 = p1 + 1 if (p1 + 1 < N) else None

        elif self.spread_offset == "cover_and_back":
            if curr == 0:
                return [0]
            if curr == N - 1:
                return [N - 1]
            p1 = curr if (curr % 2 == 1) else (curr - 1)
            p2 = p1 + 1
            # If p2 happens to be the back cover (N - 1), don't pair it
            if p2 >= N - 1:
                p2 = None
        else:
            p1 = curr
            p2 = curr + 1 if (curr + 1 < N) else None

        # Guard against wide page as p2
        if p2 is not None:
            img2 = self._get_page_pil_image(p2)
            if img2 and img2.width > img2.height * 1.15:
                # p2 is wide landscape, do not pair with p1
                return [p1]
            return [p1, p2]

        return [p1]

    def render_current_view(self):
        """Renders single page or double page spread onto canvas."""
        if self.total_pages == 0:
            return

        canvas_w = max(100, self.canvas.winfo_width())
        canvas_h = max(100, self.canvas.winfo_height())

        # Determine which pages to show
        pages_to_show = self.get_pages_for_current_view()
        if not pages_to_show:
            return

        # Ensure current_page tracks primary page of this spread
        self.current_page = pages_to_show[0]

        # Render images
        pil_images = []
        for p_idx in pages_to_show:
            img = self._get_page_pil_image(p_idx)
            if img:
                pil_images.append(img)

        if not pil_images:
            return

        # Combine if spread
        if len(pil_images) == 2:
            left_img, right_img = pil_images[0], pil_images[1]
            if self.reading_direction == "rtl":
                # Manga order: right page is first (p1), left page is second (p2)
                left_img, right_img = pil_images[1], pil_images[0]

            # Match height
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

        # Apply Zoom & Scaling to fit canvas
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

        disp_img = final_img.resize((disp_w, disp_h), Image.Resampling.LANCZOS)
        self.cached_display_photo = ImageTk.PhotoImage(disp_img)

        # Draw centered on canvas
        self.canvas.delete("all")
        x = max(0, (canvas_w - disp_w) // 2)
        y = max(0, (canvas_h - disp_h) // 2)
        self.canvas.create_image(x, y, anchor=tk.NW, image=self.cached_display_photo, tags="page")
        self.canvas.configure(scrollregion=(0, 0, max(canvas_w, disp_w), max(canvas_h, disp_h)))

        # Update controls
        self.ent_page.delete(0, tk.END)
        if len(pages_to_show) == 2:
            self.ent_page.insert(0, f"{pages_to_show[0] + 1}-{pages_to_show[1] + 1}")
        else:
            self.ent_page.insert(0, str(pages_to_show[0] + 1))
        self.slider_var.set(pages_to_show[0] + 1)

    # --- Navigation ---

    def next_page(self):
        """Advances to next page or spread."""
        pages = self.get_pages_for_current_view()
        if not pages:
            return
        next_p = max(pages) + 1
        if next_p < self.total_pages:
            self.jump_to_page(next_p)

    def prev_page(self):
        """Goes to previous page or spread."""
        pages = self.get_pages_for_current_view()
        if not pages:
            return
        prev_p = max(0, min(pages) - 1)
        self.jump_to_page(prev_p)

    def jump_to_page(self, page_idx: int):
        """Jumps directly to specified page index."""
        if hasattr(self, "narrator") and self.narrator and self.narrator.is_speaking:
            self.narrator.stop()
            self.btn_tts.config(text="🔊 Read Aloud", bg="#d29922" if self.dark_mode else "#bf8700", fg="black" if self.dark_mode else "white")
        self.current_page = max(0, min(page_idx, self.total_pages - 1))
        self.render_current_view()

    def _jump_to_page_input(self):
        try:
            val_str = self.ent_page.get().strip().split("-")[0]
            val = int(val_str)
            self.jump_to_page(val - 1)
        except Exception:
            self.render_current_view()

    def _on_slider_scrub(self, val):
        page_idx = int(float(val)) - 1
        if page_idx != self.current_page:
            self.jump_to_page(page_idx)

    def _on_key_right(self):
        # In RTL manga, pressing Right arrow turns to PREVIOUS page
        if self.reading_direction == "rtl":
            self.prev_page()
        else:
            self.next_page()

    def _on_key_left(self):
        if self.reading_direction == "rtl":
            self.next_page()
        else:
            self.prev_page()

    def _on_canvas_click(self, event):
        """Clicking left 30% of canvas or right 30% turns page."""
        w = self.canvas.winfo_width()
        self.drag_start_x = event.x
        self.drag_start_y = event.y

        if event.x < w * 0.28:
            self._on_key_left()
        elif event.x > w * 0.72:
            self._on_key_right()

    def _on_canvas_drag(self, event):
        """If dragged past threshold, initiates OLE PDF drag-and-drop to Photoshop."""
        dist = ((event.x - self.drag_start_x)**2 + (event.y - self.drag_start_y)**2)**0.5
        if dist > 20:
            # Trigger drag to Photoshop
            self.drag_current_page_to_photoshop()

    def _on_mousewheel(self, event):
        """Mouse wheel scrolls or flips pages."""
        if event.state & 0x0004:  # Ctrl held: Zoom in / out
            if event.delta > 0:
                self.zoom_factor *= 1.15
            else:
                self.zoom_factor = max(0.2, self.zoom_factor / 1.15)
            self.zoom_mode = "custom"
            self.btn_zoom.config(text=f"🔍 {int(self.zoom_factor * 100)}%")
            self.render_current_view()
        else:
            # Normal scroll: flip page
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
            self.lbl_footer.config(text=f"Double Page Spread mode enabled ({self.spread_offset.replace('_', ' ').title()}). Tip: Press 'C' or 'O' to shift spread alignment.")
        else:
            self.spread_mode = "single"
            self.btn_spread.config(text="📄 Single")
            if hasattr(self, "btn_spread_offset"):
                self.btn_spread_offset.config(state=tk.DISABLED)
            self.lbl_footer.config(text="Single Page mode enabled.")
        self.render_current_view()

    def cycle_spread_offset(self):
        """Cycles spread offset alignment between Cover Alone, Paired, and Cover+Back Alone."""
        # If in single page mode, automatically switch to double spread mode first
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
            self.btn_direction.config(text="📖 LTR (Western)")
        else:
            self.reading_direction = "rtl"
            self.btn_direction.config(text="📖 RTL (Manga)")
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
        self.attributes("-fullscreen", self.is_fullscreen)
        if self.is_fullscreen:
            self.top_bar.pack_forget()
            self.bottom_bar.pack_forget()
        else:
            self.top_bar.pack(side=tk.TOP, fill=tk.X)
            self.bottom_bar.pack(side=tk.BOTTOM, fill=tk.X)
        self.after(50, self.render_current_view)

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
        """Loads thumbnail drawer asynchronously."""
        self.sidebar_canvas.delete("all")
        thumb_w, thumb_h = 130, 175
        item_spacing = thumb_h + 25

        def _worker():
            total_thumbs = min(50, self.total_pages)
            for idx in range(total_thumbs):
                img = self._get_page_pil_image(idx)
                if img:
                    img.thumbnail((thumb_w, thumb_h))
                    photo = ImageTk.PhotoImage(img)
                    y_pos = 10 + idx * item_spacing

                    def _draw(i=idx, p=photo, pos=y_pos):
                        if self.sidebar_canvas.winfo_exists():
                            item = self.sidebar_canvas.create_image(15, pos, anchor=tk.NW, image=p)
                            self.sidebar_canvas.create_text(
                                15, pos + thumb_h + 4,
                                text=f"Page {i + 1}",
                                anchor=tk.NW,
                                fill=self.text_color,
                                font=("Segoe UI", 8),
                            )
                            # Bind click
                            self.sidebar_canvas.tag_bind(item, "<Button-1>", lambda e, p_i=i: self.jump_to_page(p_i))

                    self.after(0, _draw)

            total_h = 10 + total_thumbs * item_spacing + 20

            def _update_scroll():
                if self.sidebar_canvas.winfo_exists():
                    self.sidebar_canvas.configure(scrollregion=(0, 0, 160, total_h))

            self.after(0, _update_scroll)

        threading.Thread(target=_worker, daemon=True).start()

    # --- Photoshop & Clip Studio Integration ---

    def _export_current_to_temp_pdf(self) -> Path:
        """Exports the active page to a standalone .pdf specifically for Photoshop."""
        if self.pdf_doc and self.book_source.suffix.lower() == ".pdf" and self.book_source.is_file():
            return dnd_helper.export_page_as_single_pdf(
                (self.book_source, self.current_page),
                self.current_page + 1,
                self.book_source.stem,
            )
        else:
            img = self._get_page_pil_image(self.current_page)
            return dnd_helper.export_page_as_single_pdf(
                img,
                self.current_page + 1,
                self.book_source.stem,
            )

    # --- AI Page Upscaler ---

    def upscale_current_page(self):
        """Enhances/upscales current page using AI/adaptive high-fidelity line-art super resolution."""
        img = self._get_page_pil_image(self.current_page)
        if not img:
            return

        self.btn_upscale.config(text="⏳ Enhancing...", state=tk.DISABLED)
        self.lbl_footer.config(text=f"✨ AI Upscaling Page {self.current_page + 1} (sharpening line-art & denoising)...")
        self.update_idletasks()

        current_idx = self.current_page

        def _worker():
            try:
                enhanced = upscale_helper.upscale_page_image(img, scale=2)
                if not hasattr(self, "_upscaled_cache"):
                    self._upscaled_cache = {}
                self._upscaled_cache[current_idx] = enhanced
                if self.winfo_exists():
                    self.after(0, lambda: self._on_upscale_finished(current_idx, enhanced))
            except Exception as err:
                if self.winfo_exists():
                    self.after(0, lambda: self._on_upscale_error(str(err)))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_upscale_finished(self, page_idx: int, enhanced_img: Image.Image):
        self.btn_upscale.config(text="✨ AI Upscale", state=tk.NORMAL)
        if self.current_page == page_idx:
            self.render_current_view()
        self.lbl_footer.config(text=f"✨ Page {page_idx + 1} successfully upscaled to {enhanced_img.width}x{enhanced_img.height}!")

    def _on_upscale_error(self, err_msg: str):
        self.btn_upscale.config(text="✨ AI Upscale", state=tk.NORMAL)
        self.lbl_footer.config(text=f"Upscale notice: {err_msg}")

    # --- Text to Speech (TTS) Narration ---

    def toggle_tts(self):
        """Toggles offline Text-to-Speech narration of the active page."""
        if hasattr(self, "narrator") and self.narrator and self.narrator.is_speaking:
            self.narrator.stop()
            self.btn_tts.config(text="🔊 Read Aloud", bg="#d29922" if self.dark_mode else "#bf8700", fg="black" if self.dark_mode else "white")
            self.lbl_footer.config(text="TTS Narration stopped.")
            return

        # Extract text from current page(s)
        text = ""
        if self.pdf_doc:
            text = tts_helper.extract_text_from_pdf_page(self.pdf_doc, self.current_page)
            if self.spread_mode == "double" and self.current_page + 1 < self.total_pages:
                text2 = tts_helper.extract_text_from_pdf_page(self.pdf_doc, self.current_page + 1)
                if text2:
                    text = f"{text}. {text2}"

        if not text.strip():
            # Scanned artbook or raw comic without text layer: attempt OCR if available
            try:
                import translator
                img = self._get_page_pil_image(self.current_page)
                if img and hasattr(translator, "detect_text_bubbles"):
                    bubbles = translator.detect_text_bubbles(img)
                    text = " ".join([b.get("text", "") for b in bubbles if b.get("text")])
            except Exception:
                pass

        if not text.strip():
            text = f"Page {self.current_page + 1}. No embedded text found on this page."

        self.btn_tts.config(text="⏹ Stop TTS", bg="#d73a49", fg="white")
        self.lbl_footer.config(text=f"🔊 Reading Page {self.current_page + 1} aloud...")

        def _on_page_finished():
            if self.winfo_exists():
                self.after(0, self._on_tts_page_finished)

        self.narrator = tts_helper.BookTTSNarrator(on_page_finished=_on_page_finished)
        self.narrator.speak_text(text, page_num=self.current_page + 1)

    def _on_tts_page_finished(self):
        self.btn_tts.config(text="🔊 Read Aloud", bg="#d29922" if self.dark_mode else "#bf8700", fg="black" if self.dark_mode else "white")
        # Auto-flip to next page if enabled
        if getattr(self, "tts_auto_flip_var", None) and self.tts_auto_flip_var.get():
            if self.current_page < self.total_pages - 1:
                self.next_page()
                # Continue narration on the next page
                self.after(350, self.toggle_tts)

    def open_current_in_photoshop(self):
        """One-click launches current page directly into Adobe Photoshop as a PDF."""
        try:
            pdf_path = self._export_current_to_temp_pdf()
            dnd_helper.open_pdf_in_photoshop(pdf_path)
            self.lbl_footer.config(text=f"Opened Page {self.current_page + 1} in Photoshop (PDF).")
        except Exception as err:
            messagebox.showerror("Photoshop Error", str(err))

    def drag_current_page_to_photoshop(self):
        """Initiates Windows OLE drag drop with a single-page PDF for Photoshop."""
        try:
            pdf_path = self._export_current_to_temp_pdf()
            dnd_helper.start_file_drag([str(pdf_path)])
        except Exception as err:
            print(f"Error during drag to Photoshop: {err}", file=sys.stderr)

    def copy_page_to_clipboard(self):
        """Copies current page image to clipboard."""
        if self.cached_page_image:
            try:
                import win32clipboard
                output = io.BytesIO()
                self.cached_page_image.convert("RGB").save(output, "BMP")
                data = output.getvalue()[14:]  # Remove 14 byte BMP header for DIB
                output.close()
                win32clipboard.OpenClipboard()
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardData(win32clipboard.CF_DIB, data)
                win32clipboard.CloseClipboard()
                self.lbl_footer.config(text="Page image copied to clipboard (Ctrl+V into Photoshop/CSP)!")
            except Exception as e:
                self.lbl_footer.config(text=f"Clipboard: {e}")

    # --- Book Editor Link ---

    def open_book_editor(self):
        """Launches BookEditorWindow to rearrange pages, set cover, or drop in photos."""
        if BookEditorWindow:
            def _on_save(new_target_path):
                # Reload reader with updated PDF
                self.book_source = new_target_path
                self._load_book()

            editor = BookEditorWindow(
                self,
                self.book_source,
                dark_mode=self.dark_mode,
                on_save_callback=_on_save,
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
        self.destroy()
        if self.master and isinstance(self.master, tk.Tk):
            try:
                # Only destroy root if it was an invisible standalone launcher root
                if not self.master.winfo_viewable():
                    self.master.destroy()
            except Exception:
                pass


# ======================================================================
# Standalone CLI / Windows "Open With" Entrypoint
# ======================================================================

if __name__ == "__main__":
    import argparse
    import json

    parser = argparse.ArgumentParser(description="Artbook & Comic Reader (Sumatra Alternative)")
    parser.add_argument("book", nargs="?", default=None, help="Path to PDF, CBR, CBZ, ZIP, 7Z, or image folder")
    parser.add_argument("--page", type=int, default=1, help="Initial page number (1-based)")
    parser.add_argument("--dark", action="store_true", help="Force dark mode theme")
    parser.add_argument("--light", action="store_true", help="Force light mode theme")
    args = parser.parse_args()

    # Load persistent settings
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
