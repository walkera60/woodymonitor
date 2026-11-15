function setConsumptionRange(hours, button) {

    consumptionHours = Number(hours);

    consumptionStart = null;
    consumptionEnd = null;

    document
        .querySelectorAll(".pellet-range")
        .forEach(btn =>
            btn.classList.remove("active")
        );

    if (button)
        button.classList.add("active");

    updatePelletChart();
}


function applyPelletDateRange() {

    const from =
        document.getElementById("pelletFra").value;

    const to =
        document.getElementById("pelletTil").value;

    if (!from || !to) {

        alert("Select both From and To.");
        return;
    }

    const start =
        new Date(from);

    const end =
        new Date(to);

    if (
        !Number.isFinite(start.getTime()) ||
        !Number.isFinite(end.getTime()) ||
        start >= end
    ) {

        alert("Invalid date/time range.");
        return;
    }

    consumptionStart =
        start.toISOString();

    consumptionEnd =
        end.toISOString();

    document
        .querySelectorAll(".pellet-range")
        .forEach(btn =>
            btn.classList.remove("active")
        );

    updatePelletChart();
}


function clearPelletDateRange() {

    consumptionStart = null;
    consumptionEnd = null;

    document.getElementById("pelletFra").value = "";
    document.getElementById("pelletTil").value = "";

    document
        .querySelectorAll(".pellet-range")
        .forEach(btn =>
            btn.classList.remove("active")
        );

    document
        .querySelector(".pellet-range")
        .classList.add("active");

    consumptionHours = 1;

    updatePelletChart();
}


function pelletZoomIn() {

    if (!pelletChart)
        return;

    pelletChart.zoom(1.5);
}


function pelletZoomOut() {

    if (!pelletChart)
        return;

    pelletChart.zoom(0.67);
}


function pelletResetZoom() {

    if (!pelletChart)
        return;

    pelletChart.resetZoom();
}




function getPelletExportRows() {

    const rows = [];

    for (let i = 0; i < pelletExportLabels.length; i++) {

        const timestamp =
            pelletExportLabels[i];

        const kg =
            pelletExportVærdis[i];

        const price =
            pelletExportPrices[i];

        const cost =
            pelletExportCosts[i];

        if (
            timestamp === undefined ||
            kg === undefined ||
            kg === null
        ) {
            continue;
        }

        const date =
            timestamp instanceof Date
                ? timestamp
                : new Date(timestamp);

        rows.push({

            Tidspunkt:
                Number.isFinite(date.getTime())
                    ? date.toISOString()
                    : String(timestamp),

            "Pellet consumption (kg)":
                Number.isFinite(Number(kg))
                    ? Number(kg)
                    : kg,

            "Pellet price (DKK/kg)":
                price !== null &&
                price !== undefined &&
                Number.isFinite(Number(price))
                    ? Number(price)
                    : "",

            "Cost (DKK)":
                cost !== null &&
                cost !== undefined &&
                Number.isFinite(Number(cost))
                    ? Number(cost)
                    : ""
        });
    }

    return rows;
}


function getPelletExportFilename(extension) {

    const now =
        new Date();

    const stamp =
        now.getFullYear() +
        "-" +
        String(now.getMonth() + 1).padStart(2, "0") +
        "-" +
        String(now.getDate()).padStart(2, "0") +
        "_" +
        String(now.getHours()).padStart(2, "0") +
        "-" +
        String(now.getMinutes()).padStart(2, "0");

    return (
        "WoodyMonitor_Pellet_Consumption_" +
        stamp +
        "." +
        extension
    );
}


