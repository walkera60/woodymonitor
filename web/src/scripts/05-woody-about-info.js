

async function loadAboutInfo() {

    const versionElement =
        document.getElementById("aboutVersion");

    const apiElement =
        document.getElementById("aboutApiStatus");

    if (!versionElement || !apiElement)
        return;

    try {

        const response =
            await fetch("/api/v1/about");

        if (!response.ok)
            throw new Error(
                "API request failed"
            );

        const data =
            await response.json();

        versionElement.textContent =
            data.version || "--";

        apiElement.textContent =
            "Online";

    } catch (error) {

        versionElement.textContent =
            "--";

        apiElement.textContent =
            "Offline";
    }
}


if (
    document.readyState === "loading"
) {

    document.addEventListener(
        "DOMContentLoaded",
        loadAboutInfo
    );

} else {

    loadAboutInfo();
}


setInterval(
    loadWeatherCompensationStatus,
    30000
);


document.addEventListener(
    "DOMContentLoaded",
    initializeCollapsibleSettingsCards
);

