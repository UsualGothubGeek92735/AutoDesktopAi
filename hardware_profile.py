#!/usr/bin/env python3
"""Report the hardware profile and Ollama model recommended by AI Buddy."""

from __future__ import annotations

import ctypes
import os
import platform
from dataclasses import dataclass
from pathlib import Path

BYTES_PER_MIB = 1024 * 1024
FALLBACK_MEMORY_MIB = 8 * 1024
FALLBACK_LOGICAL_CORES = 4
MODELS_BY_TIER = (
    "qwen2.5:0.5b",
    "qwen2.5:1.5b",
    "qwen2.5:3b",
    "qwen2.5:7b",
)


@dataclass(frozen=True)
class HardwareProfile:
    memory_mib: int
    logical_cores: int
    memory_detected: bool
    logical_cores_detected: bool


def parse_linux_meminfo(contents: str) -> int | None:
    for line in contents.splitlines():
        if line.startswith("MemTotal:"):
            fields = line.partition(":")[2].split()
            if not fields:
                return None
            try:
                memory_kib = int(fields[0])
            except ValueError:
                return None
            return memory_kib * 1024 if memory_kib > 0 else None
    return None


def _detect_windows_memory_bytes() -> int | None:
    class MemoryStatusEx(ctypes.Structure):
        _fields_ = [
            ("length", ctypes.c_uint32),
            ("memory_load", ctypes.c_uint32),
            ("total_phys", ctypes.c_uint64),
            ("available_phys", ctypes.c_uint64),
            ("total_page_file", ctypes.c_uint64),
            ("available_page_file", ctypes.c_uint64),
            ("total_virtual", ctypes.c_uint64),
            ("available_virtual", ctypes.c_uint64),
            ("available_extended_virtual", ctypes.c_uint64),
        ]

    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    except OSError:
        return None

    get_memory_status = kernel32.GlobalMemoryStatusEx
    get_memory_status.argtypes = [ctypes.POINTER(MemoryStatusEx)]
    get_memory_status.restype = ctypes.c_int

    status = MemoryStatusEx()
    status.length = ctypes.sizeof(MemoryStatusEx)
    if not get_memory_status(ctypes.byref(status)) or status.total_phys <= 0:
        return None
    return int(status.total_phys)


def detect_physical_memory_bytes() -> int | None:
    system = platform.system()
    if system == "Windows":
        return _detect_windows_memory_bytes()
    if system == "Linux":
        try:
            contents = Path("/proc/meminfo").read_text(encoding="ascii")
        except OSError:
            return None
        return parse_linux_meminfo(contents)
    return None


def detect_logical_cores() -> int | None:
    process_cpu_count = getattr(os, "process_cpu_count", None)
    if process_cpu_count is not None:
        count = process_cpu_count()
        if count is not None and count > 0:
            return count

    if hasattr(os, "sched_getaffinity"):
        try:
            count = len(os.sched_getaffinity(0))
        except OSError:
            count = 0
        if count > 0:
            return count

    count = os.cpu_count()
    return count if count is not None and count > 0 else None


def build_hardware_profile(
    memory_bytes: int | None,
    logical_cores: int | None,
) -> HardwareProfile:
    memory_detected = memory_bytes is not None and memory_bytes > 0
    cores_detected = logical_cores is not None and logical_cores > 0
    memory_mib = (
        max(memory_bytes // BYTES_PER_MIB, 1)
        if memory_detected
        else FALLBACK_MEMORY_MIB
    )
    cores = logical_cores if cores_detected else FALLBACK_LOGICAL_CORES
    return HardwareProfile(
        memory_mib=memory_mib,
        logical_cores=cores,
        memory_detected=memory_detected,
        logical_cores_detected=cores_detected,
    )


def detect_hardware_profile() -> HardwareProfile:
    return build_hardware_profile(
        detect_physical_memory_bytes(),
        detect_logical_cores(),
    )


def recommended_model(profile: HardwareProfile) -> str:
    memory_tier = (
        3
        if profile.memory_mib >= 24_576
        else 2
        if profile.memory_mib >= 12_288
        else 1
        if profile.memory_mib >= 6_144
        else 0
    )
    cpu_tier = (
        3
        if profile.logical_cores >= 16
        else 2
        if profile.logical_cores >= 8
        else 1
        if profile.logical_cores >= 4
        else 0
    )
    return MODELS_BY_TIER[min(memory_tier, cpu_tier)]


def main() -> int:
    profile = detect_hardware_profile()
    memory = f"{profile.memory_mib / 1024:.1f} GiB"
    if not profile.memory_detected:
        memory += " (RAM detection unavailable; using 8 GiB fallback)"

    cores = str(profile.logical_cores)
    if not profile.logical_cores_detected:
        cores += " (CPU detection unavailable; using 4-core fallback)"

    print(f"RAM: {memory}")
    print(f"Logical CPU cores: {cores}")
    print(f"Recommended default Ollama model: {recommended_model(profile)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
