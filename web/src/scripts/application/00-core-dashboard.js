

/* ==========================================================
   Unified Settings card
   ========================================================== */

function setUnifiedSettingsCollapsed(collapsed) {

    const content =
        document.getElementById(
            "unifiedSettingsContent"
        );

    const button =
        document.getElementById(
            "unifiedSettingsToggle"
        );

    if (!content || !button) {
        return;
    }

    content.classList.toggle(
        "collapsed",
        collapsed
    );

    button.textContent =
        collapsed ? "▶" : "▼";

    button.setAttribute(
        "aria-expanded",
        collapsed ? "false" : "true"
    );

    try {
        localStorage.setItem(
            "woody-settings-card",
            collapsed
                ? "collapsed"
                : "expanded"
        );
    } catch (_) {}
}


function toggleUnifiedSettings() {

    const content =
        document.getElementById(
            "unifiedSettingsContent"
        );

    if (!content) {
        return;
    }

    setUnifiedSettingsCollapsed(
        !content.classList.contains(
            "collapsed"
        )
    );
}


function initializeUnifiedSettingsCard() {

    let collapsed = false;

    try {
        collapsed =
            localStorage.getItem(
                "woody-settings-card"
            ) === "collapsed";
    } catch (_) {}

    setUnifiedSettingsCollapsed(
        collapsed
    );
}


/* ==========================================================
   Backup / restore status appearance
   ========================================================== */

function updateOperationStatusAppearance(element) {

    if (!element) {
        return;
    }

    const text =
        String(
            element.textContent || ""
        )
        .trim()
        .toLowerCase();

    element.classList.remove(
        "status-neutral",
        "status-working",
        "status-success",
        "status-error"
    );

    if (
        !text ||
        text.includes(
            "sensitive credentials"
        ) ||
        text.includes(
            "no backup file selected"
        ) ||
        text.includes(
            "select a backup file"
        )
    ) {
        element.classList.add(
            "status-neutral"
        );
        return;
    }

    if (
        text.includes("failed") ||
        text.includes("error") ||
        text.includes("could not") ||
        text.includes("invalid")
    ) {
        element.classList.add(
            "status-error"
        );
        return;
    }

    if (
        text.includes("creating") ||
        text.includes("validating") ||
        text.includes("restoring") ||
        text.includes("restarting") ||
        text.includes("waiting")
    ) {
        element.classList.add(
            "status-working"
        );
        return;
    }

    if (
        text.includes("success") ||
        text.includes("complete") ||
        text.includes("completed") ||
        text.includes("downloaded") ||
        text.includes("backup is valid") ||
        text.includes("restored") ||
        text.includes("online again")
    ) {
        element.classList.add(
            "status-success"
        );
        return;
    }

    element.classList.add(
        "status-neutral"
    );
}


function initializeOperationStatusObservers() {

    [
        "backupStatus",
        "restoreValidationStatus"
    ].forEach(
        elementId => {

            const element =
                document.getElementById(
                    elementId
                );

            if (!element) {
                return;
            }

            updateOperationStatusAppearance(
                element
            );

            const observer =
                new MutationObserver(
                    () =>
                        updateOperationStatusAppearance(
                            element
                        )
                );

            observer.observe(
                element,
                {
                    childList: true,
                    subtree: true,
                    characterData: true
                }
            );
        }
    );
}


document.addEventListener(
    "DOMContentLoaded",
    () => {
        initializeUnifiedSettingsCard();
        initializeOperationStatusObservers();

        setTimeout(
            () => {
                if (
                    typeof syncHistoryRangeButtons ===
                    "function"
                ) {
                    syncHistoryRangeButtons();
                }
            },
            0
        );
    }
);


const API = "/api/v1";

let liveData = {};
let burnerPresentation = null;
// Display freshness follows the backend's existing 120-second snapshot window.
const LIVE_STALE_AFTER_MS = 120000;
let lastControllerTimestamp = null;
let liveSnapshotHasTimestamp = false;
let liveControllerConnected = false;
let liveApiFailed = false;
let historyChart = null;
let pelletChart = null;
let historyRequestController = null;
let historyRequestGeneration = 0;
function getSavedHistoryHours() {

    try {

        const value =
            Number(
                localStorage.getItem(
                    "woodyHistoryHours"
                )
            );

        if (
            Number.isFinite(value) &&
            value > 0
        ) {
            return value;
        }

    } catch (_) {}

    return 24;
}


function saveHistoryHours(hours) {

    const value = Number(hours);

    if (
        !Number.isFinite(value) ||
        value <= 0
    ) {
        return;
    }

    try {

        localStorage.setItem(
            "woodyHistoryHours",
            String(value)
        );

    } catch (_) {}
}


let historyHours = getSavedHistoryHours();
let consumptionHours = 24;

let historyStart = null;
let historyEnd = null;
let historyDisplayedRange = null;

let consumptionStart = null;
let consumptionEnd = null;
let historyParameters = [];
let homeAssistantIndoorTemperature = null;

let historyAutoUpdate =
    localStorage.getItem("woodyHistoryAutoUpdate") !== "false";

