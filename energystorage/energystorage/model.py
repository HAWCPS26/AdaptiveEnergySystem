"""Energy-storage product specifications and transport-independent behavior."""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from enum import Enum

logger = logging.getLogger(__name__)

DEFAULT_TICK_HOURS = 0.25


class EnergyStorageType(Enum):
    Tesla_Megapack_2_XL = "Tesla Megapack 2 XL"
    Sungrow_PowerTitan_3 = "Sungrow PowerTitan 3.0"
    VW_ID_3 = "VW ID.3"
    Renault_5_E_Tech = "Renault 5 E-Tech"

    def get_params(self) -> dict[str, float | str]:
        """Return the notebook's product parameters in kWh, kW, and hours."""
        return _SPECIFICATIONS[self].as_dict()


@dataclass(frozen=True, slots=True)
class StorageSpecification:
    storage_type: EnergyStorageType
    capacity: float
    max_charge: float
    max_discharge: float
    kind: str
    min_soc_percent: float | None = None
    target_soc_percent: float | None = None
    target_time_hours: float | None = None

    def as_dict(self) -> dict[str, float | str]:
        values: dict[str, float | str] = {
            "capacity": self.capacity,
            "max_charge": self.max_charge,
            "max_discharge": self.max_discharge,
            "type": self.kind,
        }
        if self.kind == "timed":
            values.update(
                min_soc_percent=self.min_soc_percent or 0.0,
                target_soc_percent=self.target_soc_percent or 0.0,
                target_time_hours=self.target_time_hours or 0.0,
            )
        return values


_SPECIFICATIONS: dict[EnergyStorageType, StorageSpecification] = {
    EnergyStorageType.Tesla_Megapack_2_XL: StorageSpecification(
        EnergyStorageType.Tesla_Megapack_2_XL, 3916.0, 979.0, 979.0, "basic"
    ),
    EnergyStorageType.Sungrow_PowerTitan_3: StorageSpecification(
        EnergyStorageType.Sungrow_PowerTitan_3, 6904.0, 1782.0, 1782.0, "basic"
    ),
    EnergyStorageType.VW_ID_3: StorageSpecification(
        EnergyStorageType.VW_ID_3, 84.0, 11.0, 11.0, "timed", 20.0, 80.0, 6.0
    ),
    EnergyStorageType.Renault_5_E_Tech: StorageSpecification(
        EnergyStorageType.Renault_5_E_Tech, 55.0, 11.0, 11.0, "timed", 20.0, 80.0, 6.0
    ),
}


class EnergyStorage:
    """A storage asset driven by per-tick power commands.

    ``power`` is the power for the running tick: commands received during the
    tick add up and change it immediately. When the next tick arrives, ``power``
    is applied for the duration of the tick that just ended, copied into
    ``expected_power`` (the project's convention: the next tick is expected to
    repeat the last one), and reset to zero, so every tick needs new commands.

    Both values are relative to the grid: negative while charging (drawing from
    the grid), positive while discharging. Internally, power is kept from the
    storage's view, positive while charging.
    """

    def __init__(self, storage_type: EnergyStorageType) -> None:
        self.storage_type = storage_type
        self.specification = _SPECIFICATIONS[storage_type]
        self._energy_stored = 0.0
        self._requested_power_kw = 0.0
        self._power_kw = 0.0
        self._expected_power_kw = 0.0
        self._tick_hours = DEFAULT_TICK_HOURS

    @property
    def capacity(self) -> float:
        return self.specification.capacity

    @property
    def max_charge(self) -> float:
        return self.specification.max_charge

    @property
    def max_discharge(self) -> float:
        return self.specification.max_discharge

    @property
    def energy_stored(self) -> float:
        return self._energy_stored

    @property
    def power(self) -> float:
        """Grid-relative power of the running tick; negative while charging."""
        return _to_grid(self._power_kw)

    @property
    def expected_power(self) -> float:
        """Grid-relative power the last tick ended with; negative while charging."""
        return _to_grid(self._expected_power_kw)

    @property
    def tick_hours(self) -> float:
        """Duration assumed for the running tick when limiting power."""
        return self._tick_hours

    @property
    def state_of_charge(self) -> float:
        return self._energy_stored / self.capacity * 100.0

    def set_tick_duration(self, duration_hours: float) -> None:
        """Set the tick duration used to limit power by the stored energy."""
        _validate_duration(duration_hours)
        self._tick_hours = duration_hours
        if self._requested_power_kw:
            self._update_plan()

    def schedule_charge(self, power_kw: float) -> None:
        """Add charging power to the running tick."""
        _validate_power(power_kw)
        self._requested_power_kw += power_kw
        self._update_plan()

    def schedule_discharge(self, power_kw: float) -> None:
        """Add discharging power to the running tick as a negative value."""
        _validate_power(power_kw)
        self._requested_power_kw -= power_kw
        self._update_plan()

    def apply_tick(self, duration_hours: float) -> float:
        """Apply the running power for the tick that just ended, then reset it.

        The power is copied into ``expected_power`` before the reset. Returns the
        transferred energy as a positive magnitude in kWh.
        """
        _validate_duration(duration_hours)
        before = self._energy_stored
        power = self._limit(self._power_kw, duration_hours)
        self._energy_stored = before + power * duration_hours
        transferred = abs(self._energy_stored - before)
        self._expected_power_kw = self._power_kw
        self._requested_power_kw = 0.0
        self._power_kw = 0.0
        # logger.info(
        #     "%s tick: %.2f -> %.2f kWh at %.2f kW",
        #     self.storage_type.value,
        #     before,
        #     self._energy_stored,
        #     power,
        # )
        return transferred

    def _update_plan(self) -> None:
        self._power_kw = self._limit(self._requested_power_kw, self._tick_hours)

    def _limit(self, power_kw: float, duration_hours: float) -> float:
        """Limit power by the rating and by what the storage can take or give."""
        power = min(self.max_charge, max(-self.max_discharge, power_kw))
        if duration_hours <= 0.0:
            return power
        headroom = max(0.0, self.capacity - self._energy_stored) / duration_hours
        reserve = max(0.0, self._energy_stored - self.minimum_energy) / duration_hours
        return min(headroom, max(-reserve, power))

    @property
    def minimum_energy(self) -> float:
        return 0.0


class TimedEnergyStorage(EnergyStorage):
    """A scheduled vehicle battery that retains its configured minimum reserve."""

    @property
    def min_soc_percent(self) -> float:
        return self.specification.min_soc_percent or 0.0

    @property
    def target_soc_percent(self) -> float:
        return self.specification.target_soc_percent or 0.0

    @property
    def target_time_hours(self) -> float:
        return self.specification.target_time_hours or 0.0

    @property
    def minimum_energy(self) -> float:
        return self.capacity * self.min_soc_percent / 100.0


def create_storage(storage_type: EnergyStorageType) -> EnergyStorage:
    """Create the matching storage implementation for a product type."""
    specification = _SPECIFICATIONS[storage_type]
    if specification.kind == "timed":
        return TimedEnergyStorage(storage_type)
    return EnergyStorage(storage_type)


def _to_grid(storage_power_kw: float) -> float:
    """Convert storage-side power (charging positive) to the grid's view."""
    return -storage_power_kw if storage_power_kw else 0.0


def _validate_power(power_kw: float) -> None:
    if not math.isfinite(power_kw) or power_kw < 0.0:
        raise ValueError("power must be finite and not negative")


def _validate_duration(duration_hours: float) -> None:
    if not math.isfinite(duration_hours) or duration_hours < 0.0:
        raise ValueError("duration must be finite and not negative")