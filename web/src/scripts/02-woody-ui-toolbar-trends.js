

/* ============================================================
   GRAPH TOOLBAR LAYOUT
   ============================================================ */

function woodyMoveDateRangeIntoToolbar(card, toolbarLeft) {

    if (!card || !toolbarLeft)
        return;

    const dateInput =
        card.querySelector('input[type="datetime-local"]');

    if (!dateInput)
        return;

    const dateGroup =
        dateInput.closest(".button-group");

    if (!dateGroup)
        return;

    dateGroup.classList.add(
        "woody-inline-date-range"
    );

    toolbarLeft.appendChild(dateGroup);

    const oldToolbar =
        dateGroup.closest(".toolbar");

    /*
     * The group has now been moved, so find empty toolbars
     * left behind and hide them.
     */
    card.querySelectorAll(".toolbar")
        .forEach(toolbar => {

            if (
                !toolbar.children.length ||
                !toolbar.textContent.trim()
            ) {
                toolbar.style.display = "none";
            }
        });
}


function woodyArrangeHistoryControls() {

    const canvas =
        document.getElementById(
            "dashboardHistoryChart"
        );

    if (!canvas)
        return;

    const card =
        canvas.closest(".card");

    if (!card)
        return;

    const toolbar =
        card.querySelector(".chart-toolbar");

    const left =
        toolbar
            ? toolbar.querySelector(
                ".chart-toolbar-left"
            )
            : null;

    if (!left)
        return;


    /* Time buttons -> Auto update -> Date range */

    const auto =
        document.getElementById(
            "historyAutoUpdateButton"
        );

    if (auto) {
        left.appendChild(auto);
    }

    woodyMoveDateRangeIntoToolbar(
        card,
        left
    );


    /*
     * Move All / None below the graph,
     * immediately before parameter selection.
     */

    const allButton =
        card.querySelector(
            '[onclick*="selectAllParameters"]'
        );

    if (allButton) {

        const parameterToolbar =
            allButton.closest(".toolbar");

        const chart =
            card.querySelector(
                ".dashboard-history-chart"
            );

        if (
            parameterToolbar &&
            chart
        ) {
            parameterToolbar.classList.add(
                "woody-parameter-controls"
            );

            chart.insertAdjacentElement(
                "afterend",
                parameterToolbar
            );
        }
    }
}


function woodyArrangeConsumptionControls() {

    const auto =
        document.getElementById(
            "pelletAutoUpdateButton"
        );

    if (!auto)
        return;

    const card =
        auto.closest(".card");

    if (!card)
        return;

    const toolbar =
        card.querySelector(".chart-toolbar");

    const left =
        toolbar
            ? toolbar.querySelector(
                ".chart-toolbar-left"
            )
            : null;

    if (!left)
        return;


    /* Time buttons -> Auto update -> Date range */

    left.appendChild(auto);

    woodyMoveDateRangeIntoToolbar(
        card,
        left
    );
}


function woodyCreateMobileRangeRow(
    toolbarLeft
) {

    if (!toolbarLeft)
        return;

    if (
        toolbarLeft.querySelector(
            ".woody-mobile-range-row"
        )
    ) {
        return;
    }

    const dateRange =
        toolbarLeft.querySelector(
            ".woody-inline-date-range"
        );

    const rangeRow =
        document.createElement("div");

    rangeRow.className =
        "woody-mobile-range-row";


    /*
     * Everything before Date range consists of
     * time-window buttons + Auto update.
     */
    const children =
        [...toolbarLeft.children];

    children.forEach(child => {

        if (child === dateRange)
            return;

        rangeRow.appendChild(child);
    });


    if (dateRange) {

        toolbarLeft.insertBefore(
            rangeRow,
            dateRange
        );

    } else {

        toolbarLeft.appendChild(
            rangeRow
        );
    }
}


function woodyArrangeGraphControls() {

    woodyArrangeHistoryControls();
    woodyArrangeConsumptionControls();

    const historyCanvas =
        document.getElementById(
            "dashboardHistoryChart"
        );

    if (historyCanvas) {

        const card =
            historyCanvas.closest(".card");

        const left =
            card?.querySelector(
                ".chart-toolbar-left"
            );

        woodyCreateMobileRangeRow(left);
    }


    const pelletAuto =
        document.getElementById(
            "pelletAutoUpdateButton"
        );

    if (pelletAuto) {

        const card =
            pelletAuto.closest(".card");

        const left =
            card?.querySelector(
                ".chart-toolbar-left"
            );

        woodyCreateMobileRangeRow(left);
    }
}



/* ============================================================
   BURNER TREND INDICATORS
   ============================================================ */

const woodyBurnerTrendValues = new Map();

const WOODY_BURNER_TREND_WINDOW_MS =
    5 * 60 * 1000;

const WOODY_BURNER_TREND_MAX_AGE_MS =
    6 * 60 * 1000;


