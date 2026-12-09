"""LoRaWAN source: ChirpStack uplink events -> Reading -> pipeline. No MQTT broker is needed."""

import copy
import json

import pytest

from geosentry.config import Settings
from geosentry.lorawan import MqttSource, SkippedUplink, reading_from_uplink
from geosentry.model import load_model
from geosentry.pipeline import Pipeline
from geosentry.store import Store
from geosentry.telemetry import FLAG_BUZZER_ON, FLAG_IMU_FAULT, FLAG_SD_FAULT
from geosentry.web import create_app

# A real uplink from node N1 as ChirpStack published it on the Pi (2026-12-09). Only ChirpStack's internal ids
# are replaced. No sensors were wired to the node yet, hence the IMU and SD card faults.
UPLINK = {
    "deduplicationId": "00000000-0000-4000-8000-000000000001",
    "time": "2026-12-09T05:45:51.336269769+00:00",
    "deviceInfo": {
        "tenantId": "00000000-0000-4000-8000-000000000002",
        "tenantName": "ChirpStack",
        "applicationId": "00000000-0000-4000-8000-000000000003",
        "applicationName": "geosentry",
        "deviceProfileId": "00000000-0000-4000-8000-000000000004",
        "deviceProfileName": "geosentry-node-as923",
        "deviceName": "geosentry-node-n1",
        "devEui": "68e80606b683bc8d",
        "deviceClassEnabled": "CLASS_A",
        "tags": {"node_id": "N1"},
    },
    "devAddr": "01c728dd",
    "adr": False,
    "dr": 5,
    "fCnt": 18,
    "fPort": 1,
    "confirmed": False,
    "data": "AQM7AAkAAAAAAAAAAAAAAAAAAAAADw8=",
    "object": {
        "vibration_state": 0.0,
        "vibration_total": 0.0,
        "tilt_pitch": 0.0,
        "raindrop_analog": 9.0,
        "imu_fault": True,
        "accel_x": 0.0,
        "flags": 7.0,
        "moisture_analog": 827.0,
        "rain_digital": 1.0,
        "accel_z": 0.0,
        "tilt_roll": 0.0,
        "baseline_set": False,
        "samples": 15.0,
        "sd_fault": True,
        "yaw": 0.0,
        "buzzer_on": True,
        "accel_y": 0.0,
    },
    "rxInfo": [
        {
            "gatewayId": "0016c001ff1e7a0d",
            "uplinkId": 15078,
            "nsTime": "2026-12-09T05:45:51.115867036+00:00",
            "rssi": -60,
            "snr": 13.8,
            "channel": 6,
            "rfChain": 1,
            "location": {},
            "context": "LTz2gw==",
            "crcStatus": "CRC_OK",
        }
    ],
    "txInfo": {
        "frequency": 923200000,
        "modulation": {"lora": {"bandwidth": 125000, "spreadingFactor": 7, "codeRate": "CR_4_5"}},
    },
    "regionConfigId": "as923",
}


def uplink(**changes) -> dict:
    event = copy.deepcopy(UPLINK)
    event.update(changes)
    return event


def test_a_chirpstack_uplink_becomes_a_reading():
    r = reading_from_uplink(UPLINK)
    assert (r.node_id, r.seq, r.source) == ("N1", 18, "lorawan")
    assert r.timestamp == "2026-12-09T05:45:51.115Z"  # when the network server got it, in the stored format
    assert (r.moisture_analog, r.raindrop_analog, r.rain_digital, r.vibration_state) == (827, 9, 1, 0)
    # ChirpStack sends 827.0; the validator only accepts whole numbers as int.
    assert all(type(v) is int for v in (r.moisture_analog, r.raindrop_analog, r.rain_digital, r.vibration_state, r.flags))
    assert r.flags == FLAG_IMU_FAULT | FLAG_BUZZER_ON | FLAG_SD_FAULT
    assert (r.rssi, r.snr) == (-60.0, 13.8)


