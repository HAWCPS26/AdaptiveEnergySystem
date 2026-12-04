"""OPC UA Digital Twin simulation for a Thermostatically Controlled Load (TCL) heating unit."""

import asyncio
from datetime import datetime
from enum import IntEnum
import logging
import os
from typing import Any, Dict, Optional, Tuple

from asyncua import ua
from asyncua.client.client import Client
from asyncua.common.methods import uamethod
from asyncua.common.node import Node
from asyncua.server.server import Server
from asyncua.ua.object_ids import ObjectIds
from pydantic import BaseModel, Field

_log = logging.getLogger(__name__)

TICKGEN_NAMESPACE_URI: str = "urn:AdaptiveEnergySystem"
TICKGEN_CURRENT_TICK_ID: str = "TickGenerator.CurrentTick"
TICKGEN_SIM_MINUTES_ID: str = "TickGenerator.SimulatedTickMinutes"
TICKGEN_SIM_TIME_ID: str = "TickGenerator.SimulationTime"


class EMSMode(IntEnum):
    """Enumeration of Energy Management System (EMS) control modes."""

    NORMAL = 0   # Standard autonomous thermostat hysteresis mode
    CURTAIL = 1  # Forced power reduction (heater OFF) during grid peak
    BOOST = 2    # Forced pre-heating (heater ON) during surplus generation


class TickSourceMode(str):
    """Supported simulation clock synchronization modes."""

    TICKGEN = "tickgen"        # Subscribe to external TickGen OPC UA server
    AUTONOMOUS = "autonomous"  # Advance using internal periodic timer
    MANUAL = "manual"          # Advance only via external Step RPC calls


class TCLConfig(BaseModel):
    """Validated configuration parameters for the TCL heating unit and OPC UA endpoints."""

    device_name: str = Field(default="TCLHeatingUnit_01", min_length=1)               # OPC UA device browse name
    endpoint_url: str = Field(default="opc.tcp://0.0.0.0:4840/smartgrid/tcl/")      # TCL OPC UA server endpoint
    namespace_uri: str = Field(default="http://smartgrid.org/opcua/tcl/")           # TCL custom namespace URI
    tick_source: str = Field(default="tickgen")                                     # Clock mode: tickgen|autonomous|manual
    tickgen_endpoint_url: str = Field(
        default="opc.tcp://tickgen:4840/AdaptiveEnergySystem/TickGen"
    )                                                                               # External TickGen OPC UA URL
    tickgen_reconnect_seconds: float = Field(default=2.0, gt=0.0)                   # Retry delay for TickGen connection
    nominal_power_kw: float = Field(default=2.0, gt=0.0)                            # Nominal heater power (kW)
    setpoint_temp_c: float = Field(default=21.0)                                    # Target room temperature (°C)
    deadband_c: float = Field(default=1.0, gt=0.0)                                  # Hysteresis deadband width (°C)
    safety_min_temp_c: float = Field(default=18.0)                                  # Hard lower safety limit (°C)
    safety_max_temp_c: float = Field(default=25.0)                                  # Hard upper safety limit (°C)
    initial_temp_c: float = Field(default=20.0)                                     # Initial zone temperature (°C)
    ambient_temp_c: float = Field(default=5.0)                                      # External ambient temperature (°C)
    thermal_resistance_c_per_kw: float = Field(default=10.0, gt=0.0)                # Zone thermal resistance (°C/kW)
    thermal_capacitance_kwh_per_c: float = Field(default=1.5, gt=0.0)               # Zone thermal capacitance (kWh/°C)
    sim_dt_seconds: float = Field(default=900.0, gt=0.0)                            # Simulated seconds per tick (s)
    tick_interval_seconds: float = Field(default=1.0, gt=0.0)                       # Autonomous loop interval (s)


class TCLStateSnapshot(BaseModel):
    """Immutable point-in-time state snapshot of the TCL heating unit."""

    nominal_power_kw: float      # Nominal electrical power rating (kW)
    is_active: bool              # True when heating element is energized
    current_power_kw: float      # Active electrical power draw (kW)
    current_temp_c: float        # Measured zone air temperature (°C)
    safety_min_temp_c: float     # Hard lower safety temperature limit (°C)
    safety_max_temp_c: float     # Hard upper safety temperature limit (°C)
    ems_mode: EMSMode            # Active EMS operating mode
    ems_timer_seconds: float     # Remaining EMS override duration (s)
    setpoint_temp_c: float       # Target thermostat setpoint (°C)
    deadband_c: float            # Hysteresis deadband width (°C)
    energy_tick_kwh: float       # Electrical energy consumed in last tick (kWh)
    total_energy_kwh: float      # Cumulative electrical energy meter reading (kWh)


