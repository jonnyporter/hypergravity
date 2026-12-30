"""Cross-platform hardware, GPU, VRAM, CPU, and memory telemetry for macOS, Windows, and Linux."""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from .config import GIB, get_memory_telemetry, get_total_memory_bytes

MIB = 1024 * 1024
_STATIC_LOCK = threading.Lock()
_DYNAMIC_LOCK = threading.Lock()
_DYNAMIC_TTL_SECONDS = 3.0

_static_cache: dict[str, Any] | None = None
_dynamic_gpu_cache: tuple[float, list[dict[str, Any]]] | None = None

_PCI_VENDORS = {
    "0x10de": "nvidia",
    "0x1002": "amd",
    "0x1022": "amd",
    "0x8086": "intel",
    "0x106b": "apple",
}

_VIRTUAL_GPU_KEYWORDS = (
    "microsoft basic display",
    "microsoft remote display",
    "virtual desktop",
    "parsec virtual",
    "vmware",
    "virtualbox",
    "citrix",
    "rdp",
    "idd sample",
)


def clear_hardware_cache() -> None:
    """Clear cached static and dynamic hardware telemetry (primarily for tests)."""
    global _static_cache, _dynamic_gpu_cache
    with _STATIC_LOCK:
        _static_cache = None
    with _DYNAMIC_LOCK:
        _dynamic_gpu_cache = None
    fit_mod = sys.modules.get("hypergravity_server.localmodels.fit")
    if fit_mod is not None and hasattr(fit_mod, "clear_limit_cache"):
        fit_mod.clear_limit_cache()


def normalize_os(raw: str | None = None) -> str:
    value = (raw or platform.system()).strip().lower()
    if value.startswith("win"):
        return "windows"
    if value in ("darwin", "macos", "osx"):
        return "darwin"
    if value.startswith("linux"):
        return "linux"
    return value or "unknown"


def normalize_arch(raw: str | None = None) -> str:
    value = (raw or platform.machine()).strip().lower()
    if value in ("amd64", "x64", "x86_64"):
        return "x86_64"
    if value in ("arm64", "aarch64"):
        return "arm64"
    return value or "unknown"


def _run_cmd(args: list[str], timeout: float = 2.0) -> str | None:
    try:
        kwargs: dict[str, Any] = {
            "capture_output": True,
            "encoding": "utf-8",
            "errors": "replace",
            "timeout": timeout,
            "check": False,
        }
        if os.name == "nt":
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            if creationflags:
                kwargs["creationflags"] = creationflags
        proc = subprocess.run(args, **kwargs)
        if proc.returncode == 0:
            out = proc.stdout.strip()
            return out if out else None
    except (OSError, subprocess.SubprocessError):
        return None
    return None


def infer_gpu_vendor(name: str, provider: str = "") -> str:
    haystack = f"{name} {provider}".lower()
    if any(token in haystack for token in ("nvidia", "geforce", "rtx", "gtx", "quadro", "tesla", "titan")):
        return "nvidia"
    if any(token in haystack for token in ("amd", "radeon", "rx ", "ryzen", "instinct", "firepro", "ati")):
        return "amd"
    if any(token in haystack for token in ("intel", "arc ", "iris", "uhd graphics", "hd graphics")):
        return "intel"
    if "apple" in haystack:
        return "apple"
    return "other"


def infer_gpu_backend(vendor: str, os_id: str) -> str:
    if os_id == "darwin":
        return "metal"
    if vendor == "nvidia":
        return "cuda"
    if vendor == "amd":
        return "rocm" if os_id == "linux" else "vulkan"
    if vendor == "intel":
        return "vulkan"
    return "vulkan"


def _is_virtual_gpu(name: str) -> bool:
    lower = name.strip().lower()
    return not lower or any(token in lower for token in _VIRTUAL_GPU_KEYWORDS)


def get_os_name() -> str:
    os_id = normalize_os()
    if os_id == "darwin":
        ver = platform.mac_ver()[0].strip()
        return f"macOS {ver}" if ver else "macOS"
    if os_id == "windows":
        try:
            ver_parts = platform.version().split(".")
            build = int(ver_parts[2]) if len(ver_parts) >= 3 and ver_parts[2].isdigit() else 0
            if build >= 22000:
                return "Windows 11"
        except (ValueError, IndexError):
            pass
        rel = platform.release().strip()
        return f"Windows {rel}" if rel else "Windows"
    if os_id == "linux":
        try:
            for line in Path("/etc/os-release").read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("PRETTY_NAME="):
                    val = line.split("=", 1)[1].strip().strip('"').strip("'")
                    if val:
                        return val
        except OSError:
            pass
        return "Linux"
    return platform.system() or "Computer"


