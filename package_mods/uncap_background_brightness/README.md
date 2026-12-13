# Uncap Background Brightness (`package_mods/uncap_background_brightness`)

Mở khóa giới hạn dưới của mục **Độ sáng nền (Background Brightness)** trong Cài đặt Live từ **50% → 0%**, cho phép chỉnh nền sân khấu xuống **0% (đen hoàn toàn)** hoặc tăng lại bất kỳ lúc nào (bước 10%: `0%, 10%, ..., 100%`).

## Cơ chế hoạt động

- Trong game gốc, `Sekai.Live.LiveFrontView` áp trực tiếp `LiveSettingData.Brightness` lên `backgroundMaterial.color` (không có mức chặn phụ), chỉ có giao diện `Sekai.OptionLiveSetting::SetupBrightness` giới hạn thanh chọn ở `50..100`.
- Mod tự định vị hàm `Sekai.OptionLiveSetting::SetupBrightness` qua metadata IL2CPP (`pkgcore.il2cpp`) và patch 1 lệnh duy nhất (`movz w1, #50` → `movz w1, #0`).
- Tương thích hoàn toàn khi ghép chồng (`--input`) với mọi package mod khác (`crit_perfect`, `speed_change`, `font_patch`, `judge_change`, `auto_ap`).

## Cách dùng

```bash
# Bản JP (mặc định, mở khóa về 0%..100%)
uv run package_mods/uncap_background_brightness/uncap_background_brightness.py

# Bản EN
uv run package_mods/uncap_background_brightness/uncap_background_brightness.py --region en

# Ghép chồng lên file XAPK đã patch mod khác (VD: sau crit_perfect)
uv run package_mods/uncap_background_brightness/uncap_background_brightness.py --input package_mods/crit_perfect/output/<file>.xapk
```

Sau khi cài vào máy, vào **Cài đặt Live (Live Settings) → Độ sáng nền (Background Brightness)** và bấm giảm xuống **0%**.
