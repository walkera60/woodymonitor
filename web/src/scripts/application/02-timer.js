let advancedTimerSettings = null;
let timerPlanViewId = null;
let timerPlansBusy = false;
let advancedTimerInitialDaySelected = false;
let timerHeatProtectionDirty = false;

const ADVANCED_TIMER_DAYS = [
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday"
];

const ADVANCED_TIMER_DAY_NAMES = {
    monday: "Monday",
    tuesday: "Tuesday",
    wednesday: "Wednesday",
    thursday: "Thursday",
    friday: "Friday",
    saturday: "Saturday",
    sunday: "Sunday"
};

let advancedTimerMobileDay = "monday";



function timerPlanView() {
    if (timerPlanViewId === "auto") return advancedTimerSettings?.auto_schedule || advancedTimerSettings?.schedule;
    return advancedTimerSettings?.plans?.find(plan => plan.id === timerPlanViewId)?.schedule ||
        Object.fromEntries(ADVANCED_TIMER_DAYS.map(day => [day, Array(24).fill(false)]));
}

async function timerPlanRequest(path, method="POST") {
    if (timerPlansBusy) return null;
    timerPlansBusy = true;
    renderAdvancedTimer();
    try {
        const response = await fetch(API + "/settings/advanced-timer" + path, {method});
        const data = await response.json();
        if (!response.ok) throw Error(data.detail || "The schedule could not be saved");
        advancedTimerSettings = data;
        return data;
    } catch (error) {
        alert(error.message);
        return null;
    } finally {
        timerPlansBusy = false;
        renderAdvancedTimer();
    }
}

function syncTimerPlans() {
    const settings = advancedTimerSettings;
    const select = document.getElementById("timerPlanSelect");
    if (!select || !settings) return;
    const plans = settings.plans || [];
    if (timerPlanViewId !== "auto" && !plans.some(plan => plan.id === timerPlanViewId)) {
        timerPlanViewId = settings.auto_timer_enabled ? "auto" : settings.selected_plan_id || plans[0]?.id || "auto";
    }
    const signature = JSON.stringify(plans.map(plan => [plan.id, plan.name]));
    if (select.dataset.signature !== signature) {
        select.replaceChildren(...plans.map(plan => new Option(plan.name, plan.id)), new Option("Auto Timer — automatic schedule", "auto"));
        select.dataset.signature = signature;
    }
    select.value = timerPlanViewId;
    select.disabled = timerPlansBusy;
    const plan = plans.find(item => item.id === timerPlanViewId);
    const activeManual = settings.enabled && !settings.auto_timer_enabled && settings.selected_plan_id === timerPlanViewId;
    for (const [id, disabled] of [
        ["timerPlanCreate", plans.length >= 5],
        ["timerPlanRename", !plan],
        ["timerPlanDelete", !plan || activeManual],
        ["timerPlanActivate", !plan || activeManual]
    ]) document.getElementById(id).disabled = timerPlansBusy || disabled;
    document.getElementById("timerPlanDelete").title = activeManual
        ? "Select another active plan or turn Advanced Timer off before deleting this plan." : "Delete the displayed plan";
    document.getElementById("timerPlanActive").textContent = settings.enabled
        ? "Current control: " + settings.active_plan_name + (settings.test_mode ? " (Test Mode)" : "")
        : "Advanced Timer is off";
    document.getElementById("timerPlanDescription").textContent = timerPlanViewId === "auto"
        ? "Auto Timer has its own schedule. Time history updates it automatically. Current heat call follows the live heat demand."
        : "Hours are saved automatically in “" + (plan?.name || "") + "”. Viewing a plan does not activate it. " + plans.length + "/5 saved plans.";
    const status = settings.command_status;
    const statusElement = document.getElementById("burnerCommandStatus");
    const review = document.getElementById("burnerCommandReview");
    statusElement.hidden = !status?.blocked;
    statusElement.textContent = status?.reason || "";
    review.hidden = !status?.blocked;
    review.disabled = !status?.can_review;
    if (select.dataset.bound) return;
    select.dataset.bound = "1";
    select.addEventListener("change", () => { timerPlanViewId = select.value; renderAdvancedTimer(); });
    document.getElementById("timerPlanCreate").addEventListener("click", async () => {
        const name = prompt("Name for the new plan (copies the displayed plan):");
        if (!name?.trim()) return;
        const data = await timerPlanRequest("/plans?" + new URLSearchParams({name:name.trim(), copy_from:timerPlanViewId}));
        if (data) { timerPlanViewId = data.plans.find(plan => plan.name === name.trim())?.id || timerPlanViewId; renderAdvancedTimer(); }
    });
    document.getElementById("timerPlanRename").addEventListener("click", async () => {
        const current = advancedTimerSettings.plans.find(plan => plan.id === timerPlanViewId);
        const name = prompt("New plan name:", current?.name || "");
        if (name?.trim()) await timerPlanRequest("/plans/" + encodeURIComponent(timerPlanViewId) + "/name?" + new URLSearchParams({name:name.trim()}));
    });
    document.getElementById("timerPlanDelete").addEventListener("click", async () => {
        const current = advancedTimerSettings.plans.find(plan => plan.id === timerPlanViewId);
        if (!confirm("Delete the plan “" + current.name + "”?")) return;
        if (await timerPlanRequest("/plans/" + encodeURIComponent(timerPlanViewId), "DELETE")) { timerPlanViewId = null; renderAdvancedTimer(); }
    });
    document.getElementById("timerPlanActivate").addEventListener("click", async () => {
        const current = advancedTimerSettings.plans.find(plan => plan.id === timerPlanViewId);
        if (!confirm("Use the plan “" + current.name + "”? Advanced Timer will be enabled and Heat Call Auto will be turned off. Weather Compensation still applies.")) return;
        await timerPlanRequest("/plans/" + encodeURIComponent(timerPlanViewId) + "/select");
    });
    review.addEventListener("click", async () => {
        if (!confirm("Review the uncertain command using the current burner state? Automatic control may then send a new command according to the current schedule.")) return;
        try {
            const response = await fetch(API + "/controller/command-status/review", {method:"POST"});
            const data = await response.json();
            if (!response.ok) throw Error(data.detail || "Command status could not be reviewed");
            await loadAdvancedTimerSettings();
        } catch (error) { alert(error.message); }
    });
}

