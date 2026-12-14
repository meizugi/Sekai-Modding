# Sekai-Modding

Bộ công cụ mod **Project Sekai: Colorful Stage!** (hỗ trợ cả bản **JP** và **EN**): Việt hóa (font, story), đổi tốc độ chạy chữ, thử nghiệm judgement... bằng Python + `uv`. Repo này được test bằng Windows 11.

Đã kiểm chứng vẫn hoạt động trên bản cập nhật mới **7.2.0** (JP).

> **Disclaimer:** Mọi hành động can thiệp vào file game đều vi phạm Điều khoản Dịch vụ (TOS) của Sega / Colorful Palette. Hãy cân nhắc và sao lưu file gốc trước khi sử dụng.
---

## Các loại mod

| | **Mod Asset** (`asset_mods/`) | **Mod Package** (`package_mods/`) |
| :--- | :--- | :--- |
| **Can thiệp** | File asset/bundle riêng lẻ (font, story) | Trực tiếp **gói game `.xapk`** (asset bên trong hoặc code `libil2cpp.so`), rồi ký lại |
| **Cài đặt** | Chép file vào `Android/data/<package>/files/data/...` | Cài file `.xapk` bằng **SAI** / XAPK Installer |
| **Giao diện** | **GUI** (`uv run app.py`) hoặc CLI | **Chỉ CLI** |
| **Phải cài thêm** | Không | **Java** (ký APK), ~1 GB trống ổ đĩa |
| **Khi cài đặt** | Giữ nguyên game gốc | Lần đầu phải gỡ game gốc |

Người dùng phổ thông chỉ cần **Mod Asset qua GUI**. Mod Package dành cho ai muốn can thiệp sâu hơn.

### Mod Asset — `asset_mods/`

| Mod | Mô tả | Hướng dẫn |
| :--- | :--- | :--- |
| **Font** (`asset_mods/font/`) | Gộp font tiếng Việt / Latin với font gốc và đóng gói bundle `font/common` (mã hóa) để chép vào `Android/data` | [asset_mods/font/README.md](asset_mods/font/README.md) |
| **Story** (`asset_mods/story/`) | Tải bundle Main Story / Event Story, xuất `.txt` để dịch, patch ngược và mã hóa | [asset_mods/story/README.md](asset_mods/story/README.md) |
| **Gameplay Texture** (`asset_mods/gameplay_texture/`) | Mod texture nốt nhạc (`live/note/custom01`) và hiệu ứng bấm/làn (`effect_asset/live/tap_effect/0`) từ ảnh PNG ngoài hoặc preset | [asset_mods/gameplay_texture/README.md](asset_mods/gameplay_texture/README.md) |
| **Gameplay Sound Effects** (`asset_mods/gameplay_sound_effects/`) | Mod âm thanh bấm nốt (`live/tap_se/custom01`, CRIWARE ACB/HCA) từ file WAV/MP3/OGG ngoài hoặc preset | [asset_mods/gameplay_sound_effects/README.md](asset_mods/gameplay_sound_effects/README.md) |

### Mod Package — `package_mods/` (CLI)

| Mod | Mô tả | Hướng dẫn |
| :--- | :--- | :--- |
| **Tốc độ chữ** (`speed_change/`) | Đổi tốc độ chạy chữ hội thoại (gốc `60ms`), patch đủ các prefab `TalkWindow` | [package_mods/speed_change/README.md](package_mods/speed_change/README.md) |
| **Font XAPK** (`font_patch/`) | Patch font thẳng vào XAPK | [package_mods/font_patch/README.md](package_mods/font_patch/README.md) |
| **Judgement** (`judge_change/`) | *Unstable:* patch `libil2cpp.so` để hack judgement (preset `wide`, `scale`) | [package_mods/judge_change/README.md](package_mods/judge_change/README.md) |
| **Auto-AP** (`auto_ap/`) | Patch `libil2cpp.so` tự đánh All Perfect có timing jitter + spoof `TapCount`, không tốn lượt Auto-Live | [package_mods/auto_ap/README.md](package_mods/auto_ap/README.md) |
| **Critical Perfect** (`crit_perfect/`) | Thêm cấp đánh giá **Critical Perfect** có cửa sổ chặt hơn Perfect (mặc định ±16.67 ms) + tùy chọn SE riêng (`--crit-se`), giữ nguyên điểm/combo/AP | [package_mods/crit_perfect/README.md](package_mods/crit_perfect/README.md) |
| **Judge Visibility** (`judge_visibility/`) | Ẩn chữ judgement bất kỳ (`--hide`) và bật/tắt nhãn `FAST`/`LATE` độc lập theo từng cấp judgement (`--fast-late`, `--show-fast-late`, `--hide-fast-late`) | [package_mods/judge_visibility/README.md](package_mods/judge_visibility/README.md) |
| **Uncap Brightness** (`uncap_background_brightness/`) | Mở khóa giới hạn dưới của **Độ sáng nền** trong Live Settings từ 50% xuống **0%** (nền đen hoàn toàn) | [package_mods/uncap_background_brightness/README.md](package_mods/uncap_background_brightness/README.md) |

