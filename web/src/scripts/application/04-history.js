async function loadHistoryParameters() {

    try {
        const result = await api("/history/parameters");

        historyParameters = [
            ...(result.parameters || []),
            "magazine_content",
            "burner_on"
        ].filter((p, i, arr) => arr.indexOf(p) === i);

        buildHistoryParameterList();

    } catch(error) {
        console.error("History parameters:",error);
    }
}

function getSavedHistoryParameters() {

    try {

        const raw =
            localStorage.getItem(
                "woodyHistoryParameters"
            );

        if (!raw)
            return null;

        const parsed =
            JSON.parse(raw);

        if (!Array.isArray(parsed))
            return null;

        return parsed.filter(
            parameter =>
                historyParameters.includes(parameter)
        );

    } catch(error) {

        console.error(
            "History parameter storage:",
            error
        );

        return null;
    }
}


function saveHistoryParameters(selected) {

    localStorage.setItem(
        "woodyHistoryParameters",
        JSON.stringify(selected)
    );
}


function getSelectedHistoryParameters() {

    const activePage =
        document.querySelector(".page.active");

    const dashboardActive =
        activePage &&
        activePage.id === "page-dashboard";

    const selector =
        dashboardActive
            ? "#dashboardParameterList input:checked"
            : "#historyParameterList input:checked";

    return [
        ...document.querySelectorAll(selector)
    ].map(
        input => input.dataset.parameter
    );
}


function syncHistoryParameterCheckboxes(selected) {

    const selectedSet =
        new Set(selected);

    document
        .querySelectorAll(
            "#historyParameterList input, " +
            "#dashboardParameterList input"
        )
        .forEach(input => {

            input.checked =
                selectedSet.has(
                    input.dataset.parameter
                );
        });
}


function historyParameterChanged() {

    const selected =
        getSelectedHistoryParameters();

    saveHistoryParameters(selected);

    syncHistoryParameterCheckboxes(
        selected
    );

    updateHistoryChart();
}


function buildHistoryParameterList() {

    const container =
        document.getElementById(
            "historyParameterList"
        );

    const preferred = [
        "boiler_temp",
        "boiler_setpoint",
        "hotwater_temp",
        "hotwater_setpoint",
        "power",
        "feeder",
        "oxygen",
        "flue_gas_temp",
        "return_temp",
        "outdoor_temp",
        "indoor_temp",
        "draft",
        "fan"
    ];

    const sorted = [
        ...preferred.filter(
            p => historyParameters.includes(p)
        ),
        ...historyParameters.filter(
            p => !preferred.includes(p)
        )
    ];

    let selected =
        getSavedHistoryParameters();

    if (selected === null) {
        selected =
            sorted.slice(0, 4);
    }

    const selectedSet =
        new Set(selected);

    const html =
        sorted.map(key => `
            <label class="parameter">
                <input type="checkbox"
                    data-parameter="${esc(key)}"
                    ${selectedSet.has(key) ? "checked" : ""}
                    onchange="historyParameterChanged()">
                <span class="history-color-control">
                    <button
                        class="history-color-choice"
                        type="button"
                        data-parameter="${esc(key)}"
                        title="Choose graph color"
                        style="background-color:${historyParameterColor(key)}"
                        onclick="return toggleHistoryColorPalette(this,event)">
                    </button>

                    <span
                        class="history-color-palette"
                        onclick="event.preventDefault();event.stopPropagation()">
                        ${HISTORY_COLOR_PALETTE.map(color => `
                            <button
                                type="button"
                                class="history-color-swatch"
                                style="background-color:${color}"
                                title="${color}"
                                onclick="return chooseHistoryParameterColor('${key}','${color}',event)">
                            </button>
                        `).join("")}
                    </span>
                </span>

                <span class="parameter-name">${esc(niceName(key))}</span>
                <span class="parameter-unit">${esc(unitFor(key))}</span>
            </label>
        `).join("");

    if (container) {
        container.innerHTML = html;
    }

    const dashboardContainer =
        document.getElementById(
            "dashboardParameterList"
        );

    if (dashboardContainer) {

        dashboardContainer.innerHTML =
            sorted.map(key => `
                <label class="parameter">
                    <input type="checkbox"
                        data-parameter="${esc(key)}"
                        ${selectedSet.has(key) ? "checked" : ""}
                        onchange="historyParameterChanged()">

                    <span class="history-color-control">
                    <button
                        class="history-color-choice"
                        type="button"
                        data-parameter="${esc(key)}"
                        title="Choose graph color"
                        style="background-color:${historyParameterColor(key)}"
                        onclick="return toggleHistoryColorPalette(this,event)">
                    </button>

                    <span
                        class="history-color-palette"
                        onclick="event.preventDefault();event.stopPropagation()">
                        ${HISTORY_COLOR_PALETTE.map(color => `
                            <button
                                type="button"
                                class="history-color-swatch"
                                style="background-color:${color}"
                                title="${color}"
                                onclick="return chooseHistoryParameterColor('${key}','${color}',event)">
                            </button>
                        `).join("")}
                    </span>
                </span>

                    <span class="parameter-name">${esc(niceName(key))}</span>
                    <span class="parameter-unit">${esc(unitFor(key))}</span>
                </label>
            `).join("");
    }

    updateHistoryChart();
}