class ThermalZoneSimulator:
    """First-order lumped-capacitance (1R1C) thermal model for a heated room."""

    def __init__(
        self,
        initial_temp_c: float,
        ambient_temp_c: float,
        thermal_resistance_c_per_kw: float,
        thermal_capacitance_kwh_per_c: float,
    ) -> None:
        """
        Initialize the thermal zone model with physical parameters.

        Params:
            initial_temp_c: Starting zone air temperature in degrees Celsius
            ambient_temp_c: Constant outdoor ambient temperature in degrees Celsius
            thermal_resistance_c_per_kw: Envelope thermal resistance in °C/kW
            thermal_capacitance_kwh_per_c: Zone thermal capacitance in kWh/°C
        Returns:
            None
        Raises:
            ValueError: If any parameter has an invalid type or non-positive physical constant
        """
        self._zone_temp_c: float = 0.0                                        # Current indoor temperature (°C)
        self._ambient_temp_c: float = 0.0                                     # Outdoor ambient temperature (°C)
        self._r_th: float = 1.0                                               # Thermal resistance (°C/kW)
        self._c_th: float = 1.0                                               # Thermal capacitance (kWh/°C)
        self.reset(
            initial_temp_c=initial_temp_c,
            ambient_temp_c=ambient_temp_c,
            thermal_resistance_c_per_kw=thermal_resistance_c_per_kw,
            thermal_capacitance_kwh_per_c=thermal_capacitance_kwh_per_c,
        )

    # ------------------ Public Functions ------------------

    def reset(
        self,
        initial_temp_c: float,
        ambient_temp_c: float,
        thermal_resistance_c_per_kw: float,
        thermal_capacitance_kwh_per_c: float,
    ) -> None:
        """
        Reset the thermal zone state and physical envelope parameters.

        Params:
            initial_temp_c: New starting zone air temperature in degrees Celsius
            ambient_temp_c: New outdoor ambient temperature in degrees Celsius
            thermal_resistance_c_per_kw: New envelope thermal resistance in °C/kW
            thermal_capacitance_kwh_per_c: New zone thermal capacitance in kWh/°C
        Returns:
            None
        Raises:
            ValueError: If any parameter has an invalid type or non-positive physical constant
        """
        if not isinstance(initial_temp_c, (int, float)) or not isinstance(ambient_temp_c, (int, float)):
            _log.error("Invalid temperature types provided to ThermalZoneSimulator.")
            raise ValueError("Temperatures must be numeric values.")

        if not isinstance(thermal_resistance_c_per_kw, (int, float)) or thermal_resistance_c_per_kw <= 0.0:
            _log.error(f"Invalid thermal resistance: {thermal_resistance_c_per_kw}")
            raise ValueError("thermal_resistance_c_per_kw must be strictly positive.")

        if not isinstance(thermal_capacitance_kwh_per_c, (int, float)) or thermal_capacitance_kwh_per_c <= 0.0:
            _log.error(f"Invalid thermal capacitance: {thermal_capacitance_kwh_per_c}")
            raise ValueError("thermal_capacitance_kwh_per_c must be strictly positive.")

        self._zone_temp_c = float(initial_temp_c)
        self._ambient_temp_c = float(ambient_temp_c)
        self._r_th = float(thermal_resistance_c_per_kw)
        self._c_th = float(thermal_capacitance_kwh_per_c)

    def read_temperature_c(self) -> float:
        """
        Return the current simulated zone temperature.

        Params:
            None
        Returns:
            Current zone temperature in degrees Celsius
        Raises:
            None
        """
        return self._zone_temp_c

    def advance(self, heating_power_kw: float, dt_seconds: float) -> float:
        """
        Advance the zone thermal state by one discrete time step.

        Params:
            heating_power_kw: Thermal power injected by the heating element in kW
            dt_seconds: Simulation time step duration in seconds
        Returns:
            Updated zone air temperature in degrees Celsius
        Raises:
            ValueError: If heating_power_kw is negative or dt_seconds is not positive
        """
        if not isinstance(heating_power_kw, (int, float)) or heating_power_kw < 0.0:
            _log.error(f"Invalid heating_power_kw: {heating_power_kw}")
            raise ValueError("heating_power_kw must be a non-negative number.")

        if not isinstance(dt_seconds, (int, float)) or dt_seconds <= 0.0:
            _log.error(f"Invalid dt_seconds: {dt_seconds}")
            raise ValueError("dt_seconds must be strictly positive.")

        # Compute heat transfer balance over the discrete step in hours
        dt_hours: float = float(dt_seconds) / 3600.0
        heat_loss_kw: float = (self._zone_temp_c - self._ambient_temp_c) / self._r_th
        net_heat_kw: float = float(heating_power_kw) - heat_loss_kw
        self._zone_temp_c += (net_heat_kw / self._c_th) * dt_hours
        return self._zone_temp_c


