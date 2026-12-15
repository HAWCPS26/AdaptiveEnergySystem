"""Reconnecting OPC UA monitored-item subscriptions."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime

from asyncua import Client, Node

from .constants import NAMESPACE_URI, TICKGEN_APPLICATION_URI
from .discovery import find_server_url

logger = logging.getLogger(__name__)

ConnectionCallback = Callable[[bool], Awaitable[None]]
TickCallback = Callable[[int, datetime, int], Awaitable[None]]


class UpdateHandler:
    def __init__(self) -> None:
        self.updates: asyncio.Queue[tuple[Node, object]] = asyncio.Queue()

    def datachange_notification(
        self,
        node: Node,
        value: object,
        data: object,
    ) -> None:
        self.updates.put_nowait((node, value))


class SubscriptionClient:
    """Base for a reconnecting subscription to one OPC UA server."""

    def __init__(
        self,
        *,
        client_name: str,
        client_application_uri: str,
        url: str | None = None,
        lds_url: str | None = None,
        server_application_uri: str | None = None,
        on_connection_change: ConnectionCallback | None = None,
    ) -> None:
        if url is None and (lds_url is None or server_application_uri is None):
            raise ValueError("provide a URL or an LDS application URI to discover")
        self.url = url
        self.lds_url = lds_url
        self.server_application_uri = server_application_uri
        self.client_name = client_name
        self.client_application_uri = client_application_uri
        self.on_connection_change = on_connection_change
        self.handler = UpdateHandler()

    async def run(self) -> None:
        while True:
            try:
                await self._run_session()
            except asyncio.CancelledError:
                raise
            except Exception as error:  # noqa: BLE001 - every session failure is retryable
                logger.warning(
                    "%s subscription failed (%s); retrying in one second",
                    self.client_name,
                    error,
                )
            await asyncio.sleep(1.0)

    async def _run_session(self) -> None:
        url = self.url
        if url is None:
            url = await find_server_url(self.lds_url, self.server_application_uri)
        self.handler = UpdateHandler()
        client = Client(url)
        client.name = self.client_name
        client.application_uri = self.client_application_uri
        client.product_uri = self.client_application_uri
        connection_lost = asyncio.Event()

        async def on_connection_lost(error: Exception) -> None:
            connection_lost.set()

        client.connection_lost_callback = on_connection_lost
        try:
            await client.connect()
            await self._subscribe(client)
            await self._notify_connection(True)
            lost_task = asyncio.create_task(connection_lost.wait())
            try:
                while True:
                    update_task = asyncio.create_task(self.handler.updates.get())
                    done, _ = await asyncio.wait(
                        (update_task, lost_task),
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    if lost_task in done:
                        update_task.cancel()
                        await asyncio.gather(update_task, return_exceptions=True)
                        raise ConnectionError("OPC UA session ended")
                    node, value = update_task.result()
                    await self._on_update(client, node, value)
            finally:
                lost_task.cancel()
                await asyncio.gather(lost_task, return_exceptions=True)
        finally:
            try:
                await self._notify_connection(False)
            finally:
                await client.disconnect()

    async def _subscribe(self, client: Client) -> None:
        raise NotImplementedError

    async def _on_update(self, client: Client, node: Node, value: object) -> None:
        raise NotImplementedError

    async def _notify_connection(self, connected: bool) -> None:
        if self.on_connection_change is not None:
            await self.on_connection_change(connected)


class TickGenClient(SubscriptionClient):
    """Discover TickGen and forward each new tick with its timing values."""

    def __init__(
        self,
        *,
        lds_url: str,
        on_tick: TickCallback,
        on_connection_change: ConnectionCallback,
        client_name: str = "TickGen Client",
        client_application_uri: str = "urn:AdaptiveEnergySystem:TickGenClient",
    ) -> None:
        super().__init__(
            client_name=client_name,
            client_application_uri=client_application_uri,
            lds_url=lds_url,
            server_application_uri=TICKGEN_APPLICATION_URI,
            on_connection_change=on_connection_change,
        )
        self.on_tick = on_tick
        self.last_tick: int | None = None

    async def _subscribe(self, client: Client) -> None:
        ns = await client.get_namespace_index(NAMESPACE_URI)
        subscription = await client.create_subscription(100, self.handler)
        current_tick = client.get_node(f"ns={ns};s=TickGenerator.CurrentTick")
        await subscription.subscribe_data_change(current_tick)
        self.read_nodes = [
            client.get_node(f"ns={ns};s=TickGenerator.{name}")
            for name in ("SimulationTime", "SimulatedTickMinutes")
        ]
        self.last_tick = None

    async def _on_update(self, client: Client, node: Node, value: object) -> None:
        if (
            not isinstance(value, int)
            or isinstance(value, bool)
            or value == 0
            or value == self.last_tick
        ):
            return
        self.last_tick = value
        simulation_time, configured_minutes = await client.read_values(self.read_nodes)
        if not isinstance(simulation_time, datetime):
            logger.warning("TickGen returned no SimulationTime for tick %s", value)
            return
        tick_minutes = (
            configured_minutes
            if isinstance(configured_minutes, int)
            and not isinstance(configured_minutes, bool)
            and configured_minutes > 0
            else 15
        )
        await self.on_tick(value, simulation_time, tick_minutes)
