"""Tests for tools/backtest.py — pure economics functions (issue #8, audit T4).

Functions under test take an explicit `BacktestParams` rather than reading
module globals, so every test here builds its own params rather than relying
on the module defaults — this also makes the hand-computed expected values in
each test comment self-contained and independent of future default changes.
"""

from datetime import date

import pytest

import tools.backtest as bt

# ---------------------------------------------------------------------------
# BacktestParams.from_config()
# ---------------------------------------------------------------------------


def test_backtest_params_from_config_mirrors_config(test_cfg):
    """Params derived from Config must mirror it exactly — predict() reads the
    same Config, so any divergence would score the model against a different
    battery than the one it decided with."""
    params = bt.BacktestParams.from_config(
        test_cfg, start=date(2025, 5, 11), end=date(2026, 5, 10)
    )
    assert params.battery_wh == test_cfg.battery_capacity_wh
    assert params.hard_floor_frac == test_cfg.battery_reserve_fraction
    assert params.export_rate == test_cfg.backtest.export_rate_per_kwh
    assert params.buyback_rate == test_cfg.backtest.buyback_rate_per_kwh
    assert params.wear_cost_per_kwh == test_cfg.backtest.wear_cost_per_kwh
    assert params.absence_periods == test_cfg.absence_periods
    assert params.start == date(2025, 5, 11)
    assert params.end == date(2026, 5, 10)
    # soft floor = config hard floor + the documented default margin
    assert params.soft_floor_frac == pytest.approx(
        test_cfg.battery_reserve_fraction + bt.DEFAULT_SOFT_FLOOR_MARGIN
    )


def test_backtest_params_is_absence_matches_config(test_cfg):
    params = bt.BacktestParams.from_config(
        test_cfg, start=date(2025, 5, 11), end=date(2026, 5, 10)
    )
    # Boundary days around the fixture's absence period (2025-09-28..2025-11-03).
    for d in (date(2025, 9, 27), date(2025, 9, 28), date(2025, 11, 3), date(2025, 11, 4)):
        assert params.is_absence(d) == test_cfg.is_absence(d)


# ---------------------------------------------------------------------------
# season() / seasonal_confidence()
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("month,expected", [
    (1, "summer"), (2, "summer"), (3, "summer"),
    (4, "shoulder"), (5, "shoulder"),
    (6, "winter"), (7, "winter"), (8, "winter"),
    (9, "shoulder"), (10, "shoulder"),
    (11, "summer"), (12, "summer"),
])
def test_season_all_months(month, expected):
    assert bt.season(date(2024, month, 15)) == expected


@pytest.mark.parametrize("month,expected", [
    (1, 0.75), (2, 0.75), (3, 0.75),
    (4, 0.90), (5, 0.90),
    (6, 0.95), (7, 0.95), (8, 0.95),
    (9, 0.90), (10, 0.90),
    (11, 0.75), (12, 0.75),
])
def test_seasonal_confidence_all_months(month, expected):
    assert bt.seasonal_confidence(date(2024, month, 15)) == expected


# ---------------------------------------------------------------------------
# one_year_before()
# ---------------------------------------------------------------------------


def test_one_year_before_normal_date():
    assert bt.one_year_before(date(2026, 7, 3)) == date(2025, 7, 3)


def test_one_year_before_leap_day_falls_back_to_feb_28():
    # 2024 is a leap year; 2023 is not, so replace(year=2023) on Feb 29 raises
    # ValueError and the fallback clamps to Feb 28.
    assert bt.one_year_before(date(2024, 2, 29)) == date(2023, 2, 28)


# ---------------------------------------------------------------------------
# adjusted_soc()
# ---------------------------------------------------------------------------


def test_adjusted_soc_full_charge_adjustment():
    # max_soc 90 + soc 80 -> 80 + (100-90) = 90
    row = {"soc_at_6pm": 80.0, "max_soc_prev_daylight": 90.0}
    assert bt.adjusted_soc(row) == 90.0


def test_adjusted_soc_caps_at_100():
    # max_soc 50 + soc 95 -> 95 + (100-50) = 145, capped to 100
    row = {"soc_at_6pm": 95.0, "max_soc_prev_daylight": 50.0}
    assert bt.adjusted_soc(row) == 100.0


