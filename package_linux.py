#!/usr/bin/env python3
"""Create a Debian package and an AppImage from a Linux release build."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
LINUXDEPLOY_URL = (
    "https://github.com/linuxdeploy/linuxdeploy/releases/download/continuous/"
    "linuxdeploy-x86_64.AppImage"
)
GTK_PLUGIN_URL = (
    "https://raw.githubusercontent.com/linuxdeploy/linuxdeploy-plugin-gtk/master/"
    "linuxdeploy-plugin-gtk.sh"
)
VOSK_VERSION = "0.3.45"
PYINSTALLER_VERSION = "6.13.0"
VOSK_MODEL_NAME = "vosk-model-small-en-us-0.15"
VOSK_MODEL_URL = (
    "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip"
)
VOSK_LICENSE_URL = "https://raw.githubusercontent.com/alphacep/vosk-api/v0.3.45/COPYING"
PYINSTALLER_LICENSE_URL = (
    "https://raw.githubusercontent.com/pyinstaller/pyinstaller/"
    "v6.13.0/COPYING.txt"
)
APACHE_LICENSE_URL = "https://www.apache.org/licenses/LICENSE-2.0.txt"
MAX_VOSK_MODEL_ARCHIVE_BYTES = 100 * 1024 * 1024


def run(command: list[str], *, env: dict[str, str] | None = None) -> None:
    subprocess.run(command, cwd=ROOT, env=env, check=True)


def app_version() -> str:
    manifest = (ROOT / "Cargo.toml").read_text(encoding="utf-8")
    match = re.search(r'(?m)^version\s*=\s*"([^"]+)"', manifest)
    if not match:
        raise RuntimeError("Could not read the app version from Cargo.toml.")
    return match.group(1)


def download(url: str, destination: Path) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": "AI-Buddy-Packager"})
    with urllib.request.urlopen(request, timeout=60) as response:
        destination.write_bytes(response.read())
    destination.chmod(0o755)


def download_text(url: str, destination: Path) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": "AI-Buddy-Packager"})
    with urllib.request.urlopen(request, timeout=60) as response:
        contents = response.read().decode("utf-8")
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(contents, encoding="utf-8")


def package_deb(binary: Path, version: str) -> Path:
    package_root = DIST / "deb-root"
    if package_root.exists():
        shutil.rmtree(package_root)
    binary_dir = package_root / "usr/bin"
    desktop_dir = package_root / "usr/share/applications"
    icon_dir = package_root / "usr/share/icons/hicolor/256x256/apps"
    control_dir = package_root / "DEBIAN"
    for directory in (binary_dir, desktop_dir, icon_dir, control_dir):
        directory.mkdir(parents=True, exist_ok=True)

    shutil.copy2(binary, binary_dir / "ai-buddy")
    shutil.copy2(ROOT / "packaging/linux/ai-buddy.desktop", desktop_dir / "ai-buddy.desktop")
    shutil.copy2(ROOT / "assets/ai_buddy.png", icon_dir / "ai-buddy.png")
    control = (ROOT / "packaging/linux/control").read_text(encoding="utf-8")
    (control_dir / "control").write_text(
        re.sub(r"(?m)^Version: .+$", f"Version: {version}", control),
        encoding="utf-8",
    )
    output = DIST / f"ai-buddy_{version}_amd64.deb"
    run(["dpkg-deb", "--build", str(package_root), str(output)])
    return output


def package_appimage(binary: Path, version: str) -> Path:
    app_dir = DIST / "AI-Buddy.AppDir"
    if app_dir.exists():
        shutil.rmtree(app_dir)
    shutil.copytree(
        ROOT / "packaging/linux",
        app_dir / "usr/share/applications",
        ignore=shutil.ignore_patterns(
            "control", "speech_recognizer.py", "__pycache__", "*.pyc"
        ),
    )
    (app_dir / "usr/bin").mkdir(parents=True, exist_ok=True)
    (app_dir / "usr/share/icons/hicolor/256x256/apps").mkdir(parents=True, exist_ok=True)
    shutil.copy2(binary, app_dir / "usr/bin/ai-buddy")
    shutil.copy2(
        ROOT / "assets/ai_buddy.png",
        app_dir / "usr/share/icons/hicolor/256x256/apps/ai-buddy.png",
    )
    write_appimage_licenses(app_dir)
    speech_helper, vosk_library, arecord = prepare_appimage_speech_runtime(app_dir)

    deploy = DIST / "linuxdeploy-x86_64.AppImage"
    plugin = DIST / "linuxdeploy-plugin-gtk.sh"
    download(LINUXDEPLOY_URL, deploy)
    download(GTK_PLUGIN_URL, plugin)
    environment = os.environ.copy()
    environment["APPIMAGE_EXTRACT_AND_RUN"] = "1"
    environment["PATH"] = str(DIST) + os.pathsep + environment.get("PATH", "")
    command = [
        str(deploy),
        "--appdir",
        str(app_dir),
        "--desktop-file",
        str(ROOT / "packaging/linux/ai-buddy.desktop"),
        "--icon-file",
        str(ROOT / "assets/ai_buddy.png"),
        "--plugin",
        "gtk",
    ]
    for executable in (binary, speech_helper, arecord):
        command.extend(["--executable", str(executable)])
    command.extend(["--library", str(vosk_library)])
    command.extend(["--output", "appimage"])
    run(
        command,
        env=environment,
    )
    bundled_model = (
        app_dir / "usr/share/ai-buddy/speech-models" / VOSK_MODEL_NAME / "am/final.mdl"
    )
    if (
        not speech_helper.is_file()
        or not vosk_library.is_file()
        or not arecord.is_file()
        or not bundled_model.is_file()
    ):
        raise RuntimeError("linuxdeploy did not preserve the complete bundled speech runtime.")
    generated = sorted(ROOT.glob("*.AppImage"), key=lambda path: path.stat().st_mtime)
    if not generated:
        raise RuntimeError("linuxdeploy did not produce an AppImage.")
    output = DIST / f"AI-Buddy-{version}-x86_64.AppImage"
    generated[-1].replace(output)
    output.chmod(0o755)
    return output


def prepare_appimage_speech_runtime(app_dir: Path) -> tuple[Path, Path, Path]:
    arecord_source = shutil.which("arecord")
    if arecord_source is None:
        raise RuntimeError("Install alsa-utils before building the AppImage.")

    helper_source = ROOT / "packaging/linux/speech_recognizer.py"
    helper_build = DIST / "speech-helper"
    run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            f"vosk=={VOSK_VERSION}",
            f"pyinstaller=={PYINSTALLER_VERSION}",
        ]
    )
    run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--clean",
            "--noconfirm",
            "--onedir",
            "--name",
            "speech-recognizer",
            "--collect-all",
            "vosk",
            "--distpath",
            str(helper_build),
            "--workpath",
            str(DIST / "speech-helper-work"),
            "--specpath",
            str(DIST / "speech-helper-spec"),
            str(helper_source),
        ]
    )

    helper_dir = helper_build / "speech-recognizer"
    helper = helper_dir / "speech-recognizer"
    vosk_libraries = list(helper_dir.rglob("libvosk.so"))
    if len(vosk_libraries) != 1:
        raise RuntimeError(
            f"Expected one bundled libvosk.so, found {len(vosk_libraries)}."
        )
    vosk_library = vosk_libraries[0]
    helper_check = subprocess.run(
        [str(helper), "--help"],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    if helper_check.returncode:
        raise RuntimeError(
            "The bundled speech-recognition helper failed its startup check: "
            + helper_check.stderr.strip()
        )

    helper_destination_dir = app_dir / "usr/lib/ai-buddy/speech-helper"
    arecord_destination = app_dir / "usr/bin/arecord"
    helper_destination_dir.parent.mkdir(parents=True, exist_ok=True)
    arecord_destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(helper_dir, helper_destination_dir)
    shutil.copy2(arecord_source, arecord_destination)
    helper_destination = helper_destination_dir / "speech-recognizer"
    helper_destination.chmod(0o755)
    arecord_destination.chmod(0o755)
    bundled_vosk_library = next(helper_destination_dir.rglob("libvosk.so"))

    model = app_dir / "usr/share/ai-buddy/speech-models" / VOSK_MODEL_NAME
    model.parent.mkdir(parents=True, exist_ok=True)
    download_and_extract_model(model)
    return helper_destination, bundled_vosk_library, arecord_destination


def write_appimage_licenses(app_dir: Path) -> None:
    license_dir = app_dir / "usr/share/licenses/ai-buddy"
    download_text(VOSK_LICENSE_URL, license_dir / "Vosk-COPYING")
    download_text(PYINSTALLER_LICENSE_URL, license_dir / "PyInstaller-COPYING.txt")
    download_text(APACHE_LICENSE_URL, license_dir / "Apache-2.0.txt")
    (license_dir / "THIRD-PARTY-NOTICES").write_text(
        "\n".join(
            [
                "The AppImage includes these third-party components:",
                "",
                f"Vosk {VOSK_VERSION} speech-recognition engine: Apache-2.0.",
                "Bundled vosk-model-small-en-us-0.15: Apache-2.0.",
                f"PyInstaller {PYINSTALLER_VERSION}: GPL-2.0-or-later with bootloader exception.",
                "License texts are included in this directory.",
                "",
            ]
        ),
        encoding="utf-8",
    )


def download_and_extract_model(destination: Path) -> None:
    archive = DIST / f"{VOSK_MODEL_NAME}.zip"
    request = urllib.request.Request(
        VOSK_MODEL_URL, headers={"User-Agent": "AI-Buddy-Packager"}
    )
    size = 0
    try:
        with urllib.request.urlopen(request, timeout=60) as response, archive.open(
            "wb"
        ) as output:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_VOSK_MODEL_ARCHIVE_BYTES:
                    raise RuntimeError("The Vosk model archive exceeded the size limit.")
                output.write(chunk)

        with zipfile.ZipFile(archive) as bundle:
            entries = bundle.infolist()
            if not entries or len(entries) > 50000:
                raise RuntimeError("The Vosk model archive has an invalid entry count.")
            expanded_size = 0
            for entry in entries:
                path = Path(entry.filename)
                normalized = entry.filename.replace("\\", "/").split("/")
                mode = (entry.external_attr >> 16) & 0o170000
                if (
                    path.is_absolute()
                    or ".." in normalized
                    or not normalized
                    or normalized[0] != VOSK_MODEL_NAME
                    or mode == 0o120000
                ):
                    raise RuntimeError("The Vosk model archive contains an unsafe path.")
                expanded_size += entry.file_size
                if expanded_size > 150 * 1024 * 1024:
                    raise RuntimeError("The extracted Vosk model exceeded the size limit.")
            bundle.extractall(destination.parent)
    finally:
        archive.unlink(missing_ok=True)

    if not (destination / "am/final.mdl").is_file() or not (
        destination / "conf/model.conf"
    ).is_file():
        raise RuntimeError("The Vosk model archive is missing required model files.")


def main() -> int:
    if sys.platform != "linux":
        raise RuntimeError("Linux packages must be built on a Linux host.")
    binary = ROOT / "target/release/ai-buddy"
    if not binary.is_file():
        raise FileNotFoundError(f"Release build is missing: {binary}")
    DIST.mkdir(exist_ok=True)
    version = app_version()
    deb = package_deb(binary, version)
    appimage = package_appimage(binary, version)
    print(f"Created {deb}")
    print(f"Created {appimage}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        print(f"AI Buddy Linux packager: {error}", file=sys.stderr)
        raise SystemExit(1) from error
