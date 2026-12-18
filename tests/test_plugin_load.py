"""Smoke tests: the plugin module loads and registers what OctoPrint expects."""

import octoprint_tasmota


def load():
    octoprint_tasmota.__plugin_load__()
    return octoprint_tasmota.__plugin_implementation__, octoprint_tasmota.__plugin_hooks__


def test_plugin_load_creates_the_implementation():
    implementation, _ = load()

    assert isinstance(implementation, octoprint_tasmota.tasmotaPlugin)


def test_hooks_point_at_the_implementation():
    implementation, hooks = load()

    assert set(hooks) == {
        "octoprint.comm.protocol.gcode.queuing",
        "octoprint.comm.protocol.gcode.received",
        "octoprint.comm.protocol.atcommand.sending",
        "octoprint.comm.protocol.temperatures.received",
        "octoprint.access.permissions",
        "octoprint.plugin.softwareupdate.check_config",
    }
    for hook in hooks.values():
        assert hook.__self__ is implementation


def test_update_check_offers_pre_releases_on_their_own_channel():
    implementation, _ = load()
    implementation._plugin_version = "1.2.0"

    check = implementation.get_update_information()["tasmota"]

    assert check["type"] == "github_release"
    assert (check["user"], check["repo"]) == ("Ajimaru", "OctoPrint-Tasmota")
    # OctoPrint treats a pre-release channel with the stable branch's key as stable.
    stable = check["stable_branch"]["branch"]
    assert all(branch["branch"] != stable for branch in check["prerelease_branches"])
    assert "{target_version}" in check["pip"]


def test_python_range_matches_octoprint():
    assert octoprint_tasmota.__plugin_pythoncompat__ == ">=3.9,<3.16"


def test_plugin_version_comes_from_the_package_metadata():
    from importlib.metadata import version

    assert octoprint_tasmota.__plugin_version__ == version("OctoPrint-Tasmota")
