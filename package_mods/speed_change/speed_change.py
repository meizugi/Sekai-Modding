#!/usr/bin/env python3
"""Project Sekai dialogue text speed patcher (package mod, CLI).

Automatically downloads the latest JP/EN XAPK from APKPure (cached locally),
patches the TalkWindow prefab wordInterval (default 60ms/char) to any user-specified
value in milliseconds, zipaligns & signs all split APKs via uber-apk-signer,
and repacks a ready-to-install signed .xapk file.

The download / sign / repack steps live in ``pkgcore``; this file only knows how to
find and patch the ``TalkWindow`` components.
"""

from __future__ import annotations

import argparse
import struct
import sys
import time
import zipfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pkgcore import xapk, zipio  # noqa: E402

import UnityPy  # noqa: E402

BASE_DIR = Path(__file__).resolve().parent
WORK_DIR = BASE_DIR / "work"
OUTPUT_DIR = BASE_DIR / "output"

# TalkWindow MonoBehaviour serialized layout constants (verified on JP & EN)
TALK_WINDOW_MONO_SIZE = 204
OFFSET_WORD_INTERVAL = 0x84       # float wordInterval (default: 0.06s = 60ms)
OFFSET_AUTO_NEXT_DELAY = 0xC8     # float autoTextNextPageDelay (default: 2.0s)
DEFAULT_SPEED_MS = 60.0


def format_speed_tag(ms: float) -> str:
    """Format speed value cleanly for filenames (e.g., 35.0 -> '35', 32.5 -> '32.5')."""
    if ms == int(ms):
        return str(int(ms))
    return f"{ms:g}"


def find_talk_window_script_pid(extract_dir: Path) -> Optional[int]:
    """Locate the exact MonoScript PathID of Sekai.TalkWindow in globalgamemanagers.assets."""
    for apk_file in sorted(extract_dir.glob("*.apk")):
        with zipfile.ZipFile(apk_file, "r") as zf:
            names = zf.namelist()
            raw: Optional[bytes] = None
            if "assets/bin/Data/globalgamemanagers.assets" in names:
                raw = zf.read("assets/bin/Data/globalgamemanagers.assets")
            else:
                splits = sorted(
                    (n for n in names if n.startswith("assets/bin/Data/globalgamemanagers.assets.split")),
                    key=lambda s: int(s.rsplit("split", 1)[1]),
                )
                if splits:
                    raw = b"".join(zf.read(s) for s in splits)
            if not raw:
                continue
            env = UnityPy.load(raw)
            for obj in env.objects:
                if obj.type.name == "MonoScript":
                    try:
                        d = obj.read()
                        if getattr(d, "m_ClassName", "") == "TalkWindow" and getattr(d, "m_Namespace", "") == "Sekai":
                            return obj.path_id
                    except Exception:
                        pass
    return None