function ensureAdvancedTimerCard() {

    if (document.getElementById("advancedTimerCard"))
        return;

    const titles =
        Array.from(
            document.querySelectorAll(".card-title")
        );

    const controllerTitle =
        titles.find(
            element =>
                element.textContent
                    .trim()
                    .toLowerCase() ===
                "controller parameters"
        );

    if (!controllerTitle)
        return;

    const controllerCard =
        controllerTitle.closest(".card");

    if (!controllerCard)
        return;

    const card =
        document.createElement("div");

    card.id = "advancedTimerCard";
    card.className =
        "card advanced-timer-card";

    card.innerHTML = `
        <div class="card-header">
            <div>
                <div class="card-title">
                    Advanced Timer
                </div>
                <div class="card-subtitle">
                    Weekly burner schedule with hourly ON/OFF control
                </div>
            </div>
        </div>

        <div
            style="
                margin: 0 0 16px 0;
                padding: 12px;
                border: 1px solid rgba(255,255,255,0.12);
                border-radius: 8px;
            ">

            <label class="advanced-timer-master">
                <input
                    id="advancedTimerTestMode"
                    type="checkbox"
                >
                <span class="advanced-timer-master-label">
                    Test Mode
                </span>
            </label>

            <div
                id="advancedTimerTestModeStatus"
                style="
                    margin-top: 6px;
                    font-size: 0.82rem;
                    opacity: 0.75;
                ">
                No automatic burner commands will be sent
            </div>

            <div
                id="advancedTimerDecisionStatus"
                style="
                    margin-top: 8px;
                    font-size: 0.88rem;
                    font-weight: 600;
                ">
                Timer: -- · Weather: -- · Final: --
            </div>

        </div>

        <div class="advanced-timer-top">

            <label class="advanced-timer-master">
                <input
                    id="advancedTimerMaster"
                    type="checkbox"
                >
                <span class="advanced-timer-master-label">
                    Advanced Timer
                </span>
            </label>

            <span
                id="advancedTimerState"
                class="advanced-timer-state off">
                OFF
            </span>

            <div
                id="advancedTimerCurrent"
                class="advanced-timer-current">
                --
            </div>

        </div>

        <div class="timer-plan-panel">
            <div class="timer-plan-toolbar">
                <label for="timerPlanSelect">View schedule</label>
                <select id="timerPlanSelect" aria-label="Saved plan or automatic schedule"></select>
                <button class="btn" type="button" id="timerPlanCreate" title="Up to five saved plans. The automatic schedule does not count towards this limit.">New plan</button>
                <button class="btn" type="button" id="timerPlanRename">Rename</button>
                <button class="btn" type="button" id="timerPlanDelete">Delete</button>
                <button class="btn" type="button" id="timerPlanActivate">Use this plan</button>
            </div>
            <div id="timerPlanActive" role="status"></div>
            <div id="timerPlanDescription" class="timer-heat-legend"></div>
            <div id="burnerCommandStatus" role="status" hidden></div>
            <button class="btn" type="button" id="burnerCommandReview" hidden>Review command status</button>
        </div>
        <div class="advanced-timer-actions">
            <button
                class="btn"
                type="button"
                id="advancedTimerAllOn">
                Set all ON
            </button>

            <button
                class="btn"
                type="button"
                id="advancedTimerAllOff">
                Set all OFF
            </button>
        </div>



        <div class="timer-heat-controls">
            <label class="timer-heat-option">
                <input type="checkbox" id="timerIndicatorToggle">
                <span>Indicator</span>
            </label>
            <label for="timerHeatMinutes">Heat demand over
                <input type="number" id="timerHeatMinutes" min="0" max="59" step="1" value="30">
                min/hour
            </label>
            <button type="button" class="btn" id="timerHeatMinutesSave">Save</button>
            <div class="timer-auto-mode" role="group" aria-label="Heat Call Auto mode">
                <label class="timer-heat-option"
                    title="Use time history and the selected threshold to set weekly fields">
                    <input type="checkbox" id="timerAutoHistoryMode">
                    <span>Time history</span>
                </label>
                <label class="timer-heat-option"
                    title="Follow the current heat call directly">
                    <input type="checkbox" id="timerAutoLiveMode">
                    <span>Current heat call</span>
                </label>
            </div>
            <button type="button" class="btn" id="timerAutoToggle">Heat Call Auto: OFF</button>
        </div>
        <details class="timer-heat-protection">
            <summary>Heat Call protection</summary>
            <div class="timer-heat-controls">
                <label><span>Stable signal</span><input id="timerHeatStableSeconds" type="number" min="0.08333333333333333" max="120" step="any" required><span>minutes</span></label>
                <label><span>Minimum running time</span><input id="timerHeatMinOnSeconds" type="number" min="0" max="120" step="any" required><span>minutes</span></label>
                <label><span>Minimum stopped time</span><input id="timerHeatMinOffSeconds" type="number" min="0" max="120" step="any" required><span>minutes</span></label>
                <button type="button" class="btn" id="timerHeatProtectionSave">Save protection</button>
            </div>
        </details>
        <div class="timer-heat-legend" id="timerAutoDescription"></div>
        <div class="timer-heat-legend" id="timerHeatControlStatus" role="status"></div>

        <div class="advanced-timer-mobile-day">
            <select id="advancedTimerDaySelect">
                ${ADVANCED_TIMER_DAYS.map(
                    day =>
                        `<option value="${day}">
                            ${ADVANCED_TIMER_DAY_NAMES[day]}
                        </option>`
                ).join("")}
            </select>
        </div>

        <div
            id="advancedTimerGrid"
            class="advanced-timer-table-wrap">
        </div>


        <div class="weather-curve-panel">

            <div class="weather-curve-header">

                <div>
                    <div class="card-title">
                        Weather Compensation
                    </div>

                    <div class="card-subtitle">
                        Controls Summer Stop and extends enabled timer periods based on outdoor temperature
                    </div>

                    <div
                        style="
                            display: flex;
                            align-items: center;
                            gap: 10px;
                            margin-top: 12px;
                        ">
                        <label
                            class="advanced-timer-master">
                            <input
                                id="weatherCompensationMaster"
                                type="checkbox"
                            >
                            <span>
                                Weather Compensation
                            </span>
                        </label>

                        <span
                            id="weatherCompensationState"
                            class="advanced-timer-state off">
                            OFF
                        </span>
                    </div>
                </div>

            </div>

            <div
                id="weatherCompensationSummary"
                class="weather-curve-summary">
                --
            </div>


<div id="woody-curve-explanation-v1"
     class="weather-curve-summary"
     style="white-space:pre-line;line-height:1.7;">
    Awaiting temperature data...
</div>
<div class="weather-curve-table-wrap">

                <table class="weather-curve-table">

                    <thead>
                        <tr>
                            <th>Curve</th>
                            <th>Active at</th>
                            <th>Before</th>
                            <th>After</th>
                            <th>Effect</th>
                        </tr>
                    </thead>

                    <tbody id="weatherCurveRows">
                    </tbody>

                </table>

            </div>

            <div class="weather-curve-actions">

                <button
                    id="saveWeatherCurves"
                    type="button"
                    class="btn">
                    Save curves
                </button>

                <span class="weather-curve-note">
                    Non-Stop: continuous 24h operation
                </span>

            </div>

        </div>
    `;

    controllerCard.parentNode.insertBefore(
        card,
        controllerCard
    );


    makeSettingsCardCollapsible(
        card,
        "woodyAdvancedTimerCollapsed"
    );

    document
        .getElementById("advancedTimerTestMode")
        .addEventListener(
            "change",
            toggleAdvancedTimerTestMode
        );

    document
        .getElementById("advancedTimerMaster")
        .addEventListener(
            "change",
            toggleAdvancedTimerMaster
        );

    document
        .getElementById("advancedTimerAllOn")
        .addEventListener(
            "click",
            () => resetAdvancedTimer("on")
        );

    document
        .getElementById("advancedTimerAllOff")
        .addEventListener(
            "click",
            () => resetAdvancedTimer("off")
        );

    bindTimerHeatControls();

    const daySelect =
        document.getElementById(
            "advancedTimerDaySelect"
        );

    daySelect.addEventListener(
        "change",
        () => {
            advancedTimerMobileDay =
                daySelect.value;

            renderAdvancedTimer();
        }
    );
}



