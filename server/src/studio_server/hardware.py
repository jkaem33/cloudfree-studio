"""Hardware detection: what this computer can run.

Studio uses this to recommend models and engine builds (model manager, first-run
onboarding, `setup.sh`) and to pick the chat backend. Everything here is read-only
and offline: it asks the operating system (sysctl, /proc, system_profiler,
nvidia-smi if it is installed, PowerShell on Windows) and never the network.

The result of the slow probes (GPU name and memory) is cached for the life of the
process; free disk space is measured on every call.

Public API:

- `detect(refresh=False) -> Hardware` (cached) and `Hardware.as_dict()`.
- `memory_budget(hw) -> MemoryBudget`: how much memory a model may use on the GPU
  (unified memory on Apple silicon, VRAM on a graphics card) and in RAM.
- `model_fit(size_bytes, hw, fmt="gguf") -> dict`: "good" | "tight" | "partial" | "cpu"
  | "too_large" | "unsupported", with a reason code the UI translates.
- `llama_build(hw) -> dict`: which official llama.cpp build fits (platform + variant).
- `recommended_backend(hw)`: "mlx" on Apple silicon, else "llamacpp".
- `snapshot(home) -> dict`: everything for `GET /api/hardware`.

Nothing personal leaves this module: no serial numbers, display IDs or host names.
"""

from __future__ import annotations

import json
import logging
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import platform_support

log = logging.getLogger("studio.hardware")

GiB = 1024**3
PROBE_TIMEOUT = 8.0

# Rough extra memory on top of the weights: KV cache and compute buffers. Measured in the
# lab (2026-12-16): Qwen3.6 35B-A3B 4-bit has 19 GiB of weights and a 20 GB footprint while
# chatting; the cache grows with the chat (up to ~2.6 GB at 64k tokens, see llm.CONTEXT_LIMIT).
OVERHEAD_BYTES = 1 * GiB
OVERHEAD_FACTOR = 1.05
# The operating system and other apps need memory too: never plan with all of it.
RAM_SHARE_CPU = 0.60
TIGHT_SHARE = 0.85
VRAM_SHARE = 0.90
# Less graphics memory than this is no graphics card for the memory plan. Built-in graphics (Intel UHD
# and Iris, AMD "Radeon(TM) Graphics") report 128 MB to 2 GB as their own, but compute in the normal, much
# slower memory of the computer. Even the smallest chat model needs a card from 3 GB on. Built-in
# graphics with a large share of the RAM (AMD Strix Halo) count as a card.
MIN_CARD_BYTES = 3 * GiB

# CUDA builds and the minimum NVIDIA driver they need (major version). Older drivers
# fall back to the Vulkan build, which works with any recent GPU driver.
CUDA_BUILDS_LINUX = (("13.5", 580), ("12.8", 570))
CUDA_BUILDS_WINDOWS = (("13.5", 580), ("12.4", 551))


@dataclass
class Gpu:
    name: str
    vendor: str  # "apple" | "nvidia" | "amd" | "intel" | "other"
    vram_bytes: int | None = None  # None: unified memory or unknown
    driver: str | None = None
    metal: str | None = None  # e.g. "metal4" (macOS only)
    cores: int | None = None


@dataclass
class Hardware:
    os: str  # "macos" | "linux" | "windows" | other platform.system().lower()
    os_version: str
    arch: str  # "arm64" | "x64" | other machine name
    cpu: str
    cpu_cores: int
    ram_bytes: int
    apple_silicon: bool = False
    unified_memory: bool = False
    # GPU memory the OS lets one process use on Apple silicon (iogpu.wired_limit_mb), if set
    gpu_wired_limit_bytes: int | None = None
    gpus: list[Gpu] = field(default_factory=list)
    nvidia_smi: bool = False
    vulkan: bool = False
    # Probes that failed (names only), so the UI can say "unknown" instead of guessing
    unknown: list[str] = field(default_factory=list)

    @property
    def metal(self) -> bool:
        return self.apple_silicon or any(g.metal for g in self.gpus)

    @property
    def nvidia(self) -> list[Gpu]:
        return [g for g in self.gpus if g.vendor == "nvidia"]

    @property
    def best_vram(self) -> int:
        values = [g.vram_bytes for g in self.gpus if g.vram_bytes and g.vendor != "apple"]
        return max(values) if values else 0

    def as_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["metal"] = self.metal
        return out


