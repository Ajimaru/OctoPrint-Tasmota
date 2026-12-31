/**
 * View model for OctoPrint-Tasmota: navbar buttons, device editor, energy graph and
 * automatic power off.
 *
 * Author: jneilliii
 * License: AGPLv3
 */

/**
 * Names of the devices in the energy graph.
 *
 * @param {Object[]} plugs - Configured devices with `ip`, `idx` and `label`.
 * @returns {Map<string, string>} Name per "ip:idx", the key the server sends with each
 *     series: the label, with "ip:idx" added when several devices share it. Devices
 *     without a label are left out.
 */
function tasmotaGraphNames(plugs) {
    const labels = new Map();
    const uses = new Map();
    plugs.forEach(function (plug) {
        const label = String(plug.label || "").trim();
        if (label !== "") {
            labels.set(plug.ip + ":" + plug.idx, label);
            uses.set(label, (uses.get(label) || 0) + 1);
        }
    });
    const names = new Map();
    labels.forEach(function (label, key) {
        names.set(key, uses.get(label) > 1 ? label + " (" + key + ")" : label);
    });
    return names;
}

/**
 * Escape a text for Plotly, which reads simple HTML and "%{…}" placeholders in names
 * and hover boxes.
 *
 * @param {string} text - Text to show as it is.
 * @returns {string} The escaped text.
 */
function tasmotaPlotText(text) {
    return String(text)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/%/g, "&#37;");
}

/**
 * Axis title of a reading, with its unit in brackets.
 *
 * @param {Object} metric - Reading with `label` and `suffix`, its unit as put after a value.
 * @returns {string} E.g. "Power (W)", or only the label of a reading without a unit.
 */
function tasmotaAxisTitle(metric) {
    const unit = metric.suffix.trim();
    return unit === "" ? metric.label : metric.label + " (" + unit + ")";
}

/**
 * Plotly template for the hover box: device, value with unit, time.
 *
 * @param {string} plug - Escaped name of the device.
 * @param {Object} metric - Reading with `label`, `suffix` and `decimals`.
 * @returns {string} Value for a trace's `hovertemplate`.
 */
function tasmotaHoverTemplate(plug, metric) {
    return (
        "<b>" +
        plug +
        "</b><br>" +
        metric.label +
        ": %{y:." +
        metric.decimals +
        "f}" +
        metric.suffix +
        "<br>%{x|%b %-d, %Y, %H:%M}<extra></extra>"
    );
}

