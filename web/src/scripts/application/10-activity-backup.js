function updateAutoUpdateButtons() {

    const historyButton =
        document.getElementById(
            "historyAutoUpdateButton"
        );

    const pelletButton =
        document.getElementById(
            "pelletAutoUpdateButton"
        );

    if (historyButton) {

        historyButton.textContent =
            "Auto update: " +
            (historyAutoUpdate ? "On" : "Off");

        historyButton.classList.toggle(
            "active",
            historyAutoUpdate
        );
    }

    if (pelletButton) {

        pelletButton.textContent =
            "Auto update: " +
            (pelletAutoUpdate ? "On" : "Off");

        pelletButton.classList.toggle(
            "active",
            pelletAutoUpdate
        );
    }
}


function toggleHistoryAutoUpdate() {

    historyAutoUpdate =
        !historyAutoUpdate;

    localStorage.setItem(
        "woodyHistoryAutoUpdate",
        historyAutoUpdate
            ? "true"
            : "false"
    );

    updateAutoUpdateButtons();

    if (
        historyAutoUpdate &&
        !historyStart &&
        !historyEnd
    ) {
        updateHistoryChart();
    }
}


function togglePelletAutoUpdate() {

    pelletAutoUpdate =
        !pelletAutoUpdate;

    localStorage.setItem(
        "woodyPelletAutoUpdate",
        pelletAutoUpdate
            ? "true"
            : "false"
    );

    updateAutoUpdateButtons();

    if (
        pelletAutoUpdate &&
        !consumptionStart &&
        !consumptionEnd
    ) {
        updatePelletChart();
    }
}


async function runGraphAutoUpdate() {

    const activePage =
        document.querySelector(
            ".page.active"
        );

    if (!activePage)
        return;

    if (
        activePage.id === "page-dashboard" &&
        historyAutoUpdate &&
        !historyStart &&
        !historyEnd &&
        !historyAutoUpdateRunning
    ) {

        historyAutoUpdateRunning = true;

        try {

            await updateHistoryChart();

        } finally {

            historyAutoUpdateRunning = false;
        }
    }

    if (
        activePage.id === "page-consumption" &&
        pelletAutoUpdate &&
        !consumptionStart &&
        !consumptionEnd &&
        !pelletAutoUpdateRunning
    ) {

        pelletAutoUpdateRunning = true;

        try {

            await updatePelletChart();

        } finally {

            pelletAutoUpdateRunning = false;
        }
    }
}



function formatActivityTime(timestamp) {

    try {

        return new Date(timestamp).toLocaleString(
            "en-GB",
            {
                day:"2-digit",
                month:"2-digit",
                year:"numeric",
                hour:"2-digit",
                minute:"2-digit",
                second:"2-digit"
            }
        );

    } catch {

        return timestamp;
    }
}



function activityTypeLabel(type) {

    const labels = {
        SETTING: "SETTINGS",
        BURNER: "BURNER",
        ALARM: "ALARM",
        CONTROLLER: "CONTROLLER",
        MQTT: "MQTT",
        NETWORK: "NETWORK",
        SYSTEM: "SYSTEM",
        HOUSE: "HOUSE"
    };

    return labels[type] || type || "OTHER";
}


function activityTypeClass(type) {

    const classes = {
        SETTING: "activity-type-setting",
        BURNER: "activity-type-burner",
        ALARM: "activity-type-alarm",
        CONTROLLER: "activity-type-controller",
        MQTT: "activity-type-mqtt",
        NETWORK: "activity-type-network",
        SYSTEM: "activity-type-system",
        HOUSE: "activity-type-system"
    };

    return classes[type] || "activity-type-other";
}


