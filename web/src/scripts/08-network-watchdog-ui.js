

function nwDuration(seconds) {

    seconds = Math.max(0, Number(seconds || 0));

    if (seconds < 60)
        return seconds + " sec";

    const minutes = Math.floor(seconds / 60);

    if (minutes < 60)
        return minutes + " min";

    return Math.floor(minutes / 60)
        + " h "
        + (minutes % 60)
        + " min";
}


function nwConnection(value) {

    if (value === true)
        return "Connected";

    if (value === false)
        return "Unavailable";

    return "--";
}


function renderNetworkWatchdog(d) {

    const toggle =
        document.getElementById("networkWatchdogEnabled");

    if (!toggle)
        return;

    toggle.checked = !!d.enabled;

    const labels = {
        disabled: "Disabled",
        startup_grace: "Startup grace period",
        online: "Online",
        network_unavailable: "Local network unavailable",
        internet_unavailable: "Internet unavailable",
        daily_limit_reached: "Daily reboot limit reached",
        rebooting: "Rebooting Raspberry Pi",
        reboot_failed: "Reboot failed"
    };

    const set = (id, value) => {
        const e = document.getElementById(id);
        if (e) e.textContent = value;
    };

    set(
        "networkWatchdogStatus",
        labels[d.status] || d.status || "--"
    );

    set(
        "networkWatchdogLocal",
        nwConnection(d.local_network)
    );

    set(
        "networkWatchdogInternet",
        nwConnection(d.internet)
    );

    const localElement =
        document.getElementById(
            "networkWatchdogLocal"
        );

    const internetElement =
        document.getElementById(
            "networkWatchdogInternet"
        );

    if (localElement) {

        localElement.style.color =
            d.local_network === true
                ? "var(--green)"
                : d.local_network === false
                    ? "var(--red)"
                    : "var(--muted)";
    }

    if (internetElement) {

        internetElement.style.color =
            d.internet === true
                ? "var(--green)"
                : d.internet === false
                    ? "var(--red)"
                    : "var(--muted)";
    }

    const statusElement =
        document.getElementById(
            "networkWatchdogStatus"
        );

    if (statusElement) {

        if (!d.enabled) {

            statusElement.style.color =
                "var(--muted)";

        } else if (
            d.status === "online"
        ) {

            statusElement.style.color =
                "var(--green)";

        } else if (
            d.status === "startup_grace"
        ) {

            statusElement.style.color =
                "var(--yellow)";

        } else if (
            d.status === "network_unavailable" ||
            d.status === "internet_unavailable" ||
            d.status === "reboot_failed" ||
            d.status === "daily_limit_reached"
        ) {

            statusElement.style.color =
                "var(--red)";

        } else {

            statusElement.style.color =
                "var(--muted)";
        }
    }

    let iface = d.interface || "--";

    if (d.gateway)
        iface += " / " + d.gateway;

    set(
        "networkWatchdogInterface",
        iface
    );

    set(
        "networkWatchdogOffline",
        d.offline_seconds
            ? nwDuration(d.offline_seconds)
            : "--"
    );

    set(
        "networkWatchdogReboots",
        (d.reboots_today ?? 0)
        + " / "
        + (d.max_reboots_per_day ?? 5)
    );

    let info = "";

    if (!d.enabled) {

        info =
            "Automatic Raspberry Pi reboot is disabled.";

    } else if (
        d.status === "daily_limit_reached"
    ) {

        info =
            "Maximum 5 automatic reboots reached today.";

    } else if (
        Number(d.offline_seconds || 0) > 0
    ) {

        info =
            "Automatic reboot in "
            + nwDuration(d.seconds_until_reboot)
            + " if connectivity is not restored.";

    } else if (d.startup_grace) {

        info =
            "Monitoring starts after the 5 minute startup grace period.";

    } else {

        info =
            "Automatic reboot after 30 minutes of continuous network or Internet loss.";
    }

    set("networkWatchdogInfo", info);
}


async function loadNetworkWatchdogSettings() {

    if (!document.getElementById("networkWatchdogEnabled"))
        return;

    try {

        const r = await fetch(
            "/api/v1/settings/network-watchdog",
            {cache: "no-store"}
        );

        if (!r.ok)
            throw new Error("HTTP " + r.status);

        renderNetworkWatchdog(
            await r.json()
        );

    } catch (e) {

        console.error(
            "Network watchdog load failed:",
            e
        );
    }
}


async function saveNetworkWatchdogSettings() {

    const toggle =
        document.getElementById("networkWatchdogEnabled");

    if (!toggle)
        return;

    toggle.disabled = true;

    try {

        const r = await fetch(
            "/api/v1/settings/network-watchdog?enabled="
            + encodeURIComponent(toggle.checked),
            {method: "POST"}
        );

        if (!r.ok)
            throw new Error("HTTP " + r.status);

        renderNetworkWatchdog(
            await r.json()
        );

    } catch (e) {

        console.error(
            "Network watchdog save failed:",
            e
        );

        toggle.checked = !toggle.checked;

    } finally {

        toggle.disabled = false;
    }
}


document.addEventListener(
    "DOMContentLoaded",
    () => {

        loadNetworkWatchdogSettings();

        setInterval(
            loadNetworkWatchdogSettings,
            30000
        );
    }
);

