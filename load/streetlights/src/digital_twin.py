"""OPC UA digital twin for a group of streetlights.

The twin only translates OPC UA variables and methods to calls on
:class:`~src.simulation.StreetlightsSimulation`.  All physical
behaviour lives in the simulation module.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from aes_opcua import NAMESPACE_URI, OpcUaService
from asyncua import ua
from asyncua.common.methods import uamethod
from asyncua.common.node import Node
from asyncua.ua.object_ids import ObjectIds

from .config import StreetlightsConfig
from .constants import (
    APPLICATION_URI,
    PRODUCT_NAME,
    SERVER_NAME,
    SOFTWARE_VERSION,
)
from .simulation import Season, StreetlightsSimulation, StreetlightsSnapshot

_log = logging.getLogger("streetlights.digital_twin")

_UNSET_SIMULATION_TIME = datetime(2000, 1, 1, tzinfo=timezone.utc)
_SCHEDULE_DATE = datetime(2000, 1, 1, tzinfo=timezone.utc)


def _as_utc(value: datetime | None) -> datetime:
    if value is None:
        return _UNSET_SIMULATION_TIME
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _schedule_datetime(minute: int) -> datetime:
    """Return a placeholder-date DateTime at ``minute`` after midnight."""
    return _SCHEDULE_DATE.replace(hour=minute // 60, minute=minute % 60)


def _minute_of_day(value: datetime) -> int:
    """Extract minutes after midnight from a DateTime schedule value."""
    if not isinstance(value, datetime):
        raise ValueError(f"expected a DateTime, got {type(value).__name__}")
    return value.hour * 60 + value.minute


def _simulated_window(state: StreetlightsSnapshot) -> str:
    """Start/end of the simulated tick as one log field."""
    if state.simulation_time is None or state.tick_minutes is None:
        return "unknown"
    start = _as_utc(state.simulation_time)
    end = start + timedelta(minutes=state.tick_minutes)
    return (
        f"{start.isoformat(timespec='seconds')} -> "
        f"{end.isoformat(timespec='seconds')}"
    )


def _state_details(state: StreetlightsSnapshot) -> str:
    season = state.season.name if state.season is not None else "UNKNOWN"
    return f"season={season}, state={'on' if state.is_active else 'off'}"


def _schedule_bounds(state: StreetlightsSnapshot) -> tuple[datetime, datetime]:
    """Return StartTime/StopTime, using a neutral placeholder before tick one."""
    start_minute = state.start_minute if state.start_minute is not None else 0
    stop_minute = state.stop_minute if state.stop_minute is not None else 0
    return _schedule_datetime(start_minute), _schedule_datetime(stop_minute)


async def _make_read_only(node: Node) -> None:
    """Expose a state variable as read-only to OPC UA clients."""
    access_level = ua.AccessLevel.CurrentRead.mask
    for attribute in (ua.AttributeIds.AccessLevel, ua.AttributeIds.UserAccessLevel):
        await node.write_attribute(
            attribute,
            ua.DataValue(ua.Variant(access_level, ua.VariantType.Byte)),
        )


def _argument(name: str, data_type: ua.VariantType | ua.NodeId, description: str) -> ua.Argument:
    argument = ua.Argument()
    argument.Name = name
    argument.DataType = (
        data_type if isinstance(data_type, ua.NodeId) else ua.NodeId(data_type.value)
    )
    argument.ValueRank = -1
    argument.Description = ua.LocalizedText(description)
    return argument


class StreetlightsDigitalTwin(OpcUaService):
    """OPC UA server exposing one streetlight-group simulation."""

    APPLICATION_URI = APPLICATION_URI
    SERVER_NAME = SERVER_NAME
    PRODUCT_NAME = PRODUCT_NAME
    SOFTWARE_VERSION = SOFTWARE_VERSION
    NAMESPACE = NAMESPACE_URI

    def __init__(self, config: StreetlightsConfig, simulation: StreetlightsSimulation) -> None:
        self._config = config
        self.APPLICATION_URI = config.application_uri
        self._simulation = simulation
        self.NAMESPACE = config.namespace_uri
        super().__init__(config)
        self._season_enum_id = ua.NodeId(ua.ObjectIds.Int32)
        self._nodes: dict[str, Node] = {}

    async def start(self) -> None:
        """Build the address space and start listening."""
        await self.setup()
        await self.start_server()

    async def start_server(self) -> None:
        """Open the listener, register with the LDS, and report the endpoint."""
        await super().start_server()
        _log.debug(
            "[server] listening at %s object=%s",
            self._config.endpoint_url(),
            self._config.device_name,
        )

    # ------------------------------------------------------------------
    # Address space
    # ------------------------------------------------------------------

    async def setup_address_space(self) -> None:
        streetlights_type = await self._create_types()

        objects = self.server.get_objects_node()
        device = await objects.add_object(
            self.ns,
            self._config.device_name,
            streetlights_type.nodeid,
            instantiate_optional=False,
        )

        await self._create_variables(device)
        await self._register_methods(device)
        await self._publish_state()

    async def _create_types(self) -> Node:
        base_enum = self.server.get_node(ObjectIds.Enumeration)
        season_enum = await base_enum.add_data_type(self.ns, "SeasonEnum")
        await season_enum.add_property(
            self.ns,
            "EnumStrings",
            [ua.LocalizedText(season.name.title()) for season in Season],
        )
        self._season_enum_id = season_enum.nodeid

        base_object_type = self.server.get_node(ObjectIds.BaseObjectType)
        non_deferrable = await base_object_type.add_object_type(
            self.ns, "NonDeferrableLoadType"
        )
        await non_deferrable.write_attribute(
            ua.AttributeIds.IsAbstract,
            ua.DataValue(ua.Variant(True, ua.VariantType.Boolean)),
        )
        return await non_deferrable.add_object_type(
            self.ns, "StreetlightsType"
        )

    async def _create_variables(self, device: Node) -> None:
        state = self._simulation.snapshot()
        start_time, stop_time = _schedule_bounds(state)

        self._nodes["NominalPowerConsumption"] = await device.add_property(
            self.ns,
            "NominalPowerConsumption",
            float(state.nominal_power_kw),
            ua.VariantType.Double,
        )
        power_node = await device.add_variable(
            self.ns,
            "Power",
            float(state.current_power_kw),
            ua.VariantType.Double,
        )
        await power_node.write_attribute(
            ua.AttributeIds.Description,
            ua.DataValue(
                ua.Variant(
                    ua.LocalizedText(
                        "Power consumed during the current tick (kW); "
                        "negative values denote consumption"
                    ),
                    ua.VariantType.LocalizedText,
                )
            ),
        )
        self._nodes["Power"] = power_node
        self._nodes["ExpectedPower"] = await device.add_variable(
            self.ns,
            "ExpectedPower",
            float(state.expected_power_kw),
            ua.VariantType.Double,
        )
        self._nodes["IsActive"] = await device.add_variable(
            self.ns, "IsActive", bool(state.is_active), ua.VariantType.Boolean
        )
        self._nodes["Scale"] = await device.add_variable(
            self.ns, "Scale", float(state.scale), ua.VariantType.Double
        )
        self._nodes["CurrentSeason"] = await device.add_variable(
            self.ns,
            "CurrentSeason",
            int(state.season) if state.season is not None else -1,
            varianttype=ua.VariantType.Int32,
            datatype=self._season_enum_id,
        )
        self._nodes["StartTime"] = await device.add_variable(
            self.ns,
            "StartTime",
            start_time,
            ua.VariantType.DateTime,
        )
        self._nodes["StopTime"] = await device.add_variable(
            self.ns,
            "StopTime",
            stop_time,
            ua.VariantType.DateTime,
        )
        self._nodes["EnergyTick"] = await device.add_variable(
            self.ns, "EnergyTick", float(state.energy_tick_kwh), ua.VariantType.Double
        )
        self._nodes["TotalEnergy"] = await device.add_variable(
            self.ns,
            "TotalEnergy",
            float(state.total_energy_kwh),
            ua.VariantType.Double,
        )
        self._nodes["SimulationTime"] = await device.add_variable(
            self.ns,
            "SimulationTime",
            _as_utc(state.simulation_time),
            ua.VariantType.DateTime,
        )
        self._nodes["Tick"] = await device.add_variable(
            self.ns, "Tick", int(state.tick), ua.VariantType.UInt64
        )
        self._nodes["TickGenConnected"] = await device.add_variable(
            self.ns,
            "TickGenConnected",
            bool(state.tickgen_connected),
            ua.VariantType.Boolean,
        )

        # Clients configure the twin through methods only, so the state
        # variables must not be writable over OPC UA.
        for node in self._nodes.values():
            await _make_read_only(node)

    async def _register_methods(self, device: Node) -> None:
        season_input = _argument(
            "season", self._season_enum_id, "0=Spring, 1=Summer, 2=Autumn, 3=Winter"
        )
        accepted_output = _argument(
            "accepted", ua.VariantType.Boolean, "True if the command was accepted"
        )

        @uamethod
        async def set_scale_rpc(parent: Any, scale: float) -> bool:
            try:
                self._simulation.set_scale(scale)
            except (TypeError, ValueError) as exc:
                _log.debug(
                    "[server] rejected SetScale(scale=%r): %s, %s",
                    scale,
                    exc,
                    _state_details(self._simulation.snapshot()),
                )
                return False
            await self._publish_state()
            return True

        @uamethod
        async def configure_schedule_rpc(
            parent: Any, season: int, start_time: datetime, stop_time: datetime
        ) -> bool:
            try:
                self._simulation.set_schedule(
                    season,
                    _minute_of_day(start_time),
                    _minute_of_day(stop_time),
                )
            except (TypeError, ValueError) as exc:
                _log.debug(
                    "[server] rejected ConfigureSchedule(season=%r, start=%r, stop=%r): "
                    "%s, %s",
                    season,
                    start_time,
                    stop_time,
                    exc,
                    _state_details(self._simulation.snapshot()),
                )
                return False
            await self._publish_state()
            return True

        @uamethod
        async def step_rpc(
            parent: Any, tick: int, simulation_time: datetime, tick_minutes: int
        ) -> bool:
            try:
                self._simulation.apply_tick(tick, simulation_time, tick_minutes)
            except (TypeError, ValueError) as exc:
                _log.debug(
                    "[server] rejected Step(tick=%r, time=%r, minutes=%r): %s, %s",
                    tick,
                    simulation_time,
                    tick_minutes,
                    exc,
                    _state_details(self._simulation.snapshot()),
                )
                return False
            await self._publish_state()
            state = self._simulation.snapshot()
            window = _simulated_window(state)
            _log.info(
                "tick=%d, simulation_time=%s, power=%.3f kW, expected_power=%.3f kW",
                state.tick,
                window,
                state.current_power_kw,
                state.expected_power_kw,
            )
            _log.debug(
                "[server] tick=%d, simulation_time=%s, %s, "
                "power=%.3f kW, expected_power=%.3f kW, "
                "energy_tick=%.4f kWh, total_energy=%.4f kWh",
                state.tick,
                window,
                _state_details(state),
                state.current_power_kw,
                state.expected_power_kw,
                state.energy_tick_kwh,
                state.total_energy_kwh,
            )
            return True

        @uamethod
        async def reset_simulation_rpc(parent: Any, scale: float) -> bool:
            try:
                self._simulation.reset(scale)
            except (TypeError, ValueError) as exc:
                _log.debug(
                    "[server] rejected ResetSimulation(scale=%r): %s, %s",
                    scale,
                    exc,
                    _state_details(self._simulation.snapshot()),
                )
                return False
            await self._publish_state()
            return True

        @uamethod
        async def set_tickgen_connected_rpc(parent: Any, connected: bool) -> bool:
            self._simulation.set_tickgen_connected(connected)
            await self._publish_state()
            return True

        await device.add_method(
            self.ns,
            "SetScale",
            set_scale_rpc,
            [_argument("scale", ua.VariantType.Double, "Dimming factor from 0 to 1")],
            [accepted_output],
        )
        await device.add_method(
            self.ns,
            "ConfigureSchedule",
            configure_schedule_rpc,
            [
                season_input,
                _argument(
                    "start_time",
                    ua.VariantType.DateTime,
                    "Daily switch-on time; only hour/minute are used (UTC)",
                ),
                _argument(
                    "stop_time",
                    ua.VariantType.DateTime,
                    "Daily switch-off time; only hour/minute are used (UTC)",
                ),
            ],
            [accepted_output],
        )
        await device.add_method(
            self.ns,
            "Step",
            step_rpc,
            [
                _argument("tick", ua.VariantType.UInt64, "TickGen tick number"),
                _argument("simulation_time", ua.VariantType.DateTime, "Start of the tick"),
                _argument("tick_minutes", ua.VariantType.UInt32, "Simulated tick duration"),
            ],
            [accepted_output],
        )
        await device.add_method(
            self.ns,
            "ResetSimulation",
            reset_simulation_rpc,
            [
                _argument("scale", ua.VariantType.Double, "Dimming factor from 0 to 1"),
            ],
            [accepted_output],
        )
        await device.add_method(
            self.ns,
            "SetTickGenConnected",
            set_tickgen_connected_rpc,
            [
                _argument(
                    "connected",
                    ua.VariantType.Boolean,
                    "Set by the tick bridge after connecting to TickGen",
                )
            ],
            [accepted_output],
        )

    # ------------------------------------------------------------------
    # State publishing
    # ------------------------------------------------------------------

    async def _publish_state(self) -> None:
        state: StreetlightsSnapshot = self._simulation.snapshot()
        start_time, stop_time = _schedule_bounds(state)
        writes = {
            "NominalPowerConsumption": ua.Variant(
                float(state.nominal_power_kw), ua.VariantType.Double
            ),
            "Power": ua.Variant(
                float(state.current_power_kw), ua.VariantType.Double
            ),
            "ExpectedPower": ua.Variant(
                float(state.expected_power_kw), ua.VariantType.Double
            ),
            "IsActive": ua.Variant(bool(state.is_active), ua.VariantType.Boolean),
            "Scale": ua.Variant(float(state.scale), ua.VariantType.Double),
            "CurrentSeason": ua.Variant(
                int(state.season) if state.season is not None else -1,
                ua.VariantType.Int32,
            ),
            "StartTime": ua.Variant(start_time, ua.VariantType.DateTime),
            "StopTime": ua.Variant(stop_time, ua.VariantType.DateTime),
            "EnergyTick": ua.Variant(float(state.energy_tick_kwh), ua.VariantType.Double),
            "TotalEnergy": ua.Variant(float(state.total_energy_kwh), ua.VariantType.Double),
            "SimulationTime": ua.Variant(
                _as_utc(state.simulation_time), ua.VariantType.DateTime
            ),
            "Tick": ua.Variant(int(state.tick), ua.VariantType.UInt64),
            "TickGenConnected": ua.Variant(
                bool(state.tickgen_connected), ua.VariantType.Boolean
            ),
        }
        for name, value in writes.items():
            await self._nodes[name].write_value(value)
