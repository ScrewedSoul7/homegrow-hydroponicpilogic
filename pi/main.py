from __future__ import annotations

import csv
from datetime import datetime
import math
import os
from pathlib import Path
import signal
import statistics
import threading
import time

import db
import sync
from config import (
    BASIN_IDS,
    DEVICE_ID_SOURCE,
    DEVICE_NAME,
    SAMPLE_INTERVAL_S,
    SYNC_BATCH_LIMIT,
    SYNC_INTERVAL_S,
    SYSTEM_NAME,
)
from control import FanController
from sensors.environment import (
    CO2Sensor,
    HumiditySensor,
    LightSensor,
    TemperatureSensor,
    WaterTempSensor,
)
from sensors.master_basin import ECSensor, PHSensor, WaterLevelSensor
from validity import ValidityTracker

try:
    import cv2
    import numpy as np
except ImportError:
    cv2 = None
    np = None

# Camera CV settings
CAMERA_INDEX = int(os.environ.get("HYDRO_CAMERA_INDEX", "0"))
WIDTH, HEIGHT = 1280, 720
WARMUP_FRAMES = 30
FIXED_EXPOSURE = None
ROI = None
WHITE_PATCH = None

MIN_BRIGHTNESS = 40
EXG_THRESHOLD = 0.05
STRESS_HUE = (10, 34)
STRESS_MIN_SAT = 80
STRESS_MIN_VAL = 60
CM2_PER_PIXEL = 0.015

OUTPUT_DIR = Path(__file__).resolve().parent / "captures"
KEEP_DAYS = 30
LOG_FILE = OUTPUT_DIR / "plant_log.csv"
BASELINE_WINDOW = 5
CANOPY_DROP_LIMIT = 0.15
STRESS_RISE_LIMIT = 0.10
EXG_DROP_LIMIT = 0.03
CAMERA_INTERVAL_SEC = float(os.environ.get("HYDRO_CAMERA_INTERVAL_SEC", "15"))
REFILL_POLL_SEC = 10.0

# Water refill valve settings (BCM pins). The float switch has no pin here: the refill loop
# reads the WaterLevelSensor main() builds (config.WATER_LEVEL_GPIO_PIN, BCM 17).
VALVE_PIN = 10
# The DFR0457 is a MOSFET driven straight off the gate: active HIGH. False would invert it, so
# "off" (including close_safely() on shutdown) would drive the pin high and OPEN the valve.
RELAY_ACTIVE_HIGH = True
SENSOR_DEBOUNCE_SEC = 2.0
OVERFILL_BUFFER_SEC = 5.0
MAX_REFILL_TIMEOUT_SEC = 45.0
COOLDOWN_SEC = 300.0

_fan_error_logged: set[str] = set()
_cv_warned = False


class ValveRefillController:
    def __init__(self, level_sensor=None) -> None:
        self.level_sensor = level_sensor
        self.valve_relay = None
        self.last_refill_time = 0.0
        self._initialized = False
        self._available = False

    def _ensure_devices(self) -> bool:
        if self._initialized:
            return self._available
        self._initialized = True

        try:
            from gpiozero import OutputDevice

            self.valve_relay = OutputDevice(
                VALVE_PIN,
                active_high=RELAY_ACTIVE_HIGH,
                initial_value=False,
            )
            self._available = True
            return True
        except Exception as exc:
            print(f"[valve] GPIO unavailable: {exc}")
            self._available = False
            return False

    def _water_present(self) -> bool:
        # Raises if the sensor can't be read; the caller treats that as "don't open the valve".
        return self.level_sensor.read().value >= 0.5

    def check_and_refill_water(self, stop_event: threading.Event | None = None) -> tuple[bool, float]:
        if not self._ensure_devices() or self.level_sensor is None or self.valve_relay is None:
            return False, 0.0

        try:
            for _ in range(4):
                if stop_event is not None and stop_event.is_set():
                    return False, 0.0
                if self._water_present():
                    return False, 0.0
                if stop_event is not None:
                    stop_event.wait(SENSOR_DEBOUNCE_SEC / 4.0)
                else:
                    time.sleep(SENSOR_DEBOUNCE_SEC / 4.0)
        except Exception as exc:
            print(f"[valve] level sensor read failed: {exc}")
            return False, 0.0

        if (time.time() - self.last_refill_time) < COOLDOWN_SEC:
            return False, 0.0

        start_time = time.time()
        try:
            print(f"[{datetime.now().strftime('%H:%M:%S')}] Water low, opening valve")
            self.valve_relay.on()

            while not self._water_present():
                if stop_event is not None and stop_event.is_set():
                    break
                if (time.time() - start_time) >= MAX_REFILL_TIMEOUT_SEC:
                    print("[valve] 45s safety timeout reached, stopping valve")
                    break
                if stop_event is not None:
                    stop_event.wait(0.5)
                else:
                    time.sleep(0.5)
            else:
                print("[valve] water detected, stopping refill")
                if OVERFILL_BUFFER_SEC > 0:
                    if stop_event is not None:
                        stop_event.wait(OVERFILL_BUFFER_SEC)
                    else:
                        time.sleep(OVERFILL_BUFFER_SEC)

            duration = round(time.time() - start_time, 1)
            self.last_refill_time = time.time()
            return True, duration
        except Exception as exc:
            self.last_refill_time = time.time()
            print(f"[valve] refill error: {exc}")
            return False, round(time.time() - start_time, 1)
        finally:
            self.close_safely()
            print(f"[{datetime.now().strftime('%H:%M:%S')}] Valve closed")

    def close_safely(self) -> None:
        if self.valve_relay is not None:
            try:
                self.valve_relay.off()
            except Exception:
                pass


