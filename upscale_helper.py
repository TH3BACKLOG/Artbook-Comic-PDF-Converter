#!/usr/bin/env python3
"""
AI Page Upscaler & Smooth Line-Art Enhancer for Artbook & Comic PDF Converter.
Restores blurry, low-resolution, or JPEG-compressed comic and artbook pages with
smooth anti-aliased edges and zero ringing halos.

Engine Priority:
1. RealESRGAN NCNN Vulkan binary (if installed in tools/ or system PATH)
2. ONNX Runtime tiled super-resolution (if any .onnx model is placed in models/)
3. High-Fidelity OpenCV + NumPy Edge-Directed Smooth Artbook & Line-Art Enhancer:
   - Pre-upscale CIE-LAB chroma & mosquito-noise bilateral cleanup
   - Progressive Lanczos-4 scaling with bilateral contour anti-aliasing
   - Neighborhood-clamped (erode/dilate) sub-pixel edge refinement (zero haloing)
"""

import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Dict, Optional
from PIL import Image, ImageFilter, ImageEnhance

# Allow large artbook foldouts & high-DPI spreads without DecompressionBombWarning
Image.MAX_IMAGE_PIXELS = None

try:
    import numpy as np
    HAS_NUMPY = True
except ImportError:
    np = None
    HAS_NUMPY = False

try:
    import cv2
    HAS_CV2 = True
except ImportError:
    cv2 = None
    HAS_CV2 = False

try:
    import onnxruntime as ort
    HAS_ORT = True
except ImportError:
    ort = None
    HAS_ORT = False

SCRIPT_DIR = Path(__file__).resolve().parent
MODELS_DIR = SCRIPT_DIR / "models"

# Cached ONNX sessions for smooth repeated page upscaling
_ORT_SESSION_CACHE: Dict[str, "ort.InferenceSession"] = {}
_ORT_LOCK = threading.Lock()

UPSCALE_PRESETS = {
    "smooth": "Smooth Artbook & Anti-Aliased Lines (Recommended)",
    "anime_crisp": "Crisp Manga / Line-Art Ink Definition",
    "gentle": "Gentle Denoise & Clean Scaling",
}


def find_realesrgan_binary() -> Optional[Path]:
    """Finds realesrgan-ncnn-vulkan executable if installed on the system."""
    candidates = [
        shutil.which("realesrgan-ncnn-vulkan"),
        SCRIPT_DIR / "tools" / "realesrgan-ncnn-vulkan.exe",
        SCRIPT_DIR / "models" / "realesrgan-ncnn-vulkan.exe",
        Path(r"C:\Program Files\realesrgan-ncnn-vulkan\realesrgan-ncnn-vulkan.exe"),
        Path(r"C:\Program Files (x86)\realesrgan-ncnn-vulkan\realesrgan-ncnn-vulkan.exe"),
    ]
    for c in candidates:
        if c and Path(c).is_file():
            return Path(c)
    return None


def find_onnx_model(preferred_name: str = "") -> Optional[Path]:
    """Finds an ONNX super-resolution model inside models/ if available."""
    if not MODELS_DIR.is_dir():
        return None
    onnx_files = sorted(MODELS_DIR.glob("*.onnx"))
    if not onnx_files:
        return None
    if preferred_name:
        pref_lower = preferred_name.lower()
        for f in onnx_files:
            if pref_lower in f.stem.lower():
                return f
    return onnx_files[0]


