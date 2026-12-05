#!/usr/bin/env python3
"""Project Sekai hands-free Auto-AP package mod with per-note timing jitter (CLI).

Reverse engineered and verified against JP arm64 build ``com.sega.pjsekai`` 7.1.1
(version_code 300132, Unity 2022.3.62f2, ``libil2cpp.so`` SHA-256 prefix ``28d73853f0004b79``).

How it works
------------
* Every manual live controller (Solo, Challenge, Multi, Cheerful Carnival, Rank) calls
  ``Sekai.Core.Live.LiveLogic::OnInput`` each frame while ``isAuto`` remains ``false`` in
  ``UserLiveRequest`` / ``UserChallengeLiveStartRequest`` — so **no Auto-Live charges are
  consumed** and clears count as normal manual plays.
* Patching ``LiveLogic::OnInput`` replaces manual touch processing with a self-contained,
  position-independent ARM64 loop that:
    1. Scans active notes in ``LiveLogic.noteArray`` with a 45 ms lookahead.
    2. Computes a per-note triangular-distributed timing lead in ``[0, jitter_ms]``
       (seeded per-run from ``LiveLogic`` / ``noteArray`` ASLR addresses + ``NoteBase.Id``)
       so ``shiftedTime = realTime + lead`` is **always >= realTime**. Because
       ``ConnectionNote::Excute`` and ``LongHoldCombo::Excute`` have 0 ms late tolerance
       (they mark hold/trace-slide ticks ``Miss`` one frame after ``realTime >= tick.time``),
       keeping ``shiftedTime >= realTime`` prevents tick/trace misses while 60 Hz frame
       quantization (16.67 ms) still spreads actual hit offsets across both Fast and Late
       Perfect around 0 ms.
    3. Records real ``OffsetJudgeTime`` (``note.time - currentTime``) and assigns
       ``JustPerfect`` (<= 8.33 ms) or ``Perfect`` (Fast / Late) into ``NoteBase.JudgeInfo``
       right on the frame each note (or ``LongNote.childNote``) crosses its jittered hit time.
    4. Invokes virtual ``NoteBase::AutoJudgment(&shiftedFrameInfo)`` to settle the note.
    5. Increments ``LiveLogic.TapCount`` once per tap/flick/trace/hold-start note (so clear
       requests report a realistic non-zero ``tapCount`` instead of ``0``).
* Four small signature patches in ``NoteBase::AutoJudgment``, ``LongNote::AutoJudgment``,
  ``ConnectionNote::AutoJudgment``, and ``LongHoldCombo::AutoJudgment`` preserve the
  pre-computed ``Perfect`` / ``JustPerfect`` ``JudgeInfo`` and ``OffsetJudgeTime`` instead of
  overwriting them with ``NoteResult.Auto`` (4).

Every patch site is located strictly by exact byte signature via ``pkgcore.binpatch``; if a
future build changes compiler output, the build refuses safely instead of guessing addresses.
"""

from __future__ import annotations

import argparse
import struct
import sys
import time
import zipfile
from pathlib import Path
from typing import Callable, Dict, List, Sequence, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pkgcore import binpatch, xapk, zipio  # noqa: E402
from pkgcore.binpatch import BinaryPatch, arm64  # noqa: E402

BASE_DIR = Path(__file__).resolve().parent
WORK_DIR = BASE_DIR / "work"
OUTPUT_DIR = BASE_DIR / "output"

LIB_ENTRY = "lib/arm64-v8a/libil2cpp.so"

# Verified build provenance for the exact signatures below:
#   Package: com.sega.pjsekai 7.1.1 (version_code 300132, arm64-v8a)
#   libil2cpp.so: 199,530,672 bytes, sha256 prefix 28d73853f0004b79
#   VA -> file offset delta in PT_LOAD[1] (.text / il2cpp): -0x4000
TARGET_BUILD_NOTE = "com.sega.pjsekai 7.1.1 (300132) arm64-v8a"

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
# Verified 7.1.1 (300132) patch sites
# ---------------------------------------------------------------------------

# 1. Sekai.Live.ConnectionNote::AutoJudgment @ VA 0x0509b510 (file_off 0x05097510)
#    Slot 4: `mov w1, #4` (NoteResult.Auto) -> `mov w1, #8` (NoteResult.JustPerfect)
CONN_ORIG = (
    0x90FE74E8, 0xFD43D100, 0xF00337A8, 0x910023E0,
    0x52800081, 0xFC08C260, 0xF947F908, 0x2A1F03E2,
    0xF90007FF, 0xF9400103, 0x9513C559, 0xF94007E8,
    0xF9400269, 0x528000C1, 0xAA1303E0, 0xF9004E68,
    0xF9425D28, 0xF9426122, 0xD63F0100,
)

