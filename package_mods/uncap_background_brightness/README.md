# Uncap Background Brightness (`package_mods/uncap_background_brightness/`)

Mở khóa giới hạn dưới của **Độ sáng nền (Background Brightness)** trong Cài đặt Live từ `50%` xuống `0%` (bước 10%: `0%, 10%, ..., 100%`), cho phép để nền sân khấu đen hoàn toàn ở mức `0%`. Yêu cầu và tham số chung xem tại [package_mods/README.md](../README.md).

## Cơ chế

- Trong game gốc, `Sekai.Live.LiveFrontView` áp trực tiếp giá trị `LiveSettingData.Brightness` lên `backgroundMaterial.color` mà không có ngưỡng chặn phụ; chỉ có UI slider trong `Sekai.OptionLiveSetting::SetupBrightness` giới hạn `50..100`.
- Script tự tìm `Sekai.OptionLiveSetting::SetupBrightness` qua `pkgcore.il2cpp` và patch 1 lệnh duy nhất: `movz w1, #50` thành `movz w1, #<min>` (mặc định `0`).
- Vì mức chặn chỉ nằm ở UI slider, một khi bạn đã lưu `0%` trong Live Settings thì giá trị này vẫn được giữ nguyên cả khi sau này cài đè bản APK khác (chỉ nhảy lại về `50%` nếu bạn mở lại thanh chỉnh Độ sáng nền trên bản không có mod này).

## Cách dùng

```powershell
# Mặc định: mở khóa 0%..100% (JP)
uv run package_mods/uncap_background_brightness/uncap_background_brightness.py

# Bản EN
uv run package_mods/uncap_background_brightness/uncap_background_brightness.py --region en

# Ghép chồng lên một file XAPK đã patch mod khác
uv run package_mods/uncap_background_brightness/uncap_background_brightness.py --input patched.xapk
```

Sau khi cài vào máy, vào **Live Settings -> Background Brightness** và giảm xuống `0%`.