# ---- Command helpers ------------------------------------------------------------
Runner = Callable[[list[str]], str | None]


def _run(argv: list[str]) -> str | None:
    """Run a probe command; None if it is missing, fails or takes too long."""
    exe = argv[0]
    if not os.path.isabs(exe) and shutil.which(exe) is None:
        return None
    if os.path.isabs(exe) and not os.access(exe, os.X_OK):
        return None
    try:
        out = subprocess.run(
            argv, capture_output=True, text=True, timeout=PROBE_TIMEOUT, check=False,
            stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace",
            # Windows: no console window flashes up for powershell/nvidia-smi
            **platform_support.no_window_kwargs(),
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if out.returncode != 0:
        return None
    return out.stdout


def _int(value: Any) -> int | None:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _arch(machine: str) -> str:
    m = machine.lower()
    if m in ("arm64", "aarch64", "armv8", "armv8l"):
        return "arm64"
    if m in ("x86_64", "amd64", "x64"):
        return "x64"
    return m or "unknown"


def _os_name(system: str) -> str:
    s = system.lower()
    return {"darwin": "macos", "windows": "windows", "linux": "linux"}.get(s, s or "unknown")


def _vendor(name: str) -> str:
    n = name.lower()
    if "nvidia" in n or "geforce" in n or "quadro" in n or "rtx" in n or "tesla" in n:
        return "nvidia"
    if "amd" in n or "radeon" in n or "ati " in n:
        return "amd"
    if "intel" in n or "arc" in n.split():
        return "intel"
    if "apple" in n:
        return "apple"
    return "other"


# ---- Probes -----------------------------------------------------------------------
def _ram_bytes(os_name: str, run: Runner) -> int | None:
    if os_name == "macos":
        value = _int(run(["/usr/sbin/sysctl", "-n", "hw.memsize"]))
        if value:
            return value
    if os_name == "windows":
        return _windows_ram()
    try:
        return int(os.sysconf("SC_PAGE_SIZE")) * int(os.sysconf("SC_PHYS_PAGES"))
    except (AttributeError, OSError, ValueError):
        pass
    try:
        text = Path("/proc/meminfo").read_text(encoding="utf-8")
    except OSError:
        return None
    m = re.search(r"^MemTotal:\s+(\d+)\s*kB", text, re.M)
    return int(m.group(1)) * 1024 if m else None


def _windows_ram() -> int | None:
    try:
        import ctypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):  # type: ignore[attr-defined]
            return int(stat.ullTotalPhys)
    except Exception:  # noqa: BLE001 - best effort
        return None
    return None


def _cpu_name(os_name: str, run: Runner) -> str | None:
    if os_name == "macos":
        out = run(["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"])
        if out and out.strip():
            return out.strip()
    if os_name == "linux":
        try:
            text = Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        for key in ("model name", "Hardware", "Processor", "cpu model"):
            m = re.search(rf"^{key}\s*:\s*(.+)$", text, re.M)
            if m:
                return m.group(1).strip()
    name = platform.processor()
    return name.strip() if name and name.strip() else None


def _mac_gpus(run: Runner) -> list[Gpu] | None:
    out = run(["/usr/sbin/system_profiler", "SPDisplaysDataType", "-json"])
    if not out:
        return None
    return parse_system_profiler(out)


