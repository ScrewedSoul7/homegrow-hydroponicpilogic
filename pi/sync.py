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
# How row ids are chosen: "explicit" sends the local SQLite id; "auto" lets Supabase assign one
# (after a collision); "max_offset" uses remote max(id)+1 (when the id column has no default).
_id_mode = "explicit"
_skip_extra = False


def get_client():
    global _client
    if _client is None:
        if not SUPABASE_URL or not SUPABASE_KEY:
            raise RuntimeError("SUPABASE_URL/SUPABASE_KEY not set in .env")
        from supabase import create_client

        _client = create_client(SUPABASE_URL, SUPABASE_KEY)
    return _client


def _next_remote_id_base(client) -> int:
    top = client.table(SUPABASE_READINGS_TABLE).select("id").order("id", desc=True).limit(1).execute()
    if top.data and top.data[0].get("id") is not None:
        return int(top.data[0]["id"])
    return 0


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

        if _id_mode != "explicit":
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
    global _id_mode, _skip_extra

    active_extra = None if _skip_extra else extra_fields
    records = _build_records(readings, active_extra)
    if not records:
        return True

    try:
        client = get_client()
    except Exception as exc:
        print(f"[sync] client unavailable: {exc}")
        return False

    for _ in range(4):
        try:
            if _id_mode == "max_offset":
                base = _next_remote_id_base(client)
                for offset, rec in enumerate(records, start=1):
                    rec["id"] = base + offset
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
            is_collision = "23505" in err or "duplicate key" in err
            if _id_mode == "explicit" and is_collision:
                print("[sync] local id already exists in Supabase; switching to remote auto-id")
                _id_mode = "auto"
                records = _build_records(readings, active_extra)
                continue
            if _id_mode == "auto" and ("23502" in err or ("null value" in err and '"id"' in err)):
                print("[sync] remote id column has no default; switching to max(id)+1")
                _id_mode = "max_offset"
                continue
            if _id_mode == "max_offset" and is_collision:
                continue
            print(f"[sync] insert failed: {exc}")
            return False

    return False
