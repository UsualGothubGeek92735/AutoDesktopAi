#!/usr/bin/env python3
"""Launch AI Buddy and update its executable from the latest GitHub release."""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from io import BytesIO
from pathlib import Path

GITHUB_REPOSITORY = "UsualGothubGeek92735/AutoDesktopAi"
LATEST_RELEASE_API = (
    f"https://api.github.com/repos/{GITHUB_REPOSITORY}/releases/latest"
)
BUILD_INFO_NAME = "build-info.json"
UPDATE_TIMEOUT_SECONDS = 5
MAX_RELEASE_ARCHIVE_BYTES = 100 * 1024 * 1024
MAX_RELEASE_BINARY_BYTES = 512 * 1024 * 1024
BUILD_TAG_PATTERN = re.compile(r"build-[0-9a-f]{12}\Z")


def platform_suffix(system: str, machine: str) -> str:
    machine = machine.lower()
    if system == "Windows":
        if machine in {"amd64", "x86_64"}:
            return "windows-x86_64"
        raise RuntimeError(f"AI Buddy does not support the {machine} architecture yet.")
    if system == "Linux":
        if machine in {"amd64", "x86_64"}:
            return "linux-x86_64"
        if machine in {"aarch64", "arm64"}:
            return "linux-aarch64"
        raise RuntimeError(f"AI Buddy does not support the {machine} architecture yet.")
    raise RuntimeError(f"AI Buddy does not support {system} yet.")


def executable_path(app_dir: Path) -> Path:
    suffix = platform_suffix(platform.system(), platform.machine())
    binary_name = "AiBuddy.exe" if suffix.startswith("windows-") else "ai-buddy"
    return app_dir / binary_name


def launcher_asset_name(system: str, machine: str | None = None) -> str:
    suffix = platform_suffix(system, machine or platform.machine())
    return f"AI-Buddy-launcher-{suffix}.zip"


def _validate_build_tag(value: object) -> str:
    if not isinstance(value, str) or BUILD_TAG_PATTERN.fullmatch(value) is None:
        raise RuntimeError("GitHub returned an invalid AI Buddy release tag.")
    return value


def _read_installed_build_tag(app_dir: Path) -> str | None:
    info_path = app_dir / BUILD_INFO_NAME
    try:
        info = json.loads(info_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(f"Could not read the installed build information: {error}") from error
    if not isinstance(info, dict):
        raise RuntimeError("The installed build information has an invalid format.")
    tag = info.get("build_tag")
    if tag is None:
        return None
    return _validate_build_tag(tag)


def fetch_latest_release() -> dict[str, object]:
    request = urllib.request.Request(
        LATEST_RELEASE_API,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "AI-Buddy-launcher",
        },
    )
    with urllib.request.urlopen(request, timeout=UPDATE_TIMEOUT_SECONDS) as response:
        payload = json.loads(response.read(1_048_577))
    if not isinstance(payload, dict):
        raise RuntimeError("GitHub returned an invalid release response.")
    _validate_build_tag(payload.get("tag_name"))
    return payload


def _find_release_asset(
    release: dict[str, object], system: str, machine: str | None = None
) -> dict[str, object]:
    assets = release.get("assets")
    if not isinstance(assets, list):
        raise RuntimeError("The latest GitHub release has no downloadable assets.")
    expected_name = launcher_asset_name(system, machine)
    for asset in assets:
        if isinstance(asset, dict) and asset.get("name") == expected_name:
            return asset
    raise RuntimeError(f"The latest GitHub release is missing {expected_name}.")


def download_release_asset(asset: dict[str, object]) -> bytes:
    url = asset.get("browser_download_url")
    size = asset.get("size")
    digest = asset.get("digest")
    if not isinstance(url, str):
        raise RuntimeError("The GitHub release asset has no download URL.")
    parsed_url = urllib.parse.urlparse(url)
    expected_path = f"/{GITHUB_REPOSITORY}/releases/download/"
    if (
        parsed_url.scheme != "https"
        or parsed_url.netloc.lower() != "github.com"
        or not parsed_url.path.startswith(expected_path)
    ):
        raise RuntimeError("The GitHub release asset URL is not trusted.")
    if not isinstance(size, int) or size <= 0 or size > MAX_RELEASE_ARCHIVE_BYTES:
        raise RuntimeError("The GitHub release asset size is invalid.")
    if not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise RuntimeError("The GitHub release asset has no valid SHA-256 digest.")

    request = urllib.request.Request(url, headers={"User-Agent": "AI-Buddy-launcher"})
    with urllib.request.urlopen(request, timeout=UPDATE_TIMEOUT_SECONDS) as response:
        payload = response.read(MAX_RELEASE_ARCHIVE_BYTES + 1)
    if len(payload) != size:
        raise RuntimeError("The downloaded AI Buddy update has an unexpected size.")
    actual_digest = hashlib.sha256(payload).hexdigest()
    if actual_digest != digest.removeprefix("sha256:"):
        raise RuntimeError("The downloaded AI Buddy update failed its SHA-256 check.")
    return payload


