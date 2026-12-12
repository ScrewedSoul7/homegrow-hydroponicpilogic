from __future__ import annotations

VEML7700_ADDRESS = 0x10

_ALS_CONF = 0x00
_ALS_DATA = 0x04

_GAIN_BITS = {1: 0b00, 2: 0b01, 0.125: 0b10, 0.25: 0b11}
_INTEGRATION_BITS = {25: 0b1100, 50: 0b1000, 100: 0b0000, 200: 0b0001, 400: 0b0010, 800: 0b0011}
_BASE_RESOLUTION = 0.0036
_SATURATED = 0xFFFF

_CORRECTION_GAIN = 0.125
_CORRECTION_INTEGRATION_MS = 100
_CORRECTION_MIN_RAW = 100
_MAX_CHARACTERISED_RAW = 100000


def resolution(gain: float, integration_ms: int) -> float:
    return _BASE_RESOLUTION * (2.0 / gain) * (800.0 / integration_ms)


def correct_nonlinearity(lux: float) -> float:
    return (
        6.0135e-13 * lux**4
        - 9.3924e-9 * lux**3
        + 8.1488e-5 * lux**2
        + 1.0023 * lux
    )


def _at_characterised_point(gain: float, integration_ms: int) -> bool:
    return gain == _CORRECTION_GAIN and integration_ms == _CORRECTION_INTEGRATION_MS


def raw_to_lux(raw: int, gain: float, integration_ms: int) -> float:
    lux = raw * resolution(gain, integration_ms)
    if _at_characterised_point(gain, integration_ms) and raw > _CORRECTION_MIN_RAW:
        return correct_nonlinearity(lux)
    return lux


class VEML7700:
    def __init__(
        self,
        address: int = VEML7700_ADDRESS,
        bus_number: int = 1,
        gain: float = 0.125,
        integration_ms: int = 100,
    ):
        from smbus2 import SMBus

        if gain not in _GAIN_BITS:
            raise ValueError(f"invalid gain: {gain}")
        if integration_ms not in _INTEGRATION_BITS:
            raise ValueError(f"invalid integration_ms: {integration_ms}")

        self.address = address
        self.gain = gain
        self.integration_ms = integration_ms
        self.bus = SMBus(bus_number)
        try:
            self._configure()
        except Exception:
            self.bus.close()
            raise

    def _configure(self):
        config = (_GAIN_BITS[self.gain] << 11) | (_INTEGRATION_BITS[self.integration_ms] << 6)
        self.bus.write_word_data(self.address, _ALS_CONF, config)

    def read_raw(self) -> int:
        return self.bus.read_word_data(self.address, _ALS_DATA)

    def read_lux(self) -> float:
        raw = self.read_raw()
        if raw >= _SATURATED:
            raise ValueError(f"VEML7700 saturated at gain={self.gain}, integration={self.integration_ms}ms")
        if _at_characterised_point(self.gain, self.integration_ms) and raw > _MAX_CHARACTERISED_RAW:
            raise ValueError(f"VEML7700 raw count {raw} above characterised range")
        return raw_to_lux(raw, self.gain, self.integration_ms)

    def close(self):
        self.bus.close()
