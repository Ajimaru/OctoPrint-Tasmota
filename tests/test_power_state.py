"""Relay state of single- and multi-relay Tasmota devices."""

from unittest import mock

import pytest

import octoprint_tasmota


@pytest.mark.parametrize(
    "reply, idx, expected",
    [
        ({"POWER1": "ON"}, "1", "ON"),
        ({"POWER": "OFF"}, "1", "OFF"),
        ({"POWER": "ON"}, "", "ON"),
        ({"POWER2": "ON"}, "2", "ON"),
        ({"POWER": "ON"}, "2", None),
        ({}, "1", None),
    ],
)
def test_power_state_falls_back_to_plain_power_for_single_relays(reply, idx, expected):
    assert octoprint_tasmota.tasmotaPlugin()._power_state(reply, idx) == expected


def plug(idx="1"):
    return {
        "ip": "10.0.0.7",
        "idx": idx,
        "username": "admin",
        "password": "pw",
        "sensor_identifier": "",
        "automaticShutdownEnabled": False,
    }


def reply(body):
    return mock.Mock(status_code=200, text="", json=mock.Mock(return_value=body))


def test_status_of_a_single_relay_device_is_read_from_plain_power(make_plugin):
    plugin = make_plugin(arrSmartplugs=[plug()])
    with mock.patch.object(
        octoprint_tasmota.requests,
        "get",
        return_value=reply({"StatusSTS": {"POWER": "ON"}}),
    ):
        assert plugin.check_status("10.0.0.7", "1")["currentState"] == "on"


def test_turn_off_reads_plain_power_and_reports_off(make_plugin):
    device = dict(plug(), use_backlog=False, sysCmdOff=False, autoDisconnect=False)
    plugin = make_plugin(arrSmartplugs=[device])
    with mock.patch.object(
        octoprint_tasmota.requests, "get", return_value=reply({"POWER": "OFF"})
    ):
        plugin.turn_off("10.0.0.7", "1")

    plugin._plugin_manager.send_plugin_message.assert_any_call(
        "tasmota", {"currentState": "off", "ip": "10.0.0.7", "idx": "1"}
    )
    plugin._tasmota_logger.error.assert_not_called()
