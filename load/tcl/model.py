"""Transport-independent thermostat, EMS override, and power forecast model."""

from __future__ import annotations

from datetime import datetime, timezone
import logging
import math
from typing import Optional

from pydantic import ValidationError

from .config import TCLConfig
from .schemas import EMSMode, TCLError, TCLErrorKind, TCLStateSnapshot
from .thermal import ThermalParameters, ThermalZoneSimulator

_log = logging.getLogger(__name__)


class TCLHeatingUnit:
    """Thermostatically controlled heating load with safety bounds and EMS overrides."""

    def __init__(self, config: TCLConfig) -> None:
        """
        Initialize the heating unit controller and coupled 1R1C thermal zone.

        Params:
            config: Validated TCLConfig instance
        Returns:
            None
        Raises:
            ValueError: If config is invalid or violates thermal/safety bounds
        """
        if config is None or not isinstance(config, TCLConfig):
            _log.error("TCLHeatingUnit requires a valid TCLConfig instance.")
            raise ValueError("config must be a TCLConfig instance.")

        config.validate()
        thermal_params = ThermalParameters(
            initial_temp_c=config.initial_temp_c,
            ambient_temp_c=config.ambient_temp_c,
            thermal_resistance_c_per_kw=config.thermal_resistance_c_per_kw,
            thermal_capacitance_kwh_per_c=config.thermal_capacitance_kwh_per_c,
        )
        self._thermal_zone: ThermalZoneSimulator = ThermalZoneSimulator(thermal_params)
        self._nominal_power_kw: float = float(config.nominal_power_kw)     # Rating per unit (kW)
        self._safety_min_temp_c: float = float(config.safety_min_temp_c)   # Hard min temp (°C)
        self._safety_max_temp_c: float = float(config.safety_max_temp_c)   # Hard max temp (°C)
        self._setpoint_temp_c: float = float(config.setpoint_temp_c)       # Target temp (°C)
        self._deadband_c: float = float(config.deadband_c)                 # Hysteresis band (°C)
        self._scale: int = int(config.initial_scale)                       # Power multiplier
        self._heater_on: bool = False                                      # Relay state
        self._ems_mode: EMSMode = EMSMode.NORMAL                           # Active EMS mode
        self._ems_timer_seconds: float = 0.0                               # Override timer (s)
        self._current_power_kw: float = 0.0                                # Positive draw (kW)
        self._energy_tick_kwh: float = 0.0                                 # Last tick energy (kWh)
        self._total_energy_kwh: float = 0.0                                # Total meter (kWh)
        self._last_simulation_time: Optional[datetime] = None              # Latest UTC sim time
        self._tickgen_connected: bool = False                              # TickGen link state

    # ------------------ Public Functions ------------------

    @property
    def setpoint_temp_c(self) -> float:
        """
        Return the current target temperature in degrees Celsius.

        Params:
            None
        Returns:
            Active thermostat setpoint in degrees Celsius
        Raises:
            None
        """
        return self._setpoint_temp_c

    @property
    def deadband_c(self) -> float:
        """
        Return the current hysteresis deadband width in degrees Celsius.

        Params:
            None
        Returns:
            Active hysteresis deadband width in degrees Celsius
        Raises:
            None
        """
        return self._deadband_c

    @property
    def scale(self) -> int:
        """
        Return the integer multiplier applied to reported power values.

        Params:
            None
        Returns:
            Current non-negative integer power scale
        Raises:
            None
        """
        return self._scale

    def snapshot(self) -> TCLStateSnapshot:
        """
        Build an immutable deep copy of the current state, including next-tick forecast.

        Params:
            None
        Returns:
            Deep-copied TCLStateSnapshot instance
        Raises:
            None
        """
        current_temp_c: float = self._thermal_zone.read_temperature_c()
        expected_on: bool = self._predict_heater_state(current_temp_c)
        expected_magnitude_kw: float = self._nominal_power_kw if expected_on else 0.0

        # Aggregator convention: consumption power is negative; energy meters stay positive
        signed_power_kw: float = (
            -self._current_power_kw * self._scale
            if self._current_power_kw > 0.0 and self._scale > 0
            else 0.0
        )
        signed_expected_kw: float = (
            -expected_magnitude_kw * self._scale
            if expected_magnitude_kw > 0.0 and self._scale > 0
            else 0.0
        )

        state = TCLStateSnapshot(
            nominal_power_kw=self._nominal_power_kw,
            is_active=self._heater_on,
            current_power_kw=signed_power_kw,
            expected_power_kw=signed_expected_kw,
            scale=self._scale,
            current_temp_c=current_temp_c,
            setpoint_temp_c=self._setpoint_temp_c,
            deadband_c=self._deadband_c,
            safety_min_temp_c=self._safety_min_temp_c,
            safety_max_temp_c=self._safety_max_temp_c,
            ems_mode=self._ems_mode,
            ems_timer_seconds=self._ems_timer_seconds,
            energy_tick_kwh=self._energy_tick_kwh,
            total_energy_kwh=self._total_energy_kwh,
            simulation_time=self._last_simulation_time,
            tickgen_connected=self._tickgen_connected,
        )
        return state.model_copy(deep=True)

    def set_tickgen_connected(self, connected: bool) -> None:
        """
        Update the TickGen connection status indicator.

        Params:
            connected: True when subscribed to TickGen
        Returns:
            None
        Raises:
            None
        """
        self._tickgen_connected = bool(connected)

    def set_scale(self, scale: int) -> None:
        """
        Update the non-negative integer multiplier applied to signed power outputs.

        Params:
            scale: Non-negative integer scaling factor
        Returns:
            None
        Raises:
            TCLError: If scale is not a non-negative integer
        """
        if not isinstance(scale, int) or isinstance(scale, bool):
            _log.warning(f"Rejected Scale '{scale}': expected integer.")
            raise TCLError(TCLErrorKind.INVALID_ARGUMENT, "Scale must be an integer.")
        if scale < 0:
            _log.warning(f"Rejected Scale '{scale}': must be non-negative.")
            raise TCLError(TCLErrorKind.OUT_OF_RANGE, "Scale must be >= 0.")
        self._scale = scale

    def update_setpoint(self, new_setpoint_c: float) -> None:
        """
        Update the thermostat target temperature within hard safety limits.

        Params:
            new_setpoint_c: Requested setpoint in degrees Celsius
        Returns:
            None
        Raises:
            TCLError: If new_setpoint_c is non-numeric, non-finite, or outside safety bounds
        """
        if not isinstance(new_setpoint_c, (int, float)) or isinstance(new_setpoint_c, bool):
            _log.warning(f"Rejected SetpointTemp '{new_setpoint_c}': non-numeric.")
            raise TCLError(TCLErrorKind.INVALID_ARGUMENT, "SetpointTemp must be numeric.")

        value: float = float(new_setpoint_c)
        if not math.isfinite(value) or not (self._safety_min_temp_c <= value <= self._safety_max_temp_c):
            _log.warning(
                f"Rejected SetpointTemp {value}°C outside "
                f"[{self._safety_min_temp_c}, {self._safety_max_temp_c}]."
            )
            raise TCLError(
                TCLErrorKind.OUT_OF_RANGE,
                "SetpointTemp must be finite and remain within safety bounds.",
            )
        self._setpoint_temp_c = value

    def update_deadband(self, new_deadband_c: float) -> None:
        """
        Update the hysteresis deadband width within the available safety span.

        Params:
            new_deadband_c: Requested deadband width in degrees Celsius
        Returns:
            None
        Raises:
            TCLError: If new_deadband_c is non-positive, non-finite, or exceeds the safety span
        """
        if not isinstance(new_deadband_c, (int, float)) or isinstance(new_deadband_c, bool):
            _log.warning(f"Rejected Deadband '{new_deadband_c}': non-numeric.")
            raise TCLError(TCLErrorKind.INVALID_ARGUMENT, "Deadband must be numeric.")

        value: float = float(new_deadband_c)
        safety_span: float = self._safety_max_temp_c - self._safety_min_temp_c
        if not math.isfinite(value) or value <= 0.0 or value >= safety_span:
            _log.warning(f"Rejected Deadband {value}°C outside (0, {safety_span}).")
            raise TCLError(
                TCLErrorKind.OUT_OF_RANGE,
                "Deadband must lie strictly between 0 and the safety span.",
            )
        self._deadband_c = value

    def set_ems_mode(self, mode: int, duration_seconds: int) -> None:
        """
        Apply an EMS override command if valid and compatible with thermal safety bounds.

        Params:
            mode: Integer EMSMode code (0=NORMAL, 1=CURTAIL, 2=BOOST)
            duration_seconds: Override duration in seconds
        Returns:
            None
        Raises:
            TCLError: If arguments are invalid or conflict with safety temperature bounds
        """
        if isinstance(mode, bool):
            _log.warning(f"Rejected SetEMSMode: boolean mode '{mode}'.")
            raise TCLError(TCLErrorKind.INVALID_ARGUMENT, "Invalid EMSMode value.")

        try:
            parsed_mode: EMSMode = EMSMode(int(mode))
        except (TypeError, ValueError) as exc:
            _log.warning(f"Rejected SetEMSMode: invalid mode '{mode}'.")
            raise TCLError(TCLErrorKind.INVALID_ARGUMENT, "Invalid EMSMode value.") from exc

        if (
            not isinstance(duration_seconds, int)
            or isinstance(duration_seconds, bool)
            or duration_seconds < 0
        ):
            _log.warning(f"Rejected SetEMSMode: invalid duration '{duration_seconds}'.")
            raise TCLError(TCLErrorKind.OUT_OF_RANGE, "Duration must be >= 0.")

        if parsed_mode != EMSMode.NORMAL and duration_seconds == 0:
            _log.warning("Rejected SetEMSMode: non-normal mode requires positive duration.")
            raise TCLError(
                TCLErrorKind.OUT_OF_RANGE,
                "Non-normal EMS mode requires duration_seconds > 0.",
            )

        current_temp_c: float = self._thermal_zone.read_temperature_c()
        if parsed_mode == EMSMode.CURTAIL and current_temp_c <= self._safety_min_temp_c:
            _log.warning("Rejected CURTAIL: zone temperature at or below SafetyMinTemp.")
            raise TCLError(TCLErrorKind.SAFETY_CONFLICT, "Zone at or below SafetyMinTemp.")

        if parsed_mode == EMSMode.BOOST and current_temp_c >= self._safety_max_temp_c:
            _log.warning("Rejected BOOST: zone temperature at or above SafetyMaxTemp.")
            raise TCLError(TCLErrorKind.SAFETY_CONFLICT, "Zone at or above SafetyMaxTemp.")

        self._ems_mode = parsed_mode
        self._ems_timer_seconds = 0.0 if parsed_mode == EMSMode.NORMAL else float(duration_seconds)

    def on_tick(self, now: datetime, tick_minutes: float) -> None:
        """
        Advance control logic, metering, and zone physics by one simulation tick.

        Params:
            now: Simulation timestamp for the current tick
            tick_minutes: Simulated duration of the tick in minutes
        Returns:
            None
        Raises:
            TCLError: If now is invalid or tick_minutes is not strictly positive and finite
        """
        if now is None or not isinstance(now, datetime):
            _log.error(f"Invalid simulation timestamp: {now!r}")
            raise TCLError(TCLErrorKind.INVALID_ARGUMENT, "now must be a datetime instance.")

        if (
            not isinstance(tick_minutes, (int, float))
            or isinstance(tick_minutes, bool)
            or not math.isfinite(tick_minutes)
            or tick_minutes <= 0.0
        ):
            _log.error(f"Invalid tick_minutes: {tick_minutes}")
            raise TCLError(TCLErrorKind.OUT_OF_RANGE, "tick_minutes must be finite and > 0.")

        self._last_simulation_time = _as_utc(now)
        dt_seconds: float = float(tick_minutes) * 60.0
        current_temp_c: float = self._thermal_zone.read_temperature_c()

        # Evaluate relay state, integrate energy, and advance physical zone temperature
        self._heater_on = self._evaluate_heater_state(current_temp_c, dt_seconds)
        self._current_power_kw = self._nominal_power_kw if self._heater_on else 0.0
        self._energy_tick_kwh = self._current_power_kw * (dt_seconds / 3600.0)
        self._total_energy_kwh += self._energy_tick_kwh
        self._thermal_zone.advance(self._current_power_kw, dt_seconds)

    def reset_simulation(
        self,
        nominal_power_kw: float,
        safety_min_temp_c: float,
        safety_max_temp_c: float,
        initial_temp_c: float,
        ambient_temp_c: float,
        thermal_resistance_c_per_kw: float,
        thermal_capacitance_kwh_per_c: float,
    ) -> None:
        """
        Reset thermal parameters, safety limits, control state, and energy meters.

        Params:
            nominal_power_kw: Per-unit nominal power rating in kW
            safety_min_temp_c: Lower safety temperature limit in degrees Celsius
            safety_max_temp_c: Upper safety temperature limit in degrees Celsius
            initial_temp_c: Initial zone air temperature in degrees Celsius
            ambient_temp_c: Outdoor ambient temperature in degrees Celsius
            thermal_resistance_c_per_kw: Envelope thermal resistance in °C/kW
            thermal_capacitance_kwh_per_c: Zone thermal capacitance in kWh/°C
        Returns:
            None
        Raises:
            TCLError: If any supplied physical or safety parameter is invalid
        """
        if (
            not math.isfinite(nominal_power_kw)
            or nominal_power_kw <= 0.0
            or not math.isfinite(safety_min_temp_c)
            or not math.isfinite(safety_max_temp_c)
            or safety_min_temp_c >= safety_max_temp_c
        ):
            raise TCLError(
                TCLErrorKind.OUT_OF_RANGE,
                "Invalid nominal power or safety temperature bounds.",
            )

        try:
            params = ThermalParameters(
                initial_temp_c=initial_temp_c,
                ambient_temp_c=ambient_temp_c,
                thermal_resistance_c_per_kw=thermal_resistance_c_per_kw,
                thermal_capacitance_kwh_per_c=thermal_capacitance_kwh_per_c,
            )
            self._thermal_zone.reset(params)
        except (ValidationError, ValueError) as exc:
            raise TCLError(TCLErrorKind.OUT_OF_RANGE, f"Invalid thermal parameters: {exc}") from exc

        self._nominal_power_kw = float(nominal_power_kw)
        self._safety_min_temp_c = float(safety_min_temp_c)
        self._safety_max_temp_c = float(safety_max_temp_c)

        # Clamp setpoint and deadband inside updated safety bounds
        safety_span: float = self._safety_max_temp_c - self._safety_min_temp_c
        if not (self._safety_min_temp_c < self._setpoint_temp_c < self._safety_max_temp_c):
            self._setpoint_temp_c = self._safety_min_temp_c + (safety_span / 2.0)
        if self._deadband_c >= safety_span:
            self._deadband_c = max(0.1, safety_span * 0.25)

        self._heater_on = False
        self._ems_mode = EMSMode.NORMAL
        self._ems_timer_seconds = 0.0
        self._current_power_kw = 0.0
        self._energy_tick_kwh = 0.0
        self._total_energy_kwh = 0.0

    # ------------------ Helper Functions ------------------

    def _predict_heater_state(self, temp_c: float) -> bool:
        """
        Predict the next-tick relay state without mutating internal timers or mode.

        Params:
            temp_c: Zone temperature entering the next tick in degrees Celsius
        Returns:
            Predicted boolean heater state (True for ON, False for OFF)
        Raises:
            None
        """
        # Priority 1: Hard local safety limits
        if temp_c <= self._safety_min_temp_c:
            return True
        if temp_c >= self._safety_max_temp_c:
            return False

        # Priority 2: Active EMS override remaining for the next tick
        if self._ems_timer_seconds > 0.0:
            if self._ems_mode == EMSMode.CURTAIL:
                return False
            if self._ems_mode == EMSMode.BOOST:
                return True

        # Priority 3: Standard thermostat hysteresis deadband
        half_band: float = self._deadband_c / 2.0
        if temp_c <= self._setpoint_temp_c - half_band:
            return True
        if temp_c >= self._setpoint_temp_c + half_band:
            return False
        return self._heater_on

    def _evaluate_heater_state(self, current_temp_c: float, dt_seconds: float) -> bool:
        """
        Evaluate relay state and update EMS override timers for the active tick.

        Params:
            current_temp_c: Measured zone temperature in degrees Celsius
            dt_seconds: Active tick duration in seconds
        Returns:
            Boolean heater state (True for ON, False for OFF)
        Raises:
            None
        """
        if current_temp_c <= self._safety_min_temp_c:
            self._ems_mode = EMSMode.NORMAL
            self._ems_timer_seconds = 0.0
            return True

        if current_temp_c >= self._safety_max_temp_c:
            self._ems_mode = EMSMode.NORMAL
            self._ems_timer_seconds = 0.0
            return False

        if self._ems_timer_seconds > 0.0:
            active_mode: EMSMode = self._ems_mode
            self._ems_timer_seconds = max(0.0, self._ems_timer_seconds - dt_seconds)
            if self._ems_timer_seconds <= 0.0:
                self._ems_mode = EMSMode.NORMAL
            if active_mode == EMSMode.CURTAIL:
                return False
            if active_mode == EMSMode.BOOST:
                return True

        return self._predict_heater_state(current_temp_c)


def _as_utc(value: datetime) -> datetime:
    """
    Normalize a naive or timezone-aware datetime to UTC.

    Params:
        value: Datetime instance to normalize
    Returns:
        Timezone-aware UTC datetime
    Raises:
        None
    """
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)