# 2. Sekai.Live.LongHoldCombo::AutoJudgment @ VA 0x050a0424 (file_off 0x0509c424)
#    Slot 9: `mov w1, #4` (NoteResult.Auto) -> `mov w1, #8` (NoteResult.JustPerfect)
HOLD_ORIG = (
    0xBD407A60, 0xBD400A81, 0x1E212000, 0x5400006D,
    0x2A1F03E0, 0x14000012, 0xD0033788, 0xF947F908,
    0x910023E0, 0x52800081, 0x2A1F03E2, 0xF9400103,
    0xF90007FF, 0x9513B191, 0xF94007E8, 0xF9400269,
    0x528000C1, 0xAA1303E0, 0xF9004E68, 0xF9425D28,
    0xF9426122, 0xD63F0100, 0x52800020,
)

# 3. Sekai.Live.NoteBase::AutoJudgment @ VA 0x050a3078 (file_off 0x0509f078)
#    Slots 6..18: preserve JudgeInfo if >= 7 (set by OnInput), else write (JustPerfect=8, Just=3)
NOTEBASE_ORIG = (
    0xBD407A60, 0xBD400A81, 0x1E212000, 0x5400006D,
    0x2A1F03E0, 0x14000012, 0xF0033768, 0xF947F908,
    0x910023E0, 0x52800081, 0x2A1F03E2, 0xF9400103,
    0xF90007FF, 0x9513A67C, 0xF94007E8, 0xF9400269,
    0x528000C1, 0xAA1303E0, 0xF9004E68, 0xF9425D28,
    0xF9426122, 0xD63F0100, 0x52800020,
)

# 4a. Sekai.Live.LongNote::AutoJudgment (JudgeInfo block) @ VA 0x050a1fe4 (file_off 0x0509dfe4)
#     Slots 1..12: preserve JudgeInfo if >= 7 (set by OnInput), else write (JustPerfect=8, Just=3)
LONG_JUDGE_ORIG = (
    0xB900EA60, 0xB0033788, 0xF947F908, 0x910103E0,
    0x52800081, 0x2A1F03E2, 0xF9400103, 0xF90023FF,
    0x9513AAA6, 0xF94023E8, 0xF9400269, 0xAA1303E0,
    0xF9004E68, 0xF9425528, 0xF9425921,
)

# 4b. Sekai.Live.LongNote::AutoJudgment (OffsetJudgeTime clear) @ VA 0x050a2080 (file_off 0x0509e080)
#     Slot 5: `str wzr, [x19, #0x8c]` -> `nop` so jittered OffsetJudgeTime is preserved
LONG_OFFSET_ORIG = (
    0xF94002A8, 0xAA1503E0, 0xF9425D09, 0xF9426102,
    0xD63F0120, 0xB9008E7F, 0x3CC0C280, 0x3DC00281,
    0x910083E1, 0xAA1303E0, 0x3C82C3E0, 0x3D800BE1,
    0x94000021,
)

# 5. Sekai.Core.Live.LiveLogic::OnInput @ VA 0x05477070 (file_off 0x05473070, 1556 bytes total)
#    Exact first 16 words used as a unique anchor; full replacement overwrites the head of
#    OnInput cleanly and returns before touching any later method.
ONINPUT_ANCHOR_WORDS = (
    0xD10343FF, 0xFD0033E8, 0xA9077BFD, 0xA9086FFC,
    0xA90967FA, 0xA90A5FF8, 0xA90B57F6, 0xA90C4FF4,
    0xD0034F14, 0x396DC688, 0xAA0003F3, 0x37000608,
    0x900319A0, 0xF9472400, 0x97D6045D, 0x900319A0,
)
ONINPUT_MAX_BYTES = 1556  # VA 0x05477070 .. 0x05477684 (next method: RankLiveController::OnSystemPause)


