"""
Reusable image loader with a module-level cache.

This is the ONLY place the game reads image files. Results are cached
per (filename, alpha, size) so repeated loads return the same surface
object, which is why loaded surfaces must never be mutated (flip or
scale into a NEW surface instead).
"""

from pathlib import Path

import pygame


# Project assets root, resolved from this file so it works no matter
# where the game is launched from: repo/assets/images.
IMAGE_DIR = Path(__file__).resolve().parents[2] / "assets" / "images"

# Cache storage, filled lazily on first request of each unique key.
_image_cache = {}


# numpy availability for the fast white-key sweep (pygame.surfarray
# is a numpy-backed module; pygame raises lazily when numpy is
# missing). The Python fallback sweep runs whenever numpy is absent.
try:
    import numpy as _numpy
    from pygame import surfarray as _surfarray
except ImportError:
    _numpy = None
    _surfarray = None


def load_image(filename, *, alpha=False, size=None, smooth=False,
               key_white=True):
    """Load an image from the project's assets/images directory.

    alpha=True converts for per-pixel transparency (units, building
    sprites); alpha=False is faster for opaque art. size rescales
    before caching, so differently-sized loads are cached separately
    (smooth=True picks smoothscale — the right resampler for big
    downscales like the 1088x976 infantry frames).

    key_white=True is the DEFAULT: the art pack is .jpeg poses on a
    light studio canvas (white, or a uniform light-grey canvas where
    a milky source backdrop flattened), and the canvas is keyed to
    alpha 0 at load at its detected level (see
    _key_white_background). Real cut-out art (alpha-carrying .png)
    passes through untouched. Pass key_white=False for FULL-BLEED
    opaque art — menu/ground/banner pictures where white is part of
    the image, never a backdrop.

    Raises FileNotFoundError for missing files; callers that can go
    without the art should catch it and fall back (see block_drawer).
    """
    key = (filename, alpha, size, smooth, key_white)

    if key not in _image_cache:
        if filename is None:
            raise FileNotFoundError("No image filename given")

        path = IMAGE_DIR / filename

        if not path.is_file():
            raise FileNotFoundError(f"Image not found: {path}")

        image = pygame.image.load(str(path))
        image = image.convert_alpha() if alpha else image.convert()

        if key_white:
            image = _key_white_background(image)

        if size is not None:
            if smooth:
                image = pygame.transform.smoothscale(image, size)
            else:
                image = pygame.transform.scale(image, size)

        _image_cache[key] = image

    return _image_cache[key]


# Light backdrops at or above this border level are studio canvases.
# The pack's borders sit at 252-255; the gate still tolerates a
# uniform light-grey canvas (a low-alpha dark backdrop layer baked
# over white) so a future export keys instead of showing a grey box.
# Full-bleed photos (menu / banner art, ~45-50) sit far below and are
# never keyed.
_WHITE_KEY_MIN_BACKDROP = 180


def _sweep_white(surface, level):
    """Per-pixel Python fallback for _key_white_background."""
    for y in range(surface.get_height()):
        for x in range(surface.get_width()):
            color = surface.get_at((x, y))
            if min(color.r, color.g, color.b) >= level:
                surface.set_at((x, y), (color.r, color.g, color.b, 0))


