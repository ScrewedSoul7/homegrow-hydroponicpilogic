from config import VEML7700_GAIN, VEML7700_INTEGRATION_MS, WATER_TEMP_DEVICE_IDS
from sensors.base import Reading, Sensor
from sensors.ds18b20 import read_temperature_c
from sensors.scd4x import get_shared_scd4x


class TemperatureSensor(Sensor):
    name = "temperature"
    unit = "C"

    def read(self) -> Reading:
        _, temperature_c, _ = get_shared_scd4x().read()
        return Reading(self.basin_id, self.name, temperature_c, self.unit)


class WaterTempSensor(Sensor):
    name = "water_temp"
    unit = "C"

    def read(self) -> Reading:
        celsius = read_temperature_c(WATER_TEMP_DEVICE_IDS.get(self.basin_id))
        return Reading(self.basin_id, self.name, celsius, self.unit)


class HumiditySensor(Sensor):
    name = "humidity"
    unit = "pct"

    def read(self) -> Reading:
        _, _, relative_humidity = get_shared_scd4x().read()
        return Reading(self.basin_id, self.name, relative_humidity, self.unit)


class CO2Sensor(Sensor):
    name = "co2"
    unit = "ppm"

    def read(self) -> Reading:
        co2, _, _ = get_shared_scd4x().read()
        return Reading(self.basin_id, self.name, float(co2), self.unit)


class LightSensor(Sensor):
    name = "light"
    unit = "lux"

    def __init__(self, basin_id: str):
        super().__init__(basin_id)
        self._device = None

    def _get_device(self):
        if self._device is None:
            from sensors.veml7700 import VEML7700

            self._device = VEML7700(
                gain=VEML7700_GAIN, integration_ms=VEML7700_INTEGRATION_MS
            )
        return self._device

    def read(self) -> Reading:
        return Reading(self.basin_id, self.name, self._get_device().read_lux(), self.unit)
