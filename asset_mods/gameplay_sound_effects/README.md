# Gameplay Sound Effects Mod (`asset_mods/gameplay_sound_effects`)

Công cụ mod **AssetBundle** để thay đổi bộ âm thanh bấm nốt (`live/tap_se/customXX`, định dạng CRIWARE `.acb` chứa 14 waveform **HCA v3.0**) trong màn chơi Live của Project SEKAI (JP / EN) — không cần Root, không cần cài lại APK.

## Quy trình thay âm thanh từ file ngoài (`--custom-dir`)

### Bước 1: Xuất toàn bộ âm thanh gốc ra file WAV để làm mẫu
```bash
uv run asset_mods/gameplay_sound_effects/gameplay_sfx.py --export my_sfx
```
Lệnh này giải mã toàn bộ 14 waveform HCA trong `custom01.acb` ra file `.wav` (44.1 kHz) trong thư mục `my_sfx/`.

### Bước 2: Thay thế các file âm thanh bạn muốn
Đặt các file `.wav`, `.mp3`, `.ogg` hoặc `.flac` vào thư mục `my_sfx/` theo đúng tên cue bên dưới. Bạn chỉ cần giữ lại những file muốn thay — những cue không có trong thư mục sẽ tự giữ nguyên âm thanh gốc.

*(Ghi chú: file `.wav` 16-bit / 24-bit PCM không cần công cụ ngoài; file `.mp3`/`.ogg`/`.flac` cần `ffmpeg` trong `PATH`.)*

### Bước 3: Đóng gói & mã hóa lại thành AssetBundle
```bash
uv run asset_mods/gameplay_sound_effects/gameplay_sfx.py --custom-dir my_sfx
```
*(Bản EN thêm `--region en`; đổi slot SE 2 dùng `--se 2`; giữ nguyên khoảng lặng đầu/cuối dùng `--no-trim`.)*

Ngoài thư mục tự chuẩn bị, script cũng hỗ trợ:
- **Nhập từ URL API gói SFX của máy chủ Sonolus:** `uv run asset_mods/gameplay_sound_effects/gameplay_sfx.py --sonolus-url <URL>`
- **Bộ âm thanh arcade tổng hợp offline:** `uv run asset_mods/gameplay_sound_effects/gameplay_sfx.py --preset arcade`
- **Thêm cue multi-track chồng lớp lên cue gốc (`--add-layer`):** giữ nguyên 100% các âm thanh gốc trong `customXX.acb` và chèn thêm một cue mới (mặc định tên `tap1`, chồng lên `se_live_perfect` bằng multi-track gốc của CRIWARE ADX2 — dùng kèm `package_mods/crit_perfect/crit_perfect.py --crit-se`):
  ```bash
  uv run asset_mods/gameplay_sound_effects/gameplay_sfx.py --se 1 --add-layer overlay.ogg --layer-peak 0.62
  ```
  *(Có thể đổi tên cue bằng `--layer-name <tên>` và đổi cue nền bằng `--layer-base <cue>`, VD `se_live_great` hoặc `se_live_flick`.)*

---

## Bảng tên cue & ràng buộc kỹ thuật (`live/tap_se/custom01`)

| Tên file (`<tên>.wav/.mp3/.ogg`) | Vai trò trong game | Dạng phát | Độ dài khuyên dùng | Mức đỉnh (Peak) tự cân bằng |
|---|---|---|---|---:|
| `se_live_perfect` | Nốt Tap — Perfect / Critical Perfect | One-shot | `0.15 – 1.25 s` | `0.78` |
| `se_live_great` | Nốt Tap — Great | One-shot | `0.15 – 1.25 s` | `0.72` |
| `se_live_good` | Nốt Tap — Good | One-shot | `0.15 – 1.25 s` | `0.70` |
| `se_live_critical` | Nốt Critical Tap (vàng) | One-shot | `0.15 – 1.25 s` | `0.82` |
| `se_live_flick` | Nốt Flick thường | One-shot | `0.15 – 1.25 s` | `0.72` |
| `se_live_flick_critical` | Nốt Critical Flick | One-shot | `0.15 – 1.25 s` | `0.78` |
| `se_live_long` | Âm giữ dây Hold/Slide thường | **Loop liên tục** | `2.0 – 3.2 s` | `0.46` |
| `se_live_long_critical` | Âm giữ dây Critical Hold | **Loop liên tục** | `2.0 – 3.2 s` | `0.54` |
| `se_live_connect` | Điểm nối / tick trên dây giữ thường | One-shot | `0.12 – 0.80 s` | `0.72` |
| `se_live_connect_critical` | Điểm nối / tick trên dây giữ Critical | One-shot | `0.12 – 0.80 s` | `0.78` |
| `se_live_trace` | Nốt Trace / Friction thường | One-shot | `0.12 – 0.80 s` | `0.62` |
| `se_live_trace_critical` | Nốt Trace / Friction Critical *(gồm 2 lớp `wave_id=1` và `2`)* | One-shot | `0.15 – 0.80 s` | `0.74` |
| `se_live_tap` | Chạm vào làn trống | One-shot | `0.12 – 0.50 s` | `0.30` |

### Các ràng buộc tự động xử lý bởi script
- **Tần số lấy mẫu & kênh:** tự chuyển về **44100 Hz, Stereo (2 kênh)** và nén sang **CRIWARE HCA v3.0** (`EncodeType=2`, không mã hóa), đồng thời cập nhật khớp `WaveformTable`, `WaveformExtensionDataTable` và `CueTable`.
- **Độ trễ 0 ms:** mặc định tự cắt khoảng lặng đầu file (đặc biệt quan trọng với file `.mp3` vốn có ~25 ms encoder padding) để tiếng nổ khớp đúng nhịp chạm.
- **Vòng lặp dây giữ (`se_live_long`, `se_live_long_critical`):** tự cắt tối đa `3.2 s`, crossfade 80 ms giữa cuối và đầu, rồi ghi điểm loop chuẩn vào cả header HCA lẫn `WaveformExtensionDataTable` để giữ nốt dài không bị khựng hay "tách".
- **Phân lớp riêng cho `se_live_trace_critical`:** nếu muốn dùng 2 file khác nhau cho 2 lớp chồng nhau, đặt tên `se_live_trace_critical_1.wav` và `se_live_trace_critical_2.wav`.

---

## Cách cài lên Android

Chép file đầu ra trong `asset_mods/gameplay_sound_effects/output/<region>/` vào đúng đường dẫn dữ liệu game:

- **Sound Effects (`live/tap_se/custom01`)**:
  `Android/data/<package>/files/data/a4d3/47916e4351b8a2ba5a42d6f7f010b4d5`

*(với `<package>` là `com.sega.pjsekai` cho bản JP hoặc `com.sega.ColorfulStage.en` cho bản EN; trong Live Settings chọn bộ âm thanh tương ứng với `--se`, mặc định Sound 01).*
