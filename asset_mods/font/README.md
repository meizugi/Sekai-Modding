# Mod Font (`asset_mods/font/`)

Gộp glyph tiếng Việt/Latin vào 2 font gốc của Project Sekai (JP và EN) rồi sinh SDF atlas và đóng gói thành bundle `font/common` để chép vào `Android/data`. Nếu không truy cập được `Android/data`, làm xong Bước 1 và Bước 2 rồi chuyển sang [package_mods/font_patch](../../package_mods/font_patch/README.md) để patch thẳng vào `.xapk`.

Muốn thao tác qua giao diện, chạy `uv run app.py` rồi mở tab **MOD FONT**.

## Cấu trúc thư mục

- `assets/`: file gốc của game (`FOT-RodinNTLG Pro DB/EB.otf`, `common.bak`, `characters.txt`)
- `merge_fonts.py`: gộp glyph Latin/tiếng Việt vào font gốc
- `build_font_bundle.py`: sinh SDF atlas bằng `msdf-atlas-gen` và đóng gói + mã hóa `font/common`
- `output/`: chứa font đã gộp và bundle đầu ra
- `tools/`: nơi lưu `msdf-atlas-gen.exe` (tự tải trên Windows)

## Bước 1: Chọn font

Chuẩn bị font hỗ trợ tiếng Việt (`.ttf`, `.otf`, hoặc `.ttc`/`.otc`). Game dùng 2 độ đậm:

- **DB** (SemiBold / Medium): dùng cho phần lớn text trong game và lời thoại story.
- **EB** (Bold / ExtraBold): dùng cho tên nhân vật, tiêu đề, thông báo.

Có thể dùng 2 file riêng hoặc 1 file duy nhất (nếu là Variable Font, script tự trích độ đậm `600` cho DB và `800` cho EB).

## Bước 2: Gộp glyph vào 2 font gốc

Chạy trong PowerShell tại thư mục gốc repo (thay đường dẫn font của bạn):

```powershell
uv run asset_mods/font/merge_fonts.py "asset_mods/font/assets/FOT-RodinNTLG Pro DB.otf" "MyFont-SemiBold.ttf" "asset_mods/font/output/FOT-RodinNTLGPro-DB-OnDemand.otf" --verify
uv run asset_mods/font/merge_fonts.py "asset_mods/font/assets/FOT-RodinNTLG Pro EB.otf" "MyFont-Bold.ttf" "asset_mods/font/output/FOT-RodinNTLGPro-EB-OnDemand.otf" --verify
```

Một số cờ hay dùng khi gộp:

- `--match-cap-height`: tự scale chiều cao chữ hoa khớp với font Nhật gốc (hữu ích nếu font Latin bị nhỏ hơn).
- `--weight 600` / `--axes "wght=700,wdth=90"`: chỉnh trục của Variable Font thủ công.
- `--font-index 0`: chọn mặt font bên trong file `.ttc`/`.otc`.

## Bước 3: Đóng gói bundle `font/common`

```powershell
uv run asset_mods/font/build_font_bundle.py
```

Lần chạy đầu trên Windows sẽ tự tải `msdf-atlas-gen` vào `asset_mods/font/tools/`. Sau khoảng 15..20 giây, file bundle đã mã hóa sẽ nằm tại `asset_mods/font/output/common`.

### Cài lên Android

1. Đổi tên `asset_mods/font/output/common` thành `4ad9182d51b21d790af3f73d72ddc193` (không đuôi mở rộng; nếu build qua GUI `app.py` thì file đã đổi tên sẵn tại `asset_mods/font/output/47a2/4ad9182d51b21d790af3f73d72ddc193`).
2. Sao lưu file gốc rồi chép đè vào:
   - JP: `Android/data/com.sega.pjsekai/files/data/47a2/`
   - EN: `Android/data/com.sega.ColorfulStage.en/files/data/47a2/`

## Tham số nâng cao

### `merge_fonts.py`

| Tham số | Tác dụng |
| :--- | :--- |
| `--verify` | Kiểm tra file `.otf` sau khi gộp |
| `--match-cap-height` | Scale chữ hoa khớp font Nhật gốc |
| `--scale 1.05` | Phóng to/thu nhỏ thêm theo tỷ lệ |
| `--y-offset 20` | Dịch vị trí theo trục dọc |
| `--weight 700` | Chọn độ đậm (`wght`) cho Variable Font |
| `--axes "wght=700,wdth=90"` | Chỉnh nhiều trục Variable Font cùng lúc |
| `--font-index 0` | Chọn index font con trong `.ttc`/`.otc` |

### `build_font_bundle.py`

| Tham số | Mặc định | Tác dụng |
| :--- | :--- | :--- |
| `--db` / `--eb` | `asset_mods/font/output/FOT-RodinNTLGPro-*-OnDemand.otf` | Đường dẫn 2 file `.otf` đã gộp |
| `--original` | `asset_mods/font/assets/common.bak` | Bundle gốc làm nền |
| `--output`, `-o` | `asset_mods/font/output/common` | Đường dẫn bundle mã hóa xuất ra |
| `--point-size` | `42` | Kích thước lấy mẫu SDF (gốc `35`) |
| `--padding` | `5` | Biên SDF |
| `--charset` | `asset_mods/font/assets/characters.txt` (2,640 ký tự) | Bảng ký tự đưa vào SDF atlas |
| `--msdf-bin` | Tự tìm / tự tải (Windows) | Đường dẫn thủ công tới `msdf-atlas-gen` (macOS/Linux) |
