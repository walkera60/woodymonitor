function toggleMobileMenu() {
    const nav = document.getElementById("topNav");
    if (nav) {
        nav.classList.toggle("mobile-open");
    }
}

function closeMobileMenu() {
    const nav = document.getElementById("topNav");
    if (nav) {
        nav.classList.remove("mobile-open");
    }
}

function showPage(page) {

    closeMobileMenu();

    document.querySelectorAll(".page")
        .forEach(section => section.classList.remove("active"));

    const target = document.getElementById("page-"+page);

    if (target) target.classList.add("active");

    document.querySelectorAll(".nav-btn")
        .forEach(btn =>
            btn.classList.toggle("active",btn.dataset.page === page)
        );

    window.scrollTo({top:0,behavior:"smooth"});

    if (page === "dashboard") {
        setTimeout(() => {
            if (!initialHistoryStarted) startHistoryOnce();
            else updateHistoryChart();
            updateSiloForecast();
        }, 50);
    }

    if (page === "settings") startSettingsReads();

    if (page === "consumption")
        setTimeout(updatePelletChart,50);

    if (page === "log")
        setTimeout(loadActivityLog,50);
}


/* ============================================================
   WOODY MOBILE SWIPE NAVIGATION V3
   ============================================================ */

/*
 * Allow normal vertical scrolling but reserve horizontal
 * touch gestures for Woody page navigation.
 */
(function installWoodySwipeStyles() {

    if (document.getElementById("woodySwipeStyles"))
        return;

    const style = document.createElement("style");

    style.id = "woodySwipeStyles";

    style.textContent = `
        @media (max-width: 1000px), (pointer: coarse) {
            html,
            body,
            .page {
                touch-action: pan-y !important;
            }
        }
    `;

    document.head.appendChild(style);

})();


const woodySwipePages = [
    "dashboard",
    "consumption",
    "log",
    "settings"
];

let woodySwipeX = null;
let woodySwipeY = null;
let woodySwipeTime = null;
let woodySwipeActive = false;
let woodySwipeHandled = false;


/* ------------------------------------------------------------
   Find current Woody page
   ------------------------------------------------------------ */

function woodyCurrentSwipePage() {

    const page =
        document.querySelector(".page.active");

    if (
        !page ||
        !page.id ||
        !page.id.startsWith("page-")
    ) {
        return null;
    }

    return page.id.substring(5);
}


/* ------------------------------------------------------------
   Do not swipe while operating controls
   ------------------------------------------------------------ */

function woodySwipeBlocked(target) {

    if (!target || !target.closest)
        return false;

    return Boolean(
        target.closest(
            [
                "input",
                "textarea",
                "select",
                "button",
                "a",
                "[contenteditable='true']",
                ".pellet-overview-navigation",
                "canvas",
                ".chart-container",
                ".pellet-chart-container"
            ].join(",")
        )
    );
}


/* ------------------------------------------------------------
   Change page
   ------------------------------------------------------------ */

function woodySwipeGo(direction) {

    if (woodySwipeHandled)
        return;

    const current =
        woodyCurrentSwipePage();

    const index =
        woodySwipePages.indexOf(current);

    if (index === -1)
        return;

    const newIndex =
        index + direction;

    if (
        newIndex < 0 ||
        newIndex >= woodySwipePages.length
    ) {
        return;
    }

    woodySwipeHandled = true;

    console.log(
        "[WOODY SWIPE]",
        current,
        "=>",
        woodySwipePages[newIndex]
    );

    showPage(
        woodySwipePages[newIndex]
    );
}


/* ------------------------------------------------------------
   Evaluate gesture
   ------------------------------------------------------------ */

function woodyEvaluateSwipe(endX, endY) {

    if (
        !woodySwipeActive ||
        woodySwipeX === null ||
        woodySwipeY === null
    ) {
        return;
    }

    const dx =
        endX - woodySwipeX;

    const dy =
        endY - woodySwipeY;

    const elapsed =
        Date.now() - woodySwipeTime;

    /*
     * Horizontal threshold:
     * 35 px makes this responsive without making
     * ordinary taps trigger navigation.
     */
    if (Math.abs(dx) < 35)
        return;

    /*
     * Must primarily be horizontal.
     */
    if (Math.abs(dx) <= Math.abs(dy))
        return;

    /*
     * Ignore very slow movements.
     */
    if (elapsed > 2000)
        return;

    if (dx < 0) {

        /* swipe LEFT = next page */
        woodySwipeGo(1);

    } else {

        /* swipe RIGHT = previous page */
        woodySwipeGo(-1);

    }
}


/* ============================================================
   POINTER EVENTS
   ============================================================ */

document.addEventListener(
    "pointerdown",
    event => {

        if (
            event.pointerType &&
            event.pointerType !== "touch"
        ) {
            return;
        }

        if (woodySwipeBlocked(event.target))
            return;

        woodySwipeX =
            event.clientX;

        woodySwipeY =
            event.clientY;

        woodySwipeTime =
            Date.now();

        woodySwipeActive =
            true;

        woodySwipeHandled =
            false;
    },
    {
        passive: true
    }
);


document.addEventListener(
    "pointerup",
    event => {

        if (!woodySwipeActive)
            return;

        woodyEvaluateSwipe(
            event.clientX,
            event.clientY
        );

        woodySwipeActive =
            false;
    },
    {
        passive: true
    }
);


document.addEventListener(
    "pointercancel",
    () => {

        woodySwipeActive =
            false;
    },
    {
        passive: true
    }
);


/* ============================================================
   TOUCH FALLBACK
   ============================================================ */

document.addEventListener(
    "touchstart",
    event => {

        if (
            event.touches.length !== 1 ||
            woodySwipeBlocked(event.target)
        ) {
            return;
        }

        const touch =
            event.touches[0];

        woodySwipeX =
            touch.clientX;

        woodySwipeY =
            touch.clientY;

        woodySwipeTime =
            Date.now();

        woodySwipeActive =
            true;

        woodySwipeHandled =
            false;
    },
    {
        passive: true
    }
);


document.addEventListener(
    "touchend",
    event => {

        if (
            !woodySwipeActive ||
            event.changedTouches.length !== 1
        ) {
            return;
        }

        const touch =
            event.changedTouches[0];

        woodyEvaluateSwipe(
            touch.clientX,
            touch.clientY
        );

        woodySwipeActive =
            false;
    },
    {
        passive: true
    }
);


console.log(
    "[WOODY SWIPE V3] loaded",
    woodySwipePages
);


/* ============================================================
   SILO FORECAST
   ============================================================ */

const woodySiloPageLoadTime =
    performance.now();

console.log(
    "[SILO TIMING] page script ready",
    "0 ms"
);

let siloForecastChart = null;
let siloForecastBusy = false;

/*
 * Old versions stored the refill date in browser localStorage.
 * That could make a temporary manual magazine-content test look
 * like a real refill. History is authoritative now.
 */
localStorage.removeItem(
    "woodySiloForecastAnchorTimestamp"
);

localStorage.removeItem(
    "woodySiloForecastAnchorKg"
);

