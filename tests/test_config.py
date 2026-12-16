"""Tests for src/config.py — config loading and the example template.

The example-config test guards the "schema evolved, example forgotten" regression
class: config.example.yaml must always load with the current required keys
(it shipped broken between model v1.4.0 and 2026-07-03 — missing warm_boundary_*).
"""

from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
import yaml

from src.config import load_config

EXAMPLE_CONFIG = Path("config/config.example.yaml")


def test_example_config_loads():
    cfg = load_config(EXAMPLE_CONFIG)
    assert cfg.battery_capacity_wh > 0
    assert 0.0 <= cfg.battery_reserve_fraction < 1.0
    assert isinstance(cfg.timezone, ZoneInfo)
    assert cfg.providers, "example must define at least one provider period"


def test_example_config_has_all_model_fields():
    # Every ModelConfig field must be present and numeric in the example —
    # a placeholder value is fine, a missing key is not.
    cfg = load_config(EXAMPLE_CONFIG)
    m = cfg.model
    assert m.warm_boundary_p50 > 0
    assert m.warm_boundary_p50 <= m.warm_boundary_p75 <= m.warm_boundary_p90 <= m.warm_boundary_p95
    assert m.mild_p50 <= m.mild_p75 <= m.mild_p90 <= m.mild_p95
    assert m.heating_p95_buffer_kwh > 0
    assert m.cooling_p95_buffer_kwh > 0


def _write_config(tmp_path: Path, raw: dict) -> Path:
    config_path = tmp_path / "config.yaml"
    config_path.write_text(yaml.dump(raw), encoding="utf-8")
    return config_path


def test_missing_scalar_key_raises_value_error(tmp_path: Path):
    raw = yaml.safe_load(EXAMPLE_CONFIG.read_text(encoding="utf-8"))
    del raw["model"]["warm_boundary_p50"]
    config_path = _write_config(tmp_path, raw)

    with pytest.raises(ValueError) as exc_info:
        load_config(config_path)

    message = str(exc_info.value)
    assert str(config_path) in message
    assert "model.warm_boundary_p50" in message


def test_missing_section_raises_value_error(tmp_path: Path):
    raw = yaml.safe_load(EXAMPLE_CONFIG.read_text(encoding="utf-8"))
    del raw["model"]
    config_path = _write_config(tmp_path, raw)

    with pytest.raises(ValueError) as exc_info:
        load_config(config_path)

    message = str(exc_info.value)
    assert str(config_path) in message
    assert "model" in message


# ---------------------------------------------------------------------------
# BacktestConfig.wear_cost_per_kwh — opt-in wear-adjusted economics
# ---------------------------------------------------------------------------


def test_wear_cost_unset_by_default():
    # config.example.yaml doesn't set either wear-cost key.
    cfg = load_config(EXAMPLE_CONFIG)
    assert cfg.backtest.battery_replacement_cost_aud is None
    assert cfg.backtest.battery_throughput_warranty_kwh is None
    assert cfg.backtest.wear_cost_per_kwh is None


def test_wear_cost_computed_when_both_keys_set(tmp_path: Path):
    raw = yaml.safe_load(EXAMPLE_CONFIG.read_text(encoding="utf-8"))
    raw["backtest"]["battery_replacement_cost_aud"] = 13000
    raw["backtest"]["battery_throughput_warranty_kwh"] = 42690
    config_path = _write_config(tmp_path, raw)

    cfg = load_config(config_path)
    assert cfg.backtest.battery_replacement_cost_aud == 13000.0
    assert cfg.backtest.battery_throughput_warranty_kwh == 42690.0
    assert cfg.backtest.wear_cost_per_kwh == pytest.approx(13000 / 42690)


def test_wear_cost_none_when_only_one_key_set(tmp_path: Path):
    # Half-configured is treated as unset, not a partial/garbage value.
    raw = yaml.safe_load(EXAMPLE_CONFIG.read_text(encoding="utf-8"))
    raw["backtest"]["battery_replacement_cost_aud"] = 13000
    config_path = _write_config(tmp_path, raw)

    cfg = load_config(config_path)
    assert cfg.backtest.wear_cost_per_kwh is None


# ---------------------------------------------------------------------------
# BacktestConfig execution settings (issue #74) — all off by default
# ---------------------------------------------------------------------------


def test_backtest_execution_settings_off_by_default():
    cfg = load_config(EXAMPLE_CONFIG)
    assert cfg.backtest.export_clamp_wh is None
    assert cfg.backtest.export_floor_frac is None
    assert cfg.backtest.execution == "battery"
    assert cfg.backtest.conversion_loss_frac == 0.0
    assert cfg.backtest.evening_load_wh == 0.0


def test_backtest_execution_settings_parsed(tmp_path: Path):
    raw = yaml.safe_load(EXAMPLE_CONFIG.read_text(encoding="utf-8"))
    raw["backtest"].update(
        export_clamp_wh=6000, export_floor_frac=0.5, execution="grid",
        conversion_loss_frac=0.035, evening_load_wh=1350,
    )
    cfg = load_config(_write_config(tmp_path, raw))
    assert cfg.backtest.export_clamp_wh == 6000.0
    assert cfg.backtest.export_floor_frac == 0.5
    assert cfg.backtest.execution == "grid"
    assert cfg.backtest.conversion_loss_frac == pytest.approx(0.035)
    assert cfg.backtest.evening_load_wh == 1350.0


def test_backtest_unknown_execution_raises(tmp_path: Path):
    raw = yaml.safe_load(EXAMPLE_CONFIG.read_text(encoding="utf-8"))
    raw["backtest"]["execution"] = "meter"
    with pytest.raises(ValueError, match="execution"):
        load_config(_write_config(tmp_path, raw))
