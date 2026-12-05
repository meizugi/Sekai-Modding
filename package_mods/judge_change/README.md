# Judge Change — Mod Package *(thử nghiệm)*

Patch `libil2cpp.so` (arm64-v8a) để đổi cửa sổ judgement (Perfect / Great / Good / Bad). Yêu cầu và tham số chung xem [package_mods/README.md](../README.md).

> **Lưu ý:** đổi judgement ảnh hưởng điểm số — chỉ thử trên tài khoản phụ.

## Cách dùng

```powershell
# Preset wide (mặc định), XAPK JP mới nhất
uv run package_mods/judge_change/judge_change.py

# Preset scale: nhân mọi cửa sổ (cả Miss) với hệ số --scale (0.1..8)
uv run package_mods/judge_change/judge_change.py --preset scale --scale 1.5

# Dùng file .xapk có sẵn / bản EN
uv run package_mods/judge_change/judge_change.py --input "D:\game.xapk"
uv run package_mods/judge_change/judge_change.py --region en
```

| Preset | Tác dụng |
| :--- | :--- |
| `wide` *(mặc định)* | Perfect = Perfect + Great gốc, Great = tới hết Bad gốc; ranh giới Miss giữ nguyên |
| `scale` + `--scale F` | Nhân toàn bộ cửa sổ (kể cả Miss) với `F` (`0.1`–`8`) |

File xuất ra: `package_mods/judge_change/output/<package>_v<phiên bản>_judge_<preset>_signed.xapk` → cài bằng SAI.

## Chi tiết kỹ thuật

Xem trực tiếp [`judge_change.py`](judge_change.py) và [`pkgcore/binpatch.py`](../pkgcore/binpatch.py).
