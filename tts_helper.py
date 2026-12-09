#!/usr/bin/env python3
"""
Text-to-Speech (TTS) Engine for Artbook & Comic Reader.
Provides offline, thread-safe speech synthesis for reading comic dialogues and book text.

Supported Backends:
1. PowerShell System.Speech.Synthesis (Universal Windows fallback, zero COM registration issues)
2. Windows SAPI5 / pyttsx3 (Native COM when available)
"""

import os
import re
import threading
import subprocess
import tempfile
from typing import Optional, Callable

try:
    import pypdfium2 as pdfium
except ImportError:
    pdfium = None


def extract_text_from_pdf_page(pdf_doc, page_idx: int) -> str:
    """Extracts all text characters from a PDF page via pypdfium2 textpage."""
    if not pdf_doc or page_idx < 0 or page_idx >= len(pdf_doc):
        return ""
    page = None
    tp = None
    try:
        page = pdf_doc.get_page(page_idx)
        tp = page.get_textpage()
        text = tp.get_text_range()
        # Clean up whitespace and line wraps
        cleaned = re.sub(r'(\w+)-\s*\n\s*(\w+)', r'\1\2', text)
        cleaned = re.sub(r'[ \t]+', ' ', cleaned).strip()
        return cleaned
    except Exception:
        return ""
    finally:
        if tp is not None:
            try:
                tp.close()
            except Exception:
                pass
        if page is not None:
            try:
                page.close()
            except Exception:
                pass


def clean_text_for_speech(raw_text: str) -> str:
    """Removes special markdown/code characters and normalizes punctuation for speech."""
    if not raw_text:
        return ""
    # Strip URL links and formatting
    text = re.sub(r'https?://\S+', '', raw_text)
    text = re.sub(r'[\r\n]+', ' ', text)
    text = re.sub(r'[^\w\s.,!?:;\'"–—\-\(\)]', '', text)
    return text.strip()


class BookTTSNarrator:
    """
    Asynchronous Text-to-Speech narrator with Play/Pause/Stop controls
    and page-completion notifications.
    """

    def __init__(self, on_page_finished: Optional[Callable[[], None]] = None):
        self.on_page_finished = on_page_finished
        self.is_speaking = False
        self.is_paused = False
        self._stop_event = threading.Event()
        self._current_process: Optional[subprocess.Popen] = None
        self._lock = threading.Lock()
        self.speech_rate = 1  # -5 (slow) to +5 (fast), 0 = normal
        self.speech_volume = 100  # 0 to 100

    def set_rate(self, rate: int):
        self.speech_rate = max(-5, min(5, rate))

    def set_volume(self, volume: int):
        self.speech_volume = max(0, min(100, volume))

    def stop(self):
        """Immediately stops speech synthesis."""
        with self._lock:
            self._stop_event.set()
            self.is_speaking = False
            self.is_paused = False
            if self._current_process:
                try:
                    self._current_process.terminate()
                except Exception:
                    pass
                self._current_process = None

    def speak_text(self, text: str, page_num: Optional[int] = None):
        """Speaks text in a background thread."""
        self.stop()
        if not text or not text.strip():
            if page_num is not None:
                text = f"Page {page_num} contains no readable text."
            else:
                return

        cleaned_text = clean_text_for_speech(text)
        if not cleaned_text:
            return

        self._stop_event.clear()
        self.is_speaking = True

        thread = threading.Thread(
            target=self._run_speech_thread,
            args=(cleaned_text,),
            daemon=True
        )
        thread.start()

    def _run_speech_thread(self, text: str):
        """Worker thread executing speech via PowerShell System.Speech.Synthesis."""
        # Sanitize single quotes and backslashes for PowerShell single-quoted string
        escaped_text = text.replace("'", "''")

        ps_script = f"""
$ErrorActionPreference = 'SilentlyContinue'
try {{
    Add-Type -AssemblyName System.Speech
    $synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
    $synth.Rate = {self.speech_rate}
    $synth.Volume = {self.speech_volume}
    $synth.Speak('{escaped_text}')
}} catch {{
    # Ignore errors if terminated
}}
"""
        tmp_script = None
        try:
            with tempfile.NamedTemporaryFile("w", suffix=".ps1", delete=False, encoding="utf-8") as f:
                f.write(ps_script)
                tmp_script = f.name

            with self._lock:
                if self._stop_event.is_set():
                    return
                cmd = [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy", "Bypass",
                    "-File", tmp_script
                ]
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                self._current_process = subprocess.Popen(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=creationflags,
                )

            # Wait for speech to finish or cancellation
            self._current_process.wait()

        except Exception:
            pass
        finally:
            if tmp_script and os.path.exists(tmp_script):
                try:
                    os.unlink(tmp_script)
                except Exception:
                    pass

            with self._lock:
                was_stopped = self._stop_event.is_set()
                self._current_process = None
                self.is_speaking = False

            if not was_stopped and self.on_page_finished:
                try:
                    self.on_page_finished()
                except Exception:
                    pass
