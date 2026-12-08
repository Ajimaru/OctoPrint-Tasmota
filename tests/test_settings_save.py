"""Saving the settings applies polling changes without a restart."""

from unittest import mock

import pytest

import octoprint_tasmota


@pytest.fixture
def save(make_plugin):
    def run(plugin, **new):
        def store(_self, data):
            plugin._settings.values.update(new)

        with (
            mock.patch.object(
                octoprint_tasmota.octoprint.plugin.SettingsPlugin,
                "on_settings_save",
                store,
            ),
            mock.patch.object(octoprint_tasmota, "RepeatedTimer") as timer,
        ):
            plugin.on_settings_save({})
        return timer

    return run


def test_enabling_polling_starts_the_timer(make_plugin, save):
    plugin = make_plugin(polling_enabled=False, polling_interval=5)

    timer = save(plugin, polling_enabled=True)

    timer.assert_called_once_with(5 * 60, plugin.check_statuses)
    timer.return_value.start.assert_called_once()


def test_disabling_polling_stops_the_running_timer(make_plugin, save):
    plugin = make_plugin(polling_enabled=True, polling_interval=5)
    running = mock.Mock()
    plugin.poll_status = running

    timer = save(plugin, polling_enabled=False)

    running.cancel.assert_called_once()
    timer.assert_not_called()
    assert plugin.poll_status is None


def test_changing_the_interval_restarts_the_timer(make_plugin, save):
    plugin = make_plugin(polling_enabled=True, polling_interval=5)
    running = mock.Mock()
    plugin.poll_status = running

    timer = save(plugin, polling_interval=2)

    running.cancel.assert_called_once()
    timer.assert_called_once_with(2 * 60, plugin.check_statuses)
