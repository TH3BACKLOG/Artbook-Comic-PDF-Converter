"""
Book, Manga & Artbook Translator Module
Provides ready-to-use foreign-to-English translation features:
1. Built-in Windows 10/11 Native OCR (Windows.Media.Ocr — zero external install, supports Japanese/English/French/etc.)
   with automatic fallback to EasyOCR or Tesseract if installed.
2. Smart Speech-Bubble & Caption Clustering (groups vertical manga columns & horizontal artbook captions).
3. Multi-Backend Translation:
   - Auto (Windows Native OCR + Batched Free Google Translate + Local Ollama Fallback)
   - Cloud (OCR + Google Translate / MyMemory fallback)
   - Local Offline AI (Windows Native OCR + Local Ollama LLM such as qwen3:8b / llama3.1:8b)
   - Ollama Vision Full-Page AI (Llama3.2-Vision / MiniCPM-V / Gemma)
4. In-Place Scanlation & Typesetting ('<Name> [English Translated].pdf') and Companion Reading Guides (.md & .txt).
"""

from __future__ import annotations

import atexit
import base64
import io
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
import numpy as np

# Disable decompression bomb limits for large scans / foldouts
Image.MAX_IMAGE_PIXELS = None

# Optional fast assembly via img2pdf if installed
HAS_IMG2PDF = False
try:
    import img2pdf
    logging.getLogger("img2pdf").setLevel(logging.ERROR)
    HAS_IMG2PDF = True
except ImportError:
    pass

# Check available PDF rendering engine (pypdfium2)
HAS_PDFIUM = False
try:
    import pypdfium2 as pdfium
    HAS_PDFIUM = True
except ImportError:
    pass

# Check available optional Python OCR engines
HAS_EASYOCR = False
_easyocr_reader = None
try:
    import easyocr
    HAS_EASYOCR = True
except ImportError:
    pass

HAS_PYTESSERACT = False
try:
    import pytesseract
    HAS_PYTESSERACT = True
except ImportError:
    pass

# In-memory translation cache so repeated character names / headers translate instantly
_TRANSLATION_CACHE: dict[tuple[str, str, str, str], str] = {}
_CACHE_LOCK = threading.Lock()

# Regex helpers for Japanese OCR normalization & non-translatable numeric tokens
_KATAKANA_HYPHEN_RE = re.compile(r"(?<=[\u30A0-\u30FF])[-‐‑‒–—](?=[\u3040-\u30FF\u3400-\u9FFF]|$|\s)")
_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", flags=re.DOTALL | re.IGNORECASE)
_HAS_LETTERS_RE = re.compile(r"[A-Za-z\u3040-\u30FF\u3400-\u9FFF\uAC00-\uD7AF\u00C0-\u024F]")

WIN_OCR_LANG_PREFS = {
    "ja": ["ja", "ja-JP"],
    "en": ["en-US", "en-GB", "en"],
    "fr": ["fr-FR", "fr-CA", "fr"],
    "es": ["es-ES", "es-MX", "es"],
    "de": ["de-DE", "de"],
    "ko": ["ko", "ko-KR"],
    "zh": ["zh-Hans-CN", "zh-CN", "zh-Hant-TW", "zh-TW", "zh"],
}


# ==============================================================================
# PERSISTENT WINDOWS 10/11 NATIVE WINRT OCR WORKER (ZERO EXTERNAL DEPENDENCIES)
# ==============================================================================

_WIN_OCR_PS_SCRIPT = r"""
[Console]::InputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$ErrorActionPreference = 'Stop'

Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Graphics.Imaging.BitmapDecoder,Windows.Foundation,ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$null = [Windows.Globalization.Language,Windows.Foundation,ContentType=WindowsRuntime]
$null = [Windows.Storage.Streams.IRandomAccessStream,Windows.Storage.Streams,ContentType=WindowsRuntime]

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    return $netTask.Result
}

$engines = @{}
$availTags = @([Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | ForEach-Object { $_.LanguageTag })

Write-Output (@{ status = 'ready'; languages = $availTags } | ConvertTo-Json -Compress)

while ($null -ne ($line = [Console]::In.ReadLine())) {
    $trimmed = $line.Trim()
    if ($trimmed -eq '' -or $trimmed -eq 'EXIT') { break }
    try {
        $req = $trimmed | ConvertFrom-Json
        if ($req.cmd -eq 'langs') {
            Write-Output (@{ ok = $true; languages = $availTags } | ConvertTo-Json -Compress)
            continue
        }

        $langTag = [string]$req.lang
        if (-not $engines.ContainsKey($langTag)) {
            $selectedEngine = $null
            foreach ($cand in @($langTag) + $availTags) {
                if (-not $cand) { continue }
                if ($cand -eq $langTag -or $cand.StartsWith($langTag + '-', [System.StringComparison]::OrdinalIgnoreCase)) {
                    $langObj = New-Object Windows.Globalization.Language($cand)
                    if ([Windows.Media.Ocr.OcrEngine]::IsLanguageSupported($langObj)) {
                        $selectedEngine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($langObj)
                        if ($null -ne $selectedEngine) { break }
                    }
                }
            }
            if ($null -eq $selectedEngine) {
                $selectedEngine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
            }
            if ($null -ne $selectedEngine) {
                $engines[$langTag] = $selectedEngine
            }
        }

        $eng = $engines[$langTag]
        if ($null -eq $eng) {
            Write-Output (@{ ok = $false; error = "OCR language '$langTag' is not installed in Windows." } | ConvertTo-Json -Compress)
            continue
        }

        $fs = [System.IO.File]::OpenRead([string]$req.path)
        $ras = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($fs)
        try {
            $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($ras)) ([Windows.Graphics.Imaging.BitmapDecoder])
            $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
            $ocrRes = Await ($eng.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        } finally {
            if ($null -ne $ras) { $ras.Dispose() }
            if ($null -ne $fs) { $fs.Dispose() }
        }

        $cjk = $langTag.StartsWith('ja') -or $langTag.StartsWith('zh')
        $sep = if ($cjk) { '' } else { ' ' }
        $outLines = New-Object System.Collections.Generic.List[object]
        foreach ($ln in $ocrRes.Lines) {
            if ($ln.Words.Count -eq 0) { continue }
            $x0 = 999999; $y0 = 999999; $x1 = 0; $y1 = 0
            $wordPieces = New-Object System.Collections.Generic.List[string]
            foreach ($w in $ln.Words) {
                $r = $w.BoundingRect
                if ($r.X -lt $x0) { $x0 = [int][Math]::Floor($r.X) }
                if ($r.Y -lt $y0) { $y0 = [int][Math]::Floor($r.Y) }
                if (($r.X + $r.Width) -gt $x1) { $x1 = [int][Math]::Ceiling($r.X + $r.Width) }
                if (($r.Y + $r.Height) -gt $y1) { $y1 = [int][Math]::Ceiling($r.Y + $r.Height) }
                $wordPieces.Add($w.Text)
            }
            $joined = [string]::Join($sep, $wordPieces)
            $outLines.Add(@{ text = $joined; box = @($x0, $y0, $x1, $y1) })
        }
        Write-Output (@{ ok = $true; lines = $outLines } | ConvertTo-Json -Compress -Depth 5)
    } catch {
        Write-Output (@{ ok = $false; error = $_.Exception.Message } | ConvertTo-Json -Compress)
    }
}
"""


