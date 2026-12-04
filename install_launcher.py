#!/usr/bin/env python3
"""Install AI Buddy under the current user's profile without administrator rights."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

from launcher import executable_path

ROOT = Path(__file__).resolve().parent
SOURCE_ITEMS = ("Cargo.toml", "Cargo.lock", "build.rs", "ai_buddy.rc", "source_code", "assets")


def install_dir() -> Path:
    if platform.system() == "Windows":
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "AiBuddy"
    if platform.system() == "Linux":
        return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "ai-buddy"
    raise RuntimeError(f"AI Buddy does not support {platform.system()} yet.")


def copy_installation(destination: Path) -> Path:
    destination.mkdir(parents=True, exist_ok=True)
    for name in SOURCE_ITEMS:
        source = ROOT / name
        target = destination / name
        if source.is_dir():
            shutil.copytree(source, target, dirs_exist_ok=True)
        elif source.is_file():
            shutil.copy2(source, target)
        else:
            raise FileNotFoundError(f"Required installer file is missing: {source}")

    shutil.copy2(ROOT / "launcher.py", destination / "launcher.py")
    build_info = ROOT / "build-info.json"
    if build_info.is_file():
        shutil.copy2(build_info, destination / build_info.name)
    system = platform.system()
    binary_name = "AiBuddy.exe" if system == "Windows" else "ai-buddy"
    candidates = (
        ROOT / binary_name,
        ROOT / "dist" / binary_name,
        ROOT / "target" / "release" / ("ai-buddy.exe" if system == "Windows" else "ai-buddy"),
    )
    packaged_binary = next((path for path in candidates if path.is_file()), None)
    if packaged_binary is not None:
        shutil.copy2(packaged_binary, destination / binary_name)
    return destination / "launcher.py"


def create_linux_shortcut(launcher: Path, destination: Path) -> None:
    applications = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
    applications = applications / "applications"
    applications.mkdir(parents=True, exist_ok=True)
    desktop_file = applications / "ai-buddy.desktop"
    icon = destination / "assets" / "ai_buddy.png"
    desktop_file.write_text(
        "\n".join(
            [
                "[Desktop Entry]",
                "Type=Application",
                "Name=AI Buddy",
                "Comment=Local AI desktop assistant",
                f"Exec={desktop_escape(sys.executable)} {desktop_escape(str(launcher))}",
                f"Icon={desktop_escape(str(icon))}",
                "Terminal=false",
                "Categories=Utility;",
                "",
            ]
        ),
        encoding="utf-8",
    )
    desktop_file.chmod(0o755)
    desktop = Path.home() / "Desktop"
    if desktop.is_dir():
        shutil.copy2(desktop_file, desktop / desktop_file.name)


def desktop_escape(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"'


def create_windows_shortcut(executable: Path, launcher: Path) -> None:
    desktop = Path(os.environ.get("USERPROFILE", Path.home())) / "Desktop"
    desktop.mkdir(parents=True, exist_ok=True)
    script = (
        "$shell = New-Object -ComObject WScript.Shell; "
        "$shortcut = $shell.CreateShortcut((Join-Path $env:AI_BUDDY_DESKTOP 'AI Buddy.lnk')); "
        "$shortcut.TargetPath = $env:AI_BUDDY_PYTHON; "
        "$shortcut.Arguments = '\"' + $env:AI_BUDDY_LAUNCHER + '\"'; "
        "$shortcut.WorkingDirectory = Split-Path $env:AI_BUDDY_EXE; "
        "$shortcut.IconLocation = $env:AI_BUDDY_EXE; $shortcut.Save()"
    )
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    environment = os.environ.copy()
    environment["AI_BUDDY_DESKTOP"] = str(desktop)
    environment["AI_BUDDY_EXE"] = str(executable)
    environment["AI_BUDDY_PYTHON"] = str(pythonw if pythonw.is_file() else sys.executable)
    environment["AI_BUDDY_LAUNCHER"] = str(launcher)
    subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        check=True,
        env=environment,
        stdout=subprocess.DEVNULL,
    )


def main() -> int:
    try:
        executable_path(Path("install"))
        launcher = copy_installation(install_dir())
        binary_name = "AiBuddy.exe" if platform.system() == "Windows" else "ai-buddy"
        binary = launcher.parent / binary_name
        if platform.system() == "Windows":
            if not binary.is_file():
                raise FileNotFoundError("AiBuddy.exe was not included in this launcher bundle.")
            create_windows_shortcut(binary, launcher)
        else:
            create_linux_shortcut(launcher, launcher.parent)
        print(f"AI Buddy launcher installed for {platform.system()} at {launcher}")
        return 0
    except (FileNotFoundError, OSError, RuntimeError, subprocess.CalledProcessError) as error:
        print(f"AI Buddy installer: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