async function getPelletPeriodExportRows() {

    const select =
        document.getElementById(
            "pelletExportPeriod"
        );

    const selectedPeriod =
        select
            ? select.value
            : "1";

    const totalExport =
        selectedPeriod === "total";

    const months =
        totalExport
            ? null
            : Math.max(
                1,
                Number(
                    selectedPeriod
                ) || 1
            );


    /*
     * Calendar-day boundaries in the browser's local timezone.
     */

    const now =
        new Date();

    const end =
        new Date(
            now.getFullYear(),
            now.getMonth(),
            now.getDate() + 1,
            0, 0, 0, 0
        );

    let start;


    if (totalExport) {

        start =
            new Date(
                end.getFullYear() - 11,
                0,
                1,
                0, 0, 0, 0
            );

    } else {

        /*
         * Rolling period:
         * 1 month  = one month back from today
         * 3 months = three months back from today
         * 12 months = twelve months back from today
         */

        start =
            new Date(
                end.getTime()
            );

        start.setMonth(
            start.getMonth() -
            months
        );
    }


    const days =
        Math.min(
            4000,
            Math.ceil(
                (
                    end.getTime() -
                    start.getTime()
                ) /
                86400000
            ) + 3
        );


    const response =
        await fetch(
            "/api/v1/consumption/overview?days=" +
            days,
            {
                cache: "no-store"
            }
        );


    if (!response.ok) {

        throw new Error(
            "HTTP " +
            response.status
        );
    }


    const payload =
        await response.json();


    const daily =
        Array.isArray(payload.daily)
            ? payload.daily
            : (
                Array.isArray(
                    payload.daily_stats
                )
                    ? payload.daily_stats
                    : []
            );


    const imported =
        Array.isArray(payload.imported)
            ? payload.imported
            : [];


    /*
     * YYYY-MM-DD -> kg
     */

    const totals =
        new Map();


    function validDateKey(value) {

        return (
            typeof value === "string" &&
            /^\d{4}-\d{2}-\d{2}$/.test(
                value
            )
        );
    }


    function dateInsideRange(dateKey) {

        if (!validDateKey(dateKey)) {
            return false;
        }

        const date =
            new Date(
                dateKey +
                "T12:00:00"
            );

        return (
            Number.isFinite(
                date.getTime()
            ) &&
            date >= start &&
            date < end
        );
    }


    /*
     * First add Woody Monitor daily consumption.
     */

    for (const row of daily) {

        const dateKey =
            String(
                row.date || ""
            );

        const kg =
            Number(
                row.pellet_kg
            );

        if (
            !dateInsideRange(
                dateKey
            ) ||
            !Number.isFinite(kg)
        ) {
            continue;
        }

        totals.set(
            dateKey,
            kg
        );
    }


    /*
     * Imported daily PellMon history is authoritative for the
     * imported date, so it replaces a Woody value if there is
     * ever an overlap.
     *
     * Monthly imports cannot truthfully be converted into one
     * row per day and are therefore not fabricated.
     */

    for (const row of imported) {

        if (
            String(
                row.period_type || ""
            ) !== "day"
        ) {
            continue;
        }

        const dateKey =
            String(
                row.period || ""
            );

        const kg =
            Number(
                row.pellet_kg
            );

        if (
            !dateInsideRange(
                dateKey
            ) ||
            !Number.isFinite(kg)
        ) {
            continue;
        }

        totals.set(
            dateKey,
            kg
        );
    }


    return [...totals.entries()]
        .sort(
            (a, b) =>
                a[0].localeCompare(
                    b[0]
                )
        )
        .map(
            ([date, kg]) => ({

                Date:
                    date,

                "Pellet consumption (kg)":
                    Number(kg)
            })
        );
}


function getPelletPeriodExportFilename(
    extension
) {

    const select =
        document.getElementById(
            "pelletExportPeriod"
        );

    const months =
        select
            ? select.value
            : "1";

    const now =
        new Date();

    const stamp =
        now.getFullYear() +
        "-" +
        String(
            now.getMonth() + 1
        ).padStart(2, "0") +
        "-" +
        String(
            now.getDate()
        ).padStart(2, "0");

    return (
        "WoodyMonitor_Pellet_Consumption_" +
        months +
        "m_" +
        stamp +
        "." +
        extension
    );
}


async function exportPelletPeriodCSV() {

    try {

        const rows =
            await getPelletPeriodExportRows();

        if (!rows.length) {

            alert(
                "No pellet consumption data available for the selected period."
            );

            return;
        }

        const lines = [
            [
                "Date",
                "Pellet consumption (kg)"
            ].join(";")
        ];

        rows.forEach(row => {

            lines.push(
                [
                    row.Date,
                    row[
                        "Pellet consumption (kg)"
                    ]
                ]
                .map(value =>
                    '"' +
                    String(
                        value ?? ""
                    ).replaceAll(
                        '"',
                        '""'
                    ) +
                    '"'
                )
                .join(";")
            );
        });

        const blob =
            new Blob(
                [
                    "\uFEFF" +
                    lines.join("\r\n")
                ],
                {
                    type:
                        "text/csv;charset=utf-8"
                }
            );

        downloadBlob(
            blob,
            getPelletPeriodExportFilename(
                "csv"
            )
        );

    } catch (error) {

        console.error(
            "Pellet export failed",
            error
        );

        alert(
            "Could not export pellet consumption. " +
            error.message
        );
    }
}


