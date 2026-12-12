from __future__ import annotations

import datetime
import hashlib
import os
import socket
import uuid
from pathlib import Path

from dotenv import load_dotenv

_PI_DIR = Path(__file__).resolve().parent
load_dotenv(_PI_DIR / ".env")

# Timing
SAMPLE_INTERVAL_S = 30
SYNC_INTERVAL_S = int(os.environ.get("HYDRO_SYNC_INTERVAL_S", "30"))

# Basins
MASTER_BASIN = "master"
BASIN_IDS = ["basin_1"]

# Sensor validity limits
VALIDITY_RULES = {
    "ph":          {"min": 3.0, "max": 9.0, "max_change_per_s": 0.05},
    "ec":          {"min": 0.0, "max": 5.0, "max_change_per_s": 0.1, "stuck_check": False},
    "temperature": {"min": 0.0, "max": 40.0},
    "water_temp":  {"min": 0.0, "max": 40.0},
    "humidity":    {"min": 0.0, "max": 100.0},
    "co2":         {"min": 0.0, "max": 10000.0},
    "light":       {"min": 0.0, "max": 150000.0},
    "water_level": {"min": 0.0, "max": 1.0, "stuck_check": False},
}
STUCK_READING_COUNT = 20
STUCK_VALUE_DECIMALS = 4

# Fan control
FAN_ON_TEMP_F = 75.0
FAN_OFF_TEMP_F = 75.0
# Fans are driven on their blue PWM wire (12V always on). Needs hardware PWM:
# add `dtoverlay=pwm` to /boot/firmware/config.txt and reboot once.
FAN_PWM_GPIO = 18
FAN_PWM_FREQ_HZ = 25_000
# Inverted on this build (bench-tested 2026-12-07): pin held low runs the fans, high stops them.
FAN_ON_DUTY = 0.0
FAN_OFF_DUTY = 100.0


def _pwm_chip_and_channel(gpio: int) -> tuple[int, int]:
    # Pi 4: pwmchip0, GPIO 12/18 -> ch 0, 13/19 -> ch 1. Pi 5: pwmchip2, 12/13/18/19 -> ch 0-3.
    try:
        model = Path("/proc/device-tree/model").read_text(errors="ignore")
    except OSError:
        model = ""
    if "Raspberry Pi 5" in model:
        chip, channels = 2, {12: 0, 13: 1, 18: 2, 19: 3}
    else:
        chip, channels = 0, {12: 0, 18: 0, 13: 1, 19: 1}
    chip = int(os.environ.get("HYDRO_FAN_PWM_CHIP", chip))
    channel = int(os.environ.get("HYDRO_FAN_PWM_CHANNEL", channels.get(gpio, 0)))
    return chip, channel


FAN_PWM_CHANNELS: dict[str, tuple[int, int]] = {"basin_1": _pwm_chip_and_channel(FAN_PWM_GPIO)}
FAN_STALE_READING_S = 600

# ADS1115 ADC and pH probe
ADS1115_ADDRESS = 0x48
ADS1115_PGA = 1
PH_ADC_CHANNEL = 0
PH_SLOPE = 25.1572
PH_INTERCEPT = -18.6824
PH_SAMPLES_PER_READ = 5

# Edenic API (Bluelab Guardian EC)
EDENIC_API_BASE_URL = "https://api.edenic.io/api/v1"
EDENIC_API_KEY = os.environ.get("EDENIC_API_KEY", "")
EDENIC_ORGANIZATION_ID = os.environ.get("EDENIC_ORGANIZATION_ID", "")
EDENIC_DEVICE_ID = os.environ.get("EDENIC_DEVICE_ID", "")
EDENIC_MIN_POLL_S = 60
EDENIC_REQUEST_TIMEOUT_S = 10
EDENIC_EC_KEY = "electrical_conductivity"
EDENIC_MAX_READING_AGE_S = 600

# Water level (SEN0204, BCM pin)
WATER_LEVEL_GPIO_PIN = 17

# Water temperature (DS18B20 1-Wire)
WATER_TEMP_DEVICE_IDS: dict[str, str] = {}

