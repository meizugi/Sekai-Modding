# Sekai-Modding

Bộ công cụ mod **Project Sekai: Colorful Stage!** (hỗ trợ cả bản **JP** và **EN**): Việt hóa (font, story), đổi tốc độ chạy chữ, thử nghiệm judgement... bằng Python + `uv`, không cần Unity Editor.

> **Disclaimer:** Mọi hành động can thiệp vào file game đều vi phạm Điều khoản Dịch vụ (TOS) của Sega / Colorful Palette. Hãy cân nhắc và sao lưu file gốc trước khi sử dụng.
---

## Hai loại mod

Các mod được chia theo **thứ bị sửa** và **cách cài**:

| | **Mod Asset** (`asset_mods/`) | **Mod Package** (`package_mods/`) |
| :--- | :--- | :--- |
| **Sửa gì** | File asset/bundle riêng lẻ (font, story) | Trực tiếp **gói game `.xapk`** (asset bên trong hoặc code `libil2cpp.so`), rồi ký lại |
| **Cài đặt** | Chép file vào `Android/data/<package>/files/data/...` | Cài file `.xapk` bằng **SAI** / XAPK Installer, không cần quyền `Android/data` |
| **Giao diện** | **GUI** (`uv run app.py`) hoặc CLI | **Chỉ CLI** |
| **Cần thêm** | Không | **Java** (ký APK), ~1 GB trống ổ đĩa |
| **Khi cài** | Giữ nguyên game gốc | Lần đầu phải gỡ game gốc (khác chữ ký), các lần sau cài đè |

Người dùng phổ thông chỉ cần **Mod Asset qua GUI**. Mod Package dành cho ai muốn can thiệp sâu hơn (hoặc không có quyền vào `Android/data`).

### Mod Asset — `asset_mods/`

| Mod | Mô tả | Hướng dẫn |
| :--- | :--- | :--- |
| **Font** (`asset_mods/font/`) | Gộp font tiếng Việt / Latin với font gốc và đóng gói bundle `font/common` (mã hóa) để chép vào `Android/data` | [asset_mods/font/README.md](asset_mods/font/README.md) |
| **Story** (`asset_mods/story/`) | Tải bundle Main Story / Event Story, xuất `.txt` để dịch, patch ngược và mã hóa | [asset_mods/story/README.md](asset_mods/story/README.md) |

### Mod Package — `package_mods/` (CLI)

| Mod | Mô tả | Hướng dẫn |
| :--- | :--- | :--- |
| **Tốc độ chữ** (`speed_change/`) | Đổi tốc độ chạy chữ hội thoại (gốc `60ms`), patch đủ các prefab `TalkWindow` | [package_mods/speed_change/README.md](package_mods/speed_change/README.md) |
| **Font XAPK** (`font_patch/`) | Patch font thẳng vào XAPK, không cần `Android/data` / Shizuku / Root (có thể gộp luôn tốc độ chữ) | [package_mods/font_patch/README.md](package_mods/font_patch/README.md) |
| **Judgement** (`judge_change/`) | *Thử nghiệm:* patch `libil2cpp.so` để đổi cửa sổ judgement (preset `wide`, `scale`) | [package_mods/judge_change/README.md](package_mods/judge_change/README.md) |

Cách hoạt động chung, tùy chọn dùng chung và cách viết thêm một mod package mới: [package_mods/README.md](package_mods/README.md).

### Công cụ phụ

| Công cụ | Mô tả |
| :--- | :--- |
| **Bundle Crypto** (`script/`) | Giải mã / mã hóa riêng lẻ một file bundle bất kỳ (`decrypt_bundle.py`, `encrypt_bundle.py`), kéo thả file vào script hoặc truyền đường dẫn qua CLI |

---

## Cách dùng nhanh

- **GUI (Mod Asset):** `uv run app.py` — gồm hướng dẫn cho Mod Story và Mod Font.
- **CLI:** dùng khi cần tham số nâng cao (`--match-cap-height`, `--scale`, `--y-offset`, `--weight`, `--charset`, giải mã/mã hóa bundle riêng, mọi Mod Package...).

```powershell
uv run app.py                                          # Mod Asset qua giao diện
uv run asset_mods/story/story_mod.py                   # Mod Story (menu tương tác)
uv run package_mods/speed_change/speed_change.py 35    # XAPK: chữ chạy 35ms/ký tự
uv run package_mods/judge_change/judge_change.py       # XAPK: nới cửa sổ judgement (thử nghiệm)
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
