from dataclasses import dataclass


@dataclass
class Reading:
    basin_id: str
    sensor: str
    value: float
    unit: str


class Sensor:
    name: str = "unnamed"
    unit: str = ""

    def __init__(self, basin_id: str):
        self.basin_id = basin_id

    def read(self) -> Reading:
        raise NotImplementedError
