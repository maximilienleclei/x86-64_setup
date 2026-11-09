"""Live compute resource utilization, as game overlays (MangoHud, Steam) show it.

Read from /proc and sysfs only (no root, no subprocesses, each sample well under
a millisecond): CPU load/temperature/clock, GPU load/temperature/clock/power,
VRAM and RAM use. Sensors that don't exist on a host (or need root, like CPU
power via RAPL) read as None.
"""

import os
from dataclasses import dataclass
from pathlib import Path

HWMON = Path("/sys/class/hwmon")
DRM = Path("/sys/class/drm")
CPUFREQ = Path("/sys/devices/system/cpu")

# hwmon driver -> temperature label to report (first match wins)
CPU_TEMP_SENSORS = [("k10temp", "Tctl"), ("zenpower", "Tdie"), ("coretemp", "Package id 0")]
GPU_TEMP_LABEL = "edge"  # amdgpu: edge (what MangoHud shows), junction, mem
VRAM_TEMP_LABEL = "mem"


@dataclass
class Sample:
    cpu_load: float | None = None      # %
    cpu_temp: float | None = None      # °C
    cpu_clock: float | None = None     # MHz (average over cores)
    cpu_power: float | None = None     # W
    gpu_load: float | None = None      # %
    gpu_temp: float | None = None      # °C
    gpu_clock: float | None = None     # MHz
    gpu_power: float | None = None     # W
    vram_used: float | None = None     # bytes
    vram_total: float | None = None    # bytes
    vram_temp: float | None = None     # °C
    vram_clock: float | None = None    # MHz
    ram_used: float | None = None      # bytes
    ram_total: float | None = None     # bytes


def _read(path: Path) -> str | None:
    try:
        return path.read_text().strip()
    except OSError:
        return None


def _read_int(path: Path | None) -> int | None:
    if path is None:
        return None
    text = _read(path)
    try:
        return int(text) if text is not None else None
    except ValueError:
        return None


def _labeled(hwmon: Path, kind: str, label: str) -> Path | None:
    """hwmon input file whose label is `label`, e.g. temp1_input for 'edge'."""
    for label_file in sorted(hwmon.glob(f"{kind}*_label")):
        if _read(label_file) == label:
            return label_file.with_name(label_file.name.replace("_label", "_input"))
    return None


def _hwmons() -> dict[str, Path]:
    """hwmon driver name -> its directory (first of each)."""
    found = {}
    for hwmon in sorted(HWMON.glob("hwmon*")):
        name = _read(hwmon / "name")
        if name and name not in found:
            found[name] = hwmon
    return found


def _main_gpu() -> Path | None:
    """amdgpu device with the most VRAM (the discrete card over an iGPU)."""
    best, best_vram = None, -1
    for card in DRM.glob("card[0-9]*"):
        device = card / "device"
        if "-" in card.name or not (device / "gpu_busy_percent").exists():
            continue
        vram = _read_int(device / "mem_info_vram_total") or 0
        if vram > best_vram:
            best, best_vram = device, vram
    return best


class SystemStats:
    """Finds the sensors once; sample() reads them (loads are since the previous sample)."""

    def __init__(self):
        hwmons = _hwmons()

        self._cpu_temp = None
        for driver, label in CPU_TEMP_SENSORS:
            if driver in hwmons:
                self._cpu_temp = _labeled(hwmons[driver], "temp", label)
                if self._cpu_temp:
                    break
        self._cpu_freqs = sorted(CPUFREQ.glob("cpu[0-9]*/cpufreq/scaling_cur_freq"))
        self._rapl = Path("/sys/class/powercap/intel-rapl:0/energy_uj")
        if not os.access(self._rapl, os.R_OK):
            self._rapl = None  # Root only on most distros

        self._gpu = _main_gpu()
        self._gpu_hwmon = None
        if self._gpu:
            self._gpu_hwmon = next(iter(sorted((self._gpu / "hwmon").glob("hwmon*"))), None)
        hw = self._gpu_hwmon
        self._gpu_temp = _labeled(hw, "temp", GPU_TEMP_LABEL) if hw else None
        self._vram_temp = _labeled(hw, "temp", VRAM_TEMP_LABEL) if hw else None
        self._gpu_clock = _labeled(hw, "freq", "sclk") if hw else None
        self._vram_clock = _labeled(hw, "freq", "mclk") if hw else None
        self._gpu_power = None
        if hw:
            for name in ("power1_average", "power1_input"):
                if (hw / name).exists():
                    self._gpu_power = hw / name
                    break

        self._prev_cpu: tuple[int, int] | None = None  # (busy, total) jiffies
        self._prev_energy: tuple[int, float] | None = None  # (µJ, monotonic s)

    def _cpu_load(self) -> float | None:
        line = _read(Path("/proc/stat"))
        if not line:
            return None
        fields = [int(x) for x in line.splitlines()[0].split()[1:]]
        idle = fields[3] + fields[4]  # idle + iowait
        total = sum(fields[:8])  # Excludes guest time (already counted in user)
        prev, self._prev_cpu = self._prev_cpu, (total - idle, total)
        if prev is None or total == prev[1]:
            return None
        return 100 * (total - idle - prev[0]) / (total - prev[1])

    def _cpu_power(self) -> float | None:
        import time
        energy = _read_int(self._rapl)
        if energy is None:
            return None
        now = time.monotonic()
        prev, self._prev_energy = self._prev_energy, (energy, now)
        if prev is None or energy < prev[0] or now == prev[1]:
            return None  # First sample, or the counter wrapped
        return (energy - prev[0]) / 1e6 / (now - prev[1])

    def _cpu_clock(self) -> float | None:
        khz = [k for k in (_read_int(f) for f in self._cpu_freqs) if k]
        return sum(khz) / len(khz) / 1000 if khz else None

    @staticmethod
    def _meminfo() -> tuple[float | None, float | None]:
        info = {}
        for line in (_read(Path("/proc/meminfo")) or "").splitlines():
            key, _, value = line.partition(":")
            info[key] = int(value.split()[0]) * 1024
        if "MemTotal" not in info or "MemAvailable" not in info:
            return None, None
        return info["MemTotal"] - info["MemAvailable"], info["MemTotal"]

    def sample(self) -> Sample:
        s = Sample()
        s.cpu_load = self._cpu_load()
        s.cpu_clock = self._cpu_clock()
        s.cpu_power = self._cpu_power() if self._rapl else None
        if (t := _read_int(self._cpu_temp)) is not None:
            s.cpu_temp = t / 1000
        if self._gpu:
            s.gpu_load = _read_int(self._gpu / "gpu_busy_percent")
            s.vram_used = _read_int(self._gpu / "mem_info_vram_used")
            s.vram_total = _read_int(self._gpu / "mem_info_vram_total")
        if (t := _read_int(self._gpu_temp)) is not None:
            s.gpu_temp = t / 1000
        if (t := _read_int(self._vram_temp)) is not None:
            s.vram_temp = t / 1000
        if (hz := _read_int(self._gpu_clock)) is not None:
            s.gpu_clock = hz / 1e6
        if (hz := _read_int(self._vram_clock)) is not None:
            s.vram_clock = hz / 1e6
        if (uw := _read_int(self._gpu_power)) is not None:
            s.gpu_power = uw / 1e6
        s.ram_used, s.ram_total = self._meminfo()
        return s
