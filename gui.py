#!/usr/bin/env python3
"""
Artbook & Comic PDF Converter & Translator - Desktop GUI
A modern interface to scan folders, convert to high-quality PDFs, and translate Japanese books
and existing PDF files with real-time dual progress bars (Current Book & Overall Batch).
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
    "dark_mode": False,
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

# Ranking order for status column sorting (Ready groups at the top)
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
    "300 dpi ✓": 10,
    "skipped": 11,
    "error ✗": 12,
    "failed ✗": 13,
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
        m = re.search(r'\d+', str(s))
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
    """
    Hooks click events on treeview column headers to sort ascending / descending.
    column_types: dict of {column_id: 'str' | 'num' | 'status' | 'size' | 'check'}.
    """
    sort_states = {col: False for col in column_types}

    def _do_sort(col, col_type):
        is_reverse = sort_states[col]
        items = [(get_treeview_sort_key(tree.set(k, col), col_type), k) for k in tree.get_children('')]
        items.sort(key=lambda t: t[0], reverse=is_reverse)

        for index, (_, k) in enumerate(items):
            tree.move(k, '', index)

        sort_states[col] = not is_reverse

        # Update directional arrows on headings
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
            f"An unexpected error occurred:\n\n{exc_value}\n\nFull details have been saved to:\n{ERROR_LOG_PATH}"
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


class PDFConverterApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Artbook & Comic PDF Converter & Translator")
        self.root.geometry("1040x770")
        self.root.minsize(900, 680)

        # Message queue for background worker updates
        self.log_queue = queue.Queue()
        self.is_processing = False
        self.cancel_event = threading.Event()

        # Discovered items
        self.discovered_folders = []
        self.discovered_pdfs = []
        self.folder_items_data = []
        self.pdf_items_data = []
        self.active_dupe_window = None
        self.active_capcom_window = None

        # Load persistent settings
        self.settings = self._load_settings()
        self.dark_mode = bool(self.settings.get("dark_mode", False))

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

        # Enable dragging photos/PDFs from Explorer directly into the application window
        dnd_helper.register_drop_target(self.root, self._on_main_window_files_dropped)

        # Save settings when window closes
        self.root.protocol("WM_DELETE_WINDOW", self._on_app_close)

        # Initial automatic scan of the current directory
        self.root.after(200, self.scan_books)

    def _load_settings(self) -> dict:
        """Loads persistent user configuration from settings.json."""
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
        """Saves current GUI selections and configurations to settings.json."""
        try:
            self.settings["dark_mode"] = self.dark_mode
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

            with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
                json.dump(self.settings, f, indent=2)
        except Exception:
            pass

    def _on_app_close(self):
        """Disposes resources and saves state before exiting."""
        self._save_settings()
        self.root.destroy()

    def _setup_styles(self):
        style = ttk.Style()
        try:
            style.theme_use('clam')
        except Exception:
            pass

    def apply_theme(self, dark: bool):
        """Applies complete modern Dark or Light theme palette to all components."""
        self.dark_mode = dark
        style = ttk.Style()
        try:
            style.theme_use('clam')
        except Exception:
            pass

        if dark:
            bg_root = "#1e1e1e"
            card_bg = "#252526"
            elevated_bg = "#2d2d30"
            border_col = "#3e3e42"
            text_fg = "#f3f4f6"
            text_dim = "#94a3b8"
            accent_blue = "#38bdf8"
            accent_green = "#34d399"
            select_bg = "#094771"

            self.root.configure(bg=bg_root)
            style.configure(".", background=bg_root, foreground=text_fg, font=("Segoe UI", 9))
            style.configure("TFrame", background=bg_root)
            style.configure("TLabelframe", background=card_bg, foreground=text_fg, bordercolor=border_col)
            style.configure("TLabelframe.Label", background=card_bg, foreground=text_fg, font=("Segoe UI", 9, "bold"))
            style.configure("TLabel", background=card_bg, foreground=text_fg)
            style.configure("Header.TLabel", background=card_bg, foreground="#ffffff", font=("Segoe UI", 12, "bold"))
            style.configure("SubHeader.TLabel", background=card_bg, foreground=accent_blue, font=("Segoe UI", 9, "bold"))
            style.configure("ProgressTitle.TLabel", background=card_bg, foreground=accent_blue, font=("Segoe UI", 9, "bold"))
            style.configure("ProgressText.TLabel", background=card_bg, foreground=text_fg)
            style.configure("ProgressPercent.TLabel", background=card_bg, foreground=accent_green, font=("Segoe UI", 9, "bold"))

            # Buttons
            style.configure("TButton", background=elevated_bg, foreground=text_fg, bordercolor=border_col, padding=5)
            style.map("TButton", background=[("active", "#3f3f46"), ("pressed", "#094771")])
            style.configure("Primary.TButton", background="#0284c7", foreground="#ffffff", font=("Segoe UI", 10, "bold"), padding=6)
            style.map("Primary.TButton", background=[("active", "#0369a1"), ("pressed", "#075985")])
            style.configure("Action.TButton", background="#334155", foreground="#ffffff", font=("Segoe UI", 9, "bold"), padding=5)
            style.map("Action.TButton", background=[("active", "#475569"), ("pressed", "#1e293b")])
            style.configure("Danger.TButton", background="#7f1d1d", foreground="#fecaca", font=("Segoe UI", 9, "bold"), padding=5)
            style.map("Danger.TButton", background=[("active", "#991b1b")])

            # Notebook & Tabs
            style.configure("TNotebook", background=bg_root, bordercolor=border_col)
            style.configure("TNotebook.Tab", background=elevated_bg, foreground=text_dim, padding=[8, 3])
            style.map("TNotebook.Tab",
                      background=[("selected", card_bg), ("active", "#3f3f46")],
                      foreground=[("selected", text_fg), ("active", "#ffffff")])

            # Treeview
            style.configure("Treeview", background=card_bg, foreground=text_fg, fieldbackground=card_bg, bordercolor=border_col)
            style.map("Treeview",
                      background=[("selected", select_bg)],
                      foreground=[("selected", "#ffffff")])
            style.configure("Treeview.Heading", background="#333333", foreground="#ffffff", bordercolor=border_col, font=("Segoe UI", 9, "bold"))
            style.map("Treeview.Heading", background=[("active", "#454545")])

            # Radio & Check
            style.configure("TRadiobutton", background=card_bg, foreground=text_fg)
            style.map("TRadiobutton", background=[("active", card_bg)])
            style.configure("TCheckbutton", background=card_bg, foreground=text_fg)
            style.map("TCheckbutton", background=[("active", card_bg)])

            # Entry & Combobox
            style.configure("TEntry", fieldbackground=elevated_bg, foreground=text_fg, insertcolor=text_fg)
            style.configure("TCombobox", fieldbackground=elevated_bg, foreground=text_fg, background=elevated_bg)
            style.map("TCombobox", fieldbackground=[("readonly", elevated_bg)], foreground=[("readonly", text_fg)])

            # Progressbar
            style.configure("TProgressbar", troughcolor=elevated_bg, background=accent_blue)

            # Native Log widget
            if hasattr(self, "log_text"):
                self.log_text.configure(bg="#141414", fg="#d4d4d4", insertbackground="#ffffff")

            if hasattr(self, "theme_btn"):
                self.theme_btn.configure(text="☀️ Light Mode")

        else:
            bg_root = "#f5f6f8"
            card_bg = "#f5f6f8"
            elevated_bg = "#e2e8f0"
            border_col = "#cbd5e1"
            text_fg = "#0f172a"
            select_bg = "#0078d4"

            self.root.configure(bg=bg_root)
            style.configure(".", background=bg_root, foreground=text_fg, font=("Segoe UI", 9))
            style.configure("TFrame", background=bg_root)
            style.configure("TLabelframe", background=card_bg, foreground=text_fg, bordercolor=border_col)
            style.configure("TLabelframe.Label", background=card_bg, foreground=text_fg, font=("Segoe UI", 9, "bold"))
            style.configure("TLabel", background=card_bg, foreground=text_fg)
            style.configure("Header.TLabel", background=card_bg, foreground="#1e293b", font=("Segoe UI", 12, "bold"))
            style.configure("SubHeader.TLabel", background=card_bg, foreground="#1e40af", font=("Segoe UI", 9, "bold"))
            style.configure("ProgressTitle.TLabel", background=card_bg, foreground="#1e40af", font=("Segoe UI", 9, "bold"))
            style.configure("ProgressText.TLabel", background=card_bg, foreground=text_fg)
            style.configure("ProgressPercent.TLabel", background=card_bg, foreground="#059669", font=("Segoe UI", 9, "bold"))

            # Buttons
            style.configure("TButton", background="#f1f5f9", foreground=text_fg, bordercolor=border_col, padding=5)
            style.map("TButton", background=[("active", "#e2e8f0"), ("pressed", "#cbd5e1")])
            style.configure("Primary.TButton", background="#0078d4", foreground="#ffffff", font=("Segoe UI", 10, "bold"), padding=6)
            style.map("Primary.TButton", background=[("active", "#106ebe"), ("pressed", "#005a9e")])
            style.configure("Action.TButton", background="#e2e8f0", foreground="#0f172a", font=("Segoe UI", 9, "bold"), padding=5)
            style.map("Action.TButton", background=[("active", "#cbd5e1"), ("pressed", "#94a3b8")])
            style.configure("Danger.TButton", background="#fee2e2", foreground="#b91c1c", font=("Segoe UI", 9, "bold"), padding=5)
            style.map("Danger.TButton", background=[("active", "#fecaca")])

            # Notebook & Tabs
            style.configure("TNotebook", background=bg_root, bordercolor=border_col)
            style.configure("TNotebook.Tab", background="#e2e8f0", foreground="#64748b", padding=[8, 3])
            style.map("TNotebook.Tab",
                      background=[("selected", "#ffffff"), ("active", "#f1f5f9")],
                      foreground=[("selected", text_fg), ("active", "#000000")])

            # Treeview
            style.configure("Treeview", background="#ffffff", foreground="#000000", fieldbackground="#ffffff", bordercolor=border_col)
            style.map("Treeview",
                      background=[("selected", select_bg)],
                      foreground=[("selected", "#ffffff")])
            style.configure("Treeview.Heading", background="#e2e8f0", foreground="#0f172a", bordercolor=border_col, font=("Segoe UI", 9, "bold"))
            style.map("Treeview.Heading", background=[("active", "#cbd5e1")])

            # Radio & Check
            style.configure("TRadiobutton", background=card_bg, foreground=text_fg)
            style.map("TRadiobutton", background=[("active", card_bg)])
            style.configure("TCheckbutton", background=card_bg, foreground=text_fg)
            style.map("TCheckbutton", background=[("active", card_bg)])

            # Entry & Combobox
            style.configure("TEntry", fieldbackground="#ffffff", foreground="#000000", insertcolor="#000000")
            style.configure("TCombobox", fieldbackground="#ffffff", foreground="#000000", background="#ffffff")
            style.map("TCombobox", fieldbackground=[("readonly", "#ffffff")], foreground=[("readonly", "#000000")])

            # Progressbar
            style.configure("TProgressbar", troughcolor="#e2e8f0", background="#0078d4")

            # Native Log widget
            if hasattr(self, "log_text"):
                self.log_text.configure(bg="#1e1e1e", fg="#d4d4d4", insertbackground="#ffffff")

            if hasattr(self, "theme_btn"):
                self.theme_btn.configure(text="🌙 Dark Mode")

        # Synchronize active Duplicate Manager / Capcom Ripper modals if open
        if self.active_dupe_window and hasattr(self.active_dupe_window, "top") and self.active_dupe_window.top.winfo_exists():
            self.active_dupe_window.apply_theme(dark)
        if self.active_capcom_window and hasattr(self.active_capcom_window, "top") and self.active_capcom_window.top.winfo_exists():
            self.active_capcom_window.apply_theme(dark)

    def toggle_theme(self):
        """Switches between Dark Mode and Light Mode with immediate UI update and persistence."""
        new_theme = not self.dark_mode
        self.apply_theme(new_theme)
        self._save_settings()
        self.log(f"Theme switched to {'Dark Mode 🌙' if new_theme else 'Light Mode ☀️'}.")

    def _build_ui(self):
        # Main layout container
        main_frame = ttk.Frame(self.root, padding="12")
        main_frame.pack(fill=tk.BOTH, expand=True)

        # ==========================================
        # 1. TOP BAR: Directory Selector, Scan, Tools & Theme
        # ==========================================
        top_frame = ttk.LabelFrame(main_frame, text=" Workspace Directory & Companion Tools ", padding="10")
        top_frame.pack(fill=tk.X, pady=(0, 10))

        top_row1 = ttk.Frame(top_frame)
        top_row1.pack(fill=tk.X, pady=(0, 6))

        ttk.Label(top_row1, text="Folder:").pack(side=tk.LEFT, padx=(0, 5))
        self.dir_entry = ttk.Entry(top_row1)
        self.dir_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=5)
        self.dir_entry.insert(0, str(self.current_dir))

        browse_btn = ttk.Button(top_row1, text="Browse...", command=self.browse_directory)
        browse_btn.pack(side=tk.LEFT, padx=3)

        scan_btn = ttk.Button(top_row1, text="🔍 Scan for Books & PDFs", style="Action.TButton", command=self.scan_books)
        scan_btn.pack(side=tk.LEFT, padx=(5, 0))

        top_row2 = ttk.Frame(top_frame)
        top_row2.pack(fill=tk.X)

        dupe_btn = ttk.Button(top_row2, text="🧹 Find & Delete Duplicates...", style="Action.TButton", command=self.open_duplicate_manager)
        dupe_btn.pack(side=tk.LEFT, padx=(0, 6))

        studio_btn = ttk.Button(
            top_row2,
            text="🧩 Sprite & Anatomy Studio",
            style="Action.TButton",
            command=self.open_sprite_anatomy_studio
        )
        studio_btn.pack(side=tk.LEFT, padx=(0, 6))

        capcom_btn = ttk.Button(
            top_row2,
            text="🕹️ Game Gallery & Asset Ripper",
            style="Primary.TButton",
            command=self.open_capcom_extractor
        )
        capcom_btn.pack(side=tk.LEFT, padx=(0, 6))

        self.theme_btn = ttk.Button(
            top_row2,
            text="☀️ Light Mode" if self.dark_mode else "🌙 Dark Mode",
            style="Action.TButton",
            command=self.toggle_theme
        )
        self.theme_btn.pack(side=tk.RIGHT, padx=(6, 0))

        reg_reader_btn = ttk.Button(
            top_row2,
            text="📖 Windows Reader Setup",
            style="Action.TButton",
            command=self.register_windows_reader
        )
        reg_reader_btn.pack(side=tk.RIGHT, padx=(6, 0))

        # ==========================================
        # 2. MIDDLE SPLIT: Dual-Tab Items List & Settings
        # ==========================================
        middle_paned = ttk.PanedWindow(main_frame, orient=tk.HORIZONTAL)
        middle_paned.pack(fill=tk.BOTH, expand=True, pady=(0, 8))

        # --- Left Pane: Dual-Tab Notebook for Folders & Existing PDFs ---
        self.left_notebook = ttk.Notebook(middle_paned)
        middle_paned.add(self.left_notebook, weight=3)

        # ----------------------------------------------------
        # Tab A: Image Folders & Comic Archives (CBR/CBZ)
        # ----------------------------------------------------
        folder_tab = ttk.Frame(self.left_notebook, padding="6")
        self.left_notebook.add(folder_tab, text="  📁 Folders & Comic Archives (CBR/CBZ)  ")

        # Top Directory Filter Toolbar
        folder_filter_bar = ttk.Frame(folder_tab)
        folder_filter_bar.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(folder_filter_bar, text="📁 Directory Filter:", font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT, padx=(0, 4))
        self.folder_dir_filter_var = tk.StringVar(value="All Directories")
        self.folder_dir_filter_cb = ttk.Combobox(folder_filter_bar, textvariable=self.folder_dir_filter_var, state="readonly", width=28)
        self.folder_dir_filter_cb.pack(side=tk.LEFT, padx=(0, 4))
        self.folder_dir_filter_cb.bind("<<ComboboxSelected>>", lambda e: self._apply_folder_filter())
        ttk.Button(folder_filter_bar, text="Clear", width=5, command=self._clear_folder_filter).pack(side=tk.LEFT, padx=2)
        ttk.Button(folder_filter_bar, text="☑ Select Directory", command=self._select_all_in_folder_dir).pack(side=tk.LEFT, padx=2)
        ttk.Button(folder_filter_bar, text="📁 Move Selected...", command=self.move_selected_to_subfolder).pack(side=tk.LEFT, padx=2)

        columns_f = ("name", "dir", "images", "status")
        self.folder_tree = ttk.Treeview(folder_tab, columns=columns_f, show="headings", selectmode="extended")
        self.folder_tree.heading("name", text="Folder / Comic Archive Title")
        self.folder_tree.heading("dir", text="Directory / Subfolder")
        self.folder_tree.heading("images", text="Content")
        self.folder_tree.heading("status", text="Status")
        self.folder_tree.column("name", width=260)
        self.folder_tree.column("dir", width=170)
        self.folder_tree.column("images", width=80, anchor=tk.CENTER)
        self.folder_tree.column("status", width=110, anchor=tk.CENTER)

        tree_scroll_f = ttk.Scrollbar(folder_tab, orient=tk.VERTICAL, command=self.folder_tree.yview)
        self.folder_tree.configure(yscrollcommand=tree_scroll_f.set)

        self.folder_tree.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        tree_scroll_f.pack(side=tk.RIGHT, fill=tk.Y, before=self.folder_tree)

        # Configure sortable columns (Clicking column header organizes by Status, Name, Directory, or Content)
        setup_treeview_sorting(self.folder_tree, {"name": "str", "dir": "str", "images": "num", "status": "status"})

        folder_btn_bar = ttk.Frame(folder_tab)
        folder_btn_bar.pack(fill=tk.X, pady=(6, 0))

        ttk.Button(folder_btn_bar, text="Select All", command=lambda: self.folder_tree.selection_set(self.folder_tree.get_children())).pack(side=tk.LEFT, padx=2)
        ttk.Button(folder_btn_bar, text="Deselect All", command=lambda: self.folder_tree.selection_remove(self.folder_tree.get_children())).pack(side=tk.LEFT, padx=2)
        ttk.Button(folder_btn_bar, text="📖 Read Book", command=self.open_selected_folder_in_reader).pack(side=tk.LEFT, padx=3)
        ttk.Button(folder_btn_bar, text="✏️ Rearrange / Edit", command=self.open_selected_folder_in_editor).pack(side=tk.LEFT, padx=3)
        ttk.Button(folder_btn_bar, text="👾 Aseprite", command=self.open_selected_folder_in_aseprite).pack(side=tk.LEFT, padx=3)
        ttk.Button(folder_btn_bar, text="🗑 Delete Selected...", command=self.delete_selected_folders).pack(side=tk.LEFT, padx=3)

        self.folder_tree.bind("<Double-Button-1>", lambda e: self.open_selected_folder_in_reader())
        self.folder_tree.bind("<Button-3>", self._show_folder_context_menu)

        self.folder_count_lbl = ttk.Label(folder_btn_bar, text="0 folders found", font=("Segoe UI", 9, "italic"))
        self.folder_count_lbl.pack(side=tk.RIGHT, padx=5)

        # ----------------------------------------------------
        # Tab B: Existing PDF Files (Direct PDF Translation)
        # ----------------------------------------------------
        pdf_tab_view = ttk.Frame(self.left_notebook, padding="6")
        self.left_notebook.add(pdf_tab_view, text="  📄 Existing PDF Files  ")

        # Top Directory Filter Toolbar
        pdf_filter_bar = ttk.Frame(pdf_tab_view)
        pdf_filter_bar.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(pdf_filter_bar, text="📁 Directory Filter:", font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT, padx=(0, 4))
        self.pdf_dir_filter_var = tk.StringVar(value="All Directories")
        self.pdf_dir_filter_cb = ttk.Combobox(pdf_filter_bar, textvariable=self.pdf_dir_filter_var, state="readonly", width=28)
        self.pdf_dir_filter_cb.pack(side=tk.LEFT, padx=(0, 4))
        self.pdf_dir_filter_cb.bind("<<ComboboxSelected>>", lambda e: self._apply_pdf_filter())
        ttk.Button(pdf_filter_bar, text="Clear", width=5, command=self._clear_pdf_filter).pack(side=tk.LEFT, padx=2)
        ttk.Button(pdf_filter_bar, text="☑ Select Directory", command=self._select_all_in_pdf_dir).pack(side=tk.LEFT, padx=2)
        ttk.Button(pdf_filter_bar, text="📁 Move Selected...", command=self.move_selected_to_subfolder).pack(side=tk.LEFT, padx=2)

        columns_p = ("name", "dir", "pages", "status")
        self.pdf_tree = ttk.Treeview(pdf_tab_view, columns=columns_p, show="headings", selectmode="extended")
        self.pdf_tree.heading("name", text="PDF Document Title")
        self.pdf_tree.heading("dir", text="Directory / Subfolder")
        self.pdf_tree.heading("pages", text="Pages")
        self.pdf_tree.heading("status", text="Status")
        self.pdf_tree.column("name", width=260)
        self.pdf_tree.column("dir", width=170)
        self.pdf_tree.column("pages", width=70, anchor=tk.CENTER)
        self.pdf_tree.column("status", width=110, anchor=tk.CENTER)

        tree_scroll_p = ttk.Scrollbar(pdf_tab_view, orient=tk.VERTICAL, command=self.pdf_tree.yview)
        self.pdf_tree.configure(yscrollcommand=tree_scroll_p.set)

        self.pdf_tree.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        tree_scroll_p.pack(side=tk.RIGHT, fill=tk.Y, before=self.pdf_tree)

        # Configure sortable columns (Clicking column header organizes by Status, Name, Directory, or Pages)
        setup_treeview_sorting(self.pdf_tree, {"name": "str", "dir": "str", "pages": "num", "status": "status"})

        pdf_btn_bar = ttk.Frame(pdf_tab_view)
        pdf_btn_bar.pack(fill=tk.X, pady=(6, 0))

        ttk.Button(pdf_btn_bar, text="Select All", command=lambda: self.pdf_tree.selection_set(self.pdf_tree.get_children())).pack(side=tk.LEFT, padx=2)
        ttk.Button(pdf_btn_bar, text="Deselect All", command=lambda: self.pdf_tree.selection_remove(self.pdf_tree.get_children())).pack(side=tk.LEFT, padx=2)
        ttk.Button(pdf_btn_bar, text="📖 Read Book", command=self.open_selected_pdf_in_reader).pack(side=tk.LEFT, padx=2)
        ttk.Button(pdf_btn_bar, text="✏️ Rearrange Pages", command=self.open_selected_pdf_in_editor).pack(side=tk.LEFT, padx=2)
        ttk.Button(pdf_btn_bar, text="👾 Aseprite", command=self.open_selected_pdf_in_aseprite).pack(side=tk.LEFT, padx=2)
        ttk.Button(pdf_btn_bar, text="🎨 Photoshop (PDF)", command=self.open_selected_pdf_in_photoshop).pack(side=tk.LEFT, padx=2)
        ttk.Button(pdf_btn_bar, text="➕ Add PDF(s)...", style="Action.TButton", command=self.add_custom_pdfs).pack(side=tk.LEFT, padx=2)
        ttk.Button(pdf_btn_bar, text="🗑 Delete Selected...", command=self.delete_selected_pdfs).pack(side=tk.LEFT, padx=2)

        self.pdf_tree.bind("<Double-Button-1>", lambda e: self.open_selected_pdf_in_reader())
        self.pdf_tree.bind("<Button-3>", self._show_pdf_context_menu)

        self.pdf_count_lbl = ttk.Label(pdf_btn_bar, text="0 PDFs found", font=("Segoe UI", 9, "italic"))
        self.pdf_count_lbl.pack(side=tk.RIGHT, padx=5)

        self.left_notebook.bind("<<NotebookTabChanged>>", self._on_notebook_tab_changed)

        # --- Right Pane: Settings Notebook ---
        settings_notebook = ttk.Notebook(middle_paned)
        middle_paned.add(settings_notebook, weight=2)

        # Tab 1: PDF Options
        pdf_tab = ttk.Frame(settings_notebook, padding="10")
        settings_notebook.add(pdf_tab, text="  PDF & Output Settings  ")

        ttk.Label(pdf_tab, text="Multiple Folders Batch Mode:", style="SubHeader.TLabel").pack(anchor=tk.W, pady=(0, 4))
        self.batch_mode_var = tk.StringVar(value=self.settings.get("batch_mode", "separate"))
        bm_frame = ttk.Frame(pdf_tab)
        bm_frame.pack(fill=tk.X, pady=(0, 6))
        ttk.Radiobutton(bm_frame, text="Separate PDFs (One PDF per folder - Default)", variable=self.batch_mode_var, value="separate", command=self._update_action_button_text).pack(anchor=tk.W)
        ttk.Radiobutton(bm_frame, text="Combine into 1 PDF (Merge all selected folders)", variable=self.batch_mode_var, value="combine", command=self._update_action_button_text).pack(anchor=tk.W)

        ttk.Label(pdf_tab, text="Quality Preset:", style="SubHeader.TLabel").pack(anchor=tk.W, pady=(4, 4))
        self.quality_var = tk.IntVar(value=self.settings.get("quality", 100))
        q_frame = ttk.Frame(pdf_tab)
        q_frame.pack(fill=tk.X, pady=(0, 6))
        ttk.Radiobutton(q_frame, text="100% Maximum Clarity (Lossless)", variable=self.quality_var, value=100).pack(anchor=tk.W)
        ttk.Radiobutton(q_frame, text="95% High Quality (Compressed)", variable=self.quality_var, value=95).pack(anchor=tk.W)
        ttk.Radiobutton(q_frame, text="85% Standard", variable=self.quality_var, value=85).pack(anchor=tk.W)

        ttk.Label(pdf_tab, text="PDF Translation Resolution (DPI):", style="SubHeader.TLabel").pack(anchor=tk.W, pady=(4, 2))
        self.dpi_var = tk.IntVar(value=self.settings.get("dpi", 200))
        dpi_frame = ttk.Frame(pdf_tab)
        dpi_frame.pack(fill=tk.X, pady=(0, 6))
        ttk.Radiobutton(dpi_frame, text="200 DPI (Recommended - Crisp & Fast)", variable=self.dpi_var, value=200).pack(anchor=tk.W)
        ttk.Radiobutton(dpi_frame, text="300 DPI (Ultra Sharp - High Detail Scans)", variable=self.dpi_var, value=300).pack(anchor=tk.W)
        ttk.Radiobutton(dpi_frame, text="150 DPI (Fast / Compact File Size)", variable=self.dpi_var, value=150).pack(anchor=tk.W)

        self.overwrite_var = tk.BooleanVar(value=self.settings.get("overwrite", False))
        ttk.Checkbutton(pdf_tab, text="Overwrite existing output files", variable=self.overwrite_var).pack(anchor=tk.W, pady=(0, 4))

        self.delete_source_var = tk.BooleanVar(value=self.settings.get("delete_source", False))
        self.delete_source_cb = ttk.Checkbutton(
            pdf_tab,
            text="🗑 Delete image folder after verified PDF creation (Dangerous)",
            variable=self.delete_source_var,
            command=self._on_toggle_delete_source
        )
        self.delete_source_cb.pack(anchor=tk.W, pady=(0, 2))

        self.delete_orig_pdf_var = tk.BooleanVar(value=self.settings.get("delete_orig_pdf", False))
        self.delete_orig_pdf_cb = ttk.Checkbutton(
            pdf_tab,
            text="🗑 Delete original PDF after verified 300 DPI creation (To Recycle Bin)",
            variable=self.delete_orig_pdf_var,
            command=self._on_toggle_delete_orig_pdf
        )
        self.delete_orig_pdf_cb.pack(anchor=tk.W, pady=(0, 6))

        ttk.Label(pdf_tab, text="Output Directory:", style="SubHeader.TLabel").pack(anchor=tk.W, pady=(4, 4))
        self.output_same_var = tk.BooleanVar(value=self.settings.get("output_same", True))
        ttk.Radiobutton(pdf_tab, text="Save alongside source book (Default)", variable=self.output_same_var, value=True, command=self._toggle_output_entry).pack(anchor=tk.W)
        ttk.Radiobutton(pdf_tab, text="Custom output directory:", variable=self.output_same_var, value=False, command=self._toggle_output_entry).pack(anchor=tk.W)

        out_box = ttk.Frame(pdf_tab)
        out_box.pack(fill=tk.X, pady=(4, 0))
        self.custom_output_entry = ttk.Entry(out_box)
        saved_custom_out = self.settings.get("custom_output_dir", "").strip()
        if saved_custom_out:
            anchor = Path(saved_custom_out).anchor
            if not anchor or Path(anchor).exists():
                self.custom_output_entry.insert(0, saved_custom_out)
            else:
                # Stale drive letter from another machine/mount: fall back safely to alongside-source
                self.output_same_var.set(True)
        self.custom_output_btn = ttk.Button(out_box, text="...", width=3, command=self.browse_output_directory)
        self.custom_output_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        self.custom_output_btn.pack(side=tk.LEFT)

        self.preserve_dir_var = tk.BooleanVar(value=self.settings.get("preserve_dir_structure", True))
        self.preserve_dir_cb = ttk.Checkbutton(
            pdf_tab,
            text="📁 Preserve subfolder directory structure in custom output",
            variable=self.preserve_dir_var
        )
        self.preserve_dir_cb.pack(anchor=tk.W, pady=(4, 6))
        self._toggle_output_entry()

        # Tab 2: Translation Options (Optional)
        self.trans_tab = ttk.Frame(settings_notebook, padding="10")
        settings_notebook.add(self.trans_tab, text="  Translator Settings  ")

        self.enable_trans_var = tk.BooleanVar(value=self.settings.get("enable_trans", False))
        self.trans_check = ttk.Checkbutton(
            self.trans_tab,
            text="Enable Japanese Translation for Folder Conversion",
            variable=self.enable_trans_var,
            style="SubHeader.TLabel",
            command=self._toggle_translation_controls
        )
        self.trans_check.pack(anchor=tk.W, pady=(0, 6))

        # Output Mode Frame
        ttk.Label(self.trans_tab, text="Translation Output Mode:", style="SubHeader.TLabel").pack(anchor=tk.W, pady=(4, 2))
        self.trans_mode_var = tk.StringVar(value=self.settings.get("trans_mode", "replace"))
        self.r_replace = ttk.Radiobutton(
            self.trans_tab,
            text="In-Place Scanlation (Typeset into speech bubbles)",
            variable=self.trans_mode_var,
            value="replace"
        )
        self.r_replace.pack(anchor=tk.W)
        self.r_guide = ttk.Radiobutton(
            self.trans_tab,
            text="Companion Guide (.md & .txt translation notes)",
            variable=self.trans_mode_var,
            value="guide"
        )
        self.r_guide.pack(anchor=tk.W)
        self.r_both = ttk.Radiobutton(
            self.trans_tab,
            text="Both (Translated PDF + Companion Guide)",
            variable=self.trans_mode_var,
            value="both"
        )
        self.r_both.pack(anchor=tk.W)

        lang_frame = ttk.Frame(self.trans_tab)
        lang_frame.pack(fill=tk.X, pady=(6, 6))
        ttk.Label(lang_frame, text="Source:").grid(row=0, column=0, sticky=tk.W, pady=2)
        self.src_lang_cb = ttk.Combobox(lang_frame, values=["Japanese (ja)", "Korean (ko)", "Chinese (zh)"], width=15)
        saved_src_idx = min(len(self.src_lang_cb["values"]) - 1, max(0, self.settings.get("src_lang_idx", 0)))
        self.src_lang_cb.current(saved_src_idx)
        self.src_lang_cb.grid(row=0, column=1, padx=5, pady=2)

        ttk.Label(lang_frame, text="Target:").grid(row=1, column=0, sticky=tk.W, pady=2)
        self.dest_lang_cb = ttk.Combobox(lang_frame, values=["English (en)", "Spanish (es)", "French (fr)", "German (de)"], width=15)
        saved_dest_idx = min(len(self.dest_lang_cb["values"]) - 1, max(0, self.settings.get("dest_lang_idx", 0)))
        self.dest_lang_cb.current(saved_dest_idx)
        self.dest_lang_cb.grid(row=1, column=1, padx=5, pady=2)

        ttk.Label(self.trans_tab, text="Translation Engine:", style="SubHeader.TLabel").pack(anchor=tk.W, pady=(4, 2))
        self.engine_var = tk.StringVar(value=self.settings.get("engine", "auto"))
        self.r_eng_auto = ttk.Radiobutton(self.trans_tab, text="Auto (OCR + Free Google Translate)", variable=self.engine_var, value="auto")
        self.r_eng_auto.pack(anchor=tk.W)
        self.r_eng_ollama = ttk.Radiobutton(self.trans_tab, text="Ollama Local Vision AI (llama3.2-vision)", variable=self.engine_var, value="ollama")
        self.r_eng_ollama.pack(anchor=tk.W)

        # Wire variable traces to persist settings automatically on change
        for v in (self.batch_mode_var, self.quality_var, self.dpi_var, self.overwrite_var, self.delete_source_var,
                  self.delete_orig_pdf_var, self.output_same_var, self.preserve_dir_var, self.enable_trans_var,
                  self.trans_mode_var, self.engine_var):
            v.trace_add("write", lambda *args: self._save_settings())

        self.src_lang_cb.bind("<<ComboboxSelected>>", lambda e: self._save_settings())
        self.dest_lang_cb.bind("<<ComboboxSelected>>", lambda e: self._save_settings())

        self.trans_status_lbl = ttk.Label(
            self.trans_tab,
            text="Tip: When translating PDF files, the PDF pages are extracted at chosen DPI, speech bubbles are in-place typeset, and saved as a high-quality translated PDF.",
            font=("Segoe UI", 8, "italic"),
            foreground="#555555",
            wraplength=280
        )
        self.trans_status_lbl.pack(anchor=tk.W, pady=(8, 0))

        self._toggle_translation_controls()

        # ==========================================
        # 3. DEDICATED PROGRESS DASHBOARD
        # ==========================================
        progress_dashboard = ttk.LabelFrame(main_frame, text=" Progress & Status ", padding="10")
        progress_dashboard.pack(fill=tk.X, pady=(0, 8))

        # --- Sub-bar 1: Current Book / PDF Page Progress ---
        cur_header_frame = ttk.Frame(progress_dashboard)
        cur_header_frame.pack(fill=tk.X, pady=(0, 2))
        ttk.Label(cur_header_frame, text="Current Item:", style="ProgressTitle.TLabel").pack(side=tk.LEFT)
        self.current_book_lbl = ttk.Label(cur_header_frame, text="Idle", style="ProgressText.TLabel")
        self.current_book_lbl.pack(side=tk.LEFT, padx=(5, 0))
        self.current_percent_lbl = ttk.Label(cur_header_frame, text="0%", style="ProgressPercent.TLabel")
        self.current_percent_lbl.pack(side=tk.RIGHT)

        self.current_progress_bar = ttk.Progressbar(progress_dashboard, orient=tk.HORIZONTAL, mode='determinate')
        self.current_progress_bar.pack(fill=tk.X, pady=(0, 8))

        # --- Sub-bar 2: Overall Batch Progress ---
        ovr_header_frame = ttk.Frame(progress_dashboard)
        ovr_header_frame.pack(fill=tk.X, pady=(0, 2))
        ttk.Label(ovr_header_frame, text="Overall Batch:", style="ProgressTitle.TLabel").pack(side=tk.LEFT)
        self.overall_book_lbl = ttk.Label(ovr_header_frame, text="0 / 0 completed", style="ProgressText.TLabel")
        self.overall_book_lbl.pack(side=tk.LEFT, padx=(5, 0))
        self.overall_percent_lbl = ttk.Label(ovr_header_frame, text="0%", style="ProgressPercent.TLabel")
        self.overall_percent_lbl.pack(side=tk.RIGHT)

        self.overall_progress_bar = ttk.Progressbar(progress_dashboard, orient=tk.HORIZONTAL, mode='determinate')
        self.overall_progress_bar.pack(fill=tk.X, pady=(0, 2))

        # ==========================================
        # 4. ACTION BAR BUTTONS
        # ==========================================
        action_bar = ttk.Frame(main_frame)
        action_bar.pack(fill=tk.X, pady=(0, 8))

        initial_start_text = "📚 Combine Selected Folders into 1 PDF" if self.settings.get("batch_mode") == "combine" else "🚀 Convert Selected Folders to Separate PDFs"
        self.start_btn = ttk.Button(
            action_bar,
            text=initial_start_text,
            style="Primary.TButton",
            command=self.start_processing
        )
        self.start_btn.pack(side=tk.LEFT, padx=(0, 6))

        self.rerender_300_btn = ttk.Button(
            action_bar,
            text="✨ Convert to 300 DPI PDF",
            style="Action.TButton",
            command=self.start_pdf_high_dpi_rerender
        )

        self.cancel_btn = ttk.Button(
            action_bar,
            text="⏹ Stop / Cancel",
            style="Action.TButton",
            state=tk.DISABLED,
            command=self.cancel_processing
        )
        self.cancel_btn.pack(side=tk.LEFT, padx=(0, 6))

        open_folder_btn = ttk.Button(action_bar, text="📂 Open Output Folder", style="Action.TButton", command=self.open_output_folder)
        open_folder_btn.pack(side=tk.LEFT, padx=4)

        dupe_action_btn = ttk.Button(action_bar, text="🧹 Manage Duplicates", style="Action.TButton", command=self.open_duplicate_manager)
        dupe_action_btn.pack(side=tk.LEFT, padx=4)

        aseprite_pick_btn = ttk.Button(
            action_bar,
            text="👾 Import Image(s) to Aseprite...",
            style="Action.TButton",
            command=self.import_any_images_to_aseprite
        )
        aseprite_pick_btn.pack(side=tk.LEFT, padx=4)

        # ==========================================
        # 5. BOTTOM LOG WINDOW
        # ==========================================
        log_frame = ttk.LabelFrame(main_frame, text=" Activity Log ", padding="6")
        log_frame.pack(fill=tk.BOTH, expand=False, pady=(0, 0))

        self.log_text = tk.Text(log_frame, height=7, wrap=tk.WORD, font=("Consolas", 9), bg="#1e1e1e", fg="#d4d4d4")
        log_scroll = ttk.Scrollbar(log_frame, orient=tk.VERTICAL, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=log_scroll.set)

        self.log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        log_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        self.log("Ready. Select books or PDFs and click the action button to begin.")

    def _on_toggle_delete_source(self):
        if self.delete_source_var.get():
            confirm = messagebox.askyesno(
                "Confirm Opt-In Source Deletion",
                "CAUTION: If enabled, raw scan folders will be deleted once their PDF has been successfully compiled and verified.\n\n"
                "Are you sure you want to enable automatic source folder deletion?",
                default="no"
            )
            if not confirm:
                self.delete_source_var.set(False)

    def _on_toggle_delete_orig_pdf(self):
        if self.delete_orig_pdf_var.get():
            confirm = messagebox.askyesno(
                "Confirm Original PDF Deletion Setting",
                "CAUTION: If enabled, original lower-resolution PDFs will be safely moved to the Windows Recycle Bin "
                "once their high-resolution 300 DPI PDF has been compiled and verified.\n\n"
                "Are you sure you want to enable original PDF deletion?",
                default="no"
            )
            if not confirm:
                self.delete_orig_pdf_var.set(False)
            else:
                self.log("⚠️ Original PDF deletion enabled: Lower-res PDFs will be moved to Recycle Bin after 300 DPI creation.")
        else:
            self.log("Original PDF deletion disabled.")

    def cancel_processing(self):
        if self.is_processing and not self.cancel_event.is_set():
            self.cancel_event.set()
            self.cancel_btn.configure(state=tk.DISABLED, text="Cancelling...")
            self.log("🛑 Cancellation requested! Halting operations after cleaning up temporary files...")
            self.update_current_progress(0, 1, "Cancelling... disposing temporary files")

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
                self.start_btn.configure(text="🚀 Convert Selected Folders to Separate PDFs")
        else:
            self.start_btn.configure(text="🌐 Translate Selected PDF Files")

    def _on_notebook_tab_changed(self, event):
        tab_idx = self.left_notebook.index(self.left_notebook.select())
        if tab_idx == 0:
            self._update_action_button_text()
            try:
                self.rerender_300_btn.pack_forget()
            except Exception:
                pass
            self._toggle_translation_controls()
        else:
            self.start_btn.configure(text="🌐 Translate Selected PDF Files")
            try:
                self.rerender_300_btn.pack(side=tk.LEFT, padx=(0, 6), before=self.cancel_btn)
            except Exception:
                pass
            # When on PDF tab, enable translation controls
            self.r_replace.configure(state=tk.NORMAL)
            self.r_guide.configure(state=tk.NORMAL)
            self.r_both.configure(state=tk.NORMAL)
            self.src_lang_cb.configure(state=tk.NORMAL)
            self.dest_lang_cb.configure(state=tk.NORMAL)
            self.r_eng_auto.configure(state=tk.NORMAL)
            self.r_eng_ollama.configure(state=tk.NORMAL)

    def _toggle_output_entry(self):
        is_custom = not self.output_same_var.get()
        state = tk.NORMAL if is_custom else tk.DISABLED
        self.custom_output_entry.configure(state=state)
        self.custom_output_btn.configure(state=state)
        if hasattr(self, "preserve_dir_cb"):
            self.preserve_dir_cb.configure(state=state)

    def _toggle_translation_controls(self):
        tab_idx = 0
        try:
            tab_idx = self.left_notebook.index(self.left_notebook.select())
        except Exception:
            pass

        # If on PDF tab, translation controls are always enabled
        if tab_idx == 1:
            state = tk.NORMAL
        else:
            enabled = self.enable_trans_var.get()
            state = tk.NORMAL if enabled else tk.DISABLED

        self.r_replace.configure(state=state)
        self.r_guide.configure(state=state)
        self.r_both.configure(state=state)
        self.src_lang_cb.configure(state=state)
        self.dest_lang_cb.configure(state=state)
        self.r_eng_auto.configure(state=state)
        self.r_eng_ollama.configure(state=state)

    def log(self, message: str):
        """Append message to log queue and activity log file."""
        timestamp = time.strftime("[%H:%M:%S] ")
        formatted = timestamp + message
        self.log_queue.put(formatted)
        try:
            with open(ACTIVITY_LOG_PATH, "a", encoding="utf-8") as f:
                f.write(formatted + "\n")
        except Exception:
            pass

    def _start_log_consumer(self):
        """Periodically pulls logs from the queue and inserts into log_text."""
        try:
            while True:
                msg = self.log_queue.get_nowait()
                self.log_text.insert(tk.END, msg + "\n")
                self.log_text.see(tk.END)
        except queue.Empty:
            pass
        self.root.after(100, self._start_log_consumer)

    def update_current_progress(self, current: int, total: int, status_text: str = ""):
        """Thread-safe update for the Current Book/PDF progress bar."""
        def _update():
            self.current_progress_bar.configure(maximum=max(1, total), value=current)
            percent = (current / total * 100.0) if total > 0 else 0.0
            self.current_percent_lbl.configure(text=f"{percent:.1f}%")
            if status_text:
                self.current_book_lbl.configure(text=status_text)
        self.root.after(0, _update)

    def update_overall_progress(self, current: int, total: int, status_text: str = ""):
        """Thread-safe update for the Overall Batch progress bar."""
        def _update():
            self.overall_progress_bar.configure(maximum=max(1, total), value=current)
            percent = (current / total * 100.0) if total > 0 else 0.0
            self.overall_percent_lbl.configure(text=f"{percent:.1f}%")
            if status_text:
                self.overall_book_lbl.configure(text=status_text)
        self.root.after(0, _update)

    def browse_directory(self):
        selected = filedialog.askdirectory(initialdir=self.current_dir, title="Select Books Directory")
        if selected:
            self.current_dir = Path(selected)
            self.dir_entry.delete(0, tk.END)
            self.dir_entry.insert(0, str(self.current_dir))
            self._save_settings()
            self.scan_books()

    def browse_output_directory(self):
        selected = filedialog.askdirectory(initialdir=self.current_dir, title="Select Output Directory")
        if selected:
            self.custom_output_entry.delete(0, tk.END)
            self.custom_output_entry.insert(0, selected)
            self._save_settings()

    def _get_target_output_dir(self, item: Path, custom_out: Path | None) -> Path:
        """
        Determines destination directory for an item.
        If custom_out is None, saves alongside item (in item.parent).
        If custom_out is provided:
          - If preserve_dir_structure is enabled, replicates the relative subfolder
            path under custom_out.
          - Otherwise, saves directly into custom_out.
        """
        if not custom_out:
            return item.parent

        preserve = self.preserve_dir_var.get() if hasattr(self, "preserve_dir_var") else True
        if preserve and hasattr(self, "current_dir") and self.current_dir:
            try:
                rel = item.parent.relative_to(self.current_dir)
                return (custom_out / rel).resolve()
            except (ValueError, Exception):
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
                self.folder_tree.insert(
                    "", tk.END,
                    iid=item["iid"],
                    values=(item["name"], item["dir"], item["content"], item["status"])
                )
                visible_count += 1

        total = len(self.folder_items_data)
        if not is_all:
            self.folder_count_lbl.config(text=f"{visible_count} of {total} shown ({selected_filter})")
        else:
            folders_cnt = sum(1 for d in self.folder_items_data if not d.get("is_archive"))
            archives_cnt = total - folders_cnt
            self.folder_count_lbl.config(text=f"{folders_cnt} folder(s), {archives_cnt} archive(s)")

    def _clear_folder_filter(self):
        if hasattr(self, "folder_dir_filter_cb"):
            values = self.folder_dir_filter_cb.cget("values")
            if values:
                self.folder_dir_filter_var.set(values[0])
            else:
                self.folder_dir_filter_var.set("All Directories")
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
                self.pdf_tree.insert(
                    "", tk.END,
                    iid=item["iid"],
                    values=(item["name"], item["dir"], item["pages"], item["status"])
                )
                visible_count += 1

        total = len(self.pdf_items_data)
        if not is_all:
            self.pdf_count_lbl.config(text=f"{visible_count} of {total} shown ({selected_filter})")
        else:
            self.pdf_count_lbl.config(text=f"{total} PDF(s) found")

    def _clear_pdf_filter(self):
        if hasattr(self, "pdf_dir_filter_cb"):
            values = self.pdf_dir_filter_cb.cget("values")
            if values:
                self.pdf_dir_filter_var.set(values[0])
            else:
                self.pdf_dir_filter_var.set("All Directories")
        self._apply_pdf_filter()

    def _select_all_in_pdf_dir(self):
        visible = self.pdf_tree.get_children()
        if visible:
            self.pdf_tree.selection_set(visible)

    def add_custom_pdfs(self):
        """Allows user to select PDF files from anywhere on disk to add to the PDF list."""
        files = filedialog.askopenfilenames(
            initialdir=self.current_dir,
            title="Select PDF Files to Translate",
            filetypes=[("PDF Documents", "*.pdf"), ("All Files", "*.*")]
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
                    item_dict = {
                        "iid": str(p),
                        "name": p.name,
                        "dir": dir_display,
                        "pages": page_cnt,
                        "status": "Ready"
                    }
                    self.pdf_items_data.append(item_dict)
                    added_count += 1

            if added_count:
                pdf_dirs = set(d["dir"] for d in self.pdf_items_data)
                sorted_pdf_dirs = sorted(list(pdf_dirs), key=lambda s: (s != "(Root Directory)", s.lower()))
                self.pdf_dir_filter_cb["values"] = [f"All Directories ({len(self.pdf_items_data)})"] + sorted_pdf_dirs
                self._apply_pdf_filter()
                for f_str in files:
                    if self.pdf_tree.exists(f_str):
                        self.pdf_tree.selection_add(f_str)
                self.log(f"Added {added_count} external PDF file(s) to list.")

    def scan_books(self):
        """Scans the workspace directory recursively for folders and PDF files."""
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
        self.log(f"Scanning '{root_path.name}' for image book folders & PDF files...")

        # 1. Scan image folders & comic archives (CBR/CBZ)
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
                "is_archive": False
            })

        for a in archives:
            pdf_path = a.parent / f"{a.stem}.pdf"
            status = "Already Converted" if pdf_path.exists() else "Ready"
            arch_type = f"{a.suffix.upper()[1:]} Comic"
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
                "content": arch_type,
                "status": status,
                "is_archive": True
            })

        sorted_folder_dirs = sorted(list(folder_dirs), key=lambda s: (s != "(Root Directory)", s.lower()))
        folder_filter_options = [f"All Directories ({len(self.folder_items_data)})"] + sorted_folder_dirs
        self.folder_dir_filter_cb["values"] = folder_filter_options
        self.folder_dir_filter_var.set(folder_filter_options[0])
        self._apply_folder_filter()

        # 2. Scan existing PDF files
        pdfs = folder_to_pdf.find_pdf_files(root_path, recursive=True)
        self.discovered_pdfs = pdfs
        pdf_dirs = set()

        for p in pdfs:
            # Check if translation or 300 DPI already exists
            t_pdf = p.parent / f"{p.stem} [English Translated].pdf"
            h_pdf = p.parent / f"{p.stem} [300 DPI].pdf"
            is_300, reason = folder_to_pdf.is_pdf_already_300_dpi(p)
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
                "status": status
            })

        sorted_pdf_dirs = sorted(list(pdf_dirs), key=lambda s: (s != "(Root Directory)", s.lower()))
        pdf_filter_options = [f"All Directories ({len(self.pdf_items_data)})"] + sorted_pdf_dirs
        self.pdf_dir_filter_cb["values"] = pdf_filter_options
        self.pdf_dir_filter_var.set(pdf_filter_options[0])
        self._apply_pdf_filter()

        self.log(f"Scan complete: Found {len(folders)} folder(s), {len(archives)} comic archive(s), and {len(pdfs)} PDF file(s).")

        # Select all in active tab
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
        """Validates custom output directory before starting a batch job."""
        if self.output_same_var.get():
            return True, None
        raw = self.custom_output_entry.get().strip()
        if not raw:
            messagebox.showwarning(
                "Custom Output Directory Empty",
                "Please choose a custom output directory, or switch back to 'Save alongside source book'."
            )
            return False, None
        cand = Path(raw)
        if cand.anchor and not Path(cand.anchor).exists():
            messagebox.showerror(
                "Output Drive Unavailable",
                f"The configured custom output drive does not exist:\n{cand}\n\n"
                "Please choose an existing folder or select 'Save alongside source book'."
            )
            return False, None
        return True, cand

    def _start_folder_conversion(self):
        selected_ids = self.folder_tree.selection()
        if not selected_ids:
            messagebox.showwarning("No Items Selected", "Please select one or more book folders or comic archives (CBR/CBZ) from the list to convert.")
            return

        ok_out, custom_out = self._resolve_validated_custom_out()
        if not ok_out:
            return

        items_to_convert = [Path(iid) for iid in selected_ids]

        # Read settings
        quality = self.quality_var.get()
        overwrite = self.overwrite_var.get()
        enable_trans = self.enable_trans_var.get()
        trans_mode = self.trans_mode_var.get()
        src_code = self.src_lang_cb.get().split("(")[-1].replace(")", "").strip()
        dest_code = self.dest_lang_cb.get().split("(")[-1].replace(")", "").strip()
        engine = self.engine_var.get()

        # Duplicate detection check if overwrite is disabled
        if not overwrite:
            existing_items = []
            for item in items_to_convert:
                stem_name = item.stem if item.is_file() else item.name
                target_dir = self._get_target_output_dir(item, custom_out)
                target_pdf = target_dir / f"{stem_name}.pdf"
                if target_pdf.exists():
                    existing_items.append(item.name)

            if existing_items:
                preview = "\n".join([f"• {name}" for name in existing_items[:8]])
                if len(existing_items) > 8:
                    preview += f"\n... and {len(existing_items) - 8} more."
                choice = messagebox.askyesnocancel(
                    "Duplicate Converted Books Detected",
                    f"{len(existing_items)} of {len(items_to_convert)} selected item(s) already have PDFs in the destination:\n\n"
                    f"{preview}\n\n"
                    "Choose an action:\n"
                    "• Click 'Yes' to OVERWRITE all existing PDFs.\n"
                    "• Click 'No' to SKIP existing PDFs and only convert missing ones.\n"
                    "• Click 'Cancel' to abort conversion.",
                    default="no"
                )
                if choice is None:
                    self.log("Conversion cancelled by user at duplicate prompt.")
                    return
                elif choice is True:
                    overwrite = True
                    self.log("User chose to overwrite existing PDFs.")
                else:
                    self.log("User chose to skip existing PDFs.")

        # Safety confirmation if delete_source is active
        delete_source = self.delete_source_var.get()
        if delete_source:
            del_confirm = messagebox.askyesno(
                "Final Confirmation: Delete Source Folders / Archives",
                f"You have enabled source deletion for this batch of {len(items_to_convert)} item(s).\n\n"
                "All successfully converted and verified image folders / comic archives will be PERMANENTLY deleted from disk.\n\n"
                "Proceed with conversion and deletion?",
                default="no"
            )
            if not del_confirm:
                self.log("Conversion aborted: source deletion was not confirmed.")
                return

        # Check batch mode: Separate PDFs vs Combine into 1 PDF
        batch_mode = self.batch_mode_var.get() if hasattr(self, "batch_mode_var") else "separate"
        if batch_mode == "combine" and len(items_to_convert) > 1:
            common_parent = items_to_convert[0].parent
            suggested_name = common_parent.name if common_parent.name and len(common_parent.name) > 1 else items_to_convert[0].stem
            combined_title = simpledialog.askstring(
                "Combine Folders into 1 PDF",
                f"Combining {len(items_to_convert)} folders into a single PDF.\n\nEnter title for the combined PDF:",
                initialvalue=suggested_name,
                parent=self.root
            )
            if not combined_title or not combined_title.strip():
                self.log("Combined conversion cancelled (no title specified).")
                return

            combined_title = combined_title.strip()
            if not combined_title.lower().endswith(".pdf"):
                combined_filename = f"{combined_title}.pdf"
            else:
                combined_filename = combined_title

            target_pdf = (custom_out if custom_out else common_parent) / combined_filename
            if target_pdf.exists() and not overwrite:
                c_ov = messagebox.askyesno("PDF Exists", f"'{combined_filename}' already exists.\n\nOverwrite it?", default="no")
                if not c_ov:
                    return
                overwrite = True

            self.cancel_event.clear()
            self.is_processing = True
            self.start_btn.configure(state=tk.DISABLED, text="⏳ Combining Folders...")
            self.cancel_btn.configure(state=tk.NORMAL, text="⏹ Stop / Cancel")

            self.update_current_progress(0, 1, f"Combining into {combined_filename}...")
            self.update_overall_progress(0, 1, "0 / 1 combined PDF")

            thread = threading.Thread(
                target=self._combine_worker_process,
                args=(items_to_convert, target_pdf, overwrite, quality, delete_source),
                daemon=True
            )
            thread.start()
            return

        self.cancel_event.clear()
        self.is_processing = True
        self.start_btn.configure(state=tk.DISABLED, text="⏳ Processing Items...")
        self.cancel_btn.configure(state=tk.NORMAL, text="⏹ Stop / Cancel")

        self.update_current_progress(0, 1, "Initializing...")
        self.update_overall_progress(0, len(items_to_convert), f"0 / {len(items_to_convert)} items completed")

        thread = threading.Thread(
            target=self._folder_worker_process,
            args=(items_to_convert, custom_out, overwrite, quality, enable_trans, trans_mode, src_code, dest_code, engine, delete_source),
            daemon=True
        )
        thread.start()

    def _folder_worker_process(self, items, custom_out, overwrite, quality, enable_trans, trans_mode, src_code, dest_code, engine, delete_source):
        total = len(items)
        success_count = 0
        cancelled = False
        self.log(f"Starting conversion for {total} selected book item(s)...")

        try:
            for idx, item in enumerate(items, 1):
                if self.cancel_event.is_set():
                    cancelled = True
                    self.log(f"Batch cancelled by user. Stopped at item {idx}/{total}.")
                    break

                item_name = item.name
                is_archive = item.is_file() and item.suffix.lower() in folder_to_pdf.ARCHIVE_EXTENSIONS
                label_type = "Comic Archive" if is_archive else "Folder"
                self.log(f"[{idx}/{total}] Processing {label_type}: '{item_name}'...")
                self.update_overall_progress(idx - 1, total, f"Item {idx} of {total}: '{item_name}'")

                def on_page_progress(cur, tot, msg):
                    disp_msg = f"'{item_name}' - {msg}"
                    self.update_current_progress(cur, tot, disp_msg)

                # 1. Convert to PDF (either archive or folder)
                item_out = self._get_target_output_dir(item, custom_out)
                if is_archive:
                    pdf_path = folder_to_pdf.convert_cbr_to_pdf(
                        item,
                        output_dir=item_out,
                        overwrite=overwrite,
                        quality=quality,
                        page_callback=on_page_progress,
                        cancel_event=self.cancel_event,
                        delete_source=delete_source
                    )
                else:
                    pdf_path = folder_to_pdf.convert_folder_to_pdf(
                        item,
                        output_dir=item_out,
                        overwrite=overwrite,
                        quality=quality,
                        page_callback=on_page_progress,
                        cancel_event=self.cancel_event,
                        delete_source=delete_source
                    )

                if self.cancel_event.is_set():
                    cancelled = True
                    self.log(f"Conversion of '{item_name}' aborted by user.")
                    break

                if pdf_path:
                    success_count += 1
                    status_text = "Converted (Source Deleted) ✓" if (delete_source and not item.exists()) else "Converted ✓"
                    self.root.after(0, lambda it=item, st=status_text: self._set_folder_status(str(it), st))

                    # 2. Optional Translation step (for image folders)
                    if enable_trans and not is_archive:
                        folder_name = item.name
                        self.log(f"    🌐 Running translation for '{folder_name}' ({src_code} -> {dest_code}, mode: {trans_mode})...")

                        if trans_mode in ("replace", "both"):
                            self.log(f"       Inpainting & typesetting translated pages for '{folder_name}'...")
                            t_pdf, page_data = folder_to_pdf.create_translated_pdf(
                                item,
                                output_dir=item_out,
                                overwrite=overwrite,
                                quality=quality,
                                src_lang=src_code,
                                dest_lang=dest_code,
                                engine=engine,
                                page_callback=on_page_progress,
                                cancel_event=self.cancel_event
                            )
                            if self.cancel_event.is_set():
                                cancelled = True
                                break

                            if t_pdf:
                                self.log(f"    ✓ Translated PDF created: {t_pdf.name}")

                            if trans_mode == "both" and page_data:
                                guide_dir = item_out
                                md_path, txt_path = translator.save_translation_guide(folder_name, page_data, guide_dir)
                                self.log(f"    ✓ Translation companion guide saved: {md_path.name}")

                        elif trans_mode == "guide":
                            image_files = folder_to_pdf.get_image_files_in_folder(item)
                            total_pages = len(image_files)
                            page_translations = []

                            for p_idx, img_path in enumerate(image_files, 1):
                                if self.cancel_event.is_set():
                                    cancelled = True
                                    break
                                self.update_current_progress(
                                    p_idx,
                                    total_pages,
                                    f"Translating Page {p_idx}/{total_pages}: {img_path.name}"
                                )
                                trans_data = translator.translate_page(
                                    img_path,
                                    src_lang=src_code,
                                    dest_lang=dest_code,
                                    engine=engine
                                )
                                page_translations.append(trans_data)

                            if cancelled or self.cancel_event.is_set():
                                cancelled = True
                                break

                            guide_dir = item_out
                            md_path, txt_path = translator.save_translation_guide(folder_name, page_translations, guide_dir)
                            self.log(f"    ✓ Translation companion guide saved: {md_path.name}")

                else:
                    self.root.after(0, lambda it=item: self._set_folder_status(str(it), "Skipped / Error"))

                self.update_overall_progress(idx, total, f"{idx} / {total} items completed")

        finally:
            if cancelled or self.cancel_event.is_set():
                self.update_current_progress(0, 1, "Cancelled.")
                self.update_overall_progress(0, total, "Operation cancelled by user.")
                self.log(f"Operation cancelled by user. Finished {success_count}/{total} book(s) before stopping.")
                self.root.after(0, lambda: self._on_processing_complete(cancelled=True))
            else:
                self.update_current_progress(100, 100, "All operations finished.")
                self.update_overall_progress(total, total, f"Finished! {success_count}/{total} books created.")
                self.log(f"Done! Successfully processed {success_count}/{total} book item(s).")
                self.root.after(0, lambda: self._on_processing_complete(cancelled=False))

    def start_processing_separate(self):
        """Forces batch mode to separate (1 PDF per folder) and runs conversion."""
        if hasattr(self, "batch_mode_var"):
            self.batch_mode_var.set("separate")
            self._update_action_button_text()
            self._save_settings()
        self.start_processing()

    def start_processing_combine(self):
        """Forces batch mode to combine into 1 PDF and runs conversion."""
        if hasattr(self, "batch_mode_var"):
            self.batch_mode_var.set("combine")
            self._update_action_button_text()
            self._save_settings()
        self.start_processing()

    def _combine_worker_process(self, items, target_pdf, overwrite, quality, delete_source):
        self.log(f"📚 Starting combination of {len(items)} folders into single PDF: '{target_pdf.name}'...")
        try:
            def on_page_progress(cur, tot, msg):
                self.update_current_progress(cur, tot, msg)
                self.update_overall_progress(cur, tot, f"Pages: {cur}/{tot}")

            pdf_path = folder_to_pdf.convert_multiple_folders_to_single_pdf(
                items,
                target_pdf,
                overwrite=overwrite,
                quality=quality,
                page_callback=on_page_progress,
                cancel_event=self.cancel_event,
                delete_source=delete_source
            )
            if self.cancel_event.is_set():
                self.log("Combination cancelled by user.")
            elif pdf_path and pdf_path.exists():
                self.log(f"✓ Successfully combined {len(items)} folders into: {pdf_path.name}")
                self.update_overall_progress(1, 1, f"Combined PDF Created: {pdf_path.name}")
                for it in items:
                    self.root.after(0, lambda itm=it: self._set_folder_status(str(itm), "Combined ✓"))
            else:
                self.log("Failed to create combined PDF.")
        except Exception as e:
            self.log(f"Error creating combined PDF: {e}")
        finally:
            self.is_processing = False
            self.root.after(0, lambda: self.start_btn.configure(state=tk.NORMAL))
            self.root.after(0, lambda: self.cancel_btn.configure(state=tk.DISABLED, text="⏹ Stop / Cancel"))
            self.root.after(0, self._update_action_button_text)

    def _start_pdf_translation(self):
        selected_ids = self.pdf_tree.selection()
        if not selected_ids:
            messagebox.showwarning("No PDFs Selected", "Please select one or more PDF files from the list to translate.")
            return

        ok_out, custom_out = self._resolve_validated_custom_out()
        if not ok_out:
            return

        pdfs_to_translate = [Path(iid) for iid in selected_ids]

        # Read settings
        quality = self.quality_var.get()
        dpi = self.dpi_var.get()
        overwrite = self.overwrite_var.get()
        trans_mode = self.trans_mode_var.get()
        src_code = self.src_lang_cb.get().split("(")[-1].replace(")", "").strip()
        dest_code = self.dest_lang_cb.get().split("(")[-1].replace(")", "").strip()
        engine = self.engine_var.get()

        # Duplicate detection check if overwrite is disabled
        if not overwrite:
            existing_items = []
            for p in pdfs_to_translate:
                target_dir = self._get_target_output_dir(p, custom_out)
                target_pdf = target_dir / f"{p.stem} [English Translated].pdf"
                if target_pdf.exists():
                    existing_items.append(p.name)

            if existing_items:
                preview = "\n".join([f"• {name}" for name in existing_items[:8]])
                if len(existing_items) > 8:
                    preview += f"\n... and {len(existing_items) - 8} more."
                choice = messagebox.askyesnocancel(
                    "Duplicate Translated PDFs Detected",
                    f"{len(existing_items)} of {len(pdfs_to_translate)} selected PDF(s) already have translated copies:\n\n"
                    f"{preview}\n\n"
                    "Choose an action:\n"
                    "• Click 'Yes' to OVERWRITE all existing translations.\n"
                    "• Click 'No' to SKIP existing translations and only process missing ones.\n"
                    "• Click 'Cancel' to abort translation.",
                    default="no"
                )
                if choice is None:
                    self.log("Translation cancelled by user at duplicate prompt.")
                    return
                elif choice is True:
                    overwrite = True
                    self.log("User chose to overwrite existing translated PDFs.")
                else:
                    self.log("User chose to skip existing translated PDFs.")

        self.cancel_event.clear()
        self.is_processing = True
        self.start_btn.configure(state=tk.DISABLED, text="⏳ Translating PDFs...")
        self.cancel_btn.configure(state=tk.NORMAL, text="⏹ Stop / Cancel")

        self.update_current_progress(0, 1, "Initializing PDF translation...")
        self.update_overall_progress(0, len(pdfs_to_translate), f"0 / {len(pdfs_to_translate)} PDFs completed")

        thread = threading.Thread(
            target=self._pdf_worker_process,
            args=(pdfs_to_translate, custom_out, overwrite, quality, dpi, trans_mode, src_code, dest_code, engine),
            daemon=True
        )
        thread.start()

    def _pdf_worker_process(self, pdfs, custom_out, overwrite, quality, dpi, trans_mode, src_code, dest_code, engine):
        total = len(pdfs)
        success_count = 0
        cancelled = False
        self.log(f"Starting direct translation for {total} selected PDF file(s)...")

        try:
            for idx, pdf_p in enumerate(pdfs, 1):
                if self.cancel_event.is_set():
                    cancelled = True
                    self.log(f"PDF translation batch cancelled by user. Stopped at PDF {idx}/{total}.")
                    break

                pdf_name = pdf_p.name
                self.log(f"[{idx}/{total}] Translating PDF: '{pdf_name}' (mode: {trans_mode}, {dpi} DPI)...")
                self.update_overall_progress(idx - 1, total, f"PDF {idx} of {total}: '{pdf_name}'")

                def on_page_progress(cur, tot, msg):
                    disp_msg = f"'{pdf_name}' - {msg}"
                    self.update_current_progress(cur, tot, disp_msg)

                try:
                    item_out = self._get_target_output_dir(pdf_p, custom_out)
                    out_pdf, guide_data = translator.translate_pdf_file(
                        pdf_p,
                        output_dir=item_out,
                        overwrite=overwrite,
                        quality=quality,
                        mode=trans_mode,
                        src_lang=src_code,
                        dest_lang=dest_code,
                        engine=engine,
                        dpi=dpi,
                        page_callback=on_page_progress,
                        cancel_event=self.cancel_event
                    )

                    if self.cancel_event.is_set():
                        cancelled = True
                        break

                    if out_pdf or (trans_mode == "guide" and guide_data):
                        success_count += 1
                        self.root.after(0, lambda p=pdf_p: self._set_pdf_status(str(p), "Translated ✓"))
                        if out_pdf:
                            size_str = folder_to_pdf.format_size(out_pdf.stat().st_size)
                            self.log(f"    ✓ Translated PDF saved: '{out_pdf.name}' ({size_str})")
                        if trans_mode in ("guide", "both"):
                            self.log(f"    ✓ Translation companion guide saved for '{pdf_name}'")
                    else:
                        self.root.after(0, lambda p=pdf_p: self._set_pdf_status(str(p), "Skipped"))
                        self.log(f"    [-] Skipped '{pdf_name}' (already exists or no pages)")

                except Exception as e:
                    self.log(f"    [!] Error translating '{pdf_name}': {e}")
                    self.root.after(0, lambda p=pdf_p: self._set_pdf_status(str(p), "Error"))

                self.update_overall_progress(idx, total, f"{idx} / {total} PDFs completed")

        finally:
            if cancelled or self.cancel_event.is_set():
                self.update_current_progress(0, 1, "Cancelled.")
                self.update_overall_progress(0, total, "Translation cancelled by user.")
                self.log(f"Translation cancelled by user. Finished {success_count}/{total} PDF(s) before stopping.")
                self.root.after(0, lambda: self._on_processing_complete(cancelled=True))
            else:
                self.update_current_progress(100, 100, "All PDF operations finished.")
                self.update_overall_progress(total, total, f"Finished! {success_count}/{total} PDF(s) translated.")
                self.log(f"Done! Successfully processed {success_count}/{total} PDF file(s).")
                self.root.after(0, lambda: self._on_processing_complete(cancelled=False))

    def start_pdf_high_dpi_rerender(self):
        """Converts selected existing PDFs into crisp 300 DPI high-resolution PDFs."""
        if self.is_processing:
            return

        selected_ids = self.pdf_tree.selection()
        if not selected_ids:
            messagebox.showwarning("No PDFs Selected", "Please select one or more PDF files from the list to re-render to 300 DPI.")
            return

        ok_out, custom_out = self._resolve_validated_custom_out()
        if not ok_out:
            return

        pdfs_to_process = [Path(iid) for iid in selected_ids]
        quality = self.quality_var.get()
        overwrite = self.overwrite_var.get()
        target_dpi = 300

        # Check for already-300 DPI or existing high-res PDFs
        if not overwrite:
            already_300_items = []
            for p in pdfs_to_process:
                target_dir = self._get_target_output_dir(p, custom_out)
                target_pdf = target_dir / f"{p.stem} [{target_dpi} DPI].pdf"
                if target_pdf.exists():
                    already_300_items.append((p.name, f"[{target_dpi} DPI] file already exists"))
                else:
                    is_300, reason = folder_to_pdf.is_pdf_already_300_dpi(p, threshold_dpi=target_dpi - 5)
                    if is_300:
                        already_300_items.append((p.name, reason))

            if already_300_items:
                if len(already_300_items) == 1 and len(pdfs_to_process) == 1:
                    fname, reason = already_300_items[0]
                    choice = messagebox.askyesnocancel(
                        "Already 300 DPI",
                        f"Notice: '{fname}' is already 300 DPI!\n({reason})\n\n"
                        "Do you want to re-render it anyway?\n\n"
                        "• Click 'Yes' to FORCE RE-RENDER.\n"
                        "• Click 'No' or 'Cancel' to keep the existing PDF.",
                        default="no"
                    )
                    if not choice:  # False or None
                        self.log(f"300 DPI re-render skipped for '{fname}': already 300 DPI ({reason}).")
                        return
                    else:
                        overwrite = True
                        self.log(f"User chose to force re-render '{fname}' to 300 DPI.")
                else:
                    preview = "\n".join([f"• {name} ({reason})" for name, reason in already_300_items[:8]])
                    if len(already_300_items) > 8:
                        preview += f"\n... and {len(already_300_items) - 8} more."
                    choice = messagebox.askyesnocancel(
                        "Already 300 DPI Detected",
                        f"{len(already_300_items)} of {len(pdfs_to_process)} selected PDF(s) are already 300 DPI:\n\n"
                        f"{preview}\n\n"
                        "Choose an action:\n"
                        f"• Click 'Yes' to RE-RENDER ALL (force overwrite existing {target_dpi} DPI PDFs).\n"
                        "• Click 'No' to SKIP already-300 DPI files and only re-render lower-resolution PDFs.\n"
                        "• Click 'Cancel' to abort.",
                        default="no"
                    )
                    if choice is None:
                        self.log("300 DPI conversion aborted by user at already-300 DPI prompt.")
                        return
                    elif choice is True:
                        overwrite = True
                        self.log("User chose to overwrite all existing 300 DPI PDFs.")
                    else:
                        skip_names = {name for name, _ in already_300_items}
                        pdfs_to_process = [p for p in pdfs_to_process if p.name not in skip_names]
                        self.log(f"User skipped {len(already_300_items)} already-300 DPI PDF(s). {len(pdfs_to_process)} remaining to re-render.")
                        if not pdfs_to_process:
                            messagebox.showinfo("Already 300 DPI", "All selected PDF(s) are already 300 DPI. No re-rendering needed!")
                            return

        self.cancel_event.clear()
        self.is_processing = True
        self.start_btn.configure(state=tk.DISABLED)
        self.rerender_300_btn.configure(state=tk.DISABLED, text="⏳ Re-rendering...")
        self.cancel_btn.configure(state=tk.NORMAL, text="⏹ Stop / Cancel")

        self.update_current_progress(0, 1, f"Initializing {target_dpi} DPI conversion...")
        self.update_overall_progress(0, len(pdfs_to_process), f"0 / {len(pdfs_to_process)} PDFs completed")

        delete_orig = self.delete_orig_pdf_var.get()
        thread = threading.Thread(
            target=self._pdf_high_dpi_worker_process,
            args=(pdfs_to_process, custom_out, overwrite, quality, target_dpi, delete_orig),
            daemon=True
        )
        thread.start()

    def _pdf_high_dpi_worker_process(self, pdfs, custom_out, overwrite, quality, target_dpi, delete_orig=False):
        total = len(pdfs)
        success_count = 0
        cancelled = False
        self.log(f"Starting high-resolution {target_dpi} DPI conversion for {total} PDF(s)...")

        try:
            for idx, pdf_p in enumerate(pdfs, 1):
                if self.cancel_event.is_set():
                    cancelled = True
                    self.log(f"Re-rendering cancelled by user. Stopped at PDF {idx}/{total}.")
                    break

                pdf_name = pdf_p.name
                self.log(f"[{idx}/{total}] Re-rendering '{pdf_name}' at {target_dpi} DPI...")
                self.update_overall_progress(idx - 1, total, f"PDF {idx} of {total}: '{pdf_name}'")

                # Pre-check if not overwrite
                out_dir = self._get_target_output_dir(pdf_p, custom_out)
                if not overwrite:
                    out_pdf_path = out_dir / f"{pdf_p.stem} [{target_dpi} DPI].pdf"
                    if out_pdf_path.exists():
                        success_count += 1
                        self.root.after(0, lambda p=pdf_p: self._set_pdf_status(str(p), f"{target_dpi} DPI (Exists) ✓"))
                        self.log(f"    [-] Skipped '{pdf_name}': High-res PDF already exists ('{out_pdf_path.name}')")
                        self.update_overall_progress(idx, total, f"{idx} / {total} PDFs completed")
                        continue

                    already_300, reason = folder_to_pdf.is_pdf_already_300_dpi(pdf_p, threshold_dpi=target_dpi - 5)
                    if already_300:
                        success_count += 1
                        self.root.after(0, lambda p=pdf_p: self._set_pdf_status(str(p), f"Already {target_dpi} DPI ✓"))
                        self.log(f"    [-] Skipped '{pdf_name}': Already {target_dpi} DPI ({reason})")
                        self.update_overall_progress(idx, total, f"{idx} / {total} PDFs completed")
                        continue

                def on_page_progress(cur, tot, msg):
                    disp_msg = f"'{pdf_name}' - {msg}"
                    self.update_current_progress(cur, tot, disp_msg)

                try:
                    out_pdf = folder_to_pdf.convert_pdf_to_high_dpi(
                        pdf_p,
                        output_dir=out_dir,
                        target_dpi=target_dpi,
                        quality=quality,
                        overwrite=overwrite,
                        page_callback=on_page_progress,
                        cancel_event=self.cancel_event,
                        delete_source=delete_orig
                    )

                    if self.cancel_event.is_set():
                        cancelled = True
                        break

                    if out_pdf:
                        success_count += 1
                        st = f"{target_dpi} DPI (Original Deleted) ✓" if (delete_orig and not pdf_p.exists()) else f"{target_dpi} DPI ✓"
                        self.root.after(0, lambda p=pdf_p, s=st: self._set_pdf_status(str(p), s))
                        size_str = folder_to_pdf.format_size(out_pdf.stat().st_size)
                        self.log(f"    ✓ High-Res PDF created: '{out_pdf.name}' ({size_str})")
                        if delete_orig and not pdf_p.exists():
                            self.log(f"    🗑 Original PDF moved to Recycle Bin: '{pdf_name}'")
                    else:
                        self.root.after(0, lambda p=pdf_p: self._set_pdf_status(str(p), "Failed ✗"))
                        self.log(f"    [!] Failed to re-render '{pdf_name}' at {target_dpi} DPI")

                except Exception as e:
                    self.log(f"    [!] Error re-rendering '{pdf_name}': {e}")
                    self.root.after(0, lambda p=pdf_p: self._set_pdf_status(str(p), "Error ✗"))

                self.update_overall_progress(idx, total, f"{idx} / {total} PDFs completed")

        finally:
            if cancelled or self.cancel_event.is_set():
                self.update_current_progress(0, 1, "Cancelled.")
                self.update_overall_progress(0, total, "Operation cancelled by user.")
                self.log(f"300 DPI conversion cancelled by user. Completed {success_count}/{total} file(s).")
                self.root.after(0, lambda: self._on_processing_complete(cancelled=True))
            else:
                self.update_current_progress(100, 100, "All 300 DPI conversions finished.")
                self.update_overall_progress(total, total, f"Finished! {success_count}/{total} 300 DPI PDFs created.")
                self.log(f"Done! Successfully created {success_count}/{total} high-res 300 DPI PDF(s).")
                self.root.after(0, lambda: self._on_processing_complete(cancelled=False))

    def _on_processing_complete(self, cancelled=False):
        self.is_processing = False
        self.cancel_event.clear()
        self.cancel_btn.configure(state=tk.DISABLED, text="⏹ Stop / Cancel")
        self.rerender_300_btn.configure(state=tk.NORMAL, text="✨ Convert to 300 DPI PDF")
        self.start_btn.configure(state=tk.NORMAL)
        self._update_action_button_text()
        if cancelled:
            messagebox.showwarning("Cancelled", "Operation was cancelled by user. Partial temporary files were discarded cleanly.")
        else:
            messagebox.showinfo("Complete", "Processing has finished successfully!")

    def open_output_folder(self):
        target = self.current_dir
        if not self.output_same_var.get():
            custom = self.custom_output_entry.get().strip()
            if custom and Path(custom).exists():
                target = Path(custom)
        os.startfile(str(target))

    def delete_selected_pdfs(self):
        selected_ids = self.pdf_tree.selection()
        if not selected_ids:
            messagebox.showwarning("No Selection", "Please select one or more PDF files from the list to delete.")
            return

        paths = [Path(iid) for iid in selected_ids if Path(iid).exists()]
        if not paths:
            messagebox.showinfo("Notice", "Selected items no longer exist on disk.")
            return

        total_bytes = sum(p.stat().st_size for p in paths)
        size_str = folder_to_pdf.format_size(total_bytes)
        preview = "\n".join([f"• {p.name} ({folder_to_pdf.format_size(p.stat().st_size)})" for p in paths[:8]])
        if len(paths) > 8:
            preview += f"\n... and {len(paths) - 8} more."

        confirm = messagebox.askyesno(
            "Confirm Delete Selected PDFs",
            f"Are you sure you want to delete {len(paths)} selected PDF file(s)?\n"
            f"Total space to free: {size_str}\n\n"
            f"{preview}\n\n"
            f"Files will be safely moved to the Windows Recycle Bin.",
            icon="warning",
            default="no"
        )
        if not confirm:
            return

        deleted = 0
        for p in paths:
            success, msg = folder_to_pdf.safe_delete_path(p, to_trash=True)
            if success:
                deleted += 1
                self.log(f"    🗑 {msg}")
            else:
                self.log(f"    [!] {msg}")

        self.log(f"Deleted {deleted}/{len(paths)} PDF file(s). ({size_str} freed)")
        self.scan_books()

    def delete_selected_folders(self):
        selected_ids = self.folder_tree.selection()
        if not selected_ids:
            messagebox.showwarning("No Selection", "Please select one or more folders or comic archives to delete.")
            return

        paths = [Path(iid) for iid in selected_ids if Path(iid).exists()]
        if not paths:
            messagebox.showinfo("Notice", "Selected items no longer exist on disk.")
            return

        preview = "\n".join([f"• {p.name}" for p in paths[:8]])
        if len(paths) > 8:
            preview += f"\n... and {len(paths) - 8} more."

        confirm = messagebox.askyesno(
            "Confirm Delete Selected Items",
            f"CAUTION: Are you sure you want to delete {len(paths)} selected item(s)?\n\n"
            f"{preview}\n\n"
            f"Items will be moved to the Windows Recycle Bin.",
            icon="warning",
            default="no"
        )
        if not confirm:
            return

        deleted = 0
        for p in paths:
            success, msg = folder_to_pdf.safe_delete_path(p, to_trash=True)
            if success:
                deleted += 1
                self.log(f"    🗑 {msg}")
            else:
                self.log(f"    [!] {msg}")

        self.log(f"Deleted {deleted}/{len(paths)} item(s).")
        self.scan_books()

    # ----------------------------------------------------
    # Reader, Book Editor & Photoshop Integration
    # ----------------------------------------------------
    def open_selected_folder_in_reader(self):
        sel = self.folder_tree.selection()
        if not sel:
            messagebox.showinfo("Read Book", "Please select a folder or comic archive to read.")
            return
        p = Path(sel[0])
        if p.exists():
            from reader import ComicReaderWindow
            reader_win = ComicReaderWindow(self.root, p, dark_mode=self.dark_mode)
            reader_win.focus_set()

    def open_selected_pdf_in_reader(self):
        sel = self.pdf_tree.selection()
        if not sel:
            messagebox.showinfo("Read Book", "Please select a PDF file to read.")
            return
        p = Path(sel[0])
        if p.exists():
            from reader import ComicReaderWindow
            reader_win = ComicReaderWindow(self.root, p, dark_mode=self.dark_mode)
            reader_win.focus_set()

    def register_windows_reader(self):
        """Registers 'Open in Artbook & Comic Reader' in Windows Explorer right-click and 'Open With'."""
        reg_script = SCRIPT_DIR / "register_windows_reader.bat"
        if reg_script.is_file():
            try:
                subprocess.Popen(["cmd.exe", "/c", str(reg_script)], creationflags=subprocess.CREATE_NEW_CONSOLE)
                self.log("Launched Windows Reader registration helper script.")
            except Exception as err:
                messagebox.showerror("Registration Error", f"Failed to run registration: {err}")
        else:
            messagebox.showerror("File Not Found", f"Registration script not found:\n{reg_script}")

    def open_sprite_anatomy_studio(self, target_path: Path | None = None):
        """Launches the unified Sprite & Anatomy Studio in the sibling Sprites folder."""
        candidates = [
            SCRIPT_DIR.parent / "Sprites" / "sprite_anatomy_studio.py",
            self.current_dir / "Sprites" / "sprite_anatomy_studio.py",
            self.current_dir / "sprite_anatomy_studio.py",
            Path(r"D:\Books\Sprites\sprite_anatomy_studio.py"),
        ]
        for cand in candidates:
            if cand.is_file():
                try:
                    cmd = [sys.executable, str(cand), "--dark" if self.dark_mode else "--light"]
                    if target_path is not None and Path(target_path).exists():
                        cmd.extend(["--open", str(target_path)])
                    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
                    subprocess.Popen(cmd, cwd=str(cand.parent), creationflags=flags)
                    if target_path is not None:
                        self.log(f"🧩 Opened '{Path(target_path).name}' in Sprite & Anatomy Studio.")
                    else:
                        self.log(f"🧩 Launched Sprite & Anatomy Studio ({cand.parent}).")
                    return
                except Exception as err:
                    messagebox.showerror("Launch Error", f"Failed to launch Sprite & Anatomy Studio:\n{err}")
                    return
        messagebox.showwarning(
            "Studio Script Not Found",
            "Could not locate 'sprite_anatomy_studio.py' in your Sprites folder."
        )

    def open_selected_folder_in_editor(self):
        sel = self.folder_tree.selection()
        if not sel:
            messagebox.showinfo("Edit Book", "Please select a folder or comic archive to rearrange.")
            return
        p = Path(sel[0])
        if p.exists():
            from book_editor import BookEditorWindow
            editor_win = BookEditorWindow(
                self.root, p, dark_mode=self.dark_mode,
                on_save_callback=lambda target: self.scan_books()
            )
            editor_win.focus_set()

    def open_selected_pdf_in_editor(self):
        sel = self.pdf_tree.selection()
        if not sel:
            messagebox.showinfo("Edit Book", "Please select a PDF file to rearrange pages.")
            return
        p = Path(sel[0])
        if p.exists():
            from book_editor import BookEditorWindow
            editor_win = BookEditorWindow(
                self.root, p, dark_mode=self.dark_mode,
                on_save_callback=lambda target: self.scan_books()
            )
            editor_win.focus_set()

    def open_selected_pdf_in_photoshop(self):
        sel = self.pdf_tree.selection()
        if not sel:
            messagebox.showinfo("Photoshop Export", "Please select a PDF file to open in Photoshop.")
            return
        p = Path(sel[0])
        if p.exists():
            try:
                temp_pdf = dnd_helper.export_page_as_single_pdf(
                    (p, 0), page_number=1, book_title=p.stem
                )
                opened = dnd_helper.open_pdf_in_photoshop(temp_pdf)
                if opened:
                    self.log(f"🎨 Opened Page 1 of '{p.name}' in Photoshop as PDF.")
                else:
                    self.log(f"Exported Page 1 to: {temp_pdf}")
            except Exception as err:
                messagebox.showerror("Photoshop Error", str(err))

    @staticmethod
    def _parse_page_spec(spec: str, max_pages: int) -> list[int]:
        """Parses 1-based page specification like '1', '1-4', or '1, 3, 5-7' into 0-based indices."""
        indices: list[int] = []
        seen: set[int] = set()
        for part in str(spec).split(","):
            token = part.strip()
            if not token:
                continue
            if "-" in token:
                bounds = token.split("-", 1)
                if bounds[0].strip().isdigit() and bounds[1].strip().isdigit():
                    start_p = max(1, int(bounds[0].strip()))
                    end_p = min(max_pages, int(bounds[1].strip()))
                    for p_num in range(start_p, end_p + 1):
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
        """Exports selected image/PDF files safely to lossless PNGs (or .aseprite) and opens Aseprite."""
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
                        f"'{fp.name}' has {total_p} pages.\n\n"
                        "Enter page number or range to import as lossless PNG (e.g. 1, 1-4, or 1,3,5):",
                        initialvalue="1",
                        parent=self.root,
                    )
                    if not asked:
                        continue
                    spec = asked
                page_indices = self._parse_page_spec(spec, total_p)
                for p_i in page_indices:
                    png_p = dnd_helper.export_page_as_png(
                        (fp, p_i), page_number=p_i + 1, book_title=fp.stem, dpi=300
                    )
                    out_paths.append(png_p)
            elif ext in folder_to_pdf.IMAGE_EXTENSIONS:
                png_p = dnd_helper.export_page_as_png(fp, page_number=idx, book_title=fp.stem)
                out_paths.append(png_p)

        if not out_paths:
            return

        ok, msg = dnd_helper.open_images_in_aseprite(out_paths)
        self.log(f"👾 {msg}")
        if not ok:
            messagebox.showinfo("Aseprite Export", msg, parent=self.root)

    def import_any_images_to_aseprite(self):
        """Lets user pick any image(s), sprites, or PDFs on disk to import directly into Aseprite."""
        files = filedialog.askopenfilenames(
            parent=self.root,
            initialdir=self.current_dir,
            title="Select Image(s) or PDF to Import into Aseprite",
            filetypes=[
                ("Images, Sprites & PDFs", "*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.gif;*.tif;*.tiff;*.ase;*.aseprite;*.pdf"),
                ("Image Files", "*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.gif;*.tif;*.tiff"),
                ("Aseprite Files", "*.ase;*.aseprite"),
                ("PDF Documents", "*.pdf"),
                ("All Files", "*.*"),
            ],
        )
        if files:
            try:
                self._send_files_to_aseprite([Path(f) for f in files])
            except Exception as err:
                messagebox.showerror("Aseprite Import Error", str(err), parent=self.root)

    def open_selected_folder_in_aseprite(self):
        """Imports image(s) from the selected scan folder into Aseprite."""
        sel = self.folder_tree.selection()
        if not sel:
            self.import_any_images_to_aseprite()
            return
        p = Path(sel[0])
        if not p.exists():
            return

        if p.is_dir():
            files = filedialog.askopenfilenames(
                parent=self.root,
                initialdir=p,
                title=f"Select Scan Image(s) from '{p.name}' for Aseprite",
                filetypes=[
                    ("Image Files", "*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.gif;*.tif;*.tiff"),
                    ("All Files", "*.*"),
                ],
            )
            if files:
                try:
                    self._send_files_to_aseprite([Path(f) for f in files])
                except Exception as err:
                    messagebox.showerror("Aseprite Import Error", str(err), parent=self.root)
        elif p.is_file():
            # Comic archive: open in Reader where individual pages can be sent to Aseprite with 1 click
            from reader import ComicReaderWindow
            reader_win = ComicReaderWindow(self.root, p, dark_mode=self.dark_mode)
            reader_win.focus_set()
            self.log(f"📖 Opened archive '{p.name}' in Reader — click '👾 Aseprite' on any page to import.")

    def open_selected_pdf_in_aseprite(self):
        """Renders chosen page(s) of the selected PDF as lossless PNG(s) and opens in Aseprite."""
        sel = self.pdf_tree.selection()
        if not sel:
            messagebox.showinfo("Aseprite Import", "Please select a PDF file first.", parent=self.root)
            return
        p = Path(sel[0])
        if p.exists():
            try:
                self._send_files_to_aseprite([p])
            except Exception as err:
                messagebox.showerror("Aseprite Import Error", str(err), parent=self.root)

    def separate_loose_files(self, folder_path: Path):
        """Moves loose images in folder_path into a dedicated subfolder so they don't mix with subdirectories."""
        loose_images = folder_to_pdf.get_image_files_in_folder(folder_path)
        if not loose_images:
            messagebox.showinfo("No Loose Images", f"No loose image files found directly inside:\n{folder_path.name}")
            return

        subfolder_name = simpledialog.askstring(
            "Separate Loose Files",
            f"Found {len(loose_images)} loose image file(s) in '{folder_path.name}'.\n\n"
            "Enter name for the new subfolder to contain these loose files:",
            initialvalue="Loose Scans",
            parent=self.root
        )
        if not subfolder_name or not subfolder_name.strip():
            return

        target_subfolder = (folder_path / subfolder_name.strip()).resolve()
        try:
            target_subfolder.mkdir(parents=True, exist_ok=True)
            moved_count = 0
            for img in loose_images:
                dest = target_subfolder / img.name
                if not dest.exists():
                    shutil.move(str(img), str(dest))
                    moved_count += 1
            self.log(f"Separated {moved_count} loose image file(s) into subfolder: '{target_subfolder.name}'")
            messagebox.showinfo(
                "Files Separated",
                f"Successfully moved {moved_count} loose image(s) into:\n{target_subfolder}"
            )
            self.scan_books()
        except Exception as e:
            messagebox.showerror("Error Moving Files", f"Failed to move loose files:\n{e}")

    def move_selected_to_subfolder(self):
        """Moves selected folders or files into a new or chosen subfolder."""
        tab_idx = self.left_notebook.index(self.left_notebook.select())
        tree = self.folder_tree if tab_idx == 0 else self.pdf_tree
        selected_iids = tree.selection()
        if not selected_iids:
            messagebox.showwarning("No Items Selected", "Please select one or more items to move into a directory.")
            return

        target_dir_name = simpledialog.askstring(
            "Move Selected to Directory",
            f"Enter name or relative path for target subfolder (under current workspace):\n\n"
            f"Moving {len(selected_iids)} selected item(s).",
            initialvalue="Category",
            parent=self.root
        )
        if not target_dir_name or not target_dir_name.strip():
            return

        dest_dir = (self.current_dir / target_dir_name.strip()).resolve()
        try:
            dest_dir.mkdir(parents=True, exist_ok=True)
            moved = 0
            skipped = 0
            for iid in selected_iids:
                src = Path(iid).resolve()
                if src.exists():
                    if src == dest_dir or (src.is_dir() and dest_dir.is_relative_to(src)):
                        skipped += 1
                        continue
                    dest = dest_dir / src.name
                    if not dest.exists():
                        shutil.move(str(src), str(dest))
                        moved += 1
                    else:
                        skipped += 1
            msg = f"Moved {moved} item(s) to '{dest_dir.name}'."
            if skipped:
                msg += f" ({skipped} skipped due to existing name or parent conflict.)"
            self.log(msg)
            self.scan_books()
        except Exception as e:
            messagebox.showerror("Move Failed", f"Failed to move items:\n{e}")

    def _show_folder_context_menu(self, event):
        iid = self.folder_tree.identify_row(event.y)
        if iid:
            current_selection = self.folder_tree.selection()
            if iid not in current_selection:
                self.folder_tree.selection_set(iid)

            menu = tk.Menu(self.root, tearoff=0)
            menu.add_command(label="🚀 Convert Selected to Separate PDFs", command=self.start_processing_separate)
            menu.add_command(label="📚 Combine Selected into 1 PDF...", command=self.start_processing_combine)
            menu.add_separator()
            menu.add_command(label="📖 Open in Reader", command=self.open_selected_folder_in_reader)
            menu.add_command(label="✏️ Rearrange Pages & Cover", command=self.open_selected_folder_in_editor)
            menu.add_command(
                label="🧩 Open in Sprite & Anatomy Studio",
                command=lambda p=Path(iid): self.open_sprite_anatomy_studio(p),
            )
            menu.add_command(label="👾 Import Image(s) to Aseprite...", command=self.open_selected_folder_in_aseprite)
            menu.add_separator()

            folder_p = Path(iid)
            if folder_p.is_dir():
                loose = folder_to_pdf.get_image_files_in_folder(folder_p)
                if loose:
                    menu.add_command(
                        label=f"📂 Separate {len(loose)} Loose Images into Subfolder...",
                        command=lambda p=folder_p: self.separate_loose_files(p)
                    )
            menu.add_command(label="📁 Move Selected to Subfolder...", command=self.move_selected_to_subfolder)
            menu.add_separator()

            def _open_folder():
                p = Path(iid)
                target = p.parent if p.is_file() else p
                if target.exists():
                    os.startfile(target)
                else:
                    messagebox.showwarning("Item Not Found", f"Folder or file does not exist on disk:\n{target}")
            menu.add_command(label="📂 Show in File Explorer", command=_open_folder)
            menu.add_command(label="🗑 Move to Recycle Bin...", command=self.delete_selected_folders)
            menu.tk_popup(event.x_root, event.y_root)

    def _show_pdf_context_menu(self, event):
        iid = self.pdf_tree.identify_row(event.y)
        if iid:
            current_selection = self.pdf_tree.selection()
            if iid not in current_selection:
                self.pdf_tree.selection_set(iid)
            menu = tk.Menu(self.root, tearoff=0)
            menu.add_command(label="📖 Open in Reader", command=self.open_selected_pdf_in_reader)
            menu.add_command(label="✏️ Rearrange Pages & Cover", command=self.open_selected_pdf_in_editor)
            menu.add_command(
                label="🧩 Open in Sprite & Anatomy Studio",
                command=lambda p=Path(iid): self.open_sprite_anatomy_studio(p),
            )
            menu.add_command(label="👾 Import Page(s) to Aseprite (PNG)...", command=self.open_selected_pdf_in_aseprite)
            menu.add_command(label="🎨 Open Page 1 in Photoshop (PDF)", command=self.open_selected_pdf_in_photoshop)
            menu.add_separator()
            menu.add_command(label="📁 Move Selected to Subfolder...", command=self.move_selected_to_subfolder)
            menu.add_separator()
            def _open_pdf_folder():
                p = Path(iid)
                target = p.parent if p.is_file() else p
                if target.exists():
                    os.startfile(target)
                else:
                    messagebox.showwarning("Item Not Found", f"Folder or file does not exist on disk:\n{target}")
            menu.add_command(label="📂 Show in File Explorer", command=_open_pdf_folder)
            menu.add_command(label="🗑 Move to Recycle Bin...", command=self.delete_selected_pdfs)
            menu.tk_popup(event.x_root, event.y_root)

    def _on_main_window_files_dropped(self, file_paths: list[str]):
        """Handles files dropped from Windows File Explorer onto the main GUI."""
        added_pdfs = []
        dropped_arcs = []
        ripper_file_exts = {
            ".arc", ".tex", ".mbundle", ".bundle", ".unity3d", ".assets",
            ".dds", ".ktx", ".emb", ".emz", ".pck", ".pak", ".pac", ".pie", ".wad",
        }
        for p_str in file_paths:
            p = Path(p_str)
            if p.is_file() and p.suffix.lower() in ripper_file_exts:
                dropped_arcs.append(p)
            elif p.is_file() and p.suffix.lower() == ".pdf":
                if not any(item["iid"] == str(p) for item in self.pdf_items_data):
                    page_cnt = translator.get_pdf_page_count(p) if hasattr(translator, "get_pdf_page_count") else "PDF"
                    try:
                        rel = str(p.parent.relative_to(self.current_dir))
                        dir_display = "(Root Directory)" if rel == "." else rel
                    except Exception:
                        dir_display = p.parent.name
                    item_dict = {
                        "iid": str(p),
                        "name": p.name,
                        "dir": dir_display,
                        "pages": page_cnt,
                        "status": "Ready"
                    }
                    self.pdf_items_data.append(item_dict)
                    added_pdfs.append(p)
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
            self.log(f"🕹️ Opened {len(dropped_arcs)} game archive/texture file(s) in Game Gallery Ripper.")

        if added_pdfs:
            pdf_dirs = set(d["dir"] for d in self.pdf_items_data)
            sorted_pdf_dirs = sorted(list(pdf_dirs), key=lambda s: (s != "(Root Directory)", s.lower()))
            self.pdf_dir_filter_cb["values"] = [f"All Directories ({len(self.pdf_items_data)})"] + sorted_pdf_dirs
            self._apply_pdf_filter()
            for p in added_pdfs:
                if self.pdf_tree.exists(str(p)):
                    self.pdf_tree.selection_add(str(p))
            self.left_notebook.select(1)
            self.log(f"📥 Dropped {len(added_pdfs)} PDF(s) into library.")

    def open_duplicate_manager(self):
        if self.active_dupe_window and hasattr(self.active_dupe_window, "top") and self.active_dupe_window.top.winfo_exists():
            self.active_dupe_window.top.lift()
            self.active_dupe_window.top.focus_force()
            return
        self.active_dupe_window = DuplicateManagerWindow(self, self.current_dir)

    def open_capcom_extractor(self, initial_paths: list[Path] | None = None):
        if self.active_capcom_window and hasattr(self.active_capcom_window, "top") and self.active_capcom_window.top.winfo_exists():
            self.active_capcom_window.top.lift()
            self.active_capcom_window.top.focus_force()
            if initial_paths:
                self.active_capcom_window._load_dropped_or_custom_paths(initial_paths)
            return
        self.active_capcom_window = capcom_arc_extractor.CapcomArcExtractorWindow(self, initial_paths=initial_paths)


