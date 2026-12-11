#!/usr/bin/env python3
"""
Universal Steam Library Asset Ripper (Music, Artwork & Spritesheets)
====================================================================
Pure-Python, strictly read-only extractor that discovers every installed game
in your Steam libraries (across all drives via libraryfolders.vdf & appmanifests)
and pulls:

  1. Music & Audio (OSTs, BGM, SFX):
     • Loose audio (.ogg, .wav, .mp3, .flac, .m4a, .aac, .opus, .wma, .aiff, .mid)
     • Capcom MT Framework .sngw & .arc embedded Ogg Vorbis / WAV audio
     • FMOD Sound Banks (.bank / .fsb — FSB5 header & stream extraction)
     • Wwise Sound Banks & Packs (.bnk BKHD/DIDX/DATA & .pck AKPK -> .wem)
     • CRIWARE Audio Containers (.awb AFS2 -> .hca / .adx / .wav)
     • Godot .pck, Ren'Py .rpa, .zip / .7z / .apk, .mbundle, .memfs audio
     • Universal Embedded Audio Carver (OggS, RIFF/WAVE, fLaC, ID3/MP3, MThd MIDI)
     • Steam Soundtrack DLC folders (steamapps/music)
     • Optional auto-transcode (.wem/.fsb/.hca/.adx -> .wav/.ogg/.mp3 via vgmstream-cli or ffmpeg)

  2. Artwork & Illustrations:
     • Steam Library Cache official artwork (Hero banners, Capsules, Logos, Headers)
     • Loose high-res images (.png, .jpg, .webp, .dds, .tga, .bmp, .tif)
     • All multi-engine decoders from capcom_arc_extractor.py:
       - Capcom MT Framework (.arc / .tex)
       - Digital Eclipse (.mbundle / custom bplist00)
       - Unity Engine (.bundle / .unity3d / .assets + .resS)
       - Studio Saizensen (.memfs / .rtex / .rani / .rscn)
       - DirectX .dds / .ktx / .tga, Dimps #EMB/#EMZ, Godot .pck, .zip/.7z
       - Universal PNG/JPEG/WEBP/DDS signature carver (Unreal .pak, GameMaker data.win, etc.)
     • Optional 1-click 300 DPI Artbook PDF compilation (--make-pdf)

  3. Spritesheets & Atlases:
     • Automatically separated from illustrations via path/name heuristics AND
       power-of-two / alpha-channel transparency analysis (character sheets,
       animation frames, tilesets, VFX/particles, UI atlases).

Key Guarantees:
  • Strictly Read-Only: never modifies, writes to, or locks Steam game files.
  • Memory-Safe: streams large archives in chunks and deduplicates via SHA-256.
"""

from __future__ import annotations

import os
import re
import sys
import json
import queue
import zlib
import time
import shutil
import struct
import string
import hashlib
import zipfile
import tempfile
import argparse
import threading
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from PIL import Image

# Disable decompression bomb limits for 4K-8K+ museum & digital artbook scans
Image.MAX_IMAGE_PIXELS = None

APP_DIR = Path(__file__).resolve().parent
DEFAULT_LIBRARY_ROOT = APP_DIR.parent if APP_DIR.parent.exists() else APP_DIR
DEFAULT_OUTPUT_ROOT = DEFAULT_LIBRARY_ROOT / "Steam Game Rips"

# Import companion studio modules cleanly
try:
    import capcom_arc_extractor as cae
except Exception:
    cae = None

try:
    import folder_to_pdf
except Exception:
    folder_to_pdf = None

try:
    import py7zr
except Exception:
    py7zr = None

# ---------------------------------------------------------------------------
# Constants & Extension Tables
# ---------------------------------------------------------------------------

LOOSE_AUDIO_EXTS = {
    ".ogg", ".oga", ".wav", ".mp3", ".flac", ".m4a", ".aac",
    ".opus", ".wma", ".xwma", ".aiff", ".aif", ".mid", ".midi", ".sngw",
    ".xwm", ".adx", ".hca", ".wem",
}

AUDIO_CONTAINER_EXTS = {
    ".bank", ".fsb", ".bnk", ".pck", ".awb", ".acb", ".resource",
    ".xwb", ".mbundle", ".bundle", ".unity3d",
    ".arc", ".zip", ".7z", ".apk", ".rpa", ".pak", ".win", ".dat", ".bin",
}

LOOSE_IMAGE_EXTS = {
    ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff", ".dds", ".tga",
}

SKIP_DIR_NAMES = {
    ".git", "__pycache__", "_commonredist", "directx", "vcredist", "dotnet",
    "redist", "mono", "monobleedingedge", "il2cpp_data", "managed",
    "steamworks shared", "easyanticheat", "battleye", "crashhandler",
}

# Path / filename hints for Music vs SFX
MUSIC_KEYWORDS = (
    "bgm", "music", "ost", "soundtrack", "song", "theme", "track", "stage",
    "title", "ending", "credits", "boss", "battle", "menu_bgm", "loop",
    "melody", "piano", "orchestra", "vocal", "opening", "intro", "outro",
    "chorus", "overworld", "dungeon", "town", "field", "victory", "fanfare",
)

SFX_KEYWORDS = (
    "sfx", "se_", "/se/", "\\se\\", "sound_effect", "voice", "vo_", "/vo/",
    "\\vo\\", "dialog", "dialogue", "footstep", "ui_click", "button", "cursor",
    "hit_", "impact", "punch", "kick", "slash", "explosion", "ambience",
    "ambient", "foll", "foley", "grunt", "shout", "announcer", "narrator",
)

# Path / filename hints for Spritesheets vs Artwork
SPRITE_KEYWORDS = (
    "sprite", "sheet", "atlas", "anim", "animation", "fighter", "char_",
    "character", "enemy", "minion", "npc", "tile", "tileset", "tilemap",
    "vfx", "fx_", "/fx/", "\\fx\\", "effect", "particle", "rani", "frame",
    "idle", "walk", "run", "jump", "attack", "hit", "pixel", "hud", "icon",
    "cursor", "font", "glyph", "bitmapfont", "ui_atlas", "spines", "spine",
    "skeleton", "rig", "parts", "bodyparts", "weapons", "items", "props",
)

STAGE_KEYWORDS = (
    "stage", "stages", "arena", "skybox", "parallax", "tilemap", "tileset",
    "rscn", "3d stage", "background", "backdrop", "bg_", "/bg/", "\\bg\\",
    "level_", "map_", "terrain", "ground", "floor", "battlefield", "dojo",
    "temple", "castle", "city_bg", "scenery", "environment", "env_",
)

ARTWORK_KEYWORDS = (
    "artbook", "artwork", "gallery", "museum", "concept", "illustration",
    "illust", "keyart", "key_art", "poster", "cover", "title_screen",
    "titlescreen", "loading", "wallpaper", "portrait", "bust", "cutin",
    "cut_in", "cutscene", "cg_", "/cg/", "\\cg\\", "ending", "story",
    "comic", "manga", "manual", "sketch", "pitch", "making", "flyer",
    "marquee", "cabinet", "boxart", "banner", "hero", "splash", "promo",
    "card", "tarot", "pinup", "versus", "vs_screen", "select_portrait",
)

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def sanitize_filename(name: str, max_len: int = 120) -> str:
    """Clean a string into a safe Windows filename/folder component."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", str(name)).strip(" .")
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        cleaned = "untitled"
    return cleaned[:max_len].rstrip(" .")


def format_size(num_bytes: int) -> str:
    """Human-readable file size."""
    val = float(max(0, num_bytes))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024.0 or unit == "TB":
            return f"{val:.1f} {unit}" if unit != "B" else f"{int(val)} B"
        val /= 1024.0
    return f"{num_bytes} B"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def unique_dest_path(dest_dir: Path, filename: str) -> Path:
    """Return a non-colliding path inside dest_dir."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    base = Path(filename).stem
    ext = Path(filename).suffix
    safe_base = sanitize_filename(base, max_len=100)
    cand = dest_dir / f"{safe_base}{ext}"
    idx = 2
    while cand.exists():
        cand = dest_dir / f"{safe_base}_{idx}{ext}"
        idx += 1
    return cand


def find_external_audio_tool(name: str) -> Path | None:
    """Locate optional audio conversion tools like vgmstream-cli or ffmpeg."""
    found = shutil.which(name)
    if found:
        return Path(found)
    if os.name == "nt":
        candidates = [
            APP_DIR / "tools" / "vgmstream" / f"{name}.exe",
            APP_DIR / "tools" / "ffmpeg" / "bin" / f"{name}.exe",
            APP_DIR / "tools" / f"{name}.exe",
            APP_DIR / f"{name}.exe",
            Path(r"C:\Program Files\ffmpeg\bin") / f"{name}.exe",
            Path(r"C:\ffmpeg\bin") / f"{name}.exe",
            Path(r"C:\Tools\vgmstream") / f"{name}.exe",
        ]
        for c in candidates:
            if c.is_file():
                return c
    return None


def find_fmodel_exe() -> Path | None:
    """Locate installed FModel.exe for Unreal Engine 4/5 (.pak / .ucas / .utoc) extraction."""
    candidates = [
        APP_DIR / "tools" / "FModel" / "FModel.exe",
        APP_DIR / "tools" / "FModel.exe",
        Path(r"C:\Tools\FModel\FModel.exe"),
    ]
    for c in candidates:
        if c.is_file():
            return c
    found = shutil.which("FModel")
    return Path(found) if found else None


# ---------------------------------------------------------------------------
# 1. Steam Library & Game Discovery
# ---------------------------------------------------------------------------

@dataclass
class SteamGame:
    app_id: str
    name: str
    install_dir: Path
    library_root: Path
    size_bytes: int = 0
    engines: list[str] = field(default_factory=list)
    soundtrack_dirs: list[Path] = field(default_factory=list)
    library_cache_files: list[Path] = field(default_factory=list)
    is_leftover: bool = False
    access_status: str = ""
    access_note: str = ""
    has_music_access: bool = False
    has_sprite_access: bool = False
    has_stage_access: bool = False

    @property
    def display_label(self) -> str:
        eng = ", ".join(self.engines[:3]) if self.engines else "Generic"
        aid = f"[{self.app_id}]" if self.app_id else "[Folder]"
        return f"{self.name} {aid} ({eng})"


