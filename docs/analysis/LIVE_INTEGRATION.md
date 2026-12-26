# Live Integration (Home Assistant)

How the Phase 2 model is wired into a running battery-export deployment.
This is the **Phase 3 surface**: the chain between `predict()` and the battery actually exporting to grid.
The model runs inside Home Assistant as the `safe_export` custom integration ([`custom_components/safe_export/`](../../custom_components/safe_export/README.md)), which bundles a byte-identical copy of `src/model.py`.
It replaced a Node-RED flow (issues #53–#56); the flow's history is in `CHANGELOG.md` and git.
Documented 2026-05-31 from a live HA-database audit and updated for the integration in December 2026; the automation and script bodies live in the user's HA config, not in this repo.

> This doc covers the **plumbing around** the model, not the model itself.

## The five model inputs (the integration reads these at 18:00)

The integration reads exactly five HA sensors, chosen in its config flow:

| Input         | Entity                                              | Meaning                              | Source                        |
| ------------- | --------------------------------------------------- | ------------------------------------ | ----------------------------- |
| `temp`        | `sensor.overnight_forecast_temp_mean`               | Mean overnight temp, 6pm–11am window | Truganina hourly **forecast** |
| `humidity`    | `sensor.overnight_forecast_humidity_mean`           | Mean overnight humidity, same window | Truganina hourly **forecast** |
| `solcast_kwh` | `sensor.solcast_pv_forecast_forecast_tomorrow`      | Tomorrow's PV forecast (cloud proxy) | Solcast                       |
| `soc`         | `sensor.byd_battery_box_premium_hv_state_of_charge` | Live battery SoC %                   | Fronius/BYD                   |
| `min_soc`     | `sensor.byd_battery_box_premium_hv_soc_minimum`     | Battery min-SoC cutoff %             | Fronius/BYD                   |

`temp`/`humidity` are **trigger-based template sensors** evaluated at 08:59 / 11:59 / 17:59
local (plus HA start / template reload). At 17:59 each averages the hourly forecast over
**tonight 18:00–24:00 + tomorrow 00:00–11:00** — i.e. the dataset's 6pm–11am window, but from
the Truganina forecast, **not** BOM. See the temperature-source warning in `DATASET.md` and the
"model-quality benchmark, not a live-performance predictor" decision in `DECISIONS.md`.

The integration computes `available = (soc/100 − min_soc/100) × capacity`, subtracts the model's `consumption + buffer`, and publishes the **P50** safe-export figure (Wh) as `sensor.safe_export_p50`.

### Fallback and fail-closed behaviour

Only **`temp`, `soc`, `min_soc`** are hard-required.
`solcast_kwh` and `humidity` are soft-required: missing either falls back to the temp-only OLS variant (`heating_temp_only`/`cooling_temp_only` in `src/model.py`), and `model_variant` on `sensor.safe_export_detail` names the variant used.

If any of the three hard-required inputs is unavailable, or the model raises, the integration **fails closed**: it publishes zone `error`, a `reason`, a fresh run timestamp, and **0 Wh** at every confidence level, never the previous night's value.
`automation.grid_export_start_at_scheduled_time`'s `target > 0` guard then sees 0 and skips the export session.
The Node-RED flow behaved the same way from 2026-07-04 (issue #11).

## The export execution chain (HA side)

The integration does **not** drive the battery directly.
It publishes a result; a chain of HA helpers, automations, and scripts decides whether and how to export.

1. **The `safe_export` integration** runs at 18:00 and publishes `sensor.safe_export_p50` (Wh), `sensor.safe_export_detail` (zone, with every input and level as attributes) and `sensor.safe_export_last_run` (a timestamp that changes on every run).
   After an HA restart all three come back with their last values and `restored: true` until the next run.
2. **`automation.grid_export_copy_forecast_to_target`** triggers on `sensor.safe_export_last_run`, but **only acts in the 17:55–18:05 window** and only when none of the three sensors has `restored: true`.
   It copies `sensor.safe_export_p50` (clamped to 0–6000 Wh) into `input_number.grid_export_target_wh`; a missing or non-numeric value writes 0.
   The restored guard stops a restart inside the window from re-copying the previous night's value.
3. **`automation.grid_export_start_at_scheduled_time`** fires at the time stored in
   `input_datetime.grid_export_start_time` (currently 18:01) and calls `script.grid_export_start`
   **only if** target > 0, SoC is above the min, and the end time is still in the future.
4. **`script.grid_export_start`** checks the target, SoC and end time again, and does not start if the inverter is held in a mode other than auto or discharge.
   It then snapshots the meter reading, turns **`input_boolean.grid_export_active`** on, sets the battery to "Discharge to Grid" and runs `script.grid_export_recompute`.
5. While active, three automations run the session:
   - **`automation.grid_export_recompute_every_minute`** calls `script.grid_export_recompute` each minute, and also when inverter AC output stays above 5000 W for 10 s or `binary_sensor.grid_export_grid_stress` changes.
     The script stops the session at the SoC floor, the target or the end time.
     Otherwise it sets the discharge power from the remaining Wh and time plus house load, limited by `input_number.grid_export_max_power`, the inverter's AC headroom above current PV (less 250 W), a back-off when AC output is within 50 W of its limit, and 0 during grid stress.
   - **`automation.grid_export_stop_early_when_target_hit`** stops when `sensor.grid_export_session_delivered_wh` ≥ target.
   - **`automation.grid_export_end_at_scheduled_time`** calls `script.grid_export_stop` at the end time.
6. **`script.grid_export_stop`** turns `input_boolean.grid_export_active` off, zeroes grid-discharge power, returns the battery to "Auto" if it is discharging, reports the delivered (battery) and grid-meter figures with the target, and zeroes the target.

### What "delivered" means (since 2026-12-26)

| Entity                                             | Meaning                                                                 |
| -------------------------------------------------- | ----------------------------------------------------------------------- |
| `sensor.grid_export_session_delivered_wh`          | What the chain compares with the target: the battery figure             |
| `sensor.grid_export_shadow_battery_delivered_wh`   | The counter: battery discharge minus house load over the session        |
| `sensor.grid_export_session_meter_wh`              | Grid-meter export over the session, for comparison                      |
| `sensor.grid_export_session_clipped_minutes`       | Time the inverter spent at its AC limit during the session              |

The counter keeps counting through Home Assistant restarts and data gaps, and the previous session's figure is ignored at the start of a new one.
If the counter is unusable, the delivered figure falls back to the grid meter.
If the counter is negative, the delivered figure is held at 0.
The model and the reasoning are in `DECISIONS.md` "Export target measured at the battery".

### Gotchas in the chain

- **The counter's entity ID still says `shadow`,** but it now controls the session.
- **The delivered figure can be the meter figure.** The fallback keeps a session running, so compare the two figures in the stop message.
- **The counter is net of house load.** To check it against the inverter's battery discharge counter, use its `battery_wh` attribute, not its state.
- **A mid-session Home Assistant restart has not been tested** on the battery measure.
- **The 50% floor does not allow for evening load still to come,** so a session can end at the floor and the house load then takes the battery lower.
- **Never discharge for export while the inverter is curtailing PV.** Keep the headroom cap, back-off and grid stress gate if the chain is edited, whichever figure controls the session.
- **`input_boolean.grid_export_active` is a session-state flag, NOT an enable switch.** It is
  on only _while a session is running_. Seeing it "off" in the database says nothing about
  whether sessions ran — only that none was active at that sample.
- **Start/end times (`input_datetime.grid_export_*`) are set manually.** Nothing in the config
  populates them; the scheduled-start automation just fires at whatever they currently hold.
- **There are multiple, independent SoC floors — they do not agree.** Keep them distinct:
  - `src/model.py`: a fixed 10% reserve baked into the model.
  - the `safe_export` integration: the BYD `min_soc` sensor (10% normally; 20% only while
    `input_boolean.storm_mode` on, via `automation.storm_mode_adjust_battery_min_soc`).
  - the export subsystem's own `input_number.grid_export_min_soc` (50%) — the floor the
    discharge scripts stop at.
- **Why winter export is ~0 and that is correct:** on cold evenings the heating-zone
  consumption forecast exceeds `available`, so the model legitimately outputs 0; the
  `target > 0` guard then prevents a session. Verified end-to-end for 2026-05-30
  (forecast temp 9.3 °C, SoC 96.2%, minSoc 10% → need ~14.3 kWh > 11.9 kWh available → 0).

### Freshness backstop: the sunrise reset (added 2026-07-04, issue #37)

The copy automation (step 2 above) only acts in the 17:55–18:05 window, so if no run
happened at 18:00 nothing is copied, and the target would otherwise keep whatever it held.

This freshness risk is mitigated upstream by an HA automation (in the owner's HA config,
not this repo) that **resets `input_number.grid_export_target_wh` to 0 at sunrise**.
It deliberately has no HA-start trigger, because that zeroed a running session.

This is the freshness defence for the chain:

- It re-zeroes the export target before each day's window, so a failed or missing run
  cannot leave an export sized on old data in place for the next evening.
- Only a fresh in-window copy (step 2, 17:55–18:05) repopulates it — and only from a run that
  happened after any restart (`restored: false`).
- The copy automation therefore does not need its own timestamp-freshness check; the daily
  reset is the single source of truth for "is this target from today?".

Combined with the fail-closed behaviour above (which writes `safe_export = 0` on a failed
prediction), the chain has two independent zeroes: the model-side zero on failure, and the
config-side zero each morning. Either alone is enough to keep a stale value from driving an
export session.

## Recording requirement (auditability)

To reconstruct or backtest what the live system decided on a past night, **all five input
sensors above must be in long-term `statistics`** — the `states` table retains only ~8 days.

An audit on **2026-05-31** found three were silently not recorded; all three were fixed in HA
config that day:

| Sensor                                    | Cause                                                   | Fix                                                 |
| ----------------------------------------- | ------------------------------------------------------- | --------------------------------------------------- |
| `sensor.overnight_forecast_temp_mean`     | `recorder:` `exclude: entity_globs` `sensor.overnight*` | removed the glob (configuration.yaml)               |
| `sensor.overnight_forecast_humidity_mean` | same exclude glob                                       | same                                                |
| `sensor.byd…soc_minimum`                  | Fronius provided it with **no `state_class`**           | added `state_class: measurement` via customize.yaml |

`state_of_charge` and `solcast…forecast_tomorrow` were always recorded (full history).

**Consequence of the gap:** live export decisions before ~2026-05-31 cannot be reconstructed —
the actual model inputs were not logged. New data accumulates from the fix forward. There is
still **no overlapping history** between the live forecast temp sensor and the dataset's BOM
`bom_temp_mean`, so the forecast-vs-BOM bias remains unmeasurable until enough post-fix nights
accumulate (see `DECISIONS.md`).

**Before trusting any live-vs-backtest comparison:** confirm each of the five sensors actually
has _recent_ rows in `statistics` (don't assume — a sensor that exists in `states`, or that
goes `unknown`/`unavailable` at the top of the hour, can still be missing from `statistics`).
