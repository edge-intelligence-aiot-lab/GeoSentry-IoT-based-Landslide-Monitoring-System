"""GeoSentry ChirpStack setup: verify admin login, register gateway, application, AS923 device profile.

Safe to re-run: each item is looked up by name/ID first and only created if missing.
Reads the API token from ~/.chirpstack_api_key and the admin password from ~/.chirpstack_admin_pw.
Prints no secrets.
"""
import os
import sys

import grpc
from chirpstack_api import api, common

SERVER = "localhost:8080"
GATEWAY_EUI = "0016c001ff1e7a0d"
GATEWAY_NAME = "geosentry-rak5146"
APP_NAME = "geosentry"
PROFILE_NAME = "geosentry-node-as923"


def read_token():
    with open(os.path.expanduser("~/.chirpstack_api_key"), encoding="utf-8") as f:
        for line in f:
            if line.startswith("token:"):
                return line.split(":", 1)[1].strip()
    sys.exit("no token line in ~/.chirpstack_api_key")


def main():
    ch = grpc.insecure_channel(SERVER)
    auth = [("authorization", f"Bearer {read_token()}")]

    # 1. The new admin password actually logs in.
    with open(os.path.expanduser("~/.chirpstack_admin_pw"), encoding="utf-8") as f:
        pw = f.read()
    try:
        api.InternalServiceStub(ch).Login(api.LoginRequest(email="admin", password=pw))
        print("admin login with new password: OK")
    except grpc.RpcError as e:
        print("admin login with new password: FAILED", e.code())
    try:
        api.InternalServiceStub(ch).Login(api.LoginRequest(email="admin", password="admin"))
        print("old admin/admin still works: YES (bad)")
    except grpc.RpcError:
        print("old admin/admin rejected: OK")

    # 2. Tenant (the default one ChirpStack creates).
    tenants = api.TenantServiceStub(ch).List(api.ListTenantsRequest(limit=50), metadata=auth).result
    print("tenants:", [t.name for t in tenants])
    tenant = next((t for t in tenants if t.name == "ChirpStack"), tenants[0])
    tid = tenant.id

    # 3. Gateway.
    gws = api.GatewayServiceStub(ch)
    existing = {g.gateway_id: g for g in gws.List(api.ListGatewaysRequest(limit=100, tenant_id=tid), metadata=auth).result}
    if GATEWAY_EUI in existing:
        print(f"gateway {GATEWAY_EUI}: already registered as '{existing[GATEWAY_EUI].name}'")
    else:
        gws.Create(api.CreateGatewayRequest(gateway=api.Gateway(
            gateway_id=GATEWAY_EUI,
            name=GATEWAY_NAME,
            description="RAK5146 SPI concentrator on the GeoSentry Raspberry Pi 4B (AS923)",
            location=common.Location(),
            tenant_id=tid,
            stats_interval=30,
        )), metadata=auth)
        print(f"gateway {GATEWAY_EUI}: created as '{GATEWAY_NAME}'")

    # 4. Application.
    apps_svc = api.ApplicationServiceStub(ch)
    apps = {a.name: a for a in apps_svc.List(api.ListApplicationsRequest(limit=100, tenant_id=tid), metadata=auth).result}
    if APP_NAME in apps:
        app_id = apps[APP_NAME].id
        print(f"application '{APP_NAME}': already exists ({app_id})")
    else:
        app_id = apps_svc.Create(api.CreateApplicationRequest(application=api.Application(
            name=APP_NAME,
            description="GeoSentry landslide monitoring sensor node(s)",
            tenant_id=tid,
        )), metadata=auth).id
        print(f"application '{APP_NAME}': created ({app_id})")

    # 5. Device profile: AS923, LoRaWAN 1.0.3 rev A, OTAA, class A, no codec yet.
    dp_svc = api.DeviceProfileServiceStub(ch)
    dps = {d.name: d for d in dp_svc.List(api.ListDeviceProfilesRequest(limit=100, tenant_id=tid), metadata=auth).result}
    if PROFILE_NAME in dps:
        print(f"device profile '{PROFILE_NAME}': already exists ({dps[PROFILE_NAME].id})")
    else:
        dp_id = dp_svc.Create(api.CreateDeviceProfileRequest(device_profile=api.DeviceProfile(
            tenant_id=tid,
            name=PROFILE_NAME,
            description="GeoSentry sensor node, LoRaWAN OTAA class A on AS923. "
                        "Run update_profile.py next to install the payload codec.",
            region=common.Region.AS923,
            region_config_id="as923",
            mac_version=common.MacVersion.LORAWAN_1_0_4,          # what RadioLib 8 implements
            reg_params_revision=common.RegParamsRevision.RP002_1_0_4,
            adr_algorithm_id="default",
            payload_codec_runtime=api.CodecRuntime.NONE,
            flush_queue_on_activate=True,
            uplink_interval=15,                                    # node UPLINK_INTERVAL_MS
            device_status_req_interval=1,
            supports_otaa=True,
            supports_class_b=False,
            supports_class_c=False,
        )), metadata=auth).id
        print(f"device profile '{PROFILE_NAME}': created ({dp_id})")


if __name__ == "__main__":
    main()
