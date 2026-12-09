"""Runtime settings. Defaults live here; override them with GEOSENTRY_* environment variables."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

DASHBOARD_DIR = Path(__file__).resolve().parent.parent

# Where readings come from. "mqtt" (ChirpStack uplinks on the Pi) arrives with milestone M2.
SOURCES = ("sim",)


def _percent(raw: float, dry: float, wet: float) -> float:
    return min(100.0, max(0.0, (dry - raw) / (dry - wet) * 100.0))


@dataclass(frozen=True)
class Calibration:
    """Raw 12-bit ADC counts -> percent. Uncalibrated defaults: replace them with the section 3.5.1 results."""

    soil_adc_dry: int = 3200  # capacitive probe in dry soil (a lower raw value is wetter)
    soil_adc_wet: int = 1300  # probe in saturated soil
    rain_adc_dry: int = 4095  # FC-37 board dry
    rain_adc_wet: int = 1200  # FC-37 board fully wet

    def soil_percent(self, raw: float) -> float:
        return _percent(raw, self.soil_adc_dry, self.soil_adc_wet)

    def rain_percent(self, raw: float) -> float:
        return _percent(raw, self.rain_adc_dry, self.rain_adc_wet)


@dataclass(frozen=True)
class EdgeThresholds:
    """The node's own buzzer thresholds, copied from firmware/node/config.h. Keep the two in sync."""

    soil_wet_raw: int = 1500  # SOIL_WET_RAW: buzzer when the raw soil reading drops below this
    tilt_warn_deg: float = 5.0  # TILT_WARN_DEG: change from the baseline on roll or pitch
    vib_warn_count: int = 5  # VIB_WARN_COUNT: SW-420 pulses per sample interval


@dataclass(frozen=True)
class Settings:
    source: str = "sim"
    db_path: Path | None = None  # default: data/geosentry-<source>.db beside app.py
    host: str = "127.0.0.1"  # 0.0.0.0 serves other devices on the LAN (use it on the Pi)
    port: int = 5000
    warn_threshold: float = 0.50  # P(landslide) at or above: WARNING, SHAP runs, an alert is logged
    watch_threshold: float = 0.30  # P(landslide) at or above: WATCH
    sim_interval_s: float = 2.0  # wall-clock seconds between simulated readings
    sim_speed: float = 1.0  # flume-run seconds simulated per wall-clock second
    calibration: Calibration = field(default_factory=Calibration)
    edge: EdgeThresholds = field(default_factory=EdgeThresholds)

    def __post_init__(self) -> None:
        if self.source not in SOURCES:
            raise ValueError(f"source {self.source!r} is not available yet; choose one of {SOURCES}")
        if not 0.0 < self.watch_threshold < self.warn_threshold < 1.0:
            raise ValueError("thresholds must satisfy 0 < watch < warn < 1")
        if self.sim_interval_s <= 0 or self.sim_speed <= 0:
            raise ValueError("sim_interval_s and sim_speed must be positive")

    @property
    def database(self) -> Path:
        return self.db_path or DASHBOARD_DIR / "data" / f"geosentry-{self.source}.db"

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> Settings:
        names = {
            "SOURCE": ("source", str),
            "DB": ("db_path", Path),
            "HOST": ("host", str),
            "PORT": ("port", int),
            "WARN_THRESHOLD": ("warn_threshold", float),
            "WATCH_THRESHOLD": ("watch_threshold", float),
            "SIM_INTERVAL": ("sim_interval_s", float),
            "SIM_SPEED": ("sim_speed", float),
        }
        kwargs = {}
        for name, (attr, cast) in names.items():
            raw = env.get(f"GEOSENTRY_{name}", "").strip()
            if raw:
                kwargs[attr] = cast(raw)
        return cls(**kwargs)
