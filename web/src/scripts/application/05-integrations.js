function updateHomeAssistantUI(data) {

    if (!data)
        return;

    const url =
        document.getElementById(
            "homeAssistantUrl"
        );

    const entity =
        document.getElementById(
            "homeAssistantIndoorEntity"
        );

    const token =
        document.getElementById(
            "homeAssistantToken"
        );

    const status =
        document.getElementById(
            "homeAssistantStatus"
        );

    const temperature =
        document.getElementById(
            "homeAssistantTemperature"
        );

    if (
        url &&
        document.activeElement !== url
    ) {
        url.value =
            data.url || "";
    }

    if (
        entity &&
        document.activeElement !== entity
    ) {
        entity.value =
            data.indoor_temperature_entity || "";
    }

    if (token) {

        token.placeholder =
            data.token_configured
                ? "Token configured — leave blank to keep"
                : "Enter long-lived access token";
    }

    const ha =
        data.status || data;

    homeAssistantIndoorTemperature =
        (
            ha.connected &&
            ha.temperature !== null &&
            ha.temperature !== undefined
        )
            ? Number(ha.temperature)
            : null;

    if (
        typeof renderLiveParameters === "function"
        && liveData
        && Object.keys(liveData).length
    ) {
        renderLiveParameters();
    }

    if (status) {

        if (!ha.configured) {

            status.textContent =
                "Not configured";

            status.style.color =
                "var(--muted)";

        } else if (ha.connected) {

            status.textContent =
                "Connected";

            status.style.color =
                "var(--green)";

        } else {

            status.textContent =
                "Offline";

            status.style.color =
                "var(--red)";
        }
    }

    if (temperature) {

        if (
            ha.connected &&
            ha.temperature !== null &&
            ha.temperature !== undefined
        ) {

            temperature.textContent =
                `Indoor temperature: ${Number(
                    ha.temperature
                ).toFixed(1)} ${ha.unit || "°C"}`;

        } else {

            temperature.textContent =
                ha.error
                    ? `Indoor temperature: -- · ${ha.error}`
                    : "Indoor temperature: --";
        }
    }
}



function updateMqttUI(data) {

    const enabled =
        document.getElementById(
            "mqttEnabled"
        );

    const broker =
        document.getElementById(
            "mqttBroker"
        );

    const port =
        document.getElementById(
            "mqttPort"
        );

    const username =
        document.getElementById(
            "mqttUsername"
        );

    const topic =
        document.getElementById(
            "mqttTopic"
        );

    const password =
        document.getElementById(
            "mqttPassword"
        );

    const status =
        document.getElementById(
            "mqttConnectionStatus"
        );

    const info =
        document.getElementById(
            "mqttConnectionInfo"
        );

    if (enabled)
        enabled.checked =
            !!data.enabled;

    if (broker)
        broker.value =
            data.broker || "";

    if (port)
        port.value =
            data.port || 1883;

    if (username)
        username.value =
            data.username || "";

    if (topic)
        topic.value =
            data.topic || "woodymonitor";

    if (password)
        password.value = "";

    if (status) {

        if (!data.enabled) {

            status.textContent =
                "Disabled";

            status.style.color =
                "var(--muted)";

        } else if (data.connected) {

            status.textContent =
                "Connected";

            status.style.color =
                "var(--green)";

        } else {

            status.textContent =
                "Disconnected";

            status.style.color =
                "var(--red)";
        }
    }

    if (info) {

        const endpoint =
            data.broker
                ? `${data.broker}:${data.port}`
                : "No broker configured";

        const passwordState =
            data.password_set
                ? "Password configured"
                : "No password configured";

        info.textContent =
            `${endpoint} · ${passwordState}`;
    }
}


async function loadMqttSettings() {

    try {

        const response =
            await fetch(
                API + "/settings/mqtt",
                {
                    cache: "no-store"
                }
            );

        if (!response.ok)
            throw new Error(
                "Could not load MQTT settings"
            );

        const data =
            await response.json();

        updateMqttUI(data);

    } catch (error) {

        console.error(
            "MQTT settings:",
            error
        );

        const status =
            document.getElementById(
                "mqttConnectionStatus"
            );

        if (status) {

            status.textContent =
                "Unavailable";

            status.style.color =
                "var(--red)";
        }
    }
}


function getMqttFormValues() {

    return {
        enabled:
            document.getElementById(
                "mqttEnabled"
            )?.checked ?? true,

        broker:
            document.getElementById(
                "mqttBroker"
            )?.value.trim() || "",

        port:
            document.getElementById(
                "mqttPort"
            )?.value || "1883",

        username:
            document.getElementById(
                "mqttUsername"
            )?.value || "",

        password:
            document.getElementById(
                "mqttPassword"
            )?.value || "",

        topic:
            document.getElementById(
                "mqttTopic"
            )?.value.trim() ||
            "woodymonitor"
    };
}