let pelletAutoUpdate =
    localStorage.getItem("woodyPelletAutoUpdate") !== "false";

let historyAutoUpdateRunning = false;
let pelletAutoUpdateRunning = false;

/*
 * Data currently displayed in the pellet chart.
 * Used by CSV and Excel export.
 */
let pelletExportLabels = [];
let pelletExportVærdis = [];
let pelletExportPrices = [];
let pelletExportCosts = [];

const DISPLAY = {
    boiler_temp: ["Boiler temperature","°C"],
    boiler_temp_set: ["Boiler temperature setpoint","°C"],
    boiler_temp_min: ["Minimum boiler temperature","°C"],
    boiler_return_temp: ["Boiler return temperature","°C"],
    hotwater_temp: ["Hot water temperature","°C"],
    hotwater_temp_set: ["Hot water setpoint","°C"],
    smoke_temp: ["Flue gas temperature","°C"],
    chute_temp: ["Chute temperature","°C"],
    chute_temp_max: ["Maximum chute temperature","°C"],
    outside_temp: ["Outdoor temperature","°C"],
    indoor_temp: ["Indoor temperature","°C"],
    power: ["Burner output","%"],
    power_kW: ["Burner output","kW"],
    min_power: ["Minimum burner output","%"],
    max_power: ["Maximum burner output","%"],
    blower_low: ["Blower low","%"],
    blower_mid: ["Blower medium","%"],
    blower_high: ["Blower high","%"],
    blower_off_time: ["Blower off time","s"],
    blower_corr_low: ["Blower correction low","%"],
    blower_corr_mid: ["Blower correction medium","%"],
    blower_corr_high: ["Blower correction high","%"],
    blower_cleaning: ["Blower during cleaning","%"],
    regulator_P: ["Regulator P",""],
    regulator_I: ["Regulator I",""],
    regulator_D: ["Regulator D",""],
    oxygen: ["Oxygen / Lambda","%"],
    oxygen_desired: ["Desired oxygen","%"],
    oxygen_low: ["Oxygen low","%"],
    oxygen_mid: ["Oxygen mid","%"],
    oxygen_high: ["Oxygen high","%"],
    oxygen_regulation: ["Oxygen regulation",""],
    oxygen_regulation_P: ["Oxygen regulator P",""],
    oxygen_regulation_I: ["Oxygen regulator I",""],
    oxygen_regulation_D: ["Oxygen regulator D",""],
    oxygen_gain: ["Oxygen gain",""],
    oxygen_corr_low: ["Oxygen correction low","%"],
    oxygen_corr_mid: ["Oxygen correction mid","%"],
    oxygen_corr_interval: ["Oxygen correction interval","s"],
    feeder: ["Feeder","%"],
    feeder_time: ["Feeder runtime","s"],
    feeder_capacity: ["Feeder capacity","g / 6 min"],
    feeder_capacity_min: ["Minimum feeder capacity",""],
    feeder_capacity_max: ["Maximum feeder capacity",""],
    feeder_low: ["Feeder low","%"],
    feeder_high: ["Feeder high","%"],
    feed_per_minute: ["Feed per minute","g/min"],
    motor_time: ["Motor runtime","s"],
    motor_time_perm: ["Permanent motor runtime","s"],
    cleaning_interval: ["Cleaning interval","min"],
    cleaning_time: ["Cleaning time","s"],
    comp_clean_blower: ["Compressor cleaning blower","%"],
    comp_clean_interval: ["Compressor cleaning interval","min"],
    comp_clean_time: ["Compressor cleaning time","s"],
    comp_clean_wait: ["Compressor cleaning wait time","s"],
    time_minutes: ["Controller time",""],
    timer_heating_period: ["Heating period",""],
    timer_hotwater_period: ["Hot water period",""],
    ignition_count: ["Ignition count",""],
    ignition_time: ["Ignition time","s"],
    el_time: ["Operating time","s"],
    el_time_perm: ["Permanent operating time","s"],
    consumption: ["Pellet consumption","kg/h"],
    alarm: ["Alarm",""],
    mode: ["Operating mode",""],
    model: ["Controller model",""],
    version: ["Controller version",""],
    language: ["Language",""],
    autocalculation: ["Automatic calculation",""],
    flow: ["Flow","l/min"],
    light: ["Light","lx"],
    light_required: ["Required light",""]
};

function esc(value) {
    return String(value ?? "").replace(/[&<>"']/g, c => ({
        "&":"&amp;",
        "<":"&lt;",
        ">":"&gt;",
        '"':"&quot;",
        "'":"&#039;"
    }[c]));
}

function number(value, decimals = null) {
    if (value === null || value === undefined || value === "") return "--";
    const n = Number(value);
    if (!Number.isFinite(n)) return esc(value);
    if (decimals !== null) return n.toFixed(decimals);
    return Math.abs(n) >= 100 ? n.toFixed(0) : n.toFixed(1);
}

function niceName(key) {
    if (DISPLAY[key]) return DISPLAY[key][0];

    return key
        .replaceAll("_"," ")
        .replace(/\b\w/g,c=>c.toUpperCase());
}

