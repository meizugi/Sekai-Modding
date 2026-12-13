# Gameplay Texture Mod (`asset_mods/gameplay_texture`)

Công cụ mod **AssetBundle** để thay đổi texture **nốt nhạc** (`live/note/customXX`) và **hiệu ứng bấm / ánh sáng làn** (`effect_asset/live/tap_effect/X`) trong màn chơi Live của Project SEKAI (JP / EN) — không cần Root, không cần cài lại APK.

## Quy trình thay texture bằng ảnh ngoài (`--custom-dir`)

### Bước 1: Xuất toàn bộ texture gốc ra làm mẫu
```bash
uv run asset_mods/gameplay_texture/gameplay_texture.py --export my_textures
```
Lệnh này tải bundle gốc từ server và giải nén toàn bộ các file `<TênTexture>.png` đúng kích thước chuẩn vào thư mục `my_textures/`.

### Bước 2: Chỉnh sửa ảnh PNG của bạn
Sửa trực tiếp các file PNG cần đổi trong `my_textures/` (các file không sửa có thể xóa bớt — script chỉ thay những file có mặt trong thư mục).

### Bước 3: Đóng gói & mã hóa lại thành AssetBundle
```bash
uv run asset_mods/gameplay_texture/gameplay_texture.py --custom-dir my_textures
```
*(Nếu chỉ sửa nốt, thêm `--notes-only`; nếu chỉ sửa hiệu ứng, thêm `--effects-only`; bản EN thêm `--region en`; đổi slot skin khác dùng `--skin 2`.)*

Ngoài ảnh PNG tự vẽ, script cũng hỗ trợ:
- **Preset màu dựng sẵn (offline):** `uv run asset_mods/gameplay_texture/gameplay_texture.py --preset arcade`
- **Nhập từ URL API skin của máy chủ Sonolus:** `uv run asset_mods/gameplay_texture/gameplay_texture.py --sonolus-url <URL>`

---

## Ràng buộc kích thước, định dạng & 9-slice (quan trọng!)

Script tự giữ nguyên định dạng nén GPU gốc (`RGBA32`, `ASTC 6x6`, `ASTC 4x4`, `ETC2`) và số mipmap; nếu ảnh ngoài sai kích thước sẽ tự co giãn về kích thước chuẩn, **nhưng bạn nên xuất đúng kích thước dưới đây để tránh mờ hoặc lệch 9-slice**.

### 1. Bundle nốt nhạc (`live/note/custom01`)

| Tên file PNG | Kích thước (px) | Định dạng gốc | Ghi chú bố cục / ràng buộc |
|---|---:|---|---|
| `notes.png` | **354 × 1316** | RGBA32 | Chứa **7 lát nốt xếp dọc**, mỗi lát cao **186 px** (xem bảng 9-slice bên dưới) |
| `longNoteLine.png` | **306 × 16** | RGBA32 | Dây giữ (Hold/Slide): **nửa trên** (8 px) = dây thường, **nửa dưới** (8 px) = dây Critical |
| `traceLine_eff.png` | **306 × 224** | RGBA32 | Hiệu ứng dây giữ: **nửa trên** = thường, **nửa dưới** = Critical |
| `simultaneousLine.png` | **10 × 40** | RGBA32 | Đường nối đồng thời (Simultaneous line) |
| `notes_long_among.png` | **158 × 160** | ASTC 6×6 | Điểm nối giữa dây giữ (thường) |
| `notes_long_among_crtcl.png` | **158 × 160** | ASTC 6×6 | Điểm nối giữa dây giữ (Critical) |
| `notes_friction_among_long.png` | **104 × 112** | ETC2 | Tâm nốt Trace/Friction (Hold) |
| `notes_friction_among_crtcl.png` | **104 × 112** | ETC2 | Tâm nốt Trace/Friction (Critical) |
| `notes_friction_among_flick.png` | **104 × 112** | ETC2 | Tâm nốt Trace/Friction (Flick) |
| `notes_flick_arrow_01..06.png` | `144×158` → `436×258` | ASTC 6×6 | Mũi tên Flick thẳng (6 cỡ theo độ rộng nốt 1..6) |
| `notes_flick_arrow_crtcl_01..06.png` | `144×158` → `436×258` | ASTC 6×6 | Mũi tên Critical Flick thẳng |
| `notes_flick_arrow_01..06_diagonal.png` | `176×160` → `514×300` | ASTC 6×6 | Mũi tên Flick chéo (hướng trái; game tự lật sang phải) |
| `notes_flick_arrow_crtcl_01..06_diagonal.png` | `176×160` → `514×300` | ASTC 6×6 | Mũi tên Critical Flick chéo |