def parse_system_profiler(text: str) -> list[Gpu]:
    """GPUs from `system_profiler SPDisplaysDataType -json` (no display serials kept)."""
    try:
        data = json.loads(text)
    except ValueError:
        return []
    gpus: list[Gpu] = []
    for item in (data.get("SPDisplaysDataType") or []) if isinstance(data, dict) else []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("sppci_model") or item.get("_name") or "GPU")
        metal = item.get("spdisplays_mtlgpufamilysupport") or item.get("spdisplays_metal")
        metal_name = str(metal).replace("spdisplays_", "") if metal else None
        # Dedicated VRAM only (Intel Macs with a discrete GPU); shared memory is not VRAM
        vram = parse_size(str(item["spdisplays_vram"])) if item.get("spdisplays_vram") else None
        vendor = _vendor(name)
        if str(item.get("spdisplays_vendor") or "").endswith("Apple"):
            vendor = "apple"
        gpus.append(Gpu(name=name, vendor=vendor, vram_bytes=vram, metal=metal_name, cores=_int(item.get("sppci_cores"))))
    return gpus


def parse_size(text: str) -> int | None:
    """"8 GB", "8192 MB", "16384 MiB" -> bytes."""
    m = re.search(r"([\d.]+)\s*([KMGT])i?B", text, re.I)
    if not m:
        return None
    factor = {"K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}[m.group(2).upper()]
    try:
        return int(float(m.group(1)) * factor)
    except ValueError:
        return None


def parse_nvidia_smi(text: str) -> list[Gpu]:
    """`nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader,nounits`."""
    gpus: list[Gpu] = []
    for line in text.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 2 or not parts[0]:
            continue
        mib = _int(parts[1])
        gpus.append(Gpu(
            name=parts[0], vendor="nvidia", vram_bytes=mib * 1024**2 if mib else None,
            driver=parts[2] if len(parts) > 2 and parts[2] else None,
        ))
    return gpus


def _nvidia(run: Runner) -> list[Gpu] | None:
    exe = shutil.which("nvidia-smi")
    if exe is None and sys.platform == "win32":
        candidate = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "nvidia-smi.exe"
        exe = str(candidate) if candidate.is_file() else None
    if exe is None:
        return None
    out = run([exe, "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits"])
    return parse_nvidia_smi(out) if out else None


def _linux_other_gpus() -> list[Gpu]:
    """AMD/Intel GPUs from sysfs (VRAM for amdgpu); best effort, no extra tools."""
    gpus: list[Gpu] = []
    root = Path("/sys/class/drm")
    try:
        cards = sorted(p for p in root.iterdir() if re.fullmatch(r"card\d+", p.name))
    except OSError:
        return gpus
    names = {"0x1002": "amd", "0x8086": "intel", "0x10de": "nvidia"}
    for card in cards:
        dev = card / "device"
        try:
            vendor_id = (dev / "vendor").read_text().strip()
        except OSError:
            continue
        vendor = names.get(vendor_id, "other")
        if vendor == "nvidia":
            continue  # nvidia-smi knows better
        vram = None
        try:
            vram = int((dev / "mem_info_vram_total").read_text().strip())
        except (OSError, ValueError):
            pass
        label = {"amd": "AMD GPU", "intel": "Intel GPU"}.get(vendor, "GPU")
        gpus.append(Gpu(name=label, vendor=vendor, vram_bytes=vram or None))
    return gpus


def parse_windows_gpus(text: str) -> list[Gpu]:
    """JSON from PowerShell `Get-CimInstance Win32_VideoController | Select Name,AdapterRAM,DriverVersion`."""
    try:
        data = json.loads(text)
    except ValueError:
        return []
    items = data if isinstance(data, list) else [data]
    gpus: list[Gpu] = []
    for item in items:
        if not isinstance(item, dict) or not item.get("Name"):
            continue
        name = str(item["Name"])
        ram = _int(item.get("AdapterRAM"))
        # AdapterRAM is a 32-bit field: 4 GB or more reads as ~4 GB. Mark it unknown then.
        vram = ram if ram and ram < 4 * GiB - 1024**2 else None
        gpus.append(Gpu(name=name, vendor=_vendor(name), vram_bytes=vram, driver=item.get("DriverVersion")))
    return gpus


# Display adapters in the registry: HardwareInformation.qwMemorySize is the real VRAM
# (64-bit), where Win32_VideoController.AdapterRAM stops at 4 GB
DISPLAY_CLASS_KEY = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"


def _registry_vram() -> dict[str, int]:
    """{DriverDesc: bytes} of the display adapters (Windows registry, read-only). Best effort."""
    out: dict[str, int] = {}
    try:
        import winreg
    except ImportError:
        return out
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, DISPLAY_CLASS_KEY)  # type: ignore[attr-defined]
    except OSError:
        return out
    with root:
        for i in range(64):
            try:
                sub = winreg.EnumKey(root, i)  # type: ignore[attr-defined]
            except OSError:
                break
            if not sub.isdigit():
                continue
            try:
                with winreg.OpenKey(root, sub) as key:  # type: ignore[attr-defined]
                    desc = winreg.QueryValueEx(key, "DriverDesc")[0]  # type: ignore[attr-defined]
                    size = winreg.QueryValueEx(key, "HardwareInformation.qwMemorySize")[0]  # type: ignore[attr-defined]
            except OSError:
                continue
            if isinstance(size, bytes):
                size = int.from_bytes(size[:8], "little")
            if isinstance(desc, str) and isinstance(size, int) and size > 0:
                out[desc] = max(size, out.get(desc, 0))
    return out


