#!/usr/bin/env python3
"""Project Sekai Judgement & Fast/Late Visibility package mod (CLI).

Provides fine-grained, composable control over in-game live judgement feedback
without changing timing windows, scoring, combo, HP, or ``JudgeAtlas`` assets:

  1. **Judgement text visibility** (``Sekai.JudgmentView::Start``):
     Hide any subset of judgement banners (``miss``, ``bad``, ``good``, ``great``,
     ``perfect``, ``critical``, ``auto``, or ``all``) by registering ``null``
     (``mov x2, xzr``) in ``JudgmentView.sprites``. Hitting a hidden judgement still
     immediately clears any previously displayed banner.

  2. **Fast / Late / Flick visibility** (``Sekai.JudgmentDescriptionView::Excute``):
     Replaces the 3-instruction stock range check ``(uint)(result - 3) > 3u`` with an
     exact 3-instruction ARM64 bitmask test (``movz w8, #mask; lsr w8, w8, w_res;
     tbz w8, #0, ret``), enabling or suppressing Fast/Late independently for **any**
     subset of judgements (all 128 subsets of ``miss..critical``).

Composes cleanly in any order with ``crit_perfect``, ``uncap_background_brightness``,
``speed_change``, ``font_patch``, ``judge_change``, and ``auto_ap`` via ``--input``.
Verified on JP arm64 ``com.sega.pjsekai`` 7.2.0 (version_code 300133).
"""

from __future__ import annotations

import argparse
import struct
import sys
import time
import zipfile
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

THIS_DIR = Path(__file__).resolve().parent
PACKAGE_MODS_DIR = THIS_DIR.parent
WORK_DIR = THIS_DIR / "work"
OUTPUT_DIR = THIS_DIR / "output"

sys.path.insert(0, str(PACKAGE_MODS_DIR))
from pkgcore import binpatch, il2cpp, xapk, zipio  # noqa: E402
from pkgcore.binpatch import arm64  # noqa: E402

LIB_ENTRY = "lib/arm64-v8a/libil2cpp.so"

# NoteResult enum values verified on JP 7.2.0 (`Sekai.Live.NoteResult`)
JUDGE_ENUM: Dict[str, int] = {
    "miss": 1,
    "bad": 3,
    "auto": 4,
    "good": 5,
    "great": 6,
    "perfect": 7,
    "critical": 8,  # NoteResult.JustPerfect
}
JUDGE_ALIASES: Dict[str, str] = {
    "just_perfect": "critical",
    "justperfect": "critical",
    "crit": "critical",
}
ALL_JUDGES: Tuple[str, ...] = ("miss", "bad", "auto", "good", "great", "perfect", "critical")
STOCK_FAST_LATE_JUDGES: Tuple[str, ...] = ("bad", "auto", "good", "great")

MOV_X2_XZR = 0xAA1F03E2  # mov x2, xzr (null Sprite)


# ---------------------------------------------------------------------------
# Pure judgement set & ARM64 instruction helpers
# ---------------------------------------------------------------------------

def parse_judge_list(spec: str, *, allow_none: bool = False) -> Set[str]:
    """Parse a comma-separated judgement list (e.g. ``perfect,critical`` or ``all``)."""
    tokens = [t.strip().lower() for t in spec.split(",") if t.strip()]
    if not tokens:
        return set()
    if allow_none and tokens == ["none"]:
        return set()
    out: Set[str] = set()
    for tok in tokens:
        if tok == "all":
            out.update(ALL_JUDGES)
            continue
        if tok == "none":
            if not allow_none or len(tokens) > 1:
                raise ValueError("'none' phải đứng một mình (không ghép với tên judgement khác).")
            return set()
        canon = JUDGE_ALIASES.get(tok, tok)
        if canon not in JUDGE_ENUM:
            valid = ", ".join((*ALL_JUDGES, "all", *(["none"] if allow_none else ())))
            raise ValueError(f"Judgement không hợp lệ: {tok!r} (hợp lệ: {valid}).")
        out.add(canon)
    return out


def judges_to_bitmask(judges: Iterable[str]) -> int:
    """Convert a set of canonical judgement names to a 9-bit ``NoteResult`` bitmask."""
    mask = 0
    for name in judges:
        canon = JUDGE_ALIASES.get(name.lower(), name.lower())
        if canon not in JUDGE_ENUM:
            raise ValueError(f"Unknown judgement name: {name!r}")
        mask |= 1 << JUDGE_ENUM[canon]
    return mask