async function exportPelletPeriodExcel() {

    try {

        const rows =
            await getPelletPeriodExportRows();

        if (!rows.length) {

            alert(
                "No pellet consumption data available for the selected period."
            );

            return;
        }

        if (
            typeof XLSX ===
            "undefined"
        ) {

            alert(
                "Excel export library is not loaded."
            );

            return;
        }

        const worksheet =
            XLSX.utils.json_to_sheet(
                rows
            );

        worksheet["!cols"] = [
            { wch: 16 },
            { wch: 26 }
        ];

        const workbook =
            XLSX.utils.book_new();

        XLSX.utils.book_append_sheet(
            workbook,
            worksheet,
            "Pellet consumption"
        );

        XLSX.writeFile(
            workbook,
            getPelletPeriodExportFilename(
                "xlsx"
            )
        );

    } catch (error) {

        console.error(
            "Pellet export failed",
            error
        );

        alert(
            "Could not export pellet consumption. " +
            error.message
        );
    }
}


function exportPelletCSV() {

    const rows =
        getPelletExportRows();

    if (!rows.length) {

        alert(
            "No pellet consumption data available for export."
        );

        return;
    }

    const headers = [
        "Timestamp",
        "Pellet consumption (kg)",
        "Pellet price (DKK/kg)",
        "Cost (DKK)"
    ];

    const lines = [
        headers.join(";")
    ];

    rows.forEach(row => {

        lines.push([
            row.Tidspunkt,
            row["Pellet consumption (kg)"],
            row["Pellet price (DKK/kg)"],
            row["Cost (DKK)"]
        ].map(value => {

            const text =
                String(value ?? "");

            return '"' +
                text.replaceAll('"', '""') +
                '"';

        }).join(";"));
    });

    const csv =
        "\uFEFF" +
        lines.join("\r\n");

    const blob =
        new Blob(
            [csv],
            {
                type:
                    "text/csv;charset=utf-8"
            }
        );

    downloadBlob(
        blob,
        getPelletExportFilename("csv")
    );
}


function exportPelletExcel() {

    const rows =
        getPelletExportRows();

    if (!rows.length) {

        alert(
            "No pellet consumption data available for export."
        );

        return;
    }

    if (
        typeof XLSX === "undefined"
    ) {

        alert(
            "Excel export library is not loaded."
        );

        return;
    }

    const worksheet =
        XLSX.utils.json_to_sheet(rows);

    worksheet["!cols"] = [
        { wch: 28 },
        { wch: 28 },
        { wch: 26 },
        { wch: 18 }
    ];

    const workbook =
        XLSX.utils.book_new();

    XLSX.utils.book_append_sheet(
        workbook,
        worksheet,
        "Pellet consumption"
    );

    XLSX.writeFile(
        workbook,
        getPelletExportFilename("xlsx")
    );
}