function updateBurnerNextSchedule() {
    const output = document.getElementById("burnerNextSchedule");
    if (!output) return;
    const settings = advancedTimerSettings;
    const decision = settings?.decision || {};
    output.style.display = settings?.enabled || settings?.configuration_error ? "block" : "none";
    output.title = "";
    const weather = burnerWeatherPresentation();
    const internalNotice = /^Awaiting current engine evaluation$/i.test(decision.blocked_reason || "");
    const enginePending = decision.evaluation_pending || internalNotice;
    const notice = document.getElementById("burnerControlNotice");
    if (notice) {
        notice.textContent = settings?.configuration_error
            ? "Automatic control blocked: invalid configuration"
            : settings?.enabled && decision.blocked_reason && !internalNotice
                ? decision.blocked_reason + (decision.wait_seconds ? ` · ${decision.wait_seconds}s` : "")
                : "";
        notice.hidden = !notice.textContent;
        notice.title = notice.textContent;
    }
    if (weather.fullDay) {
        output.textContent = "Non-stop";
    } else if (!settings?.enabled || enginePending) {
        output.textContent = "";
    } else if (decision.next_transition) {
        const next = decision.next_transition;
        // The backend supplies the day/time in the configured controller timezone.
        const label = next.label.replace(/\s+\S+$/, "");
        output.textContent = `${next.on ? "Next Start" : "Next Stop"}: ${label}`;
        output.title = "Under the current schedule and weather curve · " + next.at;
    } else if (decision.source?.startsWith("auto-live")) {
        output.textContent = "Heat Call Auto · demand controlled";
    } else {
        const reason = decision.reason || "";
        // The weather badge owns curve names; the timer badge owns the plan.
        output.textContent = /^(Weather Compensation curve\s+\d+|Advanced Timer schedule|Summer Stop|Awaiting .*evaluation|Awaiting control decision)$/i.test(reason)
            ? "" : reason;
    }
    output.hidden = !output.textContent;
}


function updateAdvancedTimerBadge() {

    const badge =
        document.getElementById(
            "advancedTimerBurnerBadge"
        );

    if (!badge)
        return;

    badge.style.display =
        advancedTimerSettings?.enabled
            ? "inline-flex"
            : "none";

    updateWeatherCompensationBadge();
    updateBurnerNextSchedule();
}


function advancedTimerCurrentParts() {

    if (!advancedTimerSettings?.local_time)
        return null;

    const d =
        new Date(
            advancedTimerSettings.local_time
        );

    if (Number.isNaN(d.getTime()))
        return null;

    // Backend local_time already represents the configured
    // Woody Monitor timezone. Day/hour are also supplied
    // visually from this timestamp.
    const weekday =
        d.toLocaleDateString(
            "en-GB",
            {
                weekday: "long",
                timeZone:
                    advancedTimerSettings.timezone
            }
        ).toLowerCase();

    const hour =
        Number(
            new Intl.DateTimeFormat(
                "en-GB",
                {
                    hour: "2-digit",
                    hour12: false,
                    timeZone:
                        advancedTimerSettings.timezone
                }
            ).format(d)
        );

    return {
        day: weekday,
        hour: hour
    };
}


