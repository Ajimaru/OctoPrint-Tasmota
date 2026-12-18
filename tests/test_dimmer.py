"""Tests for the brightness slider of dimmable devices."""

from types import SimpleNamespace
from unittest import mock

import flask
import pytest

import octoprint_tasmota

IP = "192.168.0.50"


class FakeSettings:
    def __init__(self, plugs):
        self.values = {
            "arrSmartplugs": plugs,
            "request_timeout": 3,
            "powerOffWhenIdle": False,
        }

    def get(self, path):
        return self.values[path[0]]

    def set(self, path, value):
        self.values[path[0]] = value

    def get_int(self, path):
        return int(self.values[path[0]])

    def get_boolean(self, path):
        return bool(self.values[path[0]])


def make_plug(**overrides):
    plug = {
        "ip": IP,
        "idx": "1",
        "username": "admin",
        "password": "secret",
        "sensor_identifier": "",
        "automaticShutdownEnabled": False,
        "is_dimmable": True,
    }
    plug.update(overrides)
    return plug


def tasmota_reply(power="ON", dimmer=40):
    status = {"POWER1": power}
    if dimmer is not None:
        status["Dimmer"] = dimmer
    return mock.Mock(
        status_code=200, text="", json=mock.Mock(return_value={"StatusSTS": status})
    )


@pytest.fixture
def plugin():
    implementation = octoprint_tasmota.tasmotaPlugin()
    implementation._settings = FakeSettings([make_plug()])
    implementation._tasmota_logger = mock.Mock()
    implementation._logger = mock.Mock()
    implementation._identifier = "tasmota"
    implementation._plugin_manager = mock.Mock()
    return implementation


@pytest.fixture
def requests_get():
    with mock.patch.object(octoprint_tasmota.requests, "get") as get:
        get.return_value = tasmota_reply()
        yield get


def sent_commands(get):
    return [c.kwargs["params"]["cmnd"] for c in get.call_args_list]


def test_migration_adds_is_dimmable_switched_off(plugin):
    plugin._settings = FakeSettings([{"ip": IP, "idx": "1", "is_sensor_only": False}])

    plugin.on_settings_migrate(plugin.get_settings_version(), 12)

    assert plugin._settings.get(["arrSmartplugs"])[0]["is_dimmable"] is False


def test_status_reports_brightness_of_a_dimmable_plug(plugin, requests_get):
    response = plugin.check_status(IP, "1")

    assert response["currentState"] == "on"
    assert response["dimmer"] == 40


def test_status_leaves_out_brightness_for_other_plugs(plugin, requests_get):
    plugin._settings = FakeSettings([make_plug(is_dimmable=False)])

    assert "dimmer" not in plugin.check_status(IP, "1")


def test_set_dimmer_sends_dimmer_and_returns_fresh_status(plugin, requests_get):
    response = plugin.set_dimmer(IP, "1", 70)

    assert sent_commands(requests_get) == ["Dimmer 70", "Status 0"]
    assert response["dimmer"] == 40


def test_set_dimmer_zero_powers_off_instead_of_storing_zero(plugin, requests_get):
    plugin.set_dimmer(IP, "1", 0)

    assert sent_commands(requests_get)[0] == "Power1 off"


def test_set_dimmer_refuses_plugs_not_marked_dimmable(plugin, requests_get):
    plugin._settings = FakeSettings([make_plug(is_dimmable=False)])

    assert plugin.set_dimmer(IP, "1", 50) is None
    requests_get.assert_not_called()


def test_set_dimmer_does_not_log_the_password_on_errors(plugin, requests_get):
    requests_get.side_effect = [
        RuntimeError("http://x/cm?password=secret"),
        tasmota_reply(),
    ]

    plugin.set_dimmer(IP, "1", 50)

    logged = " ".join(str(c) for c in plugin._tasmota_logger.warning.call_args_list)
    assert "secret" not in logged


@pytest.fixture
def api(plugin):
    allowed = SimpleNamespace(can=lambda: True)
    permissions = SimpleNamespace(PLUGIN_TASMOTA_CONTROL=allowed, SETTINGS=allowed)
    with mock.patch.object(octoprint_tasmota, "Permissions", permissions):
        with flask.Flask(__name__).test_request_context():
            yield plugin


@pytest.mark.parametrize("value", ["abc", None, -1, 101])
def test_api_rejects_values_outside_0_to_100(api, requests_get, value):
    response = api.on_api_command("setDimmer", {"ip": IP, "idx": "1", "value": value})

    assert response.status_code == 400
    requests_get.assert_not_called()


def test_api_sets_brightness(api, requests_get):
    response = api.on_api_command("setDimmer", {"ip": IP, "idx": "1", "value": "55"})

    assert response.get_json()["dimmer"] == 40
    assert sent_commands(requests_get)[0] == "Dimmer 55"
