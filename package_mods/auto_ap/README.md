# Auto-AP (`package_mods/auto_ap/`)

Patch `libil2cpp.so` (arm64-v8a) để tự đánh **All Perfect (AP)** có timing jitter trong cửa sổ Perfect khi vào bài hát thường (không dùng lượt Auto-Live và vẫn tăng `TapCount`). Mọi offset/vtable được tự phân giải từ `global-metadata.dat` của từng phiên bản game. Yêu cầu và tham số chung xem tại [package_mods/README.md](../README.md).

## Cơ chế

- Patch tại chỗ `LiveLogic::OnInput` bằng vòng lặp ARM64 tự sinh: quét trước các nốt trong cửa sổ `45 ms`, gán độ lệch thời gian tam giác `0..jitter_ms` (để khi chạy ở 60 FPS kết quả phân bố quanh tâm ~`+1.7 ms`, nằm gọn trong cửa sổ Perfect ±41.67 ms), gọi xử lý auto-judge và cộng `TapCount` cho nốt tap/flick/trace/hold-start.
- Patch 5 điểm trong `*Note::AutoJudgment` (`NoteBase`, `LongNote`, `ConnectionNote`, `LongHoldCombo`) để giữ nguyên `Perfect`/`JustPerfect` và `OffsetJudgeTime` thay vì đánh dấu `NoteResult.Auto`.

## Cách dùng

```powershell
# Mặc định: jitter 20 ms, XAPK JP
uv run package_mods/auto_ap/auto_ap.py

# Tùy chỉnh biên độ jitter (0..32 ms)
uv run package_mods/auto_ap/auto_ap.py --jitter-ms 12
uv run package_mods/auto_ap/auto_ap.py --jitter-ms 0

# Dùng file .xapk có sẵn
uv run package_mods/auto_ap/auto_ap.py --input "D:\com.sega.pjsekai.xapk"
```

- File xuất ra: `package_mods/auto_ap/output/<pkg>_v<ver>_auto_ap_j<jitter>ms_signed.xapk`.
- Nếu cài trên giả lập (như LDPlayer) mà `adb install-multiple` báo lỗi ghi file lớn, giải nén 3 APK đẩy vào `/data/local/tmp/` rồi cài bằng `pm install-create`, `pm install-write`, `pm install-commit`.

Chi tiết mã nguồn xem trong [auto_ap.py](auto_ap.py) và [pkgcore/il2cpp.py](../pkgcore/il2cpp.py).
