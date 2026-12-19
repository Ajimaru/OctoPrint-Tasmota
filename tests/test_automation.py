"""Event handling, G-code/@ commands, thermal runaway and the automatic power off."""

# pylint: disable=protected-access,redefined-outer-name

from unittest import mock

import pytest

import octoprint_tasmota
from octoprint_tasmota import Events


def device(**overrides):
    plug = {
        "ip": "10.0.0.7",
        "idx": "1",
        "label": "Printer",
        "username": "admin",
        "password": "secret",
        "event_on_connecting": False,
        "event_on_upload": False,
        "gcodeEnabled": True,
        "gcodeOnDelay": 2,
        "gcodeOffDelay": 3,
        "warnPrinting": False,
        "is_led": False,
        "brightness": 50,
        "thermal_runaway": False,
        "automaticShutdownEnabled": False,
    }
    plug.update(overrides)
    return plug


class RecordingTimer:
    """threading.Timer stand-in that records instead of running."""

    created = []

    def __init__(self, interval, function, args=None, kwargs=None):
        self.interval, self.function = interval, function
        self.args, self.kwargs = list(args or []), dict(kwargs or {})
        self.daemon = False
        self.started = False
        RecordingTimer.created.append(self)

    def start(self):
        self.started = True


@pytest.fixture
def timers():
    RecordingTimer.created = []
    with mock.patch.object(octoprint_tasmota.threading, "Timer", RecordingTimer):
        yield RecordingTimer.created


def messages(plugin):
    return [c.args[1] for c in plugin._plugin_manager.send_plugin_message.call_args_list]


TIMEOUT_MESSAGE = {"powerOffWhenIdle": False, "type": "timeout", "timeout_value": None}


# --- events --------------------------------------------------------------------------


def test_connecting_powers_on_opted_in_devices(make_plugin):
    plugin = make_plugin(
        arrSmartplugs=[device(event_on_connecting=True), device(ip="10.0.0.8")],
        event_on_connecting_monitoring=True,
    )
    plugin.turn_on = mock.Mock()

    plugin.on_event(Events.CONNECTING, {})

    plugin.turn_on.assert_called_once_with("10.0.0.7", "1")


def test_client_opened_gets_the_power_off_state(make_plugin):
    plugin = make_plugin()

    plugin.on_event(Events.CLIENT_OPENED, {})

    assert messages(plugin) == [TIMEOUT_MESSAGE]


def test_connected_reports_thermal_runaway_and_starts_the_pending_print(make_plugin):
    plugin = make_plugin()
    plugin.thermal_runaway_triggered = True
    plugin._autostart_file = "benchy.gcode"

    plugin.on_event(Events.CONNECTED, {})

    assert messages(plugin) == [{"thermal_runaway": True, "type": "connection"}]
    assert plugin.thermal_runaway_triggered is False
    plugin._printer.select_file.assert_called_once_with(
        "benchy.gcode", False, printAfterSelect=True
    )
    assert plugin._autostart_file is None


@pytest.mark.parametrize("ready, starts_now", [(True, True), (False, False)])
def test_upload_powers_on_and_prints(make_plugin, ready, starts_now):
    plugin = make_plugin(
        arrSmartplugs=[device(event_on_upload=True), device(ip="10.0.0.8")],
        event_on_upload_monitoring=True,
    )
    plugin.turn_on = mock.Mock()
    plugin.check_status = mock.Mock(return_value={"currentState": "on"})
    plugin._printer.is_ready.return_value = ready
    payload = {
        "name": "part.gcode",
        "path": "part.gcode",
        "target": "local",
        "print": True,
    }

    plugin.on_event(Events.UPLOAD, payload)

    plugin.turn_on.assert_called_once_with("10.0.0.7", "1")
    if starts_now:
        plugin._printer.select_file.assert_called_once_with(
            "part.gcode", False, printAfterSelect=True
        )
        assert plugin._autostart_file is None
    else:
        plugin._printer.select_file.assert_not_called()
        assert plugin._autostart_file == "part.gcode"


