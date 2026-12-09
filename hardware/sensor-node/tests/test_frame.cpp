// Host unit tests for GeoSentryFrame. Build/run: see hardware/sensor-node/tests/run.sh
#include "../libraries/GeoSentryFrame/src/GeoSentryFrame.h"
#include <math.h>
#include <stdio.h>
#include <string.h>

static int fails = 0, runs = 0;
#define CHECK(c) do { ++runs; if (!(c)) { ++fails; printf("FAIL %s:%d  %s\n", __FILE__, __LINE__, #c); } } while (0)

static Telemetry sample() {
  Telemetry t = {};
  t.seq = 42; t.ms = 123456; t.soil_raw = 2310; t.rain_raw = 1800; t.rain_d = 1; t.vib = 3;
  t.roll = 2.31f; t.pitch = -0.4f; t.yaw = 181.2f; t.ax = 0.1f; t.ay = 0.f; t.az = 9.8f; t.flags = 2;
  return t;
}

int main() {
  char buf[200];
  Telemetry t = sample(), o;

  size_t n = gsEncode(t, buf, sizeof(buf));
  CHECK(n > 0 && buf[n - 1] == '\n');                 // newline-terminated
  CHECK(buf[0] == '$' && strchr(buf, '*') != NULL);
  CHECK(gsDecode(buf, o));                            // round trip
  CHECK(o.seq == 42 && o.ms == 123456 && o.soil_raw == 2310 && o.rain_raw == 1800);
  CHECK(o.rain_d == 1 && o.vib == 3 && o.flags == 2);
  CHECK(fabsf(o.roll - 2.31f) < 0.01f && fabsf(o.pitch + 0.4f) < 0.01f && fabsf(o.az - 9.8f) < 0.01f);
  CHECK(gsValid(o));

  CHECK(gsEncode(t, buf, 10) == 0);                   // buffer too small

  // Corruption: flip a payload byte -> checksum must fail
  gsEncode(t, buf, sizeof(buf));
  char bad[200]; strcpy(bad, buf); bad[8] ^= 0x01;
  CHECK(!gsDecode(bad, o));
  // Truncated frame (no '*'), wrong prefix, null, garbage
  strcpy(bad, buf); *strchr(bad, '*') = 0;
  CHECK(!gsDecode(bad, o));
  CHECK(!gsDecode("GS1,1,2,3*00\n", o));
  CHECK(!gsDecode(NULL, o));
  CHECK(!gsDecode("$GS1,1,2*00\n", o));

  // Valid checksum but too few fields
  char body[] = "GS1,1,2,3"; char f[64];
  snprintf(f, sizeof(f), "$%s*%02X\n", body, gsChecksum(body, body + strlen(body)));
  CHECK(!gsDecode(f, o));

  // Range validation
  Telemetry v = sample(); v.soil_raw = 5000; CHECK(!gsValid(v));
  v = sample(); v.rain_d = 2; CHECK(!gsValid(v));
  v = sample(); v.roll = NAN; CHECK(!gsValid(v));
  v = sample(); v.pitch = 200.f; CHECK(!gsValid(v));
  v = sample(); v.yaw = -1.f; CHECK(!gsValid(v));
  v = sample(); v.az = 500.f; CHECK(!gsValid(v));
  v = sample(); v.soil_raw = 4095; v.rain_raw = 0; CHECK(gsValid(v));   // boundaries ok

  // Out-of-range ADC value in a well-formed (checksummed) frame decodes but fails validation
  v = sample(); v.soil_raw = 4095; gsEncode(v, buf, sizeof(buf));
  CHECK(gsDecode(buf, o) && gsValid(o));
  { char b2[64] = "GS1,1,2,9999,0,0,0,0,0,0,0,0,0,0"; char fr[96];
    snprintf(fr, sizeof(fr), "$%s*%02X\n", b2, gsChecksum(b2, b2 + strlen(b2)));
    CHECK(gsDecode(fr, o) && !gsValid(o)); }

  // Binary LoRaWAN uplink (hardware/sensor-node/payload.md 1b). The same vector is in hardware/lorawan-gateway/chirpstack/codec.test.js.
  {
    GsUplink u = {};
    u.last = sample(); u.last.flags = GS_FLAG_BUZZER_ON;
    u.vibMax = 3; u.vibTotal = 17; u.samples = 15; u.buzzerAny = false; u.baselineSet = true;
    uint8_t b[GS_UPLINK_LEN];
    CHECK(gsPackUplink(u, b, sizeof(b)) == GS_UPLINK_LEN);
    static const uint8_t want[GS_UPLINK_LEN] = {0x01, 0x09, 0x06, 0x07, 0x08, 0x00, 0x03, 0x00, 0x11, 0x00, 0xE7, 0xFF,
                                                0xD8, 0x46, 0xC8, 0x00, 0x0A, 0x00, 0x00, 0x03, 0xD4, 0x1A, 0x0F};
    CHECK(memcmp(b, want, sizeof(want)) == 0);
    CHECK(gsPackUplink(u, b, GS_UPLINK_LEN - 1) == 0);   // buffer too small
    CHECK(gsPackUplink(u, NULL, 64) == 0);

    // Clamping and NaN: out-of-range angles saturate instead of wrapping, NaN becomes 0, IMU fault kept
    u.last.roll = 400.f; u.last.pitch = -400.f; u.last.yaw = NAN; u.last.flags = GS_FLAG_IMU_FAULT;
    u.last.rain_d = 0; u.buzzerAny = true; u.baselineSet = false;
    gsPackUplink(u, b, sizeof(b));
    CHECK(b[9] == 0x7F && b[10] == 0xFF);                // +327.67
    CHECK(b[11] == 0x80 && b[12] == 0x00);               // -327.68
    CHECK(b[13] == 0x00 && b[14] == 0x00);               // NaN yaw -> 0
    CHECK(b[21] == (GS_FLAG_IMU_FAULT | GS_FLAG_BUZZER_ON));
  }

  printf("%d checks, %d failed\n", runs, fails);
  return fails ? 1 : 0;
}