Đến [package_mods/README.md](package_mods/README.md) để tìm hiểu thêm.

### Công cụ phụ

| Công cụ | Mô tả |
| :--- | :--- |
| **Bundle Crypto** (`script/`) | Giải mã / mã hóa riêng lẻ một file bundle bất kỳ (`decrypt_bundle.py`, `encrypt_bundle.py`), kéo thả file vào script hoặc truyền đường dẫn qua CLI |

---

## Cách dùng nhanh

- **GUI (Mod Asset):** `uv run app.py` — gồm hướng dẫn cho Mod Story và Mod Font.
- **CLI:** dùng khi cần tham số nâng cao (`--match-cap-height`, `--scale`, `--y-offset`, `--weight`, `--charset`,...).

```powershell
uv run app.py                                          # Mod Asset qua giao diện
uv run asset_mods/story/story_mod.py                   # Mod Story (menu tương tác)
uv run package_mods/speed_change/speed_change.py 35    # XAPK: chữ chạy 35ms/ký tự
uv run package_mods/judge_change/judge_change.py       # XAPK: nới cửa sổ judgement (thử nghiệm)
uv run package_mods/auto_ap/auto_ap.py                 # XAPK: tự đánh Auto-AP có timing jitter
uv run package_mods/crit_perfect/crit_perfect.py                       # XAPK: thêm Critical Perfect (±16.67ms)
uv run package_mods/judge_visibility/judge_visibility.py --hide perfect,critical --show-fast-late perfect  # XAPK: ẩn chữ & chỉnh FAST/LATE theo cấp judgement
uv run package_mods/uncap_background_brightness/uncap_background_brightness.py  # XAPK: mở khóa độ sáng nền về 0%
uv run asset_mods/gameplay_texture/gameplay_texture.py --export tex    # Asset: xuất PNG mẫu nốt & hiệu ứng để chỉnh sửa
uv run asset_mods/gameplay_sound_effects/gameplay_sfx.py --export sfx  # Asset: xuất WAV mẫu âm thanh bấm nốt để chỉnh sửa
uv run python -m unittest discover -s tests -v         # Chạy bộ kiểm thử invariant & property tests
```

## Lưu ý thêm
Ở Android 11+, mặc định sẽ chặn truy cập `Android/data`, nên Mod Asset cần quyền root hoặc ZArchiver + Shizuku; **Mod Package** không cần. Những công cụ này có thể gây ảnh hưởng đến một số ứng dụng ngân hàng.

## Cài đặt

1. **Cài `uv`:**
   - Mở **Windows PowerShell**, dán lệnh sau rồi nhấn **Enter**:
     ```powershell
     powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
     ```
   - Đóng PowerShell rồi **mở lại** để máy nhận lệnh `uv`.

2. **Tải repo về máy:**
   - Bấm **Code → Download ZIP** trên GitHub rồi giải nén, hoặc dùng Git:
     ```powershell
     git clone https://github.com/dang-minh-nguyet/Sekai-Modding
     cd Sekai-Modding
     ```

3. **Bắt đầu:**
   - Mod Asset: mở giao diện `uv run app.py`, hoặc xem [asset_mods/font/README.md](asset_mods/font/README.md) và [asset_mods/story/README.md](asset_mods/story/README.md).
   - Mod Package: cài **Java** (xem [package_mods/README.md](package_mods/README.md)) rồi chạy mod bạn cần.

## Cách truy cập `Android/data/`
Khuyến nghị sử dụng ZArchiver và Shizuku, xem hướng dẫn ở nguồn khác.