def test_upload_without_print_request_only_powers_on(make_plugin):
    plugin = make_plugin(
        arrSmartplugs=[device(event_on_upload=True)],
        event_on_upload_monitoring=True,
        event_on_upload_monitoring_always=True,
    )
    plugin.turn_on = mock.Mock()
    plugin.check_status = mock.Mock(return_value={"currentState": "on"})

    plugin.on_event(Events.UPLOAD, {"path": "part.gcode", "target": "local"})

    plugin.turn_on.assert_called_once_with("10.0.0.7", "1")
    plugin._printer.select_file.assert_not_called()


def test_print_start_records_meters_and_reports_thermal_runaway(make_plugin):
    plugin = make_plugin(arrSmartplugs=[device(), device(ip="10.0.0.8")], cost_rate=0.3)
    plugin.thermal_runaway_triggered = True
    plugin._energy_total = mock.Mock(side_effect=[12.5, None])

    plugin.on_event(Events.PRINT_STARTED, {"path": "part.gcode"})

    assert plugin.print_job_started is True
    assert plugin.print_job_power_start == {"10.0.0.7:1": 12.5}
    assert {"thermal_runaway": True, "type": "connection"} in messages(plugin)


def test_print_start_cancels_a_pending_power_off(make_plugin):
    plugin = make_plugin()
    plugin.powerOffWhenIdle = True
    abort_timer = plugin._abort_timer = mock.Mock()
    plugin._idleTimer = mock.Mock()
    plugin._reset_idle_timer = mock.Mock()
    plugin._timeout_value = 9

    plugin.on_event(Events.PRINT_STARTED, {})

    abort_timer.cancel.assert_called_once_with()
    assert plugin._abort_timer is None
    plugin._reset_idle_timer.assert_called_once_with()
    assert messages(plugin)[-1] == {
        "powerOffWhenIdle": True,
        "type": "timeout",
        "timeout_value": None,
    }


def test_print_done_stores_the_power_cost(make_plugin):
    plugin = make_plugin(cost_rate=0.3)
    plugin.print_job_started = True
    plugin._print_energy_used = mock.Mock(return_value=0.5)
    plugin._file_manager = mock.Mock()
    storage = plugin._file_manager._storage.return_value

    plugin.on_event(Events.PRINT_DONE, {"origin": "local", "path": "part.gcode"})

    storage.set_additional_metadata.assert_called_once_with(
        "part.gcode", "statistics", {"lastPowerCost": {"_default": 0.15}}, merge=True
    )
    assert plugin.print_job_started is False
    assert plugin.print_job_power_start == {}


def test_print_done_survives_storages_without_metadata(make_plugin):
    plugin = make_plugin(cost_rate=0.3)
    plugin.print_job_started = True
    plugin._print_energy_used = mock.Mock(return_value=0.5)
    plugin._file_manager = mock.Mock()
    plugin._file_manager._storage.side_effect = NotImplementedError("sd card")

    plugin.on_event(Events.PRINT_DONE, {"origin": "sdcard", "path": "part.gcode"})

    assert plugin.print_job_started is False
    assert "could not store power cost" in plugin._tasmota_logger.debug.call_args[0][0]


def test_print_cancelled_resets_the_job(make_plugin):
    plugin = make_plugin()
    plugin.print_job_started = True
    plugin.print_job_power_start = {"a:1": 1.0}
    plugin._autostart_file = "x"

    plugin.on_event(Events.PRINT_CANCELLED, {})

    assert plugin.print_job_started is False
    assert plugin.print_job_power_start == {}
    assert plugin._autostart_file is None


@pytest.mark.parametrize("end", [Events.MOVIE_DONE, Events.MOVIE_FAILED])
def test_timelapse_rendering_is_tracked(make_plugin, end):
    plugin = make_plugin()
    plugin.powerOffWhenIdle = True

    plugin.on_event(Events.MOVIE_RENDERING, {"movie_basename": "lapse"})
    assert plugin._timelapse_active is True

    plugin.on_event(end, {"movie_basename": "lapse", "returncode": 0})
    assert plugin._timelapse_active is False


def test_progress_restarts_the_idle_timer(make_plugin):
    plugin = make_plugin()
    plugin.powerOffWhenIdle = True
    plugin._waitForHeaters = True
    plugin._reset_idle_timer = mock.Mock()

    plugin.on_print_progress("local", "part.gcode", 50)

    assert plugin._waitForHeaters is False
    plugin._reset_idle_timer.assert_called_once_with()


