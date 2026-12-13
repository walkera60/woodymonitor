const controllerNames = {

    boiler_temp_set: "Boiler temperature",
    boiler_temp_min: "Minimum boiler temperature",
    boiler_temp_diff_down: "Boiler difference down",
    boiler_temp_diff_up: "Boiler difference up",

    hotwater_temp_set: "Hot water temperature",
    hotwater_temp_diff: "Hot water difference",
    chute_temp_max: "Maximum chute temperature",

    min_power: "Minimum power",
    max_power: "Maximum power",

    regulator_P: "Regulator P",
    regulator_I: "Regulator I",
    regulator_D: "Regulator D",

    feeder_low: "Feeder low",
    feeder_high: "Feeder high",
    feed_per_minute: "Feed per minute",
    feeder_capacity: "Feeder capacity",
    feeder_capacity_min: "Minimum feeder capacity",
    feeder_capacity_max: "Maximum feeder capacity",

    blower_low: "Blower low",
    blower_mid: "Blower medium",
    blower_high: "Blower high",
    blower_cleaning: "Cleaning blower",
    blower_off_time: "Blower off time",

    blower_corr_low: "Blower correction low",
    blower_corr_mid: "Blower correction medium",
    blower_corr_high: "Blower correction high",

    oxygen_regulation: "Oxygen regulation",
    oxygen_low: "Oxygen low",
    oxygen_mid: "Oxygen medium",
    oxygen_high: "Oxygen high",
    oxygen_gain: "Oxygen gain",

    oxygen_corr_10: "Oxygen correction 10%",
    oxygen_corr_50: "Oxygen correction 50%",
    oxygen_corr_100: "Oxygen correction 100%",
    oxygen_corr_interval: "Oxygen correction interval",

    oxygen_regulation_P: "Oxygen regulator P",
    oxygen_regulation_D: "Oxygen regulator D",

    cleaning_interval: "Cleaning interval",
    cleaning_time: "Cleaning time",

    comp_clean_interval: "Compressor cleaning interval",
    comp_clean_time: "Compressor cleaning time",
    comp_clean_blower: "Compressor cleaning blower",
    comp_clean_wait: "Compressor cleaning wait",

    time_minutes: "Controller time",

    timer_heating_period: "Heating period",
    timer_heating_start_1: "Heating start 1",
    timer_heating_start_2: "Heating start 2",
    timer_heating_start_3: "Heating start 3",
    timer_heating_start_4: "Heating start 4",

    timer_hotwater_period: "Hot water period",
    timer_hotwater_start_1: "Hot water start 1",
    timer_hotwater_start_2: "Hot water start 2",
    timer_hotwater_start_3: "Hot water start 3",

    autocalculation: "Automatic calculation",
    light_required: "Required light",
    language: "Language"
};


const controllerGroups = {

    Temperatures: "Temperatures",
    Power: "Power / regulation",
    Feeder: "Feeder",
    Blower: "Blower",
    Oxygen: "Oxygen",
    Cleaning: "Cleaning",
    Timers: "Timers",
    System: "System"
};


function controllerIsTime(parameter) {

    return (
        parameter === "time_minutes" ||
        parameter.startsWith("timer_")
    );
}


function controllerInput(item) {

    const id =
        `controller-${item.id}`;

    if (controllerIsTime(item.id)) {

        return `
            <input
                id="${id}"
                class="controller-setting-input"
                type="text"
                value="${item.value}"
                placeholder="HH;MM"
                inputmode="numeric"
            >
        `;
    }

    return `
        <input
            id="${id}"
            class="controller-setting-input"
            type="number"
            value="${item.value}"
            min="${item.min}"
            max="${item.max}"
            step="${item.step}"
        >
    `;
}


function renderControllerSettings(result) {

    const settings =
        Array.isArray(result.settings)
            ? result.settings
            : [];

    editableControllerSettings = new Map(
        settings.map(item => [item.id, item])
    );

    renderLiveParameters();
}


async function loadControllerSettings() {

    const status =
        document.getElementById(
            "controllerSettingsStatus"
        );

    try {

        const response =
            await fetch(
                "/api/v1/controller/settings",
                {
                    cache:"no-store"
                }
            );

        const result =
            await response.json();

        if (!response.ok) {

            throw new Error(
                result.detail ||
                `${response.status} ${response.statusText}`
            );
        }

        renderControllerSettings(result);

    } catch(error) {

        console.error(
            "Controller settings:",
            error
        );

        if (status) {

            status.textContent =
                "Could not load controller settings: " +
                error.message;

            status.classList.add(
                "controller-setting-error"
            );
        }
    }
}