async function updatePelletStatistics() {

    const dayElement =
        document.getElementById("pelletStatsDay");

    const weekElement =
        document.getElementById("pelletStatsWeek");

    const monthElement =
        document.getElementById("pelletStatsMonth");

    const yearElement =
        document.getElementById("pelletStatsYear");

    const maxConsumptionElement =
        document.getElementById("pelletStatsMaxConsumption");

    const maxConsumptionInfoElement =
        document.getElementById("pelletStatsMaxConsumptionInfo");

    const maxOutputElement =
        document.getElementById("pelletStatsMaxOutput");

    const maxOutputInfoElement =
        document.getElementById("pelletStatsMaxOutputInfo");

    const coverageElement =
        document.getElementById("pelletStatsCoverage");


    function formatKg(value, decimals = 1) {

        if (
            value === null ||
            value === undefined ||
            !Number.isFinite(Number(value))
        ) {
            return "--";
        }

        return (
            Number(value).toLocaleString(
                "en-GB",
                {
                    minimumFractionDigits: decimals,
                    maximumFractionDigits: decimals
                }
            ) +
            " kg"
        );
    }


    function formatKw(value) {

        if (
            value === null ||
            value === undefined ||
            !Number.isFinite(Number(value))
        ) {
            return "--";
        }

        return (
            Number(value).toLocaleString(
                "en-GB",
                {
                    minimumFractionDigits: 2,
                    maximumFractionDigits: 2
                }
            ) +
            " kW"
        );
    }


    function formatTemp(value) {

        if (
            value === null ||
            value === undefined ||
            !Number.isFinite(Number(value))
        ) {
            return "--";
        }

        return (
            Number(value).toLocaleString(
                "en-GB",
                {
                    minimumFractionDigits: 1,
                    maximumFractionDigits: 1
                }
            ) +
            " °C"
        );
    }


    function formatDate(value) {

        if (!value)
            return "--";

        const parts =
            String(value).split("-");

        if (parts.length !== 3)
            return value;

        const date =
            new Date(
                Number(parts[0]),
                Number(parts[1]) - 1,
                Number(parts[2])
            );

        return date.toLocaleDateString(
            "en-GB",
            {
                day: "2-digit",
                month: "short",
                year: "numeric"
            }
        );
    }


    try {

        const data =
            await api(
                "/statistics/daily?days=365"
            );


        const averages =
            data.averages || {};


        if (dayElement)
            dayElement.textContent =
                formatKg(
                    averages.kg_per_day,
                    2
                );

        if (weekElement)
            weekElement.textContent =
                formatKg(
                    averages.kg_per_week,
                    1
                );

        if (monthElement)
            monthElement.textContent =
                formatKg(
                    averages.kg_per_month,
                    1
                );

        if (yearElement)
            yearElement.textContent =
                formatKg(
                    averages.kg_per_year,
                    0
                );


        const maxConsumption =
            data.max_consumption;

        if (maxConsumption) {

            if (maxConsumptionElement)
                maxConsumptionElement.textContent =
                    formatKg(
                        maxConsumption.pellet_kg,
                        2
                    );

            if (maxConsumptionInfoElement)
                maxConsumptionInfoElement.textContent =
                    formatDate(
                        maxConsumption.date
                    ) +
                    " · Outdoor avg " +
                    formatTemp(
                        maxConsumption.outside_temp_avg
                    );

        } else {

            if (maxConsumptionElement)
                maxConsumptionElement.textContent =
                    "--";

            if (maxConsumptionInfoElement)
                maxConsumptionInfoElement.textContent =
                    "No completed day with pellet consumption yet";
        }


        const maxOutput =
            data.max_output;

        if (maxOutput) {

            if (maxOutputElement)
                maxOutputElement.textContent =
                    formatKw(
                        maxOutput.power_kw_avg
                    );

            if (maxOutputInfoElement)
                maxOutputInfoElement.textContent =
                    formatDate(
                        maxOutput.date
                    ) +
                    " · Pellets " +
                    formatKg(
                        maxOutput.pellet_kg,
                        2
                    ) +
                    " · Outdoor avg " +
                    formatTemp(
                        maxOutput.outside_temp_avg
                    );

        } else {

            if (maxOutputElement)
                maxOutputElement.textContent =
                    "--";

            if (maxOutputInfoElement)
                maxOutputInfoElement.textContent =
                    "No completed day with burner output yet";
        }


        const coverage =
            data.coverage || {};

        if (coverageElement) {

            if (
                coverage.first_date &&
                coverage.last_date
            ) {

                coverageElement.textContent =
                    "Historical statistics available from " +
                    formatDate(
                        coverage.first_date
                    ) +
                    " to " +
                    formatDate(
                        coverage.last_date
                    ) +
                    " · " +
                    (
                        coverage.completed_days_in_period || 0
                    ) +
                    " completed days used";

            } else {

                coverageElement.textContent =
                    "Historical statistics: no data available";
            }
        }


    } catch (error) {

        console.error(
            "Daily statistics:",
            error
        );

        [
            dayElement,
            weekElement,
            monthElement,
            yearElement,
            maxConsumptionElement,
            maxOutputElement
        ].forEach(element => {

            if (element)
                element.textContent = "--";
        });


        if (maxConsumptionInfoElement)
            maxConsumptionInfoElement.textContent =
                "Statistics unavailable";

        if (maxOutputInfoElement)
            maxOutputInfoElement.textContent =
                "Statistics unavailable";

        if (coverageElement)
            coverageElement.textContent =
                "Historical statistics unavailable";
    }
}



let pelletOverviewCharts = {};

