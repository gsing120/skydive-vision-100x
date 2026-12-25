"""Pure-Pillow perceptual verification: noise-tolerant target patches,
ambient-motion masking from FrameRing history, and optical scroll verification.

No external dependencies beyond Pillow (already pinned in pyproject.toml).
Every public function tolerates synthetic/undecodable test frames gracefully so
offline unit tests using dummy frame payloads never crash.
"""

from __future__ import annotations

import hashlib
import threading
from collections import OrderedDict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from io import BytesIO

from PIL import Image, ImageChops, ImageStat

from ..types import Frame

# Coarse tile grid used for ambient-motion detection and non-ambient change scoring.
# 160x120 divides cleanly into 16x12 tiles of 10x10 pixels, so BOX downscaling
# computes every tile's exact mean absolute difference in C in ~0.05 ms.
GRID_COLS = 16
GRID_ROWS = 12
TILE_SIZE = 10
THUMB_SIZE = (GRID_COLS * TILE_SIZE, GRID_ROWS * TILE_SIZE)  # (160, 120)
_CACHE_MAX = 64

# A transition touching more than this fraction of tiles between two consecutive
# pre-action frames is treated as a whole-screen event (tab switch, scroll,
# window switch) rather than a localized ambient animation (video, ticker, clock).
_MAX_AMBIENT_PAIR_FRACTION = 0.60

# Bounded thread-safe LRU cache keyed by (blake2b-16, mode, size) so we never
# retain references to full-resolution JPEG byte buffers.
_CACHE_LOCK = threading.Lock()
_THUMB_CACHE: OrderedDict[tuple[bytes, str, tuple[int, int]], tuple[Image.Image, tuple[int, int]]] = OrderedDict()

ImageLike = bytes | Frame | Image.Image


@dataclass(frozen=True)
class PatchDiff:
    """Result of comparing a target bounding box between two frames."""

    changed: bool
    mad: float
    changed_ratio: float
    max_delta: int
    box: tuple[int, int, int, int]


@dataclass(frozen=True)
class ScreenChange:
    """Result of comparing two frames outside known ambient-motion tiles."""

    changed: bool
    reason: str  # identical | resized | undecodable_fallback | non_ambient_change | ambient_only | below_noise
    non_ambient_mad: float
    max_tile_mad: int
    changed_tiles: int
    ambient_tiles: int


@dataclass(frozen=True)
class ScrollVerification:
    """Result of verifying whether a scroll command moved viewport content."""

    moved: bool
    method: str  # identical | resized | undecodable_fallback | ambient_only | below_noise | optical_shift | opposite_shift | viewport_change
    shift_px: tuple[int, int]
    direction_ok: bool
    viewport_mad: float
    ambient_tiles: int
    confidence: float


def _raw_bytes(src: ImageLike) -> bytes | None:
    if isinstance(src, Frame):
        return src.jpeg
    if isinstance(src, bytes):
        return src
    return None


def _decode_rgb(src: ImageLike) -> Image.Image | None:
    if isinstance(src, Image.Image):
        return src.convert("RGB") if src.mode != "RGB" else src
    raw = _raw_bytes(src)
    if not raw:
        return None
    try:
        with Image.open(BytesIO(raw)) as im:
            im.load()
            return im.convert("RGB")
    except Exception:
        return None


def _decode_thumb_rgb(src: ImageLike, size: tuple[int, int] = THUMB_SIZE) -> tuple[Image.Image, tuple[int, int]] | None:
    """Return (RGB thumbnail at `size`, original `(w, h)`), or None.

    Uses RGB rather than grayscale L so isoluminant UI transitions (such as
    red `(255, 0, 0)` -> green `(0, 128, 0)`, whose luma differs by only ~1)
    are never missed."""
    if isinstance(src, Image.Image):
        orig = src.size
        rgb = src.convert("RGB") if src.mode != "RGB" else src
        thumb = rgb.resize(size, Image.Resampling.BILINEAR)
        return thumb, orig
    raw = _raw_bytes(src)
    if not raw:
        return None
    digest = hashlib.blake2b(raw, digest_size=16).digest()
    key = (digest, "RGB", size)
    with _CACHE_LOCK:
        cached = _THUMB_CACHE.get(key)
        if cached is not None:
            _THUMB_CACHE.move_to_end(key)
            return cached
    try:
        with Image.open(BytesIO(raw)) as im:
            orig = im.size
            thumb = im.convert("RGB").resize(size, Image.Resampling.BILINEAR)
    except Exception:
        return None
    entry = (thumb, orig)
    with _CACHE_LOCK:
        _THUMB_CACHE[key] = entry
        _THUMB_CACHE.move_to_end(key)
        while len(_THUMB_CACHE) > _CACHE_MAX:
            _THUMB_CACHE.popitem(last=False)
    return entry