function unitFor(key) {
    if (DISPLAY[key]) return DISPLAY[key][1];
    return "";
}

function findVærdi(values, names) {
    for (const name of names) {
        if (values[name] !== undefined && values[name] !== null)
            return values[name];
    }
    return null;
}

function setVærdi(id,value,decimals = null) {
    const el = document.getElementById(id);
    if (el) el.textContent = number(value, decimals);
}

function updateConnection(connected) {
    liveControllerConnected = !!connected;
    updateLiveDataFreshness();
}

function updateLiveDataFreshness() {
    const now = Date.now();
    const timestamp = lastControllerTimestamp;
    const age = timestamp === null ? null : Math.max(0, now - timestamp);
    let state = "fresh";
    let description = "Live data";
    if (liveApiFailed) {
        state = "offline";
        description = "Connection lost";
    } else if (!liveControllerConnected) {
        state = "offline";
        description = "Controller disconnected";
    } else if (!liveSnapshotHasTimestamp || timestamp === null || timestamp > now + 5000) {
        state = "unknown";
        description = "Waiting for controller data";
    } else if (age > LIVE_STALE_AFTER_MS) {
        state = "stale";
        description = "Stale controller data";
    }
    const formatted = timestamp === null ? "Not received" : new Date(timestamp).toLocaleString("en-GB", {
        day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23"
    });
    const ageText = age === null ? "" : age < 60000 ? "just now" : `${Math.floor(age / 60000)} min ago`;
    const detail = description + " · Last update: " + formatted + (ageText ? ` (${ageText})` : "");
    const connection = document.getElementById("connection");
    if (connection) {
        connection.dataset.liveState = state;
        connection.classList.toggle("connected", state === "fresh");
        const text = connection.querySelector(".connection-text");
        if (text) text.textContent = state === "fresh" ? "Connected" : state === "stale" ? "Stale data" : description;
        connection.title = detail;
    }
    const clock = document.getElementById("lastUpdate");
    if (clock) {
        clock.textContent = timestamp === null ? "--" : new Date(timestamp).toLocaleTimeString("en-GB", {hour: "2-digit", minute: "2-digit", hourCycle: "h23"});
        clock.title = detail;
        clock.setAttribute("aria-label", "Last controller update: " + formatted);
    }
    const output = document.getElementById("liveDataStatus");
    if (output) {
        output.dataset.state = state;
        if (output.textContent !== detail) output.textContent = detail;
    }
}


async function api(path, options = {}) {
    const response = await fetch(API + path, {
        cache:"no-store", ...options
    });

    if (!response.ok)
        throw new Error(`${response.status} ${response.statusText}`);

    return response.json();
}

async function loadSystemStatus(snapshot) {
    try {
        const data = snapshot || await api("/status");
        const el = document.getElementById("wifiSignal");

        if (!el)
            return;

        if (
            data.wifi &&
            data.wifi.dbm !== null &&
            data.wifi.dbm !== undefined
        ) {
            const dbm = Number(data.wifi.dbm);
            const percent = Number(data.wifi.percent ?? 0);

            const wifiLevel =
                Math.max(0, Math.min(5, Math.ceil(percent / 20)));

            const bars = ["▂", "▄", "▆", "▇", "█"];

            el.innerHTML = bars.map((bar, i) =>
                `<span style="opacity:${i < wifiLevel ? 1 : 0.18}">${bar}</span>`
            ).join("");

            el.title =
                `Raspberry Pi WiFi: ${percent}% (${dbm} dBm)` +
                (data.wifi.interface
                    ? ` • ${data.wifi.interface}`
                    : "");
        } else {
            el.textContent = "×";
            el.title = "Raspberry Pi WiFi signal unavailable";
        }

    } catch(error) {
        console.error("Status API:", error);

        const el =
            document.getElementById("wifiSignal");

        if (el)
            el.textContent = "×";
    }
}


function updateTopbarClock() {
    // Keep aging the last received controller timestamp when requests stop.
    updateLiveDataFreshness();
}


updateTopbarClock();
setInterval(updateTopbarClock, 1000);


let liveReadPending = false;
async function loadLive() {
    if (liveReadPending) return;
    liveReadPending = true;
    try {
        const data = await api("/live", {signal: AbortSignal.timeout(15000)});

        liveData = data.values || {};
        burnerPresentation = data.burner_presentation || null;
        const stamp = typeof data.timestamp === "string" && data.timestamp.trim() ? Date.parse(data.timestamp) : NaN;
        liveSnapshotHasTimestamp = Number.isFinite(stamp);
        if (liveSnapshotHasTimestamp) lastControllerTimestamp = stamp;
        liveApiFailed = false;

        /*
         * Indoor temperature comes from Home Assistant,
         * not from the burner controller.
         */
        if (
            homeAssistantIndoorTemperature !== null &&
            Number.isFinite(homeAssistantIndoorTemperature)
        ) {
            liveData.indoor_temp =
                homeAssistantIndoorTemperature;
        }

        updateConnection(data.connected);

        updateTopbarClock();

        try {
            updateDashboard();

        } catch(error) {
            console.error("Dashboard error:", error);
            document.getElementById("lastUpdate").textContent = "Dashboard error: " + error.message;
            return;
        }

        try {
            applyBurnerPresentation();
            renderLiveParameters();
        } catch(error) {
            console.error("Live parameters error:", error);
            document.getElementById("lastUpdate").textContent = "Live parameters error";
            return;
        }

        try {
            renderEvents(data);
        } catch(error) {
            console.error("Events error:", error);
            document.getElementById("lastUpdate").textContent = "Events error";
            return;
        }

    } catch(error) {
        console.error("Live API:",error);
        liveApiFailed = true;
        burnerPresentation = {state:'unknown',label:'Ukendt status',blocked:true,mode:null};
        applyBurnerPresentation();
        updateConnection(false);
    } finally {
        liveReadPending = false;
    }
}

