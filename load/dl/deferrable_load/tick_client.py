"""TickGen subscription that advances the washing machine."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime

from asyncua import Client

from .constants import NAMESPACE_URI

RECONNECT_DELAY_SECONDS = 1.0
logger = logging.getLogger(__name__)

TickCallback = Callable[[datetime, int], Awaitable[None]]
ConnectionCallback = Callable[[bool], Awaitable[None]]


class DataChangeHandler:
    def __init__(self) -> None:
        self.ticks: asyncio.Queue[int] = asyncio.Queue()

    def datachange_notification(
        self,
        node: object,
        value: object,
        data: object,
    ) -> None:
        if isinstance(value, int) and not isinstance(value, bool):
            self.ticks.put_nowait(value)


class TickGenClient:
    """Maintain a TickGen subscription and forward each new tick."""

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
        while True:
            try:
                await self._run_session()
            except asyncio.CancelledError:
                raise
            except Exception as error:  # noqa: BLE001 - every session failure is retryable
                logger.warning(
                    "Washing machine sync failed (%s); retrying in one second",
                    error,
                )
            await asyncio.sleep(RECONNECT_DELAY_SECONDS)

    async def _run_session(self) -> None:
        client = Client(self.url)
        client.name = "Adaptive Energy System Washing Machine TickGen Client"
        client.application_uri = "urn:AdaptiveEnergySystem:WashingMachine:TickGenClient"
        client.product_uri = client.application_uri
        connection_lost = asyncio.Event()

        async def on_connection_lost(error: Exception) -> None:
            connection_lost.set()

        client.connection_lost_callback = on_connection_lost
        try:
            await client.connect()
            ns = await client.get_namespace_index(NAMESPACE_URI)
            handler = DataChangeHandler()
            subscription = await client.create_subscription(100, handler)
            current_tick = client.get_node(f"ns={ns};s=TickGenerator.CurrentTick")
            await subscription.subscribe_data_change(current_tick)
            await self.on_connection_change(True)
            logger.info("Washing machine connected to TickGen")

            read_nodes = [
                client.get_node(f"ns={ns};s=TickGenerator.{name}")
                for name in ("SimulationTime", "SimulatedTickMinutes")
            ]
            lost_task = asyncio.create_task(connection_lost.wait())
            last_tick: int | None = None
            try:
                while True:
                    tick_task = asyncio.create_task(handler.ticks.get())
                    done, _ = await asyncio.wait(
                        (tick_task, lost_task),
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    if lost_task in done:
                        tick_task.cancel()
                        await asyncio.gather(tick_task, return_exceptions=True)
                        raise ConnectionError("TickGen session ended")

                    tick = tick_task.result()
                    if tick == 0 or tick == last_tick:
                        continue
                    last_tick = tick

                    simulation_time, configured_minutes = await client.read_values(
                        read_nodes
                    )
                    if not isinstance(simulation_time, datetime):
                        logger.warning(
                            "TickGen returned no SimulationTime for tick %s",
                            tick,
                        )
                        continue
                    tick_minutes = (
                        configured_minutes
                        if isinstance(configured_minutes, int)
                        and not isinstance(configured_minutes, bool)
                        and configured_minutes > 0
                        else 15
                    )
                    await self.on_tick(simulation_time, tick_minutes)
            finally:
                lost_task.cancel()
                await asyncio.gather(lost_task, return_exceptions=True)
        finally:
            await self.on_connection_change(False)
            await client.disconnect()
