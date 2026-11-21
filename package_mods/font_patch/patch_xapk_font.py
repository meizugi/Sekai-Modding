#!/usr/bin/env python3
"""Patch merged DB/EB fonts directly into a Project Sekai XAPK (JP / EN).

Unlike `asset_mods/font/build_font_bundle.py` (an *asset mod*: it outputs an encrypted
`font/common` bundle to copy into Android/data/.../47a2/), this *package mod* patches
the built-in font assets directly inside `UnityDataAssetPack.apk` and outputs a
zipaligned, signed `.xapk` ready to install via SAI — no Shizuku / Root / Android/data
access required on Android 11+.

What it patches inside UnityDataAssetPack.apk (discovered dynamically via
globalgamemanagers ResourceManager — works for JP, EN, and future updates):
  1. `font/fot-rodinntlgpro-db` & `eb` (Unity Font):
     Replaces embedded OTF `m_FontData` with your merged DB/EB fonts so
     `SDF_Dynamic` fallback renders any missing glyph using your font.
  2. `font/fot-rodinntlgpro-db-builtin` & `eb-builtin` (TMP_FontAsset + 1024x1024 Atlas):
     Rebuilds the built-in startup/title SDF atlases with original 400 chars
     + full ASCII + full Vietnamese.
  3. `font/fot-rodinntlgpro-db sdf_base` & `eb sdf_base` (+ all ~36 preset Materials):
     Bakes full printable ASCII + all 134 Vietnamese accented characters into
     the primary `SDF_Base` atlases (1024x1024) and updates `_TextureWidth`,
     `_TextureHeight`, and `_GradientScale` on every preset Material referencing
     them (scenario, outline, gacha, difficulty, etc.). Because TMP checks
     `SDF_Base` before `font/common`, all Latin & Vietnamese text across the
     entire game renders with your custom font while Japanese Kanji/Kana
     continue falling back seamlessly to `font/common` and `SDF_Dynamic`.

Optional: pass `--speed-ms 35` (and `--auto-delay 1.0`) to combine Font Mod +
Speed Change into a single signed `.xapk` in one run.
"""

from __future__ import annotations

import argparse
import io
import logging
import sys
import time
import warnings
import zipfile
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import UnityPy
from UnityPy.enums import ClassIDType

THIS_DIR = Path(__file__).resolve().parent             # package_mods/font_patch
PACKAGE_MODS_DIR = THIS_DIR.parent                     # package_mods/
ROOT_DIR = PACKAGE_MODS_DIR.parent
ASSET_FONT_DIR = ROOT_DIR / "asset_mods" / "font"      # merge_fonts / build_font_bundle live here
MERGED_FONT_DIR = ASSET_FONT_DIR / "output"            # where merge_fonts.py writes the merged OTFs
OUTPUT_DIR = THIS_DIR / "output"
WORK_DIR = THIS_DIR / "work"

# Shared engine + the font-building code of the asset mod + the speed mod (for --speed-ms)
sys.path.insert(0, str(PACKAGE_MODS_DIR))
sys.path.insert(0, str(ASSET_FONT_DIR))

import build_font_bundle as bfb  # noqa: E402
from pkgcore import xapk, zipio  # noqa: E402
from speed_change import speed_change as speed_mod  # noqa: E402

warnings.filterwarnings("ignore", message="No valid Unity version found.*")
logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger(__name__)


def load_tmp_fontasset_typetree(common_bak_path: Path):
    """Extract the Unity 2022.3 TMP_FontAsset TypeTreeNode from asset_mods/font/assets/common.bak."""
    UnityPy.config.FALLBACK_UNITY_VERSION = bfb.UNITY_VERSION
    raw = bfb.decrypt_bundle(str(common_bak_path))
    env = UnityPy.load(io.BytesIO(raw))
    for obj in env.objects:
        if obj.type == ClassIDType.MonoBehaviour:
            d = obj.read()
            if getattr(d, "m_Name", "") in ("FOT-RodinNTLGPro-DB-OnDemand", "FOT-RodinNTLGPro-EB-OnDemand"):
                return obj.serialized_type.nodes
    raise RuntimeError(f"Không tìm thấy TMP_FontAsset TypeTree trong {common_bak_path}")