$(function () {
    /**
     * View model behind the navbar buttons, the Tasmota tab and the settings.
     *
     * @param {Array} parameters - Injected settings, login state, files and access view models.
     */
    function tasmotaViewModel(parameters) {
        var self = this;

        self.settings = parameters[0];
        self.loginState = parameters[1];
        self.filesViewModel = parameters[2];
        self.accessViewModel = parameters[3];

        self.arrSmartplugs = ko.observableArray();
        self.arrSmartplugsTooltips = ko.observableDictionary({});
        self.arrSmartplugsStates = ko.observableDictionary({});
        self.arrSmartplugsLEDColors = ko.observableDictionary({});
        self.arrSmartplugsDimmer = ko.observableDictionary({});
        self.isPrinting = ko.observable(false);
        self.processing_api_request = ko.observable(false);
        /**
         * @param {Object} data - Device.
         * @returns {string} The `M80` command that powers this device on.
         */
        self.gcodeOnString = function (data) {
            return "M80 " + data.ip() + " " + data.idx();
        };
        /**
         * @param {Object} data - Device.
         * @returns {string} The `M81` command that powers this device off.
         */
        self.gcodeOffString = function (data) {
            return "M81 " + data.ip() + " " + data.idx();
        };
        self.selectedPlug = ko.observable();
        self.processing = ko.observableArray([]);
        /**
         * Icon colour for the device's current state.
         *
         * @param {Object} data - Device.
         * @returns {string} On, off or unknown colour.
         */
        self.get_color = function (data) {
            switch (self.arrSmartplugsStates.get(data.ip() + "_" + data.idx())()) {
                case "on":
                    return self.arrSmartplugsLEDColors.get(data.ip() + "_" + data.idx())()
                        ? self.arrSmartplugsLEDColors.get(data.ip() + "_" + data.idx())()
                        : data.on_color();
                case "off":
                    return self.arrSmartplugsLEDColors.get(data.ip() + "_" + data.idx())()
                        ? data.unknown_color()
                        : data.off_color();
                default:
                    return data.unknown_color();
            }
        };
        self.refreshVisible = ko.observable(true);
        self.automaticShutdownEnabled = ko.observable(false);
        self.filteredSmartplugs = ko.pureComputed(function () {
            return ko.utils.arrayFilter(self.arrSmartplugs(), function (item) {
                return item.automaticShutdownEnabled() == true;
            });
        });

        self.show_ui_elements = ko.pureComputed(function () {
            return self.loginState.hasPermission(
                self.accessViewModel.permissions.PLUGIN_TASMOTA_VIEW
            );
        });

        self.show_sidebar = ko.pureComputed(function () {
            return self.filteredSmartplugs().length > 0 && self.show_ui_elements();
        });

        /**
         * Confirmation dialog text: the plug and its current state.
         *
         * @param {Object} plug - The selected plug.
         * @returns {string} The localized sentence.
         */
        self.plugStateText = function (plug) {
            // New devices from addPlug() have no label yet.
            if (!plug || typeof plug.label !== "function") {
                return "";
            }
            return _.sprintf(gettext("%(plug)s is currently %(state)s."), {
                plug: plug.label() + " (" + plug.ip() + ")",
                state: self.arrSmartplugsStates.get(plug.ip() + "_" + plug.idx())()
            });
        };

        self.toggleShutdownTitle = ko.pureComputed(function () {
            return self.automaticShutdownEnabled()
                ? gettext("Disable Automatic Power Off")
                : gettext("Enable Automatic Power Off");
        });

        /**
         * Currency symbol picked in the settings, as put after an amount.
         *
         * @returns {string} A space and the symbol, not escaped; empty without a symbol and
         *     as long as the settings are not loaded, which the file list does not wait for.
         */
        self.currencySuffix = function () {
            var settings = self.settings.settings;
            var currency = settings ? settings.plugins.tasmota.cost_currency() : "";
            return currency ? " " + currency : "";
        };

        /**
         * Extend the file list's details with model size, filament and the last power cost.
         *
         * @param {Object} data - File entry.
         * @returns {string} HTML for the details popover.
         */
        self.filesViewModel.getAdditionalData = function (data) {
            var output = "";
            if (data["gcodeAnalysis"]) {
                if (data["gcodeAnalysis"]["dimensions"]) {
                    var dimensions = data["gcodeAnalysis"]["dimensions"];
                    output +=
                        gettext("Model size") +
                        ": " +
                        _.sprintf(
                            "%(width).2fmm &times; %(depth).2fmm &times; %(height).2fmm",
                            dimensions
                        );
                    output += "<br>";
                }
                if (
                    data["gcodeAnalysis"]["filament"] &&
                    typeof data["gcodeAnalysis"]["filament"] === "object"
                ) {
                    var filament = data["gcodeAnalysis"]["filament"];
                    if (_.keys(filament).length === 1) {
                        output +=
                            gettext("Filament") +
                            ": " +
                            formatFilament(
                                data["gcodeAnalysis"]["filament"]["tool" + 0]
                            ) +
                            "<br>";
                    } else if (_.keys(filament).length > 1) {
                        _.each(filament, function (f, k) {
                            if (
                                !_.startsWith(k, "tool") ||
                                !f ||
                                !Object.prototype.hasOwnProperty.call(f, "length") ||
                                f["length"] <= 0
                            )
                                return;
                            output +=
                                gettext("Filament") +
                                " (" +
                                gettext("Tool") +
                                " " +
                                k.substr("tool".length) +
                                "): " +
                                formatFilament(f) +
                                "<br>";
                        });
                    }
                }
                output +=
                    gettext("Estimated print time") +
                    ": " +
                    (self.settings.appearance_fuzzyTimes()
                        ? formatFuzzyPrintTime(
                              data["gcodeAnalysis"]["estimatedPrintTime"]
                          )
                        : formatDuration(data["gcodeAnalysis"]["estimatedPrintTime"])) +
                    "<br>";
            }
            if (data["prints"] && data["prints"]["last"]) {
                output +=
                    gettext("Last printed") +
                    ": " +
                    formatTimeAgo(data["prints"]["last"]["date"]) +
                    "<br>";
                if (data["prints"]["last"]["printTime"]) {
                    output +=
                        gettext("Last print time") +
                        ": " +
                        formatDuration(data["prints"]["last"]["printTime"]) +
                        "<br>";
                }
            }
            if (data["statistics"] && data["statistics"]["lastPowerCost"]) {
                output +=
                    gettext("Last power cost") +
                    ": " +
                    data["statistics"]["lastPowerCost"]["_default"] +
                    _.escape(self.currencySuffix()) +
                    "<br>";
            }
            return output;
        };

        // Hack to remove automatically added Cancel button
        // See https://github.com/sciactive/pnotify/issues/141
        PNotify.prototype.options.confirm.buttons = [];
        self.timeoutPopupText = "";
        self.timeoutPopupOptions = {
            title: "",
            type: "notice",
            icon: false,
            hide: false,
            confirm: {
                confirm: true,
                buttons: [
                    {
                        text: gettext("Cancel Power Off"),
                        addClass: "btn-block btn-danger",
                        promptTrigger: true,
                        click: function (notice, value) {
                            notice.remove();
                            notice.get().trigger("pnotify.cancel", [notice, value]);
                        }
                    }
                ]
            },
            buttons: {
                closer: false,
                sticker: false
            },
            history: {
                history: false
            }
        };

        /** Tell the server to switch power off on idle on or off, following the toggle. */
        self.onAutomaticShutdownEvent = function () {
            if (self.automaticShutdownEnabled()) {
                $.ajax({
                    url: API_BASEURL + "plugin/tasmota",
                    type: "POST",
                    dataType: "json",
                    data: JSON.stringify({
                        command: "enableAutomaticShutdown"
                    }),
                    contentType: "application/json; charset=UTF-8"
                });
            } else {
                $.ajax({
                    url: API_BASEURL + "plugin/tasmota",
                    type: "POST",
                    dataType: "json",
                    data: JSON.stringify({
                        command: "disableAutomaticShutdown"
                    }),
                    contentType: "application/json; charset=UTF-8"
                });
            }
        };

        self.automaticShutdownEnabled.subscribe(self.onAutomaticShutdownEvent, self);

        /** Toggle power off on idle from the sidebar button. */
        self.onToggleAutomaticShutdown = function () {
            if (self.automaticShutdownEnabled()) {
                self.automaticShutdownEnabled(false);
            } else {
                self.automaticShutdownEnabled(true);
            }
        };

        /**
         * Close the power-off countdown and ask the server to cancel it.
         *
         */
        self.abortShutdown = function () {
            self.timeoutPopup.remove();
            self.timeoutPopup = undefined;
            $.ajax({
                url: API_BASEURL + "plugin/tasmota",
                type: "POST",
                dataType: "json",
                data: JSON.stringify({
                    command: "abortAutomaticShutdown"
                }),
                contentType: "application/json; charset=UTF-8"
            });
        };

        self.graph_start_date = ko.observable(
            moment().subtract(1, "days").format("YYYY-MM-DDTHH:mm")
        );
        self.graph_end_date = ko.observable(moment().format("YYYY-MM-DDTHH:mm"));
        // The end the plugin set itself; any other end was picked by hand.
        self.graph_followed_end = self.graph_end_date();

        /** OctoPrint callback: load the device list from the settings. */
        self.onBeforeBinding = function () {
            self.arrSmartplugs(self.settings.settings.plugins.tasmota.arrSmartplugs());
            $("li#tab_plugin_tasmota_link a").attr(
                "data-bind",
                "visible: show_ui_elements"
            );
        };

        /** OctoPrint callback: check the state of every device. */
        self.onAllBound = function () {
            self.checkStatuses();
        };

        /** OctoPrint event: reload the settings and the device list after a save. */
        self.onEventSettingsUpdated = function () {
            self.settings.requestData();
            self.arrSmartplugs(self.settings.settings.plugins.tasmota.arrSmartplugs());
        };

        /**
         * OctoPrint event: remember whether a print is running, for the power-off warning.
         *
         * @param {Object} payload - Event payload with `state_id`.
         */
        self.onEventPrinterStateChanged = function (payload) {
            if (payload.state_id == "PRINTING" || payload.state_id == "PAUSED") {
                self.isPrinting(true);
            } else {
                self.isPrinting(false);
            }
        };

        /**
         * @returns {string} The browser's default background colour.
         */
        self.getDefaultBackground = function () {
            // have to add to the document in order to use getComputedStyle
            var div = document.createElement("div");
            document.head.appendChild(div);
            var bg = window.getComputedStyle(div).backgroundColor;
            document.head.removeChild(div);
            return bg;
        };

        /**
         * Find the background colour an element effectively shows, so the graph matches the theme.
         *
         * @param {Element} el - Element to inspect.
         * @returns {string} CSS colour.
         */
        self.getInheritedBackgroundColor = function (el) {
            // get default style for current browser
            if (!self.defaultStyle) {
                self.defaultStyle = self.getDefaultBackground(); // typically "rgba(0, 0, 0, 0)"
            }

            // get computed color for el
            var backgroundColor = window.getComputedStyle(el).backgroundColor;

            // if we got a real value, return it
            if (backgroundColor !== self.defaultStyle) return backgroundColor;

            // if we've reached the top parent el without getting an explicit color, return default
            if (!el.parentElement) return self.defaultStyle;

            // otherwise, recurse and try again on parent element
            return self.getInheritedBackgroundColor(el.parentElement);
        };

        /**
         * Split a comma-joined series from the API into plot values.
         * @param {?string} csv - Values joined by commas; empty entries are missing readings.
         * @returns {?Array} The values with missing readings as null (a gap in the plot),
         *     or null when the whole series is missing.
         */
        self.splitSeries = function (csv) {
            if (csv === null || csv === undefined) {
                return null;
            }
            return String(csv)
                .split(",")
                .map(function (value) {
                    return value === "" ? null : value;
                });
        };

        /** Load energy and sensor data for the selected time range and draw the Plotly graph. */
        self.plotEnergyData = function () {
            if (!self.show_ui_elements()) {
                return;
            }
            self.processing_api_request(true);
            OctoPrint.simpleApiGet("tasmota", {
                data: {
                    getEnergyData: true,
                    start_date: self.graph_start_date().replace("T", " "),
                    end_date: self.graph_end_date().replace("T", " ")
                }
            })
                // Registered first: a throwing .done would skip later callbacks.
                .always(function () {
                    self.processing_api_request(false);
                })
                .done(function (data) {
                    //update plotly graph here.
                    var metrics = {
                        total: {label: gettext("Total"), suffix: " kWh", decimals: 3},
                        current: {label: gettext("Current"), suffix: " A", decimals: 3},
                        power: {label: gettext("Power"), suffix: " W", decimals: 1},
                        cost: {
                            label: gettext("Cost"),
                            suffix: tasmotaPlotText(self.currencySuffix()),
                            decimals: 3
                        },
                        // The device decides between °C and °F and only sends the number.
                        temperature: {
                            label: gettext("Temperature"),
                            suffix: "°",
                            decimals: 1
                        },
                        humidity: {label: gettext("Humidity"), suffix: " %", decimals: 1}
                    };
                    // By column of the server's rows, after the device and the timestamps.
                    var energy_metrics = [
                        null,
                        null,
                        metrics.current,
                        metrics.power,
                        metrics.total
                    ];
                    var sensor_metrics = [
                        null,
                        null,
                        metrics.temperature,
                        metrics.humidity
                    ];
                    var traces = [];

                    var plug_names = tasmotaGraphNames(
                        ko.toJS(self.settings.settings.plugins.tasmota.arrSmartplugs())
                    );
                    /**
                     * Name of a series in the graph; a removed device only has its address.
                     *
                     * @param {string} series - "ip:idx" as sent by the server.
                     * @returns {string} Escaped name.
                     */
                    var plug_name = function (series) {
                        return tasmotaPlotText(plug_names.get(series) || series);
                    };

                    var inherited_bg_color = self.getInheritedBackgroundColor(
                        document.getElementById("tab_plugin_tasmota")
                    );
                    var background_color =
                        inherited_bg_color == "rgba(0, 0, 0, 0)"
                            ? "#FFFFFF"
                            : inherited_bg_color;
                    var color_val = $("#tab_plugin_tasmota").css("color");
                    var foreground_color =
                        !color_val ||
                        color_val === "inherit" ||
                        color_val === "transparent"
                            ? "#000000"
                            : color_val;

                    var layout = {
                        grid: {
                            rows:
                                data.sensor_data.length > 0 && data.energy_data.length > 0
                                    ? 6
                                    : data.energy_data.length > 0
                                      ? 4
                                      : data.sensor_data.length > 0
                                        ? 2
                                        : 1,
                            columns: 1,
                            pattern: "independent"
                        },
                        autosize: true,
                        height:
                            data.sensor_data.length > 0 && data.energy_data.length > 0
                                ? 1800
                                : data.energy_data.length > 0
                                  ? 900
                                  : data.sensor_data.length > 0
                                    ? 600
                                    : 300,
                        showlegend: self.legend_visible(),
                        /* legend: {"orientation": "h"}, */
                        xaxis: {
                            type: "date",
                            /* tickformat:"%H:%M:%S", */ automargin: true,
                            mirror: true,
                            anchor: "x",
                            tickcolor: foreground_color,
                            linecolor: foreground_color,
                            color: foreground_color
                        },
                        yaxis: {
                            automargin: true,
                            title: {text: gettext("No Data")},
                            hoverformat: ".3f",
                            anchor: "x",
                            tickangle: -45,
                            tickformat: ".1f",
                            mirror: true,
                            rangemode: "nonnegative",
                            tickcolor: foreground_color,
                            linecolor: foreground_color,
                            color: foreground_color
                        },
                        margin: {
                            l: 35,
                            r: 30,
                            b: 20,
                            t: 20,
                            pad: 5
                        },
                        plot_bgcolor: background_color,
                        paper_bgcolor: background_color,
                        font: {
                            color: foreground_color
                        },
                        hoverlabel: {align: "left"}
                    };

                    var options = {
                        showLink: false,
                        sendData: false,
                        displaylogo: false,
                        displayModeBar: false,
                        editable: false,
                        showTips: false
                    };

                    if (data.sensor_data.length > 0 && data.energy_data.length == 0) {
                        // sensor data only
                        layout.yaxis.title.text = tasmotaAxisTitle(metrics.temperature);
                        layout["xaxis2"] = {
                            automargin: true,
                            anchor: "y2",
                            mirror: true,
                            matches: "x",
                            tickcolor: foreground_color,
                            linecolor: foreground_color,
                            color: foreground_color
                        };
                        layout["yaxis2"] = {
                            automargin: true,
                            title: {text: tasmotaAxisTitle(metrics.humidity)},
                            hoverformat: ".3f",
                            anchor: "x2",
                            tickangle: -45,
                            tickformat: ".1f",
                            mirror: true,
                            rangemode: "nonnegative",
                            tickcolor: foreground_color,
                            linecolor: foreground_color,
                            color: foreground_color
                        };
                    } else if (
                        data.sensor_data.length == 0 &&
                        data.energy_data.length > 0
                    ) {
                        // power data only
                        layout.yaxis.title.text = tasmotaAxisTitle(metrics.total);
                        layout["xaxis2"] = {
                            anchor: "y2",
                            mirror: true,
                            matches: "x",
                            tickcolor: foreground_color,
                            linecolor: foreground_color,
                            color: foreground_color
                        };
                        layout["yaxis2"] = {
                            automargin: true,
                            title: {text: tasmotaAxisTitle(metrics.current)},
                            hoverformat: ".3f",
                            anchor: "x2",
                            tickangle: -45,
                            tickformat: ".1f",
                            mirror: true,
                            rangemode: "nonnegative",
                            tickcolor: foreground_color,
                            linecolor: foreground_color,
                            color: foreground_color
                        };
                        layout["xaxis3"] = {
                            anchor: "y3",
                            mirror: true,
                            matches: "x",
                            tickcolor: foreground_color,
                            linecolor: foreground_color,
                            color: foreground_color
                        };
                        layout["yaxis3"] = {
                            automargin: true,
                            title: {text: tasmotaAxisTitle(metrics.power)},
                            hoverformat: ".3f",
                            anchor: "x3",
                            tickangle: -45,
                            tickformat: ".1f",
                            mirror: true,
                            rangemode: "nonnegative",
                            tickcolor: foreground_color,
                            linecolor: foreground_color,
                            color: foreground_color
                        };
                        layout["xaxis4"] = {
                            anchor: "y4",
                            showticklabels: true,
                            mirror: true,
                            matches: "x",
                            tickcolor: foreground_color,
                            linecolor: foreground_color,
                            color: foreground_color
                        };
                        layout["yaxis4"] = {
                            automargin: true,
                            title: {text: tasmotaAxisTitle(metrics.cost)},
                            hoverformat: ".3f",
                            anchor: "x4",
                            tickangle: -45,
                            tickformat: ".2f",
                            mirror: true,
                            rangemode: "nonnegative",
                            tickcolor: foreground_color,
                            linecolor: foreground_color,
                            color: foreground_color
                        };
                    } else if (
                        data.sensor_data.length > 0 &&
                        data.energy_data.length > 0
                    ) {
                        // sensor and power data
                        layout.yaxis.title.text = tasmotaAxisTitle(metrics.total);
                        layout["xaxis2"] = {
                            anchor: "y2",
                            mirror: true,
                            matches: "x",
                            tickcolor: foreground_color,
                            linecolor: foreground_color,
                            color: foreground_color
                        };
                        layout["yaxis2"] = {
                            automargin: true,
                            title: {text: tasmotaAxisTitle(metrics.current)},
                            hoverformat: ".3f",
                            anchor: "x2",
                            tickangle: -45,
                            tickformat: ".1f",
                            mirror: true,
                            rangemode: "nonnegative",
                            tickcolor: foreground_color,
                            linecolor: foreground_color,
                            color: foreground_color
                        };
                        layout["xaxis3"] = {
                            anchor: "y3",
                            mirror: true,
                            matches: "x",
                            tickcolor: foreground_color,
                            linecolor: foreground_color,
                            color: foreground_color
                        };
                        layout["yaxis3"] = {
                            automargin: true,
                            title: {text: tasmotaAxisTitle(metrics.power)},
                            hoverformat: ".3f",
                            anchor: "x3",
                            tickangle: -45,
                            tickformat: ".1f",
                            mirror: true,
                            rangemode: "nonnegative",
                            tickcolor: foreground_color,
                            linecolor: foreground_color,
                            color: foreground_color
                        };
                        layout["xaxis4"] = {
                            anchor: "y4",
                            showticklabels: true,
                            mirror: true,
                            matches: "x",
                            tickcolor: foreground_color,
                            linecolor: foreground_color,
                            color: foreground_color
                        };
                        layout["yaxis4"] = {
                            automargin: true,
                            title: {text: tasmotaAxisTitle(metrics.cost)},
                            hoverformat: ".3f",
                            anchor: "x4",
                            tickangle: -45,
                            tickformat: ".2f",
                            mirror: true,
                            rangemode: "nonnegative",
                            tickcolor: foreground_color,
                            linecolor: foreground_color,
                            color: foreground_color
                        };
                        layout["xaxis5"] = {
                            anchor: "y5",
                            mirror: true,
                            matches: "x",
                            tickcolor: foreground_color,
                            linecolor: foreground_color,
                            color: foreground_color
                        };
                        layout["yaxis5"] = {
                            automargin: true,
                            title: {text: tasmotaAxisTitle(metrics.temperature)},
                            hoverformat: ".3f",
                            anchor: "x5",
                            tickangle: -45,
                            tickformat: ".1f",
                            mirror: true,
                            rangemode: "nonnegative",
                            tickcolor: foreground_color,
                            linecolor: foreground_color,
                            color: foreground_color
                        };
                        layout["xaxis6"] = {
                            anchor: "y6",
                            showticklabels: true,
                            mirror: true,
                            matches: "x",
                            tickcolor: foreground_color,
                            linecolor: foreground_color,
                            color: foreground_color
                        };
                        layout["yaxis6"] = {
                            automargin: true,
                            title: {text: tasmotaAxisTitle(metrics.humidity)},
                            hoverformat: ".3f",
                            anchor: "x6",
                            tickangle: -45,
                            tickformat: ".1f",
                            mirror: true,
                            rangemode: "nonnegative",
                            tickcolor: foreground_color,
                            linecolor: foreground_color,
                            color: foreground_color
                        };
                    } else {
                        // no data
                        layout["annotations"] = [
                            {
                                text: gettext("No Data"),
                                xref: "x domain",
                                yref: "y domain",
                                x: 0.5,
                                y: 0.5,
                                showarrow: false,
                                font: {size: 16}
                            }
                        ];
                        layout.xaxis["range"] = [
                            self.graph_start_date(),
                            self.graph_end_date()
                        ];
                        console.log("no data to graph");
                    }

                    for (var i = 0; i < data.energy_data.length; i++) {
                        for (var j = 2; j < data.energy_data[i].length; j++) {
                            var metric = energy_metrics[j];
                            var plug = plug_name(data.energy_data[i][0]);
                            var trace = {
                                mode: "lines",
                                name: plug + " " + metric.label,
                                hovertemplate: tasmotaHoverTemplate(plug, metric)
                            };
                            var trace_cost = {
                                x: [],
                                y: [],
                                mode: "lines",
                                name: _.sprintf(gettext("%(plug)s Cost"), {
                                    plug: plug
                                }),
                                hovertemplate: tasmotaHoverTemplate(plug, metrics.cost),
                                xaxis: "x4",
                                yaxis: "y4"
                            };
                            trace["x"] = self.splitSeries(data.energy_data[i][1]);
                            trace["y"] = self.splitSeries(data.energy_data[i][j]);
                            if (trace["x"] === null || trace["y"] === null) {
                                continue;
                            }
                            switch (j) {
                                case 2: // current
                                    trace["xaxis"] = "x2";
                                    trace["yaxis"] = "y2";
                                    break;
                                case 3: // power
                                    trace["xaxis"] = "x3";
                                    trace["yaxis"] = "y3";
                                    break;
                                case 4: // total
                                    trace["xaxis"] = "x";
                                    trace["yaxis"] = "y";
                                    trace_cost["x"] = trace["x"];
                                    for (var k = 0; k < trace["y"].length; k++) {
                                        trace_cost["y"].push(
                                            trace["y"][k] === null
                                                ? null
                                                : parseFloat(trace["y"][k]) *
                                                      parseFloat(
                                                          self.settings.settings.plugins.tasmota.cost_rate()
                                                      )
                                        );
                                    }
                                    traces.push(trace_cost);
                                    break;
                                default:
                                    console.log(
                                        "unknown energy data column " +
                                            data.energy_data[i]
                                    );
                            }
                            traces.push(trace);
                        }
                    }

                    for (i = 0; i < data.sensor_data.length; i++) {
                        for (j = 2; j < data.sensor_data[i].length; j++) {
                            metric = sensor_metrics[j];
                            plug = plug_name(data.sensor_data[i][0]);
                            trace = {
                                mode: "lines",
                                name: plug + " " + metric.label,
                                hovertemplate: tasmotaHoverTemplate(plug, metric)
                            };
                            trace["x"] = self.splitSeries(data.sensor_data[i][1]);
                            trace["y"] = self.splitSeries(data.sensor_data[i][j]);
                            // A reading the sensor never reports gets no trace.
                            if (
                                trace["x"] === null ||
                                trace["y"] === null ||
                                trace["y"].every(function (value) {
                                    return value === null;
                                })
                            ) {
                                continue;
                            }

                            switch (j) {
                                case 2:
                                    trace["xaxis"] =
                                        data.energy_data.length > 0 ? "x5" : "x";
                                    trace["yaxis"] =
                                        data.energy_data.length > 0 ? "y5" : "y";
                                    break;
                                case 3:
                                    trace["xaxis"] =
                                        data.energy_data.length > 0 ? "x6" : "x2";
                                    trace["yaxis"] =
                                        data.energy_data.length > 0 ? "y6" : "y2";
                                    break;
                                default:
                                    console.log(
                                        "unknown sensor data column " +
                                            data.sensor_data[i]
                                    );
                            }

                            traces.push(trace);
                        }
                    }

                    Plotly.react("tasmota_graph", traces, layout, options);
                });
        };

        self.legend_visible = ko.observable(false);

        /** Show or hide the graph legend. */
        self.toggle_legend = function () {
            self.legend_visible(self.legend_visible() ? false : true);
            Plotly.relayout("tasmota_graph", {showlegend: self.legend_visible()});
        };

        /**
         * OctoPrint callback: draw the graph when the Tasmota tab opens.
         *
         * @param {string} current - Selector of the tab now shown.
         * @param {string} previous - Selector of the tab shown before.
         */
        self.onTabChange = function (current, previous) {
            if (current === "#tab_plugin_tasmota") {
                // The page may have been loaded long ago.
                self.refreshGraph();
                self.startGraphRefresh();
            } else if (previous === "#tab_plugin_tasmota") {
                self.stopGraphRefresh();
            }
        };

        self.graph_refresh_timer = undefined;

        /**
         * Length of the selected graph range in minutes.
         *
         * @returns {number|undefined} Minutes, or undefined for an invalid range.
         */
        self.graphWindowMinutes = function () {
            var start = moment(self.graph_start_date());
            var end = moment(self.graph_end_date());
            if (!start.isValid() || !end.isValid()) {
                return undefined;
            }
            var minutes = end.diff(start, "minutes");
            return minutes > 0 ? minutes : undefined;
        };

        /**
         * Whether the graph shows the readings up to now: nobody picked another
         * end, or the one picked is about now.
         *
         * @returns {boolean} False for an end picked in the past or the future.
         */
        self.graphFollowsNow = function () {
            var end = self.graph_end_date();
            return (
                end === self.graph_followed_end ||
                Math.abs(moment().diff(moment(end), "minutes")) <=
                    2 * self.graphRefreshMinutes()
            );
        };

        /**
         * Redraw the graph. A range that ends "now" moves along; a range picked
         * by hand is left as it is.
         */
        self.refreshGraph = function () {
            if (self.processing_api_request()) {
                return;
            }
            var window_minutes = self.graphWindowMinutes();
            if (window_minutes !== undefined && self.graphFollowsNow()) {
                self.graph_end_date(moment().format("YYYY-MM-DDTHH:mm"));
                self.graph_start_date(
                    moment()
                        .subtract(window_minutes, "minutes")
                        .format("YYYY-MM-DDTHH:mm")
                );
                self.graph_followed_end = self.graph_end_date();
            }
            self.plotEnergyData();
        };

        /**
         * Refresh interval of the open graph: the polling interval, as new
         * readings only arrive with polling.
         *
         * @returns {number} Minutes, or 0 when polling is off.
         */
        self.graphRefreshMinutes = function () {
            var tasmota = self.settings.settings.plugins.tasmota;
            var interval = parseFloat(tasmota.polling_interval());
            return tasmota.polling_enabled() && interval > 0 ? interval : 0;
        };

        /** Start redrawing the open graph at the polling interval. */
        self.startGraphRefresh = function () {
            self.stopGraphRefresh();
            var minutes = self.graphRefreshMinutes();
            if (minutes > 0) {
                self.graph_refresh_timer = setInterval(
                    self.refreshGraph,
                    minutes * 60 * 1000
                );
            }
        };

        /** Stop redrawing the graph, e.g. when its tab is closed. */
        self.stopGraphRefresh = function () {
            if (self.graph_refresh_timer !== undefined) {
                clearInterval(self.graph_refresh_timer);
                self.graph_refresh_timer = undefined;
            }
        };

        /** Open the editor with a new device using the defaults. */
        self.addPlug = function () {
            self.selectedPlug({
                ip: ko.observable(""),
                idx: ko.observable("1"),
                displayWarning: ko.observable(true),
                warnPrinting: ko.observable(false),
                gcodeEnabled: ko.observable(false),
                gcodeOnDelay: ko.observable(0),
                gcodeOffDelay: ko.observable(0),
                autoConnect: ko.observable(true),
                autoConnectDelay: ko.observable(10.0),
                autoDisconnect: ko.observable(true),
                autoDisconnectDelay: ko.observable(0),
                sysCmdOn: ko.observable(false),
                sysRunCmdOn: ko.observable(""),
                sysCmdOnDelay: ko.observable(0),
                sysCmdOff: ko.observable(false),
                sysRunCmdOff: ko.observable(""),
                sysCmdOffDelay: ko.observable(0),
                currentState: ko.observable("unknown"),
                username: ko.observable("admin"),
                password: ko.observable(""),
                icon: ko.observable("icon-bolt"),
                label: ko.observable(""),
                label_extended: ko.observable(""),
                on_color: ko.observable("#00FF00"),
                off_color: ko.observable("#FF0000"),
                sensor_identifier: ko.observable(""),
                unknown_color: ko.observable("#808080"),
                use_backlog: ko.observable(false),
                backlog_on_delay: ko.observable(0),
                backlog_off_delay: ko.observable(0),
                thermal_runaway: ko.observable(false),
                automaticShutdownEnabled: ko.observable(false),
                event_on_error: ko.observable(false),
                event_on_disconnect: ko.observable(false),
                event_on_shutdown: ko.observable(false),
                hide_off: ko.observable(false),
                confirm_off: ko.observable(false),
                keepalive: ko.observable(false),
                event_on_upload: ko.observable(false),
                event_on_connecting: ko.observable(false),
                is_led: ko.observable(false),
                is_sensor_only: ko.observable(false),
                is_dimmable: ko.observable(false),
                brightness: ko.observable(50)
            });
            self.settings.settings.plugins.tasmota.arrSmartplugs.push(
                self.selectedPlug()
            );
            $("#TasmotaEditor").modal("show");
        };

        /**
         * Open the editor for a device.
         *
         * @param {Object} data - Device.
         */
        self.editPlug = function (data) {
            self.selectedPlug(data);
            $("#TasmotaEditor").modal("show");
        };

        /**
         * Remove a device from the list; saved with the settings.
         *
         * @param {Object} row - Device.
         */
        self.removePlug = function (row) {
            self.settings.settings.plugins.tasmota.arrSmartplugs.remove(row);
        };

        /**
         * Stop showing a device as busy.
         *
         * @param {Object} data - Device.
         */
        self.cancelClick = function (data) {
            self.processing.remove(data.ip());
        };

        /**
         * OctoPrint callback: apply device states, power-off countdowns and other plugin messages.
         *
         * @param {string} plugin - Sending plugin's identifier.
         * @param {Object} data - Push message.
         */
        self.onDataUpdaterPluginMessage = function (plugin, data) {
            if (plugin != "tasmota" || !data) {
                return;
            }

            if (Object.prototype.hasOwnProperty.call(data, "thermal_runaway")) {
                let message;
                switch (data.type) {
                    case "connection":
                        message = gettext("Thermal runaway was triggered previously.");
                        break;
                    case "bed":
                        message = gettext("Thermal runaway was triggered from the bed.");
                        break;
                    case "extruder":
                        message = gettext(
                            "Thermal runaway was triggered from the extruder."
                        );
                        break;
                    default:
                        message = gettext("Unknown thermal runaway type.");
                }

                if (self.thermal_runaway_notice !== undefined) {
                    self.thermal_runaway_notice.update({text: message});
                    self.thermal_runaway_notice.open();
                } else {
                    self.thermal_runaway_notice = new PNotify({
                        title: gettext("Tasmota Error"),
                        type: "error",
                        text: message,
                        hide: false
                    });
                }
                return;
            }

            if (Object.prototype.hasOwnProperty.call(data, "powerOffWhenIdle")) {
                self.settings.settings.plugins.tasmota.powerOffWhenIdle(
                    data.powerOffWhenIdle
                );

                if (data.type == "timeout") {
                    if (
                        data.timeout_value != null &&
                        data.timeout_value > 0 &&
                        typeof ko.utils.arrayFirst(
                            self.arrSmartplugsStates.items(),
                            function (item) {
                                return item.value() == "on";
                            }
                        ) !== "undefined"
                    ) {
                        var progress_percent = Math.floor(
                            (data.timeout_value /
                                self.settings.settings.plugins.tasmota.abortTimeout()) *
                                100
                        );
                        var progress_class =
                            progress_percent < 25
                                ? "progress-danger"
                                : progress_percent > 75
                                  ? "progress-success"
                                  : "progress-warning";
                        var countdown = _.sprintf(
                            gettext("Powering off in %(seconds)s s"),
                            {
                                seconds: data.timeout_value
                            }
                        );
                        self.timeoutPopupOptions.text =
                            '<div class="progress progress-tasmota ' +
                            progress_class +
                            '"><div class="bar">' +
                            countdown +
                            '</div><div class="progress-text" style="clip-path: inset(0 0 0 ' +
                            progress_percent +
                            "%);-webkit-clip-path: inset(0 0 0 " +
                            progress_percent +
                            '%);">' +
                            countdown +
                            "</div></div>";
                        if (typeof self.timeoutPopup != "undefined") {
                            self.timeoutPopup.update(self.timeoutPopupOptions);
                        } else {
                            self.timeoutPopup = new PNotify(self.timeoutPopupOptions);
                            self.timeoutPopup.get().on("pnotify.cancel", function () {
                                self.abortShutdown(true);
                            });
                        }
                    } else {
                        if (typeof self.timeoutPopup != "undefined") {
                            self.timeoutPopup.remove();
                            self.timeoutPopup = undefined;
                        }
                    }
                }
            } else {
                plug = ko.utils.arrayFirst(
                    self.settings.settings.plugins.tasmota.arrSmartplugs(),
                    function (item) {
                        return (
                            item.ip().toUpperCase() == data.ip.toUpperCase() &&
                            item.idx() == data.idx
                        );
                    }
                ) || {
                    ip: data.ip,
                    idx: data.idx,
                    currentState: "unknown",
                    gcodeEnabled: false
                };

                if (self.settings.settings.plugins.tasmota.debug_logging()) {
                    console.log(self.settings.settings.plugins.tasmota.arrSmartplugs());
                    console.log("msg received:" + JSON.stringify(data));
                    console.log("plug data:" + ko.toJSON(plug));
                }

                // A device that does not answer is reported with every poll. That is
                // news only when it answered before or when its button was clicked.
                var is_news =
                    self.arrSmartplugsStates.get(data.ip + "_" + data.idx)() !==
                        data.currentState || self.processing.indexOf(data.ip) !== -1;

                var has_dimmer = data.dimmer !== undefined && data.dimmer !== null;
                if (has_dimmer) {
                    self.arrSmartplugsDimmer.set(data.ip + "_" + data.idx, data.dimmer);
                }

                var tooltip = "";
                if (data.sensor_data || data.energy_data || has_dimmer) {
                    tooltip += '<table style="width: 100%"><thead></thead><tbody>';
                    if (has_dimmer) {
                        tooltip +=
                            "<tr><td>" +
                            gettext("Brightness") +
                            ":</td><td>" +
                            parseInt(data.dimmer, 10) +
                            " %</td></tr>";
                    }
                    if (data.sensor_data) {
                        for (let k in data.sensor_data) {
                            tooltip +=
                                "<tr><td>" +
                                _.escape(k) +
                                ":</td><td>" +
                                _.escape(String(data.sensor_data[k])) +
                                "</td></tr>";
                        }
                    }
                    if (data.energy_data) {
                        for (let k in data.energy_data) {
                            tooltip +=
                                "<tr><td>" +
                                _.escape(k) +
                                ":</td><td>" +
                                _.escape(String(data.energy_data[k])) +
                                "</td></tr>";
                        }
                    }
                    tooltip += "</tbody></table>";
                    $(
                        ("#tasmota_button_link_" + data.ip + "_" + data.idx).replace(
                            /[.:]/g,
                            "_"
                        )
                    ).removeClass("hide_popover_content");
                } else {
                    $(
                        ("#tasmota_button_link_" + data.ip + "_" + data.idx).replace(
                            /[.:]/g,
                            "_"
                        )
                    ).addClass("hide_popover_content");
                }
                try {
                    self.arrSmartplugsTooltips.set(data.ip + "_" + data.idx, tooltip);
                } catch (error) {
                    self.processing.remove(data.ip);
                    console.log("tooltip", error);
                }
                try {
                    self.arrSmartplugsStates.set(
                        data.ip + "_" + data.idx,
                        data.currentState
                    );
                } catch (error) {
                    self.processing.remove(data.ip);
                    console.log("currentState", error);
                }
                // Sensor-only devices have no relay, so an unknown power state is
                // expected there and must not raise an error on every poll.
                var sensor_only =
                    !!ko.utils.unwrapObservable(plug.is_sensor_only) ||
                    !!(
                        ko.utils.unwrapObservable(plug.sensor_identifier) &&
                        data.sensor_data
                    );
                if (
                    ["on", "off"].indexOf(data.currentState) === -1 &&
                    !sensor_only &&
                    is_news
                ) {
                    new PNotify({
                        title: gettext("Tasmota Error"),
                        text: _.sprintf(
                            gettext(
                                "Status %(state)s for %(ip)s. Double check the IP address or hostname in the Tasmota settings."
                            ),
                            {state: _.escape(data.currentState), ip: _.escape(data.ip)}
                        ),
                        type: "error",
                        hide: true
                    });
                }
                if (data.color) {
                    var color =
                        data.color.LEDBrightness > 0
                            ? "RGB(" +
                              data.color.LEDRed +
                              "," +
                              data.color.LEDGreen +
                              "," +
                              data.color.LEDBlue +
                              ")"
                            : plug["unknown_color"];
                    self.arrSmartplugsLEDColors.set(data.ip + "_" + data.idx, color);
                }
                self.processing.remove(data.ip);
            }
        };

        /**
         * Switch a device from its navbar button, depending on its current state.
         *
         * @param {Object} data - Device.
         */
        self.toggleRelay = function (data) {
            if (
                data.is_sensor_only() ||
                !self.loginState.hasPermission(
                    self.accessViewModel.permissions.PLUGIN_TASMOTA_CONTROL
                )
            ) {
                return;
            }
            var state = self.arrSmartplugsStates.get(data.ip() + "_" + data.idx())();
            // No spinner for a manual power off that is disabled for this device
            if (state === "on" && ko.utils.unwrapObservable(data.hide_off)) {
                return;
            }
            self.processing.push(data.ip());
            switch (state) {
                case "on":
                    self.turnOff(data);
                    break;
                case "off":
                    self.turnOn(data);
                    break;
                default:
                    self.checkStatus(data);
            }
        };

        /**
         * @param {Object} data - Device to power on.
         */
        self.turnOn = function (data) {
            self.sendTurnOn(data);
        };

        /**
         * Brightness of a dimmable device for the slider label.
         *
         * @param {Object} data - Device.
         * @returns {string} Brightness in percent, or "-" while unknown.
         */
        self.dimmerText = function (data) {
            var value = self.arrSmartplugsDimmer.get(data.ip() + "_" + data.idx())();
            return value === null || value === undefined
                ? "-"
                : parseInt(value, 10) + " %";
        };

        /**
         * Send the slider's brightness to a dimmable device. Bound to "change",
         * so a drag sends one command when the slider is released.
         *
         * @param {Object} data - Device.
         * @param {Event} event - Change event of the range input.
         */
        self.setDimmer = function (data, event) {
            var value = parseInt(event.target.value, 10);
            if (isNaN(value)) {
                return;
            }
            self.processing.push(data.ip());
            $.ajax({
                url: API_BASEURL + "plugin/tasmota",
                type: "POST",
                dataType: "json",
                data: JSON.stringify({
                    command: "setDimmer",
                    ip: data.ip(),
                    idx: data.idx(),
                    value: value
                }),
                contentType: "application/json; charset=UTF-8"
            })
                .done(function (response) {
                    self.onDataUpdaterPluginMessage("tasmota", response);
                })
                .fail(function (jqXHR) {
                    self.processing.remove(data.ip());
                    new PNotify({
                        title: gettext("Tasmota Error"),
                        text: _.sprintf(
                            gettext(
                                "Could not set the brightness of %(plug)s: %(error)s"
                            ),
                            {
                                plug: _.escape(data.label()),
                                error: _.escape(jqXHR.responseText || jqXHR.statusText)
                            }
                        ),
                        type: "error",
                        hide: true
                    });
                });
        };

        /**
         * Send the power-on command for a device.
         *
         * @param {Object} data - Device.
         */
        self.sendTurnOn = function (data) {
            $.ajax({
                url: API_BASEURL + "plugin/tasmota",
                type: "POST",
                dataType: "json",
                data: JSON.stringify({
                    command: "turnOn",
                    ip: data.ip(),
                    idx: data.idx(),
                    username: data.username(),
                    password: data.password(),
                    backlog_delay: data.backlog_on_delay()
                }),
                contentType: "application/json; charset=UTF-8"
            }).done(function (data) {
                console.log("on", data);
                self.onDataUpdaterPluginMessage("tasmota", data);
            });
        };

        /**
         * Power a device off, asking first when its warning options say so.
         *
         * @param {Object} data - Device.
         */
        self.turnOff = function (data) {
            if (ko.utils.unwrapObservable(data.hide_off)) {
                self.processing.remove(data.ip());
                return;
            }
            var needs_confirmation =
                data.displayWarning() ||
                ko.utils.unwrapObservable(data.confirm_off) ||
                (self.isPrinting() && data.warnPrinting());
            if (needs_confirmation && !$("#TasmotaWarning").is(":visible")) {
                self.selectedPlug(data);
                $("#TasmotaWarning").modal("show");
            } else {
                $("#TasmotaWarning").modal("hide");
                self.sendTurnOff(data);
            }
        };

        /**
         * Send the power-off command for a device.
         *
         * @param {Object} data - Device.
         */
        self.sendTurnOff = function (data) {
            $.ajax({
                url: API_BASEURL + "plugin/tasmota",
                type: "POST",
                dataType: "json",
                data: JSON.stringify({
                    command: "turnOff",
                    ip: data.ip(),
                    idx: data.idx(),
                    username: data.username(),
                    password: data.password(),
                    backlog_delay: data.backlog_off_delay()
                }),
                contentType: "application/json; charset=UTF-8"
            }).done(function (data) {
                console.log("off", data);
                self.onDataUpdaterPluginMessage("tasmota", data);
            });
        };

        /**
         * Editor button: read the device's `SetOption26` (relay naming in JSON replies).
         *
         * @param {Object} data - Device in the editor.
         * @param {Event} evt - Click event.
         */
        self.checkSetOption26 = function (data, evt) {
            evt.currentTarget.blur();
            $.ajax({
                url: API_BASEURL + "plugin/tasmota",
                type: "POST",
                dataType: "json",
                data: JSON.stringify({
                    command: "checkSetOption26",
                    ip: data.ip(),
                    idx: data.idx(),
                    username: data.username(),
                    password: data.password()
                }),
                contentType: "application/json; charset=UTF-8"
            }).done(function (response) {
                if (response["SetOption26"] == "OFF" && data.idx() !== "") {
                    var test = confirm(
                        gettext(
                            "SetOption26 needs to be updated to ON for proper operation. Would you like to set that option now?"
                        )
                    );
                    if (test) {
                        $.ajax({
                            url: API_BASEURL + "plugin/tasmota",
                            type: "POST",
                            dataType: "json",
                            data: JSON.stringify({
                                command: "setSetOption26",
                                ip: data.ip(),
                                username: data.username(),
                                password: data.password()
                            }),
                            contentType: "application/json; charset=UTF-8"
                        }).done(function (response) {
                            if (response["SetOption26"] == "ON") {
                                alert(
                                    gettext(
                                        "SetOption26 updated to ON for proper operation."
                                    )
                                );
                                self.checkStatuses();
                            }
                        });
                    }
                } else {
                    alert(
                        gettext("Tasmota device responded and is configured properly.")
                    );
                }
            });
        };

        /**
         * Ask the server for a device's current state.
         *
         * @param {Object} data - Device.
         */
        self.checkStatus = function (data) {
            if (self.show_ui_elements()) {
                OctoPrint.simpleApiGet("tasmota", {
                    data: {checkStatus: true, ip: data.ip(), idx: data.idx()}
                });
            } else {
                console.log("you don't have the necessary tasmota VIEW permission.");
            }
        };

        /** Check the state of every configured device. */
        self.checkStatuses = function () {
            ko.utils.arrayForEach(
                self.settings.settings.plugins.tasmota.arrSmartplugs(),
                function (item) {
                    if (item.ip() !== "") {
                        if (self.settings.settings.plugins.tasmota.debug_logging()) {
                            console.log("checking " + item.ip() + " index " + item.idx());
                        }
                        self.checkStatus(item);
                    }
                }
            );
        };
    }

    // view model class, parameters for constructor, container to bind to
    OCTOPRINT_VIEWMODELS.push([
        tasmotaViewModel,
        ["settingsViewModel", "loginStateViewModel", "filesViewModel", "accessViewModel"],
        [
            "#navbar_plugin_tasmota",
            "#settings_plugin_tasmota",
            "#tab_plugin_tasmota",
            "#tab_plugin_tasmota_link",
            "#sidebar_plugin_tasmota_wrapper"
        ]
    ]);
});
