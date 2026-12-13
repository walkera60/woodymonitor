let weatherCompensationSettings = null;


// Configuration status is independent of which function currently controls heat.
function burnerWeatherConfiguredEnabled() {
    return !!(weatherCompensationSettings?.enabled ??
        advancedTimerSettings?.decision?.weather_configured_enabled ??
        advancedTimerSettings?.decision?.weather_enabled);
}


function burnerWeatherPresentation() {
    const settings = advancedTimerSettings;
    const decision = settings?.decision || {};
    const enabled = !!settings?.enabled && !settings?.test_mode && !settings?.configuration_error;
    const directAuto = settings?.auto_timer_enabled && settings?.auto_timer_mode === "live";
    // While the engine catches up, the weather API can already have a fresh
    // selection. This is display data only; it never authorizes burner commands.
    const fallback = decision.evaluation_pending ? weatherCompensationSettings : null;
    const age = Date.now() - Date.parse(fallback?.generated_at);
    const fresh = Number.isFinite(age) && age >= -5000 && age <= 30000;
    const summerStop = enabled && !directAuto && (fresh
        ? !!fallback.summer_stop_active : !!decision.summer_stop_active);
    const active = enabled && burnerWeatherConfiguredEnabled() && !directAuto && !summerStop && (fresh
        ? fallback.enabled && fallback.available === true && !fallback.preview_mode
        : decision.weather_enabled && !decision.weather_preview &&
            (decision.weather_available === true || decision.using_last_valid_curve) &&
            ["weather", "weather-last-valid", "weather-finished-period-lock"].includes(decision.source));
    const curve = Number(fresh ? fallback.active_curve : decision.weather_curve);
    const fullDay = !!active && curve >= 1 && curve <= 6 && (curve === 6 || (fresh ? fallback.full_day : decision.weather_full_day));
    const extension = fresh
        ? Math.max(Number(fallback.active_before_minutes) || 0, Number(fallback.active_after_minutes) || 0)
        : Number(decision.weather_extension_minutes) || 0;
    return {active: !!active && curve >= 1 && curve <= 6, curve, fullDay, extension, summerStop};
}


function updateWeatherCompensationBadge() {
    const timerBadge = document.getElementById("advancedTimerBurnerBadge");
    const weatherBadge = document.getElementById("weatherCompensationBurnerBadge");
    const summerBadge = document.getElementById("summerStopBurnerBadge");
    if (!timerBadge || !weatherBadge || !summerBadge) return;

    const settings = advancedTimerSettings;
    const enabled = !!settings?.enabled;
    const weatherEnabled = burnerWeatherConfiguredEnabled();
    const weather = burnerWeatherPresentation();
    const weatherLive = weather.active;
    const selected = settings?.plans?.find(plan => plan.id === settings.selected_plan_id);
    const planName = settings?.auto_timer_enabled
        ? settings.active_plan_name
        : selected?.name;

    timerBadge.style.display = "block";
    timerBadge.hidden = false;
    weatherBadge.style.display = "block";
    timerBadge.textContent = "Advanced Timer: " + (enabled ? "Active" : "Inactive");
    const extensionLabel = weatherLive && weather.extension > 0 ? ` · +${weather.extension} min` : "";
    weatherBadge.textContent = "Weather Compensation: " + (weatherEnabled ? "Active" : "Inactive") +
        (weatherLive && !weather.fullDay ? ` · Curve ${weather.curve}${extensionLabel}` : "");
    timerBadge.dataset.operating = enabled ? "on" : "off";
    weatherBadge.dataset.operating = weatherEnabled ? "on" : "off";
    timerBadge.title = timerBadge.textContent + " · " + (planName || "No plan selected");
    weatherBadge.title = weatherBadge.textContent;
    summerBadge.style.display = weather.summerStop ? "block" : "none";

    updateBurnerNextSchedule();
}



function weatherCurveLabel(number) {

    const value = Number(number);

    if (value === 6)
        return "Non-Stop";

    if (
        Number.isFinite(value) &&
        value > 0
    ) {
        return `Curve ${value}`;
    }

    return "No extension";
}


