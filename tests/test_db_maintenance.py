"""Timestamp index and optional retention for the energy/sensor databases."""

import sqlite3
from datetime import datetime, timedelta

import pytest

OLD = (datetime.today() - timedelta(days=40)).isoformat(" ")
NEW = (datetime.today() - timedelta(days=1)).isoformat(" ")


@pytest.fixture
def plugin(make_plugin, tmp_path):
    def build(**settings):
        p = make_plugin(**settings)
        p.energy_db_path = str(tmp_path / "energy_data.db")
        p.sensor_db_path = str(tmp_path / "sensor_data.db")
        for path, table in p._db_targets():
            db = sqlite3.connect(path)
            db.execute("CREATE TABLE %s(id INTEGER PRIMARY KEY, timestamp TEXT)" % table)
            db.executemany(
                "INSERT INTO %s(timestamp) VALUES(?)" % table, [(OLD,), (NEW,)]
            )
            db.commit()
            db.close()
        return p

    return build


def rows(path, table):
    db = sqlite3.connect(path)
    try:
        return [r[0] for r in db.execute("SELECT timestamp FROM %s" % table)]
    finally:
        db.close()


def test_index_is_created_on_existing_databases(plugin):
    p = plugin()

    p._create_db_indexes()

    for path, table in p._db_targets():
        db = sqlite3.connect(path)
        names = [r[1] for r in db.execute("PRAGMA index_list(%s)" % table)]
        db.close()
        assert "idx_%s_timestamp" % table in names


def test_retention_zero_keeps_everything(plugin):
    p = plugin(data_retention_days=0)

    p._prune_databases()

    for path, table in p._db_targets():
        assert rows(path, table) == [OLD, NEW]


def test_retention_deletes_older_readings_only(plugin):
    p = plugin(data_retention_days=30)

    p._prune_databases()

    for path, table in p._db_targets():
        assert rows(path, table) == [NEW]


def test_polling_prunes_at_most_once_a_day(plugin):
    p = plugin(data_retention_days=30, arrSmartplugs=[])
    p._last_prune = datetime.now()

    p.check_statuses()

    assert rows(p.energy_db_path, "energy_data") == [OLD, NEW]
