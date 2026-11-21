# Mod Tốc Độ Chạy Chữ (Speed Change) — Mod Package

CLI only, giúp thay đổi **tốc độ chạy chữ hội thoại** trong Project Sekai (**JP** và **EN**). Đây là một [mod package](../README.md): patch trực tiếp file `.xapk` rồi ký lại.

1. Tải file `.xapk` từ APKPure (hoặc dùng `--input`).
2. Patch tốc độ chạy chữ.
3. **Zipalign** và **ký số (v1 / v2 / v3)** toàn bộ split APK.
4. Đóng gói lại thành 1 file `.xapk` hoàn chỉnh tại `package_mods/speed_change/output/`.

---

## Mốc tốc độ tham khảo

Trong code gốc của game, tốc độ chạy chữ được cố định ở **60** ms/ký tự (~16,6 ký tự/giây). **Số càng nhỏ thì chạy càng nhanh:**

| Giá trị (ms) | Tốc độ so với gốc | Cảm nhận |
| :--- | :--- | :--- |
| **`60`** | **1.0x** | Tốc độ gốc của game |
| **`45`** | ~1.33x | Nhanh hơn một chút |
| **`35`** | ~1.71x | Nhanh vừa phải, dễ đọc tiếng Việt |
| **`30`** | 2.0x | Nhanh gấp đôi |
| **`20`** | 3.0x | Rất nhanh |

---

## Yêu cầu

Đã cài `uv` và **Java** — xem [package_mods/README.md](../README.md#yêu-cầu).

## Cách dùng

Mở PowerShell tại thư mục gốc `Sekai-Modding` và chạy:

```powershell
# Đổi tốc độ chạy chữ bản JP thành 35ms/ký tự (gốc là 60ms)
uv run package_mods/speed_change/speed_change.py 35
```

### Các tùy chọn bổ sung

```powershell
# Bản EN
uv run package_mods/speed_change/speed_change.py 30 --region en

# Buộc tải lại XAPK bản mới nhất (dùng khi game vừa cập nhật phiên bản)
uv run package_mods/speed_change/speed_change.py 35 --refresh

# Dùng file .xapk bạn đã tải sẵn trên máy
uv run package_mods/speed_change/speed_change.py 35 --input "D:\Downloads\com.sega.pjsekai.xapk"

# Tùy chọn: chỉnh luôn thời gian nghỉ sang câu mới ở chế độ Auto (giây, mặc định gốc: 2.0)
uv run package_mods/speed_change/speed_change.py 35 --auto-delay 1.0

# Chỉ định đường dẫn file xuất ra
uv run package_mods/speed_change/speed_change.py 35 --output "D:\sekai_35ms.xapk"
```

Các tùy chọn chung (`--region`, `--input`, `--output`, `--refresh`, `--keep-work`, keystore riêng) xem ở [package_mods/README.md](../README.md#cách-chạy-chung). File kết quả mặc định:

```text
package_mods/speed_change/output/com.sega.pjsekai_v<phiên bản game>_<số>ms_signed.xapk
```

Cài lên Android: xem [package_mods/README.md](../README.md#cài-lên-android).

> Muốn dùng chung với mod font: `package_mods/font_patch/patch_xapk_font.py --speed-ms 35` gộp cả hai vào một file `.xapk`.

---

## Cơ chế kỹ thuật (Dành cho người muốn tìm hiểu)

- Trường `TalkData.Speed` trong các file kịch bản story (`event_xxx.asset`) là trường không được client sử dụng.
- Tốc độ thực tế do component `TalkWindow` (Unity `MonoBehaviour`, kích thước serialize 204 byte) quản lý qua trường `[SerializeField] float wordInterval` tại offset `0x84` (mặc định `0.06f` = 60ms) và `autoTextNextPageDelay` tại offset `0xC8` (mặc định `2.0f`).
- Script tự động tìm chính xác `MonoScript` của `Sekai.TalkWindow` trong `globalgamemanagers.assets`, sau đó quét toàn bộ split APK trong XAPK để vá **tất cả** prefab chứa `TalkWindow` (cả 3 prefab Story/Cutscene/Cheerful Carnival lẫn 3 prefab `UIPartsLive2DTalkWindow` / `UIPartsLive2DAndTalkWindowViewer` / `CharacterArchiveLive2DVoicePlayer` — hoạt động cho JP, EN và các bản cập nhật sau), patch giá trị float mới, cập nhật CRC-32 rồi ký lại đồng bộ toàn bộ gói APK.
- Code mod nằm ở `speed_change.py` (`make_patcher`); phần tải/ký/đóng gói dùng chung ở `pkgcore/`.