function weatherFormatTemperature(value) {

    const number =
        Number(value);

    if (!Number.isFinite(number))
        return "--";

    return number.toFixed(1);
}


function weatherCurveEffectText(curve) {

    if (curve.full_day)
        return "24h continuous operation";

    const before =
        Number(
            curve.before_minutes ??
            curve.extension_minutes
        ) || 0;

    const after =
        Number(
            curve.after_minutes ??
            curve.extension_minutes
        ) || 0;

    if (!before && !after)
        return "Timer only";

    if (before && after) {

        return (
            `Timer + ${before} min before` +
            ` / ${after} min after`
        );
    }

    if (before)
        return `Timer + ${before} min before`;

    return `Timer + ${after} min after`;
}


function updateWeatherCurveSchedule(index) {

    const output =
        document.getElementById(
            `weatherCurveSchedule${index}`
        );

    if (!output)
        return;

    if (index === 5) {

        output.textContent =
            "24h continuous operation";

        return;
    }

    const before =
        Number(
            document.getElementById(
                `weatherCurveBefore${index}`
            )?.value
        ) || 0;

    const after =
        Number(
            document.getElementById(
                `weatherCurveAfter${index}`
            )?.value
        ) || 0;

    if (!before && !after) {

        output.textContent =
            "Timer only";

        return;
    }

    if (before && after) {

        output.textContent =
            `Timer + ${before} min before` +
            ` / ${after} min after`;

        return;
    }

    output.textContent =
        before
            ? `Timer + ${before} min before`
            : `Timer + ${after} min after`;
}


function renderWeatherCurveExplanation(data) {
    const el = document.getElementById("woody-curve-explanation-v1");

    if (!el || !data) return;

    if (!data.enabled) {
        el.textContent = "Weather Compensation is off.";
        return;
    }

    if (!data.available) {
        el.textContent = "Outdoor temperature is unavailable.";
        return;
    }

    const curves = data.settings?.curves || [];
    const active = Number(data.active_curve);
    const temp = Number(data.weather_temperature);

    const fmt = n => {
        const value = Number(n);
        return Number.isFinite(value)
            ? value.toFixed(1)
            : "–";
    };

    const lines = [
        "Current outdoor temperature: " +
            fmt(data.current_outside_temp) + " °C",
        "6-hour average: " +
            fmt(data.average_outside_temp) + " °C",
        "Weighted temperature: " + fmt(temp) + " °C",
        "History coverage: " + fmt(data.history_coverage_minutes) + " min of 360 min"
    ];

    if (data.summer_stop_active) {
        lines.push("Summer Stop is active.");
    } else if (active > 0 && curves[active - 1]) {
        const curve = curves[active - 1];

        lines.push(
            "Current curve: " +
            (curve.full_day ? "Non-Stop" : "Curve " + active)
        );
    }

    lines.push(
        "Curve change: The temperature must remain beyond the " +
        "curve boundary for 10 minutes."
    );

    lines.push(
        "Immediate change at least 1.0 °C " +
        "beyond the relevant curve boundary."
    );

    lines.push(
        "No temperature hysteresis between heating curves."
    );

    const pending = Number(data.pending_curve);
    const seconds = data.seconds_until_curve_change;

    if (
        !data.summer_stop_active &&
        Number.isInteger(pending) &&
        pending > 0 &&
        seconds !== null &&
        seconds !== undefined &&
        Number.isFinite(Number(seconds))
    ) {
        const minutes = Math.max(
            1,
            Math.ceil(Number(seconds) / 60)
        );

        lines.push(
            "Change to curve " + pending +
            " in " + minutes + " min"
        );
    }

    el.textContent = lines.join("\n");
}

