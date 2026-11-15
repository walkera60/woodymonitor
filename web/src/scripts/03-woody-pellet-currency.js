

let woodyPelletCurrency = "DKK";


async function loadPelletCurrency() {

    const select =
        document.getElementById(
            "pelletCurrency"
        );

    if (!select)
        return;

    try {

        const response =
            await fetch(
                "/api/v1/settings/pellet-currency",
                {
                    cache: "no-store"
                }
            );

        if (!response.ok)
            throw new Error(
                "Could not load currency"
            );

        const data =
            await response.json();

        woodyPelletCurrency =
            data.currency || "DKK";

        select.value =
            woodyPelletCurrency;

    } catch (error) {

        console.error(
            "Pellet currency:",
            error
        );
    }
}


async function savePelletCurrency() {

    const select =
        document.getElementById(
            "pelletCurrency"
        );

    if (!select)
        return;

    const currency =
        select.value;

    try {

        const response =
            await fetch(
                "/api/v1/settings/pellet-currency?currency=" +
                encodeURIComponent(currency),
                {
                    method: "POST",
                    cache: "no-store"
                }
            );

        if (!response.ok)
            throw new Error(
                "Could not save currency"
            );

        const data =
            await response.json();

        woodyPelletCurrency =
            data.currency || currency;

    } catch (error) {

        console.error(
            "Save pellet currency:",
            error
        );

        alert(
            "Could not save pellet currency."
        );

        await loadPelletCurrency();
    }
}


if (document.readyState === "loading") {

    document.addEventListener(
        "DOMContentLoaded",
        loadPelletCurrency
    );

} else {

    loadPelletCurrency();
}