def test_adjusted_soc_max_soc_none_passthrough():
    row = {"soc_at_6pm": 72.0, "max_soc_prev_daylight": None}
    assert bt.adjusted_soc(row) == 72.0


def test_adjusted_soc_max_soc_already_100_passthrough():
    row = {"soc_at_6pm": 65.0, "max_soc_prev_daylight": 100.0}
    assert bt.adjusted_soc(row) == 65.0


# ---------------------------------------------------------------------------
# baseline_trough_soc()
# ---------------------------------------------------------------------------


@pytest.fixture
def params_13800() -> "bt.BacktestParams":
    return bt.BacktestParams(battery_wh=13800.0)


def test_baseline_trough_soc_evening_export_add_back(params_13800):
    # soc_used == soc_at_6pm (no full-charge delta); evening export of 690 Wh
    # adds back 690/13800*100 = 5.0 points.
    row = {"soc_at_6pm": 80.0, "min_soc_overnight": 30.0, "evening_grid_export_wh": 690.0}
    assert bt.baseline_trough_soc(row, soc_used=80.0, params=params_13800) == pytest.approx(35.0)


def test_baseline_trough_soc_full_charge_delta_shift(params_13800):
    # soc_used 85 vs soc_at_6pm 70 -> delta 15 points shifts the trough up;
    # no evening export.
    row = {"soc_at_6pm": 70.0, "min_soc_overnight": 20.0, "evening_grid_export_wh": 0.0}
    assert bt.baseline_trough_soc(row, soc_used=85.0, params=params_13800) == pytest.approx(35.0)


def test_baseline_trough_soc_caps_at_100(params_13800):
    # 95 + 0 + 1380/13800*100 (=10) = 105, capped to 100.
    row = {"soc_at_6pm": 90.0, "min_soc_overnight": 95.0, "evening_grid_export_wh": 1380.0}
    assert bt.baseline_trough_soc(row, soc_used=90.0, params=params_13800) == pytest.approx(100.0)


def test_baseline_trough_soc_missing_evening_export_defaults_zero(params_13800):
    row = {"soc_at_6pm": 50.0, "min_soc_overnight": 40.0}
    assert bt.baseline_trough_soc(row, soc_used=50.0, params=params_13800) == pytest.approx(40.0)


# ---------------------------------------------------------------------------
# accum_night()
# ---------------------------------------------------------------------------
# All cases below use the econ fixture's params: battery_wh=10000,
# hard floor 10%, soft floor 20%, export_rate=0.15, buyback_rate=0.28.


@pytest.fixture
def econ() -> "bt.BacktestParams":
    return bt.BacktestParams(
        battery_wh=10000.0,
        hard_floor_frac=0.10,
        soft_floor_margin=0.10,  # soft floor = 0.20
        export_rate=0.15,
        buyback_rate=0.28,
    )


def _run(export_wh: float, trough_soc: float, params: "bt.BacktestParams") -> dict:
    monthly: dict = {}
    bt.ensure_month(monthly, "2026-01")
    bt.accum_night(monthly, "2026-01", export_wh=export_wh, trough_soc=trough_soc, params=params)
    return monthly["2026-01"]


def test_accum_night_no_breach(econ):
    # trough 50%, export 2000 Wh -> sim_trough 50 - 2000/10000*100 = 30%, still
    # above the 10% hard floor. base_breach=0, sim_breach=0 -> shortfall 0.
    # perfect_export = (50-20)/100*10000 = 3000 Wh.
    # revenue = 2000/1000*0.15 = 0.30
    # opportunity = (3000-2000)/1000*0.15 = 0.15
    # perfect_net = 3000/1000*0.15 = 0.45
    m = _run(export_wh=2000.0, trough_soc=50.0, params=econ)
    assert m["revenue"] == pytest.approx(0.30)
    assert m["shortfall"] == pytest.approx(0.0)
    assert m["opportunity"] == pytest.approx(0.15)
    assert m["perfect_net"] == pytest.approx(0.45)
    assert m["nights"] == 1


