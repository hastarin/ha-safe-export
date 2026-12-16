"""Load and validate the installation-specific configuration from config.yaml."""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from datetime import date
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml


@dataclass
class ProviderPeriod:
    name: str
    start_date: date


@dataclass
class AbsencePeriod:
    start: date
    end: date

    def contains(self, d: date) -> bool:
        """True if d falls within the period (inclusive of both ends)."""
        return self.start <= d <= self.end


@dataclass
class SensorConfig:
    battery_soc: str
    pv: str
    load: str
    grid_import: str
    grid_export: str
    battery_charged: str
    battery_discharged: str
    outdoor_temp: str
    indoor_temp: str
    weather_temp: str
    weather_feels_like: str
    weather_rain: str
    weather_wind: str
    weather_gust: str
    weather_humidity: str
    solcast: str | None = None
    guests: str | None = None
    median_temp: str | None = None
    median_humidity: str | None = None
    forecast_temp: str | None = None
    forecast_humidity: str | None = None


EXECUTION_MODES = ("battery", "grid")


@dataclass
class BacktestConfig:
    export_rate_per_kwh: float = 0.15
    buyback_rate_per_kwh: float = 0.28
    # Both optional; wear-adjusted economics are opt-in (see wear_cost_per_kwh below).
    # Sourced from the battery's throughput warranty, not a cycle-count spec — BYD's
    # Battery-Box Premium warrants by cumulative kWh throughput, not cycles.
    battery_replacement_cost_aud: float | None = None
    battery_throughput_warranty_kwh: float | None = None
    # How a simulated export target drains the battery (issue #74). All off by
    # default, which reproduces the original backtest: the whole target comes off
    # the battery, with no clamp, no export floor and no conversion loss.
    # execution: "battery" (target measured at the battery, drain = target) or
    # "grid" (target measured at the grid meter, so evening PV covers part of it).
    export_clamp_wh: float | None = None
    export_floor_frac: float | None = None
    execution: str = "battery"
    conversion_loss_frac: float = 0.0
    # Evening load the battery also carries before the export floor stops the session.
    evening_load_wh: float = 0.0

    @property
    def wear_cost_per_kwh(self) -> float | None:
        """$/kWh of battery throughput (replacement cost ÷ warranted lifetime
        throughput), or None if either input is unset. This is the cost charged
        against every kWh discharged — export or self-consumption alike — so it
        prices what a kWh of *export* actually costs the battery, independent of
        the export/buyback tariff question `accum_night` otherwise scores.
        """
        cost = self.battery_replacement_cost_aud
        throughput = self.battery_throughput_warranty_kwh
        if cost is None or throughput is None:
            return None
        return cost / throughput


@dataclass
class ModelConfig:
    heating_intercept: float
    heating_b_temp: float
    heating_b_solcast: float
    heating_temp_only_intercept: float
    heating_temp_only_b_temp: float
    cooling_intercept: float
    cooling_b_temp: float
    cooling_b_humidity: float
    cooling_temp_only_intercept: float
    cooling_temp_only_b_temp: float
    mild_p50: float
    mild_p75: float
    mild_p90: float
    mild_p95: float
    warm_boundary_p50: float
    warm_boundary_p75: float
    warm_boundary_p90: float
    warm_boundary_p95: float
    heating_p95_buffer_kwh: float
    cooling_p95_buffer_kwh: float


@dataclass
class Config:
    battery_capacity_wh: float
    battery_reserve_fraction: float
    timezone: ZoneInfo
    sensors: SensorConfig
    providers: list[ProviderPeriod]
    model: ModelConfig
    absence_periods: list[AbsencePeriod] = field(default_factory=list)
    data_gap_dates: frozenset[date] = field(default_factory=frozenset)
    backtest: BacktestConfig = field(default_factory=BacktestConfig)

    def provider_for(self, d: date) -> str:
        """Return the provider name for a given date."""
        sorted_providers = sorted(self.providers, key=lambda p: p.start_date)
        current = sorted_providers[0].name
        for p in sorted_providers:
            if d >= p.start_date:
                current = p.name
        return current

    def is_absence(self, d: date) -> bool:
        return any(p.contains(d) for p in self.absence_periods)

    def is_data_gap(self, d: date) -> bool:
        return d in self.data_gap_dates

    @property
    def sensor_ids(self) -> dict[str, str | None]:
        """Return the sensor config as a dict for use in extract.py.

        Derived from `fields(SensorConfig)` rather than hand-listed, so adding a
        sensor field propagates here automatically — see issue #39. The dict keys
        are exactly the `SensorConfig` field names.
        """
        return {f.name: getattr(self.sensors, f.name) for f in fields(self.sensors)}


def _require_section(raw: dict, key: str, path: Path) -> dict:
    try:
        return raw[key]
    except KeyError:
        raise ValueError(f"{path}: missing required section {key}") from None


def _require(section: dict, key: str, path: Path, where: str = "") -> Any:
    try:
        return section[key]
    except KeyError:
        dotted = f"{where}.{key}" if where else key
        raise ValueError(f"{path}: missing required key {dotted}") from None