def _release_binary(payload: bytes, build_tag: str, binary_name: str) -> tuple[bytes, int]:
    try:
        with zipfile.ZipFile(BytesIO(payload)) as archive:
            try:
                binary_info = archive.getinfo(binary_name)
                build_info = archive.getinfo(BUILD_INFO_NAME)
            except KeyError as error:
                raise RuntimeError("The update bundle is missing required files.") from error
            if binary_info.file_size <= 0 or binary_info.file_size > MAX_RELEASE_BINARY_BYTES:
                raise RuntimeError("The updated AI Buddy executable size is invalid.")
            if build_info.file_size > 16_384:
                raise RuntimeError("The update bundle build information is too large.")
            bundle_info = json.loads(archive.read(build_info))
            if not isinstance(bundle_info, dict) or bundle_info.get("build_tag") != build_tag:
                raise RuntimeError("The update bundle tag does not match the GitHub release.")
            binary = archive.read(binary_info)
            if len(binary) != binary_info.file_size:
                raise RuntimeError("The updated AI Buddy executable is incomplete.")
            return binary, binary_info.external_attr >> 16
    except zipfile.BadZipFile as error:
        raise RuntimeError("The downloaded AI Buddy update is not a valid ZIP file.") from error
    except json.JSONDecodeError as error:
        raise RuntimeError("The update bundle build information is invalid.") from error


def _atomic_write(path: Path, contents: bytes, mode: int | None = None) -> None:
    file_descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".update",
        dir=path.parent,
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(file_descriptor, "wb") as stream:
            stream.write(contents)
            stream.flush()
            os.fsync(stream.fileno())
        if mode is not None:
            temporary_path.chmod(mode)
        os.replace(temporary_path, path)
    except OSError:
        try:
            temporary_path.unlink()
        except FileNotFoundError:
            pass
        raise


def install_release_update(
    app_dir: Path,
    executable: Path,
    release: dict[str, object],
    system: str,
    machine: str | None = None,
) -> str:
    build_tag = _validate_build_tag(release.get("tag_name"))
    asset = _find_release_asset(release, system, machine)
    payload = download_release_asset(asset)
    binary_name = "AiBuddy.exe" if system == "Windows" else "ai-buddy"
    binary, archive_mode = _release_binary(payload, build_tag, binary_name)

    if system == "Linux":
        if executable.exists():
            mode = stat.S_IMODE(executable.stat().st_mode)
        else:
            mode = stat.S_IMODE(archive_mode) or 0o755
        mode |= stat.S_IXUSR
    else:
        mode = None

    app_dir.mkdir(parents=True, exist_ok=True)
    _atomic_write(executable, binary, mode)
    build_info = json.dumps({"build_tag": build_tag}, sort_keys=True).encode("utf-8")
    _atomic_write(app_dir / BUILD_INFO_NAME, build_info)
    return f"AI Buddy was updated to {build_tag}."


def check_for_updates(app_dir: Path, executable: Path) -> str | None:
    system = platform.system()
    machine = platform.machine()
    release = fetch_latest_release()
    latest_tag = _validate_build_tag(release.get("tag_name"))
    if _read_installed_build_tag(app_dir) == latest_tag and executable.is_file():
        return None
    return install_release_update(app_dir, executable, release, system, machine)


def show_launcher_status(message: str, warning: bool = False) -> None:
    if platform.system() == "Windows":
        try:
            message_box = ctypes.windll.user32.MessageBoxW
            message_box.argtypes = [
                ctypes.c_void_p,
                ctypes.c_wchar_p,
                ctypes.c_wchar_p,
                ctypes.c_uint,
            ]
            message_box.restype = ctypes.c_int
            message_box(None, message, "AI Buddy update", 0x30 if warning else 0x40)
            return
        except (AttributeError, OSError):
            pass

    notify_send = shutil.which("notify-send") if platform.system() == "Linux" else None
    if notify_send is not None:
        try:
            result = subprocess.run(
                [notify_send, "AI Buddy update", message],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=4,
            )
            if result.returncode == 0:
                return
        except subprocess.TimeoutExpired:
            pass
    print(f"AI Buddy launcher: {message}", file=sys.stderr)


def main() -> int:
    app_dir = Path(__file__).resolve().parent
    try:
        executable = executable_path(app_dir)
        try:
            update_message = check_for_updates(app_dir, executable)
        except (OSError, RuntimeError, ValueError, zipfile.BadZipFile) as error:
            update_message = (
                f"Could not check or install an update ({error}). "
                "Starting the installed version."
            )
            show_launcher_status(update_message, warning=True)
        else:
            if update_message is not None:
                show_launcher_status(update_message)

        if not executable.is_file():
            cargo = shutil.which("cargo")
            manifest = app_dir / "Cargo.toml"
            if cargo is None or not manifest.is_file():
                raise RuntimeError(
                    f"AI Buddy is not installed for {platform.system()} "
                    f"({platform.machine()}). Re-run install_launcher.py from "
                    "the platform's installation bundle."
                )
            result = subprocess.run(
                [cargo, "build", "--release", "--manifest-path", str(manifest)],
                cwd=app_dir,
                check=False,
            )
            if result.returncode:
                return result.returncode
            built_name = "ai-buddy.exe" if platform.system() == "Windows" else "ai-buddy"
            built = app_dir / "target" / "release" / built_name
            if not built.is_file():
                raise RuntimeError("Cargo completed without producing the AI Buddy executable.")
            built.replace(executable)
        return subprocess.call([str(executable), *sys.argv[1:]], cwd=app_dir)
    except (OSError, RuntimeError) as error:
        print(f"AI Buddy launcher: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
