// Tests for the energy graph; run with `node --test tests/js/*.test.js`.
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const {build, plug} = require("./view-model");

const TIMES = "2026-12-04 05:00:00.123456,2026-12-04 05:01:00.654321";

const energy = (key) => [key, TIMES, "0.512,0.5", "120,119", "7.68,7.7"];
const sensor = (key) => [key, TIMES, "21.5,21.6", "36,37"];

/** The hover box of a trace's first point, line by line, as the graph library fills it. */
const hover = (trace) =>
    trace.hovertemplate
        .replace(/%\{y:\.(\d)f\}/, (_match, n) => Number(trace.y[0]).toFixed(n))
        .replace(/%\{x\|[^}]*\}/, "TIME")
        .replace(/<\/?b>|<extra><\/extra>/g, "")
        .split("<br>");

/** Names of the devices in the graph, each once. */
const devices = ({traces}) => [...new Set(traces.map((trace) => hover(trace)[0]))];

const titles = ({layout}) =>
    Object.keys(layout)
        .filter((key) => key.startsWith("yaxis"))
        .map((key) => layout[key].title.text);

test("hovering shows the device, the value with its unit and the time", () => {
    const {draw} = build([plug("192.0.2.1", "1", "Printer")]);
    const {traces} = draw({
        energy_data: [energy("192.0.2.1:1")],
        sensor_data: [sensor("192.0.2.1:1")]
    });

    assert.deepEqual(traces.map(hover).sort(), [
        ["Printer", "Cost: 1.920", "TIME"],
        ["Printer", "Current: 0.512 A", "TIME"],
        ["Printer", "Humidity: 36.0 %", "TIME"],
        ["Printer", "Power: 120.0 W", "TIME"],
        ["Printer", "Temperature: 21.5°", "TIME"],
        ["Printer", "Total: 7.680 kWh", "TIME"]
    ]);
});

test("the legend names the device and the reading", () => {
    const {draw} = build([plug("192.0.2.1", "1", "Printer")]);
    const {traces} = draw({energy_data: [energy("192.0.2.1:1")]});

    assert.deepEqual(traces.map((trace) => trace.name).sort(), [
        "Printer Cost",
        "Printer Current",
        "Printer Power",
        "Printer Total"
    ]);
});

test("the axis titles carry the unit, whatever kind of data there is", () => {
    const {draw} = build([]);
    const energy_data = [energy("192.0.2.1:1")];
    const sensor_data = [sensor("192.0.2.1:1")];
    const energyTitles = ["Total (kWh)", "Current (A)", "Power (W)", "Cost"];
    const sensorTitles = ["Temperature (°)", "Humidity (%)"];

    assert.deepEqual(titles(draw({energy_data})), energyTitles);
    assert.deepEqual(titles(draw({sensor_data})), sensorTitles);
    assert.deepEqual(titles(draw({energy_data, sensor_data})), [
        ...energyTitles,
        ...sensorTitles
    ]);
    assert.deepEqual(titles(draw({})), ["No Data"]);
});

test("the cost carries the currency from the settings", () => {
    const {tasmota, draw} = build([plug("192.0.2.1", "1", "Printer")]);
    const energy_data = [energy("192.0.2.1:1")];
    const sensor_data = [sensor("192.0.2.1:1")];
    const cost = ({traces}) => hover(traces.find((t) => t.name === "Printer Cost"))[1];

    for (const data of [{energy_data}, {energy_data, sensor_data}]) {
        tasmota.cost_currency("€");
        assert.equal(titles(draw(data))[3], "Cost (€)");
        assert.equal(cost(draw(data)), "Cost: 1.920 €");
        tasmota.cost_currency("");
        assert.equal(titles(draw(data))[3], "Cost");
        assert.equal(cost(draw(data)), "Cost: 1.920");
    }
});

test("a currency that is not from the list is shown as typed", () => {
    const {tasmota, draw} = build([]);
    tasmota.cost_currency("<b>%");
    const {layout, traces} = draw({energy_data: [energy("192.0.2.1:1")]});

    assert.equal(layout.yaxis4.title.text, "Cost (&lt;b&gt;&#37;)");
    assert.ok(traces.some((t) => t.hovertemplate.includes(" &lt;b&gt;&#37;<br>")));
});

test("the cost axis shows cents", () => {
    const {draw} = build([]);
    const energy_data = [energy("192.0.2.1:1")];
    const sensor_data = [sensor("192.0.2.1:1")];

    assert.equal(draw({energy_data}).layout.yaxis4.tickformat, ".2f");
    assert.equal(draw({energy_data, sensor_data}).layout.yaxis4.tickformat, ".2f");
});

test("readings are named in the language of the interface", () => {
    const german = {Power: "Leistung"};
    const {draw} = build([plug("192.0.2.1", "1", "Printer")], (t) => german[t] || t);
    const graph = draw({energy_data: [energy("192.0.2.1:1")]});

    assert.ok(titles(graph).includes("Leistung (W)"));
    assert.ok(graph.traces.some((t) => hover(t)[1] === "Leistung: 120.0 W"));
});