#### Ràng buộc 9-slice trong `notes.png` (`354 × 1316`)
- Unity cắt 9-slice ngang với **`border = (100, 0, 100, 0)`**:
  - 2 đầu cố định: `x = 0..99` (trái) và `x = 254..353` (phải).
  - Dải giữa co giãn theo độ rộng nốt (1 đến 12 làn): **`x = 100..253`**. Dải này **phải đồng nhất theo chiều ngang** (không đặt họa tiết chéo chạy ngang qua vùng giữa) để nốt rộng không bị méo.
- Tọa độ từng lát (top-down, gốc `(0, 0)` ở góc trên-trái) và khung thân nốt chuẩn (chừa lề cho viền phát sáng):

| Sprite | Loại nốt | Vị trí lát `y` (cao 186 px) | Khung thân nốt khuyên dùng `(x0, y0, x1, y1)` trong lát |
|---|---|---|---|
| `notes_0` | Critical Tap | `1 .. 187` | `(50, 46, 304, 140)` (254 × 94 px) |
| `notes_1` | Hold / Slide | `189 .. 375` | `(57, 53, 297, 133)` (240 × 80 px) |
| `notes_2` | Normal Tap | `377 .. 563` | `(57, 53, 297, 133)` (240 × 80 px) |
| `notes_3` | Flick | `565 .. 751` | `(57, 53, 297, 133)` (240 × 80 px) |
| `notes_4` | Trace Hold | `753 .. 939` | `(57, 72, 297, 114)` (240 × 42 px) |
| `notes_5` | Trace Critical | `941 .. 1127` | `(50, 65, 304, 121)` (254 × 56 px) |
| `notes_6` | Trace Flick | `1129 .. 1315` | `(57, 72, 297, 114)` (240 × 42 px) |

### 2. Bundle hiệu ứng chạm & làn (`effect_asset/live/tap_effect/0`)

| Tên file PNG | Kích thước (px) | Định dạng gốc | Bố cục lưới |
|---|---:|---|---|
| `tex_note_common_all_v2.png` | **1024 × 1024** | ASTC 4×4 (có mipmap) | Lưới **8 × 8 ô** (mỗi ô `128 × 128` px): tia nổ, vòng sáng, kim cương, ngọn lửa Flick |
| `tex_note_common_all.png` | **1024 × 1024** | ETC2 | Bản dự phòng cùng bố cục 8 × 8 ô |
| `tex_note_common_lane.png` | **512 × 512** | ETC2 | Lưới **4 × 4 ô** (`128 × 128` px): `(0,0)` Tap, `(1,0)` Flick, `(0,1)` Critical, `(1,1)` Hold, `(2,1)` tia dọc Critical/Flick |
| `tex_note_tail_01_v2.png` | **64 × 64** | ETC2 (có mipmap) | Hạt đuôi hiệu ứng |

---

## Cách cài lên Android

Chép file đầu ra trong `asset_mods/gameplay_texture/output/<region>/` vào đúng đường dẫn dữ liệu game:

- **Note skin (`live/note/custom01`)**:
  `Android/data/<package>/files/data/e299/7000e7793e6b1286983980af67bb50c2`
- **Tap & lane effects (`effect_asset/live/tap_effect/0`)**:
  `Android/data/<package>/files/data/40e4/a10b52a62eff765b81145d0c4d614f31`

*(với `<package>` là `com.sega.pjsekai` cho bản JP hoặc `com.sega.ColorfulStage.en` cho bản EN).*
