"""Shared test doubles for the plugin."""

from unittest import mock

import pytest

import octoprint_tasmota


class FakeSettings:
    """Dict-backed stand-in for OctoPrint's plugin settings."""

    def __init__(self, values=None):
        self.values = dict(octoprint_tasmota.tasmotaPlugin().get_settings_defaults())
        self.values.update(values or {})

    def get(self, path):
        return self.values.get(path[0])

    def set(self, path, value):
        self.values[path[0]] = value

    def get_int(self, path):
        value = self.values.get(path[0])
        return None if value is None else int(value)

    def get_float(self, path):
        value = self.values.get(path[0])
        return None if value is None else float(value)

    def get_boolean(self, path):
        return bool(self.values.get(path[0]))


@pytest.fixture
def make_plugin():
    """Build a plugin with fake settings, loggers and plugin manager."""

    def build(**settings):
        plugin = octoprint_tasmota.tasmotaPlugin()
        plugin._settings = FakeSettings(settings)
        plugin._identifier = "tasmota"
        plugin._tasmota_logger = mock.Mock()
        plugin._logger = mock.Mock()
        plugin._plugin_manager = mock.Mock()
        plugin._printer = mock.Mock()
        return plugin

    return build
