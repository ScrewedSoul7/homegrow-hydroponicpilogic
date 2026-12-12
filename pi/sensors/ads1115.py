from __future__ import annotations

import time

from config import ADS1115_ADDRESS, ADS1115_PGA

_CONVERSION_REGISTER = 0x00
_CONFIG_REGISTER = 0x01
_MUX_SINGLE_ENDED = {0: 0x4, 1: 0x5, 2: 0x6, 3: 0x7}
_FULL_SCALE_VOLTS = {0: 6.144, 1: 4.096, 2: 2.048, 3: 1.024, 4: 0.512, 5: 0.256}
_CONVERSION_WAIT_S = 0.02


class ADS1115:
    def __init__(self, address: int, bus_number: int = 1, pga: int = 1):
        from smbus2 import SMBus

        self.address = address
        self.pga = pga
        self.bus = SMBus(bus_number)

    def read_voltage(self, channel: int) -> float:
        config = (
            0x8000
            | (_MUX_SINGLE_ENDED[channel] << 12)
            | (self.pga << 9)
            | 0x0100
            | 0x0080
            | 0x0003
        )
        self.bus.write_i2c_block_data(
            self.address, _CONFIG_REGISTER, [config >> 8, config & 0xFF]
        )
        time.sleep(_CONVERSION_WAIT_S)

        high, low = self.bus.read_i2c_block_data(self.address, _CONVERSION_REGISTER, 2)
        raw = (high << 8) | low
        if raw > 0x7FFF:
            raw -= 0x10000
        return raw * _FULL_SCALE_VOLTS[self.pga] / 32768.0

    def close(self):
        self.bus.close()


_shared_adc: ADS1115 | None = None


def get_shared_adc() -> ADS1115:
    global _shared_adc
    if _shared_adc is None:
        _shared_adc = ADS1115(ADS1115_ADDRESS, pga=ADS1115_PGA)
    return _shared_adc