def bitmask_to_judges(mask: int) -> Set[str]:
    return {name for name, val in JUDGE_ENUM.items() if (mask >> val) & 1}


def _dec_ldr_x(insn: int) -> Optional[Tuple[int, int, int]]:
    if (insn & 0xFFC00000) != 0xF9400000:
        return None
    return insn & 0x1F, (insn >> 5) & 0x1F, ((insn >> 10) & 0xFFF) * 8


def _dec_movz_w(insn: int) -> Optional[Tuple[int, int]]:
    if (insn & 0xFFE00000) != 0x52800000:
        return None
    return insn & 0x1F, (insn >> 5) & 0xFFFF


def _enc_movz_w(rd: int, imm16: int) -> int:
    assert 0 <= rd <= 30 and 0 <= imm16 <= 0xFFFF
    return 0x52800000 | (imm16 << 5) | rd


def _dec_sub_imm_w(insn: int) -> Optional[Tuple[int, int, int]]:
    if (insn & 0xFFC00000) != 0x51000000:
        return None
    return insn & 0x1F, (insn >> 5) & 0x1F, (insn >> 10) & 0xFFF


def _dec_cmp_imm_w(insn: int) -> Optional[Tuple[int, int]]:
    if (insn & 0xFFC0001F) != 0x7100001F:
        return None
    return (insn >> 5) & 0x1F, (insn >> 10) & 0xFFF


def _dec_b_hi(pc: int, insn: int) -> Optional[int]:
    if (insn & 0xFF00001F) != 0x54000008:  # cond == HI (8)
        return None
    imm19 = (insn >> 5) & 0x7FFFF
    if imm19 & 0x40000:
        imm19 -= 0x80000
    return pc + imm19 * 4


def _enc_lsrv_w(rd: int, rn: int, rm: int) -> int:
    return 0x1AC02400 | (rm << 16) | (rn << 5) | rd


def _dec_lsrv_w(insn: int) -> Optional[Tuple[int, int, int]]:
    if (insn & 0xFFE0FC00) != 0x1AC02400:
        return None
    return insn & 0x1F, (insn >> 5) & 0x1F, (insn >> 16) & 0x1F


def _enc_tbz_w(rt: int, bit: int, pc: int, target_va: int) -> int:
    assert 0 <= bit < 32
    diff = target_va - pc
    if diff % 4 != 0:
        raise binpatch.PatchError(f"Unaligned TBZ target {target_va:#x} from {pc:#x}.")
    imm14 = diff // 4
    if not (-0x2000 <= imm14 < 0x2000):
        raise binpatch.PatchError(f"TBZ target {target_va:#x} out of ±32KB range from {pc:#x}.")
    return 0x36000000 | (bit << 19) | ((imm14 & 0x3FFF) << 5) | rt


def _dec_tbz_w(pc: int, insn: int) -> Optional[Tuple[int, int, int]]:
    if (insn & 0xFF000000) != 0x36000000:
        return None
    rt = insn & 0x1F
    bit = (insn >> 19) & 0x1F
    imm14 = (insn >> 5) & 0x3FFF
    if imm14 & 0x2000:
        imm14 -= 0x4000
    return rt, bit, pc + imm14 * 4


def _is_bl_or_b(insn: int) -> bool:
    return (insn & 0xFC000000) in (0x94000000, 0x14000000)


def _read_method_words(index: il2cpp.Il2CppIndex, va: int, max_bytes: int = 0x400) -> List[int]:
    span = min(index.method_span(va), max_bytes)
    if span < 8 or span % 4 != 0:
        raise binpatch.PatchError(f"Invalid method span ({span} B) at VA {va:#x}.")
    return list(struct.unpack(f"<{span // 4}I", index.elf.read_bytes(va, span)))


# ---------------------------------------------------------------------------
# Dynamic IL2CPP patchers (JudgmentView::Start & JudgmentDescriptionView::Excute)
# ---------------------------------------------------------------------------