def _run_onnx_tiled_upscale(
    image: Image.Image,
    model_path: Path,
    tile_size: int = 256,
    tile_pad: int = 16,
) -> Optional[Image.Image]:
    """
    Runs tiled ONNX super-resolution with feathered overlap blending so large pages
    upscale smoothly without tile seam artifacts or high memory spikes.
    """
    if not (HAS_ORT and HAS_NUMPY):
        return None

    key = str(model_path.resolve())
    with _ORT_LOCK:
        session = _ORT_SESSION_CACHE.get(key)
        if session is None:
            providers = ["CPUExecutionProvider"]
            avail = ort.get_available_providers()
            for gpu_p in ("DmlExecutionProvider", "CUDAExecutionProvider"):
                if gpu_p in avail:
                    providers.insert(0, gpu_p)
            session = ort.InferenceSession(key, providers=providers)
            _ORT_SESSION_CACHE[key] = session

    input_meta = session.get_inputs()[0]
    input_name = input_meta.name

    rgb = np.asarray(image.convert("RGB"), dtype=np.float32) / 255.0
    h, w, _ = rgb.shape

    # Probe scale factor on a small patch
    probe = np.transpose(rgb[:min(64, h), :min(64, w), :], (2, 0, 1))[None, ...]
    probe_out = session.run(None, {input_name: probe})[0]
    model_scale = max(1, int(round(probe_out.shape[-1] / probe.shape[-1])))

    out_h, out_w = h * model_scale, w * model_scale
    acc = np.zeros((out_h, out_w, 3), dtype=np.float32)
    weight_acc = np.zeros((out_h, out_w, 1), dtype=np.float32)

    step = max(64, tile_size - tile_pad * 2)
    for y0 in range(0, h, step):
        for x0 in range(0, w, step):
            y1 = min(h, y0 + tile_size)
            x1 = min(w, x0 + tile_size)
            sy0 = max(0, y1 - tile_size)
            sx0 = max(0, x1 - tile_size)

            patch = rgb[sy0:y1, sx0:x1, :]
            ph, pw, _ = patch.shape
            inp = np.transpose(patch, (2, 0, 1))[None, ...]
            pred = session.run(None, {input_name: inp})[0][0]
            pred = np.transpose(pred, (1, 2, 0))
            pred = np.clip(pred, 0.0, 1.0)

            oh, ow = pred.shape[:2]
            wy = np.ones((oh, 1), dtype=np.float32)
            wx = np.ones((1, ow), dtype=np.float32)
            feather = min(tile_pad * model_scale, oh // 4, ow // 4)
            if feather > 1:
                ramp = np.linspace(0.1, 1.0, feather, dtype=np.float32)
                if sy0 > 0:
                    wy[:feather, 0] = ramp
                if y1 < h:
                    wy[-feather:, 0] = ramp[::-1]
                if sx0 > 0:
                    wx[0, :feather] = ramp
                if x1 < w:
                    wx[0, -feather:] = ramp[::-1]
            w_mask = (wy @ wx)[..., None]

            oy0, ox0 = sy0 * model_scale, sx0 * model_scale
            acc[oy0:oy0 + oh, ox0:ox0 + ow, :] += pred * w_mask
            weight_acc[oy0:oy0 + oh, ox0:ox0 + ow, :] += w_mask

    final_arr = np.clip((acc / np.maximum(weight_acc, 1e-6)) * 255.0 + 0.5, 0, 255).astype(np.uint8)
    return Image.fromarray(final_arr, mode="RGB")


def _enhance_single_2x_cv2(
    rgb_arr: "np.ndarray",
    scale_step: float,
    denoise: bool = True,
    sharpen_lines: bool = True,
    mode: str = "smooth",
) -> "np.ndarray":
    """
    Performs one smooth edge-directed upscale step using OpenCV & NumPy:
    1. Pre-upscale CIE-LAB chroma & luminance JPEG artifact cleanup
    2. Lanczos-4 interpolation
    3. Bilateral edge-preserving contour smoothing (removes diagonal stair-stepping)
    4. Erode/dilate neighborhood-clamped edge refinement (crisp lines, zero white halos)
    """
    h, w = rgb_arr.shape[:2]
    target_w = max(1, int(round(w * scale_step)))
    target_h = max(1, int(round(h * scale_step)))

    work = rgb_arr
    # 1. Pre-upscale JPEG mosquito & chroma block denoising in CIE-LAB space
    if denoise:
        lab = cv2.cvtColor(work, cv2.COLOR_RGB2LAB)
        l_chan, a_chan, b_chan = cv2.split(lab)
        l_sigma = 10 if mode == "gentle" else 15
        l_clean = cv2.bilateralFilter(l_chan, d=5, sigmaColor=l_sigma, sigmaSpace=14)
        a_clean = cv2.bilateralFilter(a_chan, d=5, sigmaColor=26, sigmaSpace=20)
        b_clean = cv2.bilateralFilter(b_chan, d=5, sigmaColor=26, sigmaSpace=20)
        work = cv2.cvtColor(cv2.merge((l_clean, a_clean, b_clean)), cv2.COLOR_LAB2RGB)

    # Compute anti-ringing envelope from source neighborhood before Lanczos sinc lobes
    kernel = np.ones((3, 3), dtype=np.uint8)
    src_min = cv2.resize(cv2.erode(work, kernel), (target_w, target_h), interpolation=cv2.INTER_LINEAR).astype(np.float32)
    src_max = cv2.resize(cv2.dilate(work, kernel), (target_w, target_h), interpolation=cv2.INTER_LINEAR).astype(np.float32)

    # 2. High-order 8x8 Anti-Ringing Lanczos-4 interpolation
    upscaled_raw = cv2.resize(work, (target_w, target_h), interpolation=cv2.INTER_LANCZOS4).astype(np.float32)
    upscaled = np.clip(upscaled_raw, src_min, src_max).astype(np.uint8)

    # 3. Post-upscale contour anti-aliasing (smooths stair-stepped diagonal lines & gradients)
    if denoise or mode == "smooth":
        bi_color = 20 if mode == "smooth" else (14 if mode == "anime_crisp" else 12)
        smoothed = cv2.bilateralFilter(upscaled, d=5, sigmaColor=bi_color, sigmaSpace=22)
        blend_w = 0.78 if mode == "smooth" else 0.65
        upscaled = cv2.addWeighted(smoothed, blend_w, upscaled, 1.0 - blend_w, 0)

    # 4. Halo-free neighborhood-clamped sub-pixel sharpening
    if sharpen_lines and mode != "gentle":
        up_f = upscaled.astype(np.float32)
        sigma = 1.05 if mode == "smooth" else 0.95
        strength = 0.58 if mode == "smooth" else 0.92
        blurred = cv2.GaussianBlur(up_f, (0, 0), sigmaX=sigma, sigmaY=sigma)
        sharpened = up_f + strength * (up_f - blurred)

        # Clamping strictly to [src_min, src_max] eliminates ALL overshoot/ringing halos around ink lines
        clamped = np.clip(sharpened, src_min, src_max)
        upscaled = np.clip(clamped + 0.5, 0, 255).astype(np.uint8)

    return upscaled


def enhance_comic_page(
    image: Image.Image,
    scale: float = 2.0,
    denoise: bool = True,
    sharpen_lines: bool = True,
    mode: str = "smooth",
) -> Image.Image:
    """
    High-fidelity smooth comic/artbook enhancement:
    - Eliminates JPEG mosquito noise and color blocks before scaling
    - Scales smoothly (progressive 2x passes for >2x scales) with anti-aliased contours
    - Refines inked lines without ringing halos or staircase artifacts
    """
    scale = max(1.0, float(scale))
    has_alpha = image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info)
    alpha_channel: Optional[Image.Image] = None

    if has_alpha:
        rgba = image.convert("RGBA")
        alpha_channel = rgba.getchannel("A")
        rgb_img = Image.new("RGB", rgba.size, (255, 255, 255))
        rgb_img.paste(rgba, mask=alpha_channel)
    else:
        rgb_img = image.convert("RGB")

    orig_w, orig_h = rgb_img.size
    target_w = max(1, int(round(orig_w * scale)))
    target_h = max(1, int(round(orig_h * scale)))

    if HAS_CV2 and HAS_NUMPY:
        arr = np.asarray(rgb_img, dtype=np.uint8)
        remaining = scale
        first_pass = True
        while remaining > 2.05:
            arr = _enhance_single_2x_cv2(
                arr,
                scale_step=2.0,
                denoise=(denoise and first_pass),
                sharpen_lines=sharpen_lines,
                mode=mode,
            )
            remaining /= 2.0
            first_pass = False

        arr = _enhance_single_2x_cv2(
            arr,
            scale_step=remaining,
            denoise=(denoise and first_pass),
            sharpen_lines=sharpen_lines,
            mode=mode,
        )
        if arr.shape[1] != target_w or arr.shape[0] != target_h:
            arr = cv2.resize(arr, (target_w, target_h), interpolation=cv2.INTER_LANCZOS4)
        result = Image.fromarray(arr, mode="RGB")
    else:
        # Pure-Pillow smooth fallback (avoids noisy raw FIND_EDGES jaggies)
        work = rgb_img
        if denoise:
            smoothed_pre = work.filter(ImageFilter.GaussianBlur(radius=0.55))
            work = Image.blend(work, smoothed_pre, alpha=0.30)

        upscaled = work.resize((target_w, target_h), Image.Resampling.LANCZOS)

        if sharpen_lines and mode != "gentle":
            percent = 75 if mode == "smooth" else 110
            upscaled = upscaled.filter(ImageFilter.UnsharpMask(radius=1.2, percent=percent, threshold=4))
            upscaled = ImageEnhance.Contrast(upscaled).enhance(1.02)

        result = upscaled

    if alpha_channel is not None:
        up_alpha = alpha_channel.resize((target_w, target_h), Image.Resampling.LANCZOS)
        result = result.convert("RGBA")
        result.putalpha(up_alpha)

    return result


