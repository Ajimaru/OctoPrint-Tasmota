"""Energy cost of a print from the devices' kWh meters."""

from unittest import mock

import pytest

from octoprint_tasmota import Events

PLUGS = [{"ip": "10.0.0.1", "idx": "1"}, {"ip": "10.0.0.2", "idx": "1"}]


@pytest.fixture
def plugin(make_plugin):
    plugin = make_plugin(arrSmartplugs=PLUGS, cost_rate=0.5)
    plugin._file_manager = mock.Mock()
    return plugin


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