/*
 * History graph colors.
 * User selected colors are stored locally in the browser.
 */

const HISTORY_COLOR_PALETTE = [
    "#ff5b5b",
    "#ff9f43",
    "#ffd43b",
    "#2ed573",
    "#1dd1a1",
    "#32c5ff",
    "#45aaf2",
    "#5f7cff",
    "#9b7bff",
    "#f368e0",
    "#a4b0be",
    "#ffffff",
    "#8d6e63"
];


function nextHistoryParameterColor(parameter) {

    const current =
        historyParameterColor(parameter);

    let index =
        HISTORY_COLOR_PALETTE.indexOf(
            current.toLowerCase()
        );

    if (index < 0) {
        index = 0;
    } else {
        index =
            (index + 1) %
            HISTORY_COLOR_PALETTE.length;
    }

    const color =
        HISTORY_COLOR_PALETTE[index];

    saveHistoryParameterColor(
        parameter,
        color
    );

    /*
     * Update visible color buttons immediately.
     */
    document
        .querySelectorAll(
            `.history-color-choice[data-parameter="${CSS.escape(parameter)}"]`
        )
        .forEach(button => {
            button.style.backgroundColor = color;
        });

    updateHistoryChart();
}



let openHistoryColorPalette = null;


function toggleHistoryColorPalette(button, event) {

    if (event) {
        event.preventDefault();
        event.stopPropagation();
    }

    const palette =
        button.parentElement.querySelector(
            ".history-color-palette"
        );

    if (!palette) {
        console.error(
            "History color palette not found"
        );
        return false;
    }

    /*
     * Close another open palette first.
     */
    if (
        openHistoryColorPalette &&
        openHistoryColorPalette !== palette
    ) {
        openHistoryColorPalette
            .classList.remove("open");
    }

    palette.classList.toggle("open");

    openHistoryColorPalette =
        palette.classList.contains("open")
            ? palette
            : null;

    return false;
}


function chooseHistoryParameterColor(
    parameter,
    color,
    event
) {

    if (event) {
        event.preventDefault();
        event.stopPropagation();
    }

    saveHistoryParameterColor(
        parameter,
        color
    );

    /*
     * Update the color indicator in all parameter lists.
     */
    document
        .querySelectorAll(
            ".history-color-choice"
        )
        .forEach(button => {

            if (
                button.dataset.parameter ===
                parameter
            ) {
                button.style.backgroundColor =
                    color;
            }
        });

    /*
     * Close palette.
     */
    document
        .querySelectorAll(
            ".history-color-palette.open"
        )
        .forEach(palette => {
            palette.classList.remove("open");
        });

    openHistoryColorPalette = null;

    /*
     * Redraw History using the selected color.
     */
    updateHistoryChart();

    return false;
}


function getSavedHistoryColors() {

    try {
        return JSON.parse(
            localStorage.getItem(
                "woodyHistoryParameterColors"
            ) || "{}"
        );
    } catch (error) {
        return {};
    }
}


function saveHistoryParameterColor(parameter, color) {

    const colors =
        getSavedHistoryColors();

    colors[parameter] = color;

    localStorage.setItem(
        "woodyHistoryParameterColors",
        JSON.stringify(colors)
    );
}


function historyParameterColor(parameter) {

    const saved =
        getSavedHistoryColors();

    if (saved[parameter]) {
        return saved[parameter];
    }

    const order = [
        "boiler_return_temp",
        "boiler_temp",
        "chute_temp",
        "feeder_time",
        "flow",
        "hotwater_temp",
        "indoor_temp",
        "light",
        "outside_temp",
        "oxygen",
        "power",
        "power_kW",
        "smoke_temp"
    ];

    const index =
        order.indexOf(parameter);

    if (index >= 0) {
        return HISTORY_COLOR_PALETTE[
            index % HISTORY_COLOR_PALETTE.length
        ];
    }

    /*
     * Fallback for future parameters.
     */
    let hash = 0;

    for (let i = 0; i < parameter.length; i++) {

        hash =
            ((hash << 5) - hash) +
            parameter.charCodeAt(i);

        hash |= 0;
    }

    return HISTORY_COLOR_PALETTE[
        Math.abs(hash) %
        HISTORY_COLOR_PALETTE.length
    ];
}


