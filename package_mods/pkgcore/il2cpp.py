"""Lightweight IL2CPP ELF + ``global-metadata.dat`` resolver for ARM64 Android builds.

Designed for update-resilient package mods: instead of hardcoding file offsets, PC-relative
``adrp``/``bl`` bytes, or struct/vtable offsets from one game version, a mod can resolve:

  * Exact ``libil2cpp.so`` virtual addresses and file offsets for any C# method by
    ``(namespace, class, method)`` name (supports IL2CPP metadata v24..v31+).
  * Automatic decryption of XOR-obfuscated ``global-metadata.dat`` by locating the repeating
    XOR loop inside ``MetadataLoader::LoadMetadataFile`` (survives XOR key rotations).
  * Exact method size upper bounds (distance to the next method VA in the same assembly).

Pure Python standard library — zero external dependencies.
"""

from __future__ import annotations

import struct
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

METADATA_MAGIC = 0xFAB11BAF
R_AARCH64_RELATIVE = 1027


class Il2CppError(RuntimeError):
    """Raised when ELF / IL2CPP metadata cannot be resolved safely."""


@dataclass(frozen=True)
class ElfSegment:
    vaddr: int
    filesz: int
    offset: int
    flags: int

    @property
    def vaddr_end(self) -> int:
        return self.vaddr + self.filesz

    @property
    def offset_end(self) -> int:
        return self.offset + self.filesz

    @property
    def is_exec(self) -> bool:
        return bool(self.flags & 0x1)


class Elf64:
    """Minimal 64-bit little-endian ELF reader for ``libil2cpp.so``."""

    def __init__(self, data: bytes) -> None:
        if len(data) < 64 or data[:5] != b"\x7fELF\x02":
            raise Il2CppError("Not a valid 64-bit ELF binary.")
        self.data = data

        e_phoff = struct.unpack_from("<Q", data, 0x20)[0]
        e_shoff = struct.unpack_from("<Q", data, 0x28)[0]
        e_phentsize, e_phnum, e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHHHH", data, 0x36)

        self.segments: List[ElfSegment] = []
        for i in range(e_phnum):
            p_type, p_flags, p_offset, p_vaddr, _paddr, p_filesz, _memsz, _align = struct.unpack_from(
                "<IIQQQQQQ", data, e_phoff + i * e_phentsize
            )
            if p_type == 1 and p_filesz > 0:  # PT_LOAD
                self.segments.append(ElfSegment(p_vaddr, p_filesz, p_offset, p_flags))
        if not self.segments:
            raise Il2CppError("ELF has no PT_LOAD segments.")

        self.sections: Dict[str, Tuple[int, int, int]] = {}  # name -> (va, off, size)
        if e_shoff and e_shnum and e_shstrndx < e_shnum:
            shstr_off = struct.unpack_from("<Q", data, e_shoff + e_shstrndx * e_shentsize + 0x18)[0]
            shstr_sz = struct.unpack_from("<Q", data, e_shoff + e_shstrndx * e_shentsize + 0x20)[0]
            shstr = data[shstr_off : shstr_off + shstr_sz]
            for i in range(e_shnum):
                off = e_shoff + i * e_shentsize
                sh_name, _sh_type, _flags, sh_addr, sh_offset, sh_size = struct.unpack_from("<IIQQQQ", data, off)
                end = shstr.find(b"\x00", sh_name)
                if end >= 0:
                    name = shstr[sh_name:end].decode("ascii", errors="replace")
                    if name:
                        self.sections[name] = (sh_addr, sh_offset, sh_size)

    def va_to_off(self, va: int) -> int:
        for seg in self.segments:
            if seg.vaddr <= va < seg.vaddr_end:
                return seg.offset + (va - seg.vaddr)
        raise Il2CppError(f"Virtual address {va:#x} is outside all PT_LOAD segments.")

    def off_to_va(self, off: int) -> int:
        for seg in self.segments:
            if seg.offset <= off < seg.offset_end:
                return seg.vaddr + (off - seg.offset)
        raise Il2CppError(f"File offset {off:#x} is outside all PT_LOAD segments.")

    def read_u32(self, va: int) -> int:
        return struct.unpack_from("<I", self.data, self.va_to_off(va))[0]

    def read_u64(self, va: int) -> int:
        return struct.unpack_from("<Q", self.data, self.va_to_off(va))[0]

    def read_bytes(self, va: int, length: int) -> bytes:
        off = self.va_to_off(va)
        return self.data[off : off + length]


