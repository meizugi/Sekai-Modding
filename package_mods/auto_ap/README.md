# Auto-AP — Mod Package

Patch `libil2cpp.so` (arm64-v8a) để tự động đánh **All Perfect (AP)** có timing jitter trong cửa sổ Perfect và spoof `TapCount` ngay khi vào bài hát thường (không tiêu lượt Auto-Live). Tự phân giải metadata / offset từ `global-metadata.dat` của từng bản game.

Yêu cầu và tham số chung (`--region`, `--input`, `--output`, `--refresh`, `--keystore`...) xem [package_mods/README.md](../README.md).

## Cách dùng

```powershell
# Mặc định: jitter 20 ms, tự tải hoặc dùng cache XAPK JP
uv run package_mods/auto_ap/auto_ap.py

# Chỉnh biên độ jitter (0..32 ms)
uv run package_mods/auto_ap/auto_ap.py --jitter-ms 12
uv run package_mods/auto_ap/auto_ap.py --jitter-ms 0

# Dùng file .xapk có sẵn
uv run package_mods/auto_ap/auto_ap.py --input "D:\com.sega.pjsekai.xapk"
```

- `--jitter-ms` (`0..32`, mặc định `20`): biên độ lead tam giác `0..ms` (luôn nằm trong cửa sổ Perfect `±41.7 ms`).
- File xuất ra: `package_mods/auto_ap/output/<package>_v<phiên bản>_auto_ap_j<jitter>ms_signed.xapk` → cài bằng SAI (trên giả lập LDPlayer nếu `adb install-multiple` lỗi ghi file lớn, giải nén 3 APK rồi đẩy vào `/data/local/tmp/` và cài bằng `pm install-create` / `pm install-write` / `pm install-commit`).

## Chi tiết kỹ thuật

Xem trực tiếp [`auto_ap.py`](auto_ap.py) và [`pkgcore/il2cpp.py`](../pkgcore/il2cpp.py).
