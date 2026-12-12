from __future__ import annotations

import glob

W1_DEVICE_GLOB = "/sys/bus/w1/devices/28-*"
_POWER_ON_RESET_C = 85.0


def list_devices() -> list[str]:
    return sorted(path.rsplit("/", 1)[-1] for path in glob.glob(W1_DEVICE_GLOB))


def read_temperature_c(device_id: str | None = None) -> float:
    if device_id is None:
        devices = list_devices()
        if not devices:
            raise RuntimeError("no DS18B20 found")
        if len(devices) > 1:
            raise RuntimeError(f"multiple DS18B20s found ({', '.join(devices)}); set WATER_TEMP_DEVICE_IDS")
        device_id = devices[0]

    with open(f"/sys/bus/w1/devices/{device_id}/w1_slave") as handle:
        lines = handle.read().splitlines()

    if len(lines) < 2 or not lines[0].strip().endswith("YES"):
        raise ValueError(f"DS18B20 {device_id} CRC failure")

    _, _, raw = lines[1].partition("t=")
    if not raw:
        raise ValueError(f"DS18B20 {device_id} missing temperature field")

    celsius = int(raw) / 1000.0
    if celsius == _POWER_ON_RESET_C:
        raise ValueError(f"DS18B20 {device_id} returned power-on reset value (85.0 C)")
    return celsius
