"""The machine's load figures: choosing the processor's temperature, reading the graphics card, and
the answer both the hub and an agent give.
"""
import asyncio
from collections import namedtuple

import pytest

from backend import stats

Reading = namedtuple("Reading", "label current high critical")


def sensors(**chips):
    """psutil's sensor list: chip name -> [(label, degrees), ...]."""
    return {name: [Reading(label, deg, None, None) for label, deg in readings] for name, readings in chips.items()}


def test_parse_gpus():
    out = "NVIDIA RTX 4090, 87, 20480, 24576, 71\nBroken, [N/A], 1, 2, 3\nshort,row\n"
    [gpu] = stats.parse_gpus(out)
    assert gpu["name"] == "NVIDIA RTX 4090" and gpu["percent"] == 87 and gpu["temp"] == 71
    assert gpu["memory_used"] == 20480 * 1024 * 1024 and gpu["memory_percent"] == 83.3
    assert stats.parse_gpus("") == []


def test_collect_reads_this_machine():
    data = asyncio.run(stats.collect())
    assert 0 <= data["cpu"]["percent"] <= 100 and data["cpu"]["cores"] >= 1
    assert data["memory"]["total"] > 0 and 0 <= data["memory"]["percent"] <= 100
    assert data["disk"]["total"] > 0 and data["uptime"] > 0
    assert isinstance(data["gpus"], list)
    again = asyncio.run(stats.collect())                       # the second reading uses the first as its start
    assert 0 <= again["cpu"]["percent"] <= 100


def test_every_machine_answers(machine):
    reply = machine.get("/api/machine/stats")
    assert reply.status_code == 200
    body = reply.json()
    assert {"cpu", "memory", "swap", "disk", "temp", "uptime", "gpus"} <= set(body)


def test_temperature_prefers_the_processor_sensor():
    found = sensors(nvme=[("Composite", 61)],                                    # a disk, hotter than the processor
                    coretemp=[("Package id 0", 48), ("Core 0", 52)],
                    acpitz=[("", 70)])
    assert stats.pick_temperature(found) == 48                                    # the package, not the hottest


def test_temperature_amd_and_unlabelled():
    assert stats.pick_temperature(sensors(k10temp=[("Tctl", 55.25), ("Tccd1", 40)])) == 55
    assert stats.pick_temperature(sensors(cpu_thermal=[("", 47.8)])) == 48       # no label: its own reading
    assert stats.pick_temperature(sensors(coretemp=[("Core 0", 50), ("Core 1", 58)])) == 58   # no package: the hottest core


def test_temperature_falls_back_to_the_hottest_sensor_and_then_to_nothing():
    assert stats.pick_temperature(sensors(acpitz=[("", 40), ("", 65.5), ("", 0)], nvme=[("", 61)])) == 66
    assert stats.pick_temperature(sensors(acpitz=[("", 0), ("", 200)])) is None   # broken readings are ignored
    assert stats.pick_temperature({}) is None


def test_a_machine_without_psutil_says_so(machine, monkeypatch):
    monkeypatch.setitem(__import__("sys").modules, "psutil", None)               # makes `import psutil` fail
    reply = machine.get("/api/machine/stats")
    assert reply.status_code == 501 and "error" in reply.json()
    assert machine.get("/api/file/capabilities").status_code == 200              # the rest still works
