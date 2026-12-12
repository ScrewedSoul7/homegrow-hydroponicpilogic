from __future__ import annotations

import time

from config import (
    FAN_OFF_DUTY,
    FAN_OFF_TEMP_F,
    FAN_ON_DUTY,
    FAN_ON_TEMP_F,
    FAN_PWM_CHANNELS,
    FAN_PWM_FREQ_HZ,
    FAN_STALE_READING_S,
)


class FanController:
    def __init__(self, basin_id: str, channel: tuple[int, int] | None = None):
        self.basin_id = basin_id
        self.channel = FAN_PWM_CHANNELS.get(basin_id) if channel is None else channel
        self.fan_on = False
        self._device = None
        self._last_trusted_at: float | None = None
        self._failsafe_announced = False

    def _duty(self) -> float:
        return FAN_ON_DUTY if self.fan_on else FAN_OFF_DUTY

    def _get_device(self):
        if self._device is None and self.channel is not None:
            from rpi_hardware_pwm import HardwarePWM

            chip, pwm_channel = self.channel
            device = HardwarePWM(pwm_channel=pwm_channel, hz=FAN_PWM_FREQ_HZ, chip=chip)
            device.start(self._duty())
            self._device = device
        return self._device

    def _apply(self) -> None:
        device = self._get_device()
        if device is not None:
            device.change_duty_cycle(self._duty())

    def close(self) -> None:
        # Park at the off duty before releasing the channel. Safe to call twice.
        device, self._device = self._device, None
        if device is None:
            return
        try:
            device.change_duty_cycle(FAN_OFF_DUTY)
            device.stop()
        except Exception as exc:
            print(f"[fan] {self.basin_id}: could not release PWM channel ({exc})")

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
