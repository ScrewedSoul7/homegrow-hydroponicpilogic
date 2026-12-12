import statistics

from config import (
    EDENIC_DEVICE_ID,
    EDENIC_EC_KEY,
    MASTER_BASIN,
    PH_ADC_CHANNEL,
    PH_INTERCEPT,
    PH_SAMPLES_PER_READ,
    PH_SLOPE,
    WATER_LEVEL_GPIO_PIN,
)
from sensors.ads1115 import get_shared_adc
from sensors.base import Reading, Sensor
from sensors.edenic import EdenicTelemetry


class ECSensor(Sensor):
    name = "ec"
    unit = "mS/cm"

    def __init__(self, device_id: str = EDENIC_DEVICE_ID):
        super().__init__(MASTER_BASIN)
        self.device_id = device_id
        self._telemetry = None

    def _get_telemetry(self):
        if self._telemetry is None:
            if not self.device_id:
                raise RuntimeError("EDENIC_DEVICE_ID not set")
            self._telemetry = EdenicTelemetry(self.device_id)
        return self._telemetry

    def read(self) -> Reading:
        value = self._get_telemetry().value(EDENIC_EC_KEY)
        return Reading(basin_id=self.basin_id, sensor=self.name, value=value, unit=self.unit)


class PHSensor(Sensor):
    name = "ph"
    unit = "pH"

    def __init__(self, channel: int = PH_ADC_CHANNEL):
        super().__init__(MASTER_BASIN)
        self.channel = channel

    def read(self) -> Reading:
        adc = get_shared_adc()
        samples = [adc.read_voltage(self.channel) for _ in range(PH_SAMPLES_PER_READ)]
        volts = statistics.median(samples)
        value = PH_SLOPE * volts + PH_INTERCEPT
        return Reading(basin_id=self.basin_id, sensor=self.name, value=value, unit=self.unit)


class WaterLevelSensor(Sensor):
    name = "water_level"
    unit = "bool"

    def __init__(self, pin: int = WATER_LEVEL_GPIO_PIN):
        super().__init__(MASTER_BASIN)
        self.pin = pin
        self._device = None

    def _get_device(self):
        if self._device is None:
            from gpiozero import DigitalInputDevice

            self._device = DigitalInputDevice(self.pin, pull_up=None, active_state=True)
        return self._device

    def read(self) -> Reading:
        value = float(self._get_device().value)
        return Reading(basin_id=self.basin_id, sensor=self.name, value=value, unit=self.unit)