def _emit_judge_info_store(b: Arm64Builder, note_reg: int) -> None:
    """Write OffsetJudgeTime (`s3`) and JudgeInfo `(JustPerfect/Perfect, Just/Fast/Late)`
    into `note_reg` using `s13` = JustPerfectJudgeTimeHalf (8.333 ms).
    Clobbers: s4, w8, w9, w10."""
    b.emit(
        str_s(3, note_reg, 0x8C),       # note.OffsetJudgeTime = realOffset (s3)
        fabs_s(4, 3),                   # s4 = |realOffset|
        fcmp_s_zero(3),                 # realOffset > 0 -> Fast(1), else Late(2)
        movz_w(8, 1),
        cinc_w(10, 8, "le"),            # w10 = (realOffset <= 0) ? 2 : 1
        fcmp_s(4, 13),                  # |realOffset| <= 8.333 ms ?
        movz_w(8, 7),                   # Perfect (7)
        cinc_w(9, 8, "le"),             # w9 = (|realOffset| <= 8.333ms) ? 8 (JustPerfect) : 7 (Perfect)
        movz_w(8, 3),                   # Just (3)
        csel_w(10, 8, 10, "le"),        # w10 = (|realOffset| <= 8.333ms) ? 3 (Just) : Fast/Late
        stp_w(9, 10, note_reg, 0x98),   # note.JudgeInfo = (Result, Description)
    )


