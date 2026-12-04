#!/usr/bin/env python3
"""Launch the AI Buddy binary for the current supported OS and architecture."""

from __future__ import annotations

import platform
import shutil
import subprocess
import sys
from pathlib import Path


def executable_path(app_dir: Path) -> Path:
    system = platform.system()
    machine = platform.machine().lower()
    if system not in {"Windows", "Linux"}:
        raise RuntimeError(f"AI Buddy does not support {system} yet.")
    if machine not in {"amd64", "x86_64"}:
        raise RuntimeError(f"AI Buddy does not support the {machine} architecture yet.")
    binary_name = "AiBuddy.exe" if system == "Windows" else "ai-buddy"
    return app_dir / binary_name


def main() -> int:
    app_dir = Path(__file__).resolve().parent
    try:
        executable = executable_path(app_dir)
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
