#!/usr/bin/env python3
"""Project Sekai Critical Perfect package mod (CLI).

Enables a distinct, tighter **Critical Perfect** judgement tier on top of stock Perfect
without changing scoring, combo, life, AP/FC logic, or server ``perfectCount``:

  1. ``libil2cpp.so`` (resolved dynamically via :mod:`pkgcore.il2cpp`):
     * ``Sekai.JudgmentView::Start``: wires ``NoteResult.JustPerfect`` (8) to the dedicated
       sprite slot (repurposing the ``judge_auto`` slot) instead of duplicating ``perfect``.
     * ``Sekai.Live.LiveConfig..cctor``: locates the ``.rodata`` pair
       ``(JustPerfectJudgeTime=1/60, JustPerfectJudgeTimeHalf=1/120)`` and sets
       ``JustPerfectJudgeTimeHalf`` to ``--crit-ms`` (default ``16.67 ms`` = ±1 frame,
       strictly tighter than Perfect's ±41.67 ms).
     * ``Sekai.JudgmentDescriptionView::Excute`` (default on; ``--no-fast-late-perfect`` to
       disable): widens the Fast/Late check from ``Bad..Great`` to ``Bad..Perfect`` so
       non-critical Perfects show ``FAST``/``LATE`` while Critical Perfects stay clean.

  2. ``UnityDataAssetPack.apk`` (resolved dynamically via ``globalgamemanagers`` ResourceManager):
     * Renders a crisp, supersampled arcade-style **CRITICAL PERFECT** (or ``CRITICAL``)
       sprite into the unused top band of ``JudgeAtlas`` (512x512 ASTC 6x6).
     * Updates the ``judge_auto`` Sprite mesh to a clean 4-vertex quad and rewrites its
       ``JudgeAtlas`` ``RenderDataMap`` (``textureRect`` + ``uvTransform``) to match 1:1.
     * Optionally restyles the remaining ``JudgeAtlas`` sprites (``PERFECT``, ``GREAT``,
       ``GOOD``, ``BAD``, ``MISS``, ``FAST``, ``LATE``) in an arcade palette (``--style arcade``)
       or leaves stock Sekai colors intact (``--style sekai``).

Verified on JP arm64 ``com.sega.pjsekai`` 7.2.0 (version_code 300133).
"""

from __future__ import annotations

import argparse
import math
import struct
import sys
import time
import warnings
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont
import UnityPy
from UnityPy.enums import ClassIDType

THIS_DIR = Path(__file__).resolve().parent
PACKAGE_MODS_DIR = THIS_DIR.parent
ROOT_DIR = PACKAGE_MODS_DIR.parent
WORK_DIR = THIS_DIR / "work"
OUTPUT_DIR = THIS_DIR / "output"

sys.path.insert(0, str(PACKAGE_MODS_DIR))
from font_patch import patch_xapk_font  # noqa: E402
from pkgcore import binpatch, il2cpp, xapk, zipio  # noqa: E402
from pkgcore.binpatch import arm64  # noqa: E402
from speed_change import speed_change as speed_mod  # noqa: E402

warnings.filterwarnings("ignore", message="No valid Unity version found.*")

LIB_ENTRY = "lib/arm64-v8a/libil2cpp.so"
UNITY_VERSION = "2022.3.62f2"

# Timing bounds: NormalNote Perfect half-window is 2.5 frames = 41.67 ms.
DEFAULT_CRIT_MS = 16.67   # ±1 frame at 60 FPS (stock JustPerfectJudgeTimeHalf = 8.333 ms)
MIN_CRIT_MS = 4.0
MAX_CRIT_MS = 35.0
STOCK_JUST_PERFECT_TIME = 1.0 / 60.0
STOCK_JUST_PERFECT_HALF = 1.0 / 120.0

# Dedicated top region in 512x512 JudgeAtlas (Unity bottom-up coords; empty in stock 7.2.0)
CRIT_ATLAS_X = 16
CRIT_ATLAS_Y_UNITY = 412   # occupies Unity y=[412..500] (PIL top-down y=[12..100]), above FLICK (max y=391)
CRIT_ATLAS_W = 448
CRIT_ATLAS_H = 88
CRIT_SPRITE_PPU = 114.0    # 88 / 114 = 0.772 world units tall (matches PERFECT 81 / 108 = 0.750)

DEFAULT_FONT_CANDIDATES = (
    ROOT_DIR / "asset_mods" / "font" / "assets" / "FOT-RodinNTLG Pro EB.otf",
    Path(r"C:\Windows\Fonts\ariblk.ttf"),
    Path(r"C:\Windows\Fonts\seguibl.ttf"),
    Path(r"C:\Windows\Fonts\impact.ttf"),
    Path(r"C:\Windows\Fonts\arialbd.ttf"),
)


# ---------------------------------------------------------------------------
# ARM64 decoding / encoding helpers (minimal subset for dynamic resolution)
# ---------------------------------------------------------------------------

def _dec_ldr_x(insn: int) -> Optional[Tuple[int, int, int]]:
    if (insn & 0xFFC00000) != 0xF9400000:
        return None
    return insn & 0x1F, (insn >> 5) & 0x1F, ((insn >> 10) & 0xFFF) * 8