def build_oninput_code(jitter_ms: float) -> List[int]:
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

    # x19 = liveLogic, x26 = liveLogic.noteArray ([x19, #0x30])
    b.emit(
        mov_x(19, 0),
        ldr_x(26, 19, 0x30),
    )
    b.cbz_x(26, "epilogue")

    # x21 = noteStartIndex ([x19, #0x50]), x22 = &currentFrameInfo (x19 + 0x60)
    # x23 = 0x20 + x21 * 8 (array element byte offset)
    b.emit(
        ldrsw(21, 19, 0x50),
        add_imm_x(22, 19, 0x60),
        lsl_x(9, 21, 3),
        add_imm_x(23, 9, 0x20),
        # w24 = per-run seed = (x19 ^ (x19 >> 16)) ^ (x26 ^ (x26 >> 12))
        eor_x_lsr(8, 19, 19, 16),
        eor_x_lsr(9, 26, 26, 12),
        eor_w(24, 8, 9, 0),
        # s8 = realTime ([x19, #0x68])
        ldr_s(8, 19, 0x68),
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

    # w25 = note->get_State() (vtable +0x4a8, methodInfo +0x4b0)
    # Match stock OnAutoInput: skip only state == 6 (Done).
    b.emit(
        ldr_x(8, 20, 0),
        mov_x(0, 20),
        ldr_x(9, 8, 0x4A8),
        ldr_x(1, 8, 0x4B0),
        blr(9),
        mov_w(25, 0),
        cmp_imm_w(25, 6),       # Done -> skip
    )
    b.b_cond("eq", "next_note")

    # s0 = note.time ([x20, #0x78]); break once past realTime + 45 ms (array is time-sorted)
    b.emit(
        ldr_s(0, 20, 0x78),
        fcmp_s(0, 9),
    )
    b.b_cond("gt", "epilogue")

    # Compute deterministic per-note triangular lead in [0, max_jitter_sec]:
    #   h = mix(note.Id ^ seed)
    #   u = (h & 0xFF) + ((h >> 8) & 0xFF)          (triangular in [0, 510], peak at 255)
    #   lead = (u / 510.0f) * max_jitter_sec        (in [0, max_jitter_sec], >= 0 always!)
    #   s2 = shiftedTime = realTime + lead          (always >= realTime -> 0 tick/trace misses)
    b.emit(
        ldr_w(8, 20, 0xCC),     # note.Id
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
    _emit_judge_info_store(b, 20)

    # If LongNote has childNote ([x20, #0xb8]), pre-populate childNote on the exact frame it fires
    b.label("check_child")
    b.emit(ldr_x(11, 20, 0xB8))
    b.cbz_x(11, "do_auto")
    b.emit(
        ldr_w(8, 11, 0x94),     # child.state
        cmp_imm_w(8, 6),
    )
    b.b_cond("eq", "do_auto")
    b.emit(
        ldr_s(0, 11, 0x78),     # child.time
        fcmp_s(0, 2),           # child.time <= shiftedTime ?
    )
    b.b_cond("gt", "do_auto")
    b.emit(fsub_s(3, 0, 8))     # s3 = child.time - realTime
    _emit_judge_info_store(b, 11)

    # Copy 28-byte currentFrameInfo onto [sp, #0x00] with localFrameInfo.time = s2 (shiftedTime)
    b.label("do_auto")
    b.emit(
        ldr_q(1, 22, 0),
        ldur_q(0, 22, 0xC),
        str_q(1, 31, 0),
        stur_q(0, 31, 0xC),
        str_s(2, 31, 0x8),
        # Call virtual note->AutoJudgment(&localFrameInfo) (vtable +0x618, methodInfo +0x620)
        ldr_x(8, 20, 0),
        mov_x(0, 20),
        add_imm_x(1, 31, 0),
        ldr_x(9, 8, 0x618),
        ldr_x(2, 8, 0x620),
        blr(9),
    )

    # Increment LiveLogic.TapCount ([x19, #0x100]) once per newly judged tap/flick/hold-start
    b.cbz_w(0, "next_note")
    b.emit(cmp_imm_w(25, 2))
    b.b_cond("eq", "next_note")
    b.emit(cmp_imm_w(25, 3))
    b.b_cond("eq", "next_note")
    b.emit(
        ldr_w(8, 19, 0x100),
        add_imm_w(8, 8, 1),
        str_w(8, 19, 0x100),
    )

    b.label("next_note")
    b.emit(
        ldr_x(26, 19, 0x30),    # reload noteArray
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

    words = b.finalize()
    if len(words) * 4 > ONINPUT_MAX_BYTES:
        raise RuntimeError(
            f"Generated OnInput payload ({len(words) * 4} B) exceeds {ONINPUT_MAX_BYTES} B budget"
        )
    return words


def build_auto_judgment_patches() -> List[BinaryPatch]:
    """Build the 5 small signature patches for NoteBase / LongNote / ConnectionNote / LongHoldCombo."""
    # 1. ConnectionNote::AutoJudgment: NoteResult.Auto (4) -> NoteResult.JustPerfect (8)
    conn_new = list(CONN_ORIG)
    conn_new[4] = movz_w(1, 8)

    # 2. LongHoldCombo::AutoJudgment: NoteResult.Auto (4) -> NoteResult.JustPerfect (8)
    hold_new = list(HOLD_ORIG)
    hold_new[9] = movz_w(1, 8)

    # 3. NoteBase::AutoJudgment: preserve JudgeInfo >= 7, fallback to (JustPerfect=8, Just=3)
    notebase_new = list(NOTEBASE_ORIG)
    notebase_new[6:19] = [
        ldr_w(8, 19, 0x98),          # 6:  w8 = note.JudgeInfo.Result
        cmp_imm_w(8, 7),             # 7:  already Perfect(7) or JustPerfect(8)?
        0x5400008A,                  # 8:  b.ge +16 (-> slot 12)
        movz_w(1, 8),                # 9:  fallback: JustPerfect (8)
        movz_w(2, 3),                # 10: fallback: Just (3)
        stp_w(1, 2, 19, 0x98),       # 11: store fallback JudgeInfo
        NOP,                         # 12:
        NOP,                         # 13:
        NOP,                         # 14:
        NOP,                         # 15:
        ldr_x(9, 19, 0),             # 16: restore setup for set_State(6)
        movz_w(1, 6),                # 17:
        mov_x(0, 19),                # 18:
    ]

    # 4a. LongNote::AutoJudgment: preserve JudgeInfo >= 7, fallback to (JustPerfect=8, Just=3)
    long_judge_new = list(LONG_JUDGE_ORIG)
    long_judge_new[1:13] = [
        ldr_w(8, 19, 0x98),          # 1:  w8 = note.JudgeInfo.Result
        cmp_imm_w(8, 7),             # 2:  already Perfect(7) or JustPerfect(8)?
        0x5400008A,                  # 3:  b.ge +16 (-> slot 7)
        movz_w(1, 8),                # 4:  fallback: JustPerfect (8)
        movz_w(2, 3),                # 5:  fallback: Just (3)
        stp_w(1, 2, 19, 0x98),       # 6:  store fallback JudgeInfo
        NOP,                         # 7:
        NOP,                         # 8:
        NOP,                         # 9:
        NOP,                         # 10:
        ldr_x(9, 19, 0),             # 11: restore setup for get_State()
        mov_x(0, 19),                # 12:
    ]

    # 4b. LongNote::AutoJudgment: preserve OffsetJudgeTime (NOP out `str wzr, [x19, #0x8c]`)
    long_off_new = list(LONG_OFFSET_ORIG)
    long_off_new[5] = NOP

    return [
        BinaryPatch(
            name="auto-ap-connection-note",
            signature=arm64(*CONN_ORIG),
            replacement=arm64(*conn_new),
            description="ConnectionNote::AutoJudgment -> JustPerfect (8)",
        ),
        BinaryPatch(
            name="auto-ap-long-hold-combo",
            signature=arm64(*HOLD_ORIG),
            replacement=arm64(*hold_new),
            description="LongHoldCombo::AutoJudgment -> JustPerfect (8)",
        ),
        BinaryPatch(
            name="auto-ap-notebase",
            signature=arm64(*NOTEBASE_ORIG),
            replacement=arm64(*notebase_new),
            description="NoteBase::AutoJudgment -> keep jittered Perfect/JustPerfect JudgeInfo",
        ),
        BinaryPatch(
            name="auto-ap-longnote-judge",
            signature=arm64(*LONG_JUDGE_ORIG),
            replacement=arm64(*long_judge_new),
            description="LongNote::AutoJudgment -> keep jittered Perfect/JustPerfect JudgeInfo",
        ),
        BinaryPatch(
            name="auto-ap-longnote-offset",
            signature=arm64(*LONG_OFFSET_ORIG),
            replacement=arm64(*long_off_new),
            description="LongNote::AutoJudgment -> preserve OffsetJudgeTime",
        ),
    ]


def apply_all_patches(data: bytes, jitter_ms: float) -> Tuple[bytes, List[Tuple[str, int]]]:
    """Apply all Auto-AP patches in memory and return ``(patched_bytes, [(name, file_off), ...])``."""
    applied: List[Tuple[str, int]] = []
    buf = data

    for patch in build_auto_judgment_patches():
        buf, off = binpatch.apply_patch(buf, patch)
        applied.append((patch.name, off))

    # Patch 6: LiveLogic::OnInput located by exact 16-word anchor, then replaced in place
    anchor = arm64(*ONINPUT_ANCHOR_WORDS)
    payload = arm64(*build_oninput_code(jitter_ms))
    hits = binpatch.find_all(buf, anchor)
    if len(hits) != 1:
        if not hits and binpatch.find_all(buf, payload):
            raise binpatch.AlreadyPatchedError("'auto-ap-oninput': thư viện đã được patch từ trước.")
        raise binpatch.PatchError(
            f"'auto-ap-oninput': cần đúng 1 vị trí khớp chữ ký LiveLogic::OnInput nhưng tìm được {len(hits)}. "
            f"Chữ ký này được xác nhận cho {TARGET_BUILD_NOTE}."
        )
    off = hits[0]
    if off + len(payload) > len(buf):
        raise binpatch.PatchError("'auto-ap-oninput': vị trí khớp vượt quá kích thước file.")

    out = bytearray(buf)
    out[off : off + len(payload)] = payload
    patched = bytes(out)
    if len(binpatch.find_all(patched, payload)) != 1 or binpatch.find_all(patched, anchor):
        raise binpatch.PatchError("'auto-ap-oninput': kiểm tra lại sau khi patch không đạt.")
    applied.append(("auto-ap-oninput", off))
    return patched, applied


def make_patcher(jitter_ms: float) -> Callable[[Path], None]:
    """Patcher for ``pkgcore.xapk.build_modded_xapk`` (single APK rewrite for all 6 sites)."""
    def patcher(extract_dir: Path) -> None:
        patched_apks = 0
        for apk_file in sorted(extract_dir.glob("*.apk")):
            with zipfile.ZipFile(apk_file, "r") as zf:
                if LIB_ENTRY not in zf.namelist():
                    continue
                raw = zf.read(LIB_ENTRY)
            patched, sites = apply_all_patches(raw, jitter_ms)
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
        f"Mode      : Auto-AP khi vào bài hát thường (không dùng lượt Auto-Live)",
        f"Jitter    : lead 0..{args.jitter_ms:g} ms (60 FPS offset thực -16.7..+{args.jitter_ms:g} ms, tâm ~{(args.jitter_ms/2 - 8.33):+.1f} ms)",
        f"TapCount  : tự cộng theo số nốt tap/flick/trace/hold-start",
        f"Target    : {TARGET_BUILD_NOTE}",
    ]
    xapk.print_result("HOÀN TẤT!", output, t_start, lines)


if __name__ == "__main__":
    main()
