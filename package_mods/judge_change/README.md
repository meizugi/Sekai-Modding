# Judge Change — đổi cửa sổ judgement (thử nghiệm) — Mod Package

Patch `libil2cpp.so` (arm64) trong XAPK để đổi cửa sổ judgement (Perfect / Great / Good / Bad), rồi zipalign + ký lại và đóng gói `.xapk`. Đây là một [mod package](../README.md): cần **Java**, cài bằng **SAI**.

> **Cảnh báo:** đổi judgement ảnh hưởng điểm số. Chỉ thử trên **tài khoản phụ**; dùng ở event / rank / multiplayer có thể bị khóa tài khoản.

## Chạy

```powershell
# preset wide, XAPK JP mới nhất (tự tải)
uv run package_mods/judge_change/judge_change.py

# nhân mọi cửa sổ với 1.5
uv run package_mods/judge_change/judge_change.py --preset scale --scale 1.5

# dùng file .xapk có sẵn / bản EN
uv run package_mods/judge_change/judge_change.py --input "D:\game.xapk"
uv run package_mods/judge_change/judge_change.py --region en
```

Kết quả: `package_mods/judge_change/output/<package>_v<phiên bản>_judge_<preset>_signed.xapk` → cài bằng SAI. Các tùy chọn chung xem [package_mods/README.md](../README.md#cách-chạy-chung).

## Preset

| Preset | Tác dụng |
| :--- | :--- |
| `wide` *(mặc định)* | **Perfect** = mép **Great** gốc (Perfect + Great), **Great** = mép **Bad** gốc. Good/Bad không còn xuất hiện; ngoài cửa sổ Bad vẫn là Miss như cũ |
| `scale` + `--scale F` | Nhân **mọi** cửa sổ với `F` (`0.1`–`8`). Ranh giới Miss cũng bị nhân theo. `F = 1.5` rộng gấp rưỡi, `F = 0.8` hẹp lại |

Ví dụ nốt thường (đơn vị gốc 1 frame = 1/60 s):

| | Gốc | `wide` | `scale 1.5` |
| :--- | :--- | :--- | :--- |
| Perfect | ±41.7 ms | ±83.3 ms | ±62.5 ms |
| Great | ±83.3 ms | ±125 ms | ±125 ms |
| Good | ±108.3 ms | — | ±162.5 ms |
| Bad / Miss từ | ±125 ms | ±125 ms | ±187.5 ms |

Các loại nốt khác (flick, long end, critical...) có cửa sổ riêng và được xử lý theo từng loại, từng phía sớm/muộn.

## Cách hoạt động

- Bảng `ingameJudgeFrames` (master data từ server) tính bằng **frame**; client nhân với `1/60` để ra giây rồi so độ lệch cú chạm lần lượt với Perfect → Great → Good → Bad, ngoài Bad là Miss.
- Tool sửa vài lệnh ARM64 ở đoạn nhân đó. Vị trí được tìm bằng **chữ ký lệnh** (`pkgcore/binpatch.py`), không phụ thuộc địa chỉ, nên dùng được trên các bản game mới miễn là code không đổi. Nếu chữ ký không khớp đúng 1 chỗ, tool **từ chối build** thay vì patch bừa.
- Mỗi preset là một `BinaryPatch` khai báo trong `judge_change.py` (`preset_wide`, `preset_scale`), thêm preset mới chỉ cần thêm một hàm tương tự.

## Lưu ý

- Luôn dùng XAPK **đúng bản game đang chạy trên server** (tên file kết quả có ghi phiên bản).
- Chưa kiểm tra mọi chế độ chơi; kết quả điểm số/xếp hạng do server ghi nhận có thể bị đối chiếu.
