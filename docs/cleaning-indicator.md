# Cleaning Indicator

This extends the existing cleaning settings, reminder and registration API. It
does not send controller commands or change controller alarms, timers or weather
compensation. A backend restart is required to load the new Python routes; do not
restart without the operator's approval. Build the frontend with the existing
`tools/build_frontend.py --write` workflow.

## Separate cleaning cycles

`data/cleaning_settings.json` remains the only cleaning configuration/state file
and is already included in Woody Monitor backups. `components.boiler` and
`components.grate` each contain `last_cleaning` and a frozen `reference`.
`history` records UTC timestamps and the cleaning target. `Both Cleaned` writes
one event and gives both components exactly the same timestamp. A clean resets
only the selected component's reference and retained index. Calendar days count
local date boundaries in Woody Monitor's configured timezone, independently
of reference calibration. The legacy `last_cleaning` and
`interval_days` fields continue to serve the existing burner/grate calendar
reminder; boiler-only cleaning does not reset that reminder.

A legacy cleaning date is retained as an **unclassified** historical event, not
silently assigned to two components. A documented Boiler/Grate/Both registration
starts learning. References are persisted atomically in the existing settings
file, under its existing lock. Failed writes roll back in-memory changes. A
calculation from a superseded cleaning cycle cannot overwrite a new reference.

## Explainable statistical model

No new sensor database, machine-learning dependency or background control loop
is introduced. `cleaning_indicator.py` reads the existing `measurements` table
through a separate read-only SQLite connection and its timestamp index. It
streams samples into ten-minute medians, so duplicate samples do not inflate
confidence. A query deadline bounds history access; results are cached for five
minutes per pair of cleaning dates. The UI reads once per minute. Live Chute
warnings are evaluated on every API request, outside the statistics cache.

Eligible blocks need at least eight distinct minute samples spanning seven
minutes. Reject the first 30 minutes after output becomes continuously at least
10%, power outside 10–100%, gaps over two minutes, power ranges over ten
percentage points, boiler-temperature ranges over 4 °C, numeric historical
alarms, and implausible/missing sensor data. Chute 999 is invalid, not a physical
temperature. The model does not use hourly averages, which could hide startups
and transients. Older history has no dependable mode/alarm field; continuous
power is explicitly a **runtime proxy**, not proof of a particular burner mode.
Unavailable operating evidence limits the estimate; controller alarms remain
authoritative.

The clean reference is the **earliest** adequate stable operation in the first
72 hours after the component's documented cleaning: at least 24 ten-minute
blocks spanning six hours. It is then frozen. Retained historical data can be
used to learn this period retrospectively. Without those data the component
reports an expired calibration rather than treating a later dirty period as a
clean reference. Before expiry the UI shows progress; a learned reference with
insufficient recent comparable operation is marked as waiting for data.

Compare each eligible recent block to at least three reference blocks within:

| Condition | Maximum difference |
| --- | --- |
| Burner power | 10 percentage points |
| Boiler temperature | 5 °C |
| Outdoor temperature | 5 °C |
| Inferred continuous runtime | 60 minutes, capped at 120 minutes |
| Return temperature, if reference coverage is at least 90% | 5 °C |
| Oxygen, if reference coverage is at least 90% | 2 percentage points |

Warm-up operation below two hours and fully warmed operation are separate
comparison classes. All required measurements must exist; no extrapolation
outside reference conditions is attempted. Of the eligible references, take
the seven nearest in normalized condition distance and use their median sensor
temperature. The difference from that matched median is the corrected drift.
The displayed corrected temperature is the overall clean reference median plus
that drift. This is local statistical matching, not a fitted physical model.

Current drift is the median of matched blocks from the last six hours, requiring
at least six blocks spanning 50 minutes and the latest no older than two hours.
Short temperature excursions therefore cannot alone raise the cleaning index.
Power, boiler, outdoor, inferred runtime, return and oxygen correlations are
also reported when at least 24 paired blocks exist and both variables vary.
They describe observed associations, not causal effects or independent effects.

## Index and forecasts

The percentage is an **advisory temperature-drift index**, never measured soot
mass or a probability that cleaning is needed. Round to 5% increments and clamp
to 0–100%. The initial, explicitly disclosed advisory scales are a sustained
corrected rise of **20 °C for Boiler** and **8 °C for Grate** at 100%. These are
maintenance heuristics, not manufacturer safety limits. They need validation
against documented cleaning cycles and physical inspection at this installation.
The displayed maintenance index retains the highest validated estimate observed
since the last documented cleaning, persisted separately per component. It does
not decrease when temperature drift drops or data become unavailable. An
asterisk identifies a retained value; details show the current estimate and raw
corrected drift separately. The first valid estimate initializes the index;
previous maxima are not reconstructed. Forecasts are suppressed when the index
is retained rather than current. This is a conservative maintenance aid, not a
measurement of actual accumulated soot. Safety warnings override the index.
Green is below 50%, yellow 50–95%, red 100%. A red cleaning index recommends
inspection/cleaning; it is not an alarm or a command to the burner.

Use at most 21 recent days for a daily Theil–Sen trend: median pairwise slopes,
with pairs at least three days apart. Require at least seven daily medians,
each with six matched blocks, a time span of at least seven days, and ten valid
slopes. A forecast needs a positive lower-quartile slope above 0.05 °C/day and
an upper/lower slope ratio no greater than three. Flat, falling, short, noisy,
stale and sparse series do not produce a forecast. Do not extrapolate beyond
90 days or past an already reached cleaning threshold. Show an approximate
range rounded outward to whole weeks, with at least a seven-day upper bound,
rather than a precise cleaning date. More historical data do not guarantee
comparability or a reliable forecast.

## Chute safety

Current readings at/above a valid existing `chute_temp_max` controller setting,
or 16 °C above a learned clean Chute reference, produce a separate possible
safety-event warning. The reference comparison is a conservative anomaly cue,
not a calibrated back-burn diagnosis. Invalid sensor readings produce a
separate sensor-check warning. Extreme non-sentinel readings above 150 °C are
flagged as possible safety events or sensor faults, never diagnosed as dirt.
Both suppress the Grate percentage and forecast
while present. No new safety threshold is written to the controller. Without a
valid controller threshold or learned reference, the indicator cannot provide
an independent high-temperature diagnosis. Disconnected/stale live snapshots
are not presented as current safety events. Existing controller alarms and the
existing alarm display retain their behavior and priority.

## User interface and validation

The compact two-row indicator is right-aligned in the existing bottom Cleaning
row in both Classic and Visual designs. One shared indicator is vertically
aligned with the Cleaning button and fits within the existing footer height.
The illustration retains its original size; card dimensions do not increase.
The native dialog supports keyboard focus/Escape, separate cleaning buttons,
history, reference/current/change, conditions, correlations and forecasts.
Dynamic history/diagnostic strings use `textContent`.
Registration buttons stay disabled when the new analysis API is unavailable,
so an older running backend cannot silently misclassify a Boiler/Both request.

Run the hardware-free model/API tests and intercepted browser tests:

```sh
.venv-tests/bin/python -B -m unittest discover -s tests -p test_cleaning_indicator.py
WOODY_TEST_CHROMIUM=/usr/bin/chromium .venv-tests/bin/python -B tests/browser_cleaning.py
```

The browser test compares full card dimensions with and without the indicator
at four widths in both designs, verifies alignment with the Cleaning button, tests all
three mocked registrations, Learning, colors, the dialog and alarm preservation.
No real cleaning event, reference or settings update is registered during tests.

