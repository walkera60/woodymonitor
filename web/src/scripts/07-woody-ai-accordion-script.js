
(function () {

    function setWoodyAiCollapsed(collapsed) {

        const content =
            document.getElementById(
                "woody-ai-accordion-content"
            );

        const button =
            document.getElementById(
                "woody-ai-accordion-toggle"
            );

        if (!content || !button) {
            return;
        }

        content.hidden = collapsed;

        button.textContent =
            collapsed ? "▶" : "▼";

        button.setAttribute(
            "aria-expanded",
            collapsed ? "false" : "true"
        );

        try {
            localStorage.setItem(
                "woody-ai-card",
                collapsed
                    ? "collapsed"
                    : "expanded"
            );
        } catch (_) {}
    }


    function initWoodyAiAccordion() {

        const button =
            document.getElementById(
                "woody-ai-accordion-toggle"
            );

        const reference =
            document.getElementById(
                "unifiedSettingsToggle"
            );

        if (!button) {
            return;
        }

        /*
         * Brug præcis samme CSS-klasser som den
         * eksisterende Settings fold-knap.
         */
        if (reference) {
            button.className =
                reference.className;
        }

        if (
            button.dataset.initialized
            === "1"
        ) {
            return;
        }

        button.dataset.initialized = "1";

        button.addEventListener(
            "click",
            function (event) {

                event.stopPropagation();

                const content =
                    document.getElementById(
                        "woody-ai-accordion-content"
                    );

                if (!content) {
                    return;
                }

                setWoodyAiCollapsed(
                    !content.hidden
                );
            }
        );

        let collapsed = true;

        try {
            const stored =
                localStorage.getItem(
                    "woody-ai-card"
                );

            if (stored === "expanded") {
                collapsed = false;
            }

            if (stored === "collapsed") {
                collapsed = true;
            }

        } catch (_) {}

        setWoodyAiCollapsed(
            collapsed
        );
    }


    if (
        document.readyState === "loading"
    ) {
        document.addEventListener(
            "DOMContentLoaded",
            initWoodyAiAccordion
        );
    } else {
        initWoodyAiAccordion();
    }

})();


// ============================================================
// HEAT DEMAND SETTINGS
// ============================================================

let heatDemandAnalysisData = null;
let heatDemandProfileChart = null;
let heatDemandLoaded = false;


function setHeatDemandSettingsCollapsed(collapsed) {

    const content = document.getElementById(
        "heatDemandSettingsContent"
    );

    const toggle = document.getElementById(
        "heatDemandSettingsToggle"
    );

    if (!content || !toggle) {
        return;
    }

    content.classList.toggle(
        "collapsed",
        collapsed
    );

    toggle.textContent =
        collapsed ? "▶" : "▼";

    toggle.setAttribute(
        "aria-expanded",
        collapsed ? "false" : "true"
    );

    try {
        localStorage.setItem(
            "woodyHeatDemandSettings",
            collapsed
                ? "collapsed"
                : "expanded"
        );
    } catch (error) {
        // localStorage is optional.
    }
}


function toggleHeatDemandSettings() {

    const content = document.getElementById(
        "heatDemandSettingsContent"
    );

    if (!content) {
        return;
    }

    const isCollapsed =
        content.classList.contains(
            "collapsed"
        );

    setHeatDemandSettingsCollapsed(
        !isCollapsed
    );

    if (isCollapsed) {

        loadHeatDemandAnalysis();

        window.setTimeout(
            () => {
                if (heatDemandProfileChart) {
                    heatDemandProfileChart.resize();
                }
            },
            100
        );
    }
}


function initHeatDemandSettings() {

    const content = document.getElementById(
        "heatDemandSettingsContent"
    );

    if (!content) {
        return;
    }

    let collapsed = true;

    try {

        const stored = localStorage.getItem(
            "woodyHeatDemandSettings"
        );

        if (stored === "expanded") {
            collapsed = false;
        }

    } catch (error) {
        // Ignore localStorage errors.
    }

    setHeatDemandSettingsCollapsed(
        collapsed
    );

    if (!collapsed) {
        loadHeatDemandAnalysis();
    }
}