def read_resource_manager_map(extract_dir: Path) -> Dict[str, List[Tuple[str, int]]]:
    """Read ResourceManager m_Container from globalgamemanagers -> {res_path: [(filename, path_id), ...]}."""
    for apk_file in sorted(extract_dir.glob("*.apk")):
        with zipfile.ZipFile(apk_file, "r") as zf:
            if "assets/bin/Data/globalgamemanagers" not in zf.namelist():
                continue
            ggm_bytes = zf.read("assets/bin/Data/globalgamemanagers")
            env = UnityPy.load(ggm_bytes)
            sf = next(iter(env.files.values()))
            externals = [e.path for e in getattr(sf, "externals", [])]
            res_map: Dict[str, List[Tuple[str, int]]] = {}
            for obj in env.objects:
                if obj.type.name == "ResourceManager":
                    tree = obj.read_typetree()
                    for item in tree.get("m_Container", []):
                        path = item["first"] if isinstance(item, dict) else item[0]
                        pptr = item["second"] if isinstance(item, dict) else item[1]
                        fid = pptr["m_FileID"]
                        pid = pptr["m_PathID"]
                        fname = "globalgamemanagers" if fid == 0 else externals[fid - 1]
                        res_map.setdefault(path, []).append((fname, pid))
                    return res_map
    raise RuntimeError("Không tìm thấy globalgamemanagers / ResourceManager trong XAPK.")


def patch_embedded_font_asset(asset_bytes: bytes, font_file_path: Path) -> bytes:
    """Replace Font.m_FontData inside a serialized Unity Font asset file."""
    font_bytes = font_file_path.read_bytes()
    env = UnityPy.load(asset_bytes)
    patched = False
    for obj in env.objects:
        if obj.type == ClassIDType.Font:
            d = obj.read()
            d.m_FontData = font_bytes
            d.save()
            patched = True
            logger.info(f"  Patched embedded Font '{d.m_Name}' ({len(font_bytes):,} bytes)")
    if not patched:
        raise RuntimeError("Không tìm thấy object Font trong asset mục tiêu.")
    sf = next(iter(env.files.values()))
    return sf.save()