def _border_median(surface, step=8):
    """Median min-channel of the surface's inner border ring.

    The border is backdrop on every studio piece, and sampling it
    (rather than trusting the four corners) survives corner outliers
    and jpeg noise. `step` keeps the scan cheap (a few hundred reads).
    """
    w, h = surface.get_size()
    values = []
    for x in range(0, w, step):
        for y in (1, h - 2):
            color = surface.get_at((x, y))
            values.append(min(color.r, color.g, color.b))
    for y in range(0, h, step):
        for x in (1, w - 2):
            color = surface.get_at((x, y))
            values.append(min(color.r, color.g, color.b))
    values.sort()
    return values[len(values) // 2]


def _key_white_background(surface, threshold=240):
    """Zero the alpha of a uniform light studio backdrop.

    USER ART RULE: the .jpeg poses carry no alpha — the subject sits
    on a light studio canvas. When the surface is FULLY opaque and
    its border is a light backdrop (>= _WHITE_KEY_MIN_BACKDROP), every
    pixel with all channels >= the detected level goes alpha 0; real
    cut-out art (alpha-carrying .png) passes through untouched.

    The level is `min(threshold, border_median - 10)` — capped at the
    classic 240 so pure-white art keys exactly as before, while a
    uniform light-grey canvas (a low-alpha dark backdrop layer baked
    over white) keys at its own level instead of showing as a grey
    box. Operates in place on the cache-owned surface.
    """
    w, h = surface.get_size()
    if w < 8 or h < 8:
        return surface   # not a studio piece; leave it alone

    corners = [
        surface.get_at(point)
        for point in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1))
    ]
    if any(c.a != 255 for c in corners):
        return surface   # real transparency somewhere: not a flat canvas

    backdrop = _border_median(surface)
    if backdrop < _WHITE_KEY_MIN_BACKDROP:
        return surface   # dark/colourful border: full-bleed art, not a canvas

    level = min(threshold, backdrop - 10)

    if _numpy is not None and _surfarray is not None:
        try:
            red = _surfarray.pixels_red(surface)
            green = _surfarray.pixels_green(surface)
            blue = _surfarray.pixels_blue(surface)
            alpha = _surfarray.pixels_alpha(surface)
            mask = ((red >= level) & (green >= level)
                    & (blue >= level))
            alpha[mask] = 0
            del red, green, blue, alpha
        except (NotImplementedError, ModuleNotFoundError):
            _sweep_white(surface, level)
    else:
        _sweep_white(surface, level)

    return surface


def load_first_image(filenames, *, alpha=False, size=None, smooth=False,
                     key_white=True):
    """Load the first candidate that exists; (None, None) when none do.

    Returns (surface_or_None, filename_or_None) — the winning FILENAME
    rides along because every consumer needs it again: buildings and
    the infantry frames reload the SAME file at native resolution for
    the CLOSE view's hires blit, and effects key off the resolved name.
    Callers that only need the surface unpack the first slot.

    Candidates are tried in order, every hit served from the shared
    cache. Callers that can live without art check for None and draw
    a block instead (never crash on missing art).
    """
    for filename in filenames:
        try:
            return (
                load_image(
                    filename,
                    alpha=alpha,
                    size=size,
                    smooth=smooth,
                    key_white=key_white,
                ),
                filename,
            )
        except FileNotFoundError:
            continue
    return None, None


_OPQ_BBOX_CACHE = {}


def opaque_bbox(filename, *, alpha_min=20, step=2, pad=8):
    """(minx, miny, maxx, maxy) opaque-content box of an art file.

    USER RULE (proportional bunker art): some building art canvases
    carry large transparent margins, so scaling the FULL canvas into
    a footprint box distorts the building. This finds the opaque
    content box (alpha >= alpha_min, sampled every `step` px for
    speed, widened by `pad`, clamped to the canvas). jpeg backdrops
    are keyed white at load (load_image's default), so their margins
    measure as transparent here too. Cached per filename — the
    per-pixel python scan costs a few seconds once per file per
    process. Empty canvases fall back to the full canvas.
    """
    if filename not in _OPQ_BBOX_CACHE:
        img = load_image(filename, alpha=True)
        w, h = img.get_size()
        minx, miny, maxx, maxy = w, h, -1, -1
        for y in range(0, h, step):
            for x in range(0, w, step):
                if img.get_at((x, y)).a >= alpha_min:
                    if x < minx: minx = x
                    if x > maxx: maxx = x
                    if y < miny: miny = y
                    if y > maxy: maxy = y
        if maxy < 0:
            box = (0, 0, w, h)
        else:
            box = (
                max(0, minx - pad),
                max(0, miny - pad),
                min(w, maxx + step + pad),
                min(h, maxy + step + pad),
            )
        _OPQ_BBOX_CACHE[filename] = box

    return _OPQ_BBOX_CACHE[filename]


def aspect_fit_contain(src_w, src_h, box_w, box_h):
    """Largest (w, h) <= box with the source's exact aspect ratio.

    Never distorts: the single scale factor is min of both axes.
    """
    scale = min(box_w / max(src_w, 1), box_h / max(src_h, 1))
    return max(1, round(src_w * scale)), max(1, round(src_h * scale))

