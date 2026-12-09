// Copy to lorawan_keys.h and fill in from ChirpStack: Applications > geosentry > (device) > OTAA keys.
// ChirpStack labels the LoRaWAN 1.0.x key "Application key"; it goes in LW_APP_KEY as 16 bytes.
#pragma once
#define LW_JOIN_EUI 0x0000000000000000ULL
#define LW_DEV_EUI  0x0000000000000000ULL
#define LW_APP_KEY  0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00
