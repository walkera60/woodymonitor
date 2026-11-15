function siloNumber(value) {
    const n = Number(
        String(value ?? "")
            .replace(",", ".")
            .replace(/[^\d.-]/g, "")
    );

    return Number.isFinite(n) ? n : null;
}


function extractPelletTotal(result) {

    if (!result)
        return null;

    // Woody Monitor API returns hourly pellet consumption
    // as result.data = [{timestamp, kg, price, cost}, ...]
    if (Array.isArray(result.data)) {

        const total = result.data.reduce(
            (sum, row) => {
                const kg = Number(row?.kg);
                return sum +
                    (Number.isFinite(kg) && kg > 0 ? kg : 0);
            },
            0
        );

        return total > 0 ? total : null;
    }

    const direct =
        Number(
            result.kg ??
            result.total_kg ??
            result.consumption_kg ??
            result.total
        );

    return Number.isFinite(direct) && direct > 0
        ? direct
        : null;
}


async function getPelletConsumptionBetween(startDate, endDate) {

    if (
        !(startDate instanceof Date) ||
        !(endDate instanceof Date) ||
        Number.isNaN(startDate.getTime()) ||
        Number.isNaN(endDate.getTime()) ||
        endDate <= startDate
    ) {
        return null;
    }

    try {

        const url =
            "/consumption/pellets" +
            "?start=" +
            encodeURIComponent(startDate.toISOString()) +
            "&end=" +
            encodeURIComponent(endDate.toISOString());

        const response = await fetch(
            API + url,
            { cache: "no-store" }
        );

        if (!response.ok)
            return null;

        const result =
            await response.json();

        const total =
            extractPelletTotal(result);

        return Number.isFinite(total)
            ? total
            : null;

    } catch(error) {

        console.debug(
            "Silo consumption since refill:",
            error
        );

        return null;
    }
}


async function getSevenDayPelletConsumption() {

    const urls = [
        "/consumption/pellets?hours=168",
        "/consumption/pellets/hourly?hours=168"
    ];

    for (const url of urls) {

        try {

            const response = await fetch(
                API + url,
                { cache: "no-store" }
            );

            if (!response.ok)
                continue;

            const result =
                await response.json();

            const total =
                extractPelletTotal(result);

            if (
                total !== null &&
                Number.isFinite(total) &&
                total > 0
            ) {
                return total;
            }

        } catch(error) {
            console.debug(
                "Silo forecast source:",
                url,
                error
            );
        }
    }

    return null;
}


function formatSiloDate(date) {

    return date.toLocaleDateString(
        undefined,
        {
            day: "2-digit",
            month: "short"
        }
    );
}


function formatSiloDateTime(date) {

    return date.toLocaleString(
        undefined,
        {
            day: "2-digit",
            month: "short",
            hour: "2-digit",
            minute: "2-digit"
        }
    );
}


/*
 * Silo history changes very rarely.
 *
 * The history endpoint takes about 1-1.5 seconds even for a
 * short period, so do not request it every 15 seconds.
 *
 * Keep the parsed history in memory for five minutes.
 */

let woodySiloHistoryCache =
    null;

let woodySiloHistoryCacheTime =
    0;

let woodySiloHistoryPromise =
    null;

const WOODY_SILO_HISTORY_CACHE_MS =
    5 * 60 * 1000;

const WOODY_SILO_HISTORY_STORAGE_KEY =
    "woodySiloHistoryCacheV2";


function loadPersistentSiloHistory() {

    try {

        const raw =
            localStorage.getItem(
                WOODY_SILO_HISTORY_STORAGE_KEY
            );

        if (!raw)
            return null;

        const parsed =
            JSON.parse(raw);

        if (
            !parsed ||
            !Array.isArray(parsed.rows)
        )
            return null;

        const rows =
            parsed.rows
                .map(row => ({
                    date:
                        new Date(
                            row.timestamp
                        ),
                    kg:
                        siloNumber(
                            row.kg
                        )
                }))
                .filter(row =>
                    row.kg !== null &&
                    row.kg >= 0 &&
                    !Number.isNaN(
                        row.date.getTime()
                    )
                )
                .sort(
                    (a, b) =>
                        a.date.getTime() -
                        b.date.getTime()
                );

        if (!rows.length)
            return null;

        return {
            rows,
            savedAt:
                Number(parsed.savedAt) || 0
        };

    } catch(error) {

        console.debug(
            "Persistent silo history:",
            error
        );

        return null;
    }
}


