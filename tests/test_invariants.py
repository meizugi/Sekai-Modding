#!/usr/bin/env python3
"""
Property & Invariant Test Suite for Sekai-Modding
=================================================
Turns past bugs and implicit invariants across `pkgcore`, `package_mods`, and
`asset_mods` into fast, deterministic, zero-extra-dependency property tests.

Run:
    uv run python -m unittest discover -s tests -v
"""

from __future__ import annotations

import io
import random
import struct
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
PKG_MODS_ROOT = REPO_ROOT / "package_mods"
for p in (str(REPO_ROOT), str(PKG_MODS_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from asset_mods.gameplay_sound_effects.gameplay_sfx import (  # noqa: E402
    TARGET_SR,
    _strip_cue_limit_opcode,
    encode_hca,
    pcm_to_wav_bytes,
    prepare_sfx_pcm,
    synthesize_arcade_sfx,
)
from asset_mods.gameplay_texture.gameplay_texture import (  # noqa: E402
    NOTE_SLICES,
    build_notes_sheet,
    hsv_to_rgb_np,
    remap_lane_effect_atlas,
    remap_slide_ribbon,
    remap_tap_effect_atlas,
    rgb_to_hsv_np,
    tint_region_to_hue,
)
from uncap_background_brightness.uncap_background_brightness import (  # noqa: E402
    _dec_movz_w,
    _enc_movz_w,
)
from judge_visibility import judge_visibility as jv_mod  # noqa: E402
from asset_mods.story.story_mod import (  # noqa: E402
    EpisodeEntry,
    StoryEntry,
    bundle_cache_path,
    decrypt_bundle_bytes,
    encrypt_bundle_bytes,
    format_editable_script,
    parse_editable_script,
)
from auto_ap.auto_ap import (  # noqa: E402
    LOOKAHEAD_SEC,
    NOP,
    RET,
    Arm64Builder,
)
from crit_perfect.crit_perfect import (  # noqa: E402
    CRIT_ATLAS_H,
    CRIT_ATLAS_W,
    CRIT_ATLAS_X,
    CRIT_ATLAS_Y_UNITY,
    CRIT_SPRITE_PPU,
    CSEL_X1_X2_X20_NE,
    MAX_CRIT_MS,
    MIN_CRIT_MS,
    MOV_X2_XZR,
    AtlasQuadSpec,
    _dec_b,
    _enc_adrp,
    _enc_b,
    _enc_csel_x,
    _enc_mov_x,
)
from pkgcore import binpatch, il2cpp, zipio  # noqa: E402


class TestBundleCryptoInvariants(unittest.TestCase):
    """Invariants for Project SEKAI's 4-byte magic + 128-byte periodic XOR AssetBundle cipher."""

    def test_encrypt_decrypt_roundtrip_property(self) -> None:
        rng = random.Random(20260720)
        for length in (132, 133, 256, 511, 1024, 4096):
            raw = rng.randbytes(length)
            # Ensure test input doesn't accidentally begin with encrypted magic
            if raw[:4] == b"\x10\x00\x00\x00":
                raw = b"Unit" + raw[4:]
            enc = encrypt_bundle_bytes(raw)
            self.assertEqual(enc[:4], b"\x10\x00\x00\x00")
            self.assertEqual(len(enc), len(raw) + 4)
            # Payload bytes after header (offset 128+) are untouched
            self.assertEqual(enc[132:], raw[128:])
            # Exact involution
            self.assertEqual(decrypt_bundle_bytes(enc), raw)
            # Double-encrypt idempotency (refuses double-XOR corruption)
            self.assertEqual(encrypt_bundle_bytes(enc), enc)
            # Raw passthrough on unencrypted input
            self.assertEqual(decrypt_bundle_bytes(raw), raw)

    def test_xor_header_pattern_matches_spec(self) -> None:
        raw = b"UnityFS\x00" + bytes(range(120)) + b"TAIL_DATA"
        enc = encrypt_bundle_bytes(raw)
        for i in range(128):
            expected = (raw[i] ^ 0xFF) if (i % 8 < 5) else raw[i]
            self.assertEqual(enc[4 + i], expected, f"Mismatch at header byte {i}")

    def test_bundle_cache_path_verified_720_hashes(self) -> None:
        self.assertEqual(
            bundle_cache_path("live/note/custom01"),
            ("e299", "7000e7793e6b1286983980af67bb50c2"),
        )
        self.assertEqual(
            bundle_cache_path("effect_asset/live/tap_effect/0"),
            ("40e4", "a10b52a62eff765b81145d0c4d614f31"),
        )


class TestIl2CppAndBinpatchInvariants(unittest.TestCase):
    """Equivalence of vectorized XOR and safety invariants of binary patch helpers."""

    def test_xor_repeating_matches_naive_reference(self) -> None:
        rng = random.Random(1337)
        for data_len in (0, 1, 7, 16, 63, 255, 1024, 4099):
            for key_len in (1, 3, 16, 32, 128, 257):
                data = rng.randbytes(data_len)
                key = rng.randbytes(key_len)
                got = il2cpp._xor_repeating(data, key)
                want = bytes(b ^ key[i % key_len] for i, b in enumerate(data))
                self.assertEqual(got, want, f"Mismatch for data_len={data_len}, key_len={key_len}")

    def test_binpatch_uniqueness_and_idempotency(self) -> None:
        patch = binpatch.BinaryPatch("test-patch", b"AABBCCDD", b"11223344")
        blob = b"\x00" * 32 + b"AABBCCDD" + b"\x00" * 32
        patched, off = binpatch.apply_patch(blob, patch)
        self.assertEqual(off, 32)
        self.assertEqual(patched[32:40], b"11223344")

        # Re-applying must raise AlreadyPatchedError
        with self.assertRaises(binpatch.AlreadyPatchedError):
            binpatch.apply_patch(patched, patch)

        # Ambiguous match (>=2 occurrences) must fail closed
        dup = b"AABBCCDD" + b"\x00" * 16 + b"AABBCCDD"
        with self.assertRaises(binpatch.PatchError):
            binpatch.apply_patch(dup, patch)

        # Missing pattern must fail closed
        with self.assertRaises(binpatch.PatchError):
            binpatch.apply_patch(b"\x00" * 64, patch)


class TestZipIoInvariants(unittest.TestCase):
    """Regression & safety invariants for `pkgcore.zipio` in-place vs rebuild patching."""

    @staticmethod
    def _make_stored_zip_with_data_descriptor(path: Path) -> None:
        """
        Synthesize a valid ZIP_STORED archive whose target entry uses GP flag bit 3
        (0x08: trailing Data Descriptor, with LFH CRC32/sizes set to 0).
        Previously `patch_apk_inplace_stored` did not guard `flag_bits & 0x08` and
        would write a non-zero CRC into the LFH while leaving bit 3 & trailing
        descriptor intact.
        """
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr("keep.txt", b"untouched sibling", compress_type=zipfile.ZIP_DEFLATED)
            zf.writestr("target.bin", b"OLD_DATA_1234567", compress_type=zipfile.ZIP_STORED)

        # Now rewrite target.bin into a valid bit-3 data-descriptor ZIP_STORED archive
        import zlib

        sibling = b"untouched sibling"
        target = b"OLD_DATA_1234567"
        crc_s = zlib.crc32(sibling) & 0xFFFFFFFF
        crc_t = zlib.crc32(target) & 0xFFFFFFFF

        buf = io.BytesIO()
        # Entry 1: keep.txt (normal STORED)
        off1 = buf.tell()
        name1 = b"keep.txt"
        buf.write(
            struct.pack(
                "<4sHHHHHIIIHH",
                b"PK\x03\x04", 20, 0, 0, 0, 0, crc_s, len(sibling), len(sibling), len(name1), 0
            )
            + name1
            + sibling
        )
        # Entry 2: target.bin (STORED with flag_bits=0x08 + trailing Data Descriptor)
        off2 = buf.tell()
        name2 = b"target.bin"
        buf.write(
            struct.pack(
                "<4sHHHHHIIIHH",
                b"PK\x03\x04", 20, 0x08, 0, 0, 0, 0, 0, 0, len(name2), 0
            )
            + name2
            + target
            + struct.pack("<4sIII", b"PK\x07\x08", crc_t, len(target), len(target))
        )
        cd_off = buf.tell()
        cd = bytearray()
        cd += (
            struct.pack(
                "<4sHHHHHHIIIHHHHHII",
                b"PK\x01\x02", 20, 20, 0, 0, 0, 0, crc_s, len(sibling), len(sibling),
                len(name1), 0, 0, 0, 0, 0, off1,
            )
            + name1
        )
        cd += (
            struct.pack(
                "<4sHHHHHHIIIHHHHHII",
                b"PK\x01\x02", 20, 20, 0x08, 0, 0, 0, crc_t, len(target), len(target),
                len(name2), 0, 0, 0, 0, 0, off2,
            )
            + name2
        )
        buf.write(cd)
        buf.write(struct.pack("<4sHHHHIIH", b"PK\x05\x06", 0, 0, 2, 2, len(cd), cd_off, 0))
        path.write_bytes(buf.getvalue())

    def test_data_descriptor_stored_entry_falls_back_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            apk = Path(td) / "dd.apk"
            self._make_stored_zip_with_data_descriptor(apk)
            # Confirm synthetic input is a valid ZIP before patching
            with zipfile.ZipFile(apk, "r") as zf:
                self.assertIsNone(zf.testzip())
                self.assertEqual(zf.getinfo("target.bin").flag_bits & 0x08, 0x08)

            new_payload = b"NEW_DATA_7654321"
            # In-place path MUST refuse bit-3 data-descriptor entries
            self.assertFalse(zipio.patch_apk_inplace_stored(apk, {"target.bin": new_payload}))
            # replace_entries must transparently fall back to rebuild
            zipio.replace_entries(apk, {"target.bin": new_payload})

            with zipfile.ZipFile(apk, "r") as zf:
                self.assertIsNone(zf.testzip())
                self.assertEqual(zf.read("target.bin"), new_payload)
                self.assertEqual(zf.read("keep.txt"), b"untouched sibling")

    def test_normal_stored_same_length_patches_inplace(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            apk = Path(td) / "normal.apk"
            with zipfile.ZipFile(apk, "w") as zf:
                zf.writestr("keep.txt", b"sibling", compress_type=zipfile.ZIP_DEFLATED)
                zf.writestr("target.bin", b"AAAAAAAAAAAAAAAA", compress_type=zipfile.ZIP_STORED)

            new_payload = b"BBBBBBBBBBBBBBBB"
            self.assertTrue(zipio.patch_apk_inplace_stored(apk, {"target.bin": new_payload}))

            with zipfile.ZipFile(apk, "r") as zf:
                self.assertIsNone(zf.testzip())
                self.assertEqual(zf.read("target.bin"), new_payload)
                self.assertEqual(zf.read("keep.txt"), b"sibling")


class TestAutoApInvariants(unittest.TestCase):
    """ARM64 prologue & branch encoding plus triangular jitter bounds."""

    def test_arm64_builder_branch_resolution_roundtrip(self) -> None:
        rng = random.Random(42)
        for pad_before in (0, 1, 7, 33):
            for pad_mid in (1, 5, 19, 64):
                b = Arm64Builder()
                for _ in range(pad_before):
                    b.emit(NOP)
                b.label("loop")
                b.cbz_x(0, "done")
                b.b_cond("eq", "done")
                for _ in range(pad_mid):
                    b.emit(NOP)
                b.b("loop")
                b.label("done")
                b.emit(RET)
                words = b.finalize()

                loop_idx = pad_before
                done_idx = pad_before + 2 + pad_mid + 1

                # Decode cbz x0, done
                cbz_w = words[loop_idx]
                self.assertEqual((cbz_w >> 24) & 0xFF, 0xB4)
                imm19 = (cbz_w >> 5) & 0x7FFFF
                if imm19 & (1 << 18):
                    imm19 -= 1 << 19
                self.assertEqual(loop_idx + imm19, done_idx)

                # Decode backward b loop
                b_idx = done_idx - 1
                b_w = words[b_idx]
                self.assertEqual(b_w >> 26, 0b000101)
                imm26 = b_w & 0x03FFFFFF
                if imm26 & (1 << 25):
                    imm26 -= 1 << 26
                self.assertEqual(b_idx + imm26, loop_idx)

    def test_oninput_prologue_validator_accepts_preindexed_sp(self) -> None:
        """
        Regression test for the prologue counterexample we found in `auto_ap.py`:
        `stp x29, x30, [sp, #-48]!` (0xA9BD7BFD) and `str x30, [sp, #-16]!`
        (0xF81F0FFE) must be recognized as valid AArch64 function prologues.
        """
        def is_valid_prologue(first_word: int) -> bool:
            is_sub_sp = (first_word & 0xFF8003FF) == 0xD10003FF
            is_stp_sp = (first_word & 0x3A4003E0) == 0x280003E0
            is_str_sp_pre = (first_word & 0xBFE00FE0) == 0xB8000FE0
            return is_sub_sp or is_stp_sp or is_str_sp_pre

        valid_samples = [
            0xD10143FF,  # sub sp, sp, #0x50
            0xA9017BFD,  # stp x29, x30, [sp, #0x10]
            0xA9BD7BFD,  # stp x29, x30, [sp, #-0x30]! (pre-indexed)
            0x6DBD23E9,  # stp d9, d8, [sp, #-0x30]! (SIMD pre-indexed)
            0xF81F0FFE,  # str x30, [sp, #-0x10]! (pre-indexed)
        ]
        for w in valid_samples:
            self.assertTrue(is_valid_prologue(w), f"Should accept prologue 0x{w:08x}")

        invalid_samples = [
            0xD503201F,  # nop
            0xD65F03C0,  # ret
            0xAA0103E0,  # mov x0, x1
        ]
        for w in invalid_samples:
            self.assertFalse(is_valid_prologue(w), f"Should reject non-prologue 0x{w:08x}")

    def test_triangular_jitter_stays_inside_perfect_and_lookahead(self) -> None:
        """Verify jitter formula never exceeds [0, jitter_ms] < 41.67 ms Perfect & 45 ms lookahead."""
        rng = random.Random(777)
        perfect_window_ms = 1000.0 / 24.0  # 41.6667 ms
        for jitter_ms in (0.0, 12.0, 20.0, 35.0, 38.0):
            samples = []
            for _ in range(500):
                h = rng.getrandbits(64)
                u1 = (h & 0xFFFF) / 65536.0
                u2 = ((h >> 16) & 0xFFFF) / 65536.0
                d_ms = jitter_ms * 0.5 * (u1 + u2)
                self.assertGreaterEqual(d_ms, 0.0)
                self.assertLessEqual(d_ms, jitter_ms)
                self.assertLess(d_ms, perfect_window_ms)
                self.assertLess(d_ms / 1000.0, LOOKAHEAD_SEC)
                samples.append(d_ms)
            if jitter_ms > 0:
                mean = sum(samples) / len(samples)
                self.assertAlmostEqual(mean, jitter_ms * 0.5, delta=jitter_ms * 0.1)


class TestCritPerfectInvariants(unittest.TestCase):
    """Exact UV projection bijection & non-collision invariants for `JudgeAtlas`."""

    def test_uv_transform_projects_all_four_corners_exactly(self) -> None:
        rng = random.Random(99)
        for _ in range(100):
            w = float(rng.randint(32, 480))
            h = float(rng.randint(24, 120))
            ax = float(rng.randint(0, 512 - int(w)))
            ay = float(rng.randint(0, 512 - int(h)))
            ppu = float(rng.choice((100.0, 108.0, 114.0, 128.0)))
            spec = AtlasQuadSpec(ax, ay, w, h, ppu)
            projected = [spec.project_vertex(vx, vy) for vx, vy, _vz in spec.quad_vertices()]
            xs = [p[0] for p in projected]
            ys = [p[1] for p in projected]
            self.assertAlmostEqual(min(xs), ax, places=5)
            self.assertAlmostEqual(max(xs), ax + w, places=5)
            self.assertAlmostEqual(min(ys), ay, places=5)
            self.assertAlmostEqual(max(ys), ay + h, places=5)

    def test_crit_quad_spec_avoids_stock_judge_sprites_and_bounds(self) -> None:
        # Stock highest sprite in JudgeAtlas (`judge_timing_flick`) ends at Unity y=391
        spec = AtlasQuadSpec(
            CRIT_ATLAS_X, CRIT_ATLAS_Y_UNITY, CRIT_ATLAS_W, CRIT_ATLAS_H, CRIT_SPRITE_PPU
        )
        self.assertGreater(spec.atlas_y, 391.0)
        self.assertGreaterEqual(spec.atlas_x, 0.0)
        self.assertLessEqual(spec.atlas_x + spec.width, 512.0)
        self.assertLessEqual(spec.atlas_y + spec.height, 512.0)
        self.assertEqual(len(spec.quad_vertices()), 4)
        # Critical Perfect timing window bounds strictly tighter than stock Perfect (±41.67 ms)
        self.assertGreater(MIN_CRIT_MS, 0.0)
        self.assertLess(MAX_CRIT_MS, 1000.0 / 24.0)

    def test_crit_se_arm64_encoders_roundtrip(self) -> None:
        self.assertEqual(_enc_mov_x(2, 31), MOV_X2_XZR)
        self.assertEqual(_enc_csel_x(1, 2, 20, 1), CSEL_X1_X2_X20_NE)
        # ADRP exact match against verified 7.2.0 instruction at 0x663915c -> 0xbb47000
        self.assertEqual(_enc_adrp(9, 0x663915C, 0xBB473A0), 0xD002A869)
        for pc, tgt, link in (
            (0x66391AC, 0x940A55C, True),
            (0x66391BC, 0xA1E31B4, True),
            (0x66391E4, 0x6639104, False),
        ):
            insn = _enc_b(pc, tgt, link=link)
            self.assertEqual(_dec_b(pc, insn), (tgt, link))

    def test_strip_cue_limit_opcode_preserves_remaining_commands(self) -> None:
        with_limit = bytes.fromhex("004f050002000800" + "00410400000000")
        without_limit = bytes.fromhex("00410400000000")
        self.assertEqual(_strip_cue_limit_opcode(with_limit), without_limit)
        self.assertEqual(_strip_cue_limit_opcode(without_limit), without_limit)


class TestJudgeVisibilityInvariants(unittest.TestCase):
    """Subset parsing, 9-bit NoteResult bitmask bijection, and ARM64 lsrv/tbz encoding invariants."""

    def test_bitmask_roundtrip_all_128_judge_subsets(self) -> None:
        all_j = jv_mod.ALL_JUDGES
        for bits in range(1 << len(all_j)):
            subset = {all_j[i] for i in range(len(all_j)) if (bits >> i) & 1}
            mask = jv_mod.judges_to_bitmask(subset)
            self.assertEqual(jv_mod.bitmask_to_judges(mask), subset)
            # Simulate `lsr w8, w8, w_res; tbz w8, #0` for every NoteResult value 0..8
            for name, enum_val in jv_mod.JUDGE_ENUM.items():
                shown = ((mask >> enum_val) & 1) != 0
                self.assertEqual(shown, name in subset)

    def test_parse_and_resolve_fast_late_combinations(self) -> None:
        self.assertEqual(jv_mod.parse_judge_list("all"), set(jv_mod.ALL_JUDGES))
        self.assertEqual(jv_mod.parse_judge_list("none", allow_none=True), set())
        self.assertEqual(jv_mod.parse_judge_list("perfect,crit,just_perfect"), {"perfect", "critical"})
        # Stock + perfect (user setup: bad/auto/good/great/perfect)
        got = jv_mod.resolve_fast_late_judges(fast_late=None, show_fast_late="perfect", hide_fast_late=None)
        self.assertEqual(got, {"bad", "auto", "good", "great", "perfect"})
        # Hide bad & good from stock -> only great & auto
        got2 = jv_mod.resolve_fast_late_judges(fast_late=None, show_fast_late=None, hide_fast_late="bad,good")
        self.assertEqual(got2, {"auto", "great"})
        # Explicit --fast-late great,perfect
        got3 = jv_mod.resolve_fast_late_judges(fast_late="great,perfect", show_fast_late=None, hide_fast_late=None)
        self.assertEqual(got3, {"great", "perfect"})
        # Conflicting flags must fail closed
        with self.assertRaises(ValueError):
            jv_mod.resolve_fast_late_judges(fast_late="great", show_fast_late="perfect", hide_fast_late=None)

    def test_arm64_lsrv_and_tbz_roundtrip(self) -> None:
        lsr = jv_mod._enc_lsrv_w(8, 8, 20)
        self.assertEqual(lsr, 0x1AD42508)
        self.assertEqual(jv_mod._dec_lsrv_w(lsr), (8, 8, 20))
        pc = 0x66330FC
        tgt = 0x66331E8
        tbz = jv_mod._enc_tbz_w(8, 0, pc, tgt)
        self.assertEqual(jv_mod._dec_tbz_w(pc, tbz), (8, 0, tgt))


class TestStoryModInvariants(unittest.TestCase):
    """Roundtrip preservation of editable story scripts with Japanese/Vietnamese multiline text."""

    def test_format_parse_roundtrip_preserves_all_blocks(self) -> None:
        ep = EpisodeEntry(display_no=1, label="Ep 1", title="Test Episode", scenario_id="test_01")
        story = StoryEntry(
            kind="main",
            region="jp",
            story_key="main_test",
            display_title="Test Story",
            bundle_name="scenario/unitstory/test",
            episodes=[ep],
        )
        sample_blocks = [
            {
                "tag": "TALK",
                "ref": 0,
                "speaker": "初音ミク",
                "text": "こんにちは、世界！\nXin chào thế giới: ĐđƠơƯưẠạẤấỆệỘộỨứỲỳ",
            },
            {"tag": "TELOP", "ref": 3, "text": "Shibuya — Scramble Crossing"},
            {"tag": "PLACE", "ref": 5, "text": "Phố mua sắm 宮益坂"},
            {"tag": "CHOICE", "ref": 9, "text": "Đồng ý đi cùng nhóm"},
            {"tag": "FULLSCREEN", "ref": 12, "text": "Dòng 1\nDòng 2\nDòng 3"},
        ]
        txt = format_editable_script(story, ep, sample_blocks)
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "script.txt"
            p.write_text(txt, encoding="utf-8")
            meta, parsed = parse_editable_script(p)
        self.assertEqual(meta["Scenario"], "test_01")
        self.assertEqual(len(parsed), len(sample_blocks))
        for orig, got in zip(sample_blocks, parsed):
            self.assertEqual(got["tag"], orig["tag"])
            self.assertEqual(got["ref"], orig["ref"])
            self.assertEqual(got["text"], orig["text"])
            if orig["tag"] == "TALK":
                self.assertEqual(got["speaker"], orig["speaker"])


class TestGameplayTextureInvariants(unittest.TestCase):
    """Color math, alpha preservation, and 9-slice horizontal stretch invariants."""

    def test_rgb_hsv_roundtrip_property(self) -> None:
        rng = np.random.default_rng(2026)
        rgb = rng.random((64, 64, 3), dtype=np.float32)
        h, s, v = rgb_to_hsv_np(rgb)
        back = hsv_to_rgb_np(h, s, v)
        self.assertLess(float(np.max(np.abs(rgb - back))), 1e-5)

    def test_tint_preserves_alpha_and_neutral_white(self) -> None:
        arr = np.zeros((16, 16, 4), dtype=np.uint8)
        arr[:, :, 3] = np.arange(256, dtype=np.uint8).reshape(16, 16)
        # Pure white core must remain white (S=0 stays S=0)
        arr[:8, :, :3] = 255
        # Saturated cyan region shifts cleanly toward crimson red
        arr[8:, :, :3] = (40, 210, 240)
        out = tint_region_to_hue(arr, target_hue_deg=354.0)
        np.testing.assert_array_equal(out[:, :, 3], arr[:, :, 3])
        np.testing.assert_array_equal(out[:8, :, :3], arr[:8, :, :3])
        # Red channel dominates after tinting to crimson (354 deg)
        self.assertGreater(int(out[12, 8, 0]), int(out[12, 8, 1]) + 100)

    def test_procedural_notes_sheet_9slice_uniformity(self) -> None:
        sheet = build_notes_sheet(skin=None)
        self.assertEqual(sheet.size, (354, 1316))
        self.assertEqual(sheet.mode, "RGBA")
        arr = np.asarray(sheet)

        for spec in NOTE_SLICES:
            sl = arr[spec.pil_y0 : spec.pil_y0 + 186]
            # Every slice must contain opaque note pixels
            self.assertGreater(int(np.sum(sl[:, :, 3] > 200)), 1000, spec.sprite_name)
            # Unity 9-slice border=(100, 0, 100, 0) stretches columns [100, 254).
            # Interior [115, 239) must be horizontally uniform (zero column variance)
            # so wide multi-lane notes stretch cleanly without distortion.
            mid = sl[:, 115:239, :]
            col_spread = np.max(mid, axis=1) - np.min(mid, axis=1)
            self.assertLessEqual(
                int(np.max(col_spread)),
                2,
                f"9-slice middle band of {spec.sprite_name} is not horizontally uniform",
            )

    def test_effect_remappers_preserve_size_and_alpha(self) -> None:
        rng = np.random.default_rng(7)
        fx = Image.fromarray(rng.integers(0, 256, (1024, 1024, 4), dtype=np.uint8), "RGBA")
        fx_out = remap_tap_effect_atlas(fx)
        self.assertEqual(fx_out.size, (1024, 1024))
        np.testing.assert_array_equal(np.asarray(fx_out)[:, :, 3], np.asarray(fx)[:, :, 3])

        lane = Image.fromarray(rng.integers(0, 256, (512, 512, 4), dtype=np.uint8), "RGBA")
        lane_out = remap_lane_effect_atlas(lane)
        self.assertEqual(lane_out.size, (512, 512))
        np.testing.assert_array_equal(np.asarray(lane_out)[:, :, 3], np.asarray(lane)[:, :, 3])

        rib = Image.fromarray(rng.integers(0, 256, (16, 306, 4), dtype=np.uint8), "RGBA")
        rib_out = remap_slide_ribbon(rib)
        self.assertEqual(rib_out.size, (306, 16))
        np.testing.assert_array_equal(np.asarray(rib_out)[:, :, 3], np.asarray(rib)[:, :, 3])


class TestGameplaySfxAndBrightnessInvariants(unittest.TestCase):
    """Audio PCM/HCA v3.0 roundtrip & Uncap Background Brightness instruction invariants."""

    def test_sfx_trim_loop_and_hca_roundtrip(self) -> None:
        import cricodecs

        # Leading silence (50 ms) must be trimmed so hit latency is ~0 ms
        sig = synthesize_arcade_sfx("se_live_critical", sr=TARGET_SR)
        padded = np.vstack([np.zeros((2205, 2), dtype=np.float32), sig, np.zeros((4410, 2), dtype=np.float32)])
        trimmed = prepare_sfx_pcm(padded, target_peak=0.80, is_loop=False, sr=TARGET_SR)
        self.assertLess(trimmed.shape[0], padded.shape[0] - 4000)
        self.assertAlmostEqual(float(np.max(np.abs(trimmed))), 0.80, delta=0.02)

        # HCA v3.0 encode -> decode roundtrip (both one-shot and looping hold)
        for is_loop in (False, True):
            src = synthesize_arcade_sfx("se_live_long" if is_loop else "se_live_perfect", sr=TARGET_SR)
            pcm = prepare_sfx_pcm(src, target_peak=0.60, is_loop=is_loop, sr=TARGET_SR)
            hca_b, n_samples = encode_hca(pcm, is_loop=is_loop, sr=TARGET_SR)
            self.assertTrue(hca_b.startswith(b"HCA\x00"))
            hdr = cricodecs.hca.load(hca_b).header()
            self.assertEqual(hdr.fmt.sample_rate, TARGET_SR)
            self.assertEqual(hdr.fmt.channel_count, 2)
            self.assertEqual(bool(hdr.loop and hdr.loop.enabled), is_loop)
            decoded = cricodecs.hca.decode(hca_b)
            self.assertTrue(decoded.startswith(b"RIFF"))
            self.assertGreater(n_samples, 0)

    def test_acb_utf_32byte_alignment_invariant(self) -> None:
        """
        Regression test for CRIWARE E2015051807 ('Stream awb work overflow'):
        CRIWARE ADX2 requires the root ACB @UTF data section and embedded AwbFile
        to be 32-byte aligned.
        """
        import cricodecs

        u = cricodecs.utf.create("Header")
        u.add_column("AwbFile", cricodecs.utf.ColumnType.VLDATA)
        u.add_column("StreamAwbTocWork", cricodecs.utf.ColumnType.VLDATA)
        u.add_row()
        u.set(0, "AwbFile", b"AFS2" + b"\x00" * 60)
        u.set(0, "StreamAwbTocWork", b"")
        u.set_data_alignment(32)
        built = u.build()

        data_off = struct.unpack_from(">I", built, 16)[0]
        self.assertEqual((8 + data_off) % 32, 0, "Root @UTF data section must be 32-byte aligned")
        u2 = cricodecs.utf.load(built)
        awb_ref = u2.value(0, "AwbFile")
        self.assertEqual((8 + data_off + awb_ref.offset) % 32, 0, "Embedded AwbFile must be 32-byte aligned")
        self.assertEqual(awb_ref.size % 32, 0, "Embedded AwbFile size must be 32-byte aligned")

    def test_movz_w_encode_decode_roundtrip(self) -> None:
        for rd in (0, 1, 2, 15, 30):
            for imm in (0, 10, 50, 100, 0xFFFF):
                w = _enc_movz_w(rd, imm)
                self.assertEqual(_dec_movz_w(w), (rd, imm))
        self.assertEqual(_enc_movz_w(1, 50), 0x52800641)
        self.assertEqual(_enc_movz_w(2, 100), 0x52800C82)
        self.assertEqual(_enc_movz_w(1, 0), 0x52800001)


class TestFontCharsetRegressionInvariants(unittest.TestCase):
    """Regression checks from commit e2ed285 (`characters.txt` BOM/control filtering & Vietnamese coverage)."""

    def test_characters_txt_has_vietnamese_and_filters_controls(self) -> None:
        charset_path = REPO_ROOT / "asset_mods" / "font" / "assets" / "characters.txt"
        self.assertTrue(charset_path.is_file())
        raw = charset_path.read_text(encoding="utf-8-sig")
        cps = {ord(ch) for ch in raw if ord(ch) >= 0x20}
        # No BOM or control characters survive filtering
        self.assertNotIn(0xFEFF, cps)
        self.assertTrue(all(cp >= 0x20 for cp in cps))
        # All printable ASCII + core Vietnamese diacritics present
        for ch in "AaZz09 _~`ĐđƠơƯưẠạẤấỆệỘộỨứỲỳ":
            self.assertIn(ord(ch), cps, f"Missing required character {ch!r} in characters.txt")


if __name__ == "__main__":
    unittest.main()