def get_cpu_name() -> str | None:
    os_id = normalize_os()
    if os_id == "darwin" and shutil.which("sysctl"):
        out = _run_cmd(["sysctl", "-n", "machdep.cpu.brand_string"])
        if out:
            return " ".join(out.split())
    if os_id == "windows":
        try:
            import winreg  # type: ignore[import-not-found]

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
            ) as key:
                value, _ = winreg.QueryValueEx(key, "ProcessorNameString")
                if isinstance(value, str) and value.strip():
                    return " ".join(value.split())
        except OSError:
            pass
    if os_id == "linux":
        try:
            for line in Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace").splitlines():
                if line.lower().startswith(("model name", "model\t", "hardware")):
                    _, _, rest = line.partition(":")
                    cleaned = " ".join(rest.strip().split())
                    if cleaned:
                        return cleaned
        except OSError:
            pass
    fallback = " ".join((platform.processor() or "").split())
    return fallback or None


def parse_nvidia_smi(output: str) -> list[dict[str, Any]]:
    """Parse `nvidia-smi --query-gpu=name,memory.total,memory.used,memory.free --format=csv,noheader,nounits`."""
    gpus: list[dict[str, Any]] = []
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = [part.strip() for part in line.split(",")]
        if len(parts) < 4:
            continue
        # Parse numeric columns from the right so GPU names containing commas stay intact.
        *name_parts, total_s, used_s, free_s = parts
        name = ", ".join(p for p in name_parts if p)
        if not name or _is_virtual_gpu(name):
            continue
        total_mib = _parse_float(total_s)
        used_mib = _parse_float(used_s)
        free_mib = _parse_float(free_s)
        total_gb = round(total_mib / 1024.0, 2) if total_mib is not None and total_mib > 0 else None
        used_gb = round(used_mib / 1024.0, 2) if used_mib is not None and used_mib >= 0 else None
        free_gb = round(free_mib / 1024.0, 2) if free_mib is not None and free_mib >= 0 else None
        if total_gb is not None and used_gb is not None and free_gb is None:
            free_gb = round(max(0.0, total_gb - used_gb), 2)
        gpus.append(
            {
                "name": name,
                "vendor": "nvidia",
                "backend": "cuda",
                "memory_total_gb": total_gb,
                "memory_used_gb": used_gb,
                "memory_available_gb": free_gb,
                "unified": False,
            }
        )
    return gpus


def _parse_float(raw: str) -> float | None:
    cleaned = raw.strip()
    if not cleaned or cleaned.lower() in ("n/a", "[n/a]", "not supported", "[not supported]"):
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def _find_nvidia_smi() -> str | None:
    found = shutil.which("nvidia-smi")
    if found:
        return found
    if os.name == "nt":
        for candidate in (
            r"C:\Windows\System32\nvidia-smi.exe",
            r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe",
        ):
            if Path(candidate).is_file():
                return candidate
    return None


def discover_nvidia_gpus() -> list[dict[str, Any]]:
    exe = _find_nvidia_smi()
    if not exe:
        return []
    out = _run_cmd(
        [
            exe,
            "--query-gpu=name,memory.total,memory.used,memory.free",
            "--format=csv,noheader,nounits",
        ],
        timeout=4.0,
    )
    return parse_nvidia_smi(out) if out else []