def test_accum_night_export_caused_breach(econ):
    # trough 15% (above hard floor 10, so base_breach=0). Export 1000 Wh pushes
    # sim_trough to 15 - 1000/10000*100 = 5%, i.e. 5 points below the hard
    # floor -> sim_breach = 5/100*10000 = 500 Wh, all export-caused.
    # revenue = 1000/1000*0.15 = 0.15
    # shortfall = 500/1000*0.28 = 0.14
    # perfect_export = max(0, (15-20)/100*10000) = 0 (trough below soft floor)
    # opportunity = max(0, (0-1000)/1000)*0.15 = 0
    # perfect_net = 0
    m = _run(export_wh=1000.0, trough_soc=15.0, params=econ)
    assert m["revenue"] == pytest.approx(0.15)
    assert m["shortfall"] == pytest.approx(0.14)
    assert m["opportunity"] == pytest.approx(0.0)
    assert m["perfect_net"] == pytest.approx(0.0)


def test_accum_night_already_breached_baseline_zero_export(econ):
    # trough 8% (below hard floor 10, already breached with no export).
    # base_breach = (10-8)/100*10000 = 200. sim_breach with export_wh=0 is the
    # same 200 -> shortfall = max(0, 200-200) = 0, not blamed on export.
    m = _run(export_wh=0.0, trough_soc=8.0, params=econ)
    assert m["shortfall"] == pytest.approx(0.0)
    assert m["revenue"] == pytest.approx(0.0)
    assert m["perfect_net"] == pytest.approx(0.0)


def test_accum_night_already_breached_baseline_small_export_charges_extra_only(econ):
    # Same trough 8% (base_breach=200 Wh), now export 200 Wh ->
    # sim_trough = 8 - 200/10000*100 = 6%, sim_breach = (10-6)/100*10000 = 400.
    # shortfall = max(0, 400-200) = 200 Wh -- only the extra 2-point breach.
    # revenue = 200/1000*0.15 = 0.03
    # shortfall_cost = 200/1000*0.28 = 0.056
    m = _run(export_wh=200.0, trough_soc=8.0, params=econ)
    assert m["revenue"] == pytest.approx(0.03)
    assert m["shortfall"] == pytest.approx(0.056)
    assert m["perfect_net"] == pytest.approx(0.0)


def test_accum_night_perfect_export_drains_exactly_to_soft_floor(econ):
    # trough 50%, perfect_export = (50-20)/100*10000 = 3000 Wh. Exporting
    # exactly that much should leave sim_trough at the soft floor (20%) with
    # no shortfall.
    m = _run(export_wh=3000.0, trough_soc=50.0, params=econ)
    assert m["shortfall"] == pytest.approx(0.0)
    assert m["perfect_net"] == pytest.approx(0.45)  # 3000/1000*0.15


def test_accum_night_perfect_export_zero_when_trough_below_soft_floor(econ):
    # trough 15% is below the soft floor (20%), so there's no cushion left to
    # call "perfect" -> perfect_export = 0 regardless of export_wh.
    m = _run(export_wh=0.0, trough_soc=15.0, params=econ)
    assert m["perfect_net"] == pytest.approx(0.0)


def test_accum_night_wear_cost_zero_when_unset(econ):
    # econ fixture doesn't set wear_cost_per_kwh -> wear columns stay 0, not None,
    # so callers can always sum/subtract them unconditionally.
    m = _run(export_wh=2000.0, trough_soc=50.0, params=econ)
    assert m["wear_cost"] == pytest.approx(0.0)
    assert m["perfect_wear_cost"] == pytest.approx(0.0)


def test_accum_night_wear_cost_charged_on_export_and_perfect_export():
    # battery_wh=10000, hard floor 10%, soft floor 20%, export_rate=0.10,
    # wear_cost_per_kwh=0.305 (the $13k/42.69MWh throughput-warranty figure).
    # trough 50%: export 2000 Wh, perfect_export = (50-20)/100*10000 = 3000 Wh.
    # wear_cost = 2000/1000*0.305 = 0.61; perfect_wear_cost = 3000/1000*0.305 = 0.915.
    params = bt.BacktestParams(
        battery_wh=10000.0, hard_floor_frac=0.10, soft_floor_margin=0.10,
        export_rate=0.10, buyback_rate=0.33, wear_cost_per_kwh=0.305,
    )
    m = _run(export_wh=2000.0, trough_soc=50.0, params=params)
    assert m["wear_cost"] == pytest.approx(0.61)
    assert m["perfect_wear_cost"] == pytest.approx(0.915)
    # Revenue at $0.10/kWh (0.20) doesn't cover wear cost (0.61) -- the point of
    # this whole scenario: wear-adjusted net is negative even with zero shortfall.
    assert m["revenue"] - m["shortfall"] - m["wear_cost"] == pytest.approx(0.20 - 0.61)


