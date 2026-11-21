"""Declarative, signature-based patches for native libraries (e.g. ``libil2cpp.so``).

A :class:`BinaryPatch` says *which bytes to look for* and *what to write instead*. The site is
located by content, never by address, so the same description keeps working across game
versions as long as the compiler output is unchanged. If the signature is missing or ambiguous
the patch is refused instead of guessing.
"""

from __future__ import annotations

import struct
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

from . import zipio


class PatchError(RuntimeError):
    """The patch cannot be applied safely."""


class AlreadyPatchedError(PatchError):
    """The replacement is already present (the library was patched before)."""


@dataclass(frozen=True)
class BinaryPatch:
    name: str
    signature: bytes
    replacement: bytes
    description: str = ""

    def __post_init__(self) -> None:
        if len(self.signature) != len(self.replacement):
            raise ValueError("signature and replacement must have the same length")
        if self.signature == self.replacement:
            raise ValueError("replacement is identical to signature (patch would do nothing)")


def arm64(*words: int) -> bytes:
    """Pack 32-bit AArch64 instruction words (little endian)."""
    return struct.pack(f"<{len(words)}I", *words)


def find_all(data: bytes, pattern: bytes) -> List[int]:
    hits: List[int] = []
    start = 0
    while True:
        i = data.find(pattern, start)
        if i < 0:
            return hits
        hits.append(i)
        start = i + 1


def apply_patch(data: bytes, patch: BinaryPatch) -> Tuple[bytes, int]:
    """Return ``(patched_bytes, file_offset)``; raise :class:`PatchError` if it is not safe."""
    hits = find_all(data, patch.signature)
    if len(hits) != 1:
        if not hits and find_all(data, patch.replacement):
            raise AlreadyPatchedError(f"'{patch.name}': thư viện đã được patch từ trước.")
        raise PatchError(
            f"'{patch.name}': cần đúng 1 vị trí khớp chữ ký nhưng tìm được {len(hits)}. "
            "Có thể game vừa cập nhật và code đã đổi - cần phân tích lại."
        )
    off = hits[0]
    buf = bytearray(data)
    buf[off : off + len(patch.replacement)] = patch.replacement
    patched = bytes(buf)
    # Sanity: patched site is unique and the original signature is gone.
    if len(find_all(patched, patch.replacement)) != 1 or find_all(patched, patch.signature):
        raise PatchError(f"'{patch.name}': kiểm tra lại sau khi patch không đạt.")
    return patched, off


def patch_apk_entry(apk_path: Path, entry: str, patch: BinaryPatch) -> Optional[int]:
    """Patch ``entry`` inside ``apk_path``. Returns the file offset, or None if the APK lacks the entry."""
    with zipfile.ZipFile(apk_path, "r") as zf:
        if entry not in zf.namelist():
            return None
        data = zf.read(entry)
    patched, off = apply_patch(data, patch)
    print(f"      Patch {apk_path.name} :: {entry} @ file offset {off:#x}")
    if len(data) > 50 * 1024 * 1024:
        print("      Đang ghi lại APK (file lớn, bước này mất ~1 phút)...")
    zipio.replace_entries(apk_path, {entry: patched})
    return off


def patch_split_apks(extract_dir: Path, entry: str, patch: BinaryPatch) -> int:
    """Apply ``patch`` to ``entry`` in every split APK of ``extract_dir`` that contains it."""
    patched = 0
    for apk_file in sorted(extract_dir.glob("*.apk")):
        if patch_apk_entry(apk_file, entry, patch) is not None:
            patched += 1
    if patched == 0:
        raise PatchError(f"Không có split APK nào chứa '{entry}' (XAPK không đúng kiến trúc?).")
    return patched
