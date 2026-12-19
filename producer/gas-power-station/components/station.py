"""State of the gas power station as a whole."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from enum import IntEnum

from asyncua import Server, ua
from config import StationConfig

from . import generator, methods, turbine

NAME = "Station"
STATE_TYPE = "GasPowerStation.StationState"
STATE = "GasPowerStation.State"
ENERGY_DELIVERED = "GasPowerStation.EnergyDelivered"
TICK = "GasPowerStation.Tick"
SIMULATION_TIME = "GasPowerStation.SimulationTime"
TICKGEN_CONNECTED = "GasPowerStation.TickGenConnected"
CONFIGURATION = "GasPowerStation.Configuration"

logger = logging.getLogger(f"gas_power_station.{NAME.lower()}")

# The station's fixed settings as read-only properties:
# browse name, config field, description.
CONFIGURATION_PROPERTIES = (
    ("MaxPower", "max_power_kw", "Generator output at 100 % turning rate, in kW"),
    (
        "MaxOutflowRate",
        "max_outflow_rate_kw",
        "Upper limit for the power, in kW",
    ),
    ("MaxFillLevel", "max_fill_level_kwh", "Capacity of the tank, in kWh"),
    (
        "StartFillLevel",
        "start_fill_level_kwh",
        "FillLevel the tank starts with, in kWh",
    ),
    (
        "MaxInflowRate",
        "max_inflow_rate_kw",
        "Initial inflow and the largest accepted by SetInflow, in kW",
    ),
    (
        "RunTurningRate",
        "run_turning_rate_percent",
        "TurningRateSetpoint the turbine starts with, in %",
    ),
    (
        "MinTurningRate",
        "min_turning_rate_percent",
        "Lowest turning rate the turbine runs at, in %",
    ),
    (
        "MaxTurningRate",
        "max_turning_rate_percent",
        "Largest turning rate accepted by SetTurningRate, in %",
    ),
)


class StationState(IntEnum):
    """What the turbine is doing in the current tick."""

    OFF = 0
    RUNNING = 1
    THROTTLED = 2
    TANK_EMPTY = 3


def state_at(setpoint_percent: float, turning_rate_percent: float) -> StationState:
    """Derive the state from the setpoint and the rate the turbine turned at."""
    if setpoint_percent == 0.0:
        return StationState.OFF
    if turning_rate_percent == 0.0:
        return StationState.TANK_EMPTY
    if turning_rate_percent < setpoint_percent:
        return StationState.THROTTLED
    return StationState.RUNNING


class Station:
    """Publishes the station's tick, energy and state; reacts to one tick at a time."""

    def __init__(
        self,
        server: Server,
        ns: int,
        config: StationConfig,
        tank,
        turbine: turbine.Turbine,
        generator: generator.Generator,
    ) -> None:
        self._state = server.get_node(ua.NodeId(STATE, ns))
        self._energy_delivered = server.get_node(ua.NodeId(ENERGY_DELIVERED, ns))
        self._tick = server.get_node(ua.NodeId(TICK, ns))
        self._simulation_time = server.get_node(ua.NodeId(SIMULATION_TIME, ns))
        self._tickgen_connected = server.get_node(ua.NodeId(TICKGEN_CONNECTED, ns))
        self._tank = tank
        self._turbine = turbine
        self._generator = generator
        self._config = config

    async def apply_tick(
        self, number: int, simulation_time: datetime, hours: float
    ) -> None:
        """Add this tick's energy and publish what the components decided."""
        power_kw = await self._generator.power.read_value()
        energy_delivered_kwh = await self._energy_delivered.read_value()
        setpoint_pc = await self._turbine.setpoint.read_value()
        turning_rate_pc = await self._turbine.turning_rate.read_value()
        state = state_at(setpoint_pc, turning_rate_pc)
        await self._energy_delivered.write_value(
            ua.Variant(energy_delivered_kwh + power_kw * hours, ua.VariantType.Double)
        )
        await self._state.write_value(ua.Variant(int(state), ua.VariantType.Int32))
        await self._tick.write_value(ua.Variant(number, ua.VariantType.UInt64))
        await self._simulation_time.write_value(
            ua.Variant(simulation_time, ua.VariantType.DateTime)
        )

    async def state_name(self) -> str:
        """The name of the published state."""
        return StationState(await self._state.read_value()).name

    async def set_tickgen_connected(self, connected: bool) -> None:
        """Publish whether the station is subscribed to TickGen."""
        await self._tickgen_connected.write_value(
            ua.Variant(connected, ua.VariantType.Boolean)
        )


async def build(server: Server, station: Node, ns: int, config: StationConfig) -> None:
    """Add the station's state type, its variables and its configuration."""
    state_type = await server.get_node(ua.ObjectIds.Enumeration).add_data_type(
        ua.NodeId(STATE_TYPE, ns), ua.QualifiedName("StationState", ns)
    )
    await state_type.add_property(
        ua.NodeId(f"{STATE_TYPE}.EnumStrings", ns),
        ua.QualifiedName("EnumStrings", 0),
        [ua.LocalizedText(state.name) for state in StationState],
    )

    variables = (
        (
            STATE,
            "State",
            int(StationState.OFF),
            ua.VariantType.Int32,
            state_type.nodeid,
            "What the turbine is doing in the current tick",
        ),
        (
            ENERGY_DELIVERED,
            "EnergyDelivered",
            0.0,
            ua.VariantType.Double,
            ua.ObjectIds.Double,
            "Energy the station has fed into the grid since it started, in kWh",
        ),
        (
            TICK,
            "Tick",
            0,
            ua.VariantType.UInt64,
            ua.ObjectIds.UInt64,
            "Number of the most recent TickGen tick processed",
        ),
        (
            SIMULATION_TIME,
            "SimulationTime",
            datetime(1970, 1, 1, tzinfo=timezone.utc),
            ua.VariantType.DateTime,
            ua.ObjectIds.DateTime,
            "Simulation time of the most recent tick processed",
        ),
        (
            TICKGEN_CONNECTED,
            "TickGenConnected",
            False,
            ua.VariantType.Boolean,
            ua.ObjectIds.Boolean,
            "Whether the station is subscribed to TickGen",
        ),
    )
    for node_id, name, value, variant_type, data_type, description in variables:
        await methods.add_variable(
            station, ns, node_id, name, value, variant_type, data_type, description
        )

    configuration = await station.add_object(
        ua.NodeId(CONFIGURATION, ns), ua.QualifiedName("Configuration", ns)
    )
    for name, field, description in CONFIGURATION_PROPERTIES:
        await methods.add_variable(
            configuration,
            ns,
            f"{CONFIGURATION}.{name}",
            name,
            float(getattr(config, field)),
            ua.VariantType.Double,
            ua.ObjectIds.Double,
            description,
            as_property=True,
        )