# ---------------------------------------------------------------------------
# _capture()
# ---------------------------------------------------------------------------


def test_capture_undefined_when_no_opportunity():
    text, cls, sort = bt._capture(net=0.0, perfect_net=0.0)
    assert text == "—"
    assert cls == ""
    assert sort == float("-inf")


def test_capture_normal_ratio_eff_low():
    text, cls, sort = bt._capture(net=50.0, perfect_net=100.0)
    assert text == "50.0%"
    assert cls == "eff-low"
    assert sort == pytest.approx(50.0)


def test_capture_normal_ratio_eff_mid():
    text, cls, sort = bt._capture(net=60.0, perfect_net=100.0)
    assert text == "60.0%"
    assert cls == "eff-mid"
    assert sort == pytest.approx(60.0)


def test_capture_normal_ratio_eff_high():
    text, cls, sort = bt._capture(net=70.0, perfect_net=100.0)
    assert text == "70.0%"
    assert cls == "eff-high"
    assert sort == pytest.approx(70.0)


def test_capture_over_100_percent():
    text, cls, sort = bt._capture(net=150.0, perfect_net=100.0)
    assert text == "150.0%"
    assert cls == "eff-high"
    assert sort == pytest.approx(150.0)


# ---------------------------------------------------------------------------
# build_registry() — scenario dispatch table (issue #38)
# ---------------------------------------------------------------------------

EXPECTED_SCENARIO_ORDER = [
    "A", "B", "H", "F", "G", "C", "D", "E", "I1", "I2", "I3", "I4", "I5", "I6",
]
EXPECTED_MODEL_KEYS = {"A", "B", "F", "G", "H", "I1", "I2", "I3", "I4", "I5", "I6"}


@pytest.fixture
def seasonal_medians() -> dict[str, float]:
    return {"winter": 8000.0, "shoulder": 6000.0, "summer": 5000.0}


def test_build_registry_keys_are_unique_and_in_render_order(test_cfg, seasonal_medians):
    registry = bt.build_registry(test_cfg, seasonal_medians)
    keys = [s.key for s in registry]
    assert keys == EXPECTED_SCENARIO_ORDER
    assert len(set(keys)) == len(keys)


def test_build_registry_is_model_matches_expected_set(test_cfg, seasonal_medians):
    # is_model lives on each Scenario now, replacing the model-key tuple that
    # used to be repeated (and could drift) across three separate places.
    registry = bt.build_registry(test_cfg, seasonal_medians)
    model_keys = {s.key for s in registry if s.is_model}
    baseline_keys = {s.key for s in registry if not s.is_model}
    assert model_keys == EXPECTED_MODEL_KEYS
    assert baseline_keys == {"C", "D", "E"}


def test_build_registry_season_tags_only_on_b_f_e(test_cfg, seasonal_medians):
    registry = bt.build_registry(test_cfg, seasonal_medians)
    tagged = {s.key for s in registry if s.season_tag is not None}
    assert tagged == {"B", "F", "E"}


# ---------------------------------------------------------------------------
# Battery-side evening export, execution modes, clamp and floor (issue #74)
# ---------------------------------------------------------------------------
# A 15 Dec-shaped night on the 13.8 kWh battery: 4995 Wh grid export, 0 import,
# 3161 Wh evening PV, so the battery-side evening export is 1834 Wh.

DEC15 = {
    "soc_at_6pm": 100.0, "min_soc_overnight": 30.0,
    "evening_grid_export_wh": 4995.0, "evening_grid_import_wh": 0.0,
    "evening_solar_wh": 3161.0,
}


def test_battery_side_evening_export_subtracts_import_and_solar():
    assert bt.battery_side_evening_export_wh(DEC15) == pytest.approx(1834.0)


