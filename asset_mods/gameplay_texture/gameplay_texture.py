#!/usr/bin/env python3
"""
Gameplay Note Skin & Hit/Lane Effect Texture Mod (`live/note/customXX` & `effect_asset/live/tap_effect/X`)
===========================================================================================================
Generic AssetBundle texture modder for Project SEKAI (JP / EN) live gameplay visuals:
  - Note sheet (`notes`, 354x1316 RGBA32, 7 vertical 354x186 9-slice sprites)
  - Flick arrows (24 ASTC 6x6 textures: sizes 01..06, normal/critical, straight/diagonal)
  - Slide & trace diamonds (`notes_long_among*`, `notes_friction_among_*`)
  - Hold/slide ribbons & guide line (`longNoteLine`, `traceLine_eff`, `simultaneousLine`)
  - Tap/burst particle sheets (`tex_note_common_all_v2`, `tex_note_common_all`)
  - Lane flash & beam sheet (`tex_note_common_lane`)

Workflows:
  1. Custom PNG directory (`--custom-dir <dir>`):
     Drop any modified `<TextureName>.png` files into `<dir>` (use `--export <dir>`
     first to extract all stock PNG templates at exact dimensions).
  2. External Sonolus skin pack (`--sonolus-url <url>`):
     Imports a Sonolus skin item API URL and maps its sprites cleanly onto
     Project SEKAI's exact `border=(100,0,100,0)` 9-slice bounds and 2x arrow sizes.
  3. Built-in procedural preset (`--preset arcade`):
     Offline 9-slice-safe high-contrast arcade palette renderer (red/gold/blue/green).

Run via uv:
    uv run asset_mods/gameplay_texture/gameplay_texture.py --help
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import UnityPy
from PIL import Image, ImageDraw, ImageFilter

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from asset_mods.story.story_mod import (  # noqa: E402
    ANDROID_PACKAGES,
    bundle_cache_path,
    decrypt_bundle_bytes,
    encrypt_bundle_bytes,
    ensure_bundle_downloaded,
)

MOD_DIR = Path(__file__).resolve().parent
CACHE_DIR = MOD_DIR / "cache"
OUTPUT_DIR = MOD_DIR / "output"

# Exact 7 vertical slices of `notes` (354x1316 RGBA32, border=(100,0,100,0), ppu=108).
# Coordinates are PIL top-down y offsets within the 354x1316 sheet (verified on JP 7.2.0).
@dataclass(frozen=True)
class NoteSliceSpec:
    sprite_name: str
    role: str                             # critical | hold | tap | flick | trace_hold | trace_critical | trace_flick
    pil_y0: int                           # top y of 186px slice inside 354x1316
    body_box: Tuple[int, int, int, int]   # (x0, y0, x1, y1) opaque body inside 354x186 slice
    glow_rgb: Tuple[int, int, int]
    sonolus_color: str                    # Yellow | Green | Cyan | Red (Sonolus Sekai naming)
    is_trace: bool = False


NOTE_SLICES: Tuple[NoteSliceSpec, ...] = (
    # notes_0 (Unity y=1129 -> PIL y=1..187): Critical Tap
    NoteSliceSpec("notes_0", "critical", 1, (50, 46, 304, 140), (255, 210, 60), "Yellow", False),
    # notes_1 (Unity y=941 -> PIL y=189..375): Hold / Slide
    NoteSliceSpec("notes_1", "hold", 189, (57, 53, 297, 133), (50, 155, 255), "Green", False),
    # notes_2 (Unity y=753 -> PIL y=377..563): Normal Tap
    NoteSliceSpec("notes_2", "tap", 377, (57, 53, 297, 133), (255, 65, 85), "Cyan", False),
    # notes_3 (Unity y=565 -> PIL y=565..751): Flick
    NoteSliceSpec("notes_3", "flick", 565, (57, 53, 297, 133), (70, 245, 110), "Red", False),
    # notes_4 (Unity y=377 -> PIL y=753..939): Trace Hold
    NoteSliceSpec("notes_4", "trace_hold", 753, (57, 72, 297, 114), (60, 195, 255), "Green", True),
    # notes_5 (Unity y=189 -> PIL y=941..1127): Trace Critical
    NoteSliceSpec("notes_5", "trace_critical", 941, (50, 65, 304, 121), (255, 215, 70), "Yellow", True),
    # notes_6 (Unity y=1 -> PIL y=1129..1315): Trace Flick
    NoteSliceSpec("notes_6", "trace_flick", 1129, (57, 72, 297, 114), (75, 245, 115), "Red", True),
)

# =============================================================================
# Vectorized HSV Color Utilities (pure NumPy, preserves alpha & anti-aliasing)
# =============================================================================


def rgb_to_hsv_np(rgb: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Convert float32 RGB array in [0, 1] (..., 3) to (H_deg [0, 360), S [0, 1], V [0, 1])."""
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    maxc = np.maximum(np.maximum(r, g), b)
    minc = np.minimum(np.minimum(r, g), b)
    delta = maxc - minc

    h = np.zeros_like(maxc)
    nz = delta > 1e-6
    rm = nz & (maxc == r)
    gm = nz & (maxc == g) & ~rm
    bm = nz & ~rm & ~gm

    h[rm] = (60.0 * ((g[rm] - b[rm]) / delta[rm])) % 360.0
    h[gm] = 60.0 * (((b[gm] - r[gm]) / delta[gm]) + 2.0)
    h[bm] = 60.0 * (((r[bm] - g[bm]) / delta[bm]) + 4.0)

    s = np.zeros_like(maxc)
    v_nz = maxc > 1e-6
    s[v_nz] = delta[v_nz] / maxc[v_nz]
    return h, s, maxc


