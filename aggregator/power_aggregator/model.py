"""Transport-independent aggregation of the latest source values."""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PowerValues:
    power: float
    expected_power: float


@dataclass(frozen=True, slots=True)
class AggregateSnapshot:
    power: float
    expected_power: float
    connected_sources: int


class PowerTotals:
    """Keep the latest values for each source and sum them without drift."""

    def __init__(self) -> None:
        self._sources: dict[str, PowerValues] = {}

    def update(self, source: str, power: float, expected_power: float) -> None:
        self._sources[source] = PowerValues(power, expected_power)

    def remove(self, source: str) -> None:
        self._sources.pop(source, None)

    def snapshot(self) -> AggregateSnapshot:
        values = self._sources.values()
        return AggregateSnapshot(
            power=math.fsum(value.power for value in values),
            expected_power=math.fsum(value.expected_power for value in values),
            connected_sources=len(self._sources),
        )
