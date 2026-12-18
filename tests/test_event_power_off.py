"""Power off on error/disconnect, optionally after the heaters cooled down."""

from unittest import mock

import pytest

import octoprint_tasmota
from octoprint_tasmota import Events

PLUGS = [
    {"ip": "10.0.0.1", "idx": "1", "event_on_error": True, "event_on_disconnect": False},
    {"ip": "10.0.0.2", "idx": "1", "event_on_error": False, "event_on_disconnect": True},
]


@pytest.fixture
def plugin(make_plugin):
    def build(**settings):
        plugin = make_plugin(
            arrSmartplugs=PLUGS,
            event_on_error_monitoring=True,
            event_on_disconnect_monitoring=True,
            **settings,
        )
        plugin.turn_off = mock.Mock()
        plugin._wait_for_heaters = mock.Mock(return_value=True)
        return plugin

    return build


class InlineThread:
    def __init__(self, target, daemon=None):
        self.target = target

    def start(self):
        self.target()


@pytest.mark.parametrize(
    "event, ip", [(Events.ERROR, "10.0.0.1"), (Events.DISCONNECTED, "10.0.0.2")]
)
def test_event_powers_off_the_opted_in_device_at_once(plugin, event, ip):
    p = plugin()

    p.on_event(event, {})

    p.turn_off.assert_called_once_with(ip, "1")
    p._wait_for_heaters.assert_not_called()


def test_waits_for_the_heaters_when_enabled(plugin):
    p = plugin(event_off_wait_for_heaters=True)
    with mock.patch.object(octoprint_tasmota.threading, "Thread", InlineThread):
        p.on_event(Events.ERROR, {})

    p._wait_for_heaters.assert_called_once()
    p.turn_off.assert_called_once_with("10.0.0.1", "1")


def test_aborted_cool_down_leaves_the_power_on(plugin):
    p = plugin(event_off_wait_for_heaters=True)
    p._wait_for_heaters.return_value = False
    with mock.patch.object(octoprint_tasmota.threading, "Thread", InlineThread):
        p.on_event(Events.ERROR, {})

    p.turn_off.assert_not_called()


def test_an_error_while_waiting_still_powers_off(plugin):
    p = plugin(event_off_wait_for_heaters=True)
    p._wait_for_heaters.side_effect = RuntimeError("printer gone")
    with mock.patch.object(octoprint_tasmota.threading, "Thread", InlineThread):
        p.on_event(Events.ERROR, {})

    p.turn_off.assert_called_once_with("10.0.0.1", "1")