# --- G-code, @ commands and M150 echoes ----------------------------------------------


def test_gcode_off_respects_a_running_print(make_plugin):
    plugin = make_plugin()
    plugin.turn_off = mock.Mock()
    plugin._printer.is_printing.return_value = True

    plugin.gcode_off(device(warnPrinting=True))
    plugin.gcode_off(device(warnPrinting=False))

    plugin.turn_off.assert_called_once_with("10.0.0.7", "1")


def test_gcode_on(make_plugin):
    plugin = make_plugin()
    plugin.turn_on = mock.Mock()

    plugin.gcode_on(device())

    plugin.turn_on.assert_called_once_with("10.0.0.7", "1")


def test_led_command_uses_the_stored_brightness(make_plugin):
    plugin = make_plugin(arrSmartplugs=[device(is_led=True, brightness=70), device()])
    led = {
        "LEDRed": 255,
        "LEDGreen": 0,
        "LEDBlue": 10,
        "LEDWhite": 20,
        "LEDBrightness": -1,
    }

    with mock.patch.object(octoprint_tasmota.requests, "get") as get:
        plugin.gcode_led("10.0.0.7", led)

    assert get.call_args.kwargs["params"]["cmnd"] == (
        "backlog dimmer 70; color2 255,0,10; white 20; power1 on"
    )
    assert messages(plugin)[-1]["color"]["LEDBrightness"] == 70


def test_led_command_errors_are_logged(make_plugin):
    plugin = make_plugin(arrSmartplugs=[device(is_led=True)])
    led = {"LEDRed": 1, "LEDGreen": 2, "LEDBlue": 3, "LEDWhite": 4, "LEDBrightness": 5}

    with mock.patch.object(octoprint_tasmota.requests, "get", side_effect=OSError("x")):
        plugin.gcode_led("10.0.0.7", led)

    assert messages(plugin) == []
    plugin._logger.debug.assert_called_once()


def test_m150_echo_starts_the_led_command(make_plugin, timers):
    plugin = make_plugin()

    plugin.process_echo(None, "TASMOTA_M150 I10.0.0.9 T0 R255 U128 B7 W255 P51 X1")

    (timer,) = timers
    assert timer.function == plugin.gcode_led
    assert timer.args == [
        "10.0.0.9",
        {
            "LEDRed": 255,
            "LEDBlue": 7,
            "LEDGreen": 128,
            "LEDWhite": 100,
            "LEDBrightness": 20,
        },
    ]


@pytest.mark.parametrize("line", ["ok T:20", "TASMOTA_M150 Rabc"])
def test_other_echo_lines_pass_through(make_plugin, timers, line):
    assert make_plugin().process_echo(None, line) == line
    assert timers == []


def test_m80_and_m81_switch_after_their_delay(make_plugin, timers):
    plug = device()
    plugin = make_plugin(arrSmartplugs=[plug, device(ip="10.0.0.8", gcodeEnabled=False)])

    plugin.processGCODE(None, "queuing", "M80 10.0.0.7 1", None, "M80")
    plugin.processGCODE(None, "queuing", "M81 10.0.0.7 1", None, "M81")
    plugin.processGCODE(None, "queuing", "M80 10.0.0.8 1", None, "M80")

    assert [(t.interval, t.function, t.args) for t in timers] == [
        (2, plugin.gcode_on, [plug]),
        (3, plugin.gcode_off, [plug]),
    ]


def test_m150_gcode_and_idle_reset(make_plugin):
    plugin = make_plugin()
    plugin.process_echo = mock.Mock()
    plugin.powerOffWhenIdle = True
    plugin._idleIgnoreCommandsArray = ["M105"]
    plugin._reset_idle_timer = mock.Mock()

    plugin.processGCODE(None, "queuing", "M150 R1", None, "M150")
    plugin.processGCODE(None, "queuing", "M105", None, "M105")
    plugin.processGCODE(None, "queuing", "G1 X1", None, "G1")
    plugin.processGCODE(None, "queuing", ";comment", None, None)

    plugin.process_echo.assert_called_once_with(None, "TASMOTA_M150 R1")
    plugin._reset_idle_timer.assert_called_once_with()


