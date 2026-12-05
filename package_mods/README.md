# Mod Package — `package_mods/`

Các mod **sửa trực tiếp gói game `.xapk`** rồi ký lại, chỉ dùng qua **CLI**. Cài bằng **SAI (Split APKs Installer)** hoặc XAPK Installer, không cần quyền `Android/data`, Shizuku hay Root.

| Mod | Sửa gì | Hướng dẫn |
| :--- | :--- | :--- |
| `speed_change/` | Asset: tốc độ chạy chữ hội thoại (`TalkWindow`) | [speed_change/README.md](speed_change/README.md) |
| `font_patch/` | Asset: font tiếng Việt/Latin (+ tuỳ chọn gộp tốc độ chữ) | [font_patch/README.md](font_patch/README.md) |
| `judge_change/` | Code: cửa sổ judgement trong `libil2cpp.so` *(thử nghiệm)* | [judge_change/README.md](judge_change/README.md) |
| `auto_ap/` | Code: tự đánh All Perfect có timing jitter + spoof `TapCount` trong `libil2cpp.so` | [auto_ap/README.md](auto_ap/README.md) |

> Mod Asset (font bundle, story) nằm ở [`asset_mods/`](../asset_mods/) và có GUI (`uv run app.py`).

---

## Yêu cầu

1. Đã cài `uv` (xem [README gốc](../README.md)).
2. **Java (JRE/JDK 8+)** để ký APK bằng `uber-apk-signer`. Chưa có thì chạy rồi mở lại PowerShell:
   ```powershell
   winget install EclipseAdoptium.Temurin.21.JRE
   ```
3. Khoảng 1 GB trống (XAPK ~480 MB + thư mục tạm, tự xóa sau khi xong).

## Cách chạy chung

Mọi mod dùng cùng một bộ tùy chọn nguồn/đầu ra/ký:

| Tham số | Công dụng |
| :--- | :--- |
| `--region jp\|en` | Server game (mặc định `jp`) |
| `--input FILE.xapk` | Dùng file `.xapk` có sẵn thay vì tự tải |
| `--output`, `-o FILE.xapk` | Đường dẫn file xuất ra |
| `--refresh` | Tải lại XAPK mới nhất (dùng khi game vừa cập nhật) |
| `--keep-work` | Giữ thư mục tạm `work/` để kiểm tra |
| `--keystore`, `--ks-alias`, `--ks-pass`, `--ks-key-pass` | Ký bằng keystore riêng thay cho debug keystore |

- Mặc định tool **tự tải XAPK mới nhất từ APKPure** và lưu ở `package_mods/cache/` (dùng chung cho mọi mod), kèm `uber-apk-signer` ở `package_mods/tools/`. Hai thư mục này không nằm trong git.
- Mỗi mod ghi kết quả vào `package_mods/<mod>/output/<package>_v<phiên bản game>_<mod>_signed.xapk`. Tên file có **phiên bản game** (đọc từ `manifest.json`) để biết bản mod ứng với bản game nào. Luôn dùng bản XAPK đúng với bản game đang chạy trên server.
- Mọi mod ký bằng cùng một debug keystore (`~/.android/debug.keystore`), nên các bản mod của cùng một máy tính cài đè lên nhau được.

## Cài lên Android

