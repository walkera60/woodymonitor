

(function () {

    // V2 stored computed pixel coordinates without an image size.
    // Keep those records untouched; V3 stores image-relative percentages.
    const STORAGE_PREFIX =
        "woodyVisualPositionsV3";
    const LEGACY_STORAGE_PREFIX =
        "woodyVisualPositionsV2";


    const selectors = [
        ".plant-radiator",
        ".plant-hotwater",
        ".plant-return",
        ".plant-flow",
        ".plant-boiler-temp",
        ".plant-power",
        ".plant-power-kw",
        ".plant-flue",
        ".plant-chute",
        ".plant-light",
        ".plant-silo-kg",
        ".plant-silo-percent"
    ];


    let editing = false;

    let dragElement = null;

    let stage = null;

    let snapshot = null;


    function profileName() {

        return window.matchMedia(
            "(max-width:700px)"
        ).matches
            ? "mobile"
            : "desktop";
    }


    function storageKey() {

        return (
            STORAGE_PREFIX +
            ":" +
            profileName()
        );
    }


    function elements() {

        const root =
            document.getElementById(
                "burnerVisualBody"
            );

        if (!root)
            return [];


        return selectors
            .map(function (selector) {

                return {
                    selector: selector,
                    element:
                        root.querySelector(
                            selector
                        )
                };

            })
            .filter(function (item) {

                return !!item.element;

            });
    }


    function readCurrentPositions() {
        const result = {};
        const imageStage = document.querySelector(
            "#burnerVisualBody .burner-plant-stage"
        );
        const bounds = imageStage && imageStage.getBoundingClientRect();
        if (!bounds || !bounds.width || !bounds.height)
            return null;

        elements().forEach(function (item) {
            const style = getComputedStyle(item.element);
            const left = parseFloat(style.left);
            const top = parseFloat(style.top);
            if (!Number.isFinite(left) || !Number.isFinite(top))
                return;
            result[item.selector] = {
                left: (left / bounds.width * 100).toFixed(4) + "%",
                top: (top / bounds.height * 100).toFixed(4) + "%"
            };
        });
        return result;
    }


    function applyPositions(data) {

        if (!data)
            return;


        elements().forEach(
            function (item) {

                const pos =
                    data[item.selector];

                // Legacy pixel offsets cannot be scaled without their source size.
                if (!pos ||
                    !/^-?\d+(?:\.\d+)?%$/.test(pos.left) ||
                    !/^-?\d+(?:\.\d+)?%$/.test(pos.top))
                    return;


                if (pos.left)
                    item.element.style.setProperty(
                        "left",
                        pos.left,
                        "important"
                    );


                if (pos.top)
                    item.element.style.setProperty(
                        "top",
                        pos.top,
                        "important"
                    );
            }
        );
    }


    function loadPositions() {

        try {

            const raw =
                localStorage.getItem(storageKey()) ||
                localStorage.getItem(
                    LEGACY_STORAGE_PREFIX + ":" + profileName()
                );

            if (!raw)
                return;


            applyPositions(
                JSON.parse(raw)
            );

        } catch (error) {

            console.warn(
                "Could not load visual positions",
                error
            );
        }
    }


    function savePositions() {

        const data =
            readCurrentPositions();
        if (!data)
            return;


        localStorage.setItem(
            storageKey(),
            JSON.stringify(data)
        );
    }


    function clearInlinePositions() {

        elements().forEach(
            function (item) {

                item.element.style
                    .removeProperty(
                        "left"
                    );

                item.element.style
                    .removeProperty(
                        "top"
                    );

            });
    }


    function makeToolbar() {

        if (
            document.getElementById(
                "woodyPositionEditorToolbar"
            )
        )
            return;


        const visual =
            document.getElementById(
                "burnerVisualBody"
            );

        if (!visual)
            return;


        const toolbar =
            document.createElement(
                "div"
            );


        toolbar.id =
            "woodyPositionEditorToolbar";


        toolbar.innerHTML = `
            <div class="woody-position-editor-info">
                Move values with mouse or touch · ${profileName()}
            </div>

            <div class="woody-position-editor-actions">

                <button
                    class="btn"
                    type="button"
                    onclick="resetVisualPositions()">
                    Reset
                </button>

                <button
                    class="btn"
                    type="button"
                    onclick="cancelVisualPositionEditor()">
                    Cancel
                </button>

                <button
                    class="btn"
                    type="button"
                    onclick="saveVisualPositionEditor()">
                    Save
                </button>

            </div>
        `;


        visual.parentNode.insertBefore(
            toolbar,
            visual
        );
    }


    function updateSettingsButton() {

        const button =
            document.getElementById(
                "visualPositionEditorButton"
            );

        if (!button)
            return;


        button.textContent =
            editing
                ? "Editing"
                : "Edit";


        button.classList.toggle(
            "active",
            editing
        );
    }


    function beginDrag(event) {

        if (!editing)
            return;


        const el =
            event.currentTarget;


        stage =
            document.querySelector(
                "#burnerVisualBody .burner-plant-stage"
            );


        if (!stage)
            return;


        dragElement = el;


        elements().forEach(
            function (item) {

                item.element.classList
                    .remove(
                        "woody-position-active"
                    );
            }
        );


        el.classList.add(
            "woody-position-active"
        );


        if (el.setPointerCapture) {

            try {
                el.setPointerCapture(
                    event.pointerId
                );
            } catch (_) {}
        }


        event.preventDefault();
    }


    function moveDrag(event) {

        if (
            !editing ||
            !dragElement ||
            !stage
        )
            return;


        const rect =
            stage.getBoundingClientRect();


        if (
            rect.width <= 0 ||
            rect.height <= 0
        )
            return;


        let x =
            (
                (
                    event.clientX -
                    rect.left
                ) /
                rect.width
            ) * 100;


        let y =
            (
                (
                    event.clientY -
                    rect.top
                ) /
                rect.height
            ) * 100;


        x = Math.max(
            0,
            Math.min(100, x)
        );

        y = Math.max(
            0,
            Math.min(100, y)
        );


        dragElement.style.setProperty(
            "left",
            x.toFixed(2) + "%",
            "important"
        );


        dragElement.style.setProperty(
            "top",
            y.toFixed(2) + "%",
            "important"
        );


        event.preventDefault();
    }


    function endDrag(event) {

        if (!dragElement)
            return;


        if (
            dragElement.releasePointerCapture &&
            event &&
            event.pointerId !== undefined
        ) {

            try {
                dragElement
                    .releasePointerCapture(
                        event.pointerId
                    );
            } catch (_) {}
        }


        dragElement = null;
        stage = null;
    }


    function installDragEvents() {

        elements().forEach(
            function (item) {

                const el =
                    item.element;


                if (
                    el.dataset
                        .woodyPositionEditorReady ===
                    "1"
                )
                    return;


                el.dataset
                    .woodyPositionEditorReady =
                    "1";


                el.addEventListener(
                    "pointerdown",
                    beginDrag
                );


                el.addEventListener(
                    "pointermove",
                    moveDrag
                );


                el.addEventListener(
                    "pointerup",
                    endDrag
                );


                el.addEventListener(
                    "pointercancel",
                    endDrag
                );
            }
        );
    }


    function openDashboardForEditing() {

        /*
         * Use existing page navigation if available.
         * Otherwise scroll to Visual card.
         */

        const visual =
            document.getElementById(
                "burnerVisualBody"
            );


        if (visual) {

            /*
             * Force Visual visible during editing.
             * We do NOT change the saved Classic/Visual
             * preference.
             */

            visual.style.display = "";


            const classic =
                document.getElementById(
                    "burnerClassicBody"
                );

            if (classic)
                classic.style.display =
                    "none";
        }


        /*
         * Existing application uses page sections.
         * Click Dashboard navigation if found.
         */

        const dashboardCandidates = [
            '[data-page="dashboard"]',
            '[onclick*="dashboard"]',
            'a[href="#dashboard"]'
        ];


        for (
            const selector
            of dashboardCandidates
        ) {

            const nav =
                document.querySelector(
                    selector
                );

            if (
                nav &&
                typeof nav.click ===
                    "function"
            ) {

                nav.click();
                break;
            }
        }


        setTimeout(
            function () {

                const body =
                    document.getElementById(
                        "burnerVisualBody"
                    );

                if (body) {

                    body.scrollIntoView({
                        behavior:"smooth",
                        block:"center"
                    });
                }

            },
            150
        );
    }


    window.toggleVisualPositionEditor =
        function () {

            if (editing) {

                window
                    .saveVisualPositionEditor();

                return;
            }


            snapshot =
                readCurrentPositions();


            editing = true;


            document.body.classList.add(
                "woody-position-editing"
            );


            makeToolbar();

            installDragEvents();

            updateSettingsButton();

            openDashboardForEditing();
        };


    window.saveVisualPositionEditor =
        function () {

            savePositions();

            editing = false;


            document.body.classList.remove(
                "woody-position-editing"
            );


            elements().forEach(
                function (item) {

                    item.element.classList
                        .remove(
                            "woody-position-active"
                        );
                }
            );


            snapshot = null;

            updateSettingsButton();
        };


    window.cancelVisualPositionEditor =
        function () {

            if (snapshot)
                applyPositions(
                    snapshot
                );


            editing = false;


            document.body.classList.remove(
                "woody-position-editing"
            );


            elements().forEach(
                function (item) {

                    item.element.classList
                        .remove(
                            "woody-position-active"
                        );
                }
            );


            snapshot = null;

            updateSettingsButton();
        };


    window.resetVisualPositions =
        function () {

            if (
                !confirm(
                    "Reset Visual data positions for " +
                    profileName() +
                    "?"
                )
            )
                return;


            localStorage.setItem(
                storageKey(),
                "{}"
            );


            clearInlinePositions();
        };


    function initialize() {

        makeToolbar();

        installDragEvents();

        loadPositions();

        updateSettingsButton();
    }


    if (
        document.readyState ===
        "loading"
    ) {

        document.addEventListener(
            "DOMContentLoaded",
            initialize
        );

    } else {

        initialize();
    }


    /*
     * Reapply when switching orientation /
     * desktop-mobile breakpoint.
     */

    let resizeTimer = null;


    window.addEventListener(
        "resize",
        function () {

            clearTimeout(
                resizeTimer
            );


            resizeTimer =
                setTimeout(
                    function () {

                        if (!editing) {

                            clearInlinePositions();

                            loadPositions();
                        }

                    },
                    200
                );
        }
    );

})();

