# Gameplay Texture (`asset_mods/gameplay_texture/`)

Mod AssetBundle texture nốt nhạc (`live/note/customXX`) và hiệu ứng bấm/làn (`effect_asset/live/tap_effect/X`) cho Project Sekai (JP và EN).

## Quy trình sửa texture từ ảnh PNG ngoài (`--custom-dir`)

1. **Xuất toàn bộ texture gốc ra PNG đúng kích thước chuẩn:**
   ```powershell
   uv run asset_mods/gameplay_texture/gameplay_texture.py --export my_textures
   ```
2. **Chỉnh sửa các file PNG muốn đổi** trong `my_textures/` (file nào không sửa có thể xóa bớt, script chỉ thay các file có mặt trong thư mục).
3. **Đóng gói và mã hóa lại thành AssetBundle:**
   ```powershell
   uv run asset_mods/gameplay_texture/gameplay_texture.py --custom-dir my_textures
   ```
   Thêm `--notes-only` nếu chỉ sửa nốt, `--effects-only` nếu chỉ sửa hiệu ứng, `--region en` cho bản EN, hoặc `--skin 2` cho slot skin 2.

Các chế độ nguồn khác:

- **Preset màu dựng sẵn (offline):** `uv run asset_mods/gameplay_texture/gameplay_texture.py --preset arcade`
- **Nhập từ Sonolus skin API:** `uv run asset_mods/gameplay_texture/gameplay_texture.py --sonolus-url <URL>`

## Ràng buộc kích thước, định dạng GPU và 9-slice

Script tự giữ nguyên định dạng nén GPU gốc (`RGBA32`, `ASTC 6x6`, `ASTC 4x4`, `ETC2`) và số mipmap. Ảnh ngoài sai kích thước sẽ tự được resize về kích thước gốc, nhưng nên vẽ đúng kích thước bên dưới để tránh mờ hoặc lệch 9-slice.

### 1. Bundle nốt nhạc (`live/note/custom01`)

| Tên file PNG | Kích thước (px) | Định dạng gốc | Bố cục / ghi chú |
| :--- | ---: | :--- | :--- |
| `notes.png` | `354 x 1316` | RGBA32 | 7 lát nốt xếp dọc, mỗi lát cao `186 px` (xem mục 9-slice bên dưới) |
| `longNoteLine.png` | `306 x 16` | RGBA32 | Dây giữ Hold/Slide: nửa trên (`8 px`) = thường, nửa dưới (`8 px`) = Critical |
| `traceLine_eff.png` | `306 x 224` | RGBA32 | Hiệu ứng dây giữ: nửa trên = thường, nửa dưới = Critical |
| `simultaneousLine.png` | `10 x 40` | RGBA32 | Đường nối nốt đồng thời |
| `notes_long_among.png` | `158 x 160` | ASTC 6x6 | Điểm nối giữa dây giữ (thường) |
| `notes_long_among_crtcl.png` | `158 x 160` | ASTC 6x6 | Điểm nối giữa dây giữ (Critical) |
| `notes_friction_among_long.png` | `104 x 112` | ETC2 | Tâm nốt Trace/Friction (Hold) |
| `notes_friction_among_crtcl.png` | `104 x 112` | ETC2 | Tâm nốt Trace/Friction (Critical) |
| `notes_friction_among_flick.png` | `104 x 112` | ETC2 | Tâm nốt Trace/Friction (Flick) |
| `notes_flick_arrow_01..06.png` | `144x158` đến `436x258` | ASTC 6x6 | Mũi tên Flick thẳng (6 cỡ theo độ rộng 1..6) |
| `notes_flick_arrow_crtcl_01..06.png` | `144x158` đến `436x258` | ASTC 6x6 | Mũi tên Critical Flick thẳng |
| `notes_flick_arrow_01..06_diagonal.png` | `176x160` đến `514x300` | ASTC 6x6 | Mũi tên Flick chéo (hướng trái, game tự lật sang phải) |
| `notes_flick_arrow_crtcl_01..06_diagonal.png` | `176x160` đến `514x300` | ASTC 6x6 | Mũi tên Critical Flick chéo |

#### Ràng buộc 9-slice trong `notes.png` (`354 x 1316`)

Unity cắt 9-slice ngang với `border = (100, 0, 100, 0)`: 2 đầu cố định nằm ở `x = 0..99` và `x = 254..353`, còn vùng giữa `x = 100..253` bị kéo giãn theo độ rộng nốt (1 đến 12 làn). Vùng `x = 100..253` cần đồng nhất theo chiều ngang để nốt rộng không bị méo họa tiết.

| Sprite | Loại nốt | Vị trí lát `y` (top-down, cao 186 px) | Khung thân nốt `(x0, y0, x1, y1)` trong lát |
| :--- | :--- | :--- | :--- |
| `notes_0` | Critical Tap | `1..187` | `(50, 46, 304, 140)` (`254 x 94 px`) |
| `notes_1` | Hold / Slide | `189..375` | `(57, 53, 297, 133)` (`240 x 80 px`) |
| `notes_2` | Normal Tap | `377..563` | `(57, 53, 297, 133)` (`240 x 80 px`) |
| `notes_3` | Flick | `565..751` | `(57, 53, 297, 133)` (`240 x 80 px`) |
| `notes_4` | Trace Hold | `753..939` | `(57, 72, 297, 114)` (`240 x 42 px`) |
| `notes_5` | Trace Critical | `941..1127` | `(50, 65, 304, 121)` (`254 x 56 px`) |
| `notes_6` | Trace Flick | `1129..1315` | `(57, 72, 297, 114)` (`240 x 42 px`) |

### 2. Bundle hiệu ứng chạm & làn (`effect_asset/live/tap_effect/0`)

| Tên file PNG | Kích thước (px) | Định dạng gốc | Bố cục lưới |
| :--- | ---: | :--- | :--- |
| `tex_note_common_all_v2.png` | `1024 x 1024` | ASTC 4x4 (có mipmap) | Lưới 8x8 ô (`128 x 128 px`/ô): tia nổ, vòng sáng, kim cương, hiệu ứng Flick |
| `tex_note_common_all.png` | `1024 x 1024` | ETC2 | Bản dự phòng cùng bố cục 8x8 ô |
| `tex_note_common_lane.png` | `512 x 512` | ETC2 | Lưới 4x4 ô (`128 x 128 px`): `(0,0)` Tap, `(1,0)` Flick, `(0,1)` Critical, `(1,1)` Hold, `(2,1)` tia dọc Critical/Flick |
| `tex_note_tail_01_v2.png` | `64 x 64` | ETC2 (có mipmap) | Hạt đuôi hiệu ứng |

## Cài lên Android

Chép file xuất ra trong `asset_mods/gameplay_texture/output/<region>/` vào thư mục dữ liệu game:

- Note skin (`live/note/custom01`): `Android/data/<package>/files/data/e299/7000e7793e6b1286983980af67bb50c2`
- Tap & lane effects (`effect_asset/live/tap_effect/0`): `Android/data/<package>/files/data/40e4/a10b52a62eff765b81145d0c4d614f31`

`<package>` là `com.sega.pjsekai` (JP) hoặc `com.sega.ColorfulStage.en` (EN).
