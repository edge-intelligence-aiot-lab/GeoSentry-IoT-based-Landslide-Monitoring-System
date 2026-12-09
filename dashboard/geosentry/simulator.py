"""Synthetic flume run. SIMULATED DATA: every row it produces is stored with source='simulated', and the
dashboard shows a "Simulated data" badge while it runs.

One run follows the physical test in manuscript 3.4.4: dry bed -> pump rainfall -> the soil saturates -> the
slope creeps -> failure -> the bed is reset. Values are generated in engineering units, then converted back to
the raw ADC counts and Euler angles the T-Beam sends, so the real validation and feature code is exercised.
The simulator also reports the rainfall since the run started, in mm, which the real node cannot measure yet
(it has no rain gauge). The physics is illustrative only and is not calibrated against the flume.
"""

from __future__ import annotations

import logging
import math
import random
import threading
import time
from collections.abc import Callable

from .config import Settings
from .telemetry import FLAG_BUZZER_ON, Reading, angle_delta, utc_now

log = logging.getLogger(__name__)

# (phase, seconds) for one run at sim_speed 1.
PHASES = (("dry", 30.0), ("rainfall", 120.0), ("creep", 60.0), ("failure", 20.0), ("reset", 30.0))
RUN_SECONDS = sum(seconds for _, seconds in PHASES)
BED_ROLL, BED_PITCH, BED_YAW = 1.2, 24.0, 181.0  # node orientation on the inclined bed, degrees
G = 9.81
FULL_RAIN_SECONDS = 180.0  # seconds of pumping at full intensity that bring the run's total rainfall


def _poisson(rng: random.Random, lam: float) -> int:
    """Knuth's method; fine for the small rates used here."""
    if lam <= 0:
        return 0
    limit, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= limit:
            return k
        k += 1


def _adc(value: float) -> int:
    return min(4095, max(0, round(value)))


