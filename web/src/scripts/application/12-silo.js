/*
 * Silo forecast is rendered only from the shared backend snapshot.
 * Browser storage is deliberately not a source of forecast history.
 */
let woodySiloForecastTimeZone = "Europe/Copenhagen";

try {
    localStorage.removeItem("woodySiloHistoryCacheV2");
} catch (_) {
    // Storage can be unavailable in a private browsing context.
}

function siloNumber(value) {
    const number = Number(String(value ?? "").replace(",", ".").replace(/[^\d.-]/g, ""));
    return Number.isFinite(number) ? number : null;
}

function siloFormatDate(value) {
    const date = value instanceof Date ? value : new Date(value);
    if (Number.isNaN(date.getTime())) return "--";
    return new Intl.DateTimeFormat(undefined, {
        day: "2-digit",
        month: "short",
        timeZone: woodySiloForecastTimeZone
    }).format(date);
}

function siloFormatDateTime(value) {
    const date = value instanceof Date ? value : new Date(value);
    if (Number.isNaN(date.getTime())) return "--";
    return new Intl.DateTimeFormat(undefined, {
        day: "2-digit",
        month: "short",
        year: "numeric",
        hour: "2-digit",
        minute: "2-digit",
        timeZone: woodySiloForecastTimeZone
    }).format(date);
}

function setSiloForecastUnavailable() {
    for (const id of ["siloDailyConsumption", "siloLastRefill", "siloEmptyDate", "siloDaysRemaining"]) {
        const element = document.getElementById(id);
        if (element) element.textContent = "--";
    }
    if (siloForecastChart) {
        siloForecastChart.destroy();
        siloForecastChart = null;
    }
}

