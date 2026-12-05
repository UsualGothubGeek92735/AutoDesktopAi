#!/usr/bin/env python3
"""Read-only Chromebook identity probe for a booted Linux environment."""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Mapping


PLACEHOLDER_VALUES = {
    "",
    "default string",
    "none",
    "not specified",
    "to be filled by o.e.m.",
    "unknown",
}
CONTAINER_MARKERS = ("docker", "lxc", "containerd", "kubepods", "podman", "crosvm", "termina")
DMI_FIELDS = {
    "system_vendor": "sys_vendor",
    "product_name": "product_name",
    "product_version": "product_version",
    "board_name": "board_name",
    "board_vendor": "board_vendor",
    "board_version": "board_version",
    "bios_vendor": "bios_vendor",
    "bios_version": "bios_version",
}


@dataclass(frozen=True)
class DeviceProbeReport:
    system_vendor: str | None
    product_name: str | None
    product_version: str | None
    board_name: str | None
    board_vendor: str | None
    board_version: str | None
    bios_vendor: str | None
    bios_version: str | None
    device_tree_model: str | None
    chromeos_hwid: str | None
    cpu_model: str | None
    container_indicators: tuple[str, ...]
    read_errors: tuple[str, ...]

    @property
    def identity_observed(self) -> bool:
        return any(
            (
                self.product_name,
                self.board_name,
                self.device_tree_model,
                self.chromeos_hwid,
            )
        )


def _normalize_value(value: str) -> str | None:
    value = " ".join(value.replace("\x00", " ").split())
    if value.casefold() in PLACEHOLDER_VALUES:
        return None
    return value[:256] or None


def _read_optional_text(path: Path, label: str, errors: list[str]) -> str | None:
    try:
        contents = path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return None
    except PermissionError:
        errors.append(f"Permission denied reading {label}.")
        return None
    except OSError as error:
        errors.append(f"Could not read {label}: {error}")
        return None
    return _normalize_value(contents)


def _read_cpu_model(path: Path, errors: list[str]) -> str | None:
    try:
        contents = path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return None
    except PermissionError:
        errors.append("Permission denied reading /proc/cpuinfo.")
        return None
    except OSError as error:
        errors.append(f"Could not read /proc/cpuinfo: {error}")
        return None

    values: dict[str, str] = {}
    for line in contents.splitlines():
        key, separator, value = line.partition(":")
        if separator and key.strip() in {"model name", "Hardware", "Processor"}:
            values.setdefault(key.strip(), value.strip())
    for key in ("model name", "Hardware", "Processor"):
        if value := values.get(key):
            return _normalize_value(value)
    return None


def _container_indicators(
    root: Path,
    proc_root: Path,
    environment: Mapping[str, str],
    errors: list[str],
) -> tuple[str, ...]:
    indicators: list[str] = []
    if environment.get("container"):
        indicators.append("container environment variable")
    for marker, label in (
        (root / ".dockerenv", "Docker marker"),
        (root / ".containerenv", "container marker"),
        (root / "run" / ".containerenv", "container marker"),
    ):
        try:
            if marker.exists():
                indicators.append(label)
        except OSError as error:
            errors.append(f"Could not check {label}: {error}")

    cgroup = _read_optional_text(proc_root / "1" / "cgroup", "/proc/1/cgroup", errors)
    if cgroup:
        lowered = cgroup.casefold()
        indicators.extend(
            marker for marker in CONTAINER_MARKERS if marker in lowered and marker not in indicators
        )

    container_type = _read_optional_text(
        root / "run" / "systemd" / "container", "/run/systemd/container", errors
    )
    if container_type:
        indicators.append(f"systemd container type: {container_type}")
    return tuple(indicators)


def _read_chromeos_hwid(
    executable_finder: Callable[[str], str | None],
    command_runner: Callable[..., subprocess.CompletedProcess[str]],
    errors: list[str],
) -> str | None:
    executable = executable_finder("crossystem")
    if not executable:
        return None
    try:
        result = command_runner(
            [executable, "hwid"],
            capture_output=True,
            check=False,
            text=True,
            timeout=3,
        )
    except subprocess.TimeoutExpired:
        errors.append("The read-only crossystem HWID query timed out.")
        return None
    except OSError as error:
        errors.append(f"Could not run the read-only crossystem HWID query: {error}")
        return None

    if result.returncode != 0:
        errors.append("crossystem did not provide a Chromebook HWID.")
        return None
    value = _normalize_value(result.stdout)
    if value and value.casefold().startswith("error"):
        errors.append("crossystem returned an error instead of a Chromebook HWID.")
        return None
    return value


def probe_linux_device(
    sys_root: Path = Path("/sys"),
    proc_root: Path = Path("/proc"),
    root: Path = Path("/"),
    environment: Mapping[str, str] | None = None,
    executable_finder: Callable[[str], str | None] = shutil.which,
    command_runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> DeviceProbeReport:
    errors: list[str] = []
    dmi_root = sys_root / "class" / "dmi" / "id"
    dmi_values = {
        field: _read_optional_text(dmi_root / filename, f"DMI {field}", errors)
        for field, filename in DMI_FIELDS.items()
    }
    device_tree_model = _read_optional_text(
        sys_root / "firmware" / "devicetree" / "base" / "model",
        "device-tree model",
        errors,
    ) or _read_optional_text(
        proc_root / "device-tree" / "model",
        "/proc/device-tree/model",
        errors,
    )
    return DeviceProbeReport(
        **dmi_values,
        device_tree_model=device_tree_model,
        chromeos_hwid=_read_chromeos_hwid(executable_finder, command_runner, errors),
        cpu_model=_read_cpu_model(proc_root / "cpuinfo", errors),
        container_indicators=_container_indicators(
            root,
            proc_root,
            os.environ if environment is None else environment,
            errors,
        ),
        read_errors=tuple(errors),
    )


def main() -> int:
    if platform.system() != "Linux":
        print(
            json.dumps(
                {
                    "error": "Run this read-only probe from a Linux boot environment on the target device.",
                    "installation_compatibility": "not checked",
                },
                indent=2,
            )
        )
        return 2

    report = probe_linux_device()
    print(
        json.dumps(
            {
                "purpose": "read-only device identity probe",
                "identity_observed": report.identity_observed,
                "device": asdict(report),
                "installation_compatibility": "not checked",
                "warning": (
                    "Container readings may describe a virtual machine rather than the Chromebook host. "
                    "This report does not authorize or perform OS, storage, or firmware changes."
                ),
            },
            indent=2,
        )
    )
    return 0 if report.identity_observed else 1


if __name__ == "__main__":
    raise SystemExit(main())
