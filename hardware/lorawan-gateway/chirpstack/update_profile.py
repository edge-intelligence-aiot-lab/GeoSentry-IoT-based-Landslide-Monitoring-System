"""Point the GeoSentry device profile at the RadioLib node firmware and install the payload codec.

Run on the Pi from ~/chirpstack-admin:  venv/bin/python update_profile.py codec.js
Safe to re-run. Reads the API token from ~/.chirpstack_api_key; prints no secrets.
"""
import os
import sys

import grpc
from chirpstack_api import api, common

PROFILE_NAME = "geosentry-node-as923"
DEVICE_NAME = "geosentry-node-n1"
APP_NAME = "geosentry"


def main(codec_path):
    with open(codec_path, encoding="utf-8") as f:
        codec = f.read()
    with open(os.path.expanduser("~/.chirpstack_api_key"), encoding="utf-8") as f:
        token = next(l.split(":", 1)[1].strip() for l in f if l.startswith("token:"))
    auth = [("authorization", f"Bearer {token}")]
    ch = grpc.insecure_channel("localhost:8080")
    tid = api.TenantServiceStub(ch).List(api.ListTenantsRequest(limit=10), metadata=auth).result[0].id

    dps = api.DeviceProfileServiceStub(ch)
    item = next(p for p in dps.List(api.ListDeviceProfilesRequest(limit=100, tenant_id=tid), metadata=auth).result
                if p.name == PROFILE_NAME)
    dp = dps.Get(api.GetDeviceProfileRequest(id=item.id), metadata=auth).device_profile
    dp.mac_version = common.MacVersion.LORAWAN_1_0_4          # RadioLib 8 implements LoRaWAN 1.0.4
    dp.reg_params_revision = common.RegParamsRevision.RP002_1_0_4
    dp.payload_codec_runtime = api.CodecRuntime.JS
    dp.payload_codec_script = codec
    dp.uplink_interval = 15                                    # node UPLINK_INTERVAL_MS
    dp.description = ("GeoSentry node: LilyGO T-Beam v1.2 (AXP2101, SX1276/SX1262), RadioLib 8, LoRaWAN 1.0.4 "
                      "OTAA class A on AS923, fixed DR5 (ADR off), 23-byte uplink on fPort 1 (hardware/sensor-node/payload.md 1b).")
    dps.Update(api.UpdateDeviceProfileRequest(device_profile=dp), metadata=auth)
    dp = dps.Get(api.GetDeviceProfileRequest(id=item.id), metadata=auth).device_profile
    print(f"profile: {common.MacVersion.Name(dp.mac_version)} {common.RegParamsRevision.Name(dp.reg_params_revision)} "
          f"codec={api.CodecRuntime.Name(dp.payload_codec_runtime)} ({len(dp.payload_codec_script)} chars) "
          f"uplink_interval={dp.uplink_interval}s")

    app = next(a for a in api.ApplicationServiceStub(ch).List(
        api.ListApplicationsRequest(limit=100, tenant_id=tid), metadata=auth).result if a.name == APP_NAME)
    devs = api.DeviceServiceStub(ch)
    d_item = next(d for d in devs.List(api.ListDevicesRequest(limit=100, application_id=app.id), metadata=auth).result
                  if d.name == DEVICE_NAME)
    dev = devs.Get(api.GetDeviceRequest(dev_eui=d_item.dev_eui), metadata=auth).device
    dev.description = "GeoSentry sensor node N1: LilyGO T-Beam v1.2 (ESP32 + AXP2101), soil/rain/tilt/vibration"
    devs.Update(api.UpdateDeviceRequest(device=dev), metadata=auth)
    print(f"device {DEVICE_NAME} ({dev.dev_eui}): description updated")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "codec.js")
