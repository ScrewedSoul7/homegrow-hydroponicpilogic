from __future__ import annotations

import sqlite3

from config import (
    REMOTE_COLUMNS,
    SUPABASE_KEY,
    SUPABASE_READINGS_TABLE,
    SUPABASE_URL,
    remote_record,
)

_client = None
_auto_id = False
_skip_extra = False


def get_client():
    global _client
    if _client is None:
        if not SUPABASE_URL or not SUPABASE_KEY:
            raise RuntimeError("SUPABASE_URL/SUPABASE_KEY not set in .env")
        from supabase import create_client

        _client = create_client(SUPABASE_URL, SUPABASE_KEY)
    return _client


def _build_records(readings: list[sqlite3.Row], extra_fields: dict | None) -> list[dict]:
    records = []
    total = len(readings)
    for idx, row in enumerate(readings):
        rec = remote_record(row)
        is_newest = idx == total - 1
        has_sensor_data = any(rec[col] is not None for col in REMOTE_COLUMNS.values())
        has_extra = bool(extra_fields) and is_newest

        if not has_sensor_data and not has_extra:
            continue

        if _auto_id:
            rec.pop("id", None)

        if extra_fields:
            if is_newest:
                rec.update(extra_fields)
            else:
                for key in extra_fields:
                    rec.setdefault(key, None)

        records.append(rec)
    return records


def send_batch(readings: list[sqlite3.Row], extra_fields: dict | None = None) -> bool:
    global _auto_id, _skip_extra

    active_extra = None if _skip_extra else extra_fields
    records = _build_records(readings, active_extra)
    if not records:
        return True

    try:
        client = get_client()
    except Exception as exc:
        print(f"[sync] client unavailable: {exc}")
        return False

    for _ in range(3):
        try:
            response = client.table(SUPABASE_READINGS_TABLE).insert(records).execute()
            return len(response.data or []) == len(records)
        except Exception as exc:
            err = str(exc).lower()
            if active_extra and ("pgrst204" in err or "column" in err) and any(k.lower() in err for k in active_extra):
                _skip_extra = True
                active_extra = None
                records = _build_records(readings, None)
                if not records:
                    return True
                continue
            if not _auto_id and ("23505" in err or "duplicate key" in err):
                _auto_id = True
                records = _build_records(readings, active_extra)
                continue
            print(f"[sync] insert failed: {exc}")
            return False

    return False
