# Speed Change (`package_mods/speed_change/`)

Đổi tốc độ chạy chữ hội thoại trong các prefab `TalkWindow` của XAPK (JP và EN). Mặc định của game là `60 ms/ký tự`, số càng nhỏ chữ chạy càng nhanh (VD: `45` khoảng 1.3x, `35` khoảng 1.7x, `30` là 2x, `20` là 3x). Yêu cầu và tham số chung xem tại [package_mods/README.md](../README.md).

## Cách dùng

```powershell
# JP: 35 ms/ký tự
uv run package_mods/speed_change/speed_change.py 35

# EN: 30 ms/ký tự
uv run package_mods/speed_change/speed_change.py 30 --region en

# Chỉnh thêm thời gian chờ sang câu ở chế độ Auto (giây, mặc định gốc 2.0)
uv run package_mods/speed_change/speed_change.py 35 --auto-delay 1.0

# Dùng XAPK có sẵn hoặc tải lại bản mới nhất
uv run package_mods/speed_change/speed_change.py 35 --input "D:\com.sega.pjsekai.xapk"
uv run package_mods/speed_change/speed_change.py 35 --refresh
```

- File xuất ra: `package_mods/speed_change/output/<pkg>_v<ver>_<ms>ms_signed.xapk`.
- Nếu muốn gộp chung với mod font, chạy trực tiếp `package_mods/font_patch/patch_xapk_font.py --speed-ms 35`.

Chi tiết mã nguồn xem trong [speed_change.py](speed_change.py).
