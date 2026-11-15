

(function () {

    /* ========================================================
       Add descriptive labels to the three burner fields.
       ======================================================== */

    function moveBurnerDesignToSystem() {

        const design =
            document.getElementById(
                "burnerCardDesignSetting"
            );

        if (!design)
            return;


        /*
         * Prefer the actual System grid because that is the
         * structure currently used by Woody Monitor.
         */

        const systemGrid =
            document.querySelector(
                "#page-settings .woody-system-grid"
            );


        if (systemGrid) {

            if (
                design.parentElement !==
                systemGrid
            ) {

                systemGrid.appendChild(
                    design
                );
            }


            design.classList.add(
                "woody-system-burner-design"
            );

            return;
        }


        /*
         * Fallback:
         * find a settings card containing the System heading.
         */

        const settings =
            document.getElementById(
                "page-settings"
            );

        if (!settings)
            return;


        const candidates =
            settings.querySelectorAll(
                ".card"
            );


        for (const card of candidates) {

            const heading =
                card.querySelector(
                    "h2,h3,.card-title"
                );

            if (
                heading &&
                heading.textContent
                    .trim()
                    .toLowerCase()
                    === "system"
            ) {

                card.appendChild(
                    design
                );

                design.classList.add(
                    "woody-system-burner-design"
                );

                return;
            }
        }
    }


    function initialise() {


        moveBurnerDesignToSystem();


        /*
         * Settings may be dynamically updated later.
         * Running again is harmless because appendChild()
         * only moves the existing element.
         */

        setTimeout(
            moveBurnerDesignToSystem,
            500
        );

        setTimeout(
            moveBurnerDesignToSystem,
            1500
        );
    }


    if (
        document.readyState === "loading"
    ) {

        document.addEventListener(
            "DOMContentLoaded",
            initialise
        );

    } else {

        initialise();
    }

})();