function updateDashboard() {

    const v = liveData;

    const power = findVærdi(v,[
        "power",
        "burner_power",
        "output",
        "effect"
    ]);

    const boiler = findVærdi(v,[
        "boiler_temp",
        "boiler_temperature",
        "boiler temperature"
    ]);

    const hotwater = findVærdi(v,[
        "hotwater_temp",
        "hot_water_temp",
        "hotwater_temperature",
        "varmtvand"
    ]);

    const oxygen = findVærdi(v,[
        "oxygen",
        "o2",
        "lambda"
    ]);

    const feeder = findVærdi(v,[
        "feeder",
        "feeder_percent",
        "feeder_duty"
    ]);

    const flue = findVærdi(v,[
        "smoke_temp",
        "flue_gas_temp",
        "fluegas_temp"
    ]);

    const ret = findVærdi(v,[
        "boiler_return_temp",
        "return_temp",
        "return_temperature"
    ]);

    const chute = findVærdi(v,[
        "chute_temp"
    ]);

    const flow = findVærdi(v,[
        "flow"
    ]);

    const light = findVærdi(v,[
        "light"
    ]);

    const outdoor = findVærdi(v,[
        "outside_temp",
        "outdoor_temp",
        "outdoor_temperature"
    ]);

    const draft = findVærdi(v,[
        "draft"
    ]);

    const fan = findVærdi(v,[
        "fan",
        "blower"
    ]);

    const consumption = findVærdi(v,[
        "consumption",
        "pellet_consumption",
        "fuel_consumption"
    ]);

    const magazineContent = findVærdi(v,[
        "magazine_content",
        "silo_content",
        "pellet_silo"
    ]);

    setVærdi("powerVærdi",power);
    setVærdi("boilerTemp",boiler);
    setVærdi("hotWaterTemp",hotwater);
    setVærdi("oxygenVærdi",oxygen);
    setVærdi("feederVærdi",feeder);
    setVærdi("flueGasTemp",flue);
    setVærdi("returnTemp",ret);
    setVærdi("outdoorTemp",outdoor);
    setVærdi("statusFlow",flow);
    setVærdi("statusFlueTemp",flue);
    setVærdi("draft",draft);
    setVærdi("fan",fan);
    setVærdi("consumptionVærdi",consumption);

    /*
     * Pellet silo
     *
     * magazine_content is supplied directly by the
     * pellet controller in kg.
     *
     * 300 kg is currently only the dashboard scale.
     * It does NOT change any burner setting.
     */
    const SILO_MAX_KG =
        Number(window.siloCapacityKg) > 0
            ? Number(window.siloCapacityKg)
            : 215;

    const siloVærdi =
        magazineContent !== null
            ? Number(magazineContent)
            : null;

    const siloVærdiElement =
        document.getElementById("magazineContent");

    const siloFillElement =
        document.getElementById("siloFill");

    const siloLevelElement =
        document.getElementById("siloLevel");

    const siloCapacityElement =
        document.getElementById("siloCapacity");

    if (siloCapacityElement) {
        siloCapacityElement.textContent =
            SILO_MAX_KG;
    }

    if (
        siloVærdiElement &&
        Number.isFinite(siloVærdi)
    ) {
        siloVærdiElement.textContent =
            siloVærdi.toFixed(0);
    }

    if (
        siloFillElement &&
        Number.isFinite(siloVærdi)
    ) {
        const level =
            Math.max(
                0,
                Math.min(
                    100,
                    (siloVærdi / SILO_MAX_KG) * 100
                )
            );

        siloFillElement.style.height =
            level.toFixed(1) + "%";

        if (siloLevelElement) {
            siloLevelElement.textContent =
                level.toFixed(0);
        }
    } else {

        if (siloVærdiElement)
            siloVærdiElement.textContent = "--";

        if (siloLevelElement)
            siloLevelElement.textContent = "--";

        if (siloFillElement)
            siloFillElement.style.height = "0%";
    }

    const status = findVærdi(v,[
        "status",
        "state",
        "burner_status"
    ]);

    const alarm = findVærdi(v,[
        "alarm",
        "alarm_text",
        "error"
    ]);

    const mode = findVærdi(v,[
        "mode",
        "operating_mode",
        "burner_mode"
    ]);

    const powerKw = findVærdi(v,[
        "power_kw",
        "power_kW",
        "effect_kw",
        "output_kw"
    ]);

    const alarmText =
        alarm !== null
            ? String(alarm).trim()
            : "";

    const alarmAktiv =
        alarmText !== "" &&
        alarmText !== "0" &&
        alarmText.toLowerCase() !== "ok" &&
        alarmText.toLowerCase() !== "none" &&
        alarmText.toLowerCase() !== "normal";

    const burnerStatusElement =
        document.getElementById("burnerStatus");

    if (burnerStatusElement) {
        burnerStatusElement.textContent =
            mode !== null &&
            mode !== undefined &&
            String(mode).trim() !== ""
                ? String(mode)
                : alarmAktiv
                    ? "Alarm"
                    : "Connected";
    }

    const burnerStatusDetailElement =
        document.getElementById("burnerStatusDetail");

    if (burnerStatusDetailElement) {
        burnerStatusDetailElement.textContent =
            `Live data • ${Object.keys(v).length} parameters`;
    }

    const statusBoilerTempElement =
        document.getElementById("statusBoilerTemp");

    if (statusBoilerTempElement) {
        statusBoilerTempElement.textContent =
            boiler !== null
                ? Number(boiler).toFixed(1)
                : "--";
    }

    const statusChuteTempElement =
        document.getElementById("statusChuteTemp");

    if (statusChuteTempElement) {
        statusChuteTempElement.textContent =
            chute !== null
                ? Number(chute).toFixed(1)
                : "--";
    }

    const statusLightElement =
        document.getElementById("statusLight");

    if (statusLightElement) {
        statusLightElement.textContent =
            light !== null
                ? Number(light).toFixed(0)
                : "--";
    }

    const statusHotWaterElement =
        document.getElementById("statusHotWater");

    if (statusHotWaterElement) {
        statusHotWaterElement.textContent =
            hotwater !== null
                ? Number(hotwater).toFixed(1)
                : "--";
    }

    /* Outdoor temperature in top bar */
    const topbarOutdoorEl =
        document.getElementById("topbarOutdoorTemp");

    if (topbarOutdoorEl) {
        const n = Number(outdoor);

        topbarOutdoorEl.textContent =
            outdoor !== null && Number.isFinite(n)
                ? `🌡️ Outdoor Temp ${n.toFixed(1)} °C`
                : "🌡️ Outdoor Temp -- °C";
    }

    /* Outdoor temperature on burner card */
    const statusOutdoorTempElement =
        document.getElementById("statusOutdoorTemp");

    if (statusOutdoorTempElement) {
        const n = Number(outdoor);

        statusOutdoorTempElement.textContent =
            outdoor !== null && Number.isFinite(n)
                ? n.toFixed(1)
                : "--";
    }

    /* Boiler return temperature on burner card */
    const returnEl =
        document.getElementById("statusReturnTemp");

    if (returnEl) {
        const n = Number(ret);

        returnEl.textContent =
            ret !== null && Number.isFinite(n)
                ? n.toFixed(1)
                : "--";
    }

    const statusPowerElement =
        document.getElementById("statusPower");

    if (statusPowerElement) {
        statusPowerElement.textContent =
            power !== null
                ? Number(power).toFixed(0)
                : "--";
    }

    const statusPowerKwElement =
        document.getElementById("statusPowerKw");

    if (statusPowerKwElement) {
        statusPowerKwElement.textContent =
            powerKw !== null
                ? Number(powerKw).toFixed(2)
                : "--";
    }

    const alarmElement =
        document.getElementById("burnerAlarm");

    if (alarmElement) {
        alarmElement.textContent =
            alarmAktiv
                ? String(alarm)
                : "None";

        alarmElement.style.color = "";
    }

    updateCleaningStatus();

    updateBurnerStatusColor();
    updateBurnerControlButton();
}