def test_battery_side_evening_export_floored_at_zero():
    # No-export night: the battery only covered load, which is not export.
    row = {"evening_grid_export_wh": 0.0, "evening_grid_import_wh": 40.0, "evening_solar_wh": 500.0}
    assert bt.battery_side_evening_export_wh(row) == 0.0


def test_battery_side_evening_export_falls_back_to_grid_export_without_columns():
    # Pre-1.8.0 rows lack the split; keep the old whole-export behaviour.
    assert bt.battery_side_evening_export_wh({"evening_grid_export_wh": 690.0}) == 690.0
    assert bt.battery_side_evening_export_wh({}) == 0.0


def test_baseline_trough_soc_adds_back_battery_side_only(params_13800):
    # 30 + 1834/13800*100 = 43.29, not 30 + 4995/13800*100 = 66.20.
    assert bt.baseline_trough_soc(DEC15, soc_used=100.0, params=params_13800) == pytest.approx(
        30.0 + 1834.0 / 13800.0 * 100.0
    )


def test_baseline_trough_soc_add_back_includes_conversion_loss():
    params = bt.BacktestParams(battery_wh=13800.0, conversion_loss_frac=0.035)
    assert bt.baseline_trough_soc(DEC15, soc_used=100.0, params=params) == pytest.approx(
        30.0 + 1834.0 * 1.035 / 13800.0 * 100.0
    )


def test_battery_drain_battery_execution_is_target():
    params = bt.BacktestParams(battery_wh=13800.0, execution="battery", conversion_loss_frac=0.035)
    assert bt.battery_drain_wh(4995.0, DEC15, 100.0, params) == pytest.approx(4995.0)


def test_battery_drain_grid_execution_nets_evening_pv_and_adds_loss():
    params = bt.BacktestParams(battery_wh=13800.0, execution="grid", conversion_loss_frac=0.035)
    assert bt.battery_drain_wh(4995.0, DEC15, soc_used=100.0, params=params) == pytest.approx(
        1834.0 * 1.035
    )


def test_battery_drain_grid_execution_zero_when_pv_covers_target():
    params = bt.BacktestParams(battery_wh=13800.0, execution="grid")
    assert bt.battery_drain_wh(2000.0, DEC15, soc_used=100.0, params=params) == 0.0


def test_battery_drain_clamped():
    params = bt.BacktestParams(battery_wh=13800.0, export_clamp_wh=6000.0)
    assert bt.battery_drain_wh(8000.0, DEC15, 100.0, params) == pytest.approx(6000.0)
    grid = bt.BacktestParams(battery_wh=13800.0, export_clamp_wh=6000.0, execution="grid")
    # Today's chain clamps the grid-measured target, then PV covers part of it.
    assert bt.battery_drain_wh(8000.0, DEC15, soc_used=100.0, params=grid) == pytest.approx(
        6000.0 - 3161.0
    )


def test_battery_drain_stops_at_export_floor_net_of_evening_load():
    # From 100 % to the 50 % floor is 6900 Wh; 1350 Wh of evening load also
    # comes off the battery before the stop, leaving 5550 Wh for export.
    params = bt.BacktestParams(
        battery_wh=13800.0, export_floor_frac=0.50, evening_load_wh=1350.0,
    )
    assert bt.battery_drain_wh(6000.0, DEC15, 100.0, params) == pytest.approx(5550.0)
    # Below the floor at 6pm: no export at all.
    assert bt.battery_drain_wh(6000.0, DEC15, soc_used=45.0, params=params) == 0.0


def test_battery_drain_floor_uses_the_nights_own_evening_load():
    # A measured 2500 Wh load with 600 Wh of evening PV leaves the battery
    # carrying 1900 Wh, in place of the fixed 1350: 6900 − 1900 = 5000 Wh.
    params = bt.BacktestParams(
        battery_wh=13800.0, export_floor_frac=0.50, evening_load_wh=1350.0,
    )
    row = {**DEC15, "evening_load_wh": 2500.0, "evening_solar_wh": 600.0}
    assert bt.evening_battery_load_wh(row, params) == pytest.approx(1900.0)
    assert bt.battery_drain_wh(6000.0, row, 100.0, params) == pytest.approx(5000.0)


