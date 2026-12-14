# Mod Package — `package_mods/`

Các mod **patch trực tiếp file `.xapk`** rồi zipalign + ký lại (**chỉ CLI**). Cài bằng **SAI (Split APKs Installer)** hoặc XAPK Installer, không cần `Android/data`, Shizuku hay Root.

| Mod | Mô tả | Hướng dẫn |
| :--- | :--- | :--- |
| `speed_change/` | Tốc độ chạy chữ hội thoại (`TalkWindow`) | [speed_change/README.md](speed_change/README.md) |
| `font_patch/` | Font tiếng Việt / Latin (+ tuỳ chọn gộp tốc độ chữ) | [font_patch/README.md](font_patch/README.md) |
| `judge_change/` | Cửa sổ judgement trong `libil2cpp.so` *(thử nghiệm)* | [judge_change/README.md](judge_change/README.md) |
| `auto_ap/` | Tự đánh All Perfect có timing jitter + spoof `TapCount` trong `libil2cpp.so` | [auto_ap/README.md](auto_ap/README.md) |
| `crit_perfect/` | Thêm tầng đánh giá **Critical Perfect** (`JustPerfect`, tùy chọn `JudgeAtlas` và `--crit-se`) | [crit_perfect/README.md](crit_perfect/README.md) |
| `judge_visibility/` | Ẩn chữ judgement bất kỳ (`--hide`) và bật/tắt `FAST`/`LATE` cho từng cấp judgement (`--fast-late` / `--show-fast-late` / `--hide-fast-late`) | [judge_visibility/README.md](judge_visibility/README.md) |
| `uncap_background_brightness/` | Mở khóa độ sáng nền trong Live Settings từ 50% xuống **0%** | [uncap_background_brightness/README.md](uncap_background_brightness/README.md) |

> Mod Asset (font bundle, story, có GUI) nằm ở [`asset_mods/`](../asset_mods/).

## Yêu cầu

1. Đã cài `uv` (xem [README gốc](../README.md)).
2. **Java (JRE/JDK 8+)** để ký APK bằng `uber-apk-signer`:
   ```powershell
   winget install EclipseAdoptium.Temurin.21.JRE
   ```
3. ~1 GB trống ổ đĩa.

## Cách chạy chung

Mọi mod dùng chung bộ tham số CLI sau:

| Tham số | Công dụng |
| :--- | :--- |
| `--region jp\|en` | Server game (mặc định `jp`) |
| `--input FILE.xapk` | Dùng file `.xapk` có sẵn thay vì tự tải từ APKPure |
| `--output`, `-o FILE.xapk` | Đường dẫn file xuất ra |
| `--refresh` | Tải lại XAPK mới nhất khi game cập nhật |
| `--keep-work` | Giữ thư mục tạm `work/` |
| `--keystore`, `--ks-alias`, `--ks-pass`, `--ks-key-pass` | Ký bằng keystore riêng thay cho debug keystore |

- XAPK tải về được cache chung tại `package_mods/cache/`; `uber-apk-signer` tự tải vào `package_mods/tools/`.
- File kết quả nằm ở `package_mods/<mod>/output/<package>_v<phiên bản>_<mod>_signed.xapk` và ký chung bằng `~/.android/debug.keystore`, nên các bản mod build trên cùng máy có thể cài đè lên nhau.

## Cài lên Android

1. Chép `.xapk` sang máy, cài bằng **SAI** → **Install APKs**.
2. **Lần đầu** chuyển từ bản gốc sang bản mod: lưu **Transfer ID** trước rồi gỡ bản gốc (khác chữ ký).
3. **Từ lần sau**: cài đè trực tiếp, không mất dữ liệu.

## Hạn chế

Bản mod ký lại bằng debug keystore nên **Google Sign-In (Play Games)** và **Google Play Billing** không hoạt động, đồng thời không qua Play Integrity như bản gốc. Luôn dùng **Transfer ID** để giữ tài khoản.

## Chi tiết kỹ thuật & viết mod mới

Xem trực tiếp mã nguồn trong [`pkgcore/`](pkgcore/) (`xapk.py`, `zipio.py`, `binpatch.py`, `il2cpp.py`) và các script mod (gọn nhất để tham khảo mẫu là [`judge_change/judge_change.py`](judge_change/judge_change.py)).
