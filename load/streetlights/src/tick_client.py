"""Bridge from the TickGen OPC UA server to the streetlight group's digital twin.

The bridge has no access to the simulation object.  TickGen is resolved through
the Local Discovery Server by its application URI, and every tick is delivered
by invoking the group server's own ``Step`` method over OPC UA.  The digital
twin therefore remains the only component that talks to the simulation.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime

from aes_opcua import TICKGEN_APPLICATION_URI, find_server_url
from asyncua import Client, ua
from asyncua.common.node import Node

_log = logging.getLogger("streetlights.tick_client")

_SESSION_TIMEOUT_MS = 600_000


def _client(url: str) -> Client:
    """Create a client whose session timeout matches the servers' default cap."""
    client = Client(url=url)
    client.session_timeout = _SESSION_TIMEOUT_MS
    return client


class _TickHandler:
    """Collect tick notifications and signal when the subscription ends."""

    def __init__(self) -> None:
        # ``None`` is a sentinel meaning "subscription is no longer usable".
        self.queue: asyncio.Queue[int | None] = asyncio.Queue()

    def datachange_notification(self, node: Node, value: object, data: object) -> None:
        if isinstance(value, int) and not isinstance(value, bool):
            self.queue.put_nowait(value)

    def status_change_notification(self, status: ua.StatusChangeNotification) -> None:
        _log.debug("[tick_client] subscription status changed: %s", status.Status)
        self.queue.put_nowait(None)


class TickGenClient:
    """Discover TickGen through the LDS and forward every new tick to the twin."""

    def __init__(
        self,
        lds_url: str,
        streetlights_url: str,
        namespace_uri: str,
        device_name: str,
        reconnect_seconds: float = 2.0,
    ) -> None:
        self._lds_url = lds_url
        self._streetlights_url = streetlights_url
        self._namespace_uri = namespace_uri
        self._device_name = device_name
        self._reconnect_seconds = reconnect_seconds
        # Kept across sessions: a reconnect replays the current tick, which
        # must not be forwarded a second time.
        self._last_tick: int | None = None

    async def run(self) -> None:
        """Run forever, reconnecting both OPC UA sessions when necessary."""
        while True:
            try:
                await self._run_session()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # reconnect for any client/server failure
                _log.debug("[tick_client] disconnected (%s); retrying", exc)
            await asyncio.sleep(self._reconnect_seconds)

    async def _run_session(self) -> None:
        tickgen_url = await find_server_url(self._lds_url, TICKGEN_APPLICATION_URI)
        async with _client(tickgen_url) as tickgen, _client(
            self._streetlights_url
        ) as streetlights:
            tickgen_ns = await tickgen.get_namespace_index(self._namespace_uri)
            streetlights_ns = await streetlights.get_namespace_index(self._namespace_uri)

            current_tick = tickgen.get_node(
                ua.NodeId("TickGenerator.CurrentTick", tickgen_ns)
            )
            simulation_time = tickgen.get_node(
                ua.NodeId("TickGenerator.SimulationTime", tickgen_ns)
            )
            simulated_tick_minutes = tickgen.get_node(
                ua.NodeId("TickGenerator.SimulatedTickMinutes", tickgen_ns)
            )
            running = tickgen.get_node(ua.NodeId("TickGenerator.Running", tickgen_ns))

            handler = _TickHandler()
            subscription = await tickgen.create_subscription(100, handler)
            await subscription.subscribe_data_change(current_tick)

            device = await streetlights.nodes.objects.get_child(
                [f"{streetlights_ns}:{self._device_name}"]
            )
            step_method = await device.get_child([f"{streetlights_ns}:Step"])
            connected_method = await device.get_child(
                [f"{streetlights_ns}:SetTickGenConnected"]
            )

            await device.call_method(connected_method, True)
            _log.debug("[tick_client] connected to %s", tickgen_url)
            try:
                await self._forward_ticks(
                    handler,
                    device,
                    step_method,
                    running,
                    simulation_time,
                    simulated_tick_minutes,
                )
            finally:
                try:
                    await device.call_method(connected_method, False)
                except Exception as exc:
                    _log.debug(
                        "[tick_client] could not clear TickGenConnected flag: %s", exc
                    )

    async def _forward_ticks(
        self,
        handler: _TickHandler,
        device: Node,
        step_method: Node,
        running: Node,
        simulation_time: Node,
        simulated_tick_minutes: Node,
    ) -> None:
        while True:
            tick = await handler.queue.get()
            if tick is None:
                raise ConnectionError("TickGen subscription ended")
            # Subscriptions deliver the current value immediately, so the
            # first notification may be a tick that was already handled.
            if tick == 0 or tick == self._last_tick:
                continue
            if self._last_tick is not None and tick < self._last_tick:
                # TickGen was reset and restarted its numbering.
                _log.info(
                    "[tick_client] tick counter restarted (%d -> %d); "
                    "treating it as a new run",
                    self._last_tick,
                    tick,
                )
            self._last_tick = tick

            if not await running.read_value():
                continue

            moment = await simulation_time.read_value()
            minutes = await simulated_tick_minutes.read_value()
            if not isinstance(moment, datetime):
                _log.debug("[tick_client] tick=%d has no valid SimulationTime", tick)
                continue
            tick_minutes = (
                int(minutes)
                if isinstance(minutes, int)
                and not isinstance(minutes, bool)
                and minutes > 0
                else 15
            )

            accepted = await device.call_method(
                step_method, int(tick), moment, tick_minutes
            )
            if accepted:
                _log.debug(
                    "[tick_client] forwarded tick=%d time=%s minutes=%d",
                    tick,
                    moment.isoformat(),
                    tick_minutes,
                )
            else:
                _log.debug("[tick_client] streetlight group rejected tick=%d", tick)
