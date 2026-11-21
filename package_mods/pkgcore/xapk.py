"""XAPK pipeline shared by every package mod.

A package mod only describes WHAT to change inside the unpacked split APKs, as a *patcher*:
``Callable[[Path], None]`` that receives the directory holding the extracted ``*.apk`` files
and modifies them in place. The pipeline does the rest::

    [1/5] toolchain (Java + uber-apk-signer)   [4/5] zipalign + sign every split with one key
    [2/5] get the source XAPK (download/cache)  [5/5] repack a ready-to-install .xapk
    [3/5] unpack + run the patchers

Minimal mod::

    from pkgcore import xapk

    args = parser.parse_args()
    toolchain = xapk.prepare_toolchain()
    source = xapk.resolve_source(args)
    xapk.build_modded_xapk(source, output, [my_patcher], work_dir=WORK_DIR,
                           toolchain=toolchain, sign=xapk.sign_options_from_args(args))
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Optional, Sequence


def setup_console() -> None:
    """Ensure UTF-8 output on Windows consoles."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


setup_console()

PKG_DIR = Path(__file__).resolve().parents[1]          # package_mods/
CACHE_DIR = PKG_DIR / "cache"                          # downloaded XAPKs (shared by all mods)
TOOLS_DIR = PKG_DIR / "tools"                          # uber-apk-signer.jar (shared by all mods)

REGIONS = {
    "jp": {
        "package": "com.sega.pjsekai",
        "url": "https://d.apkpure.net/b/XAPK/com.sega.pjsekai?version=latest",
        "label": "JP (com.sega.pjsekai)",
    },
    "en": {
        "package": "com.sega.ColorfulStage.en",
        "url": "https://d.apkpure.net/b/XAPK/com.sega.ColorfulStage.en?version=latest",
        "label": "EN (com.sega.ColorfulStage.en)",
    },
}

UBER_SIGNER_VERSION = "1.3.0"
UBER_SIGNER_JAR = TOOLS_DIR / f"uber-apk-signer-{UBER_SIGNER_VERSION}.jar"
UBER_SIGNER_URL = (
    f"https://github.com/patrickfav/uber-apk-signer/releases/download/"
    f"v{UBER_SIGNER_VERSION}/uber-apk-signer-{UBER_SIGNER_VERSION}.jar"
)

HTTP_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
}

Patcher = Callable[[Path], None]


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class SignOptions:
    """Custom signing key (default: uber-apk-signer's debug keystore, ``~/.android/debug.keystore``)."""
    keystore: Optional[str] = None
    ks_alias: Optional[str] = None
    ks_pass: Optional[str] = None
    ks_key_pass: Optional[str] = None


@dataclass(frozen=True)
class Toolchain:
    java: str
    signer_jar: Path


@dataclass(frozen=True)
class SourceXapk:
    path: Path
    package: str
    version: str = ""         # manifest "version_name", e.g. "7.1.0"
    version_code: str = ""

    @property
    def tag(self) -> str:
        """Short label for file names, e.g. ``com.sega.pjsekai_v7.1.0``."""
        return f"{self.package}_v{self.version}" if self.version else self.package

    def describe(self) -> str:
        return f"{self.package} {self.version} (code {self.version_code})" if self.version else self.package


# ---------------------------------------------------------------------------
# Toolchain
# ---------------------------------------------------------------------------

def check_java() -> str:
    """Verify Java runtime is installed and return path to java executable."""
    java_path = shutil.which("java")
    if not java_path:
        print(
            "[LỖI] Không tìm thấy Java (JRE/JDK) trên máy.\n"
            "Java là bắt buộc để chạy uber-apk-signer ký số file APK.\n\n"
            "Cài nhanh trên Windows bằng PowerShell:\n"
            "    winget install EclipseAdoptium.Temurin.21.JRE\n\n"
            "Sau khi cài xong, mở lại PowerShell và chạy lại lệnh này.",
            file=sys.stderr,
        )
        sys.exit(1)
    return java_path