function savePersistentSiloHistory(rows) {

    try {

        localStorage.setItem(
            WOODY_SILO_HISTORY_STORAGE_KEY,
            JSON.stringify({
                savedAt:
                    Date.now(),

                rows:
                    rows.map(row => ({
                        timestamp:
                            row.date.toISOString(),
                        kg:
                            row.kg
                    }))
            })
        );

    } catch(error) {

        console.debug(
            "Persistent silo history save:",
            error
        );
    }
}


/*
 * Restore silo history synchronously during script initialization.
 *
 * This happens before updateSiloForecast() can run, so the first
 * forecast after Ctrl+F5 does not have to wait for SQLite.
 */
{
    const persistent =
        loadPersistentSiloHistory();

    if (persistent) {

        woodySiloHistoryCache =
            persistent.rows;

        woodySiloHistoryCacheTime =
            Date.now();

        console.log(
            "[SILO CACHE] startup restored",
            woodySiloHistoryCache.length,
            "rows from browser storage"
        );
    }
}


async function getSiloHistory() {

    const now =
        Date.now();


    /*
     * After a browser refresh the JavaScript memory cache is empty.
     * Restore the last valid silo history from localStorage so the
     * forecast can be drawn without waiting for SQLite.
     */

    if (!woodySiloHistoryCache) {

        const persistent =
            loadPersistentSiloHistory();

        if (persistent) {

            woodySiloHistoryCache =
                persistent.rows;

            /*
             * Give restored data a fresh in-memory lifetime.
             * The normal five-minute refresh will later verify it
             * against the database.
             */

            woodySiloHistoryCacheTime =
                now;

            console.log(
                "[SILO CACHE] restored",
                woodySiloHistoryCache.length,
                "rows from browser storage"
            );

            return woodySiloHistoryCache;
        }
    }


    if (
        woodySiloHistoryCache &&
        now - woodySiloHistoryCacheTime <
            WOODY_SILO_HISTORY_CACHE_MS
    ) {
        return woodySiloHistoryCache;
    }


    /*
     * If another silo refresh is already loading the history,
     * share that request instead of starting another one.
     */

    if (woodySiloHistoryPromise) {

        return woodySiloHistoryPromise;
    }


    woodySiloHistoryPromise =
        (async () => {

            try {

                const response =
                    await fetch(
                        API +
                        "/history?parameter=magazine_content&hours=2160",
                        { cache: "no-store" }
                    );

                if (!response.ok)
                    return woodySiloHistoryCache || [];


                const result =
                    await response.json();


                const rows =
                    (
                        Array.isArray(result?.data)
                            ? result.data
                            : []
                    )
                    .map(row => ({
                        date:
                            new Date(
                                row.timestamp
                            ),
                        kg:
                            siloNumber(
                                row.value
                            )
                    }))
                    .filter(row =>
                        row.kg !== null &&
                        row.kg >= 0 &&
                        !Number.isNaN(
                            row.date.getTime()
                        )
                    )
                    .sort(
                        (a, b) =>
                            a.date.getTime() -
                            b.date.getTime()
                    );


                woodySiloHistoryCache =
                    rows;

                woodySiloHistoryCacheTime =
                    Date.now();

                if (rows.length) {
                    savePersistentSiloHistory(
                        rows
                    );
                }


                return rows;

            } catch(error) {

                console.debug(
                    "Silo history:",
                    error
                );

                return woodySiloHistoryCache || [];

            } finally {

                woodySiloHistoryPromise =
                    null;
            }
        })();


    return woodySiloHistoryPromise;
}



