// Telemetry frame encode/decode/validate. Pure C++ (no Arduino deps) so it is unit-tested on the host.
// Wire format is documented in hardware/sensor-node/payload.md.
#pragma once
#include <stddef.h>
#include <stdint.h>

#define GS_FLAG_IMU_FAULT 0x01
#define GS_FLAG_BUZZER_ON 0x02
#define GS_FLAG_SD_FAULT  0x04
// Uplink-only flag bits (binary LoRaWAN payload, hardware/sensor-node/payload.md section 1b)
#define GS_UPFLAG_RAIN_WET 0x08   // rain_d of the latest sample
#define GS_UPFLAG_BASELINE 0x10   // slope baseline captured, so tilt alarms are active

#define GS_UPLINK_VERSION 1
#define GS_UPLINK_LEN     23

struct Telemetry {
  uint32_t seq;
  uint32_t ms;
  uint16_t soil_raw;
  uint16_t rain_raw;
  uint8_t rain_d;
  uint16_t vib;
  float roll, pitch, yaw;
  float ax, ay, az;
  uint8_t flags;
};

// Writes one newline-terminated frame. Returns length (excluding NUL) or 0 if `cap` is too small.
size_t gsEncode(const Telemetry &t, char *out, size_t cap);

// Parses one frame (trailing \r\n optional). False on bad prefix, checksum or field count.
bool gsDecode(const char *line, Telemetry &out);

// Boundary validation: ADC ranges, digital flags, finite angles/accel within sensor limits.
bool gsValid(const Telemetry &t);

// XOR of bytes in [begin, end).
uint8_t gsChecksum(const char *begin, const char *end);

// One LoRaWAN uplink: the latest 1 s sample plus what happened since the previous uplink.
struct GsUplink {
  Telemetry last;      // latest sample (soil, rain, tilt, accel, flags)
  uint16_t vibMax;     // most SW-420 pulses seen in any single 1 s sample
  uint16_t vibTotal;   // all pulses since the previous uplink (saturates at 65535)
  uint8_t samples;     // 1 s samples since the previous uplink (saturates at 255)
  bool buzzerAny;      // the local alarm sounded at least once since the previous uplink
  bool baselineSet;
};

// Packs the 23-byte binary uplink (big-endian, layout in hardware/sensor-node/payload.md 1b). Returns GS_UPLINK_LEN, or 0 if
// `cap` is too small. Angles and acceleration are clamped to their int16/uint16 range, then rounded to 0.01.
size_t gsPackUplink(const GsUplink &u, uint8_t *out, size_t cap);