def ensure_uber_signer() -> Path:
    """Download uber-apk-signer jar if not already cached in package_mods/tools/."""
    if UBER_SIGNER_JAR.exists() and UBER_SIGNER_JAR.stat().st_size > 1_000_000:
        return UBER_SIGNER_JAR

    TOOLS_DIR.mkdir(parents=True, exist_ok=True)
    tmp_path = UBER_SIGNER_JAR.with_suffix(".jar.part")
    print(f"[1/5] Đang tải uber-apk-signer v{UBER_SIGNER_VERSION}...")
    req = urllib.request.Request(UBER_SIGNER_URL, headers=HTTP_HEADERS)
    with urllib.request.urlopen(req) as resp, open(tmp_path, "wb") as f:
        shutil.copyfileobj(resp, f)
    tmp_path.replace(UBER_SIGNER_JAR)
    print(f"      Đã lưu: {UBER_SIGNER_JAR}")
    return UBER_SIGNER_JAR


def prepare_toolchain() -> Toolchain:
    """Fail fast (before any heavy work) if Java or the signer is unavailable."""
    return Toolchain(java=check_java(), signer_jar=ensure_uber_signer())


# ---------------------------------------------------------------------------
# Source XAPK
# ---------------------------------------------------------------------------

def read_manifest(xapk_path: Path) -> Dict[str, object]:
    """Return the XAPK ``manifest.json`` as a dict (empty dict if missing/unreadable)."""
    try:
        with zipfile.ZipFile(xapk_path, "r") as zf:
            return json.loads(zf.read("manifest.json").decode("utf-8-sig"))
    except Exception:
        return {}


def download_xapk(region: str, force_refresh: bool = False) -> Path:
    """Download latest XAPK from APKPure if not cached locally (package_mods/cache/)."""
    import requests  # imported lazily: only needed when downloading

    info = REGIONS[region]
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    xapk_path = CACHE_DIR / f"{info['package']}.xapk"

    if xapk_path.exists() and not force_refresh:
        if zipfile.is_zipfile(xapk_path) and xapk_path.stat().st_size > 50 * 1024 * 1024:
            size_mb = xapk_path.stat().st_size / (1024 * 1024)
            print(f"[2/5] Dùng lại XAPK đã tải sẵn: {xapk_path.name} ({size_mb:.1f} MB)")
            print("      (Thêm --refresh nếu game vừa update phiên bản mới)")
            return xapk_path
        print("[!] File XAPK trong cache bị lỗi/chưa tải xong, sẽ tải lại...")

    url = info["url"]
    tmp_path = xapk_path.with_suffix(".xapk.part")
    print(f"[2/5] Đang tải XAPK bản {info['label']} từ APKPure...")

    with requests.get(url, headers=HTTP_HEADERS, stream=True, allow_redirects=True, timeout=60) as r:
        r.raise_for_status()
        total = int(r.headers.get("Content-Length", 0))
        downloaded = 0
        t0 = time.time()
        last_print = 0.0

        with open(tmp_path, "wb") as f:
            for chunk in r.iter_content(chunk_size=1024 * 1024):
                if not chunk:
                    continue
                f.write(chunk)
                downloaded += len(chunk)
                now = time.time()
                if now - last_print >= 0.5 or (total and downloaded >= total):
                    elapsed = max(now - t0, 0.01)
                    speed_mbs = downloaded / (1024 * 1024) / elapsed
                    if total:
                        pct = downloaded / total * 100
                        msg = (
                            f"\r      {downloaded / (1024*1024):6.1f} / "
                            f"{total / (1024*1024):.1f} MB ({pct:5.1f}%) - {speed_mbs:5.1f} MB/s"
                        )
                    else:
                        msg = f"\r      {downloaded / (1024*1024):6.1f} MB - {speed_mbs:5.1f} MB/s"
                    print(msg, end="", flush=True)
                    last_print = now

    print()
    if not zipfile.is_zipfile(tmp_path):
        tmp_path.unlink(missing_ok=True)
        raise RuntimeError("File tải về không phải định dạng XAPK/ZIP hợp lệ.")

    tmp_path.replace(xapk_path)
    print(f"      Tải xong: {xapk_path}")
    return xapk_path


