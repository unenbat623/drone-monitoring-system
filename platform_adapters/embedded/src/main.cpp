#include "observation/platform.hpp"

#if defined(OBSERVATION_ARDUINO) == defined(OBSERVATION_ESP32)
#error "Select exactly one observation platform in the board configuration"
#elif defined(OBSERVATION_ESP32)
#if !defined(ARDUINO_ARCH_ESP32)
#error "The ESP32 observation profile requires the Arduino ESP32 framework"
#endif
using Registry = observation::PlatformRegistry<observation::Platform::esp32>;
#else
#if !defined(ARDUINO) || defined(ARDUINO_ARCH_ESP32)
#error "The Arduino observation profile requires a non-ESP32 Arduino framework"
#endif
using Registry = observation::PlatformRegistry<observation::Platform::arduino>;
#endif

static_assert(Registry::support(observation::Driver::digital_input) ==
              observation::Support::hardware_unverified, "physical drivers must stay disabled");

// The scaffold exercises target selection. Peripheral initialization follows verification.
void setup() {}
void loop() {}
