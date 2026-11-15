

(function () {

    const STORAGE_KEY =
        "woodyBurnerCardDesign";


    /*
     * Apply the design locally without saving.
     *
     * We use the existing setBurnerCardDesign()
     * function but temporarily prevent its API
     * wrapper below from being involved.
     */
    function applyStoredBurnerDesign(
        design
    ) {

        if (
            design !== "classic" &&
            design !== "visual"
        ) {
            design = "classic";
        }

        try {
            localStorage.setItem(
                STORAGE_KEY,
                design
            );
        } catch (error) {
            console.warn(
                "Could not update local UI setting",
                error
            );
        }


        const classic =
            document.getElementById(
                "burnerClassicBody"
            );

        const visual =
            document.getElementById(
                "burnerVisualBody"
            );

        const classicButton =
            document.getElementById(
                "burnerDesignClassic"
            );

        const visualButton =
            document.getElementById(
                "burnerDesignVisual"
            );


        if (classic) {
            classic.style.display =
                design === "classic"
                    ? ""
                    : "none";
        }

        if (visual) {
            visual.style.display =
                design === "visual"
                    ? ""
                    : "none";
        }


        if (classicButton) {

            classicButton.classList.toggle(
                "active",
                design === "classic"
            );
        }


        if (visualButton) {

            visualButton.classList.toggle(
                "active",
                design === "visual"
            );
        }
    }


    /*
     * Replace the existing click handler function.
     *
     * Clicking Classic/Visual now:
     *  1. changes immediately
     *  2. stores local fallback
     *  3. stores setting on Raspberry Pi
     */
    window.setBurnerCardDesign =
        async function (design) {

            if (
                design !== "classic" &&
                design !== "visual"
            ) {
                design = "classic";
            }


            applyStoredBurnerDesign(
                design
            );


            try {

                const response =
                    await fetch(
                        "/api/v1/settings/ui" +
                        "?burner_card_design=" +
                        encodeURIComponent(
                            design
                        ),
                        {
                            method:"POST"
                        }
                    );


                if (!response.ok) {
                    throw new Error(
                        "HTTP " +
                        response.status
                    );
                }


                const data =
                    await response.json();


                if (
                    data &&
                    (
                        data.burner_card_design
                            === "classic" ||
                        data.burner_card_design
                            === "visual"
                    )
                ) {

                    applyStoredBurnerDesign(
                        data.burner_card_design
                    );
                }

            } catch (error) {

                /*
                 * LocalStorage remains a fallback,
                 * so the UI still works if the
                 * settings API is temporarily
                 * unavailable.
                 */
                console.warn(
                    "Could not save burner card design",
                    error
                );
            }
        };


    /*
     * Raspberry Pi setting is authoritative
     * after page load.
     */
    async function loadPersistentBurnerDesign() {

        try {

            const response =
                await fetch(
                    "/api/v1/settings/ui",
                    {
                        cache:"no-store"
                    }
                );


            if (!response.ok) {
                throw new Error(
                    "HTTP " +
                    response.status
                );
            }


            const data =
                await response.json();


            if (
                data &&
                (
                    data.burner_card_design
                        === "classic" ||
                    data.burner_card_design
                        === "visual"
                )
            ) {

                applyStoredBurnerDesign(
                    data.burner_card_design
                );

                return;
            }

        } catch (error) {

            console.warn(
                "Could not load persistent burner design",
                error
            );
        }


        /*
         * API unavailable -> retain browser
         * preference as fallback.
         */
        try {

            const fallback =
                localStorage.getItem(
                    STORAGE_KEY
                );

            if (
                fallback === "classic" ||
                fallback === "visual"
            ) {

                applyStoredBurnerDesign(
                    fallback
                );
            }

        } catch (error) {
            console.warn(
                "Could not load local burner design",
                error
            );
        }
    }


    if (
        document.readyState === "loading"
    ) {

        document.addEventListener(
            "DOMContentLoaded",
            loadPersistentBurnerDesign
        );

    } else {

        loadPersistentBurnerDesign();
    }

})();

