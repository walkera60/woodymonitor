

(function () {

    function copyText(sourceId, targetId) {

        const source =
            document.getElementById(sourceId);

        const target =
            document.getElementById(targetId);

        if (!source || !target)
            return;

        target.textContent =
            source.textContent || "--";
    }


    function updateVisualBurnerValues() {

        copyText(
            "statusBoilerTemp",
            "visualBoilerTemp"
        );

        copyText(
            "statusHotWater",
            "visualHotWater"
        );

        copyText(
            "statusPower",
            "visualPower"
        );

        copyText(
            "statusPowerKw",
            "visualPowerKw"
        );

        copyText(
            "statusReturnTemp",
            "visualReturnTemp"
        );

        copyText(
            "statusOutdoorTemp",
            "visualOutdoorTemp"
        );

        copyText(
            "statusFlow",
            "visualFlow"
        );

        copyText(
            "statusFlueTemp",
            "visualFlueTemp"
        );

        copyText(
            "statusChuteTemp",
            "visualChuteTemp"
        );

        copyText(
            "statusLight",
            "visualLight"
        );

        copyText(
            "magazineContent",
            "visualSiloKg"
        );

        copyText(
            "siloLevel",
            "visualSiloPercent"
        );
    }


    function initializeVisualBurnerCard() {

        /*
         Existing Woody Monitor elements are updated by the
         normal live-data code. Observe them and mirror their
         values into the visual card.
        */

        const ids = [
            "statusBoilerTemp",
            "statusHotWater",
            "statusPower",
            "statusPowerKw",
            "statusReturnTemp",
            "statusOutdoorTemp",
            "statusFlow",
            "statusFlueTemp",
            "statusChuteTemp",
            "statusLight",
            "magazineContent",
            "siloLevel"
        ];


        const observer =
            new MutationObserver(
                updateVisualBurnerValues
            );


        ids.forEach(function (id) {

            const element =
                document.getElementById(id);

            if (element) {
                observer.observe(
                    element,
                    {
                        childList:true,
                        characterData:true,
                        subtree:true
                    }
                );
            }
        });


        updateVisualBurnerValues();
    }


    if (
        document.readyState === "loading"
    ) {

        document.addEventListener(
            "DOMContentLoaded",
            initializeVisualBurnerCard
        );

    } else {

        initializeVisualBurnerCard();

    }

})();

