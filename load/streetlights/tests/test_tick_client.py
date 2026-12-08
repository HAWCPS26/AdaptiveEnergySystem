from __future__ import annotations

import asyncio
import unittest
from datetime import datetime, timezone

from src.tick_client import TickGenClient


class _Handler:
    """Stand-in for the subscription handler's queue."""

    def __init__(self, *notifications: int | None) -> None:
        self.queue: asyncio.Queue[int | None] = asyncio.Queue()
        for notification in notifications:
            self.queue.put_nowait(notification)


class _Node:
    def __init__(self, value: object) -> None:
        self._value = value

    async def read_value(self) -> object:
        return self._value


class _Device:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[object, ...]]] = []

    async def call_method(self, method: str, *arguments: object) -> bool:
        self.calls.append((method, arguments))
        return True


class TickGenForwardingTest(unittest.IsolatedAsyncioTestCase):
    def make_client(self) -> TickGenClient:
        return TickGenClient(
            lds_url="opc.tcp://127.0.0.1:4845",
            streetlights_url="opc.tcp://127.0.0.1:4846",
            namespace_uri="urn:AdaptiveEnergySystem",
            device_name="Streetlights_01",
            reconnect_seconds=0.01,
        )

    async def drain(
        self,
        client: TickGenClient,
        handler: _Handler,
        device: _Device,
    ) -> None:
        with self.assertRaises(ConnectionError):
            await client._forward_ticks(
                handler,
                device,
                "Step",
                _Node(True),
                _Node(datetime(2026, 1, 1, 18, 0, tzinfo=timezone.utc)),
                _Node(15),
            )

    async def test_replayed_tick_after_reconnect_is_not_forwarded(self) -> None:
        client = self.make_client()
        device = _Device()

        # The first notification of a new session is the current tick, which
        # was already handled before the reconnect.
        await self.drain(client, _Handler(5, None), device)
        await self.drain(client, _Handler(5, None), device)

        self.assertEqual(len(device.calls), 1)

    async def test_restarted_tick_counter_is_forwarded(self) -> None:
        client = self.make_client()
        device = _Device()

        # After a TickGen reset the counter starts again at a lower value and
        # must still reach the simulation.
        await self.drain(client, _Handler(5, None), device)
        await self.drain(client, _Handler(1, None), device)

        forwarded = [arguments[0] for _, arguments in device.calls]
        self.assertEqual(forwarded, [5, 1])


if __name__ == "__main__":
    unittest.main()
