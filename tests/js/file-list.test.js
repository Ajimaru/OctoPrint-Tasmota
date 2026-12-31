// Tests for the details in OctoPrint's file list; run with `node --test tests/js/*.test.js`.
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const {build} = require("./view-model");

const PRINTED = {statistics: {lastPowerCost: {_default: 0.0123}}};

test("the last power cost carries the currency from the settings", () => {
    const {files, tasmota} = build([]);

    assert.equal(files.getAdditionalData(PRINTED), "Last power cost: 0.0123<br>");
    tasmota.cost_currency("€");
    assert.equal(files.getAdditionalData(PRINTED), "Last power cost: 0.0123 €<br>");
});

test("a currency in the file list is shown as typed, not read as markup", () => {
    const {files, tasmota} = build([]);
    tasmota.cost_currency("<b>");

    assert.equal(
        files.getAdditionalData(PRINTED),
        "Last power cost: 0.0123 &#60;b&#62;<br>"
    );
});

test("the file list works before the settings are loaded", () => {
    const {files, settings} = build([]);
    settings.settings = undefined;

    assert.equal(files.getAdditionalData(PRINTED), "Last power cost: 0.0123<br>");
});
