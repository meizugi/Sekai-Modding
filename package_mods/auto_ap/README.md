# Auto-AP — tự động chơi All Perfect có timing jitter — Mod Package

Patch `libil2cpp.so` (arm64) trong XAPK để tự động đánh All Perfect (AP) có độ lệch thời gian ngẫu nhiên (timing jitter) nằm trong cửa sổ Perfect ngay khi bạn vào bài hát thường, rồi zipalign + ký lại và đóng gói `.xapk`. Đây là một [mod package](../README.md): cần **Java**, cài bằng **SAI**.

## Điểm chính

- **Không tốn lượt Auto-Live:** mod thay thế trực tiếp `LiveLogic::OnInput` khi bạn vào bài hát thường (`isAuto = false`), nên hoạt động ở chế độ chơi thường mà không tiêu lượt Auto-Live và vẫn tính kết quả clear/FC/AP như đánh tay.
- **Timing jitter trong cửa sổ Perfect:** mỗi nốt nhận độ sớm ngẫu nhiên theo phân phối tam giác trong `0..--jitter-ms` (mặc định `20 ms`), đổi theo từng bài/lần chạy. Giữ `shiftedTime >= realTime` tránh lỡ tick hold/trace (`ConnectionNote`/`LongHoldCombo` vốn không có dung sai trễ), đồng thời lượng tử hóa khung hình 60 Hz (`16.7 ms`) tạo độ lệch thực trải đều cả hai phía Fast/Late trong `[-16.7 ms, +20 ms]` (luôn sâu trong cửa sổ Perfect `±41.7 ms`).
- **Phân bổ `JustPerfect` / `Perfect` (Fast/Late) tự nhiên:** mỗi nốt ghi `OffsetJudgeTime` thực và gán `JustPerfect` (`|offset| <= 8.33 ms`) hoặc `Perfect` (`Fast`/`Late`) giống đánh tay.
- **Tự cộng `TapCount`:** tăng `LiveLogic.TapCount` theo từng nốt tap/flick/trace/đầu long note thay vì để `tapCount = 0` như khi chỉ gọi `AutoJudgment` thô.
- **Khớp chữ ký chặt (`pkgcore/binpatch.py`):** mọi vị trí patch (6 điểm trong `libil2cpp.so`, đã xác nhận trên `com.sega.pjsekai` `7.1.1` build `300132`) đều tìm theo chữ ký byte duy nhất; nếu bản game mới đổi code, tool từ chối build thay vì patch sai địa chỉ.

## Chạy

```powershell
# Mặc định: jitter +-18 ms, dùng XAPK JP trong cache hoặc tự tải bản mới nhất
uv run package_mods/auto_ap/auto_ap.py

# Jitter chặt hơn (+-12 ms) hoặc tắt jitter (0 ms)
uv run package_mods/auto_ap/auto_ap.py --jitter-ms 12
uv run package_mods/auto_ap/auto_ap.py --jitter-ms 0

# Dùng file .xapk có sẵn trên máy
uv run package_mods/auto_ap/auto_ap.py --input "D:\com.sega.pjsekai.xapk"
```

Kết quả mặc định: `package_mods/auto_ap/output/<package>_v<phiên bản>_auto_ap_j<jitter>ms_signed.xapk` → cài bằng SAI. Xem thêm tùy chọn chung ở [package_mods/README.md](../README.md#cách-chạy-chung).
