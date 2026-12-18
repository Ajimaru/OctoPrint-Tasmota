"""Power off on OctoPrint shutdown and timer cleanup."""

from unittest import mock

from octoprint_tasmota import Events

PLUGS = [
    {"ip": "10.0.0.1", "idx": "1", "event_on_shutdown": True},
    {"ip": "10.0.0.2", "idx": "1", "event_on_shutdown": False},
]


def test_shutdown_powers_off_opted_in_devices(make_plugin):
    plugin = make_plugin(arrSmartplugs=PLUGS, event_on_shutdown_monitoring=True)
    plugin.turn_off = mock.Mock()

    plugin.on_event(Events.SHUTDOWN, {})

    plugin.turn_off.assert_called_once_with("10.0.0.1", "1")


def test_shutdown_does_nothing_with_monitoring_off(make_plugin):
    plugin = make_plugin(arrSmartplugs=PLUGS, event_on_shutdown_monitoring=False)
    plugin.turn_off = mock.Mock()

    plugin.on_event(Events.SHUTDOWN, {})

    plugin.turn_off.assert_not_called()


def test_on_shutdown_stops_the_polling_timer(make_plugin):
    plugin = make_plugin()
    timer = mock.Mock()
    plugin.poll_status = timer

    plugin.on_shutdown()

    timer.cancel.assert_called_once()
    assert plugin.poll_status is None


def test_migration_keeps_values_from_test_builds(make_plugin):
    plugin = make_plugin(
        arrSmartplugs=[
            {"ip": "a", "idx": "1", "event_on_shutdown": True},
            {"ip": "b", "idx": "1"},
        ]
    )

    plugin.on_settings_migrate(15, 14)

    assert [p["event_on_shutdown"] for p in plugin._settings.get(["arrSmartplugs"])] == [
        True,
        False,
    ]
