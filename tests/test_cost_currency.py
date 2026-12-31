"""Currency symbol for the cost in the energy graph."""

import re
from pathlib import Path

import octoprint_tasmota as plugin_module

TEMPLATE = Path(plugin_module.__file__).parent / "templates" / "tasmota_settings.jinja2"


def currency_select():
    """The opening tag of the currency list and the values of its options."""
    html = TEMPLATE.read_text(encoding="utf-8")
    pattern = r"<select([^>]*tasmota\.cost_currency[^>]*)>(.*?)</select>"
    tag, options = re.search(pattern, html, re.S).groups()
    return tag, re.findall(r'<option value="([^"]*)"', options)


def test_there_is_no_symbol_until_one_is_picked(make_plugin):
    assert make_plugin().get_settings_defaults()["cost_currency"] == ""
    assert currency_select()[1][0] == ""


def test_the_list_offers_every_symbol_once():
    _tag, symbols = currency_select()

    assert {"€", "$", "£", "CHF"} <= set(symbols)
    assert len(symbols) == len(set(symbols))


def test_a_symbol_that_is_not_in_the_list_survives_opening_the_settings():
    # Without it, Knockout sets the setting to undefined when no option matches.
    assert "valueAllowUnset: true" in currency_select()[0]
