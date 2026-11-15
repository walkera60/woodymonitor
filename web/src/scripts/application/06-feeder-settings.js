async function loadFeederSettings() {

    try {

        const result =
            await api("/settings/feeder");

        const input =
            document.getElementById("feederGrams");

        if (input)
            input.value =
                Math.round(result.grams);

        const info =
            document.getElementById(
                "feederCalibrationInfo"
            );

        if (info) {

            info.textContent =
                `${Math.round(result.grams)} g / 6 min = ` +
                `${Number(result.kg_per_hour).toFixed(2)} kg/h`;
        }

    } catch (error) {

        console.error(
            "Feeder settings:",
            error
        );
    }
}


async function loadSiloCapacity() {

    const capacityInput =
        document.getElementById("siloCapacitySetting");

    const alarmEnabledInput =
        document.getElementById("lowPelletAlarmEnabled");

    const alarmKgInput =
        document.getElementById("lowPelletAlarmKg");

    if (!capacityInput)
        return;

    try {

        const response =
            await fetch(
                API + "/settings/silo",
                {
                    cache: "no-store"
                }
            );

        if (!response.ok)
            throw new Error(
                `${response.status} ${response.statusText}`
            );

        const data =
            await response.json();

        const capacity =
            Number(data.capacity_kg);

        const alarmKg =
            Number(data.low_pellet_alarm_kg);

        const alarmEnabled =
            data.low_pellet_alarm_enabled === true;

        if (Number.isFinite(capacity)) {

            capacityInput.value =
                capacity.toFixed(0);

            window.siloCapacityKg =
                capacity;

            const info =
                document.getElementById(
                    "siloCapacityInfo"
                );

            if (info) {
                info.textContent =
                    `Current capacity: ${capacity.toFixed(0)} kg`;
            }
        }

        if (alarmEnabledInput) {
            alarmEnabledInput.checked =
                alarmEnabled;
        }

        if (
            alarmKgInput &&
            Number.isFinite(alarmKg)
        ) {
            alarmKgInput.value =
                alarmKg.toFixed(0);
        }

        const alarmInfo =
            document.getElementById(
                "lowPelletAlarmInfo"
            );

        if (alarmInfo) {

            alarmInfo.textContent =
                alarmEnabled
                    ? `Alarm enabled below ${alarmKg.toFixed(0)} kg`
                    : "Low pellet alarm disabled";
        }

    } catch(error) {

        console.error(
            "Silo settings:",
            error
        );
    }
}


async function saveSiloCapacity() {

    const capacityInput =
        document.getElementById(
            "siloCapacitySetting"
        );

    const alarmEnabledInput =
        document.getElementById(
            "lowPelletAlarmEnabled"
        );

    const alarmKgInput =
        document.getElementById(
            "lowPelletAlarmKg"
        );

    if (
        !capacityInput ||
        !alarmEnabledInput ||
        !alarmKgInput
    )
        return;

    const capacity =
        Number(capacityInput.value);

    const alarmKg =
        Number(alarmKgInput.value);

    const alarmEnabled =
        alarmEnabledInput.checked;

    if (
        !Number.isFinite(capacity) ||
        capacity < 1 ||
        capacity > 5000
    ) {

        alert(
            "Enter a silo capacity between 1 and 5000 kg."
        );

        return;
    }

    if (
        !Number.isFinite(alarmKg) ||
        alarmKg < 1 ||
        alarmKg > capacity
    ) {

        alert(
            "Alarm threshold must be between 1 kg and the silo capacity."
        );

        return;
    }

    try {

        const params =
            new URLSearchParams({
                capacity_kg:
                    String(capacity),

                low_pellet_alarm_enabled:
                    String(alarmEnabled),

                low_pellet_alarm_kg:
                    String(alarmKg)
            });

        const response =
            await fetch(
                API +
                    "/settings/silo?" +
                    params.toString(),
                {
                    method: "POST",
                    cache: "no-store"
                }
            );

        if (!response.ok)
            throw new Error(
                `${response.status} ${response.statusText}`
            );

        const data =
            await response.json();

        const savedCapacity =
            Number(data.capacity_kg);

        const savedAlarmKg =
            Number(data.low_pellet_alarm_kg);

        const savedAlarmEnabled =
            data.low_pellet_alarm_enabled === true;

        capacityInput.value =
            savedCapacity.toFixed(0);

        alarmKgInput.value =
            savedAlarmKg.toFixed(0);

        alarmEnabledInput.checked =
            savedAlarmEnabled;

        window.siloCapacityKg =
            savedCapacity;

        const capacityInfo =
            document.getElementById(
                "siloCapacityInfo"
            );

        if (capacityInfo) {
            capacityInfo.textContent =
                `Current capacity: ${savedCapacity.toFixed(0)} kg`;
        }

        const alarmInfo =
            document.getElementById(
                "lowPelletAlarmInfo"
            );

        if (alarmInfo) {

            alarmInfo.textContent =
                savedAlarmEnabled
                    ? `Alarm enabled below ${savedAlarmKg.toFixed(0)} kg`
                    : "Low pellet alarm disabled";
        }

        updateDashboard();

    } catch(error) {

        console.error(
            "Save silo settings:",
            error
        );

        alert(
            "Could not save silo settings."
        );
    }
}


