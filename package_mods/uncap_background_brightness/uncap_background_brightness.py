#!/usr/bin/env python3
"""Project Sekai Uncap Background Brightness package mod (CLI).

Stock Project Sekai clamps Live Settings -> Background Brightness to 50%..100%
inside ``Sekai.OptionLiveSetting::SetupBrightness`` (``brightness.Setup(val, 50, 100, 10f, "%")``),
while ``Sekai.Live.LiveFrontView`` applies ``LiveSettingData.Brightness`` directly to
``backgroundMaterial.color`` with no secondary floor.

This mod dynamically locates ``Sekai.OptionLiveSetting::SetupBrightness`` via
:mod:`pkgcore.il2cpp` and patches the ``movz w1, #50`` lower bound to ``--min``
(default ``0``), unlocking ``0%..100%`` in 10% steps (pure black background at ``0%``).

Verified on JP arm64 ``com.sega.pjsekai`` 7.2.0 (version_code 300133).
"""

from __future__ import annotations

import argparse
import shutil
import struct
import sys
import time
import zipfile
from pathlib import Path
from typing import List, Optional, Tuple

THIS_DIR = Path(__file__).resolve().parent
PACKAGE_MODS_DIR = THIS_DIR.parent
WORK_DIR = THIS_DIR / "work"
OUTPUT_DIR = THIS_DIR / "output"

sys.path.insert(0, str(PACKAGE_MODS_DIR))
from pkgcore import binpatch, il2cpp, xapk, zipio  # noqa: E402
from pkgcore.binpatch import arm64  # noqa: E402

LIB_ENTRY = "lib/arm64-v8a/libil2cpp.so"
META_ENTRY = "assets/bin/Data/Managed/Metadata/global-metadata.dat"

STOCK_MIN_BRIGHTNESS = 50
STOCK_MAX_BRIGHTNESS = 100
DEFAULT_MIN_BRIGHTNESS = 0


def _enc_movz_w(rd: int, imm16: int) -> int:
    if not (0 <= rd <= 30 and 0 <= imm16 <= 0xFFFF):
        raise ValueError(f"Invalid movz w{rd}, #{imm16}")
    return 0x52800000 | (imm16 << 5) | rd


def _dec_movz_w(insn: int) -> Optional[Tuple[int, int]]:
    if (insn & 0xFFE00000) != 0x52800000:
        return None
    return insn & 0x1F, (insn >> 5) & 0xFFFF


def apply_il2cpp_patch(
    so_bytes: bytes,
    meta_bytes: bytes,
    *,
    min_brightness: int = DEFAULT_MIN_BRIGHTNESS,
) -> Tuple[bytes, int]:
    """Patch ``Sekai.OptionLiveSetting::SetupBrightness`` lower bound in ``libil2cpp.so``."""
    if not (0 <= min_brightness < STOCK_MIN_BRIGHTNESS):
        raise ValueError(f"min_brightness phải nằm trong khoảng 0..{STOCK_MIN_BRIGHTNESS - 1}, nhận {min_brightness}.")

    elf = il2cpp.Elf64(so_bytes)
    dec_meta = il2cpp.decrypt_metadata(elf, meta_bytes)
    idx = il2cpp.Il2CppIndex(elf, dec_meta)

    rva = idx.find_method("Sekai", "OptionLiveSetting", "SetupBrightness")
    foff = elf.va_to_off(rva)
    span = idx.method_span(rva)
    if span < 8:
        raise binpatch.PatchError(f"OptionLiveSetting::SetupBrightness span quá nhỏ ({span} bytes).")

    # Scan method body for `movz w1, #min; movz w2, #100`
    mov_max_w2 = _enc_movz_w(2, STOCK_MAX_BRIGHTNESS)  # 0x52800c82
    want_w1 = _enc_movz_w(1, min_brightness)

    hits: List[Tuple[int, int]] = []  # (file_offset, existing_imm16)
    for rel in range(0, span - 4, 4):
        w_cur, w_next = struct.unpack_from("<II", so_bytes, foff + rel)
        if w_next != mov_max_w2:
            continue
        dec = _dec_movz_w(w_cur)
        if dec is not None and dec[0] == 1:
            hits.append((foff + rel, dec[1]))

    if len(hits) != 1:
        raise binpatch.PatchError(
            f"'uncap-background-brightness': cần đúng 1 cặp `mov w1, #min; mov w2, #100` trong "
            f"OptionLiveSetting::SetupBrightness nhưng tìm được {len(hits)}."
        )

    patch_off, cur_min = hits[0]
    if cur_min == min_brightness:
        raise binpatch.AlreadyPatchedError(
            f"'uncap-background-brightness': độ sáng nền tối thiểu đã được mở khóa về {min_brightness}%."
        )
    if cur_min != STOCK_MIN_BRIGHTNESS and not (0 <= cur_min < STOCK_MIN_BRIGHTNESS):
        raise binpatch.PatchError(
            f"'uncap-background-brightness': giá trị tối thiểu hiện tại bất thường ({cur_min}%)."
        )

    buf = bytearray(so_bytes)
    buf[patch_off : patch_off + 4] = arm64(want_w1)
    return bytes(buf), patch_off