def resolve_source(args: argparse.Namespace) -> SourceXapk:
    """Pick the source XAPK from ``--input`` or download/cache it for ``--region``."""
    if getattr(args, "input", None):
        path = Path(args.input).resolve()
        if not path.is_file():
            print(f"[LỖI] Không tìm thấy file input: {path}", file=sys.stderr)
            sys.exit(1)
        print(f"[2/5] Sử dụng XAPK chỉ định: {path}")
        manifest = read_manifest(path)
        package = str(manifest.get("package_name") or path.stem)
    else:
        path = download_xapk(args.region, force_refresh=args.refresh)
        manifest = read_manifest(path)
        package = str(manifest.get("package_name") or REGIONS[args.region]["package"])
    source = SourceXapk(
        path=path,
        package=package,
        version=str(manifest.get("version_name") or ""),
        version_code=str(manifest.get("version_code") or ""),
    )
    print(f"      Phiên bản game: {source.describe()}")
    return source


# ---------------------------------------------------------------------------
# Sign + repack
# ---------------------------------------------------------------------------

def sign_apks(
    toolchain: Toolchain,
    apks_dir: Path,
    signed_dir: Path,
    sign: SignOptions = SignOptions(),
) -> Dict[str, Path]:
    """Zipalign and sign all APKs in apks_dir with the same key via uber-apk-signer."""
    signed_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        toolchain.java,
        "-jar",
        str(toolchain.signer_jar),
        "--apks",
        str(apks_dir),
        "--out",
        str(signed_dir),
        "--allowResign",
    ]
    if sign.keystore:
        cmd.extend(["--ks", sign.keystore])
        if sign.ks_alias:
            cmd.extend(["--ksAlias", sign.ks_alias])
        if sign.ks_pass:
            cmd.extend(["--ksPass", sign.ks_pass])
        if sign.ks_key_pass:
            cmd.extend(["--ksKeyPass", sign.ks_key_pass])

    print("[4/5] Đang zipalign & ký số toàn bộ split APK bằng uber-apk-signer...")
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        print(res.stdout)
        print(res.stderr, file=sys.stderr)
        raise RuntimeError(f"uber-apk-signer thất bại (mã lỗi {res.returncode}).")

    # Map original APK filename -> signed APK path
    orig_apks = [p for p in apks_dir.iterdir() if p.suffix.lower() == ".apk"]
    signed_apks = [p for p in signed_dir.iterdir() if p.suffix.lower() == ".apk"]
    mapping: Dict[str, Path] = {}

    for orig in orig_apks:
        prefix = f"{orig.stem}-aligned-"
        matches = [s for s in signed_apks if s.name.startswith(prefix)]
        if not matches:
            matches = [s for s in signed_apks if s.stem.startswith(orig.stem)]
        if not matches:
            raise RuntimeError(f"Không tìm thấy file đã ký tương ứng với {orig.name}")
        mapping[orig.name] = matches[0]

    print(f"      Đã ký & xác thực xong {len(mapping)} APK (v1/v2/v3 + zipalign).")
    return mapping


def build_signed_xapk(extract_dir: Path, signed_map: Dict[str, Path], output_xapk: Path) -> None:
    """Repackage manifest, non-APK files, and signed APKs into a single .xapk."""
    output_xapk.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = output_xapk.with_suffix(".xapk.part")

    print(f"[5/5] Đang đóng gói XAPK -> {output_xapk.name}...")
    with zipfile.ZipFile(tmp_out, "w", compression=zipfile.ZIP_STORED) as zf:
        for root, _dirs, files in os.walk(extract_dir):
            for fn in sorted(files):
                full_path = Path(root) / fn
                rel_path = full_path.relative_to(extract_dir).as_posix()
                if rel_path in signed_map:
                    zf.write(signed_map[rel_path], rel_path)
                else:
                    zf.write(full_path, rel_path)

    tmp_out.replace(output_xapk)


