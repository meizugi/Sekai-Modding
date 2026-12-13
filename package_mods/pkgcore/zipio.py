"""Helpers to rewrite entries inside an APK (a zip file) without breaking it."""

from __future__ import annotations

import struct
import zipfile
import zlib
from pathlib import Path
from typing import Dict, Tuple


def patch_apk_inplace_stored(apk_path: Path, replacements: Dict[str, bytes]) -> bool:
    """Patch ZIP_STORED entries directly in-place and update Local + Central Directory CRC-32.

    Returns True on success, False if ZIP64 or a non-stored / resized entry requires a full rebuild.
    """
    with zipfile.ZipFile(apk_path, "r") as zf:
        entry_meta: Dict[str, Tuple[int, int]] = {}
        for name, new_data in replacements.items():
            info = zf.getinfo(name)
            if (
                info.compress_type != zipfile.ZIP_STORED
                or info.file_size != len(new_data)
                or (info.flag_bits & 0x08)  # data descriptor holds CRC after payload; rebuild instead
            ):
                return False
            entry_meta[name] = (info.header_offset, info.file_size)

    file_size = apk_path.stat().st_size
    with open(apk_path, "r+b") as f:
        # Locate End of Central Directory (EOCD)
        search_len = min(file_size, 65557)
        f.seek(file_size - search_len)
        tail = f.read(search_len)
        eocd_rel = tail.rfind(b"PK\x05\x06")
        if eocd_rel == -1:
            return False
        cd_size, cd_offset = struct.unpack_from("<II", tail, eocd_rel + 12)
        if cd_offset == 0xFFFFFFFF or cd_size == 0xFFFFFFFF:
            return False

        # Patch payload & Local File Header CRC-32 for each entry
        new_crcs: Dict[str, int] = {}
        for name, new_data in replacements.items():
            header_offset, _usize = entry_meta[name]
            f.seek(header_offset)
            lh = f.read(30)
            if lh[:4] != b"PK\x03\x04":
                return False
            fn_len, extra_len = struct.unpack_from("<HH", lh, 26)
            data_offset = header_offset + 30 + fn_len + extra_len

            new_crc = zlib.crc32(new_data) & 0xFFFFFFFF
            new_crcs[name] = new_crc

            # Write patched payload
            f.seek(data_offset)
            f.write(new_data)

            # Update Local File Header CRC-32 (offset 14)
            f.seek(header_offset + 14)
            f.write(struct.pack("<I", new_crc))

        # Walk Central Directory and update CRC-32 for modified entries
        f.seek(cd_offset)
        cd_buf = f.read(cd_size)
        pos = 0
        updated = 0
        while pos < len(cd_buf) and cd_buf[pos : pos + 4] == b"PK\x01\x02":
            fn_len, extra_len, comment_len = struct.unpack_from("<HHH", cd_buf, pos + 28)
            fn = cd_buf[pos + 46 : pos + 46 + fn_len].decode("utf-8", errors="ignore")
            if fn in new_crcs:
                f.seek(cd_offset + pos + 16)
                f.write(struct.pack("<I", new_crcs[fn]))
                updated += 1
            pos += 46 + fn_len + extra_len + comment_len

        if updated != len(new_crcs):
            return False

    return True


def patch_apk_rebuild(apk_path: Path, replacements: Dict[str, bytes]) -> None:
    """Rebuild an APK while preserving original compression types for all entries."""
    tmp_apk = apk_path.with_suffix(".apk.tmp")
    with zipfile.ZipFile(apk_path, "r") as zin, zipfile.ZipFile(tmp_apk, "w") as zout:
        for item in zin.infolist():
            if item.filename in replacements:
                data = replacements[item.filename]
            else:
                data = zin.read(item.filename)
            new_info = zipfile.ZipInfo(filename=item.filename, date_time=item.date_time)
            new_info.compress_type = item.compress_type
            new_info.external_attr = item.external_attr
            zout.writestr(new_info, data)
    tmp_apk.replace(apk_path)


def replace_entries(apk_path: Path, replacements: Dict[str, bytes]) -> None:
    """Replace entries of ``apk_path``: in place when possible (stored, same size), else rebuild."""
    if not replacements:
        return
    if not patch_apk_inplace_stored(apk_path, replacements):
        patch_apk_rebuild(apk_path, replacements)
