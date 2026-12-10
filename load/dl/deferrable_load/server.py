"""AsyncUA address space, control methods, and TickGen synchronization."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timezone

from aes_opcua import OpcUaService, TickGenClient
from asyncua import Node, ua

from .config import LoadConfig
from .constants import SOFTWARE_VERSION
from .model import DeferrableLoad, LoadError, LoadSnapshot
from .scheduler import WashScheduler

logger = logging.getLogger(__name__)


class DeferrableLoadServer(OpcUaService):
    """AsyncUA server with the washing machine's original external API."""

    SERVER_NAME = "Adaptive Energy System Washing Machine"
    PRODUCT_NAME = "DeferrableLoad"
    SOFTWARE_VERSION = SOFTWARE_VERSION

    def __init__(
        self,
        config: LoadConfig,
        random_source: Callable[[], float] | None = None,
    ) -> None:
        super().__init__(config)
        self.APPLICATION_URI = config.application_uri
        self.load = DeferrableLoad()
        self.scheduler = (
            WashScheduler() if random_source is None else WashScheduler(random_source)
        )
        self._sync_started = False

    async def setup_address_space(self) -> None:
        object_id = self._node_id("DeferrableLoad")
        self.nodes["Object"] = object_id
        load_object = await self.server.nodes.objects.add_object(
            object_id,
            self._qualified_name("DeferrableLoad"),
        )
        await self._add_variables(load_object)
        await self._add_methods(load_object)

    def start_sync(self) -> None:
        """Discover TickGen and advance the appliance on each tick."""
        if self._sync_started:
            return
        self._sync_started = True
        client = TickGenClient(
            lds_url=self.config.lds_url,
            on_tick=self._on_tick,
            on_connection_change=self._set_tickgen_connected,
            client_name="Washing Machine TickGen Client",
            client_application_uri="urn:AdaptiveEnergySystem:WashingMachine:TickGenClient",
        )
        self._spawn(client.run(), "tickgen-sync")

    async def stop(self) -> None:
        await super().stop()
        self._sync_started = False

    async def _add_variables(self, parent: Node) -> None:
        snapshot = self.load.snapshot()
        fallback_time = _fallback_time(snapshot)
        deadline = snapshot.deadline or fallback_time
        latest_start = snapshot.latest_start or fallback_time
        variable_specs = (
            (
                "State",
                snapshot.state.value,
                ua.VariantType.String,
                ua.ObjectIds.String,
                "Idle, Running, Paused, Done or Stopped",
            ),
            (
                "Phase",
                snapshot.phase,
                ua.VariantType.String,
                ua.ObjectIds.String,
                "Current wash phase",
            ),
            (
                "DeadlineSet",
                snapshot.deadline is not None,
                ua.VariantType.Boolean,
                ua.ObjectIds.Boolean,
                "Whether a deadline has been configured",
            ),
            (
                "Deadline",
                deadline,
                ua.VariantType.DateTime,
                ua.ObjectIds.DateTime,
                "Simulation time by which the cycle must finish",
            ),
            (
                "LatestStart",
                latest_start,
                ua.VariantType.DateTime,
                ua.ObjectIds.DateTime,
                "Latest start that finishes before Deadline, assuming no pauses",
            ),
            (
                "DeadlineMet",
                snapshot.deadline_met,
                ua.VariantType.Boolean,
                ua.ObjectIds.Boolean,
                "Whether the last completed cycle finished before Deadline",
            ),
            (
                "CycleDurationMinutes",
                snapshot.cycle_duration_minutes,
                ua.VariantType.UInt32,
                ua.ObjectIds.UInt32,
                "Total duration of one wash cycle in simulated minutes",
            ),
            (
                "CycleElapsedMinutes",
                snapshot.cycle_elapsed_minutes,
                ua.VariantType.Double,
                ua.ObjectIds.Double,
                "Simulated minutes completed in the current or last cycle",
            ),
            (
                "CycleRemainingMinutes",
                snapshot.cycle_remaining_minutes,
                ua.VariantType.Double,
                ua.ObjectIds.Double,
                "Simulated minutes left in the current or last cycle",
            ),
            (
                "ProgressPercent",
                snapshot.progress_percent,
                ua.VariantType.Double,
                ua.ObjectIds.Double,
                "Cycle progress from 0 to 100",
            ),
            (
                "Power",
                snapshot.current_power_kw,
                ua.VariantType.Double,
                ua.ObjectIds.Double,
                "Signed average power during the most recent tick in kW "
                "(negative while consuming)",
            ),
            (
                "ExpectedPower",
                snapshot.expected_power_kw,
                ua.VariantType.Double,
                ua.ObjectIds.Double,
                "Signed expected average power for the next tick in kW "
                "(negative while consuming)",
            ),
            (
                "Scale",
                snapshot.scale,
                ua.VariantType.Int32,
                ua.ObjectIds.Int32,
                "Integer multiplier applied to the Power and ExpectedPower magnitudes",
            ),
            (
                "EnergyDeliveredKwh",
                snapshot.energy_delivered_kwh,
                ua.VariantType.Double,
                ua.ObjectIds.Double,
                "Energy consumed by the current or last cycle",
            ),
            (
                "CycleEnergyKwh",
                snapshot.cycle_energy_kwh,
                ua.VariantType.Double,
                ua.ObjectIds.Double,
                "Nominal energy of one complete wash cycle",
            ),
            (
                "SimulationTime",
                fallback_time,
                ua.VariantType.DateTime,
                ua.ObjectIds.DateTime,
                "Most recent simulation time processed by the appliance",
            ),
            (
                "TickGenConnected",
                snapshot.tickgen_connected,
                ua.VariantType.Boolean,
                ua.ObjectIds.Boolean,
                "Whether the appliance is connected to TickGen",
            ),
        )
        await self.add_variables(parent, "DeferrableLoad", variable_specs)

        await self.variables["Scale"].set_writable()
        status, _ = self.server.iserver.aspace.add_datachange_callback(
            self.nodes["Scale"],
            ua.AttributeIds.Value,
            self._scale_changed,
        )
        if status.is_bad():
            raise RuntimeError(f"Could not register the Scale write callback: {status}")

    async def _add_methods(self, parent: Node) -> None:
        methods = (
            (
                "SetDeadline",
                self._set_deadline_method,
                ("Deadline", ua.ObjectIds.DateTime),
            ),
            ("Start", self._start_method, None),
            ("Pause", self._pause_method, None),
            ("Resume", self._resume_method, None),
            ("Stop", self._stop_method, None),
        )
        for name, callback, argument_spec in methods:
            method_id = self._node_id(f"DeferrableLoad.{name}")
            method = await parent.add_method(
                method_id,
                self._qualified_name(name),
                callback,
            )
            self.nodes[name] = method_id
            if argument_spec is None:
                continue
            argument_name, data_type = argument_spec
            argument = ua.Argument()
            argument.Name = argument_name
            argument.DataType = ua.NodeId(data_type)
            argument.ValueRank = ua.ValueRank.Scalar
            argument.ArrayDimensions = []
            argument.Description = ua.LocalizedText("")
            input_arguments = await method.add_property(
                self._node_id(f"DeferrableLoad.{name}.InputArguments"),
                ua.QualifiedName("InputArguments", 0),
                [argument],
                varianttype=ua.VariantType.ExtensionObject,
                datatype=ua.ObjectIds.Argument,
            )
            await input_arguments.set_modelling_rule(True)

    async def _set_deadline_method(
        self,
        parent: ua.NodeId,
        *arguments: ua.Variant,
    ) -> ua.StatusCode:
        if not _has_argument_type(arguments, ua.VariantType.DateTime):
            return ua.StatusCode(ua.StatusCodes.BadInvalidArgument)
        deadline = arguments[0].Value
        self.load.set_deadline(deadline)
        await self._publish_snapshot()
        logger.info("Washing machine deadline updated: %s", deadline.isoformat())
        return ua.StatusCode(ua.StatusCodes.Good)

    async def _start_method(
        self,
        parent: ua.NodeId,
        *arguments: ua.Variant,
    ) -> ua.StatusCode:
        return await self._control(arguments, self._start_cycle, "cycle started")

    def _start_cycle(self) -> None:
        self.scheduler.clear()
        self.load.start()

    async def _pause_method(
        self,
        parent: ua.NodeId,
        *arguments: ua.Variant,
    ) -> ua.StatusCode:
        return await self._control(arguments, self.load.pause, "cycle paused")

    async def _resume_method(
        self,
        parent: ua.NodeId,
        *arguments: ua.Variant,
    ) -> ua.StatusCode:
        return await self._control(arguments, self.load.resume, "cycle resumed")

    async def _stop_method(
        self,
        parent: ua.NodeId,
        *arguments: ua.Variant,
    ) -> ua.StatusCode:
        return await self._control(arguments, self.load.stop, "cycle stopped")

    async def _control(
        self,
        arguments: tuple[ua.Variant, ...],
        operation: Callable[[], None],
        message: str,
    ) -> ua.StatusCode:
        if arguments:
            return ua.StatusCode(ua.StatusCodes.BadInvalidArgument)
        try:
            operation()
        except LoadError:
            return ua.StatusCode(ua.StatusCodes.BadInvalidState)
        await self._publish_snapshot()
        logger.info("Washing machine %s", message)
        return ua.StatusCode(ua.StatusCodes.Good)

    async def _scale_changed(self, handle: int, value: ua.DataValue) -> None:
        scale = value.Value.Value
        if (
            not isinstance(scale, int)
            or isinstance(scale, bool)
            or scale == self.load.scale
        ):
            return
        self.load.set_scale(scale)
        await self._publish_snapshot()
        logger.info("Washing machine power scale set to %s", scale)

    async def _set_tickgen_connected(self, connected: bool) -> None:
        self.load.set_tickgen_connected(connected)
        await self._publish_snapshot()

    async def _on_tick(self, tick: int, now: datetime, tick_minutes: int) -> None:
        before = self.load.snapshot()
        self.scheduler.advance(self.load, now, tick_minutes)
        after = self.load.snapshot()
        await self._publish_snapshot()
        if before.state != after.state or before.phase != after.phase:
            logger.info(
                "Washing machine state changed: state=%s phase=%s progress=%.1f%%",
                after.state.value,
                after.phase,
                after.progress_percent,
            )
        logger.info(
            "Washing machine tick %s: state=%s phase=%s progress=%.1f%% "
            "power=%.3f kW expected_power=%.3f kW energy=%.4f kWh "
            "simulation_time=%s",
            tick,
            after.state.value,
            after.phase,
            after.progress_percent,
            after.current_power_kw,
            after.expected_power_kw,
            after.energy_delivered_kwh,
            now.isoformat(),
        )

    async def _publish_snapshot(self) -> None:
        snapshot = self.load.snapshot()
        now = datetime.now(timezone.utc)
        fallback_time = _fallback_time(snapshot)
        values = (
            ("State", snapshot.state.value, ua.VariantType.String),
            ("Phase", snapshot.phase, ua.VariantType.String),
            (
                "DeadlineSet",
                snapshot.deadline is not None,
                ua.VariantType.Boolean,
            ),
            (
                "Deadline",
                snapshot.deadline or fallback_time,
                ua.VariantType.DateTime,
            ),
            (
                "LatestStart",
                snapshot.latest_start or fallback_time,
                ua.VariantType.DateTime,
            ),
            ("DeadlineMet", snapshot.deadline_met, ua.VariantType.Boolean),
            (
                "CycleDurationMinutes",
                snapshot.cycle_duration_minutes,
                ua.VariantType.UInt32,
            ),
            (
                "CycleElapsedMinutes",
                snapshot.cycle_elapsed_minutes,
                ua.VariantType.Double,
            ),
            (
                "CycleRemainingMinutes",
                snapshot.cycle_remaining_minutes,
                ua.VariantType.Double,
            ),
            ("ProgressPercent", snapshot.progress_percent, ua.VariantType.Double),
            ("Power", snapshot.current_power_kw, ua.VariantType.Double),
            ("ExpectedPower", snapshot.expected_power_kw, ua.VariantType.Double),
            ("Scale", snapshot.scale, ua.VariantType.Int32),
            (
                "EnergyDeliveredKwh",
                snapshot.energy_delivered_kwh,
                ua.VariantType.Double,
            ),
            ("CycleEnergyKwh", snapshot.cycle_energy_kwh, ua.VariantType.Double),
            ("SimulationTime", fallback_time, ua.VariantType.DateTime),
            (
                "TickGenConnected",
                snapshot.tickgen_connected,
                ua.VariantType.Boolean,
            ),
        )
        for name, value, variant_type in values:
            data_value = ua.DataValue(
                Value=ua.Variant(value, variant_type),
                SourceTimestamp=now,
            )
            await self.variables[name].write_value(data_value)


def _has_argument_type(
    arguments: tuple[ua.Variant, ...],
    variant_type: ua.VariantType,
) -> bool:
    return (
        len(arguments) == 1
        and isinstance(arguments[0], ua.Variant)
        and arguments[0].VariantType == variant_type
    )


def _fallback_time(snapshot: LoadSnapshot) -> datetime:
    return snapshot.simulation_time or datetime.now(timezone.utc)