def _tile_mads(a_thumb: Image.Image, b_thumb: Image.Image) -> bytes:
    """Mean per-pixel max-channel RGB difference (0..255) for each of the
    GRID_COLS*GRID_ROWS tiles."""
    diff = ImageChops.difference(a_thumb, b_thumb)
    r, g, b = diff.split()
    diff_max = ImageChops.lighter(ImageChops.lighter(r, g), b)
    return diff_max.resize((GRID_COLS, GRID_ROWS), Image.Resampling.BOX).tobytes()


def patch_changed(
    before: ImageLike,
    after: ImageLike,
    box: tuple[int, int, int, int],
    *,
    mad_threshold: float = 4.5,
    pixel_delta: int = 12,
    changed_ratio: float = 0.08,
    low_delta: int = 6,
    low_ratio_threshold: float = 0.25,
) -> PatchDiff:
    """Noise-tolerant target-patch comparison between two frames.

    Ignores JPEG re-compression jitter (1-4 luminance units) and tiny 1px
    blinking caret fringes (< 5% of patch area), while reliably flagging real
    content/color/occlusion changes over the target region.
    """
    raw_a, raw_b = _raw_bytes(before), _raw_bytes(after)
    if raw_a is not None and raw_b is not None and raw_a == raw_b:
        return PatchDiff(False, 0.0, 0.0, 0, box)

    im_a, im_b = _decode_rgb(before), _decode_rgb(after)
    if im_a is None or im_b is None:
        diff_flag = (raw_a != raw_b) if (raw_a is not None and raw_b is not None) else True
        return PatchDiff(
            diff_flag,
            255.0 if diff_flag else 0.0,
            1.0 if diff_flag else 0.0,
            255 if diff_flag else 0,
            box,
        )

    if im_a.size != im_b.size:
        return PatchDiff(True, 255.0, 1.0, 255, box)

    w, h = im_a.size
    x0 = max(0, min(w, int(box[0])))
    y0 = max(0, min(h, int(box[1])))
    x1 = max(x0, min(w, int(box[2])))
    y1 = max(y0, min(h, int(box[3])))
    clipped = (x0, y0, x1, y1)
    if x1 <= x0 or y1 <= y0:
        return PatchDiff(False, 0.0, 0.0, 0, clipped)

    crop_a = im_a.crop(clipped)
    crop_b = im_b.crop(clipped)
    diff = ImageChops.difference(crop_a, crop_b)
    stat = ImageStat.Stat(diff)
    mad = sum(stat.mean) / len(stat.mean)
    max_delta = int(max(hi for _, hi in stat.extrema))

    r, g, b = diff.split()
    diff_max = ImageChops.lighter(ImageChops.lighter(r, g), b)
    hist = diff_max.histogram()
    total_px = (x1 - x0) * (y1 - y0)
    high_ratio = sum(hist[pixel_delta:]) / total_px if total_px else 0.0
    low_ratio = sum(hist[low_delta:]) / total_px if total_px else 0.0

    changed = (high_ratio >= changed_ratio) or (mad >= mad_threshold and low_ratio >= low_ratio_threshold)
    return PatchDiff(changed, mad, high_ratio, max_delta, clipped)


