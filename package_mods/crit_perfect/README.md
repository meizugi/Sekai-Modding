# Mod Critical Perfect — `package_mods/crit_perfect/`

Thêm cấp đánh giá **Critical Perfect** với cửa sổ thời gian chặt hơn Perfect gốc (±41.67 ms), còn toàn bộ điểm số, combo, HP, AP/FC và `perfectCount` gửi lên server giữ nguyên 100%.

## Cơ chế

Project Sekai đã có sẵn enum `NoteResult.JustPerfect` (8) và ngưỡng `LiveConfig.JustPerfectJudgeTimeHalf` (mặc định ±8.33 ms = 1/120 s), nhưng `JudgmentView.Start()` mặc định gán chung sprite `perfect`. Mod này:

1. **Patch `libil2cpp.so`** (tự phân giải qua `pkgcore.il2cpp`, không hardcode địa chỉ):
   - `Sekai.JudgmentView::Start`: đổi `JustPerfect` sang dùng slot sprite riêng (tái sử dụng slot `judge_auto`), hoặc giữ nguyên khi dùng `--style none`.
   - `Sekai.Live.LiveConfig..cctor`: đổi `JustPerfectJudgeTimeHalf` theo `--crit-ms` (mặc định **±16.67 ms** = ±1 frame).
   - `Sekai.JudgmentDescriptionView::Excute`: cho phép hiện `FAST` / `LATE` trên Perfect thường (và ẩn trên Critical Perfect) khi bật Fast/Late trong cài đặt game.
   - `Sekai.TapEffectView::PlaySe` (tùy chọn `--crit-se`): định tuyến nốt tap thường đạt Critical Perfect sang phát cue riêng `tap1` nếu tồn tại trong gói SE (tự động quay về `se_live_perfect` gốc trên các slot SE chưa mod).
2. **Patch `JudgeAtlas` trong `UnityDataAssetPack.apk`** (tự tìm qua `ResourceManager`, bỏ qua khi dùng `--style none`):
   - Vẽ chữ **CRITICAL PERFECT** ánh vàng lăng kính vào vùng trống phía trên của `JudgeAtlas` (`512x512` ASTC 6x6), cập nhật quad mesh + `uvTransform` của `judge_auto`.
   - Tùy chọn đổi bảng màu chữ `PERFECT`, `GREAT`, `GOOD`, `BAD`, `MISS` sang phong cách tương phản cao (`--style arcade`, mặc định), giữ nguyên màu gốc (`--style sekai`), hoặc không đụng vào `JudgeAtlas` (`--style none`, dùng khi kết hợp với [`judge_visibility/`](../judge_visibility/)).

## Cách chạy

```powershell
uv run package_mods/crit_perfect/crit_perfect.py                       # mặc định ±16.67ms, style arcade
uv run package_mods/crit_perfect/crit_perfect.py --crit-ms 20.83       # ±1.25 frame (nửa cửa sổ Perfect)
uv run package_mods/crit_perfect/crit_perfect.py --label critical      # nhãn ngắn CRITICAL
uv run package_mods/crit_perfect/crit_perfect.py --style sekai         # chỉ thêm Critical Perfect, giữ màu gốc
uv run package_mods/crit_perfect/crit_perfect.py --style none --crit-se # giữ JudgeAtlas gốc + bật cue SE riêng 'tap1'
uv run package_mods/crit_perfect/crit_perfect.py --no-fast-late-perfect
```