function weatherTimerMinuteCoverage() {

    const coverage = {};

    for (const day of ADVANCED_TIMER_DAYS) {

        coverage[day] =
            Array.from(
                {length: 24},
                () => Array(60).fill(false)
            );
    }

    if (advancedTimerSettings?.auto_timer_enabled && advancedTimerSettings.auto_timer_mode === "live")
        return coverage;

    const weatherActive =
        !!advancedTimerSettings?.enabled &&
        !!weatherCompensationSettings?.enabled &&
        !!weatherCompensationSettings?.available &&
        !!weatherCompensationSettings?.active_curve;

    if (!weatherActive)
        return coverage;

    const fullDay =
        !!weatherCompensationSettings?.full_day;

    if (fullDay) {

        for (const day of ADVANCED_TIMER_DAYS) {

            for (let hour = 0; hour < 24; hour++) {

                if (
                    !advancedTimerSettings
                        .schedule[day][hour]
                ) {
                    coverage[day][hour].fill(true);
                }
            }
        }

        return coverage;
    }

    const before =
        Math.max(
            0,
            Number(
                weatherCompensationSettings
                    ?.active_before_minutes
            ) || 0
        );

    const after =
        Math.max(
            0,
            Number(
                weatherCompensationSettings
                    ?.active_after_minutes
            ) || 0
        );

    if (!before && !after)
        return coverage;

    const totalWeekMinutes =
        7 * 24 * 60;

    const timerMinute = index => {

        index =
            (
                index % totalWeekMinutes +
                totalWeekMinutes
            ) % totalWeekMinutes;

        const dayIndex =
            Math.floor(
                index / (24 * 60)
            );

        const minuteOfDay =
            index % (24 * 60);

        const hour =
            Math.floor(
                minuteOfDay / 60
            );

        return !!advancedTimerSettings
            .schedule[
                ADVANCED_TIMER_DAYS[dayIndex]
            ][hour];
    };

    const markWeatherMinute = index => {

        index =
            (
                index % totalWeekMinutes +
                totalWeekMinutes
            ) % totalWeekMinutes;

        if (timerMinute(index))
            return;

        const dayIndex =
            Math.floor(
                index / (24 * 60)
            );

        const minuteOfDay =
            index % (24 * 60);

        const hour =
            Math.floor(
                minuteOfDay / 60
            );

        const minute =
            minuteOfDay % 60;

        coverage[
            ADVANCED_TIMER_DAYS[dayIndex]
        ][hour][minute] = true;
    };

    for (
        let dayIndex = 0;
        dayIndex < ADVANCED_TIMER_DAYS.length;
        dayIndex++
    ) {

        const day =
            ADVANCED_TIMER_DAYS[dayIndex];

        for (let hour = 0; hour < 24; hour++) {

            const enabled =
                !!advancedTimerSettings
                    .schedule[day][hour];

            if (!enabled)
                continue;

            const previousHour =
                (
                    dayIndex * 24 +
                    hour -
                    1 +
                    7 * 24
                ) % (7 * 24);

            const nextHour =
                (
                    dayIndex * 24 +
                    hour +
                    1
                ) % (7 * 24);

            const previousDayIndex =
                Math.floor(
                    previousHour / 24
                );

            const previousHourOfDay =
                previousHour % 24;

            const nextDayIndex =
                Math.floor(
                    nextHour / 24
                );

            const nextHourOfDay =
                nextHour % 24;

            const previousEnabled =
                !!advancedTimerSettings
                    .schedule[
                        ADVANCED_TIMER_DAYS[
                            previousDayIndex
                        ]
                    ][previousHourOfDay];

            const nextEnabled =
                !!advancedTimerSettings
                    .schedule[
                        ADVANCED_TIMER_DAYS[
                            nextDayIndex
                        ]
                    ][nextHourOfDay];

            const hourStart =
                (
                    dayIndex * 24 +
                    hour
                ) * 60;

            if (!previousEnabled) {

                for (
                    let offset = 1;
                    offset <= before;
                    offset++
                ) {
                    markWeatherMinute(
                        hourStart - offset
                    );
                }
            }

            if (!nextEnabled) {

                const periodEnd =
                    hourStart + 60;

                for (
                    let offset = 0;
                    offset < after;
                    offset++
                ) {
                    markWeatherMinute(
                        periodEnd + offset
                    );
                }
            }
        }
    }

    return coverage;
}


function weatherMinuteSegments(minutes) {

    const segments = [];

    let start = null;

    for (let minute = 0; minute <= 60; minute++) {

        const active =
            minute < 60 &&
            !!minutes[minute];

        if (active && start === null) {

            start = minute;

        } else if (!active && start !== null) {

            segments.push(
                [start, minute]
            );

            start = null;
        }
    }

    return segments;
}