def _rect_to_tiles(rect: Sequence[int | float], frame_size: tuple[int, int]) -> set[int]:
    """Project an `[x, y, w, h]` rectangle onto the GRID_COLS x GRID_ROWS tile grid."""
    if len(rect) != 4:
        return set()
    fw, fh = frame_size
    if fw <= 0 or fh <= 0:
        return set()
    x, y, rw, rh = (float(v) for v in rect)
    if rw <= 0 or rh <= 0:
        return set()
    # Skip rectangles covering most of the frame so whole-screen transitions never
    # blind the verifier.
    if (rw * rh) / (fw * fh) > _MAX_AMBIENT_PAIR_FRACTION:
        return set()
    c0 = max(0, min(GRID_COLS - 1, int(x * GRID_COLS / fw)))
    r0 = max(0, min(GRID_ROWS - 1, int(y * GRID_ROWS / fh)))
    c1 = max(c0, min(GRID_COLS - 1, int((x + rw - 1e-6) * GRID_COLS / fw)))
    r1 = max(r0, min(GRID_ROWS - 1, int((y + rh - 1e-6) * GRID_ROWS / fh)))
    out: set[int] = set()
    for row in range(r0, r1 + 1):
        base = row * GRID_COLS
        for col in range(c0, c1 + 1):
            out.add(base + col)
    return out


def _expand_ambient_strips(raw_ambient: set[int]) -> set[int]:
    """Expand localized ambient motion to cover sliding horizontal banners,
    progress bars, tickers, and 1-tile animation fringes without over-masking.

    - Any row with >= 3 moving tiles is treated as an animated horizontal band
      (ticker / progress bar / bottom live banner) and completed across its row.
    - Isolated smaller clusters (e.g. a corner spinner or video box) are dilated
      by 1 tile in each direction so frame-to-frame motion at the cluster edge
      stays masked.
    - Expansion is skipped if it would exceed 50% of the frame.
    """
    if not raw_ambient:
        return set()
    expanded = set(raw_ambient)
    total = GRID_COLS * GRID_ROWS
    max_expanded = total // 2

    # 1) Complete horizontal animated bands (progress bars, tickers, live banners).
    row_counts = [sum(1 for c in range(GRID_COLS) if (r * GRID_COLS + c) in raw_ambient) for r in range(GRID_ROWS)]
    band_tiles = set(expanded)
    for r, count in enumerate(row_counts):
        if count >= 3:
            base = r * GRID_COLS
            for c in range(GRID_COLS):
                band_tiles.add(base + c)
    if len(band_tiles) <= max_expanded:
        expanded = band_tiles

    # 2) Dilate remaining localized clusters by 1 tile to cover edge motion.
    dilated = set(expanded)
    for idx in raw_ambient:
        r, c = divmod(idx, GRID_COLS)
        for dr in (-1, 0, 1):
            nr = r + dr
            if not (0 <= nr < GRID_ROWS):
                continue
            for dc in (-1, 0, 1):
                nc = c + dc
                if 0 <= nc < GRID_COLS:
                    dilated.add(nr * GRID_COLS + nc)
    if len(dilated) <= max_expanded:
        expanded = dilated
    return expanded


def tile_changes(
    before: ImageLike,
    after: ImageLike,
    *,
    threshold: int = 3,
) -> set[int] | None:
    """Return tile indices (`0..GRID_COLS*GRID_ROWS-1`) whose RGB max-channel
    MAD between `before` and `after` is at least `threshold`, or `None` if
    either frame is undecodable or their sizes differ."""
    dec_a, dec_b = _decode_thumb_rgb(before), _decode_thumb_rgb(after)
    if dec_a is None or dec_b is None or dec_a[1] != dec_b[1]:
        return None
    mads = _tile_mads(dec_a[0], dec_b[0])
    return {i for i, v in enumerate(mads) if v >= threshold}


def recurring_ambient_tiles(
    transitions: Sequence[set[int]],
    *,
    min_hits: int = 2,
) -> set[int]:
    """Return ambient tile indices that changed in at least `min_hits`
    localized transitions (clocks, tickers, spinners, videos), ignoring
    whole-screen switches (`>60%` of tiles) and one-shot UI state changes."""
    total_tiles = GRID_COLS * GRID_ROWS
    max_pair_tiles = int(total_tiles * _MAX_AMBIENT_PAIR_FRACTION)
    counts: dict[int, int] = {}
    for moving in transitions:
        if 0 < len(moving) <= max_pair_tiles:
            for idx in moving:
                counts[idx] = counts.get(idx, 0) + 1
    raw = {idx for idx, hits in counts.items() if hits >= min_hits}
    return _expand_ambient_strips(raw) if raw else set()


