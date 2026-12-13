

function formatSystemBootTime(value) {
    if (!value) {
        return "--";
    }

    const date = new Date(value);

    if (Number.isNaN(date.getTime())) {
        return "--";
    }

    return date.toLocaleString("en-GB", {
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit"
    });
}


function renderBackupHealth(backup, requestFailed = false) {
    const output = document.getElementById("systemBackupStatus");
    if (!output) return;
    const state = requestFailed ? "unavailable" : backup?.state || "pending";
    const labels = { healthy: "Healthy", running: "Backup in progress", error: "Backup error", overdue: "Daily backup overdue", not_run: "Daily backup has not run yet", unavailable: "Backup status unavailable", pending: "Awaiting service update" };
    output.dataset.state = state;
    document.getElementById("systemBackupState").textContent = labels[state] || "Backup status unavailable";
    const set = (id, value) => { const node = document.getElementById(id); if (node) node.textContent = value === null || value === undefined || value === "" ? "--" : value; };
    const time = value => value ? formatSystemBootTime(value) : "Not available";
    const bytes = value => Number.isFinite(Number(value)) ? (Number(value) / 1048576).toFixed(1) + " MiB" : "--";
    if (backup) {
        set("systemBackupLast", time(backup.last_success_at)); set("systemBackupDaily", time(backup.last_daily_success_at));
        set("backupManualLast", time(backup.last_manual_success_at)); set("backupAutoLast", time(backup.last_daily_success_at));
        set("backupExternalLast", backup.last_external_success_at ? time(backup.last_external_success_at) : (backup.external_status || "Not configured"));
        set("backupNextRun", time(backup.next_daily_at)); set("backupLatestSize", bytes(backup.latest_backup_size_bytes || backup.last_manual_size_bytes));
        set("backupArchiveCount", backup.backup_count ?? "--"); set("backupStorageUsed", bytes(backup.backup_bytes));
        set("backupLocalPath", backup.backup_location || "--"); set("backupIntegrity", backup.integrity_status || "Not verified");
        const external = document.getElementById("backupExternalLast");
        if (external && backup.external_location && !backup.last_external_success_at) external.textContent = "Configured: " + backup.external_location + " (" + (backup.external_status || "unknown") + ")";
    }
    const message = requestFailed ? "Could not refresh backup status." : (backup?.error || "");
    for (const id of ["systemBackupDetails", "backupLatestError"]) { const detail = document.getElementById(id); if (detail) { detail.textContent = message; detail.hidden = !message; } }
}

async function loadSystemInfo() {

    try {

        const response =
            await fetch("/api/v1/system/info");

        if (!response.ok) {
            throw new Error("System API request failed");
        }

        const data = await response.json();
        renderBackupHealth(data.backup);

        const setText = (id, value) => {
            const element = document.getElementById(id);

            if (element) {
                element.textContent =
                    value === null ||
                    value === undefined ||
                    value === ""
                        ? "--"
                        : value;
            }
        };

        setText(
            "systemUptime",
            data.system_uptime
        );

        setText(
            "systemLastBoot",
            formatSystemBootTime(data.last_boot)
        );

        setText(
            "systemWifiSsid",
            data.wifi_ssid || "Not connected"
        );

        setText(
            "systemWifiUptime",
            data.wifi_uptime
        );

        setText(
            "systemApplicationSize",
            data.application_size
        );

        setText(
            "systemDatabaseSize",
            data.database_size
        );

        setText(
            "systemSdUsage",
            `${data.sd_used} / ${data.sd_total} (${data.sd_used_percent}%)`
        );

        const storageWarning = document.getElementById('systemStorageWarning');

        if (storageWarning) {
            if (data.storage_warning) {
                storageWarning.style.display = 'block';
                storageWarning.textContent =
                    data.storage_critical
                        ? `🚨 Critical storage alarm: SD card usage is ${data.sd_used_percent}%`
                        : `⚠ Storage warning: SD card usage is ${data.sd_used_percent}%`;
            } else {
                storageWarning.style.display = 'none';
                storageWarning.textContent = '';
            }
        }

        setText(
            "systemSdFree",
            `${data.sd_free} free`
        );

    } catch (error) {

        renderBackupHealth(null, true);
        console.error(
            "Could not load system information:",
            error
        );
    }
}


if (document.readyState === "loading") {

    document.addEventListener(
        "DOMContentLoaded",
        loadSystemInfo
    );

} else {

    loadSystemInfo();
}


setInterval(
    loadSystemInfo,
    30000
);