def apply_registry_vram(gpus: list[Gpu], vram: dict[str, int]) -> list[Gpu]:
    """The larger of AdapterRAM and the registry value counts, by adapter name.

    AdapterRAM ends at 4 GB, and Intel Arc cards report only about 2 GB there."""
    by_name = {k.strip().casefold(): v for k, v in vram.items()}
    for g in gpus:
        g.vram_bytes = max(g.vram_bytes or 0, by_name.get(g.name.strip().casefold()) or 0) or None
    return gpus


def _windows_gpus(run: Runner) -> list[Gpu] | None:
    out = run([
        "powershell", "-NoProfile", "-NonInteractive", "-Command",
        "Get-CimInstance Win32_VideoController | Select-Object Name,AdapterRAM,DriverVersion | ConvertTo-Json -Compress",
    ])
    if not out:
        return None
    return apply_registry_vram(parse_windows_gpus(out), _registry_vram())


def windows_version(version: str) -> str:
    """platform.version() "10.0.22631" -> "11 (22631)"; builds from 22000 on are Windows 11."""
    parts = version.split(".")
    build = _int(parts[2]) if len(parts) >= 3 else None
    if build is None:
        return version
    return f"{'11' if build >= 22000 else '10'} ({build})"


def system_version() -> str:
    """The version of this system without starting a program: "26.7.3", "11 (22631)"."""
    if platform_support.IS_MACOS:
        return platform.mac_ver()[0]
    return windows_version(platform.version()) if platform_support.IS_WINDOWS else platform.release()


def image_build_runs(os_name: str, arch: str, version: str) -> bool:
    """Is this system new enough for the stable-diffusion.cpp build it would get?

    Mac with an Intel processor: the official Mac build is made for macOS 26. Windows on arm64: there is
    only the x64 build, and only Windows 11 translates x64 programs for ARM. Everywhere else: yes.
    """
    if (os_name, arch) == ("macos", "x64"):
        major = _int(version.split(".")[0]) or 0
        return major >= 16  # programs made before macOS 26 can be told "16" instead of "26"
    if (os_name, arch) == ("windows", "arm64"):
        return version.startswith("11")
    return True