def ambient_tile_mask(
    baseline_frames: Sequence[ImageLike] = (),
    exclude_rects: Iterable[Sequence[int | float]] = (),
    *,
    frame_size: tuple[int, int],
    ambient_threshold: int = 3,
    ambient_min_hits: int = 1,
) -> set[int]:
    """Return tile indices (`0..GRID_COLS*GRID_ROWS-1`) that were already changing
    before the action (videos, tickers, animated banners, clocks).

    Derived automatically from consecutive `baseline_frames` (e.g., pre-action
    `FrameRing` entries) unioned with any client-reported `exclude_rects`.
    """
    ambient: set[int] = set()
    for rect in exclude_rects:
        ambient |= _rect_to_tiles(rect, frame_size)

    decoded: list[Image.Image] = []
    for f in baseline_frames:
        res = _decode_thumb_rgb(f)
        if res is not None and res[1] == frame_size:
            decoded.append(res[0])

    total_tiles = GRID_COLS * GRID_ROWS
    max_pair_tiles = int(total_tiles * _MAX_AMBIENT_PAIR_FRACTION)
    hits: dict[int, int] = {}
    for prev, curr in zip(decoded, decoded[1:]):
        mads = _tile_mads(prev, curr)
        moving = {i for i, v in enumerate(mads) if v >= ambient_threshold}
        if 0 < len(moving) <= max_pair_tiles:
            for i in moving:
                hits[i] = hits.get(i, 0) + 1
    observed_motion = {i for i, n in hits.items() if n >= ambient_min_hits}
    if observed_motion:
        ambient |= _expand_ambient_strips(observed_motion)
    return ambient


def meaningful_change(
    before: ImageLike,
    after: ImageLike,
    *,
    baseline_frames: Sequence[ImageLike] = (),
    exclude_rects: Iterable[Sequence[int | float]] = (),
    tile_threshold: int = 4,
    mad_threshold: float = 2.0,
    ambient_threshold: int = 3,
    ambient_min_hits: int = 1,
) -> ScreenChange:
    """Decide whether `after` shows a real UI reaction outside ambient-motion tiles."""
    raw_a, raw_b = _raw_bytes(before), _raw_bytes(after)
    if raw_a is not None and raw_b is not None and raw_a == raw_b:
        return ScreenChange(False, "identical", 0.0, 0, 0, 0)

    dec_a, dec_b = _decode_thumb_rgb(before), _decode_thumb_rgb(after)
    if dec_a is None or dec_b is None:
        diff_flag = (raw_a != raw_b) if (raw_a is not None and raw_b is not None) else True
        return ScreenChange(
            diff_flag, "undecodable_fallback", 255.0 if diff_flag else 0.0, 255 if diff_flag else 0, 0, 0
        )

    thumb_a, size_a = dec_a
    thumb_b, size_b = dec_b
    if size_a != size_b:
        return ScreenChange(True, "resized", 255.0, 255, GRID_COLS * GRID_ROWS, 0)

    ambient = ambient_tile_mask(
        baseline_frames,
        exclude_rects,
        frame_size=size_a,
        ambient_threshold=ambient_threshold,
        ambient_min_hits=ambient_min_hits,
    )
    mads = _tile_mads(thumb_a, thumb_b)
    total = GRID_COLS * GRID_ROWS
    active_indices = [i for i in range(total) if i not in ambient]
    if not active_indices:
        active_indices = list(range(total))
        ambient_count = 0
    else:
        ambient_count = len(ambient)

    active_mads = [mads[i] for i in active_indices]
    non_ambient_mad = sum(active_mads) / len(active_mads)
    max_tile = max(active_mads)
    changed_tiles = sum(1 for v in active_mads if v >= tile_threshold)

    if max_tile >= tile_threshold or non_ambient_mad >= mad_threshold:
        return ScreenChange(True, "non_ambient_change", non_ambient_mad, max_tile, changed_tiles, ambient_count)

    # Non-ambient tiles stayed still. Distinguish ambient-only animation from
    # whole-frame compression noise.
    ambient_moved = any(mads[i] >= tile_threshold for i in ambient)
    reason = "ambient_only" if ambient_moved else "below_noise"
    return ScreenChange(False, reason, non_ambient_mad, max_tile, 0, ambient_count)


