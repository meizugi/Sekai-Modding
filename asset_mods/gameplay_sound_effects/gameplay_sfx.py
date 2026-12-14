#!/usr/bin/env python3
"""
Gameplay Sound Effects (SE) Mod (`live/tap_se/customXX`)
========================================================
Generic CRIWARE ACB/HCA sound-effect modder for Project SEKAI (JP / EN) live hitsounds:
  - Extracts stock HCA waveforms as standard 44.1 kHz WAV files (`--export <dir>`).
  - Replaces any subset or all 14 waveforms from custom WAV/MP3/OGG files (`--custom-dir <dir>`).
  - Optionally imports a Sonolus SFX pack API URL (`--sonolus-url <url>`) or synthesizes
    an offline arcade hitsound preset (`--preset arcade`).
  - Automatically trims leading silence (0 ms hit latency), trims long trailing silence,
    builds click-free loop boundaries for hold loops (`se_live_long*`), normalizes peak
    headroom, encodes native CRIWARE HCA v3.0, and updates `WaveformTable`,
    `WaveformExtensionDataTable`, `CueTable`, and the embedded `AFS2` wave bank.

Run via uv:
    uv run asset_mods/gameplay_sound_effects/gameplay_sfx.py --help
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import shutil
import struct
import subprocess
import sys
import urllib.request
import wave
import zipfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import cricodecs
import numpy as np
import UnityPy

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

TARGET_SR = 44100

# Mapping: Project SEKAI `customXX.acb` waveform name -> (Sonolus clip name, target peak, is_loop)
CUE_SPECS: Dict[str, Tuple[str, float, bool]] = {
    "se_live_perfect": ("#PERFECT", 0.78, False),
    "se_live_great": ("#GREAT", 0.72, False),
    "se_live_good": ("#GOOD", 0.70, False),
    "se_live_critical": ("Sekai Critical Tap", 0.82, False),
    "se_live_flick": ("#PERFECT_ALTERNATIVE", 0.72, False),
    "se_live_flick_critical": ("Sekai Critical Flick", 0.78, False),
    "se_live_long": ("#HOLD", 0.46, True),
    "se_live_long_critical": ("Sekai Critical Hold", 0.54, True),
    "se_live_connect": ("Sekai Tick", 0.72, False),
    "se_live_connect_critical": ("Sekai Critical Tick", 0.78, False),
    "se_live_trace": ("Sekai Trace", 0.62, False),
    "se_live_trace_critical": ("Sekai Critical Trace", 0.74, False),
    "se_live_tap": ("#STAGE", 0.30, False),
}


# =============================================================================
# PCM Audio Helpers (Zero-latency trim, loudness match, seamless loop)
# =============================================================================


def decode_audio_to_float_stereo(raw: bytes, target_sr: int = TARGET_SR) -> np.ndarray:
    """Decode WAV (pure stdlib) or MP3/OGG/FLAC (via ffmpeg) into float32 stereo (N, 2) in [-1, 1]."""
    if raw[:4] == b"RIFF" and raw[8:12] == b"WAVE":
        with wave.open(io.BytesIO(raw), "rb") as wf:
            ch = wf.getnchannels()
            sr = wf.getframerate()
            sw = wf.getsampwidth()
            frames = wf.readframes(wf.getnframes())
        if sw == 2:
            pcm = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
        elif sw == 3:
            b = np.frombuffer(frames, dtype=np.uint8).reshape(-1, 3)
            v = b[:, 0].astype(np.int32) | (b[:, 1].astype(np.int32) << 8) | (b[:, 2].astype(np.int32) << 16)
            v = np.where(v >= 0x800000, v - 0x1000000, v)
            pcm = v.astype(np.float32) / 8388608.0
        else:
            raise ValueError(f"Định dạng WAV {sw * 8}-bit chưa được hỗ trợ (hãy xuất 16-bit hoặc 24-bit PCM).")
        pcm = pcm.reshape(-1, ch)
        if ch == 1:
            pcm = np.repeat(pcm, 2, axis=1)
        elif ch > 2:
            pcm = pcm[:, :2]
        if sr != target_sr and pcm.shape[0] > 1:
            new_n = int(round(pcm.shape[0] * target_sr / sr))
            x_old = np.linspace(0.0, 1.0, pcm.shape[0], dtype=np.float64)
            x_new = np.linspace(0.0, 1.0, new_n, dtype=np.float64)
            pcm = np.stack(
                [np.interp(x_new, x_old, pcm[:, 0]), np.interp(x_new, x_old, pcm[:, 1])],
                axis=1,
            ).astype(np.float32)
        return pcm

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError(
            "Cần cài `ffmpeg` trong PATH để giải mã file MP3/OGG/FLAC "
            "(hoặc chuyển file sang WAV 16-bit PCM 44100 Hz trước)."
        )
    proc = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            "pipe:0",
            "-ar",
            str(target_sr),
            "-ac",
            "2",
            "-f",
            "s16le",
            "pipe:1",
        ],
        input=raw,
        capture_output=True,
        check=True,
    )
    pcm = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0
    return pcm.reshape(-1, 2)


def prepare_sfx_pcm(
    pcm: np.ndarray,
    *,
    target_peak: float,
    is_loop: bool,
    sr: int = TARGET_SR,
    trim_silence: bool = True,
) -> np.ndarray:
    """
    Trim leading silence (eliminates MP3 encoder delay for 0 ms hit latency),
    trim long trailing silence with smooth fade-out, build a seamless ~3.2s
    loop for hold cues, and normalize peak amplitude to avoid clipping.
    """
    if pcm.size == 0:
        return np.zeros((1024, 2), dtype=np.float32)

    mono_env = np.max(np.abs(pcm), axis=1)
    peak = float(np.max(mono_env))
    if peak < 1e-6:
        return np.zeros((1024, 2), dtype=np.float32)

    if trim_silence:
        nz_lead = np.where(mono_env > peak * 0.005)[0]
        start = max(0, int(nz_lead[0]) - 24) if nz_lead.size else 0
        pcm = pcm[start:]
        mono_env = mono_env[start:]

    if is_loop:
        max_len = min(pcm.shape[0], int(sr * 3.2))
        xfade = min(int(sr * 0.08), max_len // 6)
        if max_len > xfade * 2:
            body = pcm[: max_len - xfade].copy()
            tail = pcm[max_len - xfade : max_len]
            t = np.linspace(0.0, 1.0, xfade, dtype=np.float32)[:, None]
            body[:xfade] = body[:xfade] * t + tail * (1.0 - t)
            pcm = body
    elif trim_silence:
        nz_tail = np.where(mono_env > peak * 0.002)[0]
        end = int(nz_tail[-1]) + int(sr * 0.025) if nz_tail.size else pcm.shape[0]
        end = min(pcm.shape[0], end, int(sr * 1.25))
        end = max(end, min(pcm.shape[0], int(sr * 0.12)))
        pcm = pcm[:end].copy()
        fade_n = min(int(sr * 0.015), pcm.shape[0] // 4)
        if fade_n > 0:
            pcm[-fade_n:] *= np.linspace(1.0, 0.0, fade_n, dtype=np.float32)[:, None]

    cur_peak = float(np.max(np.abs(pcm)))
    if cur_peak > 1e-6:
        pcm = np.clip(pcm * (target_peak / cur_peak), -0.99, 0.99)
    return pcm.astype(np.float32)


def pcm_to_wav_bytes(pcm: np.ndarray, sr: int = TARGET_SR) -> bytes:
    """Serialize float32 stereo/mono PCM in [-1, 1] to 16-bit RIFF WAV bytes."""
    ch = 1 if pcm.ndim == 1 else pcm.shape[1]
    data = np.clip(np.round(pcm * 32767.0), -32768, 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(ch)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(data.tobytes())
    return buf.getvalue()


def encode_hca(pcm: np.ndarray, *, is_loop: bool, sr: int = TARGET_SR) -> Tuple[bytes, int]:
    """Encode float32 stereo PCM into native CRIWARE HCA v3.0 bytes; return (hca_bytes, num_samples)."""
    num_samples = int(pcm.shape[0])
    wav_bytes = pcm_to_wav_bytes(pcm, sr=sr)
    cfg = cricodecs.hca.HcaEncodeConfig()
    cfg.version = 0x0300  # HCA v3.0 (matches stock Project SEKAI custom01.acb)
    cfg.quality = cricodecs.hca.HcaQuality.HIGH
    if is_loop:
        cfg.loop_enabled = True
        cfg.loop_start = 0
        cfg.loop_end = num_samples
    hca_bytes = cricodecs.hca.encode(wav_bytes, cfg)
    return hca_bytes, num_samples


# =============================================================================
# Offline Arcade SFX Synthesizer Preset
# =============================================================================


def synthesize_arcade_sfx(cue_name: str, sr: int = TARGET_SR) -> np.ndarray:
    """Synthesize clean arcade percussion & chime hitsounds offline in NumPy."""
    rng = np.random.default_rng(abs(hash(cue_name)) & 0xFFFFFFFF)

    def _stereo(sig: np.ndarray) -> np.ndarray:
        return np.stack([sig, sig], axis=1).astype(np.float32)

    if cue_name in ("se_live_long", "se_live_long_critical"):
        dur = 2.0
        n = int(sr * dur)
        t = np.arange(n, dtype=np.float32) / sr
        f0 = 523.25 if "critical" in cue_name else 392.0
        f0 = round(f0 * dur) / dur
        sig = (
            0.45 * np.sin(2 * np.pi * f0 * t)
            + 0.25 * np.sin(2 * np.pi * (f0 * 2.0) * t)
            + 0.12 * np.sin(2 * np.pi * (f0 * 3.0) * t)
        )
        lfo = 0.85 + 0.15 * np.sin(2 * np.pi * 6.0 * t)
        return _stereo(sig * lfo)

    dur = 0.30 if "critical" in cue_name or "flick" in cue_name else 0.18
    n = int(sr * dur)
    t = np.arange(n, dtype=np.float32) / sr

    if cue_name == "se_live_tap":
        sig = np.sin(2 * np.pi * 1100.0 * t) * np.exp(-t * 95.0)
    elif cue_name == "se_live_critical":
        click = rng.normal(0.0, 1.0, n).astype(np.float32) * np.exp(-t * 140.0) * 0.55
        chime = (
            0.65 * np.sin(2 * np.pi * 1568.0 * t)
            + 0.45 * np.sin(2 * np.pi * 2349.3 * t)
            + 0.30 * np.sin(2 * np.pi * 3136.0 * t)
        ) * np.exp(-t * 18.0)
        sig = click + chime
    elif "flick" in cue_name:
        freq = np.linspace(900.0, 2900.0 if "critical" in cue_name else 2300.0, n, dtype=np.float32)
        phase = 2 * np.pi * np.cumsum(freq) / sr
        whoosh = np.sin(phase) * np.exp(-t * 16.0)
        air = rng.normal(0.0, 1.0, n).astype(np.float32) * np.exp(-t * 32.0) * 0.45
        sig = 0.70 * whoosh + air
    elif "connect" in cue_name or "trace" in cue_name:
        f = 2200.0 if "critical" in cue_name else 1760.0
        sig = (np.sin(2 * np.pi * f * t) + 0.4 * np.sin(2 * np.pi * f * 1.5 * t)) * np.exp(-t * 48.0)
    else:
        pitch = 1320.0 if cue_name == "se_live_perfect" else (980.0 if cue_name == "se_live_great" else 740.0)
        click = rng.normal(0.0, 1.0, n).astype(np.float32) * np.exp(-t * 160.0) * 0.50
        body = (np.sin(2 * np.pi * pitch * t) + 0.5 * np.sin(2 * np.pi * pitch * 2.0 * t)) * np.exp(-t * 34.0)
        sig = click + 0.75 * body

    return _stereo(sig)


# =============================================================================
# Generic Sonolus SFX Pack Loader (Optional)
# =============================================================================


class SonolusSfxPack:
    """Loads & caches any Sonolus SFX item (JSON API URL -> data + audio zip)."""

    def __init__(self, clips: Dict[str, bytes]):
        self.clips = clips

    @classmethod
    def load_url(cls, api_url: str, refresh: bool = False) -> "SonolusSfxPack":
        key = hashlib.md5(api_url.encode("utf-8")).hexdigest()[:12]
        cache_dir = CACHE_DIR / f"sonolus_sfx_{key}"
        cache_dir.mkdir(parents=True, exist_ok=True)
        zip_path = cache_dir / "sfx_audio.zip"
        data_path = cache_dir / "sfx_data.json"

        if refresh or not (zip_path.is_file() and data_path.is_file()):
            print(f"  [Download] Đang tải gói SFX từ Sonolus API ({api_url})...")
            hdr = {"User-Agent": "Sekai-Modding"}
            meta = json.loads(
                urllib.request.urlopen(urllib.request.Request(api_url, headers=hdr), timeout=30).read()
            )
            item = meta["item"]
            data_gz = urllib.request.urlopen(
                urllib.request.Request(item["data"]["url"], headers=hdr), timeout=30
            ).read()
            audio_zip = urllib.request.urlopen(
                urllib.request.Request(item["audio"]["url"], headers=hdr), timeout=60
            ).read()

            data_json = json.loads(gzip.decompress(data_gz).decode("utf-8"))
            data_path.write_text(json.dumps(data_json, ensure_ascii=False), encoding="utf-8")
            zip_path.write_bytes(audio_zip)
            print(f"  [OK] Đã cache gói SFX ({len(audio_zip):,} bytes, {len(data_json.get('clips', []))} clips)")
        else:
            print(f"  [Cache] Dùng gói SFX đã tải sẵn: {cache_dir.relative_to(REPO_ROOT)}")

        data_json = json.loads(data_path.read_text(encoding="utf-8"))
        clips: Dict[str, bytes] = {}
        with zipfile.ZipFile(zip_path, "r") as zf:
            for c in data_json.get("clips", []):
                clips[c["name"]] = zf.read(c["filename"])
        return cls(clips)


# =============================================================================
# Export, ACB Patching & Unity AssetBundle Pipeline
# =============================================================================


def _find_custom_audio(custom_dir: Optional[Path], cue_name: str, wave_id: int) -> Optional[Path]:
    if custom_dir is None:
        return None
    # Allow either exact `<cue_name>.<ext>` or `<cue_name>_<wave_id>.<ext>` for multi-layer cues
    for stem in (f"{cue_name}_{wave_id}", cue_name):
        for ext in (".wav", ".mp3", ".ogg", ".flac"):
            cand = custom_dir / f"{stem}{ext}"
            if cand.is_file():
                return cand
    return None


def export_se_bundle(encrypted_bytes: bytes, out_dir: Path) -> int:
    """Decode all stock HCA waveforms in `live/tap_se/customXX` to 44.1 kHz WAV files."""
    raw = decrypt_bundle_bytes(encrypted_bytes)
    env = UnityPy.load(raw)
    out_dir.mkdir(parents=True, exist_ok=True)
    exported = 0
    for obj in env.objects:
        if obj.type.name != "TextAsset":
            continue
        ta = obj.read()
        if not ta.m_Name.endswith(".acb"):
            continue
        acb_bytes = (
            ta.m_Script.encode("utf-8", "surrogateescape")
            if isinstance(ta.m_Script, str)
            else bytes(ta.m_Script)
        )
        acb = cricodecs.acb.load(acb_bytes)
        seen: Dict[str, int] = {}
        for i in range(acb.waveform_count):
            w = acb.waveform(i)
            wname = acb.waveform_name(i)
            seen[wname] = seen.get(wname, 0) + 1
            wav_b = cricodecs.hca.decode(acb.waveform_bytes(i))
            fname = f"{wname}.wav" if seen[wname] == 1 else f"{wname}_{w.memory_awb_id}.wav"
            (out_dir / fname).write_bytes(wav_b)
            print(f"    {fname:34s} wave_id={w.memory_awb_id:2d} loop={str(w.loop_flag):5s} ({len(wav_b):,} bytes)")
            exported += 1
    return exported


def patch_acb_bytes(
    acb_bytes: bytes,
    *,
    custom_dir: Optional[Path] = None,
    sfx_pack: Optional[SonolusSfxPack] = None,
    use_preset: bool = False,
    trim_silence: bool = True,
) -> Tuple[bytes, int]:
    """
    Replace waveforms inside a Project SEKAI `customXX.acb` while keeping
    `WaveformTable`, `WaveformExtensionDataTable`, `CueTable`, and `AwbFile`
    strictly consistent.
    """
    acb = cricodecs.acb.load(acb_bytes)
    root_utf = cricodecs.utf.load(acb_bytes)
    wf_utf = cricodecs.utf.load(root_utf.data(0, "WaveformTable"))
    cue_utf = cricodecs.utf.load(root_utf.data(0, "CueTable"))
    wext_raw = root_utf.data(0, "WaveformExtensionDataTable")
    wext_utf = cricodecs.utf.load(wext_raw) if wext_raw else None
    awb = cricodecs.awb.load(acb.embedded_awb_bytes())

    # Snapshot existing constant values before calling `.set()` (which materializes mutable state)
    orig_sampling_rates = [wf_utf.value(r, "SamplingRate") for r in range(wf_utf.row_count)]
    orig_loop_starts = (
        [wext_utf.value(r, "LoopStart") for r in range(wext_utf.row_count)]
        if wext_utf is not None
        else []
    )

    encoded_cache: Dict[Tuple[str, float, bool], Tuple[bytes, int]] = {}
    cue_durations_ms: Dict[str, int] = {}
    replaced = 0

    for i in range(acb.waveform_count):
        w = acb.waveform(i)
        wname = acb.waveform_name(i)
        if wname not in CUE_SPECS:
            continue

        sonolus_clip, target_peak, is_loop = CUE_SPECS[wname]
        if wname == "se_live_trace_critical" and w.memory_awb_id == 1:
            sonolus_clip = "Sekai Critical Tick"
            target_peak = 0.55

        custom_file = _find_custom_audio(custom_dir, wname, w.memory_awb_id)
        if custom_file is not None:
            cache_key = (str(custom_file.resolve()), target_peak, is_loop)
            if cache_key not in encoded_cache:
                pcm = decode_audio_to_float_stereo(custom_file.read_bytes(), target_sr=TARGET_SR)
                pcm = prepare_sfx_pcm(pcm, target_peak=target_peak, is_loop=is_loop, sr=TARGET_SR, trim_silence=trim_silence)
                encoded_cache[cache_key] = encode_hca(pcm, is_loop=is_loop, sr=TARGET_SR)
        elif sfx_pack is not None and sonolus_clip in sfx_pack.clips:
            cache_key = (f"sonolus:{sonolus_clip}", target_peak, is_loop)
            if cache_key not in encoded_cache:
                pcm = decode_audio_to_float_stereo(sfx_pack.clips[sonolus_clip], target_sr=TARGET_SR)
                pcm = prepare_sfx_pcm(pcm, target_peak=target_peak, is_loop=is_loop, sr=TARGET_SR, trim_silence=trim_silence)
                encoded_cache[cache_key] = encode_hca(pcm, is_loop=is_loop, sr=TARGET_SR)
        elif use_preset:
            cache_key = (f"preset:{wname}", target_peak, is_loop)
            if cache_key not in encoded_cache:
                pcm = synthesize_arcade_sfx(wname, sr=TARGET_SR)
                pcm = prepare_sfx_pcm(pcm, target_peak=target_peak, is_loop=is_loop, sr=TARGET_SR, trim_silence=False)
                encoded_cache[cache_key] = encode_hca(pcm, is_loop=is_loop, sr=TARGET_SR)
        else:
            continue

        hca_bytes, num_samples = encoded_cache[cache_key]
        awb_idx = awb.find_index_by_wave_id(w.memory_awb_id)
        if awb_idx < 0:
            raise RuntimeError(f"Không tìm thấy wave_id={w.memory_awb_id} ({wname}) trong embedded AWB.")
        awb.replace_bytes(awb_idx, hca_bytes)

        wf_utf.set(i, "NumChannels", 2)
        if orig_sampling_rates[i] != TARGET_SR:
            wf_utf.set(i, "SamplingRate", TARGET_SR)
        wf_utf.set(i, "NumSamples", num_samples)

        if is_loop and wext_utf is not None and w.extension_data >= 0:
            if orig_loop_starts[w.extension_data] != 0:
                wext_utf.set(w.extension_data, "LoopStart", 0)
            wext_utf.set(w.extension_data, "LoopEnd", num_samples)

        dur_ms = 0xFFFFFFFF if is_loop else max(1, int(round(num_samples * 1000.0 / TARGET_SR)))
        cue_durations_ms[wname] = max(cue_durations_ms.get(wname, 0), dur_ms) if not is_loop else 0xFFFFFFFF
        replaced += 1

    if replaced == 0:
        raise RuntimeError(
            "Không có âm thanh nào được thay thế trong `customXX.acb` "
            "(kiểm tra tên file `se_live_*.wav` trong `--custom-dir` hoặc thêm `--preset arcade`)."
        )

    cn_utf = cricodecs.utf.load(root_utf.data(0, "CueNameTable"))
    for r in range(cn_utf.row_count):
        cname = cn_utf.string(r, "CueName")
        cidx = cn_utf.value(r, "CueIndex")
        if cname in cue_durations_ms:
            cue_utf.set(cidx, "Length", cue_durations_ms[cname])

    # Preserve exact CRIWARE alignment (CRIWARE ADX2 rejects unaligned ACB data sections with E2015051807)
    wf_utf.set_data_alignment(4)
    cue_utf.set_data_alignment(4)
    awb_bytes = awb.save_bytes()
    if len(awb_bytes) % 32:
        awb_bytes += b"\x00" * (32 - (len(awb_bytes) % 32))

    root_utf.set(0, "WaveformTable", wf_utf.build())
    root_utf.set(0, "CueTable", cue_utf.build())
    if wext_utf is not None:
        root_utf.set(0, "WaveformExtensionDataTable", wext_utf.build())
    root_utf.set(0, "AwbFile", awb_bytes)
    root_utf.set_data_alignment(32)

    rebuilt = root_utf.build()
    verify = cricodecs.acb.load(rebuilt)
    if verify.waveform_count != acb.waveform_count:
        raise RuntimeError("Kiểm tra lại ACB sau khi đóng gói không khớp số lượng waveform.")
    return rebuilt, replaced


def _utf_read_cell(tbl, row: int, col) -> object:
    if col.type == cricodecs.utf.ColumnType.VLDATA:
        return bytes(tbl.data(row, col.name))
    if col.type == cricodecs.utf.ColumnType.STRING:
        return tbl.string(row, col.name)
    return tbl.value(row, col.name)


def _utf_append_row_clone(tbl, template_row: int, overrides: Dict[str, object]) -> int:
    """Append a row cloned from ``template_row`` while preserving constant-storage columns."""
    cols = list(tbl.columns)
    tpl_vals = {c.name: _utf_read_cell(tbl, template_row, c) for c in cols}
    new_row = tbl.row_count
    tbl.add_row()
    for c in cols:
        val = overrides.get(c.name, tpl_vals[c.name])
        if c.has_row or val != tpl_vals[c.name]:
            tbl.set(new_row, c.name, val)
    return new_row


def _strip_cue_limit_opcode(seq_cmd: bytes) -> bytes:
    """Strip leading CRIWARE CueLimit opcode (``0x004f 0x05 <5 bytes>``) so a new cue never collides with CueLimitWorkTable."""
    if len(seq_cmd) >= 8 and seq_cmd[:3] == b"\x00\x4f\x05":
        return seq_cmd[8:]
    return seq_cmd


def append_layered_cue_to_acb(
    acb_bytes: bytes,
    overlay_audio_bytes: bytes,
    *,
    cue_name: str = "tap1",
    base_cue_name: str = "se_live_perfect",
    overlay_peak: float = 0.62,
    trim_silence: bool = True,
) -> Tuple[bytes, int]:
    """
    Append a brand-new multi-track cue ``cue_name`` (default ``"tap1"``) into a stock
    Project SEKAI ``customXX.acb`` that plays ``base_cue_name`` (``se_live_perfect``) and
    ``overlay_audio_bytes`` simultaneously via native CRIWARE ADX2 multi-track playback.

    All existing stock cues and waveforms remain 100% untouched (zero re-encoding loss).
    """
    pcm = decode_audio_to_float_stereo(overlay_audio_bytes, target_sr=TARGET_SR)
    pcm = prepare_sfx_pcm(pcm, target_peak=overlay_peak, is_loop=False, sr=TARGET_SR, trim_silence=trim_silence)
    hca_bytes, num_samples = encode_hca(pcm, is_loop=False, sr=TARGET_SR)
    overlay_dur_ms = max(1, int(round(num_samples * 1000.0 / TARGET_SR)))

    acb = cricodecs.acb.load(acb_bytes)
    root_utf = cricodecs.utf.load(acb_bytes)
    cue_utf = cricodecs.utf.load(root_utf.data(0, "CueTable"))
    cn_utf = cricodecs.utf.load(root_utf.data(0, "CueNameTable"))
    seq_utf = cricodecs.utf.load(root_utf.data(0, "SequenceTable"))
    seqcmd_utf = cricodecs.utf.load(root_utf.data(0, "SeqCommandTable"))
    trk_utf = cricodecs.utf.load(root_utf.data(0, "TrackTable"))
    te_utf = cricodecs.utf.load(root_utf.data(0, "TrackEventTable"))
    sy_utf = cricodecs.utf.load(root_utf.data(0, "SynthTable"))
    wf_utf = cricodecs.utf.load(root_utf.data(0, "WaveformTable"))
    awb = cricodecs.awb.load(acb.embedded_awb_bytes())

    cue_name_map = {cn_utf.string(r, "CueName"): cn_utf.value(r, "CueIndex") for r in range(cn_utf.row_count)}
    if base_cue_name not in cue_name_map:
        raise RuntimeError(f"ACB thiếu cue gốc '{base_cue_name}'.")
    if cue_name in cue_name_map:
        raise RuntimeError(f"ACB đã chứa cue '{cue_name}' (hãy bắt đầu từ bundle gốc chưa patch).")

    base_cue_idx = cue_name_map[base_cue_name]
    if cue_utf.value(base_cue_idx, "ReferenceType") != 3:
        raise RuntimeError(f"Cue '{base_cue_name}' không dùng Sequence (ReferenceType != 3).")
    base_seq_idx = cue_utf.value(base_cue_idx, "ReferenceIndex")
    base_num_tracks = seq_utf.value(base_seq_idx, "NumTracks")
    base_track_bytes = bytes(seq_utf.data(base_seq_idx, "TrackIndex"))
    base_cmd_idx = seq_utf.value(base_seq_idx, "CommandIndex")
    base_cmd_bytes = bytes(seqcmd_utf.data(base_cmd_idx, "Command"))
    base_len_ms = cue_utf.value(base_cue_idx, "Length")
    base_related = cue_utf.value(base_cue_idx, "NumRelatedWaveforms")

    # Find a non-looping waveform row to clone schema/defaults cleanly
    wf_template_row = next(
        (r for r in range(wf_utf.row_count) if wf_utf.value(r, "LoopFlag") == 1 and wf_utf.value(r, "ExtensionData") == 65535),
        0,
    )
    new_wave_id = max(wf_utf.value(r, "MemoryAwbId") for r in range(wf_utf.row_count)) + 1
    awb.add_bytes(hca_bytes, wave_id=new_wave_id)

    new_wf_idx = _utf_append_row_clone(
        wf_utf,
        wf_template_row,
        {
            "MemoryAwbId": new_wave_id,
            "EncodeType": 2,
            "Streaming": 0,
            "NumChannels": 2,
            "LoopFlag": 1,
            "SamplingRate": TARGET_SR,
            "NumSamples": num_samples,
            "ExtensionData": 65535,
        },
    )

    sy_template_row = next(
        (r for r in range(sy_utf.row_count) if sy_utf.value(r, "CommandIndex") == 65535),
        0,
    )
    new_sy_idx = sy_utf.row_count
    _utf_append_row_clone(
        sy_utf,
        sy_template_row,
        {
            "Type": 0,
            "CommandIndex": 65535,
            "ReferenceItems": struct.pack(">HH", 1, new_wf_idx),
            "ControlWorkArea1": new_sy_idx,
            "ControlWorkArea2": new_sy_idx,
        },
    )

    # TrackEvent: CRIWARE note-on TLV `07d0 04 0002 <synth_idx:u16be>` + end-of-stream TLV `0000 00` (10 bytes total)
    new_te_idx = _utf_append_row_clone(
        te_utf,
        0,
        {"Command": bytes.fromhex("07d0040002") + struct.pack(">H", new_sy_idx) + b"\x00\x00\x00"},
    )

    trk_template_row = next(
        (r for r in range(trk_utf.row_count) if trk_utf.value(r, "CommandIndex") == 65535),
        0,
    )
    new_trk_idx = _utf_append_row_clone(
        trk_utf,
        trk_template_row,
        {"EventIndex": new_te_idx, "CommandIndex": 65535},
    )

    new_cmd_idx = _utf_append_row_clone(
        seqcmd_utf,
        base_cmd_idx,
        {"Command": _strip_cue_limit_opcode(base_cmd_bytes)},
    )

    new_seq_idx = seq_utf.row_count
    _utf_append_row_clone(
        seq_utf,
        base_seq_idx,
        {
            "NumTracks": base_num_tracks + 1,
            "TrackIndex": base_track_bytes + struct.pack(">H", new_trk_idx),
            "CommandIndex": new_cmd_idx,
            "ControlWorkArea1": new_seq_idx,
            "ControlWorkArea2": new_seq_idx,
        },
    )

    new_cue_id = max(cue_utf.value(r, "CueId") for r in range(cue_utf.row_count)) + 1
    new_cue_idx = _utf_append_row_clone(
        cue_utf,
        base_cue_idx,
        {
            "CueId": new_cue_id,
            "ReferenceType": 3,
            "ReferenceIndex": new_seq_idx,
            "Length": max(base_len_ms, overlay_dur_ms),
            "NumRelatedWaveforms": base_related + 1,
        },
    )

    # Maintain strict lexicographical sort order in CueNameTable (CRIWARE binary-searches CueNameTable)
    entries = sorted(
        [(cn_utf.string(r, "CueName"), cn_utf.value(r, "CueIndex")) for r in range(cn_utf.row_count)]
        + [(cue_name, new_cue_idx)],
        key=lambda item: item[0],
    )
    cn_utf.add_row()
    for r, (nm, cidx) in enumerate(entries):
        cn_utf.set(r, "CueName", nm)
        cn_utf.set(r, "CueIndex", cidx)

    for sub_tbl in (cue_utf, cn_utf, seq_utf, seqcmd_utf, trk_utf, te_utf, sy_utf, wf_utf):
        sub_tbl.set_data_alignment(4)

    awb_bytes = awb.save_bytes()
    if len(awb_bytes) % 32:
        awb_bytes += b"\x00" * (32 - (len(awb_bytes) % 32))

    root_utf.set(0, "CueTable", cue_utf.build())
    root_utf.set(0, "CueNameTable", cn_utf.build())
    root_utf.set(0, "SequenceTable", seq_utf.build())
    root_utf.set(0, "SeqCommandTable", seqcmd_utf.build())
    root_utf.set(0, "TrackTable", trk_utf.build())
    root_utf.set(0, "TrackEventTable", te_utf.build())
    root_utf.set(0, "SynthTable", sy_utf.build())
    root_utf.set(0, "WaveformTable", wf_utf.build())
    root_utf.set(0, "AwbFile", awb_bytes)
    root_utf.set_data_alignment(32)

    rebuilt = root_utf.build()
    verify = cricodecs.acb.load(rebuilt)
    if verify.waveform_count != acb.waveform_count + 1:
        raise RuntimeError(
            f"Kiểm tra ACB sau khi thêm cue '{cue_name}' thất bại (waveforms={verify.waveform_count}, expected={acb.waveform_count + 1})."
        )
    return rebuilt, new_cue_id


def patch_se_bundle(
    encrypted_bytes: bytes,
    *,
    custom_dir: Optional[Path] = None,
    sfx_pack: Optional[SonolusSfxPack] = None,
    use_preset: bool = False,
    layer_audio: Optional[bytes] = None,
    layer_cue_name: str = "tap1",
    layer_base_cue: str = "se_live_perfect",
    layer_peak: float = 0.62,
    trim_silence: bool = True,
) -> Tuple[bytes, int]:
    """Patch `live/tap_se/customXX` encrypted AssetBundle."""
    raw = decrypt_bundle_bytes(encrypted_bytes)
    env = UnityPy.load(raw)
    replaced = 0

    for obj in env.objects:
        if obj.type.name != "TextAsset":
            continue
        ta = obj.read()
        if not ta.m_Name.endswith(".acb"):
            continue
        orig_acb = (
            ta.m_Script.encode("utf-8", "surrogateescape")
            if isinstance(ta.m_Script, str)
            else bytes(ta.m_Script)
        )
        cur_acb = orig_acb
        if custom_dir is not None or sfx_pack is not None or use_preset:
            cur_acb, count = patch_acb_bytes(
                cur_acb,
                custom_dir=custom_dir,
                sfx_pack=sfx_pack,
                use_preset=use_preset,
                trim_silence=trim_silence,
            )
            replaced += count
        if layer_audio is not None:
            cur_acb, _cue_id = append_layered_cue_to_acb(
                cur_acb,
                layer_audio,
                cue_name=layer_cue_name,
                base_cue_name=layer_base_cue,
                overlay_peak=layer_peak,
                trim_silence=trim_silence,
            )
            replaced += 1
        ta.m_Script = cur_acb.decode("utf-8", "surrogateescape")
        ta.save()
        break

    if replaced == 0:
        raise RuntimeError("Không tìm thấy TextAsset *.acb trong bundle `live/tap_se/customXX`.")

    repacked = env.file.save(packer="lz4")
    return encrypt_bundle_bytes(repacked), replaced


# =============================================================================
# CLI Entrypoint
# =============================================================================


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="gameplay_sfx.py",
        description=(
            "Mod hiệu ứng âm thanh bấm nốt (`live/tap_se/customXX`, CRIWARE ACB/HCA) "
            "từ file WAV/MP3/OGG tự chuẩn bị, URL gói SFX Sonolus, hoặc preset dựng sẵn."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Ví dụ:\n"
            "  # 1. Xuất toàn bộ 14 âm thanh gốc ra file WAV để nghe thử / làm mẫu:\n"
            "  uv run asset_mods/gameplay_sound_effects/gameplay_sfx.py --export my_sfx\n\n"
            "  # 2. Thay các file WAV/MP3 trong my_sfx/ rồi đóng gói lại:\n"
            "  uv run asset_mods/gameplay_sound_effects/gameplay_sfx.py --custom-dir my_sfx\n\n"
            "  # 3. Nhập từ URL API gói SFX trên máy chủ Sonolus:\n"
            "  uv run asset_mods/gameplay_sound_effects/gameplay_sfx.py --sonolus-url https://<server>/sonolus/effects/<id>\n\n"
            "  # 4. Dùng bộ âm thanh arcade tổng hợp offline:\n"
            "  uv run asset_mods/gameplay_sound_effects/gameplay_sfx.py --preset arcade\n"
        ),
    )
    p.add_argument("--region", choices=("jp", "en"), default="jp", help="Server game: jp (mặc định) hoặc en.")
    p.add_argument("--export", type=Path, help="Giải nén toàn bộ âm thanh gốc trong `customXX.acb` ra file WAV.")
    p.add_argument(
        "--custom-dir",
        type=Path,
        help="Thư mục chứa các file `se_live_*.wav/.mp3/.ogg` muốn thay (các âm thanh không có sẽ giữ nguyên gốc).",
    )
    p.add_argument("--sonolus-url", type=str, default=None, help="URL API JSON của 1 gói SFX trên máy chủ Sonolus.")
    p.add_argument("--preset", choices=("arcade",), default=None, help="Tổng hợp bộ âm thanh arcade offline (NumPy).")
    p.add_argument(
        "--add-layer",
        type=Path,
        default=None,
        help="Thêm một cue multi-track mới phát đồng thời cue gốc (--layer-base) + file âm thanh overlay này (mặc định tạo cue 'tap1' dùng với crit_perfect.py --crit-se).",
    )
    p.add_argument(
        "--layer-name",
        type=str,
        default="tap1",
        help="Tên cue multi-track mới cần thêm khi dùng --add-layer (mặc định: tap1).",
    )
    p.add_argument(
        "--layer-base",
        type=str,
        default="se_live_perfect",
        help="Cue gốc dùng làm lớp nền khi tạo cue multi-track (mặc định: se_live_perfect).",
    )
    p.add_argument(
        "--layer-peak",
        type=float,
        default=0.62,
        help="Biên độ đỉnh chuẩn hóa cho lớp âm thanh overlay (mặc định: 0.62).",
    )
    p.add_argument("--se", type=int, default=1, help="Slot SE trong game (1 = live/tap_se/custom01, 2 = custom02, ...).")
    p.add_argument("--no-trim", action="store_true", help="Không tự cắt khoảng lặng đầu/cuối file âm thanh.")
    p.add_argument("--se-bundle", type=Path, help="File bundle SE gốc có sẵn trên máy (bỏ qua bước tải).")
    p.add_argument("--refresh", action="store_true", help="Buộc tải lại bundle gốc và cache ngoài.")
    p.add_argument("--output", "-o", type=Path, help="Thư mục đầu ra (mặc định: asset_mods/gameplay_sound_effects/output/<region>).")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.se < 1 or args.se > 20:
        raise SystemExit("--se phải nằm trong khoảng 1..20.")

    bundle_name = f"live/tap_se/custom{args.se:02d}"
    src_bundle = args.se_bundle or ensure_bundle_downloaded(args.region, bundle_name, force=args.refresh)

    if args.export is not None:
        print(f"[Export] `{bundle_name}` -> {args.export}")
        n = export_se_bundle(src_bundle.read_bytes(), args.export)
        print(f"\n[OK] Đã giải nén {n} file WAV ra {args.export}. Thay các file bạn muốn rồi chạy `--custom-dir {args.export}`.")
        return 0

    if args.custom_dir is None and args.sonolus_url is None and args.preset is None and args.add_layer is None:
        raise SystemExit("Cần chỉ định ít nhất một nguồn: `--custom-dir <thư_mục>`, `--sonolus-url <url>`, `--preset arcade`, hoặc `--add-layer <file>`.")

    sfx_pack = SonolusSfxPack.load_url(args.sonolus_url, refresh=args.refresh) if args.sonolus_url else None
    layer_bytes = args.add_layer.read_bytes() if args.add_layer is not None else None
    print(f"[1/1] Đang mã hóa HCA v3.0 & đóng gói `{bundle_name}`...")
    patched, count = patch_se_bundle(
        src_bundle.read_bytes(),
        custom_dir=args.custom_dir,
        sfx_pack=sfx_pack,
        use_preset=(args.preset == "arcade"),
        layer_audio=layer_bytes,
        layer_cue_name=args.layer_name,
        layer_base_cue=args.layer_base,
        layer_peak=args.layer_peak,
        trim_silence=not args.no_trim,
    )

    out_root = args.output or (OUTPUT_DIR / args.region)
    cdir, cfile = bundle_cache_path(bundle_name)
    dst = out_root / cdir / cfile
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(patched)
    pkg = ANDROID_PACKAGES[args.region]

    print("\n" + "=" * 64)
    print("HOÀN TẤT MOD ÂM THANH BẤM NỐT!")
    print(f"  Bundle  : {bundle_name} ({count} waveforms -> HCA v3.0)")
    print(f"  File PC : {dst} ({len(patched):,} bytes)")
    print(f"  Đích ĐT : Android/data/{pkg}/files/data/{cdir}/{cfile}")
    print("=" * 64)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
