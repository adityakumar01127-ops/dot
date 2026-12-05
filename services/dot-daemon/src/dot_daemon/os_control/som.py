"""Set-of-Marks (SoM) visual grounding, visual candidate detection, zoomed crops,
and fast (<4ms) perceptual pixel-diff verification.
"""
from __future__ import annotations

import base64
import io
from typing import Optional

import numpy as np
from PIL import Image, ImageDraw

from .base import UIElement


def _decode_jpeg(b64_or_bytes: str | bytes) -> Image.Image:
    raw = base64.b64decode(b64_or_bytes) if isinstance(b64_or_bytes, str) else b64_or_bytes
    return Image.open(io.BytesIO(raw)).convert("RGB")


def _encode_jpeg_b64(img: Image.Image, quality: int = 66) -> str:
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=False)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def detect_visual_candidates(
    raw_jpeg: str | bytes,
    screen_w: int,
    screen_h: int,
    *,
    start_id: int = 1,
    max_boxes: int = 24,
) -> list[UIElement]:
    """Propose clickable UI regions on AX-blind windows (e.g. iPhone Mirroring, remote canvas).

    Uses fast downsampled gradient energy cells + simple non-max suppression so runs in ~3ms.
    """
    try:
        img = _decode_jpeg(raw_jpeg)
    except Exception:
        return []

    gray = np.asarray(img.resize((240, 150), Image.Resampling.BILINEAR).convert("L"), dtype=np.float32)
    gx = np.abs(np.diff(gray, axis=1, prepend=gray[:, :1]))
    gy = np.abs(np.diff(gray, axis=0, prepend=gray[:1, :]))
    mag = gx + gy

    # Pool into 20x15 grid cells (each cell ~12x10 in downsampled space)
    gh, gw = 15, 20
    ch, cw = gray.shape[0] // gh, gray.shape[1] // gw
    cells = mag[: gh * ch, : gw * cw].reshape(gh, ch, gw, cw).mean(axis=(1, 3))

    threshold = max(14.0, float(np.percentile(cells, 78)))
    scored: list[tuple[float, int, int]] = []
    for r in range(gh):
        for c in range(gw):
            val = float(cells[r, c])
            if val >= threshold:
                scored.append((val, r, c))
    scored.sort(reverse=True)

    picked: list[tuple[int, int]] = []
    out: list[UIElement] = []
    cell_w_scr = max(24, screen_w // gw)
    cell_h_scr = max(24, screen_h // gh)

    for _val, r, c in scored:
        if len(out) >= max_boxes:
            break
        # Suppress immediate neighbors so tags stay readable and distinct
        if any(abs(r - pr) <= 1 and abs(c - pc) <= 1 for pr, pc in picked):
            continue
        picked.append((r, c))
        cx = int((c + 0.5) * screen_w / gw)
        cy = int((r + 0.5) * screen_h / gh)
        # Skip extreme top menubar edge
        if cy < 26:
            continue
        el_id = start_id + len(out)
        out.append(
            UIElement(
                id=el_id,
                role="VisualTarget",
                label=f"Visual region #{el_id}",
                x=cx,
                y=cy,
                width=cell_w_scr,
                height=cell_h_scr,
                source="som_visual",
            )
        )
    out.sort(key=lambda e: (e.y // 60, e.x))
    for idx, el in enumerate(out, start=start_id):
        el.id = idx
        el.label = f"Visual target #{idx}"
    return out


def render_som_jpeg(
    raw_jpeg: str | bytes,
    elements: list[UIElement],
    screen_w: int,
    screen_h: int,
    *,
    max_tags: int = 55,
) -> str:
    """Draw numbered Set-of-Marks badges [id] onto a screenshot and return base64 JPEG."""
    img = _decode_jpeg(raw_jpeg)
    iw, ih = img.size
    if screen_w <= 0 or screen_h <= 0 or not elements:
        return raw_jpeg if isinstance(raw_jpeg, str) else _encode_jpeg_b64(img)

    sx = iw / float(screen_w)
    sy = ih / float(screen_h)
    draw = ImageDraw.Draw(img)

    for el in elements[:max_tags]:
        px = int(round(el.x * sx))
        py = int(round(el.y * sy))
        bw = max(14, int(round(el.width * sx)))
        bh = max(14, int(round(el.height * sy)))
        x0 = max(0, px - bw // 2)
        y0 = max(0, py - bh // 2)
        x1 = min(iw - 1, px + bw // 2)
        y1 = min(ih - 1, py + bh // 2)

        color = (29, 78, 216) if el.source != "som_visual" else (217, 119, 6)
        draw.rectangle([x0, y0, x1, y1], outline=color, width=2)

        tag = str(el.id)
        tw = 7 * len(tag) + 8
        th = 14
        tx0 = max(0, min(iw - tw, x0))
        ty0 = max(0, y0 - th if y0 >= th else y0)
        draw.rectangle([tx0, ty0, tx0 + tw, ty0 + th], fill=color)
        draw.text((tx0 + 4, ty0 + 2), tag, fill=(255, 255, 255))

    return _encode_jpeg_b64(img, quality=66)


def crop_zoom_jpeg(
    raw_jpeg: str | bytes,
    x: int,
    y: int,
    screen_w: int,
    screen_h: int,
    *,
    pad_logical_px: int = 180,
) -> str:
    """Return a 2x zoomed JPEG crop with crosshair around logical (x, y) for Stage-1 retry."""
    img = _decode_jpeg(raw_jpeg)
    iw, ih = img.size
    sx = iw / float(max(1, screen_w))
    sy = ih / float(max(1, screen_h))
    cx = int(round(x * sx))
    cy = int(round(y * sy))
    pad_x = max(40, int(round(pad_logical_px * sx)))
    pad_y = max(40, int(round(pad_logical_px * sy)))

    x0 = max(0, cx - pad_x)
    y0 = max(0, cy - pad_y)
    x1 = min(iw, cx + pad_x)
    y1 = min(ih, cy + pad_y)
    if x1 <= x0 + 4 or y1 <= y0 + 4:
        return raw_jpeg if isinstance(raw_jpeg, str) else _encode_jpeg_b64(img)

    crop = img.crop((x0, y0, x1, y1))
    zoomed = crop.resize((crop.width * 2, crop.height * 2), Image.Resampling.BILINEAR)
    draw = ImageDraw.Draw(zoomed)
    zx = (cx - x0) * 2
    zy = (cy - y0) * 2
    draw.ellipse([zx - 12, zy - 12, zx + 12, zy + 12], outline=(220, 38, 38), width=3)
    draw.line([zx - 18, zy, zx + 18, zy], fill=(220, 38, 38), width=2)
    draw.line([zx, zy - 18, zx, zy + 18], fill=(220, 38, 38), width=2)
    return _encode_jpeg_b64(zoomed, quality=72)


def compute_screen_diff(
    before_b64: Optional[str],
    after_b64: Optional[str],
    focus_xy: Optional[tuple[int, int]] = None,
    screen_size: tuple[int, int] = (1440, 900),
) -> tuple[float, float]:
    """Return (global_mae, local_patch_mae) on [0..255] between two screenshots in <4 ms."""
    if not before_b64 or not after_b64:
        return 99.0, 99.0  # Unknown / screenshots unavailable -> treat as changed
    if before_b64 == after_b64:
        return 0.0, 0.0
    try:
        im_a = _decode_jpeg(before_b64)
        im_b = _decode_jpeg(after_b64)
    except Exception:
        return 99.0, 99.0

    # Global downsampled MAE (160x100)
    ga = np.asarray(im_a.resize((160, 100), Image.Resampling.BILINEAR), dtype=np.float32)
    gb = np.asarray(im_b.resize((160, 100), Image.Resampling.BILINEAR), dtype=np.float32)
    global_mae = float(np.mean(np.abs(ga - gb)))

    local_mae = global_mae
    if focus_xy is not None and screen_size[0] > 0 and screen_size[1] > 0:
        iw, ih = im_a.size
        if im_b.size != im_a.size:
            im_b = im_b.resize((iw, ih), Image.Resampling.BILINEAR)
        px = int(round(focus_xy[0] * iw / float(screen_size[0])))
        py = int(round(focus_xy[1] * ih / float(screen_size[1])))
        r = max(48, iw // 10)
        x0, y0 = max(0, px - r), max(0, py - r)
        x1, y1 = min(iw, px + r), min(ih, py + r)
        if x1 > x0 + 4 and y1 > y0 + 4:
            pa = np.asarray(im_a.crop((x0, y0, x1, y1)), dtype=np.float32)
            pb = np.asarray(im_b.crop((x0, y0, x1, y1)), dtype=np.float32)
            local_mae = float(np.mean(np.abs(pa - pb)))

    return round(global_mae, 3), round(local_mae, 3)


def did_screen_change(global_mae: float, local_mae: float) -> bool:
    """True when either the overall screen or target patch changed (including input focus cursor/ring)."""
    return global_mae >= 0.75 or local_mae >= 1.0
