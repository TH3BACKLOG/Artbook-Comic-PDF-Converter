#!/usr/bin/env python3
"""
Capcom MT Framework .ARC / .TEX Museum & Gallery Extractor
----------------------------------------------------------
Pure-Python read-only extractor and viewer for Capcom's MT Framework archives (.arc)
and texture containers (.tex), built specifically for:
  • Capcom Fighting Collection (Steam App 1685750)
  • Capcom Fighting Collection 2 (Steam App 2400430)
  • Marvel vs. Capcom Fighting Collection: Arcade Classics (Steam App 2634890)
  • Ultimate Marvel vs. Capcom 3 (Steam App 357190) & other MT Framework PC titles

Features:
  • Zero external .bat / ARCtool dependencies: parses ARC v7+ zlib streams and
    decodes TEX v154–v163+ (BC7 Full-Range BT.601 YCbCr BM_HQ, BC3 YCbCr, BC7 RGBA,
    BC3/DXT5, BC2/DXT3, BC1/DXT1, BC4, RGBA8/BGRA8) directly via Pillow + NumPy.
  • Strictly Read-Only on game installations: never modifies or locks Steam files.
  • Human-readable game & museum gallery catalog (maps g00–g10 to exact titles).
  • Live full-color artwork preview before extraction, plus 1-click export to
    lossless PNG folders, 300 DPI Artbook PDFs (via img2pdf), Aseprite, Reader,
    and Sprite & Anatomy Studio.
"""

import io
import os
import re
import sys
import json
import time
import zlib
import struct
import string
import tempfile
import threading
import subprocess
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from pathlib import Path

import numpy as np
from PIL import Image, ImageTk

import folder_to_pdf
import dnd_helper

# Disable decompression bomb limits for 4K+ museum scans
Image.MAX_IMAGE_PIXELS = None

APP_DIR = Path(__file__).resolve().parent
DEFAULT_LIBRARY_ROOT = APP_DIR.parent if APP_DIR.parent.exists() else APP_DIR
DEFAULT_CAPCOM_OUT_DIR = DEFAULT_LIBRARY_ROOT / "Capcom Gallery Artbooks"
SPRITE_STUDIO_SCRIPT = DEFAULT_LIBRARY_ROOT / "Sprites" / "sprite_anatomy_studio.py"

# MT Framework rTexture type hash ("rTexture" JAMCRC / MT Framework resource ID)
MT_TEX_TYPE_HASH = 0x241F5DEB

# Known Capcom Steam game folder names & human-readable gallery catalogs
KNOWN_CAPCOM_GAMES = [
    {
        "key": "cfc1",
        "folder_name": "CAPCOM FIGHTING COLLECTION",
        "display_name": "Capcom Fighting Collection",
        "steam_app_id": "1685750",
        "arc_rel_dir": Path("nativeDX11x64") / "arc" / "pc",
    },
    {
        "key": "cfc2",
        "folder_name": "CAPCOM FIGHTING COLLECTION 2",
        "display_name": "Capcom Fighting Collection 2",
        "steam_app_id": "2400430",
        "arc_rel_dir": Path("nativeDX11x64") / "arc" / "pc",
    },
    {
        "key": "mvc_fc",
        "folder_name": "MARVEL vs. CAPCOM Fighting Collection",
        "display_name": "Marvel vs. Capcom Fighting Collection",
        "steam_app_id": "2634890",
        "arc_rel_dir": Path("nativeDX11x64") / "arc" / "pc",
    },
    {
        "key": "umvc3",
        "folder_name": "ULTIMATE MARVEL VS. CAPCOM 3",
        "display_name": "Ultimate Marvel vs. Capcom 3",
        "steam_app_id": "357190",
        "arc_rel_dir": Path("nativePCx64") / "ui",
    },
]

GALLERY_TITLES = {
    "cfc1": {
        "g00": "00 - Capcom Fighting Collection Key Art & Bonus",
        "g01": "01 - Darkstalkers - The Night Warriors",
        "g02": "02 - Night Warriors - Darkstalkers' Revenge",
        "g03": "03 - Vampire Savior - The Lord of Vampire",
        "g04": "04 - Vampire Hunter 2 - Darkstalkers' Revenge",
        "g05": "05 - Vampire Savior 2 - The Lord of Vampire",
        "g06": "06 - Cyberbots - Fullmetal Madness",
        "g07": "07 - Super Puzzle Fighter II Turbo",
        "g08": "08 - Super Gem Fighter Mini Mix (Pocket Fighter)",
        "g09": "09 - Hyper Street Fighter II - Anniversary Edition",
        "g10": "10 - Red Earth (Warzard)",
        "game_bg": "Bonus - Arcade Cabinet Borders & Marquee Cards",
        "award": "Bonus - Fighter Award Stamps",
        "game": "Bonus - Menu & Title Illustrations",
        "credit": "Bonus - Credits & Logos",
    },
    "cfc2": {
        "g00": "00 - Capcom Fighting Collection 2 Key Art & Bonus",
        "g01": "01 - Capcom vs. SNK - Millennium Fight 2000 Pro",
        "g02": "02 - Capcom vs. SNK 2 - Mark of the Millennium 2001",
        "g03": "03 - Capcom Fighting Evolution",
        "g04": "04 - Street Fighter Alpha 3 UPPER",
        "g05": "05 - Power Stone",
        "g06": "06 - Power Stone 2",
        "g07": "07 - Project Justice (Rival Schools 2)",
        "g08": "08 - Plasma Sword - Nightmare of Bilstein",
        "game_bg": "Bonus - Arcade Cabinet Borders & Marquee Cards",
        "award": "Bonus - Fighter Award Stamps",
        "menu": "Bonus - Menu & Title Illustrations",
        "base": "Bonus - System & Frame Artworks",
        "credit": "Bonus - Credits & Logos",
    },
    "mvc_fc": {
        "g00": "00 - Marvel vs. Capcom Collection Key Art & Bonus",
        "g01": "01 - X-Men - Children of the Atom",
        "g02": "02 - Marvel Super Heroes",
        "g03": "03 - X-Men vs. Street Fighter",
        "g04": "04 - Marvel Super Heroes vs. Street Fighter",
        "g05": "05 - Marvel vs. Capcom - Clash of Super Heroes",
        "g06": "06 - Marvel vs. Capcom 2 - New Age of Heroes",
        "g07": "07 - The Punisher",
        "game_bg": "Bonus - Arcade Cabinet Borders & Marquee Cards",
        "award": "Bonus - Fighter Award Stamps",
        "menu": "Bonus - Menu & Title Illustrations",
        "base": "Bonus - System & Frame Artworks",
        "credit": "Bonus - Credits & Logos",
    },
    "umvc3": {
        "ending": "Gallery - Character Endings & Epilogues",
    },
}


def sanitize_filename(name: str) -> str:
    """Removes invalid Windows path characters from a filename or folder title."""
    cleaned = re.sub(r'[<>:"/\\|?*]+', " - ", str(name)).strip(" .")
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    return cleaned or "Capcom_Artwork"


def detect_game_key_from_path(path: Path) -> str:
    """Infers known Capcom collection key ('cfc1', 'cfc2', 'mvc_fc', 'umvc3') from a path."""
    parts_upper = [p.upper() for p in path.parts]
    joined = "/".join(parts_upper)
    if "CAPCOM FIGHTING COLLECTION 2" in joined:
        return "cfc2"
    if "MARVEL VS. CAPCOM FIGHTING COLLECTION" in joined:
        return "mvc_fc"
    if "CAPCOM FIGHTING COLLECTION" in joined:
        return "cfc1"
    if "ULTIMATE MARVEL VS. CAPCOM 3" in joined:
        return "umvc3"
    return ""


