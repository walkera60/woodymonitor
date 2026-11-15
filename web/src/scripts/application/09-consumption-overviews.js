async function updatePelletFiveYearChart() {

    const result =
        await woodyPelletCachedApi(
            "/consumption/overview?days=3653"
        );


    const daily =
        Array.isArray(result.daily)
            ? result.daily
            : [];


    const imported =
        Array.isArray(result.imported)
            ? result.imported
            : [];


    let completeTemperatureRows = [];

    try {

        const completeTemperatureResult =
            await woodyPelletCachedApi(
                "/consumption/outdoor-temperature" +
                "?mode=day&days=3653"
            );

        completeTemperatureRows =
            Array.isArray(
                completeTemperatureResult.data
            )
                ? completeTemperatureResult.data
                : [];

    } catch (error) {

        console.warn(
            "Unable to load 10-year outdoor temperature",
            error
        );
    }


    const now =
        new Date();

    const firstYear =
        now.getFullYear() - 9;


    const years = [];

    for (
        let year = firstYear;
        year <= now.getFullYear();
        year++
    ) {

        years.push({
            year: year,
            pelletKg: 0,
            pelletCost: 0,
            hasCost: false,
            temperatures: [],
            temperaturesAll: [],
            powers: []
        });
    }


    const yearMap =
        new Map(
            years.map(
                item => [
                    item.year,
                    item
                ]
            )
        );


    /*
     * IMPORTED PELLET HISTORY
     */

    for (const row of imported) {

        const year =
            Number(
                String(
                    row.period
                ).slice(0, 4)
            );


        const target =
            yearMap.get(year);

        if (!target) {
            continue;
        }


        const kg =
            Number(
                row.pellet_kg
            );

        if (Number.isFinite(kg)) {

            target.pelletKg += kg;

            const period =
                String(
                    row.period || ""
                );

            let costDate = null;

            if (
                row.period_type ===
                "day"
            ) {

                costDate =
                    new Date(
                        period +
                        "T12:00:00"
                    );

            } else if (
                row.period_type ===
                "month"
            ) {

                costDate =
                    new Date(
                        period +
                        "-01T12:00:00"
                    );
            }

            if (
                costDate &&
                Number.isFinite(
                    costDate.getTime()
                )
            ) {

                const cost =
                    woodyPelletCostAt(
                        costDate,
                        kg
                    );

                if (
                    cost !== null &&
                    Number.isFinite(cost)
                ) {

                    target.pelletCost +=
                        cost;

                    target.hasCost =
                        true;
                }
            }
        }
    }


    const importedMonths =
        new Set(
            imported
                .filter(
                    row =>
                        row.period_type ===
                        "month"
                )
                .map(
                    row =>
                        String(row.period)
                )
        );


    const importedDays =
        new Set(
            imported
                .filter(
                    row =>
                        row.period_type ===
                        "day"
                )
                .map(
                    row =>
                        String(row.period)
                )
        );


    /*
     * COMPLETE-PERIOD OUTDOOR TEMPERATURE
     */

    for (const row of completeTemperatureRows) {

        const date =
            String(
                row.date || ""
            );

        const year =
            Number(
                date.slice(
                    0,
                    4
                )
            );

        const target =
            yearMap.get(year);

        if (!target) {
            continue;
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

            target.temperaturesAll.push(
                temperature
            );
        }
    }


    /*
     * WOODY MONITOR DAILY DATA
     */

    for (const row of daily) {

        const date =
            String(
                row.date
            );

        const year =
            Number(
                date.slice(
                    0,
                    4
                )
            );


        const target =
            yearMap.get(year);

        if (!target) {
            continue;
        }


        const month =
            date.slice(
                0,
                7
            );


        if (
            !importedMonths.has(month) &&
            !importedDays.has(date)
        ) {

            const kg =
                Number(
                    row.pellet_kg
                );

            if (Number.isFinite(kg)) {

                target.pelletKg += kg;

                const costDate =
                    new Date(
                        date +
                        "T12:00:00"
                    );

                const cost =
                    woodyPelletCostAt(
                        costDate,
                        kg
                    );

                if (
                    cost !== null &&
                    Number.isFinite(cost)
                ) {

                    target.pelletCost +=
                        cost;

                    target.hasCost =
                        true;
                }
            }
        }


        const temperature =
            Number(
                row.outside_temp_avg
            );

        if (
            row.outside_temp_avg !== null &&
            Number.isFinite(temperature)
        ) {

            target.temperatures.push(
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

            target.powers.push(
                power
            );
        }
    }


    function avg(values) {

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


    const labels =
        years.map(
            item =>
                String(
                    item.year
                )
        );


    const pelletValues =
        years.map(
            item =>
                item.pelletKg
        );


    const pelletCostValues =
        years.map(
            item =>
                item.hasCost
                    ? item.pelletCost
                    : null
        );


    const pelletDisplayValues =
        pelletConsumptionDisplayMode ===
        "cost"
            ? pelletCostValues
            : pelletValues;



    /*
     * Estimated full-year pellet consumption.
     *
     * Only the current year gets an estimate.
     * Previous years remain null and therefore have no
     * estimated bar.
     */

    const currentYear =
        now.getFullYear();

    const startOfYear =
        new Date(
            currentYear,
            0,
            1
        );

    const startOfToday =
        new Date(
            now.getFullYear(),
            now.getMonth(),
            now.getDate()
        );

    const elapsedDays =
        Math.max(
            1,
            Math.floor(
                (
                    startOfToday -
                    startOfYear
                ) /
                86400000
            ) + 1
        );

    const daysInCurrentYear =
        (
            new Date(
                currentYear + 1,
                0,
                1
            ) -
            startOfYear
        ) /
        86400000;


    const estimatedAnnualValues =
        years.map(
            item => {

                if (
                    item.year !==
                    currentYear
                ) {
                    return null;
                }

                const value =
                    pelletConsumptionDisplayMode ===
                    "cost"
                        ? (
                            item.hasCost
                                ? item.pelletCost
                                : null
                        )
                        : item.pelletKg;

                if (
                    value === null ||
                    !Number.isFinite(value)
                ) {
                    return null;
                }

                return (
                    value /
                    elapsedDays *
                    daysInCurrentYear
                );
            }
        );


    const temperatures =
        years.map(
            item =>
                avg(
                    item.temperatures
                )
        );


    const averageOutdoorTemperatures =
        years.map(
            item =>
                avg(
                    item.temperaturesAll
                )
        );


    const powers =
        years.map(
            item =>
                avg(
                    item.powers
                )
        );


    const canvas =
        document.getElementById(
            "pelletOverview5y"
        );

    if (!canvas) {
        return;
    }


    if (
        pelletOverviewCharts[
            "pelletOverview5y"
        ]
    ) {

        pelletOverviewCharts[
            "pelletOverview5y"
        ].destroy();
    }


    pelletOverviewCharts[
        "pelletOverview5y"
    ] = new Chart(
        canvas.getContext("2d"),
        {

            type:
                "bar",

            data: {

                labels:
                    labels,

                datasets: [

                    {
                        type:
                            "bar",

                        label:
                            pelletConsumptionDisplayMode === "cost"
                                ? "Estimated annual cost"
                                : "Estimated annual consumption",

                        data:
                            estimatedAnnualValues,

                        yAxisID:
                            "y",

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

                        borderRadius:
                            3,

                        barPercentage:
                            0.58,

                        categoryPercentage:
                            0.75,

                        grouped:
                            false,

                        order:
                            4
                    },


                    {
                        type:
                            "bar",

                        label:
                            pelletConsumptionDisplayMode === "cost"
                                ? "Pellet cost"
                                : "Pellet consumption",

                        grouped:
                            false,

                        data:
                            pelletDisplayValues,

                        yAxisID:
                            "y",

                        backgroundColor:
                            pelletConsumptionDisplayMode === "cost"
                                ? "rgba(168, 85, 247, 0.62)"
                                : "rgba(59, 130, 246, 0.55)",

                        borderColor:
                            pelletConsumptionDisplayMode === "cost"
                                ? "rgba(168, 85, 247, 0.95)"
                                : "rgba(59, 130, 246, 0.95)",

                        borderWidth:
                            1,

                        borderRadius:
                            3,

                        barPercentage:
                            0.58,

                        categoryPercentage:
                            0.75,

                        order:
                            2
                    },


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
                            3,

                        pointHoverRadius:
                            5,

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
                            temperatures,

                        yAxisID:
                            "temperature",

                        borderColor:
                            "rgba(245, 158, 11, 0.95)",

                        backgroundColor:
                            "rgba(245, 158, 11, 0.15)",

                        borderWidth:
                            2,

                        pointRadius:
                            3,

                        pointHoverRadius:
                            5,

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
                            powers,

                        yAxisID:
                            "power",

                        borderColor:
                            "rgba(16, 185, 129, 0.95)",

                        backgroundColor:
                            "rgba(16, 185, 129, 0.12)",

                        borderWidth:
                            2,

                        pointRadius:
                            3,

                        pointHoverRadius:
                            5,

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

                responsive:
                    true,

                maintainAspectRatio:
                    false,

                interaction: {
                    mode: "index",
                    intersect: false
                },

                plugins: {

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
                    },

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
                    }

                },

                scales: {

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
                                    ? "Pellet cost " +
                                      pelletConsumptionUnit()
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
                        }

                    }

                }

            }

        }
    );


    const pelletAveragePrices =
        years.map(
            item => {

                const kg =
                    Number(item.pelletKg);

                const cost =
                    Number(item.pelletCost);

                if (
                    !Number.isFinite(kg) ||
                    kg <= 0 ||
                    !item.hasCost ||
                    !Number.isFinite(cost)
                ) {
                    return null;
                }

                return cost / kg;
            }
        );


    const validPelletDisplayValues =
        pelletDisplayValues.filter(
            value =>
                value !== null &&
                Number.isFinite(value)
        );

    const total =
        validPelletDisplayValues.reduce(
            (sum, value) =>
                sum + value,
            0
        );


    const yearsWithData =
        validPelletDisplayValues.filter(
            value =>
                value > 0
        ).length;


    const average =
        yearsWithData
            ? total /
              yearsWithData
            : 0;


    const averageElement =
        document.getElementById(
            "pelletOverview5yAverage"
        );

    const totalElement =
        document.getElementById(
            "pelletOverview5yTotal"
        );

    const highestElement =
        document.getElementById(
            "pelletOverview5yHighest"
        );


    const priceElement =
        document.getElementById(
            "pelletOverview5yPrices"
        );


    if (averageElement) {

        averageElement.textContent =
            average.toLocaleString(
                "en-GB",
                {
                    minimumFractionDigits: 2,
                    maximumFractionDigits: 2
                }
            ) +
            (
                pelletConsumptionDisplayMode === "cost"
                    ? " DKK/year"
                    : " kg/year"
            );
    }


    if (totalElement) {

        totalElement.textContent =
            total.toLocaleString(
                "en-GB",
                {
                    minimumFractionDigits: 2,
                    maximumFractionDigits: 2
                }
            ) +
            (
                pelletConsumptionDisplayMode === "cost"
                    ? " DKK"
                    : " kg"
            );
    }


    if (priceElement) {

        const annualCosts =
            years
                .filter(
                    item =>
                        item.hasCost &&
                        Number.isFinite(
                            Number(item.pelletCost)
                        ) &&
                        Number(item.pelletKg) > 0
                )
                .map(
                    item =>
                        Number(item.pelletCost)
                );


        const totalAnnualCost =
            annualCosts.reduce(
                (sum, value) =>
                    sum + value,
                0
            );


        const averageAnnualCost =
            annualCosts.length
                ? totalAnnualCost /
                  annualCosts.length
                : null;


        priceElement.innerHTML =
            averageAnnualCost !== null
                ? (
                    "<span>" +
                    "Average annual pellet cost: " +
                    "<strong>" +
                    averageAnnualCost.toLocaleString(
                        "en-GB",
                        {
                            minimumFractionDigits: 2,
                            maximumFractionDigits: 2
                        }
                    ) +
                    " DKK/year</strong>" +
                    "</span>"
                )
                : (
                    "<span>" +
                    "Average annual pellet cost: " +
                    "<strong>--</strong>" +
                    "</span>"
                );
    }


    if (highestElement) {

        let highestIndex = -1;

        for (
            let i = 0;
            i < pelletValues.length;
            i++
        ) {

            if (
                highestIndex === -1 ||
                pelletValues[i] >
                pelletValues[highestIndex]
            ) {
                highestIndex = i;
            }
        }


        if (highestIndex !== -1) {

            const highestPower =
                Number(
                    powers[
                        highestIndex
                    ]
                );

            highestElement.title =
                (
                    labels[
                        highestIndex
                    ] +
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
        }


        if (highestIndex === -1) {

            highestElement.textContent =
                "--";

        } else {

            const temperature =
                temperatures[
                    highestIndex
                ];


            highestElement.textContent =
                labels[
                    highestIndex
                ] +
                " · " +
                pelletValues[
                    highestIndex
                ].toFixed(2) +
                " kg · " +
                (
                    temperature !== null
                        ? temperature.toFixed(1) +
                          " °C"
                        : "temperature --"
                );
        }
    }
}