function renderWeatherCompensationSettings() {

    const data =
        weatherCompensationSettings;

    if (!data)
        return;

    renderWeatherCurveExplanation(data);

    const master =
        document.getElementById(
            "weatherCompensationMaster"
        );

    if (master)
        master.checked =
            !!data.enabled;

    const weatherState =
        document.getElementById(
            "weatherCompensationState"
        );

    if (weatherState) {

        weatherState.textContent =
            data.enabled
                ? "ON"
                : "OFF";

        weatherState.className =
            "advanced-timer-state " +
            (
                data.enabled
                    ? "on"
                    : "off"
            );
    }

    const summary =
        document.getElementById(
            "weatherCompensationSummary"
        );

    if (summary) {

        if (!data.available) {

            summary.textContent =
                "Outdoor temperature unavailable · Timer only";

        } else {

            const summerStop =
                !!data.summer_stop_active;

            const curve =
                summerStop
                    ? "SUMMER STOP"
                    : (
                        data.active_curve
                            ? weatherCurveLabel(
                                data.active_curve
                            )
                            : "No extension"
                    );

            const before =
                Number(
                    data.active_before_minutes
                ) || 0;

            const after =
                Number(
                    data.active_after_minutes
                ) || 0;

            let extension =
                summerStop
                    ? "Burner stopped · Timer start blocked"
                    : "Timer only";

            if (
                !summerStop &&
                data.full_day
            ) {

                extension =
                    "24h operation";

            } else if (before || after) {

                extension =
                    `+${before} min before / ` +
                    `+${after} min after`;
            }

            const mode =
                data.preview_mode
                    ? "PREVIEW"
                    : "LIVE";

            summary.textContent =
                `Current ${weatherFormatTemperature(
                    data.current_outside_temp
                )} °C · ` +
                `6h average ${weatherFormatTemperature(
                    data.average_outside_temp
                )} °C · ` +
                `Weather temperature ${weatherFormatTemperature(
                    data.weather_temperature
                )} °C · ` +
                `${curve} · ${extension} · ${mode}`;
        }
    }

    const rows =
        document.getElementById(
            "weatherCurveRows"
        );

    const curves =
        data.settings?.curves;

    if (
        !rows ||
        !Array.isArray(curves)
    )
        return;

    const summerStopTemp =
        Number(
            data.settings?.summer_stop_temp ??
            data.summer_stop_temp ??
            18
        );

    const summerStopActive =
        !!data.summer_stop_active;

    const summerStopRow = `
        <tr class="${
            summerStopActive
                ? "weather-curve-active"
                : ""
        }">
            <td>
                <strong>Summer stop</strong>
            </td>

            <td>
                &gt;

                <input
                    id="weatherSummerStopTemp"
                    type="number"
                    step="0.5"
                    value="${summerStopTemp}"
                    oninput="updateWeatherTemperatureRanges()"
                >

                °C
            </td>

            <td>—</td>

            <td>—</td>

            <td>
                ${
                    summerStopActive
                        ? "<strong>ACTIVE · Burner stopped</strong>"
                        : "Stop burner and block Timer start"
                }
            </td>
        </tr>
    `;

    rows.innerHTML =
        summerStopRow +
        curves.map(
            (curve, index) => {

                const number =
                    index + 1;

                const effectiveLowerTemp =
                    number === 5 && curves.length === 6
                        ? curves[5].to_temp
                        : curve.to_temp;

                const active =
                    data.active_curve === number
                        ? " weather-curve-active"
                        : "";

                const beforeValue =
                    Number(
                        curve.before_minutes ??
                        curve.extension_minutes
                    ) || 0;

                const afterValue =
                    Number(
                        curve.after_minutes ??
                        curve.extension_minutes
                    ) || 0;

                const beforeInput =
                    curve.full_day
                        ? `
                            <strong>24 h</strong>
                        `
                        : `
                            <input
                                id="weatherCurveBefore${number}"
                                type="number"
                                min="0"
                                max="720"
                                step="5"
                                value="${beforeValue}"
                                oninput="updateWeatherCurveSchedule(${number})"
                            >
                            min
                        `;

                const afterInput =
                    curve.full_day
                        ? `
                            <strong>24 h</strong>
                        `
                        : `
                            <input
                                id="weatherCurveAfter${number}"
                                type="number"
                                min="0"
                                max="720"
                                step="5"
                                value="${afterValue}"
                                oninput="updateWeatherCurveSchedule(${number})"
                            >
                            min
                        `;

                return `
                    <tr class="${active}">

                        <td>
                            ${weatherCurveLabel(number)}
                        </td>

                        <td class="weather-temperature-range">
                            ${
                                curve.full_day
                                    ? `
                                        ≤

                                        <input
                                            id="weatherCurveTemp${number}"
                                            type="number"
                                            step="0.5"
                                            value="${curve.to_temp}"
                                            oninput="updateWeatherTemperatureRanges()"
                                        >

                                        °C
                                    `
                                    : `
                                        <span class="weather-range-lower">
                                            &gt;

                                            <input
                                                id="weatherCurveTemp${number}"
                                                class="weather-range-input"
                                                type="number"
                                                step="0.5"
                                                value="${effectiveLowerTemp}"
                                                 ${number === 5 ? 'readonly aria-readonly="true" aria-label="Curve 5 temperature (follows Non-stop)"' : ""}
                                                oninput="updateWeatherTemperatureRanges()"
                                                title="${number === 5 ? 'Read-only: follows Non-stop Temperature' : 'Lower temperature threshold for this curve'}"
                                            >

                                            °C
                                        </span>

                                        <span class="weather-range-separator">
                                            to
                                        </span>

                                        <span
                                            id="weatherCurveUpper${number}"
                                            class="weather-range-upper">
                                            ≤ ${
                                                number === 1
                                                    ? summerStopTemp
                                                    : curves[index - 1].to_temp
                                            } °C
                                        </span>
                                    `
                            }
                        </td>

                        <td>
                            ${beforeInput}
                        </td>

                        <td>
                            ${afterInput}
                        </td>

                        <td
                            id="weatherCurveSchedule${number}"
                            class="weather-curve-schedule">

                            ${weatherCurveEffectText(curve)}

                        </td>

                    </tr>
                `;
            }
        ).join("");
}


