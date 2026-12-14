# Package Mods (`package_mods/`)

Các script patch trực tiếp file `.xapk` (`libil2cpp.so` hoặc Unity asset bên trong) rồi zipalign và ký lại bằng `uber-apk-signer`. Chỉ chạy qua CLI, không cần truy cập `Android/data` hay Root.

Tất cả các package mod bên dưới đã được kiểm chứng hoạt động trên bản JP **7.2.0** (`versionCode 300133`).

| Mod | Mô tả | Tài liệu |
| :--- | :--- | :--- |
| `speed_change/` | Đổi tốc độ chạy chữ hội thoại (`TalkWindow`) | [README](speed_change/README.md) |
| `font_patch/` | Nhúng font tiếng Việt/Latin thẳng vào `.xapk` | [README](font_patch/README.md) |
| `judge_change/` | Đổi cửa sổ judgement (`wide` / `scale`) trong `libil2cpp.so` | [README](judge_change/README.md) |
| `auto_ap/` | Tự đánh All Perfect có timing jitter + spoof `TapCount` | [README](auto_ap/README.md) |
| `crit_perfect/` | Kích hoạt tầng `JustPerfect` (Critical Perfect), tùy chọn vẽ `JudgeAtlas` và SE riêng (`--crit-se`) | [README](crit_perfect/README.md) |
| `judge_visibility/` | Ẩn chữ judgement bất kỳ và cấu hình bitmask `FAST`/`LATE` cho từng cấp judgement | [README](judge_visibility/README.md) |
| `uncap_background_brightness/` | Mở khóa thanh Độ sáng nền trong Live Settings từ 50% xuống 0% | [README](uncap_background_brightness/README.md) |

## Yêu cầu

1. Đã cài `uv` (xem [README gốc](../README.md)).
2. Java (JRE/JDK 8+) để ký APK:
   ```powershell
   winget install EclipseAdoptium.Temurin.21.JRE
   ```
3. Khoảng 1 GB trống ổ đĩa cho bước giải nén và đóng gói `.xapk`.

## Tham số chung

Mọi script trong `package_mods/` dùng chung bộ tham số từ `pkgcore/xapk.py`:

| Tham số | Tác dụng |
| :--- | :--- |
| `--region jp\|en` | Server game (mặc định `jp`) |
| `--input FILE.xapk` | Patch trên file `.xapk` có sẵn thay vì tự tải từ APKPure |
| `--output`, `-o FILE.xapk` | Đường dẫn file `.xapk` xuất ra |
| `--refresh` | Tải lại bản `.xapk` mới nhất về `package_mods/cache/` |
| `--keep-work` | Giữ lại thư mục tạm `work/` sau khi chạy |
| `--keystore`, `--ks-alias`, `--ks-pass`, `--ks-key-pass` | Ký bằng keystore riêng thay cho `~/.android/debug.keystore` |

- File tải về được cache chung trong `package_mods/cache/`; `uber-apk-signer` tự tải vào `package_mods/tools/`.
- File kết quả nằm ở `package_mods/<mod>/output/<pkg>_v<ver>_<tag>_signed.xapk`.

## Ghép nhiều package mod cùng lúc

Các mod chỉnh những hàm độc lập trong `libil2cpp.so` (hoặc nhận diện được patch của nhau), nên có thể chạy nối tiếp bằng `--input`:

```powershell
# Ví dụ: Critical Perfect (±16.67 ms, giữ JudgeAtlas gốc, bật SE riêng) + ẩn chữ Perfect/Critical + nền 0%
uv run package_mods/crit_perfect/crit_perfect.py --style none --crit-se --no-fast-late-perfect -o step1.xapk
uv run package_mods/judge_visibility/judge_visibility.py --hide perfect,critical --show-fast-late perfect --input step1.xapk -o step2.xapk
uv run package_mods/uncap_background_brightness/uncap_background_brightness.py --min 0 --input step2.xapk -o final_signed.xapk
```

## Cài lên Android

1. Chép file `.xapk` vào máy và cài bằng **SAI (Split APKs Installer)** hoặc XAPK Installer. Nếu cắm cáp USB, có thể giải nén 3 file `.apk` trong `.xapk` rồi chạy:
   ```powershell
   adb install-multiple -r com.sega.pjsekai.apk config.arm64_v8a.apk UnityDataAssetPack.apk
   ```
2. **Lần đầu chuyển từ bản gốc (CH Play/QooApp):** lưu Transfer ID rồi gỡ bản gốc trước vì khác chữ ký.
3. **Các lần sau:** mọi bản mod build trên cùng máy dùng chung `~/.android/debug.keystore`, nên cài đè trực tiếp không mất dữ liệu.

> **Hạn chế khi ký lại APK:** Google Play Games, thanh toán Google Play và Play Integrity sẽ không hoạt động. Luôn dùng Transfer ID để sao lưu tài khoản.

## Cấu trúc nội bộ (`pkgcore/`)

- `pkgcore/xapk.py`: tải XAPK, giải nén, gọi patcher, zipalign + ký APK và đóng gói lại.
- `pkgcore/zipio.py`: ghi lại entry trong APK (hỗ trợ patch tại chỗ cho entry `ZIP_STORED` cùng kích thước như `libil2cpp.so`).
- `pkgcore/binpatch.py`: áp dụng patch theo chữ ký byte kèm kiểm tra trùng lặp và idempotency.
- `pkgcore/il2cpp.py`: phân tích ELF64 arm64, tự giải mã `global-metadata.dat` và tra cứu địa chỉ hàm theo tên C#.
