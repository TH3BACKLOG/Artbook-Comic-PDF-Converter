#!/usr/bin/env python3
"""
Portable Tool Bootstrapper for Artbook, Comic & Steam Game Studio.

Automatically checks for (and downloads when missing) the open-source companion
tools inside `<repo>/tools/`:
  1. FModel (`tools/FModel/FModel.exe`)         - Unreal Engine 4/5 (.pak/.ucas/.utoc) extractor
  2. vgmstream (`tools/vgmstream/vgmstream-cli.exe`) - Game audio decoder (.wem/.hca/.adx/.fsb/.xwb -> .wav)

Designed so the entire `Artbook-Comic-PDF-Converter` folder can be moved to
another PC/laptop (either copied directly or freshly cloned from GitHub) and
automatically self-provisioned on first run via `start.bat`.

Uses only the Python standard library (zero external dependencies).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable

APP_DIR = Path(__file__).resolve().parent
TOOLS_DIR = APP_DIR / "tools"

FMODEL_DIR = TOOLS_DIR / "FModel"
FMODEL_EXE = FMODEL_DIR / "FModel.exe"
FMODEL_API_URL = "https://api.github.com/repos/4sval/FModel/releases/latest"

VGMSTREAM_DIR = TOOLS_DIR / "vgmstream"
VGMSTREAM_EXE = VGMSTREAM_DIR / "vgmstream-cli.exe"
VGMSTREAM_API_URL = "https://api.github.com/repos/vgmstream/vgmstream/releases/latest"

USER_AGENT = "Artbook-Comic-PDF-Converter/1.0 (Portable Tool Bootstrapper)"


def _default_log(msg: str) -> None:
    print(msg, flush=True)


def _fetch_json(url: str, timeout: int = 20) -> dict:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/vnd.github+json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _download_file(url: str, dest: Path, timeout: int = 120) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp, open(dest, "wb") as out:
        shutil.copyfileobj(resp, out, length=1024 * 256)


def _safe_extract_zip(zip_path: Path, dest_dir: Path) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_resolved = dest_dir.resolve()
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            target = (dest_dir / member.filename).resolve()
            try:
                target.relative_to(dest_resolved)
            except ValueError:
                continue
            if member.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(member, "r") as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst, length=1024 * 256)


def _find_release_asset_url(
    api_url: str,
    matcher: Callable[[str], bool],
    timeout: int = 20,
) -> tuple[str, str]:
    """Query GitHub latest release API and return (tag_name, download_url)."""
    data = _fetch_json(api_url, timeout=timeout)
    tag = str(data.get("tag_name") or data.get("name") or "latest")
    for asset in data.get("assets", []):
        name = str(asset.get("name") or "")
        dl_url = str(asset.get("browser_download_url") or "")
        if dl_url and matcher(name.lower()):
            return tag, dl_url
    raise RuntimeError(f"No matching release asset found at {api_url} (tag={tag})")


def ensure_fmodel(
    force: bool = False,
    log: Callable[[str], None] = _default_log,
    timeout: int = 30,
) -> Path | None:
    """Ensure `tools/FModel/FModel.exe` exists; download from GitHub if missing."""
    if FMODEL_EXE.is_file() and not force:
        return FMODEL_EXE

    try:
        log("[tools] Checking latest FModel release (4sval/FModel)...")
        tag, dl_url = _find_release_asset_url(
            FMODEL_API_URL,
            lambda n: n == "fmodel.zip" or (n.endswith(".zip") and "fmodel" in n),
            timeout=timeout,
        )
        log(f"[tools] Downloading FModel ({tag})...")
        with tempfile.TemporaryDirectory(prefix="fmodel_dl_") as tmp:
            zip_path = Path(tmp) / "FModel.zip"
            _download_file(dl_url, zip_path, timeout=max(120, timeout))
            _safe_extract_zip(zip_path, FMODEL_DIR)

        if FMODEL_EXE.is_file():
            log(f"[tools] Installed FModel -> {FMODEL_EXE}")
            return FMODEL_EXE

        # Handle zips that nest FModel.exe inside a subfolder
        for found in FMODEL_DIR.rglob("FModel.exe"):
            shutil.move(str(found), str(FMODEL_EXE))
            log(f"[tools] Installed FModel -> {FMODEL_EXE}")
            return FMODEL_EXE

        log("[tools] Warning: FModel.zip extracted, but FModel.exe was not found.")
        return None
    except (urllib.error.URLError, TimeoutError, OSError, RuntimeError, zipfile.BadZipFile) as exc:
        log(f"[tools] Skipped FModel download (offline or network error): {exc}")
        return None


def ensure_vgmstream(
    force: bool = False,
    log: Callable[[str], None] = _default_log,
    timeout: int = 30,
) -> Path | None:
    """Ensure `tools/vgmstream/vgmstream-cli.exe` exists; download from GitHub if missing."""
    if VGMSTREAM_EXE.is_file() and not force:
        return VGMSTREAM_EXE

    try:
        log("[tools] Checking latest vgmstream release (vgmstream/vgmstream)...")
        tag, dl_url = _find_release_asset_url(
            VGMSTREAM_API_URL,
            lambda n: n == "vgmstream-win64.zip" or ("win64" in n and n.endswith(".zip") and "vgmstream" in n),
            timeout=timeout,
        )
        log(f"[tools] Downloading vgmstream-cli ({tag})...")
        with tempfile.TemporaryDirectory(prefix="vgmstream_dl_") as tmp:
            zip_path = Path(tmp) / "vgmstream-win64.zip"
            _download_file(dl_url, zip_path, timeout=max(120, timeout))
            _safe_extract_zip(zip_path, VGMSTREAM_DIR)

        if VGMSTREAM_EXE.is_file():
            log(f"[tools] Installed vgmstream-cli -> {VGMSTREAM_EXE}")
            return VGMSTREAM_EXE

        log("[tools] Warning: vgmstream-win64.zip extracted, but vgmstream-cli.exe was not found.")
        return None
    except (urllib.error.URLError, TimeoutError, OSError, RuntimeError, zipfile.BadZipFile) as exc:
        log(f"[tools] Skipped vgmstream download (offline or network error): {exc}")
        return None


def ensure_all_tools(
    force: bool = False,
    fmodel: bool = True,
    vgmstream: bool = True,
    log: Callable[[str], None] = _default_log,
) -> dict[str, Path | None]:
    """Ensure all portable tools are installed under `tools/`."""
    results: dict[str, Path | None] = {}
    if fmodel:
        results["fmodel"] = ensure_fmodel(force=force, log=log)
    if vgmstream:
        results["vgmstream"] = ensure_vgmstream(force=force, log=log)
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Install or verify portable ripping tools (FModel & vgmstream-cli) in tools/."
    )
    parser.add_argument("--check", action="store_true", help="Only report status without downloading.")
    parser.add_argument("--force", action="store_true", help="Re-download even if already installed.")
    parser.add_argument("--quiet", action="store_true", help="Suppress output when tools are already present.")
    parser.add_argument(
        "--non-blocking",
        action="store_true",
        help="Always exit 0 even if offline/download fails (used by start.bat).",
    )
    parser.add_argument("--fmodel-only", action="store_true", help="Only check/install FModel.")
    parser.add_argument("--vgmstream-only", action="store_true", help="Only check/install vgmstream-cli.")
    args = parser.parse_args(argv)

    want_fmodel = not args.vgmstream_only
    want_vgmstream = not args.fmodel_only

    if args.check:
        ok = True
        if want_fmodel:
            st = f"OK ({FMODEL_EXE})" if FMODEL_EXE.is_file() else "MISSING"
            print(f"FModel:    {st}")
            ok = ok and FMODEL_EXE.is_file()
        if want_vgmstream:
            st = f"OK ({VGMSTREAM_EXE})" if VGMSTREAM_EXE.is_file() else "MISSING"
            print(f"vgmstream: {st}")
            ok = ok and VGMSTREAM_EXE.is_file()
        return 0 if (ok or args.non_blocking) else 1

    already_ok = (not args.force) and (
        (not want_fmodel or FMODEL_EXE.is_file())
        and (not want_vgmstream or VGMSTREAM_EXE.is_file())
    )
    if already_ok:
        if not args.quiet:
            print("[tools] Portable tools already installed (FModel & vgmstream-cli).")
        return 0

    log_fn = (lambda _m: None) if args.quiet else _default_log
    results = ensure_all_tools(
        force=args.force,
        fmodel=want_fmodel,
        vgmstream=want_vgmstream,
        log=log_fn,
    )
    all_ok = all(v is not None for v in results.values())
    if args.non_blocking:
        return 0
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