async function saveMqttSettings() {

    const values =
        getMqttFormValues();

    try {

        const response =
            await fetch(
                API + "/settings/mqtt",
                {
                    method: "POST",
                    headers: {
                        "Content-Type":
                            "application/json"
                    },
                    body: JSON.stringify(
                        values
                    )
                }
            );

        if (!response.ok)
            throw new Error(
                await response.text()
            );

        const data =
            await response.json();

        updateMqttUI(data);

        /*
         * Connection is asynchronous. Refresh after
         * the MQTT callback has had time to run.
         */
        setTimeout(
            loadMqttSettings,
            1200
        );

    } catch (error) {

        alert(
            "MQTT settings could not be saved."
        );

        console.error(error);
    }
}


async function testMqttConnection() {

    const values =
        getMqttFormValues();

    const status =
        document.getElementById(
            "mqttConnectionStatus"
        );

    if (status) {

        status.textContent =
            "Testing...";

        status.style.color =
            "var(--muted)";
    }

    try {

        const response =
            await fetch(
                API + "/settings/mqtt/test",
                {
                    method: "POST",
                    cache: "no-store",
                    headers: {
                        "Content-Type":
                            "application/json"
                    },
                    body: JSON.stringify({
                        broker:
                            values.broker,
                        port:
                            values.port,
                        username:
                            values.username,
                        password:
                            values.password
                    })
                }
            );

        if (!response.ok)
            throw new Error(
                await response.text()
            );

        const data =
            await response.json();

        if (status) {

            if (data.connected) {

                status.textContent =
                    "Connection successful";

                status.style.color =
                    "var(--green)";

            } else {

                status.textContent =
                    "Connection failed";

                status.style.color =
                    "var(--red)";
            }
        }

        if (!data.connected) {

            alert(
                "MQTT connection failed: " +
                (
                    data.error ||
                    "Unknown error"
                )
            );
        }

    } catch (error) {

        if (status) {

            status.textContent =
                "Connection failed";

            status.style.color =
                "var(--red)";
        }

        alert(
            "MQTT connection test failed."
        );

        console.error(error);
    }
}


async function loadHomeAssistantSettings() {

    try {

        const response =
            await fetch(
                API + "/settings/home-assistant",
                {
                    cache: "no-store"
                }
            );

        if (!response.ok)
            throw new Error(
                "Could not load Home Assistant settings"
            );

        const data =
            await response.json();

        updateHomeAssistantUI(
            data
        );

    } catch (error) {

        console.error(
            "Home Assistant settings:",
            error
        );
    }
}


async function saveHomeAssistantSettings() {

    const url =
        document.getElementById(
            "homeAssistantUrl"
        )?.value.trim() || "";

    const entity =
        document.getElementById(
            "homeAssistantIndoorEntity"
        )?.value.trim() || "";

    const tokenInput =
        document.getElementById(
            "homeAssistantToken"
        );

    const token =
        tokenInput?.value.trim() || "";

    const params =
        new URLSearchParams({
            url: url,
            indoor_temperature_entity:
                entity,
            token: token
        });

    try {

        const response =
            await fetch(
                API +
                "/settings/home-assistant?" +
                params.toString(),
                {
                    method: "POST"
                }
            );

        if (!response.ok)
            throw new Error(
                await response.text()
            );

        const data =
            await response.json();

        if (tokenInput)
            tokenInput.value = "";

        updateHomeAssistantUI(
            data
        );

    } catch (error) {

        alert(
            "Home Assistant settings could not be saved."
        );

        console.error(error);
    }
}


async function testHomeAssistantConnection() {

    try {

        const response =
            await fetch(
                API +
                "/settings/home-assistant/test",
                {
                    method: "POST",
                    cache: "no-store"
                }
            );

        if (!response.ok)
            throw new Error(
                await response.text()
            );

        const data =
            await response.json();

        updateHomeAssistantUI(
            data
        );

    } catch (error) {

        alert(
            "Home Assistant connection test failed."
        );
    }
}


async function loadTimezoneSettings() {

    const select =
        document.getElementById("timezoneSetting");

    const info =
        document.getElementById("timezoneInfo");

    if (!select)
        return;

    try {

        const result =
            await api("/settings/timezone");

        if (!result)
            return;

        const timezone =
            result.timezone ||
            "Europe/Copenhagen";

        /*
         * The backend may provide the complete timezone list.
         * Load it separately so the interface works for other
         * installations around the world.
         */
        try {

            const zones =
                await api("/settings/timezones");

            if (
                zones &&
                Array.isArray(zones.timezones)
            ) {

                select.innerHTML = "";

                zones.timezones.forEach(zone => {

                    const option =
                        document.createElement("option");

                    option.value = zone;
                    option.textContent = zone;

                    if (zone === timezone)
                        option.selected = true;

                    select.appendChild(option);
                });
            }

        } catch (zoneError) {

            console.warn(
                "Could not load timezone list:",
                zoneError
            );

            select.value = timezone;
        }

        updateTimezoneInfo(result);

    } catch (error) {

        console.error(
            "Timezone settings:",
            error
        );

        if (info) {

            info.textContent =
                "Could not load timezone settings.";
        }
    }
}