function updateWeatherTemperatureRanges() {

    const summerInput =
        document.getElementById(
            "weatherSummerStopTemp"
        );

    if (!summerInput)
        return;

    const summer =
        Number(summerInput.value);

    const temperatures = [];

    for (let i = 1; i <= 6; i++) {

        const input =
            document.getElementById(
                `weatherCurveTemp${i}`
            );

        if (!input)
            return;

        temperatures.push(
            Number(input.value)
        );
    }

    // Mirror the raw value immediately, including an empty input while editing.
    document.getElementById("weatherCurveTemp5").value =
        document.getElementById("weatherCurveTemp6").value;
    temperatures[4] = temperatures[5];

    for (let i = 1; i <= 5; i++) {

        const upper =
            document.getElementById(
                `weatherCurveUpper${i}`
            );

        if (upper) {

            const upperValue =
                i === 1
                    ? summer
                    : temperatures[i - 2];

            upper.textContent =
                `≤ ${weatherFormatThreshold(
                    upperValue
                )} °C`;
        }
    }
}


function weatherFormatThreshold(value) {

    const number =
        Number(value);

    if (!Number.isFinite(number))
        return "—";

    return number.toLocaleString(
        undefined,
        {
            minimumFractionDigits:
                Number.isInteger(number)
                    ? 0
                    : 1,

            maximumFractionDigits: 2
        }
    );
}


function applyWeatherNonStopLabel() {

    const rows =
        document.querySelectorAll(
            "#weatherCurveRows tr"
        );

    if (rows.length < 7)
        return;

    const firstCell =
        rows[6].querySelector("td");

    if (!firstCell)
        return;

    /*
     * Only change the visible label.
     * API/internal active_curve remains numeric value 6.
     */
    firstCell.childNodes.forEach(node => {

        if (
            node.nodeType === Node.TEXT_NODE &&
            node.textContent.includes("Curve 6")
        ) {
            node.textContent =
                node.textContent.replace(
                    "Curve 6",
                    "Non-Stop"
                );
        }
    });

    if (
        firstCell.textContent
            .trim()
            .startsWith("Curve 6")
    ) {
        firstCell.innerHTML =
            firstCell.innerHTML.replace(
                "Curve 6",
                "Non-Stop"
            );
    }
}


