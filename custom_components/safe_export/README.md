# Safe Export integration

A minimal Home Assistant custom integration that runs the four-zone model (`src/model.py`) inside Home Assistant.
It replaced the earlier Node-RED flow, which was retired in issue #56.
It only publishes a recommendation: the existing automations and scripts still control the inverter.

It is built for one household.
If you fork it, retrain on your own history and replace `coefficients.json` (see [Forking and retraining](#forking-and-retraining)).

## What it does

- Runs the model at 18:00 in Home Assistant's time zone, on the **Run now** button, or on the `safe_export.run` action.
- Reads five input sensors chosen in the config flow (see [Inputs](#inputs)).
- Publishes the P50 safe export, the full prediction detail, and a timestamp that changes on every run.
- Fails closed: a missing required input, or any error, publishes 0 Wh with zone `error` and a `reason`.
  It never leaves the previous night's value in place.
- Falls back to the temperature-only model variants when Solcast (heating zone) or humidity (cooling zone) is unavailable, exactly as `src/model.py` does.
- Restores the last value after a Home Assistant restart, so the sensors are not `unknown` until the next 18:00 run.
  Each sensor has a `restored` attribute: `true` until a run happens after the restart, `false` after.
  **An automation acting on these sensors must require `restored` to be `false`** (for example `{{ not state_attr('sensor.safe_export_detail', 'restored') }}`), or a restart shortly before 18:00 would act on the previous night's decision.
  The restore itself changes the state from `unknown` to the old value, which fires a state trigger.

## Entities

| Entity                        | State                                                          | Notes                                                                                                                                     |
| ----------------------------- | -------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- |
| `sensor.safe_export_p50`      | P50 safe export, Wh (integer)                                  | `state_class: measurement`, so it reaches long-term statistics.                                                                           |
| `sensor.safe_export_detail`   | Zone: `heating`, `warm_boundary`, `mild`, `cooling` or `error` | Attributes: every input, `model_variant`, `available_kwh`, `reasoning`, `reason` (set only on failure), `p50`–`p95` blocks, `updated_at`. |
| `sensor.safe_export_last_run` | Timestamp of the last run                                      | Changes on every run, even when the result does not. Use it as the trigger for anything that acts on a run.                               |
| `button.safe_export_run_now`  | —                                                              | Runs a prediction immediately.                                                                                                            |

Each `p50`–`p95` attribute holds `safe_export` (Wh), `consumption`, `buffer`, `total_needed` and `grid_needed` (kWh).

The entity IDs shown here are for a device with no area.
Since Home Assistant 2026.8, new entity IDs start with the device's area when it has one, so a device added to a Garage area gets `sensor.garage_safe_export_p50` and so on.
The actual IDs are listed on the Safe Export device page, and they stay the same if the device later moves to another area.

## Inputs

| Config flow field                   | Live sensor today                              | Required at run time                     |
| ----------------------------------- | ---------------------------------------------- | ---------------------------------------- |
| Overnight forecast temperature mean | `sensor.overnight_forecast_temp_mean`          | Yes                                      |
| Overnight forecast humidity mean    | `sensor.overnight_forecast_humidity_mean`      | No: cooling zone falls back to temp-only |
| Solcast forecast for tomorrow (kWh) | `sensor.solcast_pv_forecast_forecast_tomorrow` | No: heating zone falls back to temp-only |
| Battery state of charge (%)         | the unsuffixed `byd…state_of_charge` sensor    | Yes                                      |
| Battery minimum state of charge (%) | `byd…soc_minimum`                              | Yes                                      |
| Battery capacity (kWh)              | —                                              | Typed in, not a sensor                   |

Keep all five in long-term statistics so past runs can be reconstructed (gotcha #6 in `CLAUDE.md`).
The two overnight forecast sensors are template sensors you add yourself: see [Home Assistant template sensors](../../docs/TEMPLATE_SENSORS.md).
Solcast may be reported in kWh, Wh or MWh, and a missing unit is taken as kWh.
The sensors and capacity can be changed later under the integration's **Configure** option.

## Install

Installing this does not touch an existing export chain: nothing reads the new entities until an automation of yours does.

1. In Home Assistant, open **Settings → Marketplace** (HACS before Home Assistant 2026.11), then the three-dot menu, then **Custom repositories**.
2. Add `https://github.com/hastarin/ha-safe-export` (or your fork) with type **Integration**.
3. Find **Safe Export** in the Marketplace, install it, and restart Home Assistant.
   Every update to the integration also needs a full restart.
4. Go to **Settings → Devices & services → Add integration → Safe Export**, then pick the five sensors and enter the battery capacity.
5. Press **Run now** once and check that `sensor.safe_export_detail` shows a zone and every input you picked.

## Forking and retraining

All model coefficients live in [`coefficients.json`](coefficients.json).
After retraining with `tools/retrain.py`, replace the values in that one file.
In this repo the same numbers are also kept in `config/config.yaml` and `tests/conftest.py`; `tests/test_sync.py` fails if they drift.

`model.py` here is a byte-for-byte copy of `src/model.py`, because Home Assistant loads this folder without the rest of the repo.
After changing `src/model.py`, copy it over this file; `tests/test_sync.py` fails until you do.

## Tests

The integration tests in `tests_ha/` use `pytest-homeassistant-custom-component`, which pins a Home Assistant release.
That release needs Python 3.14 and does not run on Windows, so use Linux or WSL and a separate venv:

```bash
uv venv ~/.venvs/ha-safe-export --python 3.14
VIRTUAL_ENV=~/.venvs/ha-safe-export uv pip install -e ".[ha]"
CONSTRAINTS=$(~/.venvs/ha-safe-export/bin/python -c 'import homeassistant, pathlib; print(pathlib.Path(homeassistant.__file__).with_name("package_constraints.txt"))')
VIRTUAL_ENV=~/.venvs/ha-safe-export uv pip install -e ".[ha]" -c "$CONSTRAINTS"
~/.venvs/ha-safe-export/bin/python -m pytest tests_ha
```

The second install holds dependencies to the versions that Home Assistant release ships, as CI does.
Run both again after the harness version changes.

In the main project venv `pytest tests_ha` skips every module.
CI runs these tests in their own job.