def test_at_commands_toggle_automatic_power_off(make_plugin):
    plugin = make_plugin()
    plugin._reset_idle_timer = mock.Mock()
    plugin._stop_idle_timer = mock.Mock()
    abort_timer = plugin._abort_timer = mock.Mock()

    plugin.processAtCommand(None, "sending", "TASMOTAIDLEON", "")
    assert plugin.powerOffWhenIdle is True
    plugin._reset_idle_timer.assert_called_once_with()

    plugin.processAtCommand(None, "sending", "TASMOTAIDLEOFF", "")
    assert plugin.powerOffWhenIdle is False
    plugin._stop_idle_timer.assert_called_once_with()
    abort_timer.cancel.assert_called_once_with()
    assert [m["powerOffWhenIdle"] for m in messages(plugin)] == [True, False]


def test_at_commands_switch_devices(make_plugin, timers):
    plug = device()
    plugin = make_plugin(arrSmartplugs=[plug])

    plugin.processAtCommand(None, "sending", "TASMOTAON", "10.0.0.7 1")
    plugin.processAtCommand(None, "sending", "TASMOTAOFF", "10.0.0.7 1")
    plugin.processAtCommand(None, "sending", "TASMOTAON", "10.0.0.99 1")

    assert [(t.function, t.interval) for t in timers] == [
        (plugin.gcode_on, 2),
        (plugin.gcode_off, 3),
    ]


# --- thermal runaway -------------------------------------------------------------------


@pytest.mark.parametrize(
    "temps, kind", [({"B": (130.0, 60.0)}, "bed"), ({"T0": (320.0, 210.0)}, "extruder")]
)
def test_thermal_runaway_powers_off(make_plugin, temps, kind):
    plugin = make_plugin(arrSmartplugs=[device(thermal_runaway=True), device(ip="b")])
    plugin.turn_off = mock.Mock()

    plugin.check_temps(temps)

    assert {"thermal_runaway": True, "type": kind} in messages(plugin)
    assert plugin.thermal_runaway_triggered is True
    plugin.turn_off.assert_called_once_with("10.0.0.7", "1")


def test_thermal_runaway_check_survives_bad_readings(make_plugin):
    plugin = make_plugin()

    plugin.check_temps({"B": None})

    plugin._logger.debug.assert_called_once()


def test_temperature_monitor_checks_in_the_background(make_plugin, timers):
    plugin = make_plugin(thermal_runaway_monitoring=True)
    temps = {"B": (60.0, 60.0)}

    assert plugin.monitor_temperatures(None, temps) is temps
    assert (timers[0].function, timers[0].args) == (plugin.check_temps, [temps])


# --- automatic power off
# -----------------------------------------------------------------


def test_idle_timer_start_stop_and_reset(make_plugin):
    plugin = make_plugin()
    plugin.powerOffWhenIdle = True
    plugin.idleTimeout = 3

    with mock.patch.object(octoprint_tasmota, "ResettableTimer") as timer_class:
        plugin._reset_idle_timer()  # no timer yet: starts one
        first = plugin._idleTimer
        first.is_alive.return_value = True
        plugin._reset_idle_timer()  # running: reset only
        first.is_alive.return_value = False
        plugin._reset_idle_timer()  # finished: replaced

    assert timer_class.call_count == 2
    timer_class.assert_called_with(180, plugin._idle_poweroff)
    first.reset.assert_called_once_with()
    plugin._stop_idle_timer()
    assert plugin._idleTimer is None


@pytest.mark.parametrize(
    "state",
    ["disabled", "heaters", "timelapse", "printing"],
)
def test_idle_power_off_waits_while_busy(make_plugin, state):
    plugin = make_plugin()
    plugin.powerOffWhenIdle = state != "disabled"
    plugin._waitForHeaters = state == "heaters"
    plugin._waitForTimelapse = state == "timelapse"
    plugin._printer.is_printing.return_value = state == "printing"
    plugin._timer_start = mock.Mock()

    plugin._idle_poweroff()

    plugin._timer_start.assert_not_called()