def find_talk_window_patches(
    asset_bytes: bytes,
    talk_window_script_pid: Optional[int] = None,
) -> List[Tuple[int, float, float, str]]:
    """Inspect a Unity asset file and locate all Sekai.TalkWindow MonoBehaviour speed offsets.

    Matches both scenario TalkWindow prefabs and Live2D TalkWindow prefabs
    (e.g. UIPartsLive2DTalkWindow, UIPartsLive2DAndTalkWindowViewer,
    ScreenLayerCharacterArchiveLive2DVoicePlayer).

    Returns list of (absolute_wordInterval_offset, current_wordInterval, current_autoDelay, go_name).
    """
    # Fast pre-filter before invoking UnityPy
    if talk_window_script_pid is not None:
        if struct.pack("<q", talk_window_script_pid) not in asset_bytes:
            return []
    else:
        if b"TalkWindow" not in asset_bytes:
            return []

    try:
        env = UnityPy.load(asset_bytes)
    except Exception:
        return []

    ggma_fids: set[int] = set()
    if talk_window_script_pid is not None:
        for sf in env.files.values():
            for idx, ext in enumerate(getattr(sf, "externals", []), start=1):
                if getattr(ext, "path", "").lower() == "globalgamemanagers.assets":
                    ggma_fids.add(idx)
        if not ggma_fids:
            return []

    go_names: Dict[int, str] = {}
    for obj in env.objects:
        if obj.type.name == "GameObject":
            try:
                go_names[obj.path_id] = obj.read().m_Name
            except Exception:
                pass

    results: List[Tuple[int, float, float, str]] = []
    for obj in env.objects:
        if obj.type.name != "MonoBehaviour":
            continue
        raw = obj.get_raw_data()
        if len(raw) != TALK_WINDOW_MONO_SIZE:
            continue
        _go_fid, go_pid = struct.unpack_from("<Iq", raw, 0)
        script_fid, script_pid = struct.unpack_from("<Iq", raw, 16)
        go_name = go_names.get(go_pid, "")

        if talk_window_script_pid is not None:
            if script_fid not in ggma_fids or script_pid != talk_window_script_pid:
                continue
        else:
            if "TalkWindow" not in go_name:
                continue

        word_interval = struct.unpack_from("<f", raw, OFFSET_WORD_INTERVAL)[0]
        auto_delay = struct.unpack_from("<f", raw, OFFSET_AUTO_NEXT_DELAY)[0]
        # Sanity-check float ranges
        if 0.0 <= word_interval <= 2.0 and 0.0 <= auto_delay <= 60.0:
            results.append((obj.byte_start + OFFSET_WORD_INTERVAL, word_interval, auto_delay, go_name or "TalkWindow"))
    return results


def patch_single_apk(
    apk_path: Path,
    speed_sec: float,
    auto_delay_sec: Optional[float] = None,
    talk_window_script_pid: Optional[int] = None,
) -> int:
    """Scan an APK for TalkWindow assets and patch wordInterval (and optional autoDelay).

    Returns number of TalkWindow MonoBehaviour instances patched.
    """
    replacements: Dict[str, bytes] = {}
    patched_count = 0

    with zipfile.ZipFile(apk_path, "r") as zf:
        candidates = [n for n in zf.namelist() if n.startswith("assets/bin/Data/")]
        for entry_name in candidates:
            raw = zf.read(entry_name)
            hits = find_talk_window_patches(raw, talk_window_script_pid=talk_window_script_pid)
            if not hits:
                continue

            buf = bytearray(raw)
            for abs_wi_off, old_wi, old_delay, go_name in hits:
                buf[abs_wi_off : abs_wi_off + 4] = struct.pack("<f", speed_sec)
                delay_note = ""
                if auto_delay_sec is not None:
                    abs_delay_off = abs_wi_off - OFFSET_WORD_INTERVAL + OFFSET_AUTO_NEXT_DELAY
                    buf[abs_delay_off : abs_delay_off + 4] = struct.pack("<f", auto_delay_sec)
                    delay_note = f", autoDelay: {old_delay:.2f}s -> {auto_delay_sec:.2f}s"
                print(
                    f"      Patch {apk_path.name} :: {Path(entry_name).name} ({go_name}) "
                    f"@ {hex(abs_wi_off)}: {old_wi*1000:.1f}ms -> {speed_sec*1000:.1f}ms{delay_note}"
                )
                patched_count += 1
            replacements[entry_name] = bytes(buf)

    zipio.replace_entries(apk_path, replacements)
    return patched_count


def apply_speed(extract_dir: Path, speed_ms: float, auto_delay_sec: Optional[float] = None) -> int:
    """Patch every TalkWindow in the extracted splits. Returns the number of prefabs patched."""
    tw_script_pid = find_talk_window_script_pid(extract_dir)
    speed_sec = speed_ms / 1000.0
    total = 0
    for apk_file in sorted(extract_dir.glob("*.apk")):
        total += patch_single_apk(apk_file, speed_sec, auto_delay_sec, talk_window_script_pid=tw_script_pid)
    if total == 0:
        raise RuntimeError(
            "Không tìm thấy TalkWindow prefab nào trong XAPK! "
            "Có thể cấu trúc asset của game đã thay đổi."
        )
    print(f"      Tổng cộng đã patch {total} prefab TalkWindow.")
    return total


