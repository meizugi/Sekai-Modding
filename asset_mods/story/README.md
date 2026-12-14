# Mod Story (`asset_mods/story/`)

Tải, trích xuất lời thoại ra `.txt`, dịch và đóng gói lại bundle **Main Story** và **Event Story** cho Project Sekai (JP và EN). Có thể dùng qua GUI (`uv run app.py`) hoặc CLI bên dưới.

> Nếu dịch sang tiếng Việt có dấu, cài [Mod Font](../font/README.md) (hoặc [Font Patch](../../package_mods/font_patch/README.md)) trước để game hiển thị đủ dấu.

## Cách dùng cơ bản (menu tương tác)

```powershell
uv run asset_mods/story/story_mod.py
```

1. Chọn server (`JP` hoặc `EN`).
2. Chọn `[1] Tải & Extract story ra file .txt để dịch`: chọn Main Story hoặc Event Story (tìm theo tên hoặc ID), rồi chọn chapter (`1`, `1-4`, `1,3` hoặc `all`). Bundle gốc được cache tại `asset_mods/story/cache/`, file `.txt` xuất ra `asset_mods/story/work/<jp|en>/<tên_story>/`.
3. Mở file `.txt` bằng trình soạn thảo hỗ trợ **UTF-8** và dịch nội dung bên dưới các thẻ `[TALK #...]`, `[TELOP #...]`, `[PLACE #...]`, `[FULLSCREEN #...]`, `[CHOICE #...]`. Giữ nguyên các dòng `# ...` ở đầu file và các dòng thẻ `[...]`.
4. Chọn `[2] Patch file .txt đã dịch -> bundle mã hóa` rồi chọn thư mục story vừa sửa. File kết quả xuất ra:
   ```text
   asset_mods/story/output/<jp|en>/<thư_mục_4_ký_tự>/<tên_file_md5>
   ```
   Script sẽ in đường dẫn đích trên Android để bạn chép đè vào `Android/data/<package>/files/data/<thư_mục_4_ký_tự>/` (Main Story luôn nằm ở `a6c5/`, Event Story có thư mục 4 ký tự riêng theo hash tên bundle).

## Cách dùng CLI trực tiếp

```powershell
# Liệt kê Main Story hoặc tìm Event Story
uv run asset_mods/story/story_mod.py list --region jp --type main
uv run asset_mods/story/story_mod.py list --region jp --type event --search addcolor

# Trích xuất Main Story (key: leo, mmj, vbs, wxs, n25, vs-leo, vs-mmj, vs-vbs, vs-wxs, vs-n25)
uv run asset_mods/story/story_mod.py extract --region jp --main leo --chapter 1

# Trích xuất Event Story theo ID
uv run asset_mods/story/story_mod.py extract --region jp --event 210 --chapter 1-3

# Đóng gói lại 1 file .txt hoặc cả thư mục chapter
uv run asset_mods/story/story_mod.py patch asset_mods/story/work/jp/event_210_event_addcolor_2026/

# Cập nhật danh sách event & version game mới nhất
uv run asset_mods/story/story_mod.py refresh --region jp
```

## Định dạng file `.txt`

```text
[FULLSCREEN #0]
Từ nhỏ mình đã có những người bạn rất thân.

[TELOP #2]
Vài năm sau

[PLACE #3]
Phòng của Ichika

[TALK #0]
Speaker: Ichika
……Được rồi, hôm nay cũng cố lên nào.
```

Các thẻ tương ứng trong `ScenarioData`:

- `[TALK #n]`: hội thoại (`TalkData[n]`: `WindowDisplayName` + `Body`, có thể xuống dòng tự do)
- `[TELOP #n]`: bảng chuyển cảnh / thời gian / địa điểm (`SpecialEffectType = 8`)
- `[PLACE #n]`: dòng tên địa điểm (`SpecialEffectType = 18`)
- `[CHOICE #n]`: lựa chọn (`SpecialEffectType = 23`)
- `[FULLSCREEN #n]`: chữ trắng toàn màn hình (`SpecialEffectType = 24`)
