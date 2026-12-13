async function initialize() {

    /*
     * Dashboard startup:
     *
     * History starts immediately.
     * Independent application data loads in parallel.
     * Consumption chart is loaded only when the
     * Consumption page is opened.
     */

    const historyPromise =
        loadHistoryParameters();

    const startupPromises = [
        loadLive(),
        loadControllerSettings(),
        loadStatus(),
        loadTimezoneSettings(),
        loadCleaningSettings(),
        loadCleaningAnalysis(),
        loadAdvancedTimerSettings(),
        loadTimerHeatOverlay(),
        loadWeatherCompensationStatus(),
        loadHomeAssistantSettings(),
        loadMqttSettings()
    ];

    updateAutoUpdateButtons();

    await Promise.allSettled(
        [
            historyPromise,
            ...startupPromises
        ]
    );

    /*
     * Silo forecast starts independently outside initialize().
     * This prevents normal dashboard startup from delaying it.
     */
}

/*
 * Silo forecast has its own startup path.
 *
 * Do not wait for initialize(), because initial History,
 * pellet charts and other dashboard requests can take several
 * seconds before initialize() completes.
 */
setTimeout(
    updateSiloForecast,
    0
);

initialize().finally(() => {
    /*
     * WiFi/system status uses the same /status endpoint as the
     * main startup status request. Load it after critical startup
     * has completed to avoid two simultaneous /status requests.
     */
    loadSystemStatus();
});

setInterval(loadSystemStatus, 30000);

setInterval(loadLive,5000);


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

setInterval(updateSiloForecast,15000);
setInterval(loadActivityLog,10000);

loadPelletPrice();
loadFeederSettings();
loadSiloCapacity();


setInterval(loadCleaningAnalysis, 60000);
