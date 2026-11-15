/* One initializer owns the Burner header structure and alarm details. */
(function () {
    function configureAlarmDetails(field) {
        if (field.hasAttribute("role")) return;
        field.setAttribute("role", "button");
        field.tabIndex = 0;
        const dialog = document.createElement("dialog");
        dialog.className = "burner-alarm-dialog";
        dialog.setAttribute("aria-label", "Complete alarm message");
        const heading = document.createElement("h2");
        heading.textContent = "Alarm";
        const message = document.createElement("p");
        const close = document.createElement("button");
        close.type = "button";
        close.textContent = "Close";
        close.addEventListener("click", () => dialog.close());
        dialog.append(heading, message, close);
        document.body.appendChild(dialog);
        const alarmText = document.getElementById("burnerAlarm");
        const sync = () => {
            const rawText = alarmText.textContent.trim();
            const noAlarm = rawText === "None" || rawText === "";
            alarmText.dataset.empty = String(noAlarm);
            const text = noAlarm ? "No alarm" : rawText;
            field.title = text;
            field.setAttribute("aria-label", "Show complete alarm message: " + text);
            message.textContent = text;
        };
        new MutationObserver(sync).observe(alarmText, {childList: true, characterData: true, subtree: true});
        sync();
        field.addEventListener("click", () => { sync(); dialog.showModal(); });
        field.addEventListener("keydown", event => {
            if (event.key === "Enter" || event.key === " ") {
                event.preventDefault();
                field.click();
            }
        });
    }
    function initializeBurnerHeader() {
        const header = document.querySelector(".burner-modern-card .burner-header-left");
        const power = header?.querySelector(".burner-control-wrapper");
        const alarm = document.querySelector(".burner-modern-card .burner-header-alarm");
        if (!header || !power || !alarm) return;
        const mode = document.getElementById("burnerStatus");
        if (mode) power.appendChild(mode);
        const operating = document.createElement("div");
        operating.className = "woody-burner-timer-field";
        for (const id of ["weatherCompensationBurnerBadge", "advancedTimerBurnerBadge", "summerStopBurnerBadge", "burnerNextSchedule"]) {
            const element = document.getElementById(id);
            if (element) operating.appendChild(element);
        }
        const notice = document.createElement("span");
        notice.id = "burnerControlNotice";
        notice.hidden = true;
        operating.appendChild(notice);
        const alarmField = document.createElement("div");
        alarmField.className = "woody-burner-alarm-field";
        const title = document.createElement("div");
        title.className = "woody-burner-field-title";
        title.textContent = "ALARM";
        alarmField.append(title, alarm);
        const originalLine = header.querySelector(".burner-status-line");
        // Move original nodes so controller commands and handlers remain attached.
        header.replaceChildren(power, operating, alarmField);
        if (originalLine) header.appendChild(originalLine);
        configureAlarmDetails(alarmField);
        updateWeatherCompensationBadge();
    }
    if (document.readyState === "loading")
        document.addEventListener("DOMContentLoaded", initializeBurnerHeader, {once: true});
    else
        initializeBurnerHeader();
})();