function updateTimezoneInfo(data) {

    const info =
        document.getElementById("timezoneInfo");

    if (!info)
        return;

    const timezone =
        data.timezone ||
        "Europe/Copenhagen";

    const offset =
        data.utc_offset ||
        "";

    const dst =
        data.dst === true ||
        data.dst_active === true;

    const localTime =
        data.local_time ||
        "";

    let text =
        `Current timezone: ${timezone}`;

    if (offset)
        text += ` · UTC${offset}`;

    if (dst)
        text += " · Daylight saving time active";

    else
        text += " · Standard time active";

    if (localTime)
        text += ` · ${localTime}`;

    info.textContent = text;
}


async function saveTimezoneSettings() {

    const select =
        document.getElementById("timezoneSetting");

    const info =
        document.getElementById("timezoneInfo");

    if (!select)
        return;

    const timezone =
        select.value;

    if (!timezone)
        return;

    try {

        const response =
            await fetch(
                API +
                "/settings/timezone?timezone_name=" +
                encodeURIComponent(timezone),
                {
                    method: "POST",
                    cache: "no-store"
                }
            );

        if (!response.ok)
            throw new Error(
                `${response.status} ${response.statusText}`
            );

        const result =
            await response.json();

        updateTimezoneInfo(result);

        /*
         * Reload the dashboard/history so all period
         * calculations immediately use the new timezone.
         */
        await loadTimezoneSettings();

        if (typeof updateDashboard === "function")
            updateDashboard();

        if (typeof updateHistoryChart === "function")
            updateHistoryChart();

    } catch (error) {

        console.error(
            "Save timezone:",
            error
        );

        alert(
            "Could not save timezone."
        );
    }
}


async function loadPelletPrice() {

    const input =
        document.getElementById("pelletPrice");

    if (!input)
        return;

    try {

        const result =
            await api("/settings/pellet-price");

        if (
            result &&
            Number.isFinite(Number(result.price_per_kg))
        ) {
            input.value =
                Number(result.price_per_kg).toFixed(2);
        }

    } catch (error) {

        console.error(
            "Pellet price:",
            error
        );
    }
}


async function savePelletPrice() {

    const input =
        document.getElementById("pelletPrice");

    if (!input)
        return;

    const price =
        Number(input.value);

    if (
        !Number.isFinite(price) ||
        price < 0 ||
        price > 100
    ) {

        alert(
            "Enter a pellet price between 0 and 100 per kg."
        );

        return;
    }

    try {

        const response =
            await fetch(
                API +
                "/settings/pellet-price?price=" +
                encodeURIComponent(price),
                {
                    method: "POST",
                    cache: "no-store"
                }
            );

        if (!response.ok)
            throw new Error(
                `${response.status} ${response.statusText}`
            );

        const result =
            await response.json();

        input.value =
            Number(result.price_per_kg).toFixed(2);

        await updatePelletChart();

    } catch (error) {

        console.error(
            "Save pellet price:",
            error
        );

        alert(
            "Could not save pellet price."
        );
    }
}



function updatePelletHistoryFilename() {

    const input =
        document.getElementById(
            "pelletHistoryFile"
        );

    const label =
        document.getElementById(
            "pelletHistoryFilename"
        );

    if (!label)
        return;

    if (
        input &&
        input.files &&
        input.files.length
    ) {

        label.textContent =
            input.files[0].name;

    } else {

        label.textContent =
            "No file selected";
    }
}


function downloadPelletHistoryTemplate() {
    window.location.href =
        API + "/settings/pellet-history/template";
}

async function importPelletHistory() {
    const input =
        document.getElementById("pelletHistoryFile");

    const status =
        document.getElementById(
            "pelletHistoryImportStatus"
        );

    if (!input || !input.files || !input.files.length) {
        status.textContent =
            "Select a CSV file first.";
        return;
    }

    const file = input.files[0];

    status.textContent = "Importing...";

    try {
        const response = await fetch(
            API + "/settings/pellet-history/import",
            {
                method: "POST",
                headers: {
                    "Content-Type": "text/csv"
                },
                body: file
            }
        );

        const result = await response.json();

        if (!response.ok) {
            throw new Error(
                result.detail || "Import failed"
            );
        }

        status.textContent =
            "Import completed: " +
            result.imported +
            " records, " +
            result.total_kg +
            " kg (" +
            result.from +
            " to " +
            result.to +
            ").";

        input.value = "";
        updatePelletHistoryFilename();

    } catch (error) {
        status.textContent =
            "Import failed: " + error.message;
    }
}

