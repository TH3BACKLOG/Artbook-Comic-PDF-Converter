#!/usr/bin/env python3
"""
Book Editor & Visual Page Rearranger for Artbook & Comic PDF Converter.

Key Features:
1. Visual Page Grid: Scrollable gallery of page thumbnails with [★ COVER] badge.
2. Drag & Reorder: Drag pages within the grid or use 'Set as Cover', 'Move Left', 'Move Right'.
3. Inbound Drag-and-Drop Photos: Drag images from Windows File Explorer directly onto the grid
   to insert them into the PDF at any position.
4. Outbound Photoshop / CSP Drag: Drag any page out to Photoshop or Clip Studio Paint
   (automatically exported as a single-page PDF).
5. Fast Lossless Saving: Uses pypdfium2 and img2pdf to save or recompile updated PDFs instantly.
"""

import os
import sys
import tempfile
import threading
from pathlib import Path
from typing import List, Optional, Tuple, Union
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from PIL import Image, ImageTk

# Project imports
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import dnd_helper

try:
    import pypdfium2 as pdfium
except ImportError:
    pdfium = None

try:
    import img2pdf
except ImportError:
    img2pdf = None


SUPPORTED_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tiff", ".gif"}


class PageItem:
    """Represents a single page within the book editor."""
    def __init__(
        self,
        source_type: str,  # 'pdf_page', 'image_file', 'temp_img'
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
        """Loads and returns the PIL Image for this page, applying rotation."""
        img = None
        if self.source_type == "pdf_page" and pdfium:
            pdf_path, page_idx = self.source_data
            doc = pdfium.PdfDocument(str(pdf_path))
            page = doc.get_page(int(page_idx))
            if target_size:
                # Render scaled thumbnail
                pw, ph = page.get_size()
                scale = min(target_size[0] / pw, target_size[1] / ph)
                bitmap = page.render(scale=scale)
            else:
                bitmap = page.render(scale=2.0)
            img = bitmap.to_pil()
            doc.close()
        elif self.source_type == "image_file":
            img = Image.open(str(self.source_data))
        elif isinstance(self.source_data, Image.Image):
            img = self.source_data.copy()

        if img is None:
            img = Image.new("RGB", (150, 200), color=(180, 180, 180))

        if self.rotation != 0:
            img = img.rotate(-self.rotation, expand=True)

        return img


class BookEditorWindow(tk.Toplevel):
    """Visual Page Rearranger & Book Editor dialog."""

    THUMB_WIDTH = 135
    THUMB_HEIGHT = 180
    CARD_PAD_X = 14
    CARD_PAD_Y = 18

    def __init__(
        self,
        parent: tk.Tk,
        book_source: Union[str, Path],
        dark_mode: bool = True,
        on_save_callback: Optional[callable] = None,
    ):
        super().__init__(parent)
        self.parent = parent
        self.book_source = Path(book_source)
        self.dark_mode = dark_mode
        self.on_save_callback = on_save_callback

        self.pages: List[PageItem] = []
        self.selected_indices: set[int] = set()
        self.last_selected_index: Optional[int] = None
        self.is_modified = False

        # Drag state within grid
        self.dragged_card_index: Optional[int] = None
        self.drag_start_x = 0
        self.drag_start_y = 0
        self.is_dragging = False

        self.card_bounds: List[Tuple[int, int, int, int]] = []  # (x1, y1, x2, y2)

        self.title(f"Visual Page Rearranger & Cover Editor - {self.book_source.name}")
        self.geometry("1100x750")
        self.minsize(850, 550)

        self._setup_theme()
        self._build_ui()
        self._load_book()

        # Hook inbound Windows drop target so user can drag photos directly into the editor
        dnd_helper.register_drop_target(self, self.on_files_dropped)

        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _setup_theme(self):
        if self.dark_mode:
            self.bg_color = "#1e1e1e"
            self.card_bg = "#252526"
            self.card_selected_bg = "#094771"
            self.card_cover_border = "#e5a00d"  # Gold
            self.card_border = "#3e3e42"
            self.text_color = "#cccccc"
            self.text_muted = "#888888"
            self.accent_color = "#007acc"
        else:
            self.bg_color = "#f3f3f3"
            self.card_bg = "#ffffff"
            self.card_selected_bg = "#cce8ff"
            self.card_cover_border = "#d48800"
            self.card_border = "#d0d0d0"
            self.text_color = "#111111"
            self.text_muted = "#666666"
            self.accent_color = "#005fb8"

        self.configure(bg=self.bg_color)

    def _build_ui(self):
        # 1. Top Control Bar
        top_bar = tk.Frame(self, bg=self.bg_color, pady=8, padx=12)
        top_bar.pack(side=tk.TOP, fill=tk.X)

        # Title and info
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
            text="Tip: Drag & drop photos from Explorer onto this window to add them. Drag pages to reorder.",
            font=("Segoe UI", 9),
            bg=self.bg_color,
            fg=self.text_muted,
            anchor="w",
        )
        self.lbl_status.pack(anchor="w")

        # Action Buttons on Right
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
        tool_bar = tk.Frame(self, bg=self.card_bg, pady=6, padx=12, bd=1, relief=tk.SOLID)
        tool_bar.pack(side=tk.TOP, fill=tk.X)

        # Set Cover Button (Move to First)
        self.btn_cover = tk.Button(
            tool_bar,
            text="⭐ Set as Cover (Move to First)",
            command=self.set_selected_as_cover,
            font=("Segoe UI", 9, "bold"),
            bg="#b8860b",
            fg="white",
            relief=tk.FLAT,
            padx=10,
            pady=3,
            cursor="hand2",
        )
        self.btn_cover.pack(side=tk.LEFT, padx=4)

        # Move Left / Move Right
        self.btn_move_left = tk.Button(
            tool_bar,
            text="◀ Move Left",
            command=lambda: self.move_selected(-1),
            font=("Segoe UI", 9),
            bg="#3a3d41" if self.dark_mode else "#e0e0e0",
            fg=self.text_color,
            relief=tk.FLAT,
            padx=8,
            pady=3,
            cursor="hand2",
        )
        self.btn_move_left.pack(side=tk.LEFT, padx=3)

        self.btn_move_right = tk.Button(
            tool_bar,
            text="▶ Move Right",
            command=lambda: self.move_selected(1),
            font=("Segoe UI", 9),
            bg="#3a3d41" if self.dark_mode else "#e0e0e0",
            fg=self.text_color,
            relief=tk.FLAT,
            padx=8,
            pady=3,
            cursor="hand2",
        )
        self.btn_move_right.pack(side=tk.LEFT, padx=3)

        # Add Photos Button
        self.btn_add_photos = tk.Button(
            tool_bar,
            text="➕ Add Photos / Pages...",
            command=self.prompt_add_photos,
            font=("Segoe UI", 9, "bold"),
            bg=self.accent_color,
            fg="white",
            relief=tk.FLAT,
            padx=10,
            pady=3,
            cursor="hand2",
        )
        self.btn_add_photos.pack(side=tk.LEFT, padx=6)

        # Rotate 90
        self.btn_rotate = tk.Button(
            tool_bar,
            text="🔄 Rotate 90°",
            command=self.rotate_selected,
            font=("Segoe UI", 9),
            bg="#3a3d41" if self.dark_mode else "#e0e0e0",
            fg=self.text_color,
            relief=tk.FLAT,
            padx=8,
            pady=3,
            cursor="hand2",
        )
        self.btn_rotate.pack(side=tk.LEFT, padx=3)

        # Delete Page
        self.btn_delete = tk.Button(
            tool_bar,
            text="🗑️ Delete Page",
            command=self.delete_selected,
            font=("Segoe UI", 9),
            bg="#b32d2e" if self.dark_mode else "#d1242f",
            fg="white",
            relief=tk.FLAT,
            padx=8,
            pady=3,
            cursor="hand2",
        )
        self.btn_delete.pack(side=tk.LEFT, padx=3)

        # Photoshop & CSP Integration on Right
        ps_box = tk.Frame(tool_bar, bg=self.card_bg)
        ps_box.pack(side=tk.RIGHT)

        self.btn_photoshop = tk.Button(
            ps_box,
            text="🎨 Open Page in Photoshop (PDF)",
            command=self.open_selected_in_photoshop,
            font=("Segoe UI", 9, "bold"),
            bg="#001e36" if self.dark_mode else "#31a8ff",
            fg="#31a8ff" if self.dark_mode else "#ffffff",
            relief=tk.FLAT,
            padx=10,
            pady=3,
            cursor="hand2",
        )
        self.btn_photoshop.pack(side=tk.RIGHT, padx=4)

        self.btn_csp = tk.Button(
            ps_box,
            text="🖌️ Open in Clip Studio",
            command=self.open_selected_in_clip_studio,
            font=("Segoe UI", 9),
            bg="#3a3d41" if self.dark_mode else "#e0e0e0",
            fg=self.text_color,
            relief=tk.FLAT,
            padx=8,
            pady=3,
            cursor="hand2",
        )
        self.btn_csp.pack(side=tk.RIGHT, padx=4)

        # 3. Central Canvas with Scrollbar for Thumbnail Grid
        canvas_frame = tk.Frame(self, bg=self.bg_color)
        canvas_frame.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=8, pady=8)

        self.canvas = tk.Canvas(
            canvas_frame,
            bg=self.bg_color,
            highlightthickness=0,
            bd=0,
        )
        self.v_scrollbar = ttk.Scrollbar(canvas_frame, orient=tk.VERTICAL, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.v_scrollbar.set)

        self.v_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        # Canvas event bindings
        self.canvas.bind("<Configure>", lambda e: self.render_grid())
        self.canvas.bind("<ButtonPress-1>", self._on_canvas_press)
        self.canvas.bind("<B1-Motion>", self._on_canvas_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_canvas_release)
        self.canvas.bind("<Double-Button-1>", self._on_canvas_double_click)
        self.canvas.bind_all("<MouseWheel>", self._on_mousewheel)

        # Keyboard shortcuts
        self.bind("<Control-s>", lambda e: self.save_pdf())
        self.bind("<Delete>", lambda e: self.delete_selected())
        self.bind("<Left>", lambda e: self.move_selected(-1))
        self.bind("<Right>", lambda e: self.move_selected(1))

    def _on_mousewheel(self, event):
        """Scrolls thumbnail canvas with mouse wheel."""
        if self.canvas.winfo_exists():
            self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    def _load_book(self):
        """Loads pages from PDF or folder in background thread."""
        self.lbl_status.config(text="Loading pages and generating previews...")
        self.update_idletasks()

        def _worker():
            pages = []
            if self.book_source.is_file() and self.book_source.suffix.lower() == ".pdf":
                if pdfium:
                    try:
                        doc = pdfium.PdfDocument(str(self.book_source))
                        for i in range(len(doc)):
                            p = PageItem(
                                source_type="pdf_page",
                                source_data=(self.book_source, i),
                                label=f"Page {i + 1}",
                            )
                            # Render initial low-res thumbnail
                            page_obj = doc.get_page(i)
                            pw, ph = page_obj.get_size()
                            p.width, p.height = int(pw), int(ph)
                            scale = min(self.THUMB_WIDTH / max(1, pw), self.THUMB_HEIGHT / max(1, ph))
                            bitmap = page_obj.render(scale=scale)
                            p.thumbnail_image = bitmap.to_pil()
                            pages.append(p)
                        doc.close()
                    except Exception as err:
                        self.after(0, lambda: messagebox.showerror("Error Loading PDF", str(err)))
            elif self.book_source.is_dir():
                # Load images from folder
                img_files = sorted(
                    [p for p in self.book_source.iterdir() if p.suffix.lower() in SUPPORTED_IMAGE_EXTS],
                    key=lambda x: [int(c) if c.isdigit() else c.lower() for c in re.split(r'(\d+)', x.name)] if 're' in globals() else x.name.lower()
                )
                for f in img_files:
                    p = PageItem(source_type="image_file", source_data=f, label=f.name)
                    try:
                        with Image.open(f) as im:
                            p.width, p.height = im.size
                            im.thumbnail((self.THUMB_WIDTH, self.THUMB_HEIGHT))
                            p.thumbnail_image = im.copy()
                    except Exception:
                        pass
                    pages.append(p)

            def _done():
                self.pages = pages
                if self.pages:
                    self.selected_indices = {0}
                    self.last_selected_index = 0
                self.lbl_status.config(
                    text=f"Loaded {len(self.pages)} pages. Page 1 is the COVER. Drag pages to reorder."
                )
                self.render_grid()

            try:
                if self.winfo_exists():
                    self.after(0, _done)
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def render_grid(self):
        """Draws thumbnail cards on canvas in responsive grid."""
        self.canvas.delete("all")
        self.card_bounds.clear()

        canvas_width = self.canvas.winfo_width()
        if canvas_width <= 50:
            canvas_width = 1000

        col_width = self.THUMB_WIDTH + self.CARD_PAD_X * 2
        cols = max(1, canvas_width // col_width)
        start_x = max(10, (canvas_width - (cols * col_width)) // 2)

        y = 15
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

            # Card background
            bg = self.card_selected_bg if is_selected else self.card_bg
            border_color = self.card_cover_border if is_cover else (self.accent_color if is_selected else self.card_border)
            border_width = 3 if (is_cover or is_selected) else 1

            self.canvas.create_rectangle(
                card_x1 - 4, card_y1 - 4, card_x2 + 4, card_y2 + 4,
                fill=bg, outline=border_color, width=border_width,
                tags=(f"card_{idx}", "card")
            )

            # Thumbnail
            if page.thumbnail_image:
                if not page.photo_image or page.rotation != getattr(page, "_cached_rot", None):
                    img = page.thumbnail_image
                    if page.rotation != 0:
                        img = img.rotate(-page.rotation, expand=True)
                    page.photo_image = ImageTk.PhotoImage(img)
                    page._cached_rot = page.rotation

                # Center image inside card
                img_x = card_x1 + (self.THUMB_WIDTH - page.photo_image.width()) // 2
                img_y = card_y1 + 22 + (self.THUMB_HEIGHT - page.photo_image.height()) // 2
                self.canvas.create_image(img_x, img_y, anchor=tk.NW, image=page.photo_image, tags=(f"card_{idx}", "card"))

            # Header Badge: Cover or Page #
            if is_cover:
                badge_text = "★ COVER (Page 1)"
                badge_color = "#e5a00d"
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

            # Footer label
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
        """Returns the page index of the card at canvas coordinates (x, y)."""
        canvas_x = self.canvas.canvasx(x)
        canvas_y = self.canvas.canvasy(y)
        for idx, (x1, y1, x2, y2) in enumerate(self.card_bounds):
            if x1 <= canvas_x <= x2 and y1 <= canvas_y <= y2:
                return idx
        return None

    def _on_canvas_press(self, event):
        idx = self._get_card_at_pos(event.x, event.y)
        self.drag_start_x = event.x
        self.drag_start_y = event.y
        self.is_dragging = False

        if idx is not None:
            self.dragged_card_index = idx
            if not (event.state & 0x0004 or event.state & 0x0001):  # No Ctrl or Shift
                self.selected_indices = {idx}
                self.last_selected_index = idx
            else:
                if idx in self.selected_indices:
                    self.selected_indices.remove(idx)
                else:
                    self.selected_indices.add(idx)
            self.render_grid()
        else:
            self.dragged_card_index = None

    def _on_canvas_drag(self, event):
        if self.dragged_card_index is None:
            return

        dist = ((event.x - self.drag_start_x)**2 + (event.y - self.drag_start_y)**2)**0.5
        if dist > 8 and not self.is_dragging:
            self.is_dragging = True

        if self.is_dragging:
            # Highlight target insertion slot
            target_idx = self._get_card_at_pos(event.x, event.y)
            if target_idx is not None and target_idx != self.dragged_card_index:
                self.canvas.delete("drag_indicator")
                x1, y1, x2, y2 = self.card_bounds[target_idx]
                self.canvas.create_line(
                    x1 - 2, y1, x1 - 2, y2,
                    fill="#00ffcc", width=4, tags="drag_indicator"
                )

    def _on_canvas_release(self, event):
        self.canvas.delete("drag_indicator")
        if self.is_dragging and self.dragged_card_index is not None:
            target_idx = self._get_card_at_pos(event.x, event.y)
            if target_idx is not None and target_idx != self.dragged_card_index:
                # Move page in list
                item = self.pages.pop(self.dragged_card_index)
                self.pages.insert(target_idx, item)
                self.selected_indices = {target_idx}
                self.last_selected_index = target_idx
                self.is_modified = True
                self.render_grid()
        self.is_dragging = False
        self.dragged_card_index = None

    def _on_canvas_double_click(self, event):
        """Double clicking a card opens full preview or reader."""
        idx = self._get_card_at_pos(event.x, event.y)
        if idx is not None and idx < len(self.pages):
            self.preview_page(idx)

    def preview_page(self, idx: int):
        """Displays high-resolution preview dialog of the page."""
        page = self.pages[idx]
        preview_win = tk.Toplevel(self)
        preview_win.title(f"Page {idx + 1} Preview - {page.label}")
        preview_win.geometry("700x900")
        preview_win.configure(bg=self.bg_color)

        img = page.get_pil_image()
        # Scale to fit window
        img.thumbnail((680, 850))
        photo = ImageTk.PhotoImage(img)

        lbl = tk.Label(preview_win, image=photo, bg=self.bg_color)
        lbl.image = photo
        lbl.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

    # --- Actions ---

    def set_selected_as_cover(self):
        """Moves the selected page to index 0 (First Page / Cover)."""
        if not self.selected_indices:
            messagebox.showinfo("Select a Page", "Please click on a page card first to set it as cover.")
            return

        idx = min(self.selected_indices)
        if idx == 0:
            messagebox.showinfo("Already Cover", "Page 1 is already the cover.")
            return

        item = self.pages.pop(idx)
        self.pages.insert(0, item)
        self.selected_indices = {0}
        self.last_selected_index = 0
        self.is_modified = True
        self.render_grid()
        self.lbl_status.config(text=f"Page moved to Cover (Page 1) successfully!")

    def move_selected(self, delta: int):
        """Moves selected page left (-1) or right (+1)."""
        if not self.selected_indices:
            return
        idx = min(self.selected_indices)
        new_idx = idx + delta
        if 0 <= new_idx < len(self.pages):
            item = self.pages.pop(idx)
            self.pages.insert(new_idx, item)
            self.selected_indices = {new_idx}
            self.last_selected_index = new_idx
            self.is_modified = True
            self.render_grid()

    def rotate_selected(self):
        """Rotates selected page(s) 90 degrees clockwise."""
        if not self.selected_indices:
            return
        for idx in self.selected_indices:
            if 0 <= idx < len(self.pages):
                self.pages[idx].rotation = (self.pages[idx].rotation + 90) % 360
        self.is_modified = True
        self.render_grid()

    def delete_selected(self):
        """Deletes selected page(s) from book."""
        if not self.selected_indices:
            return
        if len(self.pages) <= 1:
            messagebox.showwarning("Cannot Delete", "The book must contain at least one page.")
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
        """Called when user drags and drops photos from Windows File Explorer onto window."""
        added_count = 0
        insert_at = min(self.selected_indices) + 1 if self.selected_indices else len(self.pages)

        for p_str in file_paths:
            p = Path(p_str)
            if p.is_file():
                ext = p.suffix.lower()
                if ext in SUPPORTED_IMAGE_EXTS:
                    try:
                        with Image.open(p) as im:
                            w, h = im.size
                            im.thumbnail((self.THUMB_WIDTH, self.THUMB_HEIGHT))
                            thumb = im.copy()
                        item = PageItem(source_type="image_file", source_data=p, label=p.name)
                        item.width, item.height = w, h
                        item.thumbnail_image = thumb
                        self.pages.insert(insert_at, item)
                        insert_at += 1
                        added_count += 1
                    except Exception as err:
                        print(f"Error loading dropped image {p}: {err}", file=sys.stderr)
                elif ext == ".pdf" and pdfium:
                    # Import pages from dropped PDF
                    try:
                        doc = pdfium.PdfDocument(str(p))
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
                        doc.close()
                    except Exception as err:
                        print(f"Error loading dropped PDF {p}: {err}", file=sys.stderr)

        if added_count > 0:
            self.is_modified = True
            self.render_grid()
            self.lbl_status.config(text=f"Successfully inserted {added_count} new photo(s) into book!")

    def prompt_add_photos(self):
        """File picker dialog to add photos."""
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

    # --- Photoshop & Clip Studio Integration ---

    def _get_active_page_idx(self) -> int:
        return min(self.selected_indices) if self.selected_indices else 0

    def open_selected_in_photoshop(self):
        """Exports selected page as a PDF and opens directly in Photoshop."""
        if not self.pages:
            return
        idx = self._get_active_page_idx()
        page = self.pages[idx]
        try:
            pdf_path = self._export_page_to_temp_pdf(page, idx + 1)
            opened = dnd_helper.open_pdf_in_photoshop(pdf_path)
            if opened:
                self.lbl_status.config(text=f"Sent Page {idx + 1} to Photoshop as PDF.")
            else:
                messagebox.showinfo("Exported", f"Page {idx + 1} exported to PDF:\n{pdf_path}")
        except Exception as err:
            messagebox.showerror("Photoshop Export Error", str(err))

    def open_selected_in_clip_studio(self):
        """Exports selected page as a PDF and opens directly in Clip Studio Paint."""
        if not self.pages:
            return
        idx = self._get_active_page_idx()
        page = self.pages[idx]
        try:
            pdf_path = self._export_page_to_temp_pdf(page, idx + 1)
            opened = dnd_helper.open_pdf_in_clip_studio(pdf_path)
            if opened:
                self.lbl_status.config(text=f"Sent Page {idx + 1} to Clip Studio Paint.")
        except Exception as err:
            messagebox.showerror("Clip Studio Export Error", str(err))

    def _export_page_to_temp_pdf(self, page: PageItem, page_num: int) -> Path:
        """Helper to create a single-page PDF from PageItem."""
        if page.source_type == "pdf_page" and page.rotation == 0 and pdfium:
            return dnd_helper.export_page_as_single_pdf(page.source_data, page_num, self.book_source.stem)
        else:
            # Need to apply rotation or convert image
            pil_img = page.get_pil_image()
            return dnd_helper.export_page_as_single_pdf(pil_img, page_num, self.book_source.stem)

    # --- Saving & Compiling ---

    def save_pdf(self):
        """Saves or updates the PDF file."""
        if self.book_source.is_file() and self.book_source.suffix.lower() == ".pdf":
            # Direct save or overwrite
            self._compile_to_pdf(self.book_source)
        else:
            self.save_as_pdf()

    def save_as_pdf(self):
        """Prompts for target PDF file path and saves."""
        initial_name = f"{self.book_source.stem} [Updated].pdf"
        out_path = filedialog.asksaveasfilename(
            parent=self,
            title="Save Compiled PDF As...",
            initialfile=initial_name,
            filetypes=[("PDF Document", "*.pdf")],
            defaultextension=".pdf",
        )
        if out_path:
            self._compile_to_pdf(Path(out_path))

    def _compile_to_pdf(self, target_pdf: Path):
        """Compiles current pages in exact order to target PDF."""
        if not self.pages:
            messagebox.showwarning("Empty Book", "No pages to save.")
            return

        self.btn_save.config(state=tk.DISABLED, text="Saving PDF...")
        self.lbl_status.config(text="Compiling pages into PDF...")
        self.update_idletasks()

        def _worker():
            try:
                # Fast direct assembly using pypdfium2 and img2pdf
                new_doc = pdfium.PdfDocument.new() if pdfium else None
                temp_files = []

                if new_doc:
                    # Open original PDF once if pages reference it
                    opened_docs = {}
                    for idx, page in enumerate(self.pages):
                        if page.source_type == "pdf_page" and page.rotation == 0:
                            src_path, orig_idx = page.source_data
                            if src_path not in opened_docs:
                                opened_docs[src_path] = pdfium.PdfDocument(str(src_path))
                            new_doc.import_pages(opened_docs[src_path], [int(orig_idx)])
                        else:
                            # Render image or rotated page and convert via img2pdf
                            img = page.get_pil_image()
                            with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
                                tmp_pdf_path = Path(tmp.name)
                            temp_files.append(tmp_pdf_path)

                            # Save to tmp pdf
                            buf = io.BytesIO() if 'io' in globals() else None
                            if not buf:
                                import io
                                buf = io.BytesIO()
                            img.convert("RGB").save(buf, format="JPEG", quality=95)
                            if img2pdf:
                                pdf_bytes = img2pdf.convert(buf.getvalue())
                                tmp_pdf_path.write_bytes(pdf_bytes)
                            else:
                                img.convert("RGB").save(tmp_pdf_path, "PDF", resolution=300.0)

                            page_doc = pdfium.PdfDocument(str(tmp_pdf_path))
                            new_doc.import_pages(page_doc, [0])
                            page_doc.close()

                    # Close referenced docs
                    for doc in opened_docs.values():
                        doc.close()

                    # Save new doc
                    target_pdf.parent.mkdir(parents=True, exist_ok=True)
                    new_doc.save(str(target_pdf))
                    new_doc.close()

                    # Clean temp files
                    for tmp_p in temp_files:
                        try:
                            tmp_p.unlink(missing_ok=True)
                        except Exception:
                            pass

                def _success():
                    self.btn_save.config(state=tk.NORMAL, text="💾 Save / Compile PDF")
                    self.is_modified = False
                    self.lbl_status.config(text=f"Successfully saved: {target_pdf.name}")
                    messagebox.showinfo("Save Complete", f"PDF successfully compiled and saved to:\n{target_pdf}")
                    if self.on_save_callback:
                        self.on_save_callback(target_pdf)

                self.after(0, _success)

            except Exception as err:
                def _fail():
                    self.btn_save.config(state=tk.NORMAL, text="💾 Save / Compile PDF")
                    messagebox.showerror("Error Saving PDF", str(err))

                self.after(0, _fail)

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
                return  # Cancel close
        self.destroy()