function historyColorChanged(parameter, color) {

    saveHistoryParameterColor(
        parameter,
        color
    );

    updateHistoryChart();
}



function updateHistoryExternalLegend(selected) {

    const container =
        document.getElementById(
            "historyExternalLegend"
        );

    if (!container)
        return;

    container.innerHTML =
        selected.map(parameter => {

            const color =
                historyParameterColor(parameter);

            return `
                <div class="history-legend-item">

                    <span
                        class="history-legend-color"
                        style="background:${color}">
                    </span>

                    <span>
                        ${esc(niceName(parameter))}
                    </span>

                </div>
            `;

        }).join("");
}




const woodyBurnerCurtain = {
    id: "woodyBurnerCurtain",
    beforeDatasetsDraw(chart) {
        const intervals = chart.$burnerIntervals || [];
        const area = chart.chartArea;
        const x = chart.scales.x;
        if (!area || !x || !intervals.length) return;

        const ctx = chart.ctx;
        ctx.save();
        ctx.beginPath();
        ctx.rect(area.left, area.top,
                 area.right - area.left,
                 area.bottom - area.top);
        ctx.clip();
        ctx.globalAlpha = chart.$burnerOpacity ?? 0.12;
        ctx.fillStyle = chart.$burnerColor || "#ff9600";

        for (const [start, end] of intervals) {
            const left = x.getPixelForValue(start);
            const right = x.getPixelForValue(end);
            if (Number.isFinite(left) && Number.isFinite(right)) {
                ctx.fillRect(left, area.top,
                             Math.max(0, right - left),
                             area.bottom - area.top);
            }
        }
        ctx.restore();
    }
};
Chart.register(woodyBurnerCurtain);


function setWoodyBurnerCurtain(chart, intervals) {
    chart.$burnerIntervals = intervals;
    const color = historyParameterColor("burner_on");
    chart.$burnerColor = color;
    chart.$burnerOpacity = 0.12;
}