function pelletOverviewBucketDate(timestamp, mode) {

    const d = new Date(timestamp.getTime() - 1);

    if (mode === "month") {
        return new Date(
            d.getFullYear(),
            d.getMonth(),
            1,
            0, 0, 0, 0
        );
    }

    if (mode === "day") {
        return new Date(
            d.getFullYear(),
            d.getMonth(),
            d.getDate(),
            0, 0, 0, 0
        );
    }

    if (mode === "week") {

        const result = new Date(
            d.getFullYear(),
            d.getMonth(),
            d.getDate(),
            0, 0, 0, 0
        );

        const day =
            (result.getDay() + 6) % 7;

        result.setDate(
            result.getDate() - day
        );

        return result;
    }

    return new Date(
        d.getFullYear(),
        d.getMonth(),
        d.getDate(),
        d.getHours(),
        0, 0, 0
    );
}


function pelletOverviewLabel(date, mode) {

    if (mode === "hour") {
        return date.toLocaleTimeString(
            "en-GB",
            {
                hour: "2-digit",
                minute: "2-digit"
            }
        );
    }

    if (mode === "month") {
        return date.toLocaleDateString(
            "en-GB",
            {
                month: "short",
                year: "2-digit"
            }
        );
    }

    if (mode === "week") {

        const d = new Date(
            Date.UTC(
                date.getFullYear(),
                date.getMonth(),
                date.getDate()
            )
        );

        const day =
            d.getUTCDay() || 7;

        d.setUTCDate(
            d.getUTCDate() +
            4 -
            day
        );

        const yearStart =
            new Date(
                Date.UTC(
                    d.getUTCFullYear(),
                    0,
                    1
                )
            );

        const week =
            Math.ceil(
                (
                    (
                        d -
                        yearStart
                    ) /
                    86400000 +
                    1
                ) /
                7
            );

        return (
            "W" +
            String(week).padStart(2, "0")
        );
    }

    return date.toLocaleDateString(
        "en-GB",
        {
            day: "2-digit",
            month: "short"
        }
    );
}



function pelletOverviewCurrentBucket(mode) {

    return pelletOverviewBucketDate(
        new Date(),
        mode
    );
}


function pelletOverviewIsCurrentBucket(date, mode) {

    return (
        date.getTime() ===
        pelletOverviewCurrentBucket(mode).getTime()
    );
}


function pelletOverviewPeriodUnit(mode) {

    if (mode === "hour")
        return "hour";

    if (mode === "day")
        return "day";

    if (mode === "week")
        return "week";

    if (mode === "month")
        return "month";

    return "period";
}


function pelletOverviewHighestPeriodLabel(date, mode) {

    if (mode === "hour") {

        return date.toLocaleString(
            "en-GB",
            {
                day: "2-digit",
                month: "short",
                year: "numeric",
                hour: "2-digit",
                minute: "2-digit"
            }
        );
    }


    if (mode === "day") {

        return date.toLocaleDateString(
            "en-GB",
            {
                day: "2-digit",
                month: "short",
                year: "numeric"
            }
        );
    }


    if (mode === "week") {

        const end = new Date(date);

        end.setDate(
            end.getDate() + 6
        );

        return (
            pelletOverviewLabel(
                date,
                "week"
            ) +
            " · " +
            date.toLocaleDateString(
                "en-GB",
                {
                    day: "2-digit",
                    month: "short"
                }
            ) +
            "–" +
            end.toLocaleDateString(
                "en-GB",
                {
                    day: "2-digit",
                    month: "short",
                    year: "numeric"
                }
            )
        );
    }


    if (mode === "month") {

        return date.toLocaleDateString(
            "en-GB",
            {
                month: "short",
                year: "numeric"
            }
        );
    }


    return pelletOverviewLabel(
        date,
        mode
    );
}


function pelletOverviewFormatKg(value, decimals = 2) {

    if (!Number.isFinite(value)) {
        return "--";
    }

    return value.toLocaleString(
        "en-GB",
        {
            minimumFractionDigits: decimals,
            maximumFractionDigits: decimals
        }
    ) + " kg";
}



function pelletOverviewShowAxisTitles() {
    return window.innerWidth > 800;
}


let pelletOverviewConfigs = [];

const pelletOverviewNavigation = {};