def discover_linux_drm_gpus(drm_root: Path = Path("/sys/class/drm")) -> list[dict[str, Any]]:
    """Discover discrete GPUs and live VRAM on Linux via sysfs `/sys/class/drm`."""
    if not drm_root.is_dir():
        return []
    cards: list[Path] = []
    try:
        for entry in sorted(drm_root.iterdir(), key=lambda p: p.name):
            if re.fullmatch(r"card\d+", entry.name):
                cards.append(entry / "device")
    except OSError:
        return []

    gpus: list[dict[str, Any]] = []
    for dev in cards:
        if not dev.is_dir():
            continue
        vendor_hex = _read_text(dev / "vendor").lower()
        vendor = _PCI_VENDORS.get(vendor_hex, "other")
        vram_total_bytes = _read_int(dev / "mem_info_vram_total")
        vram_used_bytes = _read_int(dev / "mem_info_vram_used")
        name = _read_text(dev / "product_name")
        if not name:
            uevent = _read_text(dev / "uevent")
            pci_slot = ""
            for line in uevent.splitlines():
                if line.startswith("PCI_SLOT_NAME="):
                    pci_slot = line.split("=", 1)[1].strip()
                    break
            if pci_slot and shutil.which("lspci"):
                lspci = _run_cmd(["lspci", "-s", pci_slot], timeout=1.5)
                if lspci and ":" in lspci:
                    name = lspci.split(":", 2)[-1].strip()
        if not name:
            if vendor == "amd":
                name = "AMD Radeon GPU"
            elif vendor == "nvidia":
                name = "NVIDIA GPU"
            elif vendor == "intel":
                name = "Intel GPU"
            else:
                continue
        if _is_virtual_gpu(name):
            continue
        if vendor == "other":
            vendor = infer_gpu_vendor(name)
        total_gb = round(vram_total_bytes / float(GIB), 2) if vram_total_bytes and vram_total_bytes > 0 else None
        used_gb = round(vram_used_bytes / float(GIB), 2) if vram_used_bytes is not None and vram_used_bytes >= 0 else None
        avail_gb = (
            round(max(0.0, total_gb - used_gb), 2)
            if total_gb is not None and used_gb is not None
            else None
        )
        gpus.append(
            {
                "name": name,
                "vendor": vendor,
                "backend": infer_gpu_backend(vendor, "linux"),
                "memory_total_gb": total_gb,
                "memory_used_gb": used_gb,
                "memory_available_gb": avail_gb,
                "unified": False,
            }
        )
    return gpus


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def _read_int(path: Path) -> int | None:
    raw = _read_text(path)
    if raw.isdigit():
        return int(raw)
    return None