async function loadHeatDemandAnalysis() {

    const periodElement =
        document.getElementById(
            "heatDemandPeriod"
        );

    const days = periodElement
        ? Number(periodElement.value || 30)
        : 30;

    const info =
        document.getElementById(
            "heatDemandDataInfo"
        );

    if (info) {
        info.textContent =
            "Loading heat demand...";
    }

    try {

        const response = await fetch(
            `/api/v1/heat-demand/analysis?days=${days}`,
            {
                cache: "no-store"
            }
        );

        if (!response.ok) {
            throw new Error(
                `HTTP ${response.status}`
            );
        }

        heatDemandAnalysisData =
            await response.json();

        heatDemandLoaded = true;

        updateHeatDemandValues();
        renderHeatDemandChart();

    } catch (error) {

        console.error(
            "Heat demand analysis error:",
            error
        );

        if (info) {
            info.textContent =
                "Unable to load heat demand data.";
        }
    }
}


function updateHeatDemandValues() {

    const data = heatDemandAnalysisData;

    if (!data) {
        return;
    }

    const current = data.current || {};
    const summary = data.summary || {};
    const morning = data.morning || {};
    const period = data.period || {};


    const stateElement =
        document.getElementById(
            "heatDemandCurrentState"
        );

    if (stateElement) {

        stateElement.classList.remove(
            "heat-demand-status-on",
            "heat-demand-status-off"
        );

        if (current.active === true) {

            stateElement.textContent =
                "HEAT DEMAND";

            stateElement.classList.add(
                "heat-demand-status-on"
            );

        } else if (
            current.active === false
        ) {

            stateElement.textContent =
                "NO HEAT DEMAND";

            stateElement.classList.add(
                "heat-demand-status-off"
            );

        } else {

            stateElement.textContent =
                "UNKNOWN";

            stateElement.classList.add(
                "heat-demand-status-off"
            );
        }
    }


    const tempElement =
        document.getElementById(
            "heatDemandCurrentTemp"
        );

    if (tempElement) {

        tempElement.textContent =
            current.temperature != null
                ? `${Number(
                    current.temperature
                ).toFixed(1)} °C`
                : "--";
    }


    const countElement =
        document.getElementById(
            "heatDemandCurrentCount"
        );

    if (countElement) {

        countElement.textContent =
            current.calling_count != null
                ? String(
                    current.calling_count
                )
                : "--";
    }


    const sampleElement =
        document.getElementById(
            "heatDemandSampleCount"
        );

    if (sampleElement) {

        sampleElement.textContent =
            period.sample_count != null
                ? String(
                    period.sample_count
                )
                : "--";
    }


    const zonesElement =
        document.getElementById(
            "heatDemandCallingZones"
        );

    if (zonesElement) {

        const zones = Array.isArray(
            current.calling_thermostats
        )
            ? current.calling_thermostats
            : [];

        zonesElement.textContent =
            zones.length
                ? `Active zones: ${zones.join(", ")}`
                : "Active zones: None";
    }


    const percentElement =
        document.getElementById(
            "heatDemandPercent"
        );

    if (percentElement) {

        percentElement.textContent =
            summary.demand_percent != null
                ? `${Number(
                    summary.demand_percent
                ).toFixed(1)} %`
                : "--";
    }


    const hoursElement =
        document.getElementById(
            "heatDemandHours"
        );

    if (hoursElement) {

        const demandHours =
            Number(
                summary.demand_hours || 0
            );

        if (demandHours < 1) {

            hoursElement.textContent =
                `${(
                    demandHours * 60
                ).toFixed(0)} min`;

        } else {

            hoursElement.textContent =
                `${demandHours.toFixed(1)} t`;
        }
    }


    const firstCallElement =
        document.getElementById(
            "heatDemandFirstCall"
        );

    if (firstCallElement) {

        firstCallElement.textContent =
            morning.typical_first_call ||
            "--";
    }


    const recommendedElement =
        document.getElementById(
            "heatDemandRecommendedStart"
        );

    if (recommendedElement) {

        recommendedElement.textContent =
            morning.recommended_start ||
            "--";
    }


    const info =
        document.getElementById(
            "heatDemandDataInfo"
        );

    if (info) {

        const samples =
            Number(
                period.sample_count || 0
            );

        const availableHours =
            Number(
                summary.available_hours || 0
            );

        const morningDays =
            Number(
                morning.days_with_morning_calls
                || 0
            );

        if (
            !data.available ||
            samples === 0
        ) {

            info.textContent =
                "No heat demand data has been recorded yet.";

        } else if (
            availableHours < 24
        ) {

            info.textContent =
                "The data set is still limited. " +
                "Let Woody Monitor collect at least " +
                "24 hours of data before evaluating the profile.";

        } else if (
            morningDays < 3
        ) {

            info.textContent =
                "The heat demand profile is active. " +
                "At least 3 mornings with heat demand are " +
                "required before recommending a timer start.";

        } else {

            info.textContent =
                `Analysis based on ${samples} measurements ` +
                `and ${availableHours.toFixed(1)} hours of ` +
                "data coverage. The recommended timer start is " +
                "currently 30 minutes before the typical " +
                "first morning call.";
        }
    }
}