def patch_tmp_asset_file(
    asset_bytes: bytes,
    font_file_path: Path,
    codepoints: Sequence[int],
    *,
    tmp_nodes,
    msdf_bin: str,
    point_size: int,
    padding: int,
    atlas_w: int,
    atlas_h: int,
    keep_existing_chars: bool = False,
) -> Tuple[bytes, dict]:
    """Rebuild Texture2D + TMP_FontAsset + internal Material in a serialized TMP font file."""
    env = UnityPy.load(asset_bytes)
    font_obj = None
    tex_obj = None
    mat_objs = []

    for obj in env.objects:
        if obj.type == ClassIDType.MonoBehaviour:
            font_obj = obj
        elif obj.type == ClassIDType.Texture2D:
            tex_obj = obj
        elif obj.type == ClassIDType.Material:
            mat_objs.append(obj)

    if not font_obj or not tex_obj:
        raise RuntimeError("Asset TMP_FontAsset thiếu MonoBehaviour hoặc Texture2D.")

    font_tt = font_obj.read_typetree(nodes=tmp_nodes)

    target_cps = set(cp for cp in codepoints if cp >= 0x20)
    if keep_existing_chars:
        for entry in font_tt.get("m_CharacterTable", []):
            cp = int(entry["m_Unicode"])
            if cp >= 0x20:
                target_cps.add(cp)
    sorted_cps = sorted(target_cps)

    built = bfb.generate_sdf_atlas(
        str(font_file_path),
        sorted_cps,
        point_size,
        padding,
        atlas_w,
        atlas_h,
        font_tt["m_FaceInfo"],
        msdf_bin,
    )

    # 1. Patch Texture2D (Alpha8, bottom-up, inline image_data)
    tex_data = tex_obj.read()
    tex_data.m_Width = built["atlas_w"]
    tex_data.m_Height = built["atlas_h"]
    tex_data.m_TextureFormat = 1  # Alpha8
    tex_data.m_MipCount = 1
    tex_data.m_CompleteImageSize = len(built["alpha8_bytes"])
    tex_data.image_data = built["alpha8_bytes"]
    if hasattr(tex_data, "m_StreamData") and tex_data.m_StreamData:
        tex_data.m_StreamData.offset = 0
        tex_data.m_StreamData.size = 0
        tex_data.m_StreamData.path = ""
    tex_data.save()

    # 2. Patch TMP_FontAsset MonoBehaviour using borrowed TypeTree nodes
    font_tt["m_FaceInfo"] = built["face_info"]
    font_tt["m_GlyphTable"] = built["glyph_table"]
    font_tt["m_CharacterTable"] = built["character_table"]
    font_tt["m_AtlasWidth"] = built["atlas_w"]
    font_tt["m_AtlasHeight"] = built["atlas_h"]
    font_tt["m_AtlasPadding"] = built["padding"]
    font_tt["m_AtlasRenderMode"] = built["render_mode"]
    font_tt["m_AtlasPopulationMode"] = 0  # Static
    font_tt["m_UsedGlyphRects"] = built["used_rects"]
    font_tt["m_FreeGlyphRects"] = built["free_rects"]
    font_tt["m_FontFeatureTable"] = {"m_GlyphPairAdjustmentRecords": []}
    font_obj.save_typetree(font_tt, nodes=tmp_nodes)

    # 3. Patch internal Material(s)
    for mat_obj in mat_objs:
        mat_tt = mat_obj.read_typetree()
        bfb.update_material_float(mat_tt, "_TextureWidth", float(built["atlas_w"]))
        bfb.update_material_float(mat_tt, "_TextureHeight", float(built["atlas_h"]))
        bfb.update_material_float(mat_tt, "_GradientScale", float(built["padding"] + 1))
        mat_obj.save_typetree(mat_tt)

    sf = next(iter(env.files.values()))
    logger.info(
        f"  Patched TMP '{font_tt['m_Name']}' "
        f"({len(built['glyph_table'])} glyphs, {atlas_w}x{atlas_h}, pt={point_size}, pad={padding})"
    )
    return sf.save(), built


def find_data_apk(extract_dir: Path, sample_hash: str) -> Path:
    """Locate the split APK containing assets/bin/Data/<sample_hash>."""
    target = f"assets/bin/Data/{sample_hash}"
    for apk_file in sorted(extract_dir.glob("*.apk")):
        with zipfile.ZipFile(apk_file, "r") as zf:
            if target in zf.namelist():
                return apk_file
    raise RuntimeError(f"Không tìm thấy {target} trong bất kỳ split APK nào.")