function pelletOverviewNavigationState(config) {

    if (
        !pelletOverviewNavigation[
            config.canvas
        ]
    ) {

        pelletOverviewNavigation[
            config.canvas
        ] = {
            offset: 0,
            resetTimer: null
        };
    }

    return pelletOverviewNavigation[
        config.canvas
    ];
}


function pelletOverviewRange(config) {

    if (!config.navigationMode) {
        return null;
    }


    const state =
        pelletOverviewNavigationState(
            config
        );

    const offset =
        Math.max(
            0,
            state.offset || 0
        );

    const now =
        new Date();


    if (
        config.navigationMode ===
        "hour"
    ) {

        const end =
            new Date(now);

        end.setMinutes(
            0, 0, 0
        );

        end.setHours(
            end.getHours() +
            1 -
            offset
        );

        const start =
            new Date(
                end.getTime() -
                24 * 60 * 60 * 1000
            );

        return {
            start,
            end
        };
    }


    if (
        config.navigationMode ===
        "day"
    ) {

        const end =
            new Date(
                now.getFullYear(),
                now.getMonth(),
                now.getDate() + 1,
                0, 0, 0, 0
            );

        end.setDate(
            end.getDate() -
            offset
        );

        const start =
            new Date(end);

        start.setDate(
            start.getDate() - 7
        );

        return {
            start,
            end
        };
    }


    if (
        config.navigationMode ===
        "week"
    ) {

        const end =
            new Date(
                now.getFullYear(),
                now.getMonth(),
                now.getDate() + 1,
                0, 0, 0, 0
            );

        end.setDate(
            end.getDate() -
            offset * 7
        );

        const start =
            new Date(end);

        start.setMonth(
            start.getMonth() - 3
        );

        return {
            start,
            end
        };
    }


    if (
        config.navigationMode ===
        "month"
    ) {

        const end =
            new Date(
                now.getFullYear(),
                now.getMonth() + 1,
                1,
                0, 0, 0, 0
            );

        end.setMonth(
            end.getMonth() -
            offset
        );

        const start =
            new Date(end);

        start.setMonth(
            start.getMonth() - 12
        );

        return {
            start,
            end
        };
    }


    return null;
}


function pelletOverviewSeedBuckets(
    buckets,
    config,
    range
) {

    if (!range) {
        return;
    }


    const addBucket =
        function(date) {

            const bucketDate =
                pelletOverviewBucketDate(
                    new Date(
                        date.getTime() + 1
                    ),
                    config.mode
                );

            const key =
                bucketDate.getTime();

            if (!buckets.has(key)) {

                buckets.set(
                    key,
                    {
                        date:
                            bucketDate,

                        kg:
                            0,

                        temperatures:
                            [],

                        temperaturesAll: [],
                        powers:
                            []
                    }
                );
            }
        };


    if (config.mode === "hour") {

        let cursor =
            new Date(range.start);

        while (
            cursor < range.end
        ) {

            addBucket(cursor);

            cursor =
                new Date(
                    cursor.getTime() +
                    60 * 60 * 1000
                );
        }

        return;
    }


    if (config.mode === "day") {

        let cursor =
            new Date(range.start);

        while (
            cursor < range.end
        ) {

            addBucket(cursor);

            cursor.setDate(
                cursor.getDate() + 1
            );
        }

        return;
    }


    if (config.mode === "week") {

        let cursor =
            pelletOverviewBucketDate(
                new Date(
                    range.start.getTime() +
                    1
                ),
                "week"
            );

        while (
            cursor < range.end
        ) {

            addBucket(cursor);

            cursor =
                new Date(cursor);

            cursor.setDate(
                cursor.getDate() + 7
            );
        }
    }
    if (config.mode === "month") {

        let cursor =
            new Date(
                range.start.getFullYear(),
                range.start.getMonth(),
                1
            );

        while (
            cursor < range.end
        ) {

            addBucket(cursor);

            cursor =
                new Date(cursor);

            cursor.setMonth(
                cursor.getMonth() + 1
            );
        }

        return;
    }

}


function pelletOverviewUpdateNavigationButtons(
    config
) {

    if (!config.navigationMode) {
        return;
    }

    const state =
        pelletOverviewNavigationState(
            config
        );

    const nextButton =
        document.getElementById(
            config.canvas + "Next"
        );

    if (nextButton) {
        nextButton.disabled =
            !state.offset;
    }
}