def upscale_page_image(
    image: Image.Image,
    scale: int = 2,
    model_name: str = "smooth",
) -> Image.Image:
    """
    Primary entrypoint for page upscaling.
    1. Uses RealESRGAN NCNN Vulkan if installed
    2. Uses ONNX Runtime model in models/ if present
    3. Otherwise runs the smooth edge-directed OpenCV/Pillow enhancer
    """
    scale = max(1, int(scale))
    orig_w, orig_h = image.size
    target_w, target_h = orig_w * scale, orig_h * scale

    # 1. Standalone RealESRGAN NCNN Vulkan binary
    realesrgan_bin = find_realesrgan_binary()
    if realesrgan_bin:
        try:
            with tempfile.TemporaryDirectory(prefix="artbook_upscale_", ignore_cleanup_errors=True) as td:
                in_path = Path(td) / "input.png"
                out_path = Path(td) / "output.png"
                image.save(in_path, "PNG")
                ncnn_scale = 4 if scale >= 3 else 2
                ncnn_model = "realesr-animevideov3" if ncnn_scale == 2 else "realesrgan-x4plus-anime"
                cmd = [
                    str(realesrgan_bin),
                    "-i", str(in_path),
                    "-o", str(out_path),
                    "-s", str(ncnn_scale),
                    "-n", ncnn_model,
                ]
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                res = subprocess.run(cmd, capture_output=True, timeout=90, creationflags=creationflags)
                if res.returncode == 0 and out_path.is_file():
                    with Image.open(out_path) as out_im:
                        out_im.load()
                        loaded = out_im.copy()
                    if loaded.size != (target_w, target_h):
                        loaded = loaded.resize((target_w, target_h), Image.Resampling.LANCZOS)
                    return loaded
        except Exception:
            pass

    # 2. ONNX Runtime model in models/
    onnx_model = find_onnx_model(model_name)
    if onnx_model:
        try:
            ort_out = _run_onnx_tiled_upscale(image, onnx_model)
            if ort_out is not None:
                if ort_out.size != (target_w, target_h):
                    ort_out = ort_out.resize((target_w, target_h), Image.Resampling.LANCZOS)
                return ort_out
        except Exception:
            pass

    # 3. Built-in smooth edge-directed comic & artbook enhancer
    mode = model_name if model_name in ("smooth", "anime_crisp", "gentle") else "smooth"
    return enhance_comic_page(image, scale=float(scale), denoise=True, sharpen_lines=True, mode=mode)
