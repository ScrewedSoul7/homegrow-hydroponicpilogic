from __future__ import annotations

from pathlib import Path
import sqlite3
import time

from config import DB_PATH, SQLITE_BUSY_TIMEOUT_S

SENSOR_COLUMNS = (
    "ph",
    "ec",
    "water_level",
    "temperature",
    "water_temp",
    "humidity",
    "co2",
    "light",
)

_SCHEMA = (
    f"""
    CREATE TABLE IF NOT EXISTS readings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts REAL NOT NULL,
        basin_id TEXT NOT NULL,
        {", ".join(f"{column} REAL" for column in SENSOR_COLUMNS)},
        synced INTEGER NOT NULL DEFAULT 0
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS faults (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts REAL NOT NULL,
        basin_id TEXT NOT NULL,
        sensor TEXT NOT NULL,
        value REAL,
        reason TEXT NOT NULL
    );
    """,
)

_INDEXES = (
    "CREATE INDEX IF NOT EXISTS readings_unsynced_idx ON readings (ts) WHERE synced = 0;",
    "CREATE INDEX IF NOT EXISTS readings_ts_idx ON readings (ts);",
    "CREATE INDEX IF NOT EXISTS faults_ts_idx ON faults (ts);",
)


def connect(db_path: str = DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, timeout=SQLITE_BUSY_TIMEOUT_S)
    conn.execute("PRAGMA journal_mode=WAL")
    for statement in _SCHEMA:
        conn.execute(statement)
    for index in _INDEXES:
        conn.execute(index)
    conn.commit()
    conn.row_factory = sqlite3.Row
    return conn


def connect_readonly(db_path: str = DB_PATH) -> sqlite3.Connection:
    uri = f"{Path(db_path).resolve().as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=SQLITE_BUSY_TIMEOUT_S)
    conn.row_factory = sqlite3.Row
    return conn


def insert_cycle(
    conn: sqlite3.Connection,
    basin_id: str,
    values: dict[str, float | None],
    ts: float | None = None,
) -> None:
    unknown = set(values) - set(SENSOR_COLUMNS)
    if unknown:
        raise ValueError(f"no column for sensor(s): {', '.join(sorted(unknown))}")

    columns = ", ".join(SENSOR_COLUMNS)
    placeholders = ", ".join("?" for _ in SENSOR_COLUMNS)
    conn.execute(
        f"INSERT INTO readings (ts, basin_id, {columns}) VALUES (?, ?, {placeholders})",
        (
            ts if ts is not None else time.time(),
            basin_id,
            *(values.get(column) for column in SENSOR_COLUMNS),
        ),
    )
    conn.commit()


def insert_fault(
    conn: sqlite3.Connection,
    basin_id: str,
    sensor: str,
    value: float | None,
    reason: str,
    ts: float | None = None,
) -> None:
    conn.execute(
        "INSERT INTO faults (ts, basin_id, sensor, value, reason) VALUES (?, ?, ?, ?, ?)",
        (ts if ts is not None else time.time(), basin_id, sensor, value, reason),
    )
    conn.commit()


def get_unsynced_readings(conn: sqlite3.Connection, limit: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM readings WHERE synced = 0 ORDER BY ts LIMIT ?", (limit,)
    ).fetchall()


def mark_synced(conn: sqlite3.Connection, ids: list[int]) -> None:
    if not ids:
        return
    conn.executemany("UPDATE readings SET synced = 1 WHERE id = ?", [(i,) for i in ids])
    conn.commit()


def get_recent_readings(conn: sqlite3.Connection, limit: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM readings ORDER BY ts DESC LIMIT ?", (limit,)
    ).fetchall()


def get_recent_faults(conn: sqlite3.Connection, limit: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM faults ORDER BY ts DESC LIMIT ?", (limit,)
    ).fetchall()
