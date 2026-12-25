#!/usr/bin/env python3
"""Select bounded inference workers from actual CPU topology and AC status."""
import os
from pathlib import Path


def choose_profile(logical: int, physical: int, on_battery: bool, mode: str = "auto", reserve: int = 2):
    logical = max(1, logical)
    physical = max(1, min(physical, logical))
    available = max(1, logical - max(2, reserve))
    if mode not in {"auto", "balanced", "performance", "battery"}:
        mode = "auto"
    if mode == "auto":
        mode = "battery" if on_battery else "performance"
    # Generation is memory-bandwidth bound; avoid SMT oversubscription.
    limit = {"battery": 2, "balanced": 3, "performance": 6}[mode]
    threads = min(available, physical, limit)
    batch = min(available, 6 if mode == "performance" else 3, max(threads, physical))
    return mode, threads, max(threads, batch)


def topology(sys_cpu=Path("/sys/devices/system/cpu")):
    try:
        cpus = os.sched_getaffinity(0)
    except AttributeError:
        cpus = set(range(os.cpu_count() or 1))
    cores = set()
    for cpu in cpus:
        path = sys_cpu / f"cpu{cpu}" / "topology"
        try:
            cores.add(((path / "physical_package_id").read_text().strip(), (path / "core_id").read_text().strip()))
        except OSError:
            cores.add(("unknown", str(cpu)))
    return max(1, len(cpus)), max(1, len(cores))


def battery_powered(root=Path("/sys/class/power_supply")):
    battery = False
    ac_online = False
    try:
        for path in root.iterdir():
            try:
                kind = (path / "type").read_text().strip()
                if kind == "Battery":
                    battery = True
                elif kind in {"Mains", "USB", "USB_C", "USB_PD", "Wireless"}:
                    ac_online |= (path / "online").read_text().strip() == "1"
            except OSError:
                continue
    except OSError:
        pass
    return battery and not ac_online


if __name__ == "__main__":
    import sys
    mode = sys.argv[1] if len(sys.argv) > 1 else "auto"
    reserve = int(sys.argv[2]) if len(sys.argv) > 2 else 2
    print(*choose_profile(*topology(), battery_powered(), mode, reserve))