function renderAdvancedTimer() {

    ensureAdvancedTimerCard();

    if (!advancedTimerSettings)
        return;

    syncTimerPlans();
    syncTimerHeatControls();

    const testMode =
        document.getElementById(
            "advancedTimerTestMode"
        );

    const testModeStatus =
        document.getElementById(
            "advancedTimerTestModeStatus"
        );

    const decisionStatus =
        document.getElementById(
            "advancedTimerDecisionStatus"
        );

    const master =
        document.getElementById(
            "advancedTimerMaster"
        );

    const state =
        document.getElementById(
            "advancedTimerState"
        );

    const current =
        document.getElementById(
            "advancedTimerCurrent"
        );

    if (testMode)
        testMode.checked =
            advancedTimerSettings.test_mode !== false;

    if (testModeStatus) {

        const decision =
            advancedTimerSettings.decision;

        if (decision) {

            const burnerState =
                decision.final_on == null ? "WAITING" : decision.final_on ? "ON" : "OFF";

            if (
                advancedTimerSettings.test_mode !== false
            ) {

                testModeStatus.textContent =
                    `TEST MODE — Burner would be ${burnerState}`;

            } else {

                testModeStatus.textContent =
                    `LIVE CONTROL — Burner should be ${burnerState}`;
            }

        } else {

            testModeStatus.textContent =
                advancedTimerSettings.test_mode !== false
                    ? "TEST MODE — No automatic burner commands will be sent"
                    : "LIVE CONTROL — Automatic burner commands are allowed";
        }
    }

    if (decisionStatus) {

        const decision =
            advancedTimerSettings.decision;

        if (decision) {

            const timerText =
                decision.timer_on
                    ? "ON"
                    : "OFF";

            let weatherText = "Disabled";

            if (decision.weather_enabled) {

                if (
                    decision.weather_available === false
                ) {

                    weatherText =
                        "Unavailable · Timer only";

                } else {

                    const curve =
                        decision.weather_curve
                            ? weatherCurveLabel(
                                decision.weather_curve
                            )
                            : "No extension";

                    const before =
                        Number(
                            decision.weather_before_minutes
                        ) || 0;

                    const after =
                        Number(
                            decision.weather_after_minutes
                        ) || 0;

                    let extension =
                        "Timer only";

                    if (decision.weather_full_day) {

                        extension =
                            "24h";

                    } else if (before || after) {

                        extension =
                            `${before}m before / ` +
                            `${after}m after`;
                    }

                    const preview =
                        decision.weather_preview
                            ? "Preview"
                            : "Live";

                    weatherText =
                        `${curve} · ${extension} · ${preview}`;
                }
            }

            const finalText =
                decision.final_on == null ? "WAITING" : decision.final_on ? "ON" : "OFF";

            decisionStatus.textContent =
                `Timer: ${timerText} · ` +
                `Weather: ${weatherText} · ` +
                `Final: ${finalText}`;

        } else {

            decisionStatus.textContent =
                "Timer: -- · Weather: -- · Final: --";
        }
    }

    if (decisionStatus && advancedTimerSettings.auto_timer_enabled && advancedTimerSettings.auto_timer_mode === "live") {
        const demand = advancedTimerSettings.decision?.final_on;
        decisionStatus.textContent = demand == null
            ? "Heat Call Auto: Waiting for a valid heat call signal; no new command"
            : "Heat Call Auto: " + (demand ? "ON · Heat requested now" : "OFF · No heat requested now");
    }

    if (decisionStatus && advancedTimerSettings.decision) {
        const d = advancedTimerSettings.decision;
        const stateText = d.final_on == null ? "WAITING" : d.final_on ? "ON" : "OFF";
        const blocked = d.blocked_reason ? ` · ${d.blocked_reason}` : "";
        const wait = d.wait_seconds ? ` · ${d.wait_seconds}s` : "";
        const bypass = d.source === "auto-live" ? " · weekly schedule and weather bypassed" : "";
        decisionStatus.textContent = `${d.reason || d.source} · ${stateText}${blocked}${wait}${bypass}`;
        if (advancedTimerSettings.configuration_error)
            decisionStatus.textContent = "Automatic control blocked: " + advancedTimerSettings.configuration_error;
    }

    if (master)
        master.checked =
            !!advancedTimerSettings.enabled;

    if (state) {

        state.textContent =
            advancedTimerSettings.enabled
                ? "ON"
                : "OFF";

        state.className =
            "advanced-timer-state " +
            (
                advancedTimerSettings.enabled
                    ? "on"
                    : "off"
            );
    }

    const now =
        advancedTimerCurrentParts();

    if (current && now) {

        const value =
            advancedTimerSettings
                .schedule[now.day]?.[now.hour];

        current.textContent =
            `Current: ${
                ADVANCED_TIMER_DAY_NAMES[now.day]
            } ${String(now.hour).padStart(2,"0")}:00 — ${
                value ? "ON" : "OFF"
            }`;
    }

    if (current && now && advancedTimerSettings.auto_timer_enabled && advancedTimerSettings.auto_timer_mode === "live") {
        const demand = advancedTimerSettings.decision?.final_on;
        current.textContent = "Current · Heat Call Auto: " + (demand == null ? "WAITING" : demand ? "ON" : "OFF");
    }

    const grid =
        document.getElementById(
            "advancedTimerGrid"
        );

    if (!grid)
        return;

    const shownPlan = timerPlanView();
    const showingActive = (timerPlanViewId === "auto" && advancedTimerSettings.auto_timer_enabled) ||
        (timerPlanViewId === advancedTimerSettings.selected_plan_id && !advancedTimerSettings.auto_timer_enabled);
    const weatherCoverage = showingActive ? weatherTimerMinuteCoverage() :
        Object.fromEntries(ADVANCED_TIMER_DAYS.map(day => [day, Array.from({length:24}, () => Array(60).fill(false))]));

    let html = `
        <div class="timer-heat-legend"><span class="heat-orange">◆</span> ${timerHeatControlsValues().indicator ? "Heat demand &gt;" + timerHeatControlsValues().minutes + " min/hour · last 7 days · ● outlined = current hour, live status on hover · ? = no data" : "Heat call indicator disabled"}</div>
        <table class="advanced-timer-table">
            <thead>
                <tr>
                    <th class="advanced-timer-hour">
                        Time
                    </th>
    `;

    for (const day of ADVANCED_TIMER_DAYS) {

        const selected =
            day === advancedTimerMobileDay
                ? " mobile-selected"
                : "";

        html += `
            <th class="day-column${selected}">
                ${ADVANCED_TIMER_DAY_NAMES[day]}
            </th>
        `;
    }

    html += `
                </tr>
            </thead>
            <tbody>
    `;

    for (let hour = 0; hour < 24; hour++) {

        html += `
            <tr>
                <td class="advanced-timer-hour">
                    ${String(hour).padStart(2,"0")}:00
                    –
                    ${String((hour + 1) % 24).padStart(2,"0")}:00
                </td>
        `;

        for (const day of ADVANCED_TIMER_DAYS) {

            let enabled = !!shownPlan?.[day]?.[hour];

            const selected =
                day === advancedTimerMobileDay
                    ? " mobile-selected"
                    : "";

            const isCurrent =
                now &&
                now.day === day &&
                now.hour === hour;

            const automatic = timerPlanViewId === "auto" || timerPlansBusy;
            const directCurrent = timerPlanViewId === "auto" && advancedTimerSettings.auto_timer_enabled && advancedTimerSettings.auto_timer_mode === "live" && isCurrent;
            if (directCurrent) enabled = advancedTimerSettings.decision?.final_on ?? null;

            const weatherMinutes =
                weatherCoverage[day][hour];

            const weatherMinuteCount =
                weatherMinutes.filter(Boolean).length;

            const weatherSegments =
                weatherMinuteSegments(
                    weatherMinutes
                );

            const weatherClass =
                weatherMinuteCount > 0
                    ? " weather-extension-active"
                    : "";

            const fullDay =
                !!weatherCompensationSettings
                    ?.full_day &&
                !!weatherCompensationSettings
                    ?.active_curve;

            const weatherLabel =
                weatherMinuteCount > 0
                    ? (
                        fullDay
                            ? ` · ${weatherMinuteCount}m weather`
                            : ` · +${weatherMinuteCount}m`
                    )
                    : "";

            const weatherOverlay =
                weatherSegments.map(
                    ([segmentStart, segmentEnd]) => {

                        const left =
                            (
                                segmentStart /
                                60
                            ) * 100;

                        const width =
                            (
                                (
                                    segmentEnd -
                                    segmentStart
                                ) /
                                60
                            ) * 100;

                        return `
                            <span
                                class="weather-minute-overlay"
                                style="
                                    left:${left}%;
                                    width:${width}%;
                                ">
                            </span>
                        `;
                    }
                ).join("");

            const weatherTitle =
                weatherMinuteCount > 0
                    ? (
                        fullDay
                            ? `Weather Compensation: ${weatherMinuteCount} min of this hour`
                            : `Weather Compensation adds ${weatherMinuteCount} min in this hour`
                    )
                    : "";

            html += `
                <td class="day-column${selected}">
                    <button
                        type="button"
                        class="advanced-timer-cell ${
                            enabled ? "on" : "off"
                        } ${
                            isCurrent ? "current" : ""
                        }${weatherClass}${automatic ? " auto-controlled" : ""}"
                        ${automatic ? "disabled" : ""}
                        data-day="${day}"
                        data-hour="${hour}"
                        title="${weatherTitle}">
                        ${weatherOverlay}
                        ${timerHeatIndicator(day, hour)}
                        <span class="advanced-timer-cell-label">
                            ${enabled == null ? "--" : enabled ? "ON" : "OFF"}
                        </span>
                        <span class="timer-cell-weather">${weatherLabel}</span>
                    </button>
                </td>
            `;
        }

        html += `</tr>`;
    }

    html += `
            </tbody>
        </table>
    `;

    grid.innerHTML = html;

    grid
        .querySelectorAll(
            ".advanced-timer-cell"
        )
        .forEach(button => {

            button.addEventListener(
                "click",
                () =>
                    toggleAdvancedTimerHour(
                        button
                    )
            );
        });

    updateAdvancedTimerBadge();
}