def _discover_steam_common_dirs() -> list[Path]:
    """Finds all Steam 'steamapps/common' directories across libraryfolders.vdf and mounted drives."""
    candidates: list[Path] = []
    steam_roots: list[Path] = [
        Path(r"C:\Program Files (x86)\Steam"),
        Path(r"C:\Program Files\Steam"),
    ]

    # Probe Windows Registry for custom Steam installation path
    if os.name == "nt":
        try:
            import winreg
            for hive, subkey, val_name in [
                (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
            ]:
                try:
                    with winreg.OpenKey(hive, subkey) as k:
                        val, _ = winreg.QueryValueEx(k, val_name)
                        if val:
                            steam_roots.append(Path(val))
                except OSError:
                    pass
        except Exception:
            pass

    # Parse libraryfolders.vdf for multi-drive Steam libraries
    for sr in list(steam_roots):
        vdf = sr / "steamapps" / "libraryfolders.vdf"
        try:
            if vdf.exists():
                txt = vdf.read_text(encoding="utf-8", errors="ignore")
                for m in re.finditer(r'"path"\s+"([^"]+)"', txt):
                    raw_p = m.group(1).replace("\\\\", "\\")
                    steam_roots.append(Path(raw_p))
        except Exception:
            pass

    # Also check standard drive roots (A:..Z:) for SteamLibrary
    for letter in string.ascii_uppercase:
        drive_root = Path(f"{letter}:\\")
        try:
            if drive_root.exists():
                steam_roots.append(drive_root / "SteamLibrary")
                steam_roots.append(drive_root / "Steam")
        except Exception:
            pass

    seen = set()
    for sr in steam_roots:
        common = sr / "steamapps" / "common"
        try:
            key = str(common).lower()
            if key not in seen and common.exists() and common.is_dir():
                seen.add(key)
                candidates.append(common)
        except Exception:
            pass
    return candidates


def discover_installed_capcom_games() -> list[dict]:
    """
    Auto-detects installed Capcom Fighting Collections and MT Framework .arc games
    across all Steam libraries on the PC.
    """
    found = []
    seen_game_dirs = set()
    common_dirs = _discover_steam_common_dirs()

    for common in common_dirs:
        # 1. Check known priority Capcom collections first
        for spec in KNOWN_CAPCOM_GAMES:
            game_dir = common / spec["folder_name"]
            try:
                if game_dir.exists() and game_dir.is_dir():
                    arc_dir = game_dir / spec["arc_rel_dir"]
                    target_dir = arc_dir if arc_dir.exists() else game_dir
                    norm = str(game_dir.resolve()).lower()
                    if norm not in seen_game_dirs:
                        seen_game_dirs.add(norm)
                        found.append({
                            "key": spec["key"],
                            "display_name": spec["display_name"],
                            "game_dir": game_dir,
                            "arc_dir": target_dir,
                        })
            except Exception:
                pass

        # 2. Check any other Capcom MT Framework games with nativeDX11x64\arc or nativePCx64
        try:
            for sub in sorted(common.iterdir()):
                if not sub.is_dir():
                    continue
                norm = str(sub.resolve()).lower()
                if norm in seen_game_dirs:
                    continue
                for rel_cand in [Path("nativeDX11x64") / "arc" / "pc", Path("nativeDX11x64") / "arc", Path("nativePCx64")]:
                    cand_dir = sub / rel_cand
                    if cand_dir.exists() and cand_dir.is_dir():
                        if next(cand_dir.rglob("*.arc"), None) is not None:
                            seen_game_dirs.add(norm)
                            found.append({
                                "key": detect_game_key_from_path(sub),
                                "display_name": sub.name,
                                "game_dir": sub,
                                "arc_dir": cand_dir,
                            })
                        break
        except Exception:
            pass

    return found


# ==============================================================================
# PURE-PYTHON MT FRAMEWORK .ARC & .TEX BINARY PARSER / DECODER
# ==============================================================================

def scan_arc_texture_entries(arc_path: Path) -> list[dict]:
    """
    Reads ONLY the 8-byte ARC header and 80-byte TOC entries (no payload decompression)
    to rapidly list all rTexture (0x241F5DEB) images stored inside an .arc file.
    """
    entries = []
    try:
        with open(arc_path, "rb") as f:
            hdr = f.read(8)
            if len(hdr) < 8:
                return entries
            magic, version, count = struct.unpack("<4sHH", hdr)
            if magic != b"ARC\x00" or count == 0:
                return entries

            # Standard MT Framework PC ARC v7/v8/v16/v17 uses 80-byte TOC records:
            # 64B path (null-padded ASCII) + 4B type_hash + 4B zsize + 4B usize_flags + 4B offset
            entry_size = 80
            toc = f.read(count * entry_size)
            if len(toc) < count * entry_size:
                return entries

            for idx in range(count):
                base = idx * entry_size
                raw_name = toc[base : base + 64].split(b"\x00", 1)[0].decode("ascii", errors="replace")
                type_hash, zsize, usize_raw, offset = struct.unpack_from("<IIII", toc, base + 64)
                if type_hash == MT_TEX_TYPE_HASH and zsize > 0:
                    usize = usize_raw & 0x1FFFFFFF
                    entries.append({
                        "arc_path": arc_path,
                        "entry_index": idx,
                        "internal_path": raw_name,
                        "name": Path(raw_name.replace("\\", "/")).name,
                        "zsize": zsize,
                        "usize": usize,
                        "offset": offset,
                    })
    except Exception:
        return []
    return entries


def _build_dds_dx10_bytes(width: int, height: int, dxgi_format: int, payload: bytes) -> bytes:
    """Constructs an in-memory 148-byte DX10 DDS container around a compressed block payload."""
    ddspf = struct.pack("<II4sIIIII", 32, 0x4, b"DX10", 0, 0, 0, 0, 0)
    header = (
        struct.pack(
            "<7I44x",
            124,            # dwSize
            0x81007,        # CAPS | HEIGHT | WIDTH | PIXELFORMAT | LINEARSIZE
            height,
            width,
            len(payload),
            1,              # dwDepth
            1,              # dwMipMapCount (top-level mip0 only)
        )
        + ddspf
        + struct.pack("<5I", 0x1000, 0, 0, 0, 0)
    )
    dxt10 = struct.pack("<IIIII", dxgi_format, 3, 0, 1, 0)
    return b"DDS " + header + dxt10 + payload


def _ycocg_or_ycbcr_bm_hq_to_image(im_rgba: Image.Image) -> Image.Image:
    """
    Converts Capcom MT Framework BM_HQ (fmt=0x2A) YCbCr texture channels into standard RGB/RGBA.
    Channel layout verified against Capcom Fighting Collection 1/2, MvC Collection & UMvC3:
      R = Cr (+128 bias), G = Alpha, B = Cb (+128 bias), A = Luma (Y)
    Full-range BT.601 transform matches uncompressed RGBA ground-truth textures pixel-for-pixel.
    """
    arr = np.asarray(im_rgba, dtype=np.float32)
    cr = arr[..., 0] - 128.0
    alpha = arr[..., 1]
    cb = arr[..., 2] - 128.0
    y = arr[..., 3]

    r = np.clip(y + 1.402 * cr, 0.0, 255.0)
    g = np.clip(y - 0.344136 * cb - 0.714136 * cr, 0.0, 255.0)
    b = np.clip(y + 1.772 * cb, 0.0, 255.0)

    if float(alpha.min()) >= 248.0:
        rgb = (np.stack([r, g, b], axis=-1) + 0.5).astype(np.uint8)
        return Image.fromarray(rgb, mode="RGB")

    rgba = (np.stack([r, g, b, alpha], axis=-1) + 0.5).astype(np.uint8)
    return Image.fromarray(rgba, mode="RGBA")


def decode_tex_bytes(tex_data: bytes) -> tuple[Image.Image, dict]:
    """
    Decodes an uncompressed MT Framework TEX binary stream (v154–v163+) into a PIL Image.
    Returns (pil_image, metadata_dict).
    """
    if len(tex_data) < 24 or tex_data[:4] != b"TEX\x00":
        raise ValueError(f"Unsupported texture header: {tex_data[:8]!r}")

    _, bf0, bf1, bf2 = struct.unpack_from("<4sIII", tex_data, 0)
    version = bf0 & 0xFFF
    mips = max(1, bf1 & 0x3F)
    width = (bf1 >> 6) & 0x1FFF
    height = (bf1 >> 19) & 0x1FFF
    array_size = max(1, bf2 & 0xFF)
    fmt = (bf2 >> 8) & 0xFF

    if width <= 0 or height <= 0:
        raise ValueError(f"Invalid TEX dimensions: {width}x{height}")

    # Mip offset table: 64-bit offsets on 64-bit DX11 MT Framework (v157/v163), or 32-bit on older builds
    total_mips = mips * array_size
    mip0_off = struct.unpack_from("<Q", tex_data, 16)[0]
    expected_q_hdr = 16 + total_mips * 8
    if mip0_off == expected_q_hdr or (16 < mip0_off < len(tex_data)):
        mip_offsets = struct.unpack_from(f"<{total_mips}Q", tex_data, 16)
    else:
        mip_offsets = struct.unpack_from(f"<{total_mips}I", tex_data, 16)

    start = mip_offsets[0]
    end = mip_offsets[1] if len(mip_offsets) > 1 and mip_offsets[1] > start else len(tex_data)
    payload = tex_data[start:end]

    # 1. Uncompressed 32-bit RGBA8 / BGRA8 (fmt=0x07 or 0x09)
    raw_rgba_len = width * height * 4
    if fmt in (0x07, 0x09) or len(payload) == raw_rgba_len:
        raw_slice = payload[:raw_rgba_len]
        if fmt == 0x09:
            im = Image.frombytes("RGBA", (width, height), raw_slice, "raw", "BGRA")
            fmt_label = "BGRA8 Uncompressed"
        else:
            im = Image.frombytes("RGBA", (width, height), raw_slice)
            fmt_label = "RGBA8 Uncompressed"
        arr_a = np.asarray(im.getchannel("A"))
        if int(arr_a.min()) >= 254:
            im = im.convert("RGB")
        return im, {"width": width, "height": height, "version": version, "format": fmt_label}

    # 2. Block-compressed BC1 / BC2 / BC3 / BC4 / BC7 formats
    pad_w = ((width + 3) // 4) * 4
    pad_h = ((height + 3) // 4) * 4
    blocks = (pad_w // 4) * (pad_h // 4)

    is_bm_hq_ycbcr = (fmt == 0x2A)
    if fmt == 0x2A:
        # TEX v163+ (CFC1, CFC2, MvC Collection) uses BC7_UNORM; TEX v157 (UMvC3, RE6) uses BC3_UNORM
        dxgi = 98 if version >= 160 else 77
        fmt_label = "BC7 YCbCr HQ" if dxgi == 98 else "BC3 YCbCr HQ"
    elif fmt == 0x36:
        dxgi = 98  # DXGI_FORMAT_BC7_UNORM
        fmt_label = "BC7 RGBA"
    elif fmt in (0x13, 0x19):
        dxgi = 71  # DXGI_FORMAT_BC1_UNORM (DXT1)
        fmt_label = "BC1 / DXT1"
    elif fmt in (0x14, 0x15):
        dxgi = 74  # DXGI_FORMAT_BC2_UNORM (DXT3)
        fmt_label = "BC2 / DXT3"
    elif fmt in (0x17, 0x18, 0x20):
        dxgi = 77  # DXGI_FORMAT_BC3_UNORM (DXT5)
        fmt_label = "BC3 / DXT5"
    elif fmt == 0x1F:
        dxgi = 80 if len(payload) == blocks * 8 else 77  # BC4_UNORM or BC3
        fmt_label = "BC4 Grayscale" if dxgi == 80 else "BC3 / DXT5"
    else:
        # Automatic block-size fallback
        if len(payload) == blocks * 8:
            dxgi = 71
            fmt_label = f"BC1 (0x{fmt:02X})"
        else:
            dxgi = 98 if version >= 160 else 77
            fmt_label = f"BC7/BC3 (0x{fmt:02X})"

    expected_bytes = blocks * (8 if dxgi in (71, 80) else 16)
    block_payload = payload[:expected_bytes]
    if len(block_payload) < expected_bytes:
        block_payload = block_payload + (b"\x00" * (expected_bytes - len(block_payload)))

    dds_bytes = _build_dds_dx10_bytes(pad_w, pad_h, dxgi, block_payload)
    with Image.open(io.BytesIO(dds_bytes)) as dds_im:
        dds_im.load()
        decoded = dds_im.copy()

    if pad_w != width or pad_h != height:
        decoded = decoded.crop((0, 0, width, height))

    if is_bm_hq_ycbcr:
        decoded = _ycocg_or_ycbcr_bm_hq_to_image(decoded)
    elif decoded.mode == "RGBA":
        arr_a = np.asarray(decoded.getchannel("A"))
        if int(arr_a.min()) >= 254:
            decoded = decoded.convert("RGB")

    return decoded, {"width": width, "height": height, "version": version, "format": fmt_label}


def extract_arc_entry_to_image(entry: dict) -> tuple[Image.Image, dict]:
    """
    Opens the source .arc file strictly read-only, decompresses a single texture entry
    in memory, and returns (PIL.Image, metadata_dict). Never locks game files.
    """
    arc_path = Path(entry["arc_path"])
    with open(arc_path, "rb") as f:
        f.seek(entry["offset"])
        comp_bytes = f.read(entry["zsize"])

    # Decompress zlib stream (fallback to raw if uncompressed flags==0)
    try:
        tex_bytes = zlib.decompress(comp_bytes)
    except zlib.error:
        tex_bytes = comp_bytes

    return decode_tex_bytes(tex_bytes)


# ==============================================================================
# GALLERY DISCOVERY & BATCH EXTRACTION PIPELINE
# ==============================================================================

def build_arc_groups(
    arc_files: list[Path],
    base_dir: Path | None = None,
    game_key: str = "",
    group_by_gallery: bool = True,
    museum_only: bool = False,
) -> list[dict]:
    """
    Scans .arc files and organizes them into clean gallery groups (or per-archive rows)
    with human-readable game titles, image counts, and byte sizes.
    """
    if not game_key and base_dir:
        game_key = detect_game_key_from_path(base_dir)
    if not game_key and arc_files:
        game_key = detect_game_key_from_path(arc_files[0])

    title_map = GALLERY_TITLES.get(game_key, {})
    grouped: dict[str, dict] = {}

    for arc_p in sorted(arc_files, key=lambda p: folder_to_pdf.natural_sort_key(str(p))):
        try:
            arc_size = arc_p.stat().st_size
        except OSError:
            continue

        tex_entries = scan_arc_texture_entries(arc_p)
        if not tex_entries:
            continue

        parent_name = arc_p.parent.name.lower()
        stem_low = arc_p.stem.lower()
        is_museum = bool(re.match(r"^g\d+$", parent_name)) or "gallery" in parent_name or "ending" in parent_name

        if museum_only and not is_museum:
            continue

        if group_by_gallery:
            if re.match(r"^g\d+$", parent_name):
                grp_key = f"gal_{parent_name}"
                grp_title = title_map.get(parent_name, f"Gallery {parent_name.upper()}")
                category = f"Museum Gallery ({parent_name})"
            elif stem_low.startswith("game_bg"):
                grp_key = "bonus_game_bg"
                grp_title = title_map.get("game_bg", "Bonus - Arcade Cabinet Borders & Marquee Cards")
                category = "Arcade Borders (game_bg)"
            elif parent_name in ("ending", "gallery"):
                grp_key = f"sub_{parent_name}"
                grp_title = title_map.get(parent_name, f"Gallery - {parent_name.title()}")
                category = f"Gallery ({parent_name})"
            else:
                grp_key = f"arc_{arc_p.stem}"
                grp_title = title_map.get(stem_low, f"{arc_p.stem}.arc")
                category = str(arc_p.parent.name)
        else:
            rel_disp = str(arc_p.relative_to(base_dir)) if (base_dir and arc_p.is_relative_to(base_dir)) else arc_p.name
            grp_key = str(arc_p)
            sub_hint = title_map.get(parent_name, "")
            grp_title = f"{rel_disp}  ({sub_hint})" if sub_hint else rel_disp
            category = parent_name if is_museum else "Archive"

        if grp_key not in grouped:
            grouped[grp_key] = {
                "id": grp_key,
                "title": grp_title,
                "safe_name": sanitize_filename(grp_title),
                "category": category,
                "is_museum": is_museum,
                "arc_files": [],
                "entries": [],
                "total_bytes": 0,
            }

        grouped[grp_key]["arc_files"].append(arc_p)
        grouped[grp_key]["entries"].extend(tex_entries)
        grouped[grp_key]["total_bytes"] += arc_size

    # Sort museum galleries first in natural order, then bonus archives
    result = list(grouped.values())
    result.sort(key=lambda g: (0 if g["is_museum"] else 1, folder_to_pdf.natural_sort_key(g["title"])))
    return result


def extract_groups_batch(
    groups: list[dict],
    output_root: Path,
    export_mode: str = "both",          # "both" | "pdf_only" | "png_only"
    combine_single_pdf: bool = False,
    combined_pdf_title: str = "Capcom Collection Complete Gallery",
    overwrite: bool = False,
    progress_callback=None,             # fn(cur_idx, total_imgs, status_msg)
    cancel_event: threading.Event | None = None,
) -> dict:
    """
    Extracts selected Capcom gallery groups into lossless PNG folders and/or 300 DPI Artbook PDFs.
    Returns summary dict: {'png_count', 'pdf_paths', 'png_dirs', 'cancelled'}.
    """
    output_root = Path(output_root)
    output_root.mkdir(parents=True, exist_ok=True)

    total_entries = sum(len(g["entries"]) for g in groups)
    processed = 0
    saved_pngs = 0
    pdf_paths: list[Path] = []
    png_dirs: list[Path] = []

    need_persistent_pngs = export_mode in ("both", "png_only")
    need_pdf = export_mode in ("both", "pdf_only")

    temp_ctx = tempfile.TemporaryDirectory(ignore_cleanup_errors=True) if (need_pdf and not need_persistent_pngs) else None
    try:
        staging_root = output_root if need_persistent_pngs else Path(temp_ctx.name)
        staged_group_dirs: list[Path] = []

        for g in groups:
            if cancel_event and cancel_event.is_set():
                return {"png_count": saved_pngs, "pdf_paths": pdf_paths, "png_dirs": png_dirs, "cancelled": True}

            group_dir = staging_root / g["safe_name"]
            target_pdf = output_root / f"{g['safe_name']}.pdf"

            # Fast skip if PDF-only mode, overwrite is False, and target PDF already exists
            if export_mode == "pdf_only" and not combine_single_pdf and not overwrite and target_pdf.exists():
                processed += len(g["entries"])
                if progress_callback:
                    progress_callback(processed, max(1, total_entries), f"Skipped '{g['title']}' (PDF already exists)")
                continue

            group_dir.mkdir(parents=True, exist_ok=True)
            digits = max(3, len(str(len(g["entries"]))))
            group_saved = 0

            for idx, entry in enumerate(g["entries"], 1):
                if cancel_event and cancel_event.is_set():
                    return {"png_count": saved_pngs, "pdf_paths": pdf_paths, "png_dirs": png_dirs, "cancelled": True}

                processed += 1
                clean_stem = re.sub(r"_BM(_HQ)?(_NOMIP)?$", "", entry["name"], flags=re.IGNORECASE)
                clean_stem = sanitize_filename(clean_stem)
                out_png = group_dir / f"{idx:0{digits}d}_{clean_stem}.png"

                if progress_callback:
                    progress_callback(
                        processed,
                        max(1, total_entries),
                        f"[{g['title']}] Decoding {idx}/{len(g['entries'])}: {clean_stem}",
                    )

                if out_png.exists() and not overwrite and need_persistent_pngs:
                    group_saved += 1
                    continue

                img = None
                try:
                    img, _meta = extract_arc_entry_to_image(entry)
                    img.save(out_png, format="PNG", compress_level=3)
                    saved_pngs += 1
                    group_saved += 1
                finally:
                    if img is not None:
                        try:
                            img.close()
                        except Exception:
                            pass

            if group_saved > 0:
                staged_group_dirs.append(group_dir)
                if need_persistent_pngs:
                    png_dirs.append(group_dir)

                if need_pdf and not combine_single_pdf:
                    if progress_callback:
                        progress_callback(
                            processed,
                            max(1, total_entries),
                            f"Compiling 300 DPI Artbook PDF: {target_pdf.name}...",
                        )
                    built = folder_to_pdf.convert_folder_to_pdf(
                        group_dir,
                        output_dir=output_root,
                        overwrite=overwrite,
                        quality=100,
                        cancel_event=cancel_event,
                    )
                    if built and built.exists():
                        pdf_paths.append(built)

        # Optional: Merge all selected galleries into 1 unified Master Artbook PDF
        if need_pdf and combine_single_pdf and staged_group_dirs:
            if not (cancel_event and cancel_event.is_set()):
                master_pdf = output_root / f"{sanitize_filename(combined_pdf_title)}.pdf"
                if progress_callback:
                    progress_callback(
                        total_entries,
                        max(1, total_entries),
                        f"Compiling Combined Master Artbook PDF: {master_pdf.name}...",
                    )
                built_master = folder_to_pdf.convert_multiple_folders_to_single_pdf(
                    staged_group_dirs,
                    master_pdf,
                    overwrite=overwrite,
                    quality=100,
                    cancel_event=cancel_event,
                )
                if built_master and built_master.exists():
                    pdf_paths.append(built_master)

        return {
            "png_count": saved_pngs,
            "pdf_paths": pdf_paths,
            "png_dirs": png_dirs,
            "cancelled": bool(cancel_event and cancel_event.is_set()),
        }
    finally:
        if temp_ctx is not None:
            try:
                temp_ctx.cleanup()
            except Exception:
                pass


# ==============================================================================
# INTERACTIVE DESKTOP GUI WINDOW
# ==============================================================================

class CapcomArcExtractorWindow:
    """
    Interactive Capcom Fighting Collection .ARC / .TEX Gallery Browser, Previewer & PDF/PNG Ripper.
    Can be launched from inside PDFConverterApp (gui.py) or standalone via capcom_arc_extractor.py.
    """

    def __init__(self, parent_app=None, initial_paths: list[Path] | None = None):
        self.app = parent_app
        self.standalone = parent_app is None
        self.dark_mode = parent_app.dark_mode if parent_app is not None else True

        if self.standalone:
            self.top = tk.Tk()
            self._setup_standalone_styles(self.dark_mode)
        else:
            self.top = tk.Toplevel(parent_app.root)
            self.top.transient(parent_app.root)

        self.top.title("🕹️ Capcom .ARC Gallery & Artwork Ripper (CFC 1 & 2 / MvC / MT Framework)")
        self.top.geometry("1240x760")
        self.top.minsize(980, 620)

        self.installed_games = discover_installed_capcom_games()
        self.groups_data: list[dict] = []
        self.checked_ids: set[str] = set()
        self.custom_arc_files: list[Path] = []
        self.current_source_dir: Path | None = None
        self.current_game_key: str = ""

        # Preview state
        self.preview_entries: list[dict] = []
        self.preview_idx: int = 0
        self.preview_pil: Image.Image | None = None
        self.preview_tk: ImageTk.PhotoImage | None = None
        self.preview_meta_str: str = ""

        # Extraction worker state
        self.is_extracting = False
        self.cancel_event = threading.Event()
        self.last_pdf_path: Path | None = None
        self.last_out_dir: Path | None = None

        # Persisted settings integration
        saved = self.app.settings if (self.app and hasattr(self.app, "settings")) else {}
        default_out = saved.get("capcom_output_dir", str(DEFAULT_CAPCOM_OUT_DIR))

        self.preset_var = tk.StringVar()
        self.group_mode_var = tk.BooleanVar(value=saved.get("capcom_group_by_gallery", True))
        self.museum_only_var = tk.BooleanVar(value=saved.get("capcom_museum_only", True))
        self.export_mode_var = tk.StringVar(value=saved.get("capcom_export_mode", "both"))
        self.combine_pdf_var = tk.BooleanVar(value=saved.get("capcom_combine_pdf", False))
        self.overwrite_var = tk.BooleanVar(value=saved.get("capcom_overwrite", False))
        self.out_dir_var = tk.StringVar(value=default_out)

        self._build_ui()
        self.apply_theme(self.dark_mode)
        self.top.protocol("WM_DELETE_WINDOW", self._on_close)

        # Drag-and-drop .arc files or folders directly onto the window
        dnd_helper.register_drop_target(self.top, self._on_files_dropped)

        # Populate initial source
        if initial_paths:
            self._load_dropped_or_custom_paths(initial_paths)
        elif self.installed_games:
            self.preset_cb.current(0)
            self._on_preset_selected()
        else:
            self.status_var.set("No Steam Capcom Fighting Collection auto-detected — click 'Browse Game Folder...' or drop .arc files here.")

    def _log(self, msg: str):
        if self.app and hasattr(self.app, "log"):
            self.app.log(msg)
        else:
            print(msg)

    def _save_prefs(self):
        if self.app and hasattr(self.app, "settings"):
            self.app.settings["capcom_output_dir"] = self.out_dir_var.get().strip()
            self.app.settings["capcom_group_by_gallery"] = self.group_mode_var.get()
            self.app.settings["capcom_museum_only"] = self.museum_only_var.get()
            self.app.settings["capcom_export_mode"] = self.export_mode_var.get()
            self.app.settings["capcom_combine_pdf"] = self.combine_pdf_var.get()
            self.app.settings["capcom_overwrite"] = self.overwrite_var.get()
            self.app._save_settings()

    def _on_close(self):
        if self.is_extracting:
            if not messagebox.askyesno("Extraction Running", "Extraction is still running. Stop and close window?"):
                return
            self.cancel_event.set()
        self._save_prefs()
        if self.preview_pil is not None:
            try:
                self.preview_pil.close()
            except Exception:
                pass
            self.preview_pil = None
        if self.app is not None and hasattr(self.app, "active_capcom_window"):
            self.app.active_capcom_window = None
        self.top.destroy()

    def _setup_standalone_styles(self, dark: bool):
        style = ttk.Style(self.top)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        bg_root = "#1e1e1e" if dark else "#f5f6f8"
        card_bg = "#252526" if dark else "#ffffff"
        elevated = "#2d2d30" if dark else "#e2e8f0"
        fg = "#f3f4f6" if dark else "#1e293b"
        border = "#3e3e42" if dark else "#cbd5e1"
        style.configure(".", background=bg_root, foreground=fg, font=("Segoe UI", 9))
        style.configure("TFrame", background=bg_root)
        style.configure("TLabelframe", background=card_bg, foreground=fg, bordercolor=border)
        style.configure("TLabelframe.Label", background=card_bg, foreground=fg, font=("Segoe UI", 9, "bold"))
        style.configure("TLabel", background=card_bg, foreground=fg)
        style.configure("TCheckbutton", background=card_bg, foreground=fg)
        style.configure("TRadiobutton", background=card_bg, foreground=fg)
        style.configure("TButton", background=elevated, foreground=fg, padding=5)
        style.configure("Primary.TButton", background="#0284c7", foreground="#ffffff", font=("Segoe UI", 10, "bold"), padding=6)
        style.configure("Action.TButton", background="#334155" if dark else "#475569", foreground="#ffffff", font=("Segoe UI", 9, "bold"), padding=5)
        style.configure("Danger.TButton", background="#7f1d1d", foreground="#fecaca", font=("Segoe UI", 9, "bold"), padding=5)
        style.configure("Treeview", background="#1e1e1e" if dark else "#ffffff", fieldbackground="#1e1e1e" if dark else "#ffffff", foreground=fg, rowheight=26)
        style.configure("Treeview.Heading", background=elevated, foreground=fg, font=("Segoe UI", 9, "bold"))
        style.configure("TEntry", fieldbackground="#2d2d30" if dark else "#ffffff", foreground=fg)
        style.configure("TCombobox", fieldbackground="#2d2d30" if dark else "#ffffff", foreground=fg)

    def apply_theme(self, dark: bool):
        self.dark_mode = dark
        if self.standalone:
            self._setup_standalone_styles(dark)
        bg = "#1e1e1e" if dark else "#f5f6f8"
        canvas_bg = "#141417" if dark else "#e2e8f0"
        try:
            self.top.configure(bg=bg)
            if hasattr(self, "preview_canvas"):
                self.preview_canvas.configure(bg=canvas_bg)
                self._redraw_preview_canvas()
        except Exception:
            pass

    def _build_ui(self):
        outer = ttk.Frame(self.top, padding="10")
        outer.pack(fill=tk.BOTH, expand=True)

        # ==========================================================
        # 1. TOP SOURCE & GAME PRESET BAR
        # ==========================================================
        src_frame = ttk.LabelFrame(outer, text=" 1. Select Capcom Game or .ARC Archive Source (Read-Only Safe) ", padding="8")
        src_frame.pack(fill=tk.X, pady=(0, 8))

        row_game = ttk.Frame(src_frame)
        row_game.pack(fill=tk.X, pady=(0, 6))

        ttk.Label(row_game, text="Installed Steam Game:", font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT, padx=(0, 6))
        preset_labels = [
            f"🕹️ {g['display_name']}  ({g['arc_dir']})" for g in self.installed_games
        ]
        if not preset_labels:
            preset_labels = ["(No Steam Capcom Collection auto-detected — use Browse Folder / Add .ARC)"]

        self.preset_cb = ttk.Combobox(row_game, textvariable=self.preset_var, values=preset_labels, state="readonly", width=62)
        self.preset_cb.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        self.preset_cb.bind("<<ComboboxSelected>>", lambda _e: self._on_preset_selected())

        ttk.Button(row_game, text="📂 Browse Game / .ARC Folder...", command=self._browse_source_folder).pack(side=tk.LEFT, padx=3)
        ttk.Button(row_game, text="➕ Add .ARC File(s)...", command=self._browse_arc_files).pack(side=tk.LEFT, padx=3)
        ttk.Button(row_game, text="🔄 Rescan", style="Action.TButton", command=self.refresh_scan).pack(side=tk.LEFT, padx=(4, 0))

        row_filters = ttk.Frame(src_frame)
        row_filters.pack(fill=tk.X)

        ttk.Checkbutton(
            row_filters,
            text="📚 Group by Game Gallery (Recommended — 1 Artbook per Game)",
            variable=self.group_mode_var,
            command=self.refresh_scan,
        ).pack(side=tk.LEFT, padx=(0, 14))

        ttk.Checkbutton(
            row_filters,
            text="🎨 Museum Galleries Only (Hide UI / Border / Stamp Archives)",
            variable=self.museum_only_var,
            command=self.refresh_scan,
        ).pack(side=tk.LEFT, padx=(0, 14))

        self.source_info_lbl = ttk.Label(row_filters, text="", font=("Segoe UI", 8, "italic"))
        self.source_info_lbl.pack(side=tk.RIGHT, padx=4)

        # ==========================================================
        # 2. MIDDLE SPLIT: GALLERY LIST (LEFT) + LIVE PREVIEW & EXPORT (RIGHT)
        # ==========================================================
        paned = ttk.PanedWindow(outer, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True, pady=(0, 8))

        # --- LEFT PANE: Checkable Gallery / .ARC Treeview ---
        left_frame = ttk.LabelFrame(paned, text=" 2. Galleries & Artwork Containers ", padding="6")
        paned.add(left_frame, weight=3)

        sel_bar = ttk.Frame(left_frame)
        sel_bar.pack(fill=tk.X, pady=(0, 5))
        ttk.Button(sel_bar, text="☑ Select Museum Galleries", command=self.select_museum_only).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(sel_bar, text="☑ Select All", command=self.select_all).pack(side=tk.LEFT, padx=3)
        ttk.Button(sel_bar, text="☐ Deselect All", command=self.deselect_all).pack(side=tk.LEFT, padx=3)
        self.selection_summary_lbl = ttk.Label(sel_bar, text="0 selected", font=("Segoe UI", 9, "bold"))
        self.selection_summary_lbl.pack(side=tk.RIGHT, padx=4)

        cols = ("check", "title", "category", "images", "size")
        tree_wrap = ttk.Frame(left_frame)
        tree_wrap.pack(fill=tk.BOTH, expand=True)

        self.tree = ttk.Treeview(tree_wrap, columns=cols, show="headings", selectmode="extended")
        self.tree.heading("check", text="Rip")
        self.tree.heading("title", text="Game Gallery / Archive Name")
        self.tree.heading("category", text="Category")
        self.tree.heading("images", text="HQ Scans")
        self.tree.heading("size", text="ARC Size")

        self.tree.column("check", width=46, anchor=tk.CENTER, stretch=False)
        self.tree.column("title", width=310, anchor=tk.W)
        self.tree.column("category", width=155, anchor=tk.W)
        self.tree.column("images", width=80, anchor=tk.CENTER, stretch=False)
        self.tree.column("size", width=85, anchor=tk.E, stretch=False)

        t_scroll = ttk.Scrollbar(tree_wrap, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=t_scroll.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        t_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        self.tree.bind("<Button-1>", self._on_tree_click)
        self.tree.bind("<space>", self._on_tree_space)
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)

        # --- RIGHT PANE: Live Preview Canvas + Export Options ---
        right_frame = ttk.Frame(paned)
        paned.add(right_frame, weight=2)

        prev_box = ttk.LabelFrame(right_frame, text=" Live HQ Artwork Preview ", padding="6")
        prev_box.pack(fill=tk.BOTH, expand=True, pady=(0, 8))

        nav_row = ttk.Frame(prev_box)
        nav_row.pack(fill=tk.X, pady=(0, 4))
        ttk.Button(nav_row, text="◀ Prev", width=8, command=lambda: self._step_preview(-1)).pack(side=tk.LEFT)
        self.prev_counter_lbl = ttk.Label(nav_row, text="Click a gallery to preview", anchor=tk.CENTER, font=("Segoe UI", 9, "bold"))
        self.prev_counter_lbl.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)
        ttk.Button(nav_row, text="Next ▶", width=8, command=lambda: self._step_preview(1)).pack(side=tk.RIGHT)

        self.preview_canvas = tk.Canvas(prev_box, bg="#141417", highlightthickness=0, height=260)
        self.preview_canvas.pack(fill=tk.BOTH, expand=True)
        self.preview_canvas.bind("<Configure>", lambda _e: self._redraw_preview_canvas())

        prev_actions = ttk.Frame(prev_box)
        prev_actions.pack(fill=tk.X, pady=(5, 0))
        self.prev_meta_lbl = ttk.Label(prev_actions, text="", font=("Segoe UI", 8))
        self.prev_meta_lbl.pack(side=tk.LEFT)
        ttk.Button(prev_actions, text="👾 Send Preview to Aseprite", command=self._send_preview_to_aseprite).pack(side=tk.RIGHT)

        # Export Settings Box
        exp_box = ttk.LabelFrame(right_frame, text=" 3. Output & PDF Compilation Options ", padding="8")
        exp_box.pack(fill=tk.X)

        out_row = ttk.Frame(exp_box)
        out_row.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(out_row, text="Output Folder:").pack(side=tk.LEFT, padx=(0, 5))
        self.out_entry = ttk.Entry(out_row, textvariable=self.out_dir_var)
        self.out_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        ttk.Button(out_row, text="Browse...", command=self._browse_output_dir).pack(side=tk.LEFT, padx=2)
        ttk.Button(out_row, text="📂 Open", command=self._open_output_dir).pack(side=tk.LEFT, padx=(2, 0))

        mode_row = ttk.Frame(exp_box)
        mode_row.pack(fill=tk.X, pady=(2, 2))
        ttk.Label(mode_row, text="Export Format:", font=("Segoe UI", 9, "bold")).pack(anchor=tk.W)
        ttk.Radiobutton(
            exp_box,
            text="📄 + 🖼️  300 DPI Artbook PDFs + Lossless PNG Folders (Recommended)",
            variable=self.export_mode_var,
            value="both",
        ).pack(anchor=tk.W, pady=1)
        ttk.Radiobutton(
            exp_box,
            text="📄  300 DPI Artbook PDFs Only (No loose PNG files kept)",
            variable=self.export_mode_var,
            value="pdf_only",
        ).pack(anchor=tk.W, pady=1)
        ttk.Radiobutton(
            exp_box,
            text="🖼️  Lossless PNG Folders Only (For editing / Sprite Studio)",
            variable=self.export_mode_var,
            value="png_only",
        ).pack(anchor=tk.W, pady=1)

        opts_row = ttk.Frame(exp_box)
        opts_row.pack(fill=tk.X, pady=(6, 0))
        ttk.Checkbutton(
            opts_row,
            text="📘 Combine all selected galleries into 1 Master PDF",
            variable=self.combine_pdf_var,
        ).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Checkbutton(
            opts_row,
            text="Overwrite existing",
            variable=self.overwrite_var,
        ).pack(side=tk.LEFT)

        # ==========================================================
        # 3. BOTTOM PROGRESS & ACTION BAR
        # ==========================================================
        bot_frame = ttk.Frame(outer)
        bot_frame.pack(fill=tk.X)

        prog_row = ttk.Frame(bot_frame)
        prog_row.pack(fill=tk.X, pady=(0, 6))
        self.status_var = tk.StringVar(value="Ready.")
        ttk.Label(prog_row, textvariable=self.status_var).pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.pct_var = tk.StringVar(value="0%")
        ttk.Label(prog_row, textvariable=self.pct_var, font=("Segoe UI", 9, "bold")).pack(side=tk.RIGHT)

        self.progress_bar = ttk.Progressbar(bot_frame, orient=tk.HORIZONTAL, mode="determinate", maximum=100)
        self.progress_bar.pack(fill=tk.X, pady=(0, 8))

        btn_row = ttk.Frame(bot_frame)
        btn_row.pack(fill=tk.X)

        self.extract_btn = ttk.Button(
            btn_row,
            text="🚀 Rip Selected Galleries to HQ PNG / PDF",
            style="Primary.TButton",
            command=self.start_extraction,
        )
        self.extract_btn.pack(side=tk.LEFT, padx=(0, 8))

        self.cancel_btn = ttk.Button(
            btn_row,
            text="⏹ Stop / Cancel",
            style="Danger.TButton",
            state=tk.DISABLED,
            command=self._cancel_extraction,
        )
        self.cancel_btn.pack(side=tk.LEFT, padx=(0, 8))

        self.open_pdf_btn = ttk.Button(
            btn_row,
            text="📖 Open Last PDF in Reader",
            style="Action.TButton",
            state=tk.DISABLED,
            command=self._open_last_pdf_in_reader,
        )
        self.open_pdf_btn.pack(side=tk.LEFT, padx=4)

        self.open_studio_btn = ttk.Button(
            btn_row,
            text="🧩 Open Output in Sprite & Anatomy Studio",
            style="Action.TButton",
            command=self._open_in_sprite_studio,
        )
        self.open_studio_btn.pack(side=tk.LEFT, padx=4)

        ttk.Button(btn_row, text="Close", command=self._on_close).pack(side=tk.RIGHT)

    # ==========================================================
    # SOURCE LOADING & SCANNING
    # ==========================================================

    def _on_preset_selected(self):
        idx = self.preset_cb.current()
        if 0 <= idx < len(self.installed_games):
            g = self.installed_games[idx]
            self.custom_arc_files = []
            self.current_source_dir = g["arc_dir"]
            self.current_game_key = g["key"]
            # Default output subfolder named after the selected collection
            base_out = Path(self.out_dir_var.get().strip() or str(DEFAULT_CAPCOM_OUT_DIR))
            known_names = {sanitize_filename(x["display_name"]) for x in self.installed_games}
            if base_out.name in known_names:
                base_out = base_out.parent
            self.out_dir_var.set(str(base_out / sanitize_filename(g["display_name"])))
            self.refresh_scan()

    def _browse_source_folder(self):
        initial = str(self.current_source_dir) if (self.current_source_dir and self.current_source_dir.exists()) else str(DEFAULT_LIBRARY_ROOT)
        chosen = filedialog.askdirectory(parent=self.top, title="Select Capcom Game Folder or .ARC Directory", initialdir=initial)
        if not chosen:
            return
        p = Path(chosen)
        arc_sub = p / "nativeDX11x64" / "arc" / "pc"
        self.current_source_dir = arc_sub if arc_sub.exists() else p
        self.current_game_key = detect_game_key_from_path(p)
        self.custom_arc_files = []
        self.preset_var.set(f"📂 Custom Folder: {self.current_source_dir}")
        self.refresh_scan()

    def _browse_arc_files(self):
        initial = str(self.current_source_dir) if (self.current_source_dir and self.current_source_dir.exists()) else str(DEFAULT_LIBRARY_ROOT)
        files = filedialog.askopenfilenames(
            parent=self.top,
            title="Select Capcom .ARC Archive File(s)",
            initialdir=initial,
            filetypes=[("Capcom MT Framework Archives", "*.arc"), ("All Files", "*.*")],
        )
        if not files:
            return
        self._load_dropped_or_custom_paths([Path(f) for f in files])

    def _on_files_dropped(self, paths: list[Path]):
        if self.is_extracting:
            return
        self._load_dropped_or_custom_paths(paths)

    def _load_dropped_or_custom_paths(self, paths: list[Path]):
        arcs: list[Path] = []
        first_dir: Path | None = None
        for p in paths:
            p = Path(p)
            if p.is_dir():
                arc_sub = p / "nativeDX11x64" / "arc" / "pc"
                scan_root = arc_sub if arc_sub.exists() else p
                if first_dir is None:
                    first_dir = scan_root
                arcs.extend(sorted(scan_root.rglob("*.arc")))
            elif p.is_file() and p.suffix.lower() == ".arc":
                arcs.append(p)

        if not arcs:
            messagebox.showwarning("No .ARC Files Found", "No Capcom .arc archive files were found in the selected path(s).", parent=self.top)
            return

        if first_dir is not None and len(paths) == 1 and Path(paths[0]).is_dir():
            self.current_source_dir = first_dir
            self.current_game_key = detect_game_key_from_path(first_dir)
            self.custom_arc_files = []
            self.preset_var.set(f"📂 Folder: {first_dir}")
        else:
            self.custom_arc_files = arcs
            self.current_source_dir = arcs[0].parent
            self.current_game_key = detect_game_key_from_path(arcs[0])
            self.preset_var.set(f"📦 {len(arcs)} Custom .ARC File(s) Loaded")
        self.refresh_scan()

    def refresh_scan(self):
        if self.is_extracting:
            return
        if self.custom_arc_files:
            arc_list = list(self.custom_arc_files)
            base_dir = self.current_source_dir
        elif self.current_source_dir and self.current_source_dir.exists():
            self.status_var.set(f"Scanning .arc containers in {self.current_source_dir}...")
            self.top.update_idletasks()
            arc_list = list(self.current_source_dir.rglob("*.arc"))
            base_dir = self.current_source_dir
        else:
            return

        museum_only = self.museum_only_var.get()
        groups = build_arc_groups(
            arc_list,
            base_dir=base_dir,
            game_key=self.current_game_key,
            group_by_gallery=self.group_mode_var.get(),
            museum_only=museum_only,
        )

        # If custom .arc files have no gXX museum folders, auto-uncheck museum_only so they aren't hidden
        if not groups and museum_only and arc_list:
            self.museum_only_var.set(False)
            groups = build_arc_groups(
                arc_list,
                base_dir=base_dir,
                game_key=self.current_game_key,
                group_by_gallery=self.group_mode_var.get(),
                museum_only=False,
            )

        self.groups_data = groups
        self.checked_ids = {g["id"] for g in groups}

        for item in self.tree.get_children():
            self.tree.delete(item)

        total_imgs = 0
        for g in groups:
            cnt = len(g["entries"])
            total_imgs += cnt
            self.tree.insert(
                "",
                tk.END,
                iid=g["id"],
                values=(
                    "[✓]",
                    g["title"],
                    g["category"],
                    f"{cnt:,}",
                    folder_to_pdf.format_size(g["total_bytes"]),
                ),
            )

        self.source_info_lbl.configure(text=f"{len(groups)} group(s) • {total_imgs:,} HQ textures")
        self.status_var.set(f"Ready — Found {len(groups)} artwork group(s) containing {total_imgs:,} high-res images.")
        self._update_selection_summary()

        # Auto-select and preview the first gallery row
        children = self.tree.get_children()
        if children:
            self.tree.selection_set(children[0])
            self._load_group_preview(children[0])

    # ==========================================================
    # CHECKBOXES & LIVE ARTWORK PREVIEW
    # ==========================================================

    def _on_tree_click(self, event):
        iid = self.tree.identify_row(event.y)
        col = self.tree.identify_column(event.x)
        if iid and col == "#1":
            self._toggle_check(iid)
            return "break"

    def _on_tree_space(self, _event):
        for iid in self.tree.selection():
            self._toggle_check(iid)

    def _toggle_check(self, iid: str):
        if iid in self.checked_ids:
            self.checked_ids.remove(iid)
            sym = "[ ]"
        else:
            self.checked_ids.add(iid)
            sym = "[✓]"
        vals = list(self.tree.item(iid, "values"))
        if vals:
            vals[0] = sym
            self.tree.item(iid, values=vals)
        self._update_selection_summary()

    def select_museum_only(self):
        self.checked_ids = {g["id"] for g in self.groups_data if g["is_museum"]}
        if not self.checked_ids:
            self.checked_ids = {g["id"] for g in self.groups_data}
        self._sync_tree_checks()

    def select_all(self):
        self.checked_ids = {g["id"] for g in self.groups_data}
        self._sync_tree_checks()

    def deselect_all(self):
        self.checked_ids.clear()
        self._sync_tree_checks()

    def _sync_tree_checks(self):
        for iid in self.tree.get_children():
            vals = list(self.tree.item(iid, "values"))
            if vals:
                vals[0] = "[✓]" if iid in self.checked_ids else "[ ]"
                self.tree.item(iid, values=vals)
        self._update_selection_summary()

    def _update_selection_summary(self):
        gmap = {g["id"]: g for g in self.groups_data}
        sel_groups = [gmap[iid] for iid in self.checked_ids if iid in gmap]
        img_cnt = sum(len(g["entries"]) for g in sel_groups)
        self.selection_summary_lbl.configure(text=f"Selected: {len(sel_groups)} group(s) ({img_cnt:,} images)")
        if not self.is_extracting:
            self.extract_btn.configure(
                state=tk.NORMAL if sel_groups else tk.DISABLED,
                text=f"🚀 Rip Selected ({len(sel_groups)} Group{'s' if len(sel_groups) != 1 else ''} • {img_cnt:,} Images)"
                if sel_groups else "🚀 Rip Selected Galleries",
            )

    def _on_tree_select(self, _event):
        sel = self.tree.selection()
        if sel:
            self._load_group_preview(sel[0])

    def _load_group_preview(self, group_id: str):
        g = next((x for x in self.groups_data if x["id"] == group_id), None)
        if not g or not g["entries"]:
            return
        self.preview_entries = g["entries"]
        self.preview_idx = 0
        self._decode_current_preview()

    def _step_preview(self, delta: int):
        if not self.preview_entries:
            return
        self.preview_idx = (self.preview_idx + delta) % len(self.preview_entries)
        self._decode_current_preview()

    def _decode_current_preview(self):
        if not self.preview_entries:
            return
        entry = self.preview_entries[self.preview_idx]
        try:
            img, meta = extract_arc_entry_to_image(entry)
            if self.preview_pil is not None:
                try:
                    self.preview_pil.close()
                except Exception:
                    pass
            self.preview_pil = img
            self.prev_counter_lbl.configure(
                text=f"Scan {self.preview_idx + 1} / {len(self.preview_entries)}  •  {entry['name']}"
            )
            self.prev_meta_lbl.configure(
                text=f"{meta['width']} × {meta['height']} px  •  {meta['format']}"
            )
            self._redraw_preview_canvas()
        except Exception as e:
            self.prev_counter_lbl.configure(text=f"Preview Error: {e}")

    def _redraw_preview_canvas(self):
        if not hasattr(self, "preview_canvas"):
            return
        self.preview_canvas.delete("all")
        if self.preview_pil is None:
            return
        cw = max(80, self.preview_canvas.winfo_width() - 12)
        ch = max(80, self.preview_canvas.winfo_height() - 12)
        iw, ih = self.preview_pil.size
        scale = min(cw / max(1, iw), ch / max(1, ih))
        nw = max(1, int(iw * scale))
        nh = max(1, int(ih * scale))
        resized = self.preview_pil.resize((nw, nh), Image.Resampling.BILINEAR)
        self.preview_tk = ImageTk.PhotoImage(resized)
        self.preview_canvas.create_image(
            self.preview_canvas.winfo_width() // 2,
            self.preview_canvas.winfo_height() // 2,
            image=self.preview_tk,
            anchor=tk.CENTER,
        )

    def _send_preview_to_aseprite(self):
        if self.preview_pil is None or not self.preview_entries:
            messagebox.showinfo("No Preview Loaded", "Click any gallery in the list first to preview an artwork.", parent=self.top)
            return
        entry = self.preview_entries[self.preview_idx]
        png_path = dnd_helper.export_page_as_png(self.preview_pil, entry["name"], self.preview_idx + 1)
        ok, msg = dnd_helper.open_images_in_aseprite([png_path])
        if ok:
            self._log(f"👾 Sent Capcom artwork '{entry['name']}' to Aseprite.")
        else:
            messagebox.showwarning("Aseprite Not Found", msg, parent=self.top)

    # ==========================================================
    # OUTPUT DIRECTORY & BATCH EXTRACTION
    # ==========================================================

    def _browse_output_dir(self):
        cur = self.out_dir_var.get().strip() or str(DEFAULT_CAPCOM_OUT_DIR)
        chosen = filedialog.askdirectory(parent=self.top, title="Select Output Directory for Extracted Artbooks", initialdir=cur)
        if chosen:
            self.out_dir_var.set(chosen)
            self._save_prefs()

    def _open_output_dir(self):
        out_p = Path(self.out_dir_var.get().strip() or str(DEFAULT_CAPCOM_OUT_DIR))
        out_p.mkdir(parents=True, exist_ok=True)
        os.startfile(str(out_p))

    def _cancel_extraction(self):
        if self.is_extracting:
            self.cancel_event.set()
            self.status_var.set("Stopping after current image...")
            self.cancel_btn.configure(state=tk.DISABLED)

    def start_extraction(self):
        if self.is_extracting:
            return
        gmap = {g["id"]: g for g in self.groups_data}
        selected_groups = [gmap[iid] for iid in self.tree.get_children() if iid in self.checked_ids and iid in gmap]
        if not selected_groups:
            messagebox.showwarning("Nothing Selected", "Check one or more galleries in the list to extract.", parent=self.top)
            return

        raw_out = self.out_dir_var.get().strip()
        if not raw_out:
            messagebox.showwarning("Missing Output Folder", "Please choose an output folder.", parent=self.top)
            return

        out_dir = Path(raw_out)
        if out_dir.drive and not Path(f"{out_dir.drive}\\").exists():
            messagebox.showerror("Drive Not Available", f"Drive {out_dir.drive}\\ is not connected. Please pick a valid output folder.", parent=self.top)
            return

        self._save_prefs()
        export_mode = self.export_mode_var.get()
        combine_pdf = self.combine_pdf_var.get()
        overwrite = self.overwrite_var.get()

        # Determine master PDF title when combining
        combined_title = out_dir.name or "Capcom Fighting Collection Artbook"
        if combined_title.lower() == "capcom gallery artbooks" and selected_groups:
            combined_title = selected_groups[0]["safe_name"]

        self.is_extracting = True
        self.cancel_event.clear()
        self.extract_btn.configure(state=tk.DISABLED)
        self.cancel_btn.configure(state=tk.NORMAL)
        self.progress_bar["value"] = 0
        self.pct_var.set("0%")

        total_imgs = sum(len(g["entries"]) for g in selected_groups)
        self._log(f"🕹️ Starting Capcom .ARC extraction: {len(selected_groups)} group(s), {total_imgs} HQ images -> '{out_dir}'")

        def _worker():
            def _on_prog(cur, tot, msg):
                pct = min(100.0, (cur / max(1, tot)) * 100.0)
                if self.top.winfo_exists():
                    self.top.after(0, lambda p=pct, m=msg: self._update_ui_progress(p, m))

            try:
                res = extract_groups_batch(
                    selected_groups,
                    output_root=out_dir,
                    export_mode=export_mode,
                    combine_single_pdf=combine_pdf,
                    combined_pdf_title=f"{combined_title} - Complete Gallery",
                    overwrite=overwrite,
                    progress_callback=_on_prog,
                    cancel_event=self.cancel_event,
                )
                if self.top.winfo_exists():
                    self.top.after(0, lambda r=res, o=out_dir: self._on_extract_done(r, o))
            except Exception as err:
                if self.top.winfo_exists():
                    self.top.after(0, lambda msg_e=str(err): self._on_extract_error(msg_e))

        threading.Thread(target=_worker, daemon=True).start()

    def _update_ui_progress(self, pct: float, msg: str):
        self.progress_bar["value"] = pct
        self.pct_var.set(f"{pct:.0f}%")
        self.status_var.set(msg)

    def _on_extract_done(self, res: dict, out_dir: Path):
        self.is_extracting = False
        self.cancel_btn.configure(state=tk.DISABLED)
        self._update_selection_summary()
        self.last_out_dir = out_dir

        pdfs = res.get("pdf_paths", [])
        if pdfs:
            self.last_pdf_path = pdfs[-1]
            self.open_pdf_btn.configure(state=tk.NORMAL)

        # Refresh parent converter library if open
        if self.app is not None and hasattr(self.app, "scan_books"):
            try:
                self.app.scan_books()
            except Exception:
                pass

        if res.get("cancelled"):
            self.status_var.set(f"Cancelled — Extracted {res['png_count']} image(s), {len(pdfs)} PDF(s) before stopping.")
            self._log(f"⏹ Capcom .ARC extraction cancelled ({res['png_count']} PNGs, {len(pdfs)} PDFs saved).")
            return

        self.progress_bar["value"] = 100
        self.pct_var.set("100%")
        summary = f"Done! Rip complete: {res['png_count']:,} HQ image(s) decoded, {len(pdfs)} PDF artbook(s) compiled."
        self.status_var.set(summary)
        self._log(f"✓ {summary} Saved to: {out_dir}")

        open_now = messagebox.askyesno(
            "Capcom Gallery Extraction Complete",
            f"{summary}\n\nOutput Folder:\n{out_dir}\n\nWould you like to open the output folder now?",
            parent=self.top,
        )
        if open_now and out_dir.exists():
            os.startfile(str(out_dir))

    def _on_extract_error(self, err_msg: str):
        self.is_extracting = False
        self.cancel_btn.configure(state=tk.DISABLED)
        self._update_selection_summary()
        self.status_var.set(f"Error: {err_msg}")
        self._log(f"[!] Capcom .ARC extraction failed: {err_msg}")
        messagebox.showerror("Extraction Error", f"Failed during .ARC extraction:\n\n{err_msg}", parent=self.top)

    def _open_last_pdf_in_reader(self):
        if not self.last_pdf_path or not self.last_pdf_path.exists():
            messagebox.showinfo("No PDF Yet", "Extract a gallery in PDF mode first.", parent=self.top)
            return
        try:
            import reader
            reader.open_reader_window(self.last_pdf_path, parent=self.top, dark_mode=self.dark_mode)
        except Exception as e:
            messagebox.showerror("Reader Error", f"Could not open Reader: {e}", parent=self.top)

    def _open_in_sprite_studio(self):
        target = self.last_out_dir or Path(self.out_dir_var.get().strip() or str(DEFAULT_CAPCOM_OUT_DIR))
        if not SPRITE_STUDIO_SCRIPT.exists():
            messagebox.showwarning(
                "Sprite Studio Not Found",
                f"Could not find Sprite & Anatomy Studio at:\n{SPRITE_STUDIO_SCRIPT}",
                parent=self.top,
            )
            return
        cmd = [sys.executable, str(SPRITE_STUDIO_SCRIPT), "--dark" if self.dark_mode else "--light"]
        if target.exists():
            cmd.extend(["--open", str(target)])
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        subprocess.Popen(cmd, cwd=str(SPRITE_STUDIO_SCRIPT.parent), creationflags=flags)


def main():
    initial = [Path(a) for a in sys.argv[1:] if Path(a).exists()]
    win = CapcomArcExtractorWindow(parent_app=None, initial_paths=initial or None)
    win.top.mainloop()


if __name__ == "__main__":
    main()
