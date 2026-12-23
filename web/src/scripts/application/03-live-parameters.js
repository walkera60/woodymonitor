function renderLiveParameters() {

    /*
     * Indoor temperature is an external Home Assistant value.
     * It is presented as a read-only parameter alongside the
     * controller values without pretending it is writable.
     */
    if (
        homeAssistantIndoorTemperature !== null
        && Number.isFinite(homeAssistantIndoorTemperature)
    ) {
        liveData.indoor_temp =
            homeAssistantIndoorTemperature;
    }


    const container = document.getElementById("liveParameters");

    if (!container)
        return;

    const groups = {

        "Temperatures": {

            "Boiler": [
                "boiler_temp",
                "boiler_temp_set",
                "boiler_temp_min",
                "boiler_temp_diff_up",
                "boiler_temp_diff_down",
                "boiler_return_temp"
            ],

            "Hot water": [
                "hotwater_temp",
                "hotwater_temp_set",
                "hotwater_temp_diff"
            ],

            "Other temperatures": [
                "smoke_temp",
                "chute_temp",
                "chute_temp_max",
                "outside_temp",
                "indoor_temp"
            ]
        },

        "Burner": {

            "Burner": [
                "mode",
                "power",
                "power_kW",
                "min_power",
                "max_power"
            ],

            "Flame & flow": [
                "light",
                "light_required",
                "flow"
            ],

            "PID regulator": [
                "regulator_P",
                "regulator_I",
                "regulator_D"
            ]
        },

        "Oxygen": {

            "Oxygen": [
                "oxygen",
                "oxygen_desired",
                "oxygen_low",
                "oxygen_mid",
                "oxygen_high"
            ],

            "Regulation": [
                "oxygen_regulation",
                "oxygen_gain",
                "oxygen_regulation_P",
                "oxygen_regulation_I",
                "oxygen_regulation_D"
            ],

            "Corrections": [
                "oxygen_corr_low",
                "oxygen_corr_mid",
                "oxygen_corr_10",
                "oxygen_corr_50",
                "oxygen_corr_100",
                "oxygen_corr_interval"
            ]
        },

        "Feeder": {

            "Feeder": [
                "feeder_time",
                "motor_time",
                "motor_time_perm"
            ],

            "Capacity": [
                "feeder_capacity",
                "feeder_capacity_min",
                "feeder_capacity_max"
            ],

            "Feed settings": [
                "feeder_low",
                "feeder_high",
                "feed_per_minute"
            ]
        },

        "Blower": {

            "Blower output": [
                "blower_low",
                "blower_mid",
                "blower_high"
            ],

            "Corrections": [
                "blower_corr_low",
                "blower_corr_mid",
                "blower_corr_high"
            ],

            "Other": [
                "blower_off_time",
                "blower_cleaning"
            ]
        },

        "Cleaning": {

            "Standard cleaning": [
                "cleaning_interval",
                "cleaning_time"
            ],

            "Compressor cleaning": [
                "comp_clean_interval",
                "comp_clean_time",
                "comp_clean_wait"
            ],

            "Compressor blower": [
                "comp_clean_blower"
            ]
        },

        "Timers": {

            "Controller time": [
                "time_minutes"
            ],

            "Heating timers": [
                "timer_heating_period",
                "timer_heating_start_1",
                "timer_heating_start_2",
                "timer_heating_start_3",
                "timer_heating_start_4"
            ],

            "Hot water timers": [
                "timer_hotwater_period",
                "timer_hotwater_start_1",
                "timer_hotwater_start_2",
                "timer_hotwater_start_3"
            ]
        },

        "System": {

            "Controller": [
                "alarm",
                "autocalculation"
            ],

            "Configuration": [
                "language"
            ],

            "Information": [
                "model",
                "version"
            ]
        },

        "Other": {

            "Ignition": [
                "ignition_count",
                "ignition_time"
            ],

            "Electrical": [
                "el_time",
                "el_time_perm"
            ],

            "Magazine": [
                "magazine_content"
            ]
        }
    };


    const used = new Set();
    let html = "";


    function parameterAvailable(key) {

        return (
            (
                liveData[key] !== null &&
                liveData[key] !== undefined
            ) ||
            editableControllerSettings.has(key)
        );
    }


    function renderParameter(key) {

        const editable =
            editableControllerSettings.get(key);

        const currentValue =
            liveData[key] !== null &&
            liveData[key] !== undefined
                ? liveData[key]
                : editable?.value;


        if (editable) {

            const inputItem = {
                ...editable,
                value: currentValue
            };

            return `
                <div class="parameter controller-collapsible">

                    <button
                        type="button"
                        class="controller-parameter-summary"
                        onclick="toggleControllerParameter('${key}')"
                    >
                        <span class="parameter-name">
                            ${esc(niceName(key))}
                        </span>

                        <strong>
                            ${esc(number(currentValue, key === "version" ? 2 : null))}
                        </strong>

                        <span class="parameter-unit">
                            ${esc(unitFor(key))}
                        </span>

                        <span
                            class="controller-expand-icon"
                            id="controller-expand-${key}"
                        >
                            ›
                        </span>
                    </button>

                    <div
                        id="controller-editor-${key}"
                        class="controller-parameter-editor"
                        hidden
                    >
                        ${controllerInput(inputItem)}

                        <button
                            id="controller-save-${key}"
                            class="btn controller-setting-save"
                            type="button"
                            onclick="saveControllerSetting('${key}')"
                        >
                            Save
                        </button>

                        <div
                            id="controller-info-${key}"
                            class="controller-setting-info"
                        ></div>
                    </div>

                </div>
            `;
        }


        return `
            <div class="parameter controller-readonly-row">

                <span class="parameter-name">
                    ${esc(niceName(key))}
                </span>

                <strong>
                    ${esc(number(currentValue, key === "version" ? 2 : null))}
                </strong>

                <span class="parameter-unit">
                    ${esc(unitFor(key))}
                </span>

            </div>
        `;
    }


    Object.entries(groups).forEach(
        ([groupName, columns]) => {

            const renderedColumns = [];

            Object.entries(columns).forEach(
                ([columnName, keys]) => {

                    const available =
                        keys.filter(parameterAvailable);

                    if (!available.length)
                        return;

                    available.forEach(
                        key => used.add(key)
                    );

                    renderedColumns.push(`
                        <div class="controller-parameter-column">

                            <div class="controller-parameter-column-title">
                                ${esc(columnName)}
                            </div>

                            <div class="controller-parameter-column-body">
                                ${available.map(renderParameter).join("")}
                            </div>

                        </div>
                    `);
                }
            );


            if (!renderedColumns.length)
                return;


            html += `
                <div class="live-parameter-group">

                    <div class="live-parameter-group-title">
                        ${esc(groupName)}
                    </div>

                    <div class="controller-parameter-columns">
                        ${renderedColumns.join("")}
                    </div>

                </div>
            `;
        }
    );


    const allKeys = new Set([
        ...Object.keys(liveData),
        ...editableControllerSettings.keys()
    ]);


    const ungrouped = [...allKeys]
        .filter(key =>
            !used.has(key) &&
            parameterAvailable(key)
        )
        .sort();


    if (ungrouped.length) {

        html += `
            <div class="live-parameter-group">

                <div class="live-parameter-group-title">
                    Other parameters
                </div>

                <div class="controller-parameter-columns">

                    <div class="controller-parameter-column">

                        <div class="controller-parameter-column-body">
                            ${ungrouped.map(renderParameter).join("")}
                        </div>

                    </div>

                </div>

            </div>
        `;
    }


    // Preserve existing controller editors during live refresh.
    const existingEditors = new Map();

    container.querySelectorAll(
        ".controller-parameter-editor"
    ).forEach(editor => {
        existingEditors.set(editor.id, editor);
    });

    const activeEditor = document.activeElement?.closest(
        ".controller-parameter-editor"
    );

    const activeInputId = activeEditor
        ? document.activeElement.id
        : null;

    const template = document.createElement("template");

    template.innerHTML =
        html ||
        `<div style="color:var(--muted);">
            No controller parameters available
        </div>`;

    template.content.querySelectorAll(
        ".controller-parameter-editor"
    ).forEach(newEditor => {
        const existing = existingEditors.get(newEditor.id);

        if (!existing)
            return;

        newEditor.replaceWith(existing);

        if (!existing.hidden) {
            const icon = template.content.getElementById(
                existing.id.replace(
                    "controller-editor-",
                    "controller-expand-"
                )
            );

            if (icon)
                icon.textContent = "⌄";
        }
    });

    container.replaceChildren(template.content);

    if (activeInputId) {
        const input = document.getElementById(activeInputId);

        if (input && document.activeElement !== input)
            input.focus({preventScroll:true});
    }
}


