"""Domain enumerations, typed exceptions, and state snapshots for the TCL unit."""

from __future__ import annotations

from datetime import datetime
from enum import Enum, IntEnum, auto
from typing import Optional

from pydantic import BaseModel


class EMSMode(IntEnum):
    """Enumeration of Energy Management System (EMS) control modes."""

    NORMAL = 0   # Autonomous thermostat hysteresis control
    CURTAIL = 1  # Forced heater OFF during grid peak demand
    BOOST = 2    # Forced heater ON during generation surplus


class TCLErrorKind(Enum):
    """Categorization of rejected TCL domain operations."""

    INVALID_ARGUMENT = auto()  # Wrong type or malformed parameter
    OUT_OF_RANGE = auto()      # Value violates numeric or safety limits
    SAFETY_CONFLICT = auto()   # EMS override conflicts with safety bounds


class TCLError(ValueError):
    """Typed domain exception raised when a TCL control operation is rejected."""

    def __init__(self, kind: TCLErrorKind, message: str) -> None:
        """
        Initialize a typed TCL domain error.

        Params:
            kind: TCLErrorKind category for OPC UA status code mapping
            message: Human-readable explanation of the rejection
        Returns:
            None
        Raises:
            None
        """
        super().__init__(message)
        self.kind: TCLErrorKind = kind  # Structured error classification


class TCLStateSnapshot(BaseModel):
    """Immutable point-in-time state snapshot of the TCL heating unit."""

    nominal_power_kw: float               # Nominal per-unit electrical rating (kW)
    is_active: bool                       # True when heating element is energized
    current_power_kw: float               # Signed scaled power for last tick (kW, <= 0)
    expected_power_kw: float              # Signed scaled power for next tick (kW, <= 0)
    scale: int                            # Integer multiplier for power magnitudes
    current_temp_c: float                 # Current simulated zone temperature (°C)
    setpoint_temp_c: float                # Target thermostat setpoint (°C)
    deadband_c: float                     # Hysteresis deadband width (°C)
    safety_min_temp_c: float              # Hard lower safety temperature bound (°C)
    safety_max_temp_c: float              # Hard upper safety temperature bound (°C)
    ems_mode: EMSMode                     # Active EMS operating mode
    ems_timer_seconds: float              # Remaining EMS override duration (s)
    energy_tick_kwh: float                # Positive per-unit energy in last tick (kWh)
    total_energy_kwh: float               # Positive per-unit cumulative energy (kWh)
    simulation_time: Optional[datetime]   # Latest TickGen UTC simulation timestamp
    tickgen_connected: bool               # True when connected to TickGen
