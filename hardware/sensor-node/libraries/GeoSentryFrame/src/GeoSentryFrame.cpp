#include "GeoSentryFrame.h"
#include <math.h>
#include <stdio.h>
#include <string.h>

uint8_t gsChecksum(const char *begin, const char *end) {
  uint8_t c = 0;
  for (const char *p = begin; p < end; ++p) c ^= (uint8_t)*p;
  return c;
}

size_t gsEncode(const Telemetry &t, char *out, size_t cap) {
  char body[160];
  int n = snprintf(body, sizeof(body), "GS1,%lu,%lu,%u,%u,%u,%u,%.2f,%.2f,%.2f,%.2f,%.2f,%.2f,%u",
                   (unsigned long)t.seq, (unsigned long)t.ms, (unsigned)t.soil_raw, (unsigned)t.rain_raw,
                   (unsigned)t.rain_d, (unsigned)t.vib, (double)t.roll, (double)t.pitch, (double)t.yaw,
                   (double)t.ax, (double)t.ay, (double)t.az, (unsigned)t.flags);
  if (n <= 0 || n >= (int)sizeof(body)) return 0;
  int m = snprintf(out, cap, "$%s*%02X\n", body, gsChecksum(body, body + n));
  if (m <= 0 || (size_t)m >= cap) return 0;
  return (size_t)m;
}

bool gsDecode(const char *line, Telemetry &o) {
  if (!line || line[0] != '$') return false;
  const char *star = strchr(line, '*');
  if (!star) return false;
  unsigned cs = 0;
  if (sscanf(star + 1, "%2x", &cs) != 1) return false;
  if (gsChecksum(line + 1, star) != (uint8_t)cs) return false;

  unsigned long seq, ms;
  unsigned soil, rain, rd, vib, flags;
  float r, p, y, ax, ay, az;
  int got = sscanf(line, "$GS1,%lu,%lu,%u,%u,%u,%u,%f,%f,%f,%f,%f,%f,%u*", &seq, &ms, &soil, &rain, &rd, &vib,
                   &r, &p, &y, &ax, &ay, &az, &flags);
  if (got != 13) return false;
  o.seq = seq; o.ms = ms;
  o.soil_raw = (uint16_t)soil; o.rain_raw = (uint16_t)rain;
  o.rain_d = (uint8_t)rd; o.vib = (uint16_t)vib;
  o.roll = r; o.pitch = p; o.yaw = y; o.ax = ax; o.ay = ay; o.az = az;
  o.flags = (uint8_t)flags;
  // sscanf into wider types first so out-of-range values are caught by gsValid, not silently wrapped.
  return soil <= 0xFFFF && rain <= 0xFFFF && rd <= 1 && vib <= 0xFFFF && flags <= 0xFF;
}

static bool finiteIn(float v, float lo, float hi) { return isfinite(v) && v >= lo && v <= hi; }

// value * 100, rounded, clamped to [lo, hi]; NaN -> 0
static int32_t centi(float v, int32_t lo, int32_t hi) {
  if (!isfinite(v)) return 0;
  float s = v * 100.f;
  if (s <= (float)lo) return lo;
  if (s >= (float)hi) return hi;
  return (int32_t)lroundf(s);
}

static void put16(uint8_t *p, uint16_t v) { p[0] = (uint8_t)(v >> 8); p[1] = (uint8_t)(v & 0xFF); }

size_t gsPackUplink(const GsUplink &u, uint8_t *out, size_t cap) {
  if (!out || cap < GS_UPLINK_LEN) return 0;
  const Telemetry &t = u.last;
  out[0] = GS_UPLINK_VERSION;
  put16(out + 1, t.soil_raw);
  put16(out + 3, t.rain_raw);
  put16(out + 5, u.vibMax);
  put16(out + 7, u.vibTotal);
  put16(out + 9, (uint16_t)(int16_t)centi(t.roll, -32768, 32767));
  put16(out + 11, (uint16_t)(int16_t)centi(t.pitch, -32768, 32767));
  put16(out + 13, (uint16_t)centi(t.yaw, 0, 65535));
  put16(out + 15, (uint16_t)(int16_t)centi(t.ax, -32768, 32767));
  put16(out + 17, (uint16_t)(int16_t)centi(t.ay, -32768, 32767));
  put16(out + 19, (uint16_t)(int16_t)centi(t.az, -32768, 32767));
  uint8_t f = t.flags & (GS_FLAG_IMU_FAULT | GS_FLAG_SD_FAULT);
  if (u.buzzerAny || (t.flags & GS_FLAG_BUZZER_ON)) f |= GS_FLAG_BUZZER_ON;
  if (t.rain_d) f |= GS_UPFLAG_RAIN_WET;
  if (u.baselineSet) f |= GS_UPFLAG_BASELINE;
  out[21] = f;
  out[22] = u.samples;
  return GS_UPLINK_LEN;
}

bool gsValid(const Telemetry &t) {
  if (t.soil_raw > 4095 || t.rain_raw > 4095) return false;
  if (t.rain_d > 1) return false;
  if (!finiteIn(t.roll, -180.f, 180.f) || !finiteIn(t.pitch, -180.f, 180.f)) return false;
  if (!finiteIn(t.yaw, 0.f, 360.f)) return false;
  const float g16 = 16.f * 9.81f;  // BNO055 max range
  return finiteIn(t.ax, -g16, g16) && finiteIn(t.ay, -g16, g16) && finiteIn(t.az, -g16, g16);
}