def _find_steam_roots() -> list[Path]:
    """Discover the primary Steam installation root(s) and all Steam library roots."""
    roots: list[Path] = []
    primary_candidates: list[Path] = [
        Path(r"C:\Program Files (x86)\Steam"),
        Path(r"C:\Program Files\Steam"),
    ]

    if os.name == "nt":
        try:
            import winreg
            for hive, subkey, val_name in [
                (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
            ]:
                try:
                    with winreg.OpenKey(hive, subkey) as k:
                        val, _ = winreg.QueryValueEx(k, val_name)
                        if val:
                            primary_candidates.append(Path(val))
                except OSError:
                    pass
        except Exception:
            pass

    for pc in primary_candidates:
        if pc.exists() and pc.is_dir():
            roots.append(pc)

    # Parse libraryfolders.vdf from every primary candidate
    for sr in list(roots):
        for vdf_rel in (Path("steamapps") / "libraryfolders.vdf", Path("config") / "libraryfolders.vdf"):
            vdf = sr / vdf_rel
            try:
                if vdf.is_file():
                    txt = vdf.read_text(encoding="utf-8", errors="ignore")
                    for m in re.finditer(r'"path"\s+"([^"]+)"', txt):
                        raw_p = m.group(1).replace("\\\\", "\\")
                        p = Path(raw_p)
                        if p.exists() and p.is_dir():
                            roots.append(p)
            except Exception:
                pass

    # Also probe all mounted drives for SteamLibrary / Steam folders
    if os.name == "nt":
        for letter in string.ascii_uppercase:
            drive = Path(f"{letter}:\\")
            try:
                if drive.exists():
                    for sub in ("SteamLibrary", "Steam", r"Games\SteamLibrary", r"Program Files (x86)\Steam"):
                        cand = drive / sub
                        if cand.exists() and cand.is_dir():
                            roots.append(cand)
            except Exception:
                pass

    # Deduplicate case-insensitively while preserving order
    unique_roots: list[Path] = []
    seen: set[str] = set()
    for r in roots:
        try:
            key = str(r.resolve()).lower()
        except Exception:
            key = str(r).lower()
        if key not in seen:
            seen.add(key)
            unique_roots.append(r)
    return unique_roots


def _parse_acf_manifest(acf_path: Path) -> dict[str, str]:
    """Parse key/value pairs from a Steam appmanifest_<appid>.acf file."""
    out: dict[str, str] = {}
    try:
        txt = acf_path.read_text(encoding="utf-8", errors="ignore")
        for key in ("appid", "name", "installdir", "SizeOnDisk"):
            m = re.search(rf'"{key}"\s+"([^"]*)"', txt, flags=re.IGNORECASE)
            if m:
                out[key.lower()] = m.group(1)
    except Exception:
        pass
    return out


def detect_game_engines(game_dir: Path, max_depth: int = 3) -> list[str]:
    """Quickly fingerprint the game engine(s) and audio middleware in a game folder."""
    engines: list[str] = []
    seen: set[str] = set()

    def add(tag: str) -> None:
        if tag not in seen:
            seen.add(tag)
            engines.append(tag)

    try:
        base_parts = len(game_dir.parts)
        for root, dirs, files in os.walk(game_dir):
            root_p = Path(root)
            depth = len(root_p.parts) - base_parts
            dirs[:] = [d for d in dirs if d.lower() not in SKIP_DIR_NAMES]
            if depth > max_depth:
                dirs[:] = []
                continue

            for d in dirs:
                dl = d.lower()
                if dl.endswith("_data"):
                    add("Unity")
                elif dl == "renpy":
                    add("Ren'Py")
                elif dl == "engine" and (root_p / d / "Binaries").exists():
                    add("Unreal")

            for fn in files:
                fl = fn.lower()
                ext = Path(fl).suffix
                if fl == "unityplayer.dll" or ext in (".bundle", ".unity3d", ".assets"):
                    add("Unity")
                elif fl == "data.win":
                    add("GameMaker")
                elif ext == ".pck" and (fl.endswith(".pck") and "wwise" not in str(root_p).lower()):
                    # Distinguish Godot .pck vs Wwise .pck quickly via magic bytes
                    try:
                        with open(root_p / fn, "rb") as f:
                            magic = f.read(4)
                        if magic == b"GDPC":
                            add("Godot")
                        elif magic == b"AKPK":
                            add("Wwise")
                    except Exception:
                        pass
                elif ext == ".arc":
                    add("Capcom MT")
                elif ext == ".mbundle":
                    add("Digital Eclipse")
                elif ext == ".memfs":
                    add("Studio Saizensen")
                elif ext in (".ucas", ".utoc"):
                    add("Unreal IoStore (Encrypted)")
                elif ext == ".pak":
                    try:
                        with open(root_p / fn, "rb") as f:
                            magic = f.read(4)
                    except Exception:
                        magic = b""
                    if magic == b"KPKA":
                        add("Capcom RE Engine (.pak)")
                    elif magic == b"PK\x03\x04":
                        add("ZIP/PAK Archive")
                    elif "paks" in str(root_p).lower() or "content" in str(root_p).lower() or "Unreal" in seen:
                        add("Unreal/PAK")
                    else:
                        add("Proprietary (.pak)")
                elif ext == ".pk":
                    try:
                        with open(root_p / fn, "rb") as f:
                            magic = f.read(4)
                        if magic == b"SUPK":
                            add("SUPK Encrypted (.pk)")
                        else:
                            add("Proprietary (.pk)")
                    except Exception:
                        add("Proprietary (.pk)")
                elif ext == ".rpa":
                    add("Ren'Py")
                elif ext in (".bank", ".fsb", ".resource"):
                    add("FMOD")
                elif ext in (".bnk", ".wem"):
                    add("Wwise")
                elif ext in (".xwb", ".xwma"):
                    add("XACT Audio")
                elif ext in (".awb", ".acb"):
                    add("CRIWARE")
                elif ext in (".ogg", ".wav", ".mp3", ".flac", ".sngw"):
                    add("Loose Audio")
                elif ext in (".dds", ".tga", ".png"):
                    add("Loose Images")
                elif ext == "" and fl not in ("globalgamemanagers", "metadata"):
                    try:
                        with open(root_p / fn, "rb") as f:
                            magic = f.read(8)
                        if magic.startswith(b"\x89PNG\r\n\x1a\n"):
                            add("Extensionless PNGs")
                    except Exception:
                        pass
    except Exception:
        pass

    return engines


def _quick_folder_is_leftover(game_dir: Path) -> bool:
    """Return True if an un-manifested folder in steamapps/common is an uninstalled/empty leftover."""
    try:
        total_bytes = 0
        file_count = 0
        has_exe_or_asset = False
        for root, dirs, files in os.walk(game_dir):
            dirs[:] = [d for d in dirs if d.lower() not in SKIP_DIR_NAMES]
            for fn in files:
                file_count += 1
                fp = Path(root) / fn
                ext = fp.suffix.lower()
                if ext in (".exe", ".arc", ".mbundle", ".bundle", ".assets", ".pck", ".pak", ".pk", ".memfs", ".ogg", ".wav", ".mp3", ".sngw", ".wem", ".png"):
                    has_exe_or_asset = True
                try:
                    total_bytes += fp.stat().st_size
                except OSError:
                    pass
                if total_bytes > 5_000_000 and has_exe_or_asset:
                    return False
                if file_count > 400:
                    return not has_exe_or_asset
        return (file_count == 0) or (not has_exe_or_asset and total_bytes < 5_000_000)
    except Exception:
        return True


def analyze_game_access(game: SteamGame) -> None:
    """
    Populate human-readable access diagnostics on a SteamGame explaining
    which asset types (Music, Artwork, Sprites, Stages) are directly accessible
    and why any game is locked/encrypted or uninstalled.
    """
    eng = set(game.engines)

    if game.is_leftover:
        game.has_music_access = False
        game.has_sprite_access = False
        game.has_stage_access = False
        game.access_status = "📁 Leftover Folder"
        game.access_note = (
            "No Steam appmanifest found and folder has no game binaries/assets "
            "(likely uninstalled on Steam with leftover config/save files)."
        )
        return

    music_engines = {
        "Loose Audio", "FMOD", "Wwise", "CRIWARE", "XACT Audio",
        "Capcom MT", "Digital Eclipse", "Studio Saizensen", "Godot", "Ren'Py", "Unity",
    }
    sprite_engines = {
        "Capcom MT", "Digital Eclipse", "Studio Saizensen", "Unity",
        "Godot", "Ren'Py", "Loose Images", "Extensionless PNGs", "GameMaker",
    }

    has_music = bool(eng & music_engines) or bool(game.soundtrack_dirs)
    has_sprites = bool(eng & sprite_engines)
    has_stages = has_sprites

    encrypted_tags = [e for e in game.engines if "Encrypted" in e or "Proprietary" in e or "RE Engine" in e]
    is_ue_only = ("Unreal" in eng or "Unreal/PAK" in eng) and not (has_music or has_sprites)

    game.has_music_access = has_music
    game.has_sprite_access = has_sprites
    game.has_stage_access = has_stages

    if encrypted_tags and not has_music and not has_sprites:
        tag_str = ", ".join(encrypted_tags)
        if "RE Engine" in tag_str:
            game.access_status = "🔒 RE Engine (.pak)"
            game.access_note = (
                "Capcom RE Engine KPKA archive (.pak). Not compatible with FModel (Unreal-only); "
                "requires RE Engine tools (REE.PAK / REtool) + filename list. Steam Library Artwork is still accessible."
            )
        elif "SUPK" in tag_str:
            game.access_status = "🔒 Encrypted (Steam Art Only)"
            game.access_note = (
                "Packed inside encrypted 3goo SUPK archive (.pk). Not compatible with FModel (Unreal-only). "
                "Raw music & sprites require the SUPK key or GPU capture (RenderDoc); Steam Library Artwork is still accessible."
            )
        elif "IoStore" in tag_str:
            game.access_status = "🔒 Encrypted (Steam Art Only)"
            game.access_note = (
                "Unreal Engine 4/5 IoStore (.ucas/.utoc) encrypted archive. Open in FModel (point to Content\\Paks) "
                "with the game's AES key; Steam Library Artwork is still accessible."
            )
        else:
            game.access_status = "🔒 Encrypted (Steam Art Only)"
            game.access_note = (
                f"Proprietary/encrypted container ({tag_str}). Not compatible with FModel (Unreal-only). "
                "Direct music/sprite access is locked; Steam Library Artwork is still accessible."
            )
    elif is_ue_only:
        game.access_status = "🔒 Unreal PAK (AES/Cooked)"
        game.access_note = (
            "Unreal Engine cooked/encrypted .pak archive. Standard ripper can pull Steam Library Art "
            "and carve any unencrypted streams, but cooked UE4/UE5 assets usually require an AES key."
        )
    elif has_music and has_sprites:
        game.access_status = "✅ Full (Music + Sprites + Stages)"
        game.access_note = (
            f"Direct read access via {', '.join(game.engines[:4])}. "
            "Supports Music/OST extraction, Artwork, Stages, and Sequenced Move Sprite Sheets."
        )
    elif has_music:
        game.access_status = "🎵 Music + Steam Art"
        game.access_note = (
            f"Audio accessible ({', '.join(game.engines[:3])}). "
            "Sprites/textures are in a custom/binary format; Steam Library Artwork is also available."
        )
    elif has_sprites:
        game.access_status = "🖼️ Art + Sprites (No Audio Bank)"
        game.access_note = (
            f"Visual assets accessible ({', '.join(game.engines[:3])}), "
            "but no standard loose/bank audio files were detected (audio may be in a custom .bin or video)."
        )
    else:
        game.access_status = "⚠️ Custom Format (Carver / Art)"
        game.access_note = (
            "Custom proprietary binary format (.bin/.dat/.grc). Ripper will pull Steam Library Art "
            "and run the universal PNG/OGG/WAV signature carver."
        )


def _find_library_cache_art(steam_roots: list[Path], app_id: str) -> list[Path]:
    """Locate official Steam library cache art (hero, logo, capsule, header) for an AppID."""
    if not app_id:
        return []
    found: list[Path] = []
    seen: set[str] = set()
    for sr in steam_roots:
        cache_dir = sr / "appcache" / "librarycache"
        if not cache_dir.is_dir():
            continue
        # Modern Steam stores per-appid subfolders OR flat <appid>_*.jpg/png files
        candidates: list[Path] = []
        sub = cache_dir / app_id
        if sub.is_dir():
            for p in sub.rglob("*"):
                if p.is_file() and p.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}:
                    candidates.append(p)
        for p in cache_dir.glob(f"{app_id}_*"):
            if p.is_file() and p.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}:
                candidates.append(p)
        for p in candidates:
            key = p.name.lower()
            if key not in seen:
                seen.add(key)
                found.append(p)
    return found


def discover_all_steam_games(include_engine_scan: bool = True) -> list[SteamGame]:
    """
    Discover ALL installed Steam games across every Steam library on the PC,
    matching Steam Soundtrack DLCs and Steam Library Cache artwork.
    """
    steam_roots = _find_steam_roots()
    games: list[SteamGame] = []
    seen_dirs: set[str] = set()

    # Collect all steamapps/music folders for soundtrack matching
    music_dirs: list[Path] = []
    for sr in steam_roots:
        mdir = sr / "steamapps" / "music"
        if mdir.is_dir():
            for child in mdir.iterdir():
                if child.is_dir():
                    music_dirs.append(child)

    # 1. Read appmanifest_*.acf files (gives official name, AppID, exact installdir, size)
    for sr in steam_roots:
        steamapps = sr / "steamapps"
        common = steamapps / "common"
        if not steamapps.is_dir():
            continue

        for acf in sorted(steamapps.glob("appmanifest_*.acf")):
            info = _parse_acf_manifest(acf)
            inst_name = info.get("installdir", "").strip()
            if not inst_name:
                continue
            install_dir = common / inst_name
            if not install_dir.is_dir():
                continue

            # Skip Steamworks / Proton / Runtime redistributables
            app_name = info.get("name", inst_name).strip() or inst_name
            low_name = app_name.lower()
            if any(skip in low_name for skip in ("steamworks common redistributables", "proton ", "steam linux runtime")):
                continue

            try:
                norm = str(install_dir.resolve()).lower()
            except Exception:
                norm = str(install_dir).lower()
            if norm in seen_dirs:
                continue
            seen_dirs.add(norm)

            app_id = info.get("appid", "").strip()
            try:
                size_bytes = int(info.get("sizeondisk", "0") or 0)
            except ValueError:
                size_bytes = 0

            # Match any Steam Soundtrack DLC in steamapps/music
            matched_music = [
                md for md in music_dirs
                if app_name.lower()[:12] in md.name.lower() or inst_name.lower()[:12] in md.name.lower()
            ]
            cache_art = _find_library_cache_art(steam_roots, app_id)
            engines = detect_game_engines(install_dir) if include_engine_scan else []

            g_obj = SteamGame(
                app_id=app_id,
                name=app_name,
                install_dir=install_dir,
                library_root=sr,
                size_bytes=size_bytes,
                engines=engines,
                soundtrack_dirs=matched_music,
                library_cache_files=cache_art,
                is_leftover=False,
            )
            if include_engine_scan:
                analyze_game_access(g_obj)
            games.append(g_obj)

        # 2. Catch any un-manifested game folders in steamapps/common
        if common.is_dir():
            for child in sorted(common.iterdir(), key=lambda p: p.name.lower()):
                if not child.is_dir():
                    continue
                if child.name.lower() in SKIP_DIR_NAMES or "steamworks" in child.name.lower():
                    continue
                try:
                    norm = str(child.resolve()).lower()
                except Exception:
                    norm = str(child).lower()
                if norm in seen_dirs:
                    continue
                seen_dirs.add(norm)
                leftover = _quick_folder_is_leftover(child)
                engines = [] if leftover else (detect_game_engines(child) if include_engine_scan else [])
                g_obj = SteamGame(
                    app_id="",
                    name=child.name,
                    install_dir=child,
                    library_root=sr,
                    size_bytes=0,
                    engines=engines,
                    is_leftover=leftover,
                )
                if include_engine_scan:
                    analyze_game_access(g_obj)
                games.append(g_obj)

    games.sort(key=lambda g: g.name.lower())
    return games


# ---------------------------------------------------------------------------
# 2. Pure-Python Audio Container Parsers (FMOD FSB5, Wwise BNK/PCK, CRI AWB,
#    Capcom ARC/SNGW, Godot PCK, Ren'Py RPA, ZIP/7Z, Signature Carver)
# ---------------------------------------------------------------------------

def is_likely_music(rel_path: str, size_bytes: int, ext: str) -> bool:
    """
    Classify whether an audio file is likely Music/BGM/OST vs short SFX/Voice.
    """
    low = rel_path.lower().replace("\\", "/")
    if any(k in low for k in MUSIC_KEYWORDS):
        return True
    if any(k in low for k in SFX_KEYWORDS):
        return False
    # MIDI is almost always music
    if ext.lower() in {".mid", ".midi"}:
        return True
    # Size heuristic: compressed audio > 450 KB or uncompressed WAV > 1.8 MB is usually music/BGM
    if ext.lower() in {".wav", ".aiff", ".aif"}:
        return size_bytes >= 1_800_000
    return size_bytes >= 450_000


def _detect_audio_ext(header: bytes, fallback: str = ".bin") -> str:
    """Inspect magic bytes to identify the true playable audio extension."""
    if header.startswith(b"OggS"):
        return ".ogg"
    if len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WAVE":
        return ".wav"
    if header.startswith(b"fLaC"):
        return ".flac"
    if header.startswith(b"ID3") or (len(header) >= 2 and header[0] == 0xFF and (header[1] & 0xE0) == 0xE0):
        return ".mp3"
    if header.startswith(b"MThd"):
        return ".mid"
    if header.startswith(b"FORM") and len(header) >= 12 and header[8:12] in (b"AIFF", b"AIFC"):
        return ".aiff"
    if header.startswith(b"FSB5"):
        return ".fsb"
    if header.startswith(b"HCA\x00") or (len(header) >= 4 and (header[0] & 0x7F) == ord("H") and (header[1] & 0x7F) == ord("C") and (header[2] & 0x7F) == ord("A")):
        return ".hca"
    if len(header) >= 2 and header[:2] == b"\x80\x00":
        return ".adx"
    return fallback