let cleaningSettings = {
    last_cleaning: null,
    interval_days: 30
};


function cleaningDaysSince(component = "grate") {
    const item = cleaningSettings.components?.[component];
    const value = item ? item.last_cleaning : component === "grate" ? cleaningSettings.last_cleaning : null;
    if (!value) return null;
    const last = Date.parse(value);
    if (!Number.isFinite(last)) return null;
    // Use server time, advanced by monotonic elapsed time, independently of browser timezone/clock.
    const anchor = cleaningSettings._receivedAt;
    const now = Number.isFinite(anchor) && Number.isFinite(Date.parse(cleaningSettings.as_of))
        ? Date.parse(cleaningSettings.as_of) + performance.now() - anchor : Date.now();
    const zone = cleaningSettings.timezone || "UTC";
    // Convert to local calendar dates before subtraction, including DST days.
    try {
        const format = new Intl.DateTimeFormat("en-CA", {timeZone: zone, year: "numeric", month: "2-digit", day: "2-digit"});
        const day = ms => {
            const parts = Object.fromEntries(format.formatToParts(new Date(ms)).map(p => [p.type, p.value]));
            return Date.UTC(Number(parts.year), Number(parts.month)-1, Number(parts.day));
        };
        return Math.max(0, Math.round((day(now) - day(last)) / 86400000));
    } catch (error) {
        return Number.isFinite(item?.cleaning_days) ? item.cleaning_days : null;
    }
}

