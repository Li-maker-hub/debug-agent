"""Generic line-chart helper for image questions.

This module turns a chart image into a compact, deterministic report:
  * detected plot box / axis lines
  * dominant colored line series (HSV clustering)
  * sampled vertical positions at requested x values or evenly spaced fractions
  * which series is above which at each sample

Only Pillow + numpy are required; OCR is optional and used lazily for tick labels.
It is a generic measurement helper, not tied to any chart title, axis range or
question answer.
"""
from __future__ import annotations

import math
import os
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image


def _load_rgb(image_path: str) -> np.ndarray:
    with Image.open(image_path) as im:
        return np.asarray(im.convert("RGB"))


def _dark_mask(rgb: np.ndarray) -> np.ndarray:
    arr = rgb.astype("float32")
    gray = arr.mean(axis=2)
    sat = arr.max(axis=2) - arr.min(axis=2)
    return (gray < 135.0) & (sat < 55.0)


def find_plot_box(rgb: np.ndarray) -> Dict[str, int]:
    """Locate the plotting rectangle from long dark axis lines.

    Returns absolute pixel coordinates x0,y0,x1,y1 where x1/y1 are axis lines
    (interior sampling excludes them).
    """
    h, w = rgb.shape[:2]
    dark = _dark_mask(rgb)
    if dark.size == 0:
        return {"x0": 0, "y0": 0, "x1": max(1, w - 1), "y1": max(1, h - 1)}

    row_counts = dark.sum(axis=1)
    col_counts = dark.sum(axis=0)

    # Bottom x-axis: prefer a strong horizontal line in the lower half.
    y_candidates = [
        int(y) for y in range(int(h * 0.35), h)
        if row_counts[y] >= max(18, int(w * 0.32))
    ]
    if y_candidates:
        # Use the last cluster's median row (handles 2-3px thick axes).
        y1 = int(round(sum(y_candidates[-8:]) / len(y_candidates[-8:])))
    else:
        y1 = int(round(h * 0.88))

    # Left y-axis: strongest vertical line in the left half.
    x_candidates = [
        int(x) for x in range(0, int(w * 0.55))
        if col_counts[x] >= max(18, int(h * 0.30))
    ]
    if x_candidates:
        x0 = int(round(sum(x_candidates[:8]) / len(x_candidates[:8])))
    else:
        x0 = int(round(w * 0.10))

    # Right/top borders are optional; fall back near image edges.
    right_candidates = [
        int(x) for x in range(max(x0 + 30, int(w * 0.65)), w)
        if col_counts[x] >= max(18, int(h * 0.30))
    ]
    x1 = right_candidates[-1] if right_candidates else int(round(w * 0.97))
    top_candidates = [
        int(y) for y in range(0, max(10, int(h * 0.35)))
        if row_counts[y] >= max(18, int(w * 0.30))
    ]
    y0 = top_candidates[0] if top_candidates else int(round(h * 0.06))

    x0 = max(0, min(x0, w - 2))
    x1 = max(x0 + 10, min(x1, w - 1))
    y0 = max(0, min(y0, h - 2))
    y1 = max(y0 + 10, min(y1, h - 1))
    return {"x0": x0, "y0": y0, "x1": x1, "y1": y1}