async function updateHistoryChart() {

    const historyTimingStart = performance.now();

    const activePage =
        document.querySelector(".page.active");

    const dashboardActive =
        activePage &&
        activePage.id === "page-dashboard";

    const parameterSelector =
        dashboardActive
            ? "#dashboardParameterList input:checked"
            : "#historyParameterList input:checked";

    const selected =
        [...document.querySelectorAll(parameterSelector)]
        .map(el => el.dataset.parameter);


    updateHistoryExternalLegend(selected);

    const magazineOverlay =
        selected.includes("magazine_content");

    const requested = selected.filter(
        p => p !== "burner_on"
    );

    if (selected.includes("burner_on") &&
        !requested.includes("power")) {
        requested.push("power");
    }

    if (!requested.length) {

        historyRequestGeneration++;

        if (historyRequestController) {
            historyRequestController.abort();
            historyRequestController = null;
        }

        if (historyChart) {
            historyChart.destroy();
            historyChart = null;
        }

        return;
    }

    /*
     * Cancel an older request if the user changes parameters
     * while a previous history request is still running.
     */
    if (historyRequestController) {
        historyRequestController.abort();
    }

    const requestGeneration =
        ++historyRequestGeneration;

    const requestController =
        new AbortController();

    historyRequestController =
        requestController;

    try {

        let url =
            `/history/multi?parameters=${encodeURIComponent(requested.join(","))}`;

        let rangeHours = historyHours;

        if (historyStart && historyEnd) {

            url +=
                `&start=${encodeURIComponent(historyStart)}` +
                `&end=${encodeURIComponent(historyEnd)}`;

            const startMs =
                new Date(historyStart).getTime();

            const endMs =
                new Date(historyEnd).getTime();

            rangeHours =
                Math.max(
                    0,
                    (endMs - startMs) / 3600000
                );

        } else {

            url +=
                `&hours=${historyHours}`;
        }

        const historyFetchStart = performance.now();

        const response = await fetch(
            API + url,
            {
                cache: "no-store",
                signal: requestController.signal
            }
        );

        const historyFetchEnd = performance.now();

        if (!response.ok) {
            throw new Error(
                `${response.status} ${response.statusText}`
            );
        }

        const historyJsonStart = performance.now();

        const result = await response.json();

        const historyJsonEnd = performance.now();

        if (
            requestGeneration !==
            historyRequestGeneration
        ) {
            return;
        }

        const previousRange = historyDisplayedRange;
        const previousAxis = historyChart?.scales?.x;
        const keepZoom = previousRange && previousAxis &&
            (previousAxis.min > previousRange.start + 1 || previousAxis.max < previousRange.end - 1);
        const requestRange = {start: Date.parse(result.start), end: Date.parse(result.end)};
        if (Number.isFinite(requestRange.start) && Number.isFinite(requestRange.end) && requestRange.start < requestRange.end)
            historyDisplayedRange = requestRange;
        const shownRange = historyDisplayedRange || historyPeriodWindow();
        updateHistoryPeriodLabel(shownRange);
        const rows = result.data || [];

        if (!rows.length) {
            resetHistoryZoomForNewRange();
            updateHistoryPeriodLabel(shownRange, "No data");
            if (historyRequestController === requestController) historyRequestController = null;
            return;
        }

        /*
         * IMPORTANT:
         *
         * Each dataset now gets its OWN timestamps.
         *
         * Previously all parameters were forced onto one huge
         * common timestamp array. With many parameters this
         * created thousands of unnecessary null values.
         */
        const historyDatasetStart = performance.now();

        const datasets = selected
            .filter(parameter => parameter !== "burner_on")
            .map(parameter => {

            const points = rows
                .filter(row =>
                    row.parameter === parameter
                )
                .map(row => ({
                    x: new Date(
                        row.timestamp || row.time
                    ),
                    y:
                        row.value !== undefined
                            ? Number(row.value)
                            : null
                }))
                .sort(
                    (a, b) =>
                        a.x.getTime() - b.x.getTime()
                );

            const color =
                historyParameterColor(parameter);

            return {
                parameter: parameter,
                label: niceName(parameter),
                data: points,

                borderColor: color,
                backgroundColor: color,

                borderWidth: 2,

                pointRadius: 0,
                pointHoverRadius: 3,

                tension: 0.2,
                spanGaps: true,

                yAxisID: "y"
            };
        });

        const burnerIntervals = [];
        if (selected.includes("burner_on")) {
            const bucketMs =
                Math.max(1, Number(result.bucket_seconds) || 60) * 1000;
            for (const row of rows) {
                if (row.parameter !== "power" ||
                    !(Number(row.value) > 0)) continue;
                const start = new Date(
                    row.timestamp || row.time
                ).getTime();
                if (Number.isFinite(start)) {
                    burnerIntervals.push([start, start + bucketMs]);
                }
            }
        }

        const historyDatasetEnd = performance.now();

        const canvas =
            document.getElementById(
                dashboardActive
                    ? "dashboardHistoryChart"
                    : "historyChart"
            );

        if (!canvas)
            return;

        const ctx =
            canvas.getContext("2d");

        /*
         * Up to 48 hours:
         * show clock time.
         *
         * More than 48 hours:
         * show calendar dates.
         */
        const useTime =
            rangeHours <= 48;

        const isMobile =
            window.innerWidth < 600;

        if (
            historyChart &&
            historyChart.canvas === canvas
        ) {

            historyChart.data.datasets =
                datasets;

            setWoodyBurnerCurtain(
                historyChart, burnerIntervals
            );

            historyChart.data.datasets.forEach(dataset => {
                dataset.yAxisID = "y";
            });

            historyChart.options.scales =
                historyChart.options.scales || {};

            historyChart.options.scales.y = {
                type: "linear",
                position: "left",
                display: true,
                beginAtZero: false,
                ticks: {
                    color: "#9aa4b2",
                    callback: function(value) {
                        return Number(value).toFixed(0);
                    }
                },
                grid: {
                    color: "rgba(255,255,255,0.08)"
                }
            };

            delete historyChart.options.scales.magazine;

if (historyChart.options.scales.temperature) {
                historyChart.options.scales.temperature.display = false;
            }

            if (historyChart.options.scales.other) {
                historyChart.options.scales.other.display = false;
            }

            if (!keepZoom) {
                historyChart.options.scales.x.min = shownRange.start;
                historyChart.options.scales.x.max = shownRange.end;
            }
            historyChart.options.scales.x.time =
                useTime
                    ? {
                        unit: "hour",
                        tooltipFormat:
                            "dd-MM-yyyy HH:mm",
                        displayFormats: {
                            hour: "HH:mm",
                            day: "dd/MM"
                        }
                    }
                    : {
                        unit: "day",
                        tooltipFormat:
                            "dd-MM-yyyy HH:mm",
                        displayFormats: {
                            day: "dd/MM",
                            month: "MMM yyyy"
                        }
                    };

            historyChart.options.scales.x
                .ticks.maxTicksLimit =
                    isMobile ? 6 : 10;

            const historyRenderStart = performance.now();

            historyChart.update("none");
            updateHistoryPeriodFromChart();

            const historyRenderEnd = performance.now();

            console.log(
                "[Woody History Timing]",
                {
                    parameters: selected.length,
                    rows: rows.length,
                    bucket: result.bucket_seconds,
                    fetch_ms: Math.round(historyFetchEnd - historyFetchStart),
                    json_ms: Math.round(historyJsonEnd - historyJsonStart),
                    datasets_ms: Math.round(historyDatasetEnd - historyDatasetStart),
                    chart_ms: Math.round(historyRenderEnd - historyRenderStart),
                    total_ms: Math.round(performance.now() - historyTimingStart)
                }
            );

        } else {

            if (historyChart) {
                historyChart.destroy();
                historyChart = null;
            }

    const historyFirstRenderStart = performance.now();

    historyChart = new Chart(ctx, {

            type: "line",

            data: {
                datasets
            },

            options: {

                responsive: true,
                maintainAspectRatio: false,

                animation: false,

                normalized: true,

                interaction: {
                    mode: "nearest",
                    intersect: false
                },

                /*
                 * Desktop + mobile interaction.
                 * A tap on the chart activates the nearest
                 * visible datapoint and opens its tooltip.
                 */
                events: [
                    "mousemove",
                    "mouseout",
                    "click",
                    "touchstart",
                    "touchmove"
                ],

                onClick: (event, activeElements, chart) => {

                    const elements =
                        chart.getElementsAtEventForMode(
                            event,
                            "nearest",
                            {
                                intersect: false
                            },
                            false
                        );

                    if (!elements.length) {
                        return;
                    }

                    chart.setActiveElements(elements);

                    if (
                        chart.tooltip &&
                        typeof chart.tooltip.setActiveElements ===
                            "function"
                    ) {
                        chart.tooltip.setActiveElements(
                            elements,
                            {
                                x: event.x,
                                y: event.y
                            }
                        );
                    }

                    chart.update("none");
                },

                plugins: {

                    legend: {
                        display: false,
                        labels: {
                            color: "#f2f4f7",
                            usePointStyle: true,
                            boxWidth: 8
                        }
                    },

                    tooltip: {
                        enabled: true,
                        mode: "nearest",
                        intersect: false,
                        callbacks: {
                            label(context) {
                                const dataset = context.dataset;
                                const parameter = dataset.parameter || "";
                                const value = context.parsed.y;

                                if (!Number.isFinite(value))
                                    return dataset.label + ": --";

                                const isTemperature =
                                    parameter.endsWith("_temp") ||
                                    parameter.endsWith("_temperature");

                                const formatted = isTemperature
                                    ? value.toFixed(1) + " °C"
                                    : String(value);

                                return dataset.label + ": " + formatted;
                            }
                        }
                    },

                    zoom: {

                        limits: {
                            x: {
                                min: "original",
                                max: "original",

                                minRange:
                                    15 * 60 * 1000
                            }
                        },

                        /*
                         * Drag horizontally to move through
                         * the history.
                         *
                         * No modifier key is required.
                         * This is much better on mobile.
                         */
                        pan: {
                            enabled: true,
                            mode: "x",
                            onPanComplete: updateHistoryPeriodFromChart
                        },

                        zoom: {

                            /*
                             * Mouse wheel zoom on desktop.
                             */
                            wheel: {
                                enabled: true,
                                speed: 0.08
                            },

                            /*
                             * Pinch zoom on phones/tablets.
                             */
                            pinch: {
                                enabled: true
                            },

                            /*
                             * Disable drag-to-zoom.
                             * Drag is reserved for panning.
                             */
                            drag: {
                                enabled: false
                            },

                            mode: "x",
                            onZoomComplete: updateHistoryPeriodFromChart
                        }
                    }
                },

                scales: {

                    x: {

                        type: "time",
                        min: shownRange.start,
                        max: shownRange.end,

                        time:
                            useTime
                                ? {

                                    /*
                                     * 24h / 48h:
                                     * clock on horizontal axis.
                                     */
                                    unit: "hour",

                                    tooltipFormat:
                                        "dd-MM-yyyy HH:mm",

                                    displayFormats: {
                                        hour: "HH:mm",
                                        day: "dd/MM"
                                    }

                                }
                                : {

                                    /*
                                     * >48h:
                                     * calendar dates.
                                     */
                                    unit: "day",

                                    tooltipFormat:
                                        "dd-MM-yyyy HH:mm",

                                    displayFormats: {
                                        day: "dd/MM",
                                        month: "MMM yyyy"
                                    }
                                },

                        ticks: {

                            color: "#8d98a7",

                            maxTicksLimit:
                                isMobile
                                    ? 6
                                    : 10,

                            autoSkip: true
                        },

                        grid: {
                            color:
                                "rgba(255,255,255,.05)"
                        }
                    },

                    y: {
                        type: "linear",
                        position: "left",
                        display: true,
                        beginAtZero: false,
                        ticks: {
                            color: "#8d98a7",
                            callback: function(value) {
                                return Number(value).toFixed(0);
                            }
                        },
                        grid: {
                            color: "rgba(255,255,255,.05)"
                        }
                    }
                }
            }
        });

        if (
        historyChart &&
        historyChart.options &&
        historyChart.options.scales
    ) {

        setWoodyBurnerCurtain(
            historyChart, burnerIntervals
        );

        historyChart.data.datasets.forEach(dataset => {
                dataset.yAxisID = "y";
            });

        historyChart.options.scales.y = {
            type: "linear",
            position: "left",
            display: true,
            beginAtZero: false,
            ticks: {
                color: "#9aa4b2",
                callback: function(value) {
                    return Number(value).toFixed(0);
                }
            },
            grid: {
                color: "rgba(255,255,255,0.08)"
            }
        };

        delete historyChart.options.scales.magazine;

if (historyChart.options.scales.temperature) {
            historyChart.options.scales.temperature.display = false;
        }

        if (historyChart.options.scales.other) {
            historyChart.options.scales.other.display = false;
        }

        historyChart.update("none");
            updateHistoryPeriodFromChart();
    }

    const historyFirstRenderEnd = performance.now();

        console.log(
            "[Woody History First Render Timing]",
            {
                parameters: selected.length,
                rows: rows.length,
                bucket: result.bucket_seconds,
                fetch_ms: Math.round(
                    historyFetchEnd - historyFetchStart
                ),
                json_ms: Math.round(
                    historyJsonEnd - historyJsonStart
                ),
                datasets_ms: Math.round(
                    historyDatasetEnd - historyDatasetStart
                ),
                chart_ms: Math.round(
                    historyFirstRenderEnd - historyFirstRenderStart
                ),
                total_ms: Math.round(
                    performance.now() - historyTimingStart
                )
            }
        );

        }

        if (
            historyRequestController ===
            requestController
        ) {
            historyRequestController = null;
        }

    } catch(error) {

        if (error.name === "AbortError")
            return;

        updateHistoryPeriodLabel(historyPeriodWindow(), "Unable to load history");

        console.error(
            "History API:",
            error
        );

        if (
            historyRequestController ===
            requestController
        ) {
            historyRequestController = null;
        }
    }

}