def test_the_node_name_comes_from_the_tag_then_the_device_name():
    info = dict(UPLINK["deviceInfo"], tags={})
    assert reading_from_uplink(uplink(deviceInfo=info)).node_id == "N1"
    info["deviceName"] = "spare-board"
    assert reading_from_uplink(uplink(deviceInfo=info)).node_id == "68e80606b683bc8d"


def test_values_that_chirpstack_leaves_out():
    # Its JSON drops values that are exactly 0: the first frame after a join, an SNR of 0 dB.
    event = uplink(rxInfo=[{"gatewayId": "0016c001ff1e7a0d", "rssi": -61, "nsTime": UPLINK["rxInfo"][0]["nsTime"]}])
    del event["fCnt"]
    r = reading_from_uplink(event)
    assert (r.seq, r.rssi, r.snr) == (0, -61.0, 0.0)
    # No gateway details at all: no signal figures, and the event's own time.
    r = reading_from_uplink(uplink(rxInfo=[]))
    assert (r.rssi, r.snr, r.timestamp) == (None, None, "2026-12-09T05:45:51.336Z")


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"fPort": 2}, "fPort 2"),
        ({"object": None}, "no decoded object"),
        ({"object": dict(UPLINK["object"], moisture_analog=827.5)}, "not a whole number"),
        ({"object": {k: v for k, v in UPLINK["object"].items() if k != "tilt_roll"}}, "tilt_roll"),
    ],
)
def test_uplinks_without_a_usable_reading_are_skipped(changes, reason):
    with pytest.raises(SkippedUplink, match=reason):
        reading_from_uplink(uplink(**changes))


@pytest.fixture
def live(tmp_path):
    settings = Settings(source="lorawan", db_path=tmp_path / "live.db")
    store = Store(settings.database)
    yield settings, Pipeline(settings, store, load_model())
    store.close()


def test_live_uplinks_reach_the_database_and_the_dashboards(live):
    settings, pipeline = live
    feed = MqttSource(settings)
    subscription = pipeline.subscribe()
    feed.handle(json.dumps(UPLINK).encode(), pipeline.process)
    feed.handle(b"not json", pipeline.process)
    feed.handle(json.dumps(uplink(fPort=2)).encode(), pipeline.process)

    event = subscription.get_nowait()
    assert (event["source"], event["node_id"], event["seq"], event["rssi"]) == ("lorawan", "N1", 18, -60.0)
    assert event["tilt_change_deg"] is None  # IMU fault: no tilt rather than a made-up zero
    # No probe is wired, so the soil input floats and reads as saturated (100 %): the model alarms too.
    assert event["inputs"] == {"Soil_Moisture": 1.0, "Slope_Angle": None, "Rainfall": None}
    assert event["alert_source"] == "model+edge"  # the model, and the node's buzzer bit
    rows, total = pipeline.store.history("all", 10, 0)
    assert total == 1 and rows[0]["source"] == "lorawan"
    assert (feed.uplinks, feed.skipped) == (1, 2)
    assert feed.status()["last_uplink_at"] is not None


def test_settings_for_the_live_source():
    s = Settings.from_env({"GEOSENTRY_SOURCE": "lorawan", "GEOSENTRY_MQTT_PORT": "1884", "GEOSENTRY_MQTT_PASSWORD": "pw"})
    assert (s.source, s.mqtt_port, s.sample_interval_s) == ("lorawan", 1884, 15.0)
    assert s.database.name == "geosentry-lorawan.db"  # never mixed with simulated rows
    assert "pw" not in repr(s)
    with pytest.raises(ValueError):
        Settings(source="mqtt")


def test_the_live_app_reports_its_feed_and_has_no_simulated_stamp(tmp_path):
    client = create_app(Settings(source="lorawan", db_path=tmp_path / "live.db"), start_source=False).test_client()
    health = client.get("/api/health").get_json()
    assert health["source"] == "lorawan"
    assert health["mqtt"]["connected"] is False
    assert health["mqtt"]["topic"] == "application/+/device/+/event/up"
    assert client.get("/api/state").get_json()["config"]["sample_interval_s"] == 15.0
    assert "Simulated data" not in client.get("/").get_data(as_text=True)