def capture_image(stop_event: threading.Event | None = None):
    global _cv_warned
    if cv2 is None or np is None:
        if not _cv_warned:
            print("[camera] OpenCV/NumPy not installed, camera disabled")
            _cv_warned = True
        return None

    cam = cv2.VideoCapture(CAMERA_INDEX)
    if not cam.isOpened():
        print(f"[camera] could not open camera {CAMERA_INDEX}")
        cam.release()
        return None
    try:
        cam.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        cam.set(cv2.CAP_PROP_FRAME_WIDTH, WIDTH)
        cam.set(cv2.CAP_PROP_FRAME_HEIGHT, HEIGHT)
        cam.set(cv2.CAP_PROP_AUTO_WB, 0)
        if FIXED_EXPOSURE is not None:
            cam.set(cv2.CAP_PROP_AUTO_EXPOSURE, 1)
            cam.set(cv2.CAP_PROP_EXPOSURE, FIXED_EXPOSURE)
        for _ in range(WARMUP_FRAMES):
            if stop_event is not None and stop_event.is_set():
                return None
            cam.read()
        ok, img = cam.read()
        return img if ok else None
    except Exception as exc:
        print(f"[camera] capture failed: {exc}")
        return None
    finally:
        cam.release()


def white_balance_from_patch(img, patch):
    x, y, w, h = patch
    mean_bgr = img[y : y + h, x : x + w].reshape(-1, 3).mean(axis=0)
    gains = mean_bgr.mean() / mean_bgr
    return np.clip(img.astype(np.float32) * gains, 0, 255).astype(np.uint8)


def clean(mask):
    kernel = np.ones((3, 3), np.uint8)
    mask = mask.astype(np.uint8) * 255
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    return cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)


def analyze(image):
    if WHITE_PATCH:
        image = white_balance_from_patch(image, WHITE_PATCH)
    if ROI:
        x, y, w, h = ROI
        image = image[y : y + h, x : x + w]

    b, g, r = cv2.split(image.astype(np.float32))
    total = r + g + b + 1e-5
    exg = (2 * g - r - b) / total
    valid = (total / 3) > MIN_BRIGHTNESS

    hue, sat, val = cv2.split(cv2.cvtColor(image, cv2.COLOR_BGR2HSV))
    stress_raw = (
        (hue >= STRESS_HUE[0])
        & (hue <= STRESS_HUE[1])
        & (sat > STRESS_MIN_SAT)
        & (val > STRESS_MIN_VAL)
        & valid
    )
    stress = clean(stress_raw)
    green = clean((exg > EXG_THRESHOLD) & valid & ~stress_raw)

    green_px = cv2.countNonZero(green)
    stress_px = cv2.countNonZero(stress)
    canopy_px = green_px + stress_px
    green_percent = round((green_px / canopy_px) * 100, 2) if canopy_px > 0 else 0.0

    metrics = {
        "green_px": green_px,
        "stress_px": stress_px,
        "canopy_cm2": round(canopy_px * CM2_PER_PIXEL, 2),
        "stress_fraction": round(stress_px / canopy_px, 4) if canopy_px else 0.0,
        "mean_exg": round(float(exg[green > 0].mean()), 4) if green_px else 0.0,
        "mean_hue": round(float(hue[green > 0].mean()), 2) if green_px else 0.0,
        "green_percent": green_percent,
    }

    overlay = image.copy()
    overlay[green > 0] = (0, 255, 0)
    overlay[stress > 0] = (0, 0, 255)
    return metrics, image, overlay


def load_history() -> list[dict[str, str]]:
    if not LOG_FILE.exists():
        return []
    with open(LOG_FILE, newline="") as f:
        return list(csv.DictReader(f))