test("a device without a label shows its address", () => {
    const {draw} = build([
        plug("192.0.2.1", "1", ""),
        plug("192.0.2.2", "1", "   "),
        plug("192.0.2.3", "1")
    ]);
    const keys = ["192.0.2.1:1", "192.0.2.2:1", "192.0.2.3:1"];

    assert.deepEqual(devices(draw({energy_data: keys.map(energy)})), keys);
});

test("readings of a removed device keep its address", () => {
    const {draw} = build([plug("192.0.2.1", "1", "Printer")]);
    const energy_data = [energy("192.0.2.9:1"), energy("192.0.2.1:1")];

    assert.deepEqual(devices(draw({energy_data})), ["192.0.2.9:1", "Printer"]);
});

test("relays behind the same address have their own names", () => {
    const {draw} = build([
        plug("192.0.2.1", "1", "Printer"),
        plug("192.0.2.1", "3", "Fan")
    ]);
    const energy_data = [energy("192.0.2.1:1"), energy("192.0.2.1:3")];

    assert.deepEqual(devices(draw({energy_data})), ["Printer", "Fan"]);
});

test("devices with the same label are told apart by their address", () => {
    const {draw} = build([
        plug("192.0.2.1", "1", "Printer"),
        plug("192.0.2.2", "1", "Printer "),
        plug("192.0.2.3", "1", "Light")
    ]);
    const energy_data = ["192.0.2.1:1", "192.0.2.2:1", "192.0.2.3:1"].map(energy);

    assert.deepEqual(devices(draw({energy_data})), [
        "Printer (192.0.2.1:1)",
        "Printer (192.0.2.2:1)",
        "Light"
    ]);
});

test("a label is shown as typed, not read as markup or as a placeholder", () => {
    const {draw} = build([plug("192.0.2.1", "1", "<i>A&B</i> %{x}")]);
    const {traces} = draw({energy_data: [energy("192.0.2.1:1")]});
    const escaped = "&lt;i&gt;A&amp;B&lt;/i&gt; &#37;{x}";

    assert.equal(traces.length, 4);
    for (const trace of traces) {
        assert.equal(hover(trace)[0], escaped);
        // The library fills in placeholders in the legend, too.
        assert.ok(trace.name.startsWith(escaped + " "), trace.name);
    }
});

test("the legend stays as chosen when the graph is drawn again", () => {
    const {model, draw} = build([]);
    const data = {energy_data: [energy("192.0.2.1:1")]};

    assert.equal(draw(data).layout.showlegend, false);
    model.toggle_legend();
    assert.equal(draw(data).layout.showlegend, true);
    model.toggle_legend();
    assert.equal(draw(data).layout.showlegend, false);
});

test("opening the tab long after the page was loaded shows the last day up to now", () => {
    const {openTab} = build([]);

    assert.deepEqual(openTab("2026-12-04T05:40"), [
        "2026-12-03 05:40",
        "2026-12-04 05:40"
    ]);
});

test("without polling the tab opens with the readings up to now, too", () => {
    const {tasmota, openTab} = build([]);
    tasmota.polling_enabled(false);

    assert.equal(openTab("2026-12-04T05:40")[1], "2026-12-04 05:40");
});

test("the open graph catches up after the computer slept", () => {
    const {openTab, refresh} = build([]);
    openTab("2026-12-04T05:00");

    assert.equal(refresh("2026-12-04T05:01")[1], "2026-12-04 05:01");
    assert.equal(refresh("2026-12-04T09:30")[1], "2026-12-04 09:30");
});

test("a start picked by hand sets how far back the graph goes", () => {
    const {model, openTab} = build([]);
    model.graph_start_date("2026-12-04T03:00");

    assert.deepEqual(openTab("2026-12-04T05:40"), [
        "2026-12-04 03:40",
        "2026-12-04 05:40"
    ]);
});

test("a range picked in the past stays as it is", () => {
    const {model, openTab, refresh} = build([]);
    const past = ["2026-12-01 08:00", "2026-12-01 20:00"];
    openTab("2026-12-04T05:00");
    model.graph_start_date("2026-12-01T08:00");
    model.graph_end_date("2026-12-01T20:00");

    assert.deepEqual(refresh("2026-12-04T05:01"), past);
    assert.deepEqual(openTab("2026-12-04T09:30"), past);
});

test("a range picked to end later stays as it is", () => {
    const {model, openTab, refresh} = build([]);
    openTab("2026-12-04T05:00");
    model.graph_start_date("2026-12-04T04:00");
    model.graph_end_date("2026-12-04T23:59");

    assert.deepEqual(refresh("2026-12-04T05:01"), [
        "2026-12-04 04:00",
        "2026-12-04 23:59"
    ]);
});

test("a range picked to end now moves along", () => {
    const {model, openTab, refresh} = build([]);
    openTab("2026-12-04T05:00");
    model.graph_start_date("2026-12-04T03:01");
    model.graph_end_date("2026-12-04T05:01");

    assert.deepEqual(refresh("2026-12-04T05:02"), [
        "2026-12-04 03:02",
        "2026-12-04 05:02"
    ]);
});
