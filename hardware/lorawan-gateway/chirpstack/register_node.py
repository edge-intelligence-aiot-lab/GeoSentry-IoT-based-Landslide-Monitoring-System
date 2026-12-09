"""Register GeoSentry node N1 (LilyGO T-Beam v1.2) in ChirpStack with OTAA keys.

Safe to re-run: keys are generated once into ~/.geosentry_node_n1.keys and reused; the device and its keys
are only created if missing. Prints the DevEUI (not secret) but never the AppKey.
"""
import os
import secrets
import sys

import grpc
from chirpstack_api import api

KEYS_FILE = os.path.expanduser("~/.geosentry_node_n1.keys")
APP_NAME = "geosentry"
PROFILE_NAME = "geosentry-node-as923"
DEVICE_NAME = "geosentry-node-n1"


def load_or_make_keys():
    if os.path.exists(KEYS_FILE):
        with open(KEYS_FILE, encoding="utf-8") as f:
            kv = dict(line.strip().split("=", 1) for line in f if "=" in line and not line.startswith("#"))
        return kv["DEV_EUI"], kv["JOIN_EUI"], kv["APP_KEY"]
    dev_eui = secrets.token_hex(8)
    join_eui = "0000000000000000"
    app_key = secrets.token_hex(16)
    old = os.umask(0o077)
    try:
        with open(KEYS_FILE, "w", encoding="utf-8") as f:
            f.write("# GeoSentry node N1 (LilyGO T-Beam v1.2), LoRaWAN 1.0.x OTAA on AS923. Keep private.\n")
            f.write("# APP_KEY is the LoRaWAN 1.0.x AppKey; ChirpStack v4 stores it in the nwk_key field.\n")
            f.write(f"DEV_EUI={dev_eui}\nJOIN_EUI={join_eui}\nAPP_KEY={app_key}\n")
    finally:
        os.umask(old)
    return dev_eui, join_eui, app_key


def main():
    with open(os.path.expanduser("~/.chirpstack_api_key"), encoding="utf-8") as f:
        token = next(l.split(":", 1)[1].strip() for l in f if l.startswith("token:"))
    auth = [("authorization", f"Bearer {token}")]
    ch = grpc.insecure_channel("localhost:8080")

    tid = api.TenantServiceStub(ch).List(api.ListTenantsRequest(limit=10), metadata=auth).result[0].id
    app = next(a for a in api.ApplicationServiceStub(ch).List(
        api.ListApplicationsRequest(limit=100, tenant_id=tid), metadata=auth).result if a.name == APP_NAME)
    profile = next(p for p in api.DeviceProfileServiceStub(ch).List(
        api.ListDeviceProfilesRequest(limit=100, tenant_id=tid), metadata=auth).result if p.name == PROFILE_NAME)

    dev_eui, join_eui, app_key = load_or_make_keys()
    devs = api.DeviceServiceStub(ch)

    existing = {d.dev_eui: d for d in devs.List(api.ListDevicesRequest(limit=100, application_id=app.id), metadata=auth).result}
    named = [d for d in existing.values() if d.name == DEVICE_NAME]
    if named and named[0].dev_eui != dev_eui:
        sys.exit(f"a device named {DEVICE_NAME} already exists with another DevEUI ({named[0].dev_eui}); not touching it")
    if dev_eui in existing:
        print(f"device {DEVICE_NAME}: already registered")
    else:
        devs.Create(api.CreateDeviceRequest(device=api.Device(
            dev_eui=dev_eui,
            name=DEVICE_NAME,
            description="GeoSentry sensor node N1: LilyGO T-Beam v1.2 (ESP32 + AXP2101), soil/rain/tilt/vibration",
            application_id=app.id,
            device_profile_id=profile.id,
            join_eui=join_eui,
            skip_fcnt_check=False,
            is_disabled=False,
            tags={"node_id": "N1"},
        )), metadata=auth)
        print(f"device {DEVICE_NAME}: created")

    try:
        devs.GetKeys(api.GetDeviceKeysRequest(dev_eui=dev_eui), metadata=auth)
        print("OTAA keys: already set")
    except grpc.RpcError as e:
        if e.code() != grpc.StatusCode.NOT_FOUND:
            raise
        devs.CreateKeys(api.CreateDeviceKeysRequest(device_keys=api.DeviceKeys(
            dev_eui=dev_eui,
            nwk_key=app_key,          # LoRaWAN 1.0.x AppKey lives here in ChirpStack v4
            app_key="00" * 16,        # only used by LoRaWAN 1.1
        )), metadata=auth)
        print("OTAA keys: set")

    # Read back to confirm the stored key matches the file, without printing it.
    stored = devs.GetKeys(api.GetDeviceKeysRequest(dev_eui=dev_eui), metadata=auth).device_keys.nwk_key
    print("stored AppKey matches keys file:", stored.lower() == app_key.lower())
    d = devs.Get(api.GetDeviceRequest(dev_eui=dev_eui), metadata=auth).device
    print(f"DevEUI={d.dev_eui} JoinEUI={d.join_eui} application={APP_NAME} profile={PROFILE_NAME}")


if __name__ == "__main__":
    main()