class TCLHeatingUnit:
    """Thermostatically controlled heating element with safety bounds and EMS override logic."""

    def __init__(self, config: TCLConfig, thermal_zone: ThermalZoneSimulator) -> None:
        """
        Initialize the heating unit controller and electrical meter state.

        Params:
            config: Validated TCLConfig instance
            thermal_zone: Coupled ThermalZoneSimulator instance
        Returns:
            None
        Raises:
            ValueError: If inputs are invalid or setpoint/deadband violate safety limits
        """
        if config is None or not isinstance(config, TCLConfig):
            _log.error("TCLHeatingUnit requires a valid TCLConfig instance.")
            raise ValueError("config must be a TCLConfig instance.")

        if thermal_zone is None or not isinstance(thermal_zone, ThermalZoneSimulator):
            _log.error("TCLHeatingUnit requires a valid ThermalZoneSimulator instance.")
            raise ValueError("thermal_zone must be a ThermalZoneSimulator instance.")

        if not (config.safety_min_temp_c < config.setpoint_temp_c < config.safety_max_temp_c):
            _log.error("Initial setpoint_temp_c must lie strictly inside safety temperature bounds.")
            raise ValueError("setpoint_temp_c must lie between safety_min_temp_c and safety_max_temp_c.")

        if config.deadband_c >= (config.safety_max_temp_c - config.safety_min_temp_c):
            _log.error("deadband_c must be smaller than the total safety temperature span.")
            raise ValueError("deadband_c exceeds safe operating range.")

        self._config: TCLConfig = config.model_copy(deep=True)                 # Immutable configuration copy
        self._thermal_zone: ThermalZoneSimulator = thermal_zone               # Coupled thermal zone model
        self._setpoint_temp_c: float = config.setpoint_temp_c                 # Active target temperature (°C)
        self._deadband_c: float = config.deadband_c                           # Active hysteresis width (°C)
        self._heater_on: bool = False                                         # Heating element relay state
        self._ems_mode: EMSMode = EMSMode.NORMAL                              # Active EMS control mode
        self._ems_timer_seconds: float = 0.0                                  # Remaining EMS override timer (s)
        self._current_power_kw: float = 0.0                                   # Active electrical power draw (kW)
        self._energy_tick_kwh: float = 0.0                                    # Energy used in latest tick (kWh)
        self._total_energy_kwh: float = 0.0                                   # Cumulative energy meter (kWh)

    # ------------------ Public Functions ------------------

    def get_state(self) -> TCLStateSnapshot:
        """
        Return a deep copy of the current device state snapshot.

        Params:
            None
        Returns:
            Immutable TCLStateSnapshot instance
        Raises:
            None
        """
        snapshot = TCLStateSnapshot(
            nominal_power_kw=self._config.nominal_power_kw,
            is_active=self._heater_on,
            current_power_kw=self._current_power_kw,
            current_temp_c=self._thermal_zone.read_temperature_c(),
            safety_min_temp_c=self._config.safety_min_temp_c,
            safety_max_temp_c=self._config.safety_max_temp_c,
            ems_mode=self._ems_mode,
            ems_timer_seconds=self._ems_timer_seconds,
            setpoint_temp_c=self._setpoint_temp_c,
            deadband_c=self._deadband_c,
            energy_tick_kwh=self._energy_tick_kwh,
            total_energy_kwh=self._total_energy_kwh,
        )
        return snapshot.model_copy(deep=True)

    def reset_simulation(
        self,
        nominal_power_kw: float,
        safety_min_temp_c: float,
        safety_max_temp_c: float,
        initial_temp_c: float,
        ambient_temp_c: float,
        thermal_resistance_c_per_kw: float,
        thermal_capacitance_kwh_per_c: float,
    ) -> bool:
        """
        Reset simulation state, safety limits, power rating, and thermal environment parameters.

        Params:
            nominal_power_kw: Nominal heater power rating in kW
            safety_min_temp_c: Hard lower safety temperature limit in degrees Celsius
            safety_max_temp_c: Hard upper safety temperature limit in degrees Celsius
            initial_temp_c: Starting zone air temperature in degrees Celsius
            ambient_temp_c: Outdoor ambient temperature in degrees Celsius
            thermal_resistance_c_per_kw: Envelope thermal resistance in °C/kW
            thermal_capacitance_kwh_per_c: Zone thermal capacitance in kWh/°C
        Returns:
            True if reset succeeded, False if validation failed
        Raises:
            None
        """
        if nominal_power_kw <= 0.0 or safety_min_temp_c >= safety_max_temp_c:
            _log.warning("Rejected ResetSimulation: invalid power rating or safety temperature bounds.")
            return False

        try:
            self._thermal_zone.reset(
                initial_temp_c=initial_temp_c,
                ambient_temp_c=ambient_temp_c,
                thermal_resistance_c_per_kw=thermal_resistance_c_per_kw,
                thermal_capacitance_kwh_per_c=thermal_capacitance_kwh_per_c,
            )
        except ValueError as exc:
            _log.warning(f"Rejected ResetSimulation due to invalid thermal parameters: {exc}")
            return False

        self._config.nominal_power_kw = float(nominal_power_kw)
        self._config.safety_min_temp_c = float(safety_min_temp_c)
        self._config.safety_max_temp_c = float(safety_max_temp_c)

        # Keep setpoint and deadband valid within updated safety bounds
        safety_span: float = self._config.safety_max_temp_c - self._config.safety_min_temp_c
        if not (self._config.safety_min_temp_c < self._setpoint_temp_c < self._config.safety_max_temp_c):
            self._setpoint_temp_c = self._config.safety_min_temp_c + (safety_span / 2.0)
        if self._deadband_c >= safety_span:
            self._deadband_c = max(0.1, safety_span * 0.25)

        # Reset control state and cumulative energy meters
        self._heater_on = False
        self._ems_mode = EMSMode.NORMAL
        self._ems_timer_seconds = 0.0
        self._current_power_kw = 0.0
        self._energy_tick_kwh = 0.0
        self._total_energy_kwh = 0.0
        _log.info("Simulation reset with updated safety and thermal zone parameters.")
        return True

    def set_ems_mode(self, mode: int, duration_seconds: int) -> bool:
        """
        Apply an EMS override command if valid and within thermal safety boundaries.

        Params:
            mode: Integer EMSMode value (0=NORMAL, 1=CURTAIL, 2=BOOST)
            duration_seconds: Override duration in seconds
        Returns:
            True if the command was accepted, False if rejected
        Raises:
            None
        """
        try:
            parsed_mode = EMSMode(int(mode))
        except (TypeError, ValueError):
            _log.warning(f"Rejected SetEMSMode: invalid mode '{mode}'.")
            return False

        if not isinstance(duration_seconds, int) or isinstance(duration_seconds, bool) or duration_seconds < 0:
            _log.warning(f"Rejected SetEMSMode: invalid duration '{duration_seconds}'.")
            return False

        if parsed_mode != EMSMode.NORMAL and duration_seconds == 0:
            _log.warning("Rejected SetEMSMode: non-normal mode requires positive duration_seconds.")
            return False

        # Reject grid commands that immediately conflict with hard safety boundaries
        current_temp_c: float = self._thermal_zone.read_temperature_c()
        if parsed_mode == EMSMode.CURTAIL and current_temp_c <= self._config.safety_min_temp_c:
            _log.warning("Rejected CURTAIL command: zone temperature is at or below SafetyMinTemp.")
            return False

        if parsed_mode == EMSMode.BOOST and current_temp_c >= self._config.safety_max_temp_c:
            _log.warning("Rejected BOOST command: zone temperature is at or above SafetyMaxTemp.")
            return False

        self._ems_mode = parsed_mode
        self._ems_timer_seconds = 0.0 if parsed_mode == EMSMode.NORMAL else float(duration_seconds)
        _log.info(f"Accepted EMS command: mode={self._ems_mode.name}, duration={self._ems_timer_seconds}s")
        return True

    def update_setpoint(self, new_setpoint_c: float) -> None:
        """
        Update the user target temperature within safe boundaries.

        Params:
            new_setpoint_c: Requested target temperature in degrees Celsius
        Returns:
            None
        Raises:
            ValueError: If new_setpoint_c is non-numeric or outside safety limits
        """
        if not isinstance(new_setpoint_c, (int, float)) or isinstance(new_setpoint_c, bool):
            _log.error(f"Invalid setpoint type: {type(new_setpoint_c)}")
            raise ValueError("SetpointTemp must be numeric.")

        value: float = float(new_setpoint_c)
        if not (self._config.safety_min_temp_c <= value <= self._config.safety_max_temp_c):
            _log.error(f"SetpointTemp {value}°C outside [{self._config.safety_min_temp_c}, {self._config.safety_max_temp_c}].")
            raise ValueError("SetpointTemp must remain within safety limits.")

        self._setpoint_temp_c = value

    def update_deadband(self, new_deadband_c: float) -> None:
        """
        Update the thermostat hysteresis deadband width.

        Params:
            new_deadband_c: Requested deadband width in degrees Celsius
        Returns:
            None
        Raises:
            ValueError: If new_deadband_c is non-positive or exceeds safety span
        """
        if not isinstance(new_deadband_c, (int, float)) or isinstance(new_deadband_c, bool):
            _log.error(f"Invalid deadband type: {type(new_deadband_c)}")
            raise ValueError("Deadband must be numeric.")

        value: float = float(new_deadband_c)
        max_span: float = self._config.safety_max_temp_c - self._config.safety_min_temp_c
        if value <= 0.0 or value >= max_span:
            _log.error(f"Deadband {value}°C must be in (0, {max_span}).")
            raise ValueError("Deadband must be strictly positive and less than safety span.")

        self._deadband_c = value

    def step(self, dt_seconds: float) -> Tuple[float, float]:
        """
        Execute one discrete simulation step for control, metering, and thermal update.

        Params:
            dt_seconds: Simulation time step duration in seconds
        Returns:
            Tuple of (current_power_kw, energy_tick_kwh)
        Raises:
            ValueError: If dt_seconds is not strictly positive
        """
        if not isinstance(dt_seconds, (int, float)) or isinstance(dt_seconds, bool) or dt_seconds <= 0.0:
            _log.error(f"Invalid step duration dt_seconds: {dt_seconds}")
            raise ValueError("dt_seconds must be strictly positive.")

        step_dt: float = float(dt_seconds)
        current_temp_c: float = self._thermal_zone.read_temperature_c()

        # Determine relay state according to safety, EMS override, and hysteresis priorities
        self._heater_on = self._evaluate_heater_state(current_temp_c, step_dt)

        # Calculate electrical power draw and integrate tick energy consumption
        self._current_power_kw = self._config.nominal_power_kw if self._heater_on else 0.0
        self._energy_tick_kwh = self._current_power_kw * (step_dt / 3600.0)
        self._total_energy_kwh += self._energy_tick_kwh

        # Advance physical zone temperature for the next simulation tick
        self._thermal_zone.advance(self._current_power_kw, step_dt)
        return self._current_power_kw, self._energy_tick_kwh

    # ------------------ Helper Functions ------------------

    def _evaluate_heater_state(self, current_temp_c: float, dt_seconds: float) -> bool:
        """
        Evaluate heating element state using safety, EMS override, and hysteresis priorities.

        Params:
            current_temp_c: Measured zone temperature in degrees Celsius
            dt_seconds: Simulation step duration in seconds
        Returns:
            Boolean heater state (True for ON, False for OFF)
        Raises:
            None
        """
        # Priority 1: Enforce hard local safety boundaries
        if current_temp_c <= self._config.safety_min_temp_c:
            self._ems_mode = EMSMode.NORMAL
            self._ems_timer_seconds = 0.0
            return True

        if current_temp_c >= self._config.safety_max_temp_c:
            self._ems_mode = EMSMode.NORMAL
            self._ems_timer_seconds = 0.0
            return False

        # Priority 2: Execute active EMS grid override command
        if self._ems_timer_seconds > 0.0:
            self._ems_timer_seconds = max(0.0, self._ems_timer_seconds - dt_seconds)
            active_mode: EMSMode = self._ems_mode
            if self._ems_timer_seconds <= 0.0:
                self._ems_mode = EMSMode.NORMAL

            if active_mode == EMSMode.CURTAIL:
                return False
            if active_mode == EMSMode.BOOST:
                return True

        # Priority 3: Standard thermostat hysteresis deadband control
        half_band: float = self._deadband_c / 2.0
        if current_temp_c <= self._setpoint_temp_c - half_band:
            return True
        if current_temp_c >= self._setpoint_temp_c + half_band:
            return False

        return self._heater_on


