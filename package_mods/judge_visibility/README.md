# Mod Ẩn/Hiện Judgement & Fast/Late — `package_mods/judge_visibility/`

Tùy chỉnh độc lập hai lớp hiển thị trong lúc chơi Live mà không sửa `JudgeAtlas` gốc hay thay đổi điểm số / combo / HP:

1. **Ẩn chữ judgement bất kỳ** (`--hide`): chọn bất kỳ tổ hợp nào trong `miss`, `bad`, `good`, `great`, `perfect`, `critical` (`JustPerfect`), `auto`, hoặc `all`. Patch trực tiếp `Sekai.JudgmentView::Start` thành `null` cho từng cấp đã chọn (khi chạm vẫn xóa ngay chữ judgement cũ trên màn hình).
2. **Bật / tắt nhãn `FAST` / `LATE` cho từng cấp judgement bất kỳ** (`--fast-late`, `--show-fast-late`, `--hide-fast-late`): thay cổng kiểm tra `Sekai.JudgmentDescriptionView::Excute` bằng bitmask ARM64 3 lệnh chính xác cho mọi tổ hợp con của 7 cấp judgement.

> Lưu ý: trong game gốc, `critical` (`NoteResult.JustPerfect`) có nửa cửa sổ mặc định ±8.33 ms. Nếu muốn chỉnh ngưỡng tách `critical` vs `perfect` (VD ±16.67 ms) hoặc thêm âm thanh riêng cho `critical`, hãy kết hợp với [`crit_perfect/`](../crit_perfect/) qua `--input`.

## Ví dụ

```powershell
# 1. Ẩn chữ PERFECT & CRITICAL, chỉ hiện FAST/LATE trên Perfect thường (và Bad/Good/Great gốc):
uv run package_mods/judge_visibility/judge_visibility.py --hide perfect,critical --show-fast-late perfect

# 2. Ẩn toàn bộ chữ judgement, chỉ hiện FAST/LATE cho Great & Perfect:
uv run package_mods/judge_visibility/judge_visibility.py --hide all --fast-late great,perfect

# 3. Giữ toàn bộ chữ gốc nhưng chỉ hiện FAST/LATE trên Great (ẩn FAST/LATE trên Good/Bad):
uv run package_mods/judge_visibility/judge_visibility.py --hide-fast-late good,bad

# 4. Kết hợp với crit_perfect (cửa sổ ±16.67 ms + SE riêng, giữ JudgeAtlas gốc) & mở khóa nền 0%:
uv run package_mods/crit_perfect/crit_perfect.py --style none --crit-se --no-fast-late-perfect -o step1.xapk
uv run package_mods/judge_visibility/judge_visibility.py --hide perfect,critical --show-fast-late perfect --input step1.xapk -o step2.xapk
uv run package_mods/uncap_background_brightness/uncap_background_brightness.py --min 0 --input step2.xapk
```