def _read_metadata_from_apks(extract_dir: Path) -> bytes:
    for apk_path in sorted(extract_dir.glob("*.apk")):
        with zipfile.ZipFile(apk_path, "r") as zf:
            if META_ENTRY in zf.namelist():
                return zf.read(META_ENTRY)
    raise binpatch.PatchError(f"Không tìm thấy '{META_ENTRY}' trong các split APK.")


def patch_extracted_xapk(extract_dir: Path, *, min_brightness: int = DEFAULT_MIN_BRIGHTNESS) -> int:
    """Apply the uncap-background-brightness patch inside an extracted XAPK directory."""
    meta_bytes = _read_metadata_from_apks(extract_dir)
    patched_apks = 0

    for apk_path in sorted(extract_dir.glob("*.apk")):
        with zipfile.ZipFile(apk_path, "r") as zf:
            if LIB_ENTRY not in zf.namelist():
                continue
            so_bytes = zf.read(LIB_ENTRY)

        new_so, off = apply_il2cpp_patch(so_bytes, meta_bytes, min_brightness=min_brightness)
        print(f"      Patch {apk_path.name} :: uncap-background-brightness (min={min_brightness}%) @ file offset {off:#x}")
        if len(so_bytes) > 50 * 1024 * 1024:
            print("      Đang ghi lại APK (file lớn, bước này mất vài giây)...")
        zipio.replace_entries(apk_path, {LIB_ENTRY: new_so})
        patched_apks += 1

    if patched_apks == 0:
        raise binpatch.PatchError(f"Không có split APK nào chứa '{LIB_ENTRY}'.")
    return patched_apks


def make_patcher(*, min_brightness: int = DEFAULT_MIN_BRIGHTNESS) -> xapk.Patcher:
    """Return a pkgcore.xapk Patcher callable for chaining with other package mods."""
    def patcher(extract_dir: Path) -> None:
        patch_extracted_xapk(extract_dir, min_brightness=min_brightness)
    return patcher


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="uncap_background_brightness.py",
        description=(
            "Mở khóa giới hạn dưới của thanh Độ sáng nền (Background Brightness) trong "
            "Cài đặt Live từ 50% xuống 0% (nền đen hoàn toàn ở mức 0%)."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Ví dụ:\n"
            "  uv run package_mods/uncap_background_brightness/uncap_background_brightness.py\n"
            "  uv run package_mods/uncap_background_brightness/uncap_background_brightness.py --min 0 --input patched.xapk\n"
        ),
    )
    p.add_argument(
        "--min",
        dest="min_brightness",
        type=int,
        default=DEFAULT_MIN_BRIGHTNESS,
        help="Mức độ sáng nền tối thiểu (%) trong Live Settings (mặc định: 0, khoảng 0..49; gốc là 50).",
    )
    xapk.add_common_args(p, "package_mods/uncap_background_brightness/output/<pkg>_v<ver>_bg_min0_signed.xapk")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if not (0 <= args.min_brightness < STOCK_MIN_BRIGHTNESS):
        raise SystemExit(f"--min phải nằm trong khoảng 0..{STOCK_MIN_BRIGHTNESS - 1}.")

    t0 = time.time()
    toolchain = xapk.prepare_toolchain()
    source = xapk.resolve_source(args)
    out_path = (
        args.output.resolve()
        if args.output
        else OUTPUT_DIR / f"{source.tag}_bg_min{args.min_brightness}_signed.xapk"
    )

    xapk.build_modded_xapk(
        source,
        out_path,
        [make_patcher(min_brightness=args.min_brightness)],
        work_dir=WORK_DIR,
        toolchain=toolchain,
        sign=xapk.sign_options_from_args(args),
        keep_work=args.keep_work,
        patch_label=f"uncap background brightness (min={args.min_brightness}%)",
    )

    xapk.print_result(
        "HOÀN TẤT!",
        out_path,
        t0,
        [
            f"Độ sáng nền: mở khóa {args.min_brightness}%..100% (bước 10%; chọn 0% để nền đen hoàn toàn)",
            f"Target     : {source.tag} (resolved dynamically from IL2CPP metadata)",
        ],
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