/*
 * Remove short-lived manual Magazine content tests from the
 * forecast calculation.
 *
 * Example:
 *
 *     204 -> 10 -> 204
 *
 * or:
 *
 *     205 -> 25 -> 16 -> 205
 *
 * If the silo drops by at least 20 kg and returns to within
 * 3 kg of the previous value within 10 minutes, the low values
 * are treated as a temporary test.
 *
 * Nothing is removed from SQLite. This only filters the rows
 * used by the forecast graph.
 */
function cleanSiloHistoryForForecast(rows) {

    if (
        !Array.isArray(rows) ||
        rows.length < 3
    ) {
        return Array.isArray(rows)
            ? rows.slice()
            : [];
    }

    const minimumTestDropKg = 20;
    const recoveryToleranceKg = 3;
    const maximumTestDurationMs =
        10 * 60 * 1000;

    const cleaned = [];

    let i = 0;

    while (i < rows.length) {

        if (i + 2 < rows.length) {

            const before =
                rows[i];

            const firstLow =
                rows[i + 1];

            const dropKg =
                before.kg -
                firstLow.kg;

            if (
                Number.isFinite(before.kg) &&
                Number.isFinite(firstLow.kg) &&
                dropKg >= minimumTestDropKg
            ) {

                let recoveryIndex = -1;

                for (
                    let j = i + 2;
                    j < rows.length;
                    j++
                ) {

                    const elapsed =
                        rows[j].date.getTime() -
                        before.date.getTime();

                    if (
                        elapsed >
                        maximumTestDurationMs
                    ) {
                        break;
                    }

                    if (
                        Number.isFinite(rows[j].kg) &&
                        Math.abs(
                            rows[j].kg -
                            before.kg
                        ) <= recoveryToleranceKg
                    ) {

                        recoveryIndex = j;
                        break;
                    }
                }

                if (recoveryIndex >= 0) {

                    cleaned.push(before);

                    console.log(
                        "[SILO FORECAST] ignored temporary magazine test:",
                        before.kg,
                        "kg ->",
                        firstLow.kg,
                        "kg ->",
                        rows[recoveryIndex].kg,
                        "kg"
                    );

                    /*
                     * Skip the temporary low readings.
                     * The recovered value is processed on the
                     * next loop iteration.
                     */
                    i = recoveryIndex;
                    continue;
                }
            }
        }

        cleaned.push(
            rows[i]
        );

        i++;
    }

    return cleaned;
}


function findLastSiloRefillIndex(rows) {

    /*
     * A refill is detected when magazine content rises
     * by at least 5 kg between two stored samples.
     *
     * Small corrections are therefore ignored.
     */
    const minimumRefillKg = 5;

    let refillIndex = -1;

    for (let i = 1; i < rows.length; i++) {

        const increase =
            rows[i].kg -
            rows[i - 1].kg;

        if (increase >= minimumRefillKg)
            refillIndex = i;
    }

    return refillIndex;
}


function reduceSiloHistoryPoints(rows, maxPoints = 40) {

    if (rows.length <= maxPoints)
        return rows;

    const reduced = [];

    for (let i = 0; i < maxPoints; i++) {

        const index =
            Math.round(
                i *
                (rows.length - 1) /
                (maxPoints - 1)
            );

        if (
            !reduced.length ||
            reduced[
                reduced.length - 1
            ] !== rows[index]
        ) {
            reduced.push(rows[index]);
        }
    }

    return reduced;
}