def make_patcher(speed_ms: float, auto_delay_sec: Optional[float] = None) -> xapk.Patcher:
    """Patcher for ``pkgcore.xapk.build_modded_xapk`` (also used by font_patch --speed-ms)."""
    def patcher(extract_dir: Path) -> None:
        apply_speed(extract_dir, speed_ms, auto_delay_sec)
    return patcher


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Đổi tốc độ chạy chữ hội thoại (TalkWindow.wordInterval) cho Project Sekai.\n"
            "Mặc định gốc của game là 60ms/ký tự (0.06s). Số càng nhỏ chữ chạy càng nhanh."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Ví dụ:\n"
            "  uv run package_mods/speed_change/speed_change.py 35              # JP, 35ms/ký tự\n"
            "  uv run package_mods/speed_change/speed_change.py 30 --region en  # EN, 30ms/ký tự\n"
            "  uv run package_mods/speed_change/speed_change.py 40 --refresh    # Tải lại XAPK mới nhất\n"
        ),
    )
    parser.add_argument(
        "speed_ms",
        type=float,
        help="Tốc độ chạy chữ mong muốn tính bằng mili-giây/ký tự (gốc: 60, gợi ý: 30-45).",
    )
    parser.add_argument(
        "--auto-delay",
        type=float,
        default=None,
        help="Tùy chọn: đổi thêm thời gian chờ sang câu tiếp theo ở chế độ Auto (giây, gốc: 2.0).",
    )
    xapk.add_common_args(parser, "package_mods/speed_change/output/<pkg>_v<ver>_<ms>ms_signed.xapk")
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    if args.speed_ms < 0:
        print("[LỖI] Tốc độ (speed_ms) không được là số âm.", file=sys.stderr)
        sys.exit(1)
    if args.speed_ms == 0:
        print("[CẢNH BÁO] speed_ms = 0 có thể hiển thị chữ tức thì hoặc gây khựng lip-sync.")
    elif args.speed_ms > 200:
        print(f"[CẢNH BÁO] {args.speed_ms:g}ms khá chậm so với mặc định gốc (60ms).")

    if args.auto_delay is not None and args.auto_delay < 0:
        print("[LỖI] --auto-delay không được âm.", file=sys.stderr)
        sys.exit(1)

    t_start = time.time()
    toolchain = xapk.prepare_toolchain()
    source = xapk.resolve_source(args)

    speed_tag = format_speed_tag(args.speed_ms)
    output = args.output.resolve() if args.output else OUTPUT_DIR / f"{source.tag}_{speed_tag}ms_signed.xapk"

    xapk.build_modded_xapk(
        source,
        output,
        [make_patcher(args.speed_ms, args.auto_delay)],
        work_dir=WORK_DIR,
        toolchain=toolchain,
        sign=xapk.sign_options_from_args(args),
        keep_work=args.keep_work,
        patch_label=f"patch TalkWindow.wordInterval -> {speed_tag}ms ({args.speed_ms / 1000:.4f}s)",
    )

    ratio = (DEFAULT_SPEED_MS / args.speed_ms) if args.speed_ms > 0 else float("inf")
    ratio_str = f"nhanh gấp {ratio:.2f}x" if ratio >= 1 else f"chậm hơn {1/ratio:.2f}x"
    xapk.print_result(
        "HOÀN TẤT!",
        output,
        t_start,
        [
            f"Tốc độ cũ : {DEFAULT_SPEED_MS:g}ms/ký tự (mặc định gốc)",
            f"Tốc độ mới: {speed_tag}ms/ký tự ({ratio_str})",
        ],
    )


if __name__ == "__main__":
    main()