function pelletOverviewNavigate(
    canvasId,
    direction
) {

    const config =
        pelletOverviewConfigs.find(
            item =>
                item.canvas === canvasId
        );

    if (!config) {
        return;
    }

    const state =
        pelletOverviewNavigationState(
            config
        );


    /*
     * Button navigation moves one complete
     * visible period at a time.
     *
     * 24h = 24 hours
     * 7d  = 7 days
     * 3m  = approximately 13 weeks
     */

    let step = 1;

    if (
        config.navigationMode ===
        "hour"
    ) {
        step = 24;

    } else if (
        config.navigationMode ===
        "day"
    ) {
        step = 7;

    } else if (
        config.navigationMode ===
        "week"
    ) {
        step = 13;

    } else if (
        config.navigationMode ===
        "month"
    ) {
        step = 12;
    }


    if (direction === "previous") {

        state.offset += step;

    } else {

        state.offset =
            Math.max(
                0,
                state.offset - step
            );
    }


    pelletOverviewUpdateNavigationButtons(
        config
    );

    updatePelletOverviewChart(
        config
    ).catch(
        error =>
            console.warn(
                "Pellet chart navigation failed",
                error
            )
    );

    pelletOverviewScheduleReset(
        config
    );
}


function pelletOverviewScheduleReset(
    config
) {

    const state =
        pelletOverviewNavigationState(
            config
        );

    if (state.resetTimer) {

        clearTimeout(
            state.resetTimer
        );

        state.resetTimer =
            null;
    }


    if (!state.offset) {
        return;
    }


    state.resetTimer =
        setTimeout(
            () => {

                state.offset = 0;

                pelletOverviewUpdateNavigationButtons(
                    config
                );

                updatePelletOverviewChart(
                    config
                ).catch(
                    error =>
                        console.warn(
                            "Pellet chart reset failed",
                            error
                        )
                );

            },
            30000
        );
}


function pelletOverviewEnableDrag(
    canvas,
    config
) {

    if (
        !config.navigationMode
    ) {
        return;
    }


    canvas._pelletOverviewConfig =
        config;

    canvas.style.touchAction =
        "pan-y";


    if (
        canvas._pelletOverviewDragReady
    ) {
        return;
    }


    canvas._pelletOverviewDragReady =
        true;

    let startX = null;


    canvas.addEventListener(
        "pointerdown",
        event => {

            if (
                event.button !== undefined &&
                event.button !== 0
            ) {
                return;
            }

            startX =
                event.clientX;

            try {
                canvas.setPointerCapture(
                    event.pointerId
                );
            } catch (_) {
            }
        }
    );


    canvas.addEventListener(
        "pointerup",
        event => {

            if (startX === null) {
                return;
            }


            const deltaX =
                event.clientX -
                startX;

            startX =
                null;


            if (
                Math.abs(deltaX) < 35
            ) {
                return;
            }


            const config =
                canvas._pelletOverviewConfig;

            if (!config) {
                return;
            }


            const state =
                pelletOverviewNavigationState(
                    config
                );


            const steps =
                Math.max(
                    1,
                    Math.round(
                        Math.abs(deltaX) /
                        80
                    )
                );


            /*
             * Drag right = older history.
             * Drag left  = newer history.
             */
            if (deltaX > 0) {

                state.offset +=
                    steps;

            } else {

                state.offset =
                    Math.max(
                        0,
                        state.offset -
                        steps
                    );
            }


            /*
             * Prevent impractically old requests.
             */
            if (
                config.navigationMode ===
                "hour"
            ) {

                state.offset =
                    Math.min(
                        state.offset,
                        365 * 24
                    );

            } else if (
                config.navigationMode ===
                "day"
            ) {

                state.offset =
                    Math.min(
                        state.offset,
                        1900
                    );

            } else {

                state.offset =
                    Math.min(
                        state.offset,
                        250
                    );
            }


            updatePelletOverviewChart(
                config
            ).catch(
                error =>
                    console.warn(
                        "Pellet chart navigation failed",
                        error
                    )
            );


            pelletOverviewScheduleReset(
                config
            );
        }
    );


    canvas.addEventListener(
        "pointercancel",
        () => {
            startX = null;
        }
    );
}



let pelletConsumptionDisplayMode =
    localStorage.getItem(
        "woodyPelletConsumptionDisplayMode"
    ) || "weight";


let woodyPelletPriceHistory = [];