def patch_external_sdf_materials(
    zf: zipfile.ZipFile,
    atlas_specs: Dict[str, dict],
) -> Dict[str, bytes]:
    """Update _TextureWidth / _TextureHeight / _GradientScale on all Materials referencing SDF_Base atlases."""
    replacements: Dict[str, bytes] = {}
    target_bytes = {h.encode("ascii"): h for h in atlas_specs}

    for entry_name in zf.namelist():
        if not entry_name.startswith("assets/bin/Data/"):
            continue
        fname = Path(entry_name).name
        if fname in atlas_specs:
            continue  # Internal material already updated when rebuilding SDF_Base
        raw = zf.read(entry_name)
        if not any(tb in raw for tb in target_bytes):
            continue
        try:
            env = UnityPy.load(raw)
        except Exception:
            continue

        sf = next(iter(env.files.values()))
        fexts = [e.path for e in getattr(sf, "externals", [])]
        modified = False

        for obj in env.objects:
            if obj.type != ClassIDType.Material:
                continue
            mat_tt = obj.read_typetree()
            tex_envs = mat_tt.get("m_SavedProperties", {}).get("m_TexEnvs", [])
            ref_hash = None
            for entry in tex_envs:
                k = entry.get("first") if isinstance(entry, dict) else entry[0]
                v = entry.get("second") if isinstance(entry, dict) else entry[1]
                if k == "_MainTex" and isinstance(v, dict):
                    tex = v.get("m_Texture", {})
                    fid = tex.get("m_FileID", 0)
                    if fid > 0 and fid - 1 < len(fexts) and fexts[fid - 1] in atlas_specs:
                        ref_hash = fexts[fid - 1]
                        break
            if ref_hash:
                built = atlas_specs[ref_hash]
                bfb.update_material_float(mat_tt, "_TextureWidth", float(built["atlas_w"]))
                bfb.update_material_float(mat_tt, "_TextureHeight", float(built["atlas_h"]))
                bfb.update_material_float(mat_tt, "_GradientScale", float(built["padding"] + 1))
                obj.save_typetree(mat_tt)
                modified = True

        if modified:
            replacements[entry_name] = sf.save()

    return replacements