class _WindowsOcrBridge:
    """Warm, windowless persistent PowerShell WinRT OCR worker for ~40ms/page OCR on Windows."""

    def __init__(self):
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._languages: list[str] | None = None
        self._supported = os.name == "nt"

    def _ensure_started_unlocked(self) -> bool:
        if not self._supported:
            return False
        if self._proc is not None and self._proc.poll() is None:
            return True

        self.close_unlocked()
        try:
            encoded_cmd = base64.b64encode(_WIN_OCR_PS_SCRIPT.encode("utf-16le")).decode("ascii")
            flags = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
            self._proc = subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded_cmd],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=flags,
            )
            ready_line = self._proc.stdout.readline().strip() if self._proc.stdout else ""
            if not ready_line:
                self.close_unlocked()
                return False
            banner = json.loads(ready_line)
            langs = banner.get("languages", [])
            self._languages = [str(x) for x in langs] if isinstance(langs, list) else ([str(langs)] if langs else [])
            return True
        except Exception:
            self.close_unlocked()
            return False

    def get_available_languages(self) -> list[str]:
        with self._lock:
            if self._languages is not None:
                return list(self._languages)
            if not self._ensure_started_unlocked():
                return []
            return list(self._languages or [])

    def recognize_file(self, image_path: Path, src_lang: str = "ja") -> list[dict]:
        with self._lock:
            if not self._ensure_started_unlocked():
                return []
            assert self._proc is not None and self._proc.stdin is not None and self._proc.stdout is not None

            prefs = WIN_OCR_LANG_PREFS.get(src_lang, [src_lang])
            chosen_lang = prefs[0]
            avail = self._languages or []
            for cand in prefs:
                for inst in avail:
                    if inst.lower() == cand.lower() or inst.lower().startswith(cand.lower() + "-"):
                        chosen_lang = inst
                        break
                else:
                    continue
                break

            payload = json.dumps({"cmd": "ocr", "path": str(image_path), "lang": chosen_lang}, ensure_ascii=False)
            try:
                self._proc.stdin.write(payload + "\n")
                self._proc.stdin.flush()
                resp_line = self._proc.stdout.readline().strip()
                if not resp_line:
                    self.close_unlocked()
                    return []
                resp = json.loads(resp_line)
                if not resp.get("ok"):
                    return []
                raw_lines = resp.get("lines") or []
                results = []
                for item in raw_lines:
                    txt = str(item.get("text", "")).strip()
                    box = item.get("box") or []
                    if not txt or len(box) != 4:
                        continue
                    txt = _normalize_ocr_text(txt, src_lang=src_lang)
                    x0, y0, x1, y1 = int(box[0]), int(box[1]), int(box[2]), int(box[3])
                    if (x1 - x0) < 6 or (y1 - y0) < 6:
                        continue
                    results.append({
                        "box": (x0, y0, x1, y1),
                        "text": txt,
                        "confidence": 0.92,
                    })
                return results
            except Exception:
                self.close_unlocked()
                return []

    def close_unlocked(self):
        if self._proc is not None:
            try:
                if self._proc.stdin:
                    self._proc.stdin.write("EXIT\n")
                    self._proc.stdin.flush()
            except Exception:
                pass
            try:
                self._proc.terminate()
            except Exception:
                pass
            self._proc = None

    def close(self):
        with self._lock:
            self.close_unlocked()


_WIN_OCR_BRIDGE = _WindowsOcrBridge()
atexit.register(_WIN_OCR_BRIDGE.close)


def _normalize_ocr_text(text: str, src_lang: str = "ja") -> str:
    """Cleans common Japanese/CJK OCR character quirks (e.g. katakana hyphen -> choonpu)."""
    cleaned = text.strip()
    if src_lang == "ja":
        cleaned = _KATAKANA_HYPHEN_RE.sub("ー", cleaned)
    return cleaned


