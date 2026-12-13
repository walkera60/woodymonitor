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

    applyBurnerPresentation();
}


async function toggleBurner() {

    if (burnerCommandBusy || (burnerPresentation?.blocked && !burnerIsRunning(burnerPresentation.mode)))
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


function applyBurnerPresentation() {
    let p = burnerPresentation;
    if (!p) return;
    if (p.observed_at && (!Number.isFinite(Date.parse(p.observed_at)) || Date.now()-Date.parse(p.observed_at)>120000))
        p = {state:'unknown',label:'Ukendt status',blocked:true,mode:null};
    const status = document.getElementById('burnerStatus');
    document.getElementById('burnerHeatWait')?.remove();
    if (status) {
        status.textContent = p.state === 'waiting_heat' ? 'VENTER' : p.label;
        status.title = p.label;
        status.style.whiteSpace = 'nowrap';
        status.style.overflow = 'hidden';
        status.style.textOverflow = 'ellipsis';
        status.style.removeProperty('font-size');
    }
    if (p.state === 'waiting_heat') {
        const field = document.querySelector('.woody-burner-timer-field');
        if (field) {
            field.style.position = 'relative';
            const overlay = document.createElement('div');
            overlay.id = 'burnerHeatWait';
            overlay.title = field.textContent.trim();
            Object.assign(overlay.style, {position:'absolute',inset:'1px',borderRadius:'inherit',
                background:'#1f2933',padding:'5px',display:'flex',flexDirection:'column',
                justifyContent:'center',fontSize:'10px',lineHeight:'13px',textAlign:'left',
                whiteSpace:'normal',overflow:'hidden',zIndex:'1'});
            const label = document.createElement('span');
            label.className = 'burner-wait-label';
            label.textContent = p.label;
            label.style.color = '#fbbf24';
            const detail = document.createElement('span');
            detail.id = 'burnerStatusDetail';
            detail.textContent = `${p.temperature.toFixed(1)} \u00b0C`;
            const threshold = document.createElement('span');
            threshold.textContent = `Start <${p.start_threshold.toFixed(1)} \u00b0C`;
            overlay.append(label, detail, threshold);
            field.appendChild(overlay);
        }
    }
    const button = document.getElementById('burnerControlButton');
    if (button && (p.state === 'unknown' || (p.blocked && !burnerIsRunning(p.mode)))) {
        button.disabled = true;
        button.title = 'Afventer verificeret controllerstatus eller manuel gennemgang';
    }
}
