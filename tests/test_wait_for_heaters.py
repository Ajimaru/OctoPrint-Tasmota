"""Power off waits until every heater not ignored has cooled down."""

from unittest import mock

import octoprint_tasmota


def temps(**actual):
    return {name: {"actual": value, "target": 0} for name, value in actual.items()}


def wait(make_plugin, readings, ignored=""):
    plugin = make_plugin(idleIgnoreHeaters=ignored)
    plugin.idleTimeoutWaitTemp = 50
    plugin._printer.get_current_temperatures.side_effect = readings
    with mock.patch.object(octoprint_tasmota.time, "sleep"):
        assert plugin._wait_for_heaters() is True
    return plugin._printer.get_current_temperatures.call_count


def test_a_hot_bed_delays_the_power_off(make_plugin):
    readings = [temps(tool0=30, bed=70)] * 2 + [temps(tool0=30, bed=45)]

    # first call turns heaters off, then one round waits for the bed
    assert wait(make_plugin, readings) == 3


def test_ignored_heaters_do_not_delay_the_power_off(make_plugin):
    readings = [temps(tool0=30, bed=70)] * 2

    assert wait(make_plugin, readings, ignored="bed") == 2