function historyZoomIn() {

    if (!historyChart)
        return;

    historyChart.zoom(
        {
            x: 1.5
        }
    );
    updateHistoryPeriodFromChart();
}


function historyZoomOut() {

    if (!historyChart)
        return;

    historyChart.zoom(
        {
            x: 0.67
        }
    );
    updateHistoryPeriodFromChart();
}


function historyResetZoom() {

    if (!historyChart)
        return;

    historyChart.resetZoom();
    updateHistoryPeriodFromChart();
}




async function getHistoryExportRows() {

    if (!historyChart) {
        return [];
    }

    const rows = [];

    const xScale =
        historyChart.scales &&
        historyChart.scales.x
            ? historyChart.scales.x
            : null;

    const visibleMin =
        xScale && Number.isFinite(Number(xScale.min))
            ? Number(xScale.min)
            : null;

    const visibleMax =
        xScale && Number.isFinite(Number(xScale.max))
            ? Number(xScale.max)
            : null;


    historyChart.data.datasets.forEach(dataset => {

        if (dataset.hidden) {
            return;
        }

        const parameter =
            dataset.parameter ||
            dataset.label ||
            "";

        const unit =
            dataset.unit ||
            "";

        const data =
            Array.isArray(dataset.data)
                ? dataset.data
                : [];

        data.forEach(point => {

            if (
                !point ||
                point.y === null ||
                point.y === undefined
            ) {
                return;
            }

            const timestamp =
                new Date(point.x);

            const timestampMs =
                timestamp.getTime();

            if (!Number.isFinite(timestampMs)) {
                return;
            }

            if (
                visibleMin !== null &&
                visibleMax !== null &&
                (
                    timestampMs < visibleMin ||
                    timestampMs > visibleMax
                )
            ) {
                return;
            }

            rows.push({
                Timestamp:
                    timestamp.toISOString(),

                Parameter:
                    parameter,

                Value:
                    point.y,

                Unit:
                    unit
            });
        });
    });


    rows.sort((a, b) => {

        const ta =
            new Date(a.Timestamp).getTime();

        const tb =
            new Date(b.Timestamp).getTime();

        if (ta !== tb) {
            return ta - tb;
        }

        return String(a.Parameter)
            .localeCompare(
                String(b.Parameter)
            );
    });


    return rows;
}