let lastLoggedAlarm = null;
let lastLoggedErrors = {};

async function writeFrontendLog(type, event, details = "") {

    try {

        const params = new URLSearchParams();

        params.set("type", type);
        params.set("event", event);

        if (details)
            params.set("details", details);

        await fetch(
            "/api/v1/log?" + params.toString(),
            {
                method:"POST",
                cache:"no-store"
            }
        );

    } catch(error) {

        console.error(
            "Could not write activity log:",
            error
        );
    }
}


function renderEvents(data) {

    /*
     * Events are now part of the permanent Log.
     *
     * IMPORTANT:
     * renderEvents() runs with every live update.
     * Therefore we only write when an error/alarm changes.
     */

    const errors =
        data.errors &&
        Object.keys(data.errors).length
            ? data.errors
            : {};

    const currentErrors = {};

    Object.entries(errors).forEach(
        ([key, value]) => {

            const text =
                `${niceName(key)}: ${value}`;

            currentErrors[key] = String(value);

            if (
                lastLoggedErrors[key] !==
                currentErrors[key]
            ) {

                writeFrontendLog(
                    "ERROR",
                    niceName(key),
                    String(value)
                );
            }
        }
    );


    // Errors that disappeared
    Object.keys(lastLoggedErrors).forEach(
        key => {

            if (
                !Object.prototype.hasOwnProperty.call(
                    currentErrors,
                    key
                )
            ) {

                writeFrontendLog(
                    "ERROR",
                    niceName(key),
                    "Error cleared"
                );
            }
        }
    );


    lastLoggedErrors =
        currentErrors;


    // --------------------------------------------------------
    // ALARM
    // --------------------------------------------------------

    const alarm =
        findVærdi(
            liveData,
            ["alarm"]
        );

    const alarmText =
        alarm !== null
            ? String(alarm).trim()
            : "";

    const alarmActive =
        alarmText !== "" &&
        alarmText !== "0" &&
        alarmText.toLowerCase() !== "ok" &&
        alarmText.toLowerCase() !== "none" &&
        alarmText.toLowerCase() !== "normal";


    const currentAlarm =
        alarmActive
            ? alarmText
            : null;


    if (lastLoggedAlarm === null) {

        // Initial state: don't create a false
        // "alarm cleared" entry.

        if (currentAlarm) {

            writeFrontendLog(
                "ALARM",
                "Alarm",
                currentAlarm
            );
        }

    } else if (
        currentAlarm !==
        lastLoggedAlarm
    ) {

        if (currentAlarm) {

            writeFrontendLog(
                "ALARM",
                "Alarm",
                currentAlarm
            );

        } else {

            writeFrontendLog(
                "ALARM",
                "Alarm cleared",
                lastLoggedAlarm
            );
        }
    }


    lastLoggedAlarm =
        currentAlarm;
}


async function loadStatus() {

    try {

        const status = await api("/status");

        const apiStatus =
            document.getElementById("apiConnectionStatus");

        const systemStatus =
            document.getElementById("systemStatus");

        if (apiStatus) {
            apiStatus.textContent = "Active";
            apiStatus.style.color = "var(--green)";
        }

        if (systemStatus) {
            systemStatus.textContent =
                `${status.parameter_count} live parameters • ${Number(status.history_rows).toLocaleString()} history rows`;
        }
        return status;

    } catch(error) {

        const apiStatus =
            document.getElementById("apiConnectionStatus");

        const systemStatus =
            document.getElementById("systemStatus");

        if (apiStatus) {
            apiStatus.textContent = "Offline";
            apiStatus.style.color = "var(--red)";
        }

        if (systemStatus) {
            systemStatus.textContent =
                "API unavailable";
        }
    }
}

