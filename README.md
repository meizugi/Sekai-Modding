# Sekai-Modding

Bộ script Python (`uv`) để mod **Project Sekai: Colorful Stage!** (JP và EN): Việt hóa font/story, mod texture & SE bấm nốt, đổi tốc độ chữ, tùy chỉnh judgement, Auto-AP và mở khóa độ sáng nền. Phát triển và test trên Windows 11.

Toàn bộ mod (bao gồm tất cả các package mod trong `package_mods/`) đã được kiểm chứng hoạt động trên bản JP **7.2.0**.

> **Lưu ý:** Can thiệp file game vi phạm TOS của Sega / Colorful Palette. Luôn lưu Transfer ID và sao lưu file gốc trước khi dùng.

## Cài đặt

1. Cài `uv` trong Windows PowerShell:
   ```powershell
   powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
   ```
   Đóng rồi mở lại PowerShell để nhận lệnh `uv`.
2. Tải repo:
   ```powershell
   git clone https://github.com/meizugi/Sekai-Modding
   cd Sekai-Modding
   ```
3. Nếu dùng **Package Mod** (`package_mods/`), cài thêm Java (JRE/JDK 8+) để ký APK:
   ```powershell
   winget install EclipseAdoptium.Temurin.21.JRE
   ```

## Chọn loại mod

| | Asset Mod (`asset_mods/`) | Package Mod (`package_mods/`) |
| :--- | :--- | :--- |
| Cách hoạt động | Patch từng AssetBundle lẻ (font, story, texture, SE) | Patch trực tiếp `.xapk` (`libil2cpp.so` hoặc asset bên trong) rồi ký lại |
| Cách cài | Chép đè vào `Android/data/<package>/files/data/...` | Cài `.xapk` qua SAI / XAPK Installer (hoặc `adb install-multiple`) |
| Giao diện | GUI (`uv run app.py`) hoặc CLI | Chỉ CLI |
| Yêu cầu | Shizuku + ZArchiver hoặc Root (Android 11+) | Java, ~1 GB trống ổ đĩa; lần đầu chuyển từ bản gốc cần gỡ bản gốc |

## Asset Mods (`asset_mods/`)

| Thư mục | Chức năng | Tài liệu |
| :--- | :--- | :--- |
| `asset_mods/font/` | Gộp font tiếng Việt/Latin và đóng gói bundle `font/common` | [README](asset_mods/font/README.md) |
| `asset_mods/story/` | Tải Main Story / Event Story, xuất `.txt` dịch rồi đóng gói lại | [README](asset_mods/story/README.md) |
| `asset_mods/gameplay_texture/` | Đổi texture nốt nhạc (`live/note/customXX`) và hiệu ứng bấm/làn (`effect_asset/live/tap_effect/X`) | [README](asset_mods/gameplay_texture/README.md) |
| `asset_mods/gameplay_sound_effects/` | Đổi hoặc chồng lớp âm thanh bấm nốt (`live/tap_se/customXX`, CRIWARE ACB/HCA v3.0) | [README](asset_mods/gameplay_sound_effects/README.md) |

## Package Mods (`package_mods/`)

Tất cả các package mod đều hỗ trợ ghép chồng lên nhau qua `--input <file_đã_patch.xapk>`. Xem hướng dẫn chung tại [package_mods/README.md](package_mods/README.md).

| Thư mục | Chức năng | Tài liệu |
| :--- | :--- | :--- |
| `package_mods/speed_change/` | Đổi tốc độ chạy chữ hội thoại (gốc `60 ms/ký tự`) trong các prefab `TalkWindow` | [README](package_mods/speed_change/README.md) |
| `package_mods/font_patch/` | Patch font thẳng vào `.xapk` (có thể gộp tốc độ chữ) | [README](package_mods/font_patch/README.md) |
| `package_mods/judge_change/` | Nới hoặc nhân tỷ lệ cửa sổ judgement trong `libil2cpp.so` (`wide`, `scale`) | [README](package_mods/judge_change/README.md) |
| `package_mods/auto_ap/` | Tự đánh All Perfect có timing jitter và spoof `TapCount`, không tốn lượt Auto-Live | [README](package_mods/auto_ap/README.md) |
| `package_mods/crit_perfect/` | Kích hoạt tầng `NoteResult.JustPerfect` (Critical Perfect, mặc định ±16.67 ms) + tùy chọn SE riêng (`--crit-se`) | [README](package_mods/crit_perfect/README.md) |
| `package_mods/judge_visibility/` | Ẩn chữ judgement bất kỳ (`--hide`) và bật/tắt `FAST`/`LATE` độc lập cho từng cấp judgement | [README](package_mods/judge_visibility/README.md) |
| `package_mods/uncap_background_brightness/` | Mở khóa giới hạn dưới của độ sáng nền trong Live Settings từ 50% xuống 0% | [README](package_mods/uncap_background_brightness/README.md) |

## Lệnh chạy nhanh

```powershell
# Asset mods
uv run app.py                                                            # GUI cho Mod Story & Mod Font
uv run asset_mods/story/story_mod.py                                     # Mod Story (CLI tương tác)
uv run asset_mods/gameplay_texture/gameplay_texture.py --export my_tex   # Xuất PNG mẫu nốt & hiệu ứng
uv run asset_mods/gameplay_sound_effects/gameplay_sfx.py --export my_se  # Xuất WAV mẫu SE bấm nốt

# Package mods (CLI)
uv run package_mods/speed_change/speed_change.py 35
uv run package_mods/judge_change/judge_change.py
uv run package_mods/auto_ap/auto_ap.py
uv run package_mods/crit_perfect/crit_perfect.py
uv run package_mods/judge_visibility/judge_visibility.py --hide perfect,critical --show-fast-late perfect
uv run package_mods/uncap_background_brightness/uncap_background_brightness.py

# Kiểm thử unit / property tests
uv run python -m unittest discover -s tests -v
```

## Công cụ phụ (`script/`)

`script/decrypt_bundle.py` và `script/encrypt_bundle.py` dùng để giải mã / mã hóa lẻ một file Unity AssetBundle bất kỳ của game (truyền đường dẫn qua CLI hoặc kéo thả file vào script).
