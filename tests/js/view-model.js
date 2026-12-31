// The view model of the plugin as OctoPrint would build it, for the tests in this folder.
"use strict";

const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const FILE = path.join(__dirname, "../../octoprint_tasmota/static/js/tasmota.js");

/** The few parts of Knockout the view model needs here, without change tracking. */
const observable = (value) => {
    const read = (...args) => (args.length ? (value = args[0]) : value);
    read.subscribe = () => {};
    return read;
};
const observableArray = (items = []) =>
    Object.assign(observable(items), {
        push: (item) => items.push(item),
        indexOf: (item) => items.indexOf(item),
        remove: (item) => {
            items.splice(0, items.length, ...items.filter((other) => other !== item));
        }
    });
/** As in vendor/js/ko.observableDictionary.js: a missing key reads as null. */
const observableDictionary = () => {
    const items = new Map();
    return {
        get: (key) => () => items.get(key) ?? null,
        set: (key, value) => items.set(key, value)
    };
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
    observableArray,
    observableDictionary,
    pureComputed: (read) => read,
    toJS,
    utils: {
        arrayFirst: (items, matches) => items.find(matches),
        unwrapObservable: (value) => (typeof value === "function" ? value() : value)
    }
};

/** The time the view model sees; a test moves it on. */
const clock = {now: "2026-12-04T05:00"};
const MINUTES = {minutes: 1, days: 1440};

/** The few parts of moment.js the view model needs here, free of time zones. */
const moment = (text = clock.now) => {
    let time = Date.parse(text + "Z") / 60000;
    const self = {
        subtract: (count, unit) => ((time -= count * MINUTES[unit]), self),
        diff: (other) => time - other.valueOf(),
        format: () => new Date(time * 60000).toISOString().slice(0, 16),
        isValid: () => !Number.isNaN(time),
        valueOf: () => time
    };
    return self;
};

/** A configured device as the settings hold it: every field is an observable. */
const plug = (ip, idx, label) => {
    const fields = {
        ip: observable(ip),
        idx: observable(idx),
        is_sensor_only: observable(false)
    };
    // Devices saved by old versions may lack a field.
    return label === undefined ? fields : {...fields, label: observable(label)};
};

/**
 * Build the view model as OctoPrint does. `draw` answers the graph's request with
 * `data` and returns what the graph library is told to draw. `translate` stands in for
 * the interface language. `files` is OctoPrint's file list, which the plugin extends.
 * `notices` collects the popups the user gets to see.
 */
const build = (plugs, translate = (text) => text) => {
    clock.now = "2026-12-04T05:00";
    const drawn = [];
    const asked = [];
    const timers = [];
    const notices = [];
    const PNotify = function (options) {
        notices.push(options);
    };
    PNotify.prototype.options = {confirm: {}};
    let answer = {energy_data: [], sensor_data: []};
    const request = {
        always: (done) => (done(), request),
        done: (done) => (done(answer), request)
    };
    const context = vm.createContext({
        $: (arg) =>
            typeof arg === "function"
                ? arg()
                : {css: () => "rgb(0, 0, 0)", addClass() {}, removeClass() {}},
        _: {
            escape: (text) => text.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`),
            sprintf: (text, values) =>
                text.replace(/%\((\w+)\)s/g, (_match, key) => values[key])
        },
        ko,
        moment,
        PNotify,
        gettext: translate,
        console: {log() {}},
        document: {getElementById: () => ({})},
        OctoPrint: {
            simpleApiGet: (_plugin, {data}) => {
                asked.push([data.start_date, data.end_date]);
                return request;
            }
        },
        setInterval: (run) => timers.push(run),
        clearInterval() {},
        Plotly: {
            react: (_id, traces, layout) => drawn.push({traces: [...traces], layout}),
            relayout() {}
        },
        OCTOPRINT_VIEWMODELS: []
    });
    context.window = {getComputedStyle: () => ({backgroundColor: "rgb(9, 9, 9)"})};
    vm.runInContext(fs.readFileSync(FILE, "utf8"), context, {filename: FILE});

    const tasmota = {
        arrSmartplugs: observable(plugs),
        cost_rate: observable(0.25),
        cost_currency: observable(""),
        polling_enabled: observable(true),
        polling_interval: observable("1"),
        debug_logging: observable(false)
    };
    const Model = context.OCTOPRINT_VIEWMODELS[0][0];
    const settings = {settings: {plugins: {tasmota}}};
    const files = {};
    const model = new Model([
        settings,
        {hasPermission: () => true},
        files,
        {permissions: {}}
    ]);
    model.getInheritedBackgroundColor = () => "rgb(9, 9, 9)";
    const draw = (data) => {
        answer = {energy_data: [], sensor_data: [], ...data};
        model.plotEnergyData();
        return drawn.at(-1);
    };
    /** Open the tab or let its refresh timer fire at a time; returns the range asked for. */
    const at = (time, act) => {
        clock.now = time;
        act();
        return asked.at(-1);
    };
    const openTab = (time) => at(time, () => model.onTabChange("#tab_plugin_tasmota"));
    const refresh = (time) => at(time, () => timers.at(-1)());
    return {model, draw, tasmota, settings, files, openTab, refresh, notices};
};

module.exports = {build, plug};
