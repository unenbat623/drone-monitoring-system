# Platform adapters

Arduino and ESP32 adapters will implement the C++ interfaces in `firmware/include/observation/hal.hpp`. Raspberry Pi adapters will implement the Python protocols in `observation/hal.py`. Phase 1 uses the portable mocks directly. Hardware adapter selection and capability discovery are scheduled for Phase 3.
