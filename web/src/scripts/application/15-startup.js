let initialHistoryStarted = false;
let settingsReadsStarted = false;

function woodyActivePage(page) {
    return document.getElementById("page-" + page)?.classList.contains("active");
}

function startHistoryOnce() {
    if (initialHistoryStarted) return;
    initialHistoryStarted = true;
    return loadHistoryParameters();
}

function startSettingsReads() {
    if (settingsReadsStarted) return;
    settingsReadsStarted = true;
    return Promise.allSettled([loadControllerSettings(), loadMqttSettings(), loadFeederSettings()]);
}

async function initialize() {
    // Give live values and alarm status first access to the connection.
    const live = loadLive();
    updateAutoUpdateButtons();
    const status = loadStatus().then(snapshot => loadSystemStatus(snapshot));
    const forecast = updateSiloForecast();
    // Never hold the secondary UI indefinitely if a live request is slow.
    await Promise.race([live, new Promise(resolve => setTimeout(resolve, 750))]);
    await Promise.allSettled([
        loadTimezoneSettings(),
        loadCleaningSettings(),
        loadCleaningAnalysis(),
        loadAdvancedTimerSettings(),
        loadTimerHeatOverlay(),
        loadWeatherCompensationStatus(),
        loadHomeAssistantSettings(),
        loadSiloCapacity(),
        loadPelletPrice()
    ]);
    await Promise.allSettled([status, forecast]);
}

initialize();
setTimeout(() => {
    if (woodyActivePage("dashboard")) startHistoryOnce();
}, 850);


setInterval(loadSystemStatus, 30000);

setInterval(loadLive,5000);

document.addEventListener("visibilitychange", () => {
    if (!document.hidden) {
        loadLive();
        if (woodyActivePage("dashboard")) updateSiloForecast();
        if (woodyActivePage("log")) loadActivityLog();
    }
});


setInterval(runGraphAutoUpdate,60000);

/*
 * Live pellet consumption
 *
 * /consumption/pellets already calculates the incomplete
 * current hour directly from feeder_time. Refresh the pellet
 * charts while the page is open so the current bar grows
 * while pellets are being consumed.
 *
 * This only reads the API. It causes no additional database
 * writes.
 */
setInterval(() => {

    const activePage =
        document.querySelector(
            ".page.active"
        );


    if (
        !activePage ||
        activePage.id !== "page-consumption"
    ) {
        return;
    }


    updatePelletChart().catch(
        error =>
            console.warn(
                "Live pellet chart refresh failed",
                error
            )
    );

},15000);

setInterval(() => {
    if (!document.hidden && woodyActivePage("dashboard")) updateSiloForecast();
}, 15000);
setInterval(() => {
    if (!document.hidden && woodyActivePage("log")) loadActivityLog();
}, 10000);




setInterval(loadCleaningAnalysis, 60000);
