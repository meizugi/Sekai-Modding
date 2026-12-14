# Judge Visibility (`package_mods/judge_visibility/`)

Tùy chỉnh ẩn/hiện chữ judgement và nhãn `FAST`/`LATE` độc lập cho từng cấp judgement trong `libil2cpp.so`. Không đụng vào `JudgeAtlas`, không đổi cửa sổ timing hay điểm số/combo/HP. Yêu cầu và tham số chung xem tại [package_mods/README.md](../README.md).

## Cơ chế

1. **Ẩn chữ judgement (`--hide`):** patch `Sekai.JudgmentView::Start` để đăng ký `null` (`mov x2, xzr`) cho các `NoteResult` được chọn. Khi chạm vào cấp judgement bị ẩn, `JudgmentView.Excute` vẫn chạy bình thường nên chữ judgement cũ (VD `GREAT`) bị xóa ngay lập tức thay vì kẹt trên màn hình.
2. **Bật/tắt `FAST`/`LATE` theo từng cấp (`--fast-late`, `--show-fast-late`, `--hide-fast-late`):** thay cổng kiểm tra khoảng 3 lệnh trong `Sekai.JudgmentDescriptionView::Excute` bằng phép kiểm tra bitmask 3 lệnh (`mov w8, #mask; lsr w8, w8, w20; tbz w8, #0, ret`), hỗ trợ mọi tổ hợp con trong 7 cấp judgement.

Tên judgement hợp lệ: `miss`, `bad`, `good`, `great`, `perfect`, `critical` (`NoteResult.JustPerfect`), `auto`, `all` (và `none` cho `--fast-late`).

> Trong game gốc, `critical` (`JustPerfect`) có nửa cửa sổ ±8.33 ms. Nếu muốn chỉnh ngưỡng tách `critical` vs `perfect` (VD ±16.67 ms) hoặc gán SE riêng cho `critical`, hãy ghép thêm với [`crit_perfect/`](../crit_perfect/) qua `--input`.

## Cách dùng

```powershell
# Ẩn chữ PERFECT và CRITICAL, chỉ hiện FAST/LATE trên Perfect thường (giữ Bad/Good/Great gốc)
uv run package_mods/judge_visibility/judge_visibility.py --hide perfect,critical --show-fast-late perfect

# Ẩn toàn bộ chữ judgement, chỉ giữ FAST/LATE cho Great và Perfect
uv run package_mods/judge_visibility/judge_visibility.py --hide all --fast-late great,perfect

# Giữ nguyên chữ gốc, tắt FAST/LATE trên Good và Bad (chỉ hiện FAST/LATE cho Great)
uv run package_mods/judge_visibility/judge_visibility.py --hide-fast-late good,bad
```

File xuất ra: `package_mods/judge_visibility/output/<pkg>_v<ver>_judge_vis_signed.xapk`.