function acceptCleaningSettings(settings) {
    const previousTimezone = cleaningSettings.timezone;
    cleaningSettings = settings;
    cleaningSettings.timezone = settings.timezone || previousTimezone || "UTC";
    cleaningSettings._receivedAt = performance.now();
}


function updateCleaningStatus() {

    const statusEl =
        document.getElementById(
            "burnerCleaningStatus"
        );

    const alarmEl =
        document.getElementById(
            "burnerAlarm"
        );

    const days =
        cleaningDaysSince();

    if (statusEl) {

        const label = name => {
            const count = cleaningDaysSince(name);
            return (name === "boiler" ? "Boiler " : "Grate ") +
                (count === null ? "—" : `${count} day${count === 1 ? "" : "s"}`);
        };
        statusEl.replaceChildren(...["boiler", "grate"].map(name => {
            const line = document.createElement("span");
            line.style.display = "block";
            line.textContent = label(name);
            return line;
        }));
        statusEl.title = ["boiler", "grate"].map(label).join("; ");
    }

    if (!alarmEl)
        return;

    const currentAlarm =
        alarmEl.textContent.trim();

    const controllerAlarmActive =
        currentAlarm !== "" &&
        currentAlarm !== "None" &&
        currentAlarm !== "Cleaning due" &&
        currentAlarm !== "⚠ Cleaning due";

    const alarmIcon =
        document.getElementById("burnerAlarmIcon");

    const alarmLabel =
        document.getElementById("burnerAlarmLabel");

    if (controllerAlarmActive) {

        alarmEl.style.color = "#ff5b5b";

        if (alarmIcon) {
            alarmIcon.textContent = "⚠";
            alarmIcon.style.display = "";
            alarmIcon.style.color = "#ff5b5b";
        }

        if (alarmLabel) {
            alarmLabel.style.display = "";
            alarmLabel.style.color = "#ff5b5b";
        }

    } else if (
        days !== null &&
        days >= Number(cleaningSettings.interval_days)
    ) {

        alarmEl.textContent = "Cleaning due";
        alarmEl.style.color = "#fbbf24";

        if (alarmIcon) {
            alarmIcon.textContent = "⚠";
            alarmIcon.style.display = "";
            alarmIcon.style.color = "#fbbf24";
        }

        if (alarmLabel)
            alarmLabel.style.display = "none";

    } else {

        alarmEl.textContent = "None";
        alarmEl.style.color = "";

        if (alarmIcon) {
            alarmIcon.textContent = "✓";
            alarmIcon.style.display = "";
            alarmIcon.style.color = "";
        }

        if (alarmLabel) {
            alarmLabel.style.display = "";
            alarmLabel.style.color = "";
        }
    }
}


async function loadCleaningSettings() {

    try {

        const response =
            await fetch(
                API + "/settings/cleaning",
                { cache: "no-store" }
            );

        if (!response.ok)
            throw new Error(response.statusText);

        acceptCleaningSettings(await response.json());

        const intervalInput =
            document.getElementById(
                "cleaningInterval"
            );

        if (intervalInput) {
            intervalInput.value =
                cleaningSettings.interval_days;
        }

        updateCleaningStatus();

    } catch(error) {

        console.error(
            "Cleaning settings:",
            error
        );
    }
}



async function saveCleaningInterval() {

    const input =
        document.getElementById(
            "cleaningInterval"
        );

    const days =
        Number(input?.value);

    if (
        !Number.isInteger(days) ||
        days < 1 ||
        days > 3650
    ) {
        alert(
            "Cleaning interval must be between 1 and 3650 days."
        );
        return;
    }

    try {

        const response =
            await fetch(
                API +
                "/settings/cleaning?interval_days=" +
                encodeURIComponent(days),
                {
                    method: "POST",
                    cache: "no-store"
                }
            );

        if (!response.ok)
            throw new Error(response.statusText);

        acceptCleaningSettings(await response.json());

        input.value =
            cleaningSettings.interval_days;

        updateCleaningStatus();

    } catch(error) {

        console.error(
            "Save cleaning interval:",
            error
        );

        alert(
            "Could not save cleaning interval."
        );
    }
}


function confirmRegisterCleaning() {
    openCleaningDetails();
}


async function registerCleaning(target = "grate") {
    // The previous backend accepts /cleaning but cannot classify its target.
    // Never send a new-style registration until the analysis API is available.
    if (!cleaningAnalysis?.components?.boiler || !cleaningAnalysis?.components?.grate) return;
    if (!confirm("Register " + (target === "both" ? "boiler and grate" : target) + " cleaning now?")) return;
    cleaningRegistrationPending = true;
    updateCleaningActionButtons();
    try {
        const response = await fetch(API + "/cleaning?target=" + encodeURIComponent(target), {
            method: "POST", cache: "no-store"
        });
        if (!response.ok) throw new Error(response.statusText);
        acceptCleaningSettings(await response.json());
        updateCleaningStatus();
        await loadCleaningAnalysis(true);
        writeFrontendLog("BURNER", "Cleaning", target + " cleaning registered");
    } catch (error) {
        alert("Could not register cleaning. Please try again.");
    } finally {
        cleaningRegistrationPending = false;
        updateCleaningActionButtons();
    }
}


