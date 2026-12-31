"""Lightweight local OCR for screenshots/tables using PP-OCR recognition.

Uses only Pillow, numpy and an optional onnxruntime runtime.  It slices likely
text rows/crops and runs the recognition model; no external OCR service or
system package is required.  If onnxruntime is unavailable, callers get a
clear message and should fall back to page text/pixel analysis.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

MODEL_PATH = Path(__file__).with_name("rec.onnx")
_SESSION: Any = None
_CHARS: Optional[List[str]] = None


def _load_session():
    global _SESSION, _CHARS
    if _SESSION is not None:
        return _SESSION
    import onnxruntime as ort  # type: ignore

    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 1
    opts.inter_op_num_threads = 1
    sess = ort.InferenceSession(
        str(MODEL_PATH), sess_options=opts, providers=["CPUExecutionProvider"]
    )
    meta = sess.get_modelmeta().custom_metadata_map or {}
    chars = meta.get("character", "")
    if not chars:
        raise RuntimeError("OCR model is missing its character dictionary")
    lst = chars.split("\n")
    # PP-OCR CTC labels: 0=blank, then dictionary, then trailing space.
    _CHARS = ["blank"] + lst + [" "]
    _SESSION = sess
    return _SESSION


def _resize_norm(rgb_crop, max_width: int = 1600):
    import numpy as np
    from PIL import Image

    w, h = rgb_crop.size
    if h <= 0 or w <= 0:
        return None
    rw = max(4, int(round(48 * w / h)))
    if rw > max_width:
        rw = max_width
    im = rgb_crop.resize((rw, 48), Image.BICUBIC)
    arr = np.asarray(im).astype("float32")[:, :, ::-1] / 255.0
    arr = (arr - 0.5) / 0.5
    return arr.transpose(2, 0, 1)[None, ...]


def _recognize_crop(rgb_crop) -> Tuple[str, float]:
    import numpy as np

    sess = _load_session()
    x = _resize_norm(rgb_crop)
    if x is None:
        return "", 0.0
    out = sess.run(None, {"x": x})[0][0]
    idx = out.argmax(axis=1)
    prob = out.max(axis=1)
    chars = _CHARS or []
    res: List[str] = []
    conf: List[float] = []
    prev = -1
    for i, p in zip(idx, prob):
        i = int(i)
        if i != 0 and i != prev:
            res.append(chars[i] if i < len(chars) else "?")
            conf.append(float(p))
        prev = i
    return "".join(res).strip(), (sum(conf) / len(conf) if conf else 0.0)


def _ink_mask(rgb, relaxed: bool = False):
    """Foreground ink mask that also keeps saturated colored text.

    Pure red (255,0,0) and blue (0,0,255) have low mean luminance (~85) and thus
    strong contrast against white; the old hard `sat < 115` filter discarded all
    their interior pixels. Keep strong-contrast pixels regardless of saturation
    and let `relaxed=True` drop the saturation guard entirely on second pass.
    """
    import numpy as np

    arr = rgb.astype("float32")
    gray = arr.mean(axis=2)
    sat = arr.max(axis=2) - arr.min(axis=2)
    bg = float(np.median(gray))
    dark_text = bg >= 110
    adj = gray if dark_text else 255.0 - gray
    bg_adj = bg if dark_text else 255.0 - bg
    thresh = max(105.0, min(230.0, bg_adj - 25.0))
    base = adj < thresh
    if relaxed:
        return base
    return base & ((sat < 150.0) | (adj < 135.0))


def _find_bands(
    ink, x0: int, x1: int, y0: int, y1: int,
    max_h_cap: int = 140, peak_cap: int = 18, min_peak_frac: float = 0.02,
) -> List[Tuple[int, int, int]]:
    """Return (y_start, y_end, height) row bands containing text-like ink."""
    sub = ink[y0:y1, x0:x1]
    if sub.size == 0:
        return []
    width = max(1, sub.shape[1])
    profile = sub.sum(axis=1)
    min_count = max(2, min(8, int(width * 0.005)))
    max_h = min(max_h_cap, max(42, int((y1 - y0) * 0.25)))
    peak_min = min(peak_cap, max(5, int(width * min_peak_frac)))
    bands: List[Tuple[int, int, int]] = []
    start: Optional[int] = None
    for y, v in enumerate(profile):
        if v > min_count and start is None:
            start = y
        if (v <= min_count or y == len(profile) - 1) and start is not None:
            h = y - start
            if 4 <= h <= max_h:
                peak = int(profile[start:y].max())
                if peak >= peak_min:
                    bands.append((y0 + start, y0 + y - 1, h))
            start = None
    if not bands:
        return bands
    # Merge tiny gaps (1-6px) caused by horizontal strokes inside glyphs (CJK in
    # particular) so one text line is not fragmented into several tiny bands.
    merged: List[List[int]] = [[bands[0][0], bands[0][1]]]
    for ys, ye, _ in bands[1:]:
        prev = merged[-1]
        gap = ys - prev[1] - 1
        new_h = ye - prev[0]
        if 0 <= gap <= 6 and new_h <= max_h:
            prev[1] = ye
        else:
            merged.append([ys, ye])
    return [(ys, ye, ye - ys) for ys, ye in merged]


def _auto_crop(rgb, ink=None) -> Tuple[int, int, int, int]:
    """Choose a likely text-column crop; fall back to single-line band if needed."""
    h, w = rgb.shape[:2]
    if ink is None:
        ink = _ink_mask(rgb)
    best = None
    fx_vals = [round(i / 20.0, 2) for i in range(0, 12)]  # 0..0.55
    fx_end = [round(i / 20.0, 2) for i in range(10, 21)]  # 0.50..1.0
    fy_vals = [(0.0, 1.0), (0.08, 0.92), (0.15, 0.85), (0.2, 0.8), (0.25, 0.75), (0.3, 0.7)]
    for fx0 in fx_vals:
        for fx1 in fx_end:
            if fx1 - fx0 < 0.22:
                continue
            x0, x1 = int(fx0 * w), int(fx1 * w)
            if x1 - x0 < 60:
                continue
            for fy0, fy1 in fy_vals:
                y0, y1 = int(fy0 * h), int(fy1 * h)
                if y1 - y0 < 60:
                    continue
                bands = _find_bands(ink, x0, x1, y0, y1)
                if len(bands) < 2:
                    continue
                # Penalize crops whose right/left edge cuts through ink rows
                # (i.e. text continues outside the candidate column).
                edge_hits = 0
                sub = ink[y0:y1, x0:x1]
                for ys, ye, _ in bands:
                    band = sub[max(0, ys - y0):min(sub.shape[0], ye - y0 + 1)]
                    if band.size and (band[:, -2:].any() or band[:, :2].any()):
                        edge_hits += 1
                edge_ratio = edge_hits / max(1, len(bands))
                width_frac = (x1 - x0) / max(1, w)
                edge_factor = max(0.05, 1.0 - 0.95 * edge_ratio)
                score = len(bands) * (0.55 + 0.9 * width_frac) * edge_factor
                if best is None or score > best[0]:
                    best = (score, x0, y0, x1, y1, len(bands))
    if best is not None:
        _, x0, y0, x1, y1, _ = best
        return x0, y0, x1, y1
    # Single-line fallback: pick the widest/strongest band on the full frame.
    full_bands = _find_bands(ink, 0, w, 0, h)
    if full_bands:
        ys, ye, _ = max(full_bands, key=lambda b: b[2])
        return 0, max(0, ys - 12), w, min(h, ye + 13)
    return 0, 0, w, h


def _parse_crop(crop: Sequence[float], w: int, h: int) -> Tuple[int, int, int, int]:
    vals = [float(x) for x in crop]
    if len(vals) != 4:
        raise ValueError("crop must be (x0,y0,x1,y1) in fractions or pixels")
    if all(0.0 <= v <= 1.0 for v in vals):
        x0, y0, x1, y1 = int(vals[0] * w), int(vals[1] * h), int(vals[2] * w), int(vals[3] * h)
    else:
        x0, y0, x1, y1 = [int(v) for v in vals]
    return max(0, x0), max(0, y0), min(w, x1), min(h, y1)


def ocr_lines(
    image_path: str,
    crop: Optional[Sequence[float]] = None,
    min_conf: float = 0.30,
    max_lines: int = 100,
    min_height: int = 4,
    relaxed: bool = False,
) -> List[Dict[str, Any]]:
    """Return OCR text lines with y/confidence for an image file."""
    import numpy as np
    from PIL import Image

    im = Image.open(image_path).convert("RGB")
    full = np.asarray(im)
    h, w = full.shape[:2]
    ink = _ink_mask(full, relaxed=relaxed)
    if crop is not None:
        x0, y0, x1, y1 = _parse_crop(crop, w, h)
        chosen = f"manual={tuple(round(v, 2) if v <= 1 else int(v) for v in crop)}"
    else:
        x0, y0, x1, y1 = _auto_crop(full, ink=ink)
        chosen = f"auto=({x0/w:.2f},{y0/h:.2f},{x1/w:.2f},{y1/h:.2f})"
    band_kw = (
        {"max_h_cap": 160, "peak_cap": 10, "min_peak_frac": 0.006}
        if relaxed else {}
    )
    bands = _find_bands(ink, x0, x1, y0, y1, **band_kw)
    if not bands and crop is None and (x0, y0, x1, y1) != (0, 0, w, h):
        x0, y0, x1, y1 = 0, 0, w, h
        bands = _find_bands(ink, x0, x1, y0, y1, **band_kw)
        chosen = f"auto=full"
    bands = [b for b in bands if b[2] >= min_height] or bands
    bg_rgb = np.median(full.reshape(-1, 3), axis=0).astype("uint8")
    gray_full = full.astype("float32").mean(axis=2)
    global_bg = float(np.median(gray_full))
    results: List[Dict[str, Any]] = []
    for ys, ye, _ in bands:
        # Tight horizontal bounds for this row to avoid irrelevant side art.
        band_ink = ink[ys:ye + 1, x0:x1]
        cols = np.where(band_ink.any(axis=0))[0]
        if cols.size == 0:
            continue
        bx0 = max(x0, x0 + int(cols.min()))
        bx1 = min(x1, x0 + int(cols.max()) + 1)
        bw, bh = bx1 - bx0, ye - ys + 1
        if bw < 3 or bh < 3:
            continue
        if bw > bh * 14 and bh <= 6:
            # Long horizontal rule / table border, not a text line.
            continue
        inner = band_ink[:, (bx0 - x0):(bx1 - x0)]
        fill = float(inner.sum()) / float(max(1, bw * bh))
        if fill > 0.85:
            # Solid rectangle block (redaction bar / chart bar / border), not glyphs.
            continue
        # Reject low-contrast background texture/noise that CTC hallucinates into digits.
        py0, py1 = max(0, ys - 6), min(h, ye + 7)
        px0, px1 = max(0, bx0 - 6), min(w, bx1 + 7)
        patch_ink = ink[py0:py1, px0:px1]
        patch_gray = gray_full[py0:py1, px0:px1]
        non_ink_vals = patch_gray[~patch_ink]
        local_bg = float(np.median(non_ink_vals)) if non_ink_vals.size >= 20 else global_bg
        ink_vals = patch_gray[patch_ink]
        ink_mean = float(np.mean(ink_vals)) if ink_vals.size else local_bg
        if abs(local_bg - ink_mean) < 45.0:
            continue
        # Pad with background color so glyphs never touch the 48px canvas edge.
        pad = 4
        canvas = np.empty((bh + 2 * pad, bw + 2 * pad, 3), dtype="uint8")
        canvas[:, :] = bg_rgb
        canvas[pad:pad + bh, pad:pad + bw] = full[ys:ye + 1, bx0:bx1]
        pil_crop = Image.fromarray(canvas)
        text, conf = _recognize_crop(pil_crop)
        if not text or conf < min_conf:
            continue
        if not re.search(r"[A-Za-z0-9\u4e00-\u9fff]", text):
            continue
        y_mid = int((ys + ye) / 2)
        dup = False
        for r in results:
            if abs(int(r["y"]) - y_mid) < max(6, bh // 2):
                if conf > float(r.get("conf_raw", conf)):
                    r.update({"y": y_mid, "x": int(bx0), "text": text, "conf": round(conf, 2), "conf_raw": conf})
                dup = True
                break
        if dup:
            continue
        results.append({
            "y": y_mid,
            "x": int(bx0),
            "text": text,
            "conf": round(conf, 2),
            "conf_raw": conf,
            "crop": chosen,
        })
        if len(results) >= max_lines:
            break
    results.sort(key=lambda r: int(r["y"]))
    for r in results:
        r.pop("conf_raw", None)
    return results


def ocr_image(
    image_path: str,
    crop: Optional[Sequence[float]] = None,
    min_conf: float = 0.45,
    max_lines: int = 100,
) -> str:
    """Convenience wrapper returning a printable OCR report string.

    Automatically runs a relaxed second pass (ignores saturation filter and uses
    looser band thresholds) when the first pass finds no confident text lines.
    """
    try:
        if not os.path.isfile(image_path):
            return f"ERROR: image not found: {image_path}"
        rows = ocr_lines(image_path, crop=crop, min_conf=min_conf, max_lines=max_lines, relaxed=False)
        pass_tag = ""
        if not rows:
            rows = ocr_lines(
                image_path, crop=crop,
                min_conf=max(0.22, min_conf - 0.05), max_lines=max_lines, relaxed=True,
            )
            if rows:
                pass_tag = " (relaxed-pass)"
        if not rows:
            return (
                "OCR found no confident text lines (tried normal and relaxed passes). "
                "If this is a chart/diagram, use chart.analyze_chart or PIL/numpy pixel inspection; "
                "otherwise pass an explicit crop=(x0,y0,x1,y1) fraction tuple around the text."
            )
        spec = rows[0].get("crop", "") + pass_tag
        lines = [f"OCR [{spec}] {len(rows)} line(s):"]
        for r in rows:
            lines.append(f"y={r['y']:4d} conf={r['conf']:.2f}  {r['text']}")
        return "\n".join(lines)
    except Exception as exc:
        return (
            f"OCR unavailable/error: {type(exc).__name__}: {str(exc)[:200]}. "
            "Fall back to HTML/page text or PIL/numpy pixel analysis."
        )


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("usage: ocr.py <image> [x0,y0,x1,y1]")
        raise SystemExit(2)
    crop_arg = None
    if len(sys.argv) > 2:
        crop_arg = [float(x) for x in sys.argv[2].split(",")]
    print(ocr_image(sys.argv[1], crop=crop_arg))