def load_config(path: Path) -> Config:
    """Load and validate config.yaml. Raises ValueError on missing required fields."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))

    battery = _require_section(raw, "battery", path)
    capacity_wh = float(_require(battery, "capacity_wh", path, "battery"))
    reserve_fraction = float(_require(battery, "reserve_fraction", path, "battery"))

    tz = ZoneInfo(_require(raw, "timezone", path))

    s = _require_section(raw, "sensors", path)

    def req_s(key: str) -> str:
        return _require(s, key, path, "sensors")

    sensors = SensorConfig(
        battery_soc=req_s("battery_soc"),
        pv=req_s("pv"),
        load=req_s("load"),
        grid_import=req_s("grid_import"),
        grid_export=req_s("grid_export"),
        battery_charged=req_s("battery_charged"),
        battery_discharged=req_s("battery_discharged"),
        outdoor_temp=req_s("outdoor_temp"),
        indoor_temp=req_s("indoor_temp"),
        weather_temp=req_s("weather_temp"),
        weather_feels_like=req_s("weather_feels_like"),
        weather_rain=req_s("weather_rain"),
        weather_wind=req_s("weather_wind"),
        weather_gust=req_s("weather_gust"),
        weather_humidity=req_s("weather_humidity"),
        solcast=s.get("solcast") or None,
        guests=s.get("guests") or None,
        median_temp=s.get("median_temp") or None,
        median_humidity=s.get("median_humidity") or None,
        forecast_temp=s.get("forecast_temp") or None,
        forecast_humidity=s.get("forecast_humidity") or None,
    )

    providers_raw = _require(raw, "providers", path)
    providers = [
        ProviderPeriod(name=p["name"], start_date=date.fromisoformat(p["start_date"]))
        for p in providers_raw
    ]
    if not providers:
        raise ValueError("config.yaml must define at least one provider period")

    absence_periods = [
        AbsencePeriod(start=date.fromisoformat(a["start"]), end=date.fromisoformat(a["end"]))
        for a in (raw.get("absence_periods") or [])
    ]

    data_gap_dates = frozenset(
        date.fromisoformat(d) for d in (raw.get("data_gap_dates") or [])
    )

    backtest_raw = raw.get("backtest") or {}
    replacement_cost = backtest_raw.get("battery_replacement_cost_aud")
    throughput_warranty = backtest_raw.get("battery_throughput_warranty_kwh")
    clamp = backtest_raw.get("export_clamp_wh")
    floor = backtest_raw.get("export_floor_frac")
    execution = str(backtest_raw.get("execution", "battery"))
    if execution not in EXECUTION_MODES:
        raise ValueError(
            f"{path}: backtest.execution must be one of {', '.join(EXECUTION_MODES)}, "
            f"got {execution!r}"
        )
    backtest = BacktestConfig(
        export_clamp_wh=float(clamp) if clamp is not None else None,
        export_floor_frac=float(floor) if floor is not None else None,
        execution=execution,
        conversion_loss_frac=float(backtest_raw.get("conversion_loss_frac", 0.0)),
        evening_load_wh=float(backtest_raw.get("evening_load_wh", 0.0)),
        export_rate_per_kwh=float(backtest_raw.get("export_rate_per_kwh", 0.15)),
        buyback_rate_per_kwh=float(backtest_raw.get("buyback_rate_per_kwh", 0.28)),
        battery_replacement_cost_aud=(
            float(replacement_cost) if replacement_cost is not None else None
        ),
        battery_throughput_warranty_kwh=(
            float(throughput_warranty) if throughput_warranty is not None else None
        ),
    )

    m = _require_section(raw, "model", path)

    def req_m(key: str) -> float:
        return float(_require(m, key, path, "model"))

    model = ModelConfig(
        heating_intercept=req_m("heating_intercept"),
        heating_b_temp=req_m("heating_b_temp"),
        heating_b_solcast=req_m("heating_b_solcast"),
        heating_temp_only_intercept=req_m("heating_temp_only_intercept"),
        heating_temp_only_b_temp=req_m("heating_temp_only_b_temp"),
        cooling_intercept=req_m("cooling_intercept"),
        cooling_b_temp=req_m("cooling_b_temp"),
        cooling_b_humidity=req_m("cooling_b_humidity"),
        cooling_temp_only_intercept=req_m("cooling_temp_only_intercept"),
        cooling_temp_only_b_temp=req_m("cooling_temp_only_b_temp"),
        mild_p50=req_m("mild_p50"),
        mild_p75=req_m("mild_p75"),
        mild_p90=req_m("mild_p90"),
        mild_p95=req_m("mild_p95"),
        warm_boundary_p50=req_m("warm_boundary_p50"),
        warm_boundary_p75=req_m("warm_boundary_p75"),
        warm_boundary_p90=req_m("warm_boundary_p90"),
        warm_boundary_p95=req_m("warm_boundary_p95"),
        heating_p95_buffer_kwh=req_m("heating_p95_buffer_kwh"),
        cooling_p95_buffer_kwh=req_m("cooling_p95_buffer_kwh"),
    )

    return Config(
        battery_capacity_wh=capacity_wh,
        battery_reserve_fraction=reserve_fraction,
        timezone=tz,
        sensors=sensors,
        providers=providers,
        model=model,
        absence_periods=absence_periods,
        data_gap_dates=data_gap_dates,
        backtest=backtest,
    )
