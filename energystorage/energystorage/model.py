"""Energy-storage product specifications and transport-independent behavior."""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum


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
    """A storage asset that applies queued power on each simulation tick."""

    def __init__(self, storage_type: EnergyStorageType) -> None:
        self.storage_type = storage_type
        self.specification = _SPECIFICATIONS[storage_type]
        self._energy_stored = 0.0
        self._requested_power_kw = 0.0
        self._power_kw = 0.0
        self._expected_power_kw = 0.0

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
        """Return signed power: positive when charging, negative when discharging."""
        return self._power_kw

    @property
    def expected_power(self) -> float:
        return self._expected_power_kw

    @property
    def state_of_charge(self) -> float:
        return self._energy_stored / self.capacity * 100.0

    def schedule_charge(self, power_kw: float) -> None:
        """Add charging power to the setpoint queued for the next tick."""
        _validate_power(power_kw)
        if power_kw <= self.max_charge:
            self._add_power(power_kw)

    def schedule_discharge(self, power_kw: float) -> None:
        """Add discharge power to the next tick's setpoint as a negative value."""
        _validate_power(power_kw)
        if power_kw <= self.max_discharge:
            self._add_power(-power_kw)

    def apply_tick(self, duration_hours: float) -> float:
        """Apply queued power for one simulated period and reset both power values."""
        _validate_duration(duration_hours)
        before = self._energy_stored
        energy_change = self._power_kw * duration_hours
        if energy_change > 0.0:
            self._energy_stored = min(self.capacity, before + energy_change)
        elif energy_change < 0.0 and before > self.minimum_energy:
            self._energy_stored = max(self.minimum_energy, before + energy_change)
        transferred = abs(self._energy_stored - before)
        self._set_power(0.0)
        return transferred

    def _set_power(self, power_kw: float) -> None:
        self._requested_power_kw = power_kw
        self._power_kw = power_kw
        self._expected_power_kw = power_kw

    def _add_power(self, power_kw: float) -> None:
        self._requested_power_kw += power_kw
        power = min(
            self.max_charge,
            max(-self.max_discharge, self._requested_power_kw),
        )
        self._power_kw = power
        self._expected_power_kw = power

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


def _validate_power(power_kw: float) -> None:
    if not math.isfinite(power_kw) or power_kw < 0.0:
        raise ValueError("power must be finite and not negative")


def _validate_duration(duration_hours: float) -> None:
    if not math.isfinite(duration_hours) or duration_hours < 0.0:
        raise ValueError("duration must be finite and not negative")