def _largest_clean_band(ambient: set[int], *, axis: str) -> tuple[int, int, int, int]:
    """Return `(c0, r0, c1, r1)` (exclusive end) of a clean non-ambient interior
    rectangle suitable for 1D optical translation matching."""
    # Trim edge rows/cols that are mostly ambient (>= 50% of tiles ambient).
    row_clean = [
        sum(1 for c in range(GRID_COLS) if (r * GRID_COLS + c) in ambient) < GRID_COLS // 2 for r in range(GRID_ROWS)
    ]
    col_clean = [
        sum(1 for r in range(GRID_ROWS) if (r * GRID_COLS + c) in ambient) < GRID_ROWS // 2 for c in range(GRID_COLS)
    ]

    def longest_run(flags: list[bool]) -> tuple[int, int]:
        best_s, best_e = 0, len(flags)
        cur_s: int | None = None
        best_len = 0
        for idx, ok in enumerate(flags):
            if ok and cur_s is None:
                cur_s = idx
            elif not ok and cur_s is not None:
                if idx - cur_s > best_len:
                    best_s, best_e, best_len = cur_s, idx, idx - cur_s
                cur_s = None
        if cur_s is not None and len(flags) - cur_s > best_len:
            best_s, best_e, best_len = cur_s, len(flags), len(flags) - cur_s
        return (best_s, best_e) if best_len >= 3 else (0, len(flags))

    r0, r1 = longest_run(row_clean)
    c0, c1 = longest_run(col_clean)
    return (c0 * TILE_SIZE, r0 * TILE_SIZE, c1 * TILE_SIZE, r1 * TILE_SIZE)


