#!/usr/bin/env python3
"""Project Sekai hands-free Auto-AP package mod with per-note timing jitter (CLI).

Update-resilient design: instead of hardcoding file offsets, PC-relative ``adrp``/``bl``
bytes, or struct/vtable offsets from a single game version, every build resolves its own
``libil2cpp.so`` + ``global-metadata.dat`` via :mod:`pkgcore.il2cpp`:

  * Decrypts ``global-metadata.dat`` automatically (survives XOR key rotations).
  * Looks up ``LiveLogic``, ``NoteBase``, ``LongNote``, ``ConnectionNote``, and
    ``LongHoldCombo`` method VAs & byte spans by C# name.
  * Decodes all field offsets and vtable slots directly from the build's own getters and
    ``LiveLogic::OnAutoInput`` / ``NoteBase::AutoJudgment`` / ``LongNote::AutoJudgment``.
  * Patches ``LiveLogic::OnInput`` in place with a position-independent ARM64 loop and
    applies 5 method-scoped patches to ``*Note::AutoJudgment`` so jittered ``Perfect`` /
    ``JustPerfect`` judgements and ``OffsetJudgeTime`` are preserved.
  * Leaves ``isAuto == false`` in live requests (no Auto-Live charges consumed) and
    increments ``LiveLogic.TapCount`` per tap/flick/trace/hold-start note.

Verified on JP arm64 ``com.sega.pjsekai`` 7.1.1 (version_code 300132); refuses cleanly if
a future update structurally rewrites the target methods.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import struct
import sys
import time
import zipfile
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pkgcore import binpatch, il2cpp, xapk, zipio  # noqa: E402
from pkgcore.binpatch import arm64  # noqa: E402

BASE_DIR = Path(__file__).resolve().parent
WORK_DIR = BASE_DIR / "work"
OUTPUT_DIR = BASE_DIR / "output"

LIB_ENTRY = "lib/arm64-v8a/libil2cpp.so"

# Jitter bounds:
#   NormalNote Perfect window is +-2.5 frames = +-41.67 ms (tightest in the game).
#   Using non-negative lead in [0, jitter_ms] (shiftedTime = realTime + lead >= realTime):
#     * Earliest hit (Fast):  +jitter_ms  (must stay well inside +41.67 ms)
#     * Latest hit   (Late):  -1 frame (~-16.67 ms at 60 FPS, -8.33 ms at 120 FPS)
#     * Mean at 60 FPS with jitter_ms = 20 ms: +1.7 ms (symmetric Fast & Late Perfects)
#     * Hold ticks (ConnectionNote / LongHoldCombo) & trace notes never lag behind realTime.
DEFAULT_JITTER_MS = 20.0
MIN_JITTER_MS = 0.0
MAX_JITTER_MS = 32.0

LOOKAHEAD_SEC = 0.045            # 45 ms scan window for early-jittered notes
FRAME_HALF_SEC = 1.0 / 120.0     # 8.333334 ms = JustPerfectJudgeTimeHalf
INV_510 = 1.0 / 510.0

# ---------------------------------------------------------------------------
# Minimal AArch64 assembler helpers (position-independent subset, verified via Capstone)
# ---------------------------------------------------------------------------

COND_CODES: Dict[str, int] = {
    "eq": 0x0, "ne": 0x1, "cs": 0x2, "hs": 0x2, "cc": 0x3, "lo": 0x3,
    "mi": 0x4, "pl": 0x5, "vs": 0x6, "vc": 0x7, "hi": 0x8, "ls": 0x9,
    "ge": 0xA, "lt": 0xB, "gt": 0xC, "le": 0xD, "al": 0xE,
}

NOP = 0xD503201F
RET = 0xD65F03C0


def _u16(v: int) -> int:
    return v & 0xFFFF


def _f32_bits(val: float) -> int:
    return struct.unpack("<I", struct.pack("<f", val))[0]


def movz_w(rd: int, imm16: int, shift: int = 0) -> int:
    hw = shift // 16
    return 0x52800000 | (hw << 21) | (_u16(imm16) << 5) | rd


def movk_w(rd: int, imm16: int, shift: int = 0) -> int:
    hw = shift // 16
    return 0x72800000 | (hw << 21) | (_u16(imm16) << 5) | rd


def mov_x(rd: int, rm: int) -> int:
    return 0xAA0003E0 | (rm << 16) | rd


def mov_w(rd: int, rm: int) -> int:
    return 0x2A0003E0 | (rm << 16) | rd


def load_u32(rd: int, val: int) -> List[int]:
    val &= 0xFFFFFFFF
    lo, hi = val & 0xFFFF, (val >> 16) & 0xFFFF
    out = [movz_w(rd, lo, 0)]
    if hi:
        out.append(movk_w(rd, hi, 16))
    return out


def load_f32(sd: int, tmp_w: int, val: float) -> List[int]:
    bits = _f32_bits(val)
    if bits == 0:
        return [fmov_s_w(sd, 31)]  # wzr -> 0.0f
    return load_u32(tmp_w, bits) + [fmov_s_w(sd, tmp_w)]


def add_imm_x(rd: int, rn: int, imm12: int) -> int:
    return 0x91000000 | ((imm12 & 0xFFF) << 10) | (rn << 5) | rd


def sub_imm_x(rd: int, rn: int, imm12: int) -> int:
    return 0xD1000000 | ((imm12 & 0xFFF) << 10) | (rn << 5) | rd


def add_imm_w(rd: int, rn: int, imm12: int) -> int:
    return 0x11000000 | ((imm12 & 0xFFF) << 10) | (rn << 5) | rd


def sub_imm_w(rd: int, rn: int, imm12: int) -> int:
    return 0x51000000 | ((imm12 & 0xFFF) << 10) | (rn << 5) | rd


def add_w(rd: int, rn: int, rm: int) -> int:
    return 0x0B000000 | (rm << 16) | (rn << 5) | rd


def eor_w(rd: int, rn: int, rm: int, lsr_amt: int = 0) -> int:
    return 0x4A400000 | (rm << 16) | ((lsr_amt & 0x1F) << 10) | (rn << 5) | rd


def eor_x_lsr(rd: int, rn: int, rm: int, lsr_amt: int = 0) -> int:
    return 0xCA400000 | (rm << 16) | ((lsr_amt & 0x3F) << 10) | (rn << 5) | rd


def mul_w(rd: int, rn: int, rm: int) -> int:
    return 0x1B007C00 | (rm << 16) | (rn << 5) | rd


def and_w_0xff(rd: int, rn: int) -> int:
    # AND Wd, Wn, #0xff  (N=0, immr=0, imms=7)
    return 0x12001C00 | (rn << 5) | rd


def ubfx_w(rd: int, rn: int, lsb: int, width: int) -> int:
    immr = lsb & 0x1F
    imms = (lsb + width - 1) & 0x1F
    return 0x53000000 | (immr << 16) | (imms << 10) | (rn << 5) | rd


def lsl_x(rd: int, rn: int, shift: int) -> int:
    immr = (-shift) & 0x3F
    imms = 63 - shift
    return 0xD3400000 | (immr << 16) | (imms << 10) | (rn << 5) | rd


def cmp_imm_w(rn: int, imm12: int) -> int:
    return 0x7100001F | ((imm12 & 0xFFF) << 10) | (rn << 5)


def cmp_w(rn: int, rm: int) -> int:
    return 0x6B00001F | (rm << 16) | (rn << 5)


def cinc_w(rd: int, rn: int, cond: str) -> int:
    # CINC Wd, Wn, cond == CSINC Wd, Wn, Wn, invert(cond)
    inv_cond = COND_CODES[cond] ^ 1
    return 0x1A800400 | (rn << 16) | (inv_cond << 12) | (rn << 5) | rd


def csel_w(rd: int, rn: int, rm: int, cond: str) -> int:
    return 0x1A800000 | (rm << 16) | (COND_CODES[cond] << 12) | (rn << 5) | rd


def ldr_x(rt: int, rn: int, off: int) -> int:
    assert off % 8 == 0
    return 0xF9400000 | ((off // 8) << 10) | (rn << 5) | rt


def ldr_x_reg(rt: int, rn: int, rm: int) -> int:
    return 0xF8606800 | (rm << 16) | (rn << 5) | rt


def ldr_w(rt: int, rn: int, off: int) -> int:
    assert off % 4 == 0
    return 0xB9400000 | ((off // 4) << 10) | (rn << 5) | rt


def ldrsw(rt: int, rn: int, off: int) -> int:
    assert off % 4 == 0
    return 0xB9800000 | ((off // 4) << 10) | (rn << 5) | rt


def str_w(rt: int, rn: int, off: int) -> int:
    assert off % 4 == 0
    return 0xB9000000 | ((off // 4) << 10) | (rn << 5) | rt


def stp_w(rt1: int, rt2: int, rn: int, off: int) -> int:
    assert off % 4 == 0
    imm7 = (off // 4) & 0x7F
    return 0x29000000 | (imm7 << 15) | (rt2 << 10) | (rn << 5) | rt1


def stp_x(rt1: int, rt2: int, rn: int, off: int) -> int:
    assert off % 8 == 0
    imm7 = (off // 8) & 0x7F
    return 0xA9000000 | (imm7 << 15) | (rt2 << 10) | (rn << 5) | rt1


def ldp_x(rt1: int, rt2: int, rn: int, off: int) -> int:
    assert off % 8 == 0
    imm7 = (off // 8) & 0x7F
    return 0xA9400000 | (imm7 << 15) | (rt2 << 10) | (rn << 5) | rt1


def stp_d(dt1: int, dt2: int, rn: int, off: int) -> int:
    assert off % 8 == 0
    imm7 = (off // 8) & 0x7F
    return 0x6D000000 | (imm7 << 15) | (dt2 << 10) | (rn << 5) | dt1


def ldp_d(dt1: int, dt2: int, rn: int, off: int) -> int:
    assert off % 8 == 0
    imm7 = (off // 8) & 0x7F
    return 0x6D400000 | (imm7 << 15) | (dt2 << 10) | (rn << 5) | dt1


def ldr_s(st: int, rn: int, off: int) -> int:
    assert off % 4 == 0
    return 0xBD400000 | ((off // 4) << 10) | (rn << 5) | st


def str_s(st: int, rn: int, off: int) -> int:
    assert off % 4 == 0
    return 0xBD000000 | ((off // 4) << 10) | (rn << 5) | st


def ldr_q(qt: int, rn: int, off: int = 0) -> int:
    assert off % 16 == 0
    return 0x3DC00000 | ((off // 16) << 10) | (rn << 5) | qt


def str_q(qt: int, rn: int, off: int = 0) -> int:
    assert off % 16 == 0
    return 0x3D800000 | ((off // 16) << 10) | (rn << 5) | qt


def ldur_q(qt: int, rn: int, off: int) -> int:
    return 0x3CC00000 | ((off & 0x1FF) << 12) | (rn << 5) | qt


def stur_q(qt: int, rn: int, off: int) -> int:
    return 0x3C800000 | ((off & 0x1FF) << 12) | (rn << 5) | qt


def fmov_s_w(sd: int, wn: int) -> int:
    return 0x1E270000 | (wn << 5) | sd


def scvtf_s_w(sd: int, wn: int) -> int:
    return 0x1E220000 | (wn << 5) | sd


def fadd_s(sd: int, sn: int, sm: int) -> int:
    return 0x1E202800 | (sm << 16) | (sn << 5) | sd


def fsub_s(sd: int, sn: int, sm: int) -> int:
    return 0x1E203800 | (sm << 16) | (sn << 5) | sd


def fmul_s(sd: int, sn: int, sm: int) -> int:
    return 0x1E200800 | (sm << 16) | (sn << 5) | sd


def fabs_s(sd: int, sn: int) -> int:
    return 0x1E20C000 | (sn << 5) | sd


def fcmp_s(sn: int, sm: int) -> int:
    return 0x1E202000 | (sm << 16) | (sn << 5)


def fcmp_s_zero(sn: int) -> int:
    return 0x1E202008 | (sn << 5)


def blr(rn: int) -> int:
    return 0xD63F0000 | (rn << 5)


class Arm64Builder:
    """Two-pass label-resolving builder for position-independent ARM64 code."""

    def __init__(self) -> None:
        self.words: List[int] = []
        self.labels: Dict[str, int] = {}
        self.fixups: List[Tuple[int, str, str, int]] = []  # (idx, kind, label, extra)

    def label(self, name: str) -> None:
        if name in self.labels:
            raise ValueError(f"duplicate label: {name}")
        self.labels[name] = len(self.words)

    def emit(self, *insns: int) -> None:
        self.words.extend(insns)

    def b(self, target: str) -> None:
        self.fixups.append((len(self.words), "b", target, 0))
        self.words.append(0)

    def b_cond(self, cond: str, target: str) -> None:
        self.fixups.append((len(self.words), "b.cond", target, COND_CODES[cond]))
        self.words.append(0)

    def cbz_x(self, rt: int, target: str) -> None:
        self.fixups.append((len(self.words), "cbz_x", target, rt))
        self.words.append(0)

    def cbz_w(self, rt: int, target: str) -> None:
        self.fixups.append((len(self.words), "cbz_w", target, rt))
        self.words.append(0)

    def cbnz_x(self, rt: int, target: str) -> None:
        self.fixups.append((len(self.words), "cbnz_x", target, rt))
        self.words.append(0)

    def finalize(self) -> List[int]:
        out = list(self.words)
        for idx, kind, target, extra in self.fixups:
            if target not in self.labels:
                raise KeyError(f"undefined label: {target}")
            delta = self.labels[target] - idx
            if kind == "b":
                out[idx] = 0x14000000 | (delta & 0x03FFFFFF)
            elif kind == "b.cond":
                out[idx] = 0x54000000 | ((delta & 0x7FFFF) << 5) | extra
            elif kind == "cbz_x":
                out[idx] = 0xB4000000 | ((delta & 0x7FFFF) << 5) | extra
            elif kind == "cbz_w":
                out[idx] = 0x34000000 | ((delta & 0x7FFFF) << 5) | extra
            elif kind == "cbnz_x":
                out[idx] = 0xB5000000 | ((delta & 0x7FFFF) << 5) | extra
            else:
                raise ValueError(f"unknown fixup kind: {kind}")
        return out


# ---------------------------------------------------------------------------
# Minimal AArch64 decoders + dynamic layout resolution (update-resilient)
# ---------------------------------------------------------------------------

def _dec_ldr_x(insn: int) -> Optional[Tuple[int, int, int]]:
    if (insn & 0xFFC00000) != 0xF9400000:
        return None
    return insn & 0x1F, (insn >> 5) & 0x1F, ((insn >> 10) & 0xFFF) * 8


def _dec_str_x(insn: int) -> Optional[Tuple[int, int, int]]:
    if (insn & 0xFFC00000) != 0xF9000000:
        return None
    return insn & 0x1F, (insn >> 5) & 0x1F, ((insn >> 10) & 0xFFF) * 8


def _dec_ldr_w(insn: int) -> Optional[Tuple[int, int, int]]:
    if (insn & 0xFFC00000) != 0xB9400000:
        return None
    return insn & 0x1F, (insn >> 5) & 0x1F, ((insn >> 10) & 0xFFF) * 4


def _dec_str_w(insn: int) -> Optional[Tuple[int, int, int]]:
    if (insn & 0xFFC00000) != 0xB9000000:
        return None
    return insn & 0x1F, (insn >> 5) & 0x1F, ((insn >> 10) & 0xFFF) * 4


def _dec_ldrsw(insn: int) -> Optional[Tuple[int, int, int]]:
    if (insn & 0xFFC00000) != 0xB9800000:
        return None
    return insn & 0x1F, (insn >> 5) & 0x1F, ((insn >> 10) & 0xFFF) * 4


def _dec_ldr_s(insn: int) -> Optional[Tuple[int, int, int]]:
    if (insn & 0xFFC00000) != 0xBD400000:
        return None
    return insn & 0x1F, (insn >> 5) & 0x1F, ((insn >> 10) & 0xFFF) * 4


def _dec_add_x_imm(insn: int) -> Optional[Tuple[int, int, int]]:
    if (insn & 0xFFC00000) != 0x91000000:
        return None
    return insn & 0x1F, (insn >> 5) & 0x1F, (insn >> 10) & 0xFFF


def _dec_mov_x_reg(insn: int) -> Optional[Tuple[int, int]]:
    if (insn & 0xFFE0FFE0) != 0xAA0003E0:
        return None
    return insn & 0x1F, (insn >> 16) & 0x1F


def _dec_blr(insn: int) -> Optional[int]:
    if (insn & 0xFFFFFC1F) != 0xD63F0000:
        return None
    return (insn >> 5) & 0x1F


def _is_bl(insn: int) -> bool:
    return (insn & 0xFC000000) == 0x94000000


def _dec_fcmp_s(insn: int) -> Optional[Tuple[int, int]]:
    if (insn & 0xFFE0FC1F) != 0x1E202000:
        return None
    return (insn >> 5) & 0x1F, (insn >> 16) & 0x1F


def _dec_b_cond(insn: int) -> Optional[Tuple[int, int]]:
    if (insn & 0xFF000010) != 0x54000000:
        return None
    imm19 = (insn >> 5) & 0x7FFFF
    if imm19 & (1 << 18):
        imm19 -= 1 << 19
    return insn & 0xF, imm19


def _dec_ldur_q(insn: int) -> Optional[Tuple[int, int, int]]:
    if (insn & 0xFFE00C00) != 0x3CC00000:
        return None
    imm9 = (insn >> 12) & 0x1FF
    if imm9 & (1 << 8):
        imm9 -= 1 << 9
    return insn & 0x1F, (insn >> 5) & 0x1F, imm9


def _store_offset_to_base(insn: int, base_reg: int) -> Optional[int]:
    """If ``insn`` stores to ``[base_reg, #off]``, return ``off``, else ``None``."""
    if ((insn >> 5) & 0x1F) != base_reg:
        return None
    top = insn & 0xFFC00000
    if top in (0xF9000000, 0xFD000000):  # STR X/D
        return ((insn >> 10) & 0xFFF) * 8
    if top in (0xB9000000, 0xBD000000):  # STR W/S
        return ((insn >> 10) & 0xFFF) * 4
    if top == 0x79000000:  # STR H
        return ((insn >> 10) & 0xFFF) * 2
    if top == 0x39000000:  # STR B
        return (insn >> 10) & 0xFFF
    if top == 0x3D800000:  # STR Q
        return ((insn >> 10) & 0xFFF) * 16
    if (insn & 0xFFE00C00) in (
        0xF8000000, 0xB8000000, 0x78000000, 0x38000000,
        0xBC000000, 0xFC000000, 0x3C800000,
    ):  # STUR
        imm9 = (insn >> 12) & 0x1FF
        return imm9 - (1 << 9) if (imm9 & (1 << 8)) else imm9
    stp_top = insn & 0xFFC00000
    if stp_top in (0xA9000000, 0x6D000000):  # STP X/D (signed offset)
        imm7 = (insn >> 15) & 0x7F
        return (imm7 - (1 << 7) if (imm7 & 0x40) else imm7) * 8
    if stp_top in (0x29000000, 0x2D000000):  # STP W/S
        imm7 = (insn >> 15) & 0x7F
        return (imm7 - (1 << 7) if (imm7 & 0x40) else imm7) * 4
    if stp_top == 0xAD000000:  # STP Q
        imm7 = (insn >> 15) & 0x7F
        return (imm7 - (1 << 7) if (imm7 & 0x40) else imm7) * 16
    return None


@dataclass(frozen=True)
class LiveLayout:
    """Field & vtable offsets decoded dynamically from the target ``libil2cpp.so``."""

    # Sekai.Core.Live.LiveLogic
    off_note_array: int
    off_note_start_idx: int
    off_frame_info: int
    off_frame_time: int
    off_frame_time_rel: int
    off_tap_count: int
    # Sekai.Live.NoteBase / LongNote
    off_note_time: int
    off_offset_judge_time: int
    off_note_state: int
    off_judge_info: int
    off_child_note: int
    off_note_id: int
    # NoteBase Il2CppClass vtable byte offsets (methodInfo is always +8)
    vtable_get_state: int
    vtable_set_state: int
    vtable_auto_judgment: int


def _read_method_words(index: il2cpp.Il2CppIndex, va: int, max_bytes: int = 0x400) -> List[int]:
    span = min(index.method_span(va), max_bytes)
    if span < 8 or span % 4 != 0:
        raise binpatch.PatchError(f"Invalid method span ({span} B) at VA {va:#x}.")
    raw = index.elf.read_bytes(va, span)
    return list(struct.unpack(f"<{span // 4}I", raw))


def _decode_simple_accessor(
    index: il2cpp.Il2CppIndex,
    ns: str,
    cls: str,
    method: str,
    decoder: Callable[[int], Optional[Tuple[int, int, int]]],
    expected_reg: Optional[int] = None,
) -> int:
    va = index.find_method(ns, cls, method)
    words = _read_method_words(index, va, max_bytes=32)
    for i, w in enumerate(words[:6]):
        if w == RET:
            break
        dec = decoder(w)
        if dec is not None:
            rt, rn, off = dec
            if rn == 0 and (expected_reg is None or rt == expected_reg):
                if any(words[j] == RET for j in range(i + 1, min(i + 4, len(words)))):
                    return off
    raise binpatch.PatchError(f"Cannot decode field offset from {ns}.{cls}::{method} @ {va:#x}.")


def _find_vcalls(words: Sequence[int], start: int = 0) -> List[Tuple[int, int, int, int]]:
    """Return ``(first_load_idx, blr_idx, klass_reg, vtable_off)`` for each IL2CPP vcall."""
    vcalls: List[Tuple[int, int, int, int]] = []
    for i in range(start, len(words)):
        fn_reg = _dec_blr(words[i])
        if fn_reg is None:
            continue
        fn_load: Optional[Tuple[int, int, int]] = None  # (idx, klass_reg, voff)
        for j in range(i - 1, max(start - 1, i - 10), -1):
            dec = _dec_ldr_x(words[j])
            if dec is not None and dec[0] == fn_reg and dec[2] >= 0x100:
                fn_load = (j, dec[1], dec[2])
                break
        if fn_load is None:
            continue
        fn_idx, klass_reg, voff = fn_load
        # Confirm matching MethodInfo* load at [klass_reg, #(voff + 8)]
        minfo_idx: Optional[int] = None
        for j in range(max(start, i - 10), i):
            dec = _dec_ldr_x(words[j])
            if dec is not None and dec[1] == klass_reg and dec[2] == voff + 8:
                minfo_idx = j
                break
        if minfo_idx is not None:
            vcalls.append((min(fn_idx, minfo_idx), i, klass_reg, voff))
    return vcalls


def _find_this_reg(words: Sequence[int]) -> int:
    """Find the callee-saved register (x19..x28) that receives ``this`` (x0) in the prologue."""
    hits: List[int] = []
    for w in words[:24]:
        if _dec_blr(w) is not None or _is_bl(w):
            break
        mv = _dec_mov_x_reg(w)
        if mv is not None and mv[1] == 0 and 19 <= mv[0] <= 28:
            hits.append(mv[0])
    if len(hits) != 1:
        raise binpatch.PatchError(f"Expected 1 callee-saved 'this' register copy in prologue, got {hits}.")
    return hits[0]


def resolve_live_layout(index: il2cpp.Il2CppIndex) -> LiveLayout:
    """Resolve all LiveLogic / NoteBase struct & vtable offsets from the target binary."""
    # 1. Trivial leaf accessors
    off_tap_count = _decode_simple_accessor(index, "Sekai.Core.Live", "LiveLogic", "get_TapCount", _dec_ldr_w, 0)
    off_note_id = _decode_simple_accessor(index, "Sekai.Live", "NoteBase", "get_Id", _dec_ldr_w, 0)
    off_note_state = _decode_simple_accessor(index, "Sekai.Live", "NoteBase", "get_State", _dec_ldr_w, 0)
    off_offset_judge_time = _decode_simple_accessor(
        index, "Sekai.Live", "NoteBase", "get_OffsetJudgeTime", _dec_ldr_s, 0
    )
    off_judge_info = _decode_simple_accessor(index, "Sekai.Live", "NoteBase", "set_JudgeInfo", _dec_str_x, 1)

    # 2. Sekai.Core.Live.LiveLogic::OnAutoInput
    auto_va = index.find_method("Sekai.Core.Live", "LiveLogic", "OnAutoInput")
    auto_words = _read_method_words(index, auto_va, max_bytes=0x300)

    this_regs = {0}
    off_note_array: Optional[int] = None
    off_note_start_idx: Optional[int] = None
    off_frame_info: Optional[int] = None
    frame_reg: Optional[int] = None

    for w in auto_words:
        if _dec_blr(w) is not None:
            this_regs.discard(0)  # x0 clobbered by first call; callee-saved copy survives
            break
        mv = _dec_mov_x_reg(w)
        if mv is not None and mv[1] in this_regs:
            this_regs.add(mv[0])
        if off_note_array is None:
            ldx = _dec_ldr_x(w)
            if ldx is not None and ldx[1] in this_regs and ldx[2] > 0:
                off_note_array = ldx[2]
        if off_note_start_idx is None:
            ldsw = _dec_ldrsw(w)
            if ldsw is not None and ldsw[1] in this_regs and ldsw[2] > 0:
                off_note_start_idx = ldsw[2]
        if off_frame_info is None:
            addx = _dec_add_x_imm(w)
            if addx is not None and addx[1] in this_regs and addx[2] > 0:
                frame_reg, off_frame_info = addx[0], addx[2]

    if off_note_array is None or off_note_start_idx is None or off_frame_info is None or frame_reg is None:
        raise binpatch.PatchError("Failed to decode LiveLogic fields from LiveLogic::OnAutoInput.")

    # Verify LiveFrameInfo is still 28 bytes (ldur q?, [frame_reg, #0xc])
    if not any(
        (d := _dec_ldur_q(w)) is not None and d[1] == frame_reg and d[2] == 0xC
        for w in auto_words
    ):
        raise binpatch.PatchError("LiveFrameInfo size/layout changed (missing ldur q?, [frame, #0xc]).")

    vcalls = _find_vcalls(auto_words)
    if len(vcalls) < 2:
        raise binpatch.PatchError(f"Expected >= 2 virtual calls in LiveLogic::OnAutoInput, found {len(vcalls)}.")
    vtable_get_state = vcalls[0][3]
    vtable_auto_judgment = vcalls[1][3]

    # Decode off_note_time and off_frame_time around fcmp sA, sB
    fcmp_hits = [(i, dec) for i, w in enumerate(auto_words) if (dec := _dec_fcmp_s(w)) is not None]
    if len(fcmp_hits) != 1:
        raise binpatch.PatchError(f"Expected 1 fcmp in LiveLogic::OnAutoInput, found {len(fcmp_hits)}.")
    fcmp_idx, (sa, sb) = fcmp_hits[0]
    off_note_time: Optional[int] = None
    off_frame_time: Optional[int] = None
    for j in range(fcmp_idx - 1, max(-1, fcmp_idx - 8), -1):
        lds = _dec_ldr_s(auto_words[j])
        if lds is None:
            continue
        st, rn, off = lds
        if st in (sa, sb):
            if rn in this_regs and off_frame_time is None:
                off_frame_time = off
            elif rn not in this_regs and off_note_time is None:
                off_note_time = off
    if off_note_time is None or off_frame_time is None:
        raise binpatch.PatchError("Failed to decode note.time / currentTime from LiveLogic::OnAutoInput.")

    # 3. vtable_set_state from Sekai.Live.NoteBase::AutoJudgment
    nb_va = index.find_method("Sekai.Live", "NoteBase", "AutoJudgment")
    nb_words = _read_method_words(index, nb_va, max_bytes=0x200)
    nb_vcalls = _find_vcalls(nb_words)
    set_state_cands = [vc[3] for vc in nb_vcalls if vc[3] != vtable_get_state]
    if len(set_state_cands) != 1:
        raise binpatch.PatchError(
            f"Expected 1 set_State vtable slot in NoteBase::AutoJudgment, found {set_state_cands}."
        )
    vtable_set_state = set_state_cands[0]

    # 4. off_child_note from Sekai.Live.LongNote::AutoJudgment (load right before vtable_auto_judgment call)
    ln_va = index.find_method("Sekai.Live", "LongNote", "AutoJudgment")
    ln_words = _read_method_words(index, ln_va, max_bytes=0x300)
    ln_this = _find_this_reg(ln_words)
    ln_auto_vcalls = [vc for vc in _find_vcalls(ln_words) if vc[3] == vtable_auto_judgment]
    if len(ln_auto_vcalls) != 1:
        raise binpatch.PatchError(
            f"Expected 1 AutoJudgment vcall in LongNote::AutoJudgment, found {len(ln_auto_vcalls)}."
        )
    vc_start = ln_auto_vcalls[0][0]
    off_child_note: Optional[int] = None
    for j in range(vc_start - 1, max(-1, vc_start - 20), -1):
        ldx = _dec_ldr_x(ln_words[j])
        if ldx is not None and ldx[1] == ln_this and ldx[2] > 0:
            off_child_note = ldx[2]
            break
    if off_child_note is None:
        raise binpatch.PatchError("Failed to decode LongNote.childNote offset from LongNote::AutoJudgment.")

    off_frame_time_rel = off_frame_time - off_frame_info
    layout = LiveLayout(
        off_note_array=off_note_array,
        off_note_start_idx=off_note_start_idx,
        off_frame_info=off_frame_info,
        off_frame_time=off_frame_time,
        off_frame_time_rel=off_frame_time_rel,
        off_tap_count=off_tap_count,
        off_note_time=off_note_time,
        off_offset_judge_time=off_offset_judge_time,
        off_note_state=off_note_state,
        off_judge_info=off_judge_info,
        off_child_note=off_child_note,
        off_note_id=off_note_id,
        vtable_get_state=vtable_get_state,
        vtable_set_state=vtable_set_state,
        vtable_auto_judgment=vtable_auto_judgment,
    )
    # Sanity-validate alignment & ARM64 immediate ranges before emitting code
    for name, val, align, limit in (
        ("off_note_array", layout.off_note_array, 8, 0x8000),
        ("off_note_start_idx", layout.off_note_start_idx, 4, 0x4000),
        ("off_frame_info", layout.off_frame_info, 4, 0x1000),
        ("off_frame_time", layout.off_frame_time, 4, 0x4000),
        ("off_tap_count", layout.off_tap_count, 4, 0x4000),
        ("off_note_time", layout.off_note_time, 4, 0x4000),
        ("off_offset_judge_time", layout.off_offset_judge_time, 4, 0x4000),
        ("off_note_state", layout.off_note_state, 4, 0x4000),
        ("off_judge_info", layout.off_judge_info, 4, 0x4000),
        ("off_child_note", layout.off_child_note, 8, 0x8000),
        ("off_note_id", layout.off_note_id, 4, 0x4000),
        ("vtable_get_state", layout.vtable_get_state, 8, 0x7FF8),
        ("vtable_set_state", layout.vtable_set_state, 8, 0x7FF8),
        ("vtable_auto_judgment", layout.vtable_auto_judgment, 8, 0x7FF8),
    ):
        if val <= 0 or val >= limit or val % align != 0:
            raise binpatch.PatchError(f"Decoded {name}={val:#x} outside safe ARM64 range.")
    if not (0 <= layout.off_frame_time_rel <= 24 and layout.off_frame_time_rel % 4 == 0):
        raise binpatch.PatchError(f"Decoded LiveFrameInfo time offset {layout.off_frame_time_rel:#x} out of range.")
    return layout


def _emit_judge_info_store(b: Arm64Builder, note_reg: int, layout: LiveLayout) -> None:
    """Write OffsetJudgeTime (`s3`) and JudgeInfo `(JustPerfect/Perfect, Just/Fast/Late)`
    into `note_reg` using `s13` = JustPerfectJudgeTimeHalf (8.333 ms).
    Clobbers: s4, w8, w9, w10."""
    store_insns = (
        [stp_w(9, 10, note_reg, layout.off_judge_info)]
        if layout.off_judge_info <= 0xFC
        else [
            str_w(9, note_reg, layout.off_judge_info),
            str_w(10, note_reg, layout.off_judge_info + 4),
        ]
    )
    b.emit(
        str_s(3, note_reg, layout.off_offset_judge_time),
        fabs_s(4, 3),                   # s4 = |realOffset|
        fcmp_s_zero(3),                 # realOffset > 0 -> Fast(1), else Late(2)
        movz_w(8, 1),
        cinc_w(10, 8, "le"),            # w10 = (realOffset <= 0) ? 2 : 1
        fcmp_s(4, 13),                  # |realOffset| <= 8.333 ms ?
        movz_w(8, 7),                   # Perfect (7)
        cinc_w(9, 8, "le"),             # w9 = (|realOffset| <= 8.333ms) ? 8 (JustPerfect) : 7 (Perfect)
        movz_w(8, 3),                   # Just (3)
        csel_w(10, 8, 10, "le"),        # w10 = (|realOffset| <= 8.333ms) ? 3 (Just) : Fast/Late
        *store_insns,
    )


def build_oninput_code(jitter_ms: float, layout: LiveLayout) -> List[int]:
    """Assemble the position-independent ARM64 replacement for ``LiveLogic::OnInput``."""
    if not (MIN_JITTER_MS <= jitter_ms <= MAX_JITTER_MS):
        raise ValueError(f"--jitter-ms must be in {MIN_JITTER_MS:g}..{MAX_JITTER_MS:g}")

    max_jitter_sec = jitter_ms / 1000.0

    b = Arm64Builder()

    # Prologue (160-byte frame, 16-byte aligned)
    b.emit(
        sub_imm_x(31, 31, 0xA0),
        stp_d(8, 9, 31, 0x20),
        stp_d(10, 11, 31, 0x30),
        stp_d(12, 13, 31, 0x40),
        stp_x(19, 20, 31, 0x50),
        stp_x(21, 22, 31, 0x60),
        stp_x(23, 24, 31, 0x70),
        stp_x(25, 26, 31, 0x80),
        stp_x(29, 30, 31, 0x90),
    )

    # x19 = liveLogic, x26 = liveLogic.noteArray
    b.emit(
        mov_x(19, 0),
        ldr_x(26, 19, layout.off_note_array),
    )
    b.cbz_x(26, "epilogue")

    # x21 = noteStartIndex, x22 = &currentFrameInfo, x23 = 0x20 + x21 * 8
    b.emit(
        ldrsw(21, 19, layout.off_note_start_idx),
        add_imm_x(22, 19, layout.off_frame_info),
        lsl_x(9, 21, 3),
        add_imm_x(23, 9, 0x20),
        # w24 = per-run seed = (x19 ^ (x19 >> 16)) ^ (x26 ^ (x26 >> 12))
        eor_x_lsr(8, 19, 19, 16),
        eor_x_lsr(9, 26, 26, 12),
        eor_w(24, 8, 9, 0),
        # s8 = realTime
        ldr_s(8, 19, layout.off_frame_time),
    )
    # Load FP constants:
    #   s9  = realTime + LOOKAHEAD_SEC
    #   s10 = max_jitter_sec
    #   s12 = 1.0f / 510.0f
    #   s13 = JustPerfectJudgeTimeHalf (1/120 s)
    b.emit(*load_f32(9, 8, LOOKAHEAD_SEC))
    b.emit(fadd_s(9, 8, 9))
    b.emit(*load_f32(10, 8, max_jitter_sec))
    b.emit(*load_f32(12, 8, INV_510))
    b.emit(*load_f32(13, 8, FRAME_HALF_SEC))

    # Main loop over noteArray[noteStartIndex .. length - 1]
    b.label("loop")
    b.emit(
        ldr_w(9, 26, 0x18),     # noteArray.Length
        cmp_w(21, 9),
    )
    b.b_cond("ge", "epilogue")
    b.b_cond("hs", "epilogue")  # guard negative idx

    b.emit(ldr_x_reg(20, 26, 23))  # x20 = noteArray[idx]
    b.cbz_x(20, "next_note")

    # w25 = note->get_State(); match stock OnAutoInput: skip only state == 6 (Done).
    b.emit(
        ldr_x(8, 20, 0),
        mov_x(0, 20),
        ldr_x(9, 8, layout.vtable_get_state),
        ldr_x(1, 8, layout.vtable_get_state + 8),
        blr(9),
        mov_w(25, 0),
        cmp_imm_w(25, 6),       # Done -> skip
    )
    b.b_cond("eq", "next_note")

    # s0 = note.time; break once past realTime + 45 ms (array is time-sorted)
    b.emit(
        ldr_s(0, 20, layout.off_note_time),
        fcmp_s(0, 9),
    )
    b.b_cond("gt", "epilogue")

    # Compute deterministic per-note triangular lead in [0, max_jitter_sec]:
    #   h = mix(note.Id ^ seed)
    #   u = (h & 0xFF) + ((h >> 8) & 0xFF)          (triangular in [0, 510], peak at 255)
    #   lead = (u / 510.0f) * max_jitter_sec        (in [0, max_jitter_sec], >= 0 always!)
    #   s2 = shiftedTime = realTime + lead          (always >= realTime -> 0 tick/trace misses)
    b.emit(
        ldr_w(8, 20, layout.off_note_id),
        eor_w(8, 8, 24, 0),
        *load_u32(9, 0x9E3779B1),
        mul_w(8, 8, 9),
        eor_w(8, 8, 8, 15),
        *load_u32(9, 0x85EBCA6B),
        mul_w(8, 8, 9),
        eor_w(8, 8, 8, 13),
        and_w_0xff(9, 8),
        ubfx_w(10, 8, 8, 8),
        add_w(9, 9, 10),
        scvtf_s_w(1, 9),
        fmul_s(1, 1, 12),       # [0.0, 1.0] triangular
        fmul_s(1, 1, 10),       # [0.0, max_jitter_sec]
        fadd_s(2, 8, 1),        # s2 = shiftedTime = realTime + lead (>= realTime)
    )

    # Pre-populate note.OffsetJudgeTime & note.JudgeInfo ONLY if note is not already
    # Holding (2/3) AND note.time <= shiftedTime (so AutoJudgment is guaranteed to fire).
    b.emit(cmp_imm_w(25, 2))
    b.b_cond("eq", "check_child")
    b.emit(cmp_imm_w(25, 3))
    b.b_cond("eq", "check_child")
    b.emit(fcmp_s(0, 2))        # note.time <= shiftedTime ?
    b.b_cond("gt", "check_child")
    b.emit(fsub_s(3, 0, 8))     # s3 = note.time - realTime (positive = Fast, negative = Late)
    _emit_judge_info_store(b, 20, layout)

    # If LongNote has childNote, pre-populate childNote on the exact frame it fires
    b.label("check_child")
    b.emit(ldr_x(11, 20, layout.off_child_note))
    b.cbz_x(11, "do_auto")
    b.emit(
        ldr_w(8, 11, layout.off_note_state),
        cmp_imm_w(8, 6),
    )
    b.b_cond("eq", "do_auto")
    b.emit(
        ldr_s(0, 11, layout.off_note_time),
        fcmp_s(0, 2),           # child.time <= shiftedTime ?
    )
    b.b_cond("gt", "do_auto")
    b.emit(fsub_s(3, 0, 8))     # s3 = child.time - realTime
    _emit_judge_info_store(b, 11, layout)

    # Copy 28-byte currentFrameInfo onto [sp, #0x00] with localFrameInfo.time = s2 (shiftedTime)
    b.label("do_auto")
    b.emit(
        ldr_q(1, 22, 0),
        ldur_q(0, 22, 0xC),
        str_q(1, 31, 0),
        stur_q(0, 31, 0xC),
        str_s(2, 31, layout.off_frame_time_rel),
        # Call virtual note->AutoJudgment(&localFrameInfo)
        ldr_x(8, 20, 0),
        mov_x(0, 20),
        add_imm_x(1, 31, 0),
        ldr_x(9, 8, layout.vtable_auto_judgment),
        ldr_x(2, 8, layout.vtable_auto_judgment + 8),
        blr(9),
    )

    # Increment LiveLogic.TapCount once per newly judged tap/flick/hold-start
    b.cbz_w(0, "next_note")
    b.emit(cmp_imm_w(25, 2))
    b.b_cond("eq", "next_note")
    b.emit(cmp_imm_w(25, 3))
    b.b_cond("eq", "next_note")
    b.emit(
        ldr_w(8, 19, layout.off_tap_count),
        add_imm_w(8, 8, 1),
        str_w(8, 19, layout.off_tap_count),
    )

    b.label("next_note")
    b.emit(
        ldr_x(26, 19, layout.off_note_array),    # reload noteArray
        add_imm_w(21, 21, 1),
        add_imm_x(23, 23, 8),
    )
    b.cbnz_x(26, "loop")

    b.label("epilogue")
    b.emit(
        ldp_x(29, 30, 31, 0x90),
        ldp_x(25, 26, 31, 0x80),
        ldp_x(23, 24, 31, 0x70),
        ldp_x(21, 22, 31, 0x60),
        ldp_x(19, 20, 31, 0x50),
        ldp_d(12, 13, 31, 0x40),
        ldp_d(10, 11, 31, 0x30),
        ldp_d(8, 9, 31, 0x20),
        add_imm_x(31, 31, 0xA0),
        RET,
    )

    return b.finalize()


# ---------------------------------------------------------------------------
# Method-scoped dynamic patchers (zero hardcoded build addresses/immediates)
# ---------------------------------------------------------------------------

def _build_judge_preserve_block(
    this_reg: int,
    klass_reg: int,
    off_judge_info: int,
    block_len: int,
    *,
    set_state_done: bool,
) -> List[int]:
    store_insns = (
        [stp_w(1, 2, this_reg, off_judge_info)]
        if off_judge_info <= 0xFC
        else [str_w(1, this_reg, off_judge_info), str_w(2, this_reg, off_judge_info + 4)]
    )
    skip_words = 3 + len(store_insns)
    head = [
        ldr_w(8, this_reg, off_judge_info),
        cmp_imm_w(8, 7),
        0x54000000 | ((skip_words & 0x7FFFF) << 5) | COND_CODES["ge"],
        movz_w(1, 8),
        movz_w(2, 3),
        *store_insns,
    ]
    tail = (
        [ldr_x(klass_reg, this_reg, 0), movz_w(1, 6), mov_x(0, this_reg)]
        if set_state_done
        else [ldr_x(klass_reg, this_reg, 0), mov_x(0, this_reg)]
    )
    pad = block_len - len(head) - len(tail)
    if pad < 0:
        raise binpatch.PatchError(
            f"JudgeInfo block too small ({block_len} words, need >= {len(head) + len(tail)})."
        )
    return head + [NOP] * pad + tail


def _patch_auto_result_to_just_perfect(
    index: il2cpp.Il2CppIndex,
    buf: bytearray,
    cls: str,
    patch_name: str,
    layout: LiveLayout,
) -> Tuple[int, bool]:
    """Patch ``mov w1, #4`` -> ``mov w1, #8`` inside ``Sekai.Live.<cls>::AutoJudgment``."""
    va = index.find_method("Sekai.Live", cls, "AutoJudgment")
    words = _read_method_words(index, va, max_bytes=0x200)
    this_reg = _find_this_reg(words)

    store_hits = [
        i for i, w in enumerate(words)
        if (d := _dec_str_x(w)) is not None and d[1] == this_reg and d[2] == layout.off_judge_info
    ]
    if len(store_hits) != 1:
        raise binpatch.PatchError(
            f"'{patch_name}': expected 1 JudgeInfo store in {cls}::AutoJudgment, found {len(store_hits)}."
        )
    store_idx = store_hits[0]

    bl_idx = next((j for j in range(store_idx - 1, max(-1, store_idx - 16), -1) if _is_bl(words[j])), None)
    if bl_idx is None:
        raise binpatch.PatchError(f"'{patch_name}': missing JudgeInfo..ctor BL before store.")

    mov4_hits = [j for j in range(max(0, bl_idx - 10), bl_idx) if words[j] == movz_w(1, 4)]
    mov8_hits = [j for j in range(max(0, bl_idx - 10), bl_idx) if words[j] == movz_w(1, 8)]
    if len(mov4_hits) == 0 and len(mov8_hits) == 1:
        return index.elf.va_to_off(va + mov8_hits[0] * 4), True
    if len(mov4_hits) != 1:
        raise binpatch.PatchError(
            f"'{patch_name}': expected 1 'mov w1, #4' before JudgeInfo..ctor, found {len(mov4_hits)}."
        )
    off = index.elf.va_to_off(va + mov4_hits[0] * 4)
    buf[off : off + 4] = arm64(movz_w(1, 8))
    return off, False


def _validate_unpatched_judge_block(
    words: Sequence[int],
    block_start: int,
    block_end: int,
    this_reg: int,
    off_judge_info: int,
    patch_name: str,
    *,
    require_state_done: bool,
) -> None:
    block = words[block_start:block_end]
    if movz_w(1, 4) not in block:
        raise binpatch.PatchError(f"'{patch_name}': missing 'mov w1, #4' in JudgeInfo block.")
    if not any(_is_bl(w) for w in block):
        raise binpatch.PatchError(f"'{patch_name}': missing JudgeInfo..ctor call in JudgeInfo block.")
    if not any(
        (d := _dec_str_x(w)) is not None and d[1] == this_reg and d[2] == off_judge_info
        for w in block
    ):
        raise binpatch.PatchError(f"'{patch_name}': missing JudgeInfo store in JudgeInfo block.")
    if require_state_done and movz_w(1, 6) not in block:
        raise binpatch.PatchError(f"'{patch_name}': missing 'mov w1, #6' (NoteState.Done) in block.")
    # Guard against accidentally overwriting an unrelated field write added in a future update
    for w in block:
        st_off = _store_offset_to_base(w, this_reg)
        if st_off is not None and st_off != off_judge_info:
            raise binpatch.PatchError(
                f"'{patch_name}': unexpected store to [x{this_reg}, #{st_off:#x}] inside JudgeInfo block."
            )


def _patch_notebase_auto_judgment(
    index: il2cpp.Il2CppIndex,
    buf: bytearray,
    layout: LiveLayout,
) -> Tuple[int, bool]:
    va = index.find_method("Sekai.Live", "NoteBase", "AutoJudgment")
    words = _read_method_words(index, va, max_bytes=0x200)
    this_reg = _find_this_reg(words)

    fcmp_hits = [i for i, w in enumerate(words) if _dec_fcmp_s(w) is not None]
    if len(fcmp_hits) != 1:
        raise binpatch.PatchError(f"'auto-ap-notebase': expected 1 fcmp, found {len(fcmp_hits)}.")
    fcmp_idx = fcmp_hits[0]

    block_start: Optional[int] = None
    for j in range(fcmp_idx + 1, min(fcmp_idx + 4, len(words))):
        br = _dec_b_cond(words[j])
        if br is None:
            continue
        cond, delta = br
        if cond == COND_CODES["le"]:
            block_start = j + delta
            break
        if cond == COND_CODES["gt"]:
            block_start = j + 1
            break
    if block_start is None or not (fcmp_idx < block_start < len(words)):
        raise binpatch.PatchError("'auto-ap-notebase': cannot find JudgeInfo branch after fcmp.")

    set_vcalls = [vc for vc in _find_vcalls(words, block_start) if vc[3] == layout.vtable_set_state]
    if len(set_vcalls) != 1:
        raise binpatch.PatchError(
            f"'auto-ap-notebase': expected 1 set_State vcall after fcmp, found {len(set_vcalls)}."
        )
    block_end, _blr_idx, klass_reg, _voff = set_vcalls[0]
    replacement = _build_judge_preserve_block(
        this_reg, klass_reg, layout.off_judge_info, block_end - block_start, set_state_done=True
    )
    off = index.elf.va_to_off(va + block_start * 4)
    if words[block_start:block_end] == replacement:
        return off, True
    _validate_unpatched_judge_block(
        words, block_start, block_end, this_reg, layout.off_judge_info,
        "auto-ap-notebase", require_state_done=True,
    )
    buf[off : off + len(replacement) * 4] = arm64(*replacement)
    return off, False


def _patch_longnote_auto_judgment(
    index: il2cpp.Il2CppIndex,
    buf: bytearray,
    layout: LiveLayout,
) -> Tuple[Tuple[int, bool], Tuple[int, bool]]:
    va = index.find_method("Sekai.Live", "LongNote", "AutoJudgment")
    words = _read_method_words(index, va, max_bytes=0x300)
    this_reg = _find_this_reg(words)

    fcmp_hits = [i for i, w in enumerate(words) if _dec_fcmp_s(w) is not None]
    if len(fcmp_hits) != 1:
        raise binpatch.PatchError(f"'auto-ap-longnote-judge': expected 1 fcmp, found {len(fcmp_hits)}.")
    fcmp_idx = fcmp_hits[0]

    # 4a. JudgeInfo preserve block: between pre-block field store and first get_State vcall after fcmp
    get_vcalls = [vc for vc in _find_vcalls(words, fcmp_idx) if vc[3] == layout.vtable_get_state]
    if not get_vcalls:
        raise binpatch.PatchError("'auto-ap-longnote-judge': missing get_State vcall after fcmp.")
    block_end, _blr_idx, klass_reg, _voff = get_vcalls[0]

    block_start: Optional[int] = None
    for j in range(block_end - 1, fcmp_idx, -1):
        stw = _dec_str_w(words[j])
        if stw is not None and stw[1] == this_reg and stw[2] != layout.off_judge_info:
            block_start = j + 1
            break
    if block_start is None or block_start >= block_end:
        raise binpatch.PatchError("'auto-ap-longnote-judge': cannot locate JudgeInfo block start.")

    replacement = _build_judge_preserve_block(
        this_reg, klass_reg, layout.off_judge_info, block_end - block_start, set_state_done=False
    )
    judge_off = index.elf.va_to_off(va + block_start * 4)
    if words[block_start:block_end] == replacement:
        judge_patched = True
    else:
        _validate_unpatched_judge_block(
            words, block_start, block_end, this_reg, layout.off_judge_info,
            "auto-ap-longnote-judge", require_state_done=False,
        )
        buf[judge_off : judge_off + len(replacement) * 4] = arm64(*replacement)
        judge_patched = False

    # 4b. Preserve OffsetJudgeTime: NOP out `str wzr, [this_reg, #off_offset_judge_time]`
    clear_insn = str_w(31, this_reg, layout.off_offset_judge_time)
    clear_hits = [i for i, w in enumerate(words) if w == clear_insn]
    if len(clear_hits) == 1:
        clr_off = index.elf.va_to_off(va + clear_hits[0] * 4)
        buf[clr_off : clr_off + 4] = arm64(NOP)
        clr_patched = False
    elif len(clear_hits) == 0:
        # Check already-patched: NOP right after a set_State vcall before childNote AutoJudgment
        nop_hits = [
            vc[1] + 1
            for vc in _find_vcalls(words, block_end)
            if vc[3] == layout.vtable_set_state and vc[1] + 1 < len(words) and words[vc[1] + 1] == NOP
        ]
        if len(nop_hits) != 1:
            raise binpatch.PatchError(
                "'auto-ap-longnote-offset': missing 'str wzr, [this, #OffsetJudgeTime]' in LongNote::AutoJudgment."
            )
        clr_off = index.elf.va_to_off(va + nop_hits[0] * 4)
        clr_patched = True
    else:
        raise binpatch.PatchError(
            f"'auto-ap-longnote-offset': expected 1 OffsetJudgeTime clear, found {len(clear_hits)}."
        )

    return (judge_off, judge_patched), (clr_off, clr_patched)


def _patch_oninput(
    index: il2cpp.Il2CppIndex,
    buf: bytearray,
    jitter_ms: float,
    layout: LiveLayout,
) -> Tuple[int, bool]:
    va = index.find_method("Sekai.Core.Live", "LiveLogic", "OnInput")
    span = index.method_span(va)
    payload_words = build_oninput_code(jitter_ms, layout)
    payload = arm64(*payload_words)
    if len(payload) > span:
        raise binpatch.PatchError(
            f"'auto-ap-oninput': payload ({len(payload)} B) exceeds LiveLogic::OnInput span ({span} B)."
        )
    off = index.elf.va_to_off(va)
    existing = bytes(buf[off : off + len(payload)])
    if existing == payload or existing[:12] == payload[:12]:
        return off, True
    first_word = struct.unpack_from("<I", existing, 0)[0]
    # Validate standard AArch64 function prologue (`sub sp, sp, #...`, `stp ..., [sp, ...]`, or pre-index `str ..., [sp, #-N]!`)
    is_sub_sp = (first_word & 0xFFC003FF) == 0xD10003FF
    is_stp_sp = (first_word & 0x3A4003E0) == 0x280003E0
    is_str_sp_pre = (first_word & 0xBFE00FE0) == 0xB8000FE0
    if not (is_sub_sp or is_stp_sp or is_str_sp_pre):
        raise binpatch.PatchError(
            f"'auto-ap-oninput': unexpected prologue word {first_word:#010x} at LiveLogic::OnInput ({va:#x})."
        )
    buf[off : off + len(payload)] = payload
    return off, False


def apply_all_patches(
    il2cpp_bytes: bytes,
    meta_bytes: bytes,
    jitter_ms: float,
) -> Tuple[bytes, List[Tuple[str, int]], LiveLayout]:
    """Resolve IL2CPP metadata & layout dynamically, then apply all 6 Auto-AP patches."""
    try:
        elf = il2cpp.Elf64(il2cpp_bytes)
        dec_meta = il2cpp.decrypt_metadata(elf, meta_bytes)
        index = il2cpp.Il2CppIndex(elf, dec_meta)
    except il2cpp.Il2CppError as e:
        raise binpatch.PatchError(f"Không phân tích được IL2CPP/metadata của bản game này: {e}") from e

    layout = resolve_live_layout(index)
    buf = bytearray(il2cpp_bytes)

    off_conn, p_conn = _patch_auto_result_to_just_perfect(
        index, buf, "ConnectionNote", "auto-ap-connection-note", layout
    )
    off_hold, p_hold = _patch_auto_result_to_just_perfect(
        index, buf, "LongHoldCombo", "auto-ap-long-hold-combo", layout
    )
    off_nb, p_nb = _patch_notebase_auto_judgment(index, buf, layout)
    (off_ln_j, p_ln_j), (off_ln_o, p_ln_o) = _patch_longnote_auto_judgment(index, buf, layout)
    off_on, p_on = _patch_oninput(index, buf, jitter_ms, layout)

    flags = [p_conn, p_hold, p_nb, p_ln_j, p_ln_o, p_on]
    if all(flags):
        raise binpatch.AlreadyPatchedError("Thư viện libil2cpp.so đã được patch Auto-AP từ trước.")
    if any(flags):
        raise binpatch.PatchError(
            f"Trạng thái patch không đồng nhất (đã patch một phần: {flags}); vui lòng dùng XAPK gốc sạch."
        )

    sites = [
        ("auto-ap-connection-note", off_conn),
        ("auto-ap-long-hold-combo", off_hold),
        ("auto-ap-notebase", off_nb),
        ("auto-ap-longnote-judge", off_ln_j),
        ("auto-ap-longnote-offset", off_ln_o),
        ("auto-ap-oninput", off_on),
    ]
    return bytes(buf), sites, layout


def make_patcher(jitter_ms: float) -> Callable[[Path], None]:
    """Patcher for ``pkgcore.xapk.build_modded_xapk`` (resolves metadata + patches libil2cpp.so)."""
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
            patched, sites, layout = apply_all_patches(raw, meta_bytes, jitter_ms)
            print(
                f"      IL2CPP layout: noteArray=+{layout.off_note_array:#x} "
                f"time=+{layout.off_note_time:#x} judge=+{layout.off_judge_info:#x} "
                f"tapCount=+{layout.off_tap_count:#x} vAuto=+{layout.vtable_auto_judgment:#x}"
            )
            for name, off in sites:
                print(f"      Patch {apk_file.name} :: {name:24s} @ file offset {off:#x}")
            if len(raw) > 50 * 1024 * 1024:
                print("      Đang ghi lại APK (file lớn, bước này mất ~1 phút)...")
            zipio.replace_entries(apk_file, {LIB_ENTRY: patched})
            patched_apks += 1
        if patched_apks == 0:
            raise binpatch.PatchError(
                f"Không có split APK nào chứa '{LIB_ENTRY}' (XAPK không đúng kiến trúc arm64-v8a?)."
            )
    return patcher


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Auto-AP có timing jitter trong cửa sổ Perfect bằng cách patch libil2cpp.so trong XAPK.\n"
            "Tự động chạy khi vào bài hát thường (không tiêu lượt Auto-Live)."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Ví dụ:\n"
            "  uv run package_mods/auto_ap/auto_ap.py                     # mặc định jitter 20ms\n"
            "  uv run package_mods/auto_ap/auto_ap.py --jitter-ms 12      # jitter chặt hơn 12ms\n"
            "  uv run package_mods/auto_ap/auto_ap.py --jitter-ms 0       # không jitter (0ms)\n"
            "  uv run package_mods/auto_ap/auto_ap.py --input D:\\game.xapk\n"
        ),
    )
    parser.add_argument(
        "--jitter-ms",
        type=float,
        default=DEFAULT_JITTER_MS,
        help=(
            f"Biên độ jitter tam giác (lead 0..ms, mặc định: {DEFAULT_JITTER_MS:g} ms, "
            f"khoảng {MIN_JITTER_MS:g}..{MAX_JITTER_MS:g} ms; luôn nằm trong cửa sổ Perfect +-41.7ms)."
        ),
    )
    xapk.add_common_args(parser, "package_mods/auto_ap/output/<pkg>_v<ver>_auto_ap_signed.xapk")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if not (MIN_JITTER_MS <= args.jitter_ms <= MAX_JITTER_MS):
        print(
            f"[LỖI] --jitter-ms phải nằm trong khoảng {MIN_JITTER_MS:g}..{MAX_JITTER_MS:g}",
            file=sys.stderr,
        )
        sys.exit(1)

    t_start = time.time()
    toolchain = xapk.prepare_toolchain()
    source = xapk.resolve_source(args)

    jitter_tag = f"j{args.jitter_ms:g}ms".replace(".", "_")
    output = (
        args.output.resolve()
        if args.output
        else OUTPUT_DIR / f"{source.tag}_auto_ap_{jitter_tag}_signed.xapk"
    )

    try:
        xapk.build_modded_xapk(
            source,
            output,
            [make_patcher(args.jitter_ms)],
            work_dir=WORK_DIR,
            toolchain=toolchain,
            sign=xapk.sign_options_from_args(args),
            keep_work=args.keep_work,
            patch_label=f"patch {LIB_ENTRY} (auto-ap, jitter +-{args.jitter_ms:g}ms)",
        )
    except binpatch.PatchError as e:
        print(f"[LỖI] {e}", file=sys.stderr)
        sys.exit(1)

    lines = [
        "Mode      : Auto-AP khi vào bài hát thường (không dùng lượt Auto-Live)",
        f"Jitter    : lead 0..{args.jitter_ms:g} ms (60 FPS offset thực -16.7..+{args.jitter_ms:g} ms, tâm ~{(args.jitter_ms/2 - 8.33):+.1f} ms)",
        "TapCount  : tự cộng theo số nốt tap/flick/trace/hold-start",
        f"Target    : {source.tag} (resolved dynamically from IL2CPP metadata)",
    ]
    xapk.print_result("HOÀN TẤT!", output, t_start, lines)


if __name__ == "__main__":
    main()