# Light (VEML7700, I2C 0x10)
VEML7700_GAIN = 0.125
VEML7700_INTEGRATION_MS = 100

# SQLite
DB_PATH = str(_PI_DIR / "hydro.db")
SYNC_BATCH_LIMIT = 300
SQLITE_BUSY_TIMEOUT_S = 2

# Remote schema mapping
REMOTE_COLUMNS = {
    "ph": "ph",
    "ec": "ec",
    "temperature": "temperature_c",
    "humidity": "humidity",
    "light": "light_intensity",
    "co2": "co2",
    "water_temp": "water_temp",
    "water_level": "water_level",
}
BOOLEAN_COLUMNS = {"water_level"}
INTEGER_COLUMNS = {"co2"}


def remote_value(local: str, value):
    if value is None:
        return None
    if local in BOOLEAN_COLUMNS:
        return value >= 0.5
    if local in INTEGER_COLUMNS:
        return int(round(value))
    return value


# BLE
BLE_SERVICE_UUID = "6e3a1f80-5c21-4a7e-9d1b-2f8c4a0e7b31"
BLE_CONTROL_UUID = "6e3a1f81-5c21-4a7e-9d1b-2f8c4a0e7b31"
BLE_DATA_UUID = "6e3a1f82-5c21-4a7e-9d1b-2f8c4a0e7b31"
BLE_DEVICE_PREFIX = "HydroPi"
BLE_NOTIFY_GAP_S = 0.02
BLE_MAX_ROWS = 50
BLE_STALE_AFTER_S = 180

# Supabase
SUPABASE_URL = os.environ.get("SUPABASE_URL", "")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY", "")
SUPABASE_READINGS_TABLE = "sensor_readings"
SUPABASE_USERNAME = os.environ.get("SUPABASE_USERNAME", "admin")

# Device identity
DEVICE_HASH_LENGTH = 8
_SERIAL_PATHS = ("/sys/firmware/devicetree/base/serial-number", "/proc/device-tree/serial-number")


def _read_text(path: str) -> str:
    try:
        with open(path, encoding="ascii", errors="ignore") as f:
            return f.read()
    except OSError:
        return ""


def _usable(value: str) -> bool:
    return bool(value) and value.strip("0") != ""


def hardware_id() -> tuple[str, str]:
    for path in _SERIAL_PATHS:
        serial = _read_text(path).strip("\x00 \n\t").lower()
        if _usable(serial):
            return path, serial
    for line in _read_text("/proc/cpuinfo").splitlines():
        if line.lower().startswith("serial"):
            serial = line.split(":", 1)[1].strip().lower()
            if _usable(serial):
                return "/proc/cpuinfo", serial
    machine_id = _read_text("/etc/machine-id").strip().lower()
    if _usable(machine_id):
        return "/etc/machine-id", machine_id
    node = uuid.getnode()
    if not (node >> 40) & 1:
        return "mac", f"{node:012x}"
    return "hostname", socket.gethostname()


def device_name(hw_id: str) -> str:
    digest = hashlib.sha256(hw_id.encode()).hexdigest()[:DEVICE_HASH_LENGTH]
    return f"{BLE_DEVICE_PREFIX}-{digest}"


DEVICE_ID_SOURCE, _DEVICE_ID = hardware_id()
DEVICE_NAME = device_name(_DEVICE_ID)
SYSTEM_NAME = os.environ.get("HYDRO_SYSTEM_NAME") or DEVICE_NAME

REMOTE_RECORD_COLUMNS = ("id", "recorded_at", "username", "system_name", *REMOTE_COLUMNS.values())


def remote_record(row) -> dict:
    recorded_at = datetime.datetime.fromtimestamp(row["ts"], tz=datetime.timezone.utc).isoformat()
    record = {
        "id": row["id"],
        "recorded_at": recorded_at,
        "username": SUPABASE_USERNAME,
        "system_name": SYSTEM_NAME,
    }
    for local, remote in REMOTE_COLUMNS.items():
        record[remote] = remote_value(local, row[local])
    return record