def _vulkan_present(os_name: str) -> bool:
    if os_name == "linux":
        for d in ("/usr/lib", "/usr/lib64", "/usr/lib/x86_64-linux-gnu", "/usr/lib/aarch64-linux-gnu"):
            if Path(d, "libvulkan.so.1").exists():
                return True
        return shutil.which("vulkaninfo") is not None
    if os_name == "windows":
        root = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "vulkan-1.dll"
        return root.is_file()
    return False


def probe(run: Runner = _run, system: str | None = None, machine: str | None = None) -> Hardware:
    """Ask the operating system (uncached). `run` is replaceable in tests."""
    os_name = _os_name(system or platform.system())
    raw_machine = machine or platform.machine()
    arch = _arch(raw_machine)
    unknown: list[str] = []
    if os_name == "macos":
        version = (run(["/usr/bin/sw_vers", "-productVersion"]) or platform.mac_ver()[0] or "").strip()
        # A Python under Rosetta reports x86_64: ask the kernel what the chip is
        if _int(run(["/usr/sbin/sysctl", "-n", "hw.optional.arm64"])) == 1:
            arch = "arm64"
    elif os_name == "windows":
        version = windows_version(platform.version() or "") if system is None else (platform.release() or "")
    else:
        version = platform.release() or ""
    ram = _ram_bytes(os_name, run)
    if not ram:
        unknown.append("ram")
    cpu = _cpu_name(os_name, run) or raw_machine or "CPU"
    cores = os.cpu_count() or 1
    apple_silicon = os_name == "macos" and arch == "arm64"
    gpus: list[Gpu] = []
    wired = None
    if os_name == "macos":
        found = _mac_gpus(run)
        if found is None:
            unknown.append("gpu")
        gpus = found or []
        if apple_silicon:
            mb = _int(run(["/usr/sbin/sysctl", "-n", "iogpu.wired_limit_mb"]))
            wired = mb * 1024**2 if mb else None
            if not gpus:
                gpus = [Gpu(name=cpu, vendor="apple", metal="metal")]
    nvidia = _nvidia(run)
    if nvidia:
        gpus += nvidia
    if os_name == "linux":
        gpus += _linux_other_gpus()
    elif os_name == "windows":
        found = _windows_gpus(run)
        if found is None:
            unknown.append("gpu")
        elif nvidia:
            # nvidia-smi already reported NVIDIA cards with their real VRAM
            gpus += [g for g in found if g.vendor != "nvidia"]
        else:
            gpus += found
    return Hardware(
        os=os_name, os_version=version, arch=arch, cpu=cpu, cpu_cores=cores, ram_bytes=ram or 0,
        apple_silicon=apple_silicon, unified_memory=apple_silicon, gpu_wired_limit_bytes=wired,
        gpus=gpus, nvidia_smi=nvidia is not None, vulkan=_vulkan_present(os_name), unknown=unknown,
    )


_cache: Hardware | None = None
_cache_lock = threading.Lock()


def detect(refresh: bool = False) -> Hardware:
    """Cached hardware info (the first call takes up to a second; call it in a thread)."""
    global _cache
    with _cache_lock:
        if _cache is None or refresh:
            try:
                _cache = probe()
            except Exception:  # noqa: BLE001 - never break the app over a probe
                log.exception("Hardware detection failed")
                _cache = Hardware(
                    os=_os_name(platform.system()), os_version="", arch=_arch(platform.machine()), cpu="CPU",
                    cpu_cores=os.cpu_count() or 1, ram_bytes=0, unknown=["ram", "gpu"],
                )
        return _cache


def disk_free(path: Path) -> int | None:
    """Free bytes on the volume of `path` (or its nearest existing parent)."""
    return platform_support.disk_free(Path(path).expanduser())