let activityLogPending = false;
async function loadActivityLog() {
    if (activityLogPending) return;

    const container =
        document.getElementById("activityLog");

    if (!container)
        return;

    activityLogPending = true;
    try {

        const response =
            await fetch(
                "/api/v1/log?limit=500",
                {
                    signal: AbortSignal.timeout(15000),
                    cache:"no-store"
                }
            );

        const result =
            await response.json();

        if (!response.ok)
            throw new Error(
                result.detail ||
                response.statusText
            );

        const filter =
            document.getElementById(
                "logFilter"
            )?.value || "";

        const entries =
            (result.entries || [])
                .filter(
                    item =>
                        !filter ||
                        item.type === filter
                );

        if (!entries.length) {

            container.innerHTML = `
                <div style="
                    padding:30px;
                    text-align:center;
                    color:var(--muted);
                ">
                    No activity recorded
                </div>
            `;

            return;
        }

        container.innerHTML =
            entries.map(item => {

                const payload =
                    item.payload
                    ? `
                        <div style="
                            margin-top:8px;
                            padding:8px 10px;
                            border-radius:7px;
                            background:#151b22;
                            color:#aeb8c4;
                            font-family:monospace;
                            font-size:11px;
                            word-break:break-all;
                        ">
                            Payload: ${esc(item.payload)}
                        </div>
                    `
                    : "";

                const response =
                    item.response
                    ? `
                        <div style="
                            margin-top:4px;
                            color:var(--muted);
                            font-family:monospace;
                            font-size:11px;
                        ">
                            Response: ${esc(item.response)}
                        </div>
                    `
                    : "";

                const typeLabel =
                    activityTypeLabel(item.type);

                const typeClass =
                    activityTypeClass(item.type);

                return `
                    <div class="activity-log-entry">

                        <div class="activity-log-header">

                            <span class="activity-log-time">
                                ${esc(
                                    formatActivityTime(
                                        item.timestamp
                                    )
                                )}
                            </span>

                            <span class="activity-type-badge ${typeClass}">
                                ${esc(typeLabel)}
                            </span>

                            <strong class="activity-log-event">
                                ${esc(item.event)}
                            </strong>

                        </div>

                        ${
                            item.details
                            ? `
                                <div class="activity-log-details">
                                    ${esc(item.details)}
                                </div>
                            `
                            : ""
                        }

                        ${payload}
                        ${response}

                    </div>
                `;

            }).join("");

    } catch(error) {

        console.error(
            "Activity log:",
            error
        );

        container.innerHTML = `
            <div style="
                padding:20px;
                color:#f87171;
            ">
                Log error: ${esc(error.message)}
            </div>
        `;
    } finally {
        activityLogPending = false;
    }
}


async function clearActivityLog() {

    if (!confirm(
        "Clear the complete activity log?"
    ))
        return;

    try {

        const response =
            await fetch(
                "/api/v1/log",
                {
                    method:"DELETE"
                }
            );

        if (!response.ok) {

            const result =
                await response.json();

            throw new Error(
                result.detail ||
                response.statusText
            );
        }

        await loadActivityLog();

    } catch(error) {

        alert(
            "Could not clear log: " +
            error.message
        );
    }
}



async function downloadWoodyBackup() {
    const button = document.getElementById("downloadBackupButton");
    const status = document.getElementById("backupStatus");
    if (!button || !status || button.disabled) return;

    const started = Date.now();
    const settings = {};
    try {
        for (let index = 0; index < localStorage.length; index += 1) {
            const key = localStorage.key(index);
            if (!key || !/^woody[A-Za-z0-9:._-]{0,96}$/.test(key) ||
                    /(token|password|secret|auth|api.?key)/i.test(key)) continue;
            const value = localStorage.getItem(key);
            if (value !== null && value.length <= 8192) settings[key] = value;
        }
    } catch (error) {
        status.textContent = "Could not read local display settings: " + error.message;
        return;
    }

    button.disabled = true;
    const originalText = button.textContent;
    button.textContent = "Creating backup...";
    status.textContent = "Creating and validating a consistent backup. The browser will stream the private archive directly to disk.";

    let iframe = document.getElementById("woodyBackupDownloadFrame");
    if (!iframe) {
        iframe = document.createElement("iframe");
        iframe.id = "woodyBackupDownloadFrame";
        iframe.name = "woodyBackupDownloadFrame";
        iframe.hidden = true;
        document.body.appendChild(iframe);
    }

    const form = document.createElement("form");
    form.method = "POST";
    form.action = API + "/system/backup";
    form.target = iframe.name;
    form.enctype = "application/x-www-form-urlencoded";
    const field = document.createElement("input");
    field.type = "hidden";
    field.name = "browser_settings";
    field.value = JSON.stringify(settings);
    form.appendChild(field);
    document.body.appendChild(form);
    form.submit();
    form.remove();

    const deadline = Date.now() + 5 * 60 * 1000;
    let finished = false;
    try {
        while (Date.now() < deadline) {
            await new Promise(resolve => setTimeout(resolve, 2500));
            const response = await fetch("/api/v1/system/info", {cache: "no-store"});
            if (!response.ok) continue;
            const info = await response.json();
            const backup = info.backup || {};
            renderBackupHealth(backup);
            const attempt = Date.parse(backup.last_manual_attempt_at || "");
            if (attempt < started - 1000) continue;
            if (backup.manual_status === "running") continue;
            if (backup.manual_status === "error") {
                status.textContent = "Backup failed: " + (backup.manual_error || "Check the backup status details.");
                finished = true;
                break;
            }
            if (backup.manual_status === "success") {
                status.textContent = "Backup created and validated. It includes private credentials; keep the file secure.";
                try {
                    const settingsResponse = await fetch("/api/v1/system/backup/browser-settings", {cache: "no-store"});
                    if (settingsResponse.ok) {
                        const saved = await settingsResponse.json();
                        if (saved.generation) localStorage.setItem("woodyBackupSettingsGeneration", saved.generation);
                    }
                } catch (_) {}
                finished = true;
                break;
            }
        }
        if (!finished) status.textContent = "Backup request timed out. Check Backup & restore status before retrying.";
    } catch (error) {
        status.textContent = "Could not refresh backup status: " + error.message;
    } finally {
        button.disabled = false;
        button.textContent = originalText;
        await loadSystemInfo();
    }
}