function toggleControllerParameter(parameter) {

    const editor =
        document.getElementById(
            `controller-editor-${parameter}`
        );

    const icon =
        document.getElementById(
            `controller-expand-${parameter}`
        );

    if (!editor)
        return;

    const opening = editor.hidden;

    editor.hidden = !opening;

    if (icon)
        icon.textContent = opening ? "⌄" : "›";

    if (opening) {
        const input =
            document.getElementById(
                `controller-${parameter}`
            );

        if (input) {
            setTimeout(() => input.focus(), 0);
        }
    }
}


async function saveControllerSetting(parameter) {

    const input =
        document.getElementById(
            `controller-${parameter}`
        );

    const button =
        document.getElementById(
            `controller-save-${parameter}`
        );

    const info =
        document.getElementById(
            `controller-info-${parameter}`
        );

    if (!input)
        return;

    let value =
        String(input.value).trim();

    if (!value) {

        if (info)
            info.textContent =
                "Value is required";

        return;
    }

    /*
     * Validate numeric controller limits.
     * Limits are only shown when the entered value is invalid.
     */
    if (!controllerIsTime(parameter)) {

        const numericValue = Number(value);
        const min = Number(input.min);
        const max = Number(input.max);

        if (
            !Number.isFinite(numericValue) ||
            numericValue < min ||
            numericValue > max
        ) {
            if (info) {
                info.textContent =
                    `Allowed range: ${input.min} – ${input.max}`;

                info.className =
                    "controller-setting-info controller-setting-error";
            }

            return;
        }
    }

    /*
     * Timer values are entered as HH;MM.
     * PellMon transformations.py converts these to minutes
     * before the serial payload is generated.
     */
    if (controllerIsTime(parameter)) {

        if (!/^\d{1,2}[;:]\d{2}$/.test(value)) {

            if (info)
                info.textContent =
                    "Use HH;MM";

            return;
        }

        value =
            value.replace(":", ";");
    }

    button.disabled = true;
    button.textContent = "...";

    if (info)
        info.textContent =
            "Sending...";

    try {

        const response =
            await fetch(
                `/api/v1/controller/settings/${encodeURIComponent(parameter)}?value=${encodeURIComponent(value)}`,
                {
                    method:"POST",
                    cache:"no-store"
                }
            );

        const result =
            await response.json();

        if (!response.ok) {

            throw new Error(
                result.detail ||
                `${response.status} ${response.statusText}`
            );
        }

        if (
            result.value !== null &&
            result.value !== undefined
        ) {
            input.value =
                result.value;
        }

        const cachedSetting =
            editableControllerSettings.get(parameter);

        if (cachedSetting) {
            cachedSetting.value =
                result.value ?? value;
        }

        /*
         * magazine_content changes are recorded in normal history.
         * Do not store a separate refill timestamp in the browser.
         */

        if (info) {

            info.textContent =
                `Saved ✓ · Controller: ${result.value ?? value}`;

            info.className =
                "controller-setting-info controller-setting-success";
        }

        await loadLive();

    } catch(error) {

        console.error(
            "Controller setting:",
            error
        );

        if (info) {

            info.textContent =
                "Not saved · " +
                error.message;

            info.className =
                "controller-setting-info controller-setting-error";
        }

    } finally {

        button.disabled = false;
        button.textContent = "Save";
    }
}





async function saveSiloRefill() {
    const input = document.getElementById("siloRefillKg");
    const button = document.getElementById("siloRefillSave");
    const status = document.getElementById("siloRefillStatus");
    const kg = Number(input.value);

    if (!input.value.trim() || !Number.isFinite(kg) || kg < 0) {
        status.textContent = "Indtast en gyldig beholdning i kg.";
        return;
    }

    button.disabled = true;
    status.textContent = "Gemmer...";

    try {
        const url = "/api/v1/controller/settings/magazine_content?value="
            + encodeURIComponent(kg) + "&refill=true";
        const response = await fetch(url, {
            method: "POST", cache: "no-store"
        });
        const result = await response.json();
        if (!response.ok) {
            throw new Error(result.detail || "Controller afviste værdien");
        }
        const confirmedKg = Number(result.value);
        const shownKg = Number.isFinite(confirmedKg) ? confirmedKg : kg;
        if (result.refill_recorded) {
            status.textContent = "Gemt: " + shownKg.toFixed(1) + " kg · genopfyldning registreret";
            input.value = "";
        } else if (result.refill_pending) {
            status.textContent = "Påfyldning sendt; afventer stabile controlleraflæsninger.";
            input.value = "";
        } else if (result.refill_pending) {
            status.textContent = "Påfyldning sendt; afventer stabile controlleraflæsninger.";
            input.value = "";
        } else {
            status.textContent = "Indhold gemt, men genopfyldning ikke registreret: "
                + (result.refill_error || "controllerens aflæsning kunne ikke bekræftes");
        }
        await loadLive();
        await updateSiloForecast();
    } catch (error) {
        status.textContent = "Ikke gemt: " + error.message;
    } finally {
        button.disabled = false;
    }
}