async function loadWeatherCompensationStatus() {

    try {

        const response =
            await fetch(
                API +
                "/settings/weather-compensation",
                {
                    cache: "no-store"
                }
            );

        if (!response.ok)
            throw new Error(
                "Could not load Weather Compensation"
            );

        weatherCompensationSettings =
            await response.json();

        /*
         * Do not rebuild the Weather Compensation form
         * while the user is editing a field.
         */
        const weatherFormEditing =
            document.activeElement &&
            document.activeElement.matches(
                ".weather-curve-table input, " +
                ".weather-curve-table select, " +
                "#weatherSummerStopTemp"
            );

        if (!weatherFormEditing) {
            renderWeatherCompensationSettings();
            applyWeatherNonStopLabel();
            bindWeatherCompensationControls();
        }

        updateWeatherCompensationBadge();

        if (advancedTimerSettings)
            renderAdvancedTimer();

    } catch (error) {

        console.error(
            "Weather Compensation load failed:",
            error
        );
    }
}


async function toggleWeatherCompensation(event) {

    const enabled =
        event.target.checked;

    const message =
        enabled
            ? (
                "Enable Weather Compensation? " +
                "It will remain in Preview Mode until live control is enabled."
            )
            : "Disable Weather Compensation?";

    if (!confirm(message)) {

        event.target.checked =
            !enabled;

        return;
    }

    try {

        const response =
            await fetch(
                API +
                "/settings/weather-compensation/enabled?enabled=" +
                encodeURIComponent(enabled),
                {
                    method: "POST"
                }
            );

        if (!response.ok)
            throw new Error(
                await response.text()
            );

        await loadWeatherCompensationStatus();
        await loadAdvancedTimerSettings();

    } catch (error) {

        event.target.checked =
            !enabled;

        alert(
            "Weather Compensation could not be changed."
        );
    }
}


async function saveWeatherCurves() {

    updateWeatherTemperatureRanges();

    const params =
        new URLSearchParams();

    const summerStop =
        document.getElementById(
            "weatherSummerStopTemp"
        );

    if (!summerStop)
        return;

    params.set(
        "summer_stop_temp",
        summerStop.value
    );

    for (let i = 1; i <= 6; i++) {

        const temp =
            document.getElementById(
                `weatherCurveTemp${i}`
            );

        if (!temp)
            return;

        const thresholdToSave =
            i === 5
                ? document.getElementById("weatherCurveTemp6").value
                : temp.value;

        params.set(
            `curve${i}_to`,
            thresholdToSave
        );

        if (i < 6) {

            const before =
                document.getElementById(
                    `weatherCurveBefore${i}`
                );

            const after =
                document.getElementById(
                    `weatherCurveAfter${i}`
                );

            if (!before || !after)
                return;

            params.set(
                `curve${i}_before`,
                before.value
            );

            params.set(
                `curve${i}_after`,
                after.value
            );
        }
    }

    try {

        const response =
            await fetch(
                API +
                "/settings/weather-compensation/config?" +
                params.toString(),
                {
                    method: "POST"
                }
            );

        if (!response.ok)
            throw new Error(
                await response.text()
            );

        weatherCompensationSettings =
            await response.json();

        renderWeatherCompensationSettings();

        applyWeatherNonStopLabel();

        updateWeatherCompensationBadge();

        /*
         * Reload the combined Timer + Weather decision immediately.
         * The burner-card badge and next schedule therefore reflect
         * the newly saved weather curves without requiring F5.
         */
        await loadAdvancedTimerSettings();

        updateAdvancedTimerBadge();
        updateBurnerNextSchedule();

    } catch (error) {

        alert(
            "Weather Compensation curves could not be saved."
        );

        console.error(error);
    }
}


function bindWeatherCompensationControls() {

    const master =
        document.getElementById(
            "weatherCompensationMaster"
        );

    if (
        master &&
        !master.dataset.bound
    ) {

        master.dataset.bound = "1";

        master.addEventListener(
            "change",
            toggleWeatherCompensation
        );
    }

    const save =
        document.getElementById(
            "saveWeatherCurves"
        );

    if (
        save &&
        !save.dataset.bound
    ) {

        save.dataset.bound = "1";

        save.addEventListener(
            "click",
            saveWeatherCurves
        );
    }
}