function timerHeatControlsValues() {
    return {
        indicator: advancedTimerSettings?.heat_indicator_enabled !== false,
        minutes: Number(advancedTimerSettings?.heat_demand_minutes ?? 30),
        auto: advancedTimerSettings?.auto_timer_enabled === true,
        mode: advancedTimerSettings?.auto_timer_mode || "live"
    };
}

function syncTimerHeatControls() {
    const values = timerHeatControlsValues();
    for (const [id, checked] of [
        ["timerIndicatorToggle", values.indicator],
        ["timerAutoHistoryMode", values.mode === "history"],
        ["timerAutoLiveMode", values.mode === "live"]
    ]) {
        const checkbox = document.getElementById(id);
        if (checkbox) checkbox.checked = checked;
    }
    const autoButton = document.getElementById("timerAutoToggle");
    if (autoButton) {
        autoButton.textContent = "Heat Call Auto: " + (values.auto ? "ON" : "OFF");
        autoButton.setAttribute("aria-pressed", String(values.auto));
    }
    for (const [id, key, fallback] of [
        ["timerHeatStableSeconds", "heat_call_stable_seconds", 30],
        ["timerHeatMinOnSeconds", "heat_call_min_on_seconds", 600],
        ["timerHeatMinOffSeconds", "heat_call_min_off_seconds", 300]
    ]) {
        const field = document.getElementById(id);
        if (field && !timerHeatProtectionDirty && document.activeElement !== field) field.value = (advancedTimerSettings?.[key] ?? fallback) / 60;
    }
    const input = document.getElementById("timerHeatMinutes");
    if (input && document.activeElement !== input) input.value = values.minutes;
    for (const id of ["advancedTimerAllOn", "advancedTimerAllOff"]) {
        const button = document.getElementById(id);
        if (button) button.disabled = timerPlanViewId === "auto" || timerPlansBusy;
    }
    const description = document.getElementById("timerAutoDescription");
    if (description) {
        description.textContent = values.mode === "live"
            ? "Current heat call: Home Assistant requests ON/OFF, subject to signal stabilization and minimum running/stopped times. The time threshold applies only to the indicator. Heat Call Auto overrides the weekly schedule and weather compensation in this mode. Only the current field shows live status; other fields show the saved weekly schedule."
            : "Time history: Weekly fields update hourly using completed hours from the last seven days. ON requires more than the selected duration of heat demand. Hours with less than 55 minutes of recorded data keep their existing automatic setting. Auto Timer has its own plan and never changes your named plans. Weather compensation still applies.";
        if (values.auto && advancedTimerSettings?.test_mode !== false)
            description.textContent += " TEST MODE: No burner commands are sent.";
    }
}

