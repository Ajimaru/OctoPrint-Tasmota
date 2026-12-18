"""Keepalive commands for a watchdog rule on the device."""

from unittest import mock

import pytest

import octoprint_tasmota

PLUGS = [
    {
        "ip": "10.0.0.1",
        "idx": "1",
        "username": "admin",
        "password": "pw",
        "keepalive": True,
    },
    {
        "ip": "10.0.0.2",
        "idx": "1",
        "username": "admin",
        "password": "pw",
        "keepalive": False,
    },
]


@pytest.fixture
def plugin(make_plugin):
    def build(**settings):
        values = dict(arrSmartplugs=PLUGS, keepalive_enabled=True)
        values.update(settings)
        return make_plugin(**values)

    return build


def test_timer_runs_at_the_configured_interval(plugin):
    p = plugin(keepalive_interval=2)
    with mock.patch.object(octoprint_tasmota, "RepeatedTimer") as timer:
        p._restart_keepalive_timer()

    timer.assert_called_once_with(120, p._send_keepalive)
    timer.return_value.start.assert_called_once()


@pytest.mark.parametrize(
    "settings", [{"keepalive_enabled": False}, {"keepalive_interval": 0}]
)
def test_no_timer_when_disabled_or_without_interval(plugin, settings):
    p = plugin(**settings)
    with mock.patch.object(octoprint_tasmota, "RepeatedTimer") as timer:
        p._restart_keepalive_timer()

    timer.assert_not_called()
    assert p.keepalive_timer is None


def test_command_goes_to_selected_devices_only(plugin):
    p = plugin()
    with mock.patch.object(octoprint_tasmota.requests, "get") as get:
        p._send_keepalive()

    get.assert_called_once()
    assert get.call_args.args[0] == "http://10.0.0.1/cm"
    assert get.call_args.kwargs["params"]["cmnd"] == "Event KEEPALIVE=1"


def test_only_while_printing_skips_when_idle(plugin):
    p = plugin(keepalive_only_while_printing=True)
    p._printer.is_printing.return_value = False
    with mock.patch.object(octoprint_tasmota.requests, "get") as get:
        p._send_keepalive()

    get.assert_not_called()


def test_unreachable_device_is_logged_without_stopping(plugin):
    p = plugin()
    with mock.patch.object(
        octoprint_tasmota.requests, "get", side_effect=OSError("down")
    ):
        p._send_keepalive()

    p._tasmota_logger.error.assert_called_once()


def test_shutdown_stops_the_keepalive_timer(plugin):
    p = plugin()
    timer = mock.Mock()
    p.keepalive_timer = timer

    p.on_shutdown()

    timer.cancel.assert_called_once()