def test_evening_battery_load_never_negative_and_falls_back_when_null():
    params = bt.BacktestParams(battery_wh=13800.0, evening_load_wh=1350.0)
    # Evening PV above the load: the battery carries none of it.
    sunny = {"evening_load_wh": 900.0, "evening_solar_wh": 3161.0}
    assert bt.evening_battery_load_wh(sunny, params) == 0.0
    # No measured load (gap, or a pre-1.9.0 dataset): the fixed parameter.
    assert bt.evening_battery_load_wh({**sunny, "evening_load_wh": None}, params) == 1350.0
    assert bt.evening_battery_load_wh({"evening_solar_wh": 0.0}, params) == 1350.0


def test_replay_grid_execution_reproduces_actual_trough():
    # Replaying the night's own grid target under grid execution must land on
    # the trough that actually happened: the add-back and the drain cancel.
    params = bt.BacktestParams(battery_wh=13800.0, execution="grid", conversion_loss_frac=0.035)
    base = bt.baseline_trough_soc(DEC15, soc_used=100.0, params=params)
    drain = bt.battery_drain_wh(4995.0, DEC15, soc_used=100.0, params=params)
    assert base - drain / 13800.0 * 100.0 == pytest.approx(DEC15["min_soc_overnight"])


def test_battery_execution_of_same_target_drains_evening_pv_more():
    # The same 4995 Wh target measured at the battery takes the 3161 Wh of
    # evening PV (plus loss) more out of the battery than today's chain did.
    base = bt.BacktestParams(battery_wh=13800.0, conversion_loss_frac=0.035)
    trough = bt.baseline_trough_soc(DEC15, soc_used=100.0, params=base)
    sim_battery = trough - bt.battery_drain_wh(4995.0, DEC15, 100.0, base) / 13800.0 * 100.0
    assert DEC15["min_soc_overnight"] - sim_battery == pytest.approx(
        (4995.0 - 1834.0 * 1.035) / 13800.0 * 100.0
    )


def test_backtest_params_from_config_execution_settings(test_cfg):
    import dataclasses
    cfg = dataclasses.replace(test_cfg, backtest=dataclasses.replace(
        test_cfg.backtest, export_clamp_wh=6000.0, export_floor_frac=0.5,
        execution="grid", conversion_loss_frac=0.035, evening_load_wh=1350.0,
    ))
    params = bt.BacktestParams.from_config(cfg, start=date(2026, 9, 1), end=date(2026, 12, 15))
    assert params.export_clamp_wh == 6000.0
    assert params.export_floor_frac == 0.5
    assert params.execution == "grid"
    assert params.conversion_loss_frac == 0.035
    assert params.evening_load_wh == 1350.0


def test_backtest_params_defaults_keep_old_execution():
    p = bt.BacktestParams()
    assert (p.export_clamp_wh, p.export_floor_frac, p.execution, p.conversion_loss_frac,
            p.evening_load_wh) == (None, None, "battery", 0.0, 0.0)


# ---------------------------------------------------------------------------
# Model inputs: the recorded live forecast where it exists, else BOM actuals
# ---------------------------------------------------------------------------


def test_model_inputs_prefers_recorded_forecast():
    row = {"bom_temp_mean": 14.0, "bom_humidity_mean": 70.0,
           "forecast_temp_mean": 18.5, "forecast_humidity_mean": 60.0}
    assert bt.model_inputs(row) == (18.5, 60.0, "forecast")


def test_model_inputs_falls_back_to_bom_when_forecast_incomplete():
    # Temp and humidity come from one source together, never mixed.
    row = {"bom_temp_mean": 14.0, "bom_humidity_mean": 70.0,
           "forecast_temp_mean": 18.5, "forecast_humidity_mean": None}
    assert bt.model_inputs(row) == (14.0, 70.0, "bom")
    bom_only = {"bom_temp_mean": 14.0, "bom_humidity_mean": 70.0}
    assert bt.model_inputs(bom_only) == (14.0, 70.0, "bom")


def _night(**kw) -> dict:
    row = {
        "soc_at_6pm": 100.0, "max_soc_prev_daylight": 100.0, "min_soc_overnight": 60.0,
        "bom_temp_mean": 12.0, "bom_humidity_mean": 70.0,
        "forecast_temp_mean": 24.0, "forecast_humidity_mean": 55.0,
        "solcast_forecast_tomorrow_wh": 30000.0, "consumption_wh": 9000.0,
        "evening_grid_export_wh": 0.0, "evening_grid_import_wh": 0.0, "evening_solar_wh": 0.0,
    }
    row.update(kw)
    return row


