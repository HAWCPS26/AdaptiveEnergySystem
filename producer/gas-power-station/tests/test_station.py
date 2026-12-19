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
from components import gas_connection, generator, tank, turbine
from config import StationConfig
from tick_client import NAMESPACE_URI, Tick

logging.getLogger("asyncua").setLevel(logging.ERROR)

START = datetime(2026, 1, 1, tzinfo=timezone.utc)
GOOD = ua.StatusCodes.Good
BAD_ARGUMENT = ua.StatusCodes.BadInvalidArgument
BAD_RANGE = ua.StatusCodes.BadOutOfRange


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
        self.gas_connection = gas_connection.GasConnection(
            self.server, self.ns, self.config
        )
        self.tank = tank.Tank(self.server, self.ns, self.config)
        self.turbine = turbine.Turbine(self.server, self.ns, self.config)
        self.generator = generator.Generator(
            self.server, self.ns, self.config, self.tank, self.turbine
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
        # The turbine is off; 300,000 kW over a quarter of an hour
        self.assertEqual(await station.read(tank.FILL_LEVEL), 75_000.0)
        self.assertEqual(await station.read(turbine.TURNING_RATE), 0.0)

    async def call(
        self, component: str, method: str, value: float, variant_type=None
    ) -> int:
        """Call a component's method with one argument; return its status code.

        A client receives a good result as the output arguments, which these
        methods do not have, and a bad one as an error.
        """
        if variant_type is None:
            variant_type = ua.VariantType.Double
        try:
            await self.station.node(f"GasPowerStation.{component}").call_method(
                ua.NodeId(f"GasPowerStation.{component}.{method}", self.station.ns),
                ua.Variant(value, variant_type),
            )
        except ua.UaStatusCodeError as error:
            return error.code
        return GOOD

    async def test_the_turbine_turns_at_its_setpoint(self) -> None:
        station = self.station
        self.assertEqual(await self.call("Turbine", "SetTurningRate", 75.0), GOOD)
        self.assertEqual(
            await station.read(turbine.SETPOINT), 75.0
        )
        await station.apply_tick()
        # 75 % of 500,000 kW
        self.assertEqual(await station.read(turbine.TURNING_RATE), 75.0)
        self.assertEqual(await station.read(generator.POWER), 375_000.0)

    async def test_zero_stops_the_turbine(self) -> None:
        station = self.station
        await self.call("Turbine", "SetTurningRate", 0.0)
        await station.apply_tick()
        self.assertEqual(await station.read(turbine.TURNING_RATE), 0.0)
        self.assertEqual(await station.read(generator.POWER), 0.0)

    async def test_turning_rates_outside_zero_to_min_max_are_rejected(self) -> None:
        station = self.station
        for rate in (-10.0, 1.0, 30.0, 59.9, 100.1, 150.0):
            self.assertEqual(
                await self.call("Turbine", "SetTurningRate", rate), BAD_RANGE
            )
        # The setpoint is still the configured running rate.
        self.assertEqual(
            await station.read(turbine.SETPOINT), station.config.run_turning_rate_percent
        )
        self.assertEqual(await self.call("Turbine", "SetTurningRate", 100.0), GOOD)
        self.assertEqual(
            await self.call("Turbine", "SetTurningRate", 60.0), GOOD
        )

    async def test_methods_reject_anything_but_one_double(self) -> None:
        station = self.station
        for component, method in (
            ("Turbine", "SetTurningRate"),
            ("Tank", "SetFillLevel"),
            ("GasConnection", "SetInflow"),
        ):
            self.assertEqual(
                await self.call(component, method, float("nan")), BAD_RANGE
            )
            self.assertEqual(
                await self.call(component, method, 80.0, ua.VariantType.Float),
                BAD_ARGUMENT,
            )

    async def test_a_low_tank_lowers_the_turning_rate(self) -> None:
        station = self.station
        # 80,000 kWh feed 320,000 kW for a quarter of an hour, which is 64 %.
        await station.write(tank.FILL_LEVEL, 80_000.0)
        await station.apply_tick()
        self.assertEqual(await station.read(turbine.TURNING_RATE), 64.0)
        self.assertEqual(await station.read(generator.POWER), 320_000.0)

    async def test_the_turbine_stops_below_its_minimum_turning_rate(self) -> None:
        station = self.station
        # 60,000 kWh feed 240,000 kW, which lies below the 60 % minimum.
        await station.write(tank.FILL_LEVEL, 60_000.0)
        await station.apply_tick()
        self.assertEqual(await station.read(turbine.TURNING_RATE), 0.0)
        self.assertEqual(await station.read(generator.POWER), 0.0)
        # The inflow fills the tank to 135,000 kWh, enough for the 90 % setpoint.
        self.assertEqual(
            await station.read(generator.EXPECTED_POWER), 450_000.0
        )

    async def test_expected_power_follows_the_setpoint_and_the_tank(self) -> None:
        station = self.station
        await self.call("Turbine", "SetTurningRate", 100.0)
        await station.apply_tick()
        self.assertEqual(await station.read(generator.EXPECTED_POWER), 500_000.0)

        # The tank feeds 64 % this tick; it then holds 75,000 kWh, which
        # feed 300,000 kW for the next tick, exactly the 60 % minimum.
        await station.write(tank.FILL_LEVEL, 80_000.0)
        await station.apply_tick()
        self.assertEqual(await station.read(generator.POWER), 320_000.0)
        self.assertEqual(
            await station.read(generator.EXPECTED_POWER), 300_000.0
        )
        await station.apply_tick()
        self.assertEqual(await station.read(turbine.TURNING_RATE), 60.0)

    async def test_the_inflow_can_be_set(self) -> None:
        station = self.station
        self.assertEqual(await self.call("GasConnection", "SetInflow", 150_000.0), GOOD)
        self.assertEqual(await station.read(gas_connection.INFLOW), 150_000.0)
        await station.write(tank.FILL_LEVEL, 0.0)
        await station.apply_tick()
        # 150,000 kW over a quarter of an hour
        self.assertEqual(await station.read(tank.FILL_LEVEL), 37_500.0)

    async def test_inflows_outside_zero_to_the_maximum_are_rejected(self) -> None:
        station = self.station
        for inflow in (-1.0, 300_001.0):
            self.assertEqual(await self.call("GasConnection", "SetInflow", inflow), BAD_RANGE)
        self.assertEqual(
            await station.read(gas_connection.INFLOW),
            station.config.max_inflow_rate_kw,
        )
        self.assertEqual(await self.call("GasConnection", "SetInflow", 0.0), GOOD)

    async def test_the_fill_level_can_be_set(self) -> None:
        station = self.station
        self.assertEqual(await self.call("Tank", "SetFillLevel", 1_000.0), GOOD)
        self.assertEqual(await station.read(tank.FILL_LEVEL), 1_000.0)

    async def test_fill_levels_outside_zero_to_the_maximum_are_rejected(self) -> None:
        station = self.station
        for level in (-1.0, 4_000_001.0):
            self.assertEqual(await self.call("Tank", "SetFillLevel", level), BAD_RANGE)
        self.assertEqual(
            await station.read(tank.FILL_LEVEL),
            station.config.start_fill_level_kwh,
        )
        self.assertEqual(await self.call("Tank", "SetFillLevel", 0.0), GOOD)