def _rgb_to_hsv_arrays(rgb: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return hue (0..360), saturation (0..1), value (0..1) with numpy."""
    arr = rgb.astype("float32") / 255.0
    r, g, b = arr[..., 0], arr[..., 1], arr[..., 2]
    mx = np.max(arr, axis=2)
    mn = np.min(arr, axis=2)
    diff = mx - mn
    hue = np.zeros_like(mx)
    nonzero = diff > 1e-6
    rmax = nonzero & (mx == r)
    gmax = nonzero & (mx == g) & ~rmax
    bmax = nonzero & (mx == b) & ~rmax & ~gmax
    hue[rmax] = ((g[rmax] - b[rmax]) / diff[rmax]) % 6.0
    hue[gmax] = ((b[gmax] - r[gmax]) / diff[gmax]) + 2.0
    hue[bmax] = ((r[bmax] - g[bmax]) / diff[bmax]) + 4.0
    hue = (hue * 60.0) % 360.0
    sat = np.where(mx > 1e-6, diff / np.maximum(mx, 1e-6), 0.0)
    return hue, sat, mx


def extract_color_series(
    rgb: np.ndarray,
    box: Dict[str, int],
    *,
    min_pixels: Optional[int] = None,
    max_series: int = 4,
) -> List[Dict[str, Any]]:
    """Cluster saturated colored curve pixels inside the plot box by hue."""
    x0, y0, x1, y1 = box["x0"], box["y0"], box["x1"], box["y1"]
    # Exclude axis borders and a tiny margin.
    ix0, iy0 = min(x1, x0 + 2), min(y1, y0 + 2)
    ix1, iy1 = max(ix0 + 1, x1 - 1), max(iy0 + 1, y1 - 1)
    crop = rgb[iy0:iy1, ix0:ix1]
    if crop.size == 0:
        return []
    hue, sat, val = _rgb_to_hsv_arrays(crop)
    # Curves are saturated and not near-black/near-white; excludes gray axes/text.
    # Keep val up to 1.0 because pure bright series colors often have a 255 channel.
    mask = (sat >= 0.24) & (val >= 0.22)
    if not bool(mask.any()):
        # Some charts use low-saturation series (e.g. light blue/orange); relax once.
        mask = (sat >= 0.12) & (val >= 0.18)
    if not bool(mask.any()):
        return []
    area = crop.shape[0] * crop.shape[1]
    if min_pixels is None:
        min_pixels = max(24, int(area * 0.00035))

    # 12-degree circular histogram, smoothed, then local peaks.
    bins = 30
    hvals = hue[mask]
    hist, edges = np.histogram(hvals, bins=bins, range=(0.0, 360.0))
    smooth = np.convolve(np.r_[hist[-1], hist, hist[0]], np.ones(3) / 3.0, mode="valid")
    peaks = [
        i for i in range(bins)
        if smooth[i] >= 1 and smooth[i] >= smooth[(i - 1) % bins] and smooth[i] >= smooth[(i + 1) % bins]
    ]
    # Fallback to the largest bins if smoothing found no peaks.
    if not peaks:
        peaks = [int(np.argmax(hist))]

    # Merge peaks closer than 24 degrees (circular).
    peak_deg = sorted((i + 0.5) * (360.0 / bins) for i in peaks)
    merged: List[float] = []
    for deg in peak_deg:
        if not merged:
            merged.append(deg)
            continue
        prev = merged[-1]
        dist = min(abs(deg - prev), 360.0 - abs(deg - prev))
        if dist < 24.0:
            merged[-1] = (prev + deg) / 2.0
        else:
            merged.append(deg)

    # Assign masked pixels to nearest peak; keep distinct colors.
    hflat = hvals.astype("float32")
    peak_arr = np.asarray(merged, dtype="float32")
    dists = np.abs(hflat[:, None] - peak_arr[None, :])
    dists = np.minimum(dists, 360.0 - dists)
    assign = np.argmin(dists, axis=1)
    # Map back to crop coordinates for assigned pixels.
    ys, xs = np.where(mask)
    rgb_crop = crop
    series: List[Dict[str, Any]] = []
    for idx, deg in enumerate(merged):
        sel = assign == idx
        if int(sel.sum()) < min_pixels:
            continue
        py = ys[sel]
        px = xs[sel]
        cols = rgb_crop[py, px]
        mean_rgb = cols.mean(axis=0)
        series.append({
            "hue": float(deg),
            "count": int(sel.sum()),
            "rgb": tuple(int(round(float(v))) for v in mean_rgb),
            "xs": px + ix0,
            "ys": py + iy0,
            "bbox": (
                int(px.min() + ix0), int(py.min() + iy0),
                int(px.max() + ix0), int(py.max() + iy0),
            ),
        })
    # Merge highly similar clusters left by anti-aliasing / split peaks.
    series.sort(key=lambda s: s["count"], reverse=True)
    kept: List[Dict[str, Any]] = []
    for s in series:
        dup = False
        for k in kept:
            dh = min(abs(s["hue"] - k["hue"]), 360.0 - abs(s["hue"] - k["hue"]))
            if dh < 22.0:
                # Merge pixel coords into the larger cluster.
                k["xs"] = np.concatenate([k["xs"], s["xs"]])
                k["ys"] = np.concatenate([k["ys"], s["ys"]])
                k["count"] = int(k["xs"].size)
                k["bbox"] = (
                    int(min(k["bbox"][0], s["bbox"][0])),
                    int(min(k["bbox"][1], s["bbox"][1])),
                    int(max(k["bbox"][2], s["bbox"][2])),
                    int(max(k["bbox"][3], s["bbox"][3])),
                )
                dup = True
                break
        if not dup:
            kept.append(s)
        if len(kept) >= max_series:
            break
    for i, s in enumerate(kept, 1):
        s["name"] = f"S{i}"
    return kept


def sample_series(
    series: Sequence[Dict[str, Any]],
    box: Dict[str, int],
    sample_x_pixels: Sequence[float],
    sample_labels: Optional[Sequence[str]] = None,
) -> List[Dict[str, Any]]:
    """Median curve y at each sample x (normalized 0=top/1=bottom of plot)."""
    x0, y0, x1, y1 = box["x0"], box["y0"], box["x1"], box["y1"]
    height = max(1, y1 - y0)
    width = max(1, x1 - x0)
    rows: List[Dict[str, Any]] = []
    for idx, xp in enumerate(sample_x_pixels):
        label = sample_labels[idx] if sample_labels and idx < len(sample_labels) else f"{xp:.0f}px"
        values: Dict[str, Any] = {}
        valid: List[Tuple[str, float]] = []
        for s in series:
            xs = s["xs"]
            ys = s["ys"]
            # Prefer pixels in a narrow column window; widen if the curve is dashed.
            chosen = None
            for win in (max(2.0, width * 0.008), max(3.0, width * 0.02), max(5.0, width * 0.045)):
                sel = np.abs(xs - xp) <= win
                if int(sel.sum()) >= 1:
                    chosen = ys[sel]
                    break
            if chosen is None or chosen.size == 0:
                values[s["name"]] = None
                continue
            y_med = float(np.median(chosen))
            y_norm = max(0.0, min(1.0, (y_med - y0) / height))
            values[s["name"]] = round(y_norm, 3)
            valid.append((s["name"], y_norm))
        # Smaller y_norm means higher on the chart (larger value).
        valid.sort(key=lambda t: t[1])
        order = ">".join(name for name, _ in valid) if valid else ""
        rows.append({
            "x": label,
            "x_px": int(round(xp)),
            "values": values,
            "order": order,
        })
    return rows


def _detect_axis_ticks(image_path: str, rgb: np.ndarray, box: Dict[str, int]) -> Dict[str, Any]:
    """Best-effort OCR of numeric labels below the x-axis and left of the y-axis."""
    out: Dict[str, Any] = {"x_labels": [], "y_labels": []}
    try:
        import ocr  # type: ignore
    except Exception:
        return out
    h, w = rgb.shape[:2]
    x0, y0, x1, y1 = box["x0"], box["y0"], box["x1"], box["y1"]
    # x-axis strip below the bottom axis line.
    try:
        crop = (0.0, max(0.0, (y1 - 1) / float(h)), 1.0, 1.0)
        rows = ocr.ocr_lines(image_path, crop=crop, min_conf=0.25, max_lines=40)
        vals = []
        for r in rows:
            m = re.search(r"-?\d+(?:\.\d+)?", str(r.get("text") or ""))
            if m:
                vals.append({"x": int(r.get("x") or 0), "y": int(r.get("y") or 0), "value": float(m.group(0)), "raw": r.get("text")})
        out["x_labels"] = vals
    except Exception:
        pass
    # y-axis strip left of the left axis line.
    try:
        crop2 = (0.0, 0.0, max(0.02, x0 / float(w)), 1.0)
        rows2 = ocr.ocr_lines(image_path, crop=crop2, min_conf=0.25, max_lines=40)
        vals2 = []
        for r in rows2:
            m = re.search(r"-?\d+(?:\.\d+)?", str(r.get("text") or ""))
            if m:
                vals2.append({"x": int(r.get("x") or 0), "y": int(r.get("y") or 0), "value": float(m.group(0)), "raw": r.get("text")})
        out["y_labels"] = vals2
    except Exception:
        pass
    return out


def _detect_tick_pixels(rgb: np.ndarray, box: Dict[str, int]) -> Dict[str, List[float]]:
    """Detect short axis tick marks just below/left of the plot frame."""
    h, w = rgb.shape[:2]
    gray = rgb.astype("float32").mean(axis=2)
    sat = rgb.max(axis=2).astype("float32") - rgb.min(axis=2).astype("float32")
    dark = (gray < 195.0) & (sat < 80.0)
    x0, y0, x1, y1 = box["x0"], box["y0"], box["x1"], box["y1"]
    out: Dict[str, List[float]] = {"x": [], "y": []}
    # x ticks: columns with >=2 dark pixels in the strip immediately below y1.
    strip_h = max(3, min(7, int(h * 0.02) + 1))
    yb = min(h, y1 + 1 + strip_h)
    if y1 + 1 < yb:
        m = dark[y1 + 1:yb, max(0, x0):min(w, x1 + 1)]
        cols = np.where(m.sum(axis=0) >= 2)[0] + max(0, x0)
        out["x"] = _group_centers(cols)
    # y ticks: rows with >=2 dark pixels in the strip immediately left of x0.
    strip_w = max(3, min(7, int(w * 0.02) + 1))
    xa = max(0, x0 - strip_w)
    if xa < x0 - 1:
        m2 = dark[max(0, y0):min(h, y1 + 1), xa:x0]
        rows = np.where(m2.sum(axis=1) >= 2)[0] + max(0, y0)
        out["y"] = _group_centers(rows)
    return out


def _group_centers(values: Sequence[int], gap: int = 2) -> List[float]:
    groups: List[List[int]] = []
    for v in sorted(int(x) for x in values):
        if not groups or v - groups[-1][-1] > gap:
            groups.append([v])
        else:
            groups[-1].append(v)
    return [round(sum(g) / len(g), 1) for g in groups]


def _match_legend_labels(
    image_path: str,
    rgb: np.ndarray,
    series: Sequence[Dict[str, Any]],
    box: Dict[str, int],
) -> None:
    """Best-effort: associate short OCR legend text with nearby colored swatches."""
    if not series:
        return
    try:
        import ocr  # type: ignore
        h, w = rgb.shape[:2]
        x0, y0, x1, y1 = box["x0"], box["y0"], box["x1"], box["y1"]
        rows: List[Dict[str, Any]] = []
        # Legend boxes are usually in a corner of the plot; run OCR on each
        # quadrant crop because full-image auto-crop may drop tiny legend text.
        candidates = [
            (int(x0 + 0.55 * (x1 - x0)), int(y0 + 0.50 * (y1 - y0)), x1, y1),
            (int(x0 + 0.55 * (x1 - x0)), y0, x1, int(y0 + 0.55 * (y1 - y0))),
            (x0, int(y0 + 0.50 * (y1 - y0)), int(x0 + 0.50 * (x1 - x0)), y1),
        ]
        seen_text = set()
        for crop in candidates:
            try:
                for r in ocr.ocr_lines(image_path, crop=crop, min_conf=0.2, max_lines=30):
                    key = (str(r.get("text") or ""), int(r.get("y") or 0))
                    if key not in seen_text:
                        seen_text.add(key)
                        rows.append(r)
            except Exception:
                continue
    except Exception:
        return
    used = set()
    for r in rows:
        txt = str(r.get("text") or "").strip()
        if not txt or len(txt) > 24:
            continue
        if re.fullmatch(r"[-\d.,%]+", txt):
            continue
        tx = int(r.get("x") or 0)
        ty = int(r.get("y") or 0)
        best = None
        best_count = 0
        for si, s in enumerate(series):
            if si in used:
                continue
            xs, ys = s["xs"], s["ys"]
            # OCR's x is the left edge of the band, so the colored swatch usually lies
            # just to its right or left depending on padding; search the nearby row.
            near = (xs >= tx - 12) & (xs <= tx + 90) & (np.abs(ys - ty) <= 12)
            cnt = int(near.sum())
            if cnt > best_count:
                best_count = cnt
                best = si
        if best is not None and best_count >= 3 and not series[best].get("legend"):
            series[best]["legend"] = txt
            used.add(best)


def _arithmetic_sequence(raw: str, max_len: int) -> List[float]:
    """Split a concatenated axis-label OCR string into an arithmetic sequence.

    Example: "51015202530" with 7 ticks -> [5, 10, 15, 20, 25, 30], which is
    then extended backwards to [0, 5, ..., 30]. OCR frequently merges all tick
    labels into one text line because the labels are close together.
    """
    s = re.sub(r"[\s,，]+", "", str(raw or ""))
    if not s or not re.fullmatch(r"\d{2,}", s):
        return []
    best: List[float] = []

    def dfs(pos: int, seq: List[float]) -> None:
        nonlocal best
        if len(seq) > max_len:
            return
        if pos == len(s):
            if len(seq) >= 2 and len(seq) > len(best):
                best = list(seq)
            return
        max_tok = min(len(s) - pos, 4)
        for size in range(1, max_tok + 1):
            tok = s[pos:pos + size]
            if size > 1 and tok[0] == "0":
                continue
            val = float(tok)
            if seq:
                if val <= seq[-1]:
                    continue
                if len(seq) >= 2:
                    step = seq[-1] - seq[-2]
                    if abs((val - seq[-1]) - step) > max(1e-6, abs(step) * 0.04):
                        continue
            seq.append(val)
            dfs(pos + size, seq)
            seq.pop()

    dfs(0, [])
    return best


def _infer_x_range(
    tick_rows: Sequence[Dict[str, Any]],
    tick_count: int,
) -> Optional[Tuple[float, float]]:
    """Infer the first..last x-axis tick values from OCR tick labels."""
    if tick_count < 2 or not tick_rows:
        return None
    ordered = sorted(tick_rows, key=lambda r: int(r.get("x") or 0))
    individual = [float(r["value"]) for r in ordered if r.get("value") is not None]
    # If OCR returned a plausible separate value per tick, use those directly.
    if len(individual) >= max(2, tick_count - 1) and len(individual) <= tick_count + 2:
        vals = sorted(dict.fromkeys(individual))
        if len(vals) >= 2 and all(vals[i + 1] > vals[i] for i in range(len(vals) - 1)):
            raw_len = tick_count
            if len(vals) == raw_len:
                return (vals[0], vals[-1])
            if len(vals) == raw_len - 1:
                step = min(vals[i + 1] - vals[i] for i in range(len(vals) - 1))
                if abs((vals[-1] - vals[0]) - step * (len(vals) - 1)) <= abs(step) * 0.15:
                    if vals[0] > step * 0.5:
                        vals = [vals[0] - step] + vals
                    else:
                        vals = vals + [vals[-1] + step]
                    return (vals[0], vals[-1])
    # Otherwise parse the concatenated digits from all OCR rows in x order.
    joined = "".join(
        re.sub(r"[^\d]", "", str(r.get("raw") or ""))
        for r in ordered
        if str(r.get("raw") or "").strip()
    )
    seq = _arithmetic_sequence(joined, tick_count + 1)
    if len(seq) < 2:
        return None
    step = min(seq[i + 1] - seq[i] for i in range(len(seq) - 1))
    if step <= 0:
        return None
    if len(seq) > tick_count:
        seq = seq[-tick_count:]
    while len(seq) < tick_count:
        if seq[0] > step * 0.5:
            seq = [seq[0] - step] + seq
        else:
            seq = seq + [seq[-1] + step]
    return (float(seq[0]), float(seq[-1]))


def _sample_positions(
    box: Dict[str, int],
    x_values: Optional[Sequence[float]] = None,
    x_range: Optional[Tuple[float, float]] = None,
    n_default: int = 12,
    x_span: Optional[Tuple[float, float]] = None,
) -> Tuple[List[float], List[str]]:
    x0, x1 = box["x0"], box["x1"]
    if x_span is not None and x_span[1] > x_span[0]:
        x0, x1 = x_span
    width = max(1.0, x1 - x0)
    if x_values is not None and len(x_values) > 0:
        vals = [float(v) for v in x_values]
        if x_range is not None and len(x_range) == 2 and float(x_range[1]) != float(x_range[0]):
            lo, hi = float(x_range[0]), float(x_range[1])
            pixels = [x0 + (v - lo) / (hi - lo) * width for v in vals]
        else:
            lo, hi = min(vals), max(vals)
            if hi == lo:
                pixels = [x0 + width / 2.0 for _ in vals]
            else:
                # Spread requested values evenly across the detected axis span.
                span = max(1, len(vals))
                pixels = [x0 + (i + 0.5) / span * width for i in range(len(vals))]
        labels = [f"{v:g}" for v in vals]
        return pixels, labels
    if x_range is not None and len(x_range) == 2 and float(x_range[1]) != float(x_range[0]):
        lo, hi = float(x_range[0]), float(x_range[1])
        span = hi - lo
        if all(abs(v - round(v)) < 1e-6 for v in (lo, hi)) and 1 <= span <= 40:
            vals = list(range(int(round(lo)), int(round(hi)) + 1))
        else:
            vals = [lo + span * i / max(1, n_default - 1) for i in range(n_default)]
        pixels = [x0 + (v - lo) / span * width for v in vals]
        labels = [_fmt_number(v) for v in vals]
        return pixels, labels
    pixels = [x0 + (i + 0.5) / n_default * width for i in range(n_default)]
    labels = [f"{(i + 0.5) / n_default:.2f}" for i in range(n_default)]
    return pixels, labels


def _fmt_number(v: float) -> str:
    if abs(v - round(v)) < 1e-6:
        return str(int(round(v)))
    return f"{v:.2f}".rstrip("0").rstrip(".")


def fit_y_calibration(
    tick_pixels: Sequence[float],
    tick_values: Sequence[float],
) -> Optional[Dict[str, float]]:
    """Fit ``value = slope * y_px + intercept`` from y-axis ticks.

    Returns None when fewer than two distinct ticks exist or the linear fit is
    poor (r^2 < 0.97), so callers never report noisy OCR as calibrated values.
    """
    pairs = []
    # Inputs are aligned (pixel, value) pairs; sort together by pixel position.
    for px, val in zip(tick_pixels, tick_values):
        try:
            fx, fv = float(px), float(val)
        except Exception:
            continue
        if math.isfinite(fx) and math.isfinite(fv):
            pairs.append((fx, fv))
    pairs.sort(key=lambda t: t[0])
    if len(pairs) < 2:
        return None
    xs = np.asarray([p[0] for p in pairs], dtype="float64")
    ys = np.asarray([p[1] for p in pairs], dtype="float64")
    if float(np.ptp(xs)) == 0.0:
        return None
    slope, intercept = np.polyfit(xs, ys, 1)
    pred = slope * xs + intercept
    ss_res = float(np.sum((ys - pred) ** 2))
    ss_tot = float(np.sum((ys - np.mean(ys)) ** 2))
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else 1.0
    if not math.isfinite(float(slope)) or abs(float(slope)) < 1e-12 or r2 < 0.97:
        return None
    return {
        "slope": float(slope),
        "intercept": float(intercept),
        "r2": round(r2, 5),
        "n": len(pairs),
        "min_value": float(ys.min()),
        "max_value": float(ys.max()),
    }


def y_value_from_norm(y_norm: float, box: Dict[str, int], cal: Dict[str, float]) -> float:
    """Convert normalized y (0=top..1=bottom) to calibrated axis value."""
    y_px = box["y0"] + float(y_norm) * max(1, box["y1"] - box["y0"])
    return cal["slope"] * y_px + cal["intercept"]


def _calibrate_from_ocr(
    y_tick_pixels: Sequence[float],
    y_label_rows: Sequence[Dict[str, Any]],
    box: Dict[str, int],
) -> Optional[Dict[str, float]]:
    """Pair OCR y-axis labels to detected tick pixels by proximity."""
    if len(y_tick_pixels) < 2 or not y_label_rows:
        return None
    ticks = sorted(float(p) for p in y_tick_pixels)
    # OCR y coordinates are top-left based and may be offset by a few pixels.
    matched: List[Tuple[float, float]] = []
    used = set()
    for row in y_label_rows:
        val = row.get("value")
        try:
            yv = float(val)
            oy = float(row.get("y") or 0)
        except Exception:
            continue
        best_i = None
        best_d = 1e9
        for i, ty in enumerate(ticks):
            if i in used:
                continue
            d = abs(ty - oy)
            if d < best_d:
                best_d, best_i = d, i
        tol = max(14.0, (box["y1"] - box["y0"]) * 0.08)
        if best_i is not None and best_d <= tol:
            used.add(best_i)
            matched.append((ticks[best_i], yv))
    if len(matched) >= 2:
        matched.sort()
        return fit_y_calibration([p for p, _ in matched], [v for _, v in matched])
    # Fallback: equal counts after deduplicating labels. Top pixels (small y) map to higher values.
    vals = sorted({float(r["value"]) for r in y_label_rows if r.get("value") is not None}, reverse=True)
    if len(vals) == len(ticks):
        return fit_y_calibration(ticks, vals)
    return None


def analyze_chart(
    image_path: str,
    *,
    x_values: Optional[Sequence[float]] = None,
    x_range: Optional[Tuple[float, float]] = None,
    max_series: int = 4,
) -> str:
    """Return a printable deterministic report for a line/scatter chart image."""
    if not os.path.isfile(image_path):
        return f"ERROR: image not found: {image_path}"
    try:
        rgb = _load_rgb(image_path)
    except Exception as exc:
        return f"ERROR: cannot open image: {type(exc).__name__}: {exc}"
    h, w = rgb.shape[:2]
    box = find_plot_box(rgb)
    series = extract_color_series(rgb, box, max_series=max_series)
    _match_legend_labels(image_path, rgb, series, box)
    tick_px = _detect_tick_pixels(rgb, box)
    x_span = (
        (tick_px["x"][0], tick_px["x"][-1])
        if len(tick_px.get("x") or []) >= 2 else None
    )
    display = {
        s["name"]: (f"{s['name']}({s['legend']})" if s.get("legend") else s["name"])
        for s in series
    }
    lines = [
        f"CHART image={image_path} size={w}x{h}",
        f"plot_box x0={box['x0']} y0={box['y0']} x1={box['x1']} y1={box['y1']}",
        "legend: y_norm is 0=top (higher value) .. 1=bottom (lower value); order lists highest first",
    ]
    if tick_px.get("x"):
        lines.append("x_tick_pixels: " + ", ".join(f"{v:g}" for v in tick_px["x"][:20]))
    if tick_px.get("y"):
        lines.append("y_tick_pixels: " + ", ".join(f"{v:g}" for v in tick_px["y"][:20]))
    if not series:
        lines.append("color_series: none detected inside plot box (try a larger image or inspect pixels/OCR)")
    else:
        lines.append(f"color_series: {len(series)} detected")
        for s in series:
            r, g, b = s["rgb"]
            x_a, y_a, x_b, y_b = s["bbox"]
            legend = f" legend={s['legend']!r}" if s.get("legend") else ""
            lines.append(
                f"  {s['name']}: rgb≈({r},{g},{b}) hue={s['hue']:.0f}deg pixels={s['count']} "
                f"bbox=({x_a},{y_a})-({x_b},{y_b}){legend}"
            )
    ticks = _detect_axis_ticks(image_path, rgb, box)
    if ticks.get("x_labels"):
        vals = sorted({_fmt_number(v["value"]) for v in ticks["x_labels"]}, key=lambda z: float(z))
        lines.append("x_axis_ocr_labels: " + ", ".join(vals[:16]))
    if ticks.get("y_labels"):
        vals = sorted({_fmt_number(v["value"]) for v in ticks["y_labels"]}, key=lambda z: float(z))
        lines.append("y_axis_ocr_labels: " + ", ".join(vals[:16]))

    x_range_guess = _infer_x_range(
        ticks.get("x_labels") or [],
        len(tick_px.get("x") or []),
    )
    if x_range_guess is not None:
        lines.append(
            "x_axis_range_guess: "
            + _fmt_number(x_range_guess[0]) + ".." + _fmt_number(x_range_guess[1])
            + " (inferred from tick labels; pass x_values=[...] to sample exact positions)"
        )
    effective_range = x_range if x_range is not None else x_range_guess
    y_cal = _calibrate_from_ocr(tick_px.get("y") or [], ticks.get("y_labels") or [], box)
    if y_cal:
        lines.append(
            "y_value_calibration: value = %.6g * y_px + %.6g (r2=%.4f, n=%d ticks)"
            % (y_cal["slope"], y_cal["intercept"], y_cal["r2"], y_cal["n"])
        )

    numeric_rows: List[Dict[str, Any]] = []
    if series:
        # When x_range is supplied it refers to the first and last detected x tick.
        pixels, labels = _sample_positions(
            box, x_values=x_values, x_range=effective_range, x_span=x_span,
        )
        rows = sample_series(series, box, pixels, labels)
        lines.append("samples:")
        header = "  x     " + "  ".join(f"{display[s['name']]}_ynorm" for s in series) + "   order_top_to_bottom"
        lines.append(header)
        for row in rows:
            vals = []
            num_parts: Dict[str, Any] = {}
            for s in series:
                v = row["values"].get(s["name"])
                vals.append("  None" if v is None else f"{v:6.3f}")
                if v is not None and y_cal is not None:
                    num_parts[s["name"]] = y_value_from_norm(v, box, y_cal)
            numeric_rows.append({"x": row["x"], "values": num_parts})
            order = ">".join(display[n] for n in row["order"].split(">")) if row["order"] else ""
            lines.append(f"  {row['x']:<5} " + "  ".join(vals) + f"   {order}")
        if y_cal is not None:
            lines.append("y_values_est (calibrated from y-axis ticks; approximate):")
            for nr in numeric_rows:
                if not nr["values"]:
                    continue
                parts = [f"{display[name]}≈{val:.4g}" for name, val in nr["values"].items()]
                lines.append(f"  x={nr['x']}: " + "  ".join(parts))
            # Extrema over sampled x positions for each series.
            for s in series:
                pts = [(nr["x"], nr["values"][s["name"]]) for nr in numeric_rows if s["name"] in nr["values"]]
                if pts:
                    hi = max(pts, key=lambda t: t[1])
                    lo = min(pts, key=lambda t: t[1])
                    lines.append(
                        f"  extrema {display[s['name']]}: max≈{hi[1]:.4g} at x={hi[0]}; min≈{lo[1]:.4g} at x={lo[0]}"
                    )
    return "\n".join(lines)


def extract_chart_numbers(
    image_path: str,
    *,
    x_values: Optional[Sequence[float]] = None,
    x_range: Optional[Tuple[float, float]] = None,
    max_series: int = 4,
) -> Dict[str, Any]:
    """Structured numeric extraction (series, y-normalized samples, calibrated values)."""
    if not os.path.isfile(image_path):
        return {"error": f"image not found: {image_path}"}
    rgb = _load_rgb(image_path)
    h, w = rgb.shape[:2]
    box = find_plot_box(rgb)
    series = extract_color_series(rgb, box, max_series=max_series)
    tick_px = _detect_tick_pixels(rgb, box)
    ticks = _detect_axis_ticks(image_path, rgb, box)
    x_span = (tick_px["x"][0], tick_px["x"][-1]) if len(tick_px.get("x") or []) >= 2 else None
    x_guess = _infer_x_range(ticks.get("x_labels") or [], len(tick_px.get("x") or []))
    eff_range = x_range if x_range is not None else x_guess
    y_cal = _calibrate_from_ocr(tick_px.get("y") or [], ticks.get("y_labels") or [], box)
    result: Dict[str, Any] = {
        "image": image_path,
        "size": [w, h],
        "plot_box": box,
        "series": [s["name"] for s in series],
        "y_calibration": y_cal,
        "x_range_guess": list(x_guess) if x_guess else None,
        "samples": [],
        "extrema": {},
    }
    if series:
        pixels, labels = _sample_positions(box, x_values=x_values, x_range=eff_range, x_span=x_span)
        rows = sample_series(series, box, pixels, labels)
        for row in rows:
            item: Dict[str, Any] = {"x": row["x"], "ynorm": dict(row["values"]), "y_values": {}}
            if y_cal is not None:
                for name, v in row["values"].items():
                    if v is not None:
                        item["y_values"][name] = round(y_value_from_norm(v, box, y_cal), 6)
            result["samples"].append(item)
        if y_cal is not None:
            for s in series:
                pts = [(item["x"], item["y_values"][s["name"]]) for item in result["samples"] if s["name"] in item["y_values"]]
                if pts:
                    hi = max(pts, key=lambda t: t[1])
                    lo = min(pts, key=lambda t: t[1])
                    result["extrema"][s["name"]] = {
                        "max": round(hi[1], 6), "max_x": hi[0],
                        "min": round(lo[1], 6), "min_x": lo[0],
                    }
    return result


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("usage: chart.py <image_path> [x_min,x_max] [x1,x2,...]")
        raise SystemExit(2)
    x_rng = None
    x_vals = None
    if len(sys.argv) > 2 and sys.argv[2].strip():
        parts = [float(x) for x in sys.argv[2].split(",") if x.strip()]
        if len(parts) == 2:
            x_rng = (parts[0], parts[1])
    if len(sys.argv) > 3 and sys.argv[3].strip():
        x_vals = [float(x) for x in sys.argv[3].split(",") if x.strip()]
    print(analyze_chart(sys.argv[1], x_values=x_vals, x_range=x_rng))