let cleaningAnalysis = null;
let cleaningAnalysisLoading = false;
let cleaningAnalysisRequest = null;
let cleaningRegistrationPending = false;

function updateCleaningActionButtons() {
    const ready = cleaningAnalysis?.components?.boiler && cleaningAnalysis?.components?.grate && !cleaningRegistrationPending;
    document.querySelectorAll("#cleaningDetails [data-clean-target]").forEach(button => button.disabled = !ready);
}

function renderCleaningIndicator() {
    document.querySelectorAll(".cleaning-indicator").forEach(indicator => {
        for (const name of ["boiler", "grate"]) {
            const data = cleaningAnalysis?.components?.[name];
            const row = indicator.querySelector('[data-component="' + name + '"]');
            const hasPercent = Number.isFinite(data?.percent);
            row.dataset.status = data?.status || "learning";
            const calibration = data?.calibration;
            row.querySelector(".cleaning-value").textContent = hasPercent ? data.percent + "%" + (data.retained ? "*" : "")
                : data?.status === "check" ? "Check" : cleaningAnalysis?.unavailable ? "Unavailable"
                : calibration?.expired ? "No reference"
                : calibration ? "Calibrating " + calibration.stable_blocks + "/" + calibration.required_blocks
                : data?.status === "waiting" ? "Waiting data" : "Learning";
            const bar = row.querySelector(".cleaning-bar");
            const fill = hasPercent ? data.percent : calibration?.progress_percent || 0;
            bar.style.setProperty("--cleaning-fill", fill + "%");
            row.title = data?.reason || "Waiting for reliable cleaning analysis";
        }
    });
}

async function loadCleaningAnalysis(force = false) {
    if (cleaningAnalysisRequest) {
        await cleaningAnalysisRequest;
        if (!force) return;
    }
    cleaningAnalysisRequest = fetchCleaningAnalysis();
    try { await cleaningAnalysisRequest; }
    finally { cleaningAnalysisRequest = null; }
}

async function fetchCleaningAnalysis() {
    cleaningAnalysisLoading = true;
    await loadCleaningSettings();
    try {
        const response = await fetch(API + "/cleaning/analysis", {cache: "no-store"});
        if (!response.ok) throw new Error(response.statusText);
        cleaningAnalysis = await response.json();
    } catch (error) {
        cleaningAnalysis = {unavailable:true};
    } finally {
        cleaningAnalysisLoading = false;
        renderCleaningIndicator();
        if (document.getElementById("cleaningDetails")?.open) renderCleaningDetails();
    }
}

function renderCleaningDetails() {
    updateCleaningActionButtons();
    const content = document.getElementById("cleaningDetailsContent");
    content.replaceChildren();
    const line = (parent, text, tag = "p") => {
        const element = document.createElement(tag);
        element.textContent = text;
        parent.appendChild(element);
        return element;
    };
    const temp = value => Number.isFinite(value) ? Math.round(value) + " °C" : "Learning";
    const date = value => value ? new Date(value).toLocaleString() : "Not registered";
    for (const [name, label] of [["boiler", "Boiler · Flue Gas Temperature"], ["grate", "Grate · Chute Temperature"]]) {
        const data = cleaningAnalysis?.components?.[name];
        const section = document.createElement("section");
        content.appendChild(section);
        line(section, label, "h3");
        if (cleaningAnalysis?.unavailable) {
            line(section, "Analysis unavailable. Please try again shortly.");
            continue;
        }
        line(section, "Reference: " + temp(data?.reference_c) + " · Corrected current: " + temp(data?.corrected_current_c));
        line(section, "Change from reference: " + (Number.isFinite(data?.drift_c) ? Math.round(data.drift_c) + " °C" : "Learning") +
            " · Trend: " + (Number.isFinite(data?.trend_c_per_day) ? data.trend_c_per_day.toFixed(1) + " °C/day" : "Not enough reliable data"));
        const prediction = data?.forecast;
        line(section, "Next cleaning: " + (data?.status === "recommended" ? "Recommended after inspection"
            : prediction ? "Approximately " + prediction.earliest_days + "–" + prediction.latest_days + " days"
            : "No reliable forecast yet"));
        line(section, "Last cleaned: " + date(cleaningSettings.components?.[name]?.last_cleaning));
        const days = cleaningDaysSince(name);
        line(section, "Cleaning Days: " + (days === null ? "Not registered" : `${days} day${days === 1 ? "" : "s"}`));
        line(section, data?.reason || "Calibrating");
        if (Number.isFinite(data?.measurement_percent)) line(section, "Current matched temperature index: " + data.measurement_percent + "%");
        if (data?.retained) line(section, "* Retained advisory index since last documented cleaning; not a current soot measurement.");
        if (data?.calibration) {
            const progress = data.calibration;
            line(section, "Calibrating: " + progress.stable_blocks + "/" + progress.required_blocks +
                " stable ten-minute measurements · " + progress.elapsed_hours.toFixed(1) + "/" +
                progress.required_hours + " hours (" + progress.progress_percent + "%). " +
                "Source: " + progress.sensor + ".");
        }
        if (Number.isFinite(data?.advisory_rise_c)) line(section,
            "Index scale: 100% at a sustained corrected rise of " + data.advisory_rise_c +
            " °C (advisory default; not a safety limit). Inspect before deciding to clean.");
        if (data?.normalized_for) line(section, "Matched conditions: " + data.normalized_for.join(", ") +
            " · Reference blocks: " + data.reference_blocks + " · Comparable blocks: " + data.comparable_blocks);
        if (data?.influences) {
            const associations = Object.entries(data.influences).filter(([,value]) => Number.isFinite(value));
            if (associations.length) line(section, "Observed associations (correlation, not causation): " +
                associations.map(([key,value]) => key + " " + value.toFixed(1)).join("; "));
        }
    }
    if (cleaningAnalysis?.chute_warning) {
        const warning = line(content, cleaningAnalysis.chute_warning.message);
        warning.className = "cleaning-safety-warning";
        warning.setAttribute("role", "alert");
    }
    line(content, "Percentages are the highest validated advisory temperature-drift index since the last cleaning, not measured soot. The current corrected temperature may rise or fall. Startup and unstable operation are excluded; runtime is inferred from power history. Existing controller alarms always apply.");
    line(content, "Cleaning history", "h3");
    const history = cleaningAnalysis?.history || cleaningSettings.history || [];
    if (!history.length) line(content, "No classified cleaning registered.");
    for (const event of [...history].reverse()) {
        line(content, date(event.at) + " · " + (event.target === "both" ? "Boiler and Grate" : event.target) +
            (event.note ? " · " + event.note : ""));
    }
}