1. Chép file `.xapk` sang điện thoại, cài bằng **SAI** → **Install APKs** → chọn file.
2. **Lần đầu** chuyển từ bản gốc (CH Play / QooApp) sang bản mod: khác chữ ký nên phải **gỡ game gốc trước** (nhớ liên kết tài khoản / lưu Transfer ID!, xem thêm [Hạn chế](#hạn-chế)), trừ khi máy có Root + LSPosed + Core Patch.
3. **Từ lần thứ 2**: cài đè trực tiếp, không mất dữ liệu.

## Hạn chế

Bản mod package được **ký lại bằng debug keystore của máy bạn** (khác chữ ký của SEGA) và không cài từ Google Play. Google Sign-In, Play Games và Play Billing đối chiếu package name cùng chữ ký ứng dụng với bản SEGA đã đăng ký, nên:

| Tính năng trong game | Trên bản mod |
| :--- | :--- |
| Đăng nhập / liên kết tài khoản **Google** (Play Games) | **Không dùng được** |
| Mua hàng bằng **Google Play** (nạp tiền) | **Không mua được** |
| Đăng nhập bằng **Transfer ID** (ID + mật khẩu chuyển tài khoản của game) | Dùng được, không phụ thuộc Google |
| Ứng dụng Google Play Store và các app khác trên máy | Không ảnh hưởng |

- **Đặt Transfer ID và lưu lại trước khi gỡ bản gốc.** Nếu tài khoản chỉ liên kết Google, bạn sẽ không vào lại được từ bản mod.
- Cần liên kết Google hoặc nạp tiền thì dùng **bản gốc**. Tài khoản nằm trên server nên không mất khi đổi bản, nhưng đổi giữa bản gốc và bản mod phải **gỡ cài đặt** (khác chữ ký) và dữ liệu đã tải về máy sẽ mất.
- Game còn gửi **Play Integrity token** lên server khi xử lý tài khoản (`UserAccountManager`). Bản ký lại, cài ngoài Google Play không được Google xác nhận là bản chính hãng. Chưa rõ server xử lý token này ra sao.
- Không có cách giữ chữ ký gốc vì cần khóa riêng của SEGA. Máy Root có LSPosed + Core Patch (giả chữ ký) có thể khác, chưa được kiểm tra.

> Các thư viện Google và lớp `PlayIntegrityService` nói trên đã được xác nhận có trong XAPK 7.1.0. Việc đăng nhập/mua hàng bị lỗi trên bản ký lại là hành vi chuẩn của Android/Google, chưa được thử đầy đủ trên game.

---

## Cách hoạt động

```text
package_mods/
├── pkgcore/            # lõi dùng chung (không có CLI)
│   ├── xapk.py         #   tải/cache XAPK, giải nén, zipalign + ký, đóng gói, tùy chọn CLI chung
│   ├── zipio.py        #   ghi đè entry trong APK (tại chỗ nếu được, hoặc dựng lại)
│   └── binpatch.py     #   patch khai báo theo "chữ ký" cho thư viện native
├── speed_change/       # mod: tốc độ chữ
├── font_patch/         # mod: font
├── judge_change/       # mod: judgement
└── auto_ap/            # mod: tự đánh Auto-AP có timing jitter
```

Một mod chỉ cần khai báo **sửa gì** dưới dạng một *patcher*: hàm nhận thư mục chứa các split APK đã giải nén và sửa tại chỗ. Phần còn lại do `pkgcore.xapk.build_modded_xapk` làm:

```text
[1/5] kiểm tra Java + uber-apk-signer   [4/5] zipalign + ký mọi split bằng cùng một key
[2/5] lấy XAPK nguồn (tải / --input)    [5/5] đóng gói lại thành .xapk
[3/5] giải nén + chạy các patcher
```

Vì mọi patcher chạy trên cùng thư mục đã giải nén, **nhiều mod gộp được vào một file `.xapk`** (ví dụ `font_patch --speed-ms 35` chạy patcher của font rồi patcher của tốc độ chữ).

### Viết một mod package mới

**Sửa asset trong một split APK** (ví dụ đổi một file trong `UnityDataAssetPack.apk`):

```python
from pkgcore import xapk, zipio

def patcher(extract_dir):
    apk = extract_dir / "UnityDataAssetPack.apk"
    zipio.replace_entries(apk, {"assets/bin/Data/<tên>": new_bytes})
```

**Patch mã máy trong thư viện native** — khai báo bằng *chữ ký* (byte cần tìm) và *thay thế* (cùng độ dài). Chữ ký phải khớp **đúng 1 chỗ**, nếu không tool từ chối build thay vì đoán mò:

```python
from pkgcore import binpatch, xapk
from pkgcore.binpatch import BinaryPatch, arm64

patch = BinaryPatch(
    name="my-patch",
    signature=arm64(0xAD410660, 0x52911128),     # các lệnh ARM64 cần tìm
    replacement=arm64(0xAD410660, 0x52800028),   # thay bằng
)

def patcher(extract_dir):
    binpatch.patch_split_apks(extract_dir, "lib/arm64-v8a/libil2cpp.so", patch)
```

Sau đó ghép lại:

```python
toolchain = xapk.prepare_toolchain()
source = xapk.resolve_source(args)             # --input hoặc tự tải theo --region
xapk.build_modded_xapk(source, output, [patcher], work_dir=WORK_DIR,
                       toolchain=toolchain, sign=xapk.sign_options_from_args(args))
```

`xapk.add_common_args(parser, "...")` thêm sẵn các tùy chọn chung ở bảng trên. Xem `judge_change/judge_change.py` (mod nhỏ nhất) làm mẫu.
