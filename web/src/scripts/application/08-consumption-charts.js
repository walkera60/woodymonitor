async function loadWoodyPelletPriceHistory() {

    try {

        const result =
            await api(
                "/settings/pellet-prices"
            );

        woodyPelletPriceHistory =
            Array.isArray(result.prices)
                ? result.prices
                    .map(row => ({
                        time: new Date(
                            row.effective_at
                        ),
                        price:
                            Number(
                                row.price_per_kg
                            )
                    }))
                    .filter(
                        row =>
                            Number.isFinite(
                                row.time.getTime()
                            ) &&
                            Number.isFinite(
                                row.price
                            )
                    )
                    .sort(
                        (a, b) =>
                            a.time - b.time
                    )
                : [];

    } catch (error) {

        console.warn(
            "Unable to load pellet price history",
            error
        );

        woodyPelletPriceHistory = [];
    }
}


function woodyPelletPriceAt(date) {

    let active = null;

    for (
        const row of
        woodyPelletPriceHistory
    ) {

        if (row.time <= date) {
            active = row.price;
        } else {
            break;
        }
    }

    return active;
}


function woodyPelletCostAt(date, kg) {

    const price =
        woodyPelletPriceAt(date);

    if (
        price === null ||
        !Number.isFinite(price)
    ) {
        return null;
    }

    return kg * price;
}


function pelletConsumptionUnit() {

    return (
        pelletConsumptionDisplayMode ===
        "cost"
    )
        ? woodyPelletCurrency
        : "kg";
}


function pelletConsumptionValue(
    kg,
    cost
) {

    if (
        pelletConsumptionDisplayMode ===
        "cost"
    ) {
        return (
            Number.isFinite(cost)
                ? cost
                : null
        );
    }

    return kg;
}


function updatePelletConsumptionModeButtons() {

    const weight =
        document.getElementById(
            "pelletModeWeight"
        );

    const cost =
        document.getElementById(
            "pelletModeCost"
        );

    const toggle =
        document.getElementById(
            "pelletModeToggle"
        );

    const isCost =
        pelletConsumptionDisplayMode ===
        "cost";

    if (weight) {
        weight.classList.toggle(
            "active",
            !isCost
        );
    }

    if (cost) {
        cost.classList.toggle(
            "active",
            isCost
        );
    }

    if (toggle) {
        toggle.classList.toggle(
            "cost",
            isCost
        );

        toggle.setAttribute(
            "aria-checked",
            isCost ? "true" : "false"
        );
    }
}


function togglePelletConsumptionMode() {

    setPelletConsumptionMode(
        pelletConsumptionDisplayMode ===
        "weight"
            ? "cost"
            : "weight"
    );
}


/*
 * Pellet chart API cache.
 *
 * Normal chart updates always fetch fresh data and refresh
 * this cache. Weight/Cost display changes may reuse the most
 * recently loaded data so changing units does not trigger
 * expensive history queries again.
 */

const woodyPelletApiCache =
    new Map();

let woodyPelletPreferCachedApi =
    false;

let woodyPelletCacheResetTimer =
    null;


async function woodyPelletCachedApi(url) {

    if (
        woodyPelletPreferCachedApi &&
        woodyPelletApiCache.has(url)
    ) {

        return woodyPelletApiCache.get(
            url
        );
    }


    const result =
        await api(url);


    woodyPelletApiCache.set(
        url,
        result
    );


    return result;
}


async function setPelletConsumptionMode(mode) {

    if (
        mode !== "weight" &&
        mode !== "cost"
    ) {
        return;
    }

    pelletConsumptionDisplayMode =
        mode;

    localStorage.setItem(
        "woodyPelletConsumptionDisplayMode",
        mode
    );

    updatePelletConsumptionModeButtons();


    /*
     * Weight/Cost is a display-only change.
     * Reuse the data already loaded by the charts.
     */

    woodyPelletPreferCachedApi =
        true;


    if (woodyPelletCacheResetTimer) {

        clearTimeout(
            woodyPelletCacheResetTimer
        );
    }


    try {

        await updatePelletChart();

    } finally {

        woodyPelletCacheResetTimer =
            setTimeout(
                () => {

                    woodyPelletPreferCachedApi =
                        false;

                    woodyPelletCacheResetTimer =
                        null;
                },
                15000
            );
    }
}


function pelletOverviewPeriodText(
    config,
    range
) {

    if (
        !range ||
        config.canvas !==
        "pelletOverview24h"
    ) {
        return;
    }

    const element =
        document.getElementById(
            "pelletOverview24hPeriod"
        );

    if (!element) {
        return;
    }

    const start =
        new Date(range.start);

    const end =
        new Date(
            range.end.getTime() - 1
        );

    const sameDate =
        start.getFullYear() ===
            end.getFullYear() &&
        start.getMonth() ===
            end.getMonth() &&
        start.getDate() ===
            end.getDate();

    const format =
        new Intl.DateTimeFormat(
            undefined,
            {
                day: "numeric",
                month: "short",
                year: "numeric"
            }
        );

    if (sameDate) {

        element.textContent =
            format.format(start);

    } else {

        element.textContent =
            format.format(start) +
            " – " +
            format.format(end);
    }
}


