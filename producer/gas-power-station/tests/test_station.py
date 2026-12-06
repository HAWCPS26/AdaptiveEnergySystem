"""Behavior of the gas power station's components, ticked by hand."""

import asyncio
import contextlib
import io
import logging
import socket
import unittest
from datetime import datetime, timedelta, timezone

from asyncua import Server, ua

import components
from components import generator, tank, turbine
from config import StationConfig
from tick_client import NAMESPACE_URI, Tick

logging.getLogger("asyncua").setLevel(logging.ERROR)

START = datetime(2026, 1, 1, tzinfo=timezone.utc)


class Station:
    """The station's components on a server with a free port."""

    def __init__(self, config: StationConfig) -> None:
        self.config = config
        self.server = Server()
        self.tick_number = 0

    async def start(self) -> "Station":
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        await self.server.init()
        self.server.set_endpoint(
            f"opc.tcp://127.0.0.1:{port}/AdaptiveEnergySystem/GasPowerStation"
        )
        self.ns = await self.server.register_namespace(NAMESPACE_URI)
        await components.build(self.server, self.ns, self.config)
        await self.server.start()
        self.tank = tank.Tank(self.server, self.ns, self.config)
        self.turbine = turbine.Turbine(self.server, self.ns, self.config)
        self.generator = generator.Generator(
            self.server, self.ns, self.config, self.turbine.turning_rate
        )
        return self

    async def stop(self) -> None:
        await self.server.stop()

    def node(self, name: str):
        return self.server.get_node(ua.NodeId(name, self.ns))

    async def read(self, name: str) -> float:
        return await self.node(name).read_value()

    async def write(self, name: str, value: float) -> None:
        await self.node(name).write_value(ua.Variant(value, ua.VariantType.Double))

    async def apply_tick(self) -> None:
        """Run one 15-minute tick in the order main.py uses."""
        self.tick_number += 1
        tick = Tick(
            self.tick_number,
            START + timedelta(minutes=15 * self.tick_number),
            timedelta(minutes=15),
        )
        # The components print one line each per tick.
        with contextlib.redirect_stdout(io.StringIO()):
            await self.turbine.apply_tick(tick)
            await self.generator.apply_tick(tick)
            await self.tank.apply_tick(tick)


class StationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        # Starting the server takes longer than asyncio's debug mode likes.
        asyncio.get_running_loop().slow_callback_duration = 10.0
        self.station = await Station(StationConfig()).start()

    async def asyncTearDown(self) -> None:
        await self.station.stop()

    async def test_inflow_raises_the_fill_level_while_the_turbine_is_off(self) -> None:
        station = self.station
        await station.write(tank.FILL_LEVEL, 0.0)
        await station.apply_tick()
        # 300,000 kW over a quarter of an hour
        self.assertEqual(await station.read(tank.FILL_LEVEL), 75_000.0)
        self.assertEqual(await station.read(turbine.TURNING_RATE), 0.0)
