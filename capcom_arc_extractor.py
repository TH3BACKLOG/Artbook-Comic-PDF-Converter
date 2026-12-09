#!/usr/bin/env python3
"""
Universal Game Gallery, Sprite & Archive Ripper (Capcom .ARC/.TEX, SF30th .MBUNDLE,
Unity .BUNDLE/.ASSETS, DirectX .DDS, Dimps .EMB/.EMZ, Godot .PCK, .PAK & Signature Carver)
------------------------------------------------------------------------------------------
Pure-Python, strictly read-only game artwork, sprite sheet, and digital artbook extractor
and live viewer built for:
  • Capcom Fighting Collection 1 & 2, Marvel vs. Capcom Fighting Collection, UMvC3 (.arc / .tex)
  • Street Fighter 30th Anniversary Collection (Digital Eclipse .mbundle / custom bplist00)
  • SHINOBI: Art of Vengeance (7016x2480 DX10 BC7 Digital Artbook .dds + UnityFS .bundle atlases)
  • NINJA GAIDEN: Ragebound & Unity Engine titles (UnityFS v6–v8 LZ4/LZMA .bundle & .assets/.resS)
  • Super Street Fighter IV: Arcade Edition & Dimps titles (#EMB / #EMZ containers)
  • Godot Engine (.pck), Quake/Engine (.pak), Archives (.zip/.apk/.7z), standalone .dds/.tex/.ktx/.tga,
    and Universal Embedded Image Signature Carving (PNG, JPEG, WEBP, DDS, TEX) on unknown containers.

Key Guarantees:
  • Strictly Read-Only on game installations: never modifies, writes to, or locks Steam game files.
  • Memory-safe streaming: indexes multi-gigabyte .mbundle / .arc / .bundle containers in milliseconds
    and streams exported pages into lossless PNG folders and/or 300 DPI Artbook PDFs via img2pdf.
"""

from __future__ import annotations

import io
import os
import re
import sys
import json
import lzma
import time
import zlib
import struct
import string
import zipfile
import tempfile
import threading
import subprocess
from collections import OrderedDict
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import numpy as np
from PIL import Image, ImageOps, ImageTk

import folder_to_pdf
import dnd_helper

# Disable decompression bomb limits for 4K–8K+ museum & digital artbook scans
Image.MAX_IMAGE_PIXELS = None

APP_DIR = Path(__file__).resolve().parent
DEFAULT_LIBRARY_ROOT = APP_DIR.parent if APP_DIR.parent.exists() else APP_DIR
DEFAULT_CAPCOM_OUT_DIR = DEFAULT_LIBRARY_ROOT / "Capcom Gallery Artbooks"
SPRITE_STUDIO_SCRIPT = DEFAULT_LIBRARY_ROOT / "Sprites" / "sprite_anatomy_studio.py"

# MT Framework rTexture type hash ("rTexture" JAMCRC / MT Framework resource ID)
MT_TEX_TYPE_HASH = 0x241F5DEB

# Supported container & texture extensions for drag-and-drop / file pickers
SUPPORTED_ARCHIVE_EXTS = {
    ".arc", ".tex", ".mbundle", ".bundle", ".unity3d", ".assets",
    ".memfs", ".membody", ".rtex", ".rani", ".rscn",
    ".dds", ".ktx", ".tga", ".emb", ".emz", ".pck", ".pak",
    ".pac", ".pie", ".wad", ".dat", ".bin", ".zip", ".7z", ".apk",
}
DIRECT_RASTER_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff", ".dds", ".tga"}

# Priority Steam games auto-discovered across all Steam libraries
KNOWN_STEAM_GAMES = [
    {
        "key": "cfc1",
        "engine": "mt_arc",
        "folder_name": "CAPCOM FIGHTING COLLECTION",
        "display_name": "Capcom Fighting Collection",
        "steam_app_id": "1685750",
        "rel_dir": Path("nativeDX11x64") / "arc" / "pc",
    },
    {
        "key": "cfc2",
        "engine": "mt_arc",
        "folder_name": "CAPCOM FIGHTING COLLECTION 2",
        "display_name": "Capcom Fighting Collection 2",
        "steam_app_id": "2400430",
        "rel_dir": Path("nativeDX11x64") / "arc" / "pc",
    },
    {
        "key": "mvc_fc",
        "engine": "mt_arc",
        "folder_name": "MARVEL vs. CAPCOM Fighting Collection",
        "display_name": "Marvel vs. Capcom Fighting Collection",
        "steam_app_id": "2634890",
        "rel_dir": Path("nativeDX11x64") / "arc" / "pc",
    },
    {
        "key": "sf30",
        "engine": "mbundle",
        "folder_name": "Street Fighter 30th Anniversary Collection",
        "display_name": "Street Fighter 30th Anniversary Collection",
        "steam_app_id": "586200",
        "rel_dir": Path("Bundle"),
    },
    {
        "key": "shinobi_aov",
        "engine": "shinobi_hybrid",
        "folder_name": "SHINOBI_AOV",
        "display_name": "SHINOBI: Art of Vengeance (Artbook + Sprites)",
        "steam_app_id": "2361770",
        "rel_dir": Path("."),
    },
    {
        "key": "ng_ragebound",
        "engine": "unity",
        "folder_name": "NINJA GAIDEN Ragebound",
        "display_name": "NINJA GAIDEN: Ragebound",
        "steam_app_id": "2542120",
        "rel_dir": Path("NINJA GAIDEN Ragebound_Data") / "StreamingAssets" / "aa" / "StandaloneWindows64",
    },
    {
        "key": "umvc3",
        "engine": "mt_arc",
        "folder_name": "ULTIMATE MARVEL VS. CAPCOM 3",
        "display_name": "Ultimate Marvel vs. Capcom 3",
        "steam_app_id": "357190",
        "rel_dir": Path("nativePCx64") / "ui",
    },
    {
        "key": "ssf4ae",
        "engine": "emb",
        "folder_name": "Super Street Fighter IV - Arcade Edition",
        "display_name": "Super Street Fighter IV: Arcade Edition",
        "steam_app_id": "45760",
        "rel_dir": Path("resource") / "battle",
    },
    {
        "key": "blade_strangers",
        "engine": "saizensen_memfs",
        "folder_name": "Blade Strangers",
        "display_name": "Blade Strangers (Portraits, Art & Sprites)",
        "steam_app_id": "565170",
        "rel_dir": Path("fsroot"),
    },
]

# Backward-compatible alias
KNOWN_CAPCOM_GAMES = KNOWN_STEAM_GAMES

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

SF30_GAME_NAMES = {
    "sf1": "Street Fighter (1987)",
    "sf2": "Street Fighter II - The World Warrior",
    "sf2ce": "Street Fighter II' - Champion Edition",
    "sf2hf": "Street Fighter II' - Hyper Fighting",
    "ssf2": "Super Street Fighter II - The New Challengers",
    "ssf2t": "Super Street Fighter II Turbo",
    "sfa": "Street Fighter Alpha - Warriors' Dreams",
    "sfa2": "Street Fighter Alpha 2",
    "sfa3": "Street Fighter Alpha 3",
    "sf3": "Street Fighter III - New Generation",
    "sf3si": "Street Fighter III - 2nd Impact",
    "sf3ts": "Street Fighter III - 3rd Strike",
}


def sanitize_filename(name: str) -> str:
    """Removes invalid Windows path characters from a filename or folder title."""
    cleaned = re.sub(r'[<>:"/\\|?*]+', " - ", str(name)).strip(" .")
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    return cleaned[:110].strip(" .") or "Game_Artwork"


def detect_game_key_from_path(path: Path) -> str:
    """Infers known game key from a file or folder path."""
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
    if "STREET FIGHTER 30TH" in joined:
        return "sf30"
    if "SHINOBI_AOV" in joined:
        return "shinobi_aov"
    if "NINJA GAIDEN RAGEBOUND" in joined:
        return "ng_ragebound"
    if "SUPER STREET FIGHTER IV" in joined:
        return "ssf4ae"
    if "BLADE STRANGERS" in joined:
        return "blade_strangers"
    return ""


def is_supported_game_path(path: Path) -> bool:
    """Returns True if a file or directory looks like a supported game archive/asset folder."""
    p = Path(path)
    if p.is_file():
        return p.suffix.lower() in SUPPORTED_ARCHIVE_EXTS
    if p.is_dir():
        if (p / "nativeDX11x64" / "arc" / "pc").exists():
            return True
        if (p / "Bundle" / "Manifest.plist").exists() or any(p.glob("*.mbundle")):
            return True
        if (p / "ArtBookwithMiniSoundtrack").exists():
            return True
        if (p / "fsroot").exists() and next((p / "fsroot").rglob("*.memfs"), None) is not None:
            return True
        if any(p.glob("*_Data")):
            return True
        for ext in ("*.arc", "*.mbundle", "*.memfs", "*.rtex", "*.rani", "*.rscn", "*.bundle", "*.unity3d", "*.assets", "*.dds", "*.tex", "*.emb", "*.emz", "*.pck", "*.pak"):
            if next(p.glob(ext), None) is not None:
                return True
    return False


def _discover_steam_common_dirs() -> list[Path]:
    """Finds all Steam 'steamapps/common' directories across libraryfolders.vdf and mounted drives."""
    candidates: list[Path] = []
    steam_roots: list[Path] = [
        Path(r"C:\Program Files (x86)\Steam"),
        Path(r"C:\Program Files\Steam"),
    ]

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


def discover_installed_games() -> list[dict]:
    """
    Auto-detects installed supported games (Capcom .ARC, Digital Eclipse .MBUNDLE,
    SHINOBI Artbook + Unity .BUNDLE, NINJA GAIDEN Ragebound, Unity/Godot/MT Framework games)
    across all Steam libraries on the PC.
    """
    found: list[dict] = []
    seen_game_dirs: set[str] = set()
    common_dirs = _discover_steam_common_dirs()

    for common in common_dirs:
        # 1. Priority curated titles first
        for spec in KNOWN_STEAM_GAMES:
            game_dir = common / spec["folder_name"]
            try:
                if game_dir.exists() and game_dir.is_dir():
                    rel = spec["rel_dir"]
                    target_dir = (game_dir / rel) if (rel != Path(".") and (game_dir / rel).exists()) else game_dir
                    norm = str(game_dir.resolve()).lower()
                    if norm not in seen_game_dirs:
                        seen_game_dirs.add(norm)
                        found.append({
                            "key": spec["key"],
                            "engine": spec["engine"],
                            "display_name": spec["display_name"],
                            "game_dir": game_dir,
                            "arc_dir": target_dir,
                        })
            except Exception:
                pass

        # 2. Auto-detect other Capcom MT Framework (.arc), Digital Eclipse (.mbundle), Unity, or Godot games
        try:
            for sub in sorted(common.iterdir()):
                if not sub.is_dir():
                    continue
                if sub.name.lower().startswith(("steamworks", "steam controller", "proton")):
                    continue
                norm = str(sub.resolve()).lower()
                if norm in seen_game_dirs:
                    continue

                # MT Framework (.arc)
                matched = False
                for rel_cand in [Path("nativeDX11x64") / "arc" / "pc", Path("nativeDX11x64") / "arc", Path("nativePCx64")]:
                    cand_dir = sub / rel_cand
                    if cand_dir.exists() and cand_dir.is_dir() and next(cand_dir.rglob("*.arc"), None) is not None:
                        seen_game_dirs.add(norm)
                        found.append({
                            "key": detect_game_key_from_path(sub),
                            "engine": "mt_arc",
                            "display_name": sub.name,
                            "game_dir": sub,
                            "arc_dir": cand_dir,
                        })
                        matched = True
                        break
                if matched:
                    continue

                # Digital Eclipse (.mbundle)
                b_dir = sub / "Bundle"
                if b_dir.exists() and next(b_dir.glob("*.mbundle"), None) is not None:
                    seen_game_dirs.add(norm)
                    found.append({
                        "key": detect_game_key_from_path(sub),
                        "engine": "mbundle",
                        "display_name": sub.name,
                        "game_dir": sub,
                        "arc_dir": b_dir,
                    })
                    continue

                # Unity games (*_Data)
                data_dirs = [d for d in sub.glob("*_Data") if d.is_dir()]
                if data_dirs:
                    dd = data_dirs[0]
                    aa_win = dd / "StreamingAssets" / "aa" / "StandaloneWindows64"
                    target_u = aa_win if aa_win.exists() else dd
                    seen_game_dirs.add(norm)
                    found.append({
                        "key": detect_game_key_from_path(sub),
                        "engine": "unity",
                        "display_name": f"{sub.name} (Unity)",
                        "game_dir": sub,
                        "arc_dir": target_u,
                    })
                    continue

                # Godot (.pck)
                pck = next(sub.glob("*.pck"), None)
                if pck is not None:
                    seen_game_dirs.add(norm)
                    found.append({
                        "key": "",
                        "engine": "pck",
                        "display_name": f"{sub.name} (Godot .PCK)",
                        "game_dir": sub,
                        "arc_dir": sub,
                    })
                    continue

                # Studio Saizensen (.memfs / .membody)
                fs_dir = sub / "fsroot"
                if fs_dir.exists() and next(fs_dir.rglob("*.memfs"), None) is not None:
                    seen_game_dirs.add(norm)
                    found.append({
                        "key": detect_game_key_from_path(sub),
                        "engine": "saizensen_memfs",
                        "display_name": f"{sub.name} (Saizensen .MEMFS)",
                        "game_dir": sub,
                        "arc_dir": fs_dir,
                    })
        except Exception:
            pass

    return found


# Keep backward-compatible alias
discover_installed_capcom_games = discover_installed_games


# ==============================================================================
# 1. PURE-PYTHON MT FRAMEWORK .ARC & .TEX DECODER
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
            magic, _version, count = struct.unpack("<4sHH", hdr)
            if magic != b"ARC\x00" or count == 0:
                return entries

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
                        "kind": "mt_arc_tex",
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
            124,
            0x81007,
            height,
            width,
            len(payload),
            1,
            1,
        )
        + ddspf
        + struct.pack("<5I", 0x1000, 0, 0, 0, 0)
    )
    dxt10 = struct.pack("<IIIII", dxgi_format, 3, 0, 1, 0)
    return b"DDS " + header + dxt10 + payload


