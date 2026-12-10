#!/usr/bin/env python3
"""
Artbook, Comic & Game Studio - Unified Top-Tabbed Desktop GUI
Provides 1-click top-tab switching across every program in the suite:
1. 📚 PDF Converter       - Scan folders, CBR/CBZ archives & 300 DPI PDF batch library
2. 🌐 Translator          - Windows Native OCR + Google Translate + Local Ollama AI scanlation & live preview
3. 📖 Comic Reader        - Embedded Sumatra-style spread reader with Smooth Upscale 2x & TTS
4. ✏️ Page Editor         - Embedded visual page rearranger, cover/back-cover setter & PDF compiler
5. 🕹️ Game & Steam Ripper - Universal Steam Library Ripper (Music, Artwork, Spritesheets) + Live Gallery Viewer (.ARC, .MBUNDLE, Unity .BUNDLE, .DDS, #EMB)
6. 🧹 Duplicate Cleaner   - Embedded cross-folder duplicate & superseded 300 DPI Recycle Bin cleaner
7. 🧩 Sprite & Art Apps   - Direct bridge to Sprite & Anatomy Studio, Aseprite, Photoshop & Clip Studio
"""

import os
import sys
import time
import json
import re
import queue
import shutil
import subprocess
import threading
import traceback
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog
from PIL import Image, ImageTk

# Allow large foldouts
Image.MAX_IMAGE_PIXELS = None

# Ensure script directory is prioritized in sys.path
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

# Logging configuration
LOGS_DIR = SCRIPT_DIR / "logs"
LOGS_DIR.mkdir(parents=True, exist_ok=True)
ERROR_LOG_PATH = LOGS_DIR / "error.log"
ACTIVITY_LOG_PATH = LOGS_DIR / "activity.log"
SETTINGS_PATH = SCRIPT_DIR / "settings.json"

DEFAULT_SETTINGS = {
    "dark_mode": True,
    "show_log": False,
    "last_dir": "",
    "batch_mode": "separate",
    "quality": 100,
    "dpi": 200,
    "overwrite": False,
    "delete_source": False,
    "delete_orig_pdf": False,
    "output_same": True,
    "preserve_dir_structure": True,
    "custom_output_dir": "",
    "enable_trans": False,
    "trans_mode": "replace",
    "src_lang_idx": 0,
    "dest_lang_idx": 0,
    "engine": "auto",
    "ollama_model": "",
    "dupe_scan_recursive": True,
    "dupe_scan_workspace": True,
    "dupe_include_related": True,
    "dupe_chk_300": True,
    "dupe_chk_arch": True,
    "dupe_chk_fold": False,
    "dupe_chk_exact": True,
    "dupe_to_trash": True,
    "dupe_extra_dirs": [],
}

STATUS_ORDER = {
    "ready": 0,
    "translating...": 1,
    "converting...": 2,
    "already converted": 3,
    "already 300 dpi ✓": 4,
    "already translated": 5,
    "translated & 300 dpi ✓": 6,
    "300 dpi (exists) ✓": 7,
    "done ✓": 8,
    "converted ✓": 9,
    "translated ✓": 10,
    "300 dpi ✓": 11,
    "skipped": 12,
    "error ✗": 13,
    "failed ✗": 14,
}


def parse_size_to_bytes(s: str) -> int:
    """Parses human readable size string like '51.5 MB' into integer bytes."""
    try:
        parts = str(s).strip().split()
        if not parts:
            return 0
        num = float(parts[0].replace(",", ""))
        unit = parts[1].upper() if len(parts) > 1 else ""
        mult = {"B": 1, "KB": 1024, "MB": 1024**2, "GB": 1024**3, "TB": 1024**4}.get(unit, 1)
        return int(num * mult)
    except Exception:
        return 0


def parse_first_num(s: str) -> int:
    """Extracts first numerical integer from string e.g. '45 imgs' -> 45."""
    try:
        m = re.search(r"\d+", str(s))
        return int(m.group()) if m else 0
    except Exception:
        return 0


def get_treeview_sort_key(val, col_type: str):
    """Computes comparison sort key based on column type."""
    s = str(val).strip()
    if col_type == "status":
        lower_s = s.lower()
        order = STATUS_ORDER.get(lower_s, 50)
        return (order, lower_s)
    elif col_type == "num":
        return parse_first_num(s)
    elif col_type == "size":
        return parse_size_to_bytes(s)
    elif col_type == "check":
        return 0 if "[✓]" in s else 1
    else:
        return s.lower()


def setup_treeview_sorting(tree: ttk.Treeview, column_types: dict[str, str]):
    """Hooks click events on treeview column headers to sort ascending / descending."""
    sort_states = {col: False for col in column_types}

    def _do_sort(col, col_type):
        is_reverse = sort_states[col]
        items = [(get_treeview_sort_key(tree.set(k, col), col_type), k) for k in tree.get_children("")]
        items.sort(key=lambda t: t[0], reverse=is_reverse)

        for index, (_, k) in enumerate(items):
            tree.move(k, "", index)

        sort_states[col] = not is_reverse

        for c in tree["columns"]:
            heading_text = tree.heading(c)["text"]
            clean_text = heading_text.replace(" ▲", "").replace(" ▼", "")
            if c == col:
                arrow = " ▼" if is_reverse else " ▲"
                tree.heading(c, text=clean_text + arrow)
            else:
                tree.heading(c, text=clean_text)

    for col_name, c_type in column_types.items():
        tree.heading(col_name, command=lambda c=col_name, t=c_type: _do_sort(c, t))


def log_exception(exc_type, exc_value, exc_traceback):
    """Logs unhandled exceptions to logs/error.log with full traceback and shows alert."""
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc_value, exc_traceback)
        return

    timestamp = time.strftime("[%Y-%m-%d %H:%M:%S]")
    tb_text = "".join(traceback.format_exception(exc_type, exc_value, exc_traceback))
    err_msg = f"{timestamp} UNHANDLED EXCEPTION:\n{tb_text}\n" + ("=" * 70) + "\n"

    try:
        with open(ERROR_LOG_PATH, "a", encoding="utf-8") as f:
            f.write(err_msg)
    except Exception:
        pass

    sys.stderr.write(err_msg)

    try:
        messagebox.showerror(
            "Application Error",
            f"An unexpected error occurred:\n\n{exc_value}\n\nFull details have been saved to:\n{ERROR_LOG_PATH}",
        )
    except Exception:
        pass


def install_exception_hooks():
    """Registers global exception hooks when running the desktop GUI."""
    sys.excepthook = log_exception
    if hasattr(threading, "excepthook"):
        threading.excepthook = lambda args: log_exception(args.exc_type, args.exc_value, args.exc_traceback)


# Import core modules
import folder_to_pdf
import translator
import dnd_helper
import capcom_arc_extractor
import steam_asset_ripper


