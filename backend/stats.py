"""How busy this machine is: processor, memory, disk, temperature and, where there is one, the
NVIDIA graphics card.

psutil reads the system (Linux, and macOS later); nvidia-smi, when installed, reports the card. The
page asks for this only while the machine list is open, so nothing runs in the background.
psutil is imported when first needed: a machine that has the new code but not the new package yet
only reports that it cannot say, and everything else keeps working.
"""
import asyncio
import os
import shutil
import time

from backend.config import HOME

# The processor counters only grow, so a percentage needs two readings. psutil keeps the last one:
# when the page asks every few seconds, the time between its requests is the interval.
_last_cpu = 0.0                # when the processor was last read
_FRESH = 30.0                  # an older reading is not a fair start: take a new one

# Sensor chips that are the processor itself, and the reading on each that stands for it
CPU_CHIPS = {"coretemp": "Package id 0", "k10temp": "Tctl", "zenpower": "Tdie", "cpu_thermal": "",
             "cpu-thermal": "", "soc_thermal": ""}


def pick_temperature(sensors: dict):
    """The processor's temperature in degrees from psutil's sensor list (name -> readings); failing
    that the hottest sensor there is; None when there is none (virtual machines usually have none)."""
    def valid(reading):
        value = getattr(reading, "current", None)
        return isinstance(value, (int, float)) and 0 < value < 150

    for name, wanted in CPU_CHIPS.items():
        readings = [r for r in sensors.get(name) or [] if valid(r)]
        if not readings:
            continue
        for r in readings:
            if wanted and (r.label or "") == wanted:
                return round(r.current)
        return round(max(r.current for r in readings))
    everything = [r.current for readings in sensors.values() for r in readings if valid(r)]
    return round(max(everything)) if everything else None


def parse_gpus(text: str) -> list:
    """Rows of `nvidia-smi --query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu`."""
    gpus = []
    for line in text.strip().splitlines():
        cells = [c.strip() for c in line.split(",")]
        if len(cells) < 5:
            continue
        try:
            used, total = int(cells[2]) * 1024 * 1024, int(cells[3]) * 1024 * 1024
            gpus.append({"name": cells[0], "percent": int(cells[1]), "memory_used": used, "memory_total": total,
                         "memory_percent": round(100.0 * used / total, 1) if total else 0.0,
                         "temp": int(cells[4])})
        except ValueError:      # "[N/A]" on some cards
            continue
    return gpus


async def _gpus() -> list:
    if not shutil.which("nvidia-smi"):
        return []
    try:
        proc = await asyncio.create_subprocess_exec(
            "nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
            "--format=csv,noheader,nounits", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=3)
        return parse_gpus(out.decode("utf-8", "replace")) if proc.returncode == 0 else []
    except (OSError, asyncio.TimeoutError):
        return []


async def collect() -> dict:
    """Raises ImportError when psutil is not installed."""
    global _last_cpu
    import psutil

    if time.monotonic() - _last_cpu > _FRESH:
        psutil.cpu_percent(None)        # the first reading only starts the clock
        await asyncio.sleep(0.25)
    cpu = psutil.cpu_percent(None)
    _last_cpu = time.monotonic()

    memory, swap, disk = psutil.virtual_memory(), psutil.swap_memory(), psutil.disk_usage(HOME)
    try:
        sensors = psutil.sensors_temperatures()      # not on every system
    except (AttributeError, OSError):
        sensors = {}
    try:
        load = [round(x, 2) for x in os.getloadavg()]
    except OSError:
        load = []
    return {
        "cpu": {"percent": round(cpu, 1), "cores": psutil.cpu_count() or 1, "load": load},
        "memory": {"total": memory.total, "used": memory.total - memory.available,
                   "percent": round(100.0 * (memory.total - memory.available) / memory.total, 1) if memory.total else 0.0},
        "swap": {"total": swap.total, "used": swap.used, "percent": round(swap.percent, 1)},
        "disk": {"path": HOME, "total": disk.total, "used": disk.used, "percent": round(disk.percent, 1)},
        "temp": pick_temperature(sensors),
        "uptime": int(time.time() - psutil.boot_time()),
        "gpus": await _gpus(),
    }
