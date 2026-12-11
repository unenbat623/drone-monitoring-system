# Platform adapters

Arduino and ESP32 adapters will implement the C++ interfaces in `firmware/include/observation/hal.hpp`. Raspberry Pi adapters will implement the Python protocols in `observation/hal.py`. Phase 2 uses portable mocks with the Python controller and native C++ checks. Hardware adapter selection and capability discovery are scheduled for Phase 3.