# ---- Planning -----------------------------------------------------------------------
@dataclass
class MemoryBudget:
    gpu_bytes: int  # memory a model may use on the GPU (unified: share of RAM)
    ram_bytes: int  # total RAM
    unified: bool
    kind: str  # "unified" | "discrete" | "cpu"

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def memory_budget(hw: Hardware) -> MemoryBudget:
    if hw.unified_memory:
        if hw.gpu_wired_limit_bytes:
            gpu = hw.gpu_wired_limit_bytes
        else:
            # Metal's default working-set limit: about 2/3 of RAM up to 36 GB, 3/4 above
            gpu = int(hw.ram_bytes * (0.75 if hw.ram_bytes > 36 * GiB else 2 / 3))
        return MemoryBudget(gpu_bytes=gpu, ram_bytes=hw.ram_bytes, unified=True, kind="unified")
    vram = hw.best_vram
    if vram >= MIN_CARD_BYTES and hw.os != "macos":  # a Mac with an Intel processor computes on the processor (llama_build)
        return MemoryBudget(gpu_bytes=int(vram * VRAM_SHARE), ram_bytes=hw.ram_bytes, unified=False, kind="discrete")
    return MemoryBudget(gpu_bytes=0, ram_bytes=hw.ram_bytes, unified=False, kind="cpu")


def needed_bytes(size_bytes: int) -> int:
    """Memory a model needs while chatting: weights plus KV cache and buffers (estimate)."""
    return int(size_bytes * OVERHEAD_FACTOR) + OVERHEAD_BYTES


def model_fit(size_bytes: int, hw: Hardware, fmt: str = "gguf") -> dict[str, Any]:
    """Does a model of this download size run here, and how well?

    fit: "good" (all on the GPU / in unified memory), "tight" (fits, but other apps must
    be closed), "partial" (part on the GPU, rest on the CPU: slower), "cpu" (CPU only:
    slow), "too_large", "unsupported" (format cannot run on this machine, e.g. MLX
    outside Apple silicon). `reason` is a stable code for the UI catalog.
    """
    need = needed_bytes(size_bytes)
    out: dict[str, Any] = {"needed_bytes": need}
    if fmt == "mlx" and not hw.apple_silicon:
        return {**out, "fit": "unsupported", "reason": "mlx_needs_apple_silicon"}
    if hw.ram_bytes <= 0:
        return {**out, "fit": "unknown", "reason": "ram_unknown"}
    budget = memory_budget(hw)
    if budget.unified:
        if need <= budget.gpu_bytes:
            return {**out, "fit": "good", "reason": "fits_unified"}
        if need <= hw.ram_bytes * TIGHT_SHARE:
            return {**out, "fit": "tight", "reason": "close_other_apps"}
        return {**out, "fit": "too_large", "reason": "not_enough_memory"}
    if budget.gpu_bytes and need <= budget.gpu_bytes:
        return {**out, "fit": "good", "reason": "fits_vram"}
    if budget.gpu_bytes and need <= budget.gpu_bytes + hw.ram_bytes * RAM_SHARE_CPU:
        return {**out, "fit": "partial", "reason": "partial_offload"}
    if need <= hw.ram_bytes * RAM_SHARE_CPU:
        return {**out, "fit": "cpu", "reason": "cpu_only"}
    return {**out, "fit": "too_large", "reason": "not_enough_memory"}


def _driver_major(driver: str | None) -> int | None:
    """NVIDIA driver major version (566 for "566.36").

    Without nvidia-smi, Windows reports the driver as "32.0.15.6636" (Win32_VideoController):
    the last five digits of the two last parts are the NVIDIA version 566.36.
    """
    if not driver:
        return None
    win = re.fullmatch(r"\s*\d+\.\d+\.(\d+)\.(\d+)\s*", driver)
    if win:
        digits = win.group(1) + win.group(2).zfill(4)
        if len(digits) >= 5:
            return int(digits[-5:-2])
    m = re.match(r"(\d+)", driver)
    return int(m.group(1)) if m else None


def nvidia_driver_major(hw: Hardware) -> int:
    """Highest NVIDIA driver major version from nvidia-smi (e.g. 572), 0 without NVIDIA."""
    return max((_driver_major(g.driver) or 0 for g in hw.nvidia), default=0)