# ---------------------------------------------------------------------------
# ARM64 instruction decoding helpers (minimal subset for key/offset recovery)
# ---------------------------------------------------------------------------

def _decode_adrp(pc_va: int, insn: int) -> Optional[Tuple[int, int]]:
    if (insn & 0x9F000000) != 0x90000000:
        return None
    immlo = (insn >> 29) & 0x3
    immhi = (insn >> 5) & 0x7FFFF
    imm = (immhi << 2) | immlo
    if imm & (1 << 20):
        imm -= 1 << 21
    return insn & 0x1F, (pc_va & ~0xFFF) + (imm << 12)


def _decode_add_imm64(insn: int) -> Optional[Tuple[int, int, int]]:
    if (insn & 0xFFC00000) != 0x91000000:
        return None
    return insn & 0x1F, (insn >> 5) & 0x1F, (insn >> 10) & 0xFFF


def _decode_bl(pc_va: int, insn: int) -> Optional[int]:
    if (insn & 0xFC000000) != 0x94000000:
        return None
    imm26 = insn & 0x03FFFFFF
    if imm26 & (1 << 25):
        imm26 -= 1 << 26
    return pc_va + (imm26 << 2)


def _decode_and_pow2_mask(insn: int) -> Optional[int]:
    """Decode ``AND Xd/Wd, Xn/Wn, #(2^k - 1)`` (immr=0, imms=k-1) -> mask value."""
    top = insn & 0xFFC00000
    if top not in (0x92400000, 0x12000000):  # 64-bit (N=1) or 32-bit (N=0)
        return None
    immr = (insn >> 16) & 0x3F
    imms = (insn >> 10) & 0x3F
    if immr != 0 or imms > 12:
        return None
    return (1 << (imms + 1)) - 1


