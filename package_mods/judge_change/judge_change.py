#!/usr/bin/env python3
"""Project Sekai judgement window patcher (package mod, CLI, experimental).

How the game works (reverse engineered from the JP arm64 build):
  * Judgement windows come from the server master table ``ingameJudgeFrames`` and are
    expressed in frames (1 frame = 1/60 s).
  * ``Sekai.MasterIngameJudgeFrame.OnAfterDeserialize`` multiplies the 8 frame floats
    ``[perfectBefore, perfectAfter, greatBefore, greatAfter,
       goodBefore,    goodAfter,    badBefore,    badAfter]`` by 1/60 and stores seconds.
  * ``LiveConfig.GetJudgeResultInternal`` then tests the tap offset against the Perfect,
    Great, Good and Bad windows in that order; outside the Bad window it is a Miss.

Every preset below is a :class:`pkgcore.binpatch.BinaryPatch`: a few ARM64 instruction words of
that function, located by exact content (not by address), so the tool keeps working on new
game versions as long as the code is unchanged, and refuses to build otherwise.

Presets
  wide   Perfect := old Great window, Great := old Bad window (Good/Bad never appear,
         the Miss boundary is unchanged).
  scale  Multiply every window (including the Miss boundary) by --scale.
"""

from __future__ import annotations

import argparse
import struct
import sys
import time
from pathlib import Path
from typing import Callable, Dict, Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pkgcore import binpatch, xapk  # noqa: E402
from pkgcore.binpatch import BinaryPatch, arm64  # noqa: E402

BASE_DIR = Path(__file__).resolve().parent
WORK_DIR = BASE_DIR / "work"
OUTPUT_DIR = BASE_DIR / "output"

LIB_ENTRY = "lib/arm64-v8a/libil2cpp.so"

# MasterIngameJudgeFrame.OnAfterDeserialize, tail part (arm64), 9 instructions:
#   0 ldp  q0, q1, [x19, #0x20]                    ; the 8 frame floats
#   1 mov  w8, #0x8889                             ; \
#   2 movk w8, #0x3c88, lsl #16                    ;  > 1/60 (0x3C888889)
#   3 dup  v2.4s, w8                               ; /
#   4 fmul v0.4s, v0.4s, v2.4s                     ; perfect/great -> seconds
#   5 fmul v1.4s, v1.4s, v2.4s                     ; good/bad      -> seconds
#   6 str  w0, [x19, #0x40]                        ; NoteType
#   7 stur q0, [x19, #0x44]                        ; store perfect/great
#   8 stur q1, [x19, #0x54]                        ; store good/bad
ORIG_WORDS = (
    0xAD410660, 0x52911128, 0x72A79108, 0x4E040D02,
    0x6E22DC00, 0x6E22DC21, 0xB9004260, 0x3C844260, 0x3C854261,
)
RD_W8 = 8  # destination register of the mov/movk pair (w8)

FRAME = 1.0 / 60.0
MIN_SCALE, MAX_SCALE = 0.1, 8.0


def preset_wide() -> BinaryPatch:
    """Perfect := old Great, Great := old Bad. Only slots 4, 5 and 8 change:
       4 uzp2 v0.2d, v0.2d, v1.2d   ; v0 = [greatB, greatA, badB, badA] (frames)
       5 fmul v0.4s, v0.4s, v2.4s   ; -> seconds
       8 stur q0, [x19, #0x54]      ; good := great, bad := bad (unreachable / edge)
    """
    words = list(ORIG_WORDS)
    words[4] = 0x4EC15800
    words[5] = 0x6E22DC00
    words[8] = 0x3C854260
    return BinaryPatch(
        name="judge-wide",
        signature=arm64(*ORIG_WORDS),
        replacement=arm64(*words),
        description="Perfect = Perfect+Great gốc, Great = tới hết cửa sổ Bad gốc",
    )


def preset_scale(scale: float) -> BinaryPatch:
    """Multiply every window by ``scale`` by replacing the 1/60 constant (slots 1 and 2)."""
    if not (MIN_SCALE <= scale <= MAX_SCALE):
        raise ValueError(f"--scale phải nằm trong khoảng {MIN_SCALE:g}..{MAX_SCALE:g}")
    if scale == 1.0:
        raise ValueError("--scale 1 giống bản gốc (không có gì để patch)")
    bits = struct.unpack("<I", struct.pack("<f", scale * FRAME))[0]
    lo, hi = bits & 0xFFFF, bits >> 16
    words = list(ORIG_WORDS)
    words[1] = 0x52800000 | (lo << 5) | RD_W8          # mov  w8, #lo
    words[2] = 0x72A00000 | (hi << 5) | RD_W8          # movk w8, #hi, lsl #16
    return BinaryPatch(
        name=f"judge-scale-x{scale:g}",
        signature=arm64(*ORIG_WORDS),
        replacement=arm64(*words),
        description=f"Nhân mọi cửa sổ judgement (cả ranh giới Miss) với {scale:g}",
    )