def _ycocg_or_ycbcr_bm_hq_to_image(im_rgba: Image.Image) -> Image.Image:
    """Converts Capcom MT Framework BM_HQ (fmt=0x2A) Full-Range BT.601 YCbCr texture into RGB/RGBA."""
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
    """Decodes an uncompressed MT Framework TEX binary stream (v154–v163+) into a PIL Image."""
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

    pad_w = ((width + 3) // 4) * 4
    pad_h = ((height + 3) // 4) * 4
    blocks = (pad_w // 4) * (pad_h // 4)

    is_bm_hq_ycbcr = (fmt == 0x2A)
    if fmt == 0x2A:
        dxgi = 98 if version >= 160 else 77
        fmt_label = "BC7 YCbCr HQ" if dxgi == 98 else "BC3 YCbCr HQ"
    elif fmt == 0x36:
        dxgi = 98
        fmt_label = "BC7 RGBA"
    elif fmt in (0x13, 0x19):
        dxgi = 71
        fmt_label = "BC1 / DXT1"
    elif fmt in (0x14, 0x15):
        dxgi = 74
        fmt_label = "BC2 / DXT3"
    elif fmt in (0x17, 0x18, 0x20):
        dxgi = 77
        fmt_label = "BC3 / DXT5"
    elif fmt == 0x1F:
        dxgi = 80 if len(payload) == blocks * 8 else 77
        fmt_label = "BC4 Grayscale" if dxgi == 80 else "BC3 / DXT5"
    else:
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


# ==============================================================================
# 2. DIRECTX .DDS / .KTX / RASTER DECODER
# ==============================================================================

DXGI_NAMES = {
    28: "RGBA8", 29: "RGBA8_SRGB", 71: "BC1/DXT1", 72: "BC1_SRGB",
    74: "BC2/DXT3", 77: "BC3/DXT5", 78: "BC3_SRGB", 80: "BC4",
    83: "BC5", 87: "BGRA8", 88: "BGRX8", 95: "BC6H", 98: "BC7", 99: "BC7_SRGB",
}


def decode_dds_bytes(dds_data: bytes) -> tuple[Image.Image, dict]:
    """Decodes legacy & DX10 DirectX .DDS textures (including 7016x2480 BC7 artbook spreads)."""
    if len(dds_data) < 128 or dds_data[:4] != b"DDS ":
        raise ValueError("Invalid DDS header")

    height, width = struct.unpack_from("<II", dds_data, 12)
    fourcc = dds_data[84:88]
    fmt_label = f"DDS ({fourcc.decode('ascii', errors='ignore').strip(' \x00') or 'Raw'})"
    if fourcc == b"DX10" and len(dds_data) >= 148:
        dxgi_fmt = struct.unpack_from("<I", dds_data, 128)[0]
        # Remap SRGB DXGI variants to UNORM equivalents if needed by Pillow
        srgb_remap = {29: 28, 72: 71, 75: 74, 78: 77, 91: 87, 93: 88, 99: 98}
        fmt_label = f"DDS DX10 {DXGI_NAMES.get(dxgi_fmt, f'DXGI_{dxgi_fmt}')}"
        if dxgi_fmt in srgb_remap:
            dds_data = dds_data[:128] + struct.pack("<I", srgb_remap[dxgi_fmt]) + dds_data[132:]

    with Image.open(io.BytesIO(dds_data)) as im:
        im.load()
        out = im.copy()

    if out.mode == "RGBA":
        arr_a = np.asarray(out.getchannel("A"))
        if int(arr_a.min()) >= 254:
            out = out.convert("RGB")

    return out, {"width": out.width, "height": out.height, "format": fmt_label}


def decode_any_image_bytes(data: bytes, name_hint: str = "") -> tuple[Image.Image, dict]:
    """Universal in-memory image/texture byte decoder (TEX, DDS, PNG, JPEG, WEBP, TGA, BMP, KTX)."""
    if data[:4] == b"TEX\x00":
        return decode_tex_bytes(data)
    if data[:4] == b"DDS ":
        return decode_dds_bytes(data)
    # KTX v1 (`\xABKTX 11\xBB\r\n\x1A\n`) compressed BC1/BC3/BC7/RGBA8
    if len(data) >= 68 and data[:7] == b"\xabKTX 11":
        endian = "<" if struct.unpack_from("<I", data, 12)[0] == 0x04030201 else ">"
        gl_type, _, _, gl_ifmt, _, w, h, _, _, _, mips, kv_len = struct.unpack_from(endian + "12I", data, 16)
        pos = 64 + kv_len
        if pos + 4 <= len(data):
            img_sz = struct.unpack_from(endian + "I", data, pos)[0]
            payload = data[pos + 4 : pos + 4 + img_sz]
            gl_to_dxgi = {
                0x83F0: 71, 0x83F1: 71, 0x83F2: 74, 0x83F3: 77,
                0x8E8C: 98, 0x8E8D: 98, 0x8DBB: 80, 0x8DBD: 83,
            }
            if gl_type == 0 and gl_ifmt in gl_to_dxgi:
                dds_b = _build_dds_dx10_bytes(((w + 3) // 4) * 4, ((h + 3) // 4) * 4, gl_to_dxgi[gl_ifmt], payload)
                im, meta = decode_dds_bytes(dds_b)
                if im.size != (w, h):
                    im = im.crop((0, 0, w, h))
                return im, {"width": w, "height": h, "format": f"KTX (0x{gl_ifmt:X})"}
            if len(payload) >= w * h * 4:
                im = Image.frombytes("RGBA", (w, h), payload[: w * h * 4])
                return im, {"width": w, "height": h, "format": "KTX RGBA8"}

    with Image.open(io.BytesIO(data)) as im:
        im.load()
        fmt = im.format or Path(name_hint).suffix.upper().lstrip(".") or "Raster"
        out = ImageOps.exif_transpose(im)
        if out.mode not in ("RGB", "RGBA"):
            out = out.convert("RGBA" if "A" in out.mode or "transparency" in out.info else "RGB")
        else:
            out = out.copy()
    return out, {"width": out.width, "height": out.height, "format": fmt}


# ==============================================================================
# 3. DIGITAL ECLIPSE .MBUNDLE / CUSTOM & STANDARD BPLIST00 PARSER (SF30th)
# ==============================================================================

def parse_bplist_stream(f, file_size: int, keep_data_offsets: bool = True):
    """
    Parses both standard Apple bplist00 (32-byte trailer, object-index top_obj) and
    Digital Eclipse's custom bplist00 (26-byte trailer, payload-relative byte-offset top_obj)
    without reading binary data blobs into RAM!
    """
    f.seek(0)
    if f.read(8) != b"bplist00":
        raise ValueError("Not a bplist00 container")
    if file_size < 34:
        raise ValueError("Truncated bplist00 container")

    f.seek(file_size - 32)
    tail32 = f.read(32)
    _, off_sz32, ref_sz32, num_objs32, top32, tab_off32 = struct.unpack(">6sBBQQQ", tail32)
    is_std = (
        off_sz32 in (1, 2, 4, 8)
        and ref_sz32 in (1, 2, 4, 8)
        and num_objs32 > 0
        and tab_off32 >= 8
        and tab_off32 + num_objs32 * off_sz32 == file_size - 32
    )
    if is_std:
        off_sz, ref_sz, num_objs, top_raw, tab_off = off_sz32, ref_sz32, num_objs32, top32, tab_off32
        de_mode = False
    else:
        off_sz, ref_sz, num_objs, top_raw, tab_off = struct.unpack(">BBQQQ", tail32[6:])
        if not (off_sz in (1, 2, 4, 8) and ref_sz in (1, 2, 4, 8) and tab_off + num_objs * off_sz == file_size - 26):
            raise ValueError("Unrecognized bplist00 trailer layout")
        de_mode = True

    fmt_map = {1: "B", 2: "H", 4: "I", 8: "Q"}
    f.seek(tab_off)
    offsets = struct.unpack(f">{num_objs}{fmt_map[off_sz]}", f.read(num_objs * off_sz))

    def read_len(lo: int) -> int:
        if lo != 0x0F:
            return lo
        ih = f.read(1)[0]
        return int.from_bytes(f.read(1 << (ih & 0x0F)), "big")

    def read_refs(cnt: int):
        return struct.unpack(f">{cnt}{fmt_map[ref_sz]}", f.read(cnt * ref_sz))

    def read_node(obj_off: int, depth: int = 0):
        if depth > 14:
            return None
        f.seek(obj_off)
        b0_raw = f.read(1)
        if not b0_raw:
            return None
        b0 = b0_raw[0]
        hi, lo = (b0 >> 4) & 0x0F, b0 & 0x0F
        if hi == 0x5:
            return f.read(read_len(lo)).decode("ascii", errors="replace")
        if hi == 0x6:
            return f.read(read_len(lo) * 2).decode("utf-16-be", errors="replace")
        if hi == 0x4:
            ln = read_len(lo)
            pos = f.tell()
            return ("__DATA__", pos, ln) if keep_data_offsets else f.read(ln)
        if hi == 0x1:
            return int.from_bytes(f.read(1 << lo), "big")
        if hi == 0x2:
            ln = 1 << lo
            return struct.unpack(">f" if ln == 4 else ">d", f.read(ln))[0]
        if hi == 0x0:
            return {0x08: False, 0x09: True}.get(b0, None)
        if hi == 0xD:
            cnt = read_len(lo)
            kr = read_refs(cnt)
            vr = read_refs(cnt)
            return {
                str(read_node(offsets[k], depth + 1)): read_node(offsets[v], depth + 1)
                for k, v in zip(kr, vr)
                if k < len(offsets) and v < len(offsets)
            }
        if hi == 0xA:
            cnt = read_len(lo)
            ar = read_refs(cnt)
            return [read_node(offsets[r], depth + 1) for r in ar if r < len(offsets)]
        return None

    top_off = (top_raw + 8) if de_mode else offsets[top_raw]
    return read_node(top_off)


def build_mbundle_groups(
    mbundle_files: list[Path],
    base_dir: Path | None = None,
    group_by_gallery: bool = True,
    museum_only: bool = False,
) -> list[dict]:
    """
    Indexes Digital Eclipse .mbundle archives (such as Street Fighter 30th Anniversary Collection),
    linking Timeline.plist, Gallery.plist, and Localization-en.strings when present!
    """
    bundle_map = {p.name: p for p in mbundle_files}
    bundle_indices: dict[str, dict[str, tuple[Path, int, int]]] = {}

    for mb_p in sorted(mbundle_files, key=lambda p: folder_to_pdf.natural_sort_key(p.name)):
        try:
            sz = mb_p.stat().st_size
            with open(mb_p, "rb") as f:
                parsed = parse_bplist_stream(f, sz, keep_data_offsets=True)
            if isinstance(parsed, dict):
                entries_for_bundle = {}
                for k, v in parsed.items():
                    if isinstance(v, tuple) and len(v) == 3 and v[0] == "__DATA__":
                        entries_for_bundle[k] = (mb_p, v[1], v[2])
                bundle_indices[mb_p.name] = entries_for_bundle
        except Exception:
            continue

    # Load optional SF30th Timeline / Gallery / Localization metadata from bundleMain.mbundle
    timeline_meta: dict[str, dict] = {}
    galleries_meta: dict[str, list[str]] = {}
    loc_strings: dict[str, str] = {}

    main_entries = bundle_indices.get("bundleMain.mbundle", {})
    if "bundleMain.mbundle" in bundle_map and main_entries:
        try:
            with open(bundle_map["bundleMain.mbundle"], "rb") as mf:
                if "Localization-en.strings" in main_entries:
                    _, off, ln = main_entries["Localization-en.strings"]
                    mf.seek(off)
                    loc_txt = mf.read(ln).decode("utf-8", errors="replace")
                    loc_strings = dict(re.findall(r'"([^"]+)"\s*=\s*"([^"]*)";', loc_txt))

                if "Timeline.plist" in main_entries:
                    _, off, ln = main_entries["Timeline.plist"]
                    mf.seek(off)
                    raw_tl = mf.read(ln)
                    if raw_tl[:1] == b"{":
                        tl_obj = json.loads(raw_tl.decode("utf-8", errors="replace"))
                    else:
                        tl_obj = parse_bplist_stream(io.BytesIO(raw_tl), len(raw_tl), keep_data_offsets=False)
                    if isinstance(tl_obj, dict) and isinstance(tl_obj.get("items"), dict):
                        timeline_meta = tl_obj["items"]

                if "Gallery.plist" in main_entries:
                    _, off, ln = main_entries["Gallery.plist"]
                    mf.seek(off)
                    raw_gal = mf.read(ln)
                    gal_obj = parse_bplist_stream(io.BytesIO(raw_gal), len(raw_gal), keep_data_offsets=False)
                    if isinstance(gal_obj, dict) and isinstance(gal_obj.get("galleries"), dict):
                        for gk, gv in gal_obj["galleries"].items():
                            if isinstance(gv, dict) and isinstance(gv.get("itemList"), list):
                                galleries_meta[gk] = [str(x) for x in gv["itemList"]]
        except Exception:
            pass

    # Build lookup of all image entries across timeline bundles
    all_tl_images: dict[str, dict] = {}
    grouped: dict[str, dict] = {}

    def _make_slice_entry(mb_path: Path, key_name: str, off: int, ln: int) -> dict:
        return {
            "kind": "file_slice",
            "arc_path": mb_path,
            "name": Path(key_name).stem,
            "internal_path": key_name,
            "offset": off,
            "size": ln,
        }

    for b_name, kv in bundle_indices.items():
        mb_p = bundle_map[b_name]
        mb_sz = mb_p.stat().st_size
        img_items = [
            (k, info) for k, info in kv.items()
            if Path(k).suffix.lower() in DIRECT_RASTER_EXTS
        ]
        if not img_items:
            continue

        if not group_by_gallery:
            entries = [
                _make_slice_entry(mb_p, k, off, ln)
                for k, (_, off, ln) in sorted(img_items, key=lambda x: folder_to_pdf.natural_sort_key(x[0]))
            ]
            is_mus = "timeline" in b_name.lower() or "museum" in b_name.lower() or "gallery" in b_name.lower()
            if museum_only and not is_mus:
                continue
            grouped[b_name] = {
                "id": f"mb_{b_name}",
                "title": b_name,
                "safe_name": sanitize_filename(Path(b_name).stem),
                "category": "Digital Eclipse Bundle",
                "is_museum": is_mus,
                "arc_files": [mb_p],
                "entries": entries,
                "total_bytes": sum(info[2] for _, info in img_items) or mb_sz,
            }
            continue

        # Grouped smart mode for SF30th & Digital Eclipse bundles!
        if b_name.lower().startswith("bundletimeline"):
            for k, (_, off, ln) in img_items:
                all_tl_images[Path(k).stem] = _make_slice_entry(mb_p, k, off, ln)
        elif b_name == "bundleMain.mbundle":
            # Categorize bundleMain artwork cleanly (Portraits, Key Art, Marquees, Move Lists, Sprite Viewer, UI)
            buckets: dict[str, tuple[str, str, bool, list[dict]]] = {}
            for k, (_, off, ln) in sorted(img_items, key=lambda x: folder_to_pdf.natural_sort_key(x[0])):
                prefix = k.split("_")[0]
                pl = prefix.lower()
                ent = _make_slice_entry(mb_p, k, off, ln)
                if pl == "sfart":
                    b_id, b_title, b_cat, is_m = ("sf30_sprites", "Museum - Character Sprite Viewer Atlases", "Sprite Atlases", True)
                elif pl == "portrait":
                    b_id, b_title, b_cat, is_m = ("sf30_portraits", "Museum - Fighter Character Portraits", "Portraits", True)
                elif pl == "keyart":
                    b_id, b_title, b_cat, is_m = ("sf30_keyart", "Museum - Arcade Game Key Art", "Key Art", True)
                elif pl == "mrq":
                    b_id, b_title, b_cat, is_m = ("sf30_marquees", "Bonus - Arcade Cabinet Marquee Cards", "Arcade Marquees", True)
                elif pl in SF30_GAME_NAMES:
                    b_id = f"sf30_cards_{pl}"
                    b_title = f"Arcade Move Cards & Art - {SF30_GAME_NAMES[pl]}"
                    b_cat = "Arcade Art & Cards"
                    is_m = False
                else:
                    b_id, b_title, b_cat, is_m = ("sf30_ui", "Bonus - UI, Icons & Belt Badges", "UI / Icons", False)

                if museum_only and not is_m:
                    continue
                if b_id not in buckets:
                    buckets[b_id] = (b_title, b_cat, is_m, [])
                buckets[b_id][3].append(ent)

            for b_id, (b_title, b_cat, is_m, b_ents) in buckets.items():
                grouped[b_id] = {
                    "id": b_id,
                    "title": b_title,
                    "safe_name": sanitize_filename(b_title),
                    "category": b_cat,
                    "is_museum": is_m,
                    "arc_files": [mb_p],
                    "entries": b_ents,
                    "total_bytes": sum(e["size"] for e in b_ents),
                }
        else:
            entries = [
                _make_slice_entry(mb_p, k, off, ln)
                for k, (_, off, ln) in sorted(img_items, key=lambda x: folder_to_pdf.natural_sort_key(x[0]))
            ]
            grouped[b_name] = {
                "id": f"mb_{b_name}",
                "title": Path(b_name).stem,
                "safe_name": sanitize_filename(Path(b_name).stem),
                "category": "Bundle Artwork",
                "is_museum": True,
                "arc_files": [mb_p],
                "entries": entries,
                "total_bytes": sum(e["size"] for e in entries),
            }

    # Assemble Timeline / Making-Of / Concept Art Galleries from bundleTimeline_00..02
    if all_tl_images:
        used_stems: set[str] = set()
        # Group by era / game / Making-Of documents so user gets cohesive Artbooks rather than 85 1-page folders!
        era_buckets: dict[str, tuple[str, str, list[dict]]] = {}

        def _tl_group_title(tl_id: str) -> tuple[str, str, str]:
            info = timeline_meta.get(tl_id, {})
            date_s = str(info.get("date", ""))[:4]
            game_code = str(info.get("game", "")).lower()
            txt_key = str(info.get("text", ""))
            raw_desc = loc_strings.get(txt_key, "").strip()
            headline = raw_desc.split("\n")[0].split(". ")[0].strip() if raw_desc else ""
            if len(headline) > 58:
                headline = headline[:55].rstrip() + "..."

            num = int(tl_id.split("_")[1]) if "_" in tl_id and tl_id.split("_")[1].isdigit() else 999
            if num >= 125:
                return ("sf30_making", f"00 - Making of Street Fighter & Design Docs ({tl_id})", "Pitch & Design Docs")
            if game_code in SF30_GAME_NAMES:
                yr = f"{date_s} - " if date_s else ""
                return (f"sf30_{tl_id}", f"{yr}{SF30_GAME_NAMES[game_code]} ({tl_id})", "Museum Gallery")
            if headline:
                yr = f"{date_s} - " if date_s else ""
                return (f"sf30_{tl_id}", f"{yr}{headline} ({tl_id})", "Museum Timeline")
            yr = f"{date_s} - " if date_s else ""
            return (f"sf30_{tl_id}", f"{yr}Museum Archive {tl_id.upper()}", "Museum Timeline")

        for tl_id in sorted(galleries_meta.keys(), key=folder_to_pdf.natural_sort_key):
            stems = galleries_meta[tl_id]
            matched_ents = [all_tl_images[s] for s in stems if s in all_tl_images]
            if not matched_ents:
                continue
            used_stems.update(s for s in stems if s in all_tl_images)

            # Group 1–3 image micro-entries by year/decade into "Timeline Highlights", keep >=4 scan galleries as dedicated artbooks!
            if len(matched_ents) >= 4:
                gid, gtitle, gcat = _tl_group_title(tl_id)
            else:
                info = timeline_meta.get(tl_id, {})
                yr = str(info.get("date", ""))[:4] or "Archive"
                gid = "sf30_timeline_highlights"
                gtitle = "Museum - Street Fighter History & Timeline Highlights (1987–2018)"
                gcat = f"Timeline ({yr})"

            if gid not in era_buckets:
                era_buckets[gid] = (gtitle, gcat, [])
            era_buckets[gid][2].extend(matched_ents)

        # Any remaining timeline PNGs not referenced in Gallery.plist (e.g. Making-of / Pitch pages)
        leftover = [
            ent for stem, ent in sorted(all_tl_images.items(), key=lambda x: folder_to_pdf.natural_sort_key(x[0]))
            if stem not in used_stems
        ]
        if leftover:
            by_prefix: dict[str, list[dict]] = {}
            for ent in leftover:
                pref = "_".join(ent["name"].split("_")[:2])
                by_prefix.setdefault(pref, []).append(ent)
            for pref, p_ents in sorted(by_prefix.items(), key=lambda x: folder_to_pdf.natural_sort_key(x[0])):
                if len(p_ents) >= 5:
                    gid, gtitle, gcat = _tl_group_title(pref)
                else:
                    gid = "sf30_bonus_scans"
                    gtitle = "Museum - Additional Concept Art & Archive Scans"
                    gcat = "Museum Scans"
                if gid not in era_buckets:
                    era_buckets[gid] = (gtitle, gcat, [])
                era_buckets[gid][2].extend(p_ents)

        tl_bundle_paths = [bundle_map[b] for b in sorted(bundle_map) if b.lower().startswith("bundletimeline")]
        for gid, (gtitle, gcat, g_ents) in era_buckets.items():
            grouped[gid] = {
                "id": gid,
                "title": gtitle,
                "safe_name": sanitize_filename(gtitle),
                "category": gcat,
                "is_museum": True,
                "arc_files": tl_bundle_paths,
                "entries": g_ents,
                "total_bytes": sum(e["size"] for e in g_ents),
            }

    result = list(grouped.values())
    result.sort(key=lambda g: (0 if g["is_museum"] else 1, folder_to_pdf.natural_sort_key(g["title"])))
    return result


# ==============================================================================
# 4. PURE-PYTHON UNITY ENGINE (.BUNDLE / .UNITY3D / .ASSETS + .RESS) DECODER
# ==============================================================================

def _lz4_decompress_block(src: bytes, uncompressed_size: int) -> bytes:
    """Fast pure-Python memoryview LZ4 raw block decompressor for UnityFS v6–v8."""
    if uncompressed_size <= 0:
        return b""
    out = bytearray(uncompressed_size)
    mv_s = memoryview(src)
    mv_d = memoryview(out)
    s_len = len(src)
    s_pos = 0
    d_pos = 0

    while s_pos < s_len and d_pos < uncompressed_size:
        token = mv_s[s_pos]
        s_pos += 1
        lit_len = token >> 4
        if lit_len == 15:
            while s_pos < s_len:
                b = mv_s[s_pos]
                s_pos += 1
                lit_len += b
                if b != 255:
                    break
        if lit_len:
            end_d = min(uncompressed_size, d_pos + lit_len)
            actual = end_d - d_pos
            mv_d[d_pos:end_d] = mv_s[s_pos : s_pos + actual]
            s_pos += lit_len
            d_pos = end_d
        if s_pos >= s_len or d_pos >= uncompressed_size:
            break

        offset = mv_s[s_pos] | (mv_s[s_pos + 1] << 8)
        s_pos += 2
        if offset == 0:
            break
        match_len = (token & 0x0F) + 4
        if match_len == 19:
            while s_pos < s_len:
                b = mv_s[s_pos]
                s_pos += 1
                match_len += b
                if b != 255:
                    break
        m_pos = d_pos - offset
        end_m = min(uncompressed_size, d_pos + match_len)
        actual_m = end_m - d_pos
        if offset >= actual_m:
            mv_d[d_pos:end_m] = mv_d[m_pos : m_pos + actual_m]
            d_pos = end_m
        else:
            # Byte-by-byte / doubling RLE overlap copy
            while d_pos < end_m:
                chunk = min(end_m - d_pos, d_pos - m_pos)
                mv_d[d_pos : d_pos + chunk] = mv_d[m_pos : m_pos + chunk]
                d_pos += chunk
                m_pos += chunk

    return bytes(out[:d_pos])


def _read_cstr(stream_obj) -> str:
    buf = bytearray()
    while True:
        b = stream_obj.read(1)
        if not b or b == b"\x00":
            break
        buf.extend(b)
    return buf.decode("utf-8", errors="replace")


class _UnityBundleCache:
    """Thread-safe 2-slot LRU cache of decompressed UnityFS streams for instant sequential extraction."""
    def __init__(self, max_items: int = 2):
        self._lock = threading.Lock()
        self._cache: OrderedDict[str, tuple[bytes, dict[str, tuple[int, int]], list[tuple[int, int, int, str]]]] = OrderedDict()
        self._max = max_items

    def get_full_bundle(self, bundle_path: Path):
        key = str(bundle_path.resolve())
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]

        hdr = _read_unityfs_header(bundle_path)
        if hdr is None:
            raise ValueError(f"Not a valid UnityFS bundle: {bundle_path.name}")

        data_start, blocks, nodes = hdr["data_start"], hdr["blocks"], hdr["nodes"]
        stream = bytearray()
        with open(bundle_path, "rb") as f:
            f.seek(data_start)
            for u_sz, c_sz, b_flags in blocks:
                comp = f.read(c_sz)
                ctype = b_flags & 0x3F
                if ctype == 0:
                    stream.extend(comp)
                elif ctype in (2, 3):
                    stream.extend(_lz4_decompress_block(comp, u_sz))
                elif ctype == 1:
                    stream.extend(lzma.decompress(comp))
                else:
                    raise ValueError(f"Unsupported UnityFS compression type: {ctype}")

        raw_bytes = bytes(stream)
        node_map = {nm: (off, sz) for off, sz, _, nm in nodes}
        val = (raw_bytes, node_map, nodes)

        with self._lock:
            self._cache[key] = val
            self._cache.move_to_end(key)
            while len(self._cache) > self._max:
                self._cache.popitem(last=False)
        return val


_UNITY_CACHE = _UnityBundleCache(max_items=2)


def _read_unityfs_header(bundle_path: Path) -> dict | None:
    """Reads ONLY the tiny UnityFS header & BlocksInfo directory (<0.5ms per file)."""
    try:
        with open(bundle_path, "rb") as f:
            magic = f.read(8)
            if not magic.startswith(b"UnityFS\x00"):
                return None
            f.seek(8)
            ver = struct.unpack(">I", f.read(4))[0]
            unity_ver = _read_cstr(f)
            engine_ver = _read_cstr(f)
            total_sz, c_ib_sz, u_ib_sz, flags = struct.unpack(">QIII", f.read(20))
            if ver >= 7 and f.tell() % 16 != 0:
                f.seek(16 - (f.tell() % 16), os.SEEK_CUR)
            bi_pos = f.tell()
            if flags & 0x80:
                f.seek(max(0, total_sz - c_ib_sz))
                ib_comp = f.read(c_ib_sz)
                f.seek(bi_pos)
            else:
                ib_comp = f.read(c_ib_sz)
            if (flags & 0x200) and f.tell() % 16 != 0:
                f.seek(16 - (f.tell() % 16), os.SEEK_CUR)
            data_start = f.tell()

        ctype = flags & 0x3F
        if ctype == 0:
            ib_raw = ib_comp
        elif ctype in (2, 3):
            ib_raw = _lz4_decompress_block(ib_comp, u_ib_sz)
        elif ctype == 1:
            ib_raw = lzma.decompress(ib_comp)
        else:
            return None

        ib = io.BytesIO(ib_raw)
        ib.read(16)  # uncompressedDataHash
        b_cnt = struct.unpack(">i", ib.read(4))[0]
        blocks = [struct.unpack(">IIH", ib.read(10)) for _ in range(b_cnt)]
        n_cnt = struct.unpack(">i", ib.read(4))[0]
        nodes = [(*struct.unpack(">QQI", ib.read(20)), _read_cstr(ib)) for _ in range(n_cnt)]
        return {
            "ver": ver,
            "unity_ver": unity_ver,
            "engine_ver": engine_ver,
            "total_sz": total_sz,
            "data_start": data_start,
            "blocks": blocks,
            "nodes": nodes,
        }
    except Exception:
        return None


def _parse_unity_texture2d_object(raw_obj: bytes, endian: str, engine_ver: str) -> dict | None:
    """
    Parses a Unity SerializedFile Texture2D (class_id=28) binary record across Unity 2017–2023+.
    Returns dict with width, height, tex_fmt, inline_data, stream_offset, stream_size, stream_path.
    """
    try:
        ob = io.BytesIO(raw_obj)
        nl = struct.unpack(endian + "i", ob.read(4))[0]
        if nl < 0 or nl > 512:
            return None
        name = ob.read(nl).decode("utf-8", errors="replace")
        if ob.tell() % 4 != 0:
            ob.read(4 - (ob.tell() % 4))

        # Parse major.minor Unity version
        m_ver = re.match(r"(\d+)\.(\d+)", engine_ver or "2021.3")
        yr = int(m_ver.group(1)) if m_ver else 2021
        minor = int(m_ver.group(2)) if m_ver else 3

        # m_ForcedFallbackFormat(4) + m_DownscaleFallback(1) + [2020.2+: m_IsAlphaChannelOptional(1)] + align4
        if (yr, minor) >= (2017, 3):
            ob.read(8)  # 4 + 1 + (1 or pad) -> aligned to 8 bytes total

        w, h, comp_sz = struct.unpack(endian + "iiI", ob.read(12))
        if w <= 0 or h <= 0 or w > 32768 or h > 32768:
            return None

        if (yr, minor) >= (2020, 1):
            _mips_stripped = struct.unpack(endian + "i", ob.read(4))[0]

        tex_fmt = struct.unpack(endian + "i", ob.read(4))[0]
        if (yr, minor) >= (5, 2):
            _mip_cnt = struct.unpack(endian + "i", ob.read(4))[0]
        else:
            ob.read(4)  # bool m_MipMap aligned

        # Booleans before StreamingMipmapsPriority:
        # 2019.4–2022.x: IsReadable(1), IsPreProcessed(1) [2020.1+], IgnoreMasterTextureLimit/IgnoreMipmapLimit(1) [2019.3+], StreamingMipmaps(1) [2018.2+] -> 4 bytes aligned!
        # 2022.2+ adds string m_MipmapLimitGroupName when IgnoreMipmapLimit is present.
        if (yr, minor) >= (2022, 2):
            ob.read(3)  # IsReadable, IsPreProcessed, IgnoreMipmapLimit
            if ob.tell() % 4 != 0:
                ob.read(4 - (ob.tell() % 4))
            ml_len = struct.unpack(endian + "i", ob.read(4))[0]
            if 0 <= ml_len <= 256:
                ob.read(ml_len)
            if ob.tell() % 4 != 0:
                ob.read(4 - (ob.tell() % 4))
            ob.read(4)  # StreamingMipmaps + align4
        else:
            ob.read(4)  # Booleans aligned to 4 bytes

        if (yr, minor) >= (2018, 2):
            ob.read(4)  # m_StreamingMipmapsPriority (int)

        # m_ImageCount(4) + m_TextureDimension(4) + m_TextureSettings(24) + m_LightmapFormat(4) + m_ColorSpace(4) = 40 bytes
        ob.read(40)

        if (yr, minor) >= (2020, 2):
            pb_len = struct.unpack(endian + "i", ob.read(4))[0]
            if 0 < pb_len <= len(raw_obj):
                ob.read(pb_len)
            if ob.tell() % 4 != 0:
                ob.read(4 - (ob.tell() % 4))

        inline_len = struct.unpack(endian + "i", ob.read(4))[0]
        if inline_len < 0 or ob.tell() + inline_len > len(raw_obj):
            return None
        inline_data = ob.read(inline_len) if inline_len > 0 else b""
        if ob.tell() % 4 != 0:
            ob.read(4 - (ob.tell() % 4))

        sd_off, sd_sz = 0, 0
        sd_path = ""
        rem = len(raw_obj) - ob.tell()
        if rem >= 16:
            sd_off = struct.unpack(endian + "Q", ob.read(8))[0]
            sd_sz = struct.unpack(endian + "I", ob.read(4))[0]
            sd_pl = struct.unpack(endian + "i", ob.read(4))[0]
            if 0 < sd_pl <= 512:
                sd_path = ob.read(sd_pl).decode("utf-8", errors="replace")
        elif rem >= 12:
            sd_off, sd_sz, sd_pl = struct.unpack(endian + "IIi", ob.read(12))
            if 0 < sd_pl <= 512:
                sd_path = ob.read(sd_pl).decode("utf-8", errors="replace")

        if inline_len == 0 and sd_sz == 0:
            return None

        return {
            "name": name or "Texture2D",
            "width": w,
            "height": h,
            "tex_fmt": tex_fmt,
            "inline_data": inline_data,
            "sd_off": sd_off,
            "sd_sz": sd_sz,
            "sd_path": sd_path,
        }
    except Exception:
        return None


def _scan_serialized_file_textures(sf_bytes: bytes, source_path: Path, entry_kind: str) -> list[dict]:
    """Scans a Unity SerializedFile byte buffer for Texture2D (class_id=28) records."""
    entries: list[dict] = []
    try:
        sf = io.BytesIO(sf_bytes)
        meta_sz, file_sz, sf_ver, sf_data_off = struct.unpack(">IIII", sf.read(16))
        if sf_ver < 9 or sf_ver > 35:
            return []
        endian_b, _ = struct.unpack("B3s", sf.read(4))
        if sf_ver >= 22:
            meta_sz, file_sz, sf_data_off, _ = struct.unpack(">IQQq", sf.read(28))
        e = "<" if endian_b == 0 else ">"
        engine_ver = _read_cstr(sf)
        sf.read(4)  # target_platform
        has_tt = struct.unpack("B", sf.read(1))[0] if sf_ver >= 13 else 1
        t_cnt = struct.unpack(e + "i", sf.read(4))[0]
        if t_cnt < 0 or t_cnt > 50000:
            return []

        types: list[int] = []
        for _ in range(t_cnt):
            cid = struct.unpack(e + "i", sf.read(4))[0]
            if sf_ver >= 16:
                sf.read(1)  # is_stripped
            if sf_ver >= 17:
                sf.read(2)  # script_type_index
            if (sf_ver >= 13 and ((sf_ver >= 17 and cid == 114) or (sf_ver < 17 and cid < 0))):
                sf.read(16)
            if sf_ver >= 13:
                sf.read(16)
            if has_tt:
                nc, sbs = struct.unpack(e + "ii", sf.read(8))
                nsz = 32 if sf_ver >= 19 else 24
                sf.read(nc * nsz + sbs)
                if sf_ver >= 21:
                    dep_cnt = struct.unpack(e + "i", sf.read(4))[0]
                    sf.read(dep_cnt * 4)
            types.append(cid)

        if 28 not in types:
            return []

        o_cnt = struct.unpack(e + "i", sf.read(4))[0]
        for idx in range(o_cnt):
            if sf_ver >= 14 and sf.tell() % 4 != 0:
                sf.read(4 - (sf.tell() % 4))
            pid = struct.unpack(e + ("q" if sf_ver >= 14 else "i"), sf.read(8 if sf_ver >= 14 else 4))[0]
            bs = struct.unpack(e + ("Q" if sf_ver >= 22 else "I"), sf.read(8 if sf_ver >= 22 else 4))[0]
            bz = struct.unpack(e + "I", sf.read(4))[0]
            tid = struct.unpack(e + "i", sf.read(4))[0]
            if sf_ver < 16:
                sf.read(4)  # class_id + is_destroyed
            elif sf_ver == 16:
                sf.read(1)
            cid = types[tid] if 0 <= tid < len(types) else tid
            if cid == 28 and bz > 28:
                saved_pos = sf.tell()
                try:
                    sf.seek(sf_data_off + bs)
                    raw_obj = sf.read(bz)
                finally:
                    sf.seek(saved_pos)
                info = _parse_unity_texture2d_object(raw_obj, e, engine_ver)
                if info is not None:
                    # Skip tiny 1x1–8x8 blank white/lut engine placeholders
                    if info["width"] <= 8 and info["height"] <= 8:
                        continue
                    clean_nm = re.sub(r"^sactx-\d+-\d+x\d+-[^-]+-", "", info["name"])
                    entries.append({
                        "kind": entry_kind,
                        "arc_path": source_path,
                        "path_id": pid,
                        "obj_abs_off": sf_data_off + bs,
                        "obj_size": bz,
                        "endian": e,
                        "engine_ver": engine_ver,
                        "name": clean_nm or f"Tex_{idx:04d}",
                        "internal_path": info["name"],
                        "width": info["width"],
                        "height": info["height"],
                        "tex_fmt": info["tex_fmt"],
                        "sd_off": info["sd_off"],
                        "sd_sz": info["sd_sz"] or len(info["inline_data"]),
                        "sd_path": info["sd_path"],
                    })
    except Exception:
        return []

    entries.sort(key=lambda x: folder_to_pdf.natural_sort_key(x["name"]))
    return entries


def scan_unity_bundle_entries(bundle_path: Path) -> list[dict]:
    """Decompresses ONLY the SerializedFile metadata blocks of a UnityFS .bundle to list Texture2D entries."""
    hdr = _read_unityfs_header(bundle_path)
    if not hdr or not hdr["nodes"]:
        return []
    # Find first SerializedFile node (non-.resS, non-.resource)
    sf_node = next(
        ((off, sz, nm) for off, sz, _, nm in hdr["nodes"] if not nm.lower().endswith((".ress", ".resource", ".info"))),
        None,
    )
    if sf_node is None:
        return []

    n_off, n_sz, n_name = sf_node
    if n_name.startswith("BuildPlayer-"):
        return []

    needed_end = n_off + n_sz
    stream = bytearray()
    try:
        with open(bundle_path, "rb") as f:
            f.seek(hdr["data_start"])
            for u_sz, c_sz, b_flags in hdr["blocks"]:
                if len(stream) >= needed_end:
                    break
                comp = f.read(c_sz)
                ct = b_flags & 0x3F
                if ct == 0:
                    stream.extend(comp)
                elif ct in (2, 3):
                    stream.extend(_lz4_decompress_block(comp, u_sz))
                elif ct == 1:
                    stream.extend(lzma.decompress(comp))
                else:
                    return []
    except Exception:
        return []

    sf_bytes = bytes(stream[n_off : n_off + n_sz])
    ents = _scan_serialized_file_textures(sf_bytes, bundle_path, "unity_bundle_tex")
    for e in ents:
        e["sf_node_name"] = n_name
    return ents


def decode_unity_texture(w: int, h: int, tex_fmt: int, payload: bytes) -> tuple[Image.Image, dict]:
    """Decodes raw Unity Texture2D pixel/block data and flips bottom-up Unity rows to top-down."""
    # Uncompressed formats
    if tex_fmt == 4 and len(payload) >= w * h * 4:  # RGBA32
        im = Image.frombytes("RGBA", (w, h), payload[: w * h * 4])
        return ImageOps.flip(im), {"width": w, "height": h, "format": "Unity RGBA32"}
    if tex_fmt == 3 and len(payload) >= w * h * 3:  # RGB24
        im = Image.frombytes("RGB", (w, h), payload[: w * h * 3])
        return ImageOps.flip(im), {"width": w, "height": h, "format": "Unity RGB24"}
    if tex_fmt == 5 and len(payload) >= w * h * 4:  # ARGB32
        arr = np.frombuffer(payload[: w * h * 4], dtype=np.uint8).reshape((h, w, 4))
        im = Image.fromarray(arr[:, :, [1, 2, 3, 0]], mode="RGBA")
        return ImageOps.flip(im), {"width": w, "height": h, "format": "Unity ARGB32"}
    if tex_fmt == 14 and len(payload) >= w * h * 4:  # BGRA32
        im = Image.frombytes("RGBA", (w, h), payload[: w * h * 4], "raw", "BGRA")
        return ImageOps.flip(im), {"width": w, "height": h, "format": "Unity BGRA32"}
    if tex_fmt in (1, 63) and len(payload) >= w * h:  # Alpha8 / R8
        im = Image.frombytes("L", (w, h), payload[: w * h]).convert("RGB")
        return ImageOps.flip(im), {"width": w, "height": h, "format": "Unity R8/Alpha8"}
    if tex_fmt == 7 and len(payload) >= w * h * 2:  # RGB565
        v = np.frombuffer(payload[: w * h * 2], dtype="<u2").reshape((h, w))
        r = (((v >> 11) & 0x1F) * 255 // 31).astype(np.uint8)
        g = (((v >> 5) & 0x3F) * 255 // 63).astype(np.uint8)
        b = ((v & 0x1F) * 255 // 31).astype(np.uint8)
        return ImageOps.flip(Image.fromarray(np.stack([r, g, b], axis=-1), "RGB")), {"width": w, "height": h, "format": "Unity RGB565"}
    if tex_fmt in (2, 13) and len(payload) >= w * h * 2:  # ARGB4444 / RGBA4444
        v = np.frombuffer(payload[: w * h * 2], dtype="<u2").reshape((h, w))
        if tex_fmt == 13:
            r, g, b, a = (v >> 12) & 0xF, (v >> 8) & 0xF, (v >> 4) & 0xF, v & 0xF
        else:
            a, r, g, b = (v >> 12) & 0xF, (v >> 8) & 0xF, (v >> 4) & 0xF, v & 0xF
        rgba = (np.stack([r, g, b, a], axis=-1) * 17).astype(np.uint8)
        return ImageOps.flip(Image.fromarray(rgba, "RGBA")), {"width": w, "height": h, "format": "Unity RGBA4444"}
    if tex_fmt == 17 and len(payload) >= w * h * 8:  # RGBAHalf (float16)
        arr = np.frombuffer(payload[: w * h * 8], dtype="<f2").reshape((h, w, 4)).astype(np.float32)
        rgba = (np.clip(arr, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)
        return ImageOps.flip(Image.fromarray(rgba, "RGBA")), {"width": w, "height": h, "format": "Unity RGBAHalf"}

    # Block-compressed DXT1/BC1(10), DXT3/BC2(11), DXT5/BC3(12), BC6H(24), BC7(25), BC4(26), BC5(27)
    dxgi_map = {
        10: (71, "DXT1 / BC1"),
        11: (74, "DXT3 / BC2"),
        12: (77, "DXT5 / BC3"),
        24: (95, "BC6H HDR"),
        25: (98, "BC7 RGBA"),
        26: (80, "BC4"),
        27: (83, "BC5"),
    }
    if tex_fmt in dxgi_map:
        dxgi, label = dxgi_map[tex_fmt]
        pad_w = ((w + 3) // 4) * 4
        pad_h = ((h + 3) // 4) * 4
        blocks = (pad_w // 4) * (pad_h // 4)
        exp = blocks * (8 if dxgi in (71, 80) else 16)
        blk = payload[:exp]
        if len(blk) < exp:
            blk = blk + (b"\x00" * (exp - len(blk)))
        dds_b = _build_dds_dx10_bytes(pad_w, pad_h, dxgi, blk)
        with Image.open(io.BytesIO(dds_b)) as dim:
            dim.load()
            dec = dim.copy()
        if (pad_w, pad_h) != (w, h):
            dec = dec.crop((0, 0, w, h))
        return ImageOps.flip(dec), {"width": w, "height": h, "format": f"Unity {label}"}

    raise ValueError(f"Unsupported Unity TextureFormat ID: {tex_fmt}")


# ==============================================================================
# 5. DIMPS #EMB / #EMZ, GODOT .PCK, QUAKE .PAK, ZIP/7Z & UNIVERSAL CARVER
# ==============================================================================

def _unpack_emb_bytes(buf: bytes, prefix: str = "") -> list[tuple[str, bytes]]:
    """Recursively extracts textures (.dds, .png, nested #EMB) from Capcom/Dimps #EMB / #EMZ buffers."""
    out: list[tuple[str, bytes]] = []
    if len(buf) < 32:
        return out
    if buf[:4] == b"#EMZ":
        try:
            raw_off = struct.unpack_from("<I", buf, 12)[0]
            buf = zlib.decompress(buf[raw_off:])
        except Exception:
            return out
    if buf[:4] != b"#EMB":
        return out

    try:
        cnt, _, _, tab_off, names_off = struct.unpack_from("<5I", buf, 12)
        for i in range(cnt):
            ebase = tab_off + i * 8
            if ebase + 8 > len(buf):
                break
            rel_off, sz = struct.unpack_from("<II", buf, ebase)
            abs_off = ebase + rel_off
            if sz == 0 or abs_off + sz > len(buf):
                continue
            name = f"tex_{i:03d}"
            if names_off and names_off + i * 4 + 4 <= len(buf):
                n_ptr = struct.unpack_from("<I", buf, names_off + i * 4)[0]
                if 0 < n_ptr < len(buf):
                    end = buf.find(b"\x00", n_ptr)
                    if end > n_ptr:
                        name = Path(buf[n_ptr:end].decode("ascii", errors="replace")).stem
            sub = buf[abs_off : abs_off + sz]
            full_nm = f"{prefix}_{name}" if prefix else name
            if sub[:4] in (b"#EMB", b"#EMZ"):
                out.extend(_unpack_emb_bytes(sub, full_nm))
            elif sub[:4] in (b"DDS ", b"\x89PNG", b"\xff\xd8\xff\xe0", b"\xff\xd8\xff\xe1", b"TEX\x00"):
                out.append((full_nm, sub))
    except Exception:
        pass
    return out


def scan_godot_pck_entries(pck_path: Path) -> list[dict]:
    """Scans Godot Engine .pck ('GDPC') archives for PNG/WEBP/JPG/DDS/CTEX textures."""
    entries: list[dict] = []
    try:
        with open(pck_path, "rb") as f:
            if f.read(4) != b"GDPC":
                return []
            pack_ver, maj, _min, _patch = struct.unpack("<4I", f.read(16))
            file_base = 0
            if pack_ver >= 2:
                _flags, file_base = struct.unpack("<IQ", f.read(12))
                f.read(64)
            else:
                f.read(64)
            count = struct.unpack("<I", f.read(4))[0]
            for idx in range(min(count, 200000)):
                plen = struct.unpack("<I", f.read(4))[0]
                raw_p = f.read(plen).rstrip(b"\x00").decode("utf-8", errors="replace")
                off, sz = struct.unpack("<QQ", f.read(16))
                f.read(16)  # md5
                if pack_ver >= 2:
                    f.read(4)  # flags
                ext = Path(raw_p).suffix.lower()
                if ext in DIRECT_RASTER_EXTS or ext in (".ctex", ".stex"):
                    entries.append({
                        "kind": "godot_pck",
                        "arc_path": pck_path,
                        "name": Path(raw_p).stem,
                        "internal_path": raw_p,
                        "offset": file_base + off,
                        "size": sz,
                    })
    except Exception:
        return []
    return entries


def scan_embedded_signatures(file_path: Path, max_scan_mb: int = 1024) -> list[dict]:
    """
    Universal read-only binary carver for unknown/custom containers (.pak, .pac, .pie, .wad, .dat, .bin):
    scans streaming chunks for embedded PNG, JPEG, WEBP, DDS, and Capcom TEX headers!
    """
    entries: list[dict] = []
    try:
        file_sz = file_path.stat().st_size
        limit = min(file_sz, max_scan_mb * 1024 * 1024)
        chunk_sz = 8 * 1024 * 1024
        overlap = 64
        pos = 0

        with open(file_path, "rb") as f:
            while pos < limit and len(entries) < 5000:
                f.seek(pos)
                buf = f.read(min(chunk_sz + overlap, limit - pos))
                if len(buf) < 32:
                    break

                # 1. PNG (\x89PNG\r\n\x1a\n ... IEND\xaeB`\x82)
                idx = 0
                while True:
                    hit = buf.find(b"\x89PNG\r\n\x1a\n", idx)
                    if hit < 0 or hit >= chunk_sz:
                        break
                    abs_off = pos + hit
                    f.seek(abs_off)
                    probe = f.read(min(16 * 1024 * 1024, file_sz - abs_off))
                    iend = probe.find(b"IEND\xaeB`\x82")
                    if iend > 0:
                        ln = iend + 8
                        entries.append({
                            "kind": "file_slice",
                            "arc_path": file_path,
                            "name": f"{file_path.stem}_png_{len(entries)+1:04d}",
                            "internal_path": f"0x{abs_off:X}.png",
                            "offset": abs_off,
                            "size": ln,
                        })
                        idx = hit + max(16, ln)
                    else:
                        idx = hit + 8

                # 2. DirectX DDS (DDS |\x00\x00\x00)
                idx = 0
                while True:
                    hit = buf.find(b"DDS |\x00\x00\x00", idx)
                    if hit < 0 or hit >= chunk_sz:
                        break
                    abs_off = pos + hit
                    f.seek(abs_off)
                    dh = f.read(148)
                    if len(dh) >= 128:
                        h, w = struct.unpack_from("<II", dh, 12)
                        fourcc = dh[84:88]
                        if 8 <= w <= 16384 and 8 <= h <= 16384:
                            hdr_len = 148 if fourcc == b"DX10" else 128
                            pw, ph = ((w + 3) // 4) * 4, ((h + 3) // 4) * 4
                            if fourcc in (b"DXT1", b"BC4U", b"ATI1"):
                                pay_sz = (pw // 4) * (ph // 4) * 8
                            elif fourcc in (b"DXT3", b"DXT5", b"BC5U", b"ATI2", b"DX10"):
                                dxgi = struct.unpack_from("<I", dh, 128)[0] if fourcc == b"DX10" and len(dh) >= 132 else 77
                                if dxgi in (28, 29, 87, 88):
                                    pay_sz = w * h * 4
                                elif dxgi in (71, 72, 80):
                                    pay_sz = (pw // 4) * (ph // 4) * 8
                                else:
                                    pay_sz = (pw // 4) * (ph // 4) * 16
                            else:
                                pay_sz = w * h * 4
                            total_dds = min(file_sz - abs_off, hdr_len + pay_sz)
                            entries.append({
                                "kind": "file_slice",
                                "arc_path": file_path,
                                "name": f"{file_path.stem}_dds_{len(entries)+1:04d}",
                                "internal_path": f"0x{abs_off:X}.dds",
                                "offset": abs_off,
                                "size": total_dds,
                            })
                            idx = hit + max(128, total_dds)
                            continue
                    idx = hit + 8

                # 3. RIFF WEBP
                idx = 0
                while True:
                    hit = buf.find(b"RIFF", idx)
                    if hit < 0 or hit >= chunk_sz:
                        break
                    if hit + 12 <= len(buf) and buf[hit + 8 : hit + 12] == b"WEBP":
                        riff_sz = struct.unpack_from("<I", buf, hit + 4)[0] + 8
                        abs_off = pos + hit
                        if 32 < riff_sz <= 32 * 1024 * 1024 and abs_off + riff_sz <= file_sz:
                            entries.append({
                                "kind": "file_slice",
                                "arc_path": file_path,
                                "name": f"{file_path.stem}_webp_{len(entries)+1:04d}",
                                "internal_path": f"0x{abs_off:X}.webp",
                                "offset": abs_off,
                                "size": riff_sz,
                            })
                            idx = hit + riff_sz
                            continue
                    idx = hit + 4

                pos += chunk_sz
    except Exception:
        return []
    return entries


# ==============================================================================
# STUDIO SAIZENSEN ENGINE (BLADE STRANGERS: .MEMFS/.MEMBODY, .RTEX, .RANI)
# ==============================================================================

BLADE_STRANGERS_FIGHTER_NAMES = {
    "cop_sol": "Solange (Code of Princess)",
    "cop_ali": "Ali (Code of Princess)",
    "cop_lio": "Liongate (Code of Princess)",
    "cop_mas": "Master T (Code of Princess)",
    "nic_quo": "Quote (Cave Story)",
    "nic_cul": "Curly Brace (Cave Story)",
    "nic_isa": "Isaac (The Binding of Isaac)",
    "nic_aba": "Aban Hawkins (1001 Spikes)",
    "nic_hel": "Helen (Blade Strangers)",
    "int_gun": "Gunvolt (Azure Striker Gunvolt)",
    "ycg_sho": "Shovel Knight (Shovel Knight)",
    "uhr_kws": "Kawase (Umihara Kawase)",
    "uhr_nok": "Noko (Umihara Kawase)",
    "uhr_emi": "Emiko (Umihara Kawase)",
    "uhr_bkw": "Summer Kawase (Umihara Kawase)",
    "ori_lin": "Lina (Blade Strangers)",
    "poy_pia": "Piaa (Doki Doki Poyacchio)",
    "uhr_emi_shake": "Emiko & Shake (Umihara Kawase)",
}


def _saizensen_rz_decompress(raw: bytes) -> bytes:
    """Decompresses a Studio Saizensen 'RZ' + 4-byte size + zlib stream, or returns raw if uncompressed."""
    if len(raw) >= 8 and raw[:2] == b"RZ":
        return zlib.decompress(raw[6:])
    return raw


def parse_saizensen_memfs(mfs_path: Path) -> list[dict]:
    """
    Parses a Studio Saizensen RSON .memfs index file paired with its .membody binary archive.
    Returns a list of dicts: {name, offset, size, membody_path, memfs_path}.
    """
    mfs_path = Path(mfs_path)
    mb_path = mfs_path.with_suffix(".membody")
    if not mfs_path.is_file() or not mb_path.is_file():
        return []
    data = mfs_path.read_bytes()
    if len(data) < 0x18 or data[:4] != b"RSON":
        return []

    pos = 0x14
    offsets_sizes: list[tuple[int, int]] = []
    while pos + 4 <= len(data):
        if data[pos : pos + 3] == b"\x00\xc8\x02":
            pos += 1
        if data[pos : pos + 2] != b"\xc8\x02":
            break
        kind = data[pos + 2]
        if kind == 0x20 and pos + 11 <= len(data):
            off, sz = struct.unpack_from("<II", data, pos + 3)
            pos += 11
        elif kind == 0x30 and pos + 7 <= len(data):
            off, sz = struct.unpack_from("<HH", data, pos + 3)
            pos += 7
        elif kind == 0x40 and pos + 5 <= len(data):
            off, sz = struct.unpack_from("<BB", data, pos + 3)
            pos += 5
        else:
            break
        offsets_sizes.append((off, sz))

    while pos < len(data) and data[pos] == 0x00:
        pos += 1

    results: list[dict] = []
    for off, sz in offsets_sizes:
        if pos >= len(data):
            break
        tag = data[pos]
        pos += 1
        if tag == 0x88 and pos < len(data):
            blen = data[pos]
            pos += 1
        elif tag == 0x89 and pos + 2 <= len(data):
            blen = struct.unpack_from("<H", data, pos)[0]
            pos += 2
        else:
            break
        if pos + blen > len(data):
            break
        name = data[pos : pos + blen].decode("utf-16le", errors="replace").rstrip("\x00")
        pos += blen + 2
        results.append({
            "name": name,
            "offset": off,
            "size": sz,
            "membody_path": mb_path,
            "memfs_path": mfs_path,
        })
    return results


def decode_rtex_bytes(rtex_data: bytes) -> tuple[Image.Image, dict]:
    """
    Decodes a Studio Saizensen RTEX texture (Blade Strangers):
      • fmt 0x02: RGBA8888
      • fmt 0x14: RGB888
      • fmt 0x84002 / 0x2084002: DXT5 / BC3 (DXGI 77)
      • fmt 0x81014: DXT1 / BC1 (DXGI 71)
    Handles optional outer or inner 'RZ' zlib compression and crops padded tw x th down to w x h.
    """
    raw = _saizensen_rz_decompress(rtex_data)
    if len(raw) < 0x20 or raw[:4] != b"RTEX":
        raise ValueError("Not a valid Studio Saizensen RTEX texture")

    _magic, _ver, w, h, tw, th, doff, dsz, fmt, stride = struct.unpack_from("<4sIHHHHIIII", raw, 0)
    tw = tw or w
    th = th or h
    payload = _saizensen_rz_decompress(raw[doff : doff + dsz])

    bpp_ratio = len(payload) / max(1, tw * th)
    fmt_label = f"RTEX 0x{fmt:X}"

    if fmt == 0x02 or (abs(bpp_ratio - 4.0) < 0.05 and fmt not in (0x84002, 0x2084002, 0x81014)):
        need = tw * th * 4
        buf = payload[:need] if len(payload) >= need else payload + b"\x00" * (need - len(payload))
        im = Image.frombytes("RGBA", (tw, th), buf)
        fmt_label = "RTEX RGBA8"
    elif fmt == 0x14 or abs(bpp_ratio - 3.0) < 0.05:
        need = tw * th * 3
        buf = payload[:need] if len(payload) >= need else payload + b"\x00" * (need - len(payload))
        im = Image.frombytes("RGB", (tw, th), buf)
        fmt_label = "RTEX RGB8"
    elif (fmt & 0xFFFF) == 0x1E or abs(bpp_ratio - 2.0) < 0.05:
        need = tw * th * 2
        buf = payload[:need] if len(payload) >= need else payload + b"\x00" * (need - len(payload))
        u16 = np.frombuffer(buf, dtype="<u2").reshape(th, tw)
        r = (((u16 >> 11) & 0x1F) * 255 // 31).astype(np.uint8)
        g = (((u16 >> 5) & 0x3F) * 255 // 63).astype(np.uint8)
        b = ((u16 & 0x1F) * 255 // 31).astype(np.uint8)
        im = Image.fromarray(np.stack([r, g, b], axis=-1), mode="RGB")
        fmt_label = "RTEX RGB565"
    elif fmt in (0x84002, 0x2084002) or abs(bpp_ratio - 1.0) < 0.05:
        dds = _build_dds_dx10_bytes(tw, th, 77, payload)  # DXGI_FORMAT_BC3_UNORM (DXT5)
        with Image.open(io.BytesIO(dds)) as dec:
            im = dec.convert("RGBA")
        fmt_label = "RTEX BC3/DXT5"
    elif fmt == 0x81014 or abs(bpp_ratio - 0.5) < 0.05:
        dds = _build_dds_dx10_bytes(tw, th, 71, payload)  # DXGI_FORMAT_BC1_UNORM (DXT1)
        with Image.open(io.BytesIO(dds)) as dec:
            im = dec.convert("RGBA")
        fmt_label = "RTEX BC1/DXT1"
    else:
        raise ValueError(f"Unsupported RTEX format 0x{fmt:X} (bpp={bpp_ratio:.2f}, {tw}x{th})")

    if (w, h) != (tw, th) and 0 < w <= tw and 0 < h <= th:
        im = im.crop((0, 0, w, h))

    return im, {"width": im.width, "height": im.height, "format": fmt_label}


class _SaizensenRaniCache:
    """Small LRU cache holding decompressed RANI archives in memory for fast sprite frame scrubbing."""

    def __init__(self, max_items: int = 2):
        self.max_items = max_items
        self._cache: OrderedDict[tuple[str, int, int], bytes] = OrderedDict()

    def get_rani_bytes(self, membody_path: Path, offset: int, size: int) -> bytes:
        key = (str(membody_path), offset, size)
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        with open(membody_path, "rb") as f:
            f.seek(offset)
            raw = f.read(size)
        dec = _saizensen_rz_decompress(raw)
        self._cache[key] = dec
        while len(self._cache) > self.max_items:
            self._cache.popitem(last=False)
        return dec


_SAIZENSEN_RANI_CACHE = _SaizensenRaniCache(max_items=2)


def scan_saizensen_rani_entries(
    membody_path: Path,
    rani_offset: int,
    rani_size: int,
    rani_name: str,
) -> list[dict]:
    """Parses a Studio Saizensen RANI animation bank into individual indexed sprite frame entries."""
    raw = _SAIZENSEN_RANI_CACHE.get_rani_bytes(membody_path, rani_offset, rani_size)
    if len(raw) < 0x84 or raw[:4] != b"RANI":
        return []
    frame_tbl_off = struct.unpack_from("<I", raw, 0x10)[0]
    pal_off = struct.unpack_from("<I", raw, 0x28)[0]
    if frame_tbl_off + 4 > len(raw):
        return []
    nframes = struct.unpack_from("<I", raw, frame_tbl_off)[0]
    stem = Path(rani_name).stem
    entries: list[dict] = []
    for i in range(nframes):
        pos = frame_tbl_off + 4 + i * 20
        if pos + 20 > len(raw):
            break
        foff, fsz, ffmt, fw, fh, _fstr, _fpad = struct.unpack_from("<IIIHHHH", raw, pos)
        if fw == 0 or fh == 0 or fsz == 0 or foff + fsz > len(raw):
            continue
        entries.append({
            "kind": "saizensen_rani_frame",
            "arc_path": membody_path,
            "name": f"{stem}_frame_{i + 1:04d}",
            "internal_path": f"{rani_name}#frame_{i + 1:04d}",
            "rani_offset": rani_offset,
            "rani_size": rani_size,
            "frame_offset": foff,
            "frame_size": fsz,
            "frame_fmt": ffmt,
            "width": fw,
            "height": fh,
            "pal_offset": pal_off,
        })
    return entries


def decode_saizensen_rani_frame(entry: dict) -> tuple[Image.Image, dict]:
    """Decodes a single Studio Saizensen RANI 8-bit RLE + ARGB256 sprite frame to a cropped RGBA Image."""
    raw = _SAIZENSEN_RANI_CACHE.get_rani_bytes(
        Path(entry["arc_path"]), entry["rani_offset"], entry["rani_size"]
    )
    foff = entry["frame_offset"]
    fsz = entry["frame_size"]
    fw = entry["width"]
    fh = entry["height"]
    pal_off = entry["pal_offset"]

    # Read 256-color ARGB palette (offset + 12 skips 12-byte palette header)
    pal_start = pal_off + 12
    pal_argb = np.frombuffer(raw[pal_start : pal_start + 1024], dtype=np.uint8).reshape(256, 4)
    # Convert ARGB -> RGBA
    pal_rgba = pal_argb[:, [1, 2, 3, 0]].copy()
    pal_rgba[0, 3] = 0  # Index 0 is always transparent

    # Decode RLE (0x00 + uint16 BE run of zeros; non-zero bytes are literal palette indices)
    fbytes = raw[foff : foff + fsz]
    expected = fw * fh
    out = bytearray()
    i = 0
    n = len(fbytes)
    while i < n and len(out) < expected:
        b = fbytes[i]
        i += 1
        if b == 0 and i + 2 <= n:
            cnt = (fbytes[i] << 8) | fbytes[i + 1]
            i += 2
            out.extend(b"\x00" * cnt)
        else:
            out.append(b)
    if len(out) < expected:
        out.extend(b"\x00" * (expected - len(out)))

    idx_arr = np.frombuffer(bytes(out[:expected]), dtype=np.uint8).reshape(fh, fw)
    rgba = pal_rgba[idx_arr]
    im = Image.fromarray(rgba, mode="RGBA")

    # Trim empty transparent margins so sprites display crisply in preview & Aseprite
    bbox = im.getbbox()
    if bbox:
        im = im.crop(bbox)
    return im, {"width": im.width, "height": im.height, "format": "RANI 8-bit RLE Sprite"}


def _friendly_blade_strangers_fighter(stem: str) -> tuple[str, str]:
    """Maps a Blade Strangers .rani stem to a readable fighter group title and category."""
    low = stem.lower()
    is_sel = low.startswith("sel_")
    core = low[4:] if is_sel else low
    fighter = BLADE_STRANGERS_FIGHTER_NAMES.get(core, core.replace("_", " ").title())
    if is_sel:
        return (f"Fighter Select Sprites - {fighter}", "Character Select Sprites")
    return (f"Fighter Sprites - {fighter}", "Battle Sprite Sheets")


def scan_saizensen_rscn_entries(rscn_path: Path) -> list[dict]:
    """Scans a Studio Saizensen 3D stage scene (.rscn) for embedded RTEX textures."""
    try:
        data = rscn_path.read_bytes()
    except Exception:
        return []
    entries: list[dict] = []
    idx = 0
    tex_num = 0
    n = len(data)
    while True:
        i = data.find(b"RTEX", idx)
        if i < 0:
            break
        if i + 0x20 <= n:
            _m, _ver, w, h, tw, th, doff, dsz, _fmt, _stride = struct.unpack_from("<4sIHHHHIIII", data, i)
            if 0 < w <= 8192 and 0 < h <= 8192 and 0x20 <= doff <= 4096 and 0 < dsz <= n - i - doff:
                tex_num += 1
                tname = f"{rscn_path.stem}_tex_{tex_num:02d}_{w}x{h}"
                entries.append({
                    "kind": "saizensen_rtex_membody",
                    "arc_path": rscn_path,
                    "name": tname,
                    "internal_path": f"{rscn_path.name}/{tname}.rtex",
                    "offset": i,
                    "size": doff + dsz,
                })
                idx = i + doff + dsz
                continue
        idx = i + 4
    return entries


def _friendly_blade_strangers_stage(stem: str) -> tuple[str, str]:
    """Maps a Blade Strangers .rscn stage filename stem to a readable title and category."""
    low = stem.lower()
    if low == "m0000":
        return ("00 - Training Stage (Hex Grid) [m0000.rscn]", "3D Stage Textures")
    if low == "m0001":
        return ("00 - Space / Void Stage [m0001.rscn]", "3D Stage Textures")
    return (f"Stage Textures - {stem} ({stem}.rscn)", "3D Stage Textures")


def build_saizensen_groups(
    memfs_files: list[Path],
    loose_rtex_files: list[Path] | None = None,
    loose_rani_files: list[Path] | None = None,
    loose_rscn_files: list[Path] | None = None,
    group_by_gallery: bool = True,
    museum_only: bool = False,
) -> list[dict]:
    """
    Indexes Studio Saizensen .memfs/.membody archives (Blade Strangers) and loose .rtex files
    into organized Portraits/CGs, UI/Gallery, Stage/SpriteStudio, and lazy Fighter Sprite groups.
    """
    grouped: dict[str, dict] = {}
    rani_groups: list[dict] = []

    for mfs_p in sorted(memfs_files, key=lambda p: folder_to_pdf.natural_sort_key(p.name)):
        items = parse_saizensen_memfs(mfs_p)
        if not items:
            continue
        mfs_stem = mfs_p.stem.lower()
        for it in items:
            internal = it["name"]
            ext = Path(internal).suffix.lower()
            parts = [pt for pt in internal.replace("\\", "/").split("/") if pt]
            sub_dir = parts[0].lower() if len(parts) > 1 else "root"

            if ext == ".rtex":
                if mfs_stem == "adv":
                    is_museum = True
                    if sub_dir == "chara":
                        gid = "bs_adv_chara"
                        title = "01 - Story Character Portraits (adv.memfs)"
                        cat = "Character Portraits"
                    elif sub_dir == "bg":
                        gid = "bs_adv_bg"
                        title = "02 - Story Backgrounds & CGs (adv.memfs)"
                        cat = "Story Backgrounds"
                    elif sub_dir == "cutin":
                        gid = "bs_adv_cutin"
                        title = "03 - Story Cut-Ins & Special Art (adv.memfs)"
                        cat = "Cut-Ins & Art"
                    else:
                        gid = f"bs_adv_{sub_dir}" if group_by_gallery else "bs_adv_all"
                        title = f"04 - Story Event Art - {sub_dir} (adv.memfs)" if group_by_gallery else "01 - Story Art & Portraits (adv.memfs)"
                        cat = "Story Event Art"
                elif mfs_stem == "ui":
                    is_museum = sub_dir in ("charaselect", "cutin", "manual", "result", "gallery", "title")
                    if museum_only and not is_museum:
                        continue
                    if group_by_gallery:
                        gid = f"bs_ui_{sub_dir}"
                        title = f"UI & Menus - {sub_dir.replace('_', ' ').title()} (ui.memfs)"
                    else:
                        gid = "bs_ui_all"
                        title = "UI, Portraits & Menus (ui.memfs)"
                    cat = "UI & Character Select"
                elif mfs_stem == "ssdata":
                    is_museum = True
                    gid = f"bs_ss_{sub_dir}" if group_by_gallery else "bs_ss_all"
                    title = f"Stage & Cutscene Art - {sub_dir.replace('_', ' ').title()} (ssdata.memfs)" if group_by_gallery else "Stage & SpriteStudio Art (ssdata.memfs)"
                    cat = "Stage & Cutscenes"
                elif mfs_stem == "transition":
                    is_museum = True
                    gid = "bs_transition"
                    title = "Transition & Cut-In Banners (transition.memfs)"
                    cat = "Transitions"
                else:
                    is_museum = False
                    if museum_only:
                        continue
                    gid = f"bs_{mfs_stem}"
                    title = f"Textures - {mfs_p.name}"
                    cat = "Game Textures"

                entry = {
                    "kind": "saizensen_rtex_membody",
                    "arc_path": it["membody_path"],
                    "name": Path(internal).stem,
                    "internal_path": internal,
                    "offset": it["offset"],
                    "size": it["size"],
                }
                if gid not in grouped:
                    grouped[gid] = {
                        "id": gid,
                        "title": title,
                        "safe_name": sanitize_filename(title),
                        "category": cat,
                        "is_museum": is_museum,
                        "arc_files": [mfs_p],
                        "entries": [],
                        "total_bytes": 0,
                    }
                grouped[gid]["entries"].append(entry)
                grouped[gid]["total_bytes"] += it["size"]

            elif ext == ".rani":
                stem = Path(internal).stem
                title, cat = _friendly_blade_strangers_fighter(stem)
                rani_groups.append({
                    "id": f"bs_rani_{stem.lower()}",
                    "title": title,
                    "safe_name": sanitize_filename(title),
                    "category": cat,
                    "is_museum": True,
                    "arc_files": [mfs_p],
                    "entries": [],
                    "lazy_saizensen_rani": [(it["membody_path"], it["offset"], it["size"], internal)],
                    "total_bytes": it["size"],
                })

    if loose_rtex_files:
        loose_ents = [
            {
                "kind": "saizensen_rtex_file",
                "arc_path": rp,
                "name": rp.stem,
                "internal_path": rp.name,
            }
            for rp in sorted(loose_rtex_files, key=lambda p: folder_to_pdf.natural_sort_key(p.name))
        ]
        grouped["bs_loose_rtex"] = {
            "id": "bs_loose_rtex",
            "title": "Effect & Standalone Textures (*.rtex)",
            "safe_name": "Blade Strangers Effect Textures",
            "category": "Effect Textures",
            "is_museum": False,
            "arc_files": list(loose_rtex_files),
            "entries": loose_ents,
            "total_bytes": sum(rp.stat().st_size for rp in loose_rtex_files),
        }

    if loose_rani_files:
        for rp in sorted(loose_rani_files, key=lambda p: folder_to_pdf.natural_sort_key(p.name)):
            try:
                rsz = rp.stat().st_size
            except Exception:
                continue
            rani_groups.append({
                "id": f"bs_loose_rani_{rp.stem.lower()}",
                "title": f"Effect Sprites - {rp.stem.replace('_', ' ').title()}",
                "safe_name": sanitize_filename(f"Effect Sprites - {rp.stem}"),
                "category": "Effect Sprite Sheets",
                "is_museum": False,
                "arc_files": [rp],
                "entries": [],
                "lazy_saizensen_rani": [(rp, 0, rsz, rp.name)],
                "total_bytes": rsz,
            })

    stage_groups: list[dict] = []
    effect_rscn_files: list[Path] = []
    if loose_rscn_files:
        for sp in sorted(loose_rscn_files, key=lambda p: folder_to_pdf.natural_sort_key(p.name)):
            try:
                ssz = sp.stat().st_size
            except Exception:
                continue
            parent_low = sp.parent.name.lower()
            if parent_low == "effect" or "effect" in [pt.lower() for pt in sp.parts[-3:-1]]:
                effect_rscn_files.append(sp)
                continue
            stitle, scat = _friendly_blade_strangers_stage(sp.stem)
            eager_stage = ssz <= 1024 * 1024  # Eagerly scan small stages (e.g. Training Stage m0000.rscn)
            ents = scan_saizensen_rscn_entries(sp) if eager_stage else []
            if eager_stage and not ents:
                continue
            stage_groups.append({
                "id": f"bs_rscn_{sp.stem.lower()}",
                "title": stitle,
                "safe_name": sanitize_filename(stitle),
                "category": scat,
                "is_museum": True,
                "arc_files": [sp],
                "entries": ents,
                "lazy_saizensen_rscn": None if eager_stage else [sp],
                "total_bytes": ssz,
            })

    if effect_rscn_files and not museum_only:
        stage_groups.append({
            "id": "bs_rscn_effects",
            "title": f"Effect Scene Textures ({len(effect_rscn_files)} *.rscn files)",
            "safe_name": "Blade Strangers Effect Scene Textures",
            "category": "Effect Textures",
            "is_museum": False,
            "arc_files": list(effect_rscn_files),
            "entries": [],
            "lazy_saizensen_rscn": list(effect_rscn_files),
            "total_bytes": sum(p.stat().st_size for p in effect_rscn_files if p.exists()),
        })

    result = stage_groups + list(grouped.values()) + rani_groups
    for g in result:
        if g["entries"]:
            g["entries"].sort(key=lambda e: folder_to_pdf.natural_sort_key(e["internal_path"]))
    return result


# ==============================================================================
# UNIFIED ENTRY IMAGE EXTRACTOR
# ==============================================================================

def extract_arc_entry_to_image(entry: dict) -> tuple[Image.Image, dict]:
    """
    Universal read-only entry decoder supporting every archive/texture kind:
    mt_arc_tex, direct_file, file_slice, unity_bundle_tex, unity_assets_tex, emb_tex, godot_pck, zip_member.
    """
    kind = entry.get("kind", "mt_arc_tex")
    arc_path = Path(entry["arc_path"])

    if kind == "mt_arc_tex":
        with open(arc_path, "rb") as f:
            f.seek(entry["offset"])
            comp_bytes = f.read(entry["zsize"])
        try:
            tex_bytes = zlib.decompress(comp_bytes)
        except zlib.error:
            tex_bytes = comp_bytes
        return decode_tex_bytes(tex_bytes)

    if kind == "direct_file":
        return decode_any_image_bytes(arc_path.read_bytes(), arc_path.name)

    if kind == "file_slice":
        with open(arc_path, "rb") as f:
            f.seek(entry["offset"])
            raw = f.read(entry["size"])
        return decode_any_image_bytes(raw, entry.get("internal_path", entry["name"]))

    if kind == "godot_pck":
        with open(arc_path, "rb") as f:
            f.seek(entry["offset"])
            raw = f.read(entry["size"])
        # Godot v3/v4 .ctex / .stex wraps PNG/WEBP after a short GST2 / GDST header
        if raw[:4] in (b"GDST", b"GST2"):
            webp_i = raw.find(b"RIFF")
            png_i = raw.find(b"\x89PNG\r\n\x1a\n")
            if png_i > 0:
                raw = raw[png_i:]
            elif webp_i > 0 and raw[webp_i + 8 : webp_i + 12] == b"WEBP":
                raw = raw[webp_i:]
        return decode_any_image_bytes(raw, entry.get("internal_path", entry["name"]))

    if kind == "emb_tex":
        unpacked = _unpack_emb_bytes(arc_path.read_bytes(), arc_path.stem)
        idx = entry.get("sub_index", 0)
        if 0 <= idx < len(unpacked):
            nm, raw = unpacked[idx]
            return decode_any_image_bytes(raw, nm)
        raise ValueError(f"EMB sub-texture #{idx} out of range")

    if kind == "zip_member":
        with zipfile.ZipFile(arc_path, "r") as zf:
            raw = zf.read(entry["internal_path"])
        return decode_any_image_bytes(raw, entry["internal_path"])

    if kind == "saizensen_rtex_membody":
        with open(arc_path, "rb") as f:
            f.seek(entry["offset"])
            raw = f.read(entry["size"])
        return decode_rtex_bytes(raw)

    if kind == "saizensen_rtex_file":
        return decode_rtex_bytes(arc_path.read_bytes())

    if kind == "saizensen_rani_frame":
        return decode_saizensen_rani_frame(entry)

    if kind == "unity_bundle_tex":
        raw_stream, node_map, nodes = _UNITY_CACHE.get_full_bundle(arc_path)
        sf_name = entry.get("sf_node_name")
        sf_off, _ = node_map.get(sf_name, nodes[0][:2])
        abs_obj = sf_off + entry["obj_abs_off"]
        raw_obj = raw_stream[abs_obj : abs_obj + entry["obj_size"]]
        info = _parse_unity_texture2d_object(raw_obj, entry["endian"], entry["engine_ver"])
        if info is None:
            raise ValueError(f"Could not parse Unity Texture2D '{entry['name']}'")
        if info["inline_data"]:
            payload = info["inline_data"]
        else:
            res_name = info["sd_path"].replace("\\", "/").split("/")[-1]
            if res_name in node_map:
                r_off, _ = node_map[res_name]
                payload = raw_stream[r_off + info["sd_off"] : r_off + info["sd_off"] + info["sd_sz"]]
            else:
                # External .resS / .resource file next to bundle
                ext_res = arc_path.parent / res_name
                with open(ext_res, "rb") as rf:
                    rf.seek(info["sd_off"])
                    payload = rf.read(info["sd_sz"])
        return decode_unity_texture(info["width"], info["height"], info["tex_fmt"], payload)

    if kind == "unity_assets_tex":
        with open(arc_path, "rb") as f:
            f.seek(entry["obj_abs_off"])
            raw_obj = f.read(entry["obj_size"])
        info = _parse_unity_texture2d_object(raw_obj, entry["endian"], entry["engine_ver"])
        if info is None:
            raise ValueError(f"Could not parse Unity .assets Texture2D '{entry['name']}'")
        if info["inline_data"]:
            payload = info["inline_data"]
        else:
            res_name = info["sd_path"].replace("\\", "/").split("/")[-1]
            cand_res = [
                arc_path.parent / res_name,
                arc_path.with_suffix(".resS"),
                arc_path.with_suffix(".resource"),
            ]
            res_p = next((c for c in cand_res if c.is_file()), None)
            if res_p is None:
                raise FileNotFoundError(f"Companion resource stream '{res_name}' not found")
            with open(res_p, "rb") as rf:
                rf.seek(info["sd_off"])
                payload = rf.read(info["sd_sz"])
        return decode_unity_texture(info["width"], info["height"], info["tex_fmt"], payload)

    raise ValueError(f"Unsupported entry kind: {kind}")


# ==============================================================================
# MULTI-FORMAT GALLERY DISCOVERY & GROUPING PIPELINE
# ==============================================================================

def build_arc_groups(
    arc_files: list[Path],
    base_dir: Path | None = None,
    game_key: str = "",
    group_by_gallery: bool = True,
    museum_only: bool = False,
) -> list[dict]:
    """Scans Capcom MT Framework .arc files and organizes them into clean gallery groups."""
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

    result = list(grouped.values())
    result.sort(key=lambda g: (0 if g["is_museum"] else 1, folder_to_pdf.natural_sort_key(g["title"])))
    return result


def _ensure_group_entries_resolved(group: dict) -> list[dict]:
    """Resolves lazy Unity bundle and Studio Saizensen RANI sprite groups on demand."""
    if group.get("entries"):
        return group["entries"]
    lazy_bundles = group.get("lazy_unity_bundles")
    if lazy_bundles:
        resolved: list[dict] = []
        for bp in lazy_bundles:
            resolved.extend(scan_unity_bundle_entries(bp))
        group["entries"] = resolved
        group["lazy_unity_bundles"] = None
    lazy_rani = group.get("lazy_saizensen_rani")
    if lazy_rani:
        resolved_r: list[dict] = []
        for mb_p, r_off, r_sz, r_name in lazy_rani:
            resolved_r.extend(scan_saizensen_rani_entries(mb_p, r_off, r_sz, r_name))
        group["entries"] = resolved_r
        group["lazy_saizensen_rani"] = None
    lazy_rscn = group.get("lazy_saizensen_rscn")
    if lazy_rscn:
        resolved_s: list[dict] = []
        for sp in lazy_rscn:
            resolved_s.extend(scan_saizensen_rscn_entries(sp))
        group["entries"] = resolved_s
        group["lazy_saizensen_rscn"] = None
    return group.get("entries", [])


def _friendly_unity_bundle_title(bundle_path: Path, base_dir: Path | None) -> tuple[str, str, str, bool]:
    """Maps cryptic Addressables bundle hashes to clean human-readable character/stage/art group names."""
    rel = str(bundle_path.relative_to(base_dir)) if (base_dir and bundle_path.is_relative_to(base_dir)) else bundle_path.name
    stem = re.sub(r"_[0-9a-f]{32}$", "", bundle_path.stem, flags=re.IGNORECASE)
    stem = re.sub(r"_assets_all$", "", stem, flags=re.IGNORECASE)
    low = rel.lower()

    if "artbook" in low or "gallery" in low or "museum" in low or "concept" in low:
        return (f"u_art_{stem}", f"Gallery - {stem.replace('_', ' ').title()}", "Artbook / Gallery", True)
    if "portrait" in low or "illust" in low or "cutscene" in low or "ending" in low:
        return (f"u_cut_{stem}", f"Illustrations & Cutscenes - {stem.replace('_', ' ').title()}", "Cutscenes / Art", True)
    if "hayabusa" in low or "kumori" in low or "kenji" in low or "musashi" in low:
        clean = stem.replace("characters_assets_", "").replace(".prefab", "").replace("_", " ").title()
        return (f"u_hero_{clean.lower()}", f"01 - Hero Sprites & Atlases - {clean}", "Playable Fighter", True)
    if low.startswith("bs") or "boss" in low:
        clean = stem.replace("characters_assets_", "").replace("_", " ").title()
        return (f"u_boss_{clean.lower()}", f"Boss Sprites & Cutscenes - {clean}", "Bosses", True)
    if "characters_assets_" in low or "enemy" in low or "enemies" in low:
        clean = stem.replace("characters_assets_", "").replace("_", " ").title()
        return (f"u_char_{clean.lower()}", f"Characters & Enemies - {clean}", "Characters", True)
    if "menu" in low or "ui" in low or "hud" in low or "title" in low:
        return ("u_ui_menus", "UI, Menus, Portraits & Icons", "UI & Menus", False)
    if re.match(r"^l\d+", bundle_path.name.lower()) or "environment" in low or "stage" in low or "bg" in low:
        return (f"u_env_{stem[:12]}", f"Stage & Environment Art - {stem.replace('_', ' ').title()}", "Stages / Backgrounds", False)

    clean = stem.replace("_", " ").title()
    return (f"u_misc_{stem}", f"Bundle - {clean}", "Unity Bundle", False)


def build_universal_groups(
    sources: list[Path],
    base_dir: Path | None = None,
    game_key: str = "",
    group_by_gallery: bool = True,
    museum_only: bool = False,
) -> list[dict]:
    """
    Universal multi-engine scanner: inspects folders or arbitrary dropped files and builds
    unified artwork/sprite groups across .arc, .tex, .mbundle, .dds, Unity .bundle/.assets,
    #EMB/#EMZ, Godot .pck, .zip/.7z, and unknown binary containers!
    """
    all_groups: list[dict] = []

    arc_files: list[Path] = []
    tex_files: list[Path] = []
    mbundle_files: list[Path] = []
    dds_files: list[Path] = []
    unity_bundles: list[Path] = []
    unity_assets: list[Path] = []
    emb_files: list[Path] = []
    pck_files: list[Path] = []
    memfs_files: list[Path] = []
    rtex_files: list[Path] = []
    rani_files: list[Path] = []
    rscn_files: list[Path] = []
    zip_files: list[Path] = []
    unknown_bins: list[Path] = []

    skip_dirs = {".git", "__pycache__", "mono", "il2cpp_data", "managed", "plugins", "steamworks shared"}

    for src in sources:
        src = Path(src)
        if not src.exists():
            continue
        if src.is_file():
            ext = src.suffix.lower()
            if ext == ".arc":
                arc_files.append(src)
            elif ext == ".tex":
                tex_files.append(src)
            elif ext == ".mbundle":
                mbundle_files.append(src)
            elif ext == ".memfs":
                memfs_files.append(src)
            elif ext == ".membody":
                cand_mfs = src.with_suffix(".memfs")
                if cand_mfs.is_file():
                    memfs_files.append(cand_mfs)
                else:
                    unknown_bins.append(src)
            elif ext == ".rtex":
                rtex_files.append(src)
            elif ext == ".rani":
                rani_files.append(src)
            elif ext == ".rscn":
                rscn_files.append(src)
            elif ext in DIRECT_RASTER_EXTS:
                dds_files.append(src)
            elif ext in (".bundle", ".unity3d"):
                unity_bundles.append(src)
            elif ext == ".assets":
                unity_assets.append(src)
            elif ext in (".emb", ".emz"):
                emb_files.append(src)
            elif ext == ".pck":
                pck_files.append(src)
            elif ext in (".zip", ".cbz", ".apk", ".jar"):
                zip_files.append(src)
            else:
                unknown_bins.append(src)
        elif src.is_dir():
            if base_dir is None:
                base_dir = src
            if not game_key:
                game_key = detect_game_key_from_path(src)

            for root, dirs, files in os.walk(src):
                dirs[:] = [d for d in dirs if d.lower() not in skip_dirs]
                root_p = Path(root)
                for fn in files:
                    fp = root_p / fn
                    ext = fp.suffix.lower()
                    if ext == ".arc":
                        arc_files.append(fp)
                    elif ext == ".mbundle":
                        mbundle_files.append(fp)
                    elif ext == ".memfs":
                        memfs_files.append(fp)
                    elif ext == ".rtex":
                        rtex_files.append(fp)
                    elif ext == ".rani":
                        rani_files.append(fp)
                    elif ext == ".rscn":
                        rscn_files.append(fp)
                    elif ext == ".dds":
                        dds_files.append(fp)
                    elif ext == ".tex":
                        tex_files.append(fp)
                    elif ext in (".bundle", ".unity3d"):
                        unity_bundles.append(fp)
                    elif ext == ".assets":
                        unity_assets.append(fp)
                    elif ext in (".emb", ".emz"):
                        emb_files.append(fp)
                    elif ext == ".pck":
                        pck_files.append(fp)

    # 1. Capcom MT Framework .ARC
    if arc_files:
        all_groups.extend(
            build_arc_groups(arc_files, base_dir=base_dir, game_key=game_key, group_by_gallery=group_by_gallery, museum_only=museum_only)
        )

    # 2. Standalone Capcom .TEX files
    if tex_files:
        by_parent: dict[Path, list[Path]] = {}
        for tp in sorted(tex_files, key=lambda p: folder_to_pdf.natural_sort_key(str(p))):
            by_parent.setdefault(tp.parent, []).append(tp)
        for par, tlist in by_parent.items():
            ents = [{"kind": "direct_file", "arc_path": p, "name": p.stem, "internal_path": p.name} for p in tlist]
            title = f"TEX Textures - {par.name}"
            all_groups.append({
                "id": f"texdir_{par}",
                "title": title,
                "safe_name": sanitize_filename(title),
                "category": "Capcom .TEX",
                "is_museum": True,
                "arc_files": tlist,
                "entries": ents,
                "total_bytes": sum(p.stat().st_size for p in tlist if p.exists()),
            })

    # 3. Digital Eclipse .MBUNDLE (SF30th Anniversary Collection, etc.)
    if mbundle_files:
        all_groups.extend(
            build_mbundle_groups(mbundle_files, base_dir=base_dir, group_by_gallery=group_by_gallery, museum_only=museum_only)
        )

    # 4. DirectX .DDS / Direct Raster Folders (e.g. SHINOBI: Art of Vengeance 7016x2480 Digital Artbook!)
    if dds_files:
        by_dir: dict[Path, list[Path]] = {}
        for dp in sorted(dds_files, key=lambda p: folder_to_pdf.natural_sort_key(str(p))):
            by_dir.setdefault(dp.parent, []).append(dp)
        for dpar, dlist in by_dir.items():
            low_p = str(dpar).lower()
            is_artbook = "artbook" in low_p or "gallery" in low_p or "museum" in low_p or len(sources) == len(dds_files)
            if is_artbook and "artbook_img" in low_p:
                title = "00 - Digital Artbook (Full-Spread 7016×2480 Scans)"
                cat = "Digital Artbook (.DDS)"
            else:
                title = f"Textures - {dpar.name}"
                cat = "DirectX .DDS"
            ents = [{"kind": "direct_file", "arc_path": p, "name": p.stem, "internal_path": p.name} for p in dlist]
            all_groups.append({
                "id": f"dds_{dpar}",
                "title": title,
                "safe_name": sanitize_filename(title),
                "category": cat,
                "is_museum": is_artbook,
                "arc_files": dlist,
                "entries": ents,
                "total_bytes": sum(p.stat().st_size for p in dlist if p.exists()),
            })

    # 5. Unity Engine .BUNDLE / .UNITY3D (Fast header scan for large games, eager scan for <= 16 bundles!)
    if unity_bundles:
        eager = len(unity_bundles) <= 16
        u_grouped: dict[str, dict] = {}
        for bp in sorted(unity_bundles, key=lambda p: folder_to_pdf.natural_sort_key(str(p))):
            nm_low = bp.name.lower()
            # Skip pure scene/lighting/audio/string-table bundles and redundant skin-recolor duplicates in museum mode
            if "_scene" in nm_low or "scenes_" in nm_low or "wwise" in nm_low or "string-tables" in nm_low or "locales_" in nm_low:
                continue
            if museum_only and re.search(r"musashi01_(?!prefab)", nm_low):
                continue

            hdr = _read_unityfs_header(bp)
            if not hdr or not hdr["nodes"]:
                continue
            has_cab = any(not n[3].startswith("BuildPlayer-") and not n[3].endswith((".resS", ".resource")) for n in hdr["nodes"])
            has_res = any(n[3].endswith((".resS", ".resource")) for n in hdr["nodes"])
            if not has_cab:
                continue
            # Tiny non-.resS bundles (< 40 KB) are almost always pure ScriptableObject/material metadata
            if not has_res and hdr["total_sz"] < 40960 and not eager:
                continue

            if group_by_gallery:
                gid, gtitle, gcat, is_m = _friendly_unity_bundle_title(bp, base_dir)
            else:
                rel = str(bp.relative_to(base_dir)) if (base_dir and bp.is_relative_to(base_dir)) else bp.name
                gid, gtitle, gcat, is_m = (f"ub_{bp}", rel, "Unity Bundle", True)

            if museum_only and not is_m and len(unity_bundles) > 16:
                continue

            if eager:
                ents = scan_unity_bundle_entries(bp)
                if not ents:
                    continue
            else:
                ents = []

            if gid not in u_grouped:
                u_grouped[gid] = {
                    "id": gid,
                    "title": gtitle,
                    "safe_name": sanitize_filename(gtitle),
                    "category": gcat,
                    "is_museum": is_m,
                    "arc_files": [],
                    "entries": [],
                    "lazy_unity_bundles": [] if not eager else None,
                    "total_bytes": 0,
                }
            u_grouped[gid]["arc_files"].append(bp)
            u_grouped[gid]["total_bytes"] += hdr["total_sz"]
            if eager:
                u_grouped[gid]["entries"].extend(ents)
            else:
                u_grouped[gid]["lazy_unity_bundles"].append(bp)

        all_groups.extend(u_grouped.values())

    # 6. Standalone Unity .ASSETS files (only if no Addressables .bundle files already cover the game, or explicitly chosen)
    if unity_assets and (not unity_bundles or len(sources) == len(unity_assets)):
        for ap in sorted(unity_assets, key=lambda p: folder_to_pdf.natural_sort_key(p.name)):
            try:
                if ap.stat().st_size > 256 * 1024 * 1024:
                    continue
                ents = _scan_serialized_file_textures(ap.read_bytes(), ap, "unity_assets_tex")
                if ents:
                    all_groups.append({
                        "id": f"ua_{ap}",
                        "title": f"Unity Assets - {ap.name}",
                        "safe_name": sanitize_filename(ap.stem),
                        "category": "Unity .assets",
                        "is_museum": True,
                        "arc_files": [ap],
                        "entries": ents,
                        "total_bytes": ap.stat().st_size,
                    })
            except Exception:
                pass

    # 7. Capcom / Dimps #EMB / #EMZ (Super Street Fighter IV: AE, SFxT, etc.)
    if emb_files:
        emb_by_cat: dict[str, dict] = {}
        # Limit automatic full-folder walk to UI/portrait/stage/art folders unless user picked specific .emb files
        filtered_embs = emb_files
        if len(emb_files) > 250 and museum_only:
            filtered_embs = [
                p for p in emb_files
                if any(k in str(p).lower() for k in ("ui", "chara_select", "ending", "gallery", "title", "stage", "loading", "vs"))
            ] or emb_files[:200]

        for ep in sorted(filtered_embs[:600], key=lambda p: folder_to_pdf.natural_sort_key(str(p))):
            try:
                unpacked = _unpack_emb_bytes(ep.read_bytes(), ep.stem)
                if not unpacked:
                    continue
                par_lbl = ep.parent.name
                gid = f"emb_{ep.parent}" if group_by_gallery else f"emb_{ep}"
                gtitle = f"EMB Textures - {par_lbl}" if group_by_gallery else ep.name
                if gid not in emb_by_cat:
                    emb_by_cat[gid] = {
                        "id": gid,
                        "title": gtitle,
                        "safe_name": sanitize_filename(gtitle),
                        "category": "Dimps #EMB/.EMZ",
                        "is_museum": True,
                        "arc_files": [],
                        "entries": [],
                        "total_bytes": 0,
                    }
                emb_by_cat[gid]["arc_files"].append(ep)
                emb_by_cat[gid]["total_bytes"] += ep.stat().st_size
                for idx, (nm, _) in enumerate(unpacked):
                    emb_by_cat[gid]["entries"].append({
                        "kind": "emb_tex",
                        "arc_path": ep,
                        "sub_index": idx,
                        "name": nm,
                        "internal_path": nm,
                    })
            except Exception:
                pass
        all_groups.extend(emb_by_cat.values())

    # 8. Godot .PCK
    for pp in pck_files:
        ents = scan_godot_pck_entries(pp)
        if ents:
            all_groups.append({
                "id": f"pck_{pp}",
                "title": f"Godot Package - {pp.name}",
                "safe_name": sanitize_filename(pp.stem),
                "category": "Godot .PCK",
                "is_museum": True,
                "arc_files": [pp],
                "entries": ents,
                "total_bytes": pp.stat().st_size,
            })

    # 8b. Studio Saizensen (.memfs/.membody + .rtex + .rani + .rscn — Blade Strangers)
    if memfs_files or rtex_files or rani_files or rscn_files:
        all_groups.extend(
            build_saizensen_groups(
                memfs_files,
                loose_rtex_files=rtex_files,
                loose_rani_files=rani_files,
                loose_rscn_files=rscn_files,
                group_by_gallery=group_by_gallery,
                museum_only=museum_only,
            )
        )

    # 9. Standard .ZIP / .APK / .JAR
    for zp in zip_files:
        try:
            with zipfile.ZipFile(zp, "r") as zf:
                z_ents = [
                    {
                        "kind": "zip_member",
                        "arc_path": zp,
                        "name": Path(zi.filename).stem,
                        "internal_path": zi.filename,
                    }
                    for zi in zf.infolist()
                    if not zi.is_dir() and Path(zi.filename).suffix.lower() in (DIRECT_RASTER_EXTS | {".tex"})
                ]
            if z_ents:
                all_groups.append({
                    "id": f"zip_{zp}",
                    "title": f"Archive - {zp.name}",
                    "safe_name": sanitize_filename(zp.stem),
                    "category": "ZIP / Package",
                    "is_museum": True,
                    "arc_files": [zp],
                    "entries": z_ents,
                    "total_bytes": zp.stat().st_size,
                })
        except Exception:
            pass

    # 10. Universal Embedded Signature Carver fallback for unknown containers (.pak, .pac, .pie, .wad, .dat, .bin)
    for up in unknown_bins:
        # Check if it's secretly a bplist00 or UnityFS or ARC or ZIP despite its file extension!
        try:
            with open(up, "rb") as f:
                hdr16 = f.read(16)
            if hdr16[:4] == b"ARC\x00":
                all_groups.extend(build_arc_groups([up], base_dir=base_dir, group_by_gallery=False))
                continue
            if hdr16[:8] == b"bplist00":
                all_groups.extend(build_mbundle_groups([up], base_dir=base_dir, group_by_gallery=False))
                continue
            if hdr16.startswith(b"UnityFS\x00"):
                ents = scan_unity_bundle_entries(up)
                if ents:
                    all_groups.append({
                        "id": f"ub_{up}", "title": up.name, "safe_name": sanitize_filename(up.stem),
                        "category": "UnityFS Container", "is_museum": True, "arc_files": [up],
                        "entries": ents, "total_bytes": up.stat().st_size,
                    })
                continue
            if hdr16[:4] == b"GDPC":
                ents = scan_godot_pck_entries(up)
                if ents:
                    all_groups.append({
                        "id": f"pck_{up}", "title": up.name, "safe_name": sanitize_filename(up.stem),
                        "category": "Godot Package", "is_museum": True, "arc_files": [up],
                        "entries": ents, "total_bytes": up.stat().st_size,
                    })
                continue
        except Exception:
            pass

        carved = scan_embedded_signatures(up)
        if carved:
            all_groups.append({
                "id": f"carve_{up}",
                "title": f"Carved Artwork - {up.name}",
                "safe_name": sanitize_filename(up.stem),
                "category": f"Signature Carved ({up.suffix or 'bin'})",
                "is_museum": True,
                "arc_files": [up],
                "entries": carved,
                "total_bytes": up.stat().st_size,
            })

    all_groups.sort(key=lambda g: (0 if g.get("is_museum") else 1, folder_to_pdf.natural_sort_key(g["title"])))
    return all_groups


# ==============================================================================
# BATCH EXTRACTION & 300 DPI PDF COMPILATION PIPELINE
# ==============================================================================

def extract_groups_batch(
    groups: list[dict],
    output_root: Path,
    export_mode: str = "both",          # "both" | "pdf_only" | "png_only"
    combine_single_pdf: bool = False,
    combined_pdf_title: str = "Game Gallery Complete Artbook",
    overwrite: bool = False,
    progress_callback=None,
    cancel_event: threading.Event | None = None,
) -> dict:
    """
    Extracts selected game gallery / sprite groups into lossless PNG folders and/or 300 DPI Artbook PDFs.
    Automatically resolves lazy Unity bundle groups before extraction.
    """
    output_root = Path(output_root)
    output_root.mkdir(parents=True, exist_ok=True)

    # Resolve any lazy Unity groups first so progress counts are exact
    for idx_g, g in enumerate(groups, 1):
        if cancel_event and cancel_event.is_set():
            return {"png_count": 0, "pdf_paths": [], "png_dirs": [], "cancelled": True}
        if not g.get("entries") and g.get("lazy_unity_bundles"):
            if progress_callback:
                progress_callback(0, 100, f"Indexing Unity bundle group {idx_g}/{len(groups)}: {g['title']}...")
            _ensure_group_entries_resolved(g)

    active_groups = [g for g in groups if g.get("entries")]
    total_entries = sum(len(g["entries"]) for g in active_groups)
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

        for g in active_groups:
            if cancel_event and cancel_event.is_set():
                return {"png_count": saved_pngs, "pdf_paths": pdf_paths, "png_dirs": png_dirs, "cancelled": True}

            group_dir = staging_root / g["safe_name"]
            target_pdf = output_root / f"{g['safe_name']}.pdf"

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
                except Exception:
                    continue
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
    Universal Game Gallery, Sprite & Archive Ripper Window.
    Supports Capcom .ARC/.TEX, SF30th .MBUNDLE, SHINOBI .DDS + Unity .BUNDLE,
    NINJA GAIDEN Ragebound, Dimps #EMB/#EMZ, Godot .PCK, and Embedded Image Carving.
    """

    def __init__(self, parent_app=None, initial_paths: list[Path] | None = None, container: tk.Widget | None = None):
        self.app = parent_app
        self.embedded = container is not None
        self.standalone = (parent_app is None) and not self.embedded
        self.dark_mode = parent_app.dark_mode if parent_app is not None else True

        if self.embedded:
            self.top = container
        elif self.standalone:
            self.top = tk.Tk()
            self._setup_standalone_styles(self.dark_mode)
        else:
            self.top = tk.Toplevel(parent_app.root)
            self.top.transient(parent_app.root)

        if not self.embedded:
            self.top.title("🕹️ Game Gallery, Sprite & Archive Ripper (.ARC / .MBUNDLE / Unity .BUNDLE / .DDS / .EMB / .PAK)")
            self.top.geometry("1260x770")
            self.top.minsize(980, 620)

        self.installed_games = discover_installed_games()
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
        if not self.embedded:
            self.top.protocol("WM_DELETE_WINDOW", self._on_close)
            dnd_helper.register_drop_target(self.top, self._on_files_dropped)

        if initial_paths:
            self._load_dropped_or_custom_paths(initial_paths)
        elif self.installed_games:
            self.preset_cb.current(0)
            if self.embedded:
                self.status_var.set("Scanning selected Steam game...")
                self.top.after(50, self._on_preset_selected)
            else:
                self._on_preset_selected()
        else:
            self.status_var.set("No Steam games auto-detected — click 'Browse Game Folder...' or drop any archive/texture files here.")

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
        if self.app is not None and hasattr(self.app, "active_capcom_window") and not self.embedded:
            self.app.active_capcom_window = None
        if not self.embedded:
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
            if not self.embedded:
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
        src_frame = ttk.LabelFrame(
            outer,
            text=" 1. Select Installed Game or Drop Archive / Texture Files (.ARC, .MBUNDLE, Unity .BUNDLE, .DDS, .EMB, .PCK, .PAK) ",
            padding="8",
        )
        src_frame.pack(fill=tk.X, pady=(0, 8))

        row_game = ttk.Frame(src_frame)
        row_game.pack(fill=tk.X, pady=(0, 6))

        ttk.Label(row_game, text="Installed Steam Game:", font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT, padx=(0, 6))
        preset_labels = [
            f"🕹️ {g['display_name']}  ({g['game_dir']})" for g in self.installed_games
        ]
        if not preset_labels:
            preset_labels = ["(No supported Steam game auto-detected — use Browse Game Folder / Add Files)"]

        self.preset_cb = ttk.Combobox(row_game, textvariable=self.preset_var, values=preset_labels, state="readonly", width=62)
        self.preset_cb.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        self.preset_cb.bind("<<ComboboxSelected>>", lambda _e: self._on_preset_selected())

        ttk.Button(row_game, text="📂 Browse Game Folder...", command=self._browse_source_folder).pack(side=tk.LEFT, padx=3)
        ttk.Button(row_game, text="➕ Add Archive / Texture File(s)...", command=self._browse_arc_files).pack(side=tk.LEFT, padx=3)
        ttk.Button(row_game, text="🔄 Rescan", style="Action.TButton", command=self.refresh_scan).pack(side=tk.LEFT, padx=(4, 0))

        row_filters = ttk.Frame(src_frame)
        row_filters.pack(fill=tk.X)

        ttk.Checkbutton(
            row_filters,
            text="📚 Smart Gallery / Character Grouping (Recommended)",
            variable=self.group_mode_var,
            command=self.refresh_scan,
        ).pack(side=tk.LEFT, padx=(0, 14))

        ttk.Checkbutton(
            row_filters,
            text="🎨 Artbooks, Galleries & Fighter Sprites Only (Hide UI / Stage / Misc Archives)",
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

        left_frame = ttk.LabelFrame(paned, text=" 2. Discovered Galleries, Artbooks & Sprite Containers ", padding="6")
        paned.add(left_frame, weight=3)

        sel_bar = ttk.Frame(left_frame)
        sel_bar.pack(fill=tk.X, pady=(0, 5))
        ttk.Button(sel_bar, text="☑ Select Galleries / Heroes", command=self.select_museum_only).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(sel_bar, text="☑ Select All", command=self.select_all).pack(side=tk.LEFT, padx=3)
        ttk.Button(sel_bar, text="☐ Deselect All", command=self.deselect_all).pack(side=tk.LEFT, padx=3)
        self.selection_summary_lbl = ttk.Label(sel_bar, text="0 selected", font=("Segoe UI", 9, "bold"))
        self.selection_summary_lbl.pack(side=tk.RIGHT, padx=4)

        cols = ("check", "title", "category", "images", "size")
        tree_wrap = ttk.Frame(left_frame)
        tree_wrap.pack(fill=tk.BOTH, expand=True)

        self.tree = ttk.Treeview(tree_wrap, columns=cols, show="headings", selectmode="extended")
        self.tree.heading("check", text="Rip")
        self.tree.heading("title", text="Gallery / Character / Container Name")
        self.tree.heading("category", text="Format / Category")
        self.tree.heading("images", text="Images")
        self.tree.heading("size", text="Size")

        self.tree.column("check", width=46, anchor=tk.CENTER, stretch=False)
        self.tree.column("title", width=315, anchor=tk.W)
        self.tree.column("category", width=155, anchor=tk.W)
        self.tree.column("images", width=78, anchor=tk.CENTER, stretch=False)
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

        prev_box = ttk.LabelFrame(right_frame, text=" Live HQ Artwork & Sprite Preview ", padding="6")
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
        ttk.Button(prev_actions, text="👾 Aseprite (PNG)", command=self._send_preview_to_aseprite).pack(side=tk.RIGHT, padx=(3, 0))
        ttk.Button(prev_actions, text="🎨 Photoshop (PNG)", command=self._send_preview_to_photoshop).pack(side=tk.RIGHT)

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

        if self.embedded:
            if self.app is not None and hasattr(self.app, "open_capcom_extractor"):
                ttk.Button(
                    btn_row,
                    text="↗ Pop Out Window",
                    command=lambda: self.app.open_capcom_extractor(popout=True),
                ).pack(side=tk.RIGHT)
        else:
            ttk.Button(btn_row, text="Close", command=self._on_close).pack(side=tk.RIGHT)

    # ==========================================================
    # SOURCE LOADING & SCANNING
    # ==========================================================

    def _on_preset_selected(self):
        idx = self.preset_cb.current()
        if 0 <= idx < len(self.installed_games):
            g = self.installed_games[idx]
            self.custom_arc_files = []
            # For hybrid games (like SHINOBI_AOV with ArtBookwithMiniSoundtrack + Unity data), scan game_dir!
            if g.get("engine") == "shinobi_hybrid":
                self.current_source_dir = g["game_dir"]
            else:
                self.current_source_dir = g["arc_dir"]
            self.current_game_key = g["key"]

            base_out = Path(self.out_dir_var.get().strip() or str(DEFAULT_CAPCOM_OUT_DIR))
            known_names = {sanitize_filename(x["display_name"]) for x in self.installed_games}
            if base_out.name in known_names:
                base_out = base_out.parent
            self.out_dir_var.set(str(base_out / sanitize_filename(g["display_name"])))
            self.refresh_scan()

    def _browse_source_folder(self):
        initial = str(self.current_source_dir) if (self.current_source_dir and self.current_source_dir.exists()) else str(DEFAULT_LIBRARY_ROOT)
        chosen = filedialog.askdirectory(parent=self.top, title="Select Any Game Folder or Asset Directory", initialdir=initial)
        if not chosen:
            return
        p = Path(chosen)
        arc_sub = p / "nativeDX11x64" / "arc" / "pc"
        bundle_sub = p / "Bundle"
        if arc_sub.exists():
            self.current_source_dir = arc_sub
        elif bundle_sub.exists() and any(bundle_sub.glob("*.mbundle")):
            self.current_source_dir = bundle_sub
        else:
            self.current_source_dir = p
        self.current_game_key = detect_game_key_from_path(p)
        self.custom_arc_files = []
        self.preset_var.set(f"📂 Custom Folder: {self.current_source_dir}")
        self.refresh_scan()

    def _browse_arc_files(self):
        initial = str(self.current_source_dir) if (self.current_source_dir and self.current_source_dir.exists()) else str(DEFAULT_LIBRARY_ROOT)
        files = filedialog.askopenfilenames(
            parent=self.top,
            title="Select Game Archive or Texture File(s)",
            initialdir=initial,
            filetypes=[
                ("Game Archives & Textures", "*.arc;*.tex;*.mbundle;*.memfs;*.membody;*.rtex;*.rani;*.rscn;*.bundle;*.unity3d;*.assets;*.dds;*.ktx;*.tga;*.emb;*.emz;*.pck;*.pak;*.pac;*.pie;*.wad;*.zip"),
                ("Capcom .ARC / .TEX", "*.arc;*.tex"),
                ("Blade Strangers (.MEMFS / .RTEX / .RSCN)", "*.memfs;*.membody;*.rtex;*.rani;*.rscn"),
                ("Digital Eclipse .MBUNDLE", "*.mbundle"),
                ("Unity .BUNDLE / .ASSETS", "*.bundle;*.unity3d;*.assets"),
                ("DirectX .DDS / KTX / TGA", "*.dds;*.ktx;*.tga"),
                ("Dimps #EMB / #EMZ", "*.emb;*.emz"),
                ("All Files (Signature Carving Supported)", "*.*"),
            ],
        )
        if not files:
            return
        self._load_dropped_or_custom_paths([Path(f) for f in files])

    def _on_files_dropped(self, paths: list[Path]):
        if self.is_extracting:
            return
        self._load_dropped_or_custom_paths([Path(p) for p in paths])

    def _load_dropped_or_custom_paths(self, paths: list[Path]):
        clean_paths = [Path(p) for p in paths if Path(p).exists()]
        if not clean_paths:
            return

        if len(clean_paths) == 1 and clean_paths[0].is_dir():
            p = clean_paths[0]
            arc_sub = p / "nativeDX11x64" / "arc" / "pc"
            bundle_sub = p / "Bundle"
            if arc_sub.exists():
                self.current_source_dir = arc_sub
            elif bundle_sub.exists() and any(bundle_sub.glob("*.mbundle")):
                self.current_source_dir = bundle_sub
            else:
                self.current_source_dir = p
            self.current_game_key = detect_game_key_from_path(p)
            self.custom_arc_files = []
            self.preset_var.set(f"📂 Folder: {self.current_source_dir}")
        else:
            self.custom_arc_files = clean_paths
            self.current_source_dir = clean_paths[0].parent if clean_paths[0].is_file() else clean_paths[0]
            self.current_game_key = detect_game_key_from_path(clean_paths[0])
            self.preset_var.set(f"📦 {len(clean_paths)} Custom File(s) / Folder(s) Loaded")
        self.refresh_scan()

    def refresh_scan(self):
        if self.is_extracting:
            return
        if self.custom_arc_files:
            sources = list(self.custom_arc_files)
            base_dir = self.current_source_dir
        elif self.current_source_dir and self.current_source_dir.exists():
            self.status_var.set(f"Scanning archives & textures in {self.current_source_dir}...")
            self.top.update_idletasks()
            sources = [self.current_source_dir]
            base_dir = self.current_source_dir
        else:
            return

        museum_only = self.museum_only_var.get()
        groups = build_universal_groups(
            sources,
            base_dir=base_dir,
            game_key=self.current_game_key,
            group_by_gallery=self.group_mode_var.get(),
            museum_only=museum_only,
        )

        if not groups and museum_only:
            self.museum_only_var.set(False)
            groups = build_universal_groups(
                sources,
                base_dir=base_dir,
                game_key=self.current_game_key,
                group_by_gallery=self.group_mode_var.get(),
                museum_only=False,
            )

        self.groups_data = groups
        # Pre-check museum/gallery groups by default (or all groups if none flagged)
        museum_ids = {g["id"] for g in groups if g.get("is_museum")}
        self.checked_ids = museum_ids if museum_ids else {g["id"] for g in groups}

        for item in self.tree.get_children():
            self.tree.delete(item)

        total_imgs = 0
        lazy_cnt = 0
        for g in groups:
            cnt = len(g["entries"])
            lazy_b = g.get("lazy_unity_bundles") or g.get("lazy_saizensen_rani") or g.get("lazy_saizensen_rscn")
            if cnt == 0 and lazy_b:
                lazy_cnt += len(lazy_b)
                img_disp = f"{len(lazy_b)} bundle(s)"
            else:
                total_imgs += cnt
                img_disp = f"{cnt:,}"

            self.tree.insert(
                "",
                tk.END,
                iid=g["id"],
                values=(
                    "[✓]" if g["id"] in self.checked_ids else "[ ]",
                    g["title"],
                    g["category"],
                    img_disp,
                    folder_to_pdf.format_size(g["total_bytes"]),
                ),
            )

        extra_lazy = f" + {lazy_cnt} Unity bundle(s)" if lazy_cnt else ""
        self.source_info_lbl.configure(text=f"{len(groups)} group(s) • {total_imgs:,} indexed images{extra_lazy}")
        if groups:
            self.status_var.set(f"Ready — Found {len(groups)} artwork/sprite group(s).")
        else:
            self.status_var.set("No supported textures or embedded images found in the selected source.")
        self._update_selection_summary()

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
        self.checked_ids = {g["id"] for g in self.groups_data if g.get("is_museum")}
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
        has_lazy = any(g.get("lazy_unity_bundles") for g in sel_groups)
        cnt_lbl = f"{img_cnt:,}+ images" if has_lazy else f"{img_cnt:,} images"
        self.selection_summary_lbl.configure(text=f"Selected: {len(sel_groups)} group(s) ({cnt_lbl})")
        if not self.is_extracting:
            self.extract_btn.configure(
                state=tk.NORMAL if sel_groups else tk.DISABLED,
                text=f"🚀 Rip Selected ({len(sel_groups)} Group{'s' if len(sel_groups) != 1 else ''} • {cnt_lbl})"
                if sel_groups else "🚀 Rip Selected Galleries",
            )

    def _on_tree_select(self, _event):
        sel = self.tree.selection()
        if sel:
            self._load_group_preview(sel[0])

    def _load_group_preview(self, group_id: str):
        g = next((x for x in self.groups_data if x["id"] == group_id), None)
        if not g:
            return
        if not g.get("entries") and g.get("lazy_unity_bundles"):
            self.prev_counter_lbl.configure(text=f"Indexing {g['title']}...")
            self.top.update_idletasks()
            _ensure_group_entries_resolved(g)
            if self.tree.exists(group_id):
                vals = list(self.tree.item(group_id, "values"))
                if len(vals) >= 4:
                    vals[3] = f"{len(g['entries']):,}"
                    self.tree.item(group_id, values=vals)
            self._update_selection_summary()

        if not g.get("entries"):
            self.preview_entries = []
            self.prev_counter_lbl.configure(text="No 2D textures in this bundle")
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
                text=f"Image {self.preview_idx + 1} / {len(self.preview_entries)}  •  {entry['name']}"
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
        png_path = dnd_helper.export_page_as_png(
            self.preview_pil,
            page_number=self.preview_idx + 1,
            book_title=entry["name"],
        )
        ok, msg = dnd_helper.open_images_in_aseprite([png_path])
        if ok:
            self._log(f"👾 Sent game artwork '{entry['name']}' (PNG) to Aseprite.")
        else:
            messagebox.showwarning("Aseprite Not Found", msg, parent=self.top)

    def _send_preview_to_photoshop(self):
        if self.preview_pil is None or not self.preview_entries:
            messagebox.showinfo("No Preview Loaded", "Click any gallery in the list first to preview an artwork.", parent=self.top)
            return
        entry = self.preview_entries[self.preview_idx]
        png_path = dnd_helper.export_page_as_png(
            self.preview_pil,
            page_number=self.preview_idx + 1,
            book_title=entry["name"],
        )
        ok, msg = dnd_helper.open_images_in_photoshop([png_path], book_title=entry["name"])
        if ok:
            self._log(f"🎨 Sent game artwork '{entry['name']}' (PNG) to Photoshop.")
        else:
            messagebox.showinfo("Photoshop PNG Export", msg, parent=self.top)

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

        combined_title = out_dir.name or "Game Gallery Artbook"
        if combined_title.lower() == "capcom gallery artbooks" and selected_groups:
            combined_title = selected_groups[0]["safe_name"]

        self.is_extracting = True
        self.cancel_event.clear()
        self.extract_btn.configure(state=tk.DISABLED)
        self.cancel_btn.configure(state=tk.NORMAL)
        self.progress_bar["value"] = 0
        self.pct_var.set("0%")

        self._log(f"🕹️ Starting Game Gallery Rip: {len(selected_groups)} group(s) -> '{out_dir}'")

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

        if self.app is not None and hasattr(self.app, "scan_books"):
            try:
                self.app.scan_books()
            except Exception:
                pass

        if res.get("cancelled"):
            self.status_var.set(f"Cancelled — Extracted {res['png_count']} image(s), {len(pdfs)} PDF(s) before stopping.")
            self._log(f"⏹ Game Gallery extraction cancelled ({res['png_count']} PNGs, {len(pdfs)} PDFs saved).")
            return

        self.progress_bar["value"] = 100
        self.pct_var.set("100%")
        summary = f"Done! Rip complete: {res['png_count']:,} HQ image(s) decoded, {len(pdfs)} PDF artbook(s) compiled."
        self.status_var.set(summary)
        self._log(f"✓ {summary} Saved to: {out_dir}")

        open_now = messagebox.askyesno(
            "Game Gallery Extraction Complete",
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
        self._log(f"[!] Game Gallery extraction failed: {err_msg}")
        messagebox.showerror("Extraction Error", f"Failed during game asset extraction:\n\n{err_msg}", parent=self.top)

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


# Alias for external callers
GameAssetExtractorWindow = CapcomArcExtractorWindow


def main():
    initial = [Path(a) for a in sys.argv[1:] if Path(a).exists()]
    win = CapcomArcExtractorWindow(parent_app=None, initial_paths=initial or None)
    win.top.mainloop()


if __name__ == "__main__":
    main()