function openCleaningDetails() {
    const dialog = document.getElementById("cleaningDetails");
    if (!dialog) return;
    renderCleaningDetails();
    if (!dialog.open) dialog.showModal();
    loadCleaningAnalysis();
}


function makeSettingsCardCollapsible(
    card,
    storageKey
) {

    if (!card || card.dataset.collapsibleReady)
        return;

    const header =
        card.querySelector(":scope > .card-header");

    if (!header)
        return;

    const children =
        Array.from(card.children);

    const content =
        document.createElement("div");

    content.className =
        "collapsible-card-content";

    for (const child of children) {

        if (child !== header)
            content.appendChild(child);
    }

    card.appendChild(content);

    header.classList.add(
        "collapsible-card-header"
    );

    const toggle =
        document.createElement("button");

    toggle.type = "button";
    toggle.className =
        "collapsible-card-toggle";

    toggle.setAttribute(
        "aria-label",
        "Expand or collapse"
    );

    header.appendChild(toggle);

    let collapsed = false;

    try {
        collapsed =
            localStorage.getItem(storageKey) ===
            "collapsed";
    } catch (_) {}

    function render() {

        content.classList.toggle(
            "collapsed",
            collapsed
        );

        toggle.textContent =
            collapsed ? "▶" : "▼";

        toggle.setAttribute(
            "aria-expanded",
            collapsed ? "false" : "true"
        );
    }

    function changeState(event) {

        if (event)
            event.stopPropagation();

        collapsed = !collapsed;

        try {
            localStorage.setItem(
                storageKey,
                collapsed
                    ? "collapsed"
                    : "expanded"
            );
        } catch (_) {}

        render();
    }

    header.addEventListener(
        "click",
        changeState
    );

    toggle.addEventListener(
        "click",
        changeState
    );

    card.dataset.collapsibleReady = "1";

    render();
}


function initializeCollapsibleSettingsCards() {

    const allTitles =
        Array.from(
            document.querySelectorAll(
                ".card-title"
            )
        );

    const userSettingsTitle =
        allTitles.find(
            element =>
                element.textContent
                    .trim()
                    .toLowerCase() ===
                "user settings"
        );

    if (userSettingsTitle) {

        const userSettingsCard =
            userSettingsTitle.closest(
                ".card"
            );

        makeSettingsCardCollapsible(
            userSettingsCard,
            "woodyUserSettingsCollapsed"
        );
    }



    // Advanced Timer is generated dynamically.
    const advancedTimer =
        document.getElementById(
            "advancedTimerCard"
        );

    if (advancedTimer) {
        makeSettingsCardCollapsible(
            advancedTimer,
            "woodyAdvancedTimerCollapsed"
        );
    }

    // Controller Parameters is static HTML.
    const titles =
        Array.from(
            document.querySelectorAll(
                ".card-title"
            )
        );

    const controllerTitle =
        titles.find(
            element =>
                element.textContent
                    .trim()
                    .toLowerCase() ===
                "controller parameters"
        );

    if (controllerTitle) {

        const controllerCard =
            controllerTitle.closest(".card");

        makeSettingsCardCollapsible(
            controllerCard,
            "woodyControllerParametersCollapsed"
        );
    }
}