class _TickGenSubscriptionHandler:
    """Asyncua subscription handler forwarding CurrentTick updates to an asyncio queue."""

    def __init__(self, tick_queue: asyncio.Queue[int]) -> None:
        """
        Initialize the subscription handler with an outbound tick queue.

        Params:
            tick_queue: Asyncio queue receiving integer CurrentTick values
        Returns:
            None
        Raises:
            ValueError: If tick_queue is None
        """
        if tick_queue is None:
            _log.error("_TickGenSubscriptionHandler requires a valid asyncio.Queue.")
            raise ValueError("tick_queue must not be None.")
        self._tick_queue: asyncio.Queue[int] = tick_queue  # Outbound queue of emitted ticks

    # ------------------ Public Functions ------------------

    def datachange_notification(self, node: Node, val: Any, data: Any) -> None:
        """
        Enqueue newly received CurrentTick values without blocking the asyncua event loop.

        Params:
            node: Monitored OPC UA Node
            val: Updated value from TickGenerator.CurrentTick
            data: OPC UA DataChangeNotification metadata
        Returns:
            None
        Raises:
            None
        """
        if val is None or isinstance(val, bool):
            return
        try:
            self._tick_queue.put_nowait(int(val))
        except (TypeError, ValueError) as exc:
            _log.warning(f"Ignored non-integer CurrentTick notification '{val}': {exc}")


