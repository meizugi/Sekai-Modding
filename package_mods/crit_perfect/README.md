# Critical Perfect (`package_mods/crit_perfect/`)

Kích hoạt tầng đánh giá **Critical Perfect** có cửa sổ chặt hơn Perfect gốc (±41.67 ms). Điểm số, combo, HP, AP/FC và `perfectCount` gửi lên server giữ nguyên 100%. Yêu cầu và tham số chung xem tại [package_mods/README.md](../README.md).

## Cơ chế

Engine của Project Sekai có sẵn `NoteResult.JustPerfect` (`8`) và ngưỡng `LiveConfig.JustPerfectJudgeTimeHalf` (mặc định `1/120 s` = ±8.33 ms), nhưng `JudgmentView.Start()` mặc định trỏ chung sprite với `Perfect`. Mod tự phân giải địa chỉ qua `pkgcore.il2cpp` và `ResourceManager`:

1. **`libil2cpp.so`:**
   - `Sekai.Live.LiveConfig..cctor`: đổi hằng số `.rodata` của `JustPerfectJudgeTimeHalf` theo `--crit-ms` (mặc định `16.67 ms` = ±1 frame ở 60 FPS; hợp lệ `4..35 ms`).
   - `Sekai.JudgmentView::Start`: đổi `JustPerfect` sang dùng slot sprite `judge_auto` (bỏ qua khi dùng `--style none`).
   - `Sekai.JudgmentDescriptionView::Excute`: cho phép hiện `FAST`/`LATE` trên `Perfect` thường và ẩn trên `JustPerfect` (tắt bước này bằng `--no-fast-late-perfect`; tương thích cả khi đã patch bitmask bằng `judge_visibility`).
   - `Sekai.TapEffectView::PlaySe` (khi bật `--crit-se`): định tuyến nốt tap thường đạt `JustPerfect` sang phát cue `tap1` nếu `SoundManager.Instance.ExistsCueName("tap1")` trả về `true`, và tự động quay về `se_live_perfect` gốc trên các slot SE chưa mod.
2. **`UnityDataAssetPack.apk` (`JudgeAtlas`, bỏ qua khi `--style none`):**
   - Vẽ banner `CRITICAL PERFECT` (hoặc `CRITICAL`) vào vùng trống phía trên của `JudgeAtlas` (`512x512` ASTC 6x6) và cập nhật mesh quad + `uvTransform` của `judge_auto`.
   - `--style arcade` (mặc định) vẽ lại bảng màu cho `PERFECT`..`MISS`; `--style sekai` giữ màu gốc; `--style none` không đụng vào `JudgeAtlas`.

## Cách dùng

```powershell
# Mặc định: ±16.67 ms, vẽ Critical Perfect + bảng màu arcade
uv run package_mods/crit_perfect/crit_perfect.py

# Chỉnh cửa sổ ±20.83 ms, giữ màu chữ gốc
uv run package_mods/crit_perfect/crit_perfect.py --crit-ms 20.83 --style sekai

# Nhãn ngắn CRITICAL
uv run package_mods/crit_perfect/crit_perfect.py --label critical

# Giữ nguyên JudgeAtlas gốc + bật SE riêng 'tap1' (dùng kèm gameplay_sfx.py --add-layer và judge_visibility)
uv run package_mods/crit_perfect/crit_perfect.py --style none --crit-se --no-fast-late-perfect
```

File xuất ra: `package_mods/crit_perfect/output/<pkg>_v<ver>_crit_<ms>ms_<style>_signed.xapk`.
