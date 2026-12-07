#!/usr/bin/env python3
"""Assemble a per-user installer bundle for the host operating system."""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BUILD_INFO_NAME = "build-info.json"


def build_tag() -> str | None:
    commit = os.environ.get("GITHUB_SHA", "")
    if re.fullmatch(r"[0-9a-fA-F]{40}", commit) is None:
        return None
    return f"build-{commit[:12].lower()}"


def platform_suffix(system: str, machine: str) -> str:
    machine = machine.lower()
    if system == "Windows" and machine in {"amd64", "x86_64"}:
        return "windows-x86_64"
    if system == "Linux":
        if machine in {"amd64", "x86_64"}:
            return "linux-x86_64"
        if machine in {"aarch64", "arm64"}:
            return "linux-aarch64"
    raise RuntimeError(f"AI Buddy does not support {system} ({machine}) yet.")


def main() -> int:
    system = platform.system()
    suffix = platform_suffix(system, platform.machine())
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
        (staging / BUILD_INFO_NAME).write_text(
            json.dumps({"build_tag": build_tag()}, sort_keys=True),
            encoding="utf-8",
        )
        shutil.copy2(binary, staging / binary_name)
        with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in staging.rglob("*"):
                if path.is_file():
                    archive.write(path, path.relative_to(staging))
    print(f"Created {archive_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
