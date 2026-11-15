

(function () {

    let active = null;
    let stage = null;
    let pointerId = null;


    function isEditing() {

        return document.body.classList.contains(
            "woody-position-editing"
        );
    }


    function findReading(target) {

        if (
            !target ||
            typeof target.closest !== "function"
        )
            return null;


        return target.closest(
            "#burnerVisualBody .plant-reading"
        );
    }


    function moveToPointer(event) {

        if (
            !active ||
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
            1,
            Math.min(99, x)
        );


        y = Math.max(
            1,
            Math.min(99, y)
        );


        active.style.setProperty(
            "left",
            x.toFixed(2) + "%",
            "important"
        );


        active.style.setProperty(
            "top",
            y.toFixed(2) + "%",
            "important"
        );


        active.style.setProperty(
            "transform",
            "translate(-50%,-50%)",
            "important"
        );
    }


    function startDrag(event) {

        if (!isEditing())
            return;


        const reading =
            findReading(
                event.target
            );


        if (!reading)
            return;


        const visualStage =
            document.querySelector(
                "#burnerVisualBody .burner-plant-stage"
            );


        if (!visualStage)
            return;


        active = reading;
        stage = visualStage;
        pointerId = event.pointerId;


        document
            .querySelectorAll(
                "#burnerVisualBody .plant-reading"
            )
            .forEach(function (el) {

                el.classList.remove(
                    "woody-position-active"
                );

            });


        active.classList.add(
            "woody-position-active"
        );


        /*
         * Make every reading use the image stage as its
         * coordinate system.
         *
         * Some readings were originally inside boiler/silo
         * wrapper elements. Moving the actual DOM node to the
         * stage makes dragging identical for all values.
         */

        if (
            active.parentElement !== stage
        ) {

            const oldRect =
                active.getBoundingClientRect();


            const stageRect =
                stage.getBoundingClientRect();


            const oldX =
                (
                    (
                        oldRect.left +
                        oldRect.width / 2 -
                        stageRect.left
                    ) /
                    stageRect.width
                ) * 100;


            const oldY =
                (
                    (
                        oldRect.top +
                        oldRect.height / 2 -
                        stageRect.top
                    ) /
                    stageRect.height
                ) * 100;


            stage.appendChild(
                active
            );


            active.style.setProperty(
                "position",
                "absolute",
                "important"
            );


            active.style.setProperty(
                "left",
                oldX.toFixed(2) + "%",
                "important"
            );


            active.style.setProperty(
                "top",
                oldY.toFixed(2) + "%",
                "important"
            );


            active.style.setProperty(
                "transform",
                "translate(-50%,-50%)",
                "important"
            );
        }


        try {

            active.setPointerCapture(
                event.pointerId
            );

        } catch (_) {}


        /*
         * Do not jump to finger position on pointerdown.
         * It starts moving when the pointer actually moves.
         */

        event.preventDefault();
        event.stopPropagation();
    }


    function drag(event) {

        if (
            !isEditing() ||
            !active ||
            !stage
        )
            return;


        if (
            pointerId !== null &&
            event.pointerId !== pointerId
        )
            return;


        moveToPointer(
            event
        );


        event.preventDefault();
        event.stopPropagation();
    }


    function stopDrag(event) {

        if (!active)
            return;


        try {

            if (
                pointerId !== null &&
                active.hasPointerCapture &&
                active.hasPointerCapture(
                    pointerId
                )
            ) {

                active.releasePointerCapture(
                    pointerId
                );
            }

        } catch (_) {}


        active.classList.remove(
            "woody-position-active"
        );


        active = null;
        stage = null;
        pointerId = null;


        if (event) {

            event.preventDefault();
            event.stopPropagation();
        }
    }


    /*
     * Capture phase means this runs before the dashboard's
     * normal click/touch handlers.
     */

    document.addEventListener(
        "pointerdown",
        startDrag,
        true
    );


    document.addEventListener(
        "pointermove",
        drag,
        true
    );


    document.addEventListener(
        "pointerup",
        stopDrag,
        true
    );


    document.addEventListener(
        "pointercancel",
        stopDrag,
        true
    );

})();