class DuplicateManagerWindow:
    """
    Dedicated Interactive Duplicate & Redundant File Manager
    Finds and deletes:
    - Lower-res original PDFs superseded by 300 DPI versions across folders
    - Comic archives (CBR/CBZ) already converted to PDF across folders
    - Folders already converted to PDF across folders
    - Exact duplicate files by SHA-256 checksum across directories
    """
    def __init__(self, parent_app, default_dir: Path):
        self.app = parent_app
        self.current_dir = Path(default_dir)
        self.dupes_data = []
        self.checked_ids = set()

        # Load persisted duplicate settings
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

        self.top = tk.Toplevel(self.app.root)
        self.top.title("🧹 Duplicate & Redundant File Manager")
        self.top.geometry("1060x660")
        self.top.minsize(860, 520)
        self.top.transient(self.app.root)

        self.apply_theme(self.app.dark_mode)
        self.top.protocol("WM_DELETE_WINDOW", self._on_close)

        self._build_ui()
        self.start_scan()

    def _on_close(self):
        self._save_dupe_settings()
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
        bg = "#1e1e1e" if dark else "#f5f6f8"
        try:
            self.top.configure(bg=bg)
        except Exception:
            pass

    def _build_ui(self):
        main_pad = ttk.Frame(self.top, padding="10")
        main_pad.pack(fill=tk.BOTH, expand=True)

        # 1. Top Controls Frame
        ctrl_frame = ttk.LabelFrame(main_pad, text=" Scan Scope & Filter Options ", padding="8")
        ctrl_frame.pack(fill=tk.X, pady=(0, 8))

        # Row 1: Target directory + browse + add other folder + workspace check
        row1 = ttk.Frame(ctrl_frame)
        row1.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(row1, text="Primary Folder:").pack(side=tk.LEFT, padx=(0, 5))
        self.dir_entry = ttk.Entry(row1)
        self.dir_entry.insert(0, str(self.current_dir))
        self.dir_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=4)

        ttk.Button(row1, text="Browse...", command=self._browse_dir).pack(side=tk.LEFT, padx=3)
        ttk.Button(row1, text="➕ Add Other Folder...", command=self._add_extra_dir).pack(side=tk.LEFT, padx=3)
        ttk.Checkbutton(row1, text="Scan Entire Workspace (All Artbook Folders)", variable=self.workspace_var).pack(side=tk.LEFT, padx=8)

        # Row 2: Deep search options & extra folder badges
        row_scope = ttk.Frame(ctrl_frame)
        row_scope.pack(fill=tk.X, pady=(2, 4))
        ttk.Checkbutton(row_scope, text="☑ Search Subfolders Recursively", variable=self.recursive_var).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Checkbutton(row_scope, text="☑ Cross-Folder Matching (Include 0. output & 0. Translated)", variable=self.cross_folder_var).pack(side=tk.LEFT, padx=(0, 10))

        self.extra_lbl = ttk.Label(row_scope, text="", font=("Segoe UI", 8, "italic"))
        self.extra_lbl.pack(side=tk.LEFT, padx=(8, 4))

        self.clear_extra_btn = ttk.Button(row_scope, text="Clear Extra Folders", command=self._clear_extra_dirs)
        self._update_extra_dirs_label()

        # Row 3: Filter categories + Scan button
        row2 = ttk.Frame(ctrl_frame)
        row2.pack(fill=tk.X, pady=(4, 2))

        ttk.Checkbutton(row2, text="☑ Lower-Res PDFs ([300 DPI] Exists)", variable=self.chk_300_var).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Checkbutton(row2, text="☑ Converted Archives (PDF Exists)", variable=self.chk_arch_var).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Checkbutton(row2, text="☑ Exact File Duplicates (SHA-256)", variable=self.chk_exact_var).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Checkbutton(row2, text="☐ Converted Folders", variable=self.chk_fold_var).pack(side=tk.LEFT, padx=(0, 10))

        scan_btn = ttk.Button(row2, text="🔍 Scan Duplicates", style="Action.TButton", command=self.start_scan)
        scan_btn.pack(side=tk.RIGHT, padx=4)

        # 2. Duplicate Items Treeview
        tree_frame = ttk.Frame(main_pad)
        tree_frame.pack(fill=tk.BOTH, expand=True, pady=(0, 8))

        columns = ("sel", "type", "duplicate", "size", "kept", "path")
        self.tree = ttk.Treeview(tree_frame, columns=columns, show="headings", selectmode="extended")
        self.tree.heading("sel", text="Select")
        self.tree.heading("type", text="Category")
        self.tree.heading("duplicate", text="Duplicate File (To Delete)")
        self.tree.heading("size", text="Size")
        self.tree.heading("kept", text="Preserved Counterpart (Kept)")
        self.tree.heading("path", text="Full Path")

        self.tree.column("sel", width=55, anchor=tk.CENTER)
        self.tree.column("type", width=190)
        self.tree.column("duplicate", width=250)
        self.tree.column("size", width=85, anchor=tk.E)
        self.tree.column("kept", width=250)
        self.tree.column("path", width=300)

        t_scroll_y = ttk.Scrollbar(tree_frame, orient=tk.VERTICAL, command=self.tree.yview)
        t_scroll_x = ttk.Scrollbar(tree_frame, orient=tk.HORIZONTAL, command=self.tree.xview)
        self.tree.configure(yscrollcommand=t_scroll_y.set, xscrollcommand=t_scroll_x.set)

        self.tree.grid(row=0, column=0, sticky="nsew")
        t_scroll_y.grid(row=0, column=1, sticky="ns")
        t_scroll_x.grid(row=1, column=0, sticky="ew")
        tree_frame.rowconfigure(0, weight=1)
        tree_frame.columnconfigure(0, weight=1)

        # Setup column sorting for duplicate manager
        setup_treeview_sorting(
            self.tree,
            {
                "sel": "check",
                "type": "str",
                "duplicate": "str",
                "size": "size",
                "kept": "str",
                "path": "str"
            }
        )

        self.tree.bind("<Button-1>", self._on_tree_click)
        self.tree.bind("<space>", self._on_tree_space)
        self.tree.bind("<Double-1>", self._on_tree_double_click)

        # 3. Selection & Filter Toolbar under table
        sel_bar = ttk.Frame(main_pad)
        sel_bar.pack(fill=tk.X, pady=(0, 6))

        ttk.Button(sel_bar, text="Select All", command=self.select_all).pack(side=tk.LEFT, padx=2)
        ttk.Button(sel_bar, text="Deselect All", command=self.deselect_all).pack(side=tk.LEFT, padx=2)
        ttk.Button(sel_bar, text="Invert Selection", command=self.invert_selection).pack(side=tk.LEFT, padx=2)

        self.trash_cb = ttk.Checkbutton(
            sel_bar,
            text="☑ Send to Windows Recycle Bin (Safe & Recoverable)",
            variable=self.to_trash_var
        )
        self.trash_cb.pack(side=tk.LEFT, padx=12)

        self.summary_lbl = ttk.Label(
            sel_bar,
            text="0 items selected | 0 MB recoverable",
            font=("Segoe UI", 9, "bold")
        )
        self.summary_lbl.pack(side=tk.RIGHT, padx=4)

        # 4. Action Buttons Bar
        act_bar = ttk.Frame(main_pad)
        act_bar.pack(fill=tk.X)

        self.delete_btn = ttk.Button(
            act_bar,
            text="🗑 Delete Selected Duplicates",
            style="Action.TButton",
            command=self.delete_selected
        )
        self.delete_btn.pack(side=tk.LEFT, padx=(0, 6))

        self.open_path_btn = ttk.Button(
            act_bar,
            text="📂 Open Containing Folder",
            command=self._open_selected_path
        )
        self.open_path_btn.pack(side=tk.LEFT, padx=4)

        self.status_lbl = ttk.Label(act_bar, text="Ready.", font=("Segoe UI", 8, "italic"))
        self.status_lbl.pack(side=tk.LEFT, padx=10)

        ttk.Button(act_bar, text="Close", command=self._on_close).pack(side=tk.RIGHT)

    def _update_extra_dirs_label(self):
        if self.extra_dirs:
            names = ", ".join(d.name for d in self.extra_dirs[:2])
            suffix = f" (+{len(self.extra_dirs)-2} more)" if len(self.extra_dirs) > 2 else ""
            self.extra_lbl.configure(text=f"Extra search folders: {names}{suffix}")
            self.clear_extra_btn.pack(side=tk.LEFT, padx=4)
        else:
            self.extra_lbl.configure(text="")
            self.clear_extra_btn.pack_forget()

    def _add_extra_dir(self):
        new_d = filedialog.askdirectory(title="Select Additional Folder to Scan for Duplicates")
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
        self.status_lbl.configure(text="Scanning for duplicate files across folders...")
        self.summary_lbl.configure(text="Scanning...")

        target_dir = Path(self.dir_entry.get().strip() or self.current_dir)
        if self.workspace_var.get():
            ws = self.app.current_dir
            if ws.name.startswith("0. Artbook") and ws.parent.exists():
                ws = ws.parent
            scan_dirs = [ws]
        else:
            scan_dirs = [target_dir]

        # Include any extra folders added by user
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
                    scan_dirs,
                    recursive=is_rec,
                    include_related_dirs=is_cross,
                    check_300_dpi=chk_300,
                    check_archives=chk_arch,
                    check_exact=chk_exact,
                    check_folders=chk_fold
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
            iid = d['id']
            self.checked_ids.add(iid)
            self.tree.insert(
                "",
                tk.END,
                iid=iid,
                values=(
                    "[✓]",
                    d['type_label'],
                    d['duplicate_path'].name,
                    d['duplicate_size_str'],
                    d['kept_path'].name,
                    str(d['duplicate_path'].parent)
                )
            )

        self.delete_btn.configure(state=tk.NORMAL if dupes else tk.DISABLED)
        self.status_lbl.configure(text=f"Scan complete. Found {len(dupes)} duplicate/redundant item(s).")
        self.update_summary()

    def _on_scan_error(self, err):
        self.status_lbl.configure(text=f"Scan failed: {err}")
        self.delete_btn.configure(state=tk.DISABLED)
        messagebox.showerror("Scan Error", f"Failed to scan duplicates: {err}")

    def _on_tree_click(self, event):
        region = self.tree.identify_region(event.x, event.y)
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        col = self.tree.identify_column(event.x)
        if col == "#1" or region == "cell":
            self._toggle_check(iid)

    def _on_tree_space(self, event):
        sel = self.tree.selection()
        for iid in sel:
            self._toggle_check(iid)

    def _on_tree_double_click(self, event):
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

    def update_summary(self):
        selected_count = len(self.checked_ids)
        dupe_dict = {d['id']: d for d in self.dupes_data}
        selected_bytes = sum(dupe_dict[iid]['duplicate_size'] for iid in self.checked_ids if iid in dupe_dict)
        size_str = folder_to_pdf.format_size(selected_bytes)
        self.summary_lbl.configure(text=f"Selected: {selected_count} item(s) | {size_str} recoverable")
        self.delete_btn.configure(
            state=tk.NORMAL if selected_count > 0 else tk.DISABLED,
            text=f"🗑 Delete Selected ({selected_count})" if selected_count > 0 else "🗑 Delete Selected Duplicates"
        )

    def _open_selected_path(self):
        sel = self.tree.selection()
        if not sel:
            return
        iid = sel[0]
        dupe_dict = {d['id']: d for d in self.dupes_data}
        if iid in dupe_dict:
            p = dupe_dict[iid]['duplicate_path']
            parent = p.parent if p.is_file() else p
            if parent.exists():
                os.startfile(str(parent))

    def delete_selected(self):
        if not self.checked_ids:
            messagebox.showwarning("No Items Selected", "Please select one or more duplicate files to delete.")
            return

        dupe_dict = {d['id']: d for d in self.dupes_data}
        targets = [dupe_dict[iid] for iid in self.checked_ids if iid in dupe_dict]
        total_bytes = sum(t['duplicate_size'] for t in targets)
        size_str = folder_to_pdf.format_size(total_bytes)
        to_trash = self.to_trash_var.get()
        dest_mode = "Windows Recycle Bin (Safe & Recoverable)" if to_trash else "PERMANENT DELETION (Cannot be undone)"

        preview = "\n".join([f"• [{t['type_label']}] {t['duplicate_path'].name} ({t['duplicate_size_str']})" for t in targets[:8]])
        if len(targets) > 8:
            preview += f"\n... and {len(targets) - 8} more."

        confirm = messagebox.askyesno(
            "Confirm Delete Duplicate Files",
            f"Are you sure you want to delete {len(targets)} duplicate file(s)?\n\n"
            f"Total Disk Space to Free: {size_str}\n"
            f"Disposal Method: {dest_mode}\n\n"
            f"{preview}\n\n"
            f"All counterpart preserved files will remain safely intact.",
            icon="warning",
            default="no"
        )
        if not confirm:
            return

        deleted_count = 0
        self.delete_btn.configure(state=tk.DISABLED, text="Deleting...")
        self.status_lbl.configure(text=f"Deleting {len(targets)} duplicate files...")

        for t in targets:
            success, msg = folder_to_pdf.safe_delete_path(t['duplicate_path'], to_trash=to_trash)
            if success:
                deleted_count += 1
                self.app.log(f"    🗑 {msg}")
            else:
                self.app.log(f"    [!] {msg}")

        self.app.log(f"Duplicate cleanup finished: Removed {deleted_count}/{len(targets)} duplicate(s), freed {size_str}.")
        messagebox.showinfo(
            "Cleanup Complete",
            f"Successfully deleted {deleted_count} duplicate file(s)!\n"
            f"Freed: {size_str} of disk space."
        )

        # Refresh lists
        self.start_scan()
        self.app.scan_books()


def main():
    install_exception_hooks()
    root = tk.Tk()
    PDFConverterApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