function renderHeatDemandChart() {

    const data = heatDemandAnalysisData;

    if (!data) {
        return;
    }

    const canvas =
        document.getElementById(
            "heatDemandProfileChart"
        );

    if (!canvas) {
        return;
    }

    const selector =
        document.getElementById(
            "heatDemandProfileType"
        );

    const type = selector
        ? selector.value
        : "all";

    let profile =
        data.hourly_profile || [];

    let label = "All days";

    if (type === "weekday") {

        profile =
            data.weekday_profile || [];

        label = "Weekdays";
    }

    if (type === "weekend") {

        profile =
            data.weekend_profile || [];

        label = "Weekend";
    }

    const labels = profile.map(
        item => item.label
    );

    const values = profile.map(
        item => Number(
            item.demand_percent || 0
        )
    );

    if (heatDemandProfileChart) {

        heatDemandProfileChart.destroy();
        heatDemandProfileChart = null;
    }

    heatDemandProfileChart =
        new Chart(
            canvas.getContext("2d"),
            {
                type: "bar",

                data: {
                    labels: labels,

                    datasets: [
                        {
                            label:
                                `${label} · heat demand %`,
                            data: values,
                            borderWidth: 1,
                            borderRadius: 4
                        }
                    ]
                },

                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    animation: false,

                    plugins: {

                        legend: {
                            display: true,
                            labels: {
                                color: "#aeb8c4"
                            }
                        },

                        tooltip: {

                            callbacks: {

                                label: function(
                                    context
                                ) {

                                    const item =
                                        profile[
                                            context
                                                .dataIndex
                                        ];

                                    return [
                                        `Heat demand: ${
                                            Number(
                                                item
                                                    .demand_percent
                                                || 0
                                            ).toFixed(1)
                                        } %`,

                                        `Time: ${
                                            Number(
                                                item
                                                    .demand_minutes
                                                || 0
                                            ).toFixed(1)
                                        } min`,

                                        `Data coverage: ${
                                            Number(
                                                item
                                                    .available_minutes
                                                || 0
                                            ).toFixed(1)
                                        } min`
                                    ];
                                }
                            }
                        }
                    },

                    scales: {

                        x: {

                            ticks: {
                                color: "#8e9aa8",
                                maxRotation: 0,
                                autoSkip: true,
                                maxTicksLimit: 12
                            },

                            grid: {
                                display: false
                            }
                        },

                        y: {
                            beginAtZero: true,
                            min: 0,
                            max: 100,

                            title: {
                                display: true,
                                text:
                                    "Heat demand %",
                                color: "#8e9aa8"
                            },

                            ticks: {
                                color: "#8e9aa8",

                                callback:
                                    value =>
                                        `${value} %`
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
}


// Start after DOM is ready.

if (
    document.readyState ===
    "loading"
) {

    document.addEventListener(
        "DOMContentLoaded",
        initHeatDemandSettings
    );

} else {

    initHeatDemandSettings();
}