def test_idle_power_off_waits_for_time_sync_after_boot(make_plugin):
    plugin = make_plugin(idleTimeout=30)
    plugin.powerOffWhenIdle = True
    plugin._printer.is_printing.return_value = False
    plugin._printer.is_paused.return_value = False
    plugin._reset_idle_timer = mock.Mock()

    with mock.patch.object(octoprint_tasmota, "uptime", return_value=120):
        plugin._idle_poweroff()

    plugin._reset_idle_timer.assert_called_once_with()


@pytest.mark.parametrize("heaters_cool, starts", [(True, True), (False, False)])
def test_idle_power_off_after_the_heaters_cooled(make_plugin, heaters_cool, starts):
    plugin = make_plugin(idleTimeout=1)
    plugin.powerOffWhenIdle = True
    plugin.idleTimeout = 1
    plugin._printer.is_printing.return_value = False
    plugin._printer.is_paused.return_value = False
    plugin._wait_for_heaters = mock.Mock(return_value=heaters_cool)
    plugin._wait_for_timelapse = mock.Mock(return_value=True)
    plugin._timer_start = mock.Mock()
    plugin._reset_idle_timer = mock.Mock()

    with mock.patch.object(octoprint_tasmota, "uptime", return_value=3600):
        plugin._idle_poweroff()

    assert plugin._timer_start.called is starts
    assert plugin._reset_idle_timer.called is not starts


def test_wait_for_timelapse(make_plugin):
    plugin = make_plugin(idleWaitForTimelapse=True)

    assert plugin._wait_for_timelapse() is True

    plugin._timelapse_active = True

    def stop_waiting(_seconds):
        plugin._waitForTimelapse = False

    with mock.patch.object(octoprint_tasmota.time, "sleep", side_effect=stop_waiting):
        assert plugin._wait_for_timelapse() is False


def test_wait_for_heaters_turns_them_off_and_skips_odd_entries(make_plugin):
    plugin = make_plugin(idleIgnoreHeaters="chamber")
    plugin.idleTimeoutWaitTemp = 50
    plugin._printer.get_current_temperatures.return_value = {
        "tool0": {"target": 210, "actual": 45},
        "bed": {"target": 0, "actual": 30},
        "chamber": {"target": 40, "actual": 80},
        "tool1": {"target": None, "actual": None},
        "odd": {"target": "n/a", "actual": "n/a"},
    }

    assert plugin._wait_for_heaters() is True
    plugin._printer.set_temperature.assert_called_once_with("tool0", 0)


def test_wait_for_heaters_can_be_aborted(make_plugin):
    plugin = make_plugin()
    plugin.idleTimeoutWaitTemp = 50
    plugin._printer.get_current_temperatures.return_value = {
        "tool0": {"target": 0, "actual": 120}
    }

    def abort(_seconds):
        plugin._waitForHeaters = False

    with mock.patch.object(octoprint_tasmota.time, "sleep", side_effect=abort):
        assert plugin._wait_for_heaters() is False


def test_countdown_runs_to_power_off(make_plugin):
    plugin = make_plugin(
        arrSmartplugs=[device(automaticShutdownEnabled=True), device(ip="b")]
    )
    plugin.abortTimeout = 2
    plugin.turn_off = mock.Mock()

    with mock.patch.object(octoprint_tasmota, "RepeatedTimer") as repeated:
        plugin._timer_start()
        plugin._timer_start()  # already running: ignored
    repeated.assert_called_once_with(1, plugin._timer_task)
    abort_timer = plugin._abort_timer

    plugin._timer_task()
    plugin._timer_task()

    assert [m["timeout_value"] for m in messages(plugin)] == [1, 0]
    abort_timer.cancel.assert_called_once_with()
    assert plugin._abort_timer is None
    plugin.turn_off.assert_called_once_with("10.0.0.7", "1")

    plugin._timeout_value = None
    plugin._timer_task()  # aborted countdown: nothing more happens
    assert len(messages(plugin)) == 2


def test_plugin_load_wires_the_hooks():
    octoprint_tasmota.__plugin_load__()

    implementation = octoprint_tasmota.__plugin_implementation__
    hooks = octoprint_tasmota.__plugin_hooks__
    assert hooks["octoprint.comm.protocol.gcode.queuing"] == implementation.processGCODE
    assert hooks["octoprint.comm.protocol.temperatures.received"] == (
        implementation.monitor_temperatures
    )
