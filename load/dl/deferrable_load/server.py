"""AsyncUA address space, control methods, and TickGen synchronization."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Coroutine
from datetime import datetime, timezone
from typing import Any

from asyncua import Node, Server, ua

from .config import LoadConfig
from .constants import NAMESPACE_URI, SOFTWARE_VERSION
from .model import DeferrableLoad, LoadError, LoadSnapshot
from .tick_client import TickGenClient

logger = logging.getLogger(__name__)


class DeferrableLoadServer:
    """AsyncUA server with the washing machine's original external API."""

    def __init__(self, config: LoadConfig) -> None:
        self.config = config
        self.load = DeferrableLoad()
        self.server = Server()
        self.ns = 0
        self.nodes: dict[str, ua.NodeId] = {}
        self.variables: dict[str, Node] = {}
        self._stopped = asyncio.Event()
        self._tasks: set[asyncio.Task[None]] = set()
        self._started = False
        self._sync_started = False

    async def setup(self) -> None:
        """Initialize the endpoint and address space without opening a listener."""
        await self.server.init()
        await self.server.set_application_uri(self.config.application_uri)
        self.server.product_uri = self.config.application_uri
        self.server.set_server_name("Adaptive Energy System Washing Machine")
        self.server.application_type = ua.ApplicationType.Server
        await self.server.set_build_info(
            self.config.application_uri,
            "Adaptive Energy System",
            "DeferrableLoad",
            SOFTWARE_VERSION,
            "1",
            datetime.now(timezone.utc),
        )
        self.server.set_endpoint(self.config.endpoint_url())
        self.server.socket_address = (self.config.host, self.config.port)
        self.server.set_security_policy([ua.SecurityPolicyType.NoSecurity])
        self.server.set_identity_tokens([ua.AnonymousIdentityToken])
        self.server.set_match_discovery_endpoint_url(False)
        self.server.set_match_discovery_client_ip(False)

        self.ns = await self.server.register_namespace(NAMESPACE_URI)
        object_id = self._node_id("DeferrableLoad")
        self.nodes["Object"] = object_id
        load_object = await self.server.nodes.objects.add_object(
            object_id,
            self._qualified_name("DeferrableLoad"),
        )
        await self._add_variables(load_object)
        await self._add_methods(load_object)

    async def start_server(self) -> None:
        """Open the OPC UA listener."""
        if self._started:
            return
        await self.server.start()
        # asyncua lowercases this ID; retain the ID advertised by async-opcua.
        for endpoint in self.server.iserver.endpoints:
            for token in endpoint.UserIdentityTokens:
                if token.TokenType == ua.UserTokenType.Anonymous:
                    token.PolicyId = "ANONYMOUS"
        self._started = True
        if self.config.lds_url:
            self._spawn(self._register_to_discovery(), "discovery-registration")
        logger.info("Washing machine OPC UA endpoint: %s", self.config.endpoint_url())

    async def _register_to_discovery(self) -> None:
        while not self._stopped.is_set():
            try:
                await self.server.register_to_discovery(self.config.lds_url, period=30)
            except asyncio.CancelledError:
                raise
            except Exception as error:  # noqa: BLE001 - the LDS may not be ready yet
                logger.warning("LDS registration failed (%s); retrying", error)
                await asyncio.sleep(1.0)
            else:
                logger.info("Registered washing machine with %s", self.config.lds_url)
                return

    def start_sync(self) -> None:
        """Follow TickGen and advance the appliance on each tick."""
        if self._sync_started:
            return
        self._sync_started = True
        client = TickGenClient(
            self.config.tickgen_url,
            self._on_tick,
            self._set_tickgen_connected,
        )
        self._spawn(client.run(), "tickgen-sync")

    async def stop(self) -> None:
        """Stop TickGen synchronization and close all OPC UA sessions."""
        self._stopped.set()
        current = asyncio.current_task()
        tasks = [task for task in self._tasks if task is not current]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
        if self._started:
            await self.server.stop()
            self._started = False
        self._sync_started = False

    def request_stop(self) -> None:
        """Ask run() to return; suitable for a signal handler."""
        self._stopped.set()

    async def run(self) -> None:
        """Run until stop() is called or a process signal is received."""
        if not self._started:
            await self.start_server()
        try:
            await self._stopped.wait()
        finally:
            await self.stop()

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
                "Average power during the most recent tick in kW",
            ),
            (
                "ExpectedPower",
                snapshot.expected_power_kw,
                ua.VariantType.Double,
                ua.ObjectIds.Double,
                "Expected average power for the next tick in kW, assuming no changes",
            ),
            (
                "Scale",
                snapshot.scale,
                ua.VariantType.Int32,
                ua.ObjectIds.Int32,
                "Integer multiplier applied to Power and ExpectedPower",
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
        for name, value, variant_type, data_type, description in variable_specs:
            node_id = self._node_id(f"DeferrableLoad.{name}")
            variable = await parent.add_variable(
                node_id,
                self._qualified_name(name),
                ua.Variant(value, variant_type),
                datatype=ua.NodeId(data_type),
            )
            await variable.write_attribute(
                ua.AttributeIds.Description,
                ua.DataValue(ua.Variant(ua.LocalizedText(description))),
            )
            self.nodes[name] = node_id
            self.variables[name] = variable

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
        return await self._control(arguments, self.load.start, "cycle started")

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

    async def _on_tick(self, now: datetime, tick_minutes: int) -> None:
        before = self.load.snapshot()
        self.load.on_tick(now, tick_minutes)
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
            "Washing machine tick: state=%s phase=%s progress=%.1f%% "
            "power=%.3f kW expected_power=%.3f kW energy=%.4f kWh "
            "simulation_time=%s",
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

    def _spawn(self, coroutine: Coroutine[Any, Any, None], name: str) -> None:
        task = asyncio.create_task(coroutine, name=f"deferrable-load-{name}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _node_id(self, identifier: str) -> ua.NodeId:
        return ua.NodeId(identifier, self.ns, ua.NodeIdType.String)

    def _qualified_name(self, name: str) -> ua.QualifiedName:
        return ua.QualifiedName(name, self.ns)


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