let selectedRestoreBackupFile = null;


function selectRestoreBackupFile() {

    const input = document.getElementById(
        "restoreBackupFile"
    );

    if (!input) {
        return;
    }

    input.click();
}


function restoreBackupFileSelected() {

    const input = document.getElementById(
        "restoreBackupFile"
    );

    const status = document.getElementById(
        "restoreValidationStatus"
    );

    const details = document.getElementById(
        "restoreValidationDetails"
    );

    const validateButton = document.getElementById(
        "validateRestoreBackupButton"
    );

    selectedRestoreBackupFile =
        input && input.files && input.files.length
            ? input.files[0]
            : null;

    const restoreButton = document.getElementById(
        "executeRestoreBackupButton"
    );

    if (restoreButton) {
        restoreButton.style.display = "none";
        restoreButton.disabled = true;
    }

    if (details) {
        details.style.display = "none";
        details.textContent = "";
    }

    if (!selectedRestoreBackupFile) {

        if (status) {
            status.textContent =
                "No backup file selected";
        }

        if (validateButton) {
            validateButton.disabled = true;
        }

        return;
    }

    const sizeMb =
        selectedRestoreBackupFile.size /
        1024 /
        1024;

    if (status) {
        status.textContent =
            "Selected: " +
            selectedRestoreBackupFile.name +
            " (" +
            sizeMb.toFixed(2) +
            " MB)";
    }

    if (validateButton) {
        validateButton.disabled = false;
    }
}


async function validateRestoreBackup() {

    const file = selectedRestoreBackupFile;

    const status = document.getElementById(
        "restoreValidationStatus"
    );

    const details = document.getElementById(
        "restoreValidationDetails"
    );

    const validateButton = document.getElementById(
        "validateRestoreBackupButton"
    );

    const selectButton = document.getElementById(
        "selectRestoreBackupButton"
    );

    if (!file) {

        if (status) {
            status.textContent =
                "Select a backup file first";
        }

        return;
    }

    if (validateButton) {
        validateButton.disabled = true;
        validateButton.textContent =
            "Validating...";
    }

    if (selectButton) {
        selectButton.disabled = true;
    }

    if (status) {
        status.textContent =
            "Uploading and validating backup. No files will be restored.";
    }

    if (details) {
        details.style.display = "none";
        details.textContent = "";
    }

    try {

        const formData = new FormData();

        formData.append(
            "backup",
            file,
            file.name
        );

        const response = await fetch(
            API + "/system/restore/validate",
            {
                method: "POST",
                body: formData
            }
        );

        let data = {};

        try {
            data = await response.json();
        } catch (_) {
        }

        if (!response.ok) {

            throw new Error(
                data.detail ||
                "Backup validation failed"
            );
        }

        if (!data.valid) {
            throw new Error(
                "Backup validation failed"
            );
        }

        if (status) {
            status.textContent =
                "Backup is valid. No files have been restored.";
        }

        const restoreButtonAfterValidation =
            document.getElementById(
                "executeRestoreBackupButton"
            );

        if (restoreButtonAfterValidation) {
            restoreButtonAfterValidation.disabled = false;
            restoreButtonAfterValidation.style.display = "inline-block";
        }

        const dbMb =
            Number(data.database_size_bytes || 0) /
            1024 /
            1024;

        const configFiles =
            Array.isArray(data.config_files)
                ? data.config_files
                : [];

        let createdText =
            data.created || "Unknown";

        try {

            if (data.created) {
                createdText =
                    new Date(
                        data.created
                    ).toLocaleString();
            }

        } catch (_) {
        }

        const lines = [
            "File: " + (
                data.filename ||
                file.name
            ),
            "Woody Monitor version: " + (
                data.application_version ||
                "Unknown"
            ),
            "Created: " + createdText,
            "Database: " +
                dbMb.toFixed(2) +
                " MB",
            "Configuration files: " +
                configFiles.length,
            "Credentials included: No"
        ];

        if (details) {
            details.textContent =
                lines.join("\n");

            details.style.display =
                "block";
        }

    } catch (error) {

        console.error(
            "Restore validation failed:",
            error
        );

        const restoreButtonAfterError =
            document.getElementById(
                "executeRestoreBackupButton"
            );

        if (restoreButtonAfterError) {
            restoreButtonAfterError.style.display = "none";
            restoreButtonAfterError.disabled = true;
        }

        if (status) {
            status.textContent =
                "Backup validation failed: " +
                error.message;
        }

        if (details) {
            details.style.display =
                "none";

            details.textContent = "";
        }

    } finally {

        if (validateButton) {
            validateButton.disabled = false;
            validateButton.textContent =
                "Validate backup";
        }

        if (selectButton) {
            selectButton.disabled = false;
        }
    }
}