def _xor_repeating(data: bytes, key: bytes) -> bytes:
    """XOR ``data`` with repeating ``key`` using chunked big-int / NumPy ops (~100x faster than byte loop)."""
    n = len(data)
    klen = len(key)
    if n == 0 or klen == 0:
        return data
    try:
        import numpy as np  # optional fast path (bundled in Sekai-Modding)

        arr = np.frombuffer(data, dtype=np.uint8)
        k_arr = np.frombuffer(key, dtype=np.uint8)
        # Tile key to a multiple of klen (~64 KB) for cache-friendly chunked XOR
        chunk = (65536 // klen or 1) * klen
        tiled = np.tile(k_arr, chunk // klen)
        out = np.empty(n, dtype=np.uint8)
        for off in range(0, n, chunk):
            end = min(off + chunk, n)
            np.bitwise_xor(arr[off:end], tiled[: end - off], out=out[off:end])
        return out.tobytes()
    except ImportError:
        pass

    # Pure-stdlib fast fallback: chunked big-integer XOR (~50-100x faster than Python byte generator)
    chunk = (1 << 18) // klen * klen or klen
    tiled_bytes = key * (chunk // klen)
    tiled_int = int.from_bytes(tiled_bytes, "little")
    out_buf = bytearray(n)
    for off in range(0, n, chunk):
        end = min(off + chunk, n)
        seg_len = end - off
        k_int = tiled_int if seg_len == chunk else int.from_bytes(tiled_bytes[:seg_len], "little")
        val = int.from_bytes(data[off:end], "little") ^ k_int
        out_buf[off:end] = val.to_bytes(seg_len, "little")
    return bytes(out_buf)


def _find_adrp_add_xrefs(elf: Elf64, target_va: int, scan_va: int, scan_size: int) -> List[int]:
    """Return VAs of ``ADRP`` instructions in ``[scan_va, scan_va + scan_size)`` forming ``target_va``."""
    target_page = target_va & ~0xFFF
    target_lo = target_va & 0xFFF
    off0 = elf.va_to_off(scan_va)
    word_count = scan_size // 4
    hits: List[int] = []

    try:
        import numpy as np

        words_np = np.frombuffer(elf.data, dtype="<u4", count=word_count, offset=off0)
        adrp_indices = np.flatnonzero((words_np & 0x9F000000) == 0x90000000)
        if adrp_indices.size == 0:
            return hits
        insns = words_np[adrp_indices].astype(np.int64)
        imm = ((insns >> 5) & 0x7FFFF) << 2 | ((insns >> 29) & 0x3)
        imm = np.where(imm & (1 << 20), imm - (1 << 21), imm)
        pcs = scan_va + adrp_indices.astype(np.int64) * 4
        pages = (pcs & ~0xFFF) + (imm << 12)
        matching = adrp_indices[pages == target_page]
        for idx_np in matching:
            i = int(idx_np)
            rd = int(words_np[i]) & 0x1F
            pc = scan_va + i * 4
            for k in range(1, min(6, word_count - i)):
                add = _decode_add_imm64(int(words_np[i + k]))
                if add is not None and add[1] == rd and add[2] == target_lo:
                    hits.append(pc)
                    break
        return hits
    except ImportError:
        pass

    words = struct.unpack_from(f"<{word_count}I", elf.data, off0)
    n = len(words)
    for i, insn in enumerate(words):
        if (insn & 0x9F000000) != 0x90000000:
            continue
        pc = scan_va + i * 4
        dec = _decode_adrp(pc, insn)
        if dec is None or dec[1] != target_page:
            continue
        rd = dec[0]
        for k in range(1, min(6, n - i)):
            add = _decode_add_imm64(words[i + k])
            if add is not None and add[1] == rd and add[2] == target_lo:
                hits.append(pc)
                break
    return hits


def decrypt_metadata(elf: Elf64, raw_meta: bytes) -> bytes:
    """Return decrypted ``global-metadata.dat`` bytes (pass-through if already plaintext)."""
    if len(raw_meta) < 64:
        raise Il2CppError("global-metadata.dat is too short.")
    magic, ver = struct.unpack_from("<II", raw_meta, 0)
    if magic == METADATA_MAGIC:
        return raw_meta

    # Locate `"global-metadata.dat\0"` in .rodata (or full file) and trace LoadMetadataFile.
    needle = b"global-metadata.dat\x00"
    str_off = elf.data.find(needle)
    if str_off < 0:
        raise Il2CppError("Cannot find 'global-metadata.dat' string in libil2cpp.so.")
    str_va = elf.off_to_va(str_off)

    if ".text" in elf.sections:
        scan_va, _off, scan_sz = elf.sections[".text"]
    else:
        exec_seg = next((s for s in elf.segments if s.is_exec), None)
        if exec_seg is None:
            raise Il2CppError("No executable segment in libil2cpp.so.")
        scan_va, scan_sz = exec_seg.vaddr, exec_seg.filesz

    xrefs = _find_adrp_add_xrefs(elf, str_va, scan_va, scan_sz)
    if not xrefs:
        raise Il2CppError(f"No .text xref found to 'global-metadata.dat' ({str_va:#x}).")

    # Follow BL after each xref to MetadataLoader::LoadMetadataFile and inspect for repeating XOR key.
    for xva in xrefs:
        loader_va: Optional[int] = None
        for k in range(1, 8):
            tgt = _decode_bl(xva + k * 4, elf.read_u32(xva + k * 4))
            if tgt is not None:
                loader_va = tgt
                break
        if loader_va is None:
            continue

        # Scan LoadMetadataFile (up to 180 instructions) for `AND X?, X?, #(2^k-1)` + `ADRP+ADD` key table
        pages: Dict[int, int] = {}
        key_candidates: List[Tuple[int, int]] = []  # (key_va, key_len)
        seen_mask: Optional[int] = None
        for i in range(180):
            pc = loader_va + i * 4
            insn = elf.read_u32(pc)
            if insn == 0xD65F03C0:  # ret
                break
            adrp = _decode_adrp(pc, insn)
            if adrp is not None:
                pages[adrp[0]] = adrp[1]
                continue
            add = _decode_add_imm64(insn)
            if add is not None and add[1] in pages:
                addr = pages[add[1]] + add[2]
                key_candidates.append((addr, 0))
                continue
            mask = _decode_and_pow2_mask(insn)
            if mask is not None and mask in (0x0F, 0x1F, 0x3F, 0x7F, 0xFF, 0x1FF):
                seen_mask = mask

        candidate_lens = [seen_mask + 1] if seen_mask is not None else [128, 64, 256, 32, 16]
        # Test candidate addresses against the first 8 bytes (magic == 0xFAB11BAF, version 20..40)
        for key_len in candidate_lens:
            for key_va, _ in reversed(key_candidates):
                try:
                    key = elf.read_bytes(key_va, key_len)
                except Il2CppError:
                    continue
                head = bytes(raw_meta[j] ^ key[j % key_len] for j in range(8))
                m_dec, v_dec = struct.unpack_from("<II", head, 0)
                if m_dec == METADATA_MAGIC and 20 <= v_dec <= 40:
                    return _xor_repeating(raw_meta, key)

    raise Il2CppError(
        f"Encrypted global-metadata.dat (magic={magic:#x}, ver={ver}) could not be decrypted automatically."
    )


# ---------------------------------------------------------------------------
# IL2CPP symbol index (Assembly-CSharp.dll method VAs + size bounds)
# ---------------------------------------------------------------------------

class Il2CppIndex:
    """Maps ``(namespace, type_name, method_name)`` in ``Assembly-CSharp.dll`` to exact VAs."""

    def __init__(self, elf: Elf64, meta: bytes, assembly_name: str = "Assembly-CSharp.dll") -> None:
        self.elf = elf
        self.meta = meta
        self.assembly_name = assembly_name

        magic, self.version = struct.unpack_from("<II", meta, 0)
        if magic != METADATA_MAGIC:
            raise Il2CppError(f"Invalid metadata magic {magic:#x} (expected {METADATA_MAGIC:#x}).")

        hdr = struct.unpack_from("<70i", meta, 0)
        self._str_off = hdr[6]
        methods_off, methods_sz = hdr[12], hdr[13]
        types_off, types_sz = hdr[40], hdr[41]
        images_off, images_sz = hdr[42], hdr[43]

        # Resolve Il2CppMethodDefinition stride (v31+ = 36 bytes, v24..v29 = 32 bytes)
        if self.version >= 31 and methods_sz % 36 == 0:
            meth_stride, token_idx = 36, 6
        elif methods_sz % 32 == 0:
            meth_stride, token_idx = 32, 5
        elif methods_sz % 36 == 0:
            meth_stride, token_idx = 36, 6
        else:
            raise Il2CppError(f"Unsupported Il2CppMethodDefinition table size {methods_sz} (v{self.version}).")

        # Il2CppImageDefinition = 40 bytes, Il2CppTypeDefinition = 88 bytes (v24..v31)
        if images_sz % 40 != 0 or types_sz % 88 != 0:
            raise Il2CppError(
                f"Unexpected IL2CPP v{self.version} table sizes: images={images_sz}, types={types_sz}."
            )

        # Locate target image in global-metadata.dat
        type_start = type_count = -1
        for i in range(images_sz // 40):
            im = struct.unpack_from("<10i", meta, images_off + i * 40)
            if self._get_str(im[0]) == assembly_name:
                type_start, type_count = im[2], im[3]
                break
        if type_start < 0:
            raise Il2CppError(f"Assembly '{assembly_name}' not found in global-metadata.dat.")

        # Locate Il2CppCodeGenModule for assembly_name via .rela.dyn R_AARCH64_RELATIVE
        mptrs = self._load_codegen_method_pointers(assembly_name)

        # Index all methods of target assembly
        self._methods: Dict[Tuple[str, str, str], List[int]] = {}
        all_vas: set[int] = set()
        for tid in range(type_start, type_start + type_count):
            tv = struct.unpack_from("<16i8H2I", meta, types_off + tid * 88)
            tname = self._get_str(tv[0])
            tns = self._get_str(tv[1])
            mstart, mcnt = tv[9], tv[16]
            for mi in range(mstart, mstart + mcnt):
                m_off = methods_off + mi * meth_stride
                name_idx = struct.unpack_from("<i", meta, m_off)[0]
                token = struct.unpack_from("<I", meta, m_off + token_idx * 4)[0]
                va = mptrs.get((token & 0x00FFFFFF) - 1, 0)
                if va:
                    mname = self._get_str(name_idx)
                    self._methods.setdefault((tns, tname, mname), []).append(va)
                    all_vas.add(va)

        self._sorted_vas: List[int] = sorted(all_vas)
        self._va_pos: Dict[int, int] = {va: idx for idx, va in enumerate(self._sorted_vas)}

    def _get_str(self, idx: int) -> str:
        p = self._str_off + idx
        end = self.meta.find(b"\x00", p)
        return self.meta[p:end].decode("utf-8", errors="replace")

    def _load_codegen_method_pointers(self, assembly_name: str) -> Dict[int, int]:
        if ".rela.dyn" not in self.elf.sections:
            raise Il2CppError("ELF missing .rela.dyn section.")
        _va, rela_off, rela_sz = self.elf.sections[".rela.dyn"]

        needle = assembly_name.encode("utf-8") + b"\x00"
        if ".rodata" in self.elf.sections:
            _ro_va, search_start, ro_sz = self.elf.sections[".rodata"]
            search_end = search_start + ro_sz
        else:
            search_start, search_end = 0, len(self.elf.data)

        str_vas: set[int] = set()
        pos = search_start
        while True:
            hit = self.elf.data.find(needle, pos, search_end)
            if hit < 0:
                break
            if hit == 0 or self.elf.data[hit - 1] == 0:
                str_vas.add(self.elf.off_to_va(hit))
            pos = hit + 1
        if not str_vas:
            raise Il2CppError(f"String '{assembly_name}' not found in libil2cpp.so.")

        # Locate Il2CppCodeGenModule & methodPointers via .rela.dyn R_AARCH64_RELATIVE
        try:
            import numpy as np

            rela_dt = np.dtype([("off", "<u8"), ("info", "<u8"), ("addend", "<i8")])
            rela = np.frombuffer(self.elf.data, dtype=rela_dt, count=rela_sz // 24, offset=rela_off)
            rel_mask = (rela["info"] & 0xFFFFFFFF) == R_AARCH64_RELATIVE
            rel = rela[rel_mask]

            # Pass 1: find candidate Il2CppCodeGenModule structs pointing to str_va
            str_vas_arr = np.fromiter(str_vas, dtype=np.int64, count=len(str_vas))
            cand_offs = rel["off"][np.isin(rel["addend"], str_vas_arr)]

            mptr_base = mptr_count = 0
            if cand_offs.size:
                slot_vas = cand_offs + 0x10
                slot_hits = rel[np.isin(rel["off"], slot_vas)]
                for r_off, _r_info, r_add in slot_hits:
                    mod_va = int(r_off) - 0x10
                    cnt = self.elf.read_u32(mod_va + 0x08)
                    if cnt > 100:
                        mptr_base, mptr_count = int(r_add), cnt
                        break
            if not mptr_base or not mptr_count:
                raise Il2CppError(f"Could not locate Il2CppCodeGenModule for '{assembly_name}'.")

            # Pass 2: collect all relocated entries inside [mptr_base, mptr_base + mptr_count*8)
            mptr_end = mptr_base + mptr_count * 8
            in_range = (rel["off"] >= mptr_base) & (rel["off"] < mptr_end)
            matched = rel[in_range]
            if matched.size == 0:
                raise Il2CppError(f"No method pointers resolved for '{assembly_name}'.")
            idxs = ((matched["off"] - mptr_base) >> 3).tolist()
            vals = matched["addend"].tolist()
            return dict(zip(idxs, vals))
        except ImportError:
            pass

        # Pure-stdlib fallback
        rela_view = memoryview(self.elf.data)[rela_off : rela_off + rela_sz]
        candidates: List[int] = []
        for r_offset, r_info, r_addend in struct.iter_unpack("<QQq", rela_view):
            if (r_info & 0xFFFFFFFF) == R_AARCH64_RELATIVE and r_addend in str_vas:
                candidates.append(r_offset)

        mptr_base = mptr_count = 0
        cand_mptr_slots = {mod_va + 0x10: mod_va for mod_va in candidates}
        for r_offset, r_info, r_addend in struct.iter_unpack("<QQq", rela_view):
            if r_offset in cand_mptr_slots and (r_info & 0xFFFFFFFF) == R_AARCH64_RELATIVE:
                mod_va = cand_mptr_slots[r_offset]
                cnt = self.elf.read_u32(mod_va + 0x08)
                if cnt > 100:
                    mptr_base, mptr_count = r_addend, cnt
                    break
        if not mptr_base or not mptr_count:
            raise Il2CppError(f"Could not locate Il2CppCodeGenModule for '{assembly_name}'.")

        mptr_end = mptr_base + mptr_count * 8
        mptrs: Dict[int, int] = {}
        for r_offset, r_info, r_addend in struct.iter_unpack("<QQq", rela_view):
            if mptr_base <= r_offset < mptr_end and (r_info & 0xFFFFFFFF) == R_AARCH64_RELATIVE:
                mptrs[(r_offset - mptr_base) // 8] = r_addend
        if not mptrs:
            raise Il2CppError(f"No method pointers resolved for '{assembly_name}'.")
        return mptrs

    def find_method(self, namespace: str, type_name: str, method_name: str) -> int:
        """Return the unique VA for ``namespace.type_name::method_name``."""
        vas = self._methods.get((namespace, type_name, method_name), [])
        if len(vas) != 1:
            raise Il2CppError(
                f"Expected 1 method for {namespace}.{type_name}::{method_name}, found {len(vas)}."
            )
        return vas[0]

    def method_span(self, va: int, max_fallback: int = 0x800) -> int:
        """Return byte distance from ``va`` to the next method VA in the assembly."""
        idx = self._va_pos.get(va)
        if idx is not None and idx + 1 < len(self._sorted_vas):
            return self._sorted_vas[idx + 1] - va
        return max_fallback


def read_metadata_from_splits(extract_dir: Path) -> bytes:
    """Locate and read ``assets/bin/Data/Managed/Metadata/global-metadata.dat`` from split APKs."""
    meta_entry = "assets/bin/Data/Managed/Metadata/global-metadata.dat"
    for apk_file in sorted(extract_dir.glob("*.apk")):
        with zipfile.ZipFile(apk_file, "r") as zf:
            if meta_entry in zf.namelist():
                return zf.read(meta_entry)
    raise Il2CppError(f"Missing '{meta_entry}' in extracted split APKs.")
