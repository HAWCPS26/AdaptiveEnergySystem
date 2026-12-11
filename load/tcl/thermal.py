"""First-order lumped-capacitance (1R1C) thermal zone model."""

from __future__ import annotations

import logging
import math

from pydantic import BaseModel, Field

_log = logging.getLogger(__name__)


class ThermalParameters(BaseModel):
    """Validated physical parameters for the 1R1C thermal zone model."""

    initial_temp_c: float = Field(default=20.0)                       # Initial indoor temp (°C)
    ambient_temp_c: float = Field(default=5.0)                        # Outdoor ambient temp (°C)
    thermal_resistance_c_per_kw: float = Field(default=10.0, gt=0.0)  # Envelope resistance (°C/kW)
    thermal_capacitance_kwh_per_c: float = Field(default=1.5, gt=0.0) # Zone capacitance (kWh/°C)


class ThermalZoneSimulator:
    """Pure 1R1C physical model advancing indoor air temperature per discrete tick."""

    def __init__(self, params: ThermalParameters) -> None:
        """
        Initialize the thermal zone simulator with validated physical constants.

        Params:
            params: Validated ThermalParameters instance
        Returns:
            None
        Raises:
            ValueError: If params is None or has an invalid type
        """
        if params is None or not isinstance(params, ThermalParameters):
            _log.error("ThermalZoneSimulator requires a valid ThermalParameters instance.")
            raise ValueError("params must be a ThermalParameters instance.")

        self._zone_temp_c: float = 0.0     # Current zone air temperature (°C)
        self._ambient_temp_c: float = 0.0  # Constant outdoor ambient temperature (°C)
        self._r_th: float = 1.0            # Envelope thermal resistance (°C/kW)
        self._c_th: float = 1.0            # Zone thermal capacitance (kWh/°C)
        self.reset(params)

    # ------------------ Public Functions ------------------

    def reset(self, params: ThermalParameters) -> None:
        """
        Reset zone temperature and physical envelope constants.

        Params:
            params: Validated ThermalParameters instance
        Returns:
            None
        Raises:
            ValueError: If params is None, invalid type, or contains non-finite numbers
        """
        if params is None or not isinstance(params, ThermalParameters):
            _log.error("ThermalZoneSimulator.reset requires a valid ThermalParameters instance.")
            raise ValueError("params must be a ThermalParameters instance.")

        values = (
            params.initial_temp_c,
            params.ambient_temp_c,
            params.thermal_resistance_c_per_kw,
            params.thermal_capacitance_kwh_per_c,
        )
        if not all(math.isfinite(val) for val in values):
            _log.error("ThermalParameters must contain finite numeric values.")
            raise ValueError("ThermalParameters must contain finite values.")

        self._zone_temp_c = float(params.initial_temp_c)
        self._ambient_temp_c = float(params.ambient_temp_c)
        self._r_th = float(params.thermal_resistance_c_per_kw)
        self._c_th = float(params.thermal_capacitance_kwh_per_c)

    def read_temperature_c(self) -> float:
        """
        Return the current simulated zone air temperature.

        Params:
            None
        Returns:
            Current indoor air temperature in degrees Celsius
        Raises:
            None
        """
        return self._zone_temp_c

    def advance(self, heating_power_kw: float, dt_seconds: float) -> float:
        """
        Advance the zone thermal balance by one discrete simulation step.

        Params:
            heating_power_kw: Positive thermal power injected by heater in kW
            dt_seconds: Step duration in seconds
        Returns:
            Updated indoor air temperature in degrees Celsius
        Raises:
            ValueError: If heating_power_kw is negative or dt_seconds is non-positive
        """
        if (
            not isinstance(heating_power_kw, (int, float))
            or isinstance(heating_power_kw, bool)
            or not math.isfinite(heating_power_kw)
            or heating_power_kw < 0.0
        ):
            _log.error(f"Invalid heating_power_kw: {heating_power_kw}")
            raise ValueError("heating_power_kw must be a finite non-negative number.")

        if (
            not isinstance(dt_seconds, (int, float))
            or isinstance(dt_seconds, bool)
            or not math.isfinite(dt_seconds)
            or dt_seconds <= 0.0
        ):
            _log.error(f"Invalid dt_seconds: {dt_seconds}")
            raise ValueError("dt_seconds must be a finite strictly positive number.")

        # Integrate net heat flow (heating input minus envelope loss) over dt in hours
        dt_hours: float = float(dt_seconds) / 3600.0
        heat_loss_kw: float = (self._zone_temp_c - self._ambient_temp_c) / self._r_th
        net_heat_kw: float = float(heating_power_kw) - heat_loss_kw
        self._zone_temp_c += (net_heat_kw / self._c_th) * dt_hours
        return self._zone_temp_c