def test_run_model_scenario_decides_on_forecast_inputs(test_cfg):
    from src.model import PredictInputs, predict
    d = date(2026, 12, 1)
    rows = {d.isoformat(): _night()}
    params = bt.BacktestParams(battery_wh=test_cfg.battery_capacity_wh, start=d, end=d)
    monthly = bt.run_model_scenario(rows, test_cfg, params, seasonal=False)

    def target(temp, hum):
        inp = PredictInputs(soc_at_6pm=100.0, bom_temp_mean=temp, bom_humidity_mean=hum,
                            solcast_forecast_tomorrow_wh=30000.0, confidence=0.90)
        return predict(inp, test_cfg).safe_export_wh
    # The fixture's two sources sit in different zones, so they give different targets.
    assert target(24.0, 55.0) != pytest.approx(target(12.0, 70.0))
    expected = target(24.0, 55.0) / 1000 * params.export_rate
    assert monthly["2026-12"]["revenue"] == pytest.approx(expected)


def test_input_source_counts_by_month_follow_absence_proxy():
    rows = {
        "2026-05-31": _night(forecast_temp_mean=None, forecast_humidity_mean=None),
        "2026-06-01": _night(),
        "2026-06-02": _night(),
        "2025-06-03": _night(forecast_temp_mean=None, forecast_humidity_mean=None),
    }
    from src.config import AbsencePeriod
    params = bt.BacktestParams(
        start=date(2026, 5, 31), end=date(2026, 6, 4),
        absence_periods=[AbsencePeriod(start=date(2026, 6, 3), end=date(2026, 6, 3))],
    )
    # 06-03 is proxied to 2025-06-03 (BOM only); 06-04 has no row and is skipped.
    assert bt.input_source_counts(rows, params) == {
        "2026-05": {"forecast": 0, "bom": 1},
        "2026-06": {"forecast": 2, "bom": 1},
    }


def test_load_rows_keeps_forecast_only_nights(tmp_path):
    import sqlite3
    db = tmp_path / "ds.db"
    conn = sqlite3.connect(db)
    cols = ("date", "soc_at_6pm", "min_soc_overnight", "max_soc_prev_daylight", "bom_temp_mean",
            "bom_humidity_mean", "forecast_temp_mean", "forecast_humidity_mean",
            "solcast_forecast_tomorrow_wh", "consumption_wh", "evening_grid_export_wh",
            "evening_grid_import_wh", "evening_solar_wh", "evening_load_wh", "data_gap")
    conn.execute(f"CREATE TABLE daily_observations ({', '.join(cols)})")
    vals = [
        ("2026-06-01", 90, 40, 100, None, None, 15.0, 70.0, 20000, 9000, 0, 0, 0, 1500, 0),
        ("2026-06-02", 90, 40, 100, None, None, None, None, 20000, 9000, 0, 0, 0, 1500, 0),
    ]
    conn.executemany(f"INSERT INTO daily_observations VALUES ({', '.join('?' * len(cols))})", vals)
    conn.commit()
    conn.close()
    rows = bt.load_rows(str(db))
    assert list(rows) == ["2026-06-01"]
    assert rows["2026-06-01"]["forecast_temp_mean"] == 15.0
    assert rows["2026-06-01"]["evening_load_wh"] == 1500


def test_input_source_summary_names_counts_and_month_ranges():
    counts = {
        "2026-04": {"forecast": 0, "bom": 30},
        "2026-05": {"forecast": 0, "bom": 31},
        "2026-06": {"forecast": 29, "bom": 1},
        "2026-07": {"forecast": 31, "bom": 0},
    }
    assert bt.input_source_summary(counts) == (
        "Model inputs: recorded forecast on 60 nights (2026-06 to 2026-07); "
        "BOM actuals on 62 nights (2026-04 to 2026-06)"
    )


def test_build_json_reports_input_sources():
    counts = {"2026-06": {"forecast": 29, "bom": 1}}
    out = bt.build_json({}, [], input_counts=counts)
    assert out["model_inputs"] == {"by_month": counts, "forecast": 29, "bom": 1}