class FlumeSimulator:
    def __init__(self, settings: Settings, node_id: str = "N1", seed: int | None = None) -> None:
        self.settings = settings
        self.node_id = node_id
        self.rng = random.Random(seed)
        self.seq = 0
        self._start_run()

    def _start_run(self) -> None:
        rng = self.rng
        self.t = 0.0
        self.soil_dry = rng.uniform(27.0, 33.0)
        self.soil = self.soil_dry
        self.rain = 0.0
        self.tilt = 0.0
        self.soil_peak = rng.uniform(86.0, 95.0)
        self.rain_peak = rng.uniform(60.0, 85.0)
        self.rain_total = rng.uniform(220.0, 280.0)  # mm after FULL_RAIN_SECONDS of pumping
        self.rain_mm = 0.0
        self.creep = rng.uniform(0.0010, 0.0015)  # deg/s^2: creep accelerates before failure
        self.failure_tilt = rng.uniform(11.0, 15.0)
        self.tilt_at_failure: float | None = None

    def phase(self) -> tuple[str, float]:
        """The current phase and the seconds spent in it."""
        t = self.t
        for name, seconds in PHASES:
            if t < seconds:
                return name, t
            t -= seconds
        return PHASES[-1][0], PHASES[-1][1]

    def step(self, dt: float) -> Reading:
        """Advance the run by dt scenario seconds and return the reading the node would send."""
        self.t += dt
        if self.t >= RUN_SECONDS:
            self._start_run()
        name, u = self.phase()
        vib = 0
        if name == "dry":
            rain_target, soil_target, tau = 0.0, self.soil_dry, 60.0
        elif name == "rainfall":
            rain_target, soil_target, tau = self.rain_peak * min(1.0, u / 15.0), self.soil_peak, 35.0
            self.tilt = 0.0006 * u  # settling under the weight of the added water
        elif name == "creep":
            rain_target, soil_target, tau = self.rain_peak, self.soil_peak, 35.0
            self.tilt = 0.072 + self.creep * u * u
            vib = _poisson(self.rng, 0.4 * (u / 60.0) ** 2)
        elif name == "failure":
            if self.tilt_at_failure is None:
                self.tilt_at_failure = self.tilt
            rain_target, soil_target, tau = self.rain_peak, min(100.0, self.soil_peak + 3.0), 15.0
            self.tilt = self.tilt_at_failure + (self.failure_tilt - self.tilt_at_failure) * min(1.0, u / 4.0)
            vib = self.rng.randint(15, 45) if u < 8.0 else self.rng.randint(0, 3)
        else:  # reset: pump off, the bed is rebuilt for the next run
            rain_target, soil_target, tau = 0.0, self.soil_dry, 6.0
            self.tilt *= math.exp(-dt / 3.0)
        self.rain += (rain_target - self.rain) * (1.0 - math.exp(-dt / 3.0))
        self.rain_mm += dt * self.rain_total / FULL_RAIN_SECONDS * (self.rain / self.rain_peak)
        self.soil += (soil_target - self.soil) * (1.0 - math.exp(-dt / tau))
        return self._reading(vib)

    def _reading(self, vib: int) -> Reading:
        rng, cal, edge = self.rng, self.settings.calibration, self.settings.edge
        self.seq += 1
        soil = min(100.0, max(0.0, self.soil + rng.gauss(0.0, 0.5)))
        rain = min(100.0, max(0.0, self.rain + rng.gauss(0.0, 1.5))) if self.rain > 0.5 else 0.0
        tilt = self.tilt + rng.gauss(0.0, 0.03)
        roll = BED_ROLL + 0.3 * tilt + rng.gauss(0.0, 0.03)
        pitch = BED_PITCH + 0.95 * tilt + rng.gauss(0.0, 0.03)
        moisture = _adc(cal.soil_adc_dry - soil / 100.0 * (cal.soil_adc_dry - cal.soil_adc_wet) + rng.gauss(0.0, 6.0))
        raindrop = _adc(cal.rain_adc_dry - rain / 100.0 * (cal.rain_adc_dry - cal.rain_adc_wet) + rng.gauss(0.0, 8.0))
        # Same rule as the node's buzzer in node.ino: wet soil, a tilt change on either axis, or vibration.
        tilted = max(abs(angle_delta(roll, BED_ROLL)), abs(angle_delta(pitch, BED_PITCH))) > edge.tilt_warn_deg
        alarm = tilted or moisture < edge.soil_wet_raw or vib >= edge.vib_warn_count
        r, p = math.radians(roll), math.radians(pitch)
        return Reading(
            node_id=self.node_id,
            seq=self.seq,
            timestamp=utc_now(),
            moisture_analog=moisture,
            raindrop_analog=raindrop,
            rain_digital=int(rain > 15.0),
            vibration_state=vib,
            tilt_roll=round(roll, 2),
            tilt_pitch=round(pitch, 2),
            yaw=round(BED_YAW + rng.gauss(0.0, 0.1), 2),
            accel_x=round(-G * math.sin(p) + rng.gauss(0.0, 0.03), 2),
            accel_y=round(G * math.sin(r) * math.cos(p) + rng.gauss(0.0, 0.03), 2),
            accel_z=round(G * math.cos(r) * math.cos(p) + rng.gauss(0.0, 0.03), 2),
            flags=FLAG_BUZZER_ON if alarm else 0,
            rainfall_mm=round(self.rain_mm, 1),
            source="simulated",
        )

    def run(self, sink: Callable[[Reading], object], stop: threading.Event) -> None:
        """Send a reading to sink every sim_interval_s seconds until stop is set."""
        interval = self.settings.sim_interval_s
        dt = interval * self.settings.sim_speed
        due = time.monotonic()
        while not stop.is_set():
            try:
                sink(self.step(dt))
            except Exception:  # keep the demo alive; the traceback goes to the log
                log.exception("simulated reading failed")
            due = max(due + interval, time.monotonic() - interval)  # no burst after the laptop sleeps
            stop.wait(max(0.0, due - time.monotonic()))