def _cluster_ocr_lines_into_blocks(lines: list[dict], src_lang: str = "ja") -> list[dict]:
    """
    Merges adjacent OCR lines belonging to the same speech bubble or caption paragraph
    into unified bounding boxes so sentences translate coherently and typeset cleanly.
    Supports both horizontal paragraphs and vertical Japanese manga columns.
    """
    if len(lines) <= 1:
        return lines

    items = []
    for ln in lines:
        x0, y0, x1, y1 = ln["box"]
        w = max(1, x1 - x0)
        h = max(1, y1 - y0)
        is_vertical = (h > w * 1.65) and (len(ln["text"]) >= 2)
        items.append({
            "box": [x0, y0, x1, y1],
            "lines": [(x0, y0, x1, y1, ln["text"], is_vertical)],
            "confidence": ln.get("confidence", 0.9),
            "vertical": is_vertical,
        })

    # Iterative agglomerative merge of neighboring lines in the same speech bubble/caption
    merged_any = True
    while merged_any:
        merged_any = False
        n = len(items)
        for i in range(n):
            if merged_any:
                break
            for j in range(i + 1, n):
                ax0, ay0, ax1, ay1 = items[i]["box"]
                bx0, by0, bx1, by1 = items[j]["box"]
                aw, ah = max(1, ax1 - ax0), max(1, ay1 - ay0)
                bw, bh = max(1, bx1 - bx0), max(1, by1 - by0)

                # Vertical gap and horizontal overlap (stacked horizontal lines)
                v_gap = max(0, max(ay0, by0) - min(ay1, by1))
                h_overlap = max(0, min(ax1, bx1) - max(ax0, bx0))
                min_w = min(aw, bw)

                # Horizontal gap and vertical overlap (side-by-side vertical manga columns)
                h_gap = max(0, max(ax0, bx0) - min(ax1, bx1))
                v_overlap = max(0, min(ay1, by1) - max(ay0, by0))
                min_h = min(ah, bh)

                line_h_ref = min(ah / max(1, len(items[i]["lines"])), bh / max(1, len(items[j]["lines"])))
                col_w_ref = min(aw / max(1, len(items[i]["lines"])), bw / max(1, len(items[j]["lines"])))

                can_merge_horiz = (
                    not items[i]["vertical"]
                    and not items[j]["vertical"]
                    and v_gap <= max(14, int(line_h_ref * 0.85))
                    and (h_overlap >= min_w * 0.35 or abs(ax0 - bx0) <= max(20, int(line_h_ref * 1.2)))
                )
                can_merge_vert = (
                    items[i]["vertical"]
                    and items[j]["vertical"]
                    and h_gap <= max(18, int(col_w_ref * 1.15))
                    and (v_overlap >= min_h * 0.40 or abs(ay0 - by0) <= max(24, int(col_w_ref * 1.5)))
                )

                if can_merge_horiz or can_merge_vert:
                    items[i]["box"] = [min(ax0, bx0), min(ay0, by0), max(ax1, bx1), max(ay1, by1)]
                    items[i]["lines"].extend(items[j]["lines"])
                    items[i]["confidence"] = (items[i]["confidence"] + items[j]["confidence"]) / 2.0
                    items.pop(j)
                    merged_any = True
                    break

    joiner = "" if src_lang in ("ja", "zh") else " "
    clustered: list[dict] = []
    for blk in items:
        sub = blk["lines"]
        if blk["vertical"]:
            # Japanese vertical speech bubbles read right-to-left across columns
            sub.sort(key=lambda t: (-t[0], t[1]))
        else:
            sub.sort(key=lambda t: (t[1], t[0]))
        combined_text = joiner.join(t[4] for t in sub if t[4]).strip()
        if combined_text:
            clustered.append({
                "box": tuple(blk["box"]),
                "text": combined_text,
                "confidence": blk["confidence"],
            })

    # Sort blocks in natural reading order (top-to-bottom, right-to-left for ja else left-to-right)
    if src_lang == "ja":
        clustered.sort(key=lambda b: (b["box"][1] // 60, -b["box"][0]))
    else:
        clustered.sort(key=lambda b: (b["box"][1] // 60, b["box"][0]))
    return clustered


# ==============================================================================
# OLLAMA DISCOVERY, AUTO-START & TRANSLATION DIAGNOSTICS
# ==============================================================================

def find_ollama_executable() -> Path | None:
    """Locates ollama.exe on PATH or standard Windows installation folders."""
    which_hit = shutil.which("ollama")
    if which_hit:
        return Path(which_hit)
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe",
        Path(os.environ.get("PROGRAMFILES", "")) / "Ollama" / "ollama.exe",
    ]
    for c in candidates:
        if c.is_file():
            return c
    return None


def list_local_ollama_models() -> list[str]:
    """
    Lists locally downloaded Ollama models (via HTTP API if running, or ~/.ollama/models/manifests on disk).
    Excludes embedding-only and remote ':cloud' pointer stubs.
    """
    models: list[str] = []
    seen: set[str] = set()

    # 1. Try live Ollama server first
    try:
        req = urllib.request.Request("http://127.0.0.1:11434/api/tags")
        with urllib.request.urlopen(req, timeout=1.2) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            for m in data.get("models", []):
                name = str(m.get("name", "")).strip()
                if name and not name.endswith(":cloud") and "embed" not in name.lower() and name not in seen:
                    seen.add(name)
                    models.append(name)
    except Exception:
        pass

    # 2. Also inspect ~/.ollama/models/manifests/registry.ollama.ai on disk
    manifests_root = Path.home() / ".ollama" / "models" / "manifests" / "registry.ollama.ai"
    if manifests_root.is_dir():
        try:
            for mf in manifests_root.rglob("*"):
                if not mf.is_file():
                    continue
                rel = mf.relative_to(manifests_root).parts
                if len(rel) == 3 and rel[0] == "library":
                    model_id = f"{rel[1]}:{rel[2]}"
                elif len(rel) >= 3:
                    model_id = f"{rel[0]}/{rel[1]}:{rel[2]}"
                else:
                    continue
                if model_id.endswith(":cloud") or "embed" in model_id.lower():
                    continue
                if model_id not in seen:
                    seen.add(model_id)
                    models.append(model_id)
        except Exception:
            pass

    # Rank preferred translation-strong models first (qwen3, gemma, llama3, mistral, deepseek)
    def _rank(m: str) -> tuple[int, str]:
        low = m.lower()
        if "qwen3:" in low or low.startswith("qwen3:") or low.startswith("qwen2.5"):
            return (0, low)
        if "gemma" in low:
            return (1, low)
        if "llama3" in low:
            return (2, low)
        if "vision" in low or "vl" in low or "minicpm" in low or "llava" in low:
            return (3, low)
        if "deepseek" in low:
            return (4, low)
        return (5, low)

    models.sort(key=_rank)
    return models


def is_ollama_running() -> bool:
    """Checks whether local Ollama HTTP API is reachable on port 11434."""
    try:
        req = urllib.request.Request("http://127.0.0.1:11434/api/tags")
        with urllib.request.urlopen(req, timeout=1.2) as resp:
            return resp.status == 200
    except Exception:
        return False


def ensure_ollama_running(wait_seconds: float = 5.0) -> tuple[bool, str]:
    """Starts 'ollama serve' windowlessly if Ollama is installed and not yet running."""
    if is_ollama_running():
        return True, "Ollama server is running on 127.0.0.1:11434."

    exe = find_ollama_executable()
    if exe is None:
        return False, "Ollama executable not found on this PC."

    try:
        flags = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
        subprocess.Popen(
            [str(exe), "serve"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
        )
        deadline = time.time() + wait_seconds
        while time.time() < deadline:
            if is_ollama_running():
                return True, "Started Ollama local AI server successfully."
            time.sleep(0.35)
        return False, "Launched 'ollama serve', but port 11434 did not respond within timeout."
    except Exception as err:
        return False, f"Failed to launch Ollama: {err}"


def get_recommended_ollama_model() -> str:
    """Returns the best locally installed Ollama model for translation, or sensible default."""
    models = list_local_ollama_models()
    return models[0] if models else "qwen3:8b"


def get_translator_diagnostics(check_cloud: bool = False) -> dict:
    """
    Inspects available OCR engines, Windows OCR language packs, Ollama models,
    and optional cloud translation connectivity for UI status display.
    """
    win_langs = _WIN_OCR_BRIDGE.get_available_languages() if os.name == "nt" else []
    ocr_engines: list[str] = []
    if win_langs:
        ocr_engines.append(f"Windows Native OCR ({', '.join(win_langs)})")
    if HAS_EASYOCR:
        ocr_engines.append("EasyOCR")
    if HAS_PYTESSERACT:
        ocr_engines.append("Tesseract OCR")

    ollama_exe = find_ollama_executable()
    ollama_models = list_local_ollama_models()
    ollama_up = is_ollama_running()

    cloud_ok = True
    if check_cloud:
        sample = free_translate_text("テスト", src="ja", dest="en")
        cloud_ok = bool(sample) and not sample.startswith("[Translation Error")

    return {
        "ocr_ready": len(ocr_engines) > 0,
        "ocr_engines": ocr_engines,
        "win_ocr_languages": win_langs,
        "has_japanese_ocr": any(l.lower().startswith("ja") for l in win_langs) or HAS_EASYOCR,
        "cloud_ready": cloud_ok,
        "ollama_installed": ollama_exe is not None,
        "ollama_path": str(ollama_exe) if ollama_exe else "",
        "ollama_running": ollama_up,
        "ollama_models": ollama_models,
        "recommended_ollama_model": ollama_models[0] if ollama_models else "qwen3:8b",
    }


# ==============================================================================
# TEXT & VISION TRANSLATION ENGINES
# ==============================================================================

def get_available_font(size: int = 14, bold: bool = True) -> ImageFont.ImageFont:
    """
    Finds a suitable comic / readable font for scanlation typesetting.
    Checks Windows font directory for Comic Sans MS, Segoe UI, or Arial.
    """
    font_candidates = [
        r"C:\Windows\Fonts\comicbd.ttf" if bold else r"C:\Windows\Fonts\comic.ttf",
        r"C:\Windows\Fonts\comic.ttf",
        r"C:\Windows\Fonts\segoeuib.ttf" if bold else r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\arialbd.ttf" if bold else r"C:\Windows\Fonts\arial.ttf",
        r"C:\Windows\Fonts\arial.ttf",
    ]
    for fp in font_candidates:
        if os.path.exists(fp):
            try:
                return ImageFont.truetype(fp, size=size)
            except Exception:
                continue
    try:
        return ImageFont.load_default(size=size)
    except Exception:
        return ImageFont.load_default()


def _clean_llm_translation(raw: str) -> str:
    """Strips <think> reasoning tags and markdown quotes from local LLM outputs."""
    cleaned = _THINK_BLOCK_RE.sub("", raw or "").strip()
    if cleaned.startswith("```") and cleaned.endswith("```"):
        lines = cleaned.splitlines()
        if len(lines) >= 3:
            cleaned = "\n".join(lines[1:-1]).strip()
    return cleaned.strip().strip('"').strip("“”")


def free_translate_text(text: str, src: str = "ja", dest: str = "en") -> str:
    """
    Translates text using Google's public translation endpoint (with MyMemory fallback),
    requiring zero API keys and caching repeated phrases in memory.
    """
    clean_text = text.strip()
    if not clean_text:
        return ""
    if not _HAS_LETTERS_RE.search(clean_text):
        return clean_text

    cache_key = ("cloud", src, dest, clean_text)
    with _CACHE_LOCK:
        cached = _TRANSLATION_CACHE.get(cache_key)
    if cached is not None:
        return cached

    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

    # Primary: Google gtx endpoint
    try:
        params = {"client": "gtx", "sl": src, "tl": dest, "dt": "t", "q": clean_text}
        url = f"https://translate.googleapis.com/translate_a/single?{urllib.parse.urlencode(params)}"
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            translated = "".join(chunk[0] for chunk in data[0] if chunk and chunk[0]).strip()
            if translated:
                with _CACHE_LOCK:
                    _TRANSLATION_CACHE[cache_key] = translated
                return translated
    except Exception as primary_err:
        # Secondary fallback: MyMemory public translation API
        try:
            mm_params = {"q": clean_text[:480], "langpair": f"{src}|{dest}"}
            mm_url = f"https://api.mymemory.translated.net/get?{urllib.parse.urlencode(mm_params)}"
            req2 = urllib.request.Request(mm_url, headers=headers)
            with urllib.request.urlopen(req2, timeout=8) as resp2:
                mm_data = json.loads(resp2.read().decode("utf-8"))
                mm_text = str(mm_data.get("responseData", {}).get("translatedText", "")).strip()
                if mm_text and "MYMEMORY WARNING" not in mm_text.upper():
                    with _CACHE_LOCK:
                        _TRANSLATION_CACHE[cache_key] = mm_text
                    return mm_text
        except Exception:
            pass
        return f"[Translation Error: {primary_err}]"

    return clean_text


def free_translate_batch(texts: list[str], src: str = "ja", dest: str = "en") -> list[str]:
    """
    Translates a list of text blocks from a page in a single batched request when possible,
    falling back seamlessly to individual block translation if separator alignment differs.
    """
    if not texts:
        return []
    if len(texts) == 1:
        return [free_translate_text(texts[0], src=src, dest=dest)]

    results: list[str | None] = [None] * len(texts)
    missing_indices: list[int] = []

    for idx, t in enumerate(texts):
        clean = t.strip()
        if not clean or not _HAS_LETTERS_RE.search(clean):
            results[idx] = clean
            continue
        cache_key = ("cloud", src, dest, clean)
        with _CACHE_LOCK:
            cached = _TRANSLATION_CACHE.get(cache_key)
        if cached is not None:
            results[idx] = cached
        else:
            missing_indices.append(idx)

    if not missing_indices:
        return [r or "" for r in results]

    # Batch up to ~1800 characters in one HTTP call using newline-delimited numbered markers
    sep_join = "\n\n[[#]]\n\n"
    joined = sep_join.join(texts[i].strip() for i in missing_indices)
    if len(joined) <= 2200 and len(missing_indices) > 1:
        batch_out = free_translate_text(joined, src=src, dest=dest)
        if not batch_out.startswith("[Translation Error"):
            parts = re.split(r"\s*\[\[\s*#\s*\]\]\s*", batch_out)
            if len(parts) == len(missing_indices):
                for idx, trans_part in zip(missing_indices, parts):
                    clean_trans = trans_part.strip()
                    results[idx] = clean_trans
                    with _CACHE_LOCK:
                        _TRANSLATION_CACHE[("cloud", src, dest, texts[idx].strip())] = clean_trans
                return [r or "" for r in results]

    # Fallback: per-item translation
    for idx in missing_indices:
        results[idx] = free_translate_text(texts[idx], src=src, dest=dest)
    return [r or "" for r in results]


def ollama_translate_texts(
    texts: list[str],
    src: str = "ja",
    dest: str = "en",
    model: str = "",
) -> list[str]:
    """
    Translates OCR-extracted text blocks locally using an installed Ollama LLM (e.g. qwen3:8b, llama3.1:8b).
    """
    if not texts:
        return []

    chosen_model = (model or "").strip() or get_recommended_ollama_model()
    if not is_ollama_running():
        ensure_ollama_running(wait_seconds=4.5)

    lang_names = {
        "ja": "Japanese",
        "ko": "Korean",
        "zh": "Chinese",
        "en": "English",
        "es": "Spanish",
        "fr": "French",
        "de": "German",
    }
    src_name = lang_names.get(src, src)
    dest_name = lang_names.get(dest, dest)

    out_list: list[str] = []
    for raw_t in texts:
        clean_t = raw_t.strip()
        if not clean_t or not _HAS_LETTERS_RE.search(clean_t):
            out_list.append(clean_t)
            continue

        cache_key = (f"ollama:{chosen_model}", src, dest, clean_t)
        with _CACHE_LOCK:
            cached = _TRANSLATION_CACHE.get(cache_key)
        if cached is not None:
            out_list.append(cached)
            continue

        prompt = (
            f"Translate the following {src_name} comic/artbook text into natural, concise {dest_name}. "
            f"Output ONLY the {dest_name} translation with no explanations, notes, or quotes:\n\n{clean_t}"
        )
        payload = {
            "model": chosen_model,
            "prompt": prompt,
            "stream": False,
            "think": False,
            "options": {"temperature": 0.2},
        }
        try:
            req = urllib.request.Request(
                "http://127.0.0.1:11434/api/generate",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                translated = _clean_llm_translation(data.get("response", ""))
                if translated:
                    with _CACHE_LOCK:
                        _TRANSLATION_CACHE[cache_key] = translated
                    out_list.append(translated)
                    continue
        except Exception as err:
            out_list.append(f"[Ollama Error ({chosen_model}): {err}]")
            continue

        out_list.append(clean_t)

    return out_list


def ollama_translate_image(image_input, prompt: str = None, model: str = "") -> str:
    """
    Sends an image page (Path or PIL Image) to a local Ollama instance with a Vision model.
    """
    chosen_model = (model or "").strip() or get_recommended_ollama_model()
    if not is_ollama_running():
        ensure_ollama_running(wait_seconds=4.5)

    if prompt is None:
        prompt = (
            "You are an expert translator specializing in Japanese artbooks, manga, and video game developer commentary. "
            "Examine this page carefully. Transcribe any Japanese text (titles, lore, character bios, captions, dialogue) "
            "and provide an accurate, natural English translation. "
            "Format your response cleanly with headings for each section or text block."
        )

    try:
        if isinstance(image_input, (str, Path)):
            with open(image_input, "rb") as f:
                encoded_image = base64.b64encode(f.read()).decode("utf-8")
        elif isinstance(image_input, Image.Image):
            buf = io.BytesIO()
            image_input.convert("RGB").save(buf, format="JPEG", quality=90)
            encoded_image = base64.b64encode(buf.getvalue()).decode("utf-8")
        else:
            return "[Error: Invalid image input]"

        payload = {
            "model": chosen_model,
            "prompt": prompt,
            "images": [encoded_image],
            "stream": False,
            "think": False,
        }

        req = urllib.request.Request(
            "http://127.0.0.1:11434/api/generate",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=90) as resp:
            result = json.loads(resp.read().decode("utf-8"))
            return _clean_llm_translation(result.get("response", ""))
    except Exception as e:
        return f"[Ollama Error: Could not run vision model '{chosen_model}' at 127.0.0.1:11434 ({e})]"


# ==============================================================================
# OCR BOUNDING BOX DETECTION (EASYOCR / WINDOWS NATIVE WINRT OCR / TESSERACT)
# ==============================================================================

def ocr_detect_boxes(image_input, src_lang: str = "ja", cluster_bubbles: bool = True) -> list[dict]:
    """
    Detects text and bounding boxes in an image (Path, str, or PIL Image).
    Returns list of dicts: [{'box': (x0, y0, x1, y1), 'text': str, 'confidence': float}]
    Automatically uses EasyOCR -> Windows 10/11 Native OCR -> Pytesseract.
    """
    boxes: list[dict] = []

    opened_from_disk = False
    temp_png_path: Path | None = None
    disk_path: Path | None = None

    if isinstance(image_input, (str, Path)):
        disk_path = Path(image_input)
        with Image.open(disk_path) as raw_im:
            raw_im.load()
            img = raw_im.copy()
        opened_from_disk = True
    elif isinstance(image_input, Image.Image):
        img = image_input
    else:
        return []

    try:
        # 1. Try EasyOCR if installed
        global _easyocr_reader
        if HAS_EASYOCR:
            try:
                if _easyocr_reader is None:
                    _easyocr_reader = easyocr.Reader([src_lang if src_lang in ("ja", "ko", "zh") else "ja", "en"], gpu=False)
                easyocr_target = str(disk_path) if disk_path else np.array(img.convert("RGB"))
                results = _easyocr_reader.readtext(easyocr_target)
                for bbox, text, conf in results:
                    if not text.strip() or conf < 0.2:
                        continue
                    xs = [pt[0] for pt in bbox]
                    ys = [pt[1] for pt in bbox]
                    x0, y0, x1, y1 = int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys))
                    boxes.append({
                        "box": (x0, y0, x1, y1),
                        "text": _normalize_ocr_text(text, src_lang=src_lang),
                        "confidence": float(conf),
                    })
                if boxes:
                    return _cluster_ocr_lines_into_blocks(boxes, src_lang=src_lang) if cluster_bubbles else boxes
            except Exception:
                pass

        # 2. Built-in Windows 10/11 Native WinRT OCR (zero external install, supports Japanese/English/French/etc.)
        if os.name == "nt":
            ocr_file = disk_path
            if ocr_file is None or ocr_file.suffix.lower() not in (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"):
                fd, tmp_name = tempfile.mkstemp(prefix="winocr_", suffix=".png")
                os.close(fd)
                temp_png_path = Path(tmp_name)
                img.convert("RGB").save(temp_png_path, format="PNG")
                ocr_file = temp_png_path

            win_lines = _WIN_OCR_BRIDGE.recognize_file(ocr_file, src_lang=src_lang)
            if win_lines:
                return _cluster_ocr_lines_into_blocks(win_lines, src_lang=src_lang) if cluster_bubbles else win_lines

        # 3. Try Pytesseract if installed
        if HAS_PYTESSERACT:
            try:
                tess_map = {"ja": "jpn", "ko": "kor", "zh": "chi_sim", "fr": "fra", "es": "spa", "de": "deu"}
                tess_lang = tess_map.get(src_lang, "eng")
                data = pytesseract.image_to_data(img, lang=tess_lang, output_type=pytesseract.Output.DICT)
                n_boxes = len(data["text"])
                for i in range(n_boxes):
                    text = data["text"][i].strip()
                    conf = int(data["conf"][i])
                    if not text or conf < 30:
                        continue
                    x, y, w, h = data["left"][i], data["top"][i], data["width"][i], data["height"][i]
                    if w < 10 or h < 10:
                        continue
                    boxes.append({
                        "box": (x, y, x + w, y + h),
                        "text": _normalize_ocr_text(text, src_lang=src_lang),
                        "confidence": conf / 100.0,
                    })
                if boxes:
                    return _cluster_ocr_lines_into_blocks(boxes, src_lang=src_lang) if cluster_bubbles else boxes
            except Exception:
                pass
    finally:
        if temp_png_path is not None and temp_png_path.exists():
            try:
                temp_png_path.unlink()
            except Exception:
                pass
        if opened_from_disk:
            try:
                img.close()
            except Exception:
                pass

    return boxes


# Alias for reader TTS OCR fallback
detect_text_bubbles = ocr_detect_boxes


# ==============================================================================
# IN-PLACE BUBBLE CLEANING & TYPESETTING
# ==============================================================================

def sample_background_color(img: Image.Image, box: tuple[int, int, int, int]) -> tuple[int, int, int]:
    """
    Samples median background color along the perimeter of the bounding box
    (median resists dark ink strokes crossing box edges).
    """
    x0, y0, x1, y1 = box
    w, h = img.size
    margin = 3
    bx0, by0 = max(0, x0 - margin), max(0, y0 - margin)
    bx1, by1 = min(w - 1, x1 + margin), min(h - 1, y1 + margin)

    pixels: list[tuple[int, int, int]] = []
    step_x = max(1, (bx1 - bx0) // 14)
    step_y = max(1, (by1 - by0) // 14)
    for x in range(bx0, bx1 + 1, step_x):
        pixels.append(img.getpixel((x, by0))[:3])
        pixels.append(img.getpixel((x, by1))[:3])
    for y in range(by0, by1 + 1, step_y):
        pixels.append(img.getpixel((bx0, y))[:3])
        pixels.append(img.getpixel((bx1, y))[:3])

    if not pixels:
        return (255, 255, 255)

    rs = sorted(p[0] for p in pixels)
    gs = sorted(p[1] for p in pixels)
    bs = sorted(p[2] for p in pixels)
    mid = len(pixels) // 2
    med_r, med_g, med_b = rs[mid], gs[mid], bs[mid]

    lum = 0.299 * med_r + 0.587 * med_g + 0.114 * med_b
    if lum > 205:
        return (255, 255, 255)
    if lum < 45:
        return (12, 12, 14)
    return (med_r, med_g, med_b)


def fit_and_draw_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    box: tuple[int, int, int, int],
    bg_color: tuple[int, int, int],
):
    """
    Fits and renders translated English text inside the bounding box.
    Automatically wraps lines, scales font size to fit, and adds subtle contrast stroke.
    """
    x0, y0, x1, y1 = box
    bw = max(14, x1 - x0)
    bh = max(14, y1 - y0)
    pad = max(2, min(6, min(bw, bh) // 12))
    avail_w = max(8, bw - pad * 2)
    avail_h = max(8, bh - pad * 2)

    lum = 0.299 * bg_color[0] + 0.587 * bg_color[1] + 0.114 * bg_color[2]
    text_color = (10, 10, 12) if lum > 132 else (252, 252, 255)
    stroke_color = (255, 255, 255) if lum > 132 else (0, 0, 0)

    best_font = None
    best_lines: list[str] = []
    best_line_height = 0

    max_font_size = min(42, max(10, bh - 2))
    for fsize in range(max_font_size, 7, -1):
        font = get_available_font(size=fsize, bold=True)
        words = text.split()
        if not words:
            break
        lines: list[str] = []
        cur_line: list[str] = []
        too_wide_word = False

        for word in words:
            test_line = " ".join(cur_line + [word])
            bbox = font.getbbox(test_line)
            w = bbox[2] - bbox[0]
            if w <= avail_w:
                cur_line.append(word)
            else:
                if cur_line:
                    lines.append(" ".join(cur_line))
                    w_bbox = font.getbbox(word)
                    if (w_bbox[2] - w_bbox[0]) > avail_w and fsize > 9:
                        too_wide_word = True
                        break
                    cur_line = [word]
                else:
                    if fsize > 9:
                        too_wide_word = True
                        break
                    lines.append(word)
                    cur_line = []

        if too_wide_word:
            continue
        if cur_line:
            lines.append(" ".join(cur_line))

        line_bbox = font.getbbox("Ay")
        line_h = (line_bbox[3] - line_bbox[1]) + max(2, fsize // 6)
        total_h = len(lines) * line_h

        if total_h <= avail_h and lines:
            best_font = font
            best_lines = lines
            best_line_height = line_h
            break

    if not best_font or not best_lines:
        best_font = get_available_font(size=8, bold=True)
        # Character-wrap fallback for very narrow vertical strips
        chars_per_line = max(3, avail_w // 6)
        best_lines = [text[i : i + chars_per_line] for i in range(0, len(text), chars_per_line)]
        max_lines = max(1, avail_h // 10)
        best_lines = best_lines[:max_lines]
        best_line_height = 10

    total_text_h = len(best_lines) * best_line_height
    start_y = y0 + pad + max(0, (avail_h - total_text_h) // 2)
    use_stroke = 1 if (65 < lum < 220) else 0

    for i, line in enumerate(best_lines):
        line_bbox = best_font.getbbox(line)
        lw = line_bbox[2] - line_bbox[0]
        start_x = x0 + pad + max(0, (avail_w - lw) // 2)
        draw.text(
            (start_x, start_y + i * best_line_height),
            line,
            fill=text_color,
            font=best_font,
            stroke_width=use_stroke,
            stroke_fill=stroke_color if use_stroke else None,
        )


def replace_text_in_image(
    image: Image.Image,
    translated_blocks: list[dict],
) -> Image.Image:
    """
    Erases source text in bounding boxes and typesets translated text in-place.
    """
    img_out = image.convert("RGB")
    draw = ImageDraw.Draw(img_out)
    w, h = img_out.size

    for block in translated_blocks:
        box = block.get("box")
        eng_text = block.get("translated_text", "").strip()
        orig_text = block.get("original_text", "").strip()
        if not box or not eng_text or eng_text.startswith("[Translation Error") or eng_text.startswith("[Ollama Error"):
            continue
        if eng_text == orig_text and not _HAS_LETTERS_RE.search(orig_text):
            continue

        x0, y0, x1, y1 = box
        # Slight 2px clean pad so glyph anti-aliasing fringes are completely erased
        clean_box = (max(0, x0 - 2), max(0, y0 - 2), min(w, x1 + 2), min(h, y1 + 2))
        bg = sample_background_color(img_out, clean_box)
        draw.rectangle(clean_box, fill=bg)

        # If source box was a tall skinny vertical Japanese column, widen slightly within white bubble if safe
        draw_box = clean_box
        bw = clean_box[2] - clean_box[0]
        bh = clean_box[3] - clean_box[1]
        if bh > bw * 2.0 and bw < 85:
            extra_x = min(24, bw // 2)
            cand_box = (max(0, clean_box[0] - extra_x), clean_box[1], min(w, clean_box[2] + extra_x), clean_box[3])
            if sample_background_color(img_out, cand_box) == bg:
                draw_box = cand_box

        fit_and_draw_text(draw, eng_text, draw_box, bg)

    return img_out


# ==============================================================================
# PAGE & DOCUMENT TRANSLATION PIPELINES
# ==============================================================================

def translate_page(
    image_input,
    src_lang: str = "ja",
    dest_lang: str = "en",
    engine: str = "auto",
    ollama_model: str = "",
    page_name: str = "",
) -> dict:
    """
    Translates a single image page (Path, str, or PIL Image).
    Engines:
      - 'auto': OCR (Windows Native / EasyOCR / Tesseract) + Batched Google Translate (with Ollama fallback)
      - 'cloud': OCR + Batched Google Translate
      - 'ollama_ocr': OCR + Local Ollama Text LLM (e.g. qwen3:8b, llama3.1:8b) — supports in-place bubble typesetting!
      - 'ollama': Full-Page Ollama Vision AI (for companion guides with vision models)
    """
    name = page_name or (image_input.name if isinstance(image_input, Path) else "Page")
    chosen_model = (ollama_model or "").strip() or get_recommended_ollama_model()

    result = {
        "page_name": name,
        "original_text": "",
        "translated_text": "",
        "engine_used": engine,
        "blocks": [],
    }

    # 1. Pure Full-Page Ollama Vision Mode
    if engine == "ollama":
        res = ollama_translate_image(image_input, model=chosen_model)
        result["translated_text"] = res
        result["engine_used"] = f"Ollama Vision ({chosen_model})"
        return result

    # 2. Extract speech bubbles / text blocks via OCR
    boxes = ocr_detect_boxes(image_input, src_lang=src_lang)
    if boxes:
        orig_pieces = [b["text"] for b in boxes]
        if engine == "ollama_ocr":
            trans_pieces = ollama_translate_texts(orig_pieces, src=src_lang, dest=dest_lang, model=chosen_model)
            used_label = f"OCR + Ollama ({chosen_model})"
        else:
            trans_pieces = free_translate_batch(orig_pieces, src=src_lang, dest=dest_lang)
            used_label = "OCR + Google Translate"
            # Automatic offline fallback to local Ollama if cloud is unreachable
            if engine == "auto" and any(tp.startswith("[Translation Error") for tp in trans_pieces):
                if find_ollama_executable() and list_local_ollama_models():
                    trans_pieces = ollama_translate_texts(orig_pieces, src=src_lang, dest=dest_lang, model=chosen_model)
                    used_label = f"OCR + Offline Ollama ({chosen_model})"

        translated_blocks = []
        for b, txt, trans in zip(boxes, orig_pieces, trans_pieces):
            translated_blocks.append({
                "box": b["box"],
                "original_text": txt,
                "translated_text": trans,
            })

        result["original_text"] = "\n".join(orig_pieces)
        result["translated_text"] = "\n".join(trans_pieces)
        result["blocks"] = translated_blocks
        result["engine_used"] = used_label
        return result

    # 3. No text boxes detected on this page (e.g. pure illustration spread)
    result["translated_text"] = "(No text detected on this page — artwork / illustration page)"
    result["engine_used"] = "OCR (No Text on Page)"
    return result


def translate_and_typeset_image(
    image_input,
    src_lang: str = "ja",
    dest_lang: str = "en",
    engine: str = "auto",
    ollama_model: str = "",
    page_name: str = "",
) -> tuple[Image.Image, dict]:
    """
    Loads an image (Path, str, or PIL Image), translates detected text boxes,
    and returns the modified scanlated Image + translation metadata dict.
    """
    if isinstance(image_input, (str, Path)):
        with Image.open(image_input) as raw_im:
            raw_im.load()
            img = raw_im.copy()
    elif isinstance(image_input, Image.Image):
        img = image_input.copy()
    else:
        raise ValueError("Invalid image input type")

    # Note: Full-page 'ollama' vision doesn't return bounding boxes, so upgrade to 'ollama_ocr' for in-place typesetting
    effective_engine = "ollama_ocr" if engine == "ollama" else engine

    trans_data = translate_page(
        image_input,
        src_lang=src_lang,
        dest_lang=dest_lang,
        engine=effective_engine,
        ollama_model=ollama_model,
        page_name=page_name,
    )

    blocks = trans_data.get("blocks", [])
    if blocks:
        try:
            scanlated_img = replace_text_in_image(img, blocks)
            return scanlated_img, trans_data
        finally:
            img.close()

    rgb_copy = img.convert("RGB")
    img.close()
    return rgb_copy, trans_data


# ==============================================================================
# PDF TRANSLATION ENGINE (pypdfium2)
# ==============================================================================

def get_pdf_page_count(pdf_path: Path) -> int:
    """Returns the total number of pages in a PDF file."""
    if not HAS_PDFIUM:
        return 0
    doc = None
    try:
        doc = pdfium.PdfDocument(str(pdf_path))
        return len(doc)
    except Exception:
        return 0
    finally:
        if doc is not None:
            try:
                doc.close()
            except Exception:
                pass


def render_pdf_page_to_image(doc_or_path, page_idx: int, dpi: int = 200) -> Image.Image:
    """Renders a single PDF page to a PIL Image at the given DPI, closing handles cleanly."""
    if not HAS_PDFIUM:
        raise RuntimeError("pypdfium2 is required to render and translate PDF pages. Run 'pip install pypdfium2'.")
    scale = dpi / 72.0
    if isinstance(doc_or_path, (str, Path)):
        doc = pdfium.PdfDocument(str(doc_or_path))
        try:
            page = doc[page_idx]
            try:
                bmp = page.render(scale=scale)
                try:
                    return bmp.to_pil()
                finally:
                    bmp.close()
            finally:
                page.close()
        finally:
            doc.close()
    else:
        page = doc_or_path[page_idx]
        try:
            bmp = page.render(scale=scale)
            try:
                return bmp.to_pil()
            finally:
                bmp.close()
        finally:
            page.close()


def translate_pdf_file(
    pdf_path: Path,
    output_dir: Path | None = None,
    overwrite: bool = False,
    quality: int = 100,
    mode: str = "replace",  # "replace", "guide", "both"
    src_lang: str = "ja",
    dest_lang: str = "en",
    engine: str = "auto",
    ollama_model: str = "",
    dpi: int = 200,
    page_callback: callable = None,
    cancel_event: threading.Event | None = None,
) -> tuple[Path | None, list[dict]]:
    """
    Translates an existing PDF file page-by-page.
    Renders pages using pypdfium2, detects and translates source text,
    and typesets English in-place into speech bubbles and/or writes companion guides.
    """
    if cancel_event and cancel_event.is_set():
        return None, []

    if not HAS_PDFIUM:
        raise RuntimeError("pypdfium2 is required for PDF translation. Please install it using 'pip install pypdfium2'.")

    pdf_path = Path(pdf_path)
    if not pdf_path.exists() or not pdf_path.is_file():
        raise FileNotFoundError(f"PDF file not found: {pdf_path}")

    out_dir = Path(output_dir) if output_dir else pdf_path.parent
    out_dir.mkdir(parents=True, exist_ok=True)

    book_title = pdf_path.stem
    lang_tag = "English Translated" if dest_lang == "en" else f"{dest_lang.upper()} Translated"
    out_pdf_path = out_dir / f"{book_title} [{lang_tag}].pdf"

    if mode in ("replace", "both") and out_pdf_path.exists() and not overwrite:
        if page_callback:
            page_callback(1, 1, f"Skipped: Translated PDF already exists ({out_pdf_path.name})")
        return out_pdf_path, []

    doc = pdfium.PdfDocument(str(pdf_path))
    total_pages = len(doc)
    page_results: list[dict] = []

    if total_pages == 0:
        doc.close()
        return None, []

    with tempfile.TemporaryDirectory(prefix="pdf_trans_", ignore_cleanup_errors=True) as temp_dir_str:
        temp_dir = Path(temp_dir_str)
        translated_image_paths: list[Path] = []

        try:
            for idx in range(total_pages):
                if cancel_event and cancel_event.is_set():
                    doc.close()
                    if out_pdf_path.exists():
                        try:
                            out_pdf_path.unlink()
                        except Exception:
                            pass
                    if page_callback:
                        page_callback(idx, total_pages, "Cancelled by user.")
                    return None, []

                page_num = idx + 1
                page_name = f"Page {page_num}"

                if page_callback:
                    page_callback(page_num, total_pages, f"Rendering & Translating {page_name}/{total_pages}...")

                page_img = render_pdf_page_to_image(doc, idx, dpi=dpi)
                try:
                    if mode in ("replace", "both"):
                        scanlated_img, trans_data = translate_and_typeset_image(
                            page_img,
                            src_lang=src_lang,
                            dest_lang=dest_lang,
                            engine=engine,
                            ollama_model=ollama_model,
                            page_name=page_name,
                        )
                        try:
                            page_results.append(trans_data)
                            tmp_file = temp_dir / f"page_{idx:05d}.jpg"
                            save_q = 98 if quality >= 95 else quality
                            scanlated_img.convert("RGB").save(tmp_file, "JPEG", quality=save_q, subsampling=0)
                            translated_image_paths.append(tmp_file)
                        finally:
                            scanlated_img.close()
                    else:
                        trans_data = translate_page(
                            page_img,
                            src_lang=src_lang,
                            dest_lang=dest_lang,
                            engine=engine,
                            ollama_model=ollama_model,
                            page_name=page_name,
                        )
                        page_results.append(trans_data)
                finally:
                    page_img.close()

            doc.close()

            if cancel_event and cancel_event.is_set():
                if out_pdf_path.exists():
                    try:
                        out_pdf_path.unlink()
                    except Exception:
                        pass
                return None, []

            if mode in ("replace", "both") and translated_image_paths:
                if page_callback:
                    page_callback(total_pages, total_pages, "Compiling Translated PDF...")

                if HAS_IMG2PDF:
                    with open(out_pdf_path, "wb") as f:
                        f.write(img2pdf.convert([str(p) for p in translated_image_paths]))
                else:
                    first_img = None
                    remaining_imgs = []
                    try:
                        first_img = Image.open(translated_image_paths[0])
                        remaining_imgs = [Image.open(p) for p in translated_image_paths[1:]]
                        first_img.save(
                            out_pdf_path,
                            "PDF",
                            resolution=float(dpi),
                            save_all=True,
                            append_images=remaining_imgs,
                            quality=quality,
                            subsampling=0,
                        )
                    finally:
                        if first_img:
                            try:
                                first_img.close()
                            except Exception:
                                pass
                        for im in remaining_imgs:
                            try:
                                im.close()
                            except Exception:
                                pass

            if mode in ("guide", "both"):
                save_translation_guide(book_title, page_results, out_dir)

            if page_callback:
                page_callback(total_pages, total_pages, "Translation complete ✓")

            return (out_pdf_path if mode in ("replace", "both") else None, page_results)

        except Exception as e:
            try:
                doc.close()
            except Exception:
                pass
            if out_pdf_path.exists():
                try:
                    out_pdf_path.unlink()
                except Exception:
                    pass
            raise e


def save_translation_guide(
    folder_name: str,
    page_results: list[dict],
    output_dir: Path,
) -> tuple[Path, Path]:
    """
    Saves a formatted Markdown (.md) and plain text (.txt) translation guide companion book.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    md_path = output_dir / f"{folder_name} (English Translation Guide).md"
    txt_path = output_dir / f"{folder_name} (English Translation Guide).txt"

    md_lines = [
        f"# {folder_name}",
        "## English Translation Companion Guide",
        f"*Total Pages Processed: {len(page_results)}*",
        "\n---\n",
    ]

    txt_lines = [
        "=" * 60,
        f"  {folder_name} - English Translation Guide",
        "=" * 60,
        "\n",
    ]

    for idx, item in enumerate(page_results, 1):
        pname = item.get("page_name", f"Page {idx}")
        trans = item.get("translated_text", "").strip()
        orig = item.get("original_text", "").strip()
        eng_used = item.get("engine_used", "")

        md_lines.append(f"### Page {idx} (`{pname}`)" + (f" — *{eng_used}*" if eng_used else ""))
        if orig:
            md_lines.append(f"> **Original Text:**\n> {orig.replace(chr(10), chr(10) + '> ')}\n")
        md_lines.append(f"**Translation:**\n\n{trans}\n")
        md_lines.append("\n---\n")

        txt_lines.append(f"--- [Page {idx}: {pname}] ---")
        if orig:
            txt_lines.append(f"[Original]:\n{orig}\n")
        txt_lines.append(f"[Translation]:\n{trans}\n\n")

    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(md_lines))

    with open(txt_path, "w", encoding="utf-8") as f:
        f.write("\n".join(txt_lines))

    return md_path, txt_path
