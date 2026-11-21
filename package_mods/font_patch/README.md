# Font XAPK (font_patch) — Mod Package

Patch font tiếng Việt / Latin **thẳng vào file `.xapk`** của Project Sekai (**JP** và **EN**) và ký sẵn, **không cần** `Android/data` / Shizuku / Root (Android 11+). Đây là một [mod package](../README.md): cần **Java**, cài bằng **SAI**.

> Đây là "Cách 2" của mod font. "Cách 1" (chép bundle `font/common` vào `Android/data`, giữ nguyên game gốc) là **mod asset**: xem [asset_mods/font/README.md](../../asset_mods/font/README.md), nơi cũng có hướng dẫn **chọn font và gộp** (`merge_fonts.py`) bạn phải làm trước.

---

## Trước khi chạy

1. Chọn font và gộp glyph tiếng Việt vào 2 font gốc (DB/EB) theo [Bước 1–2 của mod font](../../asset_mods/font/README.md). Kết quả mặc định nằm ở:
   - `asset_mods/font/output/FOT-RodinNTLGPro-DB-OnDemand.otf`
   - `asset_mods/font/output/FOT-RodinNTLGPro-EB-OnDemand.otf`
2. Đã cài `uv` và **Java** — xem [package_mods/README.md](../README.md#yêu-cầu).
3. Lần đầu chạy trên Windows, tool tự tải `msdf-atlas-gen` về `asset_mods/font/tools/`.

## Cách dùng

```powershell
# Patch font trực tiếp vào XAPK bản JP (dùng chung cache XAPK với các mod package khác)
uv run package_mods/font_patch/patch_xapk_font.py

# Bản EN
uv run package_mods/font_patch/patch_xapk_font.py --region en

# Kết hợp Mod Font + Đổi tốc độ chạy chữ (35ms) vào chung 1 file XAPK duy nhất!
uv run package_mods/font_patch/patch_xapk_font.py --speed-ms 35

# Dùng file .xapk đã tải sẵn trên máy
uv run package_mods/font_patch/patch_xapk_font.py --input "D:\Downloads\com.sega.pjsekai.xapk"
```

Script tự động patch đủ 3 tầng font trong `UnityDataAssetPack.apk`:

1. Hai file OTF nhúng `font/fot-rodinntlgpro-db` & `eb` (cho `SDF_Dynamic`).
2. Hai atlas khởi động/Title `font/fot-rodinntlgpro-db-builtin` & `eb-builtin` (`1024×1024`).
3. Hai atlas chính `font/fot-rodinntlgpro-db sdf_base` & `eb sdf_base` (`1024×1024`, đầy đủ ASCII + 134 ký tự tiếng Việt) cùng toàn bộ ~36 preset Material (`sdf_base_scenario`, `sdf_base_outline_*`, `sdf_base gacha`, độ khó bài hát...) — chữ Nhật vẫn fallback mượt về `font/common` & `SDF_Dynamic`.

File kết quả: `package_mods/font_patch/output/<package>_v<phiên bản>_font[_<ms>ms]_signed.xapk` → cài bằng **SAI** hoặc **XAPK Installer** (cùng debug keystore với các mod package khác nên cài đè qua lại thoải mái). Xem [cách cài lên Android](../README.md#cài-lên-android).

---

## Tham số

Các tùy chọn chung (`--region`, `--input`, `--output`, `--refresh`, `--keep-work`, keystore riêng) xem ở [package_mods/README.md](../README.md#cách-chạy-chung). Riêng mod font:

| Tham số | Mặc định | Công dụng |
| :--- | :--- | :--- |
| `--db` / `--eb` | `asset_mods/font/output/FOT-RodinNTLGPro-*-OnDemand.otf` | Đường dẫn 2 file font đã gộp |
| `--original` | `asset_mods/font/assets/common.bak` | File `common.bak` dùng để lấy TypeTree `TMP_FontAsset` |
| `--charset` | ASCII + 134 ký tự tiếng Việt | File `.txt` chứa bảng ký tự cho `SDF_Base` |
| `--no-sdf-base` | Tắt | Chỉ patch OTF nhúng + Builtin atlas (bỏ qua `SDF_Base`) |
| `--speed-ms` | Không bật | Gộp chung mod tốc độ chạy chữ (ms/ký tự, VD: `35`) |
| `--auto-delay` | Không bật | Đi kèm `--speed-ms`: đổi thời gian chờ Auto (giây, gốc `2.0`) |
| `--point-size` / `--builtin-point-size` | `42` / `36` | Kích thước lấy mẫu SDF cho `SDF_Base` và `Builtin` (`1024×1024`) |
| `--padding` | `5` | Độ rộng vùng biên SDF |
| `--msdf-bin` | Tự tìm / tự tải trên Windows | Trỏ thủ công tới `msdf-atlas-gen` (macOS/Linux) |