class PDFConverterApp:
    """Unified Top-Tabbed Artbook, Comic, Translator & Game Asset Studio."""

    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Artbook, Comic & Game Studio — Converter • Translator • Reader • Editor • Ripper")
        self.root.geometry("1260x830")
        self.root.minsize(1020, 680)

        # Message queue for background worker updates
        self.log_queue = queue.Queue()
        self.is_processing = False
        self.cancel_event = threading.Event()

        # Discovered items & tab child instances
        self.discovered_folders: list[Path] = []
        self.discovered_pdfs: list[Path] = []
        self.folder_items_data: list[dict] = []
        self.pdf_items_data: list[dict] = []
        self.trans_queue_data: list[dict] = []

        # Embedded & popout tool instances
        self.embedded_ripper = None
        self.embedded_steam_ripper = None
        self.ripper_sub_notebook = None
        self.ripper_sub_steam = None
        self.ripper_sub_gallery = None
        self.embedded_dupes = None
        self.embedded_reader_panel = None
        self.embedded_editor_panel = None
        self.embedded_editor_panel_right = None
        self.editor_split_active = False
        self.active_dupe_window = None
        self.active_capcom_window = None

        # Translator live preview state
        self.trans_preview_target: Path | None = None
        self.trans_preview_page_idx: int = 0
        self.trans_preview_total_pages: int = 0
        self.trans_orig_pil: Image.Image | None = None
        self.trans_scan_pil: Image.Image | None = None
        self.trans_orig_photo: ImageTk.PhotoImage | None = None
        self.trans_scan_photo: ImageTk.PhotoImage | None = None
        self.trans_view_mode_var = tk.StringVar(value="split")

        # Load persistent settings
        self.settings = self._load_settings()
        self.dark_mode = bool(self.settings.get("dark_mode", True))
        self.show_log = bool(self.settings.get("show_log", False))

        # Current workspace (smart detect: respect saved setting, or parent if in converter folder)
        saved_dir = self.settings.get("last_dir", "").strip()
        if saved_dir and Path(saved_dir).exists() and Path(saved_dir).is_dir():
            self.current_dir = Path(saved_dir)
        else:
            cwd = Path.cwd()
            parent = cwd.parent
            if cwd.name.startswith("0. Artbook") and parent.exists():
                self.current_dir = parent
            elif cwd != parent and not folder_to_pdf.find_image_folders(cwd, recursive=False) and not folder_to_pdf.find_pdf_files(cwd, recursive=False):
                if folder_to_pdf.find_image_folders(parent, recursive=False) or folder_to_pdf.find_pdf_files(parent, recursive=False):
                    self.current_dir = parent
                else:
                    self.current_dir = cwd
            else:
                self.current_dir = cwd

        self._setup_styles()
        self._build_ui()
        self.apply_theme(self.dark_mode)
        self._start_log_consumer()

        # Enable dragging photos/PDFs/game archives from Explorer directly into the window
        dnd_helper.register_drop_target(self.root, self._on_main_window_files_dropped)

        # Save settings when window closes
        self.root.protocol("WM_DELETE_WINDOW", self._on_app_close)

        # Initial automatic scan + non-blocking translator diagnostics check
        self.root.after(180, self.scan_books)
        self.root.after(350, self.refresh_translator_diagnostics_async)

    def _load_settings(self) -> dict:
        s = dict(DEFAULT_SETTINGS)
        if SETTINGS_PATH.exists():
            try:
                with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                    if isinstance(saved, dict):
                        s.update(saved)
            except Exception:
                pass
        return s

    def _save_settings(self):
        try:
            self.settings["dark_mode"] = self.dark_mode
            self.settings["show_log"] = self.show_log
            self.settings["last_dir"] = str(self.current_dir)
            if hasattr(self, "batch_mode_var"):
                self.settings["batch_mode"] = self.batch_mode_var.get()
            if hasattr(self, "quality_var"):
                self.settings["quality"] = self.quality_var.get()
            if hasattr(self, "dpi_var"):
                self.settings["dpi"] = self.dpi_var.get()
            if hasattr(self, "overwrite_var"):
                self.settings["overwrite"] = self.overwrite_var.get()
            if hasattr(self, "delete_source_var"):
                self.settings["delete_source"] = self.delete_source_var.get()
            if hasattr(self, "delete_orig_pdf_var"):
                self.settings["delete_orig_pdf"] = self.delete_orig_pdf_var.get()
            if hasattr(self, "output_same_var"):
                self.settings["output_same"] = self.output_same_var.get()
            if hasattr(self, "preserve_dir_var"):
                self.settings["preserve_dir_structure"] = self.preserve_dir_var.get()
            if hasattr(self, "custom_output_entry"):
                self.settings["custom_output_dir"] = self.custom_output_entry.get().strip()
            if hasattr(self, "enable_trans_var"):
                self.settings["enable_trans"] = self.enable_trans_var.get()
            if hasattr(self, "trans_mode_var"):
                self.settings["trans_mode"] = self.trans_mode_var.get()
            if hasattr(self, "src_lang_cb"):
                self.settings["src_lang_idx"] = max(0, self.src_lang_cb.current())
            if hasattr(self, "dest_lang_cb"):
                self.settings["dest_lang_idx"] = max(0, self.dest_lang_cb.current())
            if hasattr(self, "engine_var"):
                self.settings["engine"] = self.engine_var.get()
            if hasattr(self, "ollama_model_var"):
                self.settings["ollama_model"] = self.ollama_model_var.get().strip()

            with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
                json.dump(self.settings, f, indent=2)
        except Exception:
            pass

    def _on_app_close(self):
        self._save_settings()
        if self.embedded_reader_panel is not None:
            try:
                self.embedded_reader_panel._on_close()
            except Exception:
                pass
        self.root.destroy()

    def _setup_styles(self):
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass

    def apply_theme(self, dark: bool):
        """Applies cohesive Dark or Light theme across the top-tab bar and all embedded panels."""
        self.dark_mode = dark
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass

        if dark:
            bg_root = "#181a1f"
            card_bg = "#21252b"
            elevated_bg = "#2c313a"
            border_col = "#3a404c"
            text_fg = "#f3f4f6"
            text_dim = "#9ca3af"
            accent_blue = "#38bdf8"
            accent_tab = "#0284c7"
            accent_green = "#34d399"
            select_bg = "#075985"
            canvas_bg = "#121417"

            self.root.configure(bg=bg_root)
            style.configure(".", background=bg_root, foreground=text_fg, font=("Segoe UI", 9))
            style.configure("TFrame", background=bg_root)
            style.configure("Card.TFrame", background=card_bg)
            style.configure("HeaderBar.TFrame", background=card_bg)
            style.configure("TLabelframe", background=card_bg, foreground=text_fg, bordercolor=border_col)
            style.configure("TLabelframe.Label", background=card_bg, foreground=accent_blue, font=("Segoe UI", 9, "bold"))
            style.configure("TLabel", background=card_bg, foreground=text_fg)
            style.configure("Root.TLabel", background=bg_root, foreground=text_fg)
            style.configure("Dim.TLabel", background=card_bg, foreground=text_dim, font=("Segoe UI", 8))
            style.configure("AppTitle.TLabel", background=card_bg, foreground="#ffffff", font=("Segoe UI", 11, "bold"))
            style.configure("Header.TLabel", background=card_bg, foreground="#ffffff", font=("Segoe UI", 11, "bold"))
            style.configure("SubHeader.TLabel", background=card_bg, foreground=accent_blue, font=("Segoe UI", 9, "bold"))
            style.configure("BadgeOk.TLabel", background="#064e3b", foreground="#6ee7b7", font=("Segoe UI", 8, "bold"), padding=[6, 2])
            style.configure("BadgeWarn.TLabel", background="#78350f", foreground="#fde68a", font=("Segoe UI", 8, "bold"), padding=[6, 2])
            style.configure("ProgressTitle.TLabel", background=card_bg, foreground=accent_blue, font=("Segoe UI", 8, "bold"))
            style.configure("ProgressText.TLabel", background=card_bg, foreground=text_fg, font=("Segoe UI", 8))
            style.configure("ProgressPercent.TLabel", background=card_bg, foreground=accent_green, font=("Segoe UI", 8, "bold"))

            style.configure("TButton", background=elevated_bg, foreground=text_fg, bordercolor=border_col, padding=[8, 4])
            style.map("TButton", background=[("active", "#3b4252"), ("pressed", select_bg)])
            style.configure("Primary.TButton", background=accent_tab, foreground="#ffffff", font=("Segoe UI", 9, "bold"), padding=[10, 5])
            style.map("Primary.TButton", background=[("active", "#0369a1"), ("pressed", "#075985")])
            style.configure("Action.TButton", background="#334155", foreground="#ffffff", font=("Segoe UI", 9, "bold"), padding=[8, 4])
            style.map("Action.TButton", background=[("active", "#475569"), ("pressed", "#1e293b")])
            style.configure("Danger.TButton", background="#7f1d1d", foreground="#fecaca", font=("Segoe UI", 9, "bold"), padding=[8, 4])
            style.map("Danger.TButton", background=[("active", "#991b1b")])

            # Top-Level Program Switcher Tabs (Prominent Pills)
            style.configure("Program.TNotebook", background=bg_root, bordercolor=border_col, tabmargins=[2, 4, 2, 0])
            style.configure("Program.TNotebook.Tab", background=elevated_bg, foreground=text_dim, font=("Segoe UI", 10, "bold"), padding=[14, 7])
            style.map(
                "Program.TNotebook.Tab",
                background=[("selected", accent_tab), ("active", "#3b4252")],
                foreground=[("selected", "#ffffff"), ("active", "#ffffff")],
            )

            # Inner Sub-Notebooks
            style.configure("TNotebook", background=bg_root, bordercolor=border_col)
            style.configure("TNotebook.Tab", background=elevated_bg, foreground=text_dim, font=("Segoe UI", 9, "bold"), padding=[10, 4])
            style.map(
                "TNotebook.Tab",
                background=[("selected", card_bg), ("active", "#3b4252")],
                foreground=[("selected", text_fg), ("active", "#ffffff")],
            )

            style.configure("Treeview", background="#1c1f26", foreground=text_fg, fieldbackground="#1c1f26", bordercolor=border_col, rowheight=25)
            style.map("Treeview", background=[("selected", select_bg)], foreground=[("selected", "#ffffff")])
            style.configure("Treeview.Heading", background=elevated_bg, foreground="#ffffff", bordercolor=border_col, font=("Segoe UI", 9, "bold"))
            style.map("Treeview.Heading", background=[("active", "#3b4252")])

            style.configure("TRadiobutton", background=card_bg, foreground=text_fg)
            style.map("TRadiobutton", background=[("active", card_bg)])
            style.configure("TCheckbutton", background=card_bg, foreground=text_fg)
            style.map("TCheckbutton", background=[("active", card_bg)])
            style.configure("TEntry", fieldbackground=elevated_bg, foreground=text_fg, insertcolor=text_fg)
            style.configure("TCombobox", fieldbackground=elevated_bg, foreground=text_fg, background=elevated_bg)
            style.map("TCombobox", fieldbackground=[("readonly", elevated_bg)], foreground=[("readonly", text_fg)])
            style.configure("TProgressbar", troughcolor=elevated_bg, background=accent_blue)

            if hasattr(self, "log_text"):
                self.log_text.configure(bg="#111317", fg="#d4d4d4", insertbackground="#ffffff")
            if hasattr(self, "trans_text_box"):
                self.trans_text_box.configure(bg="#111317", fg="#e5e7eb", insertbackground="#ffffff")
            if hasattr(self, "trans_preview_canvas"):
                self.trans_preview_canvas.configure(bg=canvas_bg)
            if hasattr(self, "theme_btn"):
                self.theme_btn.configure(text="☀️ Light")
        else:
            bg_root = "#eef2f6"
            card_bg = "#ffffff"
            elevated_bg = "#e2e8f0"
            border_col = "#cbd5e1"
            text_fg = "#0f172a"
            text_dim = "#475569"
            select_bg = "#0284c7"
            canvas_bg = "#dde3ea"

            self.root.configure(bg=bg_root)
            style.configure(".", background=bg_root, foreground=text_fg, font=("Segoe UI", 9))
            style.configure("TFrame", background=bg_root)
            style.configure("Card.TFrame", background=card_bg)
            style.configure("HeaderBar.TFrame", background=card_bg)
            style.configure("TLabelframe", background=card_bg, foreground=text_fg, bordercolor=border_col)
            style.configure("TLabelframe.Label", background=card_bg, foreground="#0369a1", font=("Segoe UI", 9, "bold"))
            style.configure("TLabel", background=card_bg, foreground=text_fg)
            style.configure("Root.TLabel", background=bg_root, foreground=text_fg)
            style.configure("Dim.TLabel", background=card_bg, foreground=text_dim, font=("Segoe UI", 8))
            style.configure("AppTitle.TLabel", background=card_bg, foreground="#0f172a", font=("Segoe UI", 11, "bold"))
            style.configure("Header.TLabel", background=card_bg, foreground="#0f172a", font=("Segoe UI", 11, "bold"))
            style.configure("SubHeader.TLabel", background=card_bg, foreground="#0369a1", font=("Segoe UI", 9, "bold"))
            style.configure("BadgeOk.TLabel", background="#d1fae5", foreground="#065f46", font=("Segoe UI", 8, "bold"), padding=[6, 2])
            style.configure("BadgeWarn.TLabel", background="#fef3c7", foreground="#92400e", font=("Segoe UI", 8, "bold"), padding=[6, 2])
            style.configure("ProgressTitle.TLabel", background=card_bg, foreground="#0369a1", font=("Segoe UI", 8, "bold"))
            style.configure("ProgressText.TLabel", background=card_bg, foreground=text_fg, font=("Segoe UI", 8))
            style.configure("ProgressPercent.TLabel", background=card_bg, foreground="#059669", font=("Segoe UI", 8, "bold"))

            style.configure("TButton", background="#f1f5f9", foreground=text_fg, bordercolor=border_col, padding=[8, 4])
            style.map("TButton", background=[("active", "#e2e8f0"), ("pressed", "#cbd5e1")])
            style.configure("Primary.TButton", background="#0284c7", foreground="#ffffff", font=("Segoe UI", 9, "bold"), padding=[10, 5])
            style.map("Primary.TButton", background=[("active", "#0369a1"), ("pressed", "#075985")])
            style.configure("Action.TButton", background="#e2e8f0", foreground="#0f172a", font=("Segoe UI", 9, "bold"), padding=[8, 4])
            style.map("Action.TButton", background=[("active", "#cbd5e1"), ("pressed", "#94a3b8")])
            style.configure("Danger.TButton", background="#fee2e2", foreground="#b91c1c", font=("Segoe UI", 9, "bold"), padding=[8, 4])
            style.map("Danger.TButton", background=[("active", "#fecaca")])

            style.configure("Program.TNotebook", background=bg_root, bordercolor=border_col, tabmargins=[2, 4, 2, 0])
            style.configure("Program.TNotebook.Tab", background="#dbe3ec", foreground="#334155", font=("Segoe UI", 10, "bold"), padding=[14, 7])
            style.map(
                "Program.TNotebook.Tab",
                background=[("selected", "#0284c7"), ("active", "#cbd5e1")],
                foreground=[("selected", "#ffffff"), ("active", "#0f172a")],
            )

            style.configure("TNotebook", background=bg_root, bordercolor=border_col)
            style.configure("TNotebook.Tab", background=elevated_bg, foreground="#475569", font=("Segoe UI", 9, "bold"), padding=[10, 4])
            style.map(
                "TNotebook.Tab",
                background=[("selected", "#ffffff"), ("active", "#f1f5f9")],
                foreground=[("selected", text_fg), ("active", "#000000")],
            )

            style.configure("Treeview", background="#ffffff", foreground="#0f172a", fieldbackground="#ffffff", bordercolor=border_col, rowheight=25)
            style.map("Treeview", background=[("selected", select_bg)], foreground=[("selected", "#ffffff")])
            style.configure("Treeview.Heading", background=elevated_bg, foreground="#0f172a", bordercolor=border_col, font=("Segoe UI", 9, "bold"))
            style.map("Treeview.Heading", background=[("active", "#cbd5e1")])

            style.configure("TRadiobutton", background=card_bg, foreground=text_fg)
            style.map("TRadiobutton", background=[("active", card_bg)])
            style.configure("TCheckbutton", background=card_bg, foreground=text_fg)
            style.map("TCheckbutton", background=[("active", card_bg)])
            style.configure("TEntry", fieldbackground="#ffffff", foreground="#000000", insertcolor="#000000")
            style.configure("TCombobox", fieldbackground="#ffffff", foreground="#000000", background="#ffffff")
            style.map("TCombobox", fieldbackground=[("readonly", "#ffffff")], foreground=[("readonly", "#000000")])
            style.configure("TProgressbar", troughcolor=elevated_bg, background="#0284c7")

            if hasattr(self, "log_text"):
                self.log_text.configure(bg="#1e293b", fg="#f1f5f9", insertbackground="#ffffff")
            if hasattr(self, "trans_text_box"):
                self.trans_text_box.configure(bg="#f8fafc", fg="#0f172a", insertbackground="#0f172a")
            if hasattr(self, "trans_preview_canvas"):
                self.trans_preview_canvas.configure(bg=canvas_bg)
            if hasattr(self, "theme_btn"):
                self.theme_btn.configure(text="🌙 Dark")

        # Propagate theme to embedded and floating tools
        for child in (
            self.embedded_steam_ripper,
            self.embedded_ripper,
            self.embedded_dupes,
            self.active_dupe_window,
            self.active_capcom_window,
        ):
            if child and hasattr(child, "apply_theme"):
                try:
                    child.apply_theme(dark)
                except Exception:
                    pass
        if hasattr(self, "trans_preview_canvas"):
            self._redraw_translator_preview_canvas()

    def toggle_theme(self):
        self.apply_theme(not self.dark_mode)
        self._save_settings()
        self.log(f"Theme switched to {'Dark Mode 🌙' if self.dark_mode else 'Light Mode ☀️'}.")

    def toggle_log_drawer(self):
        self.show_log = not self.show_log
        if self.show_log:
            self.log_frame.pack(fill=tk.X, pady=(6, 0))
            self.log_toggle_btn.configure(text="📋 Hide Log")
        else:
            self.log_frame.pack_forget()
            self.log_toggle_btn.configure(text="📋 Activity Log")
        self._save_settings()

    # ==========================================================================
    # MASTER TOP-TABBED UI LAYOUT
    # ==========================================================================

    def _build_ui(self):
        main_frame = ttk.Frame(self.root, padding="8")
        main_frame.pack(fill=tk.BOTH, expand=True)

        # ------------------------------------------------------------------
        # 1. SLEEK 1-ROW GLOBAL WORKSPACE HEADER
        # ------------------------------------------------------------------
        header_card = ttk.Frame(main_frame, style="HeaderBar.TFrame", padding=(10, 7))
        header_card.pack(fill=tk.X, pady=(0, 6))

        ttk.Label(header_card, text="📚 Artbook & Comic Studio", style="AppTitle.TLabel").pack(side=tk.LEFT, padx=(0, 12))
        ttk.Label(header_card, text="Workspace:").pack(side=tk.LEFT, padx=(0, 4))

        self.dir_entry = ttk.Entry(header_card)
        self.dir_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))
        self.dir_entry.insert(0, str(self.current_dir))
        self.dir_entry.bind("<Return>", lambda _e: self.scan_books())

        ttk.Button(header_card, text="Browse...", command=self.browse_directory).pack(side=tk.LEFT, padx=2)
        ttk.Button(header_card, text="🔍 Rescan Library", style="Action.TButton", command=self.scan_books).pack(side=tk.LEFT, padx=3)
        ttk.Button(header_card, text="📂 Explorer", command=self.open_output_folder).pack(side=tk.LEFT, padx=2)

        self.theme_btn = ttk.Button(
            header_card,
            text="☀️ Light" if self.dark_mode else "🌙 Dark",
            command=self.toggle_theme,
        )
        self.theme_btn.pack(side=tk.RIGHT, padx=(4, 0))

        self.log_toggle_btn = ttk.Button(
            header_card,
            text="📋 Hide Log" if self.show_log else "📋 Activity Log",
            command=self.toggle_log_drawer,
        )
        self.log_toggle_btn.pack(side=tk.RIGHT, padx=3)

        # ------------------------------------------------------------------
        # 2. TOP-LEVEL PROGRAM SWITCHER TABS
        # ------------------------------------------------------------------
        self.program_notebook = ttk.Notebook(main_frame, style="Program.TNotebook")
        self.program_notebook.pack(fill=tk.BOTH, expand=True, pady=(0, 6))

        self.tab_converter = ttk.Frame(self.program_notebook, padding="6")
        self.tab_translator = ttk.Frame(self.program_notebook, padding="6")
        self.tab_reader = ttk.Frame(self.program_notebook, padding="6")
        self.tab_editor = ttk.Frame(self.program_notebook, padding="6")
        self.tab_ripper = ttk.Frame(self.program_notebook, padding="2")
        self.tab_dupes = ttk.Frame(self.program_notebook, padding="2")
        self.tab_creative = ttk.Frame(self.program_notebook, padding="10")

        self.program_notebook.add(self.tab_converter, text=" 📚 PDF Converter ")
        self.program_notebook.add(self.tab_translator, text=" 🌐 Translator ")
        self.program_notebook.add(self.tab_reader, text=" 📖 Comic Reader ")
        self.program_notebook.add(self.tab_editor, text=" ✏️ Page Editor ")
        self.program_notebook.add(self.tab_ripper, text=" 🕹️ Game & Steam Ripper ")
        self.program_notebook.add(self.tab_dupes, text=" 🧹 Duplicate Cleaner ")
        self.program_notebook.add(self.tab_creative, text=" 🧩 Sprite & Art Apps ")

        self._build_converter_program_tab()
        self._build_translator_program_tab()
        self._build_reader_program_tab()
        self._build_editor_program_tab()
        self._build_creative_apps_tab()

        self.program_notebook.bind("<<NotebookTabChanged>>", self._on_program_tab_changed)

        # ------------------------------------------------------------------
        # 3. COMPACT SHARED PROGRESS & COLLAPSIBLE ACTIVITY LOG FOOTER
        # ------------------------------------------------------------------
        footer_card = ttk.Frame(main_frame, style="HeaderBar.TFrame", padding=(10, 6))
        footer_card.pack(fill=tk.X)

        prog_strip = ttk.Frame(footer_card, style="HeaderBar.TFrame")
        prog_strip.pack(fill=tk.X)

        # Left half: Current Item progress
        cur_box = ttk.Frame(prog_strip, style="HeaderBar.TFrame")
        cur_box.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 12))
        cur_top = ttk.Frame(cur_box, style="HeaderBar.TFrame")
        cur_top.pack(fill=tk.X)
        ttk.Label(cur_top, text="Current:", style="ProgressTitle.TLabel").pack(side=tk.LEFT)
        self.current_book_lbl = ttk.Label(cur_top, text="Idle — Ready", style="ProgressText.TLabel")
        self.current_book_lbl.pack(side=tk.LEFT, padx=(5, 0))
        self.current_percent_lbl = ttk.Label(cur_top, text="0%", style="ProgressPercent.TLabel")
        self.current_percent_lbl.pack(side=tk.RIGHT)
        self.current_progress_bar = ttk.Progressbar(cur_box, orient=tk.HORIZONTAL, mode="determinate")
        self.current_progress_bar.pack(fill=tk.X, pady=(2, 0))

        # Right half: Overall Batch progress
        ovr_box = ttk.Frame(prog_strip, style="HeaderBar.TFrame")
        ovr_box.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 10))
        ovr_top = ttk.Frame(ovr_box, style="HeaderBar.TFrame")
        ovr_top.pack(fill=tk.X)
        ttk.Label(ovr_top, text="Batch:", style="ProgressTitle.TLabel").pack(side=tk.LEFT)
        self.overall_book_lbl = ttk.Label(ovr_top, text="0 / 0 completed", style="ProgressText.TLabel")
        self.overall_book_lbl.pack(side=tk.LEFT, padx=(5, 0))
        self.overall_percent_lbl = ttk.Label(ovr_top, text="0%", style="ProgressPercent.TLabel")
        self.overall_percent_lbl.pack(side=tk.RIGHT)
        self.overall_progress_bar = ttk.Progressbar(ovr_box, orient=tk.HORIZONTAL, mode="determinate")
        self.overall_progress_bar.pack(fill=tk.X, pady=(2, 0))

        self.cancel_btn = ttk.Button(
            prog_strip,
            text="⏹ Stop",
            style="Danger.TButton",
            state=tk.DISABLED,
            command=self.cancel_processing,
        )
        self.cancel_btn.pack(side=tk.RIGHT)

        # Collapsible Activity Log Drawer
        self.log_frame = ttk.LabelFrame(main_frame, text=" Activity Log ", padding="4")
        self.log_text = tk.Text(self.log_frame, height=5, wrap=tk.WORD, font=("Consolas", 9), bg="#111317", fg="#d4d4d4")
        log_scroll = ttk.Scrollbar(self.log_frame, orient=tk.VERTICAL, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=log_scroll.set)
        self.log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        log_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        if self.show_log:
            self.log_frame.pack(fill=tk.X, pady=(6, 0))

        self.log("Studio ready. Use the top tabs to switch between Converter, Translator, Reader, Editor, Ripper, Duplicate Cleaner, and Art Apps.")

    # ==========================================================================
    # TAB 1: 📚 PDF CONVERTER & LIBRARY
    # ==========================================================================

    def _build_converter_program_tab(self):
        paned = ttk.PanedWindow(self.tab_converter, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True)

        # Left: Sub-notebook for Scan Folders/Archives vs Existing PDFs
        self.left_notebook = ttk.Notebook(paned)
        paned.add(self.left_notebook, weight=3)

        # --- Sub-tab A: Image Folders & Comic Archives ---
        folder_tab = ttk.Frame(self.left_notebook, style="Card.TFrame", padding="6")
        self.left_notebook.add(folder_tab, text=" 📁 Scan Folders & Comic Archives (CBR/CBZ) ")

        f_filter = ttk.Frame(folder_tab, style="Card.TFrame")
        f_filter.pack(fill=tk.X, pady=(0, 5))
        ttk.Label(f_filter, text="Subfolder:").pack(side=tk.LEFT, padx=(0, 4))
        self.folder_dir_filter_var = tk.StringVar(value="All Directories")
        self.folder_dir_filter_cb = ttk.Combobox(f_filter, textvariable=self.folder_dir_filter_var, state="readonly", width=28)
        self.folder_dir_filter_cb.pack(side=tk.LEFT, padx=(0, 4))
        self.folder_dir_filter_cb.bind("<<ComboboxSelected>>", lambda _e: self._apply_folder_filter())
        ttk.Button(f_filter, text="Reset", command=self._clear_folder_filter).pack(side=tk.LEFT, padx=2)
        ttk.Button(f_filter, text="☑ Select Shown", command=self._select_all_in_folder_dir).pack(side=tk.LEFT, padx=2)
        ttk.Button(f_filter, text="📁 Move...", command=self.move_selected_to_subfolder).pack(side=tk.LEFT, padx=2)
        self.folder_count_lbl = ttk.Label(f_filter, text="0 items", style="Dim.TLabel")
        self.folder_count_lbl.pack(side=tk.RIGHT, padx=4)

        f_tree_wrap = ttk.Frame(folder_tab, style="Card.TFrame")
        f_tree_wrap.pack(fill=tk.BOTH, expand=True)
        columns_f = ("name", "dir", "images", "status")
        self.folder_tree = ttk.Treeview(f_tree_wrap, columns=columns_f, show="headings", selectmode="extended")
        self.folder_tree.heading("name", text="Folder / Comic Archive Title")
        self.folder_tree.heading("dir", text="Directory / Subfolder")
        self.folder_tree.heading("images", text="Content")
        self.folder_tree.heading("status", text="Status")
        self.folder_tree.column("name", width=280)
        self.folder_tree.column("dir", width=165)
        self.folder_tree.column("images", width=85, anchor=tk.CENTER)
        self.folder_tree.column("status", width=115, anchor=tk.CENTER)
        scroll_f = ttk.Scrollbar(f_tree_wrap, orient=tk.VERTICAL, command=self.folder_tree.yview)
        self.folder_tree.configure(yscrollcommand=scroll_f.set)
        self.folder_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll_f.pack(side=tk.RIGHT, fill=tk.Y)
        setup_treeview_sorting(self.folder_tree, {"name": "str", "dir": "str", "images": "num", "status": "status"})

        f_bar = ttk.Frame(folder_tab, style="Card.TFrame")
        f_bar.pack(fill=tk.X, pady=(6, 0))
        ttk.Button(f_bar, text="Select All", command=lambda: self.folder_tree.selection_set(self.folder_tree.get_children())).pack(side=tk.LEFT, padx=2)
        ttk.Button(f_bar, text="Deselect", command=lambda: self.folder_tree.selection_remove(self.folder_tree.get_children())).pack(side=tk.LEFT, padx=2)
        ttk.Button(f_bar, text="📖 Read", command=self.open_selected_folder_in_reader).pack(side=tk.LEFT, padx=3)
        ttk.Button(f_bar, text="✏️ Edit Pages", command=self.open_selected_folder_in_editor).pack(side=tk.LEFT, padx=2)
        ttk.Button(f_bar, text="🌐 Send to Translator", command=self.send_selected_folders_to_translator).pack(side=tk.LEFT, padx=2)
        ttk.Button(f_bar, text="🗑 Recycle Bin", command=self.delete_selected_folders).pack(side=tk.RIGHT, padx=2)

        self.folder_tree.bind("<Double-Button-1>", lambda _e: self.open_selected_folder_in_reader())
        self.folder_tree.bind("<Button-3>", self._show_folder_context_menu)

        # --- Sub-tab B: Existing PDF Files ---
        pdf_tab_view = ttk.Frame(self.left_notebook, style="Card.TFrame", padding="6")
        self.left_notebook.add(pdf_tab_view, text=" 📄 Existing PDFs (300 DPI & Library) ")

        p_filter = ttk.Frame(pdf_tab_view, style="Card.TFrame")
        p_filter.pack(fill=tk.X, pady=(0, 5))
        ttk.Label(p_filter, text="Subfolder:").pack(side=tk.LEFT, padx=(0, 4))
        self.pdf_dir_filter_var = tk.StringVar(value="All Directories")
        self.pdf_dir_filter_cb = ttk.Combobox(p_filter, textvariable=self.pdf_dir_filter_var, state="readonly", width=28)
        self.pdf_dir_filter_cb.pack(side=tk.LEFT, padx=(0, 4))
        self.pdf_dir_filter_cb.bind("<<ComboboxSelected>>", lambda _e: self._apply_pdf_filter())
        ttk.Button(p_filter, text="Reset", command=self._clear_pdf_filter).pack(side=tk.LEFT, padx=2)
        ttk.Button(p_filter, text="☑ Select Shown", command=self._select_all_in_pdf_dir).pack(side=tk.LEFT, padx=2)
        ttk.Button(p_filter, text="➕ Add PDF(s)...", command=self.add_custom_pdfs).pack(side=tk.LEFT, padx=2)
        self.pdf_count_lbl = ttk.Label(p_filter, text="0 PDFs", style="Dim.TLabel")
        self.pdf_count_lbl.pack(side=tk.RIGHT, padx=4)

        p_tree_wrap = ttk.Frame(pdf_tab_view, style="Card.TFrame")
        p_tree_wrap.pack(fill=tk.BOTH, expand=True)
        columns_p = ("name", "dir", "pages", "status")
        self.pdf_tree = ttk.Treeview(p_tree_wrap, columns=columns_p, show="headings", selectmode="extended")
        self.pdf_tree.heading("name", text="PDF Document Title")
        self.pdf_tree.heading("dir", text="Directory / Subfolder")
        self.pdf_tree.heading("pages", text="Pages")
        self.pdf_tree.heading("status", text="Status")
        self.pdf_tree.column("name", width=280)
        self.pdf_tree.column("dir", width=165)
        self.pdf_tree.column("pages", width=70, anchor=tk.CENTER)
        self.pdf_tree.column("status", width=125, anchor=tk.CENTER)
        scroll_p = ttk.Scrollbar(p_tree_wrap, orient=tk.VERTICAL, command=self.pdf_tree.yview)
        self.pdf_tree.configure(yscrollcommand=scroll_p.set)
        self.pdf_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll_p.pack(side=tk.RIGHT, fill=tk.Y)
        setup_treeview_sorting(self.pdf_tree, {"name": "str", "dir": "str", "pages": "num", "status": "status"})

        p_bar = ttk.Frame(pdf_tab_view, style="Card.TFrame")
        p_bar.pack(fill=tk.X, pady=(6, 0))
        ttk.Button(p_bar, text="Select All", command=lambda: self.pdf_tree.selection_set(self.pdf_tree.get_children())).pack(side=tk.LEFT, padx=2)
        ttk.Button(p_bar, text="Deselect", command=lambda: self.pdf_tree.selection_remove(self.pdf_tree.get_children())).pack(side=tk.LEFT, padx=2)
        ttk.Button(p_bar, text="📖 Read", command=self.open_selected_pdf_in_reader).pack(side=tk.LEFT, padx=3)
        ttk.Button(p_bar, text="✏️ Edit Pages", command=self.open_selected_pdf_in_editor).pack(side=tk.LEFT, padx=2)
        ttk.Button(p_bar, text="🌐 Send to Translator", command=self.send_selected_pdfs_to_translator).pack(side=tk.LEFT, padx=2)
        ttk.Button(p_bar, text="🗑 Recycle Bin", command=self.delete_selected_pdfs).pack(side=tk.RIGHT, padx=2)

        self.pdf_tree.bind("<Double-Button-1>", lambda _e: self.open_selected_pdf_in_reader())
        self.pdf_tree.bind("<Button-3>", self._show_pdf_context_menu)
        self.left_notebook.bind("<<NotebookTabChanged>>", self._on_notebook_tab_changed)

        # Right: Clean Conversion & Output Settings Card
        right_panel = ttk.LabelFrame(paned, text=" PDF Compilation & Output Settings ", padding="12")
        paned.add(right_panel, weight=2)

        ttk.Label(right_panel, text="Batch Compilation Mode:", style="SubHeader.TLabel").pack(anchor=tk.W, pady=(0, 3))
        self.batch_mode_var = tk.StringVar(value=self.settings.get("batch_mode", "separate"))
        ttk.Radiobutton(
            right_panel,
            text="Separate PDFs (1 PDF per folder / archive)",
            variable=self.batch_mode_var,
            value="separate",
            command=self._update_action_button_text,
        ).pack(anchor=tk.W)
        ttk.Radiobutton(
            right_panel,
            text="Combine into 1 Master PDF (Merge selected folders)",
            variable=self.batch_mode_var,
            value="combine",
            command=self._update_action_button_text,
        ).pack(anchor=tk.W, pady=(0, 8))

        ttk.Label(right_panel, text="Image Stream Quality:", style="SubHeader.TLabel").pack(anchor=tk.W, pady=(2, 3))
        self.quality_var = tk.IntVar(value=self.settings.get("quality", 100))
        ttk.Radiobutton(right_panel, text="100% Maximum Clarity (Lossless img2pdf stream)", variable=self.quality_var, value=100).pack(anchor=tk.W)
        ttk.Radiobutton(right_panel, text="95% High Quality (Archival Compressed)", variable=self.quality_var, value=95).pack(anchor=tk.W)
        ttk.Radiobutton(right_panel, text="85% Compact File Size", variable=self.quality_var, value=85).pack(anchor=tk.W, pady=(0, 8))

        ttk.Label(right_panel, text="Output Destination:", style="SubHeader.TLabel").pack(anchor=tk.W, pady=(2, 3))
        self.output_same_var = tk.BooleanVar(value=self.settings.get("output_same", True))
        ttk.Radiobutton(right_panel, text="Save alongside source book (Default)", variable=self.output_same_var, value=True, command=self._toggle_output_entry).pack(anchor=tk.W)
        ttk.Radiobutton(right_panel, text="Custom output folder:", variable=self.output_same_var, value=False, command=self._toggle_output_entry).pack(anchor=tk.W)

        out_box = ttk.Frame(right_panel, style="Card.TFrame")
        out_box.pack(fill=tk.X, pady=(3, 2))
        self.custom_output_entry = ttk.Entry(out_box)
        saved_custom_out = self.settings.get("custom_output_dir", "").strip()
        if saved_custom_out:
            anchor = Path(saved_custom_out).anchor
            if not anchor or Path(anchor).exists():
                self.custom_output_entry.insert(0, saved_custom_out)
            else:
                self.output_same_var.set(True)
        self.custom_output_btn = ttk.Button(out_box, text="...", width=3, command=self.browse_output_directory)
        self.custom_output_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        self.custom_output_btn.pack(side=tk.LEFT)

        self.preserve_dir_var = tk.BooleanVar(value=self.settings.get("preserve_dir_structure", True))
        self.preserve_dir_cb = ttk.Checkbutton(
            right_panel,
            text="Preserve subfolder hierarchy in custom output",
            variable=self.preserve_dir_var,
        )
        self.preserve_dir_cb.pack(anchor=tk.W, pady=(2, 8))
        self._toggle_output_entry()

        ttk.Label(right_panel, text="Safety & Optional Post-Cleanup:", style="SubHeader.TLabel").pack(anchor=tk.W, pady=(2, 3))
        self.overwrite_var = tk.BooleanVar(value=self.settings.get("overwrite", False))
        ttk.Checkbutton(right_panel, text="Overwrite existing destination PDFs", variable=self.overwrite_var).pack(anchor=tk.W)

        self.delete_source_var = tk.BooleanVar(value=self.settings.get("delete_source", False))
        ttk.Checkbutton(
            right_panel,
            text="Delete source folder after verified PDF (Opt-in)",
            variable=self.delete_source_var,
            command=self._on_toggle_delete_source,
        ).pack(anchor=tk.W)

        self.delete_orig_pdf_var = tk.BooleanVar(value=self.settings.get("delete_orig_pdf", False))
        ttk.Checkbutton(
            right_panel,
            text="Recycle original PDF after verified 300 DPI upgrade",
            variable=self.delete_orig_pdf_var,
            command=self._on_toggle_delete_orig_pdf,
        ).pack(anchor=tk.W, pady=(0, 6))

        self.enable_trans_var = tk.BooleanVar(value=self.settings.get("enable_trans", False))
        trans_link_row = ttk.Frame(right_panel, style="Card.TFrame")
        trans_link_row.pack(fill=tk.X, pady=(2, 10))
        ttk.Checkbutton(
            trans_link_row,
            text="🌐 Also create English Translated PDF",
            variable=self.enable_trans_var,
        ).pack(side=tk.LEFT)
        ttk.Button(
            trans_link_row,
            text="Translator Tab ➔",
            command=lambda: self.program_notebook.select(self.tab_translator),
        ).pack(side=tk.RIGHT)

        # Primary Converter Action Buttons
        btn_stack = ttk.Frame(right_panel, style="Card.TFrame")
        btn_stack.pack(fill=tk.X, side=tk.BOTTOM, pady=(8, 0))

        initial_start_text = (
            "📚 Combine Selected Folders into 1 PDF"
            if self.settings.get("batch_mode") == "combine"
            else "🚀 Convert Selected Folders to PDFs"
        )
        self.start_btn = ttk.Button(
            btn_stack,
            text=initial_start_text,
            style="Primary.TButton",
            command=self.start_processing,
        )
        self.start_btn.pack(fill=tk.X, pady=(0, 5))

        self.rerender_300_btn = ttk.Button(
            btn_stack,
            text="✨ Upgrade Selected PDF(s) to Crisp 300 DPI",
            style="Action.TButton",
            command=self.start_pdf_high_dpi_rerender,
        )
        self.rerender_300_btn.pack(fill=tk.X)

    # ==========================================================================
    # TAB 2: 🌐 DEDICATED TRANSLATOR STUDIO (LIVE PREVIEW + MULTI-ENGINE SETUP)
    # ==========================================================================

    def _build_translator_program_tab(self):
        # 1. Top Engine Diagnostics & Quick Setup Banner
        diag_bar = ttk.LabelFrame(self.tab_translator, text=" Translation Engine Status & Setup ", padding=(10, 6))
        diag_bar.pack(fill=tk.X, pady=(0, 6))

        self.ocr_badge_lbl = ttk.Label(diag_bar, text="🔍 Checking OCR...", style="BadgeOk.TLabel")
        self.ocr_badge_lbl.pack(side=tk.LEFT, padx=(0, 8))

        self.cloud_badge_lbl = ttk.Label(diag_bar, text="☁️ Cloud Translate: Ready", style="BadgeOk.TLabel")
        self.cloud_badge_lbl.pack(side=tk.LEFT, padx=(0, 8))

        self.ollama_badge_lbl = ttk.Label(diag_bar, text="🤖 Checking Local Ollama...", style="BadgeWarn.TLabel")
        self.ollama_badge_lbl.pack(side=tk.LEFT, padx=(0, 8))

        ttk.Button(diag_bar, text="🧪 Test Translator", style="Action.TButton", command=self.run_translator_self_test).pack(side=tk.RIGHT, padx=(4, 0))
        self.start_ollama_btn = ttk.Button(diag_bar, text="▶ Start Ollama", command=self.start_ollama_server_clicked)
        self.start_ollama_btn.pack(side=tk.RIGHT, padx=3)
        ttk.Button(diag_bar, text="🔄 Refresh Status", command=self.refresh_translator_diagnostics_async).pack(side=tk.RIGHT, padx=3)

        # 2. 3-Pane Split: Queue (Left) | Live Side-by-Side Page Preview (Center) | Engine & Output Config (Right)
        trans_paned = ttk.PanedWindow(self.tab_translator, orient=tk.HORIZONTAL)
        trans_paned.pack(fill=tk.BOTH, expand=True)

        # --- LEFT PANE: Translation Book / PDF / Folder Queue ---
        q_frame = ttk.LabelFrame(trans_paned, text=" 1. Books, PDFs & Folders to Translate ", padding="6")
        trans_paned.add(q_frame, weight=2)

        q_top = ttk.Frame(q_frame, style="Card.TFrame")
        q_top.pack(fill=tk.X, pady=(0, 5))
        ttk.Button(q_top, text="➕ Add PDF(s)...", command=self.translator_add_pdfs).pack(side=tk.LEFT, padx=(0, 3))
        ttk.Button(q_top, text="📁 Add Folder...", command=self.translator_add_folder).pack(side=tk.LEFT, padx=2)
        ttk.Button(q_top, text="📥 Load Library", command=self.sync_translator_queue_from_library).pack(side=tk.LEFT, padx=2)

        q_wrap = ttk.Frame(q_frame, style="Card.TFrame")
        q_wrap.pack(fill=tk.BOTH, expand=True)
        q_cols = ("name", "kind", "pages", "status")
        self.trans_tree = ttk.Treeview(q_wrap, columns=q_cols, show="headings", selectmode="extended")
        self.trans_tree.heading("name", text="Book / PDF / Scan Folder")
        self.trans_tree.heading("kind", text="Type")
        self.trans_tree.heading("pages", text="Pages")
        self.trans_tree.heading("status", text="Status")
        self.trans_tree.column("name", width=200)
        self.trans_tree.column("kind", width=58, anchor=tk.CENTER)
        self.trans_tree.column("pages", width=55, anchor=tk.CENTER)
        self.trans_tree.column("status", width=105, anchor=tk.CENTER)
        q_scroll = ttk.Scrollbar(q_wrap, orient=tk.VERTICAL, command=self.trans_tree.yview)
        self.trans_tree.configure(yscrollcommand=q_scroll.set)
        self.trans_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        q_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        setup_treeview_sorting(self.trans_tree, {"name": "str", "kind": "str", "pages": "num", "status": "status"})
        self.trans_tree.bind("<<TreeviewSelect>>", self._on_trans_tree_selected)

        q_bot = ttk.Frame(q_frame, style="Card.TFrame")
        q_bot.pack(fill=tk.X, pady=(5, 0))
        ttk.Button(q_bot, text="Select All", command=lambda: self.trans_tree.selection_set(self.trans_tree.get_children())).pack(side=tk.LEFT, padx=2)
        ttk.Button(q_bot, text="Deselect", command=lambda: self.trans_tree.selection_remove(self.trans_tree.get_children())).pack(side=tk.LEFT, padx=2)
        self.trans_count_lbl = ttk.Label(q_bot, text="0 items", style="Dim.TLabel")
        self.trans_count_lbl.pack(side=tk.RIGHT, padx=4)

        # --- CENTER PANE: Live Page Preview & Speech Bubble Inspector ---
        prev_frame = ttk.LabelFrame(trans_paned, text=" 2. Live Page Scanlation Preview (Original vs. English Typeset) ", padding="6")
        trans_paned.add(prev_frame, weight=3)

        p_nav = ttk.Frame(prev_frame, style="Card.TFrame")
        p_nav.pack(fill=tk.X, pady=(0, 5))
        ttk.Button(p_nav, text="◀ Prev", width=7, command=lambda: self._step_translator_preview_page(-1)).pack(side=tk.LEFT)
        self.trans_page_lbl = ttk.Label(p_nav, text="Select a book on the left to preview", font=("Segoe UI", 9, "bold"))
        self.trans_page_lbl.pack(side=tk.LEFT, padx=8)
        ttk.Button(p_nav, text="Next ▶", width=7, command=lambda: self._step_translator_preview_page(1)).pack(side=tk.LEFT)

        self.preview_trans_btn = ttk.Button(
            p_nav,
            text="🔍 Translate & Typeset This Page",
            style="Primary.TButton",
            command=self.run_single_page_preview_translation,
        )
        self.preview_trans_btn.pack(side=tk.RIGHT)

        view_bar = ttk.Frame(prev_frame, style="Card.TFrame")
        view_bar.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(view_bar, text="View:").pack(side=tk.LEFT, padx=(0, 4))
        for label, val in (("Side-by-Side", "split"), ("Translated Only", "translated"), ("Original Only", "original")):
            ttk.Radiobutton(
                view_bar,
                text=label,
                variable=self.trans_view_mode_var,
                value=val,
                command=self._redraw_translator_preview_canvas,
            ).pack(side=tk.LEFT, padx=4)

        self.trans_preview_canvas = tk.Canvas(prev_frame, bg="#121417", highlightthickness=0, height=290)
        self.trans_preview_canvas.pack(fill=tk.BOTH, expand=True, pady=(0, 5))
        self.trans_preview_canvas.bind("<Configure>", lambda _e: self._redraw_translator_preview_canvas())

        ttk.Label(prev_frame, text="Detected Source Text & English Translation:", style="Dim.TLabel").pack(anchor=tk.W)
        self.trans_text_box = tk.Text(prev_frame, height=5, wrap=tk.WORD, font=("Segoe UI", 9), bg="#111317", fg="#e5e7eb")
        self.trans_text_box.pack(fill=tk.X, pady=(2, 0))

        # --- RIGHT PANE: Translator Engine, Languages & Batch Run ---
        cfg_frame = ttk.LabelFrame(trans_paned, text=" 3. Translator Configuration ", padding="10")
        trans_paned.add(cfg_frame, weight=2)

        ttk.Label(cfg_frame, text="Translation Engine:", style="SubHeader.TLabel").pack(anchor=tk.W, pady=(0, 3))
        self.engine_var = tk.StringVar(value=self.settings.get("engine", "auto"))
        self.r_eng_auto = ttk.Radiobutton(
            cfg_frame,
            text="⚡ Auto (Windows OCR + Google + Ollama Fallback)",
            variable=self.engine_var,
            value="auto",
        )
        self.r_eng_auto.pack(anchor=tk.W)
        self.r_eng_ollama_ocr = ttk.Radiobutton(
            cfg_frame,
            text="🤖 Offline Local AI (Windows OCR + Ollama LLM)",
            variable=self.engine_var,
            value="ollama_ocr",
        )
        self.r_eng_ollama_ocr.pack(anchor=tk.W)
        self.r_eng_ollama = ttk.Radiobutton(
            cfg_frame,
            text="👁️ Ollama Vision Full-Page AI (Reading Guides)",
            variable=self.engine_var,
            value="ollama",
        )
        self.r_eng_ollama.pack(anchor=tk.W, pady=(0, 6))

        m_row = ttk.Frame(cfg_frame, style="Card.TFrame")
        m_row.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(m_row, text="Ollama Model:").pack(side=tk.LEFT, padx=(0, 5))
        detected_models = translator.list_local_ollama_models() or ["qwen3:8b", "llama3.1:8b"]
        saved_model = self.settings.get("ollama_model", "").strip()
        initial_model = saved_model if saved_model else detected_models[0]
        self.ollama_model_var = tk.StringVar(value=initial_model)
        self.ollama_model_cb = ttk.Combobox(m_row, textvariable=self.ollama_model_var, values=detected_models, width=22)
        self.ollama_model_cb.pack(side=tk.LEFT, fill=tk.X, expand=True)

        ttk.Label(cfg_frame, text="Languages:", style="SubHeader.TLabel").pack(anchor=tk.W, pady=(2, 3))
        lang_grid = ttk.Frame(cfg_frame, style="Card.TFrame")
        lang_grid.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(lang_grid, text="Source:").grid(row=0, column=0, sticky=tk.W, pady=2)
        self.src_lang_cb = ttk.Combobox(
            lang_grid,
            values=["Japanese (ja)", "Korean (ko)", "Chinese (zh)", "French (fr)", "English (en)"],
            state="readonly",
            width=17,
        )
        saved_src_idx = min(len(self.src_lang_cb["values"]) - 1, max(0, self.settings.get("src_lang_idx", 0)))
        self.src_lang_cb.current(saved_src_idx)
        self.src_lang_cb.grid(row=0, column=1, padx=6, pady=2, sticky=tk.EW)

        ttk.Label(lang_grid, text="Target:").grid(row=1, column=0, sticky=tk.W, pady=2)
        self.dest_lang_cb = ttk.Combobox(
            lang_grid,
            values=["English (en)", "Spanish (es)", "French (fr)", "German (de)", "Japanese (ja)"],
            state="readonly",
            width=17,
        )
        saved_dest_idx = min(len(self.dest_lang_cb["values"]) - 1, max(0, self.settings.get("dest_lang_idx", 0)))
        self.dest_lang_cb.current(saved_dest_idx)
        self.dest_lang_cb.grid(row=1, column=1, padx=6, pady=2, sticky=tk.EW)
        lang_grid.columnconfigure(1, weight=1)

        ttk.Label(cfg_frame, text="Output Deliverable:", style="SubHeader.TLabel").pack(anchor=tk.W, pady=(2, 3))
        self.trans_mode_var = tk.StringVar(value=self.settings.get("trans_mode", "replace"))
        self.r_replace = ttk.Radiobutton(
            cfg_frame,
            text="In-Place Scanlated PDF ([English Translated].pdf)",
            variable=self.trans_mode_var,
            value="replace",
        )
        self.r_replace.pack(anchor=tk.W)
        self.r_guide = ttk.Radiobutton(
            cfg_frame,
            text="Companion Reading Guide (.md & .txt notes)",
            variable=self.trans_mode_var,
            value="guide",
        )
        self.r_guide.pack(anchor=tk.W)
        self.r_both = ttk.Radiobutton(
            cfg_frame,
            text="Both (Translated PDF + Companion Guide)",
            variable=self.trans_mode_var,
            value="both",
        )
        self.r_both.pack(anchor=tk.W, pady=(0, 8))

        ttk.Label(cfg_frame, text="PDF Render Resolution:", style="SubHeader.TLabel").pack(anchor=tk.W, pady=(2, 3))
        self.dpi_var = tk.IntVar(value=self.settings.get("dpi", 200))
        ttk.Radiobutton(cfg_frame, text="200 DPI (Recommended — Crisp & Fast)", variable=self.dpi_var, value=200).pack(anchor=tk.W)
        ttk.Radiobutton(cfg_frame, text="300 DPI (Archival High Detail)", variable=self.dpi_var, value=300).pack(anchor=tk.W)
        ttk.Radiobutton(cfg_frame, text="150 DPI (Compact / Draft)", variable=self.dpi_var, value=150).pack(anchor=tk.W)

        # Persist settings traces
        for v in (
            self.batch_mode_var,
            self.quality_var,
            self.dpi_var,
            self.overwrite_var,
            self.delete_source_var,
            self.delete_orig_pdf_var,
            self.output_same_var,
            self.preserve_dir_var,
            self.enable_trans_var,
            self.trans_mode_var,
            self.engine_var,
            self.ollama_model_var,
        ):
            v.trace_add("write", lambda *_: self._save_settings())
        self.src_lang_cb.bind("<<ComboboxSelected>>", lambda _e: self._save_settings())
        self.dest_lang_cb.bind("<<ComboboxSelected>>", lambda _e: self._save_settings())

        trans_act = ttk.Frame(cfg_frame, style="Card.TFrame")
        trans_act.pack(fill=tk.X, side=tk.BOTTOM, pady=(10, 0))
        self.trans_batch_btn = ttk.Button(
            trans_act,
            text="🌐 Translate Selected Queue Items",
            style="Primary.TButton",
            command=self.start_translator_queue_batch,
        )
        self.trans_batch_btn.pack(fill=tk.X, pady=(0, 4))
        ttk.Button(
            trans_act,
            text="📖 Open Translated PDF in Reader",
            command=self.open_translated_counterpart_in_reader,
        ).pack(fill=tk.X)

    # ==========================================================================
    # TAB 3: 📖 EMBEDDED COMIC & ARTBOOK READER
    # ==========================================================================

    def _build_reader_program_tab(self):
        bar = ttk.Frame(self.tab_reader, style="HeaderBar.TFrame", padding=(8, 5))
        bar.pack(fill=tk.X, pady=(0, 6))

        ttk.Label(bar, text="📖 Book:", font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT, padx=(0, 5))
        self.reader_book_var = tk.StringVar()
        self.reader_book_cb = ttk.Combobox(bar, textvariable=self.reader_book_var, state="readonly", width=55)
        self.reader_book_cb.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        self.reader_book_cb.bind("<<ComboboxSelected>>", lambda _e: self._on_reader_combo_chosen())

        ttk.Button(bar, text="📂 Open File...", command=self._browse_book_for_reader).pack(side=tk.LEFT, padx=2)
        ttk.Button(bar, text="📁 Open Folder...", command=self._browse_folder_for_reader).pack(side=tk.LEFT, padx=2)
        ttk.Button(bar, text="↗ Pop Out Window", style="Action.TButton", command=self._popout_current_reader_book).pack(side=tk.LEFT, padx=4)
        ttk.Button(bar, text="⚙️ Windows Default PDF/CBZ", command=self.register_windows_reader).pack(side=tk.RIGHT, padx=2)

        self.reader_host_frame = ttk.Frame(self.tab_reader)
        self.reader_host_frame.pack(fill=tk.BOTH, expand=True)

        self.reader_empty_lbl = ttk.Label(
            self.reader_host_frame,
            text="📖 Choose any PDF, CBZ/CBR archive, or scan folder from the dropdown above (or double-click any book in PDF Converter) to read right here.",
            style="Root.TLabel",
            anchor=tk.CENTER,
            font=("Segoe UI", 10),
        )
        self.reader_empty_lbl.pack(fill=tk.BOTH, expand=True)

    # ==========================================================================
    # TAB 4: ✏️ EMBEDDED VISUAL PAGE & COVER EDITOR
    # ==========================================================================

    def _build_editor_program_tab(self):
        bar = ttk.Frame(self.tab_editor, style="HeaderBar.TFrame", padding=(8, 5))
        bar.pack(fill=tk.X, pady=(0, 4))

        ttk.Label(bar, text="✏️ PDF / Book 1:", font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT, padx=(0, 5))
        self.editor_book_var = tk.StringVar()
        self.editor_book_cb = ttk.Combobox(bar, textvariable=self.editor_book_var, state="readonly", width=42)
        self.editor_book_cb.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        self.editor_book_cb.bind("<<ComboboxSelected>>", lambda _e: self._on_editor_combo_chosen())

        ttk.Button(bar, text="📂 Open PDF...", command=self._browse_pdf_for_editor).pack(side=tk.LEFT, padx=2)
        ttk.Button(bar, text="📁 Folder...", command=self._browse_folder_for_editor).pack(side=tk.LEFT, padx=2)
        self.btn_split_editor = ttk.Button(
            bar,
            text="📖⇄📖 Split View (2nd PDF)",
            style="Primary.TButton",
            command=self.toggle_split_editor_view,
        )
        self.btn_split_editor.pack(side=tk.LEFT, padx=4)
        ttk.Button(bar, text="↗ Pop Out Window", style="Action.TButton", command=self._popout_current_editor_book).pack(side=tk.LEFT, padx=2)

        # Collapsible 2nd PDF Selector Bar for Dragging & Dropping Pages Between Two PDFs
        self.editor_split_bar = ttk.Frame(self.tab_editor, style="HeaderBar.TFrame", padding=(8, 5))
        ttk.Label(self.editor_split_bar, text="📖⇄📖 PDF / Book 2 (Right):", font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT, padx=(0, 5))
        self.editor_book2_var = tk.StringVar()
        self.editor_book2_cb = ttk.Combobox(self.editor_split_bar, textvariable=self.editor_book2_var, state="readonly", width=42)
        self.editor_book2_cb.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        self.editor_book2_cb.bind("<<ComboboxSelected>>", lambda _e: self._on_editor2_combo_chosen())
        ttk.Button(self.editor_split_bar, text="📂 Open 2nd PDF...", command=self._browse_pdf_for_split_editor).pack(side=tk.LEFT, padx=2)
        ttk.Button(self.editor_split_bar, text="📁 2nd Folder...", command=self._browse_folder_for_split_editor).pack(side=tk.LEFT, padx=2)
        ttk.Button(
            self.editor_split_bar,
            text="💾 Save Both PDFs",
            style="Primary.TButton",
            command=self.save_both_split_pdfs,
        ).pack(side=tk.LEFT, padx=4)
        ttk.Button(
            self.editor_split_bar,
            text="↗ Pop Out 2nd",
            style="Action.TButton",
            command=self._popout_second_editor_book,
        ).pack(side=tk.LEFT, padx=2)
        ttk.Button(self.editor_split_bar, text="✕ Close 2nd PDF", style="Danger.TButton", command=self.close_split_editor_view).pack(side=tk.LEFT, padx=4)

        self.editor_host_frame = ttk.Frame(self.tab_editor)
        self.editor_host_frame.pack(fill=tk.BOTH, expand=True)

        self.editor_paned = ttk.PanedWindow(self.editor_host_frame, orient=tk.HORIZONTAL)
        self.editor_paned.pack(fill=tk.BOTH, expand=True)

        self.editor_left_pane = ttk.Frame(self.editor_paned)
        self.editor_right_pane = ttk.Frame(self.editor_paned)
        self.editor_paned.add(self.editor_left_pane, weight=1)

        self.editor_empty_lbl = ttk.Label(
            self.editor_left_pane,
            text=(
                "✏️ Choose a PDF or image folder above (or click 'Edit Pages' in PDF Converter).\n"
                "Click '📖⇄📖 Split View (2nd PDF)' to open two PDFs side-by-side and drag & drop pages straight between them!"
            ),
            style="Root.TLabel",
            anchor=tk.CENTER,
            justify=tk.CENTER,
            font=("Segoe UI", 10),
        )
        self.editor_empty_lbl.pack(fill=tk.BOTH, expand=True)

        self.editor_right_empty_lbl = ttk.Label(
            self.editor_right_pane,
            text="📖⇄📖 Choose a 2nd PDF or folder in the 'PDF / Book 2' bar above to drag & drop pages between both books!",
            style="Root.TLabel",
            anchor=tk.CENTER,
            justify=tk.CENTER,
            font=("Segoe UI", 10),
        )
        self.editor_right_empty_lbl.pack(fill=tk.BOTH, expand=True)

    # ==========================================================================
    # TAB 7: 🧩 SPRITE & ANATOMY STUDIO + EXTERNAL ART APPS
    # ==========================================================================

    def _build_creative_apps_tab(self):
        grid = ttk.Frame(self.tab_creative)
        grid.pack(fill=tk.BOTH, expand=True)
        grid.columnconfigure(0, weight=1)
        grid.columnconfigure(1, weight=1)

        # Card 1: Sprite & Anatomy Studio
        studio_card = ttk.LabelFrame(grid, text=" 🧩 Sprite & Anatomy Studio ", padding="14")
        studio_card.grid(row=0, column=0, sticky="nsew", padx=(0, 6), pady=(0, 8))

        studio_path = self._find_sprite_studio_script()
        st_text = f"✅ Ready: {studio_path}" if studio_path else "⚠️ Not found in ../Sprites/sprite_anatomy_studio.py"
        ttk.Label(studio_card, text=st_text, style="SubHeader.TLabel", wraplength=480).pack(anchor=tk.W, pady=(0, 6))
        ttk.Label(
            studio_card,
            text=(
                "• Anatomy & Sprite Photo Splitter (smart border-connected BG removal, red cut lines & grid slicing)\n"
                "• Lossless Sprite Sheet (.PNG + .JSON) & 300 DPI Anatomy Reference PDF Builder\n"
                "• Procedural 8-Head Proportion Blueprints, Rigged Fighter Parts & 82-View 3D Loomis Head Kit"
            ),
            justify=tk.LEFT,
        ).pack(anchor=tk.W, pady=(0, 12))

        s_btns = ttk.Frame(studio_card, style="Card.TFrame")
        s_btns.pack(fill=tk.X)
        ttk.Button(
            s_btns,
            text="✂️ Launch Photo & Sprite Splitter",
            style="Primary.TButton",
            command=lambda: self.open_sprite_anatomy_studio(builder_mode=False),
        ).pack(fill=tk.X, pady=(0, 5))
        ttk.Button(
            s_btns,
            text="🗂️ Launch Sprite Sheet & 300 DPI PDF Builder",
            style="Action.TButton",
            command=lambda: self.open_sprite_anatomy_studio(builder_mode=True),
        ).pack(fill=tk.X, pady=(0, 5))
        ttk.Button(
            s_btns,
            text="📥 Send Selected Library Book / Folder to Sprite Studio",
            command=self._send_active_library_selection_to_studio,
        ).pack(fill=tk.X)

        # Card 2: Aseprite Pixel & Sprite Workflow
        ase_card = ttk.LabelFrame(grid, text=" 👾 Aseprite Pixel Art & Sprite Integration ", padding="14")
        ase_card.grid(row=0, column=1, sticky="nsew", padx=(6, 0), pady=(0, 8))

        ase_exe = dnd_helper.find_aseprite_path()
        ase_status = f"✅ Installed: {ase_exe}" if ase_exe else "⚠️ Aseprite not auto-detected (PNG exports still work)"
        ttk.Label(ase_card, text=ase_status, style="SubHeader.TLabel", wraplength=480).pack(anchor=tk.W, pady=(0, 6))
        ttk.Label(
            ase_card,
            text=(
                "Exports selected PDF page ranges (e.g. 1, 1-4, 1,3,5) or scan images as safe lossless PNG copies "
                "into a temporary staging folder so saving in Aseprite never overwrites raw library scans."
            ),
            wraplength=480,
            justify=tk.LEFT,
        ).pack(anchor=tk.W, pady=(0, 12))

        a_btns = ttk.Frame(ase_card, style="Card.TFrame")
        a_btns.pack(fill=tk.X)
        ttk.Button(
            a_btns,
            text="👾 Import Image(s), Sprites or PDF Pages to Aseprite...",
            style="Primary.TButton",
            command=self.import_any_images_to_aseprite,
        ).pack(fill=tk.X, pady=(0, 5))
        ttk.Button(
            a_btns,
            text="🚀 Launch Aseprite Blank / Direct",
            style="Action.TButton",
            command=self._launch_aseprite_direct,
        ).pack(fill=tk.X, pady=(0, 5))
        ttk.Button(
            a_btns,
            text="📂 Open Lossless PNG Staging Folder",
            command=lambda: os.startfile(str(dnd_helper.DRAG_TEMP_DIR)),
        ).pack(fill=tk.X)

        # Card 3: Adobe Photoshop, Clip Studio Paint & Windows Shell Integration (Lossless PNG Output)
        ps_card = ttk.LabelFrame(grid, text=" 🎨 Adobe Photoshop, Clip Studio Paint (Lossless PNG Output) & System Integration ", padding="14")
        ps_card.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 4))

        ps_exe = dnd_helper.find_photoshop_path()
        csp_exe = dnd_helper.find_clip_studio_path()
        det_str = (
            f"Photoshop: {'✅ ' + str(ps_exe) if ps_exe else 'Default Photo Editor (PNG)'}    |    "
            f"Clip Studio Paint: {'✅ ' + str(csp_exe) if csp_exe else 'Not Detected (Exports PNG)'}"
        )
        ttk.Label(ps_card, text=det_str, style="SubHeader.TLabel").pack(anchor=tk.W, pady=(0, 4))
        ttk.Label(
            ps_card,
            text="Automatically converts/outputs added images (JPG, WEBP, BMP, TIFF) and PDF pages into lossless 300 DPI PNG files before opening in Photoshop or Clip Studio Paint.",
            style="Dim.TLabel",
        ).pack(anchor=tk.W, pady=(0, 8))

        p_btns = ttk.Frame(ps_card, style="Card.TFrame")
        p_btns.pack(fill=tk.X)
        ttk.Button(
            p_btns,
            text="🎨 Import Image(s) or PDF Pages to Photoshop (PNG)...",
            style="Primary.TButton",
            command=self.import_any_images_to_photoshop,
        ).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(
            p_btns,
            text="🎨 Send Selected Library Item to Photoshop (PNG)",
            style="Action.TButton",
            command=self.open_selected_pdf_in_photoshop,
        ).pack(side=tk.LEFT, padx=4)
        ttk.Button(
            p_btns,
            text="🖌️ Send Selected to Clip Studio (PNG)",
            style="Action.TButton",
            command=self.open_selected_pdf_in_clip_studio,
        ).pack(side=tk.LEFT, padx=4)
        ttk.Button(
            p_btns,
            text="📖 Register Built-In Reader in Windows Right-Click Menu",
            command=self.register_windows_reader,
        ).pack(side=tk.RIGHT)

    # ==========================================================================
    # LAZY EMBEDDED TAB INITIALIZATION & PROGRAM SWITCHING
    # ==========================================================================

    def _on_program_tab_changed(self, _event=None):
        selected_tab = self.program_notebook.select()
        if selected_tab == str(self.tab_ripper):
            self._ensure_embedded_ripper()
        elif selected_tab == str(self.tab_dupes):
            self._ensure_embedded_dupes()
        elif selected_tab == str(self.tab_translator):
            if not self.trans_queue_data and (self.pdf_items_data or self.folder_items_data):
                self.sync_translator_queue_from_library(silent=True)

    def _ensure_embedded_ripper(self, initial_paths: list[Path] | None = None):
        if self.ripper_sub_notebook is None:
            self.ripper_sub_notebook = ttk.Notebook(self.tab_ripper)
            self.ripper_sub_notebook.pack(fill=tk.BOTH, expand=True, padx=4, pady=4)

            self.ripper_sub_steam = ttk.Frame(self.ripper_sub_notebook)
            self.ripper_sub_gallery = ttk.Frame(self.ripper_sub_notebook)

            self.ripper_sub_notebook.add(
                self.ripper_sub_steam,
                text=" 🎮 Steam Library Ripper (Music • Artwork • Spritesheets) ",
            )
            self.ripper_sub_notebook.add(
                self.ripper_sub_gallery,
                text=" 🖼️ Live Gallery & Sprite Viewer (ARC • Unity • MBUNDLE • DDS) ",
            )

            def _inspect_in_gallery(game_dir: Path):
                self._ensure_embedded_gallery_viewer(initial_paths=[game_dir])
                self.ripper_sub_notebook.select(self.ripper_sub_gallery)

            self.embedded_steam_ripper = steam_asset_ripper.SteamLibraryRipperPanel(
                self,
                container=self.ripper_sub_steam,
                on_inspect_in_gallery=_inspect_in_gallery,
            )

            def _on_ripper_subtab(_event=None):
                if self.ripper_sub_notebook.select() == str(self.ripper_sub_gallery):
                    self._ensure_embedded_gallery_viewer()

            self.ripper_sub_notebook.bind("<<NotebookTabChanged>>", _on_ripper_subtab)

        if initial_paths:
            self._ensure_embedded_gallery_viewer(initial_paths=initial_paths)
            self.ripper_sub_notebook.select(self.ripper_sub_gallery)

    def _ensure_embedded_gallery_viewer(self, initial_paths: list[Path] | None = None):
        if self.embedded_ripper is None:
            self.embedded_ripper = capcom_arc_extractor.CapcomArcExtractorWindow(
                self,
                initial_paths=initial_paths,
                container=self.ripper_sub_gallery or self.tab_ripper,
            )
        elif initial_paths:
            self.embedded_ripper._load_dropped_or_custom_paths(initial_paths)

    def _ensure_embedded_dupes(self):
        if self.embedded_dupes is None:
            self.embedded_dupes = DuplicateManagerWindow(
                self,
                self.current_dir,
                container=self.tab_dupes,
            )

    def _refresh_book_selector_combos(self):
        """Populates the Reader and Page Editor top dropdowns with all discovered library items."""
        self._combo_path_map: dict[str, Path] = {}
        labels: list[str] = []

        for d in self.pdf_items_data:
            p = Path(d["iid"])
            lbl = f"📄 {p.name}  ({d['pages']} pgs — {d['dir']})"
            self._combo_path_map[lbl] = p
            labels.append(lbl)

        for d in self.folder_items_data:
            p = Path(d["iid"])
            icon = "📦" if d.get("is_archive") else "📁"
            lbl = f"{icon} {p.name}  ({d['content']} — {d['dir']})"
            self._combo_path_map[lbl] = p
            labels.append(lbl)

        if hasattr(self, "reader_book_cb"):
            self.reader_book_cb["values"] = labels
        if hasattr(self, "editor_book_cb"):
            self.editor_book_cb["values"] = labels
        if hasattr(self, "editor_book2_cb"):
            self.editor_book2_cb["values"] = labels

    def load_book_in_reader_tab(self, book_path: Path, switch_tab: bool = True):
        """Loads a PDF, comic archive, or scan folder directly into the embedded 📖 Comic Reader tab."""
        book_path = Path(book_path)
        if not book_path.exists():
            messagebox.showwarning("File Not Found", f"Path does not exist:\n{book_path}")
            return

        if switch_tab:
            self.program_notebook.select(self.tab_reader)

        if self.embedded_reader_panel is not None:
            try:
                self.embedded_reader_panel._on_close()
            except Exception:
                try:
                    self.embedded_reader_panel.destroy()
                except Exception:
                    pass
            self.embedded_reader_panel = None

        if self.reader_empty_lbl.winfo_exists():
            self.reader_empty_lbl.pack_forget()

        from reader import ComicReaderPanel
        panel = ComicReaderPanel(self.reader_host_frame, book_path, dark_mode=self.dark_mode)
        if not panel.winfo_exists():
            self.embedded_reader_panel = None
            if self.reader_empty_lbl.winfo_exists():
                self.reader_empty_lbl.pack(fill=tk.BOTH, expand=True)
            return
        self.embedded_reader_panel = panel
        self.embedded_reader_panel.pack(fill=tk.BOTH, expand=True)
        self.reader_book_var.set(str(book_path))
        self.log(f"📖 Opened '{book_path.name}' in Comic Reader tab.")

    def load_book_in_editor_tab(self, book_path: Path, switch_tab: bool = True):
        """Loads a PDF or scan folder directly into the Left pane of the embedded ✏️ Page Editor tab."""
        book_path = Path(book_path)
        if not book_path.exists():
            messagebox.showwarning("File Not Found", f"Path does not exist:\n{book_path}")
            return

        if switch_tab:
            self.program_notebook.select(self.tab_editor)

        if self.embedded_editor_panel is not None:
            if getattr(self.embedded_editor_panel, "is_modified", False):
                ans = messagebox.askyesnocancel(
                    "Unsaved Page Edits",
                    f"Save changes to '{self.embedded_editor_panel.book_source.name}' before switching books?",
                    parent=self.root,
                )
                if ans is None:
                    return
                if ans is True:
                    self.embedded_editor_panel.save_pdf()
                    return
            try:
                self.embedded_editor_panel._stop_autoscroll()
                self.embedded_editor_panel.destroy()
            except Exception:
                pass
            self.embedded_editor_panel = None

        if self.editor_empty_lbl.winfo_exists():
            self.editor_empty_lbl.pack_forget()

        from book_editor import BookEditorPanel
        panel = BookEditorPanel(
            self.editor_left_pane,
            book_path,
            dark_mode=self.dark_mode,
            on_save_callback=lambda _saved: self.scan_books(),
        )
        if not panel.winfo_exists():
            self.embedded_editor_panel = None
            if self.editor_empty_lbl.winfo_exists():
                self.editor_empty_lbl.pack(fill=tk.BOTH, expand=True)
            return
        self.embedded_editor_panel = panel
        self.embedded_editor_panel.pack(fill=tk.BOTH, expand=True)
        self.editor_book_var.set(str(book_path))
        self.log(f"✏️ Opened '{book_path.name}' in Page Editor tab.")

    def _ensure_split_editor_visible(self):
        if not self.editor_split_active:
            self.editor_split_active = True
            self.editor_split_bar.pack(fill=tk.X, pady=(0, 6), before=self.editor_host_frame)
            if str(self.editor_right_pane) not in self.editor_paned.panes():
                self.editor_paned.add(self.editor_right_pane, weight=1)
            self.btn_split_editor.configure(text="✕ Close Split View")

    def toggle_split_editor_view(self):
        if self.editor_split_active:
            self.close_split_editor_view()
        else:
            self._ensure_split_editor_visible()
            if self.embedded_editor_panel_right is None:
                # Auto-pick next available PDF if user hasn't loaded a 2nd PDF yet
                left_src = self.embedded_editor_panel.book_source.resolve() if self.embedded_editor_panel else None
                for d in self.pdf_items_data:
                    cand = Path(d["iid"])
                    if cand.exists() and (left_src is None or cand.resolve() != left_src):
                        self.load_second_book_in_split_editor(cand, switch_tab=False)
                        return

    def close_split_editor_view(self):
        if self.embedded_editor_panel_right is not None:
            if getattr(self.embedded_editor_panel_right, "is_modified", False):
                ans = messagebox.askyesnocancel(
                    "Unsaved Page Edits (2nd PDF)",
                    f"Save changes to '{self.embedded_editor_panel_right.book_source.name}' before closing Split View?",
                    parent=self.root,
                )
                if ans is None:
                    return
                if ans is True:
                    self.embedded_editor_panel_right.save_pdf()
                    return
            try:
                self.embedded_editor_panel_right._stop_autoscroll()
                self.embedded_editor_panel_right.destroy()
            except Exception:
                pass
            self.embedded_editor_panel_right = None

        if self.editor_right_empty_lbl.winfo_exists():
            self.editor_right_empty_lbl.pack(fill=tk.BOTH, expand=True)
        if str(self.editor_right_pane) in self.editor_paned.panes():
            self.editor_paned.forget(self.editor_right_pane)
        self.editor_split_bar.pack_forget()
        self.editor_split_active = False
        self.btn_split_editor.configure(text="📖⇄📖 Split View (2nd PDF)")

    def load_second_book_in_split_editor(self, book_path: Path, switch_tab: bool = True):
        """Loads a 2nd PDF or scan folder into the Right pane of Split View for direct cross-PDF drag & drop."""
        book_path = Path(book_path)
        if not book_path.exists():
            messagebox.showwarning("File Not Found", f"Path does not exist:\n{book_path}")
            return

        if switch_tab:
            self.program_notebook.select(self.tab_editor)

        self._ensure_split_editor_visible()

        if self.embedded_editor_panel_right is not None:
            if getattr(self.embedded_editor_panel_right, "is_modified", False):
                ans = messagebox.askyesnocancel(
                    "Unsaved Page Edits (2nd PDF)",
                    f"Save changes to '{self.embedded_editor_panel_right.book_source.name}' before switching 2nd book?",
                    parent=self.root,
                )
                if ans is None:
                    return
                if ans is True:
                    self.embedded_editor_panel_right.save_pdf()
                    return
            try:
                self.embedded_editor_panel_right._stop_autoscroll()
                self.embedded_editor_panel_right.destroy()
            except Exception:
                pass
            self.embedded_editor_panel_right = None

        if self.editor_right_empty_lbl.winfo_exists():
            self.editor_right_empty_lbl.pack_forget()

        from book_editor import BookEditorPanel
        panel = BookEditorPanel(
            self.editor_right_pane,
            book_path,
            dark_mode=self.dark_mode,
            on_save_callback=lambda _saved: self.scan_books(),
        )
        if not panel.winfo_exists():
            self.embedded_editor_panel_right = None
            if self.editor_right_empty_lbl.winfo_exists():
                self.editor_right_empty_lbl.pack(fill=tk.BOTH, expand=True)
            return
        self.embedded_editor_panel_right = panel
        self.embedded_editor_panel_right.pack(fill=tk.BOTH, expand=True)
        self.editor_book2_var.set(str(book_path))
        self.log(f"📖⇄📖 Opened '{book_path.name}' side-by-side — drag pages between PDFs to MOVE them, or drag to Desktop to COPY PNG!")

    def save_both_split_pdfs(self):
        """Compiles & saves both Left and Right open PDFs in Split View."""
        saved_any = False
        for ed in (self.embedded_editor_panel, self.embedded_editor_panel_right):
            if ed is not None and ed.winfo_exists() and not ed._is_loading and ed.pages:
                ed.save_pdf()
                saved_any = True
        if not saved_any:
            messagebox.showinfo("Save Both PDFs", "Open two PDFs in Split View first.", parent=self.root)

    def _popout_second_editor_book(self):
        target = self.embedded_editor_panel_right.book_source if self.embedded_editor_panel_right else None
        if target and Path(target).exists():
            from book_editor import BookEditorWindow
            win = BookEditorWindow(self.root, target, dark_mode=self.dark_mode, on_save_callback=lambda _s: self.scan_books())
            win.focus_set()
        else:
            self._browse_pdf_for_split_editor()

    def _on_reader_combo_chosen(self):
        val = self.reader_book_var.get()
        p = getattr(self, "_combo_path_map", {}).get(val)
        if p and p.exists():
            self.load_book_in_reader_tab(p, switch_tab=False)

    def _on_editor_combo_chosen(self):
        val = self.editor_book_var.get()
        p = getattr(self, "_combo_path_map", {}).get(val)
        if p and p.exists():
            self.load_book_in_editor_tab(p, switch_tab=False)

    def _on_editor2_combo_chosen(self):
        val = self.editor_book2_var.get()
        p = getattr(self, "_combo_path_map", {}).get(val)
        if p and p.exists():
            self.load_second_book_in_split_editor(p, switch_tab=False)

    def _browse_book_for_reader(self):
        f = filedialog.askopenfilename(
            parent=self.root,
            initialdir=self.current_dir,
            title="Open Book or Comic Archive in Reader",
            filetypes=[
                ("Books & Comics", "*.pdf;*.cbz;*.cbr;*.7z;*.cb7;*.zip;*.rar;*.png;*.jpg;*.jpeg;*.webp"),
                ("PDF Documents", "*.pdf"),
                ("Comic Archives", "*.cbz;*.cbr;*.7z;*.cb7;*.zip;*.rar"),
                ("All Files", "*.*"),
            ],
        )
        if f:
            self.load_book_in_reader_tab(Path(f), switch_tab=False)

    def _browse_folder_for_reader(self):
        d = filedialog.askdirectory(parent=self.root, initialdir=self.current_dir, title="Select Image Scan Folder to Read")
        if d:
            self.load_book_in_reader_tab(Path(d), switch_tab=False)

    def _popout_current_reader_book(self):
        target = self.embedded_reader_panel.book_source if self.embedded_reader_panel else None
        page = self.embedded_reader_panel.current_page if self.embedded_reader_panel else 0
        if target and Path(target).exists():
            from reader import ComicReaderWindow
            win = ComicReaderWindow(self.root, target, dark_mode=self.dark_mode, initial_page=page)
            win.focus_set()
        else:
            self._browse_book_for_reader()

    def _browse_pdf_for_editor(self):
        f = filedialog.askopenfilename(
            parent=self.root,
            initialdir=self.current_dir,
            title="Select PDF or Comic Archive to Rearrange",
            filetypes=[("PDF & Archives", "*.pdf;*.cbz;*.cbr;*.zip;*.7z"), ("All Files", "*.*")],
        )
        if f:
            self.load_book_in_editor_tab(Path(f), switch_tab=False)

    def _browse_folder_for_editor(self):
        d = filedialog.askdirectory(parent=self.root, initialdir=self.current_dir, title="Select Image Folder to Rearrange")
        if d:
            self.load_book_in_editor_tab(Path(d), switch_tab=False)

    def _browse_pdf_for_split_editor(self):
        f = filedialog.askopenfilename(
            parent=self.root,
            initialdir=self.current_dir,
            title="Select 2nd PDF to Open Side-by-Side",
            filetypes=[("PDF Documents", "*.pdf"), ("All Files", "*.*")],
        )
        if f:
            self.load_second_book_in_split_editor(Path(f), switch_tab=False)

    def _browse_folder_for_split_editor(self):
        d = filedialog.askdirectory(parent=self.root, initialdir=self.current_dir, title="Select 2nd Image Folder to Open Side-by-Side")
        if d:
            self.load_second_book_in_split_editor(Path(d), switch_tab=False)

    def _popout_current_editor_book(self):
        target = self.embedded_editor_panel.book_source if self.embedded_editor_panel else None
        if target and Path(target).exists():
            from book_editor import BookEditorWindow
            win = BookEditorWindow(self.root, target, dark_mode=self.dark_mode, on_save_callback=lambda _s: self.scan_books())
            win.focus_set()
        else:
            self._browse_pdf_for_editor()

    # ==========================================================================
    # TRANSLATOR STUDIO LOGIC (DIAGNOSTICS, LIVE PREVIEW & QUEUE BATCH)
    # ==========================================================================

    def refresh_translator_diagnostics_async(self):
        def _worker():
            diag = translator.get_translator_diagnostics(check_cloud=False)
            self.root.after(0, lambda d=diag: self._apply_translator_diagnostics(d))

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_translator_diagnostics(self, diag: dict):
        if diag.get("ocr_ready"):
            langs = ", ".join(diag.get("win_ocr_languages") or [])
            txt = f"✅ OCR Ready: Windows Native ({langs})" if langs else f"✅ OCR Ready: {', '.join(diag['ocr_engines'])}"
            self.ocr_badge_lbl.configure(text=txt, style="BadgeOk.TLabel")
        else:
            self.ocr_badge_lbl.configure(text="⚠️ No OCR Language Pack Found", style="BadgeWarn.TLabel")

        models = diag.get("ollama_models") or []
        if models:
            cur = self.ollama_model_var.get().strip()
            self.ollama_model_cb["values"] = models
            if not cur or cur not in models:
                self.ollama_model_var.set(models[0])

        if diag.get("ollama_running"):
            self.ollama_badge_lbl.configure(
                text=f"✅ Local AI Running ({len(models)} models: {models[0] if models else 'ready'})",
                style="BadgeOk.TLabel",
            )
            self.start_ollama_btn.configure(text="✅ Ollama Active", state=tk.DISABLED)
        elif diag.get("ollama_installed"):
            self.ollama_badge_lbl.configure(
                text=f"🤖 Ollama Installed ({len(models)} local models — click Start for offline AI)",
                style="BadgeWarn.TLabel",
            )
            self.start_ollama_btn.configure(text="▶ Start Ollama", state=tk.NORMAL)
        else:
            self.ollama_badge_lbl.configure(text="ℹ️ Ollama Not Installed (Cloud OCR Mode Active)", style="BadgeWarn.TLabel")
            self.start_ollama_btn.configure(state=tk.DISABLED)

    def start_ollama_server_clicked(self):
        self.start_ollama_btn.configure(state=tk.DISABLED, text="⏳ Starting...")

        def _worker():
            ok, msg = translator.ensure_ollama_running(wait_seconds=6.0)
            diag = translator.get_translator_diagnostics(check_cloud=False)
            self.log(f"🤖 {msg}")
            self.root.after(0, lambda d=diag: self._apply_translator_diagnostics(d))
            if not ok:
                self.root.after(0, lambda m=msg: messagebox.showwarning("Ollama Server", m, parent=self.root))

        threading.Thread(target=_worker, daemon=True).start()

    def run_translator_self_test(self):
        """Runs a live Japanese OCR + Translation verification test and shows the result."""
        self.log("🧪 Running live Japanese OCR + Translation test...")

        def _worker():
            try:
                from PIL import ImageDraw, ImageFont
                im = Image.new("RGB", (560, 180), "white")
                draw = ImageDraw.Draw(im)
                fnt = None
                for fp in (r"C:\Windows\Fonts\msgothic.ttc", r"C:\Windows\Fonts\meiryo.ttc", r"C:\Windows\Fonts\YuGothM.ttc"):
                    if os.path.exists(fp):
                        fnt = ImageFont.truetype(fp, 28)
                        break
                draw.text((28, 30), "アートブック翻訳テスト成功！", fill="black", font=fnt)
                draw.text((28, 95), "キャラクター設定資料集", fill="black", font=fnt)

                eng = self.engine_var.get()
                mdl = self.ollama_model_var.get().strip()
                scan_im, meta = translator.translate_and_typeset_image(
                    im,
                    src_lang="ja",
                    dest_lang="en",
                    engine=eng,
                    ollama_model=mdl,
                    page_name="Self-Test",
                )
                im.close()
                scan_im.close()

                orig = meta.get("original_text", "(none)")
                trans = meta.get("translated_text", "(none)")
                used = meta.get("engine_used", eng)
                self.log(f"🧪 Translator Test Passed [{used}]: '{orig.splitlines()[0] if orig else ''}' -> '{trans.splitlines()[0] if trans else ''}'")
                self.root.after(
                    0,
                    lambda: messagebox.showinfo(
                        "Translator Ready ✓",
                        f"Engine Used: {used}\n\n"
                        f"OCR Detected Japanese:\n{orig}\n\n"
                        f"Translated Output:\n{trans}",
                        parent=self.root,
                    ),
                )
            except Exception as err:
                err_s = str(err)
                self.root.after(0, lambda m=err_s: messagebox.showerror("Translator Test Failed", m, parent=self.root))

        threading.Thread(target=_worker, daemon=True).start()

    def sync_translator_queue_from_library(self, silent: bool = False):
        """Populates the Translator queue with discovered PDFs and raw image folders."""
        existing = {d["iid"] for d in self.trans_queue_data}
        added = 0
        for p_item in self.pdf_items_data:
            if p_item["iid"] not in existing:
                self.trans_queue_data.append({
                    "iid": p_item["iid"],
                    "name": p_item["name"],
                    "kind": "PDF",
                    "pages": p_item["pages"],
                    "status": "Already Translated" if "Translated" in p_item["status"] else "Ready",
                })
                existing.add(p_item["iid"])
                added += 1

        for f_item in self.folder_items_data:
            if not f_item.get("is_archive") and f_item["iid"] not in existing:
                p = Path(f_item["iid"])
                t_pdf = p.parent / f"{p.name} [English Translated].pdf"
                self.trans_queue_data.append({
                    "iid": f_item["iid"],
                    "name": f_item["name"],
                    "kind": "Folder",
                    "pages": parse_first_num(f_item["content"]),
                    "status": "Already Translated" if t_pdf.exists() else "Ready",
                })
                existing.add(f_item["iid"])
                added += 1

        self._refresh_trans_tree()
        if not silent:
            self.log(f"🌐 Synced {added} book(s)/PDF(s) from library into Translator queue.")

    def _refresh_trans_tree(self):
        self.trans_tree.delete(*self.trans_tree.get_children())
        for d in self.trans_queue_data:
            self.trans_tree.insert("", tk.END, iid=d["iid"], values=(d["name"], d["kind"], d["pages"], d["status"]))
        self.trans_count_lbl.configure(text=f"{len(self.trans_queue_data)} queued")

    def send_selected_pdfs_to_translator(self):
        sel = self.pdf_tree.selection()
        if not sel:
            self.sync_translator_queue_from_library(silent=True)
            self.program_notebook.select(self.tab_translator)
            return
        existing = {d["iid"] for d in self.trans_queue_data}
        for iid in sel:
            if iid not in existing:
                p = Path(iid)
                self.trans_queue_data.append({
                    "iid": iid,
                    "name": p.name,
                    "kind": "PDF",
                    "pages": translator.get_pdf_page_count(p),
                    "status": "Ready",
                })
                existing.add(iid)
        self._refresh_trans_tree()
        self.program_notebook.select(self.tab_translator)
        self.trans_tree.selection_set(sel)
        self._load_translator_preview_target(Path(sel[0]))

    def send_selected_folders_to_translator(self):
        sel = self.folder_tree.selection()
        if not sel:
            self.sync_translator_queue_from_library(silent=True)
            self.program_notebook.select(self.tab_translator)
            return
        existing = {d["iid"] for d in self.trans_queue_data}
        valid_sel = []
        for iid in sel:
            p = Path(iid)
            if p.is_dir():
                valid_sel.append(iid)
                if iid not in existing:
                    imgs = folder_to_pdf.get_image_files_in_folder(p)
                    self.trans_queue_data.append({
                        "iid": iid,
                        "name": p.name,
                        "kind": "Folder",
                        "pages": len(imgs),
                        "status": "Ready",
                    })
                    existing.add(iid)
        self._refresh_trans_tree()
        self.program_notebook.select(self.tab_translator)
        if valid_sel:
            self.trans_tree.selection_set(valid_sel)
            self._load_translator_preview_target(Path(valid_sel[0]))

    def translator_add_pdfs(self):
        files = filedialog.askopenfilenames(
            parent=self.root,
            initialdir=self.current_dir,
            title="Select PDF Books to Translate",
            filetypes=[("PDF Documents", "*.pdf"), ("All Files", "*.*")],
        )
        if not files:
            return
        existing = {d["iid"] for d in self.trans_queue_data}
        new_iids = []
        for f_str in files:
            p = Path(f_str)
            iid = str(p)
            new_iids.append(iid)
            if iid not in existing:
                self.trans_queue_data.append({
                    "iid": iid,
                    "name": p.name,
                    "kind": "PDF",
                    "pages": translator.get_pdf_page_count(p),
                    "status": "Ready",
                })
                existing.add(iid)
        self._refresh_trans_tree()
        self.trans_tree.selection_set(new_iids)
        self._load_translator_preview_target(Path(new_iids[0]))

    def translator_add_folder(self):
        d = filedialog.askdirectory(parent=self.root, initialdir=self.current_dir, title="Select Image Scan Folder to Translate")
        if not d:
            return
        p = Path(d)
        imgs = folder_to_pdf.get_image_files_in_folder(p)
        if not imgs:
            messagebox.showwarning("No Images", f"No supported scan images found directly inside:\n{p}", parent=self.root)
            return
        iid = str(p)
        if not any(x["iid"] == iid for x in self.trans_queue_data):
            self.trans_queue_data.append({
                "iid": iid,
                "name": p.name,
                "kind": "Folder",
                "pages": len(imgs),
                "status": "Ready",
            })
        self._refresh_trans_tree()
        self.trans_tree.selection_set(iid)
        self._load_translator_preview_target(p)

    def _on_trans_tree_selected(self, _event=None):
        sel = self.trans_tree.selection()
        if not sel:
            return
        p = Path(sel[0])
        if p != self.trans_preview_target and p.exists():
            self._load_translator_preview_target(p)

    def _load_translator_preview_target(self, target: Path):
        self.trans_preview_target = target
        self.trans_preview_page_idx = 0
        if target.is_file() and target.suffix.lower() == ".pdf":
            self.trans_preview_total_pages = max(1, translator.get_pdf_page_count(target))
        elif target.is_dir():
            self.trans_preview_total_pages = max(1, len(folder_to_pdf.get_image_files_in_folder(target)))
        else:
            self.trans_preview_total_pages = 1
        self._load_current_translator_preview_original()

    def _step_translator_preview_page(self, delta: int):
        if not self.trans_preview_target or self.trans_preview_total_pages <= 0:
            return
        new_idx = max(0, min(self.trans_preview_total_pages - 1, self.trans_preview_page_idx + delta))
        if new_idx != self.trans_preview_page_idx:
            self.trans_preview_page_idx = new_idx
            self._load_current_translator_preview_original()

    def _load_current_translator_preview_original(self):
        target = self.trans_preview_target
        if not target or not target.exists():
            return

        for attr in ("trans_orig_pil", "trans_scan_pil"):
            im = getattr(self, attr, None)
            if im is not None:
                try:
                    im.close()
                except Exception:
                    pass
                setattr(self, attr, None)

        try:
            if target.is_file() and target.suffix.lower() == ".pdf":
                self.trans_orig_pil = translator.render_pdf_page_to_image(target, self.trans_preview_page_idx, dpi=160)
            elif target.is_dir():
                imgs = folder_to_pdf.get_image_files_in_folder(target)
                if imgs:
                    idx = min(self.trans_preview_page_idx, len(imgs) - 1)
                    with Image.open(imgs[idx]) as raw:
                        raw.load()
                        self.trans_orig_pil = raw.convert("RGB")
            elif target.is_file():
                with Image.open(target) as raw:
                    raw.load()
                    self.trans_orig_pil = raw.convert("RGB")

            self.trans_page_lbl.configure(
                text=f"{target.name[:28]}  —  Page {self.trans_preview_page_idx + 1} / {self.trans_preview_total_pages}"
            )
            self.trans_text_box.delete("1.0", tk.END)
            self.trans_text_box.insert(tk.END, "Click '🔍 Translate & Typeset This Page' to preview speech bubble detection & English typesetting on this page.")
            self._redraw_translator_preview_canvas()
        except Exception as err:
            self.log(f"[!] Preview render error: {err}")

    def run_single_page_preview_translation(self):
        if self.trans_orig_pil is None:
            messagebox.showinfo("Select a Book", "Select a PDF or scan folder on the left first to preview a page.", parent=self.root)
            return

        src_img = self.trans_orig_pil.copy()
        src_code = self.src_lang_cb.get().split("(")[-1].replace(")", "").strip()
        dest_code = self.dest_lang_cb.get().split("(")[-1].replace(")", "").strip()
        engine = self.engine_var.get()
        ollama_model = self.ollama_model_var.get().strip()

        self.preview_trans_btn.configure(state=tk.DISABLED, text="⏳ Translating Page...")
        self.trans_text_box.delete("1.0", tk.END)
        self.trans_text_box.insert(tk.END, "Running OCR & translating speech bubbles...")

        def _worker():
            try:
                scan_im, meta = translator.translate_and_typeset_image(
                    src_img,
                    src_lang=src_code,
                    dest_lang=dest_code,
                    engine=engine,
                    ollama_model=ollama_model,
                    page_name=f"Page {self.trans_preview_page_idx + 1}",
                )
                src_img.close()
                self.root.after(0, lambda s=scan_im, m=meta: self._on_single_page_preview_done(s, m))
            except Exception as err:
                src_img.close()
                err_s = str(err)
                self.root.after(0, lambda msg=err_s: self._on_single_page_preview_error(msg))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_single_page_preview_done(self, scan_im: Image.Image, meta: dict):
        if self.trans_scan_pil is not None:
            try:
                self.trans_scan_pil.close()
            except Exception:
                pass
        self.trans_scan_pil = scan_im
        self.preview_trans_btn.configure(state=tk.NORMAL, text="🔍 Translate & Typeset This Page")

        orig = meta.get("original_text", "").strip()
        trans = meta.get("translated_text", "").strip()
        used = meta.get("engine_used", "")
        blocks_n = len(meta.get("blocks") or [])

        self.trans_text_box.delete("1.0", tk.END)
        summary = f"[{used} — {blocks_n} speech bubble/caption block(s)]\n"
        if orig:
            summary += f"SOURCE: {orig.replace(chr(10), '  |  ')}\n"
        summary += f"TRANSLATED: {trans.replace(chr(10), '  |  ')}"
        self.trans_text_box.insert(tk.END, summary)
        self._redraw_translator_preview_canvas()

    def _on_single_page_preview_error(self, msg: str):
        self.preview_trans_btn.configure(state=tk.NORMAL, text="🔍 Translate & Typeset This Page")
        self.trans_text_box.delete("1.0", tk.END)
        self.trans_text_box.insert(tk.END, f"Error: {msg}")

    def _redraw_translator_preview_canvas(self):
        cv = self.trans_preview_canvas
        if not cv.winfo_exists():
            return
        cv.delete("all")
        cw = max(120, cv.winfo_width())
        ch = max(120, cv.winfo_height())
        fg_lbl = "#9ca3af" if self.dark_mode else "#475569"

        if self.trans_orig_pil is None:
            cv.create_text(cw // 2, ch // 2, text="No page loaded yet", fill=fg_lbl, font=("Segoe UI", 10))
            return

        mode = self.trans_view_mode_var.get()
        if mode == "split" and self.trans_scan_pil is not None:
            half_w = max(60, (cw - 18) // 2)
            avail_h = max(60, ch - 26)
            s1 = min(half_w / self.trans_orig_pil.width, avail_h / self.trans_orig_pil.height)
            r1 = self.trans_orig_pil.resize(
                (max(1, int(self.trans_orig_pil.width * s1)), max(1, int(self.trans_orig_pil.height * s1))),
                Image.Resampling.LANCZOS,
            )
            s2 = min(half_w / self.trans_scan_pil.width, avail_h / self.trans_scan_pil.height)
            r2 = self.trans_scan_pil.resize(
                (max(1, int(self.trans_scan_pil.width * s2)), max(1, int(self.trans_scan_pil.height * s2))),
                Image.Resampling.LANCZOS,
            )
            self.trans_orig_photo = ImageTk.PhotoImage(r1)
            self.trans_scan_photo = ImageTk.PhotoImage(r2)
            r1.close()
            r2.close()

            cv.create_text(cw // 4, 11, text="Original Scan", fill=fg_lbl, font=("Segoe UI", 8, "bold"))
            cv.create_image(cw // 4, 22 + avail_h // 2, image=self.trans_orig_photo, anchor=tk.CENTER)

            cv.create_text((cw * 3) // 4, 11, text="Translated & Typeset", fill="#38bdf8", font=("Segoe UI", 8, "bold"))
            cv.create_image((cw * 3) // 4, 22 + avail_h // 2, image=self.trans_scan_photo, anchor=tk.CENTER)
        else:
            show_scan = (mode == "translated" and self.trans_scan_pil is not None)
            src = self.trans_scan_pil if show_scan else self.trans_orig_pil
            avail_h = max(60, ch - 16)
            scale = min((cw - 16) / src.width, avail_h / src.height)
            resized = src.resize(
                (max(1, int(src.width * scale)), max(1, int(src.height * scale))),
                Image.Resampling.LANCZOS,
            )
            self.trans_orig_photo = ImageTk.PhotoImage(resized)
            resized.close()
            cv.create_image(cw // 2, ch // 2, image=self.trans_orig_photo, anchor=tk.CENTER)

    def start_translator_queue_batch(self):
        if self.is_processing:
            return
        sel = self.trans_tree.selection()
        if not sel:
            messagebox.showwarning("No Items Selected", "Select one or more PDFs or scan folders in the Translator queue on the left.", parent=self.root)
            return

        ok_out, custom_out = self._resolve_validated_custom_out()
        if not ok_out:
            return

        targets = [Path(iid) for iid in sel if Path(iid).exists()]
        if not targets:
            return

        quality = self.quality_var.get()
        dpi = self.dpi_var.get()
        overwrite = self.overwrite_var.get()
        trans_mode = self.trans_mode_var.get()
        src_code = self.src_lang_cb.get().split("(")[-1].replace(")", "").strip()
        dest_code = self.dest_lang_cb.get().split("(")[-1].replace(")", "").strip()
        engine = self.engine_var.get()
        ollama_model = self.ollama_model_var.get().strip()

        self.cancel_event.clear()
        self.is_processing = True
        self.trans_batch_btn.configure(state=tk.DISABLED, text="⏳ Translating...")
        self.start_btn.configure(state=tk.DISABLED)
        self.cancel_btn.configure(state=tk.NORMAL, text="⏹ Stop")

        self.update_current_progress(0, 1, "Initializing Translator...")
        self.update_overall_progress(0, len(targets), f"0 / {len(targets)} translated")

        threading.Thread(
            target=self._mixed_translation_worker,
            args=(targets, custom_out, overwrite, quality, dpi, trans_mode, src_code, dest_code, engine, ollama_model),
            daemon=True,
        ).start()

    def _mixed_translation_worker(self, targets, custom_out, overwrite, quality, dpi, trans_mode, src_code, dest_code, engine, ollama_model):
        total = len(targets)
        success_count = 0
        cancelled = False

        try:
            for idx, target in enumerate(targets, 1):
                if self.cancel_event.is_set():
                    cancelled = True
                    break

                name = target.name
                self.root.after(0, lambda iid=str(target): self._set_trans_status(iid, "Translating..."))
                self.update_overall_progress(idx - 1, total, f"Translating {idx}/{total}: '{name}'")

                def on_page_prog(cur, tot, msg, bname=name):
                    self.update_current_progress(cur, tot, f"'{bname}' — {msg}")

                try:
                    item_out = self._get_target_output_dir(target, custom_out)
                    if target.is_file() and target.suffix.lower() == ".pdf":
                        out_pdf, guide_data = translator.translate_pdf_file(
                            target,
                            output_dir=item_out,
                            overwrite=overwrite,
                            quality=quality,
                            mode=trans_mode,
                            src_lang=src_code,
                            dest_lang=dest_code,
                            engine=engine,
                            ollama_model=ollama_model,
                            dpi=dpi,
                            page_callback=on_page_prog,
                            cancel_event=self.cancel_event,
                        )
                    else:
                        out_pdf = None
                        guide_data = []
                        if trans_mode in ("replace", "both"):
                            out_pdf, guide_data = folder_to_pdf.create_translated_pdf(
                                target,
                                output_dir=item_out,
                                overwrite=overwrite,
                                quality=quality,
                                src_lang=src_code,
                                dest_lang=dest_code,
                                engine=engine,
                                ollama_model=ollama_model,
                                page_callback=on_page_prog,
                                cancel_event=self.cancel_event,
                            )
                            if trans_mode == "both" and guide_data:
                                translator.save_translation_guide(target.name, guide_data, item_out)
                        elif trans_mode == "guide":
                            imgs = folder_to_pdf.get_image_files_in_folder(target)
                            for p_i, img_p in enumerate(imgs, 1):
                                if self.cancel_event.is_set():
                                    cancelled = True
                                    break
                                on_page_prog(p_i, len(imgs), f"Page {p_i}/{len(imgs)}")
                                guide_data.append(
                                    translator.translate_page(
                                        img_p,
                                        src_lang=src_code,
                                        dest_lang=dest_code,
                                        engine=engine,
                                        ollama_model=ollama_model,
                                        page_name=img_p.name,
                                    )
                                )
                            if not cancelled and guide_data:
                                translator.save_translation_guide(target.name, guide_data, item_out)

                    if self.cancel_event.is_set():
                        cancelled = True
                        break

                    if out_pdf or (trans_mode == "guide" and guide_data):
                        success_count += 1
                        self.root.after(0, lambda iid=str(target): self._set_trans_status(iid, "Translated ✓"))
                        self.root.after(0, lambda iid=str(target): self._set_pdf_status(iid, "Translated ✓"))
                        if out_pdf:
                            self.log(f"✓ Saved translated book: {out_pdf.name}")
                    else:
                        self.root.after(0, lambda iid=str(target): self._set_trans_status(iid, "Skipped"))
                except Exception as err:
                    self.log(f"[!] Error translating '{name}': {err}")
                    self.root.after(0, lambda iid=str(target): self._set_trans_status(iid, "Error ✗"))

                self.update_overall_progress(idx, total, f"{idx} / {total} completed")
        finally:
            self.root.after(0, lambda: self.trans_batch_btn.configure(state=tk.NORMAL, text="🌐 Translate Selected Queue Items"))
            self.root.after(0, lambda c=cancelled: self._on_processing_complete(cancelled=c))

    def _set_trans_status(self, iid: str, status_text: str):
        for d in self.trans_queue_data:
            if d["iid"] == iid:
                d["status"] = status_text
                break
        if self.trans_tree.exists(iid):
            self.trans_tree.set(iid, "status", status_text)

    def open_translated_counterpart_in_reader(self):
        sel = self.trans_tree.selection()
        if not sel:
            messagebox.showinfo("Open Translated Book", "Select an item in the Translator queue first.", parent=self.root)
            return
        src = Path(sel[0])
        out_dir = self._get_target_output_dir(src, self._resolve_validated_custom_out()[1])
        stem = src.stem if src.is_file() else src.name
        cand = out_dir / f"{stem} [English Translated].pdf"
        if cand.is_file():
            self.load_book_in_reader_tab(cand, switch_tab=True)
        elif src.exists():
            self.load_book_in_reader_tab(src, switch_tab=True)

    # ==========================================================================
    # CORE CONVERTER, LIBRARY, DUPLICATES & EXTERNAL APP HELPERS
    # ==========================================================================

    def _on_toggle_delete_source(self):
        if self.delete_source_var.get():
            confirm = messagebox.askyesno(
                "Confirm Opt-In Source Deletion",
                "CAUTION: Raw scan folders will be deleted after their PDF has been compiled and verified.\n\nEnable automatic source folder deletion?",
                default="no",
            )
            if not confirm:
                self.delete_source_var.set(False)

    def _on_toggle_delete_orig_pdf(self):
        if self.delete_orig_pdf_var.get():
            confirm = messagebox.askyesno(
                "Confirm Original PDF Deletion Setting",
                "Original lower-resolution PDFs will be safely moved to the Windows Recycle Bin once their 300 DPI PDF is verified.\n\nEnable this setting?",
                default="no",
            )
            if not confirm:
                self.delete_orig_pdf_var.set(False)

    def cancel_processing(self):
        if self.is_processing and not self.cancel_event.is_set():
            self.cancel_event.set()
            self.cancel_btn.configure(state=tk.DISABLED, text="Stopping...")
            self.log("🛑 Cancellation requested — cleaning up temporary files...")
            self.update_current_progress(0, 1, "Cancelling...")

    def _update_action_button_text(self):
        tab_idx = 0
        try:
            tab_idx = self.left_notebook.index(self.left_notebook.select())
        except Exception:
            pass
        if tab_idx == 0:
            if hasattr(self, "batch_mode_var") and self.batch_mode_var.get() == "combine":
                self.start_btn.configure(text="📚 Combine Selected Folders into 1 PDF")
            else:
                self.start_btn.configure(text="🚀 Convert Selected Folders to PDFs")
        else:
            self.start_btn.configure(text="🌐 Translate Selected PDF Files")

    def _on_notebook_tab_changed(self, _event=None):
        self._update_action_button_text()

    def _toggle_output_entry(self):
        is_custom = not self.output_same_var.get()
        state = tk.NORMAL if is_custom else tk.DISABLED
        self.custom_output_entry.configure(state=state)
        self.custom_output_btn.configure(state=state)
        if hasattr(self, "preserve_dir_cb"):
            self.preserve_dir_cb.configure(state=state)

    def log(self, message: str):
        timestamp = time.strftime("[%H:%M:%S] ")
        formatted = timestamp + message
        self.log_queue.put(formatted)
        try:
            with open(ACTIVITY_LOG_PATH, "a", encoding="utf-8") as f:
                f.write(formatted + "\n")
        except Exception:
            pass

    def _start_log_consumer(self):
        try:
            while True:
                msg = self.log_queue.get_nowait()
                self.log_text.insert(tk.END, msg + "\n")
                self.log_text.see(tk.END)
        except queue.Empty:
            pass
        self.root.after(100, self._start_log_consumer)

    def update_current_progress(self, current: int, total: int, status_text: str = ""):
        def _update():
            self.current_progress_bar.configure(maximum=max(1, total), value=current)
            percent = (current / total * 100.0) if total > 0 else 0.0
            self.current_percent_lbl.configure(text=f"{percent:.0f}%")
            if status_text:
                self.current_book_lbl.configure(text=status_text[:68])
        self.root.after(0, _update)

    def update_overall_progress(self, current: int, total: int, status_text: str = ""):
        def _update():
            self.overall_progress_bar.configure(maximum=max(1, total), value=current)
            percent = (current / total * 100.0) if total > 0 else 0.0
            self.overall_percent_lbl.configure(text=f"{percent:.0f}%")
            if status_text:
                self.overall_book_lbl.configure(text=status_text[:54])
        self.root.after(0, _update)

    def browse_directory(self):
        selected = filedialog.askdirectory(initialdir=self.current_dir, title="Select Books Workspace Directory")
        if selected:
            self.current_dir = Path(selected)
            self.dir_entry.delete(0, tk.END)
            self.dir_entry.insert(0, str(self.current_dir))
            self._save_settings()
            self.scan_books()

    def browse_output_directory(self):
        selected = filedialog.askdirectory(initialdir=self.current_dir, title="Select Custom Output Directory")
        if selected:
            self.custom_output_entry.delete(0, tk.END)
            self.custom_output_entry.insert(0, selected)
            self._save_settings()

    def _get_target_output_dir(self, item: Path, custom_out: Path | None) -> Path:
        if not custom_out:
            return item.parent
        preserve = self.preserve_dir_var.get() if hasattr(self, "preserve_dir_var") else True
        if preserve and hasattr(self, "current_dir") and self.current_dir:
            try:
                rel = item.parent.relative_to(self.current_dir)
                return (custom_out / rel).resolve()
            except Exception:
                pass
        return custom_out.resolve()

    def _set_folder_status(self, iid: str, status_text: str):
        for item in self.folder_items_data:
            if item["iid"] == iid:
                item["status"] = status_text
                break
        if self.folder_tree.exists(iid):
            self.folder_tree.set(iid, "status", status_text)

    def _set_pdf_status(self, iid: str, status_text: str):
        for item in self.pdf_items_data:
            if item["iid"] == iid:
                item["status"] = status_text
                break
        if self.pdf_tree.exists(iid):
            self.pdf_tree.set(iid, "status", status_text)

    def _apply_folder_filter(self):
        selected_filter = self.folder_dir_filter_var.get()
        self.folder_tree.delete(*self.folder_tree.get_children())
        visible_count = 0
        is_all = selected_filter.startswith("All Directories") or not selected_filter
        for item in self.folder_items_data:
            if is_all or item["dir"] == selected_filter:
                self.folder_tree.insert("", tk.END, iid=item["iid"], values=(item["name"], item["dir"], item["content"], item["status"]))
                visible_count += 1
        total = len(self.folder_items_data)
        if not is_all:
            self.folder_count_lbl.config(text=f"{visible_count}/{total} shown")
        else:
            folders_cnt = sum(1 for d in self.folder_items_data if not d.get("is_archive"))
            self.folder_count_lbl.config(text=f"{folders_cnt} folders, {total - folders_cnt} archives")

    def _clear_folder_filter(self):
        values = self.folder_dir_filter_cb.cget("values")
        self.folder_dir_filter_var.set(values[0] if values else "All Directories")
        self._apply_folder_filter()

    def _select_all_in_folder_dir(self):
        visible = self.folder_tree.get_children()
        if visible:
            self.folder_tree.selection_set(visible)

    def _apply_pdf_filter(self):
        selected_filter = self.pdf_dir_filter_var.get()
        self.pdf_tree.delete(*self.pdf_tree.get_children())
        visible_count = 0
        is_all = selected_filter.startswith("All Directories") or not selected_filter
        for item in self.pdf_items_data:
            if is_all or item["dir"] == selected_filter:
                self.pdf_tree.insert("", tk.END, iid=item["iid"], values=(item["name"], item["dir"], item["pages"], item["status"]))
                visible_count += 1
        total = len(self.pdf_items_data)
        self.pdf_count_lbl.config(text=f"{visible_count}/{total} shown" if not is_all else f"{total} PDFs")

    def _clear_pdf_filter(self):
        values = self.pdf_dir_filter_cb.cget("values")
        self.pdf_dir_filter_var.set(values[0] if values else "All Directories")
        self._apply_pdf_filter()

    def _select_all_in_pdf_dir(self):
        visible = self.pdf_tree.get_children()
        if visible:
            self.pdf_tree.selection_set(visible)

    def add_custom_pdfs(self):
        files = filedialog.askopenfilenames(
            initialdir=self.current_dir,
            title="Select PDF Files",
            filetypes=[("PDF Documents", "*.pdf"), ("All Files", "*.*")],
        )
        if files:
            added_count = 0
            for f_str in files:
                p = Path(f_str)
                if not any(item["iid"] == str(p) for item in self.pdf_items_data):
                    page_cnt = translator.get_pdf_page_count(p)
                    try:
                        rel = str(p.parent.relative_to(self.current_dir))
                        dir_display = "(Root Directory)" if rel == "." else rel
                    except Exception:
                        dir_display = p.parent.name
                    self.pdf_items_data.append({
                        "iid": str(p),
                        "name": p.name,
                        "dir": dir_display,
                        "pages": page_cnt,
                        "status": "Ready",
                    })
                    added_count += 1

            if added_count:
                pdf_dirs = sorted({d["dir"] for d in self.pdf_items_data}, key=lambda s: (s != "(Root Directory)", s.lower()))
                self.pdf_dir_filter_cb["values"] = [f"All Directories ({len(self.pdf_items_data)})"] + pdf_dirs
                self._apply_pdf_filter()
                self._refresh_book_selector_combos()
                for f_str in files:
                    if self.pdf_tree.exists(f_str):
                        self.pdf_tree.selection_add(f_str)
                self.log(f"Added {added_count} PDF file(s) to library.")

    def scan_books(self):
        p_str = self.dir_entry.get().strip()
        root_path = Path(p_str)
        if not root_path.exists() or not root_path.is_dir():
            messagebox.showerror("Invalid Directory", f"The directory does not exist:\n{root_path}")
            return

        self.current_dir = root_path
        self.folder_tree.delete(*self.folder_tree.get_children())
        self.pdf_tree.delete(*self.pdf_tree.get_children())
        self.folder_items_data = []
        self.pdf_items_data = []
        self.log(f"Scanning '{root_path}'...")

        folders = folder_to_pdf.find_image_folders(root_path, recursive=True)
        archives = folder_to_pdf.find_comic_archives(root_path, recursive=True)
        self.discovered_folders = folders + archives
        folder_dirs = set()

        for f in folders:
            images = folder_to_pdf.get_image_files_in_folder(f)
            pdf_path = f.parent / f"{f.name}.pdf"
            status = "Already Converted" if pdf_path.exists() else "Ready"
            try:
                rel = str(f.parent.relative_to(root_path))
                dir_display = "(Root Directory)" if rel == "." else rel
            except Exception:
                dir_display = f.parent.name
            folder_dirs.add(dir_display)
            self.folder_items_data.append({
                "iid": str(f),
                "name": f.name,
                "dir": dir_display,
                "content": f"{len(images)} imgs",
                "status": status,
                "is_archive": False,
            })

        for a in archives:
            pdf_path = a.parent / f"{a.stem}.pdf"
            status = "Already Converted" if pdf_path.exists() else "Ready"
            try:
                rel = str(a.parent.relative_to(root_path))
                dir_display = "(Root Directory)" if rel == "." else rel
            except Exception:
                dir_display = a.parent.name
            folder_dirs.add(dir_display)
            self.folder_items_data.append({
                "iid": str(a),
                "name": a.name,
                "dir": dir_display,
                "content": f"{a.suffix.upper()[1:]} Comic",
                "status": status,
                "is_archive": True,
            })

        sorted_folder_dirs = sorted(folder_dirs, key=lambda s: (s != "(Root Directory)", s.lower()))
        folder_filter_options = [f"All Directories ({len(self.folder_items_data)})"] + sorted_folder_dirs
        self.folder_dir_filter_cb["values"] = folder_filter_options
        self.folder_dir_filter_var.set(folder_filter_options[0])
        self._apply_folder_filter()

        pdfs = folder_to_pdf.find_pdf_files(root_path, recursive=True)
        self.discovered_pdfs = pdfs
        pdf_dirs = set()

        for p in pdfs:
            t_pdf = p.parent / f"{p.stem} [English Translated].pdf"
            h_pdf = p.parent / f"{p.stem} [300 DPI].pdf"
            is_300, _reason = folder_to_pdf.is_pdf_already_300_dpi(p)
            has_300 = h_pdf.exists() or is_300

            if t_pdf.exists() and has_300:
                status = "Translated & 300 DPI ✓"
            elif t_pdf.exists():
                status = "Already Translated"
            elif has_300:
                status = "Already 300 DPI ✓"
            else:
                status = "Ready"
            pages = translator.get_pdf_page_count(p)
            try:
                rel = str(p.parent.relative_to(root_path))
                dir_display = "(Root Directory)" if rel == "." else rel
            except Exception:
                dir_display = p.parent.name
            pdf_dirs.add(dir_display)
            self.pdf_items_data.append({
                "iid": str(p),
                "name": p.name,
                "dir": dir_display,
                "pages": pages,
                "status": status,
            })

        sorted_pdf_dirs = sorted(pdf_dirs, key=lambda s: (s != "(Root Directory)", s.lower()))
        pdf_filter_options = [f"All Directories ({len(self.pdf_items_data)})"] + sorted_pdf_dirs
        self.pdf_dir_filter_cb["values"] = pdf_filter_options
        self.pdf_dir_filter_var.set(pdf_filter_options[0])
        self._apply_pdf_filter()

        self._refresh_book_selector_combos()
        self.trans_queue_data.clear()
        self.sync_translator_queue_from_library(silent=True)

        self.log(f"Found {len(folders)} folder(s), {len(archives)} archive(s), and {len(pdfs)} PDF(s).")
        self.update_current_progress(0, 1, f"Ready — {len(folders) + len(archives)} folders/archives, {len(pdfs)} PDFs")

        tab_idx = self.left_notebook.index(self.left_notebook.select())
        if tab_idx == 0:
            self.folder_tree.selection_set(self.folder_tree.get_children())
        else:
            self.pdf_tree.selection_set(self.pdf_tree.get_children())

    def start_processing(self):
        if self.is_processing:
            return
        tab_idx = self.left_notebook.index(self.left_notebook.select())
        if tab_idx == 0:
            self._start_folder_conversion()
        else:
            self._start_pdf_translation()

    def _resolve_validated_custom_out(self) -> tuple[bool, Path | None]:
        if self.output_same_var.get():
            return True, None
        raw = self.custom_output_entry.get().strip()
        if not raw:
            messagebox.showwarning("Custom Output Empty", "Choose a custom output directory or select 'Save alongside source book'.")
            return False, None
        cand = Path(raw)
        if cand.anchor and not Path(cand.anchor).exists():
            messagebox.showerror("Output Drive Unavailable", f"The configured drive does not exist:\n{cand}")
            return False, None
        return True, cand

    def _start_folder_conversion(self):
        selected_ids = self.folder_tree.selection()
        if not selected_ids:
            messagebox.showwarning("No Items Selected", "Select one or more scan folders or comic archives from the list.")
            return

        ok_out, custom_out = self._resolve_validated_custom_out()
        if not ok_out:
            return

        items_to_convert = [Path(iid) for iid in selected_ids]
        quality = self.quality_var.get()
        overwrite = self.overwrite_var.get()
        enable_trans = self.enable_trans_var.get()
        trans_mode = self.trans_mode_var.get()
        src_code = self.src_lang_cb.get().split("(")[-1].replace(")", "").strip()
        dest_code = self.dest_lang_cb.get().split("(")[-1].replace(")", "").strip()
        engine = self.engine_var.get()
        ollama_model = self.ollama_model_var.get().strip()

        if not overwrite:
            existing_items = []
            for item in items_to_convert:
                stem_name = item.stem if item.is_file() else item.name
                target_pdf = self._get_target_output_dir(item, custom_out) / f"{stem_name}.pdf"
                if target_pdf.exists():
                    existing_items.append(item.name)

            if existing_items:
                preview = "\n".join([f"• {name}" for name in existing_items[:8]])
                if len(existing_items) > 8:
                    preview += f"\n... and {len(existing_items) - 8} more."
                choice = messagebox.askyesnocancel(
                    "Existing PDFs Detected",
                    f"{len(existing_items)} of {len(items_to_convert)} item(s) already have PDFs:\n\n{preview}\n\n"
                    "• Yes = OVERWRITE existing PDFs\n• No = SKIP existing PDFs\n• Cancel = Abort",
                    default="no",
                )
                if choice is None:
                    return
                if choice is True:
                    overwrite = True

        delete_source = self.delete_source_var.get()
        if delete_source:
            if not messagebox.askyesno(
                "Confirm Source Deletion",
                f"Delete {len(items_to_convert)} source folder(s)/archive(s) after verified PDF creation?",
                default="no",
            ):
                return

        batch_mode = self.batch_mode_var.get()
        if batch_mode == "combine" and len(items_to_convert) > 1:
            common_parent = items_to_convert[0].parent
            suggested = common_parent.name if common_parent.name and len(common_parent.name) > 1 else items_to_convert[0].stem
            combined_title = simpledialog.askstring(
                "Combine Folders into 1 PDF",
                f"Enter title for the combined PDF ({len(items_to_convert)} items):",
                initialvalue=suggested,
                parent=self.root,
            )
            if not combined_title or not combined_title.strip():
                return
            combined_filename = combined_title.strip()
            if not combined_filename.lower().endswith(".pdf"):
                combined_filename += ".pdf"

            target_pdf = (custom_out if custom_out else common_parent) / combined_filename
            if target_pdf.exists() and not overwrite:
                if not messagebox.askyesno("PDF Exists", f"'{combined_filename}' already exists. Overwrite?", default="no"):
                    return
                overwrite = True

            self.cancel_event.clear()
            self.is_processing = True
            self.start_btn.configure(state=tk.DISABLED, text="⏳ Combining...")
            self.cancel_btn.configure(state=tk.NORMAL, text="⏹ Stop")
            threading.Thread(
                target=self._combine_worker_process,
                args=(items_to_convert, target_pdf, overwrite, quality, delete_source),
                daemon=True,
            ).start()
            return

        self.cancel_event.clear()
        self.is_processing = True
        self.start_btn.configure(state=tk.DISABLED, text="⏳ Converting...")
        self.cancel_btn.configure(state=tk.NORMAL, text="⏹ Stop")
        self.update_current_progress(0, 1, "Starting conversion...")
        self.update_overall_progress(0, len(items_to_convert), f"0 / {len(items_to_convert)} completed")

        threading.Thread(
            target=self._folder_worker_process,
            args=(items_to_convert, custom_out, overwrite, quality, enable_trans, trans_mode, src_code, dest_code, engine, ollama_model, delete_source),
            daemon=True,
        ).start()

    def _folder_worker_process(self, items, custom_out, overwrite, quality, enable_trans, trans_mode, src_code, dest_code, engine, ollama_model, delete_source):
        total = len(items)
        success_count = 0
        cancelled = False

        try:
            for idx, item in enumerate(items, 1):
                if self.cancel_event.is_set():
                    cancelled = True
                    break

                item_name = item.name
                is_archive = item.is_file() and item.suffix.lower() in folder_to_pdf.ARCHIVE_EXTENSIONS
                self.update_overall_progress(idx - 1, total, f"{idx}/{total}: '{item_name}'")

                def on_page_progress(cur, tot, msg, nm=item_name):
                    self.update_current_progress(cur, tot, f"'{nm}' — {msg}")

                item_out = self._get_target_output_dir(item, custom_out)
                if is_archive:
                    pdf_path = folder_to_pdf.convert_cbr_to_pdf(
                        item, output_dir=item_out, overwrite=overwrite, quality=quality,
                        page_callback=on_page_progress, cancel_event=self.cancel_event, delete_source=delete_source,
                    )
                else:
                    pdf_path = folder_to_pdf.convert_folder_to_pdf(
                        item, output_dir=item_out, overwrite=overwrite, quality=quality,
                        page_callback=on_page_progress, cancel_event=self.cancel_event, delete_source=delete_source,
                    )

                if self.cancel_event.is_set():
                    cancelled = True
                    break

                if pdf_path:
                    success_count += 1
                    st = "Converted (Deleted) ✓" if (delete_source and not item.exists()) else "Converted ✓"
                    self.root.after(0, lambda it=item, s=st: self._set_folder_status(str(it), s))

                    if enable_trans and not is_archive and item.exists():
                        if trans_mode in ("replace", "both"):
                            t_pdf, page_data = folder_to_pdf.create_translated_pdf(
                                item, output_dir=item_out, overwrite=overwrite, quality=quality,
                                src_lang=src_code, dest_lang=dest_code, engine=engine, ollama_model=ollama_model,
                                page_callback=on_page_progress, cancel_event=self.cancel_event,
                            )
                            if trans_mode == "both" and page_data:
                                translator.save_translation_guide(item.name, page_data, item_out)
                        elif trans_mode == "guide":
                            imgs = folder_to_pdf.get_image_files_in_folder(item)
                            page_translations = [
                                translator.translate_page(p, src_lang=src_code, dest_lang=dest_code, engine=engine, ollama_model=ollama_model)
                                for p in imgs
                            ]
                            translator.save_translation_guide(item.name, page_translations, item_out)
                else:
                    self.root.after(0, lambda it=item: self._set_folder_status(str(it), "Skipped"))

                self.update_overall_progress(idx, total, f"{idx} / {total} completed")
        finally:
            self.root.after(0, lambda c=cancelled: self._on_processing_complete(cancelled=c))

    def start_processing_separate(self):
        self.batch_mode_var.set("separate")
        self._update_action_button_text()
        self.start_processing()

    def start_processing_combine(self):
        self.batch_mode_var.set("combine")
        self._update_action_button_text()
        self.start_processing()

    def _combine_worker_process(self, items, target_pdf, overwrite, quality, delete_source):
        try:
            def on_page_progress(cur, tot, msg):
                self.update_current_progress(cur, tot, msg)
                self.update_overall_progress(cur, tot, f"Pages: {cur}/{tot}")

            pdf_path = folder_to_pdf.convert_multiple_folders_to_single_pdf(
                items, target_pdf, overwrite=overwrite, quality=quality,
                page_callback=on_page_progress, cancel_event=self.cancel_event, delete_source=delete_source,
            )
            if pdf_path and pdf_path.exists():
                self.log(f"✓ Combined {len(items)} folders into: {pdf_path.name}")
                for it in items:
                    self.root.after(0, lambda itm=it: self._set_folder_status(str(itm), "Combined ✓"))
        except Exception as e:
            self.log(f"Error combining folders: {e}")
        finally:
            self.root.after(0, lambda: self._on_processing_complete(cancelled=self.cancel_event.is_set()))

    def _start_pdf_translation(self):
        self.send_selected_pdfs_to_translator()
        self.start_translator_queue_batch()

    def start_pdf_high_dpi_rerender(self):
        if self.is_processing:
            return
        selected_ids = self.pdf_tree.selection()
        if not selected_ids:
            self.left_notebook.select(1)
            messagebox.showinfo("Select PDF(s)", "Select one or more PDF files in the 'Existing PDFs' list to upgrade to 300 DPI.")
            return

        ok_out, custom_out = self._resolve_validated_custom_out()
        if not ok_out:
            return

        pdfs_to_process = [Path(iid) for iid in selected_ids]
        quality = self.quality_var.get()
        overwrite = self.overwrite_var.get()
        target_dpi = 300

        if not overwrite:
            already_300 = []
            for p in pdfs_to_process:
                t_pdf = self._get_target_output_dir(p, custom_out) / f"{p.stem} [{target_dpi} DPI].pdf"
                if t_pdf.exists():
                    already_300.append((p.name, "[300 DPI] file exists"))
                else:
                    is_300, reason = folder_to_pdf.is_pdf_already_300_dpi(p, threshold_dpi=target_dpi - 5)
                    if is_300:
                        already_300.append((p.name, reason))
            if already_300:
                preview = "\n".join([f"• {n} ({r})" for n, r in already_300[:6]])
                choice = messagebox.askyesnocancel(
                    "Already 300 DPI Detected",
                    f"{len(already_300)} PDF(s) are already 300 DPI:\n\n{preview}\n\n"
                    "• Yes = Force Re-render All\n• No = Skip Already-300 DPI\n• Cancel = Abort",
                    default="no",
                )
                if choice is None:
                    return
                if choice is True:
                    overwrite = True
                else:
                    skip_names = {n for n, _ in already_300}
                    pdfs_to_process = [p for p in pdfs_to_process if p.name not in skip_names]
                    if not pdfs_to_process:
                        return

        self.cancel_event.clear()
        self.is_processing = True
        self.start_btn.configure(state=tk.DISABLED)
        self.rerender_300_btn.configure(state=tk.DISABLED, text="⏳ Upgrading to 300 DPI...")
        self.cancel_btn.configure(state=tk.NORMAL, text="⏹ Stop")

        delete_orig = self.delete_orig_pdf_var.get()
        threading.Thread(
            target=self._pdf_high_dpi_worker_process,
            args=(pdfs_to_process, custom_out, overwrite, quality, target_dpi, delete_orig),
            daemon=True,
        ).start()

    def _pdf_high_dpi_worker_process(self, pdfs, custom_out, overwrite, quality, target_dpi, delete_orig=False):
        total = len(pdfs)
        cancelled = False
        try:
            for idx, pdf_p in enumerate(pdfs, 1):
                if self.cancel_event.is_set():
                    cancelled = True
                    break
                pdf_name = pdf_p.name
                self.update_overall_progress(idx - 1, total, f"{idx}/{total}: '{pdf_name}'")
                out_dir = self._get_target_output_dir(pdf_p, custom_out)

                def on_page_progress(cur, tot, msg, nm=pdf_name):
                    self.update_current_progress(cur, tot, f"'{nm}' — {msg}")

                out_pdf = folder_to_pdf.convert_pdf_to_high_dpi(
                    pdf_p, output_dir=out_dir, target_dpi=target_dpi, quality=quality,
                    overwrite=overwrite, page_callback=on_page_progress, cancel_event=self.cancel_event, delete_source=delete_orig,
                )
                if self.cancel_event.is_set():
                    cancelled = True
                    break
                if out_pdf:
                    st = f"{target_dpi} DPI ✓"
                    self.root.after(0, lambda p=pdf_p, s=st: self._set_pdf_status(str(p), s))
                self.update_overall_progress(idx, total, f"{idx} / {total} completed")
        finally:
            self.root.after(0, lambda c=cancelled: self._on_processing_complete(cancelled=c))

    def _on_processing_complete(self, cancelled=False):
        self.is_processing = False
        self.cancel_event.clear()
        self.cancel_btn.configure(state=tk.DISABLED, text="⏹ Stop")
        self.rerender_300_btn.configure(state=tk.NORMAL, text="✨ Upgrade Selected PDF(s) to Crisp 300 DPI")
        self.start_btn.configure(state=tk.NORMAL)
        self._update_action_button_text()
        if cancelled:
            self.update_current_progress(0, 1, "Cancelled by user.")
            messagebox.showwarning("Cancelled", "Operation cancelled. Temporary working files were cleaned up.")
        else:
            self.update_current_progress(100, 100, "Finished ✓")
            messagebox.showinfo("Complete", "Batch processing completed successfully!")

    def open_output_folder(self):
        target = self.current_dir
        if not self.output_same_var.get():
            custom = self.custom_output_entry.get().strip()
            if custom and Path(custom).exists():
                target = Path(custom)
        if target.exists():
            os.startfile(str(target))

    def delete_selected_pdfs(self):
        selected_ids = self.pdf_tree.selection()
        if not selected_ids:
            return
        paths = [Path(iid) for iid in selected_ids if Path(iid).exists()]
        if not paths:
            return
        size_str = folder_to_pdf.format_size(sum(p.stat().st_size for p in paths))
        if not messagebox.askyesno(
            "Move PDFs to Recycle Bin",
            f"Move {len(paths)} selected PDF(s) ({size_str}) to the Windows Recycle Bin?",
            icon="warning",
            default="no",
        ):
            return
        for p in paths:
            folder_to_pdf.safe_delete_path(p, to_trash=True)
        self.scan_books()

    def delete_selected_folders(self):
        selected_ids = self.folder_tree.selection()
        if not selected_ids:
            return
        paths = [Path(iid) for iid in selected_ids if Path(iid).exists()]
        if not paths:
            return
        if not messagebox.askyesno(
            "Move Items to Recycle Bin",
            f"Move {len(paths)} selected folder(s)/archive(s) to the Windows Recycle Bin?",
            icon="warning",
            default="no",
        ):
            return
        for p in paths:
            folder_to_pdf.safe_delete_path(p, to_trash=True)
        self.scan_books()

    # ==========================================================================
    # READER, PAGE EDITOR, SPRITE STUDIO & EXTERNAL APP BRIDGES
    # ==========================================================================

    def open_selected_folder_in_reader(self):
        sel = self.folder_tree.selection()
        if not sel:
            self.program_notebook.select(self.tab_reader)
            return
        self.load_book_in_reader_tab(Path(sel[0]), switch_tab=True)

    def open_selected_pdf_in_reader(self):
        sel = self.pdf_tree.selection()
        if not sel:
            self.program_notebook.select(self.tab_reader)
            return
        self.load_book_in_reader_tab(Path(sel[0]), switch_tab=True)

    def open_selected_folder_in_editor(self):
        sel = self.folder_tree.selection()
        if not sel:
            self.program_notebook.select(self.tab_editor)
            return
        if len(sel) >= 2 and Path(sel[1]).exists():
            self.load_book_in_editor_tab(Path(sel[0]), switch_tab=True)
            self.load_second_book_in_split_editor(Path(sel[1]), switch_tab=False)
            return
        chosen = Path(sel[0])
        # If Book 1 is already open on a different book, open this 2nd book side-by-side so BOTH are open in Edit!
        if (
            self.embedded_editor_panel is not None
            and self.embedded_editor_panel.book_source.resolve() != chosen.resolve()
        ):
            self.load_second_book_in_split_editor(chosen, switch_tab=True)
        else:
            self.load_book_in_editor_tab(chosen, switch_tab=True)

    def open_selected_pdf_in_editor(self):
        sel = self.pdf_tree.selection()
        if not sel:
            self.program_notebook.select(self.tab_editor)
            return
        if len(sel) >= 2 and Path(sel[1]).exists():
            self.load_book_in_editor_tab(Path(sel[0]), switch_tab=True)
            self.load_second_book_in_split_editor(Path(sel[1]), switch_tab=False)
            return
        chosen = Path(sel[0])
        # If PDF 1 is already open in Edit on a different PDF, automatically open PDF 2 side-by-side!
        if (
            self.embedded_editor_panel is not None
            and self.embedded_editor_panel.book_source.resolve() != chosen.resolve()
        ):
            self.load_second_book_in_split_editor(chosen, switch_tab=True)
        else:
            self.load_book_in_editor_tab(chosen, switch_tab=True)

    def popout_selected_in_editor_window(self, from_folders: bool = False):
        tree = self.folder_tree if from_folders else self.pdf_tree
        sel = tree.selection()
        if not sel:
            return
        from book_editor import BookEditorWindow
        for iid in sel[:2]:
            p = Path(iid)
            if p.exists():
                win = BookEditorWindow(
                    self.root,
                    p,
                    dark_mode=self.dark_mode,
                    on_save_callback=lambda _s: self.scan_books(),
                )
                win.focus_set()

    def open_selected_pdf_in_split_editor(self):
        sel = self.pdf_tree.selection()
        if not sel:
            self.program_notebook.select(self.tab_editor)
            self.toggle_split_editor_view()
            return
        if self.embedded_editor_panel is None and len(sel) >= 2:
            self.load_book_in_editor_tab(Path(sel[0]), switch_tab=True)
            self.load_second_book_in_split_editor(Path(sel[1]), switch_tab=False)
        elif self.embedded_editor_panel is None:
            self.load_book_in_editor_tab(Path(sel[0]), switch_tab=True)
            self._ensure_split_editor_visible()
        else:
            self.load_second_book_in_split_editor(Path(sel[0]), switch_tab=True)

    def open_selected_folder_in_split_editor(self):
        sel = self.folder_tree.selection()
        if not sel:
            self.program_notebook.select(self.tab_editor)
            self.toggle_split_editor_view()
            return
        if self.embedded_editor_panel is None and len(sel) >= 2:
            self.load_book_in_editor_tab(Path(sel[0]), switch_tab=True)
            self.load_second_book_in_split_editor(Path(sel[1]), switch_tab=False)
        elif self.embedded_editor_panel is None:
            self.load_book_in_editor_tab(Path(sel[0]), switch_tab=True)
            self._ensure_split_editor_visible()
        else:
            self.load_second_book_in_split_editor(Path(sel[0]), switch_tab=True)

    def register_windows_reader(self):
        reg_script = SCRIPT_DIR / "register_windows_reader.bat"
        if reg_script.is_file():
            subprocess.Popen(["cmd.exe", "/c", str(reg_script)], creationflags=subprocess.CREATE_NEW_CONSOLE)
            self.log("Launched Windows Reader file-association setup.")

    def _find_sprite_studio_script(self) -> Path | None:
        for cand in (
            SCRIPT_DIR.parent / "Sprites" / "sprite_anatomy_studio.py",
            self.current_dir / "Sprites" / "sprite_anatomy_studio.py",
            Path(r"D:\Books\Sprites\sprite_anatomy_studio.py"),
        ):
            if cand.is_file():
                return cand
        return None

    def open_sprite_anatomy_studio(self, target_path: Path | None = None, builder_mode: bool = False):
        cand = self._find_sprite_studio_script()
        if not cand:
            messagebox.showwarning("Studio Not Found", "Could not locate 'sprite_anatomy_studio.py' in your Sprites folder.")
            return
        cmd = [sys.executable, str(cand), "--dark" if self.dark_mode else "--light"]
        if builder_mode:
            cmd.append("--builder")
        if target_path is not None and Path(target_path).exists():
            cmd.extend(["--open", str(target_path)])
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        subprocess.Popen(cmd, cwd=str(cand.parent), creationflags=flags)
        self.log(f"🧩 Launched Sprite & Anatomy Studio ({'Builder' if builder_mode else 'Splitter'}).")

    def _send_active_library_selection_to_studio(self):
        tab_idx = self.left_notebook.index(self.left_notebook.select())
        sel = self.folder_tree.selection() if tab_idx == 0 else self.pdf_tree.selection()
        target = Path(sel[0]) if sel else None
        self.open_sprite_anatomy_studio(target_path=target)

    def _launch_aseprite_direct(self):
        ase = dnd_helper.find_aseprite_path()
        if ase:
            subprocess.Popen([str(ase)])
            self.log(f"👾 Launched Aseprite ({ase}).")
        else:
            messagebox.showinfo("Aseprite Not Found", "Could not auto-detect Aseprite.exe on this PC.")

    def _export_files_or_pdf_pages_as_pngs(self, source_files: list[Path], app_label: str) -> list[Path]:
        """Converts any selected image files (JPG, WEBP, BMP, TIFF, PNG) or PDF page ranges into lossless 300 DPI PNGs."""
        out_paths: list[Path] = []
        for idx, fp in enumerate(source_files, 1):
            if not fp.exists():
                continue
            if fp.is_dir():
                imgs = folder_to_pdf.get_image_files_in_folder(fp)
                if imgs:
                    out_paths.append(dnd_helper.export_page_as_png(imgs[0], page_number=1, book_title=fp.name))
                continue
            ext = fp.suffix.lower()
            if ext in (".ase", ".aseprite") and app_label == "Aseprite":
                out_paths.append(fp)
            elif ext == ".pdf":
                total_p = max(1, translator.get_pdf_page_count(fp))
                spec = "1"
                if total_p > 1:
                    asked = simpledialog.askstring(
                        f"Export PDF Pages as PNG to {app_label}",
                        f"'{fp.name}' has {total_p} pages.\nEnter page or range to export as lossless PNG (e.g. 1, 1-4, 1,3,5):",
                        initialvalue="1",
                        parent=self.root,
                    )
                    if not asked:
                        continue
                    spec = asked
                for p_i in self._parse_page_spec(spec, total_p):
                    out_paths.append(dnd_helper.export_page_as_png((fp, p_i), page_number=p_i + 1, book_title=fp.stem, dpi=300))
            elif ext in folder_to_pdf.IMAGE_EXTENSIONS or ext in (".gif", ".tif", ".tiff"):
                out_paths.append(dnd_helper.export_page_as_png(fp, page_number=idx, book_title=fp.stem))
        return out_paths

    def import_any_images_to_photoshop(self):
        files = filedialog.askopenfilenames(
            parent=self.root,
            initialdir=self.current_dir,
            title="Select Image(s) or PDF to Convert to PNG & Open in Photoshop",
            filetypes=[
                ("Images & PDFs", "*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.gif;*.tif;*.tiff;*.pdf"),
                ("All Files", "*.*"),
            ],
        )
        if files:
            png_paths = self._export_files_or_pdf_pages_as_pngs([Path(f) for f in files], "Photoshop")
            if png_paths:
                ok, msg = dnd_helper.open_images_in_photoshop(png_paths)
                self.log(f"🎨 {msg}")
                if not ok:
                    messagebox.showinfo("Photoshop PNG Export", msg, parent=self.root)

    def open_selected_pdf_in_photoshop(self):
        tab_idx = self.left_notebook.index(self.left_notebook.select())
        sel = self.pdf_tree.selection() if tab_idx == 1 else (self.pdf_tree.selection() or self.folder_tree.selection())
        if not sel:
            self.import_any_images_to_photoshop()
            return
        p = Path(sel[0])
        if p.is_dir():
            self.open_selected_folder_in_photoshop()
            return
        png_paths = self._export_files_or_pdf_pages_as_pngs([p], "Photoshop")
        if png_paths:
            ok, msg = dnd_helper.open_images_in_photoshop(png_paths)
            self.log(f"🎨 {msg}")
            if not ok:
                messagebox.showinfo("Photoshop PNG Export", msg, parent=self.root)

    def open_selected_folder_in_photoshop(self):
        sel = self.folder_tree.selection()
        if not sel:
            self.import_any_images_to_photoshop()
            return
        p = Path(sel[0])
        if p.is_dir():
            files = filedialog.askopenfilenames(
                parent=self.root,
                initialdir=p,
                title=f"Select Scan Image(s) from '{p.name}' to Convert to PNG for Photoshop",
                filetypes=[("Image Files", "*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.gif;*.tif;*.tiff"), ("All Files", "*.*")],
            )
            if files:
                png_paths = self._export_files_or_pdf_pages_as_pngs([Path(f) for f in files], "Photoshop")
                if png_paths:
                    ok, msg = dnd_helper.open_images_in_photoshop(png_paths)
                    self.log(f"🎨 {msg}")
                    if not ok:
                        messagebox.showinfo("Photoshop PNG Export", msg, parent=self.root)
        elif p.is_file():
            self.load_book_in_reader_tab(p, switch_tab=True)

    def open_selected_pdf_in_clip_studio(self):
        tab_idx = self.left_notebook.index(self.left_notebook.select())
        sel = self.pdf_tree.selection() if tab_idx == 1 else (self.pdf_tree.selection() or self.folder_tree.selection())
        if not sel:
            files = filedialog.askopenfilenames(
                parent=self.root,
                initialdir=self.current_dir,
                title="Select Image(s) or PDF to Convert to PNG & Open in Clip Studio Paint",
                filetypes=[("Images & PDFs", "*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.gif;*.tif;*.tiff;*.pdf"), ("All Files", "*.*")],
            )
            if not files:
                return
            png_paths = self._export_files_or_pdf_pages_as_pngs([Path(f) for f in files], "Clip Studio Paint")
        else:
            p = Path(sel[0])
            if p.is_dir():
                self.open_selected_folder_in_clip_studio()
                return
            png_paths = self._export_files_or_pdf_pages_as_pngs([p], "Clip Studio Paint")

        if png_paths:
            ok, msg = dnd_helper.open_images_in_clip_studio(png_paths)
            self.log(f"🖌️ {msg}")
            if not ok:
                messagebox.showinfo("Clip Studio PNG Export", msg, parent=self.root)

    def open_selected_folder_in_clip_studio(self):
        sel = self.folder_tree.selection()
        if not sel:
            return
        p = Path(sel[0])
        if p.is_dir():
            files = filedialog.askopenfilenames(
                parent=self.root,
                initialdir=p,
                title=f"Select Scan Image(s) from '{p.name}' to Convert to PNG for Clip Studio Paint",
                filetypes=[("Image Files", "*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.gif;*.tif;*.tiff"), ("All Files", "*.*")],
            )
            if files:
                png_paths = self._export_files_or_pdf_pages_as_pngs([Path(f) for f in files], "Clip Studio Paint")
                if png_paths:
                    ok, msg = dnd_helper.open_images_in_clip_studio(png_paths)
                    self.log(f"🖌️ {msg}")
                    if not ok:
                        messagebox.showinfo("Clip Studio PNG Export", msg, parent=self.root)

    @staticmethod
    def _parse_page_spec(spec: str, max_pages: int) -> list[int]:
        indices: list[int] = []
        seen: set[int] = set()
        for part in str(spec).split(","):
            token = part.strip()
            if not token:
                continue
            if "-" in token:
                bounds = token.split("-", 1)
                if bounds[0].strip().isdigit() and bounds[1].strip().isdigit():
                    for p_num in range(max(1, int(bounds[0].strip())), min(max_pages, int(bounds[1].strip())) + 1):
                        idx = p_num - 1
                        if 0 <= idx < max_pages and idx not in seen:
                            seen.add(idx)
                            indices.append(idx)
            elif token.isdigit():
                idx = int(token) - 1
                if 0 <= idx < max_pages and idx not in seen:
                    seen.add(idx)
                    indices.append(idx)
        return indices

    def _send_files_to_aseprite(self, source_files: list[Path]):
        out_paths: list[Path] = []
        for idx, fp in enumerate(source_files, 1):
            ext = fp.suffix.lower()
            if ext in (".ase", ".aseprite", ".gif"):
                out_paths.append(fp)
            elif ext == ".pdf":
                total_p = max(1, translator.get_pdf_page_count(fp))
                spec = "1"
                if total_p > 1:
                    asked = simpledialog.askstring(
                        "Import PDF Pages to Aseprite",
                        f"'{fp.name}' has {total_p} pages.\nEnter page or range (e.g. 1, 1-4, 1,3,5):",
                        initialvalue="1",
                        parent=self.root,
                    )
                    if not asked:
                        continue
                    spec = asked
                for p_i in self._parse_page_spec(spec, total_p):
                    out_paths.append(dnd_helper.export_page_as_png((fp, p_i), page_number=p_i + 1, book_title=fp.stem, dpi=300))
            elif ext in folder_to_pdf.IMAGE_EXTENSIONS:
                out_paths.append(dnd_helper.export_page_as_png(fp, page_number=idx, book_title=fp.stem))

        if out_paths:
            ok, msg = dnd_helper.open_images_in_aseprite(out_paths)
            self.log(f"👾 {msg}")
            if not ok:
                messagebox.showinfo("Aseprite Export", msg, parent=self.root)

    def import_any_images_to_aseprite(self):
        files = filedialog.askopenfilenames(
            parent=self.root,
            initialdir=self.current_dir,
            title="Select Image(s), Sprites, or PDF to Import into Aseprite",
            filetypes=[
                ("Images, Sprites & PDFs", "*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.gif;*.tif;*.tiff;*.ase;*.aseprite;*.pdf"),
                ("All Files", "*.*"),
            ],
        )
        if files:
            self._send_files_to_aseprite([Path(f) for f in files])

    def open_selected_folder_in_aseprite(self):
        sel = self.folder_tree.selection()
        if not sel:
            self.import_any_images_to_aseprite()
            return
        p = Path(sel[0])
        if p.is_dir():
            files = filedialog.askopenfilenames(
                parent=self.root,
                initialdir=p,
                title=f"Select Scan Image(s) from '{p.name}' for Aseprite",
                filetypes=[("Image Files", "*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.gif;*.tif;*.tiff"), ("All Files", "*.*")],
            )
            if files:
                self._send_files_to_aseprite([Path(f) for f in files])
        elif p.is_file():
            self.load_book_in_reader_tab(p, switch_tab=True)

    def open_selected_pdf_in_aseprite(self):
        sel = self.pdf_tree.selection()
        if sel and Path(sel[0]).exists():
            self._send_files_to_aseprite([Path(sel[0])])

    def separate_loose_files(self, folder_path: Path):
        loose_images = folder_to_pdf.get_image_files_in_folder(folder_path)
        if not loose_images:
            return
        subfolder_name = simpledialog.askstring(
            "Separate Loose Files",
            f"Move {len(loose_images)} loose image(s) in '{folder_path.name}' into subfolder:",
            initialvalue="Loose Scans",
            parent=self.root,
        )
        if not subfolder_name or not subfolder_name.strip():
            return
        target_subfolder = (folder_path / subfolder_name.strip()).resolve()
        target_subfolder.mkdir(parents=True, exist_ok=True)
        moved = 0
        for img in loose_images:
            dest = target_subfolder / img.name
            if not dest.exists():
                shutil.move(str(img), str(dest))
                moved += 1
        self.log(f"Separated {moved} loose image(s) into '{target_subfolder.name}'.")
        self.scan_books()

    def move_selected_to_subfolder(self):
        tab_idx = self.left_notebook.index(self.left_notebook.select())
        tree = self.folder_tree if tab_idx == 0 else self.pdf_tree
        selected_iids = tree.selection()
        if not selected_iids:
            return
        target_dir_name = simpledialog.askstring(
            "Move Selected to Directory",
            f"Enter target subfolder name under workspace ({len(selected_iids)} items):",
            initialvalue="Category",
            parent=self.root,
        )
        if not target_dir_name or not target_dir_name.strip():
            return
        dest_dir = (self.current_dir / target_dir_name.strip()).resolve()
        dest_dir.mkdir(parents=True, exist_ok=True)
        for iid in selected_iids:
            src = Path(iid).resolve()
            if src.exists() and src != dest_dir and not (src.is_dir() and dest_dir.is_relative_to(src)):
                dest = dest_dir / src.name
                if not dest.exists():
                    shutil.move(str(src), str(dest))
        self.scan_books()

    def _show_folder_context_menu(self, event):
        iid = self.folder_tree.identify_row(event.y)
        if not iid:
            return
        if iid not in self.folder_tree.selection():
            self.folder_tree.selection_set(iid)

        menu = tk.Menu(self.root, tearoff=0)
        menu.add_command(label="🚀 Convert Selected to Separate PDFs", command=self.start_processing_separate)
        menu.add_command(label="📚 Combine Selected into 1 PDF...", command=self.start_processing_combine)
        menu.add_command(label="🌐 Send Selected to Translator Tab", command=self.send_selected_folders_to_translator)
        menu.add_separator()
        menu.add_command(label="📖 Read in Comic Reader Tab", command=self.open_selected_folder_in_reader)
        menu.add_command(label="✏️ Edit Pages (Opens Side-by-Side if 1st Book Open)", command=self.open_selected_folder_in_editor)
        menu.add_command(label="↗ Open in Separate Floating Edit Window", command=lambda: self.popout_selected_in_editor_window(from_folders=True))
        menu.add_command(label="🧩 Open in Sprite & Anatomy Studio", command=lambda p=Path(iid): self.open_sprite_anatomy_studio(p))
        menu.add_command(label="🎨 Open Image(s) in Photoshop (PNG)...", command=self.open_selected_folder_in_photoshop)
        menu.add_command(label="🖌️ Open Image(s) in Clip Studio Paint (PNG)...", command=self.open_selected_folder_in_clip_studio)
        menu.add_command(label="👾 Import Image(s) to Aseprite (PNG)...", command=self.open_selected_folder_in_aseprite)
        menu.add_separator()
        folder_p = Path(iid)
        if folder_p.is_dir():
            loose = folder_to_pdf.get_image_files_in_folder(folder_p)
            if loose:
                menu.add_command(
                    label=f"📂 Separate {len(loose)} Loose Images into Subfolder...",
                    command=lambda p=folder_p: self.separate_loose_files(p),
                )
        menu.add_command(label="📁 Move Selected to Subfolder...", command=self.move_selected_to_subfolder)
        menu.add_separator()
        menu.add_command(label="📂 Show in File Explorer", command=lambda p=folder_p: os.startfile(p.parent if p.is_file() else p))
        menu.add_command(label="🗑 Move to Recycle Bin...", command=self.delete_selected_folders)
        menu.tk_popup(event.x_root, event.y_root)

    def _show_pdf_context_menu(self, event):
        iid = self.pdf_tree.identify_row(event.y)
        if not iid:
            return
        if iid not in self.pdf_tree.selection():
            self.pdf_tree.selection_set(iid)

        menu = tk.Menu(self.root, tearoff=0)
        menu.add_command(label="📖 Read in Comic Reader Tab", command=self.open_selected_pdf_in_reader)
        menu.add_command(label="✏️ Edit Pages (Opens Side-by-Side if 1st PDF Open)", command=self.open_selected_pdf_in_editor)
        menu.add_command(label="↗ Open in Separate Floating Edit Window", command=lambda: self.popout_selected_in_editor_window(from_folders=False))
        menu.add_command(label="🌐 Send to Translator Tab", command=self.send_selected_pdfs_to_translator)
        menu.add_command(label="✨ Upgrade to 300 DPI PDF", command=self.start_pdf_high_dpi_rerender)
        menu.add_separator()
        menu.add_command(label="🧩 Open in Sprite & Anatomy Studio", command=lambda p=Path(iid): self.open_sprite_anatomy_studio(p))
        menu.add_command(label="🎨 Open Page(s) in Photoshop (PNG)...", command=self.open_selected_pdf_in_photoshop)
        menu.add_command(label="🖌️ Open Page(s) in Clip Studio Paint (PNG)...", command=self.open_selected_pdf_in_clip_studio)
        menu.add_command(label="👾 Import Page(s) to Aseprite (PNG)...", command=self.open_selected_pdf_in_aseprite)
        menu.add_separator()
        menu.add_command(label="📁 Move Selected to Subfolder...", command=self.move_selected_to_subfolder)
        menu.add_command(label="📂 Show in File Explorer", command=lambda p=Path(iid): os.startfile(p.parent))
        menu.add_command(label="🗑 Move to Recycle Bin...", command=self.delete_selected_pdfs)
        menu.tk_popup(event.x_root, event.y_root)

    def _on_main_window_files_dropped(self, file_paths: list[str]):
        """Routes dropped files intelligently based on file type and active program tab."""
        current_prog = self.program_notebook.select()

        # If Page Editor tab is active and has an open book, route dropped images/PDFs to the hovered PDF pane!
        if current_prog == str(self.tab_editor):
            from book_editor import find_editor_at_screen_pos
            px, py = self.root.winfo_pointerxy()
            target_ed = (
                find_editor_at_screen_pos(self.root, px, py)
                or self.embedded_editor_panel
                or self.embedded_editor_panel_right
            )
            if target_ed is not None:
                target_ed.on_files_dropped(file_paths)
                return

        added_pdfs = []
        dropped_archives = []
        dropped_arcs = []
        ripper_exts = {
            ".arc", ".tex", ".mbundle", ".bundle", ".unity3d", ".assets",
            ".memfs", ".membody", ".rtex", ".rani", ".rscn",
            ".dds", ".ktx", ".emb", ".emz", ".pck", ".pak", ".pac", ".pie", ".wad",
        }
        book_archive_exts = {".zip", ".7z", ".cbz", ".cb7", ".cbr", ".rar"}
        for p_str in file_paths:
            p = Path(p_str)
            ext_low = p.suffix.lower() if p.is_file() else ""
            if p.is_file() and ext_low in ripper_exts:
                dropped_arcs.append(p)
            elif p.is_file() and ext_low == ".pdf":
                if not any(item["iid"] == str(p) for item in self.pdf_items_data):
                    self.pdf_items_data.append({
                        "iid": str(p),
                        "name": p.name,
                        "dir": p.parent.name,
                        "pages": translator.get_pdf_page_count(p),
                        "status": "Ready",
                    })
                added_pdfs.append(p)
            elif p.is_file() and ext_low in book_archive_exts:
                if not any(item["iid"] == str(p) for item in self.folder_items_data):
                    self.folder_items_data.append({
                        "iid": str(p),
                        "name": p.name,
                        "dir": p.parent.name,
                        "content": f"{p.suffix.upper()[1:]} Archive",
                        "status": "Ready",
                        "is_archive": True,
                    })
                dropped_archives.append(p)
            elif p.is_dir():
                if capcom_arc_extractor.is_supported_game_path(p):
                    self.open_capcom_extractor(initial_paths=[p])
                    return
                self.current_dir = p
                self.dir_entry.delete(0, tk.END)
                self.dir_entry.insert(0, str(self.current_dir))
                self._save_settings()
                self.scan_books()
                return

        if dropped_arcs:
            self.open_capcom_extractor(initial_paths=dropped_arcs)
            self.log(f"🕹️ Opened {len(dropped_arcs)} game archive/texture file(s) in Game Gallery Ripper tab.")

        if dropped_archives:
            self._apply_folder_filter()
            self._refresh_book_selector_combos()
            self.load_book_in_reader_tab(dropped_archives[0], switch_tab=True)

        if added_pdfs:
            self._apply_pdf_filter()
            self._refresh_book_selector_combos()
            if current_prog == str(self.tab_reader):
                self.load_book_in_reader_tab(added_pdfs[0], switch_tab=False)
            elif current_prog == str(self.tab_translator):
                self.sync_translator_queue_from_library(silent=True)
                self._load_translator_preview_target(added_pdfs[0])
            else:
                self.program_notebook.select(self.tab_converter)
                self.left_notebook.select(1)

    def open_duplicate_manager(self, popout: bool = False):
        if not popout:
            self.program_notebook.select(self.tab_dupes)
            self._ensure_embedded_dupes()
            return
        if self.active_dupe_window and hasattr(self.active_dupe_window, "top") and self.active_dupe_window.top.winfo_exists():
            self.active_dupe_window.top.lift()
            return
        self.active_dupe_window = DuplicateManagerWindow(self, self.current_dir)

    def open_capcom_extractor(self, initial_paths: list[Path] | None = None, popout: bool = False):
        if not popout:
            self.program_notebook.select(self.tab_ripper)
            self._ensure_embedded_ripper(initial_paths=initial_paths)
            return
        if self.active_capcom_window and hasattr(self.active_capcom_window, "top") and self.active_capcom_window.top.winfo_exists():
            self.active_capcom_window.top.lift()
            if initial_paths:
                self.active_capcom_window._load_dropped_or_custom_paths(initial_paths)
            return
        self.active_capcom_window = capcom_arc_extractor.CapcomArcExtractorWindow(self, initial_paths=initial_paths)


class DuplicateManagerWindow:
    """
    Interactive Duplicate & Redundant File Manager (supports both embedded Tab mode and Pop-out Toplevel).
    """

    def __init__(self, parent_app, default_dir: Path, container: tk.Widget | None = None):
        self.app = parent_app
        self.embedded = container is not None
        self.current_dir = Path(default_dir)
        self.dupes_data = []
        self.checked_ids = set()

        s = self.app.settings
        self.workspace_var = tk.BooleanVar(value=s.get("dupe_scan_workspace", True))
        self.recursive_var = tk.BooleanVar(value=s.get("dupe_scan_recursive", True))
        self.cross_folder_var = tk.BooleanVar(value=s.get("dupe_include_related", True))
        self.chk_300_var = tk.BooleanVar(value=s.get("dupe_chk_300", True))
        self.chk_arch_var = tk.BooleanVar(value=s.get("dupe_chk_arch", True))
        self.chk_fold_var = tk.BooleanVar(value=s.get("dupe_chk_fold", False))
        self.chk_exact_var = tk.BooleanVar(value=s.get("dupe_chk_exact", True))
        self.to_trash_var = tk.BooleanVar(value=s.get("dupe_to_trash", True))
        self.extra_dirs = [Path(p) for p in s.get("dupe_extra_dirs", []) if Path(p).exists()]

        if self.embedded:
            self.top = container
        else:
            self.top = tk.Toplevel(self.app.root)
            self.top.title("🧹 Duplicate & Redundant File Manager")
            self.top.geometry("1060x660")
            self.top.minsize(860, 520)
            self.top.transient(self.app.root)
            self.top.protocol("WM_DELETE_WINDOW", self._on_close)

        self.apply_theme(self.app.dark_mode)
        self._build_ui()
        if not self.embedded:
            self.start_scan()
        else:
            self.status_lbl.configure(text="Click '🔍 Scan Duplicates' to scan workspace.")

    def _on_close(self):
        self._save_dupe_settings()
        if not self.embedded:
            self.app.active_dupe_window = None
            self.top.destroy()

    def _save_dupe_settings(self):
        self.app.settings["dupe_scan_workspace"] = self.workspace_var.get()
        self.app.settings["dupe_scan_recursive"] = self.recursive_var.get()
        self.app.settings["dupe_include_related"] = self.cross_folder_var.get()
        self.app.settings["dupe_chk_300"] = self.chk_300_var.get()
        self.app.settings["dupe_chk_arch"] = self.chk_arch_var.get()
        self.app.settings["dupe_chk_fold"] = self.chk_fold_var.get()
        self.app.settings["dupe_chk_exact"] = self.chk_exact_var.get()
        self.app.settings["dupe_to_trash"] = self.to_trash_var.get()
        self.app.settings["dupe_extra_dirs"] = [str(d) for d in self.extra_dirs]
        self.app._save_settings()

    def apply_theme(self, dark: bool):
        if not self.embedded:
            try:
                self.top.configure(bg="#181a1f" if dark else "#eef2f6")
            except Exception:
                pass

    def _build_ui(self):
        main_pad = ttk.Frame(self.top, padding="8")
        main_pad.pack(fill=tk.BOTH, expand=True)

        ctrl_frame = ttk.LabelFrame(main_pad, text=" Scan Scope & Duplicate Categories ", padding="8")
        ctrl_frame.pack(fill=tk.X, pady=(0, 8))

        row1 = ttk.Frame(ctrl_frame, style="Card.TFrame")
        row1.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(row1, text="Primary Folder:").pack(side=tk.LEFT, padx=(0, 5))
        self.dir_entry = ttk.Entry(row1)
        self.dir_entry.insert(0, str(self.current_dir))
        self.dir_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=4)
        ttk.Button(row1, text="Browse...", command=self._browse_dir).pack(side=tk.LEFT, padx=2)
        ttk.Button(row1, text="➕ Add Folder...", command=self._add_extra_dir).pack(side=tk.LEFT, padx=2)
        ttk.Checkbutton(row1, text="Scan Entire Workspace", variable=self.workspace_var).pack(side=tk.LEFT, padx=8)

        row_scope = ttk.Frame(ctrl_frame, style="Card.TFrame")
        row_scope.pack(fill=tk.X, pady=(2, 4))
        ttk.Checkbutton(row_scope, text="Search Subfolders Recursively", variable=self.recursive_var).pack(side=tk.LEFT, padx=(0, 12))
        ttk.Checkbutton(row_scope, text="Cross-Folder Matching (0. output & 0. Translated)", variable=self.cross_folder_var).pack(side=tk.LEFT, padx=(0, 12))
        self.extra_lbl = ttk.Label(row_scope, text="", style="Dim.TLabel")
        self.extra_lbl.pack(side=tk.LEFT, padx=6)
        self.clear_extra_btn = ttk.Button(row_scope, text="Clear Extra", command=self._clear_extra_dirs)
        self._update_extra_dirs_label()

        row2 = ttk.Frame(ctrl_frame, style="Card.TFrame")
        row2.pack(fill=tk.X, pady=(2, 0))
        ttk.Checkbutton(row2, text="Lower-Res PDFs ([300 DPI] Exists)", variable=self.chk_300_var).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Checkbutton(row2, text="Converted Archives (PDF Exists)", variable=self.chk_arch_var).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Checkbutton(row2, text="Exact Duplicates (SHA-256)", variable=self.chk_exact_var).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Checkbutton(row2, text="Converted Scan Folders", variable=self.chk_fold_var).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Button(row2, text="🔍 Scan Duplicates", style="Primary.TButton", command=self.start_scan).pack(side=tk.RIGHT, padx=2)

        tree_frame = ttk.Frame(main_pad)
        tree_frame.pack(fill=tk.BOTH, expand=True, pady=(0, 6))
        columns = ("sel", "type", "duplicate", "size", "kept", "path")
        self.tree = ttk.Treeview(tree_frame, columns=columns, show="headings", selectmode="extended")
        self.tree.heading("sel", text="Select")
        self.tree.heading("type", text="Category")
        self.tree.heading("duplicate", text="Duplicate File (To Recycle)")
        self.tree.heading("size", text="Size")
        self.tree.heading("kept", text="Preserved Counterpart (Kept)")
        self.tree.heading("path", text="Folder")

        self.tree.column("sel", width=55, anchor=tk.CENTER)
        self.tree.column("type", width=185)
        self.tree.column("duplicate", width=250)
        self.tree.column("size", width=85, anchor=tk.E)
        self.tree.column("kept", width=250)
        self.tree.column("path", width=280)

        t_scroll_y = ttk.Scrollbar(tree_frame, orient=tk.VERTICAL, command=self.tree.yview)
        t_scroll_x = ttk.Scrollbar(tree_frame, orient=tk.HORIZONTAL, command=self.tree.xview)
        self.tree.configure(yscrollcommand=t_scroll_y.set, xscrollcommand=t_scroll_x.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        t_scroll_y.grid(row=0, column=1, sticky="ns")
        t_scroll_x.grid(row=1, column=0, sticky="ew")
        tree_frame.rowconfigure(0, weight=1)
        tree_frame.columnconfigure(0, weight=1)

        setup_treeview_sorting(self.tree, {"sel": "check", "type": "str", "duplicate": "str", "size": "size", "kept": "str", "path": "str"})
        self.tree.bind("<Button-1>", self._on_tree_click)
        self.tree.bind("<space>", self._on_tree_space)
        self.tree.bind("<Double-1>", self._on_tree_double_click)

        act_bar = ttk.Frame(main_pad)
        act_bar.pack(fill=tk.X)
        ttk.Button(act_bar, text="Select All", command=self.select_all).pack(side=tk.LEFT, padx=2)
        ttk.Button(act_bar, text="Deselect", command=self.deselect_all).pack(side=tk.LEFT, padx=2)
        ttk.Button(act_bar, text="Invert", command=self.invert_selection).pack(side=tk.LEFT, padx=2)
        ttk.Checkbutton(act_bar, text="Send to Windows Recycle Bin", variable=self.to_trash_var).pack(side=tk.LEFT, padx=10)

        self.delete_btn = ttk.Button(act_bar, text="🗑 Delete Selected Duplicates", style="Danger.TButton", command=self.delete_selected)
        self.delete_btn.pack(side=tk.LEFT, padx=6)
        ttk.Button(act_bar, text="📂 Open Containing Folder", command=self._open_selected_path).pack(side=tk.LEFT, padx=3)

        self.status_lbl = ttk.Label(act_bar, text="Ready.", style="Root.TLabel")
        self.status_lbl.pack(side=tk.LEFT, padx=8)

        if self.embedded:
            ttk.Button(act_bar, text="↗ Pop Out Window", command=lambda: self.app.open_duplicate_manager(popout=True)).pack(side=tk.RIGHT)
        else:
            ttk.Button(act_bar, text="Close", command=self._on_close).pack(side=tk.RIGHT)

        self.summary_lbl = ttk.Label(act_bar, text="0 selected", style="Root.TLabel", font=("Segoe UI", 9, "bold"))
        self.summary_lbl.pack(side=tk.RIGHT, padx=10)

    def _update_extra_dirs_label(self):
        if self.extra_dirs:
            names = ", ".join(d.name for d in self.extra_dirs[:2])
            self.extra_lbl.configure(text=f"Extra: {names}")
            self.clear_extra_btn.pack(side=tk.LEFT, padx=4)
        else:
            self.extra_lbl.configure(text="")
            self.clear_extra_btn.pack_forget()

    def _add_extra_dir(self):
        new_d = filedialog.askdirectory(title="Select Additional Folder to Scan")
        if new_d:
            p = Path(new_d).resolve()
            if p not in self.extra_dirs:
                self.extra_dirs.append(p)
                self._update_extra_dirs_label()
                self._save_dupe_settings()
                self.start_scan()

    def _clear_extra_dirs(self):
        self.extra_dirs.clear()
        self._update_extra_dirs_label()
        self._save_dupe_settings()
        self.start_scan()

    def _browse_dir(self):
        new_d = filedialog.askdirectory(initialdir=self.dir_entry.get().strip() or str(self.current_dir))
        if new_d:
            self.dir_entry.delete(0, tk.END)
            self.dir_entry.insert(0, new_d)
            self.workspace_var.set(False)
            self._save_dupe_settings()
            self.start_scan()

    def start_scan(self):
        self.tree.delete(*self.tree.get_children())
        self.checked_ids.clear()
        self.delete_btn.configure(state=tk.DISABLED)
        self.status_lbl.configure(text="Scanning...")
        self.summary_lbl.configure(text="Scanning...")

        target_dir = Path(self.dir_entry.get().strip() or self.current_dir)
        if self.workspace_var.get():
            ws = self.app.current_dir
            if ws.name.startswith("0. Artbook") and ws.parent.exists():
                ws = ws.parent
            scan_dirs = [ws]
        else:
            scan_dirs = [target_dir]

        for ed in self.extra_dirs:
            if ed not in scan_dirs:
                scan_dirs.append(ed)

        chk_300 = self.chk_300_var.get()
        chk_arch = self.chk_arch_var.get()
        chk_fold = self.chk_fold_var.get()
        chk_exact = self.chk_exact_var.get()
        is_rec = self.recursive_var.get()
        is_cross = self.cross_folder_var.get()
        self._save_dupe_settings()

        def scan_worker():
            try:
                dupes = folder_to_pdf.find_all_duplicates(
                    scan_dirs, recursive=is_rec, include_related_dirs=is_cross,
                    check_300_dpi=chk_300, check_archives=chk_arch, check_exact=chk_exact, check_folders=chk_fold,
                )
                self.top.after(0, lambda: self._on_scan_finished(dupes))
            except Exception as e:
                err_msg = str(e)
                self.top.after(0, lambda m=err_msg: self._on_scan_error(m))

        threading.Thread(target=scan_worker, daemon=True).start()

    def _on_scan_finished(self, dupes):
        self.dupes_data = dupes
        self.tree.delete(*self.tree.get_children())
        self.checked_ids.clear()
        for d in dupes:
            iid = d["id"]
            self.checked_ids.add(iid)
            self.tree.insert(
                "", tk.END, iid=iid,
                values=("[✓]", d["type_label"], d["duplicate_path"].name, d["duplicate_size_str"], d["kept_path"].name, str(d["duplicate_path"].parent)),
            )
        self.status_lbl.configure(text=f"Found {len(dupes)} duplicate(s).")
        self.update_summary()

    def _on_scan_error(self, err):
        self.status_lbl.configure(text=f"Scan failed: {err}")

    def _on_tree_click(self, event):
        iid = self.tree.identify_row(event.y)
        if iid and (self.tree.identify_column(event.x) == "#1" or self.tree.identify_region(event.x, event.y) == "cell"):
            self._toggle_check(iid)

    def _on_tree_space(self, _event):
        for iid in self.tree.selection():
            self._toggle_check(iid)

    def _on_tree_double_click(self, _event):
        self._open_selected_path()

    def _toggle_check(self, iid):
        if iid in self.checked_ids:
            self.checked_ids.remove(iid)
            new_sym = "[ ]"
        else:
            self.checked_ids.add(iid)
            new_sym = "[✓]"
        vals = list(self.tree.item(iid, "values"))
        if vals:
            vals[0] = new_sym
            self.tree.item(iid, values=vals)
        self.update_summary()

    def select_all(self):
        for iid in self.tree.get_children():
            self.checked_ids.add(iid)
            vals = list(self.tree.item(iid, "values"))
            if vals:
                vals[0] = "[✓]"
                self.tree.item(iid, values=vals)
        self.update_summary()

    def deselect_all(self):
        self.checked_ids.clear()
        for iid in self.tree.get_children():
            vals = list(self.tree.item(iid, "values"))
            if vals:
                vals[0] = "[ ]"
                self.tree.item(iid, values=vals)
        self.update_summary()

    def invert_selection(self):
        for iid in self.tree.get_children():
            self._toggle_check(iid)

    def update_summary(self):
        cnt = len(self.checked_ids)
        dupe_dict = {d["id"]: d for d in self.dupes_data}
        size_str = folder_to_pdf.format_size(sum(dupe_dict[iid]["duplicate_size"] for iid in self.checked_ids if iid in dupe_dict))
        self.summary_lbl.configure(text=f"{cnt} selected ({size_str})")
        self.delete_btn.configure(
            state=tk.NORMAL if cnt > 0 else tk.DISABLED,
            text=f"🗑 Delete Selected ({cnt})" if cnt > 0 else "🗑 Delete Selected Duplicates",
        )

    def _open_selected_path(self):
        sel = self.tree.selection()
        if not sel:
            return
        dupe_dict = {d["id"]: d for d in self.dupes_data}
        if sel[0] in dupe_dict:
            p = dupe_dict[sel[0]]["duplicate_path"]
            parent = p.parent if p.is_file() else p
            if parent.exists():
                os.startfile(str(parent))

    def delete_selected(self):
        if not self.checked_ids:
            return
        dupe_dict = {d["id"]: d for d in self.dupes_data}
        targets = [dupe_dict[iid] for iid in self.checked_ids if iid in dupe_dict]
        size_str = folder_to_pdf.format_size(sum(t["duplicate_size"] for t in targets))
        to_trash = self.to_trash_var.get()
        mode_lbl = "Windows Recycle Bin (Recoverable)" if to_trash else "PERMANENT DELETION"
        if not messagebox.askyesno(
            "Confirm Duplicate Cleanup",
            f"Delete {len(targets)} duplicate item(s) ({size_str}) via {mode_lbl}?\n\nPreserved counterparts remain untouched.",
            icon="warning",
            default="no",
        ):
            return
        deleted = 0
        for t in targets:
            ok, msg = folder_to_pdf.safe_delete_path(t["duplicate_path"], to_trash=to_trash)
            if ok:
                deleted += 1
                self.app.log(f"🗑 {msg}")
        self.start_scan()
        self.app.scan_books()


def main():
    install_exception_hooks()
    root = tk.Tk()
    app = PDFConverterApp(root)
    args = [a.lower() for a in sys.argv[1:]]
    if "--ripper" in args or "--steam" in args:
        root.after(120, lambda: (app.program_notebook.select(app.tab_ripper), app._ensure_embedded_ripper()))
    root.mainloop()


if __name__ == "__main__":
    main()