async function updatePelletOverviewCharts() {

    await loadWoodyPelletPriceHistory();

    updatePelletConsumptionModeButtons();

    updatePelletFiveYearChart()
        .catch(
            error =>
                console.error(
                    "Five year pellet chart error",
                    error
                )
        );

    pelletOverviewConfigs = [

        {
            hours: 24,
            mode: "hour",
            navigationMode: "hour",
            canvas: "pelletOverview24h",
            averageElement:
                "pelletOverview24hAverage",
            totalElement:
                "pelletOverview24hTotal",
            highestElement:
                "pelletOverview24hHighest"
        },

        {
            hours: 168,
            mode: "day",
            navigationMode: "day",
            canvas: "pelletOverview7d",
            averageElement:
                "pelletOverview7dAverage",
            totalElement:
                "pelletOverview7dTotal",
            highestElement:
                "pelletOverview7dHighest"
        },

        {
            hours: 2160,
            mode: "week",
            navigationMode: "week",
            canvas: "pelletOverview3m",
            averageElement:
                "pelletOverview3mAverage",
            totalElement:
                "pelletOverview3mTotal",
            highestElement:
                "pelletOverview3mHighest"
        },

        {
            hours: 8760,
            mode: "month",
            navigationMode: "month",
            canvas: "pelletOverview12m",
            averageElement:
                "pelletOverview12mAverage",
            totalElement:
                "pelletOverview12mTotal",
            highestElement:
                "pelletOverview12mHighest"
        }

    ];


    /*
     * Load overview charts progressively.
     *
     * The backend uses serialized SQLite access, so firing all
     * chart queries simultaneously increases total startup time.
     *
     * Order is intentional:
     *   24 hours
     *   7 days
     *   3 months
     *   12 months
     */

    woodyPelletOverviewBusy =
        true;

    try {

        for (const config of pelletOverviewConfigs) {

            try {

                await updatePelletOverviewChart(
                    config
                );

            } catch (error) {

                console.error(
                    "Pellet overview chart error",
                    config.canvas,
                    error
                );
            }
        }

    } finally {

        woodyPelletOverviewBusy =
            false;
    }

}



