

(function () {

    function getDesign() {

        const visual =
            document.getElementById(
                "burnerVisualBody"
            );

        if (
            visual &&
            getComputedStyle(visual).display !== "none"
        ) {
            return "visual";
        }

        return "classic";
    }


    function updateControl(design) {

        if (
            design !== "classic" &&
            design !== "visual"
        ) {
            design = getDesign();
        }


        const toggle =
            document.getElementById(
                "burnerDesignToggle"
            );

        const classic =
            document.getElementById(
                "burnerDesignClassicLabel"
            );

        const visual =
            document.getElementById(
                "burnerDesignVisualLabel"
            );


        if (!toggle)
            return;


        const isVisual =
            design === "visual";


        toggle.classList.toggle(
            "visual",
            isVisual
        );


        toggle.setAttribute(
            "aria-checked",
            isVisual ? "true" : "false"
        );


        if (classic) {

            classic.classList.toggle(
                "active",
                !isVisual
            );
        }


        if (visual) {

            visual.classList.toggle(
                "active",
                isVisual
            );
        }
    }


    window.updateBurnerDesignControl =
        updateControl;


    window.toggleBurnerCardDesignFinal =
        function () {

            const current =
                getDesign();

            const next =
                current === "visual"
                    ? "classic"
                    : "visual";


            if (
                typeof window.setBurnerCardDesign
                !== "function"
            ) {

                console.error(
                    "setBurnerCardDesign() missing"
                );

                return;
            }


            /*
             * Existing function changes card immediately
             * and persists it via /api/v1/settings/ui.
             */

            window.setBurnerCardDesign(
                next
            );


            updateControl(
                next
            );
        };


    function initialise() {

        const visual =
            document.getElementById(
                "burnerVisualBody"
            );


        updateControl(
            getDesign()
        );


        /*
         * Watch the card because the existing persistent
         * loader changes its display after the API request.
         */

        if (
            visual &&
            window.MutationObserver
        ) {

            const observer =
                new MutationObserver(
                    function () {

                        updateControl(
                            getDesign()
                        );
                    }
                );


            observer.observe(
                visual,
                {
                    attributes:true,
                    attributeFilter:[
                        "style",
                        "class"
                    ]
                }
            );
        }


        /*
         * Extra synchronization after asynchronous
         * persistent settings load.
         */

        setTimeout(
            function () {

                updateControl(
                    getDesign()
                );

            },
            250
        );


        setTimeout(
            function () {

                updateControl(
                    getDesign()
                );

            },
            1000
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