class TCLOpcUaServer:
    """OPC UA server exposing the TCL digital twin and synchronizing with TickGen."""

    def __init__(self, config: TCLConfig, unit: TCLHeatingUnit) -> None:
        """
        Initialize the OPC UA server wrapper for a TCLHeatingUnit instance.

        Params:
            config: Validated TCLConfig instance
            unit: TCLHeatingUnit controller instance to expose
        Returns:
            None
        Raises:
            ValueError: If config or unit is None or has an invalid type
        """
        if config is None or not isinstance(config, TCLConfig):
            _log.error("TCLOpcUaServer requires a valid TCLConfig instance.")
            raise ValueError("config must be a TCLConfig instance.")

        if unit is None or not isinstance(unit, TCLHeatingUnit):
            _log.error("TCLOpcUaServer requires a valid TCLHeatingUnit instance.")
            raise ValueError("unit must be a TCLHeatingUnit instance.")

        self._config: TCLConfig = config.model_copy(deep=True)                        # Server configuration
        self._unit: TCLHeatingUnit = unit                                            # Underlying TCL simulation unit
        self._server: Server = Server()                                              # asyncua Server instance
        self._ns_idx: int = 0                                                        # Registered OPC UA namespace index
        self._ems_enum_node_id: ua.NodeId = ua.NodeId(ua.Int32(ObjectIds.Int32))     # Custom EMSMode DataType NodeId
        self._nodes: Dict[str, Node] = {}                                            # Map of OPC UA variable nodes
        self._last_processed_tick: Optional[int] = None                              # Last TickGen tick processed
        self._last_simulation_time: str = ""                                         # ISO timestamp of latest tick

    # ------------------ Public Functions ------------------

    def update_sim_dt(self, new_sim_dt_seconds: float) -> None:
        """
        Update the fallback simulation step duration in seconds.

        Params:
            new_sim_dt_seconds: New simulated time step per tick in seconds
        Returns:
            None
        Raises:
            ValueError: If new_sim_dt_seconds is not strictly positive
        """
        if not isinstance(new_sim_dt_seconds, (int, float)) or isinstance(new_sim_dt_seconds, bool) or new_sim_dt_seconds <= 0.0:
            _log.error(f"Invalid SimDtSeconds: {new_sim_dt_seconds}")
            raise ValueError("SimDtSeconds must be strictly positive.")
        self._config.sim_dt_seconds = float(new_sim_dt_seconds)

    async def start_and_run(self) -> None:
        """
        Configure the OPC UA address space, start the server, and run clock synchronization.

        Params:
            None
        Returns:
            None
        Raises:
            RuntimeError: If server initialization or startup fails
        """
        await self._initialize_address_space()
        async with self._server:
            _log.info(
                f"OPC UA TCL server listening at {self._config.endpoint_url} "
                f"(tick_source={self._config.tick_source})"
            )
            rw_sync_task: asyncio.Task[None] = asyncio.create_task(self._rw_sync_loop())
            try:
                if self._config.tick_source == TickSourceMode.TICKGEN:
                    await self._run_tickgen_subscription_loop()
                elif self._config.tick_source == TickSourceMode.AUTONOMOUS:
                    await self._run_autonomous_loop()
                else:
                    await asyncio.Event().wait()
            finally:
                rw_sync_task.cancel()

    # ------------------ Helper Functions ------------------

    # ------ clock synchronization loops ------

    async def _rw_sync_loop(self) -> None:
        """
        Continuously poll writable OPC UA nodes so client updates apply immediately.

        Params:
            None
        Returns:
            None
        Raises:
            None
        """
        while True:
            await self._sync_rw_inputs()
            await asyncio.sleep(0.25)

    async def _run_autonomous_loop(self) -> None:
        """
        Advance the simulation on an internal wall-clock timer when TickGen is disabled.

        Params:
            None
        Returns:
            None
        Raises:
            None
        """
        while True:
            await self._sync_rw_inputs()
            self._execute_safe_step(self._config.sim_dt_seconds)
            await self._publish_state()
            await asyncio.sleep(self._config.tick_interval_seconds)

    async def _run_tickgen_subscription_loop(self) -> None:
        """
        Connect to the TickGen OPC UA server and step the TCL device on each new tick.

        Params:
            None
        Returns:
            None
        Raises:
            None
        """
        while True:
            try:
                await self._subscribe_and_consume_ticks()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                _log.warning(
                    f"TickGen connection lost or unavailable ({exc}); "
                    f"retrying in {self._config.tickgen_reconnect_seconds:.1f}s..."
                )
                await asyncio.sleep(self._config.tickgen_reconnect_seconds)

    async def _subscribe_and_consume_ticks(self) -> None:
        """
        Establish an OPC UA subscription on TickGenerator.CurrentTick and process ticks.

        Params:
            None
        Returns:
            None
        Raises:
            Exception: Propagates connection or subscription errors to the retry supervisor
        """
        tick_queue: asyncio.Queue[int] = asyncio.Queue()
        handler = _TickGenSubscriptionHandler(tick_queue)

        async with Client(url=self._config.tickgen_endpoint_url, timeout=5.0) as client:
            ns_idx: int = await client.get_namespace_index(TICKGEN_NAMESPACE_URI)
            ua_ns_idx: ua.Int16 = ua.Int16(ns_idx)
            tick_node: Node = client.get_node(ua.NodeId(ua.String(TICKGEN_CURRENT_TICK_ID), ua_ns_idx))
            sim_minutes_node: Node = client.get_node(ua.NodeId(ua.String(TICKGEN_SIM_MINUTES_ID), ua_ns_idx))
            sim_time_node: Node = client.get_node(ua.NodeId(ua.String(TICKGEN_SIM_TIME_ID), ua_ns_idx))

            # Read simulated tick duration from TickGen (default 15 minutes -> 900 seconds)
            raw_minutes = await sim_minutes_node.read_value()
            dt_seconds: float = float(raw_minutes) * 60.0 if raw_minutes else self._config.sim_dt_seconds
            self._config.sim_dt_seconds = dt_seconds

            # Reset local baseline on each fresh subscription so initial value is treated as state snapshot
            self._last_processed_tick = None
            subscription = await client.create_subscription(period=50.0, handler=handler)
            await subscription.subscribe_data_change(tick_node)
            _log.info(
                f"Subscribed to TickGen at {self._config.tickgen_endpoint_url} "
                f"(SimulatedTickMinutes={raw_minutes}, dt={dt_seconds:.1f}s)"
            )

            while True:
                emitted_tick: int = await tick_queue.get()
                await self._handle_tick_notification(emitted_tick, dt_seconds, sim_time_node)

    async def _handle_tick_notification(
        self,
        emitted_tick: int,
        dt_seconds: float,
        sim_time_node: Node,
    ) -> None:
        """
        Evaluate an incoming CurrentTick value and execute one simulation step if newly emitted.

        Params:
            emitted_tick: Received uint64 tick counter from TickGen
            dt_seconds: Simulated step duration in seconds
            sim_time_node: OPC UA node for TickGenerator.SimulationTime
        Returns:
            None
        Raises:
            None
        """
        # Handle TickGen Reset(StartTime) where CurrentTick returns to 0
        if emitted_tick == 0:
            self._last_processed_tick = 0
            _log.info("TickGen reset detected (CurrentTick=0); awaiting tick 1.")
            return

        # Ignore initial monitored-item state snapshot upon subscription startup
        if self._last_processed_tick is None:
            self._last_processed_tick = emitted_tick
            _log.info(f"Synchronized initial TickGen baseline at CurrentTick={emitted_tick}.")
            return

        # Ignore duplicate notifications for an already-processed tick
        if emitted_tick <= self._last_processed_tick:
            return

        self._last_processed_tick = emitted_tick
        try:
            sim_time_val = await sim_time_node.read_value()
            if isinstance(sim_time_val, datetime):
                self._last_simulation_time = sim_time_val.isoformat()
            elif sim_time_val is not None:
                self._last_simulation_time = str(sim_time_val)
        except Exception as exc:
            _log.warning(f"Could not read TickGenerator.SimulationTime for tick {emitted_tick}: {exc}")

        await self._sync_rw_inputs()
        self._execute_safe_step(dt_seconds, tick_number=emitted_tick)
        await self._publish_state()

    # ------ address space builders ------

    async def _initialize_address_space(self) -> None:
        """
        Build the TCL device information model and isolated SimulationControl object.

        Params:
            None
        Returns:
            None
        Raises:
            None
        """
        await self._server.init()
        self._server.set_endpoint(self._config.endpoint_url)
        self._server.set_server_name(f"SmartGrid-{self._config.device_name}")
        self._ns_idx = await self._server.register_namespace(self._config.namespace_uri)

        # Register EMSMode enumeration type (0: Normal | 1: Curtail | 2: Boost)
        base_enum: Node = self._server.get_node(ObjectIds.Enumeration)
        ems_enum_type: Node = await base_enum.add_data_type(self._ns_idx, "EMSMode")
        await ems_enum_type.add_property(
            self._ns_idx,
            "EnumStrings",
            [ua.LocalizedText("Normal"), ua.LocalizedText("Curtail"), ua.LocalizedText("Boost")],
        )
        self._ems_enum_node_id = ems_enum_type.nodeid

        # Register ObjectTypes for TCL device and Configuration sub-object
        base_obj_type: Node = self._server.get_node(ObjectIds.BaseObjectType)
        tcl_obj_type: Node = await base_obj_type.add_object_type(
            self._ns_idx,
            "ThermostaticallyControlledLoadType",
        )
        cfg_obj_type: Node = await base_obj_type.add_object_type(
            self._ns_idx,
            "ThermostaticallyControlledLoadConfigurationType",
        )

        # Instantiate strict TCL device object and mandatory Configuration child
        objects_node: Node = self._server.get_objects_node()
        device_obj: Node = await objects_node.add_object(
            self._ns_idx,
            self._config.device_name,
            tcl_obj_type.nodeid,
        )
        await device_obj.add_object(self._ns_idx, "Configuration", cfg_obj_type.nodeid)

        # Create isolated SimulationControl sibling node so TCL device schema stays pure
        sim_ctrl_obj: Node = await objects_node.add_object(self._ns_idx, "SimulationControl")

        await self._create_device_variables(device_obj)
        await self._register_device_methods(device_obj)
        await self._initialize_simulation_control_node(sim_ctrl_obj)
        await self._publish_state()

    async def _create_device_variables(self, device_obj: Node) -> None:
        """
        Create Read-Only and Read-Write OPC UA variables defined in the TCL device model.

        Params:
            device_obj: Parent OPC UA device Node
        Returns:
            None
        Raises:
            None
        """
        state: TCLStateSnapshot = self._unit.get_state()

        # Read-Only telemetry and configuration bounds
        self._nodes["NominalPower"] = await device_obj.add_variable(
            self._ns_idx, "NominalPower", float(state.nominal_power_kw), ua.VariantType.Double
        )
        self._nodes["IsActive"] = await device_obj.add_variable(
            self._ns_idx, "IsActive", bool(state.is_active), ua.VariantType.Boolean
        )
        self._nodes["CurrentPower"] = await device_obj.add_variable(
            self._ns_idx, "CurrentPower", float(state.current_power_kw), ua.VariantType.Double
        )
        self._nodes["CurrentTemp"] = await device_obj.add_variable(
            self._ns_idx, "CurrentTemp", float(state.current_temp_c), ua.VariantType.Double
        )
        self._nodes["SafetyMinTemp"] = await device_obj.add_variable(
            self._ns_idx, "SafetyMinTemp", float(state.safety_min_temp_c), ua.VariantType.Double
        )
        self._nodes["SafetyMaxTemp"] = await device_obj.add_variable(
            self._ns_idx, "SafetyMaxTemp", float(state.safety_max_temp_c), ua.VariantType.Double
        )
        self._nodes["EMSMode"] = await device_obj.add_variable(
            self._ns_idx,
            "EMSMode",
            int(state.ems_mode),
            varianttype=ua.VariantType.Int32,
            datatype=self._ems_enum_node_id,
        )
        self._nodes["EMSTimer"] = await device_obj.add_variable(
            self._ns_idx, "EMSTimer", float(state.ems_timer_seconds), ua.VariantType.Double
        )
        self._nodes["EnergyTick"] = await device_obj.add_variable(
            self._ns_idx, "EnergyTick", float(state.energy_tick_kwh), ua.VariantType.Double
        )
        self._nodes["TotalEnergy"] = await device_obj.add_variable(
            self._ns_idx, "TotalEnergy", float(state.total_energy_kwh), ua.VariantType.Double
        )

        # Read-Write user configuration parameters
        self._nodes["SetpointTemp"] = await device_obj.add_variable(
            self._ns_idx, "SetpointTemp", float(state.setpoint_temp_c), ua.VariantType.Double
        )
        await self._nodes["SetpointTemp"].set_writable()

        self._nodes["Deadband"] = await device_obj.add_variable(
            self._ns_idx, "Deadband", float(state.deadband_c), ua.VariantType.Double
        )
        await self._nodes["Deadband"].set_writable()

    async def _register_device_methods(self, device_obj: Node) -> None:
        """
        Bind SetEMSMode and Step callable methods onto the OPC UA device object.

        Params:
            device_obj: Parent OPC UA device Node
        Returns:
            None
        Raises:
            None
        """
        @uamethod
        def set_ems_mode_rpc(parent: Any, mode: int, duration_seconds: int) -> bool:
            """Handle external OPC UA SetEMSMode method invocation."""
            return self._unit.set_ems_mode(mode=mode, duration_seconds=int(duration_seconds))

        @uamethod
        def step_rpc(parent: Any, dt_seconds: float) -> Tuple[float, float]:
            """Handle external OPC UA Step method invocation."""
            return self._execute_safe_step(float(dt_seconds))

        # Define explicit OPC UA Argument metadata matching the information model
        mode_in = ua.Argument()
        mode_in.Name = "mode"
        mode_in.DataType = self._ems_enum_node_id
        mode_in.ValueRank = ua.Int32(-1)
        mode_in.Description = ua.LocalizedText("EMSMode (0: Normal, 1: Curtail, 2: Boost)")

        duration_in = ua.Argument()
        duration_in.Name = "duration_seconds"
        duration_in.DataType = ua.NodeId(ua.Int32(ObjectIds.UInt32))
        duration_in.ValueRank = ua.Int32(-1)
        duration_in.Description = ua.LocalizedText("Override duration in seconds")

        accepted_out = ua.Argument()
        accepted_out.Name = "request_accepted"
        accepted_out.DataType = ua.NodeId(ua.Int32(ObjectIds.Boolean))
        accepted_out.ValueRank = ua.Int32(-1)
        accepted_out.Description = ua.LocalizedText("True if EMS command was accepted")

        await device_obj.add_method(
            self._ns_idx,
            "SetEMSMode",
            set_ems_mode_rpc,
            [mode_in, duration_in],
            [accepted_out],
        )
        await device_obj.add_method(
            self._ns_idx,
            "Step",
            step_rpc,
            [ua.VariantType.Double],
            [ua.VariantType.Double, ua.VariantType.Double],
        )

    async def _initialize_simulation_control_node(self, sim_ctrl_obj: Node) -> None:
        """
        Attach simulator-only tuning, reset, and TickGen status nodes to SimulationControl.

        Params:
            sim_ctrl_obj: Separate SimulationControl ObjectNode
        Returns:
            None
        Raises:
            None
        """
        self._nodes["SimDtSeconds"] = await sim_ctrl_obj.add_variable(
            self._ns_idx, "SimDtSeconds", float(self._config.sim_dt_seconds), ua.VariantType.Double
        )
        await self._nodes["SimDtSeconds"].set_writable()

        self._nodes["LastProcessedTick"] = await sim_ctrl_obj.add_variable(
            self._ns_idx, "LastProcessedTick", 0, ua.VariantType.UInt64
        )
        self._nodes["LastSimulationTime"] = await sim_ctrl_obj.add_variable(
            self._ns_idx, "LastSimulationTime", "", ua.VariantType.String
        )

        @uamethod
        def reset_simulation_rpc(
            parent: Any,
            nominal_power_kw: float,
            safety_min_temp_c: float,
            safety_max_temp_c: float,
            initial_temp_c: float,
            ambient_temp_c: float,
            thermal_resistance_c_per_kw: float,
            thermal_capacitance_kwh_per_c: float,
        ) -> bool:
            """Handle external OPC UA ResetSimulation method invocation."""
            return self._unit.reset_simulation(
                nominal_power_kw=float(nominal_power_kw),
                safety_min_temp_c=float(safety_min_temp_c),
                safety_max_temp_c=float(safety_max_temp_c),
                initial_temp_c=float(initial_temp_c),
                ambient_temp_c=float(ambient_temp_c),
                thermal_resistance_c_per_kw=float(thermal_resistance_c_per_kw),
                thermal_capacitance_kwh_per_c=float(thermal_capacitance_kwh_per_c),
            )

        await sim_ctrl_obj.add_method(
            self._ns_idx,
            "ResetSimulation",
            reset_simulation_rpc,
            [ua.VariantType.Double] * 7,
            [ua.VariantType.Boolean],
        )

    # ------ state synchronization ------

    async def _sync_rw_inputs(self) -> None:
        """
        Read client-writable OPC UA nodes and apply validated changes to the simulation.

        Params:
            None
        Returns:
            None
        Raises:
            None
        """
        state: TCLStateSnapshot = self._unit.get_state()

        # Synchronize SetpointTemp writes with fallback recovery on invalid input
        raw_setpoint = await self._nodes["SetpointTemp"].read_value()
        if raw_setpoint != state.setpoint_temp_c:
            try:
                self._unit.update_setpoint(float(raw_setpoint))
                _log.info(f"Updated SetpointTemp via OPC UA to {float(raw_setpoint):.2f}°C")
            except ValueError as exc:
                _log.warning(f"Reverting invalid SetpointTemp '{raw_setpoint}': {exc}")
                await self._nodes["SetpointTemp"].write_value(
                    ua.Variant(float(state.setpoint_temp_c), ua.VariantType.Double)
                )

        # Synchronize Deadband writes with fallback recovery on invalid input
        raw_deadband = await self._nodes["Deadband"].read_value()
        if raw_deadband != state.deadband_c:
            try:
                self._unit.update_deadband(float(raw_deadband))
                _log.info(f"Updated Deadband via OPC UA to {float(raw_deadband):.2f}°C")
            except ValueError as exc:
                _log.warning(f"Reverting invalid Deadband '{raw_deadband}': {exc}")
                await self._nodes["Deadband"].write_value(
                    ua.Variant(float(state.deadband_c), ua.VariantType.Double)
                )

        # Synchronize SimDtSeconds writes on SimulationControl
        raw_sim_dt = await self._nodes["SimDtSeconds"].read_value()
        if raw_sim_dt != self._config.sim_dt_seconds:
            try:
                self.update_sim_dt(float(raw_sim_dt))
                _log.info(f"Updated SimDtSeconds via OPC UA to {float(raw_sim_dt):.2f}s")
            except ValueError as exc:
                _log.warning(f"Reverting invalid SimDtSeconds '{raw_sim_dt}': {exc}")
                await self._nodes["SimDtSeconds"].write_value(
                    ua.Variant(float(self._config.sim_dt_seconds), ua.VariantType.Double)
                )

    async def _publish_state(self) -> None:
        """
        Write the latest TCLStateSnapshot and TickGen sync state to the OPC UA address space.

        Params:
            None
        Returns:
            None
        Raises:
            None
        """
        state: TCLStateSnapshot = self._unit.get_state()
        await self._nodes["NominalPower"].write_value(
            ua.Variant(float(state.nominal_power_kw), ua.VariantType.Double)
        )
        await self._nodes["IsActive"].write_value(
            ua.Variant(bool(state.is_active), ua.VariantType.Boolean)
        )
        await self._nodes["CurrentPower"].write_value(
            ua.Variant(float(state.current_power_kw), ua.VariantType.Double)
        )
        await self._nodes["CurrentTemp"].write_value(
            ua.Variant(float(state.current_temp_c), ua.VariantType.Double)
        )
        await self._nodes["SafetyMinTemp"].write_value(
            ua.Variant(float(state.safety_min_temp_c), ua.VariantType.Double)
        )
        await self._nodes["SafetyMaxTemp"].write_value(
            ua.Variant(float(state.safety_max_temp_c), ua.VariantType.Double)
        )
        await self._nodes["EMSMode"].write_value(
            ua.Variant(int(state.ems_mode), ua.VariantType.Int32)
        )
        await self._nodes["EMSTimer"].write_value(
            ua.Variant(float(state.ems_timer_seconds), ua.VariantType.Double)
        )
        await self._nodes["EnergyTick"].write_value(
            ua.Variant(float(state.energy_tick_kwh), ua.VariantType.Double)
        )
        await self._nodes["TotalEnergy"].write_value(
            ua.Variant(float(state.total_energy_kwh), ua.VariantType.Double)
        )
        await self._nodes["SetpointTemp"].write_value(
            ua.Variant(float(state.setpoint_temp_c), ua.VariantType.Double)
        )
        await self._nodes["Deadband"].write_value(
            ua.Variant(float(state.deadband_c), ua.VariantType.Double)
        )
        await self._nodes["SimDtSeconds"].write_value(
            ua.Variant(float(self._config.sim_dt_seconds), ua.VariantType.Double)
        )
        await self._nodes["LastProcessedTick"].write_value(
            ua.Variant(int(self._last_processed_tick or 0), ua.VariantType.UInt64)
        )
        await self._nodes["LastSimulationTime"].write_value(
            ua.Variant(self._last_simulation_time, ua.VariantType.String)
        )

    def _execute_safe_step(self, dt_seconds: float, tick_number: Optional[int] = None) -> Tuple[float, float]:
        """
        Execute a simulation tick while catching non-critical step validation errors.

        Params:
            dt_seconds: Simulation step duration in seconds
            tick_number: Optional TickGen tick index for structured logging
        Returns:
            Tuple of (current_power_kw, energy_tick_kwh), or (0.0, 0.0) on invalid step
        Raises:
            None
        """
        try:
            power_kw, energy_kwh = self._unit.step(dt_seconds)
            state: TCLStateSnapshot = self._unit.get_state()
            tick_prefix: str = f"Tick #{tick_number} | " if tick_number is not None else ""
            _log.info(
                f"{tick_prefix}dt={dt_seconds:.1f}s | T={state.current_temp_c:.2f}°C | "
                f"On={state.is_active} | P={power_kw:.2f}kW | E_tick={energy_kwh:.4f}kWh | "
                f"Mode={state.ems_mode.name}"
            )
            return power_kw, energy_kwh
        except ValueError as exc:
            _log.warning(f"Skipped invalid simulation tick (dt={dt_seconds}): {exc}")
            return 0.0, 0.0


