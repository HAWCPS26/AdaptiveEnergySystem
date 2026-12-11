"""AsyncUA address space, control methods, and TickGen synchronization for the TCL unit."""

from __future__ import annotations

from datetime import datetime, timezone
import logging
import math
from typing import Any, Callable, Optional

from aes_opcua import OpcUaService, TickGenClient
from asyncua import Node, ua

from .config import TCLConfig
from .constants import SOFTWARE_VERSION
from .model import TCLHeatingUnit
from .schemas import TCLError, TCLErrorKind, TCLStateSnapshot
from .sim_control import SimulationControlExtension

_log = logging.getLogger(__name__)


class TCLHeatingUnitServer(OpcUaService):
    """AsyncUA service exposing the TCL heating unit on the shared discovery network."""

    SERVER_NAME: str = "Adaptive Energy System TCL Heating Unit"
    PRODUCT_NAME: str = "TCLHeatingUnit"
    SOFTWARE_VERSION: str = SOFTWARE_VERSION

    def __init__(self, config: TCLConfig) -> None:
        """
        Initialize the OPC UA server and underlying TCL domain controller.

        Params:
            config: Validated TCLConfig instance
        Returns:
            None
        Raises:
            ValueError: If config is invalid
        """
        super().__init__(config)
        self.APPLICATION_URI: str = config.application_uri       # OPC UA application URI
        self.unit: TCLHeatingUnit = TCLHeatingUnit(config)       # Coupled TCL domain model
        self._sync_started: bool = False                         # TickGen task guard
        self._sim_control: Optional[SimulationControlExtension] = (
            SimulationControlExtension(self) if config.enable_sim_control else None
        )

    # ------------------ Public Functions ------------------

    async def setup_address_space(self) -> None:
        """
        Build the TCLHeatingUnit OPC UA object, variables, methods, and optional sim control.

        Params:
            None
        Returns:
            None
        Raises:
            RuntimeError: If registering writable node callbacks fails
        """
        object_id: ua.NodeId = self._node_id("TCLHeatingUnit")
        self.nodes["Object"] = object_id
        tcl_object: Node = await self.server.nodes.objects.add_object(
            object_id,
            self._qualified_name("TCLHeatingUnit"),
        )
        await self._add_variables(tcl_object)
        await self._add_methods(tcl_object)
        if self._sim_control is not None:
            await self._sim_control.attach()

    def start_sync(self) -> None:
        """
        Discover TickGen via LDS and advance the heating unit on every emitted tick.

        Params:
            None
        Returns:
            None
        Raises:
            None
        """
        if self._sync_started:
            return
        self._sync_started = True
        client = TickGenClient(
            lds_url=self.config.lds_url,
            on_tick=self._on_tick,
            on_connection_change=self._set_tickgen_connected,
            client_name="TCL Heating Unit TickGen Client",
            client_application_uri="urn:AdaptiveEnergySystem:TCLHeatingUnit:TickGenClient",
        )
        self._spawn(client.run(), "tickgen-sync")

    async def stop(self) -> None:
        """
        Stop the OPC UA service and clear TickGen synchronization state.

        Params:
            None
        Returns:
            None
        Raises:
            None
        """
        await super().stop()
        self._sync_started = False

    async def publish_snapshot(self) -> None:
        """
        Publish the latest TCLStateSnapshot with UTC source timestamps to all nodes.

        Params:
            None
        Returns:
            None
        Raises:
            None
        """
        snapshot: TCLStateSnapshot = self.unit.snapshot()
        now: datetime = datetime.now(timezone.utc)
        sim_time: datetime = _fallback_time(snapshot)
        values = (
            ("NominalPower", snapshot.nominal_power_kw, ua.VariantType.Double),
            ("IsActive", snapshot.is_active, ua.VariantType.Boolean),
            ("Power", snapshot.current_power_kw, ua.VariantType.Double),
            ("ExpectedPower", snapshot.expected_power_kw, ua.VariantType.Double),
            ("Scale", snapshot.scale, ua.VariantType.Int32),
            ("CurrentTemp", snapshot.current_temp_c, ua.VariantType.Double),
            ("SetpointTemp", snapshot.setpoint_temp_c, ua.VariantType.Double),
            ("Deadband", snapshot.deadband_c, ua.VariantType.Double),
            ("SafetyMinTemp", snapshot.safety_min_temp_c, ua.VariantType.Double),
            ("SafetyMaxTemp", snapshot.safety_max_temp_c, ua.VariantType.Double),
            ("EMSMode", int(snapshot.ems_mode), ua.VariantType.Int32),
            ("EMSModeName", snapshot.ems_mode.name.title(), ua.VariantType.String),
            ("EMSTimer", snapshot.ems_timer_seconds, ua.VariantType.Double),
            ("EnergyTickKwh", snapshot.energy_tick_kwh, ua.VariantType.Double),
            ("TotalEnergyKwh", snapshot.total_energy_kwh, ua.VariantType.Double),
            ("SimulationTime", sim_time, ua.VariantType.DateTime),
            ("TickGenConnected", snapshot.tickgen_connected, ua.VariantType.Boolean),
        )
        for name, value, variant_type in values:
            data_value = ua.DataValue(
                Value=ua.Variant(value, variant_type),
                SourceTimestamp=now,
            )
            await self.variables[name].write_value(data_value)

    # ------------------ Helper Functions ------------------

    # ------ address space builders ------

    async def _add_variables(self, parent: Node) -> None:
        """
        Create telemetry and writable configuration nodes on TCLHeatingUnit.

        Params:
            parent: Parent TCLHeatingUnit OPC UA Node
        Returns:
            None
        Raises:
            RuntimeError: If any datachange callback registration fails
        """
        snap: TCLStateSnapshot = self.unit.snapshot()
        sim_time: datetime = _fallback_time(snap)
        variable_specs = (
            (
                "NominalPower",
                snap.nominal_power_kw,
                ua.VariantType.Double,
                ua.ObjectIds.Double,
                "Per-unit nominal heating power in kW",
            ),
            (
                "IsActive",
                snap.is_active,
                ua.VariantType.Boolean,
                ua.ObjectIds.Boolean,
                "True when the heating element is energized",
            ),
            (
                "Power",
                snap.current_power_kw,
                ua.VariantType.Double,
                ua.ObjectIds.Double,
                "Signed average power during the last tick in kW (negative while consuming)",
            ),
            (
                "ExpectedPower",
                snap.expected_power_kw,
                ua.VariantType.Double,
                ua.ObjectIds.Double,
                "Signed expected power for the next tick in kW (negative while consuming)",
            ),
            (
                "Scale",
                snap.scale,
                ua.VariantType.Int32,
                ua.ObjectIds.Int32,
                "Integer multiplier applied to Power and ExpectedPower magnitudes",
            ),
            (
                "CurrentTemp",
                snap.current_temp_c,
                ua.VariantType.Double,
                ua.ObjectIds.Double,
                "Current simulated zone temperature in degrees Celsius",
            ),
            (
                "SetpointTemp",
                snap.setpoint_temp_c,
                ua.VariantType.Double,
                ua.ObjectIds.Double,
                "Target room temperature in degrees Celsius",
            ),
            (
                "Deadband",
                snap.deadband_c,
                ua.VariantType.Double,
                ua.ObjectIds.Double,
                "Thermostat hysteresis deadband width in degrees Celsius",
            ),
            (
                "SafetyMinTemp",
                snap.safety_min_temp_c,
                ua.VariantType.Double,
                ua.ObjectIds.Double,
                "Hard lower safety temperature bound in degrees Celsius",
            ),
            (
                "SafetyMaxTemp",
                snap.safety_max_temp_c,
                ua.VariantType.Double,
                ua.ObjectIds.Double,
                "Hard upper safety temperature bound in degrees Celsius",
            ),
            (
                "EMSMode",
                int(snap.ems_mode),
                ua.VariantType.Int32,
                ua.ObjectIds.Int32,
                "Active EMS mode (0: Normal, 1: Curtail, 2: Boost)",
            ),
            (
                "EMSModeName",
                snap.ems_mode.name.title(),
                ua.VariantType.String,
                ua.ObjectIds.String,
                "Human-readable active EMS mode",
            ),
            (
                "EMSTimer",
                snap.ems_timer_seconds,
                ua.VariantType.Double,
                ua.ObjectIds.Double,
                "Remaining EMS override duration in seconds",
            ),
            (
                "EnergyTickKwh",
                snap.energy_tick_kwh,
                ua.VariantType.Double,
                ua.ObjectIds.Double,
                "Per-unit electrical energy consumed in the last tick in kWh",
            ),
            (
                "TotalEnergyKwh",
                snap.total_energy_kwh,
                ua.VariantType.Double,
                ua.ObjectIds.Double,
                "Per-unit cumulative electrical energy consumed in kWh",
            ),
            (
                "SimulationTime",
                sim_time,
                ua.VariantType.DateTime,
                ua.ObjectIds.DateTime,
                "Most recent simulation timestamp processed by the unit",
            ),
            (
                "TickGenConnected",
                snap.tickgen_connected,
                ua.VariantType.Boolean,
                ua.ObjectIds.Boolean,
                "Whether the heating unit is connected to TickGen",
            ),
        )
        await self.add_variables(parent, "TCLHeatingUnit", variable_specs)

        await self._register_writable_node("SetpointTemp", self._setpoint_changed)
        await self._register_writable_node("Deadband", self._deadband_changed)
        await self._register_writable_node("Scale", self._scale_changed)

    async def _register_writable_node(self, name: str, callback: Callable[..., Any]) -> None:
        """
        Mark a variable node writable and bind an event-driven datachange callback.

        Params:
            name: Variable key in self.variables and self.nodes
            callback: Async callback invoked on client writes
        Returns:
            None
        Raises:
            RuntimeError: If OPC UA address space rejects callback registration
        """
        await self.variables[name].set_writable()
        status, _ = self.server.iserver.aspace.add_datachange_callback(
            self.nodes[name],
            ua.AttributeIds.Value,
            callback,
        )
        if status.is_bad():
            _log.error(f"Could not register {name} write callback: {status}")
            raise RuntimeError(f"Could not register {name} write callback: {status}")

    async def _add_methods(self, parent: Node) -> None:
        """
        Register the SetEMSMode OPC UA method and its InputArguments metadata.

        Params:
            parent: Parent TCLHeatingUnit OPC UA Node
        Returns:
            None
        Raises:
            None
        """
        method_id: ua.NodeId = self._node_id("TCLHeatingUnit.SetEMSMode")
        method: Node = await parent.add_method(
            method_id,
            self._qualified_name("SetEMSMode"),
            self._set_ems_mode_method,
        )
        self.nodes["SetEMSMode"] = method_id

        mode_arg = ua.Argument()
        mode_arg.Name = "Mode"
        mode_arg.DataType = ua.NodeId(ua.ObjectIds.Int32)
        mode_arg.ValueRank = ua.ValueRank.Scalar
        mode_arg.ArrayDimensions = []
        mode_arg.Description = ua.LocalizedText("0: Normal, 1: Curtail, 2: Boost")

        duration_arg = ua.Argument()
        duration_arg.Name = "DurationSeconds"
        duration_arg.DataType = ua.NodeId(ua.ObjectIds.UInt32)
        duration_arg.ValueRank = ua.ValueRank.Scalar
        duration_arg.ArrayDimensions = []
        duration_arg.Description = ua.LocalizedText("Override duration in seconds")

        input_args = await method.add_property(
            self._node_id("TCLHeatingUnit.SetEMSMode.InputArguments"),
            ua.QualifiedName("InputArguments", 0),
            [mode_arg, duration_arg],
            varianttype=ua.VariantType.ExtensionObject,
            datatype=ua.ObjectIds.Argument,
        )
        await input_args.set_modelling_rule(True)

    # ------ RPC and write callbacks ------

    async def _set_ems_mode_method(
        self,
        parent: ua.NodeId,
        *arguments: ua.Variant,
    ) -> ua.StatusCode:
        """
        Handle external OPC UA SetEMSMode method calls and refresh ExpectedPower.

        Params:
            parent: Invoking parent NodeId
            arguments: Pair of (Mode: Int32, DurationSeconds: UInt32/Int32) variants
        Returns:
            OPC UA StatusCode reflecting acceptance or rejection
        Raises:
            None
        """
        if (
            len(arguments) != 2
            or arguments[0].VariantType != ua.VariantType.Int32
            or arguments[1].VariantType not in (ua.VariantType.UInt32, ua.VariantType.Int32)
        ):
            return ua.StatusCode(ua.StatusCodes.BadInvalidArgument)

        try:
            self.unit.set_ems_mode(int(arguments[0].Value), int(arguments[1].Value))
        except TCLError as exc:
            if exc.kind == TCLErrorKind.SAFETY_CONFLICT:
                return ua.StatusCode(ua.StatusCodes.BadInvalidState)
            return ua.StatusCode(ua.StatusCodes.BadOutOfRange)

        await self.publish_snapshot()
        _log.info(f"EMS command accepted: mode={arguments[0].Value}, duration={arguments[1].Value}s")
        return ua.StatusCode(ua.StatusCodes.Good)

    async def _setpoint_changed(self, handle: int, value: ua.DataValue) -> None:
        """
        Validate client SetpointTemp writes, reverting invalid entries.

        Params:
            handle: AsyncUA callback registration handle
            value: Incoming OPC UA DataValue
        Returns:
            None
        Raises:
            None
        """
        raw: Any = value.Value.Value
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            if math.isclose(float(raw), self.unit.setpoint_temp_c):
                return
        try:
            self.unit.update_setpoint(raw)
            _log.info(f"Updated SetpointTemp to {float(raw):.2f}°C")
        except TCLError as exc:
            _log.warning(f"Reverting invalid SetpointTemp {raw!r}: {exc}")
        await self.publish_snapshot()

    async def _deadband_changed(self, handle: int, value: ua.DataValue) -> None:
        """
        Validate client Deadband writes, reverting invalid entries.

        Params:
            handle: AsyncUA callback registration handle
            value: Incoming OPC UA DataValue
        Returns:
            None
        Raises:
            None
        """
        raw: Any = value.Value.Value
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            if math.isclose(float(raw), self.unit.deadband_c):
                return
        try:
            self.unit.update_deadband(raw)
            _log.info(f"Updated Deadband to {float(raw):.2f}°C")
        except TCLError as exc:
            _log.warning(f"Reverting invalid Deadband {raw!r}: {exc}")
        await self.publish_snapshot()

    async def _scale_changed(self, handle: int, value: ua.DataValue) -> None:
        """
        Validate client Scale writes, reverting invalid entries.

        Params:
            handle: AsyncUA callback registration handle
            value: Incoming OPC UA DataValue
        Returns:
            None
        Raises:
            None
        """
        raw: Any = value.Value.Value
        if isinstance(raw, int) and not isinstance(raw, bool) and raw == self.unit.scale:
            return
        try:
            self.unit.set_scale(raw)
            _log.info(f"Updated TCL power Scale to {raw}")
        except TCLError as exc:
            _log.warning(f"Reverting invalid Scale {raw!r}: {exc}")
        await self.publish_snapshot()

    # ------ TickGen synchronization ------

    async def _set_tickgen_connected(self, connected: bool) -> None:
        """
        Update TickGen connection status and republish state.

        Params:
            connected: True when subscribed to TickGen
        Returns:
            None
        Raises:
            None
        """
        self.unit.set_tickgen_connected(connected)
        await self.publish_snapshot()

    async def _on_tick(self, tick: int, now: datetime, tick_minutes: int) -> None:
        """
        Execute one simulation step on each TickGen notification and publish telemetry.

        Params:
            tick: Emitted TickGen sequence number
            now: Current simulation UTC timestamp
            tick_minutes: Simulated duration of the tick in minutes
        Returns:
            None
        Raises:
            None
        """
        try:
            self.unit.on_tick(now, float(tick_minutes))
        except TCLError as exc:
            _log.warning(f"Skipped invalid tick {tick}: {exc}")
            return

        await self.publish_snapshot()
        snap: TCLStateSnapshot = self.unit.snapshot()
        _log.info(
            f"TCL tick {tick}: temp={snap.current_temp_c:.2f}°C active={snap.is_active} "
            f"power={snap.current_power_kw:.3f}kW expected_power={snap.expected_power_kw:.3f}kW "
            f"mode={snap.ems_mode.name} sim_time={now.isoformat()}"
        )


def _fallback_time(snapshot: TCLStateSnapshot) -> datetime:
    """
    Return the snapshot's simulation timestamp or current UTC time if not yet ticked.

    Params:
        snapshot: Current TCLStateSnapshot instance
    Returns:
        UTC datetime value for OPC UA DateTime nodes
    Raises:
        None
    """
    return snapshot.simulation_time or datetime.now(timezone.utc)