def _enc_ldr_x(rt: int, rn: int, off: int) -> int:
    assert off % 8 == 0 and 0 <= off < 0x8000
    return 0xF9400000 | ((off // 8) << 10) | (rn << 5) | rt


def _dec_movz_w(insn: int) -> Optional[Tuple[int, int]]:
    if (insn & 0xFFE00000) != 0x52800000:  # hw == 0
        return None
    return insn & 0x1F, (insn >> 5) & 0xFFFF


def _dec_sub_imm_w(insn: int) -> Optional[Tuple[int, int, int]]:
    if (insn & 0xFFC00000) != 0x51000000:
        return None
    return insn & 0x1F, (insn >> 5) & 0x1F, (insn >> 10) & 0xFFF


def _dec_cmp_imm_w(insn: int) -> Optional[Tuple[int, int]]:
    if (insn & 0xFFC0001F) != 0x7100001F:
        return None
    return (insn >> 5) & 0x1F, (insn >> 10) & 0xFFF


def _enc_cmp_imm_w(rn: int, imm12: int) -> int:
    return 0x7100001F | ((imm12 & 0xFFF) << 10) | (rn << 5)


def _dec_ldr_d_imm(insn: int) -> Optional[Tuple[int, int, int]]:
    if (insn & 0xFFC00000) != 0xFD400000:
        return None
    return insn & 0x1F, (insn >> 5) & 0x1F, ((insn >> 10) & 0xFFF) * 8


def _is_bl_or_b(insn: int) -> bool:
    return (insn & 0xFC000000) in (0x94000000, 0x14000000)


def _is_b_hi(insn: int) -> bool:
    return (insn & 0xFF00001F) == 0x54000008  # cond == 8 (HI, unsigned >)


def _read_method_words(index: il2cpp.Il2CppIndex, va: int, max_bytes: int = 0x1000) -> List[int]:
    span = min(index.method_span(va), max_bytes)
    if span < 8 or span % 4 != 0:
        raise binpatch.PatchError(f"Invalid method span ({span} B) at VA {va:#x}.")
    return list(struct.unpack(f"<{span // 4}I", index.elf.read_bytes(va, span)))


# ---------------------------------------------------------------------------
# Dynamic IL2CPP patchers (JudgmentView, LiveConfig..cctor, JudgmentDescriptionView)
# ---------------------------------------------------------------------------

def _patch_judgment_view_start(index: il2cpp.Il2CppIndex, buf: bytearray) -> Tuple[int, bool]:
    """Rewire ``sprites.Add(NoteResult.JustPerfect, perfect)`` -> ``auto`` inside ``Sekai.JudgmentView::Start``."""
    va = index.find_method("Sekai", "JudgmentView", "Start")
    words = _read_method_words(index, va, max_bytes=0x300)

    # Locate each `sprites.Add(NoteResult.<X>, this.<field>)` site by matching `mov w1, #<enum>` + nearby `ldr x2, [this_reg, #off]` + `bl/b`.
    slot_loads: Dict[int, Tuple[int, int, int]] = {}  # NoteResult -> (ldr_idx, this_reg, field_off)
    for i, w in enumerate(words):
        mv = _dec_movz_w(w)
        if mv is None or mv[0] != 1 or mv[1] not in (4, 7, 8):
            continue
        enum_val = mv[1]
        # Confirm a call (`bl` or tail `b`) follows within 4 instructions
        if not any(_is_bl_or_b(words[j]) for j in range(i + 1, min(i + 5, len(words)))):
            continue
        # Find `ldr x2, [this_reg, #off]` within 6 instructions before `mov w1, #enum_val`
        for j in range(i - 1, max(-1, i - 7), -1):
            ld = _dec_ldr_x(words[j])
            if ld is not None and ld[0] == 2 and 19 <= ld[1] <= 28 and 0x18 <= ld[2] <= 0x80:
                slot_loads[enum_val] = (j, ld[1], ld[2])
                break

    for req in (4, 7, 8):
        if req not in slot_loads:
            raise binpatch.PatchError(
                f"'crit-perfect-judgment-view': missing NoteResult({req}) sprite registration in JudgmentView::Start."
            )

    auto_idx, auto_reg, off_auto = slot_loads[4]
    _perf_idx, perf_reg, off_perf = slot_loads[7]
    jp_idx, jp_reg, off_jp = slot_loads[8]

    if not (auto_reg == perf_reg == jp_reg):
        raise binpatch.PatchError("'crit-perfect-judgment-view': inconsistent 'this' register in JudgmentView::Start.")
    if off_auto == off_perf:
        raise binpatch.PatchError("'crit-perfect-judgment-view': auto and perfect share the same field offset.")

    off = index.elf.va_to_off(va + jp_idx * 4)
    if off_jp == off_auto:
        return off, True
    if off_jp != off_perf:
        raise binpatch.PatchError(
            f"'crit-perfect-judgment-view': unexpected JustPerfect field offset {off_jp:#x} (expected {off_perf:#x})."
        )

    buf[off : off + 4] = arm64(_enc_ldr_x(2, jp_reg, off_auto))
    return off, False


def _patch_just_perfect_window(
    index: il2cpp.Il2CppIndex,
    buf: bytearray,
    crit_ms: float,
) -> Tuple[int, float, bool]:
    """Patch ``LiveConfig.JustPerfectJudgeTimeHalf`` in ``.rodata`` referenced by ``LiveConfig..cctor``."""
    va = index.find_method("Sekai.Live", "LiveConfig", ".cctor")
    words = _read_method_words(index, va, max_bytes=0x1000)

    pages: Dict[int, int] = {}
    candidates: List[Tuple[int, float, float]] = []  # (rodata_va, f0, f1)
    for i, w in enumerate(words):
        pc = va + i * 4
        adrp = il2cpp._decode_adrp(pc, w)
        if adrp is not None:
            pages[adrp[0]] = adrp[1]
            continue
        ld = _dec_ldr_d_imm(w)
        if ld is not None and ld[1] in pages:
            rva = pages[ld[1]] + ld[2]
            try:
                f0, f1 = struct.unpack("<2f", index.elf.read_bytes(rva, 8))
            except il2cpp.Il2CppError:
                continue
            if abs(f0 - STOCK_JUST_PERFECT_TIME) < 1e-5 and 0.002 <= f1 <= 0.05:
                candidates.append((rva, f0, f1))

    if len(candidates) != 1:
        raise binpatch.PatchError(
            f"'crit-perfect-window': expected 1 (1/60, JustPerfectJudgeTimeHalf) .rodata pair in LiveConfig..cctor, found {len(candidates)}."
        )

    rva, _f0, cur_half = candidates[0]
    half_va = rva + 4
    half_off = index.elf.va_to_off(half_va)
    target_sec = crit_ms / 1000.0

    if abs(cur_half - target_sec) < 1e-6:
        return half_off, cur_half, True
    if abs(cur_half - STOCK_JUST_PERFECT_HALF) > 1e-5:
        # Already patched to another custom crit_ms
        buf[half_off : half_off + 4] = struct.pack("<f", target_sec)
        return half_off, cur_half, False

    buf[half_off : half_off + 4] = struct.pack("<f", target_sec)
    return half_off, cur_half, False


def _patch_fast_late_on_perfect(index: il2cpp.Il2CppIndex, buf: bytearray) -> Tuple[int, bool]:
    """Allow Fast/Late badge on non-critical ``Perfect`` (7) while keeping ``JustPerfect`` (8) clean."""
    va = index.find_method("Sekai", "JudgmentDescriptionView", "Excute")
    words = _read_method_words(index, va, max_bytes=0x120)

    matches: List[Tuple[int, int, int]] = []  # (cmp_idx, cmp_rn, cmp_imm)
    for i in range(len(words) - 2):
        sub = _dec_sub_imm_w(words[i])
        if sub is None or sub[2] != 3:
            continue
        cmp = _dec_cmp_imm_w(words[i + 1])
        if cmp is not None and cmp[0] == sub[0] and cmp[1] in (3, 4) and _is_b_hi(words[i + 2]):
            matches.append((i + 1, cmp[0], cmp[1]))

    if len(matches) != 1:
        raise binpatch.PatchError(
            f"'crit-perfect-fast-late': expected 1 '(result - 3) > 3u' gate in JudgmentDescriptionView::Excute, found {len(matches)}."
        )

    cmp_idx, rn, cur_imm = matches[0]
    off = index.elf.va_to_off(va + cmp_idx * 4)
    if cur_imm == 4:
        return off, True
    buf[off : off + 4] = arm64(_enc_cmp_imm_w(rn, 4))
    return off, False


def apply_il2cpp_patches(
    il2cpp_bytes: bytes,
    meta_bytes: bytes,
    *,
    crit_ms: float,
    fast_late_perfect: bool = True,
) -> Tuple[bytes, List[Tuple[str, int]]]:
    """Resolve IL2CPP metadata dynamically and apply the Critical Perfect binary patches."""
    if not (MIN_CRIT_MS <= crit_ms <= MAX_CRIT_MS):
        raise ValueError(f"--crit-ms must be in {MIN_CRIT_MS:g}..{MAX_CRIT_MS:g}")

    try:
        elf = il2cpp.Elf64(il2cpp_bytes)
        dec_meta = il2cpp.decrypt_metadata(elf, meta_bytes)
        index = il2cpp.Il2CppIndex(elf, dec_meta)
    except il2cpp.Il2CppError as e:
        raise binpatch.PatchError(f"Không phân tích được IL2CPP/metadata: {e}") from e

    buf = bytearray(il2cpp_bytes)
    off_jv, p_jv = _patch_judgment_view_start(index, buf)
    off_win, _old_half, p_win = _patch_just_perfect_window(index, buf, crit_ms)

    sites: List[Tuple[str, int]] = [
        ("crit-perfect-judgment-view", off_jv),
        ("crit-perfect-window", off_win),
    ]
    flags = [p_jv, p_win]

    if fast_late_perfect:
        off_fl, p_fl = _patch_fast_late_on_perfect(index, buf)
        sites.append(("crit-perfect-fast-late", off_fl))
        flags.append(p_fl)

    if all(flags):
        raise binpatch.AlreadyPatchedError("Thư viện libil2cpp.so đã được patch Critical Perfect với cấu hình này.")

    return bytes(buf), sites


# ---------------------------------------------------------------------------
# Pure geometry & rendering helpers (arcade-style JudgeAtlas)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class AtlasQuadSpec:
    atlas_x: float
    atlas_y: float   # Unity bottom-up pixel origin
    width: float
    height: float
    ppu: float

    def uv_transform(self) -> Dict[str, float]:
        """Return Unity SpriteAtlas ``uvTransform`` mapping centered quad vertex pos -> atlas pixels."""
        return {
            "x": float(self.ppu),
            "y": float(self.atlas_x + self.width * 0.5),
            "z": float(self.ppu),
            "w": float(self.atlas_y + self.height * 0.5),
        }

    def quad_vertices(self) -> List[Tuple[float, float, float]]:
        hw = (self.width * 0.5) / self.ppu
        hh = (self.height * 0.5) / self.ppu
        return [
            (-hw, -hh, 0.0),
            (+hw, -hh, 0.0),
            (-hw, +hh, 0.0),
            (+hw, +hh, 0.0),
        ]

    def project_vertex(self, vx: float, vy: float) -> Tuple[float, float]:
        uv = self.uv_transform()
        return vx * uv["x"] + uv["y"], vy * uv["z"] + uv["w"]


def _resolve_bold_font(size: int) -> ImageFont.FreeTypeFont:
    for cand in DEFAULT_FONT_CANDIDATES:
        if cand.is_file():
            return ImageFont.truetype(str(cand), size)
    return ImageFont.load_default()


def _make_gradient_fill(
    w: int,
    h: int,
    stops: Sequence[Tuple[float, Tuple[int, int, int]]],
    *,
    horizontal_rainbow: bool = False,
) -> Image.Image:
    """Create a crisp vertical (or diagonal prismatic-gold) RGBA gradient."""
    y = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    x = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]
    t = np.clip(y * 0.80 + x * 0.20, 0.0, 1.0) if horizontal_rainbow else np.broadcast_to(y, (h, w))

    rgb = np.zeros((h, w, 3), dtype=np.float32)
    for idx in range(len(stops) - 1):
        t0, c0 = stops[idx]
        t1, c1 = stops[idx + 1]
        mask = (t >= t0) & (t <= t1 if idx == len(stops) - 2 else t < t1)
        span = max(t1 - t0, 1e-6)
        alpha = np.clip((t - t0) / span, 0.0, 1.0)
        for ch in range(3):
            rgb[..., ch] = np.where(mask, c0[ch] + (c1[ch] - c0[ch]) * alpha, rgb[..., ch])

    if horizontal_rainbow:
        # Subtle prismatic specular shimmer across horizontal span
        shimmer = 0.5 + 0.5 * np.sin((x * 2.2 - y * 0.9) * math.pi)
        rgb[..., 0] = np.clip(rgb[..., 0] + 22.0 * shimmer, 0, 255)
        rgb[..., 1] = np.clip(rgb[..., 1] + 18.0 * (1.0 - shimmer * 0.5), 0, 255)
        rgb[..., 2] = np.clip(rgb[..., 2] + 55.0 * (1.0 - shimmer) * np.clip(y * 1.4, 0, 1), 0, 255)

    rgba = np.empty((h, w, 4), dtype=np.uint8)
    rgba[..., :3] = np.clip(rgb, 0, 255).astype(np.uint8)
    rgba[..., 3] = 255
    return Image.fromarray(rgba, "RGBA")


def render_arcade_label(
    width: int,
    height: int,
    text: str,
    gradient_stops: Sequence[Tuple[float, Tuple[int, int, int]]],
    *,
    outline_color: Tuple[int, int, int, int] = (24, 14, 4, 255),
    glow_color: Tuple[int, int, int, int] = (255, 220, 80, 210),
    horizontal_rainbow: bool = False,
    sub_text: Optional[str] = None,
    ss: int = 2,
) -> Image.Image:
    """Render a supersampled metallic arcade judgement banner."""
    W, H = width * ss, height * ss
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    # Pick largest font size that fits cleanly with glow + outline margin
    margin_x = int(W * 0.045)
    margin_y = int(H * (0.08 if sub_text else 0.14))
    max_w = W - 2 * margin_x
    max_h = int((H - 2 * margin_y) * (0.64 if sub_text else 1.0))

    font_size = max(12, max_h)
    font = _resolve_bold_font(font_size)
    tmp_draw = ImageDraw.Draw(canvas)
    while font_size > 12:
        bbox = tmp_draw.textbbox((0, 0), text, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        if tw <= max_w and th <= max_h:
            break
        font_size -= 2
        font = _resolve_bold_font(font_size)

    bbox = tmp_draw.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    tx = (W - tw) // 2 - bbox[0]
    ty = (int(H * 0.36) - th // 2 - bbox[1]) if sub_text else ((H - th) // 2 - bbox[1])

    # Build text alpha mask (main + optional sub-banner)
    mask = Image.new("L", (W, H), 0)
    mdraw = ImageDraw.Draw(mask)
    mdraw.text((tx, ty), text, fill=255, font=font)

    sub_mask = Image.new("L", (W, H), 0)
    if sub_text:
        sfont_sz = max(10, int(H * 0.26))
        sfont = _resolve_bold_font(sfont_sz)
        while sfont_sz > 10:
            sb = tmp_draw.textbbox((0, 0), sub_text, font=sfont)
            if (sb[2] - sb[0]) <= max_w * 0.85:
                break
            sfont_sz -= 2
            sfont = _resolve_bold_font(sfont_sz)
        sb = tmp_draw.textbbox((0, 0), sub_text, font=sfont)
        sw, sh = sb[2] - sb[0], sb[3] - sb[1]
        sx = (W - sw) // 2 - sb[0]
        sy = int(H * 0.77) - sh // 2 - sb[1]
        ImageDraw.Draw(sub_mask).text((sx, sy), sub_text, fill=255, font=sfont)

    combined = Image.fromarray(np.maximum(np.array(mask), np.array(sub_mask)), "L")

    # 1. Outer arcade glow
    glow_alpha = combined.filter(ImageFilter.GaussianBlur(radius=4.5 * ss))
    glow_arr = np.array(glow_alpha, dtype=np.float32) * (glow_color[3] / 255.0)
    glow_layer = Image.new("RGBA", (W, H), (glow_color[0], glow_color[1], glow_color[2], 0))
    glow_layer.putalpha(Image.fromarray(np.clip(glow_arr * 1.4, 0, 255).astype(np.uint8), "L"))
    canvas = Image.alpha_composite(canvas, glow_layer)

    # 2. Crisp dark outline (stroke via dilation)
    stroke_r = max(3, int(2.5 * ss) * 2 + 1)
    stroke_mask = combined.filter(ImageFilter.MaxFilter(stroke_r))
    outline_layer = Image.new("RGBA", (W, H), (outline_color[0], outline_color[1], outline_color[2], 0))
    outline_layer.putalpha(stroke_mask)
    canvas = Image.alpha_composite(canvas, outline_layer)

    # 3. Gradient-filled metallic text body
    grad = _make_gradient_fill(W, H, gradient_stops, horizontal_rainbow=horizontal_rainbow)
    grad.putalpha(combined)
    canvas = Image.alpha_composite(canvas, grad)

    # 4. Top glossy specular highlight band on letters
    spec_y = np.linspace(0.0, 1.0, H, dtype=np.float32)[:, None]
    spec_strength = np.clip(1.0 - np.abs(spec_y - 0.28) / 0.16, 0.0, 1.0) * 105.0
    spec_alpha = (np.array(combined, dtype=np.float32) / 255.0) * spec_strength
    spec_layer = Image.new("RGBA", (W, H), (255, 255, 255, 0))
    spec_layer.putalpha(Image.fromarray(np.clip(spec_alpha, 0, 255).astype(np.uint8), "L"))
    canvas = Image.alpha_composite(canvas, spec_layer)

    return canvas.resize((width, height), Image.Resampling.LANCZOS)


def build_arcade_judge_atlas(
    base_atlas: Image.Image,
    sprite_rects_unity: Dict[str, Tuple[int, int, int, int]],
    *,
    label_mode: str = "crit-perfect",
    style: str = "arcade",
) -> Image.Image:
    """Paint Critical Perfect (and optional arcade-palette judgements) onto the 512x512 JudgeAtlas."""
    atlas = base_atlas.convert("RGBA").copy()
    atlas_w, atlas_h = atlas.size
    if (atlas_w, atlas_h) != (512, 512):
        raise RuntimeError(f"Expected 512x512 JudgeAtlas texture, got {atlas_w}x{atlas_h}.")

    # 1. Critical Perfect sprite in the empty top band (Unity y=[412..500] -> PIL y=[12..100])
    pil_y_crit = atlas_h - (CRIT_ATLAS_Y_UNITY + CRIT_ATLAS_H)
    crit_grad = [
        (0.00, (255, 255, 235)),
        (0.28, (255, 235, 95)),
        (0.55, (255, 195, 45)),
        (0.78, (150, 245, 255)),
        (1.00, (255, 145, 235)),
    ]
    if label_mode == "critical":
        crit_img = render_arcade_label(
            CRIT_ATLAS_W, CRIT_ATLAS_H, "CRITICAL", crit_grad,
            outline_color=(35, 18, 0, 255), glow_color=(255, 225, 90, 230),
            horizontal_rainbow=True,
        )
    else:  # crit-perfect (default)
        crit_img = render_arcade_label(
            CRIT_ATLAS_W, CRIT_ATLAS_H, "CRITICAL", crit_grad,
            outline_color=(35, 18, 0, 255), glow_color=(255, 225, 90, 230),
            horizontal_rainbow=True, sub_text="PERFECT",
        )
    atlas.paste(crit_img, (CRIT_ATLAS_X, pil_y_crit))

    if style != "arcade":
        return atlas

    # 2. Restyle remaining judgements in high-contrast arcade colors (preserving exact rects)
    restyle_specs = {
        "judge_perfect": (
            "PERFECT",
            [(0.0, (255, 245, 190)), (0.45, (255, 195, 40)), (1.0, (255, 115, 0))],
            (55, 22, 0, 255), (255, 165, 30, 190),
        ),
        "judge_great": (
            "GREAT",
            [(0.0, (255, 210, 245)), (0.45, (255, 70, 190)), (1.0, (195, 15, 140))],
            (50, 0, 35, 255), (255, 80, 200, 180),
        ),
        "judge_good": (
            "GOOD",
            [(0.0, (215, 255, 225)), (0.45, (55, 230, 115)), (1.0, (0, 155, 70))],
            (0, 42, 18, 255), (60, 235, 130, 170),
        ),
        "judge_bad": (
            "BAD",
            [(0.0, (210, 235, 255)), (0.5, (110, 165, 220)), (1.0, (60, 95, 155))],
            (15, 24, 42, 255), (100, 160, 225, 150),
        ),
        "judge_miss": (
            "MISS",
            [(0.0, (235, 235, 240)), (0.5, (165, 168, 178)), (1.0, (105, 108, 118))],
            (22, 22, 28, 255), (160, 160, 175, 140),
        ),
    }
    for sp_name, (txt, stops, outline, glow) in restyle_specs.items():
        if sp_name not in sprite_rects_unity:
            continue
        rx, ry, rw, rh = sprite_rects_unity[sp_name]
        pil_y = atlas_h - (ry + rh)
        atlas.paste(Image.new("RGBA", (rw, rh), (0, 0, 0, 0)), (rx, pil_y))
        rendered = render_arcade_label(rw, rh, txt, stops, outline_color=outline, glow_color=glow)
        atlas.paste(rendered, (rx, pil_y))

    return atlas


def _rewrite_sprite_to_quad(sprite_tt: dict, quad: AtlasQuadSpec) -> None:
    """Update a Unity Sprite TypeTree to a centered 4-vertex quad matching ``quad``."""
    sprite_tt["m_Rect"] = {"x": 0.0, "y": 0.0, "width": float(quad.width), "height": float(quad.height)}
    sprite_tt["m_Offset"] = {"x": 0.0, "y": 0.0}
    sprite_tt["m_PixelsToUnits"] = float(quad.ppu)

    rd = sprite_tt["m_RD"]
    rd["textureRect"] = {"x": 0.0, "y": 0.0, "width": float(quad.width), "height": float(quad.height)}
    rd["textureRectOffset"] = {"x": 0.0, "y": 0.0}
    rd["atlasRectOffset"] = {"x": -1.0, "y": -1.0}
    rd["uvTransform"] = {
        "x": float(quad.ppu),
        "y": float(quad.width * 0.5),
        "z": float(quad.ppu),
        "w": float(quad.height * 0.5),
    }

    # Stream 0: 4 x float3 (48 bytes, 16-byte aligned); Stream 1: 4 x float2 zero UVs (32 bytes)
    vdata = bytearray()
    for vx, vy, vz in quad.quad_vertices():
        vdata.extend(struct.pack("<3f", vx, vy, vz))
    vdata.extend(b"\x00" * (4 * 8))

    rd["m_VertexData"]["m_VertexCount"] = 4
    rd["m_VertexData"]["m_DataSize"] = bytes(vdata)
    # Clockwise winding (Unity left-handed front face): (0,2,1) & (2,3,1)
    rd["m_IndexBuffer"] = list(struct.pack("<6H", 0, 2, 1, 2, 3, 1))
    if rd.get("m_SubMeshes"):
        sm = rd["m_SubMeshes"][0]
        sm["indexCount"] = 6
        sm["vertexCount"] = 4


def patch_judge_atlas_in_xapk(
    extract_dir: Path,
    *,
    label_mode: str = "crit-perfect",
    style: str = "arcade",
    preview_out: Optional[Path] = None,
) -> None:
    """Patch ``JudgeAtlas`` texture + ``judge_auto`` Sprite geometry in ``UnityDataAssetPack.apk``."""
    UnityPy.config.FALLBACK_UNITY_VERSION = UNITY_VERSION
    res_map = patch_xapk_font.read_resource_manager_map(extract_dir)
    atlas_entries = res_map.get("atlas/judgeatlas")
    if not atlas_entries:
        raise RuntimeError("Không tìm thấy resource 'atlas/judgeatlas' trong globalgamemanagers.")
    atlas_hash = atlas_entries[0][0]
    data_apk = patch_xapk_font.find_data_apk(extract_dir, atlas_hash)

    quad = AtlasQuadSpec(
        atlas_x=CRIT_ATLAS_X,
        atlas_y=CRIT_ATLAS_Y_UNITY,
        width=CRIT_ATLAS_W,
        height=CRIT_ATLAS_H,
        ppu=CRIT_SPRITE_PPU,
    )

    replacements: Dict[str, bytes] = {}
    with zipfile.ZipFile(data_apk, "r") as zf:
        # 1. Read JudgeAtlas SpriteAtlas
        atlas_entry = f"assets/bin/Data/{atlas_hash}"
        env_atlas = UnityPy.load(zf.read(atlas_entry))
        sf_atlas = next(iter(env_atlas.files.values()))
        atlas_exts = [e.path for e in getattr(sf_atlas, "externals", [])]

        atlas_obj = next((o for o in env_atlas.objects if o.type == ClassIDType.SpriteAtlas), None)
        if atlas_obj is None:
            raise RuntimeError("Không tìm thấy SpriteAtlas trong atlas/judgeatlas.")
        atlas_tt = atlas_obj.read_typetree()

        names: List[str] = atlas_tt["m_PackedSpriteNamesToIndex"]
        packed = atlas_tt["m_PackedSprites"]
        rdm = atlas_tt["m_RenderDataMap"]
        if "judge_auto" not in names:
            raise RuntimeError("JudgeAtlas thiếu sprite 'judge_auto'.")

        auto_idx = names.index("judge_auto")
        auto_pptr = packed[auto_idx]
        auto_hash = atlas_exts[auto_pptr["m_FileID"] - 1]
        tex_pptr = rdm[auto_idx][1]["texture"]
        tex_hash = atlas_exts[tex_pptr["m_FileID"] - 1]
        tex_pid = tex_pptr["m_PathID"]

        # Collect existing sprite pixel rectangles (Unity bottom-up)
        sprite_rects: Dict[str, Tuple[int, int, int, int]] = {}
        for i, nm in enumerate(names):
            tr = rdm[i][1]["textureRect"]
            sprite_rects[nm] = (
                int(round(tr["x"])),
                int(round(tr["y"])),
                int(round(tr["width"])),
                int(round(tr["height"])),
            )

        # Verify top strip does not collide with any existing sprite
        max_existing_top = max(ry + rh for ry, rh in ((r[1], r[3]) for r in sprite_rects.values()))
        if max_existing_top > CRIT_ATLAS_Y_UNITY - 4:
            raise RuntimeError(
                f"JudgeAtlas layout changed (existing sprites reach y={max_existing_top}, overlapping Critical slot y={CRIT_ATLAS_Y_UNITY})."
            )

        # 2. Update JudgeAtlas RenderDataMap entry for judge_auto -> top Critical Perfect slot
        auto_rd = rdm[auto_idx][1]
        auto_rd["textureRect"] = {
            "x": float(quad.atlas_x),
            "y": float(quad.atlas_y),
            "width": float(quad.width),
            "height": float(quad.height),
        }
        auto_rd["textureRectOffset"] = {"x": 0.0, "y": 0.0}
        auto_rd["atlasRectOffset"] = {"x": float(quad.atlas_x), "y": float(quad.atlas_y)}
        auto_rd["uvTransform"] = quad.uv_transform()
        atlas_obj.save_typetree(atlas_tt)
        replacements[atlas_entry] = sf_atlas.save()

        # 3. Update judge_auto Sprite mesh to clean 4-vertex quad
        auto_entry = f"assets/bin/Data/{auto_hash}"
        env_auto = UnityPy.load(zf.read(auto_entry))
        auto_sp = next((o for o in env_auto.objects if o.type == ClassIDType.Sprite), None)
        if auto_sp is None:
            raise RuntimeError(f"Không tìm thấy Sprite trong {auto_hash}.")
        auto_tt = auto_sp.read_typetree()
        _rewrite_sprite_to_quad(auto_tt, quad)
        auto_sp.save_typetree(auto_tt)
        replacements[auto_entry] = next(iter(env_auto.files.values())).save()

        # 4. Paint & re-encode JudgeAtlas Texture2D (ASTC 6x6)
        tex_entry = f"assets/bin/Data/{tex_hash}"
        env_tex = UnityPy.load(zf.read(tex_entry))
        tex_obj = next((o for o in env_tex.objects if o.type == ClassIDType.Texture2D and o.path_id == tex_pid), None)
        if tex_obj is None:
            raise RuntimeError(f"Không tìm thấy Texture2D path_id={tex_pid} trong {tex_hash}.")
        tex_data = tex_obj.read()
        new_atlas_img = build_arcade_judge_atlas(
            tex_data.image,
            sprite_rects,
            label_mode=label_mode,
            style=style,
        )
        if preview_out is not None:
            preview_out.parent.mkdir(parents=True, exist_ok=True)
            new_atlas_img.save(preview_out)
        tex_data.image = new_atlas_img
        tex_data.save()
        replacements[tex_entry] = next(iter(env_tex.files.values())).save()
        print(
            f"      Patch {data_apk.name} :: JudgeAtlas ({tex_data.m_Name}, {style}/{label_mode}) "
            f"+ judge_auto quad ({CRIT_ATLAS_W}x{CRIT_ATLAS_H})"
        )

    zipio.patch_apk_rebuild(data_apk, replacements)


# ---------------------------------------------------------------------------
# Combined XAPK patcher + CLI
# ---------------------------------------------------------------------------

def make_patcher(
    *,
    crit_ms: float = DEFAULT_CRIT_MS,
    fast_late_perfect: bool = True,
    label_mode: str = "crit-perfect",
    style: str = "arcade",
    preview_out: Optional[Path] = None,
) -> xapk.Patcher:
    """Return a patcher callable for :func:`pkgcore.xapk.build_modded_xapk`."""
    def patcher(extract_dir: Path) -> None:
        # 1. Patch libil2cpp.so
        try:
            meta_bytes = il2cpp.read_metadata_from_splits(extract_dir)
        except il2cpp.Il2CppError as e:
            raise binpatch.PatchError(str(e)) from e

        patched_apks = 0
        for apk_file in sorted(extract_dir.glob("*.apk")):
            with zipfile.ZipFile(apk_file, "r") as zf:
                if LIB_ENTRY not in zf.namelist():
                    continue
                raw = zf.read(LIB_ENTRY)
            patched, sites = apply_il2cpp_patches(
                raw,
                meta_bytes,
                crit_ms=crit_ms,
                fast_late_perfect=fast_late_perfect,
            )
            for name, off in sites:
                print(f"      Patch {apk_file.name} :: {name:28s} @ file offset {off:#x}")
            if len(raw) > 50 * 1024 * 1024:
                print("      Đang ghi lại APK (file lớn, bước này mất ~1 phút)...")
            zipio.replace_entries(apk_file, {LIB_ENTRY: patched})
            patched_apks += 1
        if patched_apks == 0:
            raise binpatch.PatchError(f"Không có split APK nào chứa '{LIB_ENTRY}'.")

        # 2. Patch JudgeAtlas + judge_auto Sprite in UnityDataAssetPack.apk
        patch_judge_atlas_in_xapk(
            extract_dir,
            label_mode=label_mode,
            style=style,
            preview_out=preview_out,
        )

    return patcher


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Thêm cấp đánh giá Critical Perfect có cửa sổ chặt hơn Perfect\n"
            "bằng cách kích hoạt tầng NoteResult.JustPerfect có sẵn trong engine + patch JudgeAtlas.\n"
            "Điểm số, combo, HP, AP/FC và perfectCount gửi lên server giữ nguyên 100%."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Ví dụ:\n"
            "  uv run package_mods/crit_perfect/crit_perfect.py                   # ±16.67ms, style arcade\n"
            "  uv run package_mods/crit_perfect/crit_perfect.py --crit-ms 20.83   # ±1.25 frame (nửa Perfect)\n"
            "  uv run package_mods/crit_perfect/crit_perfect.py --label critical  # nhãn ngắn CRITICAL\n"
            "  uv run package_mods/crit_perfect/crit_perfect.py --style sekai     # giữ màu gốc cho chữ khác\n"
        ),
    )
    parser.add_argument(
        "--crit-ms",
        type=float,
        default=DEFAULT_CRIT_MS,
        help=f"Nửa cửa sổ Critical Perfect tính bằng ms (mặc định: {DEFAULT_CRIT_MS:g} ms = ±1 frame; khoảng {MIN_CRIT_MS:g}..{MAX_CRIT_MS:g} ms, Perfect gốc là ±41.67 ms).",
    )
    parser.add_argument(
        "--label",
        choices=("crit-perfect", "critical"),
        default="crit-perfect",
        help="Nhãn hiển thị: crit-perfect (CRITICAL PERFECT) hoặc critical (CRITICAL).",
    )
    parser.add_argument(
        "--style",
        choices=("arcade", "sekai"),
        default="arcade",
        help="Bảng màu JudgeAtlas: arcade (mặc định, đồng bộ bảng màu tương phản cao) hoặc sekai (chỉ thêm Critical Perfect).",
    )
    parser.add_argument(
        "--no-fast-late-perfect",
        action="store_true",
        help="Không hiện FAST/LATE trên Perfect thường (mặc định: hiện FAST/LATE trên Perfect thường, ẩn trên Critical Perfect).",
    )
    parser.add_argument(
        "--speed-ms",
        type=float,
        default=None,
        help="Tùy chọn: kết hợp patch tốc độ chạy chữ hội thoại (ms/ký tự, VD: 35).",
    )
    parser.add_argument(
        "--preview",
        type=Path,
        default=None,
        help="Lưu ảnh PNG xem trước JudgeAtlas sau khi render.",
    )
    xapk.add_common_args(parser, "package_mods/crit_perfect/output/<pkg>_v<ver>_crit_<ms>ms_signed.xapk")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if not (MIN_CRIT_MS <= args.crit_ms <= MAX_CRIT_MS):
        print(f"[LỖI] --crit-ms phải nằm trong khoảng {MIN_CRIT_MS:g}..{MAX_CRIT_MS:g}", file=sys.stderr)
        sys.exit(1)

    t_start = time.time()
    toolchain = xapk.prepare_toolchain()
    source = xapk.resolve_source(args)

    crit_tag = f"{args.crit_ms:g}ms".replace(".", "_")
    output = (
        args.output.resolve()
        if args.output
        else OUTPUT_DIR / f"{source.tag}_crit_{crit_tag}_{args.style}_signed.xapk"
    )

    patchers: List[xapk.Patcher] = [
        make_patcher(
            crit_ms=args.crit_ms,
            fast_late_perfect=not args.no_fast_late_perfect,
            label_mode=args.label,
            style=args.style,
            preview_out=args.preview.resolve() if args.preview else None,
        )
    ]
    if args.speed_ms is not None:
        patchers.append(speed_mod.make_patcher(args.speed_ms))

    try:
        xapk.build_modded_xapk(
            source,
            output,
            patchers,
            work_dir=WORK_DIR,
            toolchain=toolchain,
            sign=xapk.sign_options_from_args(args),
            keep_work=args.keep_work,
            patch_label=f"patch Critical Perfect (±{args.crit_ms:g}ms, {args.style})",
        )
    except binpatch.PatchError as e:
        print(f"[LỖI] {e}", file=sys.stderr)
        sys.exit(1)

    lines = [
        f"Critical  : ±{args.crit_ms:g} ms (Perfect thường: ±{args.crit_ms:g}..41.67 ms; điểm/combo/AP giữ nguyên)",
        f"Hiển thị  : {args.label} (style={args.style}, Fast/Late trên Perfect thường={'Bật' if not args.no_fast_late_perfect else 'Tắt'})",
        f"Target    : {source.tag} (resolved dynamically from IL2CPP + ResourceManager)",
    ]
    xapk.print_result("HOÀN TẤT!", output, t_start, lines)


if __name__ == "__main__":
    main()