async function refreshFeederCalibration() {
  const status = document.getElementById("feederSessionStatus");
  if (!status) return;

  try {
    const r = await api("/settings/feeder/session");

    if (!r.active || !r.session) {
      status.textContent = "No active calibration";
      return;
    }

    const session = r.session;
    let started = "Unknown";

    if (session.started_at) {
      const date = new Date(session.started_at);
      if (!Number.isNaN(date.getTime())) {
        started = date.toLocaleString("da-DK", {
          dateStyle: "short",
          timeStyle: "short"
        });
      }
    }

    const lines = [
      "Calibration started: " + started
    ];

    if (r.error) {
      lines.push("Status: " + r.error);
    } else if (!r.live_valid) {
      lines.push("Waiting for fresh controller data.");
    } else if (r.calculation) {
      const c = r.calculation;
      lines.push(
        "Feeder runtime: " +
        Number(c.elapsed_feeder_seconds).toFixed(0) + " s"
      );
      lines.push(
        "Calculated content: " +
        Number(c.calculated_content_kg).toFixed(2) + " kg"
      );
    } else {
      lines.push("Waiting for a valid measurement.");
    }

    status.textContent = lines.join("\n");
    status.style.whiteSpace = "pre-line";

  } catch (e) {
    status.textContent =
      "Calibration status error: " + e.message;
  }
}

async function feederRequest(path, method = "GET") {
  const response = await fetch(API + path, {
    method, cache: "no-store"
  });
  const data = await response.json();
  if (!response.ok) {
    throw new Error(
      typeof data.detail === "string"
        ? data.detail : JSON.stringify(data.detail)
    );
  }
  return data;
}

async function startFeederCalibration() {
  const input = document.getElementById("feederStartKg");
  const kg = Number(input.value);
  if (!input.value || !Number.isFinite(kg) || kg <= 0) {
    alert("Enter starting pellet content in kg.");
    return;
  }
  try {
    await feederRequest(
      "/settings/feeder/session/start?content_kg=" +
      encodeURIComponent(kg), "POST"
    );
    await refreshFeederCalibration();
  } catch (e) {
    alert("Could not start calibration: " + e.message);
  }
}

async function previewFeederCalibration() {
  const input = document.getElementById("feederActualKg");
  const result = document.getElementById("feederCalibrationResult");
  const kg = Number(input.value);
  if (!input.value || !Number.isFinite(kg) || kg < 0) {
    alert("Enter actual remaining pellets in kg.");
    return;
  }
  try {
    const data = await feederRequest(
      "/settings/feeder/session/preview?actual_kg=" +
      encodeURIComponent(kg)
    );
    result.textContent =
      `Corrected feeder output: ` +
      `${Number(data.corrected_grams).toFixed(1)} g / 6 min`;
  } catch (e) {
    result.textContent = "Calculation error: " + e.message;
  }
}

async function applyFeederCalibration() {
  const input = document.getElementById("feederActualKg");
  const kg = Number(input.value);
  if (!input.value || !Number.isFinite(kg) || kg < 0) {
    alert("Enter actual remaining pellets in kg.");
    return;
  }
  if (!confirm(
    "Confirm that no pellets were added during calibration. " +
    "Save corrected local feeder output?"
  )) return;
  try {
    await feederRequest(
      "/settings/feeder/session/apply?actual_kg=" +
      encodeURIComponent(kg) + "&confirm_no_refill=true",
      "POST"
    );
    await refreshFeederCalibration();
    await loadFeederSettings();
    document.getElementById("feederCalibrationResult")
      .textContent = "Feeder output saved successfully.";
  } catch (e) {
    alert("Could not save calibration: " + e.message);
  }
}

async function resetFeederCalibration() {
  if (!confirm("Reset the current feeder calibration?")) return;
  try {
    await feederRequest("/settings/feeder/session/reset", "POST");
    await refreshFeederCalibration();
    document.getElementById("feederCalibrationResult")
      .textContent = "";
  } catch (e) {
    alert("Could not reset calibration: " + e.message);
  }
}

// Feeder calibration status
document.addEventListener("DOMContentLoaded", () => {
  refreshFeederCalibration();
  setInterval(refreshFeederCalibration, 10000);
});

async function saveFeederSettings() {

    const input =
        document.getElementById("feederGrams");

    if (!input)
        return;

    const gram =
        Number(input.value);

    if (!Number.isFinite(gram) ||
        gram < 1 ||
        gram > 10000) {

        alert(
            "Enter a value between 1 and 10000 gram."
        );

        return;
    }

    try {

        const response =
            await fetch(
                API +
                "/settings/feeder?grams=" +
                encodeURIComponent(gram),
                {
                    method: "POST",
                    cache: "no-store"
                }
            );

        if (!response.ok)
            throw new Error(
                `${response.status} ${response.statusText}`
            );

        const data =
            await response.json();

        const info =
            document.getElementById(
                "feederCalibrationInfo"
            );

        if (info) {

            info.textContent =
                `${Math.round(data.grams)} g / 6 min = ` +
                `${Number(data.kg_per_hour).toFixed(2)} kg/h`;
        }

        await updatePelletChart();

    } catch (error) {

        console.error(
            "Save feeder settings:",
            error
        );

        alert(
            "Could not save feeder calibration."
        );
    }
}


