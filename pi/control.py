from __future__ import annotations

import time

from config import (
    FAN_GPIO_PINS,
    FAN_OFF_TEMP_F,
    FAN_ON_TEMP_F,
    FAN_RELAY_ACTIVE_HIGH,
    FAN_STALE_READING_S,
)


_UNSET = object()


class FanController:
    def __init__(self, basin_id: str, pin: int | None | object = _UNSET, active_high: bool = FAN_RELAY_ACTIVE_HIGH):
        self.basin_id = basin_id
        self.pin = FAN_GPIO_PINS.get(basin_id) if pin is _UNSET else pin
        self.active_high = active_high
        self.fan_on = False
        self._device = None
        self._last_trusted_at: float | None = None
        self._failsafe_announced = False

    def _get_device(self):
        if self._device is None and self.pin is not None:
            from gpiozero import DigitalOutputDevice

            self._device = DigitalOutputDevice(
                self.pin, active_high=self.active_high, initial_value=self.fan_on
            )
        return self._device

    def _apply(self) -> None:
        device = self._get_device()
        if device is not None:
            device.value = int(self.fan_on)

    def _set(self, fan_on: bool, reason: str) -> None:
        if fan_on != self.fan_on:
            print(f"[fan] {self.basin_id}: {'ON' if fan_on else 'OFF'} ({reason})")
        self.fan_on = fan_on
        self._apply()

    def update(self, temperature_c: float | None = None, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        if self._last_trusted_at is None:
            self._last_trusted_at = now

        if temperature_c is None:
            return self._update_without_reading(now)

        self._last_trusted_at = now
        self._failsafe_announced = False

        temperature_f = temperature_c * 9.0 / 5.0 + 32.0
        if temperature_f >= FAN_ON_TEMP_F:
            self._set(True, f"{temperature_f:.2f} F at or above {FAN_ON_TEMP_F:.0f} F")
        elif temperature_f < FAN_OFF_TEMP_F:
            self._set(False, f"{temperature_f:.2f} F below {FAN_OFF_TEMP_F:.0f} F")
        else:
            self._apply()
        return self.fan_on

    def _update_without_reading(self, now: float) -> bool:
        if now - self._last_trusted_at < FAN_STALE_READING_S:
            self._apply()
            return self.fan_on

        if not self._failsafe_announced:
            minutes = FAN_STALE_READING_S / 60
            print(f"[fan] {self.basin_id}: no trusted temperature for {minutes:.0f} min, running the fan")
            self._failsafe_announced = True
        self._set(True, "temperature unreadable")
        return self.fan_on