const woodyBurnerTrendIds = [
    "statusBoilerTemp",
    "statusHotWater",
    "statusPower",
    "statusPowerKw",
    "statusReturnTemp"
];


/*
 * Outdoor temperature intentionally excluded.
 */


function woodyNumericText(element) {

    if (!element)
        return null;

    const value =
        Number(
            String(element.textContent)
                .replace(",", ".")
                .trim()
        );

    return Number.isFinite(value)
        ? value
        : null;
}


function woodyEnsureTrendElement(valueElement) {

    if (!valueElement)
        return null;

    const trendId =
        valueElement.id + "Trend";

    let trend =
        document.getElementById(trendId);

    if (trend)
        return trend;

    trend =
        document.createElement("span");

    trend.id = trendId;
    trend.className =
        "burner-trend burner-trend-stable";

    trend.textContent = "→";
    trend.title = "Waiting for 5 minute trend";

    const valueContainer =
        valueElement.closest(
            ".burner-metric-value"
        );

    if (valueContainer) {

        /*
         * Append after value + unit:
         * 62 °C ↑
         * 4.2 kW ↓
         * 35 % →
         */
        valueContainer.appendChild(trend);

    } else {

        valueElement.insertAdjacentElement(
            "afterend",
            trend
        );
    }

    return trend;
}


function woodySetTrend(
    valueElement,
    currentValue
) {

    if (
        !valueElement ||
        currentValue === null
    ) {
        return;
    }

    const trend =
        woodyEnsureTrendElement(
            valueElement
        );

    if (!trend)
        return;

    const now =
        Date.now();

    let samples =
        woodyBurnerTrendValues.get(
            valueElement.id
        );

    if (!Array.isArray(samples))
        samples = [];


    /*
     * Store current sample.
     */
    samples.push({
        time: now,
        value: currentValue
    });


    /*
     * Keep only a small rolling history.
     */
    const oldestAllowed =
        now -
        WOODY_BURNER_TREND_MAX_AGE_MS;

    samples =
        samples.filter(
            sample =>
                sample.time >=
                oldestAllowed
        );


    /*
     * Find the newest sample which is at least
     * five minutes old.
     */
    const referenceTime =
        now -
        WOODY_BURNER_TREND_WINDOW_MS;

    let reference = null;

    for (const sample of samples) {

        if (
            sample.time <=
            referenceTime
        ) {
            reference = sample;
        } else {
            break;
        }
    }


    woodyBurnerTrendValues.set(
        valueElement.id,
        samples
    );


    /*
     * Until five minutes of samples are available,
     * do not show a misleading short-term trend.
     */
    if (!reference) {

        trend.textContent = "→";

        trend.className =
            "burner-trend burner-trend-stable";

        trend.title =
            "Waiting for 5 minute trend";

        return;
    }


    const difference =
        currentValue -
        reference.value;

    /*
     * Ignore tiny floating point changes.
     */
    const epsilon = 0.001;


    if (difference > epsilon) {

        trend.textContent = "↑";

        trend.className =
            "burner-trend burner-trend-up";

        trend.title =
            "Increasing over 5 minutes";

    } else if (
        difference < -epsilon
    ) {

        trend.textContent = "↓";

        trend.className =
            "burner-trend burner-trend-down";

        trend.title =
            "Decreasing over 5 minutes";

    } else {

        trend.textContent = "→";

        trend.className =
            "burner-trend burner-trend-stable";

        trend.title =
            "Stable over 5 minutes";
    }
}


function woodyWatchBurnerTrend(id) {

    const element =
        document.getElementById(id);

    if (!element)
        return;

    woodyEnsureTrendElement(element);

    /*
     * Store initial displayed value.
     */
    const initial =
        woodyNumericText(element);

    if (initial !== null) {

        woodyBurnerTrendValues.set(
            id,
            [
                {
                    time: Date.now(),
                    value: initial
                }
            ]
        );
    }


    /*
     * Watch actual live-value changes.
     * This means we do not modify loadLive() at all.
     */

    const observer =
        new MutationObserver(() => {

            const current =
                woodyNumericText(element);

            woodySetTrend(
                element,
                current
            );
        });

    observer.observe(
        element,
        {
            childList:true,
            characterData:true,
            subtree:true
        }
    );
}


function woodyInitBurnerTrends() {

    woodyBurnerTrendIds
        .forEach(
            woodyWatchBurnerTrend
        );
}



/* ============================================================
   INITIALIZE
   ============================================================ */

function woodyInitUIEnhancements() {

    woodyArrangeGraphControls();
    woodyInitBurnerTrends();
}


if (
    document.readyState === "loading"
) {

    document.addEventListener(
        "DOMContentLoaded",
        woodyInitUIEnhancements,
        { once:true }
    );

} else {

    woodyInitUIEnhancements();
}

