#!/usr/bin/env python3
"""Assemble a per-user installer bundle for the host operating system."""

from __future__ import annotations

import platform
import shutil
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def main() -> int:
    system = platform.system()
    if system not in {"Windows", "Linux"}:
        raise RuntimeError(f"AI Buddy does not support {system} yet.")
    suffix = "windows-x86_64" if system == "Windows" else "linux-x86_64"
    binary_name = "AiBuddy.exe" if system == "Windows" else "ai-buddy"
    built_name = "ai-buddy.exe" if system == "Windows" else "ai-buddy"
    binary_candidates = (
        ROOT / "target" / "release" / built_name,
        ROOT / "target" / "x86_64-pc-windows-gnu" / "release" / built_name,
    )
    binary = next((path for path in binary_candidates if path.is_file()), None)
    if binary is None:
        raise FileNotFoundError(f"Build output is missing: {built_name}")

    output_dir = ROOT / "dist"
    output_dir.mkdir(exist_ok=True)
    archive_path = output_dir / f"AI-Buddy-launcher-{suffix}.zip"
    with tempfile.TemporaryDirectory(prefix="ai-buddy-bundle-") as temporary:
        staging = Path(temporary)
        for name in (
            "Cargo.toml",
            "Cargo.lock",
            "build.rs",
            "ai_buddy.rc",
            "README.md",
            "launcher.py",
            "install_launcher.py",
            "source_code",
            "assets",
        ):
            source = ROOT / name
            destination = staging / name
            if source.is_dir():
                shutil.copytree(source, destination)
            elif source.is_file():
                shutil.copy2(source, destination)
            else:
                raise FileNotFoundError(f"Required bundle file is missing: {source}")
        shutil.copy2(binary, staging / binary_name)
        with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in staging.rglob("*"):
                if path.is_file():
                    archive.write(path, path.relative_to(staging))
    print(f"Created {archive_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