def patch_fonts_in_xapk(
    extract_dir: Path,
    db_font: Path,
    eb_font: Path,
    *,
    common_bak: Path,
    msdf_bin: str,
    base_codepoints: Sequence[int],
    base_point_size: int = 42,
    builtin_point_size: int = 36,
    padding: int = 5,
    atlas_size: int = 1024,
    patch_sdf_base: bool = True,
) -> Path:
    """Patch embedded Font OTFs, Builtin atlases, and SDF_Base (+ preset materials) in-place."""
    res_map = read_resource_manager_map(extract_dir)

    def get_hash(res_key: str) -> str:
        entries = res_map.get(res_key)
        if not entries:
            raise RuntimeError(f"Không tìm thấy resource '{res_key}' trong globalgamemanagers.")
        return entries[0][0]

    db_font_hash = get_hash("font/fot-rodinntlgpro-db")
    eb_font_hash = get_hash("font/fot-rodinntlgpro-eb")
    db_builtin_hash = get_hash("font/fot-rodinntlgpro-db-builtin")
    eb_builtin_hash = get_hash("font/fot-rodinntlgpro-eb-builtin")
    db_base_hash = get_hash("font/fot-rodinntlgpro-db sdf_base")
    eb_base_hash = get_hash("font/fot-rodinntlgpro-eb sdf_base")

    data_apk = find_data_apk(extract_dir, db_font_hash)
    tmp_nodes = load_tmp_fontasset_typetree(common_bak)

    replacements: Dict[str, bytes] = {}
    base_atlas_specs: Dict[str, dict] = {}

    with zipfile.ZipFile(data_apk, "r") as zf:
        # 1. Embedded OTF Font assets (powers SDF_Dynamic)
        for label, fhash, fpath in [
            ("DB", db_font_hash, db_font),
            ("EB", eb_font_hash, eb_font),
        ]:
            entry = f"assets/bin/Data/{fhash}"
            replacements[entry] = patch_embedded_font_asset(zf.read(entry), fpath)

        # 2. Builtin TMP_FontAssets (original 400 chars + ASCII + Vietnamese)
        for label, fhash, fpath in [
            ("DB-Builtin", db_builtin_hash, db_font),
            ("EB-Builtin", eb_builtin_hash, eb_font),
        ]:
            entry = f"assets/bin/Data/{fhash}"
            patched_bytes, _built = patch_tmp_asset_file(
                zf.read(entry),
                fpath,
                base_codepoints,
                tmp_nodes=tmp_nodes,
                msdf_bin=msdf_bin,
                point_size=builtin_point_size,
                padding=padding,
                atlas_w=atlas_size,
                atlas_h=atlas_size,
                keep_existing_chars=True,
            )
            replacements[entry] = patched_bytes

        # 3. SDF_Base primary TMP_FontAssets + all external preset Materials
        if patch_sdf_base:
            for label, fhash, fpath in [
                ("DB SDF_Base", db_base_hash, db_font),
                ("EB SDF_Base", eb_base_hash, eb_font),
            ]:
                entry = f"assets/bin/Data/{fhash}"
                patched_bytes, built = patch_tmp_asset_file(
                    zf.read(entry),
                    fpath,
                    base_codepoints,
                    tmp_nodes=tmp_nodes,
                    msdf_bin=msdf_bin,
                    point_size=base_point_size,
                    padding=padding,
                    atlas_w=atlas_size,
                    atlas_h=atlas_size,
                    keep_existing_chars=True,
                )
                replacements[entry] = patched_bytes
                base_atlas_specs[fhash] = built

            mat_replacements = patch_external_sdf_materials(zf, base_atlas_specs)
            logger.info(
                f"  Updated {len(mat_replacements)} external preset Materials referencing DB/EB SDF_Base."
            )
            replacements.update(mat_replacements)

    logger.info(f"  Rebuilding {data_apk.name} ({len(replacements)} modified Unity assets)...")
    zipio.patch_apk_rebuild(data_apk, replacements)
    return data_apk


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Patch font tiếng Việt/Latin trực tiếp vào file XAPK của Project Sekai (JP/EN)\n"
            "mà không cần chép file vào Android/data (không cần Shizuku/Root)."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Ví dụ:\n"
            "  # Sau khi đã gộp font bằng asset_mods/font/merge_fonts.py:\n"
            "  uv run package_mods/font_patch/patch_xapk_font.py\n"
            "  uv run package_mods/font_patch/patch_xapk_font.py --region en\n"
            "  # Kết hợp mod font + đổi tốc độ chữ 35ms vào chung 1 file XAPK:\n"
            "  uv run package_mods/font_patch/patch_xapk_font.py --speed-ms 35\n"
        ),
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=MERGED_FONT_DIR / "FOT-RodinNTLGPro-DB-OnDemand.otf",
        help="File font DB đã gộp (mặc định: asset_mods/font/output/FOT-RodinNTLGPro-DB-OnDemand.otf).",
    )
    parser.add_argument(
        "--eb",
        type=Path,
        default=MERGED_FONT_DIR / "FOT-RodinNTLGPro-EB-OnDemand.otf",
        help="File font EB đã gộp (mặc định: asset_mods/font/output/FOT-RodinNTLGPro-EB-OnDemand.otf).",
    )
    parser.add_argument(
        "--charset",
        type=Path,
        default=None,
        help="File .txt chứa bảng ký tự cho SDF_Base (mặc định: toàn bộ ASCII + 134 ký tự tiếng Việt).",
    )
    parser.add_argument(
        "--no-sdf-base",
        action="store_true",
        help="Chỉ patch OTF nhúng + Builtin atlas (bỏ qua SDF_Base; dùng nếu bạn muốn font/common ưu tiên cho ASCII).",
    )
    parser.add_argument(
        "--speed-ms",
        type=float,
        default=None,
        help="Tùy chọn: kết hợp patch luôn tốc độ chạy chữ hội thoại (ms/ký tự, VD: 35).",
    )
    parser.add_argument(
        "--auto-delay",
        type=float,
        default=None,
        help="Tùy chọn (đi kèm --speed-ms): đổi thời gian chờ Auto sang câu tiếp theo (giây, gốc: 2.0).",
    )
    parser.add_argument(
        "--point-size",
        type=int,
        default=42,
        help="Kích thước lấy mẫu SDF cho SDF_Base (mặc định: 42).",
    )
    parser.add_argument(
        "--builtin-point-size",
        type=int,
        default=36,
        help="Kích thước lấy mẫu SDF cho Builtin atlas (mặc định: 36).",
    )
    parser.add_argument(
        "--padding",
        type=int,
        default=5,
        help="Độ rộng vùng biên SDF (mặc định: 5, khớp _GradientScale=6 của game).",
    )
    parser.add_argument(
        "--msdf-bin",
        default=None,
        help="Đường dẫn thủ công tới msdf-atlas-gen.",
    )
    parser.add_argument(
        "--original",
        type=Path,
        default=ASSET_FONT_DIR / "assets" / "common.bak",
        help="File common.bak dùng để lấy TypeTree TMP_FontAsset (mặc định: asset_mods/font/assets/common.bak).",
    )
    xapk.add_common_args(parser, "package_mods/font_patch/output/<pkg>_v<ver>_font[_<ms>ms]_signed.xapk")
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    for label, p in [("DB font", args.db), ("EB font", args.eb), ("common.bak", args.original)]:
        if not p.is_file():
            sys.exit(
                f"[LỖI] Không tìm thấy {label}: {p}\n"
                "Hãy chạy `asset_mods/font/merge_fonts.py` trước hoặc truyền --db / --eb."
            )

    if args.speed_ms is not None and args.speed_ms < 0:
        sys.exit("[LỖI] --speed-ms không được âm.")
    if args.auto_delay is not None and args.auto_delay < 0:
        sys.exit("[LỖI] --auto-delay không được âm.")

    t_start = time.time()
    toolchain = xapk.prepare_toolchain()
    msdf_bin = bfb.ensure_msdf_atlas_gen(args.msdf_bin)

    # Resolve charset for SDF_Base + Builtin extra glyphs
    if args.charset:
        base_codepoints = sorted(set(ord(ch) for ch in args.charset.read_text(encoding="utf-8-sig") if ord(ch) >= 0x20))
        logger.info(f"Dùng bảng ký tự tùy chỉnh '{args.charset}': {len(base_codepoints)} ký tự")
    else:
        base_codepoints = sorted(set(ord(ch) for ch in bfb.EXTRA_DEFAULT_CHARS if ord(ch) >= 0x20))
        logger.info(f"Dùng bảng ký tự mặc định (ASCII + 134 chữ tiếng Việt): {len(base_codepoints)} ký tự")

    source = xapk.resolve_source(args)

    suffix = "font"
    if args.speed_ms is not None:
        suffix += f"_{speed_mod.format_speed_tag(args.speed_ms)}ms"
    output = args.output.resolve() if args.output else OUTPUT_DIR / f"{source.tag}_{suffix}_signed.xapk"

    def font_patcher(extract_dir: Path) -> None:
        patch_fonts_in_xapk(
            extract_dir=extract_dir,
            db_font=args.db.resolve(),
            eb_font=args.eb.resolve(),
            common_bak=args.original.resolve(),
            msdf_bin=msdf_bin,
            base_codepoints=base_codepoints,
            base_point_size=args.point_size,
            builtin_point_size=args.builtin_point_size,
            padding=args.padding,
            patch_sdf_base=not args.no_sdf_base,
        )

    patchers = [font_patcher]
    if args.speed_ms is not None:
        # Optional combined speed change patch (same patcher as package_mods/speed_change)
        patchers.append(speed_mod.make_patcher(args.speed_ms, args.auto_delay))

    xapk.build_modded_xapk(
        source,
        output,
        patchers,
        work_dir=WORK_DIR,
        toolchain=toolchain,
        sign=xapk.sign_options_from_args(args),
        keep_work=args.keep_work,
        patch_label="patch Font trực tiếp" + (" + tốc độ chạy chữ" if args.speed_ms is not None else ""),
    )

    lines = [f"DB Font   : {args.db}", f"EB Font   : {args.eb}"]
    if args.speed_ms is not None:
        lines.append(f"Speed Mod : {speed_mod.format_speed_tag(args.speed_ms)}ms/ký tự")
    xapk.print_result(
        "HOÀN TẤT MOD FONT XAPK!",
        output,
        t_start,
        lines,
        hint=xapk.INSTALL_HINT + "\n  - Không cần truy cập Android/data hay Shizuku/Root để mod font!",
    )


if __name__ == "__main__":
    main()