def _patch_hide_judgement_texts(
    index: il2cpp.Il2CppIndex,
    buf: bytearray,
    hide_judges: Set[str],
) -> Tuple[List[Tuple[str, int]], bool]:
    """Patch ``Sekai.JudgmentView::Start`` so each judgement in ``hide_judges`` maps to ``null``."""
    va = index.find_method("Sekai", "JudgmentView", "Start")
    words = _read_method_words(index, va, max_bytes=0x300)

    # Locate every `sprites.Add(NoteResult.<X>, <sprite>)` site in JudgmentView::Start
    slot_sites: Dict[int, Tuple[int, bool]] = {}  # enum_val -> (insn_idx, already_null)
    valid_enums = set(JUDGE_ENUM.values())
    for i, w in enumerate(words):
        mv = _dec_movz_w(w)
        if mv is None or mv[0] != 1 or mv[1] not in valid_enums:
            continue
        enum_val = mv[1]
        if not any(_is_bl_or_b(words[j]) for j in range(i + 1, min(i + 5, len(words)))):
            continue
        for j in range(i - 1, max(-1, i - 7), -1):
            if words[j] == MOV_X2_XZR:
                slot_sites[enum_val] = (j, True)
                break
            ld = _dec_ldr_x(words[j])
            if ld is not None and ld[0] == 2 and 19 <= ld[1] <= 28 and 0x18 <= ld[2] <= 0x80:
                slot_sites[enum_val] = (j, False)
                break

    sites: List[Tuple[str, int]] = []
    all_already = True
    for name in sorted(hide_judges, key=lambda n: JUDGE_ENUM[n]):
        ev = JUDGE_ENUM[name]
        if ev not in slot_sites:
            raise binpatch.PatchError(
                f"'judge-visibility-hide': missing NoteResult.{name} ({ev}) registration in JudgmentView::Start."
            )
        insn_idx, already_null = slot_sites[ev]
        foff = index.elf.va_to_off(va + insn_idx * 4)
        sites.append((f"hide-text-{name}", foff))
        if not already_null:
            buf[foff : foff + 4] = arm64(MOV_X2_XZR)
            all_already = False

    return sites, all_already


def _patch_fast_late_bitmask(
    index: il2cpp.Il2CppIndex,
    buf: bytearray,
    fast_late_mask: int,
) -> Tuple[int, bool]:
    """Replace the 3-instruction gate in ``Sekai.JudgmentDescriptionView::Excute`` with an exact bitmask check."""
    if not (0 <= fast_late_mask <= 0x1FF):
        raise ValueError(f"fast_late_mask out of 9-bit NoteResult range: {fast_late_mask:#x}")

    va = index.find_method("Sekai", "JudgmentDescriptionView", "Excute")
    words = _read_method_words(index, va, max_bytes=0x140)

    # Match either:
    #   (a) stock / crit_perfect range check: `sub w_tmp, w_res, #3; cmp w_tmp, #(3|4); b.hi target`
    #   (b) already-patched bitmask check:    `movz w_tmp, #mask; lsr w_tmp, w_tmp, w_res; tbz w_tmp, #0, target`
    matches: List[Tuple[int, int, int, int, Optional[int]]] = []  # (idx, tmp_reg, res_reg, target_va, existing_mask)
    for i in range(len(words) - 2):
        pc2 = va + (i + 2) * 4
        sub = _dec_sub_imm_w(words[i])
        if sub is not None and sub[2] == 3:
            cmp = _dec_cmp_imm_w(words[i + 1])
            tgt = _dec_b_hi(pc2, words[i + 2])
            if cmp is not None and cmp[0] == sub[0] and cmp[1] in (3, 4) and tgt is not None:
                matches.append((i, sub[0], sub[1], tgt, None))
                continue

        mv = _dec_movz_w(words[i])
        if mv is not None and mv[1] <= 0x1FF:
            lsr = _dec_lsrv_w(words[i + 1])
            tbz = _dec_tbz_w(pc2, words[i + 2])
            if lsr is not None and tbz is not None:
                if lsr[0] == mv[0] and lsr[1] == mv[0] and tbz[0] == mv[0] and tbz[1] == 0:
                    matches.append((i, mv[0], lsr[2], tbz[2], mv[1]))

    if len(matches) != 1:
        raise binpatch.PatchError(
            f"'judge-visibility-fast-late': expected 1 result gate in JudgmentDescriptionView::Excute, found {len(matches)}."
        )

    idx, tmp_reg, res_reg, target_va, existing_mask = matches[0]
    foff = index.elf.va_to_off(va + idx * 4)
    if existing_mask is not None and existing_mask == fast_late_mask:
        return foff, True

    pc2 = va + (idx + 2) * 4
    repl = arm64(
        _enc_movz_w(tmp_reg, fast_late_mask),
        _enc_lsrv_w(tmp_reg, tmp_reg, res_reg),
        _enc_tbz_w(tmp_reg, 0, pc2, target_va),
    )
    buf[foff : foff + 12] = repl
    return foff, False