async function updateSiloForecast() {

    console.log(
        "[SILO TIMING] updateSiloForecast called",
        Math.round(
            performance.now() -
            woodySiloPageLoadTime
        ) + " ms",
        {
            siloForecastBusy,
            woodyPelletOverviewBusy
        }
    );

    if (siloForecastBusy) {
        console.log(
            "[SILO TIMING] forecast already running"
        );

        return;
    }

    if (woodyPelletOverviewBusy) {

        console.log(
            "[SILO TIMING] overview busy - retry in 250 ms"
        );

        setTimeout(
            updateSiloForecast,
            250
        );

        return;
    }

    const woodySiloRunStart =
        performance.now();

    console.log(
        "[SILO TIMING] forecast START",
        Math.round(
            woodySiloRunStart -
            woodySiloPageLoadTime
        ) + " ms after page load"
    );

    const canvas =
        document.getElementById(
            "siloForecastChart"
        );

    const contentEl =
        document.getElementById(
            "magazineContent"
        );

    if (!canvas || !contentEl)
        return;

    const currentKg =
        siloNumber(
            contentEl.textContent
        );

    if (
        currentKg === null ||
        currentKg < 0
    ) {

        /*
         * Live magazine content may not be populated yet during
         * the first milliseconds after page load.
         *
         * Retry shortly instead of waiting for the next
         * 15-second silo interval.
         */
        console.log(
            "[SILO TIMING] live magazine content not ready - retry in 250 ms"
        );

        setTimeout(
            updateSiloForecast,
            250
        );

        return;
    }

    siloForecastBusy = true;

    try {

        const woodyHistoryStart =
            performance.now();

        let serverSiloSettings = null;

        try {

            const settingsResponse =
                await fetch(
                    API + "/settings/silo",
                    { cache: "no-store" }
                );

            if (settingsResponse.ok) {
                serverSiloSettings =
                    await settingsResponse.json();
            }

        } catch(error) {

            console.debug(
                "Server silo refill:",
                error
            );
        }

        const rawSiloHistory =
            await getSiloHistory();

        const siloHistory =
            cleanSiloHistoryForForecast(
                rawSiloHistory
            );

        console.log(
            "[SILO FORECAST] history:",
            rawSiloHistory.length,
            "raw rows,",
            siloHistory.length,
            "forecast rows"
        );

        console.log(
            "[SILO TIMING] history DONE",
            Math.round(
                performance.now() -
                woodyHistoryStart
            ) + " ms",
            "total",
            Math.round(
                performance.now() -
                woodySiloRunStart
            ) + " ms"
        );

        const dailyEl =
            document.getElementById(
                "siloDailyConsumption"
            );

        const emptyEl =
            document.getElementById(
                "siloEmptyDate"
            );

        const lastRefillEl =
            document.getElementById(
                "siloLastRefill"
            );

        const now =
            new Date();


        /*
         * Last refill is authoritative server-side state.
         *
         * The backend detects a significant Magazine content
         * increase and persists the timestamp in silo_settings.json.
         * All browsers therefore use exactly the same refill anchor.
         */
        let anchorIndex = -1;

        let anchorDate = null;
        let anchorKg = null;

        const serverRefillAt =
            serverSiloSettings?.last_refill_at;

        const serverRefillKg =
            siloNumber(
                serverSiloSettings
                    ?.last_refill_level_kg
            );

        if (serverRefillAt) {

            const parsed =
                new Date(serverRefillAt);

            if (
                !Number.isNaN(
                    parsed.getTime()
                )
            ) {
                anchorDate = parsed;
                anchorKg = serverRefillKg;
            }
        }

        /*
         * Locate the server anchor in the browser history only
         * for drawing the actual-history section of the chart.
         */
        if (
            anchorDate &&
            siloHistory.length
        ) {

            const target =
                anchorDate.getTime();

            let bestDistance =
                Number.POSITIVE_INFINITY;

            for (
                let i = 0;
                i < siloHistory.length;
                i++
            ) {

                const distance =
                    Math.abs(
                        siloHistory[i]
                            .date
                            .getTime() -
                        target
                    );

                if (
                    distance <
                    bestDistance
                ) {
                    bestDistance =
                        distance;

                    anchorIndex = i;
                }
            }
        }

        /*
         * No significant refill has yet been recorded.
         * Use the oldest available history for forecasting,
         * but do not invent a Last refill date.
         */
        if (!anchorDate) {

            if (siloHistory.length) {

                anchorIndex = 0;

                anchorDate =
                    siloHistory[0].date;

                anchorKg =
                    siloHistory[0].kg;

            } else {

                anchorDate = now;
                anchorKg = currentKg;
            }
        }

        if (
            anchorKg === null ||
            !Number.isFinite(anchorKg)
        ) {
            anchorKg = currentKg;
        }


        /*
         * Protect against invalid timestamps.
         */
        if (
            !(anchorDate instanceof Date) ||
            Number.isNaN(anchorDate.getTime())
        ) {
            anchorDate = now;
        }


        /*
         * Forecast consumption is based on the complete current
         * silo period: from the latest refill until NOW.
         *
         * This means today's live pellet consumption immediately
         * affects the estimated empty date.
         */
        const woodyConsumptionStart =
            performance.now();

        const consumedSinceRefill =
            await getPelletConsumptionBetween(
                anchorDate,
                now
            );

        console.log(
            "[SILO TIMING] consumption DONE",
            Math.round(
                performance.now() -
                woodyConsumptionStart
            ) + " ms",
            "total",
            Math.round(
                performance.now() -
                woodySiloRunStart
            ) + " ms"
        );

        const elapsedDays =
            Math.max(
                (
                    now.getTime() -
                    anchorDate.getTime()
                ) / 86400000,
                1 / 24
            );


        /*
         * Preferred source:
         * calculated pellet consumption since the real refill.
         */
        let daily = null;
        let forecastSource = "none";

        if (
            consumedSinceRefill !== null &&
            Number.isFinite(
                consumedSinceRefill
            ) &&
            consumedSinceRefill > 0
        ) {

            daily =
                consumedSinceRefill /
                elapsedDays;

            forecastSource =
                "consumption since refill";
        }


        /*
         * Fallback 1:
         * existing seven-day pellet consumption.
         */
        if (
            daily === null ||
            !Number.isFinite(daily) ||
            daily <= 0
        ) {

            const sevenDayConsumption =
                await getSevenDayPelletConsumption();

            if (
                sevenDayConsumption !== null &&
                Number.isFinite(
                    sevenDayConsumption
                ) &&
                sevenDayConsumption > 0
            ) {

                daily =
                    sevenDayConsumption / 7;

                forecastSource =
                    "7 day consumption";
            }
        }


        /*
         * Fallback 2:
         * derive average consumption from the clean silo-content
         * decrease.
         */
        if (
            (
                daily === null ||
                !Number.isFinite(daily) ||
                daily <= 0
            ) &&
            Number.isFinite(anchorKg) &&
            Number.isFinite(currentKg) &&
            anchorKg > currentKg
        ) {

            daily =
                (
                    anchorKg -
                    currentKg
                ) /
                elapsedDays;

            forecastSource =
                "magazine content decrease";
        }


        console.log(
            "[SILO FORECAST] source:",
            forecastSource,
            "daily:",
            daily,
            "kg/day"
        );

        if (
            daily === null ||
            !Number.isFinite(daily) ||
            daily <= 0
        ) {

            if (dailyEl)
                dailyEl.textContent = "--";

            if (emptyEl)
                emptyEl.textContent = "--";

            if (lastRefillEl)
                lastRefillEl.textContent =
                    formatSiloDateTime(anchorDate);

            if (siloForecastChart) {
                siloForecastChart.destroy();
                siloForecastChart = null;
            }

            return;
        }

        if (dailyEl)
            dailyEl.textContent =
                daily.toFixed(2);

        /*
         * History displayed in the chart begins at the fixed
         * Magazine content anchor.
         */
        let actualRows =
            anchorIndex >= 0
                ? siloHistory.slice(anchorIndex)
                : [];

        actualRows =
            reduceSiloHistoryPoints(
                actualRows,
                40
            );


        /*
         * Make sure the first point is exactly the anchor.
         */
        if (
            !actualRows.length ||
            actualRows[0].date.getTime() !==
                anchorDate.getTime()
        ) {
            actualRows.unshift({
                date: anchorDate,
                kg: anchorKg
            });
        }


        /*
         * Add the current live value at the current time.
         */
        if (
            !actualRows.length ||
            Math.abs(
                actualRows[
                    actualRows.length - 1
                ].date.getTime() -
                now.getTime()
            ) > 30000
        ) {

            actualRows.push({
                date: now,
                kg: currentKg
            });

        } else {

            actualRows[
                actualRows.length - 1
            ] = {
                date: now,
                kg: currentKg
            };
        }


        /*
         * Estimated empty date is calculated from NOW and the
         * current live silo content.
         *
         * The graph start remains fixed at anchorDate.
         */
        const daysToEmpty =
            currentKg / daily;

        const emptyDate =
            new Date(
                now.getTime() +
                daysToEmpty * 86400000
            );

        const daysRemainingEl =
            document.getElementById(
                "siloDaysRemaining"
            );

        if (daysRemainingEl) {
            daysRemainingEl.textContent =
                Math.ceil(daysToEmpty);
        }


        if (emptyEl) {

            emptyEl.textContent =
                emptyDate.toLocaleDateString(
                    undefined,
                    {
                        day: "2-digit",
                        month: "short",
                        year: "numeric"
                    }
                );
        }


        /*
         * The anchor is the latest Magazine content update.
         */
        if (lastRefillEl) {
            /*
             * Last refill is determined only from the actual
             * magazine_content history.
             *
             * Browser localStorage must never override the
             * calculated refill date.
             */
            lastRefillEl.textContent =
                serverSiloSettings
                    ?.last_refill_at
                    ? formatSiloDateTime(
                        new Date(
                            serverSiloSettings
                                .last_refill_at
                        )
                    )
                    : "--";
        }


        /*
         * Chart.js data uses real timestamps.
         *
         * This is important: the horizontal position is now
         * determined by actual elapsed time, not by the number
         * of samples.
         */
        const actualData =
            actualRows.map(
                row => ({
                    x: row.date.getTime(),
                    y: Number(
                        row.kg.toFixed(1)
                    )
                })
            );


        /*
         * Forecast begins exactly at Today/current live value
         * and ends exactly at the estimated empty date.
         */
        const forecastPointCount =
            Math.min(
                30,
                Math.max(
                    8,
                    Math.ceil(daysToEmpty) + 1
                )
            );

        const forecastData = [];

        forecastData.push({
            x: now.getTime(),
            y: Number(
                currentKg.toFixed(1)
            )
        });

        for (
            let i = 1;
            i < forecastPointCount;
            i++
        ) {

            const fraction =
                i /
                (forecastPointCount - 1);

            const timestamp =
                now.getTime() +
                (
                    emptyDate.getTime() -
                    now.getTime()
                ) *
                fraction;

            const kg =
                Math.max(
                    0,
                    currentKg *
                    (1 - fraction)
                );

            forecastData.push({
                x: timestamp,
                y: Number(
                    kg.toFixed(1)
                )
            });
        }

        forecastData[
            forecastData.length - 1
        ] = {
            x: emptyDate.getTime(),
            y: 0
        };


        /*
         * Vertical Today marker.
         *
         * Because the X axis is linear time, Today moves
         * naturally from the fixed Magazine content date
         * toward Estimated empty.
         */
        const todayMarker = {

            id: "siloTodayMarker",

            afterDraw(chart) {

                const xScale =
                    chart.scales.x;

                const chartArea =
                    chart.chartArea;

                if (
                    !xScale ||
                    !chartArea
                )
                    return;

                const x =
                    xScale.getPixelForValue(
                        now.getTime()
                    );

                if (
                    x < chartArea.left ||
                    x > chartArea.right
                )
                    return;

                const ctx =
                    chart.ctx;

                ctx.save();

                ctx.beginPath();
                ctx.setLineDash([4, 4]);
                ctx.strokeStyle =
                    "rgba(255,255,255,.35)";
                ctx.lineWidth = 1;

                ctx.moveTo(
                    x,
                    chartArea.top
                );

                ctx.lineTo(
                    x,
                    chartArea.bottom
                );

                ctx.stroke();

                ctx.setLineDash([]);

                ctx.fillStyle =
                    "rgba(255,255,255,.75)";

                ctx.font =
                    "11px sans-serif";

                ctx.textAlign =
                    "center";

                ctx.fillText(
                    "Today",
                    x,
                    chartArea.top + 12
                );

                ctx.restore();
            }
        };


        if (siloForecastChart) {
            siloForecastChart.destroy();
            siloForecastChart = null;
        }


        siloForecastChart =
            new Chart(
                canvas.getContext("2d"),
                {
                    type: "line",

                    data: {

                        datasets: [
                            {
                                label:
                                    "Actual silo content",
                                data:
                                    actualData,
                                parsing: false,
                                borderWidth: 2,
                                pointRadius: 0,
                                pointHoverRadius: 4,
                                tension: 0.15,
                                spanGaps: false,

                                /*
                                 * Fill from the actual silo-content
                                 * curve down to zero. Together with
                                 * the forecast fill this forms one
                                 * continuous silo "curtain".
                                 */
                                fill: "origin",
                                backgroundColor:
                                    "rgba(255,255,255,.18)"
                            },
                            {
                                label:
                                    "Estimated silo content",
                                data:
                                    forecastData,
                                parsing: false,
                                borderWidth: 2,
                                borderDash: [6, 4],
                                pointRadius: 0,
                                pointHoverRadius: 4,
                                tension: 0.15,
                                spanGaps: false,

                                /*
                                 * Forecast continues the curtain from
                                 * the current live silo level all the
                                 * way to zero at Estimated empty.
                                 */
                                fill: "origin",
                                backgroundColor:
                                    "rgba(255,255,255,.055)"
                            }
                        ]
                    },

                    plugins: [
                        todayMarker
                    ],

                    options: {

                        responsive: true,
                        maintainAspectRatio: false,
                        animation: false,

                        interaction: {
                            intersect: false,
                            mode: "nearest"
                        },

                        plugins: {

                            legend: {
                                display: false
                            },

                            tooltip: {

                                callbacks: {

                                    title(items) {

                                        if (
                                            !items ||
                                            !items.length
                                        )
                                            return "";

                                        const timestamp =
                                            items[0].parsed.x;

                                        return formatSiloDateTime(
                                            new Date(timestamp)
                                        );
                                    },

                                    label(context) {

                                        if (
                                            context.parsed.y === null
                                        )
                                            return "";

                                        return (
                                            context.dataset.label +
                                            ": " +
                                            context.parsed.y
                                                .toFixed(1) +
                                            " kg"
                                        );
                                    }
                                }
                            }
                        },

                        scales: {

                            x: {

                                type: "linear",

                                min:
                                    anchorDate.getTime(),

                                max:
                                    emptyDate.getTime(),

                                grid: {
                                    color:
                                        "rgba(255,255,255,.035)"
                                },

                                ticks: {

                                    maxTicksLimit: 7,

                                    callback(value) {

                                        return formatSiloDate(
                                            new Date(value)
                                        );
                                    }
                                }
                            },

                            y: {

                                beginAtZero: true,

                                title: {
                                    display: true,
                                    text: "kg"
                                },

                                grid: {
                                    color:
                                        "rgba(255,255,255,.045)"
                                }
                            }
                        }
                    }
                }
            );

    } catch(error) {

        console.error(
            "Silo forecast:",
            error
        );

    } finally {

        console.log(
            "[SILO TIMING] forecast FINISHED",
            Math.round(
                performance.now() -
                woodySiloRunStart
            ) + " ms runtime",
            Math.round(
                performance.now() -
                woodySiloPageLoadTime
            ) + " ms after page load"
        );

        siloForecastBusy = false;
    }
}



