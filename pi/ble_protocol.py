from __future__ import annotations

import json

from config import BLE_STALE_AFTER_S, REMOTE_RECORD_COLUMNS, remote_record

COLUMNS = [
    "recorded_at", "ph", "ec", "temperature_c", "humidity", "light_intensity", "co2", "water_temp",
    "water_level", "system_name", "username", "id",
]

if set(COLUMNS) != set(REMOTE_RECORD_COLUMNS):
    raise RuntimeError(
        "ble_protocol.COLUMNS out of step with sync record: "
        f"missing {sorted(set(REMOTE_RECORD_COLUMNS) - set(COLUMNS))}, "
        f"extra {sorted(set(COLUMNS) - set(REMOTE_RECORD_COLUMNS))}"
    )

MAX_MESSAGE_BYTES = 500


def snapshot(row) -> dict:
    record = remote_record(row)
    return {column: record[column] for column in COLUMNS}


def build_messages(rows, wanted: int, now: float) -> list[str]:
    snapshots = [snapshot(row) for row in rows[:wanted]]

    newest_ts = max((row["ts"] for row in rows), default=None)
    sensors_ok = newest_ts is not None and (now - newest_ts) <= BLE_STALE_AFTER_S

    messages = [
        json.dumps(
            {"t": "hdr", "cols": COLUMNS, "n": len(snapshots), "sensors_ok": sensors_ok},
            separators=(",", ":"),
        )
    ]
    for index, record in enumerate(snapshots):
        messages.append(
            json.dumps(
                {"t": "row", "i": index, "v": [record[column] for column in COLUMNS]},
                separators=(",", ":"),
            )
        )
    messages.append(json.dumps({"t": "end"}, separators=(",", ":")))
    return messages


def error_message(reason: str) -> str:
    return json.dumps({"t": "err", "msg": reason}, separators=(",", ":"))


def oversized(messages: list[str]) -> list[str]:
    return [m for m in messages if len(m.encode()) > MAX_MESSAGE_BYTES]


def parse_request(payload: bytes) -> int | None:
    try:
        text = payload.decode().strip().upper()
    except UnicodeDecodeError:
        return None

    parts = text.split()
    if len(parts) != 2 or parts[0] != "GET":
        return None
    try:
        count = int(parts[1])
    except ValueError:
        return None
    return count if count > 0 else None