def apply_il2cpp_patches(
    il2cpp_bytes: bytes,
    meta_bytes: bytes,
    *,
    hide_judges: Optional[Iterable[str]] = None,
    fast_late_judges: Optional[Iterable[str]] = None,
) -> Tuple[bytes, List[Tuple[str, int]]]:
    """Apply judgement-text hiding and/or per-judgement Fast/Late bitmask patches to ``libil2cpp.so``."""
    hide_set: Set[str] = set()
    if hide_judges is not None:
        for j in hide_judges:
            canon = JUDGE_ALIASES.get(j.lower(), j.lower())
            if canon not in JUDGE_ENUM:
                raise ValueError(f"Unknown judgement in hide_judges: {j!r}")
            hide_set.add(canon)

    fl_mask: Optional[int] = judges_to_bitmask(fast_late_judges) if fast_late_judges is not None else None
    if not hide_set and fl_mask is None:
        raise ValueError("Cần chỉ định ít nhất một tùy chọn: --hide hoặc --fast-late / --show-fast-late / --hide-fast-late.")

    try:
        elf = il2cpp.Elf64(il2cpp_bytes)
        dec_meta = il2cpp.decrypt_metadata(elf, meta_bytes)
        index = il2cpp.Il2CppIndex(elf, dec_meta)
    except il2cpp.Il2CppError as e:
        raise binpatch.PatchError(f"Không phân tích được IL2CPP/metadata: {e}") from e

    buf = bytearray(il2cpp_bytes)
    sites: List[Tuple[str, int]] = []
    already_flags: List[bool] = []

    if hide_set:
        h_sites, h_already = _patch_hide_judgement_texts(index, buf, hide_set)
        sites.extend(h_sites)
        already_flags.append(h_already)

    if fl_mask is not None:
        fl_off, fl_already = _patch_fast_late_bitmask(index, buf, fl_mask)
        sites.append((f"fast-late-mask-{fl_mask:#05x}", fl_off))
        already_flags.append(fl_already)

    if already_flags and all(already_flags):
        raise binpatch.AlreadyPatchedError("Thư viện libil2cpp.so đã được patch cấu hình hiển thị judgement này.")

    return bytes(buf), sites


# ---------------------------------------------------------------------------
# Combined XAPK patcher + CLI
# ---------------------------------------------------------------------------

def make_patcher(
    *,
    hide_judges: Optional[Iterable[str]] = None,
    fast_late_judges: Optional[Iterable[str]] = None,
) -> xapk.Patcher:
    """Return a patcher callable for :func:`pkgcore.xapk.build_modded_xapk`."""
    hide_tuple = tuple(hide_judges) if hide_judges is not None else None
    fl_tuple = tuple(fast_late_judges) if fast_late_judges is not None else None

    def patcher(extract_dir: Path) -> None:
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
                hide_judges=hide_tuple,
                fast_late_judges=fl_tuple,
            )
            for name, off in sites:
                print(f"      Patch {apk_file.name} :: {name:28s} @ file offset {off:#x}")
            if len(raw) > 50 * 1024 * 1024:
                print("      Đang ghi lại APK (file lớn, bước này mất vài giây)...")
            zipio.replace_entries(apk_file, {LIB_ENTRY: patched})
            patched_apks += 1
        if patched_apks == 0:
            raise binpatch.PatchError(f"Không có split APK nào chứa '{LIB_ENTRY}'.")

    return patcher