function confirmTimerAutoChange(mode) {
    const description = mode === "live"
        ? "Heat Call Auto will follow the current heat call directly: START when heat is requested and STOP when it is not. The weekly schedule and weather compensation will be overridden."
        : "Heat Call Auto will update weekly fields to ON/OFF using time history and the selected threshold. This can change burner operation.";
    if (!confirm(description + "\nContinue?")) return false;
    return confirm("EXTRA CONFIRMATION\nHeat Call Auto can control the burner when Test Mode is off. Advanced Timer will be enabled. Confirm this change?");
}

async function saveTimerHeatControls(changes) {
    const status = document.getElementById("timerHeatControlStatus");
    if (status) status.textContent = "Saving…";
    try {
        const response = await fetch(API + "/settings/advanced-timer/heat-controls?" +
            new URLSearchParams(changes).toString(), {method: "POST"});
        if (!response.ok) {
            let message = await response.text();
            try { message = JSON.parse(message).detail || message; } catch {}
            throw new Error(message.replace(/Auto timer/g, "Heat Call Auto"));
        }
        advancedTimerSettings = await response.json();
        renderAdvancedTimer();
        if (status) status.textContent = "Saved";
        return true;
    } catch (error) {
        if (status) status.textContent = "Not saved: " + error.message;
        syncTimerHeatControls();
        return false;
    }
}

function bindTimerHeatControls() {
    for (const id of ["timerHeatStableSeconds", "timerHeatMinOnSeconds", "timerHeatMinOffSeconds"])
        document.getElementById(id).oninput = () => { timerHeatProtectionDirty = true; };
    document.getElementById("timerHeatProtectionSave").onclick = async () => {
        const changes = {};
        for (const [id, key] of [
            ["timerHeatStableSeconds", "stable_seconds"],
            ["timerHeatMinOnSeconds", "min_on_seconds"],
            ["timerHeatMinOffSeconds", "min_off_seconds"]
        ]) {
            const input = document.getElementById(id);
            if (!input.reportValidity()) return;
            const minutes = Number(input.value);
            const seconds = Math.round(minutes * 60);
            if (!Number.isFinite(minutes) || seconds < (key === "stable_seconds" ? 5 : 0) || seconds > 7200) return;
            changes[key] = seconds;
        }
        if (timerHeatControlsValues().auto) {
            if (!confirm("Change Heat Call protection while automatic control is enabled?")) return;
            changes.confirmed = true;
        }
        if (await saveTimerHeatControls(changes)) {
            timerHeatProtectionDirty = false;
            syncTimerHeatControls();
        }
    };
    document.getElementById("timerIndicatorToggle").onchange = event =>
        saveTimerHeatControls({indicator_enabled: event.target.checked});
    document.getElementById("timerHeatMinutesSave").onclick = () => {
        const input = document.getElementById("timerHeatMinutes");
        if (!input.reportValidity()) return;
        const minutes = Number(input.value);
        if (!Number.isInteger(minutes) || minutes < 0 || minutes > 59) return;
        const values = timerHeatControlsValues();
        const changes = {threshold_minutes: minutes};
        if (values.auto && values.mode === "history" && minutes !== values.minutes) {
            if (!confirmTimerAutoChange(values.mode)) return;
            changes.confirmed = true;
        }
        saveTimerHeatControls(changes);
    };
    for (const [id, mode] of [["timerAutoHistoryMode", "history"], ["timerAutoLiveMode", "live"]]) {
        document.getElementById(id).onchange = event => {
            const requested = event.target.checked;
            const values = timerHeatControlsValues();
            syncTimerHeatControls();
            if (!requested || values.mode === mode) return;
            const changes = {auto_mode: mode};
            if (values.auto) {
                if (!confirmTimerAutoChange(mode)) return;
                changes.confirmed = true;
            }
            saveTimerHeatControls(changes);
        };
    }
    document.getElementById("timerAutoToggle").onclick = () => {
        const values = timerHeatControlsValues();
        if (!values.auto && !confirmTimerAutoChange(values.mode)) return;
        if (values.auto && !confirm("Turn Heat Call Auto off and return to the saved weekly schedule with weather compensation?")) return;
        saveTimerHeatControls({auto_enabled: !values.auto, confirmed: !values.auto});
    };
}

setInterval(() => {
    if (!document.hidden && advancedTimerSettings)
        loadAdvancedTimerSettings();
}, 5000);

let timerHeatOverlay = null;

function timerHeatIndicator(day, hour) {
    if (!timerHeatControlsValues().indicator) return "";
    const cell = timerHeatOverlay?.cells?.[day]?.[hour];
    const current = timerHeatOverlay?.current;
    const live = current?.day === day && current?.hour === hour;
    const known = live
        ? current.connected && typeof current.active === "boolean"
        : cell?.demand_percent != null;
    // Autumn's repeated hour is two real hours in one weekly cell.
    const normalizedDemand = (cell?.demand_seconds || 0) * Math.min(1, 3600 / (cell?.available_seconds || 3600));
    const active = known && normalizedDemand > timerHeatControlsValues().minutes * 60;
    const details = [
        cell?.demand_percent != null
            ? `Heat demand, last 7 days: ${cell.demand_percent}% of recorded time; ${Math.round(cell.demand_seconds / 60)} min calling / ${Math.round(cell.available_seconds / 60)} min recorded`
            : "Heat demand, last 7 days: no recorded data"
    ];
    if (live) {
        details.unshift(known
            ? `LIVE: ${current.active ? "calling for heat" : "no heat demand"}${current.calling_count != null ? " · " + current.calling_count + " thermostats" : ""}`
            : "LIVE: heat demand unavailable");
    }
    const label = details.join(" · ");
    const safeLabel = label.replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;");
    const state = !known ? "unknown" : active ? "active" : "idle";
    return `<span class="timer-heat-indicator ${state}${live ? " live" : ""}" role="img" aria-label="${safeLabel}" title="${safeLabel}">${!known ? "?" : live ? "●" : "◆"}</span>`;
}

