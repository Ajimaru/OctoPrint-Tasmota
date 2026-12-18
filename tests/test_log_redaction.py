"""Device passwords never reach the debug log; tracebacks only with debug logging."""

import io
import logging
from unittest import mock

import pytest
import requests

import octoprint_tasmota
from octoprint_tasmota import RedactingFormatter, redact_credentials

URL = "http://10.0.0.5/cm?user=admin&password=geheim&cmnd=Status+0"


@pytest.mark.parametrize(
    "text, expected",
    [
        (URL, "http://10.0.0.5/cm?user=admin&password=******&cmnd=Status+0"),
        ("cm?password=p%40ss+w&cmnd=x", "cm?password=******&cmnd=x"),
        ("{'ip': 'a', 'password': 'secret'}", "{'ip': 'a', 'password': '******'}"),
        ('{"password": "abc"}', '{"password": "***"}'),
        ("{'password': ''}", "{'password': ''}"),
        ("no credentials here", "no credentials here"),
    ],
)
def test_redact_credentials_masks_with_one_star_per_character(text, expected):
    assert redact_credentials(text) == expected


def make_logger(level):
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(RedactingFormatter("%(levelname)s: %(message)s"))
    logger = logging.getLogger("test.tasmota.%s" % level)
    logger.handlers = [handler]
    logger.propagate = False
    logger.setLevel(level)
    return logger, stream


def test_formatter_masks_passwords_inside_tracebacks():
    logger, stream = make_logger(logging.DEBUG)
    try:
        raise requests.exceptions.ConnectionError("Max retries exceeded with url: " + URL)
    except Exception:
        logger.error("failed", exc_info=True)

    output = stream.getvalue()
    assert "Traceback" in output
    assert "geheim" not in output
    assert "password=******" in output


@pytest.fixture
def plugin():
    implementation = octoprint_tasmota.tasmotaPlugin()
    settings = mock.Mock()
    settings.get.return_value = [
        {"ip": "10.0.0.5", "idx": "1", "username": "admin", "password": "geheim"}
    ]
    settings.get_int.return_value = 3
    implementation._settings = settings
    implementation._identifier = "tasmota"
    implementation._plugin_manager = mock.Mock()
    return implementation


def failing_status(plugin, level):
    plugin._tasmota_logger, stream = make_logger(level)
    error = requests.exceptions.ConnectionError("Max retries exceeded with url: " + URL)
    with mock.patch.object(octoprint_tasmota.requests, "get", side_effect=error):
        response = plugin.check_status("10.0.0.5", "1")
    return response, stream.getvalue()


def test_unreachable_device_logs_no_traceback_without_debug_logging(plugin):
    response, output = failing_status(plugin, logging.INFO)

    assert response["currentState"] == "unknown"
    assert "connecting to 10.0.0.5: ConnectionError" in output
    assert "Traceback" not in output
    assert "geheim" not in output


def test_unreachable_device_logs_masked_traceback_with_debug_logging(plugin):
    _, output = failing_status(plugin, logging.DEBUG)

    assert "Traceback" in output
    assert "geheim" not in output
    assert "password=******" in output