def hsv_to_rgb_np(h: np.ndarray, s: np.ndarray, v: np.ndarray) -> np.ndarray:
    """Convert (H_deg [0, 360), S [0, 1], V [0, 1]) to float32 RGB array in [0, 1]."""
    h = np.mod(h, 360.0)
    c = v * s
    x = c * (1.0 - np.abs(np.mod(h / 60.0, 2.0) - 1.0))
    m = v - c

    r = np.zeros_like(h)
    g = np.zeros_like(h)
    b = np.zeros_like(h)

    sector = (h // 60.0).astype(np.int32)
    m0 = sector == 0
    m1 = sector == 1
    m2 = sector == 2
    m3 = sector == 3
    m4 = sector == 4
    m5 = sector == 5

    r[m0], g[m0], b[m0] = c[m0], x[m0], 0.0
    r[m1], g[m1], b[m1] = x[m1], c[m1], 0.0
    r[m2], g[m2], b[m2] = 0.0, c[m2], x[m2]
    r[m3], g[m3], b[m3] = 0.0, x[m3], c[m3]
    r[m4], g[m4], b[m4] = x[m4], 0.0, c[m4]
    r[m5], g[m5], b[m5] = c[m5], 0.0, x[m5]

    return np.clip(np.stack([r + m, g + m, b + m], axis=-1), 0.0, 1.0)


def tint_region_to_hue(
    arr: np.ndarray,
    target_hue_deg: float,
    hue_spread: float = 0.25,
    sat_scale: float = 1.05,
    val_scale: float = 1.02,
) -> np.ndarray:
    """
    Remap a colored RGBA image region smoothly toward `target_hue_deg` while
    preserving neutral white cores (S=0), internal gradients, and alpha.
    """
    out = arr.copy()
    rgb = arr[..., :3].astype(np.float32) / 255.0
    h, s, v = rgb_to_hsv_np(rgb)

    sat_mask = (s > 0.15) & (arr[..., 3] > 20)
    if np.any(sat_mask):
        rad = np.deg2rad(h[sat_mask])
        w = s[sat_mask] * (arr[..., 3][sat_mask].astype(np.float32) / 255.0)
        mean_h = math.degrees(math.atan2(float(np.sum(np.sin(rad) * w)), float(np.sum(np.cos(rad) * w)))) % 360.0
        diff = ((h - mean_h + 180.0) % 360.0) - 180.0
        new_h = (target_hue_deg + diff * hue_spread) % 360.0
    else:
        new_h = np.full_like(h, target_hue_deg % 360.0)

    new_s = np.clip(s * sat_scale, 0.0, 1.0)
    new_v = np.clip(v * val_scale, 0.0, 1.0)
    out[..., :3] = np.round(hsv_to_rgb_np(new_h, new_s, new_v) * 255.0).astype(np.uint8)
    return out


def remap_mixed_hues_arcade(arr: np.ndarray) -> np.ndarray:
    """
    Bijective hue mapping for multi-color spark tiles in `tex_note_common_all_v2`:
      - Stock Normal Tap (blue/indigo 195..275 deg) -> Crimson Red (354 deg)
      - Stock Hold/Slide (mint/green 100..195 deg)  -> Electric Cobalt Blue (212 deg)
      - Stock Flick      (pink/mag   275..345 deg)  -> Neon Green (132 deg)
      - Stock Critical   (gold/amber  15..85 deg)   -> Radiant Gold (45 deg)
    """
    out = arr.copy()
    rgb = arr[..., :3].astype(np.float32) / 255.0
    h, s, v = rgb_to_hsv_np(rgb)
    new_h, new_s, new_v = h.copy(), s.copy(), v.copy()

    colored = (s > 0.12) & (arr[..., 3] > 8)
    m_blue = colored & (h >= 195.0) & (h < 275.0)
    m_green = colored & (h >= 100.0) & (h < 195.0)
    m_pink = colored & (h >= 275.0) & (h < 345.0)
    m_gold = colored & (h >= 15.0) & (h < 85.0)

    new_h[m_blue] = (354.0 + (h[m_blue] - 225.0) * 0.20) % 360.0
    new_s[m_blue] = np.clip(s[m_blue] * 1.12, 0.0, 1.0)

    new_h[m_green] = (212.0 + (h[m_green] - 150.0) * 0.25) % 360.0
    new_s[m_green] = np.clip(s[m_green] * 1.10, 0.0, 1.0)

    new_h[m_pink] = (132.0 + (h[m_pink] - 315.0) * 0.22) % 360.0
    new_s[m_pink] = np.clip(s[m_pink] * 1.10, 0.0, 1.0)

    new_h[m_gold] = (45.0 + (h[m_gold] - 48.0) * 0.40) % 360.0
    new_s[m_gold] = np.clip(s[m_gold] * 1.08, 0.0, 1.0)
    new_v[m_gold] = np.clip(v[m_gold] * 1.04, 0.0, 1.0)

    out[..., :3] = np.round(hsv_to_rgb_np(new_h, new_s, new_v) * 255.0).astype(np.uint8)
    return out


# =============================================================================
# Generic Sonolus Skin Atlas Importer (Optional)
# =============================================================================


class SonolusSkinPack:
    """Loads & caches any Sonolus skin item (JSON API URL -> texture + sprite map)."""

    def __init__(self, image: Image.Image, sprites: Dict[str, dict]):
        self.image = image
        self.sprites = sprites

    @classmethod
    def load_url(cls, api_url: str, refresh: bool = False) -> "SonolusSkinPack":
        key = hashlib.md5(api_url.encode("utf-8")).hexdigest()[:12]
        cache_dir = CACHE_DIR / f"sonolus_{key}"
        cache_dir.mkdir(parents=True, exist_ok=True)
        tex_path = cache_dir / "skin_texture.png"
        data_path = cache_dir / "skin_data.json"

        if refresh or not (tex_path.is_file() and data_path.is_file()):
            print(f"  [Download] Đang tải skin từ Sonolus API ({api_url})...")
            hdr = {"User-Agent": "Sekai-Modding"}
            meta = json.loads(
                urllib.request.urlopen(urllib.request.Request(api_url, headers=hdr), timeout=30).read()
            )
            item = meta["item"]
            tex_raw = urllib.request.urlopen(
                urllib.request.Request(item["texture"]["url"], headers=hdr), timeout=60
            ).read()
            data_gz = urllib.request.urlopen(
                urllib.request.Request(item["data"]["url"], headers=hdr), timeout=30
            ).read()
            data_json = json.loads(gzip.decompress(data_gz).decode("utf-8"))
            tex_path.write_bytes(tex_raw)
            data_path.write_text(json.dumps(data_json, ensure_ascii=False), encoding="utf-8")
            print(f"  [OK] Đã cache skin ({len(tex_raw):,} bytes, {len(data_json.get('sprites', []))} sprites)")
        else:
            print(f"  [Cache] Dùng skin đã tải sẵn: {cache_dir.relative_to(REPO_ROOT)}")

        img = Image.open(tex_path).convert("RGBA")
        raw_data = json.loads(data_path.read_text(encoding="utf-8"))
        sprites = {s["name"]: s for s in raw_data.get("sprites", [])}
        return cls(img, sprites)

    def has(self, sprite_name: str) -> bool:
        return sprite_name in self.sprites

    def crop(self, sprite_name: str) -> Image.Image:
        s = self.sprites[sprite_name]
        return self.image.crop((s["x"], s["y"], s["x"] + s["w"], s["y"] + s["h"]))


# =============================================================================
# 9-Slice-Safe Note & Sprite Builders (Sonolus + Procedural Arcade Preset)
# =============================================================================


def _add_outer_glow(
    img: Image.Image,
    glow_rgb: Tuple[int, int, int],
    radius: float = 9.0,
    strength: float = 0.72,
) -> Image.Image:
    alpha = img.getchannel("A")
    blurred = alpha.filter(ImageFilter.GaussianBlur(radius=radius))
    b_arr = np.asarray(blurred, dtype=np.float32) * strength
    glow_arr = np.zeros((img.height, img.width, 4), dtype=np.uint8)
    glow_arr[..., 0] = glow_rgb[0]
    glow_arr[..., 1] = glow_rgb[1]
    glow_arr[..., 2] = glow_rgb[2]
    glow_arr[..., 3] = np.clip(b_arr, 0, 255).astype(np.uint8)
    out = Image.fromarray(glow_arr, "RGBA")
    out.alpha_composite(img)
    return out


def _fit_sonolus_note_9slice(
    skin: SonolusSkinPack,
    spec: NoteSliceSpec,
    slice_w: int = 354,
    slice_h: int = 186,
) -> Image.Image:
    """
    Fit a Sonolus `Sekai Note <Color> Left/Middle/Right` (or Trace Note) into
    Project SEKAI's exact 354x186 slice and 9-slice border `(100, 0, 100, 0)`.
    """
    bx0, by0, bx1, by1 = spec.body_box
    bw, bh = bx1 - bx0, by1 - by0
    canvas = Image.new("RGBA", (slice_w, slice_h), (0, 0, 0, 0))

    if spec.is_trace:
        raw = skin.crop(f"Sekai Trace Note {spec.sonolus_color}")
        bbox = raw.getbbox()
        if bbox:
            raw = raw.crop(bbox)
        rw, rh = raw.size
        cap_src = max(1, int(round(rw * 0.22)))
        cap_dst = max(1, 100 - bx0)
        mid_dst = bw - 2 * cap_dst

        left_cap = raw.crop((0, 0, cap_src, rh)).resize((cap_dst, bh), Image.Resampling.LANCZOS)
        right_cap = raw.crop((rw - cap_src, 0, rw, rh)).resize((cap_dst, bh), Image.Resampling.LANCZOS)
        mid_src = raw.crop((cap_src, 0, rw - cap_src, rh)).resize((max(1, mid_dst), bh), Image.Resampling.LANCZOS)
        m_arr = np.asarray(mid_src, dtype=np.float32)
        col_prof = np.mean(m_arr[:, m_arr.shape[1] // 4 : 3 * m_arr.shape[1] // 4, :], axis=1, keepdims=True)
        mid_clean = Image.fromarray(np.repeat(np.round(col_prof).astype(np.uint8), mid_dst, axis=1), "RGBA")

        body = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
        body.paste(left_cap, (0, 0))
        body.paste(mid_clean, (cap_dst, 0))
        body.paste(right_cap, (cap_dst + mid_dst, 0))
        canvas.alpha_composite(body, (bx0, by0))
        return _add_outer_glow(canvas, spec.glow_rgb, radius=7.0, strength=0.65)

    left_s = skin.crop(f"Sekai Note {spec.sonolus_color} Left")
    mid_s = skin.crop(f"Sekai Note {spec.sonolus_color} Middle")
    right_s = skin.crop(f"Sekai Note {spec.sonolus_color} Right")

    combined_tmp = Image.new("RGBA", (left_s.width + mid_s.width + right_s.width, left_s.height))
    combined_tmp.paste(left_s, (0, 0))
    combined_tmp.paste(mid_s, (left_s.width, 0))
    combined_tmp.paste(right_s, (left_s.width + mid_s.width, 0))
    bbox = combined_tmp.getbbox()
    if bbox:
        lx0, ty0, rx1, ty1 = bbox
        left_s = left_s.crop((lx0, ty0, left_s.width, ty1))
        mid_s = mid_s.crop((0, ty0, mid_s.width, ty1))
        right_s = right_s.crop((0, ty0, rx1 - (combined_tmp.width - right_s.width), ty1))

    cap_w = max(1, 100 - bx0)
    mid_w = bw - 2 * cap_w

    left_cap = left_s.resize((cap_w, bh), Image.Resampling.LANCZOS)
    right_cap = right_s.resize((cap_w, bh), Image.Resampling.LANCZOS)
    mid_resized = mid_s.resize((mid_w, bh), Image.Resampling.LANCZOS)

    # Horizontally uniform center stretch zone + 10px feathered cap transition
    m_arr = np.asarray(mid_resized, dtype=np.float32)
    c0, c1 = max(0, mid_w // 4), min(mid_w, (3 * mid_w) // 4)
    col_prof = np.mean(m_arr[:, c0:c1, :], axis=1, keepdims=True)
    mid_uniform = Image.fromarray(np.repeat(np.round(col_prof).astype(np.uint8), mid_w, axis=1), "RGBA")

    blend_w = min(10, cap_w // 3)
    if blend_w > 0:
        t_left = np.linspace(0.0, 1.0, blend_w, dtype=np.float32)[None, :, None]
        l_arr = np.asarray(left_cap, dtype=np.float32).copy()
        l_arr[:, -blend_w:, :] = l_arr[:, -blend_w:, :] * (1.0 - t_left) + col_prof * t_left
        left_cap = Image.fromarray(np.clip(np.round(l_arr), 0, 255).astype(np.uint8), "RGBA")

        t_right = np.linspace(1.0, 0.0, blend_w, dtype=np.float32)[None, :, None]
        r_arr = np.asarray(right_cap, dtype=np.float32).copy()
        r_arr[:, :blend_w, :] = r_arr[:, :blend_w, :] * (1.0 - t_right) + col_prof * t_right
        right_cap = Image.fromarray(np.clip(np.round(r_arr), 0, 255).astype(np.uint8), "RGBA")

    body = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    body.paste(left_cap, (0, 0))
    body.paste(mid_uniform, (cap_w, 0))
    body.paste(right_cap, (cap_w + mid_w, 0))

    canvas.alpha_composite(body, (bx0, by0))
    return _add_outer_glow(canvas, spec.glow_rgb, radius=10.0, strength=0.72)


_ARCADE_PALETTES: Dict[str, Tuple[Tuple[int, int, int], Tuple[int, int, int], Tuple[int, int, int]]] = {
    "critical": ((255, 246, 170), (242, 190, 26), (168, 114, 10)),
    "hold": ((165, 224, 255), (38, 122, 245), (16, 52, 165)),
    "tap": ((255, 165, 175), (225, 36, 58), (138, 12, 28)),
    "flick": ((178, 255, 190), (42, 212, 74), (16, 128, 40)),
    "trace_hold": ((175, 244, 255), (35, 185, 248), (15, 95, 175)),
    "trace_critical": ((255, 248, 185), (245, 200, 35), (175, 120, 12)),
    "trace_flick": ((185, 255, 195), (52, 225, 82), (20, 132, 42)),
}


def _render_procedural_note_slice(spec: NoteSliceSpec, slice_w: int = 354, slice_h: int = 186) -> Image.Image:
    """Offline procedural arcade note bar (strictly 9-slice compatible)."""
    bx0, by0, bx1, by1 = spec.body_box
    bw, bh = bx1 - bx0, by1 - by0
    top_rgb, mid_rgb, bot_rgb = _ARCADE_PALETTES[spec.role]

    ys = np.linspace(0.0, 1.0, bh, dtype=np.float32)[:, None]
    grad = np.zeros((bh, bw, 3), dtype=np.float32)
    upper = ys < 0.45
    t_up = np.clip(ys / 0.45, 0.0, 1.0)
    t_dn = np.clip((ys - 0.45) / 0.55, 0.0, 1.0)
    for c in range(3):
        grad[..., c] = np.where(
            upper,
            top_rgb[c] * (1.0 - t_up) + mid_rgb[c] * t_up,
            mid_rgb[c] * (1.0 - t_dn) + bot_rgb[c] * t_dn,
        )

    gloss = np.where(ys < 0.36, 0.24 * (1.0 - ys / 0.36), 0.0)
    grad = np.clip(grad + gloss[..., None] * 255.0, 0, 255)

    body_rgba = np.zeros((bh, bw, 4), dtype=np.uint8)
    body_rgba[..., :3] = grad.astype(np.uint8)
    body_rgba[..., 3] = 255

    rad = max(8, bh // 5)
    mask = Image.new("L", (bw, bh), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, bw - 1, bh - 1], radius=rad, fill=255)
    body = Image.fromarray(body_rgba, "RGBA")
    body.putalpha(mask)

    dr = ImageDraw.Draw(body)
    border_w = 5 if not spec.is_trace else 4
    dr.rounded_rectangle([0, 0, bw - 1, bh - 1], radius=rad, outline=(72, 76, 86, 255), width=2)
    dr.rounded_rectangle([2, 2, bw - 3, bh - 3], radius=max(4, rad - 2), outline=(238, 242, 248, 255), width=border_w)
    dr.rounded_rectangle(
        [2 + border_w, 2 + border_w, bw - 3 - border_w, bh - 3 - border_w],
        radius=max(2, rad - border_w - 2),
        outline=(255, 255, 255, 160),
        width=2,
    )

    bar_h = max(6, int(bh * (0.22 if not spec.is_trace else 0.26)))
    bar_y0 = (bh - bar_h) // 2
    bar_pad_x = max(14, int(bw * 0.09))
    dr.rounded_rectangle(
        [bar_pad_x, bar_y0, bw - bar_pad_x, bar_y0 + bar_h],
        radius=max(2, bar_h // 3),
        fill=(252, 253, 255, 248),
        outline=(180, 190, 205, 180),
        width=1,
    )

    canvas = Image.new("RGBA", (slice_w, slice_h), (0, 0, 0, 0))
    canvas.alpha_composite(body, (bx0, by0))
    return _add_outer_glow(canvas, spec.glow_rgb, radius=9.5 if not spec.is_trace else 7.0, strength=0.72)


def build_notes_sheet(skin: Optional[SonolusSkinPack]) -> Image.Image:
    """Build the complete 354x1316 RGBA32 `notes` texture sheet."""
    sheet = Image.new("RGBA", (354, 1316), (0, 0, 0, 0))
    for spec in NOTE_SLICES:
        sl = _fit_sonolus_note_9slice(skin, spec) if skin is not None else _render_procedural_note_slice(spec)
        sheet.paste(sl, (0, spec.pil_y0))
    return sheet


def _render_procedural_arrow(size: Tuple[int, int], critical: bool, diagonal: bool) -> Image.Image:
    w, h = size
    canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    dr = ImageDraw.Draw(canvas)

    fill_rgb = (255, 206, 48, 255) if critical else (64, 242, 104, 255)
    glow_rgb = (255, 185, 20) if critical else (35, 225, 85)
    rim_rgb = (255, 254, 240, 255)

    pad_x = max(10, int(w * 0.09))
    pad_y = max(10, int(h * 0.12))
    thick = max(14, int(h * 0.30))

    if not diagonal:
        pts = [
            (pad_x, h - pad_y - thick // 2),
            (w // 2, pad_y),
            (w - pad_x, h - pad_y - thick // 2),
            (w - pad_x, h - pad_y),
            (w // 2, pad_y + thick),
            (pad_x, h - pad_y),
        ]
    else:
        pts = [
            (pad_x, h - pad_y - thick // 3),
            (int(w * 0.36), pad_y),
            (w - pad_x, int(h * 0.56)),
            (w - pad_x - thick // 3, int(h * 0.56) + thick),
            (int(w * 0.38), pad_y + thick),
            (pad_x + thick // 3, h - pad_y),
        ]

    dr.polygon(pts, fill=fill_rgb, outline=rim_rgb)
    dr.line(pts + [pts[0]], fill=rim_rgb, width=max(3, min(w, h) // 32), joint="curve")
    return _add_outer_glow(canvas, glow_rgb, radius=max(4.0, min(w, h) * 0.05), strength=0.80)


def build_flick_arrow(
    tex_name: str,
    target_size: Tuple[int, int],
    skin: Optional[SonolusSkinPack],
) -> Image.Image:
    critical = "_crtcl_" in tex_name
    diagonal = tex_name.endswith("_diagonal")
    idx = next(int(tok) for tok in tex_name.split("_") if tok.isdigit())

    if skin is None:
        return _render_procedural_arrow(target_size, critical=critical, diagonal=diagonal)

    if critical:
        key = f"Sekai Flick Arrow Yellow {'Up Left' if diagonal else 'Up'} {idx}"
        src = skin.crop(key)
    else:
        key = f"Sekai Flick Arrow Red {'Up Left' if diagonal else 'Up'} {idx}"
        # Guard against packs where Red diagonal 2 duplicates diagonal 3's wider aspect ratio
        if diagonal and idx == 2 and skin.has("Sekai Flick Arrow Yellow Up Left 2"):
            s_r = skin.sprites.get(key, {})
            s_y = skin.sprites["Sekai Flick Arrow Yellow Up Left 2"]
            if s_r.get("w") != s_y.get("w") or s_r.get("h") != s_y.get("h"):
                src_y = skin.crop("Sekai Flick Arrow Yellow Up Left 2")
                src = Image.fromarray(
                    tint_region_to_hue(np.asarray(src_y), 130.0, hue_spread=0.20, sat_scale=1.08), "RGBA"
                )
            else:
                src = skin.crop(key)
        else:
            src = skin.crop(key)

    return src.resize(target_size, Image.Resampling.LANCZOS)


def _render_procedural_diamond(
    size: Tuple[int, int],
    top_rgb: Tuple[int, int, int],
    bot_rgb: Tuple[int, int, int],
) -> Image.Image:
    w, h = size
    cx, cy = w // 2, h // 2
    rx, ry = int(w * 0.36), int(h * 0.36)
    canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    dr = ImageDraw.Draw(canvas)
    dr.polygon([(cx, cy - ry), (cx + rx, cy), (cx, cy), (cx - rx, cy)], fill=(*top_rgb, 255))
    dr.polygon([(cx - rx, cy), (cx + rx, cy), (cx, cy + ry)], fill=(*bot_rgb, 255))
    dr.polygon([(cx, cy - ry), (cx + rx, cy), (cx, cy + ry), (cx - rx, cy)], outline=(255, 255, 255, 240))
    return _add_outer_glow(canvas, top_rgb, radius=max(5.0, min(w, h) * 0.08), strength=0.75)


def build_diamond(tex_name: str, target_size: Tuple[int, int], skin: Optional[SonolusSkinPack]) -> Image.Image:
    if skin is not None:
        if tex_name == "notes_long_among" and skin.has("Sekai Diamond Green"):
            return skin.crop("Sekai Diamond Green").resize(target_size, Image.Resampling.LANCZOS)
        if tex_name == "notes_long_among_crtcl" and skin.has("Sekai Diamond Yellow"):
            return skin.crop("Sekai Diamond Yellow").resize(target_size, Image.Resampling.LANCZOS)
        if tex_name == "notes_friction_among_crtcl" and skin.has("Sekai Trace Diamond Yellow"):
            return skin.crop("Sekai Trace Diamond Yellow").resize(target_size, Image.Resampling.LANCZOS)
        if tex_name == "notes_friction_among_long" and skin.has("Sekai Diamond Green"):
            return skin.crop("Sekai Diamond Green").resize(target_size, Image.Resampling.LANCZOS)
        if tex_name == "notes_friction_among_flick" and skin.has("Sekai Diamond Green"):
            base = skin.crop("Sekai Diamond Green").resize(target_size, Image.Resampling.LANCZOS)
            return Image.fromarray(tint_region_to_hue(np.asarray(base), 130.0, hue_spread=0.18, sat_scale=1.12), "RGBA")

    if "crtcl" in tex_name:
        return _render_procedural_diamond(target_size, (255, 242, 165), (240, 175, 25))
    if "flick" in tex_name:
        return _render_procedural_diamond(target_size, (180, 255, 195), (40, 210, 82))
    return _render_procedural_diamond(target_size, (185, 244, 255), (42, 150, 250))


def remap_slide_ribbon(img: Image.Image) -> Image.Image:
    """Remap `longNoteLine` (306x16) and `traceLine_eff` (306x224) to blue normal / gold critical."""
    arr = np.asarray(img.convert("RGBA")).copy()
    mid_y = arr.shape[0] // 2
    arr[:mid_y] = tint_region_to_hue(arr[:mid_y], 212.0, hue_spread=0.20, sat_scale=1.18, val_scale=1.02)
    arr[mid_y:] = tint_region_to_hue(arr[mid_y:], 45.0, hue_spread=0.30, sat_scale=1.10, val_scale=1.04)
    return Image.fromarray(arr, "RGBA")


def remap_simultaneous_line(img: Image.Image) -> Image.Image:
    arr = np.asarray(img.convert("RGBA")).copy()
    rgb = arr[..., :3].astype(np.float32)
    arr[..., 0] = np.clip(rgb[..., 0] * 1.02, 0, 255).astype(np.uint8)
    arr[..., 1] = np.clip(rgb[..., 1] * 0.99, 0, 255).astype(np.uint8)
    arr[..., 2] = np.clip(rgb[..., 2] * 0.88, 0, 255).astype(np.uint8)
    return Image.fromarray(arr, "RGBA")


# =============================================================================
# Tap & Lane Effect Atlas Remappers (`effect_asset/live/tap_effect/X`)
# =============================================================================


def remap_tap_effect_atlas(img: Image.Image) -> Image.Image:
    """Remap Project SEKAI's 8x8 tile particle sheet (`tex_note_common_all[_v2]`, 1024x1024)."""
    arr = np.asarray(img.convert("RGBA")).copy()
    h, w = arr.shape[:2]
    t = w // 8

    def tile(col0: int, row0: int, col1: int, row1: int) -> Tuple[slice, slice]:
        return slice(row0 * t, row1 * t), slice(col0 * t, col1 * t)

    ys, xs = tile(0, 0, 2, 2)
    arr[ys, xs] = remap_mixed_hues_arcade(arr[ys, xs])
    ys, xs = tile(2, 0, 3, 2)
    arr[ys, xs] = tint_region_to_hue(arr[ys, xs], 212.0, hue_spread=0.22, sat_scale=1.15)
    ys, xs = tile(3, 0, 8, 2)
    arr[ys, xs] = tint_region_to_hue(arr[ys, xs], 354.0, hue_spread=0.18, sat_scale=1.18, val_scale=1.03)

    r2_0, r2_1 = 2 * t, 3 * t
    arr[r2_0:r2_1, 0 : t // 2] = tint_region_to_hue(arr[r2_0:r2_1, 0 : t // 2], 212.0, hue_spread=0.22, sat_scale=1.16)
    arr[r2_0:r2_1, t // 2 : t] = tint_region_to_hue(arr[r2_0:r2_1, t // 2 : t], 130.0, hue_spread=0.20, sat_scale=1.15)
    ys, xs = tile(0, 3, 1, 4)
    arr[ys, xs] = tint_region_to_hue(arr[ys, xs], 354.0, hue_spread=0.18, sat_scale=1.18)

    ys, xs = tile(1, 2, 2, 3)
    arr[ys, xs] = tint_region_to_hue(arr[ys, xs], 354.0, hue_spread=0.15, sat_scale=1.20)
    ys, xs = tile(1, 3, 2, 4)
    arr[ys, xs] = tint_region_to_hue(arr[ys, xs], 44.0, hue_spread=0.25, sat_scale=1.12, val_scale=1.04)
    ys, xs = tile(2, 2, 3, 3)
    arr[ys, xs] = tint_region_to_hue(arr[ys, xs], 354.0, hue_spread=0.15, sat_scale=1.18)

    r0, r1 = 3 * t, 4 * t
    c_mid = 2 * t + t // 2
    arr[r0:r1, 2 * t : c_mid] = tint_region_to_hue(arr[r0:r1, 2 * t : c_mid], 45.0, hue_spread=0.25, sat_scale=1.10)
    arr[r0:r1, c_mid : 3 * t] = tint_region_to_hue(arr[r0:r1, c_mid : 3 * t], 130.0, hue_spread=0.20, sat_scale=1.15)

    ys, xs = tile(3, 2, 4, 3)
    arr[ys, xs] = tint_region_to_hue(arr[ys, xs], 130.0, hue_spread=0.18, sat_scale=1.15)
    ys, xs = tile(3, 3, 4, 4)
    arr[ys, xs] = tint_region_to_hue(arr[ys, xs], 212.0, hue_spread=0.20, sat_scale=1.15)
    ys, xs = tile(4, 2, 8, 4)
    arr[ys, xs] = tint_region_to_hue(arr[ys, xs], 45.0, hue_spread=0.28, sat_scale=1.12, val_scale=1.04)

    ys, xs = tile(0, 4, 4, 6)
    arr[ys, xs] = tint_region_to_hue(arr[ys, xs], 212.0, hue_spread=0.22, sat_scale=1.18, val_scale=1.02)
    ys, xs = tile(4, 4, 8, 6)
    arr[ys, xs] = tint_region_to_hue(arr[ys, xs], 130.0, hue_spread=0.20, sat_scale=1.15, val_scale=1.02)

    ys, xs = tile(0, 6, 8, 8)
    arr[ys, xs] = tint_region_to_hue(arr[ys, xs], 45.0, hue_spread=0.28, sat_scale=1.12, val_scale=1.04)

    return Image.fromarray(arr, "RGBA")


def remap_lane_effect_atlas(img: Image.Image) -> Image.Image:
    """Remap `tex_note_common_lane` (512x512, 4x4 grid of 128x128 tiles)."""
    arr = np.asarray(img.convert("RGBA")).copy()
    t = arr.shape[1] // 4

    arr[0:t, 0:t] = tint_region_to_hue(arr[0:t, 0:t], 354.0, hue_spread=0.15, sat_scale=1.20)
    arr[0:t, t : 2 * t] = tint_region_to_hue(arr[0:t, t : 2 * t], 130.0, hue_spread=0.18, sat_scale=1.16)
    arr[t : 2 * t, 0:t] = tint_region_to_hue(arr[t : 2 * t, 0:t], 45.0, hue_spread=0.25, sat_scale=1.12, val_scale=1.04)
    arr[t : 2 * t, t : 2 * t] = tint_region_to_hue(arr[t : 2 * t, t : 2 * t], 212.0, hue_spread=0.20, sat_scale=1.18)

    c_mid = 2 * t + t // 2
    arr[t : 2 * t, 2 * t : c_mid] = tint_region_to_hue(arr[t : 2 * t, 2 * t : c_mid], 45.0, hue_spread=0.25, sat_scale=1.10)
    arr[t : 2 * t, c_mid : 3 * t] = tint_region_to_hue(arr[t : 2 * t, c_mid : 3 * t], 130.0, hue_spread=0.20, sat_scale=1.15)
    return Image.fromarray(arr, "RGBA")


# =============================================================================
# Export & AssetBundle Patching Pipeline
# =============================================================================


def export_bundle_textures(encrypted_bytes: bytes, out_dir: Path) -> int:
    """Extract all Texture2D assets from an encrypted bundle as editable PNG templates."""
    raw = decrypt_bundle_bytes(encrypted_bytes)
    env = UnityPy.load(raw)
    out_dir.mkdir(parents=True, exist_ok=True)
    count = 0
    for obj in env.objects:
        if obj.type.name != "Texture2D":
            continue
        tex = obj.read()
        img = tex.image
        img.save(out_dir / f"{tex.m_Name}.png")
        print(f"    {tex.m_Name:36s} {tex.m_Width:4d}x{tex.m_Height:<4d} fmt={tex.m_TextureFormat} mips={tex.m_MipCount}")
        count += 1
    return count


def _load_custom_png(custom_dir: Optional[Path], tex_name: str, expected_size: Tuple[int, int]) -> Optional[Image.Image]:
    if custom_dir is None:
        return None
    cand = custom_dir / f"{tex_name}.png"
    if not cand.is_file():
        return None
    img = Image.open(cand).convert("RGBA")
    if img.size != expected_size:
        print(
            f"  [Warn] {cand.name} có kích thước {img.size[0]}x{img.size[1]}, "
            f"tự co về đúng kích thước gốc {expected_size[0]}x{expected_size[1]}."
        )
        img = img.resize(expected_size, Image.Resampling.LANCZOS)
    return img


def _apply_texture_preserve_format(tex_obj, new_img: Image.Image) -> None:
    expected_size = (int(tex_obj.m_Width), int(tex_obj.m_Height))
    if new_img.size != expected_size:
        new_img = new_img.resize(expected_size, Image.Resampling.LANCZOS)
    mips = max(1, int(getattr(tex_obj, "m_MipCount", 1)))
    tex_obj.set_image(new_img.convert("RGBA"), mipmap_count=mips)
    tex_obj.save()


def patch_note_bundle(
    encrypted_bytes: bytes,
    *,
    custom_dir: Optional[Path] = None,
    skin: Optional[SonolusSkinPack] = None,
    use_preset: bool = False,
    preview_dir: Optional[Path] = None,
) -> Tuple[bytes, int]:
    """Patch `live/note/customXX` encrypted AssetBundle with custom PNGs, Sonolus skin, or preset."""
    raw = decrypt_bundle_bytes(encrypted_bytes)
    env = UnityPy.load(raw)

    notes_img = build_notes_sheet(skin) if (skin is not None or use_preset) else None
    replaced = 0

    for obj in env.objects:
        if obj.type.name != "Texture2D":
            continue
        tex = obj.read()
        name = tex.m_Name
        size = (int(tex.m_Width), int(tex.m_Height))

        # Priority 1: explicit custom PNG in `--custom-dir`
        new_img = _load_custom_png(custom_dir, name, size)

        # Priority 2: Sonolus skin pack or procedural preset
        if new_img is None and (skin is not None or use_preset):
            if name == "notes":
                new_img = notes_img
            elif name.startswith("notes_flick_arrow_"):
                new_img = build_flick_arrow(name, size, skin)
            elif name in (
                "notes_long_among",
                "notes_long_among_crtcl",
                "notes_friction_among_long",
                "notes_friction_among_crtcl",
                "notes_friction_among_flick",
            ):
                new_img = build_diamond(name, size, skin)
            elif name in ("longNoteLine", "traceLine_eff"):
                new_img = remap_slide_ribbon(tex.image)
            elif name == "simultaneousLine":
                new_img = remap_simultaneous_line(tex.image)

        if new_img is not None:
            _apply_texture_preserve_format(tex, new_img)
            replaced += 1
            if preview_dir is not None and name in (
                "notes",
                "notes_flick_arrow_03",
                "notes_flick_arrow_crtcl_03",
                "notes_long_among",
                "longNoteLine",
            ):
                preview_dir.mkdir(parents=True, exist_ok=True)
                new_img.save(preview_dir / f"note_{name}.png")

    if replaced == 0:
        raise RuntimeError(
            "Không có texture nào được thay thế trong `live/note/customXX` "
            "(kiểm tra tên file PNG trong `--custom-dir` hoặc thêm `--preset arcade`)."
        )

    repacked = env.file.save(packer="lz4")
    return encrypt_bundle_bytes(repacked), replaced


def patch_effect_bundle(
    encrypted_bytes: bytes,
    *,
    custom_dir: Optional[Path] = None,
    use_preset: bool = False,
    preview_dir: Optional[Path] = None,
) -> Tuple[bytes, int]:
    """Patch `effect_asset/live/tap_effect/X` encrypted AssetBundle with custom PNGs or preset."""
    raw = decrypt_bundle_bytes(encrypted_bytes)
    env = UnityPy.load(raw)
    replaced = 0

    for obj in env.objects:
        if obj.type.name != "Texture2D":
            continue
        tex = obj.read()
        name = tex.m_Name
        size = (int(tex.m_Width), int(tex.m_Height))

        new_img = _load_custom_png(custom_dir, name, size)
        if new_img is None and use_preset:
            if name in ("tex_note_common_all_v2", "tex_note_common_all"):
                new_img = remap_tap_effect_atlas(tex.image)
            elif name == "tex_note_common_lane":
                new_img = remap_lane_effect_atlas(tex.image)

        if new_img is not None:
            _apply_texture_preserve_format(tex, new_img)
            replaced += 1
            if preview_dir is not None and name in ("tex_note_common_all_v2", "tex_note_common_lane"):
                preview_dir.mkdir(parents=True, exist_ok=True)
                new_img.save(preview_dir / f"fx_{name}.png")

    if replaced == 0:
        raise RuntimeError(
            "Không có texture nào được thay thế trong `effect_asset/live/tap_effect/X` "
            "(kiểm tra tên file PNG trong `--custom-dir` hoặc thêm `--preset arcade`)."
        )

    repacked = env.file.save(packer="lz4")
    return encrypt_bundle_bytes(repacked), replaced


# =============================================================================
# CLI Entrypoint
# =============================================================================


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="gameplay_texture.py",
        description=(
            "Mod texture nốt nhạc (`live/note/customXX`) và hiệu ứng bấm/làn "
            "(`effect_asset/live/tap_effect/X`) từ thư mục PNG tự vẽ, URL skin Sonolus, "
            "hoặc preset màu dựng sẵn."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Ví dụ:\n"
            "  # 1. Xuất toàn bộ PNG gốc ra thư mục mẫu để tự chỉnh sửa:\n"
            "  uv run asset_mods/gameplay_texture/gameplay_texture.py --export my_textures\n\n"
            "  # 2. Đóng gói lại các file PNG đã chỉnh sửa trong my_textures/:\n"
            "  uv run asset_mods/gameplay_texture/gameplay_texture.py --custom-dir my_textures\n\n"
            "  # 3. Dùng preset màu arcade dựng sẵn (offline):\n"
            "  uv run asset_mods/gameplay_texture/gameplay_texture.py --preset arcade\n\n"
            "  # 4. Nhập từ URL API skin của máy chủ Sonolus bất kỳ:\n"
            "  uv run asset_mods/gameplay_texture/gameplay_texture.py --sonolus-url https://<server>/sonolus/skins/<id>\n"
        ),
    )
    p.add_argument("--region", choices=("jp", "en"), default="jp", help="Server game: jp (mặc định) hoặc en.")
    p.add_argument(
        "--export",
        type=Path,
        help="Giải nén toàn bộ texture gốc của bundle nốt & hiệu ứng ra thư mục PNG mẫu rồi thoát.",
    )
    p.add_argument(
        "--custom-dir",
        type=Path,
        help="Thư mục chứa các file `<TênTexture>.png` muốn thay thế (chỉ cần đặt những file muốn sửa).",
    )
    p.add_argument(
        "--preset",
        choices=("arcade",),
        default=None,
        help="Dùng bộ màu arcade vẽ tự động (offline) cho các texture chưa có trong `--custom-dir`.",
    )
    p.add_argument(
        "--sonolus-url",
        type=str,
        default=None,
        help="URL API JSON của 1 skin trên máy chủ Sonolus (tự động ánh xạ 9-slice & mũi tên 2x).",
    )
    p.add_argument("--skin", type=int, default=1, help="Slot skin nốt (1 = live/note/custom01, 2 = custom02, ...).")
    p.add_argument("--effect", type=int, default=0, help="Slot hiệu ứng chạm (mặc định: 0 = effect_asset/live/tap_effect/0).")
    p.add_argument("--notes-only", action="store_true", help="Chỉ xử lý bundle skin nốt.")
    p.add_argument("--effects-only", action="store_true", help="Chỉ xử lý bundle hiệu ứng chạm & làn.")
    p.add_argument("--note-bundle", type=Path, help="File bundle nốt gốc có sẵn trên máy (bỏ qua bước tải).")
    p.add_argument("--effect-bundle", type=Path, help="File bundle hiệu ứng gốc có sẵn trên máy.")
    p.add_argument("--refresh", action="store_true", help="Buộc tải lại bundle gốc và cache ngoài.")
    p.add_argument("--output", "-o", type=Path, help="Thư mục đầu ra (mặc định: asset_mods/gameplay_texture/output/<region>).")
    p.add_argument("--preview", type=Path, help="Xuất ảnh PNG xem trước các texture chính sau khi patch.")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.notes_only and args.effects_only:
        raise SystemExit("Không thể bật đồng thời --notes-only và --effects-only.")
    if args.skin < 1 or args.skin > 20:
        raise SystemExit("--skin phải nằm trong khoảng 1..20.")
    if args.effect < 0 or args.effect > 10:
        raise SystemExit("--effect phải nằm trong khoảng 0..10.")

    note_bundle_name = f"live/note/custom{args.skin:02d}"
    fx_bundle_name = f"effect_asset/live/tap_effect/{args.effect}"

    if args.export is not None:
        if not args.effects_only:
            src_note = args.note_bundle or ensure_bundle_downloaded(args.region, note_bundle_name, force=args.refresh)
            print(f"[Export] `{note_bundle_name}` -> {args.export}")
            export_bundle_textures(src_note.read_bytes(), args.export)
        if not args.notes_only:
            src_fx = args.effect_bundle or ensure_bundle_downloaded(args.region, fx_bundle_name, force=args.refresh)
            print(f"[Export] `{fx_bundle_name}` -> {args.export}")
            export_bundle_textures(src_fx.read_bytes(), args.export)
        print(f"\n[OK] Đã xuất ảnh mẫu ra {args.export}. Sửa các file PNG bạn muốn rồi chạy lại với `--custom-dir {args.export}`.")
        return 0

    if args.custom_dir is None and args.preset is None and args.sonolus_url is None:
        raise SystemExit("Cần chỉ định ít nhất một nguồn: `--custom-dir <thư_mục>`, `--sonolus-url <url>`, hoặc `--preset arcade`.")

    out_root = args.output or (OUTPUT_DIR / args.region)
    pkg = ANDROID_PACKAGES[args.region]
    outputs: List[Tuple[str, Path, str, str, int]] = []

    skin: Optional[SonolusSkinPack] = None
    if not args.effects_only and args.sonolus_url:
        skin = SonolusSkinPack.load_url(args.sonolus_url, refresh=args.refresh)

    use_preset = (args.preset == "arcade") or (args.sonolus_url is not None)

    if not args.effects_only:
        src_note = args.note_bundle or ensure_bundle_downloaded(args.region, note_bundle_name, force=args.refresh)
        print(f"[1/2] Đang đóng gói texture nốt cho `{note_bundle_name}`...")
        patched_notes, n_tex = patch_note_bundle(
            src_note.read_bytes(),
            custom_dir=args.custom_dir,
            skin=skin,
            use_preset=(args.preset == "arcade"),
            preview_dir=args.preview,
        )
        cdir, cfile = bundle_cache_path(note_bundle_name)
        dst = out_root / cdir / cfile
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(patched_notes)
        outputs.append((note_bundle_name, dst, cdir, cfile, n_tex))
        print(f"      [OK] Đã patch {n_tex} texture -> {dst} ({len(patched_notes):,} bytes)")

    if not args.notes_only:
        src_fx = args.effect_bundle or ensure_bundle_downloaded(args.region, fx_bundle_name, force=args.refresh)
        print(f"[2/2] Đang đóng gói texture hiệu ứng cho `{fx_bundle_name}`...")
        patched_fx, n_fx = patch_effect_bundle(
            src_fx.read_bytes(),
            custom_dir=args.custom_dir,
            use_preset=use_preset,
            preview_dir=args.preview,
        )
        cdir, cfile = bundle_cache_path(fx_bundle_name)
        dst = out_root / cdir / cfile
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(patched_fx)
        outputs.append((fx_bundle_name, dst, cdir, cfile, n_fx))
        print(f"      [OK] Đã patch {n_fx} texture -> {dst} ({len(patched_fx):,} bytes)")

    print("\n" + "=" * 64)
    print("HOÀN TẤT MOD TEXTURE GAMEPLAY!")
    print("  Hướng dẫn chép vào điện thoại (Android, KHÔNG cần Root):")
    for bname, dst, cdir, cfile, n_tex in outputs:
        print(f"    - {bname} ({n_tex} textures):")
        print(f"        File PC : {dst}")
        print(f"        Đích ĐT : Android/data/{pkg}/files/data/{cdir}/{cfile}")
    if args.preview:
        print(f"  Ảnh preview: {args.preview}")
    print("=" * 64)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
