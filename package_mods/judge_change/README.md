# Judge Change (`package_mods/judge_change/`)

Patch `libil2cpp.so` (arm64-v8a) để thay đổi độ rộng cửa sổ judgement (Perfect, Great, Good, Bad). Đã kiểm chứng hoạt động trên bản JP **7.2.0**. Yêu cầu và tham số chung xem tại [package_mods/README.md](../README.md).

> **Lưu ý:** Đổi cửa sổ judgement ảnh hưởng trực tiếp tới điểm số, chỉ nên dùng trên tài khoản phụ.

## Cơ chế

Game lưu các cửa sổ judgement theo số frame (`1/60 s`) và nhân chúng với `1/60` trong `Sekai.MasterIngameJudgeFrame.OnAfterDeserialize`. Mod tìm đúng đoạn lệnh SIMD này theo chữ ký byte để:

- `wide` (mặc định): ghép cửa sổ `Great` vào `Perfect` (nốt thường từ ±41.7 ms lên ±83.3 ms) và kéo `Great` ra hết ranh giới `Bad` (±125 ms). `Good`/`Bad` không còn xuất hiện, ranh giới `Miss` giữ nguyên.
- `scale` + `--scale F`: đổi hằng số `1/60` thành `F * (1/60)`, nhân đều tất cả các cửa sổ (bao gồm cả ranh giới `Miss`) theo hệ số `F` trong khoảng `0.1..8`.

## Cách dùng

```powershell
# Preset wide (mặc định), XAPK JP
uv run package_mods/judge_change/judge_change.py

# Preset scale: nhân toàn bộ cửa sổ với 1.5 (rộng hơn) hoặc 0.8 (hẹp hơn)
uv run package_mods/judge_change/judge_change.py --preset scale --scale 1.5

# Dùng file .xapk có sẵn hoặc bản EN
uv run package_mods/judge_change/judge_change.py --input "D:\game.xapk"
uv run package_mods/judge_change/judge_change.py --region en
```

File xuất ra: `package_mods/judge_change/output/<pkg>_v<ver>_judge_<preset>_signed.xapk`.

Chi tiết mã nguồn xem trong [judge_change.py](judge_change.py) và [pkgcore/binpatch.py](../pkgcore/binpatch.py).