def _build_wav_header(pcm_bytes: bytes, sample_rate: int, channels: int, bits_per_sample: int) -> bytes:
    """Wrap raw PCM bytes in a standard RIFF WAVE header."""
    byte_rate = sample_rate * channels * (bits_per_sample // 8)
    block_align = channels * (bits_per_sample // 8)
    data_size = len(pcm_bytes)
    riff_size = 36 + data_size
    return struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF", riff_size, b"WAVE",
        b"fmt ", 16, 1, channels, sample_rate, byte_rate, block_align, bits_per_sample,
        b"data", data_size,
    ) + pcm_bytes


# FSB5 sample rate lookup table (FMOD 5 spec)
_FSB5_FREQ_TABLE = {
    1: 8000, 2: 11000, 3: 11025, 4: 16000, 5: 22050,
    6: 24000, 7: 32000, 8: 44100, 9: 48000,
}

# FSB5 codec modes
_FSB5_MODE_NAMES = {
    1: "pcm8", 2: "pcm16", 3: "pcm24", 4: "pcm32", 5: "pcmfloat",
    6: "gcadpcm", 7: "imaadpcm", 8: "vag", 9: "hevag", 10: "xma",
    11: "mpeg", 12: "celt", 13: "at9", 14: "xwma", 15: "vorbis",
    16: "fadpcm", 17: "opus",
}


def extract_fsb5_streams(fsb_bytes: bytes, source_stem: str) -> list[tuple[str, bytes]]:
    """
    Parse an FSB5 sound bank (or embedded FSB5 block inside a .bank / .resource)
    and return list of (filename, audio_bytes).
    Directly outputs playable .mp3 for MPEG and .wav for PCM16/PCM8; for Vorbis/Opus/FADPCM
    outputs clean standalone .fsb banks (or raw chunks) ready for vgmstream-cli/ffmpeg.
    """
    results: list[tuple[str, bytes]] = []
    if len(fsb_bytes) < 60 or not fsb_bytes.startswith(b"FSB5"):
        return results

    try:
        version, num_samples, shdr_size, name_size, data_size, mode = struct.unpack_from("<IIIIII", fsb_bytes, 4)
        header_len = 60 if version >= 1 else 64
        if num_samples == 0 or num_samples > 100_000:
            return results
        if header_len + shdr_size + name_size > len(fsb_bytes):
            return results

        # Parse sample headers
        shdr_pos = header_len
        shdr_end = header_len + shdr_size
        samples: list[dict] = []

        for idx in range(num_samples):
            if shdr_pos + 8 > shdr_end:
                break
            raw_meta = struct.unpack_from("<Q", fsb_bytes, shdr_pos)[0]
            shdr_pos += 8

            has_next = bool(raw_meta & 1)
            freq_idx = (raw_meta >> 1) & 0xF
            channels = 2 if ((raw_meta >> 5) & 1) else 1
            data_offset = ((raw_meta >> 7) & 0x07FFFFFF) * 16
            sample_count = (raw_meta >> 34) & 0x3FFFFFFF
            freq = _FSB5_FREQ_TABLE.get(freq_idx, 44100)

            while has_next and shdr_pos + 4 <= shdr_end:
                chunk_hdr = struct.unpack_from("<I", fsb_bytes, shdr_pos)[0]
                shdr_pos += 4
                has_next = bool(chunk_hdr & 1)
                chunk_len = (chunk_hdr >> 1) & 0xFFFFFF
                chunk_type = (chunk_hdr >> 25) & 0x7F
                if chunk_type == 1 and chunk_len >= 1 and shdr_pos + 1 <= shdr_end:
                    channels = fsb_bytes[shdr_pos]
                elif chunk_type == 2 and chunk_len >= 4 and shdr_pos + 4 <= shdr_end:
                    freq = struct.unpack_from("<I", fsb_bytes, shdr_pos)[0]
                shdr_pos += chunk_len

            samples.append({
                "index": idx,
                "offset": data_offset,
                "freq": freq,
                "channels": max(1, channels),
                "sample_count": sample_count,
            })

        # Parse optional name table
        names: list[str] = []
        name_base = header_len + shdr_size
        if name_size >= num_samples * 4:
            for i in range(len(samples)):
                rel_off = struct.unpack_from("<I", fsb_bytes, name_base + i * 4)[0]
                abs_off = name_base + rel_off
                if abs_off < name_base + name_size:
                    end_z = fsb_bytes.find(b"\x00", abs_off, name_base + name_size)
                    if end_z == -1:
                        end_z = name_base + name_size
                    nm = fsb_bytes[abs_off:end_z].decode("utf-8", errors="ignore").strip()
                    names.append(nm or f"{source_stem}_{i:03d}")
                else:
                    names.append(f"{source_stem}_{i:03d}")
        else:
            names = [f"{source_stem}_{i:03d}" for i in range(len(samples))]

        data_base = header_len + shdr_size + name_size
        data_end = min(len(fsb_bytes), data_base + data_size)

        # If mode is directly playable (MPEG or PCM), extract every individual track cleanly
        if mode in (1, 2, 11):
            for i, s in enumerate(samples):
                start = data_base + s["offset"]
                end = (data_base + samples[i + 1]["offset"]) if (i + 1 < len(samples)) else data_end
                if start >= data_end or end <= start:
                    continue
                payload = fsb_bytes[start:end]
                nm = sanitize_filename(names[i])
                if mode == 11:  # MPEG / MP3
                    results.append((f"{nm}.mp3", payload))
                elif mode == 2:  # PCM16
                    results.append((f"{nm}.wav", _build_wav_header(payload, s["freq"], s["channels"], 16)))
                elif mode == 1:  # PCM8
                    results.append((f"{nm}.wav", _build_wav_header(payload, s["freq"], s["channels"], 8)))
        else:
            # Vorbis / Opus / FADPCM / ADPCM — preserve valid FSB5 container for vgmstream-cli/ffmpeg
            total_fsb_len = min(len(fsb_bytes), data_base + data_size)
            first_name = sanitize_filename(names[0]) if names else sanitize_filename(source_stem)
            mode_tag = _FSB5_MODE_NAMES.get(mode, f"m{mode}")
            results.append((f"{first_name}_{mode_tag}.fsb", fsb_bytes[:total_fsb_len]))
    except Exception:
        pass

    return results


def scan_fmod_bank(file_path: Path) -> list[tuple[str, bytes]]:
    """Find and extract all FSB5 sub-banks inside an FMOD .bank, .fsb, or Unity .resource file."""
    results: list[tuple[str, bytes]] = []
    try:
        file_size = file_path.stat().st_size
        if file_size < 60 or file_size > 1_500_000_000:
            return results
        data = file_path.read_bytes()
        pos = 0
        idx = 0
        while True:
            hit = data.find(b"FSB5", pos)
            if hit == -1 or hit + 60 > len(data):
                break
            version, num_samples, shdr_size, name_size, data_size, _mode = struct.unpack_from("<IIIIII", data, hit + 4)
            header_len = 60 if version >= 1 else 64
            total_len = header_len + shdr_size + name_size + data_size
            if 0 < num_samples < 100_000 and total_len > 60 and hit + total_len <= len(data) + 64:
                sub = data[hit : min(len(data), hit + total_len)]
                stem = f"{file_path.stem}_{idx:02d}" if idx > 0 else file_path.stem
                results.extend(extract_fsb5_streams(sub, stem))
                idx += 1
                pos = hit + max(60, total_len)
            else:
                pos = hit + 4
    except Exception:
        pass
    return results


def scan_wwise_bnk(bnk_path: Path) -> list[tuple[str, bytes]]:
    """Pure-Python Wwise .bnk (BKHD / DIDX / DATA) extractor -> .wem audio streams."""
    results: list[tuple[str, bytes]] = []
    try:
        with open(bnk_path, "rb") as f:
            head = f.read(4)
            if head != b"BKHD":
                return results
            f.seek(0)
            file_size = bnk_path.stat().st_size
            didx_entries: list[tuple[int, int, int]] = []
            data_chunk_offset = -1

            while f.tell() + 8 <= file_size:
                tag = f.read(4)
                if len(tag) < 4:
                    break
                chunk_size = struct.unpack("<I", f.read(4))[0]
                chunk_start = f.tell()
                if tag == b"DIDX":
                    count = chunk_size // 12
                    for _ in range(count):
                        wem_id, offset, length = struct.unpack("<III", f.read(12))
                        didx_entries.append((wem_id, offset, length))
                elif tag == b"DATA":
                    data_chunk_offset = chunk_start
                f.seek(chunk_start + chunk_size)

            if data_chunk_offset >= 0 and didx_entries:
                for wem_id, rel_off, length in didx_entries:
                    if length <= 0 or length > 250_000_000:
                        continue
                    f.seek(data_chunk_offset + rel_off)
                    payload = f.read(length)
                    if payload:
                        ext = _detect_audio_ext(payload[:16], fallback=".wem")
                        # Wwise WEM starts with RIFF....WAVE too, keep .wem if codec isn't standard PCM
                        if ext == ".wav" and len(payload) >= 22:
                            fmt_tag = struct.unpack_from("<H", payload, 20)[0]
                            if fmt_tag not in (1, 3):  # Not PCM / IEEE Float -> Wwise Vorbis/Opus/ADPCM
                                ext = ".wem"
                        results.append((f"{bnk_path.stem}_{wem_id}{ext}", payload))
    except Exception:
        pass
    return results


def scan_wwise_pck(pck_path: Path) -> list[tuple[str, bytes]]:
    """Pure-Python Wwise .pck (AKPK) extractor -> .wem audio streams."""
    results: list[tuple[str, bytes]] = []
    try:
        with open(pck_path, "rb") as f:
            magic = f.read(4)
            if magic != b"AKPK":
                return results
            header_size, version, lang_size, bnk_size, sfx_size = struct.unpack("<IIIII", f.read(20))
            endian = "<" if version == 1 else ">"
            if endian == ">":
                f.seek(4)
                header_size, version, lang_size, bnk_size, sfx_size = struct.unpack(">IIIII", f.read(20))

            # Skip language map + bank table -> jump to SFX/WEM table
            f.seek(24 + lang_size + bnk_size)
            if sfx_size >= 4:
                num_files = struct.unpack(f"{endian}I", f.read(4))[0]
                entries: list[tuple[int, int, int]] = []
                for _ in range(min(num_files, 100_000)):
                    file_id, block_size, file_size, start_block, _lang_id = struct.unpack(f"{endian}IIIII", f.read(20))
                    entries.append((file_id, start_block * block_size, file_size))
                for file_id, abs_off, length in entries:
                    if length <= 0 or length > 250_000_000:
                        continue
                    f.seek(abs_off)
                    payload = f.read(length)
                    if payload:
                        ext = ".wem"
                        if len(payload) >= 22 and payload[:4] == b"RIFF" and payload[8:12] == b"WAVE":
                            fmt_tag = struct.unpack_from("<H", payload, 20)[0]
                            if fmt_tag in (1, 3):
                                ext = ".wav"
                        results.append((f"{pck_path.stem}_{file_id}{ext}", payload))
    except Exception:
        pass
    return results


def scan_criware_awb(awb_path: Path) -> list[tuple[str, bytes]]:
    """Pure-Python CRIWARE AFS2 (.awb) extractor -> .hca / .adx / .wav streams."""
    results: list[tuple[str, bytes]] = []
    try:
        with open(awb_path, "rb") as f:
            if f.read(4) != b"AFS2":
                return results
            version = f.read(1)[0]
            offset_size = f.read(1)[0]
            id_size = f.read(1)[0]
            _unk = f.read(1)[0]
            file_count, alignment, _subkey = struct.unpack("<IHH", f.read(8))
            if file_count == 0 or file_count > 50_000 or offset_size not in (2, 4):
                return results

            id_fmt = "<H" if id_size == 2 else "<I"
            off_fmt = "<H" if offset_size == 2 else "<I"
            ids = [struct.unpack(id_fmt, f.read(id_size))[0] for _ in range(file_count)]
            offsets = [struct.unpack(off_fmt, f.read(offset_size))[0] for _ in range(file_count + 1)]

            align = max(1, alignment)
            for i in range(file_count):
                raw_start = offsets[i]
                aligned_start = ((raw_start + align - 1) // align) * align
                end = offsets[i + 1]
                length = end - aligned_start
                if length <= 0 or length > 250_000_000:
                    continue
                f.seek(aligned_start)
                payload = f.read(length)
                if payload:
                    ext = _detect_audio_ext(payload[:16], fallback=".hca")
                    results.append((f"{awb_path.stem}_{ids[i]:04d}{ext}", payload))
    except Exception:
        pass
    return results


def scan_capcom_arc_audio(arc_path: Path) -> list[tuple[str, bytes]]:
    """Extract embedded Ogg Vorbis (.sngw) and WAV audio from Capcom MT Framework .arc archives."""
    results: list[tuple[str, bytes]] = []
    try:
        with open(arc_path, "rb") as f:
            hdr = f.read(8)
            if len(hdr) < 8 or hdr[:4] != b"ARC\x00":
                return results
            version, count = struct.unpack("<HH", hdr[4:8])
            if count == 0 or count > 50_000:
                return results

            entry_size = 80 if version >= 7 else 76
            raw_table = f.read(count * entry_size)
            for i in range(count):
                off = i * entry_size
                rec = raw_table[off : off + entry_size]
                if len(rec) < 80:
                    continue
                raw_name = rec[:64].split(b"\x00", 1)[0].decode("ascii", errors="ignore").strip()
                _type_hash, comp_size, uncomp_flags, data_offset = struct.unpack_from("<IIII", rec, 64)
                uncomp_size = uncomp_flags & 0x1FFFFFFF
                if comp_size == 0 or comp_size > 200_000_000 or uncomp_size > 200_000_000:
                    continue

                # Quick filter: only decompress likely audio entries or check small prefix
                low_nm = raw_name.lower()
                audio_hint = any(k in low_nm for k in ("sound", "bgm", "se", "sngw", "music", "voice", "stream", "audio"))
                if not audio_hint:
                    continue

                f.seek(data_offset)
                comp_data = f.read(comp_size)
                try:
                    raw = zlib.decompress(comp_data)
                except Exception:
                    raw = comp_data

                if raw.startswith(b"OggS") or (len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WAVE"):
                    ext = ".ogg" if raw.startswith(b"OggS") else ".wav"
                    clean_nm = sanitize_filename(Path(raw_name).name or f"{arc_path.stem}_{i:03d}")
                    results.append((f"{clean_nm}{ext}", raw))
    except Exception:
        pass
    return results


def scan_godot_pck_audio(pck_path: Path) -> list[tuple[str, bytes]]:
    """Extract embedded audio files directly from a Godot Engine .pck (GDPC) archive."""
    results: list[tuple[str, bytes]] = []
    try:
        with open(pck_path, "rb") as f:
            if f.read(4) != b"GDPC":
                return results
            fmt_ver, _maj, _min, _pat = struct.unpack("<IIII", f.read(16))
            flags = 0
            file_base = 0
            if fmt_ver >= 2:
                flags, file_base = struct.unpack("<IQ", f.read(12))
                f.seek(16 * 4, os.SEEK_CUR)
            else:
                f.seek(16 * 4, os.SEEK_CUR)
            file_count = struct.unpack("<I", f.read(4))[0]
            if file_count > 200_000:
                return results

            entries: list[tuple[str, int, int]] = []
            for _ in range(file_count):
                path_len = struct.unpack("<I", f.read(4))[0]
                rel_path = f.read(path_len).rstrip(b"\x00").decode("utf-8", errors="ignore")
                offset, size = struct.unpack("<QQ", f.read(16))
                f.seek(16, os.SEEK_CUR)  # MD5
                if fmt_ver >= 2:
                    f.seek(4, os.SEEK_CUR)  # flags
                ext = Path(rel_path).suffix.lower()
                if ext in LOOSE_AUDIO_EXTS and 0 < size < 250_000_000:
                    entries.append((rel_path, file_base + offset, size))

            for rel_path, abs_off, size in entries:
                f.seek(abs_off)
                payload = f.read(size)
                if payload:
                    results.append((rel_path, payload))
    except Exception:
        pass
    return results


def scan_renpy_rpa_assets(rpa_path: Path) -> tuple[list[tuple[str, bytes]], list[tuple[str, bytes]]]:
    """
    Pure-Python Ren'Py RPA-3.0 / RPA-2.0 archive reader.
    Returns (audio_items, image_items) as lists of (rel_path, raw_bytes).
    """
    audio_items: list[tuple[str, bytes]] = []
    image_items: list[tuple[str, bytes]] = []
    try:
        import pickle
        with open(rpa_path, "rb") as f:
            first_line = f.readline().decode("ascii", errors="ignore").strip()
            if first_line.startswith("RPA-3.0 "):
                parts = first_line.split()
                index_off = int(parts[1], 16)
                key = int(parts[2], 16)
            elif first_line.startswith("RPA-2.0 "):
                parts = first_line.split()
                index_off = int(parts[1], 16)
                key = 0
            else:
                return audio_items, image_items

            f.seek(index_off)
            raw_idx = zlib.decompress(f.read())
            index = pickle.loads(raw_idx)

            for rel_path, entries in index.items():
                ext = Path(rel_path).suffix.lower()
                is_aud = ext in LOOSE_AUDIO_EXTS
                is_img = ext in LOOSE_IMAGE_EXTS
                if not (is_aud or is_img):
                    continue
                if not entries:
                    continue
                rec = entries[0]
                offset = rec[0] ^ key
                length = rec[1] ^ key
                prefix = rec[2] if len(rec) >= 3 else b""
                if isinstance(prefix, str):
                    prefix = prefix.encode("latin-1")
                if length <= 0 or length > 200_000_000:
                    continue
                f.seek(offset)
                payload = prefix + f.read(length - len(prefix))
                if is_aud:
                    audio_items.append((rel_path, payload))
                else:
                    image_items.append((rel_path, payload))
    except Exception:
        pass
    return audio_items, image_items


def carve_embedded_audio(file_path: Path, max_scan_mb: int = 512) -> list[tuple[str, bytes]]:
    """
    Universal signature carver for embedded Ogg Vorbis/Opus (OggS), RIFF WAVE,
    FLAC, and MIDI streams inside unknown game archives (.pak, .dat, .bin, .win, .resource).
    """
    results: list[tuple[str, bytes]] = []
    try:
        file_size = file_path.stat().st_size
        if file_size < 128 or file_size > max_scan_mb * 1024 * 1024:
            return results
        data = file_path.read_bytes()
        n = len(data)
        found_idx = 0

        # 1. Carve RIFF....WAVE (exact length from RIFF header)
        pos = 0
        while pos < n - 44:
            hit = data.find(b"RIFF", pos)
            if hit == -1 or hit + 12 > n:
                break
            if data[hit + 8 : hit + 12] == b"WAVE":
                riff_len = struct.unpack_from("<I", data, hit + 4)[0]
                total = riff_len + 8
                if 64 <= total <= 150_000_000 and hit + total <= n:
                    payload = data[hit : hit + total]
                    ext = ".wav"
                    if len(payload) >= 22:
                        fmt_tag = struct.unpack_from("<H", payload, 20)[0]
                        if fmt_tag not in (1, 3):
                            ext = ".wem"
                    results.append((f"{file_path.stem}_wav_{found_idx:03d}{ext}", payload))
                    found_idx += 1
                    pos = hit + total
                    continue
            pos = hit + 4

        # 2. Carve OggS streams (follow Ogg page framing until EOS flag 0x04)
        pos = 0
        while pos < n - 64:
            hit = data.find(b"OggS\x00\x02", pos)  # BOS (Beginning of Stream) flag 0x02
            if hit == -1:
                break
            cur = hit
            eos_found = False
            pages = 0
            while cur + 27 <= n and data[cur : cur + 4] == b"OggS" and pages < 50_000:
                header_type = data[cur + 5]
                num_segs = data[cur + 26]
                if cur + 27 + num_segs > n:
                    break
                seg_sum = sum(data[cur + 27 : cur + 27 + num_segs])
                cur += 27 + num_segs + seg_sum
                pages += 1
                if header_type & 0x04:  # EOS (End of Stream)
                    eos_found = True
                    break
            if eos_found and 256 <= (cur - hit) <= 150_000_000:
                results.append((f"{file_path.stem}_ogg_{found_idx:03d}.ogg", data[hit:cur]))
                found_idx += 1
                pos = cur
            else:
                pos = hit + 6

        # 3. Carve MThd MIDI files
        pos = 0
        while pos < n - 32:
            hit = data.find(b"MThd\x00\x00\x00\x06", pos)
            if hit == -1 or hit + 14 > n:
                break
            num_tracks = struct.unpack_from(">H", data, hit + 10)[0]
            cur = hit + 14
            ok = True
            for _ in range(min(num_tracks, 64)):
                if cur + 8 > n or data[cur : cur + 4] != b"MTrk":
                    ok = False
                    break
                trk_len = struct.unpack_from(">I", data, cur + 4)[0]
                cur += 8 + trk_len
            if ok and 32 <= (cur - hit) <= 10_000_000 and cur <= n:
                results.append((f"{file_path.stem}_mid_{found_idx:03d}.mid", data[hit:cur]))
                found_idx += 1
                pos = cur
            else:
                pos = hit + 8
    except Exception:
        pass
    return results


def scan_xact_xwb(xwb_path: Path) -> list[tuple[str, bytes]]:
    """
    Pure-Python Microsoft XACT Wave Bank (.xwb, magic 'WBND' / 'DNBW') extractor.
    Unlocks PCM/ADPCM/WMA audio from Guilty Gear XX Accent Core Plus R and Xbox/PC ports.
    """
    results: list[tuple[str, bytes]] = []
    try:
        with open(xwb_path, "rb") as f:
            hdr = f.read(52)
            if len(hdr) < 52 or hdr[:4] not in (b"WBND", b"DNBW"):
                return results
            endian = "<" if hdr[:4] == b"WBND" else ">"
            version = struct.unpack_from(f"{endian}I", hdr, 4)[0]
            # Segment table starts at offset 12 (v42+) or offset 8 (older)
            seg_off = 12 if version >= 42 else 8
            # 5 segments: BankData, EntryMetaData, SeekTables, EntryNames, EntryWaveData
            f.seek(seg_off)
            segs = []
            for _ in range(5):
                so, sl = struct.unpack(f"{endian}II", f.read(8))
                segs.append((so, sl))
            bank_off, bank_len = segs[0]
            meta_off, meta_len = segs[1]
            name_off, name_len = segs[3]
            wave_off, wave_len = segs[4]
            if bank_len < 16 or meta_len < 16 or wave_len < 16:
                return results

            f.seek(bank_off)
            bank_data = f.read(min(bank_len, 256))
            flags, entry_count = struct.unpack_from(f"{endian}II", bank_data, 0)
            if entry_count == 0 or entry_count > 10_000:
                return results
            entry_meta_size = struct.unpack_from(f"{endian}I", bank_data, 72)[0] if len(bank_data) >= 84 else 24
            entry_name_size = struct.unpack_from(f"{endian}I", bank_data, 76)[0] if len(bank_data) >= 84 else 64
            if entry_meta_size not in (4, 24):
                entry_meta_size = meta_len // max(1, entry_count)
            if entry_meta_size < 16:
                return results

            # Optional entry names
            names: list[str] = []
            if name_len > 0 and entry_name_size > 0:
                f.seek(name_off)
                raw_names = f.read(name_len)
                for i in range(entry_count):
                    chunk = raw_names[i * entry_name_size : (i + 1) * entry_name_size]
                    nm = chunk.split(b"\x00", 1)[0].decode("utf-8", errors="ignore").strip()
                    names.append(nm or f"{xwb_path.stem}_{i:03d}")
            else:
                names = [f"{xwb_path.stem}_{i:03d}" for i in range(entry_count)]

            f.seek(meta_off)
            meta_raw = f.read(entry_count * entry_meta_size)
            for i in range(entry_count):
                base = i * entry_meta_size
                if base + 16 > len(meta_raw):
                    break
                _flags_dur, fmt_bits, play_off, play_len = struct.unpack_from(f"{endian}IIII", meta_raw, base)
                if play_len < 32 or play_len > 120_000_000:
                    continue
                f.seek(wave_off + play_off)
                raw_wave = f.read(play_len)
                if not raw_wave:
                    continue
                fmt_tag = fmt_bits & 0x3
                channels = (fmt_bits >> 2) & 0x7
                sample_rate = (fmt_bits >> 5) & 0x3FFFF
                align = (fmt_bits >> 23) & 0xFF
                bits16 = (fmt_bits >> 31) & 0x1
                bps = 16 if bits16 else 8
                channels = max(1, channels)
                sample_rate = sample_rate if 4000 <= sample_rate <= 192000 else 44100

                if fmt_tag == 0:  # PCM -> wrap in standard RIFF WAVE header
                    byte_rate = sample_rate * channels * (bps // 8)
                    block_align = channels * (bps // 8)
                    wav_hdr = struct.pack(
                        "<4sI4s4sIHHIIHH4sI",
                        b"RIFF", 36 + len(raw_wave), b"WAVE",
                        b"fmt ", 16, 1, channels, sample_rate, byte_rate, block_align, bps,
                        b"data", len(raw_wave),
                    )
                    results.append((f"{names[i]}.wav", wav_hdr + raw_wave))
                elif fmt_tag == 3:  # WMA / XWMA
                    results.append((f"{names[i]}.xwma", raw_wave))
                else:
                    results.append((f"{names[i]}.xwm", raw_wave))
    except Exception:
        pass
    return results


def scan_mbundle_audio(mbundle_path: Path) -> list[tuple[str, bytes]]:
    """
    Extract embedded OGG/WAV/MP3 audio from Digital Eclipse .mbundle archives
    (Street Fighter 30th Anniversary Collection, etc.) by streaming bplist/carving.
    """
    results: list[tuple[str, bytes]] = []
    try:
        # Fast direct OggS / RIFF WAVE carving on mbundles up to 600 MB
        results.extend(carve_embedded_audio(mbundle_path, max_scan_mb=600))
    except Exception:
        pass
    return results


def scan_unity_bundle_audio(bundle_path: Path) -> list[tuple[str, bytes]]:
    """
    Scan Unity .bundle / .unity3d (UnityFS) decompressed streams for embedded
    FMOD FSB5 banks, OggS, or RIFF WAVE audio.
    """
    results: list[tuple[str, bytes]] = []
    if cae is None or not hasattr(cae, "_UNITY_BUNDLE_CACHE"):
        return results
    try:
        if bundle_path.stat().st_size > 250_000_000:
            return results
        cached = cae._UNITY_BUNDLE_CACHE.get_full_bundle(bundle_path)
        if not cached:
            return results
        blob = cached[0]
        if not blob or len(blob) < 64:
            return results
        # Search for embedded FSB5 inside decompressed UnityFS stream
        pos = 0
        idx = 0
        while True:
            hit = blob.find(b"FSB5", pos)
            if hit == -1:
                break
            sub = _extract_fsb5_streams(blob[hit : hit + min(len(blob) - hit, 64 * 1024 * 1024)], f"{bundle_path.stem}_{idx:02d}")
            if sub:
                results.extend(sub)
                idx += 1
            pos = hit + 4
    except Exception:
        pass
    return results


def convert_audio_file(src_path: Path, target_fmt: str, vgmstream: Path | None, ffmpeg: Path | None) -> Path | None:
    """
    Convert game-specific audio (.wem, .fsb, .hca, .adx, .xwm, .xwma) to standard .wav/.ogg/.mp3
    using vgmstream-cli or ffmpeg if installed on the system.
    """
    target_fmt = target_fmt.lower().lstrip(".")
    if target_fmt not in ("wav", "ogg", "mp3"):
        return None
    out_path = src_path.with_suffix(f".{target_fmt}")
    if out_path == src_path:
        return src_path

    # Prefer vgmstream-cli for game audio formats (.wem, .fsb, .hca, .adx, .xwm, .xwma)
    if vgmstream and src_path.suffix.lower() in {".wem", ".fsb", ".hca", ".adx", ".xwm", ".xwma"}:
        tmp_wav = src_path.with_suffix(".tmp_vgm.wav")
        try:
            res = subprocess.run(
                [str(vgmstream), "-o", str(tmp_wav), str(src_path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
                timeout=60,
            )
            if res.returncode == 0 and tmp_wav.is_file() and tmp_wav.stat().st_size > 44:
                if target_fmt == "wav":
                    os.replace(tmp_wav, out_path)
                    return out_path
                elif ffmpeg:
                    res2 = subprocess.run(
                        [str(ffmpeg), "-y", "-i", str(tmp_wav), str(out_path)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        creationflags=CREATE_NO_WINDOW,
                        timeout=60,
                    )
                    tmp_wav.unlink(missing_ok=True)
                    if res2.returncode == 0 and out_path.is_file():
                        return out_path
                else:
                    # Keep the decoded WAV if ffmpeg isn't available for mp3/ogg
                    wav_final = src_path.with_suffix(".wav")
                    os.replace(tmp_wav, wav_final)
                    return wav_final
        except Exception:
            tmp_wav.unlink(missing_ok=True)

    # Fallback to ffmpeg directly
    if ffmpeg:
        try:
            res = subprocess.run(
                [str(ffmpeg), "-y", "-i", str(src_path), str(out_path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
                timeout=60,
            )
            if res.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 100:
                return out_path
        except Exception:
            pass

    return None


# ---------------------------------------------------------------------------
# 3. Artwork vs Spritesheet Classifier
# ---------------------------------------------------------------------------

def _is_power_of_two(v: int) -> bool:
    return v >= 64 and (v & (v - 1)) == 0


def classify_visual_asset(rel_name: str, img: Image.Image) -> str:
    """
    Classify an extracted image as 'stage', 'spritesheet', or 'artwork' using
    path/name heuristics + dimensions & alpha transparency analysis.
    """
    low = rel_name.lower().replace("\\", "/")
    w, h = img.size

    # Explicit sprite viewer / animation frames win first
    if any(k in low for k in ("sprite", "sheet", "atlas", "rani", "fighter", "frame_")):
        return "spritesheet"

    # Explicit Stage / Background / Skybox / 3D Stage Textures
    if any(k in low for k in STAGE_KEYWORDS):
        # Avoid misclassifying pure story portraits/artbook covers as stages
        if not any(k in low for k in ("portrait", "artbook", "gallery", "museum", "cover", "logo")):
            return "stage"

    # Explicit artwork wins for museum/artbook/gallery/portrait scans
    if any(k in low for k in ARTWORK_KEYWORDS):
        return "artwork"

    # Explicit spritesheet keywords
    if any(k in low for k in SPRITE_KEYWORDS):
        return "spritesheet"

    # Alpha transparency & power-of-two atlas heuristic
    if img.mode in ("RGBA", "LA") or "transparency" in img.info:
        try:
            rgba = img.convert("RGBA") if img.mode != "RGBA" else img
            sample = rgba.resize((min(128, w), min(128, h)), Image.Resampling.NEAREST)
            alpha = sample.getchannel("A")
            hist = alpha.histogram()
            total_px = sum(hist) or 1
            transparent_ratio = hist[0] / total_px

            if _is_power_of_two(w) and _is_power_of_two(h) and transparent_ratio >= 0.15:
                return "spritesheet"
            if (w >= h * 2.5 or h >= w * 2.5) and transparent_ratio >= 0.12:
                return "spritesheet"
            if transparent_ratio >= 0.30 and max(w, h) <= 2048:
                return "spritesheet"
        except Exception:
            pass

    return "artwork"


# ---------------------------------------------------------------------------
# 3B. Sequenced Character Move Sprite Sheet Assembler (Spriters Resource Style)
# ---------------------------------------------------------------------------

_SEQ_FRAME_RE = re.compile(
    r"^(.*?)[_\-\s]*(?:frame[_\-\s]*)?(\d{1,5})$",
    flags=re.IGNORECASE,
)


def _split_sequence_stem(stem: str) -> tuple[str, int] | None:
    """
    Parse a frame filename stem into (sequence_key, frame_number).
    Examples:
      'data_chr_aka_2l_001'     -> ('data_chr_aka_2l', 1)
      'sel_nic_cul_frame_0004'  -> ('sel_nic_cul', 4)
      'ryu_hadouken_03'         -> ('ryu_hadouken', 3)
    """
    m = _SEQ_FRAME_RE.match(stem.strip())
    if not m:
        return None
    prefix = m.group(1).strip(" _-")
    if not prefix:
        return None
    try:
        idx = int(m.group(2))
    except ValueError:
        return None
    return prefix, idx


def assemble_sequenced_spritesheets(
    sprite_root: Path,
    *,
    keep_individual_frames: bool = False,
    master_character_sheet: bool = True,
    max_sheet_width: int = 4096,
    max_frames_per_sheet: int = 120,
    pad: int = 4,
    log_cb: Callable[[str], None] = print,
    cancel_event: threading.Event | None = None,
) -> int:
    """
    Group extracted sequential animation/move frames into clean, bottom-center
    aligned transparent PNG sprite sheets (The Spriters Resource style) ready
    for Aseprite, Photoshop, and Sprite & Anatomy Studio.

    - Each move/sequence becomes a crisp horizontal strip (or wrapped rows).
    - When master_character_sheet=True and a character folder has 2+ move strips,
      also stacks all moves row-by-row into a single tall Master Character Sprite Sheet
      ('<Folder>_MASTER_SHEET.png', classic fighting-game sheet layout).
    - Returns the number of sequenced sprite sheets created.
    """
    if not sprite_root.is_dir():
        return 0

    sheets_built = 0
    folders = [sprite_root] + [p for p in sorted(sprite_root.rglob("*")) if p.is_dir() and p.name.lower() != "frames"]

    for folder in folders:
        if cancel_event is not None and cancel_event.is_set():
            break
        pngs = [
            p for p in sorted(folder.iterdir())
            if p.is_file()
            and p.suffix.lower() == ".png"
            and not p.stem.lower().endswith("_sheet")
            and not p.stem.lower().endswith("_master_sheet")
        ]
        if len(pngs) < 2:
            continue

        groups: dict[str, list[tuple[int, Path]]] = {}
        for p in pngs:
            parsed = _split_sequence_stem(p.stem)
            if parsed is None:
                continue
            seq_key, frame_num = parsed
            groups.setdefault(seq_key, []).append((frame_num, p))

        folder_move_sheets: list[Path] = []
        for seq_key, items in sorted(groups.items()):
            if cancel_event is not None and cancel_event.is_set():
                break
            if len(items) < 2:
                continue
            items.sort(key=lambda t: (t[0], t[1].name.lower()))

            total_parts = (len(items) + max_frames_per_sheet - 1) // max_frames_per_sheet
            for part_idx in range(total_parts):
                if cancel_event is not None and cancel_event.is_set():
                    break
                chunk = items[part_idx * max_frames_per_sheet : (part_idx + 1) * max_frames_per_sheet]

                frames_rgba: list[Image.Image] = []
                frame_paths_used: list[Path] = []
                max_w = 0
                max_h = 0
                try:
                    for _fnum, fp in chunk:
                        try:
                            with Image.open(fp) as im:
                                rgba = im.convert("RGBA")
                                bbox = rgba.getbbox()
                                if bbox:
                                    rgba = rgba.crop(bbox)
                                frames_rgba.append(rgba)
                                frame_paths_used.append(fp)
                                if rgba.width > max_w:
                                    max_w = rgba.width
                                if rgba.height > max_h:
                                    max_h = rgba.height
                        except Exception:
                            continue

                    if len(frames_rgba) < 2 or max_w == 0 or max_h == 0:
                        continue

                    cell_w = max_w + pad * 2
                    cell_h = max_h + pad * 2

                    if len(frames_rgba) <= 12 and (len(frames_rgba) * cell_w) <= max_sheet_width:
                        cols = len(frames_rgba)
                    else:
                        cols = max(1, min(10, max_sheet_width // max(1, cell_w)))
                    rows = (len(frames_rgba) + cols - 1) // cols

                    sheet_w = cols * cell_w
                    sheet_h = rows * cell_h
                    sheet = Image.new("RGBA", (sheet_w, sheet_h), (0, 0, 0, 0))
                    try:
                        for i, fr in enumerate(frames_rgba):
                            r = i // cols
                            c = i % cols
                            x = c * cell_w + (cell_w - fr.width) // 2
                            y = r * cell_h + (cell_h - pad - fr.height)
                            sheet.paste(fr, (x, y), fr)

                        part_suffix = f"_part{part_idx + 1:02d}" if total_parts > 1 else ""
                        out_name = f"{sanitize_filename(seq_key)}{part_suffix}_sheet.png"
                        out_path = folder / out_name
                        sheet.save(out_path, format="PNG")
                        folder_move_sheets.append(out_path)
                        sheets_built += 1
                    finally:
                        sheet.close()

                    if keep_individual_frames:
                        frames_sub = folder / "Frames" / sanitize_filename(seq_key)
                        frames_sub.mkdir(parents=True, exist_ok=True)
                        for fp in frame_paths_used:
                            try:
                                shutil.move(str(fp), str(frames_sub / fp.name))
                            except Exception:
                                pass
                    else:
                        for fp in frame_paths_used:
                            try:
                                fp.unlink(missing_ok=True)
                            except Exception:
                                pass
                finally:
                    for fr in frames_rgba:
                        try:
                            fr.close()
                        except Exception:
                            pass

        # Stack all move strips for this character into 1 tall Master Character Sprite Sheet
        if master_character_sheet and len(folder_move_sheets) >= 2 and not (cancel_event and cancel_event.is_set()):
            strips: list[Image.Image] = []
            try:
                max_sw = 0
                total_sh = pad
                for sp in folder_move_sheets:
                    try:
                        with Image.open(sp) as sim:
                            s_rgba = sim.convert("RGBA")
                            strips.append(s_rgba)
                            if s_rgba.width > max_sw:
                                max_sw = s_rgba.width
                            total_sh += s_rgba.height + pad
                    except Exception:
                        continue
                if len(strips) >= 2 and max_sw > 0 and total_sh <= 32768:
                    master = Image.new("RGBA", (max_sw + pad * 2, total_sh), (0, 0, 0, 0))
                    try:
                        cy = pad
                        for s_rgba in strips:
                            master.paste(s_rgba, (pad, cy), s_rgba)
                            cy += s_rgba.height + pad
                        m_name = f"{sanitize_filename(folder.name)}_MASTER_SHEET.png"
                        master.save(folder / m_name, format="PNG")
                        sheets_built += 1
                    finally:
                        master.close()
            finally:
                for s_rgba in strips:
                    try:
                        s_rgba.close()
                    except Exception:
                        pass

    if sheets_built > 0:
        log_cb(f"  [+] Assembled {sheets_built} sequenced move/character sprite sheet(s) in {sprite_root.name}/")
    return sheets_built


# ---------------------------------------------------------------------------
# 4. Unified Extraction Orchestrator
# ---------------------------------------------------------------------------

@dataclass
class RipStats:
    game_name: str
    output_dir: Path
    music_count: int = 0
    sfx_count: int = 0
    artwork_count: int = 0
    stage_count: int = 0
    spritesheet_count: int = 0
    sequenced_sheets_built: int = 0
    converted_audio_count: int = 0
    duplicates_skipped: int = 0
    errors: int = 0
    elapsed_sec: float = 0.0
    pdf_path: Path | None = None


def rip_game_assets(
    game: SteamGame,
    output_root: Path,
    *,
    want_music: bool = True,
    want_artwork: bool = True,
    want_sprites: bool = True,
    want_stages: bool = True,
    stitch_spritesheets: bool = True,
    keep_individual_frames: bool = False,
    include_sfx: bool = False,
    convert_audio_fmt: str = "",
    make_pdf: bool = False,
    overwrite: bool = False,
    min_image_size: int = 48,
    dry_run: bool = False,
    log_cb: Callable[[str], None] = print,
    progress_cb: Callable[[int, int, str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> RipStats:
    """
    Extract Music, Artwork, Stages, and Sequenced Move Sprite Sheets from any
    Steam game directory into a clean, deduplicated output folder.
    Strictly read-only on game files.
    """
    t0 = time.time()
    safe_game = sanitize_filename(game.name)
    out_dir = output_root / safe_game
    music_dir = out_dir / "Music"
    sfx_dir = out_dir / "Music" / "SFX"
    art_dir = out_dir / "Artwork"
    stage_dir = out_dir / "Stages"
    sprite_dir = out_dir / "Spritesheets"

    stats = RipStats(game_name=game.name, output_dir=out_dir)
    seen_audio_hashes: set[str] = set()
    seen_image_hashes: set[str] = set()
    want_any_visual = want_artwork or want_sprites or want_stages

    def _is_cancelled() -> bool:
        return bool(cancel_event is not None and cancel_event.is_set())

    def _report(cur: int, total: int, msg: str) -> None:
        if progress_cb is not None:
            try:
                progress_cb(cur, total, msg)
            except Exception:
                pass

    _report(0, 100, f"Starting {game.name}...")

    vgmstream = find_external_audio_tool("vgmstream-cli") if convert_audio_fmt else None
    ffmpeg = find_external_audio_tool("ffmpeg") if convert_audio_fmt else None
    if convert_audio_fmt and not (vgmstream or ffmpeg):
        log_cb(f"[Info] --convert-audio {convert_audio_fmt} requested, but neither vgmstream-cli nor ffmpeg was found on PATH. Raw audio will still be saved.")

    log_cb(f"\n=== Ripping: {game.name} ===")
    log_cb(f"Source : {game.install_dir}")
    log_cb(f"Output : {out_dir}")
    if game.engines:
        log_cb(f"Engines: {', '.join(game.engines)}")
    if game.access_note:
        log_cb(f"Access : {game.access_status} — {game.access_note}")
    if dry_run:
        log_cb("[DRY RUN] Scanning only — no files will be written.")

    def _save_audio_bytes(rel_hint: str, payload: bytes, forced_music: bool = False) -> None:
        if not payload or len(payload) < 24:
            return
        digest = sha256_bytes(payload)
        if digest in seen_audio_hashes:
            stats.duplicates_skipped += 1
            return
        seen_audio_hashes.add(digest)

        ext = Path(rel_hint).suffix.lower()
        if ext in ("", ".sngw", ".bin", ".dat"):
            ext = _detect_audio_ext(payload[:16], fallback=ext or ".bin")
        music_flag = forced_music or is_likely_music(rel_hint, len(payload), ext)
        if not music_flag and not include_sfx:
            return

        target_folder = music_dir if music_flag else sfx_dir
        if music_flag:
            stats.music_count += 1
        else:
            stats.sfx_count += 1

        if dry_run:
            return

        fname = f"{sanitize_filename(Path(rel_hint).stem)}{ext}"
        dest = unique_dest_path(target_folder, fname)
        dest.write_bytes(payload)

        if convert_audio_fmt and ext in {".wem", ".fsb", ".hca", ".adx", ".xwm", ".xwma"}:
            conv = convert_audio_file(dest, convert_audio_fmt, vgmstream, ffmpeg)
            if conv and conv != dest:
                stats.converted_audio_count += 1

    def _save_pil_image(rel_hint: str, im: Image.Image, subfolder: str = "", force_kind: str = "") -> None:
        w, h = im.size
        if w < min_image_size or h < min_image_size:
            return
        kind = force_kind or classify_visual_asset(rel_hint, im)
        if kind == "artwork" and not want_artwork:
            return
        if kind == "stage" and not want_stages:
            return
        if kind == "spritesheet" and not want_sprites:
            return

        # Fast perceptual/content hash on resized RGB+A signature for dedupe
        try:
            thumb = im.convert("RGBA").resize((32, 32), Image.Resampling.NEAREST)
            digest = sha256_bytes(thumb.tobytes() + struct.pack("<II", w, h))
        except Exception:
            digest = f"{rel_hint}:{w}x{h}"
        if digest in seen_image_hashes:
            stats.duplicates_skipped += 1
            return
        seen_image_hashes.add(digest)

        if kind == "artwork":
            stats.artwork_count += 1
            base_out = art_dir / sanitize_filename(subfolder) if subfolder else art_dir
        elif kind == "stage":
            stats.stage_count += 1
            base_out = stage_dir / sanitize_filename(subfolder) if subfolder else stage_dir
        else:
            stats.spritesheet_count += 1
            base_out = sprite_dir / sanitize_filename(subfolder) if subfolder else sprite_dir

        if dry_run:
            return

        fname = f"{sanitize_filename(Path(rel_hint).stem)}.png"
        base_out.mkdir(parents=True, exist_ok=True)
        dest = (base_out / fname) if overwrite else unique_dest_path(base_out, fname)
        im.save(dest, format="PNG")

    # ------------------------------------------------------------------
    # PHASE A: Steam Library Cache Official Artwork & Soundtrack DLCs
    # ------------------------------------------------------------------
    if want_artwork and game.library_cache_files and not _is_cancelled():
        _report(5, 100, f"Pulling Steam Library Cache artwork ({len(game.library_cache_files)} files)...")
        log_cb(f"  [+] Pulling {len(game.library_cache_files)} Steam Library artwork files (Hero/Logo/Capsule)...")
        for cf in game.library_cache_files:
            if _is_cancelled():
                break
            try:
                with Image.open(cf) as im:
                    im.load()
                    _save_pil_image(cf.name, im, subfolder="Steam_Library_Art", force_kind="artwork")
            except Exception:
                stats.errors += 1

    if want_music and game.soundtrack_dirs and not _is_cancelled():
        _report(12, 100, "Scanning Steam Soundtrack DLCs...")
        for sdir in game.soundtrack_dirs:
            if _is_cancelled():
                break
            log_cb(f"  [+] Scanning Steam Soundtrack DLC: {sdir.name}")
            for p in sdir.rglob("*"):
                if _is_cancelled():
                    break
                if p.is_file() and p.suffix.lower() in LOOSE_AUDIO_EXTS:
                    try:
                        _save_audio_bytes(str(p.relative_to(sdir)), p.read_bytes(), forced_music=True)
                    except Exception:
                        stats.errors += 1

    # ------------------------------------------------------------------
    # PHASE B: Walk Game Directory (Loose Audio, Audio Containers, Ren'Py, Loose Images)
    # ------------------------------------------------------------------
    _report(20, 100, "Scanning game files & audio containers...")
    log_cb("  [+] Scanning game files & audio containers...")
    renpy_rpa_files: list[Path] = []
    handled_image_files: set[str] = set()

    for root, dirs, files in os.walk(game.install_dir):
        if _is_cancelled():
            break
        dirs[:] = [d for d in dirs if d.lower() not in SKIP_DIR_NAMES]
        root_p = Path(root)

        for fn in files:
            if _is_cancelled():
                break
            fp = root_p / fn
            ext = fp.suffix.lower()
            try:
                rel = str(fp.relative_to(game.install_dir))
            except Exception:
                rel = fn

            # 1. Music / Audio extraction
            if want_music:
                if ext in LOOSE_AUDIO_EXTS:
                    try:
                        _save_audio_bytes(rel, fp.read_bytes())
                    except Exception:
                        stats.errors += 1
                elif ext in (".bank", ".fsb", ".resource"):
                    for nm, payload in scan_fmod_bank(fp):
                        _save_audio_bytes(f"{rel}/{nm}", payload)
                elif ext == ".bnk":
                    for nm, payload in scan_wwise_bnk(fp):
                        _save_audio_bytes(f"{rel}/{nm}", payload)
                elif ext == ".pck":
                    # Could be Wwise AKPK or Godot GDPC
                    for nm, payload in scan_wwise_pck(fp):
                        _save_audio_bytes(f"{rel}/{nm}", payload)
                    for nm, payload in scan_godot_pck_audio(fp):
                        _save_audio_bytes(f"{rel}/{nm}", payload)
                elif ext == ".awb":
                    for nm, payload in scan_criware_awb(fp):
                        _save_audio_bytes(f"{rel}/{nm}", payload)
                elif ext == ".arc":
                    for nm, payload in scan_capcom_arc_audio(fp):
                        _save_audio_bytes(f"{rel}/{nm}", payload)
                elif ext == ".xwb":
                    for nm, payload in scan_xact_xwb(fp):
                        _save_audio_bytes(f"{rel}/{nm}", payload)
                elif ext == ".mbundle":
                    for nm, payload in scan_mbundle_audio(fp):
                        _save_audio_bytes(f"{rel}/{nm}", payload)
                elif ext in (".bundle", ".unity3d"):
                    for nm, payload in scan_unity_bundle_audio(fp):
                        _save_audio_bytes(f"{rel}/{nm}", payload)
                elif ext in (".zip", ".apk"):
                    try:
                        with zipfile.ZipFile(fp, "r") as zf:
                            for zi in zf.infolist():
                                if zi.is_dir() or zi.file_size > 200_000_000:
                                    continue
                                if Path(zi.filename).suffix.lower() in LOOSE_AUDIO_EXTS:
                                    _save_audio_bytes(f"{rel}/{zi.filename}", zf.read(zi.filename))
                    except Exception:
                        pass
                elif ext == ".7z" and py7zr is not None:
                    try:
                        with py7zr.SevenZipFile(fp, mode="r") as sz:
                            wanted = [n for n in sz.getnames() if Path(n).suffix.lower() in LOOSE_AUDIO_EXTS]
                            if wanted:
                                with tempfile.TemporaryDirectory() as td:
                                    sz.extract(path=td, targets=wanted)
                                    td_p = Path(td)
                                    for nm in wanted:
                                        ep = td_p / nm
                                        if ep.is_file():
                                            _save_audio_bytes(f"{rel}/{nm}", ep.read_bytes())
                    except Exception:
                        pass
                elif ext in (".win", ".pak", ".dat", ".bin"):
                    # Only carve containers up to 512 MB for embedded OGG/WAV/MIDI
                    for nm, payload in carve_embedded_audio(fp, max_scan_mb=512):
                        _save_audio_bytes(f"{rel}/{nm}", payload)

            # 2. Ren'Py .rpa archives (both audio and images)
            if ext == ".rpa":
                renpy_rpa_files.append(fp)

            # 3. Loose raster images & extensionless PNG/JPG/OGG/WAV sniffing (e.g. CHAOS CODE)
            if want_any_visual and ext in LOOSE_IMAGE_EXTS:
                try:
                    handled_image_files.add(str(fp.resolve()).lower())
                    if ext == ".dds" and cae is not None:
                        im, _meta = cae.decode_dds_bytes(fp.read_bytes())
                        try:
                            _save_pil_image(rel, im, subfolder=fp.parent.name)
                        finally:
                            im.close()
                    else:
                        with Image.open(fp) as im:
                            im.load()
                            _save_pil_image(rel, im, subfolder=fp.parent.name)
                except Exception:
                    stats.errors += 1
            elif ext == "" and fp.is_file():
                try:
                    sz = fp.stat().st_size
                    if 64 <= sz <= 80_000_000:
                        with open(fp, "rb") as mf:
                            hdr = mf.read(12)
                        if want_any_visual and (
                            hdr.startswith(b"\x89PNG\r\n\x1a\n")
                            or hdr.startswith(b"\xff\xd8\xff")
                            or (hdr[:4] == b"RIFF" and hdr[8:12] == b"WEBP")
                        ):
                            handled_image_files.add(str(fp.resolve()).lower())
                            with Image.open(fp) as im:
                                im.load()
                                _save_pil_image(rel, im, subfolder=fp.parent.name)
                        elif want_music and (
                            hdr.startswith(b"OggS")
                            or (hdr[:4] == b"RIFF" and hdr[8:12] == b"WAVE")
                            or hdr.startswith(b"fLaC")
                            or hdr.startswith(b"ID3")
                        ):
                            _save_audio_bytes(rel, fp.read_bytes())
                except Exception:
                    pass

    # Process Ren'Py .rpa archives
    for rpa in renpy_rpa_files:
        if _is_cancelled():
            break
        log_cb(f"  [+] Unpacking Ren'Py archive: {rpa.name}")
        aud_items, img_items = scan_renpy_rpa_assets(rpa)
        if want_music:
            for nm, payload in aud_items:
                if _is_cancelled():
                    break
                _save_audio_bytes(f"{rpa.stem}/{nm}", payload)
        if want_any_visual:
            for nm, payload in img_items:
                if _is_cancelled():
                    break
                try:
                    import io
                    with Image.open(io.BytesIO(payload)) as im:
                        im.load()
                        _save_pil_image(nm, im, subfolder=Path(nm).parent.name or rpa.stem)
                except Exception:
                    stats.errors += 1

    # ------------------------------------------------------------------
    # PHASE C: Multi-Engine Artwork, Stage & Spritesheet Extraction (via capcom_arc_extractor)
    # ------------------------------------------------------------------
    if want_any_visual and cae is not None and not _is_cancelled():
        _report(55, 100, "Scanning multi-engine texture & sprite archives...")
        log_cb("  [+] Running multi-engine texture/sprite scanner (Unity, Capcom ARC, Digital Eclipse, Saizensen, Godot, DDS, Signature Carver)...")
        try:
            game_key = cae.detect_game_key_from_path(game.install_dir)
            groups = cae.build_universal_groups(
                [game.install_dir],
                base_dir=game.install_dir,
                game_key=game_key,
                group_by_gallery=True,
                museum_only=False,
            )
            total_groups = max(1, len(groups))
            log_cb(f"      Found {len(groups)} asset groups across game containers.")
            for g_idx, grp in enumerate(groups, 1):
                if _is_cancelled():
                    break
                grp_title = grp.get("title") or grp.get("key") or "Extracted"
                pct = 55 + int((g_idx / total_groups) * 35)
                _report(pct, 100, f"Extracting group {g_idx}/{len(groups)}: {grp_title}")
                try:
                    entries = cae._ensure_group_entries_resolved(grp)
                except Exception:
                    entries = grp.get("entries", [])
                for entry in entries:
                    if _is_cancelled():
                        break
                    # Skip loose files we already processed in Phase B
                    src_p = entry.get("arc_path") or entry.get("path")
                    if entry.get("kind") in ("raw_image", "dds") and src_p:
                        try:
                            if str(Path(src_p).resolve()).lower() in handled_image_files:
                                continue
                        except Exception:
                            pass
                    try:
                        im, _meta = cae.extract_arc_entry_to_image(entry)
                        try:
                            ename = entry.get("name") or entry.get("entry_name") or "asset"
                            _save_pil_image(f"{grp_title}/{ename}", im, subfolder=grp_title)
                        finally:
                            im.close()
                    except Exception:
                        stats.errors += 1
        except Exception as exc:
            log_cb(f"  [Warning] Multi-engine scanner note: {exc}")
            stats.errors += 1

    # ------------------------------------------------------------------
    # PHASE C2: Assemble Sequenced Move Sprite Sheets (Spriters Resource Style)
    # ------------------------------------------------------------------
    if stitch_spritesheets and want_sprites and not dry_run and not _is_cancelled() and stats.spritesheet_count >= 2:
        _report(88, 100, "Stitching sequenced character move sprite sheets...")
        stats.sequenced_sheets_built = assemble_sequenced_spritesheets(
            sprite_dir,
            keep_individual_frames=keep_individual_frames,
            log_cb=log_cb,
            cancel_event=cancel_event,
        )

    # ------------------------------------------------------------------
    # PHASE D: Optional 300 DPI Artbook PDF & Manifest Summary
    # ------------------------------------------------------------------
    if make_pdf and want_artwork and not dry_run and not _is_cancelled() and stats.artwork_count > 0 and folder_to_pdf is not None:
        _report(92, 100, "Compiling 300 DPI Artbook PDF...")
        try:
            pdf_out = out_dir / f"{safe_game} - Artwork.pdf"
            log_cb(f"  [+] Compiling Artwork into 300 DPI Artbook PDF: {pdf_out.name}")
            # Gather all image subfolders under Artwork/
            art_folders = [art_dir] + [p for p in sorted(art_dir.rglob("*")) if p.is_dir()]
            art_folders = [f for f in art_folders if any(x.is_file() and x.suffix.lower() == ".png" for x in f.iterdir())]
            if len(art_folders) == 1:
                built = folder_to_pdf.convert_folder_to_pdf(art_folders[0], output_dir=out_dir, overwrite=True)
                if built and built.is_file() and built != pdf_out:
                    if pdf_out.exists():
                        pdf_out.unlink(missing_ok=True)
                    built.replace(pdf_out)
            elif len(art_folders) > 1:
                folder_to_pdf.convert_multiple_folders_to_single_pdf(art_folders, pdf_out, overwrite=True)
            if pdf_out.is_file():
                stats.pdf_path = pdf_out
        except Exception as exc:
            log_cb(f"  [Warning] Could not build Artbook PDF: {exc}")

    stats.elapsed_sec = time.time() - t0

    if not dry_run and (stats.music_count + stats.sfx_count + stats.artwork_count + stats.stage_count + stats.spritesheet_count) > 0:
        out_dir.mkdir(parents=True, exist_ok=True)
        manifest = {
            "game_name": game.name,
            "app_id": game.app_id,
            "install_dir": str(game.install_dir),
            "engines": game.engines,
            "access_status": game.access_status,
            "access_note": game.access_note,
            "music_count": stats.music_count,
            "sfx_count": stats.sfx_count,
            "artwork_count": stats.artwork_count,
            "stage_count": stats.stage_count,
            "spritesheet_count": stats.spritesheet_count,
            "sequenced_sheets_built": stats.sequenced_sheets_built,
            "converted_audio_count": stats.converted_audio_count,
            "duplicates_skipped": stats.duplicates_skipped,
            "elapsed_sec": round(stats.elapsed_sec, 2),
        }
        try:
            (out_dir / "rip_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        except Exception:
            pass

    if _is_cancelled():
        log_cb("  [Cancelled] Extraction stopped by user.")
    _report(100, 100, f"Finished {game.name} ({stats.music_count} music, {stats.artwork_count} art, {stats.stage_count} stages, {stats.spritesheet_count} sprites)")
    log_cb(
        f"=== Done in {stats.elapsed_sec:.1f}s ===\n"
        f"  Music        : {stats.music_count}"
        + (f" (+{stats.sfx_count} SFX)" if include_sfx else "")
        + (f" | Converted: {stats.converted_audio_count}" if stats.converted_audio_count else "")
        + f"\n  Artwork      : {stats.artwork_count}"
        + f"\n  Stages / BGs : {stats.stage_count}"
        + f"\n  Spritesheets : {stats.spritesheet_count}"
        + (f" ({stats.sequenced_sheets_built} stitched move sheet(s))" if stats.sequenced_sheets_built else "")
        + f"\n  Deduplicated : {stats.duplicates_skipped}"
        + (f"\n  Artbook PDF  : {stats.pdf_path}" if stats.pdf_path else "")
        + f"\n  Output Folder: {out_dir}\n"
    )
    return stats


# ---------------------------------------------------------------------------
# 5. Embedded & Standalone Tkinter GUI Panel (Integrated with start.bat / gui.py)
# ---------------------------------------------------------------------------

class SteamLibraryRipperPanel:
    """
    Universal Steam Library Asset Ripper GUI (Music, Artwork, Stages & Sequenced Move Spritesheets).
    Mirrors the clean 3-section layout of the Arc Downloader (CapcomArcExtractorWindow) with
    live Game Access & Asset Diagnostics explaining why each game is full-access or encrypted.
    """

    def __init__(
        self,
        parent_app=None,
        container=None,
        on_inspect_in_gallery: Callable[[Path], None] | None = None,
    ):
        import tkinter as tk
        from tkinter import ttk, filedialog, messagebox

        self.tk = tk
        self.ttk = ttk
        self.filedialog = filedialog
        self.messagebox = messagebox
        self.app = parent_app
        self.embedded = container is not None
        self.on_inspect_in_gallery = on_inspect_in_gallery

        self.games: list[SteamGame] = []
        self.filtered_games: list[SteamGame] = []
        self.checked_paths: set[str] = set()
        self.ui_queue: queue.Queue = queue.Queue()
        self.is_running = False
        self.is_scanning = False
        self.cancel_event = threading.Event()
        self.last_pdf_path: Path | None = None
        self.last_out_dir: Path | None = None

        if self.embedded:
            self.top = ttk.Frame(container)
            self.top.pack(fill=tk.BOTH, expand=True)
            self._owns_root = False
        elif parent_app is not None and hasattr(parent_app, "root"):
            self.top = tk.Toplevel(parent_app.root)
            self.top.title("Universal Steam Library Ripper — Music, Artwork, Stages & Sequenced Spritesheets")
            self.top.geometry("1260x770")
            self.top.minsize(980, 620)
            self._owns_root = False
        else:
            self.top = tk.Tk()
            self.top.title("Universal Steam Library Ripper — Music, Artwork, Stages & Sequenced Spritesheets")
            self.top.geometry("1260x770")
            self.top.minsize(980, 620)
            self._owns_root = True

        # Filter & Selection variables (Arc Downloader style)
        self.search_var = tk.StringVar(value="")
        self.hide_leftovers_var = tk.BooleanVar(value=True)
        self.full_access_only_var = tk.BooleanVar(value=False)

        # Asset & Download Options (Arc Downloader style)
        self.want_music_var = tk.BooleanVar(value=True)
        self.want_art_var = tk.BooleanVar(value=True)
        self.want_sprites_var = tk.BooleanVar(value=True)
        self.want_stages_var = tk.BooleanVar(value=True)
        self.stitch_sprites_var = tk.BooleanVar(value=True)
        self.keep_frames_var = tk.BooleanVar(value=False)
        self.include_sfx_var = tk.BooleanVar(value=False)

        self.export_mode_var = tk.StringVar(value="files_only")  # files_only | both | pdf_only
        self.overwrite_var = tk.BooleanVar(value=False)
        default_conv = "wav" if find_external_audio_tool("vgmstream-cli") else "Original"
        self.convert_audio_var = tk.StringVar(value=default_conv)
        self.min_size_var = tk.IntVar(value=48)

        default_out = DEFAULT_OUTPUT_ROOT
        if parent_app is not None and hasattr(parent_app, "current_dir"):
            try:
                default_out = Path(parent_app.current_dir) / "Steam Game Rips"
            except Exception:
                pass
        self.output_dir_var = tk.StringVar(value=str(default_out))
        self.status_var = tk.StringVar(value="Ready — scanning your Steam libraries...")
        self.pct_var = tk.StringVar(value="0%")
        self.progress_var = tk.DoubleVar(value=0.0)

        self._build_ui()
        self.apply_theme(bool(getattr(parent_app, "dark_mode", True)))
        self._poll_ui_queue()
        self.refresh_steam_library()

    def _build_ui(self):
        tk = self.tk
        ttk = self.ttk

        outer = ttk.Frame(self.top, padding="10")
        outer.pack(fill=tk.BOTH, expand=True)

        # ==========================================================
        # 1. TOP SOURCE & FILTER BAR (Arc Downloader Style)
        # ==========================================================
        top_bar = ttk.LabelFrame(
            outer,
            text=" 1. Select Installed Steam Game(s) or Browse Game Folder (Music • Artwork • Stages • Sequenced Move Spritesheets) ",
            padding="8",
        )
        top_bar.pack(fill=tk.X, pady=(0, 8))

        row1 = ttk.Frame(top_bar)
        row1.pack(fill=tk.X, pady=(0, 6))

        ttk.Label(row1, text="Filter Steam Games:", font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT, padx=(0, 6))
        search_entry = ttk.Entry(row1, textvariable=self.search_var, width=36)
        search_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8))
        self.search_var.trace_add("write", lambda *_: self._populate_tree())

        ttk.Button(row1, text="📂 Browse Game Folder...", command=self._add_custom_folder).pack(side=tk.LEFT, padx=3)
        ttk.Button(row1, text="🔍 Inspect in Live Gallery Viewer", command=self._inspect_selected_in_gallery).pack(side=tk.LEFT, padx=3)
        self.rescan_btn = ttk.Button(row1, text="🔄 Rescan", style="Action.TButton", command=self.refresh_steam_library)
        self.rescan_btn.pack(side=tk.LEFT, padx=(4, 0))

        row2 = ttk.Frame(top_bar)
        row2.pack(fill=tk.X)
        ttk.Checkbutton(
            row2,
            text="🧹 Hide Uninstalled / Leftover Steam Folders (Recommended)",
            variable=self.hide_leftovers_var,
            command=self._populate_tree,
        ).pack(side=tk.LEFT, padx=(0, 14))
        ttk.Checkbutton(
            row2,
            text="✅ Full / Rippable Games Only (Hide Encrypted .pk / UE5 .ucas)",
            variable=self.full_access_only_var,
            command=self._populate_tree,
        ).pack(side=tk.LEFT, padx=(0, 14))

        self.count_lbl = ttk.Label(row2, text="0 games detected • 0 selected", font=("Segoe UI", 9, "bold"))
        self.count_lbl.pack(side=tk.RIGHT, padx=4)

        # ==========================================================
        # 2. MIDDLE SPLIT: GAMES LIST (LEFT) + INSPECTOR & OPTIONS (RIGHT)
        # ==========================================================
        paned = ttk.PanedWindow(outer, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True, pady=(0, 8))

        # --- LEFT PANE: Discovered Steam Games ---
        left_frame = ttk.LabelFrame(paned, text=" 2. Discovered Steam Games & Asset Access ", padding="6")
        paned.add(left_frame, weight=3)

        sel_bar = ttk.Frame(left_frame)
        sel_bar.pack(fill=tk.X, pady=(0, 5))
        ttk.Button(sel_bar, text="☑ Select Full-Access", command=self._select_full_access).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(sel_bar, text="☑ Select All", command=self._select_all).pack(side=tk.LEFT, padx=3)
        ttk.Button(sel_bar, text="☐ Deselect All", command=self._deselect_all).pack(side=tk.LEFT, padx=3)
        self.selection_summary_lbl = ttk.Label(sel_bar, text="0 selected", font=("Segoe UI", 9, "bold"))
        self.selection_summary_lbl.pack(side=tk.RIGHT, padx=4)

        cols = ("check", "name", "access", "engines", "size")
        tree_wrap = ttk.Frame(left_frame)
        tree_wrap.pack(fill=tk.BOTH, expand=True)

        self.tree = ttk.Treeview(tree_wrap, columns=cols, show="headings", selectmode="extended")
        self.tree.heading("check", text="Rip")
        self.tree.heading("name", text="Steam Game Title")
        self.tree.heading("access", text="Access Status")
        self.tree.heading("engines", text="Detected Engines / Formats")
        self.tree.heading("size", text="Size")

        self.tree.column("check", width=46, anchor=tk.CENTER, stretch=False)
        self.tree.column("name", width=240, anchor=tk.W)
        self.tree.column("access", width=185, anchor=tk.W)
        self.tree.column("engines", width=165, anchor=tk.W)
        self.tree.column("size", width=76, anchor=tk.E, stretch=False)

        t_scroll_y = ttk.Scrollbar(tree_wrap, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=t_scroll_y.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        t_scroll_y.pack(side=tk.RIGHT, fill=tk.Y)

        self.tree.bind("<Button-1>", self._on_tree_click)
        self.tree.bind("<space>", self._on_tree_space)
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self.tree.bind("<Double-1>", lambda _e: self._inspect_selected_in_gallery())

        # --- RIGHT PANE: Game Access Inspector + Download & Export Options ---
        right_frame = ttk.Frame(paned)
        paned.add(right_frame, weight=2)

        insp_box = ttk.LabelFrame(right_frame, text=" Game Asset Access & Live Extraction Log ", padding="6")
        insp_box.pack(fill=tk.BOTH, expand=True, pady=(0, 8))

        self.insp_title_lbl = ttk.Label(insp_box, text="Click any Steam game to see what can be ripped", font=("Segoe UI", 10, "bold"))
        self.insp_title_lbl.pack(anchor=tk.W, pady=(0, 2))

        self.insp_detail_lbl = ttk.Label(
            insp_box,
            text="Shows whether Music, Sequenced Move Sprites, Stages, and Artwork are directly accessible — or if the game uses an encrypted container.",
            wraplength=440,
            justify=tk.LEFT,
            font=("Segoe UI", 8),
        )
        self.insp_detail_lbl.pack(fill=tk.X, pady=(0, 5))

        insp_btns = ttk.Frame(insp_box)
        insp_btns.pack(fill=tk.X, pady=(0, 5))
        ttk.Button(insp_btns, text="🔍 Open in Live Gallery", command=self._inspect_selected_in_gallery).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(insp_btns, text="🔓 Launch FModel (UE4/UE5)", command=self._launch_fmodel).pack(side=tk.LEFT, padx=2)
        ttk.Button(insp_btns, text="📂 Open Game Folder", command=self._open_selected_game_dir).pack(side=tk.LEFT, padx=2)

        log_wrap = ttk.Frame(insp_box)
        log_wrap.pack(fill=tk.BOTH, expand=True)
        self.log_text = tk.Text(log_wrap, height=8, wrap=tk.WORD, font=("Consolas", 8), relief=tk.FLAT, padx=6, pady=4)
        l_scroll = ttk.Scrollbar(log_wrap, orient=tk.VERTICAL, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=l_scroll.set)
        self.log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        l_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        # --- SECTION 3: Download & Export Options (Arc Downloader Style) ---
        exp_box = ttk.LabelFrame(right_frame, text=" 3. Download & Export Options ", padding="8")
        exp_box.pack(fill=tk.X)

        out_row = ttk.Frame(exp_box)
        out_row.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(out_row, text="Output Folder:").pack(side=tk.LEFT, padx=(0, 5))
        ttk.Entry(out_row, textvariable=self.output_dir_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        ttk.Button(out_row, text="Browse...", command=self._browse_output_dir).pack(side=tk.LEFT, padx=2)
        ttk.Button(out_row, text="📂 Open", command=self._open_output_dir).pack(side=tk.LEFT, padx=(2, 0))

        ttk.Label(exp_box, text="What to Extract:", font=("Segoe UI", 9, "bold")).pack(anchor=tk.W)
        cat_row1 = ttk.Frame(exp_box)
        cat_row1.pack(fill=tk.X, pady=(2, 2))
        ttk.Checkbutton(cat_row1, text="🎵 Music & OSTs", variable=self.want_music_var).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Checkbutton(cat_row1, text="👾 Character Spritesheets", variable=self.want_sprites_var).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Checkbutton(cat_row1, text="🏞️ Stages & BGs", variable=self.want_stages_var).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Checkbutton(cat_row1, text="🎨 Artwork", variable=self.want_art_var).pack(side=tk.LEFT)

        cat_row2 = ttk.Frame(exp_box)
        cat_row2.pack(fill=tk.X, pady=(0, 6))
        ttk.Checkbutton(cat_row2, text="🧩 Stitch Sequenced Move Sheets", variable=self.stitch_sprites_var).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Checkbutton(cat_row2, text="📄 Keep Raw Frames", variable=self.keep_frames_var).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Checkbutton(cat_row2, text="🔊 Short SFX", variable=self.include_sfx_var).pack(side=tk.LEFT)

        ttk.Label(exp_box, text="Export Format:", font=("Segoe UI", 9, "bold")).pack(anchor=tk.W)
        ttk.Radiobutton(
            exp_box,
            text="🖼️  Lossless PNG Spritesheets / Stages / Music Folders Only (Recommended)",
            variable=self.export_mode_var,
            value="files_only",
        ).pack(anchor=tk.W, pady=1)
        ttk.Radiobutton(
            exp_box,
            text="📄 + 🖼️  Lossless Folders + 300 DPI Artbook PDF",
            variable=self.export_mode_var,
            value="both",
        ).pack(anchor=tk.W, pady=1)
        ttk.Radiobutton(
            exp_box,
            text="📄  300 DPI Artbook PDF Only (Artwork)",
            variable=self.export_mode_var,
            value="pdf_only",
        ).pack(anchor=tk.W, pady=1)

        misc_row = ttk.Frame(exp_box)
        misc_row.pack(fill=tk.X, pady=(6, 0))
        ttk.Label(misc_row, text="Audio Convert:").pack(side=tk.LEFT, padx=(0, 4))
        ttk.Combobox(
            misc_row,
            textvariable=self.convert_audio_var,
            values=["Original", "wav", "ogg", "mp3"],
            state="readonly",
            width=9,
        ).pack(side=tk.LEFT, padx=(0, 10))

        ttk.Label(misc_row, text="Min px:").pack(side=tk.LEFT, padx=(0, 4))
        ttk.Spinbox(misc_row, from_=8, to=1024, increment=16, textvariable=self.min_size_var, width=5).pack(side=tk.LEFT, padx=(0, 10))

        ttk.Checkbutton(misc_row, text="Overwrite existing", variable=self.overwrite_var).pack(side=tk.LEFT)

        # ==========================================================
        # 3. BOTTOM PROGRESS & ACTION BAR (Arc Downloader Style)
        # ==========================================================
        bot_frame = ttk.Frame(outer)
        bot_frame.pack(fill=tk.X)

        prog_row = ttk.Frame(bot_frame)
        prog_row.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(prog_row, textvariable=self.status_var).pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Label(prog_row, textvariable=self.pct_var, font=("Segoe UI", 9, "bold")).pack(side=tk.RIGHT)

        self.progress_bar = ttk.Progressbar(bot_frame, variable=self.progress_var, orient=tk.HORIZONTAL, mode="determinate", maximum=100)
        self.progress_bar.pack(fill=tk.X, pady=(0, 8))

        btn_row = ttk.Frame(bot_frame)
        btn_row.pack(fill=tk.X)

        self.rip_btn = ttk.Button(
            btn_row,
            text="🚀 Rip Selected Steam Game(s)",
            style="Primary.TButton",
            command=self._start_rip,
        )
        self.rip_btn.pack(side=tk.LEFT, padx=(0, 8))

        self.stop_btn = ttk.Button(
            btn_row,
            text="⏹ Stop / Cancel",
            style="Danger.TButton",
            command=self._stop_rip,
            state=tk.DISABLED,
        )
        self.stop_btn.pack(side=tk.LEFT, padx=(0, 8))

        self.open_pdf_btn = ttk.Button(
            btn_row,
            text="📖 Open Last PDF in Reader",
            style="Action.TButton",
            state=tk.DISABLED,
            command=self._open_last_pdf_in_reader,
        )
        self.open_pdf_btn.pack(side=tk.LEFT, padx=4)

        ttk.Button(
            btn_row,
            text="🧩 Open Output in Sprite & Anatomy Studio",
            style="Action.TButton",
            command=self._open_in_sprite_studio,
        ).pack(side=tk.LEFT, padx=4)

    def apply_theme(self, dark: bool):
        if hasattr(self, "log_text"):
            if dark:
                self.log_text.configure(bg="#0f172a", fg="#e2e8f0", insertbackground="#ffffff")
            else:
                self.log_text.configure(bg="#f8fafc", fg="#0f172a", insertbackground="#0f172a")

    def _append_log(self, text: str):
        try:
            self.log_text.insert("end", text + "\n")
            self.log_text.see("end")
        except Exception:
            pass

    def _poll_ui_queue(self):
        try:
            while True:
                kind, payload = self.ui_queue.get_nowait()
                if kind == "log":
                    self._append_log(str(payload))
                elif kind == "status":
                    self.status_var.set(str(payload))
                elif kind == "progress":
                    pct, msg = payload
                    self.progress_var.set(pct)
                    self.pct_var.set(f"{int(pct)}%")
                    if msg:
                        self.status_var.set(msg)
                elif kind == "scan_done":
                    self.is_scanning = False
                    self.rescan_btn.configure(state=self.tk.NORMAL)
                    self.games = payload
                    self._populate_tree()
                    active_cnt = sum(1 for g in self.games if not g.is_leftover)
                    leftover_cnt = len(self.games) - active_cnt
                    self.status_var.set(
                        f"Found {active_cnt} installed Steam game(s)"
                        + (f" ({leftover_cnt} uninstalled leftover folders hidden)." if leftover_cnt else ".")
                    )
                    self._append_log(f"[Steam Library] Detected {active_cnt} installed game(s), {leftover_cnt} leftover folder(s).")
                elif kind == "rip_done":
                    summary, last_pdf, last_out = payload
                    self.is_running = False
                    self.rip_btn.configure(state=self.tk.NORMAL)
                    self.stop_btn.configure(state=self.tk.DISABLED)
                    self.progress_var.set(100)
                    self.pct_var.set("100%")
                    self.status_var.set(str(summary))
                    if last_out:
                        self.last_out_dir = last_out
                    if last_pdf and Path(last_pdf).is_file():
                        self.last_pdf_path = Path(last_pdf)
                        self.open_pdf_btn.configure(state=self.tk.NORMAL)
        except queue.Empty:
            pass

        try:
            if self.top.winfo_exists():
                self.top.after(100, self._poll_ui_queue)
        except Exception:
            pass

    def refresh_steam_library(self):
        if self.is_scanning:
            return
        self.is_scanning = True
        self.rescan_btn.configure(state=self.tk.DISABLED)
        self.status_var.set("Scanning Steam libraries & checking asset access across all drives...")

        def _worker():
            try:
                found = discover_all_steam_games(include_engine_scan=True)
            except Exception as exc:
                self.ui_queue.put(("log", f"[Error] Steam library scan failed: {exc}"))
                found = []
            self.ui_queue.put(("scan_done", found))

        threading.Thread(target=_worker, daemon=True).start()

    def _add_custom_folder(self):
        folder = self.filedialog.askdirectory(title="Select Any Game Folder to Rip")
        if not folder:
            return
        p = Path(folder)
        if not p.is_dir():
            return
        key = str(p.resolve()).lower()
        existing = {str(g.install_dir.resolve()).lower() for g in self.games}
        if key not in existing:
            g = SteamGame(
                app_id="Custom",
                name=p.name,
                install_dir=p,
                library_root=p.parent,
                engines=detect_game_engines(p),
                is_leftover=False,
            )
            analyze_game_access(g)
            self.games.insert(0, g)
        self.checked_paths.add(key)
        self._populate_tree()
        self._append_log(f"[Custom] Added game folder: {p}")

    def _populate_tree(self):
        self.tree.delete(*self.tree.get_children())
        q = self.search_var.get().strip().lower()
        hide_left = bool(self.hide_leftovers_var.get())
        full_only = bool(self.full_access_only_var.get())
        self.filtered_games = []
        for g in self.games:
            if hide_left and g.is_leftover:
                continue
            if full_only and not (g.has_music_access or g.has_sprite_access):
                continue
            haystack = f"{g.name} {g.app_id} {' '.join(g.engines)} {g.access_status} {g.install_dir}".lower()
            if q and q not in haystack:
                continue
            self.filtered_games.append(g)
            key = str(g.install_dir.resolve()).lower()
            chk = "[✓]" if key in self.checked_paths else "[ ]"
            eng = ", ".join(g.engines[:3]) if g.engines else "Generic"
            sz = format_size(g.size_bytes) if g.size_bytes else "—"
            acc = g.access_status or "—"
            self.tree.insert(
                "",
                "end",
                iid=key,
                values=(chk, g.name, acc, eng, sz),
            )
        self._update_count_label()

    def _update_count_label(self):
        self.count_lbl.configure(
            text=f"{len(self.filtered_games)} / {len(self.games)} games shown • {len(self.checked_paths)} selected"
        )
        self.selection_summary_lbl.configure(text=f"{len(self.checked_paths)} selected")

    def _on_tree_select(self, _event=None):
        sel = self.tree.selection()
        if not sel:
            return
        iid = sel[0]
        by_key = {str(g.install_dir.resolve()).lower(): g for g in self.games}
        g = by_key.get(iid)
        if not g:
            return
        aid = f"AppID {g.app_id}" if g.app_id else "Custom / Un-manifested"
        self.insp_title_lbl.configure(text=f"{g.name}  ({aid})  —  {g.access_status}")
        eng_str = ", ".join(g.engines) if g.engines else "None detected"
        extras = []
        if g.soundtrack_dirs:
            extras.append(f"{len(g.soundtrack_dirs)} Steam Soundtrack DLC(s)")
        if g.library_cache_files:
            extras.append(f"{len(g.library_cache_files)} Steam Library Art files")
        extra_line = f" | Steam Extras: {', '.join(extras)}" if extras else ""
        self.insp_detail_lbl.configure(
            text=(
                f"Detected: {eng_str}{extra_line}\n"
                f"Why / Access: {g.access_note}\n"
                f"Folder: {g.install_dir}"
            )
        )

    def _toggle_item(self, iid: str):
        if not iid:
            return
        if iid in self.checked_paths:
            self.checked_paths.remove(iid)
            self.tree.set(iid, "check", "[ ]")
        else:
            self.checked_paths.add(iid)
            self.tree.set(iid, "check", "[✓]")
        self._update_count_label()

    def _on_tree_click(self, event):
        region = self.tree.identify_region(event.x, event.y)
        if region != "cell":
            return
        col = self.tree.identify_column(event.x)
        iid = self.tree.identify_row(event.y)
        if iid and col == "#1":
            self._toggle_item(iid)

    def _on_tree_space(self, _event=None):
        for iid in self.tree.selection():
            self._toggle_item(iid)

    def _select_full_access(self):
        self.checked_paths.clear()
        for g in self.filtered_games:
            if g.has_music_access or g.has_sprite_access:
                self.checked_paths.add(str(g.install_dir.resolve()).lower())
        self._populate_tree()

    def _select_all(self):
        for g in self.filtered_games:
            key = str(g.install_dir.resolve()).lower()
            self.checked_paths.add(key)
        self._populate_tree()

    def _deselect_all(self):
        self.checked_paths.clear()
        self._populate_tree()

    def _get_selected_games(self) -> list[SteamGame]:
        by_key = {str(g.install_dir.resolve()).lower(): g for g in self.games}
        chosen = [by_key[k] for k in self.checked_paths if k in by_key]
        if not chosen:
            for iid in self.tree.selection():
                if iid in by_key:
                    chosen.append(by_key[iid])
        return chosen

    def _inspect_selected_in_gallery(self):
        chosen = self._get_selected_games()
        if not chosen:
            self.messagebox.showinfo("Select a Game", "Click or check a Steam game first to inspect it in the Live Gallery Viewer.")
            return
        target = chosen[0].install_dir
        if self.on_inspect_in_gallery is not None:
            self.on_inspect_in_gallery(target)
        elif cae is not None:
            cae.CapcomArcExtractorWindow(self.app, initial_paths=[target])

    def _open_selected_game_dir(self):
        chosen = self._get_selected_games()
        if not chosen:
            return
        if os.name == "nt" and chosen[0].install_dir.is_dir():
            try:
                os.startfile(str(chosen[0].install_dir))
            except Exception:
                pass

    def _find_unreal_paks_dir(self, game_dir: Path) -> Optional[Path]:
        """Locate an Unreal Engine game's Content\\Paks directory (if present)."""
        try:
            for root, dirs, files in os.walk(game_dir):
                root_p = Path(root)
                try:
                    depth = len(root_p.relative_to(game_dir).parts)
                except ValueError:
                    depth = 0
                if depth > 4:
                    dirs[:] = []
                    continue
                dirs[:] = [d for d in dirs if d.lower() not in SKIP_DIR_NAMES]
                if root_p.name.lower() == "paks" and root_p.parent.name.lower() == "content":
                    return root_p
                for fn in files:
                    if fn.lower().endswith((".utoc", ".ucas")):
                        return root_p
        except Exception:
            pass
        return None

    def _launch_fmodel(self):
        # Check whether the currently selected game is actually Unreal Engine
        chosen = self._get_selected_games()
        paks_dir: Optional[Path] = None
        if len(chosen) == 1:
            g = chosen[0]
            eng_set = set(g.engines)
            is_unreal = bool(eng_set & {"Unreal", "Unreal/PAK", "Unreal IoStore (Encrypted)"})
            if is_unreal:
                paks_dir = self._find_unreal_paks_dir(g.install_dir)
            else:
                eng_label = ", ".join(g.engines[:3]) if g.engines else "Unknown format"
                if "SUPK" in eng_label:
                    hint = (
                        "This game uses a proprietary encrypted 3goo SUPK archive (.pk), not Unreal Engine.\n"
                        "To capture its decrypted sprites/textures, use RenderDoc (GPU frame capture)."
                    )
                elif "RE Engine" in eng_label:
                    hint = (
                        "This game uses Capcom's RE Engine (KPKA .pak), not Unreal Engine.\n"
                        "Use RE Engine tools (REE.PAK / REtool) instead of FModel."
                    )
                elif g.has_music_access or g.has_sprite_access:
                    hint = (
                        "This game is already directly supported by the built-in Rip button — "
                        "you don't need FModel for it."
                    )
                else:
                    hint = "FModel only loads Unreal Engine (.pak / .utoc / .ucas) directories."
                proceed = self.messagebox.askyesno(
                    "Not an Unreal Engine Game",
                    f"'{g.name}' is detected as: {eng_label}\n\n"
                    f"{hint}\n\n"
                    "FModel will not load this game's directory.\n"
                    "Open FModel anyway (e.g. for another Unreal Engine game)?",
                )
                if not proceed:
                    return

        fmodel = find_fmodel_exe()
        if not fmodel:
            if self.messagebox.askyesno(
                "Install FModel?",
                "FModel.exe was not found in tools\\FModel\\.\n\n"
                "Would you like to download and install FModel automatically into tools\\FModel\\ now?",
            ):
                self._append_log("[FModel] Downloading FModel into tools\\FModel\\...")

                def _dl_worker():
                    try:
                        import install_tools
                        exe = install_tools.ensure_fmodel(log=lambda m: self.after(0, lambda msg=m: self._append_log(msg)))
                    except Exception as exc:
                        self.after(0, lambda e=exc: self.messagebox.showerror("FModel Download Error", str(e)))
                        return
                    if exe and exe.is_file():
                        self.after(0, lambda p=exe: self._start_fmodel_process(p, paks_dir))
                    else:
                        self.after(
                            0,
                            lambda: self.messagebox.showwarning(
                                "FModel Download Failed",
                                "Could not download FModel automatically (check internet connection).\n\n"
                                "You can also download FModel.zip manually from https://github.com/4sval/FModel/releases "
                                "and extract it into tools\\FModel\\.",
                            ),
                        )

                threading.Thread(target=_dl_worker, daemon=True).start()
            return
        self._start_fmodel_process(fmodel, paks_dir)

    def _start_fmodel_process(self, fmodel: Path, paks_dir: Optional[Path] = None):
        if paks_dir and paks_dir.is_dir():
            try:
                self.clipboard_clear()
                self.clipboard_append(str(paks_dir))
                self.update_idletasks()
                self._append_log(f"[FModel] Copied Unreal Paks path to clipboard (Ctrl+V in FModel): {paks_dir}")
            except Exception:
                pass
        try:
            subprocess.Popen([str(fmodel)], cwd=str(fmodel.parent))
            self._append_log(f"[FModel] Launched {fmodel}")
        except Exception as exc:
            self.messagebox.showerror("FModel Launch Error", f"Could not launch FModel:\n{exc}")

    def _open_last_pdf_in_reader(self):
        if not self.last_pdf_path or not self.last_pdf_path.is_file():
            return
        if self.app is not None and hasattr(self.app, "open_in_reader"):
            self.app.open_in_reader(self.last_pdf_path)
        elif os.name == "nt":
            try:
                os.startfile(str(self.last_pdf_path))
            except Exception:
                pass

    def _open_in_sprite_studio(self):
        target = self.last_out_dir or Path(self.output_dir_var.get().strip() or str(DEFAULT_OUTPUT_ROOT))
        target.mkdir(parents=True, exist_ok=True)
        studio_py = DEFAULT_LIBRARY_ROOT / "Sprites" / "sprite_anatomy_studio.py"
        if studio_py.is_file():
            try:
                subprocess.Popen([sys.executable, str(studio_py), str(target)], creationflags=CREATE_NO_WINDOW)
                return
            except Exception:
                pass
        if os.name == "nt":
            try:
                os.startfile(str(target))
            except Exception:
                pass

    def _browse_output_dir(self):
        folder = self.filedialog.askdirectory(title="Select Output Folder for Steam Game Rips")
        if folder:
            self.output_dir_var.set(folder)

    def _open_output_dir(self):
        out = Path(self.output_dir_var.get().strip() or str(DEFAULT_OUTPUT_ROOT))
        out.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            try:
                os.startfile(str(out))
            except Exception:
                pass

    def _start_rip(self):
        if self.is_running:
            return
        targets = self._get_selected_games()
        if not targets:
            self.messagebox.showinfo("No Game Selected", "Check one or more Steam games (or click a game row) to rip.")
            return
        if not (
            self.want_music_var.get()
            or self.want_art_var.get()
            or self.want_sprites_var.get()
            or self.want_stages_var.get()
        ):
            self.messagebox.showwarning("Nothing Selected", "Enable at least one of Music, Artwork, Stages, or Spritesheets.")
            return

        out_root = Path(self.output_dir_var.get().strip() or str(DEFAULT_OUTPUT_ROOT))
        exp_mode = self.export_mode_var.get()
        want_music = bool(self.want_music_var.get()) and exp_mode != "pdf_only"
        want_art = bool(self.want_art_var.get()) or exp_mode == "pdf_only"
        want_sprites = bool(self.want_sprites_var.get()) and exp_mode != "pdf_only"
        want_stages = bool(self.want_stages_var.get()) and exp_mode != "pdf_only"
        stitch_sprites = bool(self.stitch_sprites_var.get())
        keep_frames = bool(self.keep_frames_var.get())
        include_sfx = bool(self.include_sfx_var.get())
        make_pdf = exp_mode in ("both", "pdf_only")
        overwrite = bool(self.overwrite_var.get())
        conv_raw = self.convert_audio_var.get().strip().lower()
        convert_fmt = "" if conv_raw in ("", "original") else conv_raw
        try:
            min_px = max(8, int(self.min_size_var.get()))
        except Exception:
            min_px = 48

        self.is_running = True
        self.cancel_event.clear()
        self.rip_btn.configure(state=self.tk.DISABLED)
        self.stop_btn.configure(state=self.tk.NORMAL)
        self.progress_var.set(0)
        self.pct_var.set("0%")
        self.status_var.set(f"Ripping {len(targets)} game(s)...")

        def _worker():
            tot_music = tot_art = tot_stages = tot_sprites = tot_sheets = 0
            last_pdf: Path | None = None
            last_out: Path | None = None
            total_games = len(targets)
            for idx, game in enumerate(targets, 1):
                if self.cancel_event.is_set():
                    break
                base_pct = int(((idx - 1) / total_games) * 100)

                def _prog(cur: int, tot: int, msg: str, _b=base_pct, _i=idx, _t=total_games):
                    frac = (cur / max(1, tot)) / _t
                    overall = min(99, int(_b + frac * 100))
                    self.ui_queue.put(("progress", (overall, f"[{_i}/{_t}] {msg}")))

                st = rip_game_assets(
                    game,
                    out_root,
                    want_music=want_music,
                    want_artwork=want_art,
                    want_sprites=want_sprites,
                    want_stages=want_stages,
                    stitch_spritesheets=stitch_sprites,
                    keep_individual_frames=keep_frames,
                    include_sfx=include_sfx,
                    convert_audio_fmt=convert_fmt,
                    make_pdf=make_pdf,
                    overwrite=overwrite,
                    min_image_size=min_px,
                    log_cb=lambda m: self.ui_queue.put(("log", m)),
                    progress_cb=_prog,
                    cancel_event=self.cancel_event,
                )
                tot_music += st.music_count
                tot_art += st.artwork_count
                tot_stages += st.stage_count
                tot_sprites += st.spritesheet_count
                tot_sheets += st.sequenced_sheets_built
                last_out = st.output_dir
                if st.pdf_path and st.pdf_path.is_file():
                    last_pdf = st.pdf_path

            sheet_txt = f" ({tot_sheets} move sheets)" if tot_sheets else ""
            summary = (
                f"Done — {tot_music} music, {tot_art} art, {tot_stages} stages, {tot_sprites} sprites{sheet_txt} -> {out_root}"
                if not self.cancel_event.is_set()
                else f"Stopped — {tot_music} music, {tot_art} art, {tot_stages} stages, {tot_sprites} sprites saved."
            )
            self.ui_queue.put(("rip_done", (summary, last_pdf, last_out)))

        threading.Thread(target=_worker, daemon=True).start()

    def _stop_rip(self):
        if self.is_running:
            self.cancel_event.set()
            self.status_var.set("Stopping after current file...")

    def run(self):
        if self._owns_root:
            self.top.mainloop()


# ---------------------------------------------------------------------------
# 6. Interactive Terminal Picker & CLI Entry Point
# ---------------------------------------------------------------------------

def run_interactive(default_output: Path) -> int:
    """Friendly interactive Steam Library browser & asset ripper."""
    print("=" * 72)
    print("  STEAM LIBRARY ASSET RIPPER — Music, Artwork & Spritesheets")
    print("=" * 72)
    print("Scanning your Steam libraries across all drives...")

    games = discover_all_steam_games(include_engine_scan=True)
    if not games:
        print("\nNo Steam games were auto-detected. You can still paste any game folder path!")
    else:
        print(f"\nFound {len(games)} installed Steam game(s):\n")
        for idx, g in enumerate(games, 1):
            eng = ", ".join(g.engines[:3]) if g.engines else "Generic"
            sz = format_size(g.size_bytes) if g.size_bytes else ""
            aid = g.app_id or "----"
            print(f"  [{idx:3d}] {g.name:<44} AppID:{aid:<8} {sz:<10} ({eng})")

    print("\nEnter a game NUMBER, AppID, partial NAME to search, a custom FOLDER path, or 'q' to quit:")
    choice = input("> ").strip()
    if not choice or choice.lower() in ("q", "quit", "exit"):
        return 0

    selected: SteamGame | None = None
    # 1. Exact number
    if choice.isdigit():
        num = int(choice)
        if 1 <= num <= len(games):
            selected = games[num - 1]
        else:
            # Maybe an AppID
            for g in games:
                if g.app_id == choice:
                    selected = g
                    break

    # 2. Custom folder path
    if selected is None:
        cand_path = Path(choice.strip('"'))
        if cand_path.is_dir():
            selected = SteamGame(
                app_id="",
                name=cand_path.name,
                install_dir=cand_path,
                library_root=cand_path.parent,
                engines=detect_game_engines(cand_path),
            )

    # 3. Substring name match
    if selected is None:
        matches = [g for g in games if choice.lower() in g.name.lower()]
        if len(matches) == 1:
            selected = matches[0]
        elif len(matches) > 1:
            print(f"\nMultiple matches for '{choice}':")
            for i, m in enumerate(matches, 1):
                print(f"  [{i}] {m.display_label}")
            sub = input("Pick number > ").strip()
            if sub.isdigit() and 1 <= int(sub) <= len(matches):
                selected = matches[int(sub) - 1]

    if selected is None:
        print(f"Could not find a game matching '{choice}'.")
        return 1

    print(f"\nSelected: {selected.display_label}")
    print("What would you like to extract?")
    print("  [1] Everything (Music + Artwork + Spritesheets)  [Default]")
    print("  [2] Music / OST only")
    print("  [3] Artwork only")
    print("  [4] Spritesheets only")
    print("  [5] Artwork + Spritesheets")
    mode = input("Choice [1-5] > ").strip() or "1"

    want_music = mode in ("1", "2")
    want_artwork = mode in ("1", "3", "5")
    want_sprites = mode in ("1", "4", "5")

    include_sfx = False
    if want_music:
        sfx_ans = input("Also include short Sound Effects (SFX / Voices)? [y/N] > ").strip().lower()
        include_sfx = sfx_ans in ("y", "yes")

    make_pdf = False
    if want_artwork:
        pdf_ans = input("Compile extracted Artwork into a 300 DPI Artbook PDF? [y/N] > ").strip().lower()
        make_pdf = pdf_ans in ("y", "yes")

    convert_fmt = ""
    if want_music and (find_external_audio_tool("vgmstream-cli") or find_external_audio_tool("ffmpeg")):
        conv_ans = input("Auto-convert WEM/FSB/HCA game audio to .wav? [Y/n] > ").strip().lower()
        if conv_ans in ("", "y", "yes"):
            convert_fmt = "wav"

    stats = rip_game_assets(
        selected,
        default_output,
        want_music=want_music,
        want_artwork=want_artwork,
        want_sprites=want_sprites,
        include_sfx=include_sfx,
        convert_audio_fmt=convert_fmt,
        make_pdf=make_pdf,
    )

    if os.name == "nt" and stats.output_dir.exists():
        open_ans = input("Open output folder in Windows Explorer? [Y/n] > ").strip().lower()
        if open_ans in ("", "y", "yes"):
            try:
                os.startfile(str(stats.output_dir))
            except Exception:
                pass
    return 0


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Pull Music, Artwork, and Spritesheets from any installed game in your Steam library.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python steam_asset_ripper.py                         (Interactive Steam library picker)\n"
            "  python steam_asset_ripper.py --list                  (List all installed Steam games)\n"
            "  python steam_asset_ripper.py --game \"Street Fighter\" --all\n"
            "  python steam_asset_ripper.py --appid 2361770 --artwork --sprites --make-pdf\n"
            "  python steam_asset_ripper.py --game \"Hollow Knight\" --music --convert-audio wav\n"
            "  python steam_asset_ripper.py --path \"F:\\SteamLibrary\\steamapps\\common\\MyGame\" --all\n"
        ),
    )
    p.add_argument("--gui", action="store_true", help="Launch the Steam Library Ripper desktop GUI.")
    p.add_argument("--list", action="store_true", help="List all detected installed Steam games and exit.")
    p.add_argument("--game", type=str, default="", help="Game name (or partial name) in your Steam library.")
    p.add_argument("--appid", type=str, default="", help="Steam AppID of the game to extract.")
    p.add_argument("--path", type=str, default="", help="Explicit path to any game folder.")
    p.add_argument("--all", action="store_true", help="Extract Music, Artwork, and Spritesheets (default if no filter given).")
    p.add_argument("--music", action="store_true", help="Extract Music / OST / Audio.")
    p.add_argument("--artwork", action="store_true", help="Extract Artwork / Illustrations / Steam Library Art.")
    p.add_argument("--sprites", action="store_true", help="Extract Character Spritesheets / Sequenced Move Sheets.")
    p.add_argument("--stages", action="store_true", help="Extract Stages / Backgrounds / Skyboxes.")
    p.add_argument("--no-stitch", action="store_true", help="Disable auto-stitching sequential frames into move sprite sheets.")
    p.add_argument("--keep-frames", action="store_true", help="Keep individual raw frames in Frames/ alongside stitched move sheets.")
    p.add_argument("--include-sfx", action="store_true", help="Include short SFX & voice clips alongside Music.")
    p.add_argument("--convert-audio", choices=["", "wav", "ogg", "mp3"], default="", help="Auto-convert WEM/FSB/HCA/ADX/XWMA via vgmstream-cli or ffmpeg.")
    p.add_argument("--make-pdf", action="store_true", help="Compile extracted Artwork into a 300 DPI Artbook PDF.")
    p.add_argument("--overwrite", action="store_true", help="Overwrite existing output files instead of adding _2 suffixes.")
    p.add_argument("--min-image-size", type=int, default=48, help="Minimum width/height in pixels for extracted images (default: 48).")
    p.add_argument("--output", type=str, default=str(DEFAULT_OUTPUT_ROOT), help=f"Output root directory (default: {DEFAULT_OUTPUT_ROOT}).")
    p.add_argument("--dry-run", action="store_true", help="Scan and report counts without writing files.")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    out_root = Path(args.output)

    if args.gui:
        panel = SteamLibraryRipperPanel()
        panel.run()
        return 0

    # Interactive mode if no target flags provided
    if not (args.list or args.game or args.appid or args.path):
        return run_interactive(out_root)

    if args.list:
        games = discover_all_steam_games(include_engine_scan=True)
        active = [g for g in games if not g.is_leftover]
        print(f"Detected {len(active)} installed Steam game(s) ({len(games) - len(active)} leftover folders hidden):\n")
        for idx, g in enumerate(active, 1):
            eng = ", ".join(g.engines[:3]) if g.engines else "Generic"
            sz = format_size(g.size_bytes) if g.size_bytes else ""
            aid = g.app_id or "----"
            print(f"  [{idx:3d}] {g.name:<44} AppID:{aid:<8} {sz:<9} {g.access_status}")
            print(f"        Engines: {eng} | {g.install_dir}")
        return 0

    target_game: SteamGame | None = None
    if args.path:
        p = Path(args.path)
        if not p.is_dir():
            print(f"Error: Folder not found: {p}", file=sys.stderr)
            return 1
        target_game = SteamGame(
            app_id="",
            name=p.name,
            install_dir=p,
            library_root=p.parent,
            engines=detect_game_engines(p),
        )
    else:
        games = discover_all_steam_games(include_engine_scan=False)
        if args.appid:
            for g in games:
                if g.app_id == args.appid.strip():
                    target_game = g
                    break
        elif args.game:
            q = args.game.strip().lower()
            exact = [g for g in games if g.name.lower() == q]
            partial = [g for g in games if q in g.name.lower()]
            matches = exact or partial
            if len(matches) == 1:
                target_game = matches[0]
            elif len(matches) > 1:
                print(f"Multiple Steam games matched '{args.game}'. Please be more specific or use --appid:")
                for m in matches:
                    print(f"  - {m.name} (AppID: {m.app_id})")
                return 1

        if target_game is None:
            print(f"Error: No installed Steam game matched --game='{args.game}' --appid='{args.appid}'. Run with --list to see installed games.", file=sys.stderr)
            return 1
        target_game.engines = detect_game_engines(target_game.install_dir)
        analyze_game_access(target_game)

    any_filter = args.music or args.artwork or args.sprites or args.stages
    want_music = args.all or args.music or not any_filter
    want_artwork = args.all or args.artwork or not any_filter
    want_sprites = args.all or args.sprites or not any_filter
    want_stages = args.all or args.stages or not any_filter

    rip_game_assets(
        target_game,
        out_root,
        want_music=want_music,
        want_artwork=want_artwork,
        want_sprites=want_sprites,
        want_stages=want_stages,
        stitch_spritesheets=not args.no_stitch,
        keep_individual_frames=args.keep_frames,
        include_sfx=args.include_sfx,
        convert_audio_fmt=args.convert_audio,
        make_pdf=args.make_pdf,
        overwrite=args.overwrite,
        min_image_size=args.min_image_size,
        dry_run=args.dry_run,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