async function updatePelletOverviewChart(config) {

    /*
     * --------------------------------------------------------
     * PELLET CONSUMPTION
     * --------------------------------------------------------
     */

    const range =
        pelletOverviewRange(
            config
        );

    pelletOverviewPeriodText(
        config,
        range
    );


    const pelletUrl =
        range
            ? (
                "/consumption/pellets" +
                "?start=" +
                encodeURIComponent(
                    range.start.toISOString()
                ) +
                "&end=" +
                encodeURIComponent(
                    range.end.toISOString()
                )
            )
            : (
                `/consumption/pellets?hours=${config.hours}`
            );


    const result =
        await woodyPelletCachedApi(
            pelletUrl
        );

    const rows =
        Array.isArray(result.data)
            ? result.data
            : [];


    const buckets = new Map();


    for (const row of rows) {

        const timestamp =
            new Date(row.timestamp);

        const kg =
            Number(row.kg);

        if (
            !Number.isFinite(timestamp.getTime()) ||
            !Number.isFinite(kg)
        ) {
            continue;
        }


        const bucketDate =
            pelletOverviewBucketDate(
                timestamp,
                config.mode
            );

        const key =
            bucketDate.getTime();


        if (!buckets.has(key)) {

            buckets.set(
                key,
                {
                    date: bucketDate,
                    kg: 0,
                    cost: 0,
                    hasCost: false,
                    temperatures: [],
                    temperaturesAll: [],
                    powers: []
                }
            );
        }


        const bucket =
            buckets.get(key);

        bucket.kg += kg;

        const rowCost =
            Number(row.cost);

        if (
            row.cost !== null &&
            row.cost !== undefined &&
            Number.isFinite(rowCost)
        ) {
            bucket.cost += rowCost;
            bucket.hasCost = true;
        }
    }



    /*
     * --------------------------------------------------------
     * IMPORTED PELLMON HISTORY FOR MONTH VIEW
     * --------------------------------------------------------
     *
     * PellMon history may contain daily or monthly rows.
     *
     * Daily imports are accumulated into the corresponding
     * month. Woody Monitor consumption is then included only
     * for dates not covered by imported PellMon history.
     *
     * This prevents double counting while allowing a month
     * to contain both historical PellMon days and newer
     * Woody Monitor days.
     * --------------------------------------------------------
     */

    if (
        config.mode === "month" &&
        range
    ) {

        try {

            const days =
                Math.min(
                    4000,
                    Math.ceil(
                        (
                            Date.now() -
                            range.start.getTime()
                        ) /
                        86400000
                    ) + 3
                );

            const overview =
                await woodyPelletCachedApi(
                    `/consumption/overview?days=${days}`
                );

            const imported =
                Array.isArray(
                    overview.imported
                )
                    ? overview.imported
                    : [];

            const importedMonthTotals =
                new Map();

            const importedFullMonths =
                new Set();

            const importedDays =
                new Set();


            for (const row of imported) {

                const period =
                    String(
                        row.period || ""
                    );

                const type =
                    String(
                        row.period_type || ""
                    );

                const kg =
                    Number(
                        row.pellet_kg
                    );

                if (!Number.isFinite(kg)) {
                    continue;
                }


                let date = null;
                let monthKey = null;


                if (type === "day") {

                    date =
                        new Date(
                            period +
                            "T12:00:00"
                        );

                    if (
                        !Number.isFinite(
                            date.getTime()
                        )
                    ) {
                        continue;
                    }

                    importedDays.add(
                        period
                    );

                    monthKey =
                        period.slice(
                            0,
                            7
                        );

                } else if (
                    type === "month"
                ) {

                    date =
                        new Date(
                            period +
                            "-01T12:00:00"
                        );

                    if (
                        !Number.isFinite(
                            date.getTime()
                        )
                    ) {
                        continue;
                    }

                    monthKey =
                        period;

                    importedFullMonths.add(
                        period
                    );

                } else {

                    continue;
                }


                if (
                    date < range.start ||
                    date >= range.end
                ) {
                    continue;
                }


                if (
                    !importedMonthTotals.has(
                        monthKey
                    )
                ) {

                    importedMonthTotals.set(
                        monthKey,
                        {
                            kg: 0,
                            cost: 0,
                            hasCost: false
                        }
                    );
                }


                const total =
                    importedMonthTotals.get(
                        monthKey
                    );

                total.kg += kg;


                /*
                 * Historical cost is only calculated when
                 * a pellet price actually existed at the
                 * imported consumption date.
                 */

                const cost =
                    woodyPelletCostAt(
                        date,
                        kg
                    );

                if (
                    cost !== null &&
                    Number.isFinite(cost)
                ) {

                    total.cost += cost;
                    total.hasCost = true;
                }
            }


            /*
             * Rebuild pellet kg/cost for each affected month.
             *
             * Imported PellMon data is authoritative for its
             * imported dates. Woody data outside those dates
             * remains available.
             */

            for (
                const [
                    monthKey,
                    importedTotal
                ] of importedMonthTotals
            ) {

                const monthDate =
                    new Date(
                        monthKey +
                        "-01T12:00:00"
                    );

                const bucketDate =
                    pelletOverviewBucketDate(
                        monthDate,
                        "month"
                    );

                const key =
                    bucketDate.getTime();

                const bucket =
                    buckets.get(key);

                if (!bucket) {

                    buckets.set(
                        key,
                        {
                            date:
                                bucketDate,

                            kg:
                                importedTotal.kg,

                            cost:
                                importedTotal.cost,

                            hasCost:
                                importedTotal.hasCost,

                            temperatures: [],
                            temperaturesAll: [],
                            powers: []
                        }
                    );

                    continue;
                }


                /*
                 * If the complete month is imported,
                 * replace Woody consumption entirely.
                 */

                if (
                    importedFullMonths.has(
                        monthKey
                    )
                ) {

                    bucket.kg =
                        importedTotal.kg;

                    bucket.cost =
                        importedTotal.cost;

                    bucket.hasCost =
                        importedTotal.hasCost;

                    continue;
                }


                /*
                 * Daily PellMon imports:
                 *
                 * The current /consumption/pellets response
                 * only covers Woody Monitor's available
                 * feeder history. The imported daily history
                 * predates that data in the normal migration
                 * case, so it can safely be added here.
                 *
                 * Imported days remain explicitly tracked so
                 * future merge logic can distinguish them.
                 */

                bucket.kg +=
                    importedTotal.kg;

                if (
                    importedTotal.hasCost
                ) {

                    bucket.cost +=
                        importedTotal.cost;

                    bucket.hasCost =
                        true;
                }
            }


        } catch (error) {

            console.warn(
                "Unable to load imported PellMon history",
                error
            );
        }
    }


    /*
     * --------------------------------------------------------
     * TEMPERATURE + BOILER POWER
     * --------------------------------------------------------
     */

    try {

        if (config.mode === "hour") {

            const hourlyMetricsUrl =
                range
                    ? (
                        "/consumption/overview/hourly" +
                        "?start=" +
                        encodeURIComponent(
                            range.start.toISOString()
                        ) +
                        "&end=" +
                        encodeURIComponent(
                            range.end.toISOString()
                        )
                    )
                    : (
                        `/consumption/overview/hourly?hours=${config.hours}`
                    );


            const metrics =
                await woodyPelletCachedApi(
                    hourlyMetricsUrl
                );

            const metricRows =
                Array.isArray(metrics.data)
                    ? metrics.data
                    : [];


            for (const row of metricRows) {

                const timestamp =
                    new Date(row.timestamp);

                if (
                    !Number.isFinite(
                        timestamp.getTime()
                    )
                ) {
                    continue;
                }


                const bucketDate =
                    pelletOverviewBucketDate(
                        timestamp,
                        "hour"
                    );

                const key =
                    bucketDate.getTime();


                if (!buckets.has(key)) {

                    buckets.set(
                        key,
                        {
                            date: bucketDate,
                            kg: 0,
                            temperatures: [],
                            temperaturesAll: [],
                            powers: []
                        }
                    );
                }


                const bucket =
                    buckets.get(key);


                const temperature =
                    Number(
                        row.outside_temp_avg
                    );

                if (
                    row.outside_temp_avg !== null &&
                    Number.isFinite(temperature)
                ) {
                    bucket.temperatures.push(
                        temperature
                    );
                }


                const power =
                    Number(
                        row.power_avg
                    );

                if (
                    row.power_avg !== null &&
                    Number.isFinite(power)
                ) {
                    bucket.powers.push(
                        power
                    );
                }
            }

        } else {

            const days =
                range
                    ? Math.min(
                        2000,
                        Math.ceil(
                            (
                                Date.now() -
                                range.start.getTime()
                            ) /
                            86400000
                        ) + 3
                    )
                    : (
                        Math.ceil(
                            config.hours / 24
                        ) + 2
                    );

            const metrics =
                await woodyPelletCachedApi(
                    `/consumption/overview?days=${days}`
                );

            const metricRows =
                Array.isArray(metrics.daily)
                    ? metrics.daily
                    : [];


            for (const row of metricRows) {

                const timestamp =
                    new Date(
                        row.date +
                        "T12:00:00"
                    );


                if (
                    range &&
                    (
                        timestamp < range.start ||
                        timestamp >= range.end
                    )
                ) {
                    continue;
                }


                const bucketDate =
                    pelletOverviewBucketDate(
                        timestamp,
                        config.mode
                    );

                const key =
                    bucketDate.getTime();


                if (!buckets.has(key)) {

                    buckets.set(
                        key,
                        {
                            date: bucketDate,
                            kg: 0,
                            temperatures: [],
                            temperaturesAll: [],
                            powers: []
                        }
                    );
                }


                const bucket =
                    buckets.get(key);


                const temperature =
                    Number(
                        row.outside_temp_avg
                    );

                if (
                    row.outside_temp_avg !== null &&
                    Number.isFinite(temperature)
                ) {
                    bucket.temperatures.push(
                        temperature
                    );
                }


                const power =
                    Number(
                        row.power_avg
                    );

                if (
                    row.power_avg !== null &&
                    Number.isFinite(power)
                ) {
                    bucket.powers.push(
                        power
                    );
                }
            }
        }

    } catch (error) {

        console.warn(
            "Unable to load chart metrics",
            error
        );
    }


    /*
     * --------------------------------------------------------
     * COMPLETE-PERIOD OUTDOOR TEMPERATURE
     * --------------------------------------------------------
     *
     * This is separate from the temperature measured only
     * while pellets are being fed.
     */

    try {

        let allTemperatureUrl;

        if (config.mode === "hour") {

            allTemperatureUrl =
                range
                    ? (
                        "/consumption/outdoor-temperature" +
                        "?mode=hour" +
                        "&start=" +
                        encodeURIComponent(
                            range.start.toISOString()
                        ) +
                        "&end=" +
                        encodeURIComponent(
                            range.end.toISOString()
                        )
                    )
                    : (
                        "/consumption/outdoor-temperature" +
                        `?mode=hour&hours=${config.hours}`
                    );

        } else {

            allTemperatureUrl =
                range
                    ? (
                        "/consumption/outdoor-temperature" +
                        "?mode=day" +
                        "&start=" +
                        encodeURIComponent(
                            range.start.toISOString()
                        ) +
                        "&end=" +
                        encodeURIComponent(
                            range.end.toISOString()
                        )
                    )
                    : (
                        "/consumption/outdoor-temperature" +
                        "?mode=day&days=" +
                        Math.min(
                            4000,
                            Math.ceil(
                                config.hours / 24
                            ) + 2
                        )
                    );
        }


        const allTemperatureResult =
            await woodyPelletCachedApi(
                allTemperatureUrl
            );

        const allTemperatureRows =
            Array.isArray(
                allTemperatureResult.data
            )
                ? allTemperatureResult.data
                : [];


        for (
            const row of allTemperatureRows
        ) {

            const timestamp =
                config.mode === "hour"
                    ? new Date(
                        row.timestamp
                    )
                    : new Date(
                        row.date +
                        "T12:00:00"
                    );

            if (
                !Number.isFinite(
                    timestamp.getTime()
                )
            ) {
                continue;
            }


            if (
                range &&
                (
                    timestamp < range.start ||
                    timestamp >= range.end
                )
            ) {
                continue;
            }


            const bucketDate =
                pelletOverviewBucketDate(
                    timestamp,
                    config.mode
                );

            const key =
                bucketDate.getTime();


            if (!buckets.has(key)) {

                buckets.set(
                    key,
                    {
                        date: bucketDate,
                        kg: 0,
                        temperatures: [],
                        temperaturesAll: [],
                        powers: []
                    }
                );
            }


            const temperature =
                Number(
                    row.outside_temp_avg
                );

            if (
                row.outside_temp_avg !== null &&
                Number.isFinite(
                    temperature
                )
            ) {

                buckets
                    .get(key)
                    .temperaturesAll
                    .push(
                        temperature
                    );
            }
        }

    } catch (error) {

        console.warn(
            "Unable to load complete-period outdoor temperature",
            error
        );
    }


    pelletOverviewSeedBuckets(
        buckets,
        config,
        range
    );


    const items =
        Array.from(
            buckets.values()
        ).sort(
            (a, b) =>
                a.date - b.date
        );


    function arrayAverage(values) {

        if (!values.length) {
            return null;
        }

        return (
            values.reduce(
                (sum, value) =>
                    sum + value,
                0
            ) /
            values.length
        );
    }


    /*
     * CONSUMPTION PER PERIOD
     *
     * Each bar represents consumption in that specific
     * hour/day/month. It is intentionally NOT cumulative.
     */

    const actual =
        items.map(
            item =>
                pelletConsumptionValue(
                    item.kg,
                    item.hasCost
                        ? item.cost
                        : null
                )
        );


    const totalKg =
        items.reduce(
            (sum, item) =>
                sum + item.kg,
            0
        );

    const totalCost =
        items.reduce(
            (sum, item) =>
                sum +
                (
                    item.hasCost
                        ? item.cost
                        : 0
                ),
            0
        );

    const totalValue =
        pelletConsumptionDisplayMode ===
        "cost"
            ? totalCost
            : totalKg;


    const bucketCount =
        Math.max(
            items.length,
            1
        );


    const averagePerBucket =
        totalValue /
        bucketCount;


    /*
     * Estimated consumption/cost is shown only for the
     * currently running hour/day/week/month.
     *
     * Completed and historical periods contain actual
     * consumption only.
     */

    const estimated =
        items.map(
            item =>
                pelletOverviewIsCurrentBucket(
                    item.date,
                    config.mode
                )
                    ? averagePerBucket
                    : null
        );


    const outdoorTemperatures =
        items.map(
            item =>
                arrayAverage(
                    item.temperatures
                )
        );


    const averageOutdoorTemperatures =
        items.map(
            item =>
                arrayAverage(
                    item.temperaturesAll
                )
        );


    const boilerPowers =
        items.map(
            item =>
                arrayAverage(
                    item.powers
                )
        );


    const labels =
        items.map(
            item =>
                pelletOverviewLabel(
                    item.date,
                    config.mode
                )
        );


    /*
     * --------------------------------------------------------
     * SAME MONTH PREVIOUS YEAR
     * --------------------------------------------------------
     *
     * Only used by Last 12 months.
     */

    let previousYearValues = null;
    let previousYearLabels = null;


    if (
        config.canvas === "pelletOverview12m" &&
        config.mode === "month" &&
        range
    ) {

        try {

            const previousStart =
                new Date(
                    range.start.getFullYear() - 1,
                    range.start.getMonth(),
                    1,
                    0, 0, 0, 0
                );

            const previousEnd =
                new Date(
                    range.end.getFullYear() - 1,
                    range.end.getMonth(),
                    1,
                    0, 0, 0, 0
                );


            const previousMonths =
                new Map();


            function ensurePreviousMonth(key) {

                if (!previousMonths.has(key)) {

                    previousMonths.set(
                        key,
                        {
                            kg: 0,
                            cost: 0,
                            hasCost: false,
                            hasData: false
                        }
                    );
                }

                return previousMonths.get(key);
            }


            /*
             * Woody Monitor history.
             */

            const previousResult =
                await woodyPelletCachedApi(
                    "/consumption/pellets" +
                    "?start=" +
                    encodeURIComponent(
                        previousStart.toISOString()
                    ) +
                    "&end=" +
                    encodeURIComponent(
                        previousEnd.toISOString()
                    )
                );

            const previousRows =
                Array.isArray(previousResult.data)
                    ? previousResult.data
                    : [];


            for (const row of previousRows) {

                const timestamp =
                    new Date(row.timestamp);

                const kg =
                    Number(row.kg);

                if (
                    !Number.isFinite(
                        timestamp.getTime()
                    ) ||
                    !Number.isFinite(kg)
                ) {
                    continue;
                }

                const key =
                    timestamp.getFullYear() +
                    "-" +
                    String(
                        timestamp.getMonth() + 1
                    ).padStart(2, "0");

                const target =
                    ensurePreviousMonth(key);

                target.kg += kg;
                target.hasData = true;

                const rowCost =
                    Number(row.cost);

                if (
                    row.cost !== null &&
                    row.cost !== undefined &&
                    Number.isFinite(rowCost)
                ) {

                    target.cost += rowCost;
                    target.hasCost = true;
                }
            }


            /*
             * PellMon imported history.
             */

            const days =
                Math.min(
                    4000,
                    Math.ceil(
                        (
                            Date.now() -
                            previousStart.getTime()
                        ) /
                        86400000
                    ) + 3
                );

            const overview =
                await woodyPelletCachedApi(
                    `/consumption/overview?days=${days}`
                );

            const imported =
                Array.isArray(
                    overview.imported
                )
                    ? overview.imported
                    : [];


            const importedTotals =
                new Map();

            const importedFullMonths =
                new Set();


            for (const row of imported) {

                const period =
                    String(
                        row.period || ""
                    );

                const type =
                    String(
                        row.period_type || ""
                    );

                const kg =
                    Number(
                        row.pellet_kg
                    );

                if (!Number.isFinite(kg)) {
                    continue;
                }


                let date;
                let monthKey;


                if (type === "day") {

                    date =
                        new Date(
                            period +
                            "T12:00:00"
                        );

                    monthKey =
                        period.slice(0, 7);

                } else if (
                    type === "month"
                ) {

                    date =
                        new Date(
                            period +
                            "-01T12:00:00"
                        );

                    monthKey =
                        period;

                    importedFullMonths.add(
                        monthKey
                    );

                } else {

                    continue;
                }


                if (
                    !Number.isFinite(
                        date.getTime()
                    ) ||
                    date < previousStart ||
                    date >= previousEnd
                ) {
                    continue;
                }


                if (
                    !importedTotals.has(
                        monthKey
                    )
                ) {

                    importedTotals.set(
                        monthKey,
                        {
                            kg: 0,
                            cost: 0,
                            hasCost: false
                        }
                    );
                }


                const total =
                    importedTotals.get(
                        monthKey
                    );

                total.kg += kg;


                const cost =
                    woodyPelletCostAt(
                        date,
                        kg
                    );

                if (
                    cost !== null &&
                    Number.isFinite(cost)
                ) {

                    total.cost += cost;
                    total.hasCost = true;
                }
            }


            for (
                const [
                    monthKey,
                    importedTotal
                ] of importedTotals
            ) {

                const target =
                    ensurePreviousMonth(
                        monthKey
                    );


                if (
                    importedFullMonths.has(
                        monthKey
                    )
                ) {

                    target.kg =
                        importedTotal.kg;

                    target.cost =
                        importedTotal.cost;

                    target.hasCost =
                        importedTotal.hasCost;

                } else {

                    target.kg +=
                        importedTotal.kg;

                    if (
                        importedTotal.hasCost
                    ) {

                        target.cost +=
                            importedTotal.cost;

                        target.hasCost =
                            true;
                    }
                }

                target.hasData = true;
            }


            /*
             * Match every visible month with the same month
             * exactly one year earlier.
             */

            previousYearValues =
                items.map(
                    item => {

                        const previousDate =
                            new Date(
                                item.date.getFullYear() - 1,
                                item.date.getMonth(),
                                1
                            );

                        const key =
                            previousDate.getFullYear() +
                            "-" +
                            String(
                                previousDate.getMonth() + 1
                            ).padStart(2, "0");

                        const previous =
                            previousMonths.get(key);

                        if (
                            !previous ||
                            !previous.hasData
                        ) {
                            return null;
                        }

                        return pelletConsumptionValue(
                            previous.kg,
                            previous.hasCost
                                ? previous.cost
                                : null
                        );
                    }
                );


            previousYearLabels =
                items.map(
                    item => {

                        const previousDate =
                            new Date(
                                item.date.getFullYear() - 1,
                                item.date.getMonth(),
                                1
                            );

                        return previousDate
                            .toLocaleDateString(
                                "en-GB",
                                {
                                    month: "short",
                                    year: "numeric"
                                }
                            );
                    }
                );


        } catch (error) {

            console.warn(
                "Unable to load previous-year monthly consumption",
                error
            );

            previousYearValues = null;
            previousYearLabels = null;
        }
    }


    /*
     * HIGHEST CONSUMPTION BUCKET
     */

    let highest = null;

    for (const item of items) {

        const displayValue =
            pelletConsumptionValue(
                item.kg,
                item.hasCost
                    ? item.cost
                    : null
            );

        if (
            displayValue === null ||
            !Number.isFinite(
                displayValue
            )
        ) {
            continue;
        }

        if (
            !highest ||
            displayValue >
            highest.displayValue
        ) {
            highest = {
                ...item,
                displayValue:
                    displayValue
            };
        }
    }


    const canvas =
        document.getElementById(
            config.canvas
        );

    if (!canvas) {
        return;
    }


    if (
        pelletOverviewCharts[
            config.canvas
        ]
    ) {

        pelletOverviewCharts[
            config.canvas
        ].destroy();
    }


    pelletOverviewCharts[
        config.canvas
    ] = new Chart(
        canvas.getContext("2d"),
        {

            type: "bar",

            data: {

                labels: labels,

                datasets: [

                    {
                        label:
                            pelletConsumptionDisplayMode === "cost"
                                ? "Estimated cost"
                                : "Estimated consumption",

                        data:
                            estimated,

                        backgroundColor:
                            pelletConsumptionDisplayMode === "cost"
                                ? "rgba(168, 85, 247, 0.22)"
                                : "rgba(59, 130, 246, 0.22)",

                        borderColor:
                            pelletConsumptionDisplayMode === "cost"
                                ? "rgba(168, 85, 247, 0.48)"
                                : "rgba(59, 130, 246, 0.48)",

                        borderWidth:
                            1,

                        grouped:
                            false,

                        order:
                            3,

                        barPercentage:
                            0.62,

                        categoryPercentage:
                            0.82
                    },


                    {
                        label:
                            pelletConsumptionDisplayMode === "cost"
                                ? "Actual cost"
                                : "Actual consumption",

                        data:
                            actual,

                        backgroundColor:
                            pelletConsumptionDisplayMode === "cost"
                                ? "rgba(168, 85, 247, 0.70)"
                                : "rgba(59, 130, 246, 0.70)",

                        borderColor:
                            pelletConsumptionDisplayMode === "cost"
                                ? "rgba(168, 85, 247, 0.95)"
                                : "rgba(59, 130, 246, 0.95)",

                        borderWidth:
                            1,

                        grouped:
                            false,

                        order:
                            2,

                        barPercentage:
                            0.62,

                        categoryPercentage:
                            0.82
                    },


                    ...(
                        previousYearValues
                            ? [
                                {
                                    label:
                                        pelletConsumptionDisplayMode === "cost"
                                            ? "Same month previous year cost"
                                            : "Same month previous year",

                                    data:
                                        previousYearValues,

                                    backgroundColor:
                                        pelletConsumptionDisplayMode === "cost"
                                            ? "rgba(216, 180, 254, 0.42)"
                                            : "rgba(147, 197, 253, 0.42)",

                                    borderColor:
                                        pelletConsumptionDisplayMode === "cost"
                                            ? "rgba(216, 180, 254, 0.90)"
                                            : "rgba(147, 197, 253, 0.90)",

                                    borderWidth:
                                        1,

                                    borderDash:
                                        [4, 3],

                                    grouped:
                                        false,

                                    order:
                                        1,

                                    barPercentage:
                                        0.34,

                                    categoryPercentage:
                                        0.82,

                                    woodyPreviousYear:
                                        true,

                                    woodyPreviousYearLabels:
                                        previousYearLabels
                                }
                            ]
                            : []
                    ),


                    {
                        type:
                            "line",

                        label:
                            "Average outdoor temperature",

                        data:
                            averageOutdoorTemperatures,

                        yAxisID:
                            "temperature",

                        borderColor:
                            "rgba(56, 189, 248, 0.95)",

                        backgroundColor:
                            "rgba(56, 189, 248, 0.12)",

                        borderWidth:
                            2,

                        pointRadius:
                            2,

                        pointHoverRadius:
                            4,

                        tension:
                            0.25,

                        spanGaps:
                            false,

                        order:
                            1
                    },


                    {
                        type:
                            "line",

                        label:
                            "Outdoor temp while heating",

                        data:
                            outdoorTemperatures,

                        yAxisID:
                            "temperature",

                        borderColor:
                            "rgba(245, 158, 11, 0.95)",

                        backgroundColor:
                            "rgba(245, 158, 11, 0.15)",

                        borderWidth:
                            2,

                        pointRadius:
                            2,

                        pointHoverRadius:
                            4,

                        tension:
                            0.25,

                        spanGaps:
                            false,

                        order:
                            1
                    },


                    {
                        type:
                            "line",

                        label:
                            "Average boiler power",

                        data:
                            boilerPowers,

                        yAxisID:
                            "power",

                        borderColor:
                            "rgba(16, 185, 129, 0.95)",

                        backgroundColor:
                            "rgba(16, 185, 129, 0.12)",

                        borderWidth:
                            2,

                        pointRadius:
                            2,

                        pointHoverRadius:
                            4,

                        tension:
                            0.25,

                        spanGaps:
                            false,

                        order:
                            0
                    }

                ]

            },


            options: {

                responsive: true,

                maintainAspectRatio: false,

                interaction: {
                    mode: "index",
                    intersect: false,
                    axis: "x"
                },

                hover: {
                    mode: "nearest",
                    intersect: false
                },


                plugins: {

                    legend: {
                        display: true,
                        position: "bottom",

                        labels: {
                            boxWidth: 18,
                            boxHeight: 3,
                            padding: 12,
                            font: {
                                size: 11
                            },
                            usePointStyle: false
                        }
                    },


                    tooltip: {

                        callbacks: {

                            label:
                                function(context) {

                                    const value =
                                        Number(
                                            context.raw
                                        );

                                    if (
                                        context.dataset.yAxisID ===
                                        "temperature"
                                    ) {

                                        return (
                                            context.dataset.label +
                                            ": " +
                                            (
                                                Number.isFinite(value)
                                                    ? value.toFixed(1) +
                                                      " °C"
                                                    : "--"
                                            )
                                        );
                                    }


                                    if (
                                        context.dataset.yAxisID ===
                                        "power"
                                    ) {

                                        return (
                                            context.dataset.label +
                                            ": " +
                                            (
                                                Number.isFinite(value)
                                                    ? value.toFixed(1) +
                                                      " %"
                                                    : "--"
                                            )
                                        );
                                    }


                                    if (
                                        context.dataset
                                            .woodyPreviousYear
                                    ) {

                                        const previousLabel =
                                            context.dataset
                                                .woodyPreviousYearLabels?.[
                                                    context.dataIndex
                                                ];

                                        return (
                                            (
                                                previousLabel
                                                    ? previousLabel
                                                    : context.dataset.label
                                            ) +
                                            ": " +
                                            (
                                                Number.isFinite(value)
                                                    ? value.toFixed(2) +
                                                      " " +
                                                      pelletConsumptionUnit()
                                                    : "--"
                                            )
                                        );
                                    }


                                    return (
                                        context.dataset.label +
                                        ": " +
                                        (
                                            Number.isFinite(value)
                                                ? value.toFixed(2) +
                                                  " " +
                                                  pelletConsumptionUnit()
                                                : "--"
                                        )
                                    );
                                }

                        }

                    }

                },


                scales: {

                    x: {

                        grid: {
                            display: false
                        },

                        ticks: {

                            maxRotation:
                                0,

                            autoSkip:
                                true,

                            maxTicksLimit:
                                config.mode === "hour"
                                    ? 8
                                    : config.mode === "day"
                                        ? 10
                                        : 12
                        }

                    },


                    y: {

                        beginAtZero:
                            true,

                        position:
                            "left",

                        title: {
                            display:
                                pelletOverviewShowAxisTitles(),
                            text:
                                pelletConsumptionDisplayMode === "cost"
                                    ? "Pellet cost " + pelletConsumptionUnit()
                                    : "Pellet consumption kg"
                        }

                    },


                    temperature: {

                        type:
                            "linear",

                        position:
                            "right",

                        grid: {
                            drawOnChartArea: false
                        },

                        title: {
                            display:
                                pelletOverviewShowAxisTitles(),
                            text: "Outdoor temperature °C"
                        },

                        ticks: {

                            callback:
                                function(value) {
                                    return value +
                                        " °C";
                                }

                        }

                    },


                    power: {

                        type:
                            "linear",

                        position:
                            "right",

                        min:
                            0,

                        max:
                            100,

                        grid: {
                            drawOnChartArea: false
                        },

                        title: {
                            display:
                                pelletOverviewShowAxisTitles(),
                            text: "Boiler power %"
                        },

                        ticks: {

                            callback:
                                function(value) {
                                    return value +
                                        " %";
                                }

                        }

                    }

                }

            }

        }
    );


    pelletOverviewEnableDrag(
        canvas,
        config
    );

    pelletOverviewUpdateNavigationButtons(
        config
    );


    /*
     * FOOTER
     *
     * Weight:
     * kg/hour, kg/day, kg/week, kg/month
     *
     * Cost:
     * DKK/hour, DKK/day, DKK/week, DKK/month
     */

    const averageElement =
        document.getElementById(
            config.averageElement
        );

    const totalElement =
        document.getElementById(
            config.totalElement
        );

    const highestElement =
        document.getElementById(
            config.highestElement
        );


    const displayUnit =
        pelletConsumptionUnit();

    const periodUnit =
        pelletOverviewPeriodUnit(
            config.mode
        );


    /*
     * Average is based on the selected display mode.
     *
     * Weight -> kg / period
     * Cost   -> currency / period
     */

    let averageDivisor;

    if (config.mode === "hour") {

        averageDivisor = 24;

    } else if (config.mode === "day") {

        averageDivisor =
            Math.max(
                config.hours / 24,
                1
            );

    } else {

        averageDivisor =
            Math.max(
                items.length,
                1
            );
    }


    const averageValue =
        totalValue /
        averageDivisor;


    if (averageElement) {

        averageElement.textContent =
            Number.isFinite(averageValue)
                ? (
                    averageValue.toLocaleString(
                        "en-GB",
                        {
                            minimumFractionDigits: 2,
                            maximumFractionDigits: 2
                        }
                    ) +
                    " " +
                    displayUnit +
                    "/" +
                    periodUnit
                )
                : "--";
    }


    if (totalElement) {

        totalElement.textContent =
            Number.isFinite(totalValue)
                ? (
                    totalValue.toLocaleString(
                        "en-GB",
                        {
                            minimumFractionDigits: 2,
                            maximumFractionDigits: 2
                        }
                    ) +
                    " " +
                    displayUnit
                )
                : "--";
    }


    if (highestElement) {

        const highestPower =
            highest
                ? arrayAverage(
                    highest.powers
                )
                : null;

        const highestPeriod =
            highest
                ? pelletOverviewHighestPeriodLabel(
                    highest.date,
                    config.mode
                )
                : "--";


        highestElement.title =
            (
                highestPeriod +
                " • Average boiler power: " +
                (
                    Number.isFinite(
                        highestPower
                    )
                        ? highestPower.toFixed(1) +
                          " %"
                        : "--"
                )
            );

        highestElement.style.cursor =
            "help";


        if (!highest) {

            highestElement.textContent =
                "--";

        } else {

            const temperature =
                arrayAverage(
                    highest.temperatures
                );

            highestElement.textContent =
                highestPeriod +
                " · " +
                highest.displayValue.toLocaleString(
                    "en-GB",
                    {
                        minimumFractionDigits: 2,
                        maximumFractionDigits: 2
                    }
                ) +
                " " +
                displayUnit +
                " · " +
                (
                    temperature !== null
                        ? temperature.toFixed(1) +
                          " °C"
                        : "temperature --"
                );
        }
    }

}





