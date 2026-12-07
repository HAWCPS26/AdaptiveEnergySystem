"""AsyncUA address space, methods, subscriptions, and tick runtime."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine
from datetime import datetime, timezone
from typing import Any

from asyncua import Node, Server, ua

from .config import ServerConfig
from .constants import (
    APPLICATION_URI,
    NAMESPACE_URI,
    SIMULATED_TICK_MINUTES,
    SOFTWARE_VERSION,
)
from .state import StateError, StateErrorKind, TickState

ELAPSED_REFRESH_SECONDS = 0.05

logger = logging.getLogger(__name__)


class TickGenServer:
    """AsyncUA server with TickGen's original external OPC UA API."""

    def __init__(self, config: ServerConfig) -> None:
        self.config = config
        self.state = TickState(config.start_time, config.tick_interval)
        self.server = Server()
        self.ns = 0
        self.object_id = ua.NodeId()
        self.nodes: dict[str, ua.NodeId] = {}
        self.variables: dict[str, Node] = {}
        self._changed = asyncio.Event()
        self._stopped = asyncio.Event()
        self._tasks: set[asyncio.Task[None]] = set()
        self._started = False

    async def setup(self) -> None:
        """Initialize the endpoint and address space without opening the listener."""
        await self.server.init()
        await self.server.set_application_uri(APPLICATION_URI)
        self.server.product_uri = APPLICATION_URI
        self.server.set_server_name("Adaptive Energy System TickGen")
        self.server.application_type = ua.ApplicationType.Server
        await self.server.set_build_info(
            APPLICATION_URI,
            "Adaptive Energy System",
            "TickGen",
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
        self.object_id = self._node_id("TickGenerator")
        tick_generator = await self.server.nodes.objects.add_object(
            self.object_id,
            self._qualified_name("TickGenerator"),
        )
        await self._add_variables(tick_generator)
        self.server.set_attribute_value_callback(
            self.nodes["TimeSinceLastTick"],
            self._read_elapsed,
        )
        await self._add_methods(tick_generator)

    async def start_server(self) -> None:
        """Open the OPC UA listener and start the tick runtime."""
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
        self._spawn(self._ticker(), "ticker")
        self._spawn(self._elapsed_sampler(), "elapsed-time sampler")
        logger.info("TickGen OPC UA endpoint: %s", self.config.endpoint_url())

    async def stop(self) -> None:
        """Stop background tasks and close all OPC UA sessions."""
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
                logger.info("Registered TickGen with %s", self.config.lds_url)
                return

    def start_after(self, ticks: int, delay: float) -> None:
        """Start a finite run after a wall-clock delay."""
        self._spawn(self._delayed_start(ticks, delay), "delayed start")

    async def start_ticks(self, ticks: int) -> None:
        """Start a finite run and immediately publish its first tick."""
        self.state.start(ticks)
        await self._state_changed()

    async def _add_variables(self, parent: Node) -> None:
        snapshot = self.state.snapshot()
        variable_specs = (
            (
                "CurrentTick",
                snapshot.tick,
                ua.VariantType.UInt64,
                ua.ObjectIds.UInt64,
                "Latest emitted tick; zero means no tick has been emitted",
            ),
            (
                "SimulationTime",
                snapshot.simulation_time,
                ua.VariantType.DateTime,
                ua.ObjectIds.DateTime,
                "Simulation time at the start of the current tick",
            ),
            (
                "Running",
                snapshot.running,
                ua.VariantType.Boolean,
                ua.ObjectIds.Boolean,
                "Whether ticks are currently being generated",
            ),
            (
                "RemainingTicks",
                snapshot.remaining_ticks,
                ua.VariantType.UInt64,
                ua.ObjectIds.UInt64,
                "Number of ticks left in the current run, including the active tick",
            ),
            (
                "StartTime",
                snapshot.start_time,
                ua.VariantType.DateTime,
                ua.ObjectIds.DateTime,
                "Simulation time corresponding to tick zero",
            ),
            (
                "TickIntervalSeconds",
                snapshot.tick_interval,
                ua.VariantType.Double,
                ua.ObjectIds.Double,
                "Wall-clock duration between ticks",
            ),
            (
                "TimeSinceLastTick",
                0.0,
                ua.VariantType.Double,
                ua.ObjectIds.Duration,
                "Wall-clock milliseconds since the current or last tick started; "
                "zero before the first tick",
            ),
            (
                "SimulatedTickMinutes",
                SIMULATED_TICK_MINUTES,
                ua.VariantType.UInt32,
                ua.ObjectIds.UInt32,
                "Simulated duration of one complete tick",
            ),
        )
        for name, value, variant_type, data_type, description in variable_specs:
            node_id = self._node_id(f"TickGenerator.{name}")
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

    async def _add_methods(self, parent: Node) -> None:
        methods = (
            ("Start", self._start_method, ("TicksToRun", ua.ObjectIds.UInt64)),
            ("Pause", self._pause_method, None),
            ("Resume", self._resume_method, None),
            ("Reset", self._reset_method, ("StartTime", ua.ObjectIds.DateTime)),
            (
                "SetTickInterval",
                self._set_interval_method,
                ("Seconds", ua.ObjectIds.Double),
            ),
        )
        for name, callback, argument_spec in methods:
            method_id = self._node_id(f"TickGenerator.{name}")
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
                self._node_id(f"TickGenerator.{name}.InputArguments"),
                ua.QualifiedName("InputArguments", 0),
                [argument],
                varianttype=ua.VariantType.ExtensionObject,
                datatype=ua.ObjectIds.Argument,
            )
            await input_arguments.set_modelling_rule(True)

    async def _start_method(
        self,
        parent: ua.NodeId,
        *arguments: ua.Variant,
    ) -> ua.StatusCode:
        if not _has_argument_type(arguments, ua.VariantType.UInt64):
            return ua.StatusCode(ua.StatusCodes.BadInvalidArgument)
        try:
            await self.start_ticks(arguments[0].Value)
        except StateError as error:
            return _state_status(error)
        return ua.StatusCode(ua.StatusCodes.Good)

    async def _pause_method(
        self,
        parent: ua.NodeId,
        *arguments: ua.Variant,
    ) -> ua.StatusCode:
        if arguments:
            return ua.StatusCode(ua.StatusCodes.BadInvalidArgument)
        try:
            self.state.pause()
        except StateError as error:
            return _state_status(error)
        await self._state_changed()
        return ua.StatusCode(ua.StatusCodes.Good)

    async def _resume_method(
        self,
        parent: ua.NodeId,
        *arguments: ua.Variant,
    ) -> ua.StatusCode:
        if arguments:
            return ua.StatusCode(ua.StatusCodes.BadInvalidArgument)
        try:
            self.state.resume()
        except StateError as error:
            return _state_status(error)
        await self._state_changed()
        return ua.StatusCode(ua.StatusCodes.Good)

    async def _reset_method(
        self,
        parent: ua.NodeId,
        *arguments: ua.Variant,
    ) -> ua.StatusCode:
        if not _has_argument_type(arguments, ua.VariantType.DateTime):
            return ua.StatusCode(ua.StatusCodes.BadInvalidArgument)
        self.state.reset(arguments[0].Value)
        await self._state_changed()
        return ua.StatusCode(ua.StatusCodes.Good)

    async def _set_interval_method(
        self,
        parent: ua.NodeId,
        *arguments: ua.Variant,
    ) -> ua.StatusCode:
        if not _has_argument_type(arguments, ua.VariantType.Double):
            return ua.StatusCode(ua.StatusCodes.BadInvalidArgument)
        try:
            self.state.set_tick_interval(arguments[0].Value)
        except StateError as error:
            return _state_status(error)
        await self._state_changed()
        return ua.StatusCode(ua.StatusCodes.Good)

    async def _state_changed(self) -> None:
        self._changed.set()
        await self._publish_snapshot()

    async def _publish_snapshot(self) -> None:
        snapshot = self.state.snapshot()
        now = datetime.now(timezone.utc)
        values = (
            ("CurrentTick", snapshot.tick, ua.VariantType.UInt64),
            ("SimulationTime", snapshot.simulation_time, ua.VariantType.DateTime),
            ("Running", snapshot.running, ua.VariantType.Boolean),
            ("RemainingTicks", snapshot.remaining_ticks, ua.VariantType.UInt64),
            ("StartTime", snapshot.start_time, ua.VariantType.DateTime),
            (
                "TickIntervalSeconds",
                snapshot.tick_interval,
                ua.VariantType.Double,
            ),
        )
        for name, value, variant_type in values:
            data_value = ua.DataValue(
                Value=ua.Variant(value, variant_type),
                SourceTimestamp=now,
            )
            await self.variables[name].write_value(data_value)

    async def _ticker(self) -> None:
        while True:
            snapshot = self.state.snapshot()
            self._changed.clear()
            if not snapshot.running:
                await self._changed.wait()
                continue
            try:
                await asyncio.wait_for(
                    self._changed.wait(),
                    timeout=snapshot.tick_interval,
                )
            except asyncio.TimeoutError:
                if self.state.advance():
                    await self._publish_snapshot()

    def _read_elapsed(
        self,
        node_id: ua.NodeId,
        attribute: ua.AttributeIds,
    ) -> ua.DataValue:
        now = datetime.now(timezone.utc)
        return ua.DataValue(
            Value=ua.Variant(
                self.state.time_since_last_tick_ms(),
                ua.VariantType.Double,
            ),
            SourceTimestamp=now,
            ServerTimestamp=now,
        )

    async def _elapsed_sampler(self) -> None:
        # AsyncUA subscriptions are write-driven. Refresh this computed value so
        # monitored clients see elapsed time increase between ticks as before.
        elapsed = self.variables["TimeSinceLastTick"]
        while True:
            await elapsed.write_value(
                self._read_elapsed(elapsed.nodeid, ua.AttributeIds.Value)
            )
            self.server.set_attribute_value_callback(
                elapsed.nodeid,
                self._read_elapsed,
            )
            await asyncio.sleep(ELAPSED_REFRESH_SECONDS)

    async def _delayed_start(self, ticks: int, delay: float) -> None:
        if delay:
            await asyncio.sleep(delay)
        try:
            await self.start_ticks(ticks)
        except StateError as error:
            logger.warning("Could not start the delayed tick run: %s", error)
        else:
            logger.info("Started %s ticks after a %s-second delay", ticks, delay)

    def _spawn(self, coroutine: Coroutine[Any, Any, None], name: str) -> None:
        task = asyncio.create_task(coroutine, name=f"tickgen-{name}")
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


def _state_status(error: StateError) -> ua.StatusCode:
    if error.kind in (
        StateErrorKind.INVALID_TICK_COUNT,
        StateErrorKind.INVALID_TICK_INTERVAL,
    ):
        return ua.StatusCode(ua.StatusCodes.BadInvalidArgument)
    if error.kind == StateErrorKind.TICK_OVERFLOW:
        return ua.StatusCode(ua.StatusCodes.BadOutOfRange)
    return ua.StatusCode(ua.StatusCodes.BadInvalidState)
