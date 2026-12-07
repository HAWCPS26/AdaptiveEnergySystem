"""Reconnecting OPC UA subscriptions to TickGen and power sources."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import TypeVar

from asyncua import Client, Node, ua

from .constants import NAMESPACE_URI

RECONNECT_DELAY_SECONDS = 1.0
T = TypeVar("T")
logger = logging.getLogger(__name__)

SourceValuesCallback = Callable[[str, float, float], Awaitable[None]]
SourceDisconnectedCallback = Callable[[str], Awaitable[None]]
TickCallback = Callable[[int], Awaitable[None]]
ConnectionCallback = Callable[[bool], Awaitable[None]]


class PowerChangeHandler:
    def __init__(self, node_names: dict[str, str]) -> None:
        self.node_names = node_names
        self.updates: asyncio.Queue[tuple[str, float]] = asyncio.Queue()

    def datachange_notification(
        self,
        node: Node,
        value: object,
        data: object,
    ) -> None:
        name = self.node_names.get(node.nodeid.to_string())
        if (
            name is not None
            and isinstance(value, (int, float))
            and not isinstance(value, bool)
        ):
            self.updates.put_nowait((name, float(value)))


class TickChangeHandler:
    def __init__(self) -> None:
        self.ticks: asyncio.Queue[int] = asyncio.Queue()

    def datachange_notification(
        self,
        node: Node,
        value: object,
        data: object,
    ) -> None:
        if isinstance(value, int) and not isinstance(value, bool):
            self.ticks.put_nowait(value)


class SourceClient:
    """Subscribe to one server's Power and ExpectedPower variables."""

    def __init__(
        self,
        url: str,
        on_values: SourceValuesCallback,
        on_disconnected: SourceDisconnectedCallback,
    ) -> None:
        self.url = url
        self.on_values = on_values
        self.on_disconnected = on_disconnected

    async def run(self) -> None:
        await _retry(self.url, self._run_session)

    async def _run_session(self) -> None:
        client = Client(self.url)
        client.name = "Adaptive Energy System Power Aggregator Source Client"
        client.application_uri = "urn:AdaptiveEnergySystem:PowerAggregator:SourceClient"
        client.product_uri = client.application_uri
        connection_lost = asyncio.Event()

        async def on_connection_lost(error: Exception) -> None:
            connection_lost.set()

        client.connection_lost_callback = on_connection_lost
        try:
            await client.connect()
            ns = await client.get_namespace_index(NAMESPACE_URI)
            nodes = await _find_power_nodes(client, ns)
            node_names = {node.nodeid.to_string(): name for name, node in nodes.items()}
            handler = PowerChangeHandler(node_names)
            subscription = await client.create_subscription(100, handler)
            for node in nodes.values():
                await subscription.subscribe_data_change(node)
            logger.info("Aggregating power source %s", self.url)

            values: dict[str, float] = {}
            seen: set[str] = set()
            lost_task = asyncio.create_task(connection_lost.wait())
            try:
                while True:
                    name, value = await _next_update(handler.updates, lost_task)
                    values[name] = value
                    seen.add(name)
                    if seen == {"Power", "ExpectedPower"}:
                        await self.on_values(
                            self.url,
                            values["Power"],
                            values["ExpectedPower"],
                        )
            finally:
                lost_task.cancel()
                await asyncio.gather(lost_task, return_exceptions=True)
        finally:
            await self.on_disconnected(self.url)
            await client.disconnect()


class TickGenClient:
    """Notify the aggregator whenever TickGen emits a new tick."""

    def __init__(
        self,
        url: str,
        on_tick: TickCallback,
        on_connection_change: ConnectionCallback,
    ) -> None:
        self.url = url
        self.on_tick = on_tick
        self.on_connection_change = on_connection_change

    async def run(self) -> None:
        await _retry("TickGen", self._run_session)

    async def _run_session(self) -> None:
        client = Client(self.url)
        client.name = "Adaptive Energy System Power Aggregator TickGen Client"
        client.application_uri = (
            "urn:AdaptiveEnergySystem:PowerAggregator:TickGenClient"
        )
        client.product_uri = client.application_uri
        connection_lost = asyncio.Event()

        async def on_connection_lost(error: Exception) -> None:
            connection_lost.set()

        client.connection_lost_callback = on_connection_lost
        try:
            await client.connect()
            ns = await client.get_namespace_index(NAMESPACE_URI)
            handler = TickChangeHandler()
            subscription = await client.create_subscription(100, handler)
            current_tick = client.get_node(f"ns={ns};s=TickGenerator.CurrentTick")
            await subscription.subscribe_data_change(current_tick)
            await self.on_connection_change(True)
            logger.info("Power aggregator connected to TickGen")

            last_tick: int | None = None
            lost_task = asyncio.create_task(connection_lost.wait())
            try:
                while True:
                    tick = await _next_update(handler.ticks, lost_task)
                    if tick == 0 or tick == last_tick:
                        continue
                    last_tick = tick
                    await self.on_tick(tick)
            finally:
                lost_task.cancel()
                await asyncio.gather(lost_task, return_exceptions=True)
        finally:
            await self.on_connection_change(False)
            await client.disconnect()


async def _find_power_nodes(client: Client, ns: int) -> dict[str, Node]:
    """Find power variables below Objects without assuming an object name."""
    found: dict[str, Node] = {}
    pending = [client.nodes.objects]
    visited: set[str] = set()
    while pending:
        parent = pending.pop()
        for child in await parent.get_children():
            node_id = child.nodeid.to_string()
            if node_id in visited:
                continue
            visited.add(node_id)
            browse_name = await child.read_browse_name()
            node_class = await child.read_node_class()
            if node_class == ua.NodeClass.Object:
                pending.append(child)
            elif (
                node_class == ua.NodeClass.Variable
                and browse_name.NamespaceIndex == ns
                and browse_name.Name in ("Power", "ExpectedPower")
            ):
                found[browse_name.Name] = child
        if found.keys() == {"Power", "ExpectedPower"}:
            return found
    raise ValueError("server does not expose both Power and ExpectedPower")


async def _next_update(
    queue: asyncio.Queue[T],
    lost_task: asyncio.Task[bool],
) -> T:
    update_task = asyncio.create_task(queue.get())
    done, _ = await asyncio.wait(
        (update_task, lost_task),
        return_when=asyncio.FIRST_COMPLETED,
    )
    if lost_task in done:
        update_task.cancel()
        await asyncio.gather(update_task, return_exceptions=True)
        raise ConnectionError("OPC UA session ended")
    return update_task.result()


async def _retry(
    name: str,
    session: Callable[[], Awaitable[None]],
) -> None:
    while True:
        try:
            await session()
        except asyncio.CancelledError:
            raise
        except Exception as error:  # noqa: BLE001 - every session failure is retryable
            logger.warning(
                "%s subscription failed (%s); retrying in one second",
                name,
                error,
            )
        await asyncio.sleep(RECONNECT_DELAY_SECONDS)