function getHistoryExportFilename(extension) {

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
        "WoodyMonitor_History_" +
        stamp +
        "." +
        extension
    );
}


function downloadBlob(blob, filename) {

    const url =
        URL.createObjectURL(blob);

    const link =
        document.createElement("a");

    link.href = url;
    link.download = filename;

    document.body.appendChild(link);

    link.click();

    document.body.removeChild(link);

    setTimeout(
        () => URL.revokeObjectURL(url),
        1000
    );
}


async function exportHistoryCSV() {

    try {

        const rows =
            await getHistoryExportRows();

        console.log("Woody Monitor CSV export rows:", rows.length);
        console.log("Woody Monitor CSV export data:", rows.slice(0, 5));

        if (!rows.length) {

            alert(
                "No history data available for the selected period."
            );

            return;
        }

        const headers = [
            "Timestamp",
            "Parameter",
            "Value",
            "Unit"
        ];

        const lines = [
            headers.join(";")
        ];

        rows.forEach(row => {

            lines.push([
                row.Timestamp,
                row.Parameter,
                row.Value,
                row.Unit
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
            getHistoryExportFilename("csv")
        );

    } catch (error) {

        console.error(
            "History CSV export:",
            error
        );

        alert(
            "Could not export history data. " +
            error.message
        );
    }
}


let excelLibraryPromise = null;
function loadExcelLibrary() {
    if (typeof XLSX !== "undefined") return Promise.resolve();
    if (!excelLibraryPromise) {
        excelLibraryPromise = new Promise((resolve, reject) => {
            const script = document.createElement("script");
            script.src = document.querySelector('meta[name="woody-xlsx-url"]').content;
            const failed = () => {
                script.remove();
                reject(new Error("Excel export library could not be loaded."));
            };
            script.onload = () => typeof XLSX !== "undefined" ? resolve() : failed();
            script.onerror = failed;
            document.head.appendChild(script);
        }).catch(error => {
            excelLibraryPromise = null;
            throw error;
        });
    }
    return excelLibraryPromise;
}

async function exportHistoryExcel() {

    try {

        const rows =
            await getHistoryExportRows();

        if (!rows.length) {

            alert(
                "No history data available for the selected period."
            );

            return;
        }

        await loadExcelLibrary();

        const worksheet =
            XLSX.utils.json_to_sheet(rows);

        worksheet["!cols"] = [
            { wch: 28 },
            { wch: 24 },
            { wch: 16 },
            { wch: 12 }
        ];

        const workbook =
            XLSX.utils.book_new();

        XLSX.utils.book_append_sheet(
            workbook,
            worksheet,
            "History"
        );

        XLSX.writeFile(
            workbook,
            getHistoryExportFilename("xlsx")
        );

    } catch (error) {

        console.error(
            "History Excel export:",
            error
        );

        alert(
            "Could not export history data. " +
            error.message
        );
    }
}


function historyPeriodWindow() {
    const axis = historyChart?.scales?.x;
    if (axis && Number.isFinite(axis.min) && Number.isFinite(axis.max) && axis.min < axis.max)
        return {start: axis.min, end: axis.max};
    if (historyStart && historyEnd)
        return {start: Date.parse(historyStart), end: Date.parse(historyEnd)};
    if (historyDisplayedRange) return historyDisplayedRange;
    const end = Date.now();
    return {start: end - historyHours * 3600000, end};
}

function updateHistoryPeriodLabel(range = historyPeriodWindow(), status = "") {
    const output = document.getElementById("historyPeriodLabel");
    if (!output || !Number.isFinite(range.start) || !Number.isFinite(range.end)) return;
    const format = new Intl.DateTimeFormat("en-GB", {
        day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit",
        hourCycle: "h23", timeZoneName: "short"
    });
    output.textContent = format.format(range.start) + " – " + format.format(range.end) +
        (status ? " · " + status : "");
    output.dataset.start = new Date(range.start).toISOString();
    output.dataset.end = new Date(range.end).toISOString();
    const next = document.getElementById("historyPeriodNext");
    if (next) next.disabled = range.end >= Date.now() - 1000;
}

function updateHistoryPeriodFromChart() {
    updateHistoryPeriodLabel();
}

function syncHistoryPeriodInputs() {
    const localValue = iso => {
        if (!iso) return "";
        const d = new Date(iso);
        const pad = value => String(value).padStart(2, "0");
        return `${d.getFullYear()}-${pad(d.getMonth()+1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
    };
    for (const [id, value] of [["dashboardHistoryFra", historyStart], ["historyFra", historyStart],
        ["dashboardHistoryTil", historyEnd], ["historyTil", historyEnd]]) {
        const input = document.getElementById(id);
        if (input) input.value = localValue(value);
    }
}

function shiftHistoryPeriod(direction) {
    if (direction !== -1 && direction !== 1) return;
    const range = historyPeriodWindow();
    const duration = range.end - range.start;
    if (!Number.isFinite(duration) || duration <= 0) return;
    const now = Date.now();
    const end = Math.min(range.end + direction * duration, now);
    const liveTolerance = Math.min(60000, duration * 0.05);
    if (direction === 1 && end >= now - liveTolerance && duration <= 8760 * 3600000) {
        historyHours = duration / 3600000;
        historyStart = null;
        historyEnd = null;
    } else {
        historyStart = new Date(end - duration).toISOString();
        historyEnd = new Date(end).toISOString();
    }
    historyDisplayedRange = null;
    syncHistoryPeriodInputs();
    syncHistoryRangeButtons();
    resetHistoryZoomForNewRange();
    updateHistoryPeriodLabel(historyPeriodWindow(), "Loading…");
    updateHistoryChart();
}

function resetHistoryZoomForNewRange() {

    if (historyChart) {
        historyChart.destroy();
        historyChart = null;
    }
}


function syncHistoryRangeButtons() {

    const value =
        Number(historyHours);

    document
        .querySelectorAll(
            ".dashboard-range-btn, .range-btn"
        )
        .forEach(button => {

            const onclick =
                button.getAttribute(
                    "onclick"
                ) || "";

            const match =
                onclick.match(
                    /setHistoryRange\(\s*([0-9.]+)/
                );

            if (!match)
                return;

            button.classList.toggle(
                "active",
                !historyStart && !historyEnd && Number(match[1]) === value
            );
        });
}


function setHistoryRange(hours, button) {

    historyDisplayedRange = null;

    historyHours = Number(hours);

    saveHistoryHours(
        historyHours
    );

    historyStart = null;
    historyEnd = null;

    const activeRangeSelector =
        document.querySelector(".page.active")?.id === "page-dashboard"
            ? ".dashboard-range-btn"
            : ".page#page-history .range-btn";

    document
        .querySelectorAll(activeRangeSelector)
        .forEach(btn =>
            btn.classList.remove("active")
        );

    if (button)
        button.classList.add("active");

    syncHistoryRangeButtons();

    resetHistoryZoomForNewRange();

    updateHistoryChart();
}


function applyHistoryDateRange() {

    historyDisplayedRange = null;

    const from =
        document.getElementById("historyFra").value;

    const to =
        document.getElementById("historyTil").value;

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

    historyStart =
        start.toISOString();

    historyEnd =
        end.toISOString();

    document
        .querySelectorAll(".range-btn")
        .forEach(btn =>
            btn.classList.remove("active")
        );

    resetHistoryZoomForNewRange();

    updateHistoryChart();
}


function applyDashboardHistoryDateRange() {

    historyDisplayedRange = null;

    const from =
        document.getElementById("dashboardHistoryFra").value;

    const to =
        document.getElementById("dashboardHistoryTil").value;

    if (!from || !to) {
        alert("Select both From and To.");
        return;
    }

    const start = new Date(from);
    const end = new Date(to);

    if (
        !Number.isFinite(start.getTime()) ||
        !Number.isFinite(end.getTime()) ||
        start >= end
    ) {
        alert("Invalid date/time range.");
        return;
    }

    historyStart = start.toISOString();
    historyEnd = end.toISOString();

    document
        .querySelectorAll(".dashboard-range-btn")
        .forEach(btn =>
            btn.classList.remove("active")
        );

    resetHistoryZoomForNewRange();

    updateHistoryChart();
}


function clearDashboardHistoryDateRange() {

    historyDisplayedRange = null;

    historyStart = null;
    historyEnd = null;

    document.getElementById("dashboardHistoryFra").value = "";
    document.getElementById("dashboardHistoryTil").value = "";

    document
        .querySelectorAll(".dashboard-range-btn")
        .forEach(btn =>
            btn.classList.remove("active")
        );

    const first =
        document.querySelector(
            ".dashboard-range-btn"
        );

    if (first)
        first.classList.add("active");

    historyHours =
        getSavedHistoryHours();

    resetHistoryZoomForNewRange();

    updateHistoryChart();
}


function clearHistoryDateRange() {

    historyDisplayedRange = null;

    historyStart = null;
    historyEnd = null;

    document.getElementById("historyFra").value = "";
    document.getElementById("historyTil").value = "";

    document
        .querySelectorAll(".range-btn")
        .forEach(btn =>
            btn.classList.remove("active")
        );

    document
        .querySelector('.range-btn')
        .classList.add("active");

    historyHours =
        getSavedHistoryHours();

    resetHistoryZoomForNewRange();

    updateHistoryChart();
}


function selectAllParameters() {

    syncHistoryParameterCheckboxes(
        historyParameters
    );

    saveHistoryParameters(
        historyParameters
    );

    updateHistoryChart();
}

/*
 * Refresh external Home Assistant values independently
 * of the burner controller polling.
 */
setInterval(() => {
    loadHomeAssistantSettings().catch(error =>
        console.error("Home Assistant refresh:", error)
    );
}, 30000);


function clearAllParameters() {

    syncHistoryParameterCheckboxes([]);

    saveHistoryParameters([]);

    updateHistoryChart();
}


