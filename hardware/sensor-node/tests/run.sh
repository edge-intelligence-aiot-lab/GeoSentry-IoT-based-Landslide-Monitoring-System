#!/bin/sh
# Host-side firmware unit tests (needs g++). Run from the hardware/sensor-node directory.
set -e
${CXX:-g++} -std=c++11 -Wall -Wextra -o tests/test_frame tests/test_frame.cpp libraries/GeoSentryFrame/src/GeoSentryFrame.cpp
./tests/test_frame