def llama_build(hw: Hardware) -> dict[str, Any]:
    """The official llama.cpp release build for this machine.

    Returns {"platform": "macos-arm64" | "macos-x64" | "linux-x64" | "linux-arm64" | "windows-x64" |
    "windows-arm64" | None, "variant": "metal" | "cpu" | "vulkan" | "cuda-<ver>",
    "asset_suffix": the release asset name without the "llama-<build>-bin-" prefix}.
    """
    if hw.os == "macos":
        if hw.arch == "arm64":
            return {"platform": "macos-arm64", "variant": "metal", "asset_suffix": "macos-arm64.tar.gz"}
        # Upstream makes this build without Metal, so a graphics card in an Intel Mac is not used
        return {"platform": "macos-x64", "variant": "cpu", "asset_suffix": "macos-x64.tar.gz"}
    nvidia = hw.nvidia
    driver = max((_driver_major(g.driver) or 0 for g in nvidia), default=0)
    if hw.os == "linux":
        plat = "linux-arm64" if hw.arch == "arm64" else "linux-x64"
        arch = "arm64" if hw.arch == "arm64" else "x64"
        if nvidia and arch == "x64":
            for ver, need in CUDA_BUILDS_LINUX:
                if driver >= need:
                    return {"platform": plat, "variant": f"cuda-{ver}", "asset_suffix": f"ubuntu-cuda-{ver}-x64.tar.gz"}
        if (nvidia or any(g.vendor in ("amd", "intel") for g in hw.gpus)) and hw.vulkan:
            return {"platform": plat, "variant": "vulkan", "asset_suffix": f"ubuntu-vulkan-{arch}.tar.gz"}
        return {"platform": plat, "variant": "cpu", "asset_suffix": f"ubuntu-{arch}.tar.gz"}
    if hw.os == "windows":
        arch = "arm64" if hw.arch == "arm64" else "x64"
        plat = f"windows-{arch}"
        if nvidia and arch == "x64":
            for ver, need in CUDA_BUILDS_WINDOWS:
                if driver >= need:
                    return {"platform": plat, "variant": f"cuda-{ver}", "asset_suffix": f"win-cuda-{ver}-x64.zip",
                            "runtime_suffix": f"win-cuda-{ver}-x64.zip"}
        if (nvidia or any(g.vendor in ("amd", "intel") for g in hw.gpus)) and arch == "x64":
            return {"platform": plat, "variant": "vulkan", "asset_suffix": "win-vulkan-x64.zip"}
        return {"platform": plat, "variant": "cpu", "asset_suffix": f"win-cpu-{arch}.zip"}
    return {"platform": None, "variant": None, "asset_suffix": None, "reason": "os_unsupported"}


def recommended_backend(hw: Hardware) -> str:
    """Chat backend: MLX on Apple silicon (fastest there), llama.cpp everywhere else."""
    return "mlx" if hw.apple_silicon else "llamacpp"


def snapshot(home: Path | None = None, refresh: bool = False) -> dict[str, Any]:
    """Everything for `GET /api/hardware`."""
    hw = detect(refresh=refresh)
    return {
        **hw.as_dict(),
        "budget": memory_budget(hw).as_dict(),
        "disk_free_bytes": disk_free(home) if home is not None else None,
        "recommended_backend": recommended_backend(hw),
        "llama_build": llama_build(hw),
    }


def register(app: Any, studio: Any) -> None:
    """`GET /api/hardware` (read-only; `?refresh=1` probes again)."""
    import asyncio

    @app.get("/api/hardware")
    async def get_hardware(refresh: bool = False):
        data = await asyncio.to_thread(snapshot, studio.settings.home, refresh)
        llm = getattr(studio, "llm", None)
        if llm is not None:
            data["llm_backend"] = getattr(llm, "backend_id", None)
        return data