def build_modded_xapk(
    source: SourceXapk,
    output: Path,
    patchers: Sequence[Patcher],
    *,
    work_dir: Path,
    toolchain: Optional[Toolchain] = None,
    sign: SignOptions = SignOptions(),
    keep_work: bool = False,
    patch_label: str = "patch",
) -> Path:
    """Unpack ``source``, run every patcher on the extracted splits, sign and repack to ``output``."""
    toolchain = toolchain or prepare_toolchain()
    if work_dir.exists():
        shutil.rmtree(work_dir)
    extract_dir = work_dir / "extracted"
    signed_dir = work_dir / "signed"
    extract_dir.mkdir(parents=True, exist_ok=True)

    try:
        print(f"[3/5] Đang giải nén XAPK & {patch_label}...")
        with zipfile.ZipFile(source.path, "r") as zf:
            zf.extractall(extract_dir)

        for patcher in patchers:
            patcher(extract_dir)

        signed_map = sign_apks(toolchain, extract_dir, signed_dir, sign)
        build_signed_xapk(extract_dir, signed_map, output)
    finally:
        if not keep_work and work_dir.exists():
            shutil.rmtree(work_dir, ignore_errors=True)
    return output


# ---------------------------------------------------------------------------
# Shared CLI pieces
# ---------------------------------------------------------------------------

def add_common_args(parser: argparse.ArgumentParser, default_output_hint: str) -> None:
    """Add the options every package mod shares (source, output, signing)."""
    parser.add_argument("--region", choices=list(REGIONS.keys()), default="jp",
                        help="Server game: jp (mặc định) hoặc en.")
    parser.add_argument("--input", type=Path, default=None,
                        help="Đường dẫn file .xapk có sẵn trên máy (bỏ qua bước tự tải).")
    parser.add_argument("--output", "-o", type=Path, default=None,
                        help=f"Đường dẫn file .xapk đầu ra (mặc định: {default_output_hint}).")
    parser.add_argument("--refresh", action="store_true",
                        help="Buộc tải lại XAPK bản mới nhất từ APKPure thay vì dùng cache.")
    parser.add_argument("--keep-work", action="store_true",
                        help="Giữ lại thư mục tạm work/ sau khi đóng gói.")
    parser.add_argument("--keystore", default=None, help="Đường dẫn keystore riêng (tùy chọn).")
    parser.add_argument("--ks-alias", default=None, help="Alias của keystore riêng.")
    parser.add_argument("--ks-pass", default=None, help="Mật khẩu keystore riêng.")
    parser.add_argument("--ks-key-pass", default=None, help="Mật khẩu key riêng.")


def sign_options_from_args(args: argparse.Namespace) -> SignOptions:
    return SignOptions(args.keystore, args.ks_alias, args.ks_pass, args.ks_key_pass)


INSTALL_HINT = (
    "\nCách cài trên Android:\n"
    "  - Chuyển file .xapk sang điện thoại và cài bằng SAI (Split APKs Installer) hoặc XAPK Installer.\n"
    "  - Lần đầu chuyển từ bản gốc (CH Play/QooApp): cần gỡ bản gốc trước (nhớ liên kết tài khoản\n"
    "    trước khi gỡ!), trừ khi máy có Root + Core Patch.\n"
    "  - Các mod package đều dùng chung debug keystore của máy này, nên cài đè qua lại không cần gỡ game."
)


def print_result(title: str, output: Path, t_start: float, lines: Sequence[str] = (), hint: str = INSTALL_HINT) -> None:
    size_mb = output.stat().st_size / (1024 * 1024)
    print("\n" + "=" * 60)
    print(title)
    for line in lines:
        print(f"  {line}")
    print(f"  File XAPK : {output}")
    print(f"  Dung lượng: {size_mb:.1f} MB | Thời gian xử lý: {time.time() - t_start:.1f}s")
    print("=" * 60)
    if hint:
        print(hint)