async function updateSiloForecast() {
    if (siloForecastBusy) return;
    const canvas = document.getElementById("siloForecastChart");
    if (!canvas) return;
    siloForecastBusy = true;

    try {
        const response = await fetch(API + "/silo/forecast", {
            cache: "no-store"
        });
        if (!response.ok) {
            throw new Error("Silo forecast API returned HTTP " + response.status);
        }

        const data = await response.json();
        woodySiloForecastTimeZone = data.timezone || "UTC";

        const dailyEl = document.getElementById("siloDailyConsumption");
        const refillEl = document.getElementById("siloLastRefill");
        const emptyEl = document.getElementById("siloEmptyDate");
        const daysEl = document.getElementById("siloDaysRemaining");

        const daily = Number(data.daily_consumption_kg);
        if (dailyEl) {
            dailyEl.textContent = Number.isFinite(daily) && daily > 0
                ? daily.toFixed(2)
                : "--";
        }
        if (refillEl) {
            const refillLevel = siloNumber(data.last_refill_level_kg);
            refillEl.textContent = data.refill_documented && data.last_refill_at
                ? siloFormatDateTime(data.last_refill_at) +
                    (refillLevel !== null ? " · " + refillLevel.toFixed(0) + " kg" : "")
                : "--";
        }

        const generatedMs = Date.parse(data.generated_at);
        let emptyMs = data.estimated_empty_at
            ? Date.parse(data.estimated_empty_at)
            : NaN;
        const currentKg = siloNumber(data.current_kg);
        const forecastValid =
            data.current_fresh === true &&
            currentKg !== null &&
            Number.isFinite(daily) &&
            daily > 0 &&
            Number.isFinite(emptyMs);

        if (forecastValid && currentKg > 0 && emptyMs < generatedMs) {
            // Final client-side guard; backend also enforces this invariant.
            emptyMs = generatedMs;
        }

        if (emptyEl) {
            emptyEl.textContent = forecastValid
                ? siloFormatDateTime(new Date(emptyMs))
                : "--";
        }
        if (daysEl) {
            daysEl.textContent = forecastValid
                ? String(Math.ceil(Math.max(0, Number(data.days_remaining))))
                : "--";
        }

        const history = Array.isArray(data.history) ? data.history : [];
        const actualRows = history
            .map(row => ({
                x: Date.parse(row.timestamp),
                y: Number(row.value)
            }))
            .filter(row =>
                Number.isFinite(row.x) &&
                Number.isFinite(row.y) &&
                row.y >= 0
            )
            .sort((a, b) => a.x - b.x);

        let anchorMs = generatedMs;
        if (data.refill_documented && data.last_refill_at) {
            const refillMs = Date.parse(data.last_refill_at);
            if (Number.isFinite(refillMs)) anchorMs = refillMs;
        }

        const plottedActual = data.refill_documented
            ? actualRows.filter(row => row.x >= anchorMs)
            : [];
        const actualData = plottedActual.map(row => ({x: row.x, y: Number(row.y.toFixed(1))}));
        const forecastData = [];
        if (forecastValid) {
            const currentPoint = {
                x: generatedMs,
                y: Number(Math.max(0, currentKg).toFixed(1))
            };
            if (actualData.length && actualData[actualData.length - 1].x === generatedMs) {
                actualData[actualData.length - 1] = currentPoint;
            } else {
                actualData.push(currentPoint);
            }
            forecastData.push({
                x: generatedMs,
                y: Number(Math.max(0, currentKg).toFixed(1))
            });
            if (emptyMs > generatedMs) {
                forecastData.push({x: emptyMs, y: 0});
            }
        }

        if (siloForecastChart) {
            siloForecastChart.destroy();
            siloForecastChart = null;
        }

        if (!Number.isFinite(generatedMs)) {
            setSiloForecastUnavailable();
            return;
        }

        let minX = Number.isFinite(anchorMs) ? anchorMs : generatedMs;
        let maxX = forecastValid ? emptyMs : generatedMs;
        if (maxX <= minX) maxX = minX + 86400000;

        const todayMarker = {
            id: "siloTodayMarker",
            afterDraw(chart) {
                const xScale = chart.scales.x;
                const area = chart.chartArea;
                if (!xScale || !area) return;
                const x = xScale.getPixelForValue(generatedMs);
                if (x < area.left || x > area.right) return;
                const ctx = chart.ctx;
                ctx.save();
                ctx.beginPath();
                ctx.setLineDash([4, 4]);
                ctx.strokeStyle = "rgba(255,255,255,.35)";
                ctx.lineWidth = 1;
                ctx.moveTo(x, area.top);
                ctx.lineTo(x, area.bottom);
                ctx.stroke();
                ctx.setLineDash([]);
                ctx.fillStyle = "rgba(255,255,255,.75)";
                ctx.font = "11px sans-serif";
                ctx.textAlign = "center";
                ctx.fillText("Today", x, area.top + 12);
                ctx.restore();
            }
        };

        siloForecastChart = new Chart(canvas.getContext("2d"), {
            type: "line",
            data: {
                datasets: [
                    {
                        label: "Actual silo content",
                        data: actualData,
                        parsing: false,
                        borderWidth: 2,
                        pointRadius: 0,
                        pointHoverRadius: 4,
                        tension: 0.15,
                        spanGaps: false,
                        fill: "origin",
                        backgroundColor: "rgba(255,255,255,.18)"
                    },
                    {
                        label: "Estimated silo content",
                        data: forecastData,
                        parsing: false,
                        borderWidth: 2,
                        borderDash: [6, 4],
                        pointRadius: 0,
                        pointHoverRadius: 4,
                        tension: 0,
                        spanGaps: false,
                        fill: "origin",
                        backgroundColor: "rgba(255,255,255,.055)"
                    }
                ]
            },
            plugins: [todayMarker],
            options: {
                responsive: true,
                maintainAspectRatio: false,
                animation: false,
                interaction: {intersect: false, mode: "nearest"},
                plugins: {
                    legend: {display: false},
                    tooltip: {
                        callbacks: {
                            title(items) {
                                if (!items || !items.length) return "";
                                return siloFormatDateTime(new Date(items[0].parsed.x));
                            },
                            label(context) {
                                if (context.parsed.y === null) return "";
                                return context.dataset.label + ": " + context.parsed.y.toFixed(1) + " kg";
                            }
                        }
                    }
                },
                scales: {
                    x: {
                        type: "linear",
                        min: minX,
                        max: maxX,
                        grid: {color: "rgba(255,255,255,.035)"},
                        ticks: {
                            maxTicksLimit: 7,
                            callback(value) {
                                return siloFormatDate(value);
                            }
                        }
                    },
                    y: {
                        beginAtZero: true,
                        title: {display: true, text: "kg"},
                        grid: {color: "rgba(255,255,255,.045)"}
                    }
                }
            }
        });
    } catch (error) {
        console.error("Silo forecast:", error);
        setSiloForecastUnavailable();
    } finally {
        siloForecastBusy = false;
    }
}
