"""The integration's predictor against src/model.py and the coefficients file.

The bundled model.py is byte-identical to src/model.py (tests/test_sync.py), so
these tests check the wrapper around it: unit conversions, the four confidence
levels, rounding of the published Wh, and failing closed.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from custom_components.safe_export.predictor import (
    CONFIDENCE_LEVELS,
    MODEL_KEYS,
    ModelInputs,
    _round_half_up,
    load_coefficients,
    run_prediction,
)
from src.config import ModelConfig
from src.model import PredictInputs, predict

NOW = datetime(2026, 11, 7, 7, 0, tzinfo=UTC)
BATTERY_KWH = 13.8
LEVELS = tuple(CONFIDENCE_LEVELS)


def _cases() -> list[ModelInputs]:
    """Realistic live inputs: 0.1 °C temperatures and whole-percent SoC."""
    return [
        ModelInputs(t / 10, humidity, solcast, float(soc), min_soc)
        for t in range(0, 351, 3)
        for soc in range(15, 101, 5)
        for min_soc in (10.0, 20.0)
        for solcast in (None, 32.07)
        for humidity in (None, 63.0)
    ]


def _canonical(inputs: ModelInputs, confidence: float):
    """src/model.py's predict() for the same inputs, with SI units as it expects them."""
    cfg = SimpleNamespace(
        battery_capacity_wh=BATTERY_KWH * 1000.0,
        # Deliberately not the live floor: the floor must arrive through inputs.min_soc.
        battery_reserve_fraction=0.0,
        model=ModelConfig(**load_coefficients()),
    )
    return predict(
        PredictInputs(
            soc_at_6pm=inputs.soc,
            bom_temp_mean=inputs.temp,
            solcast_forecast_tomorrow_wh=(
                inputs.solcast_kwh * 1000.0 if inputs.solcast_kwh is not None else None
            ),
            bom_humidity_mean=inputs.humidity,
            min_soc=inputs.min_soc / 100.0,
            confidence=confidence,
        ),
        cfg,  # type: ignore[arg-type]  # duck-typed stand-in for src.config.Config
    )


def test_matches_src_predict_at_every_level() -> None:
    coefficients = load_coefficients()
    mismatches = []
    for inputs in _cases():
        result = run_prediction(inputs, coefficients, BATTERY_KWH, NOW)
        for level, confidence in CONFIDENCE_LEVELS.items():
            expected = _canonical(inputs, confidence)
            ours = result.detail[level]
            if (
                result.zone != expected.zone
                or ours["safe_export"] != _round_half_up(expected.safe_export_wh)
                or ours["consumption"] != round(expected.predicted_consumption_kwh, 3)
                or ours["buffer"] != round(expected.error_buffer_kwh, 3)
            ):
                mismatches.append((inputs, level, ours, expected))
        assert result.safe_export_wh == result.detail["p50"]["safe_export"]
    assert not mismatches, f"{len(mismatches)} differ, e.g. {mismatches[:3]}"


@pytest.mark.parametrize("missing", ["temp", "soc", "min_soc"])
def test_fails_closed_on_missing_required_input(missing: str) -> None:
    values = {"temp": 15.0, "humidity": 60.0, "solcast_kwh": 30.0, "soc": 80.0, "min_soc": 10.0}
    values[missing] = None
    result = run_prediction(ModelInputs(**values), load_coefficients(), BATTERY_KWH, NOW)
    assert result.zone == "error"
    assert result.safe_export_wh == 0
    assert missing in result.detail["reason"]
    for level in LEVELS:
        assert result.detail[level]["safe_export"] == 0


def test_coefficients_cover_every_model_key() -> None:
    assert tuple(load_coefficients()) == MODEL_KEYS


@pytest.mark.parametrize(
    ("model", "match"),
    [
        ({k: 1.0 for k in MODEL_KEYS if k != "mild_p50"}, "missing"),
        ({**{k: 1.0 for k in MODEL_KEYS}, "surprise": 1.0}, "unexpected"),
        ({**{k: 1.0 for k in MODEL_KEYS}, "mild_p50": "6.8"}, "must be a number"),
        ({**{k: 1.0 for k in MODEL_KEYS}, "mild_p50": True}, "must be a number"),
    ],
)
def test_load_coefficients_rejects_bad_files(tmp_path: Path, model: dict, match: str) -> None:
    path = tmp_path / "coefficients.json"
    path.write_text(json.dumps({"model": model}), encoding="utf-8")
    with pytest.raises(ValueError, match=match):
        load_coefficients(path)


def test_round_half_up() -> None:
    # Python's round() rounds half to even; the integration rounds half up, as the
    # retired Node-RED flow's Math.round did, so published values stay continuous.
    # Finding model inputs whose export lands exactly on .5 Wh is impractical,
    # so check the helper directly.
    assert _round_half_up(2.5) == 3
    assert _round_half_up(3.5) == 4
    assert _round_half_up(0.0) == 0
    # A true half-Wh tie that float noise puts just below .5 still rounds up.
    assert _round_half_up(252.49999999999818) == 253
    assert _round_half_up(252.4999) == 252


def test_half_wh_tie_rounds_up() -> None:
    # 25 °C, no humidity, SoC 100 %, floor 10 %: P95 is exactly 252.5 Wh.
    inputs = ModelInputs(temp=25.0, humidity=None, solcast_kwh=None, soc=100.0, min_soc=10.0)
    result = run_prediction(inputs, load_coefficients(), BATTERY_KWH, NOW)
    assert result.detail["p95"]["safe_export"] == 253