async function executeRestoreBackup() {

    const file = selectedRestoreBackupFile;

    const status = document.getElementById(
        "restoreValidationStatus"
    );

    const restoreButton = document.getElementById(
        "executeRestoreBackupButton"
    );

    const validateButton = document.getElementById(
        "validateRestoreBackupButton"
    );

    const selectButton = document.getElementById(
        "selectRestoreBackupButton"
    );

    if (!file) {
        return;
    }

    const confirmed = window.confirm(
        "Restore this Woody Monitor backup?\n\n" +
        "The current database and settings will be replaced.\n" +
        "An emergency backup will be created first.\n" +
        "Credentials will not be changed.\n\n" +
        "Woody Monitor will restart automatically."
    );

    if (!confirmed) {
        return;
    }

    if (restoreButton) {
        restoreButton.disabled = true;
        restoreButton.textContent = "Restoring...";
    }

    if (validateButton) {
        validateButton.disabled = true;
    }

    if (selectButton) {
        selectButton.disabled = true;
    }

    if (status) {
        status.textContent =
            "Restoring backup. Do not close or reload this page.";
    }

    try {

        const formData = new FormData();

        formData.append(
            "backup",
            file,
            file.name
        );

        const response = await fetch(
            API + "/system/restore",
            {
                method: "POST",
                body: formData
            }
        );

        let data = {};

        try {
            data = await response.json();
        } catch (_) {
        }

        if (!response.ok) {
            throw new Error(
                data.detail ||
                "Restore failed"
            );
        }

        if (status) {
            status.textContent =
                "Backup restored successfully. Woody Monitor is restarting...";
        }

        /*
         * Give systemd time to restart Woody Monitor,
         * then wait until the API becomes available again.
         */
        await new Promise(
            resolve => setTimeout(resolve, 4000)
        );

        let online = false;

        for (let attempt = 0; attempt < 30; attempt++) {

            try {

                const check = await fetch(
                    API + "/status",
                    {
                        cache: "no-store"
                    }
                );

                if (check.ok) {
                    online = true;
                    break;
                }

            } catch (_) {
            }

            await new Promise(
                resolve => setTimeout(resolve, 1000)
            );
        }

        if (online) {

            if (status) {
                status.textContent =
                    "Restore completed successfully. Woody Monitor is online.";
            }

            setTimeout(
                () => window.location.reload(),
                1500
            );

        } else {

            if (status) {
                status.textContent =
                    "Restore completed, but Woody Monitor has not come back online yet.";
            }
        }

    } catch (error) {

        console.error(
            "Woody Monitor restore failed:",
            error
        );

        if (status) {
            status.textContent =
                "Restore failed: " +
                error.message;
        }

        if (restoreButton) {
            restoreButton.disabled = false;
            restoreButton.textContent =
                "Restore backup";
        }

        if (validateButton) {
            validateButton.disabled = false;
        }

        if (selectButton) {
            selectButton.disabled = false;
        }
    }
}


async function restartWoodyMonitor() {

    if (!confirm("Are you sure you want to restart Woody Monitor?\n\nThe connection will be unavailable briefly during restart.")) {
        return;
    }

    try {

        const response = await fetch(
            "/api/v1/system/restart",
            {
                method: "POST"
            }
        );

        if (!response.ok) {
            throw new Error("Restart request failed");
        }

        const button = event?.currentTarget;

        if (button) {
            button.disabled = true;
            button.textContent = "Restarting...";
        }

        setTimeout(() => {
            window.location.reload();
        }, 8000);

    } catch (error) {

        alert(
            "Could not restart Woody Monitor: " +
            error.message
        );
    }
}


