"""Runtime settings. Defaults live here; override them with GEOSENTRY_* environment variables."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

DASHBOARD_DIR = Path(__file__).resolve().parent.parent

# Where readings come from: "sim" = the synthetic flume run (geosentry/simulator.py), "lorawan" = the T-Beam's
# uplinks as decoded by ChirpStack and published on MQTT (geosentry/lorawan.py; the Pi's service uses this).
SOURCES = ("sim", "lorawan")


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
    """The node's own buzzer thresholds, copied from hardware/sensor-node/node/config.h (branch
    feature/lorawan-gateway). Keep the two in sync."""

    soil_wet_raw: int = 1500  # SOIL_WET_RAW: buzzer when the raw soil reading drops below this
    tilt_warn_deg: float = 5.0  # TILT_WARN_DEG: change from the baseline on roll or pitch
    vib_warn_count: int = 5  # VIB_WARN_COUNT: SW-420 pulses per sample interval


@dataclass(frozen=True)
class Settings:
    source: str = "sim"
    db_path: Path | None = None  # default: data/geosentry-<source>.db beside app.py
    host: str = "127.0.0.1"  # 0.0.0.0 serves other devices on the LAN (use it on the Pi)
    port: int = 5000
    # P(landslide) at or above: WARNING, SHAP runs, an alert is logged. None: the model's own alarm threshold.
    warn_threshold: float | None = None
    watch_threshold: float | None = None  # P(landslide) at or above: WATCH. None: half the warning level
    model_dir: Path | None = None  # default: model/ beside app.py, written by tools/export_model.py
    sim_interval_s: float = 2.0  # wall-clock seconds between simulated readings
    sim_speed: float = 1.0  # flume-run seconds simulated per wall-clock second
    # LoRaWAN source: ChirpStack's MQTT broker (Mosquitto on the Pi) and the node's uplink period.
    mqtt_host: str = "127.0.0.1"
    mqtt_port: int = 1883
    mqtt_topic: str = "application/+/device/+/event/up"
    mqtt_username: str | None = None
    mqtt_password: str | None = field(default=None, repr=False)
    uplink_interval_s: float = 15.0  # UPLINK_INTERVAL_MS in the node's config.h
    calibration: Calibration = field(default_factory=Calibration)
    edge: EdgeThresholds = field(default_factory=EdgeThresholds)

    def __post_init__(self) -> None:
        if self.source not in SOURCES:
            raise ValueError(f"unknown source {self.source!r}; choose one of {SOURCES}")
        for name in ("warn_threshold", "watch_threshold"):
            value = getattr(self, name)
            if value is not None and not 0.0 < value < 1.0:
                raise ValueError(f"{name} must be between 0 and 1")
        if self.sim_interval_s <= 0 or self.sim_speed <= 0 or self.uplink_interval_s <= 0:
            raise ValueError("sim_interval_s, sim_speed and uplink_interval_s must be positive")
        if not 0 < self.mqtt_port < 65536:
            raise ValueError("mqtt_port must be 1..65535")

    @property
    def database(self) -> Path:
        return self.db_path or DASHBOARD_DIR / "data" / f"geosentry-{self.source}.db"

    @property
    def sample_interval_s(self) -> float:
        """How often a reading is expected; the pages use it to notice a silent node and gaps in the charts."""
        return self.uplink_interval_s if self.source == "lorawan" else self.sim_interval_s

    def thresholds(self, model_threshold: float) -> tuple[float, float]:
        """(watch, warning). Warning defaults to the model's alarm threshold, watch to half of the warning level."""
        warn = self.warn_threshold if self.warn_threshold is not None else model_threshold
        watch = self.watch_threshold if self.watch_threshold is not None else warn / 2
        if not 0.0 < watch < warn < 1.0:
            raise ValueError(f"thresholds must satisfy 0 < watch ({watch}) < warning ({warn}) < 1")
        return watch, warn

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> Settings:
        names = {
            "SOURCE": ("source", str),
            "DB": ("db_path", Path),
            "HOST": ("host", str),
            "PORT": ("port", int),
            "WARN_THRESHOLD": ("warn_threshold", float),
            "WATCH_THRESHOLD": ("watch_threshold", float),
            "MODEL_DIR": ("model_dir", Path),
            "SIM_INTERVAL": ("sim_interval_s", float),
            "SIM_SPEED": ("sim_speed", float),
            "MQTT_HOST": ("mqtt_host", str),
            "MQTT_PORT": ("mqtt_port", int),
            "MQTT_TOPIC": ("mqtt_topic", str),
            "MQTT_USERNAME": ("mqtt_username", str),
            "MQTT_PASSWORD": ("mqtt_password", str),
            "UPLINK_INTERVAL": ("uplink_interval_s", float),
        }
        kwargs = {}
        for name, (attr, cast) in names.items():
            raw = env.get(f"GEOSENTRY_{name}", "").strip()
            if raw:
                kwargs[attr] = cast(raw)
        return cls(**kwargs)