def check_wilting(metrics: dict, history: list[dict[str, str]]) -> tuple[bool, bool]:
    recent = history[-BASELINE_WINDOW:]
    if len(recent) < 3:
        return False, False

    def base(key: str) -> float:
        return statistics.median(float(r[key]) for r in recent)

    flagged = (
        metrics["canopy_cm2"] < base("canopy_cm2") * (1 - CANOPY_DROP_LIMIT)
        or metrics["stress_fraction"] > base("stress_fraction") + STRESS_RISE_LIMIT
        or metrics["mean_exg"] < base("mean_exg") - EXG_DROP_LIMIT
    )
    previous_flagged = history[-1].get("flag") == "1"
    return flagged, flagged and previous_flagged


def log_plant_metrics(timestamp: str, metrics: dict, flagged: bool) -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    row = {"timestamp": timestamp, **metrics, "flag": int(flagged)}
    new_file = not LOG_FILE.exists()
    with open(LOG_FILE, "a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=row.keys())
        if new_file:
            writer.writeheader()
        writer.writerow(row)


def cleanup_old_images() -> None:
    if not OUTPUT_DIR.exists():
        return
    cutoff = time.time() - KEEP_DAYS * 86400
    for f in OUTPUT_DIR.glob("*.jpg"):
        try:
            if f.stat().st_mtime < cutoff:
                f.unlink()
        except OSError:
            pass


def run_camera_capture(stop_event: threading.Event | None = None) -> dict | None:
    image = capture_image(stop_event=stop_event)
    if image is None:
        return None

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    cv2.imwrite(str(OUTPUT_DIR / f"{stamp}_raw.jpg"), image)

    metrics, _, overlay = analyze(image)
    cv2.imwrite(str(OUTPUT_DIR / f"{stamp}_overlay.jpg"), overlay)

    flagged, alert = check_wilting(metrics, load_history())
    log_plant_metrics(stamp, metrics, flagged)
    cleanup_old_images()

    print(f"[camera] {metrics}")
    if alert:
        print("[camera] possible wilting detected")

    return {
        "canopy_cm2": metrics["canopy_cm2"],
        "green_pixels": metrics["green_px"],
        "green_percent": metrics["green_percent"],
        "is_wilting": alert,
    }


class CameraAndValveWorker:
    def __init__(self, stop_event: threading.Event, level_sensor=None) -> None:
        self.stop_event = stop_event
        self.valve = ValveRefillController(level_sensor=level_sensor)
        self.initial_capture_done = threading.Event()
        self._lock = threading.Lock()
        self._latest_cv_fields: dict | None = None
        self._thread = threading.Thread(target=self._run, name="camera-valve-worker", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def latest_supabase_fields(self) -> dict | None:
        with self._lock:
            return dict(self._latest_cv_fields) if self._latest_cv_fields is not None else None

    def shutdown(self) -> None:
        self.stop_event.set()
        self.valve.close_safely()
        if self._thread.is_alive():
            self._thread.join(timeout=3.0)
        self.valve.close_safely()

    def _capture_once(self) -> None:
        try:
            cv_fields = run_camera_capture(stop_event=self.stop_event)
            if cv_fields is not None:
                with self._lock:
                    self._latest_cv_fields = cv_fields
        except Exception as exc:
            print(f"[camera] error: {exc}")

    def _run(self) -> None:
        self._capture_once()
        self.initial_capture_done.set()
        last_camera_run = time.monotonic()

        while not self.stop_event.is_set():
            try:
                self.valve.check_and_refill_water(stop_event=self.stop_event)
            except Exception as exc:
                print(f"[valve] error: {exc}")
                self.valve.close_safely()

            if self.stop_event.is_set():
                break

            if (time.monotonic() - last_camera_run) >= CAMERA_INTERVAL_SEC:
                self._capture_once()
                last_camera_run = time.monotonic()

            self.stop_event.wait(REFILL_POLL_SEC)


def _construct(cls, *args):
    try:
        return cls(*args)
    except Exception as exc:
        label = f"{cls.__name__} ({args[0]})" if args else cls.__name__
        print(f"[startup] could not construct {label}: {exc}")
        return None


def build_sensors():
    master = [s for s in (_construct(cls) for cls in (ECSensor, PHSensor, WaterLevelSensor)) if s]
    per_basin = {
        basin_id: [
            s
            for s in (
                _construct(cls, basin_id)
                for cls in (TemperatureSensor, WaterTempSensor, HumiditySensor, CO2Sensor, LightSensor)
            )
            if s
        ]
        for basin_id in BASIN_IDS
    }
    return master, per_basin


def _safe_insert_fault(conn, basin_id: str, sensor_name: str, value: float | None, reason: str, ts: float) -> None:
    try:
        db.insert_fault(conn, basin_id, sensor_name, value, reason, ts=ts)
    except Exception as exc:
        print(f"[db] could not log fault for {sensor_name} ({basin_id}): {exc}")


def _read_trusted(conn, validity, sensor) -> float | None:
    ts = time.time()
    try:
        reading = sensor.read()
    except NotImplementedError:
        return None
    except Exception as exc:
        print(f"[sensor error] {sensor.name} ({sensor.basin_id}): {exc}")
        _safe_insert_fault(conn, sensor.basin_id, sensor.name, None, f"read error: {exc}", ts=ts)
        return None

    if (
        reading is None
        or reading.value is None
        or isinstance(reading.value, bool)
        or not isinstance(reading.value, (int, float))
        or not math.isfinite(float(reading.value))
    ):
        bad_val = None if reading is None or isinstance(reading.value, bool) else reading.value
        print(f"[invalid] {sensor.name} ({sensor.basin_id}): invalid reading ({bad_val})")
        _safe_insert_fault(conn, sensor.basin_id, sensor.name, None, "null or non-finite reading", ts=ts)
        return None

    value = float(reading.value)
    reason = validity.check(reading.basin_id, reading.sensor, value, ts)
    if reason:
        print(f"[invalid] {reading.sensor} ({reading.basin_id}): {reason}")
        _safe_insert_fault(conn, reading.basin_id, reading.sensor, value, reason, ts=ts)
        return None
    return value


def read_all(conn, master_sensors, per_basin_sensors, fan_controllers, validity):
    cycle_ts = time.time()
    master_values = {sensor.name: _read_trusted(conn, validity, sensor) for sensor in master_sensors}

    for basin_id, sensors in per_basin_sensors.items():
        values = dict(master_values)
        for sensor in sensors:
            values[sensor.name] = _read_trusted(conn, validity, sensor)

        try:
            fan_controllers[basin_id].update(values.get("temperature"))
        except Exception as exc:
            if basin_id not in _fan_error_logged:
                print(f"[fan] {basin_id}: PWM fan output unavailable ({exc})")
                _fan_error_logged.add(basin_id)

        db.insert_cycle(conn, basin_id, values, ts=cycle_ts)


def sync_pending(conn, extra_fields: dict | None = None):
    while True:
        readings = db.get_unsynced_readings(conn, SYNC_BATCH_LIMIT)
        if not readings:
            return
        if not sync.send_batch(readings, extra_fields=extra_fields):
            print("[sync] batch failed, will retry next cycle")
            return
        db.mark_synced(conn, [row["id"] for row in readings])


def main():
    print(f"[startup] system={SYSTEM_NAME} device={DEVICE_NAME} ({DEVICE_ID_SOURCE})")

    stop_event = threading.Event()

    def _handle_signal(signum, _frame):
        print(f"\n[shutdown] signal {signum} received")
        stop_event.set()

    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _handle_signal)
            except ValueError:
                pass

    conn = db.connect()
    master_sensors, per_basin_sensors = build_sensors()
    fan_controllers = {basin_id: FanController(basin_id) for basin_id in BASIN_IDS}
    validity = ValidityTracker()

    level_sensor = next((s for s in master_sensors if s.name == "water_level"), None)
    if level_sensor is None:
        print("[valve] no water-level sensor; refill loop disabled")
    camera_worker = CameraAndValveWorker(stop_event, level_sensor=level_sensor)
    camera_worker.start()

    last_sync: float | None = None
    first_cycle = True

    try:
        while not stop_event.is_set():
            loop_start = time.monotonic()

            try:
                read_all(conn, master_sensors, per_basin_sensors, fan_controllers, validity)
            except Exception as exc:
                print(f"[error] read cycle failed: {exc}")

            if first_cycle:
                camera_worker.initial_capture_done.wait(timeout=6.0)
                first_cycle = False

            if last_sync is None or time.monotonic() - last_sync >= SYNC_INTERVAL_S:
                try:
                    sync_pending(conn, extra_fields=camera_worker.latest_supabase_fields())
                except Exception as exc:
                    print(f"[error] sync failed: {exc}")
                last_sync = time.monotonic()

            elapsed = time.monotonic() - loop_start
            stop_event.wait(max(0.0, SAMPLE_INTERVAL_S - elapsed))
    except KeyboardInterrupt:
        pass
    finally:
        camera_worker.shutdown()
        for controller in fan_controllers.values():
            try:
                if controller._device is not None:
                    controller._set(False, "shutdown")
                controller.close()
            except Exception:
                pass
        conn.close()


if __name__ == "__main__":
    main()