def load_config_from_env() -> TCLConfig:
    """
    Build a TCLConfig instance from Docker environment variables with safe defaults.

    Params:
        None
    Returns:
        Validated TCLConfig instance
    Raises:
        ValueError: If environment variables contain invalid configuration values
    """
    tick_source_raw: str = os.getenv("TICK_SOURCE", TickSourceMode.TICKGEN).strip().lower()
    if tick_source_raw not in {TickSourceMode.TICKGEN, TickSourceMode.AUTONOMOUS, TickSourceMode.MANUAL}:
        _log.error(f"Invalid TICK_SOURCE '{tick_source_raw}'.")
        raise ValueError("TICK_SOURCE must be 'tickgen', 'autonomous', or 'manual'.")

    raw_env: Dict[str, Any] = {
        "device_name": os.getenv("DEVICE_NAME", "TCLHeatingUnit_01"),
        "endpoint_url": os.getenv("OPCUA_ENDPOINT", "opc.tcp://0.0.0.0:4840/smartgrid/tcl/"),
        "tick_source": tick_source_raw,
        "tickgen_endpoint_url": os.getenv(
            "TICKGEN_ENDPOINT",
            "opc.tcp://tickgen:4840/AdaptiveEnergySystem/TickGen",
        ),
        "tickgen_reconnect_seconds": float(os.getenv("TICKGEN_RECONNECT_SECONDS", "2.0")),
        "nominal_power_kw": float(os.getenv("NOMINAL_POWER_KW", "2.0")),
        "setpoint_temp_c": float(os.getenv("SETPOINT_TEMP_C", "21.0")),
        "deadband_c": float(os.getenv("DEADBAND_C", "1.0")),
        "safety_min_temp_c": float(os.getenv("SAFETY_MIN_TEMP_C", "18.0")),
        "safety_max_temp_c": float(os.getenv("SAFETY_MAX_TEMP_C", "25.0")),
        "initial_temp_c": float(os.getenv("INITIAL_TEMP_C", "20.0")),
        "ambient_temp_c": float(os.getenv("AMBIENT_TEMP_C", "5.0")),
        "sim_dt_seconds": float(os.getenv("SIM_DT_SECONDS", "900.0")),
        "tick_interval_seconds": float(os.getenv("TICK_INTERVAL_SECONDS", "1.0")),
    }
    return TCLConfig(**raw_env)


async def main() -> None:
    """
    Initialize logging, construct the TCL digital twin components, and start the OPC UA server.

    Params:
        None
    Returns:
        None
    Raises:
        None
    """
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    logging.getLogger("asyncua").setLevel(logging.WARNING)
    config: TCLConfig = load_config_from_env()
    thermal_zone = ThermalZoneSimulator(
        initial_temp_c=config.initial_temp_c,
        ambient_temp_c=config.ambient_temp_c,
        thermal_resistance_c_per_kw=config.thermal_resistance_c_per_kw,
        thermal_capacitance_kwh_per_c=config.thermal_capacitance_kwh_per_c,
    )
    heating_unit = TCLHeatingUnit(config=config, thermal_zone=thermal_zone)
    opcua_server = TCLOpcUaServer(config=config, unit=heating_unit)
    await opcua_server.start_and_run()


if __name__ == "__main__":
    asyncio.run(main())