def parse_windows_gpu_entries(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize display adapter records read from Windows Registry or CIM."""
    gpus: list[dict[str, Any]] = []
    seen: set[tuple[str, float | None]] = set()
    for entry in entries:
        name = " ".join(str(entry.get("name") or "").split())
        if _is_virtual_gpu(name):
            continue
        provider = str(entry.get("provider") or "")
        vendor = infer_gpu_vendor(name, provider)
        mem_bytes = entry.get("memory_bytes")
        total_gb: float | None = None
        if isinstance(mem_bytes, int) and mem_bytes > 0:
            total_gb = round(mem_bytes / float(GIB), 2)
        key = (name.lower(), total_gb)
        if key in seen:
            continue
        seen.add(key)
        gpus.append(
            {
                "name": name,
                "vendor": vendor,
                "backend": infer_gpu_backend(vendor, "windows"),
                "memory_total_gb": total_gb,
                "memory_used_gb": None,
                "memory_available_gb": None,
                "unified": False,
            }
        )
    # Sort discrete high-VRAM GPUs ahead of integrated GPUs.
    gpus.sort(key=lambda g: (-(g.get("memory_total_gb") or 0.0), g["name"]))
    return gpus


def discover_windows_registry_gpus() -> list[dict[str, Any]]:
    """Read 64-bit GPU name and VRAM from Windows Registry with zero subprocess overhead."""
    if os.name != "nt":
        return []
    try:
        import winreg  # type: ignore[import-not-found]
    except ImportError:
        return []

    class_path = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    raw_entries: list[dict[str, Any]] = []
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, class_path) as root:
            index = 0
            while True:
                try:
                    subname = winreg.EnumKey(root, index)
                except OSError:
                    break
                index += 1
                if not subname.isdigit():
                    continue
                try:
                    with winreg.OpenKey(root, subname) as sub:
                        name = _winreg_str(winreg, sub, "DriverDesc")
                        if not name:
                            continue
                        provider = _winreg_str(winreg, sub, "ProviderName")
                        mem_bytes = _winreg_int(winreg, sub, "HardwareInformation.qwMemorySize")
                        if not mem_bytes:
                            mem_bytes = _winreg_int(winreg, sub, "HardwareInformation.MemorySize")
                        raw_entries.append(
                            {
                                "name": name,
                                "provider": provider,
                                "memory_bytes": mem_bytes,
                            }
                        )
                except OSError:
                    continue
    except OSError:
        return []
    return parse_windows_gpu_entries(raw_entries)


def _winreg_str(winreg: Any, key: Any, value_name: str) -> str:
    try:
        val, _ = winreg.QueryValueEx(key, value_name)
        return val.strip() if isinstance(val, str) else ""
    except OSError:
        return ""


def _winreg_int(winreg: Any, key: Any, value_name: str) -> int | None:
    try:
        val, _ = winreg.QueryValueEx(key, value_name)
        if isinstance(val, int) and val > 0:
            return val
        if isinstance(val, bytes) and len(val) in (4, 8):
            return int.from_bytes(val, "little", signed=False)
    except OSError:
        return None
    return None


def _discover_macos_gpus(cpu_name: str | None, arch: str, total_mem_bytes: int) -> list[dict[str, Any]]:
    if arch == "arm64":
        name = cpu_name or "Apple Silicon"
        return [
            {
                "name": name,
                "vendor": "apple",
                "backend": "metal",
                "memory_total_gb": round(total_mem_bytes / float(GIB), 2),
                "memory_used_gb": None,
                "memory_available_gb": None,
                "unified": True,
            }
        ]
    out = _run_cmd(["system_profiler", "SPDisplaysDataType", "-json"], timeout=3.0)
    if not out:
        return []
    try:
        parsed = json.loads(out)
    except ValueError:
        return []
    gpus: list[dict[str, Any]] = []
    for item in parsed.get("SPDisplaysDataType") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("sppci_model") or item.get("_name") or "").strip()
        if not name:
            continue
        vendor = infer_gpu_vendor(name, str(item.get("spdisplays_vendor") or ""))
        vram_raw = str(item.get("spdisplays_vram") or item.get("spdisplays_vram_shared") or "")
        total_gb = _parse_size_gb(vram_raw)
        gpus.append(
            {
                "name": name,
                "vendor": vendor,
                "backend": "metal",
                "memory_total_gb": total_gb,
                "memory_used_gb": None,
                "memory_available_gb": None,
                "unified": False,
            }
        )
    return gpus


def _parse_size_gb(raw: str) -> float | None:
    match = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*(GB|MB|GiB|MiB)", raw, re.IGNORECASE)
    if not match:
        return None
    val = float(match.group(1))
    unit = match.group(2).lower()
    if unit.startswith("m"):
        return round(val / 1024.0, 2)
    return round(val, 2)


def _merge_gpus(primary: list[dict[str, Any]], secondary: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged = list(primary)
    seen_vendors_and_names = {(g["vendor"], g["name"].lower()) for g in merged}
    for gpu in secondary:
        # If nvidia-smi already reported NVIDIA GPUs, don't duplicate them from registry/sysfs.
        if gpu["vendor"] == "nvidia" and any(g["vendor"] == "nvidia" for g in primary):
            continue
        if (gpu["vendor"], gpu["name"].lower()) in seen_vendors_and_names:
            continue
        merged.append(gpu)
        seen_vendors_and_names.add((gpu["vendor"], gpu["name"].lower()))
    merged.sort(
        key=lambda g: (
            0 if g.get("vendor") in ("nvidia", "amd", "apple") else 1,
            -(g.get("memory_total_gb") or 0.0),
            g["name"],
        )
    )
    return merged


def _format_gpu_summary_name(gpus: list[dict[str, Any]]) -> str | None:
    if not gpus:
        return None
    # Prefer discrete GPUs when both discrete and tiny integrated GPUs are present.
    discrete = [g for g in gpus if not g.get("unified") and (g.get("memory_total_gb") or 0.0) >= 2.0]
    chosen = discrete or gpus
    names = [g["name"] for g in chosen]
    if len(names) == 1:
        return names[0]
    if len(set(names)) == 1:
        return f"{len(names)}x {names[0]}"
    return " + ".join(names[:2])


def summarize_hardware(
    *,
    os_id: str,
    os_name: str,
    arch: str,
    cpu: str | None,
    mem: dict[str, float],
    gpus: list[dict[str, Any]],
) -> dict[str, Any]:
    """Assemble the canonical `/api/status` `hardware` payload."""
    discrete = [g for g in gpus if not g.get("unified") and (g.get("memory_total_gb") or 0.0) >= 2.0]
    active_gpus = discrete or gpus
    memory_unified = bool(gpus) and all(bool(g.get("unified")) for g in active_gpus)

    # Group non-unified GPUs by primary (vendor, backend) so hybrid machines (for example an NVIDIA
    # CUDA discrete GPU alongside an AMD/Intel iGPU with a 4 GB UMA slice) never sum incompatible
    # VRAM pools or lose live nvidia-smi readings because the secondary iGPU lacks them.
    if not memory_unified and active_gpus:
        primary_key = (active_gpus[0]["vendor"], active_gpus[0]["backend"])
        vram_gpus = [g for g in active_gpus if (g["vendor"], g["backend"]) == primary_key]
    else:
        vram_gpus = active_gpus

    gpu_name = _format_gpu_summary_name(vram_gpus)
    gpu_vendor = vram_gpus[0]["vendor"] if vram_gpus else None
    gpu_backend = vram_gpus[0]["backend"] if vram_gpus else "cpu"

    gpu_total_gb: float | None = None
    gpu_used_gb: float | None = None
    gpu_avail_gb: float | None = None

    if memory_unified:
        gpu_total_gb = mem["memory_total_gb"]
        gpu_used_gb = mem["memory_used_gb"]
        gpu_avail_gb = mem["memory_available_gb"]
    elif vram_gpus:
        totals = [g["memory_total_gb"] for g in vram_gpus if isinstance(g.get("memory_total_gb"), (int, float))]
        if totals:
            gpu_total_gb = round(sum(totals), 2)
        useds = [g["memory_used_gb"] for g in vram_gpus if isinstance(g.get("memory_used_gb"), (int, float))]
        if len(useds) == len(vram_gpus) and useds:
            gpu_used_gb = round(sum(useds), 2)
        avails = [g["memory_available_gb"] for g in vram_gpus if isinstance(g.get("memory_available_gb"), (int, float))]
        if len(avails) == len(vram_gpus) and avails:
            gpu_avail_gb = round(sum(avails), 2)
        elif gpu_total_gb is not None and gpu_used_gb is not None:
            gpu_avail_gb = round(max(0.0, gpu_total_gb - gpu_used_gb), 2)

    return {
        "os": os_id,
        "os_name": os_name,
        "arch": arch,
        "cpu": cpu,
        "memory_unified": memory_unified,
        "memory_total_gb": mem["memory_total_gb"],
        "memory_used_gb": mem["memory_used_gb"],
        "memory_available_gb": mem["memory_available_gb"],
        "gpu_name": gpu_name,
        "gpu_vendor": gpu_vendor,
        "gpu_backend": gpu_backend,
        "gpu_count": len(vram_gpus),
        "gpu_memory_total_gb": gpu_total_gb,
        "gpu_memory_used_gb": gpu_used_gb,
        "gpu_memory_available_gb": gpu_avail_gb,
        "gpus": active_gpus,
    }


def _static_hardware() -> dict[str, Any]:
    global _static_cache
    with _STATIC_LOCK:
        if _static_cache is not None:
            return _static_cache
    os_id = normalize_os()
    arch = normalize_arch()
    os_name = get_os_name()
    cpu = get_cpu_name()
    static_gpus: list[dict[str, Any]] = []
    if os_id == "darwin":
        static_gpus = _discover_macos_gpus(cpu, arch, get_total_memory_bytes())
    elif os_id == "windows":
        static_gpus = discover_windows_registry_gpus()
    info = {
        "os": os_id,
        "os_name": os_name,
        "arch": arch,
        "cpu": cpu,
        "static_gpus": static_gpus,
    }
    with _STATIC_LOCK:
        _static_cache = info
    return info


def _live_gpus(static: dict[str, Any], *, use_cache: bool = True) -> list[dict[str, Any]]:
    global _dynamic_gpu_cache
    os_id = static["os"]
    if os_id == "darwin":
        return list(static["static_gpus"])

    now = time.monotonic()
    if use_cache:
        with _DYNAMIC_LOCK:
            if _dynamic_gpu_cache is not None and (now - _dynamic_gpu_cache[0]) < _DYNAMIC_TTL_SECONDS:
                return [dict(g) for g in _dynamic_gpu_cache[1]]

    nvidia = discover_nvidia_gpus()
    if os_id == "linux":
        drm = discover_linux_drm_gpus()
        gpus = _merge_gpus(nvidia, drm)
    elif os_id == "windows":
        gpus = _merge_gpus(nvidia, static["static_gpus"])
    else:
        gpus = list(nvidia)

    with _DYNAMIC_LOCK:
        _dynamic_gpu_cache = (time.monotonic(), [dict(g) for g in gpus])
    return gpus


def get_hardware_telemetry(*, use_cache: bool = True, mem: dict[str, float] | None = None) -> dict[str, Any]:
    """Return full cross-platform CPU, OS, GPU, VRAM, and RAM telemetry."""
    static = _static_hardware()
    mem_data = mem if mem is not None else get_memory_telemetry()
    gpus = _live_gpus(static, use_cache=use_cache)
    return summarize_hardware(
        os_id=static["os"],
        os_name=static["os_name"],
        arch=static["arch"],
        cpu=static["cpu"],
        mem=mem_data,
        gpus=gpus,
    )


def get_discrete_gpu_memory_bytes(*, use_cache: bool = True) -> int:
    """Total dedicated VRAM in bytes across discrete GPUs, or 0 on unified/CPU-only hosts."""
    hw = get_hardware_telemetry(use_cache=use_cache)
    if hw.get("memory_unified"):
        return 0
    total_gb = hw.get("gpu_memory_total_gb")
    if isinstance(total_gb, (int, float)) and total_gb >= 2.0:
        return int(total_gb * GIB)
    return 0
