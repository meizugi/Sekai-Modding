# Speed Change — Mod Package

Đổi tốc độ chạy chữ hội thoại trong XAPK (**JP** và **EN**). Mặc định của game là `60` ms/ký tự — số càng nhỏ chạy càng nhanh (VD: `45` ≈ 1.3x, `35` ≈ 1.7x, `30` = 2x, `20` = 3x).

Yêu cầu và tham số chung xem [package_mods/README.md](../README.md).

## Cách dùng

```powershell
# JP: 35 ms/ký tự
uv run package_mods/speed_change/speed_change.py 35

# EN: 30 ms/ký tự
uv run package_mods/speed_change/speed_change.py 30 --region en

# Chỉnh thêm thời gian chờ sang câu ở chế độ Auto (giây, gốc 2.0)
uv run package_mods/speed_change/speed_change.py 35 --auto-delay 1.0

# Dùng XAPK có sẵn / tải lại bản mới nhất
uv run package_mods/speed_change/speed_change.py 35 --input "D:\com.sega.pjsekai.xapk"
uv run package_mods/speed_change/speed_change.py 35 --refresh
```

- File xuất ra: `package_mods/speed_change/output/<package>_v<phiên bản>_<số>ms_signed.xapk` → cài bằng SAI.
- Muốn gộp chung với mod font: dùng `package_mods/font_patch/patch_xapk_font.py --speed-ms 35`.

## Chi tiết kỹ thuật

Xem trực tiếp [`speed_change.py`](speed_change.py).
