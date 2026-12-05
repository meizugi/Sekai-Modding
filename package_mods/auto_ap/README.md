# Auto-AP — tự động đánh All Perfect có timing jitter — Mod Package

Patch `libil2cpp.so` (arm64-v8a) trong XAPK để tự động đánh **All Perfect (AP)** có độ lệch thời gian ngẫu nhiên (timing jitter) nằm trong cửa sổ Perfect ngay khi bạn vào bài hát thường, rồi zipalign + ký lại và đóng gói `.xapk`. Đây là một [mod package](../README.md): cần **Java**, cài bằng **SAI** (hoặc `adb` trên giả lập).

## Điểm chính

- **Không tốn lượt Auto-Live:** mod thay thế trực tiếp `Sekai.Core.Live.LiveLogic::OnInput` (chạy khi bạn chơi thường với `isAuto = false`), nên hoạt động ở các chế độ chơi thường mà không tiêu lượt Auto-Live và tính kết quả clear/FC/AP như đánh tay.
- **Timing jitter trong cửa sổ Perfect:** mỗi nốt nhận độ sớm (`lead`) ngẫu nhiên theo phân phối tam giác trong `0..--jitter-ms` (mặc định `20 ms`), seed đổi theo từng lần chạy từ địa chỉ ASLR của `LiveLogic` / `noteArray` kết hợp `NoteBase.Id`.
- **Không lỡ tick hold và nốt trace:** giữ `shiftedTime = realTime + lead >= realTime` vì `ConnectionNote::Excute` và `LongHoldCombo::Excute` có dung sai trễ `0 ms` (chậm hơn `realTime` 1 khung hình sẽ thành `Miss`). Nhờ lượng tử hóa khung hình 60 Hz (`16.7 ms`), độ lệch thực vẫn trải tự nhiên cả hai phía Fast và Late quanh `0 ms`.
- **Ghi `OffsetJudgeTime` và `JustPerfect` / `Perfect` tự nhiên:** ghi độ lệch thực `note.time - realTime` và phân loại `JustPerfect` (`|offset| <= 8.33 ms`, `Just`) hoặc `Perfect` (`Fast` / `Late`) thay vì gán cứng `NoteResult.Auto`.
- **Spoof `TapCount`:** cộng `LiveLogic.TapCount` (`+0x100`) một lần cho mỗi nốt tap, flick, trace hoặc đầu long note vừa được chấm (bỏ qua khung hình giữ hold, tick giữa, thả đuôi và guide), tránh gửi `tapCount = 0` trong request kết thúc bài.
- **Khớp chữ ký chặt (`pkgcore/binpatch.py`):** mọi vị trí patch đều tìm theo chữ ký byte duy nhất; nếu bản game mới đổi code, tool từ chối build thay vì đoán địa chỉ.

## Chạy

```powershell
# Mặc định: jitter 20 ms, dùng XAPK JP trong cache hoặc tự tải bản mới nhất
uv run package_mods/auto_ap/auto_ap.py

# Jitter chặt hơn (12 ms) hoặc tắt jitter (0 ms)
uv run package_mods/auto_ap/auto_ap.py --jitter-ms 12
uv run package_mods/auto_ap/auto_ap.py --jitter-ms 0

# Dùng file .xapk có sẵn trên máy
uv run package_mods/auto_ap/auto_ap.py --input "D:\com.sega.pjsekai.xapk"
```

Kết quả mặc định: `package_mods/auto_ap/output/<package>_v<phiên bản>_auto_ap_j<jitter>ms_signed.xapk` → cài bằng SAI. Xem thêm tùy chọn chung (`--region`, `--refresh`, `--output`, `--keystore`...) ở [package_mods/README.md](../README.md#cách-chạy-chung).

## Tham số `--jitter-ms`

Cửa sổ Perfect hẹp nhất của game là nốt thường (`±2.5 frame = ±41.67 ms`). Giá trị `--jitter-ms` nằm trong `0..32`:

| `--jitter-ms` | Lead mục tiêu | Độ lệch thực ở 60 FPS (ước tính) | Độ lệch thực ở 120 FPS (ước tính) |
| :--- | :--- | :--- | :--- |
| `0` | `0 ms` | `-16.7 .. 0 ms` | `-8.3 .. 0 ms` |
| `12` | `0 .. 12 ms` | `-16.7 .. +12 ms` | `-8.3 .. +12 ms` |
| `20` *(mặc định)* | `0 .. 20 ms` | `-16.7 .. +20 ms` *(tâm ~`+1.7 ms`)* | `-8.3 .. +20 ms` *(tâm ~`+5.8 ms`)* |
| `32` *(tối đa)* | `0 .. 32 ms` | `-16.7 .. +32 ms` | `-8.3 .. +32 ms` |

## Cách hoạt động

Mod áp dụng 6 patch ARM64 vào `lib/arm64-v8a/libil2cpp.so` (đã xác nhận trên `com.sega.pjsekai` `7.1.1` build `300132`, Unity `2022.3.62f2`):

| Vị trí | File offset (7.1.1) | Thay đổi |
| :--- | :--- | :--- |
| `LiveLogic::OnInput` | `0x05473070` | Thay bằng vòng lặp ARM64 position-independent (138 lệnh, 552 byte): quét `noteArray` với lookahead `45 ms`, tính lead tam giác theo nốt, điền `OffsetJudgeTime` + `JudgeInfo` cho nốt và `LongNote.childNote`, gọi ảo `AutoJudgment(&shiftedFrameInfo)` và cộng `TapCount`. |
| `NoteBase::AutoJudgment` | `0x0509f078` | Giữ nguyên `JudgeInfo` đã điền nếu `Result >= 7` (`Perfect`/`JustPerfect`), fallback về `(JustPerfect=8, Just=3)` thay vì `NoteResult.Auto (4)`. |
| `LongNote::AutoJudgment` (JudgeInfo) | `0x0509dfe4` | Giữ nguyên `JudgeInfo` đã điền thay vì ghi đè `NoteResult.Auto (4)`. |
| `LongNote::AutoJudgment` (Offset) | `0x0509e080` | Thay `str wzr, [x19, #0x8c]` bằng `nop` để giữ nguyên `OffsetJudgeTime`. |
| `ConnectionNote::AutoJudgment` | `0x05097510` | Đổi `NoteResult.Auto (4)` → `NoteResult.JustPerfect (8)` giống khi đánh tay. |
| `LongHoldCombo::AutoJudgment` | `0x0509c424` | Đổi `NoteResult.Auto (4)` → `NoteResult.JustPerfect (8)` giống khi đánh tay. |

## Cài lên giả lập (LDPlayer / ADB)

Nếu cài trên LDPlayer bằng `adb install-multiple` bị lỗi `failed to write` với file `UnityDataAssetPack.apk` (>300 MB), giải nén 3 file `.apk` trong `.xapk` rồi đẩy vào `/data/local/tmp/` và cài qua `pm install-create` / `pm install-write` / `pm install-commit`.

## Lưu ý

- Luôn build từ XAPK **đúng bản game đang chạy trên server** (`com.sega.pjsekai` `7.1.1` build `300132` trở đi nếu chữ ký vẫn khớp; bản mới đổi code sẽ báo lỗi khi build).
- Bản mod được ký lại bằng debug keystore cục bộ nên áp dụng cùng các hạn chế về Google Sign-In / Play Billing / Play Integrity nêu ở [package_mods/README.md](../README.md#hạn-chế).
