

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
    const labels = {
        healthy: "Healthy", running: "Backup in progress", error: "Backup error",
        overdue: "Daily backup overdue", not_run: "Daily backup has not run yet",
        unavailable: "Backup status unavailable", pending: "Awaiting service update"
    };
    output.dataset.state = state;
    document.getElementById("systemBackupState").textContent = labels[state] || "Backup status unavailable";
    const last = document.getElementById("systemBackupLast");
    const daily = document.getElementById("systemBackupDaily");
    if (backup) {
        last.textContent = backup.last_success_at ? formatSystemBootTime(backup.last_success_at) : "Not available";
        daily.textContent = backup.last_daily_success_at ? formatSystemBootTime(backup.last_daily_success_at) : "Not available";
    }
    const detail = document.getElementById("systemBackupDetails");
    detail.textContent = requestFailed ? "Could not refresh backup status." : backup?.error || "";
    detail.hidden = !detail.textContent;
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

