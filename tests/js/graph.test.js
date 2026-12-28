// Tests for the energy graph; run with `node --test tests/js/*.test.js`.
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const FILE = path.join(__dirname, "../../octoprint_tasmota/static/js/tasmota.js");
const TIMES = "2026-12-04 05:00:00.123456,2026-12-04 05:01:00.654321";

/** The few parts of Knockout the view model needs here, without change tracking. */
const observable = (value) => {
    const read = (...args) => (args.length ? (value = args[0]) : value);
    read.subscribe = () => {};
    return read;
};
const toJS = (value) => {
    if (typeof value === "function") {
        return toJS(value());
    }
    if (Array.isArray(value)) {
        return value.map(toJS);
    }
    return value && typeof value === "object"
        ? Object.fromEntries(Object.entries(value).map(([key, v]) => [key, toJS(v)]))
        : value;
};
const ko = {
    observable,
    observableArray: (items) => observable(items || []),
    observableDictionary: () => ({get: () => observable()}),
    pureComputed: (read) => read,
    toJS
};

const PNotify = function () {};
PNotify.prototype.options = {confirm: {}};

const moment = () => {
    const now = {subtract: () => now, format: () => "2026-12-04T05:00"};
    return now;
};

/** A configured device as the settings hold it: every field is an observable. */
const plug = (ip, idx, label) => {
    const fields = {ip: observable(ip), idx: observable(idx)};
    // Devices saved by old versions may lack a field.
    return label === undefined ? fields : {...fields, label: observable(label)};
};

/**
 * Build the view model as OctoPrint does. `draw` answers the graph's request with
 * `data` and returns what the graph library is told to draw. `translate` stands in for
 * the interface language.
 */
const build = (plugs, translate = (text) => text) => {
    const drawn = [];
    let answer;
    const request = {
        always: (done) => (done(), request),
        done: (done) => (done(answer), request)
    };
    const context = vm.createContext({
        $: (arg) => (typeof arg === "function" ? arg() : {css: () => "rgb(0, 0, 0)"}),
        _: {
            sprintf: (text, values) =>
                text.replace(/%\((\w+)\)s/g, (_match, key) => values[key])
        },
        ko,
        moment,
        PNotify,
        gettext: translate,
        console: {log() {}},
        document: {getElementById: () => ({})},
        OctoPrint: {simpleApiGet: () => request},
        Plotly: {
            react: (_id, traces, layout) => drawn.push({traces: [...traces], layout}),
            relayout() {}
        },
        OCTOPRINT_VIEWMODELS: []
    });
    context.window = {getComputedStyle: () => ({backgroundColor: "rgb(9, 9, 9)"})};
    vm.runInContext(fs.readFileSync(FILE, "utf8"), context, {filename: FILE});

    const tasmota = {arrSmartplugs: observable(plugs), cost_rate: observable(0.25)};
    const Model = context.OCTOPRINT_VIEWMODELS[0][0];
    const model = new Model([
        {settings: {plugins: {tasmota}}},
        {hasPermission: () => true},
        {},
        {permissions: {}}
    ]);
    model.getInheritedBackgroundColor = () => "rgb(9, 9, 9)";
    const draw = (data) => {
        answer = {energy_data: [], sensor_data: [], ...data};
        model.plotEnergyData();
        return drawn.at(-1);
    };
    return {model, draw};
};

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