def resolve_fast_late_judges(
    *,
    fast_late: Optional[str],
    show_fast_late: Optional[str],
    hide_fast_late: Optional[str],
) -> Optional[Set[str]]:
    """Compute the final set of judgements showing Fast/Late, or ``None`` if untouched."""
    if fast_late is not None and (show_fast_late is not None or hide_fast_late is not None):
        raise ValueError("Không thể dùng --fast-late chung với --show-fast-late hoặc --hide-fast-late.")
    if fast_late is not None:
        return parse_judge_list(fast_late, allow_none=True)
    if show_fast_late is None and hide_fast_late is None:
        return None
    cur = set(STOCK_FAST_LATE_JUDGES)
    if show_fast_late is not None:
        cur |= parse_judge_list(show_fast_late)
    if hide_fast_late is not None:
        cur -= parse_judge_list(hide_fast_late)
    return cur


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="judge_visibility.py",
        description=(
            "Tùy chỉnh ẩn/hiện chữ judgement (PERFECT/GREAT/GOOD/BAD/MISS/CRITICAL/AUTO)\n"
            "và bật/tắt nhãn FAST/LATE độc lập cho từng cấp judgement bất kỳ trong libil2cpp.so.\n"
            "Không sửa JudgeAtlas gốc, không đổi điểm số/combo/HP."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Tên judgement hợp lệ: miss, bad, good, great, perfect, critical, auto, all (và none cho --fast-late).\n\n"
            "Ví dụ:\n"
            "  # Ẩn chữ Perfect & Critical Perfect, chỉ hiện FAST/LATE trên Perfect thường (và Bad/Good/Great gốc):\n"
            "  uv run package_mods/judge_visibility/judge_visibility.py --hide perfect,critical --show-fast-late perfect\n\n"
            "  # Ẩn toàn bộ chữ judgement, chỉ giữ FAST/LATE cho Great & Perfect:\n"
            "  uv run package_mods/judge_visibility/judge_visibility.py --hide all --fast-late great,perfect\n\n"
            "  # Tắt hẳn FAST/LATE trên Good & Bad (chỉ hiện FAST/LATE cho Great):\n"
            "  uv run package_mods/judge_visibility/judge_visibility.py --hide-fast-late good,bad\n"
        ),
    )
    parser.add_argument(
        "--hide",
        type=str,
        default=None,
        help="Danh sách chữ judgement muốn ẩn, cách nhau bởi dấu phẩy (VD: perfect,critical hoặc all).",
    )
    parser.add_argument(
        "--fast-late",
        type=str,
        default=None,
        help="Chỉ định chính xác tập judgement được hiện FAST/LATE (VD: great,perfect hoặc none).",
    )
    parser.add_argument(
        "--show-fast-late",
        type=str,
        default=None,
        help="Bật thêm FAST/LATE cho các judgement này trên nền mặc định gốc (bad,good,great,auto).",
    )
    parser.add_argument(
        "--hide-fast-late",
        type=str,
        default=None,
        help="Ẩn FAST/LATE cho các judgement này trên nền mặc định gốc (bad,good,great,auto).",
    )
    xapk.add_common_args(parser, "package_mods/judge_visibility/output/<pkg>_v<ver>_judge_vis_signed.xapk")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    try:
        hide_set = parse_judge_list(args.hide) if args.hide is not None else set()
        fl_set = resolve_fast_late_judges(
            fast_late=args.fast_late,
            show_fast_late=args.show_fast_late,
            hide_fast_late=args.hide_fast_late,
        )
        if not hide_set and fl_set is None:
            raise ValueError("Cần truyền ít nhất --hide hoặc --fast-late / --show-fast-late / --hide-fast-late.")
    except ValueError as e:
        print(f"[LỖI] {e}", file=sys.stderr)
        return 1

    t_start = time.time()
    toolchain = xapk.prepare_toolchain()
    source = xapk.resolve_source(args)
    output = (
        args.output.resolve()
        if args.output
        else OUTPUT_DIR / f"{source.tag}_judge_vis_signed.xapk"
    )

    try:
        xapk.build_modded_xapk(
            source,
            output,
            [make_patcher(hide_judges=hide_set or None, fast_late_judges=fl_set)],
            work_dir=WORK_DIR,
            toolchain=toolchain,
            sign=xapk.sign_options_from_args(args),
            keep_work=args.keep_work,
            patch_label="patch judgement & Fast/Late visibility",
        )
    except binpatch.PatchError as e:
        print(f"[LỖI] {e}", file=sys.stderr)
        return 1

    hide_desc = ", ".join(sorted(hide_set, key=lambda n: JUDGE_ENUM[n])) if hide_set else "Không đổi (gốc)"
    if fl_set is None:
        fl_desc = "Không đổi (gốc)"
    elif not fl_set:
        fl_desc = "Ẩn tất cả (none)"
    else:
        fl_desc = ", ".join(sorted(fl_set, key=lambda n: JUDGE_ENUM[n]))

    xapk.print_result(
        "HOÀN TẤT!",
        output,
        t_start,
        [
            f"Ẩn chữ    : {hide_desc}",
            f"FAST/LATE : {fl_desc}",
            f"Target    : {source.tag} (resolved dynamically from IL2CPP metadata)",
        ],
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
