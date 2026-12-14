# Gameplay Sound Effects (`asset_mods/gameplay_sound_effects/`)

Mod AssetBundle âm thanh bấm nốt (`live/tap_se/customXX`) cho Project Sekai (JP và EN). Mỗi bundle chứa một file CRIWARE `.acb` với các waveform nén chuẩn **HCA v3.0** (`44100 Hz`, không mã hóa).

## Quy trình sửa âm thanh từ file ngoài (`--custom-dir`)

1. **Xuất toàn bộ âm thanh gốc ra WAV làm mẫu:**
   ```powershell
   uv run asset_mods/gameplay_sound_effects/gameplay_sfx.py --export my_sfx
   ```
2. **Thay các file cần đổi trong `my_sfx/`:** hỗ trợ `.wav` (16-bit / 24-bit PCM, không cần công cụ ngoài) hoặc `.mp3`, `.ogg`, `.flac` (cần `ffmpeg` trong `PATH`). Đặt đúng tên cue theo bảng bên dưới; những cue không có file trong thư mục sẽ giữ nguyên âm gốc.
3. **Đóng gói và mã hóa lại thành AssetBundle:**
   ```powershell
   uv run asset_mods/gameplay_sound_effects/gameplay_sfx.py --custom-dir my_sfx
   ```
   Thêm `--region en` cho bản EN, `--se 2` để patch slot Sound 02 (`custom02`), hoặc `--no-trim` nếu không muốn tự cắt khoảng lặng đầu/cuối.

Các chế độ nguồn khác:

- **Nhập từ Sonolus SFX API:** `uv run asset_mods/gameplay_sound_effects/gameplay_sfx.py --sonolus-url <URL>`
- **Preset tổng hợp offline:** `uv run asset_mods/gameplay_sound_effects/gameplay_sfx.py --preset arcade`
- **Thêm cue multi-track chồng lớp lên cue gốc (`--add-layer`):** giữ nguyên 100% waveform gốc trong `customXX.acb` và chèn thêm một cue mới phát đồng thời cả cue nền (`--layer-base`) lẫn file overlay qua multi-track gốc của CRIWARE ADX2. Mặc định tạo cue tên `tap1` chồng lên `se_live_perfect` (dùng cùng `package_mods/crit_perfect/crit_perfect.py --crit-se`):
  ```powershell
  uv run asset_mods/gameplay_sound_effects/gameplay_sfx.py --se 1 --add-layer overlay.ogg --layer-peak 0.62
  ```
  Có thể đổi tên cue bằng `--layer-name <tên>` và đổi cue nền bằng `--layer-base <cue>`.

## Danh sách cue và ràng buộc (`live/tap_se/custom01`)

| Tên file (`<tên>.wav/.mp3/.ogg`) | Vai trò trong game | Kiểu phát | Độ dài khuyến nghị | Peak chuẩn hóa |
| :--- | :--- | :--- | :--- | ---: |
| `se_live_perfect` | Nốt Tap (Perfect) | One-shot | `0.15..1.25 s` | `0.78` |
| `se_live_great` | Nốt Tap (Great) | One-shot | `0.15..1.25 s` | `0.72` |
| `se_live_good` | Nốt Tap (Good) | One-shot | `0.15..1.25 s` | `0.70` |
| `se_live_critical` | Nốt Critical Tap (vàng) | One-shot | `0.15..1.25 s` | `0.82` |
| `se_live_flick` | Nốt Flick thường | One-shot | `0.15..1.25 s` | `0.72` |
| `se_live_flick_critical` | Nốt Critical Flick | One-shot | `0.15..1.25 s` | `0.78` |
| `se_live_long` | Âm giữ dây Hold/Slide thường | Loop | `2.0..3.2 s` | `0.46` |
| `se_live_long_critical` | Âm giữ dây Critical Hold | Loop | `2.0..3.2 s` | `0.54` |
| `se_live_connect` | Điểm nối / tick trên dây thường | One-shot | `0.12..0.80 s` | `0.72` |
| `se_live_connect_critical` | Điểm nối / tick trên dây Critical | One-shot | `0.12..0.80 s` | `0.78` |
| `se_live_trace` | Nốt Trace / Friction thường | One-shot | `0.12..0.80 s` | `0.62` |
| `se_live_trace_critical` | Nốt Trace / Friction Critical (2 lớp: `wave_id=1`, `2`) | One-shot | `0.15..0.80 s` | `0.74` |
| `se_live_tap` | Chạm vào làn trống | One-shot | `0.12..0.50 s` | `0.30` |

Ghi chú kỹ thuật:

- Script tự resample về `44100 Hz` stereo, nén HCA v3.0 (`EncodeType=2`), căn chỉnh 32 byte cho bảng `@UTF` gốc và `AwbFile` (tránh lỗi `E2015051807` của CRIWARE), và cập nhật đồng bộ `WaveformTable`, `WaveformExtensionDataTable`, `CueTable`.
- Mặc định cắt khoảng lặng đầu để tránh độ trễ ~25 ms của encoder MP3.
- Với `se_live_long` và `se_live_long_critical`, script tự crossfade 80 ms giữa cuối và đầu (tối đa 3.2 s) và ghi thông số loop vào cả header HCA lẫn `WaveformExtensionDataTable`.
- Nếu muốn thay riêng 2 lớp của `se_live_trace_critical`, đặt tên `se_live_trace_critical_1.wav` và `se_live_trace_critical_2.wav`.

## Cài lên Android

Chép file xuất ra trong `asset_mods/gameplay_sound_effects/output/<region>/` vào thư mục dữ liệu game (VD slot 01 `live/tap_se/custom01`):

```text
Android/data/<package>/files/data/a4d3/47916e4351b8a2ba5a42d6f7f010b4d5
```

`<package>` là `com.sega.pjsekai` (JP) hoặc `com.sega.ColorfulStage.en` (EN). Trong Live Settings chọn đúng Sound 01..20 tương ứng với `--se`.
