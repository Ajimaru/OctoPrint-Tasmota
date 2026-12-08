"""Manual power off can be disabled per device, also through the API."""

from types import SimpleNamespace
from unittest import mock

import flask
import pytest

import octoprint_tasmota

PLUGS = [
    {"ip": "10.0.0.1", "idx": "1", "hide_off": True},
    {"ip": "10.0.0.2", "idx": "1", "hide_off": False},
]


@pytest.fixture
def api(make_plugin):
    plugin = make_plugin(arrSmartplugs=PLUGS)
    plugin.turn_off = mock.Mock()
    allowed = SimpleNamespace(can=lambda: True)
    permissions = SimpleNamespace(PLUGIN_TASMOTA_CONTROL=allowed, SETTINGS=allowed)
    with mock.patch.object(octoprint_tasmota, "Permissions", permissions):
        with flask.Flask(__name__).test_request_context():
            yield plugin


def test_api_refuses_manual_off_for_a_locked_device(api):
    response = api.on_api_command("turnOff", {"ip": "10.0.0.1", "idx": "1"})

    assert response.status_code == 403
    api.turn_off.assert_not_called()


def test_api_switches_off_other_devices(api):
    api.on_api_command("turnOff", {"ip": "10.0.0.2", "idx": "1"})

    api.turn_off.assert_called_once_with("10.0.0.2", "1")
