"""Energy cost of a print from the devices' kWh meters."""

import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from unittest import mock

import pytest

from octoprint_tasmota import Events

PLUGS = [{"ip": "10.0.0.1", "idx": "1"}, {"ip": "10.0.0.2", "idx": "1"}]


@pytest.fixture
def plugin(make_plugin, tmp_path):
    plugin = make_plugin(arrSmartplugs=PLUGS, cost_rate=0.5)
    plugin._file_manager = mock.Mock()
    plugin.energy_db_path = str(tmp_path / "energy_data.db")
    with closing(sqlite3.connect(plugin.energy_db_path)) as db:
        db.execute(
            "CREATE TABLE energy_data(id INTEGER PRIMARY KEY, ip TEXT, idx TEXT, "
            "timestamp TEXT, current REAL, power REAL, total REAL, voltage REAL)"
        )
    return plugin


def polled(plugin, ip, total, minutes_ago, idx="1"):
    """Store a reading as a poll some minutes ago would have."""
    timestamp = (datetime.today() - timedelta(minutes=minutes_ago)).isoformat(" ")
    with closing(sqlite3.connect(plugin.energy_db_path)) as db:
        db.execute(
            "INSERT INTO energy_data(ip, idx, timestamp, total) VALUES(?,?,?,?)",
            [ip, idx, timestamp, total],
        )
        db.commit()


def meters(plugin, readings):
    """Let check_status report the given kWh total per device ip (None: no meter)."""

    def status(ip, idx):
        total = readings[ip]
        return {"energy_data": None if total is None else {"Total": total}}

    plugin.check_status = mock.Mock(side_effect=status)


def stored_cost(plugin):
    storage = plugin._file_manager._storage.return_value
    args = storage.set_additional_metadata.call_args.args
    return args[2]["lastPowerCost"]["_default"]


def run_print(plugin, start, end, payload=None):
    meters(plugin, start)
    plugin.on_event(Events.PRINT_STARTED, {"path": "a.gcode"})
    meters(plugin, end)
    plugin.on_event(Events.PRINT_DONE, payload or {"path": "a.gcode", "time": 7200})


def test_cost_is_the_meter_difference_per_device_times_the_rate(plugin):
    run_print(
        plugin, {"10.0.0.1": 10.0, "10.0.0.2": 3.0}, {"10.0.0.1": 10.4, "10.0.0.2": 3.2}
    )

    # (0.4 + 0.2) kWh * 0.5, independent of the print time
    assert stored_cost(plugin) == pytest.approx(0.3)


def printer_state(plugin, state_id):
    plugin.on_event(Events.PRINTER_STATE_CHANGED, {"state_id": state_id})


def test_a_resume_reported_as_a_start_keeps_the_energy_before_the_pause(plugin):
    meters(plugin, {"10.0.0.1": 10.0, "10.0.0.2": 3.0})
    plugin.on_event(Events.PRINT_STARTED, {"path": "a.gcode"})
    printer_state(plugin, "PRINTING")
    printer_state(plugin, "PAUSED")
    meters(plugin, {"10.0.0.1": 10.3, "10.0.0.2": 3.0})
    # twice, as seen while a lost connection lingered beside the new one
    for _ in range(2):
        plugin.on_event(Events.PRINT_STARTED, {"path": "a.gcode"})
        printer_state(plugin, "STARTING")
    meters(plugin, {"10.0.0.1": 10.4, "10.0.0.2": 3.2})
    plugin.on_event(Events.PRINT_DONE, {"path": "a.gcode", "time": 7200})

    assert stored_cost(plugin) == pytest.approx(0.3)


def test_the_print_after_one_cancelled_during_a_pause_starts_from_zero(plugin):
    meters(plugin, {"10.0.0.1": 10.0, "10.0.0.2": 3.0})
    plugin.on_event(Events.PRINT_STARTED, {"path": "a.gcode"})
    printer_state(plugin, "PAUSED")
    # no end event from the connector
    printer_state(plugin, "OPERATIONAL")
    run_print(
        plugin, {"10.0.0.1": 11.0, "10.0.0.2": 4.0}, {"10.0.0.1": 11.2, "10.0.0.2": 4.0}
    )

    assert stored_cost(plugin) == pytest.approx(0.1)


def test_devices_without_a_meter_or_with_a_reset_meter_are_skipped(plugin):
    run_print(
        plugin, {"10.0.0.1": 10.0, "10.0.0.2": None}, {"10.0.0.1": 9.0, "10.0.0.2": 5.0}
    )

    assert stored_cost(plugin) == 0


@pytest.mark.parametrize(
    "start, last_poll, end",
    [(None, 9.9, 10.4), (9.9, 10.4, None)],
    ids=["print start", "print end"],
)
def test_a_device_that_does_not_answer_counts_with_its_last_poll(
    plugin, start, last_poll, end
):
    polled(plugin, "10.0.0.1", last_poll, minutes_ago=1)
    # None of these may take its place: older, another relay, another device.
    polled(plugin, "10.0.0.1", 9.0, minutes_ago=5)
    polled(plugin, "10.0.0.1", 1.0, minutes_ago=0, idx="2")
    polled(plugin, "10.0.0.2", 3.0, minutes_ago=0)

    run_print(
        plugin, {"10.0.0.1": start, "10.0.0.2": 3.0}, {"10.0.0.1": end, "10.0.0.2": 3.0}
    )

    # (10.4 - 9.9) kWh * 0.5
    assert stored_cost(plugin) == pytest.approx(0.25)


def test_an_old_poll_is_no_substitute_for_the_meter(plugin):
    # What the device used since then would all be charged to this print.
    polled(plugin, "10.0.0.1", 2.0, minutes_ago=3 * 24 * 60)

    run_print(
        plugin, {"10.0.0.1": None, "10.0.0.2": 3.0}, {"10.0.0.1": 10.4, "10.0.0.2": 3.2}
    )

    assert stored_cost(plugin) == pytest.approx(0.1)


def test_a_poll_without_a_meter_reading_is_passed_over(plugin):
    polled(plugin, "10.0.0.1", 9.9, minutes_ago=2)
    polled(plugin, "10.0.0.1", None, minutes_ago=1)

    run_print(
        plugin, {"10.0.0.1": None, "10.0.0.2": 3.0}, {"10.0.0.1": 10.4, "10.0.0.2": 3.0}
    )

    assert stored_cost(plugin) == pytest.approx(0.25)


def test_a_broken_database_does_not_stop_the_print_start(plugin):
    plugin.energy_db_path = plugin.energy_db_path + ".missing"

    run_print(
        plugin, {"10.0.0.1": None, "10.0.0.2": 3.0}, {"10.0.0.1": 10.4, "10.0.0.2": 3.2}
    )

    assert stored_cost(plugin) == pytest.approx(0.1)


def test_storage_without_metadata_does_not_break_the_handler(plugin):
    plugin._file_manager._storage.return_value.set_additional_metadata.side_effect = (
        RuntimeError("no metadata on SD")
    )

    run_print(
        plugin, {"10.0.0.1": 1.0, "10.0.0.2": 1.0}, {"10.0.0.1": 2.0, "10.0.0.2": 1.0}
    )

    assert plugin.print_job_started is False
    assert plugin.print_job_power_start == {}
    assert plugin.print_job_power == 0.0