/*
 * Prevent overlapping pellet-consumption refreshes.
 *
 * The SQLite backend serializes database access. Starting many
 * chart requests at the same time therefore makes every request
 * slower. Keep one complete consumption refresh in flight.
 */

let woodyPelletChartRefreshPromise =
    null;

let woodyPelletOverviewBusy =
    false;


async function woodyUpdatePelletChartInternal() {

    updatePelletStatistics();


    /*
     * Do not let the main consumption chart and all overview
     * charts compete for the database at the same time.
     */

    await updatePelletOverviewCharts();


    try {

        let url = "/consumption/pellets";

        if (consumptionStart && consumptionEnd) {
            url +=
                `?start=${encodeURIComponent(consumptionStart)}` +
                `&end=${encodeURIComponent(consumptionEnd)}`;
        } else {
            url += `?hours=${consumptionHours}`;
        }

        const result = await api(url);
        const rows = Array.isArray(result.data)
            ? result.data
            : [];


        /*
         * --------------------------------------------------------
         * SUMMARY
         * --------------------------------------------------------
         */

        const totalElement =
            document.getElementById("pelletTiltal");

        const averageElement =
            document.getElementById("pelletAverage");

        const costElement =
            document.getElementById("pelletCost");


        const totalKg =
            Number(result.total_kg);

        const averageKg =
            Number(result.average_kg_per_day);

        const totalCost =
            Number(result.total_cost);


        if (totalElement) {
            totalElement.textContent =
                Number.isFinite(totalKg)
                    ? totalKg.toLocaleString(
                        "en-GB",
                        {
                            minimumFractionDigits: 2,
                            maximumFractionDigits: 2
                        }
                    ) + " kg"
                    : "--";
        }


        if (averageElement) {
            averageElement.textContent =
                Number.isFinite(averageKg)
                    ? averageKg.toLocaleString(
                        "en-GB",
                        {
                            minimumFractionDigits: 2,
                            maximumFractionDigits: 2
                        }
                    ) + " kg/day"
                    : "--";
        }


        if (costElement) {
            costElement.textContent =
                Number.isFinite(totalCost)
                    ? totalCost.toLocaleString(
                        "en-GB",
                        {
                            minimumFractionDigits: 2,
                            maximumFractionDigits: 2
                        }
                    ) + " kr"
                    : "--";
        }


        /*
         * --------------------------------------------------------
         * DETERMINE DISPLAY PERIOD
         *
         * <= 48 hours : one bar per hour
         * > 48 hours  : one bar per day
         * ~1 year     : one bar per month
         * --------------------------------------------------------
         */

        let periodHours = Number(consumptionHours);

        if (consumptionStart && consumptionEnd) {

            const startTime =
                new Date(consumptionStart).getTime();

            const endTime =
                new Date(consumptionEnd).getTime();

            periodHours =
                (endTime - startTime) /
                3600000;
        }


        let aggregationMode = "hour";

        if (periodHours > 48) {
            aggregationMode = "day";
        }

        if (periodHours >= 8000) {
            aggregationMode = "month";
        }


        /*
         * --------------------------------------------------------
         * AGGREGATE DATA
         * --------------------------------------------------------
         */

        const buckets = new Map();


        function getBucket(timestamp) {

            /*
             * API timestamp represents the END of the consumption
             * interval. Subtract 1 ms so 08:00-09:00 belongs to
             * the 08:00 hour / correct day.
             */

            const d =
                new Date(timestamp.getTime() - 1);


            if (aggregationMode === "month") {

                return new Date(
                    d.getFullYear(),
                    d.getMonth(),
                    1,
                    0,
                    0,
                    0,
                    0
                );
            }


            if (aggregationMode === "day") {

                return new Date(
                    d.getFullYear(),
                    d.getMonth(),
                    d.getDate(),
                    0,
                    0,
                    0,
                    0
                );
            }


            return new Date(
                d.getFullYear(),
                d.getMonth(),
                d.getDate(),
                d.getHours(),
                0,
                0,
                0
            );
        }


        for (const row of rows) {

            const timestamp =
                new Date(row.timestamp);

            const kg =
                Number(row.kg);

            const price =
                row.price == null
                    ? null
                    : Number(row.price);

            const cost =
                row.cost == null
                    ? null
                    : Number(row.cost);


            if (
                !Number.isFinite(timestamp.getTime()) ||
                !Number.isFinite(kg)
            ) {
                continue;
            }


            const bucketDate =
                getBucket(timestamp);

            const key =
                bucketDate.getTime();


            if (!buckets.has(key)) {

                buckets.set(
                    key,
                    {
                        timestamp: bucketDate,
                        kg: 0,
                        cost: 0,
                        hasCost: false,
                        weightedPrice: 0,
                        weightedKg: 0
                    }
                );
            }


            const bucket =
                buckets.get(key);


            bucket.kg += kg;


            if (
                cost !== null &&
                Number.isFinite(cost)
            ) {

                bucket.cost += cost;
                bucket.hasCost = true;
            }


            if (
                price !== null &&
                Number.isFinite(price) &&
                kg > 0
            ) {

                bucket.weightedPrice +=
                    price * kg;

                bucket.weightedKg +=
                    kg;
            }
        }


        const aggregated =
            Array.from(buckets.values())
                .sort(
                    (a, b) =>
                        a.timestamp -
                        b.timestamp
                );


        const chartLabels =
            aggregated.map(
                item => item.timestamp
            );


        const chartVærdis =
            aggregated.map(
                item => item.kg
            );


        const chartPrices =
            aggregated.map(
                item =>
                    item.weightedKg > 0
                        ? item.weightedPrice /
                          item.weightedKg
                        : null
            );


        const chartCosts =
            aggregated.map(
                item =>
                    item.hasCost
                        ? item.cost
                        : null
            );


        /*
         * --------------------------------------------------------
         * EXPORT = EXACTLY THE SAME DATA AS THE CHART
         * --------------------------------------------------------
         */

        pelletExportLabels =
            chartLabels.slice();

        pelletExportVærdis =
            chartVærdis.slice();

        pelletExportPrices =
            chartPrices.slice();

        pelletExportCosts =
            chartCosts.slice();


        /*
         * --------------------------------------------------------
         * CHART
         * --------------------------------------------------------
         */

        const canvas =
            document.getElementById("pelletChart");

        if (!canvas) {
            throw new Error(
                "pelletChart canvas not found"
            );
        }


        if (pelletChart) {
            pelletChart.destroy();
            pelletChart = null;
        }


        const datasetLabel =
            aggregationMode === "hour"
                ? "Pellet consumption per hour"
                : aggregationMode === "day"
                    ? "Pellet consumption per day"
                    : "Pellet consumption per month";


        pelletChart =
            new Chart(
                canvas.getContext("2d"),
                {

                    type: "bar",

                    data: {

                        labels:
                            chartLabels,

                        datasets: [{
                            label:
                                datasetLabel,

                            data:
                                chartVærdis,

                            borderWidth:
                                0
                        }]
                    },


                    options: {

                        responsive:
                            true,

                        maintainAspectRatio:
                            false,

                        interaction: {
                            mode:
                                "index",
                            intersect:
                                false
                        },


                        plugins: {

                            legend: {

                                labels: {
                                    color:
                                        "#f2f4f7"
                                }
                            },


                            zoom: {

                                pan: {
                                    enabled:
                                        true,
                                    mode:
                                        "x"
                                },

                                zoom: {

                                    wheel: {
                                        enabled:
                                            true
                                    },

                                    pinch: {
                                        enabled:
                                            true
                                    },

                                    mode:
                                        "x"
                                }
                            },


                            tooltip: {

                                callbacks: {

                                    title:
                                        function(context) {

                                            if (!context.length)
                                                return "";

                                            const index =
                                                context[0].dataIndex;

                                            const date =
                                                chartLabels[index];


                                            if (
                                                aggregationMode ===
                                                "month"
                                            ) {

                                                return date.toLocaleDateString(
                                                    "en-GB",
                                                    {
                                                        month:
                                                            "long",
                                                        year:
                                                            "numeric"
                                                    }
                                                );
                                            }


                                            if (
                                                aggregationMode ===
                                                "day"
                                            ) {

                                                return date.toLocaleDateString(
                                                    "en-GB",
                                                    {
                                                        weekday:
                                                            "short",
                                                        day:
                                                            "2-digit",
                                                        month:
                                                            "2-digit",
                                                        year:
                                                            "numeric"
                                                    }
                                                );
                                            }


                                            return date.toLocaleString(
                                                "en-GB",
                                                {
                                                    day:
                                                        "2-digit",
                                                    month:
                                                        "2-digit",
                                                    year:
                                                        "numeric",
                                                    hour:
                                                        "2-digit",
                                                    minute:
                                                        "2-digit"
                                                }
                                            );
                                        },


                                    label:
                                        function(context) {

                                            const index =
                                                context.dataIndex;

                                            const kg =
                                                Number(
                                                    chartVærdis[index]
                                                );

                                            const price =
                                                chartPrices[index];

                                            const cost =
                                                chartCosts[index];


                                            let text =
                                                kg.toLocaleString(
                                                    "en-GB",
                                                    {
                                                        minimumFractionDigits:
                                                            2,

                                                        maximumFractionDigits:
                                                            3
                                                    }
                                                ) +
                                                " kg";


                                            if (
                                                price !== null &&
                                                Number.isFinite(price)
                                            ) {

                                                text +=
                                                    " × " +
                                                    price.toLocaleString(
                                                        "en-GB",
                                                        {
                                                            minimumFractionDigits:
                                                                2,

                                                            maximumFractionDigits:
                                                                2
                                                        }
                                                    ) +
                                                    " kr/kg";
                                            }


                                            if (
                                                cost !== null &&
                                                Number.isFinite(cost)
                                            ) {

                                                text +=
                                                    " = " +
                                                    cost.toLocaleString(
                                                        "en-GB",
                                                        {
                                                            minimumFractionDigits:
                                                                2,

                                                            maximumFractionDigits:
                                                                2
                                                        }
                                                    ) +
                                                    " kr";
                                            }


                                            return text;
                                        }
                                }
                            }
                        },


                        scales: {

                            x: {

                                type:
                                    "time",

                                time: {

                                    unit:
                                        aggregationMode,

                                    displayFormats: {

                                        hour:
                                            "HH:mm",

                                        day:
                                            "dd/MM",

                                        month:
                                            "MMM yyyy"
                                    }
                                },


                                ticks: {

                                    color:
                                        "#8d98a7",

                                    autoSkip:
                                        true,

                                    maxTicksLimit:
                                        aggregationMode === "month"
                                            ? 12
                                            : 14
                                },


                                grid: {
                                    color:
                                        "rgba(255,255,255,0.06)"
                                }
                            },


                            y: {

                                beginAtZero:
                                    true,

                                ticks: {

                                    color:
                                        "#8d98a7",

                                    callback:
                                        function(value) {

                                            return (
                                                Number(value)
                                                    .toLocaleString(
                                                        "en-GB"
                                                    ) +
                                                " kg"
                                            );
                                        }
                                },


                                grid: {
                                    color:
                                        "rgba(255,255,255,0.06)"
                                }
                            }
                        }
                    }
                }
            );


        console.log(
            "Pellet consumption:",
            {
                periodHours:
                    periodHours,

                aggregation:
                    aggregationMode,

                sourceRows:
                    rows.length,

                chartBars:
                    aggregated.length,

                totalKg:
                    totalKg,

                averageKgPerDay:
                    averageKg,

                totalCost:
                    totalCost
            }
        );


    } catch (error) {

        console.error(
            "Pellet consumption:",
            error
        );


        const totalElement =
            document.getElementById("pelletTiltal");

        const averageElement =
            document.getElementById("pelletAverage");

        const costElement =
            document.getElementById("pelletCost");


        if (totalElement)
            totalElement.textContent = "--";

        if (averageElement)
            averageElement.textContent = "--";

        if (costElement)
            costElement.textContent = "--";
    }
}


async function updatePelletChart() {

    if (woodyPelletChartRefreshPromise) {

        return woodyPelletChartRefreshPromise;
    }


    woodyPelletChartRefreshPromise =
        woodyUpdatePelletChartInternal();


    try {

        return await woodyPelletChartRefreshPromise;

    } finally {

        woodyPelletChartRefreshPromise =
            null;
    }
}