PRESETS: Dict[str, str] = {
    "wide": "Perfect = Perfect+Great gốc, Great = tới hết Bad (Good/Bad biến mất, Miss giữ nguyên).",
    "scale": "Nhân mọi cửa sổ (cả ranh giới Miss) với --scale (VD 1.5 = rộng gấp rưỡi, 0.8 = hẹp lại).",
}


def build_patch(preset: str, scale: Optional[float]) -> BinaryPatch:
    if preset == "wide":
        return preset_wide()
    if preset == "scale":
        if scale is None:
            raise ValueError("preset 'scale' cần --scale (VD --scale 1.5)")
        return preset_scale(scale)
    raise ValueError(f"preset không hợp lệ: {preset}")


def make_patcher(patch: BinaryPatch) -> Callable[[Path], None]:
    """Patcher for ``pkgcore.xapk.build_modded_xapk``."""
    def patcher(extract_dir: Path) -> None:
        binpatch.patch_split_apks(extract_dir, LIB_ENTRY, patch)
    return patcher


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Đổi cửa sổ judgement (Perfect/Great/Good/Bad) bằng cách patch libil2cpp.so trong XAPK.\n"
            "Thử nghiệm: chỉ dùng trên tài khoản phụ, có rủi ro bị khóa tài khoản nếu dùng ở event/rank/multiplayer."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Preset:\n"
            + "".join(f"  {k:6s} {v}\n" for k, v in PRESETS.items())
            + "\nVí dụ:\n"
            "  uv run package_mods/judge_change/judge_change.py                         # preset wide, XAPK JP mới nhất\n"
            "  uv run package_mods/judge_change/judge_change.py --preset scale --scale 1.5\n"
            "  uv run package_mods/judge_change/judge_change.py --input D:\\game.xapk --region en\n"
        ),
    )
    parser.add_argument("--preset", choices=list(PRESETS), default="wide", help="Kiểu thay đổi (mặc định: wide).")
    parser.add_argument("--scale", type=float, default=None, help=f"Hệ số nhân cho preset scale ({MIN_SCALE:g}..{MAX_SCALE:g}).")
    xapk.add_common_args(parser, "package_mods/judge_change/output/<pkg>_v<ver>_judge_<preset>_signed.xapk")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    try:
        patch = build_patch(args.preset, args.scale)
    except ValueError as e:
        print(f"[LỖI] {e}", file=sys.stderr)
        sys.exit(1)

    t_start = time.time()
    toolchain = xapk.prepare_toolchain()
    source = xapk.resolve_source(args)

    tag = "wide" if args.preset == "wide" else f"x{args.scale:g}"
    output = args.output.resolve() if args.output else OUTPUT_DIR / f"{source.tag}_judge_{tag}_signed.xapk"

    try:
        xapk.build_modded_xapk(
            source,
            output,
            [make_patcher(patch)],
            work_dir=WORK_DIR,
            toolchain=toolchain,
            sign=xapk.sign_options_from_args(args),
            keep_work=args.keep_work,
            patch_label=f"patch {LIB_ENTRY} ({patch.name})",
        )
    except binpatch.PatchError as e:
        print(f"[LỖI] {e}", file=sys.stderr)
        sys.exit(1)

    if args.preset == "wide":
        lines = [
            "Preset    : wide",
            "Perfect   : = Perfect + Great gốc (VD nốt thường ±41.7ms -> ±83.3ms)",
            "Great     : = tới hết cửa sổ Bad gốc (VD nốt thường ±125ms)",
            "Good/Bad  : không còn xuất hiện; ngoài ±125ms vẫn là Miss như cũ",
        ]
    else:
        lines = [
            f"Preset    : scale x{args.scale:g}",
            f"Cửa sổ    : mọi cửa sổ nhân {args.scale:g} (VD Perfect nốt thường ±41.7ms -> ±{2.5 * FRAME * 1000 * args.scale:.1f}ms)",
            "Lưu ý     : ranh giới Miss cũng bị nhân theo",
        ]
    xapk.print_result(
        "HOÀN TẤT!",
        output,
        t_start,
        lines,
        hint=xapk.INSTALL_HINT
        + "\n\nCẢNH BÁO: đổi cửa sổ judgement ảnh hưởng điểm số nên chỉ thử trên tài khoản phụ/test;"
        "\ndùng ở event/rank/multiplayer có thể bị khóa tài khoản.",
    )


if __name__ == "__main__":
    main()
