let burnerCommandBusy = false;

function burnerIsRunning(mode) {

    const value =
        String(mode || "").trim().toLowerCase();

    const stoppedModes = [
        "stopped",
        "shut off",
        "summer stop"
    ];

    return !stoppedModes.includes(value);
}



function updateBurnerStatusColor() {

    const element =
        document.getElementById("burnerStatus");

    if (!element)
        return;

    const status =
        String(element.textContent || "")
            .toLowerCase();

    element.classList.remove(
        "status-stopped",
        "status-running",
        "status-other"
    );

    if (
        status === "stopped" ||
        status === "shut off"
    ) {
        element.classList.add(
            "status-stopped"
        );

    } else if (status === "running") {

        element.classList.add(
            "status-running"
        );

    } else {

        element.classList.add(
            "status-other"
        );
    }
}


function updateBurnerControlButton() {

    const button =
        document.getElementById("burnerControlButton");

    if (!button)
        return;

    const mode =
        findVærdi(liveData, ["mode"]);

    if (
        mode === null ||
        mode === undefined ||
        mode === ""
    ) {
        button.disabled = true;
        button.textContent = "--";
        button.className =
            "burner-control-button";
        return;
    }

    const running =
        burnerIsRunning(mode);

    button.disabled =
        burnerCommandBusy;

    button.className =
        "burner-control-button " +
        (running ? "stop" : "start");

    if (burnerCommandBusy) {
        button.textContent =
            "PLEASE WAIT";
    } else if (running) {
        button.textContent =
            "■ STOP";
    } else {
        button.textContent =
            "▶ START";
    }

    const burnerControlLabel =
        document.getElementById("burnerControlLabel");

    if (burnerControlLabel) {
        burnerControlLabel.textContent =
            burnerCommandBusy
                ? "WAIT"
                : running
                    ? "STOP"
                    : "START";
    }

}


async function toggleBurner() {

    if (burnerCommandBusy)
        return;

    const mode =
        findVærdi(liveData, ["mode"]);

    if (
        mode === null ||
        mode === undefined
    )
        return;

    const running =
        burnerIsRunning(mode);

    const action =
        running ? "stop" : "start";

    if (running) {
        if (!confirm("Stop the pellet burner?"))
            return;
    } else {
        if (!confirm("Start the pellet burner?"))
            return;
    }

    burnerCommandBusy = true;
    updateBurnerControlButton();

    try {

        const response =
            await fetch(
                `/api/v1/controller/burner/${action}`,
                {
                    method: "POST",
                    cache: "no-store"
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

        /*
         * Knappen ændres ikke kunstigt.
         * Den følger controllerens rigtige mode.
         */
        setTimeout(
            () => loadLive(),
            1200
        );

    } catch (error) {

        console.error(
            "Burner command:",
            error
        );

        alert(
            "Burner command failed: " +
            error.message
        );

    } finally {

        burnerCommandBusy = false;

        setTimeout(
            updateBurnerControlButton,
            1500
        );
    }
}



// ============================================================
// CONTROLLER SETTINGS
// ============================================================

