// Tests for the device states the server pushes; run with `node --test tests/js/*.test.js`.
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const {build, plug} = require("./view-model");

/** Build the view model with one device; `report` pushes its state as every poll does. */
const setUp = () => {
    const device = plug("192.0.2.1", "1", "Printer");
    const {model, notices} = build([device]);
    const report = (...states) => {
        for (const currentState of states) {
            model.onDataUpdaterPluginMessage("tasmota", {
                currentState,
                ip: "192.0.2.1",
                idx: "1",
                energy_data: null,
                sensor_data: null
            });
        }
    };
    return {model, notices, device, report};
};

test("a device that stays unreachable raises one error, not one per poll", () => {
    const {notices, report} = setUp();
    report("on", "unknown", "unknown", "unknown");

    assert.equal(notices.length, 1);
    assert.equal(notices[0].type, "error");
    assert.match(notices[0].text, /unknown for 192\.0\.2\.1/);
});

test("a device that answered in between raises an error again", () => {
    const {notices, report} = setUp();
    report("on", "unknown", "off", "unknown");

    assert.equal(notices.length, 2);
});

test("a device that is unreachable from the start raises an error", () => {
    const {notices, report} = setUp();
    report("unknown");

    assert.equal(notices.length, 1);
});

test("clicking an unreachable device tells again that it does not answer", () => {
    const {model, notices, device, report} = setUp();
    report("unknown");
    model.toggleRelay(device);
    report("unknown");
    assert.equal(notices.length, 2);

    report("unknown");
    assert.equal(notices.length, 2);
});

test("a sensor without a relay raises no error", () => {
    const {notices, device, report} = setUp();
    device.is_sensor_only(true);
    report("unknown", "unknown");

    assert.equal(notices.length, 0);
});