def _optical_shift_1d(
    strip_a: Image.Image,
    strip_b: Image.Image,
    *,
    vertical: bool,
) -> tuple[int, float, float] | None:
    """Search for a 1D rigid translation between grayscale `strip_a` and `strip_b`.

    Returns `(best_shift, best_err, zero_err)` in strip pixels, where positive
    shift means content moved upward (for `vertical=True`, i.e. scroll down:
    `strip_b[y]` matches `strip_a[y + s]`) or leftward (for `vertical=False`,
    i.e. scroll right: `strip_b[x]` matches `strip_a[x + s]`).
    Returns None when the strip lacks texture or room to search.
    """
    w, h = strip_a.size
    length = h if vertical else w
    if length < 24 or (w < 16 if vertical else h < 16):
        return None

    # Require enough texture in at least one RGB channel that shift correlation
    # is meaningful (skip flat solid frames).
    if max(ImageStat.Stat(strip_a).stddev) < 5.0:
        return None

    max_shift = max(4, min(length // 3, 40))
    if length - 2 * max_shift < 12:
        return None

    if vertical:
        target = strip_b.crop((0, max_shift, w, h - max_shift))
    else:
        target = strip_b.crop((max_shift, 0, w - max_shift, h))

    def score(shift: int) -> float:
        if vertical:
            cand = strip_a.crop((0, max_shift + shift, w, h - max_shift + shift))
        else:
            cand = strip_a.crop((max_shift + shift, 0, w - max_shift + shift, h))
        means = ImageStat.Stat(ImageChops.difference(cand, target)).mean
        return float(sum(means) / len(means))

    zero_err = score(0)
    if zero_err < 1.5:
        return (0, zero_err, zero_err)

    # Coarse stride-2 sweep then fine +-1 refinement around best non-zero candidate.
    best_s = 0
    best_err = zero_err
    for s in range(-max_shift, max_shift + 1, 2):
        if s == 0:
            continue
        err = score(s)
        if err < best_err:
            best_s, best_err = s, err

    if best_s != 0:
        for s in (best_s - 1, best_s + 1):
            if s == 0 or not (-max_shift <= s <= max_shift):
                continue
            err = score(s)
            if err < best_err:
                best_s, best_err = s, err
    else:
        # Also check +/-1 in case a tiny 1px scroll happened on coarse skip.
        for s in (-1, 1):
            err = score(s)
            if err < best_err:
                best_s, best_err = s, err

    return (best_s, best_err, zero_err)


def verify_scroll(
    before: ImageLike,
    after: ImageLike,
    *,
    x: int | None = None,
    y: int | None = None,
    dx: int = 0,
    dy: int = 0,
    baseline_frames: Sequence[ImageLike] = (),
    exclude_rects: Iterable[Sequence[int | float]] = (),
    tile_threshold: int = 4,
    mad_threshold: float = 2.0,
) -> ScrollVerification:
    """Verify that a scroll command moved content in the target viewport.

    1. Rejects identical frames and ambient-only updates (e.g. a playing video
       or animated banner while the scrollable viewport remained stationary).
    2. When non-ambient content changed and has visual texture, runs 1D optical
       translation search along the commanded axis (`dy` or `dx`) to confirm
       shift magnitude and direction (catching strong opposite-direction moves).
    3. Falls back cleanly to verified `viewport_change` for untextured/solid
       test fixtures or virtualized views that re-render without rigid pixel
       shift, once ambient-only noise has been ruled out.
    """
    del x, y  # reserved for future multi-pane viewport weighting

    change = meaningful_change(
        before,
        after,
        baseline_frames=baseline_frames,
        exclude_rects=exclude_rects,
        tile_threshold=tile_threshold,
        mad_threshold=mad_threshold,
    )
    if not change.changed:
        return ScrollVerification(
            moved=False,
            method=change.reason,
            shift_px=(0, 0),
            direction_ok=False,
            viewport_mad=change.non_ambient_mad,
            ambient_tiles=change.ambient_tiles,
            confidence=1.0,
        )
    if change.reason in ("resized", "undecodable_fallback"):
        return ScrollVerification(
            moved=True,
            method=change.reason,
            shift_px=(0, 0),
            direction_ok=True,
            viewport_mad=change.non_ambient_mad,
            ambient_tiles=change.ambient_tiles,
            confidence=0.5,
        )

    # Attempt 1D optical translation correlation on the largest clean non-ambient band.
    dec_a, dec_b = _decode_thumb_rgb(before), _decode_thumb_rgb(after)
    if dec_a is not None and dec_b is not None and (dx or dy):
        thumb_a, (fw, fh) = dec_a
        thumb_b, _ = dec_b
        ambient = ambient_tile_mask(baseline_frames, exclude_rects, frame_size=(fw, fh))
        vertical = abs(dy) >= abs(dx)
        band = _largest_clean_band(ambient, axis="y" if vertical else "x")
        strip_a = thumb_a.crop(band)
        strip_b = thumb_b.crop(band)
        shift_res = _optical_shift_1d(strip_a, strip_b, vertical=vertical)
        if shift_res is not None:
            best_s, best_err, zero_err = shift_res
            expected_sign = (1 if dy > 0 else -1) if vertical else (1 if dx > 0 else -1)
            scale = (fh / THUMB_SIZE[1]) if vertical else (fw / THUMB_SIZE[0])
            shift_val = int(round(best_s * scale))
            shift_px = (0, shift_val) if vertical else (shift_val, 0)

            if best_s != 0 and best_err <= zero_err * 0.65 and (zero_err - best_err) >= 2.0:
                conf = min(1.0, max(0.0, 1.0 - best_err / max(zero_err, 1e-6)))
                if best_s * expected_sign > 0:
                    return ScrollVerification(
                        moved=True,
                        method="optical_shift",
                        shift_px=shift_px,
                        direction_ok=True,
                        viewport_mad=zero_err,
                        ambient_tiles=change.ambient_tiles,
                        confidence=conf,
                    )
                if best_err <= zero_err * 0.40 and (zero_err - best_err) >= 4.0 and abs(best_s) >= 2:
                    return ScrollVerification(
                        moved=False,
                        method="opposite_shift",
                        shift_px=shift_px,
                        direction_ok=False,
                        viewport_mad=zero_err,
                        ambient_tiles=change.ambient_tiles,
                        confidence=conf,
                    )

    return ScrollVerification(
        moved=True,
        method="viewport_change",
        shift_px=(0, 0),
        direction_ok=True,
        viewport_mad=change.non_ambient_mad,
        ambient_tiles=change.ambient_tiles,
        confidence=0.7,
    )
