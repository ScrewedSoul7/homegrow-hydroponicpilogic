from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

from config import (
    EDENIC_API_BASE_URL,
    EDENIC_API_KEY,
    EDENIC_MAX_READING_AGE_S,
    EDENIC_MIN_POLL_S,
    EDENIC_ORGANIZATION_ID,
    EDENIC_REQUEST_TIMEOUT_S,
)


def _get(path: str) -> dict | list:
    if not EDENIC_API_KEY:
        raise RuntimeError("EDENIC_API_KEY not set")

    request = urllib.request.Request(
        f"{EDENIC_API_BASE_URL}{path}", headers={"Authorization": EDENIC_API_KEY}
    )
    try:
        with urllib.request.urlopen(request, timeout=EDENIC_REQUEST_TIMEOUT_S) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as exc:
        if exc.code == 400:
            raise RuntimeError("Edenic rate limit exceeded") from exc
        raise RuntimeError(f"Edenic HTTP {exc.code}") from exc


def list_devices() -> list:
    if not EDENIC_ORGANIZATION_ID:
        raise RuntimeError("EDENIC_ORGANIZATION_ID not set")
    return _get(f"/device/{EDENIC_ORGANIZATION_ID}")


class EdenicTelemetry:
    def __init__(self, device_id: str):
        self.device_id = device_id
        self._cached = None
        self._cached_at = 0.0

    def _telemetry(self) -> dict:
        now = time.monotonic()
        if self._cached is not None and now - self._cached_at < EDENIC_MIN_POLL_S:
            return self._cached

        self._cached = _get(f"/telemetry/{self.device_id}")
        self._cached_at = now
        return self._cached

    def value(self, key: str) -> float:
        entries = self._telemetry().get(key)
        if not entries:
            raise ValueError(f"Edenic returned no {key!r} for {self.device_id}")

        entry = entries[0]
        timestamp_ms = entry.get("ts")
        if timestamp_ms is not None:
            age_s = time.time() - timestamp_ms / 1000
            if age_s > EDENIC_MAX_READING_AGE_S:
                raise ValueError(f"Edenic {key!r} is stale ({age_s / 60:.1f} min old)")
        return float(entry["value"])
