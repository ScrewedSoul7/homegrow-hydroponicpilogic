from __future__ import annotations

from config import STUCK_READING_COUNT, STUCK_VALUE_DECIMALS, VALIDITY_RULES


class SensorValidity:
    def __init__(self, sensor: str):
        self.sensor = sensor
        self.rules = VALIDITY_RULES.get(sensor, {})
        self._last_value = None
        self._last_ts = None
        self._repeat_count = 0

    def check(self, value: float, ts: float) -> str | None:
        reason = self._range_failure(value) or self._rate_failure(value, ts) or self._stuck_failure(value)
        self._last_value = value
        self._last_ts = ts
        return reason

    def _range_failure(self, value: float) -> str | None:
        low, high = self.rules.get("min"), self.rules.get("max")
        if low is not None and value < low:
            return f"below range ({value:.4g} < {low})"
        if high is not None and value > high:
            return f"above range ({value:.4g} > {high})"
        return None

    def _rate_failure(self, value: float, ts: float) -> str | None:
        limit = self.rules.get("max_change_per_s")
        if limit is None or self._last_value is None:
            return None

        elapsed = ts - self._last_ts
        if elapsed <= 0:
            return None

        rate = abs(value - self._last_value) / elapsed
        if rate > limit:
            return f"changing too fast ({rate:.3g}/s > {limit}/s)"
        return None

    def _stuck_failure(self, value: float) -> str | None:
        if not self.rules.get("stuck_check", True):
            return None

        rounded = round(value, STUCK_VALUE_DECIMALS)
        if self._last_value is not None and rounded == round(self._last_value, STUCK_VALUE_DECIMALS):
            self._repeat_count += 1
        else:
            self._repeat_count = 1

        if self._repeat_count >= STUCK_READING_COUNT:
            return f"stuck at {rounded} for {self._repeat_count} reads"
        return None


class ValidityTracker:
    def __init__(self):
        self._checkers: dict[tuple[str, str], SensorValidity] = {}

    def check(self, basin_id: str, sensor: str, value: float, ts: float) -> str | None:
        key = (basin_id, sensor)
        if key not in self._checkers:
            self._checkers[key] = SensorValidity(sensor)
        return self._checkers[key].check(value, ts)