function updateTimerHeatIndicators() {
    document.querySelectorAll(".advanced-timer-cell").forEach(button => {
        button.querySelector(".timer-heat-indicator")?.remove();
        button.insertAdjacentHTML("beforeend", timerHeatIndicator(
            button.dataset.day, Number(button.dataset.hour)
        ));
    });
}

async function loadTimerHeatOverlay() {
    try {
        const response = await fetch(API + "/advanced-timer/heat-demand", {cache: "no-store"});
        if (!response.ok) throw new Error("Heat demand unavailable");
        timerHeatOverlay = await response.json();
    } catch (error) {
        // Keep historical data, but never leave a stale live indication.
        if (timerHeatOverlay) {
            timerHeatOverlay = {...timerHeatOverlay, current: {
                ...timerHeatOverlay.current, connected: false, active: null
            }};
        }
        console.warn("Timer heat demand:", error);
    }
    updateTimerHeatIndicators();
}

setInterval(() => {
    if (!document.hidden) loadTimerHeatOverlay();
}, 30000);
document.addEventListener("visibilitychange", () => {
    if (!document.hidden) loadTimerHeatOverlay();
});

async function loadAdvancedTimerSettings() {

    ensureAdvancedTimerCard();

    try {

        const response =
            await fetch(
                API +
                "/settings/advanced-timer",
                {
                    cache: "no-store"
                }
            );

        if (!response.ok)
            throw new Error(
                "Could not load Advanced Timer"
            );

        advancedTimerSettings =
            await response.json();

        const now =
            advancedTimerCurrentParts();

        if (!advancedTimerInitialDaySelected && now && ADVANCED_TIMER_DAYS.includes(now.day)) {
            advancedTimerInitialDaySelected = true;
            advancedTimerMobileDay =
                now.day;

            const select =
                document.getElementById(
                    "advancedTimerDaySelect"
                );

            if (select)
                select.value =
                    advancedTimerMobileDay;
        }

        renderAdvancedTimer();

    } catch (error) {

        console.error(
            "Advanced Timer load failed:",
            error
        );
    }
}


async function toggleAdvancedTimerTestMode(event) {

    if (!advancedTimerSettings)
        return;

    const requested =
        event.target.checked;

    if (
        !requested &&
        !confirm(
            "Disable Test Mode? Advanced Timer will be allowed to send real burner commands."
        )
    ) {
        event.target.checked = true;
        return;
    }

    event.target.disabled = true;

    try {

        const response =
            await fetch(
                API +
                "/settings/advanced-timer/test-mode?enabled=" +
                encodeURIComponent(requested),
                {
                    method: "POST"
                }
            );

        if (!response.ok)
            throw new Error(
                await response.text()
            );

        advancedTimerSettings =
            await response.json();

        await loadAdvancedTimerSettings();

    } catch (error) {

        alert(
            "Test Mode could not be changed."
        );

        event.target.checked =
            !requested;

        console.error(error);

    } finally {

        event.target.disabled = false;
    }
}


async function toggleAdvancedTimerMaster(event) {

    if (!advancedTimerSettings)
        return;

    const requested =
        event.target.checked;

    const message =
        requested
            ? "Enable Advanced Timer? The current hourly setting will be applied immediately."
            : "Disable Advanced Timer? Automatic burner control will stop.";

    if (!confirm(message)) {

        event.target.checked =
            !requested;

        return;
    }

    event.target.disabled = true;

    try {

        const response =
            await fetch(
                API +
                "/settings/advanced-timer/enabled?enabled=" +
                encodeURIComponent(requested),
                {
                    method: "POST"
                }
            );

        if (!response.ok)
            throw new Error(
                await response.text()
            );

        advancedTimerSettings =
            await response.json();

        // Refresh timezone/local time metadata.
        await loadAdvancedTimerSettings();

    } catch (error) {

        alert(
            "Advanced Timer could not be changed."
        );

        event.target.checked =
            !requested;

    } finally {

        event.target.disabled = false;
    }
}


async function toggleAdvancedTimerHour(button) {

    if (!advancedTimerSettings)
        return;

    const day =
        button.dataset.day;

    const hour =
        Number(button.dataset.hour);

    if (timerPlanViewId === "auto" || timerPlansBusy) return;
    const current = !!timerPlanView()?.[day]?.[hour];

    const next =
        !current;

    button.disabled = true;

    try {

        const response =
            await fetch(
                API +
                "/settings/advanced-timer/hour" +
                "?day=" +
                encodeURIComponent(day) +
                "&hour=" +
                encodeURIComponent(hour) +
                "&enabled=" +
                encodeURIComponent(next) + "&plan_id=" + encodeURIComponent(timerPlanViewId),
                {
                    method: "POST"
                }
            );

        if (!response.ok)
            throw new Error(
                await response.text()
            );

        const result =
            await response.json();

        advancedTimerSettings = result;

        renderAdvancedTimer();

    } catch (error) {

        alert(
            "Timer setting could not be saved."
        );

        button.disabled = false;
    }
}


async function resetAdvancedTimer(state) {

    if (timerPlanViewId === "auto" || timerPlansBusy) return;
    const upper =
        state.toUpperCase();

    if (
        !confirm(
            `Set all 168 timer fields to ${upper}?`
        )
    )
        return;

    try {

        const response =
            await fetch(
                API +
                "/settings/advanced-timer/reset?state=" +
                encodeURIComponent(state) + "&plan_id=" + encodeURIComponent(timerPlanViewId),
                {
                    method: "POST"
                }
            );

        if (!response.ok)
            throw new Error(
                await response.text()
            );

        const result =
            await response.json();

        advancedTimerSettings = result;

        renderAdvancedTimer();

    } catch (error) {

        alert(
            "Advanced Timer reset failed."
        );
    }
}



let editableControllerSettings = new Map();


