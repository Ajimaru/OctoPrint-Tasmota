"""Tests for the energy/sensor query behind the Energy tab graph."""

import sqlite3

import pytest

from octoprint_tasmota import query_series

START = "2026-01-01 00:00"
END = "2026-01-02 00:00"


@pytest.fixture
def sensor_db(tmp_path):
    path = tmp_path / "sensor_data.db"
    db = sqlite3.connect(path)
    db.execute(
        "CREATE TABLE sensor_data(id INTEGER PRIMARY KEY, ip TEXT, idx TEXT, "
        "timestamp TEXT, temperature REAL, humidity REAL)"
    )
    db.commit()
    db.close()
    return path


def insert(path, rows):
    db = sqlite3.connect(path)
    db.executemany(
        "INSERT INTO sensor_data(ip, idx, timestamp, temperature, humidity) "
        "VALUES(?,?,?,?,?)",
        rows,
    )
    db.commit()
    db.close()


def query(path):
    return query_series(path, "sensor_data", ["temperature", "humidity"], START, END)


def test_sensor_without_humidity_returns_empty_entries_not_null(sensor_db):
    insert(
        sensor_db,
        [
            ("10.0.0.1", "3", "2026-01-01 10:00", 20.5, None),
            ("10.0.0.1", "3", "2026-01-01 10:01", 20.7, None),
        ],
    )

    [(plug, timestamps, temperature, humidity)] = query(sensor_db)

    assert plug == "10.0.0.1:3"
    assert timestamps == "2026-01-01 10:00,2026-01-01 10:01"
    assert temperature == "20.5,20.7"
    assert humidity == ","


def test_missing_reading_keeps_values_aligned_with_timestamps(sensor_db):
    insert(
        sensor_db,
        [
            ("10.0.0.1", "1", "2026-01-01 10:00", 20.0, 40.0),
            ("10.0.0.1", "1", "2026-01-01 10:01", 21.0, None),
            ("10.0.0.1", "1", "2026-01-01 10:02", 22.0, 42.0),
        ],
    )

    [(_, timestamps, temperature, humidity)] = query(sensor_db)

    assert len(timestamps.split(",")) == 3
    assert temperature.split(",") == ["20.0", "21.0", "22.0"]
    assert humidity.split(",") == ["40.0", "", "42.0"]


def test_rows_are_ordered_by_time_and_grouped_per_plug(sensor_db):
    insert(
        sensor_db,
        [
            ("10.0.0.2", "1", "2026-01-01 10:05", 25.0, 50.0),
            ("10.0.0.1", "1", "2026-01-01 10:01", 21.0, 41.0),
            ("10.0.0.1", "1", "2026-01-01 10:00", 20.0, 40.0),
            ("10.0.0.1", "1", "2025-12-31 23:00", 19.0, 39.0),
        ],
    )

    rows = {row[0]: row for row in query(sensor_db)}

    assert set(rows) == {"10.0.0.1:1", "10.0.0.2:1"}
    assert rows["10.0.0.1:1"][1] == "2026-01-01 10:00,2026-01-01 10:01"
    assert rows["10.0.0.1:1"][2] == "20.0,21.0"
