# Font Patch (`package_mods/font_patch/`)

Patch font tiếng Việt/Latin trực tiếp vào file `.xapk` (JP và EN), không cần truy cập `Android/data`. Yêu cầu và tham số chung xem tại [package_mods/README.md](../README.md).

## Chuẩn bị

Tạo sẵn 2 file font đã gộp glyph theo Bước 1 và Bước 2 của [asset_mods/font/README.md](../../asset_mods/font/README.md):

- `asset_mods/font/output/FOT-RodinNTLGPro-DB-OnDemand.otf`
- `asset_mods/font/output/FOT-RodinNTLGPro-EB-OnDemand.otf`

Trên Windows, `msdf-atlas-gen` tự tải về `asset_mods/font/tools/` ở lần chạy đầu.

## Cách dùng

```powershell
# Patch font vào XAPK JP
uv run package_mods/font_patch/patch_xapk_font.py

# Bản EN
uv run package_mods/font_patch/patch_xapk_font.py --region en

# Gộp chung mod font + tốc độ chạy chữ 35 ms
uv run package_mods/font_patch/patch_xapk_font.py --speed-ms 35

# Dùng file .xapk có sẵn
uv run package_mods/font_patch/patch_xapk_font.py --input "D:\com.sega.pjsekai.xapk"
```

### Tham số riêng

| Tham số | Tác dụng |
| :--- | :--- |
| `--db` / `--eb` | Đường dẫn 2 file `.otf` đã gộp |
| `--original` | File `common.bak` (mặc định `asset_mods/font/assets/common.bak`) |
| `--charset` | File bảng ký tự `.txt` cho `SDF_Base` |
| `--no-sdf-base` | Bỏ qua `SDF_Base`, chỉ patch OTF nhúng + Builtin |
| `--speed-ms`, `--auto-delay` | Gộp chung mod tốc độ chữ |
| `--point-size`, `--builtin-point-size`, `--padding` | Tham số sinh atlas SDF |
| `--msdf-bin` | Đường dẫn thủ công tới `msdf-atlas-gen` |

File xuất ra: `package_mods/font_patch/output/<pkg>_v<ver>_font[_<ms>ms]_signed.xapk`.

Chi tiết mã nguồn xem trong [patch_xapk_font.py](patch_xapk_font.py).
