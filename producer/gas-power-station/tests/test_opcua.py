"""End-to-end OPC UA, LDS and TickGen integration for the gas power station.

An independent client session talks to a station that found a TickGen through
an LDS, all started in-process.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import socket
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from aes_opcua import NAMESPACE_URI, EndpointConfig, find_server_url
from asyncua import Client, ua
from local_discovery import DiscoveryServer
from power_aggregator.clients import _find_power_nodes
from tickgen import ServerConfig, TickGenServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config import StationConfig  # noqa: E402
from constants import APPLICATION_URI  # noqa: E402
from server import GasPowerStation  # noqa: E402

logging.getLogger("asyncua").setLevel(logging.ERROR)

START = datetime(2026, 1, 1, 8, 0, tzinfo=timezone.utc)
TICK_MINUTES = 15
POWER_AT_START_SETPOINT = 450_000.0
ENERGY_PER_TICK = POWER_AT_START_SETPOINT * TICK_MINUTES / 60.0
STATE_TYPE_ID = "GasPowerStation.StationState"


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def endpoint(port: int, name: str) -> str:
    return f"opc.tcp://127.0.0.1:{port}/AdaptiveEnergySystem/{name}"


async def eventually(read, predicate, timeout: float = 15.0) -> object:
    """Poll a read until it satisfies the predicate; return its last value."""
    value = await read()
    for _ in range(int(timeout / 0.05)):
        if predicate(value):
            return value
        await asyncio.sleep(0.05)
        value = await read()
    return value


class PowerHandler:
    """Collects the notifications for one monitored variable."""

    def __init__(self) -> None:
        self.values: asyncio.Queue[float] = asyncio.Queue()

    def datachange_notification(self, node, value, data) -> None:
        self.values.put_nowait(value)

    async def next_other_than(self, previous: float) -> float:
        """The next notification with a new value; subscriptions replay the current one."""
        while True:
            value = await asyncio.wait_for(self.values.get(), timeout=10.0)
            if value != previous:
                return value


class StationOpcUaTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        # Starting the servers takes longer than asyncio's debug mode likes.
        asyncio.get_running_loop().slow_callback_duration = 10.0
        self.pki_dir = Path(tempfile.mkdtemp())

        self.discovery_url = endpoint(free_port(), "Discovery")
        self.discovery = DiscoveryServer(
            EndpointConfig(
                host="127.0.0.1",
                port=int(self.discovery_url.rsplit(":", 1)[1].split("/")[0]),
                discovery_url=self.discovery_url,
            )
        )
        await self.discovery.setup()
        await self.discovery.start_server()

        self.tickgen_port = free_port()
        self.tickgen = await self.start_tickgen(self.tickgen_port)

        self.url = endpoint(free_port(), "GasPowerStation")
        self.station = GasPowerStation(
            StationConfig(
                host="127.0.0.1",
                port=int(self.url.rsplit(":", 1)[1].split("/")[0]),
                discovery_url=self.url,
                lds_url=self.discovery_url,
            )
        )
        await self.station.setup()
        await self.station.start_server()
        self.tick_task = asyncio.create_task(self.station.tickgen_client().run())

        self.client = Client(self.url)
        await self.client.connect()
        self.ns = await self.client.get_namespace_index(NAMESPACE_URI)

    async def start_tickgen(self, port: int) -> TickGenServer:
        """Start TickGen; it emits ticks once a client starts a run."""
        url = endpoint(port, "TickGen")
        server = TickGenServer(
            ServerConfig(
                host="127.0.0.1",
                port=port,
                discovery_url=url,
                lds_url=self.discovery_url,
                pki_dir=self.pki_dir,
                tick_interval=0.5,
                start_time=START,
            )
        )
        await server.setup()
        await server.start_server()
        return server

    async def asyncTearDown(self) -> None:
        self.tick_task.cancel()
        await asyncio.gather(self.tick_task, return_exceptions=True)
        await self.client.disconnect()
        await self.station.stop()
        await self.tickgen.stop()
        await self.discovery.stop()
        shutil.rmtree(self.pki_dir, ignore_errors=True)

    def node(self, name: str) -> ua.Node:
        return self.client.get_node(ua.NodeId(f"GasPowerStation.{name}", self.ns))

    async def read(self, name: str) -> object:
        return await self.node(name).read_value()

    async def call(
        self, component: str, method: str, *arguments: ua.Variant
    ) -> ua.CallMethodResult:
        """Call a component's method the way an external client does."""
        request = ua.CallMethodRequest()
        request.ObjectId = self.node(component).nodeid
        request.MethodId = self.node(f"{component}.{method}").nodeid
        request.InputArguments = list(arguments)
        return (await self.client.uaclient.call([request]))[0]

    def status(self, result: ua.CallMethodResult) -> int:
        return result.StatusCode.value

    @staticmethod
    def double(value: float) -> ua.Variant:
        return ua.Variant(value, ua.VariantType.Double)

    async def follow(self) -> None:
        """Wait until the station is subscribed to TickGen and run some ticks."""
        self.assertEqual(
            await eventually(lambda: self.read("TickGenConnected"), bool),
            True,
        )
        # The station does not start TickGen; a client does.
        await self.tickgen.start_ticks(40)

    async def wait_for_tick(self, number: int) -> None:
        tick = await eventually(lambda: self.read("Tick"), lambda value: value >= number)
        self.assertGreaterEqual(tick, number)

    async def read_at_tick(self, *names: str) -> tuple[int, dict[str, object]]:
        """Read nodes together with their tick, retrying while ticks go by."""
        for _ in range(100):
            before = await self.read("Tick")
            values = {name: await self.read(name) for name in names}
            if await self.read("Tick") == before:
                return before, values
        self.fail("ticks kept passing while reading")

    async def test_the_station_registers_with_the_lds(self) -> None:
        self.assertEqual(
            await eventually(
                lambda: find_server_url(self.discovery_url, APPLICATION_URI), str
            ),
            self.url,
        )

        endpoints = await self.client.get_endpoints()
        self.assertEqual(len(endpoints), 1)
        self.assertEqual(endpoints[0].EndpointUrl, self.url)
        self.assertEqual(endpoints[0].Server.ApplicationUri, APPLICATION_URI)
        self.assertEqual(endpoints[0].UserIdentityTokens[0].PolicyId, "ANONYMOUS")

    async def test_the_station_publishes_typed_and_described_nodes(self) -> None:
        double = ua.NodeId(ua.ObjectIds.Double)
        expected_types = {
            "Generator.Power": double,
            "Generator.ExpectedPower": double,
            "GasConnection.Inflow": double,
            "Tank.FillLevel": double,
            "Turbine.TurningRate": double,
            "Turbine.TurningRateSetpoint": double,
            "State": ua.NodeId(STATE_TYPE_ID, self.ns, ua.NodeIdType.String),
            "EnergyDelivered": double,
            "Tick": ua.NodeId(ua.ObjectIds.UInt64),
            "SimulationTime": ua.NodeId(ua.ObjectIds.DateTime),
            "TickGenConnected": ua.NodeId(ua.ObjectIds.Boolean),
        }
        for name, data_type in expected_types.items():
            with self.subTest(node=name):
                self.assertEqual(await self.node(name).read_data_type(), data_type)
        self.assertEqual(
            [text.Text for text in await self.client.get_node(
                ua.NodeId(f"{STATE_TYPE_ID}.EnumStrings", self.ns)
            ).read_value()],
            ["OFF", "RUNNING", "THROTTLED", "TANK_EMPTY"],
        )
        self.assertEqual(
            (await self.node("Generator.Power").read_attribute(ua.AttributeIds.Description))
            .Value.Value.Text,
            "Power the station feeds into the grid in the current tick, in kW; "
            "positive values produce",
        )

    async def test_every_variable_below_the_station_has_a_description(self) -> None:
        station = await self.client.nodes.objects.get_child([f"{self.ns}:GasPowerStation"])
        pending = [station]
        described = []
        while pending:
            for child in await pending.pop().get_children():
                node_class = await child.read_node_class()
                if node_class == ua.NodeClass.Object:
                    pending.append(child)
                elif node_class == ua.NodeClass.Variable:
                    description = await child.read_attribute(ua.AttributeIds.Description)
                    described.append(
                        ((await child.read_browse_name()).Name, description.Value.Value.Text)
                    )
        names = {name for name, _ in described}
        self.assertTrue(
            {"Power", "ExpectedPower", "FillLevel", "TurningRate", "Inflow",
             "State", "EnergyDelivered", "Tick", "SimulationTime", "MaxPower"} <= names,
            names,
        )
        for name, description in described:
            with self.subTest(node=name):
                self.assertTrue(description, f"{name} has no description")

    async def test_the_configuration_is_readable(self) -> None:
        values = {
            (await child.read_browse_name()).Name: await child.read_value()
            for child in await self.node("Configuration").get_children()
        }
        self.assertEqual(values["MaxPower"], 500_000.0)
        self.assertEqual(values["MaxInflowRate"], 300_000.0)
        self.assertEqual(values["MinTurningRate"], 60.0)
        self.assertEqual(len(values), 8)

    async def test_the_station_follows_tickgen(self) -> None:
        await self.follow()
        await self.wait_for_tick(3)
        tick, values = await self.read_at_tick(
            "Turbine.TurningRate", "Generator.Power", "Generator.ExpectedPower",
            "State", "EnergyDelivered", "SimulationTime",
        )
        self.assertEqual(values["Turbine.TurningRate"], 90.0)
        self.assertEqual(values["Generator.Power"], POWER_AT_START_SETPOINT)
        self.assertEqual(values["Generator.ExpectedPower"], POWER_AT_START_SETPOINT)
        self.assertEqual(values["State"], 1)
        self.assertEqual(values["EnergyDelivered"], ENERGY_PER_TICK * tick)
        self.assertEqual(
            values["SimulationTime"], START + timedelta(minutes=TICK_MINUTES * (tick - 1))
        )

    async def test_a_client_controls_the_station_over_opc_ua(self) -> None:
        good = ua.StatusCodes.Good
        self.assertEqual(
            self.status(await self.call("Turbine", "SetTurningRate", self.double(100.0))), good
        )
        self.assertEqual(
            self.status(await self.call("Turbine", "SetTurningRate", self.double(30.0))),
            ua.StatusCodes.BadOutOfRange,
        )
        self.assertEqual(
            self.status(
                await self.call(
                    "Turbine", "SetTurningRate", ua.Variant(80.0, ua.VariantType.Float)
                )
            ),
            ua.StatusCodes.BadInvalidArgument,
        )
        self.assertEqual(await self.read("Turbine.TurningRateSetpoint"), 100.0)

        # Without inflow, 60,000 kWh feed 240,000 kW: below the 60 % minimum.
        self.assertEqual(
            self.status(await self.call("GasConnection", "SetInflow", self.double(0.0))), good
        )
        self.assertEqual(
            self.status(await self.call("Tank", "SetFillLevel", self.double(60_000.0))), good
        )
        self.assertEqual(
            self.status(await self.call("Tank", "SetFillLevel", self.double(-1.0))),
            ua.StatusCodes.BadOutOfRange,
        )
        self.assertEqual(await self.read("GasConnection.Inflow"), 0.0)
        self.assertEqual(await self.read("Tank.FillLevel"), 60_000.0)

        await self.follow()
        state = await eventually(lambda: self.read("State"), lambda value: value == 3)
        self.assertEqual(state, 3)
        self.assertEqual(await self.read("Generator.Power"), 0.0)

        await self.call("Turbine", "SetTurningRate", self.double(0.0))
        state = await eventually(lambda: self.read("State"), lambda value: value == 0)
        self.assertEqual(state, 0)

    async def test_the_aggregator_finds_and_subscribes_to_the_power_nodes(self) -> None:
        nodes = await _find_power_nodes(self.client, self.ns)
        self.assertEqual(
            {name: node.nodeid.to_string() for name, node in nodes.items()},
            {
                "Power": self.node("Generator.Power").nodeid.to_string(),
                "ExpectedPower": self.node("Generator.ExpectedPower").nodeid.to_string(),
            },
        )

        handler = PowerHandler()
        subscription = await self.client.create_subscription(100, handler)
        await subscription.subscribe_data_change(self.node("Generator.Power"))
        await self.follow()
        self.assertEqual(await handler.next_other_than(0.0), POWER_AT_START_SETPOINT)

        await self.call("Turbine", "SetTurningRate", self.double(100.0))
        self.assertEqual(await handler.next_other_than(POWER_AT_START_SETPOINT), 500_000.0)
        await subscription.delete()

    async def test_the_station_reports_a_lost_tickgen_and_recovers(self) -> None:
        await self.follow()
        await self.wait_for_tick(2)
        energy = await self.read("EnergyDelivered")

        await self.tickgen.stop()
        self.assertEqual(
            await eventually(lambda: self.read("TickGenConnected"), bool), False
        )

        # TickGen comes back on the same port; the station keeps its state.
        self.tickgen = await self.start_tickgen(self.tickgen_port)
        self.assertEqual(
            await eventually(lambda: self.read("TickGenConnected"), bool), True
        )
        await self.tickgen.start_ticks(40)
        await self.wait_for_tick(3)
        self.assertGreater(await self.read("EnergyDelivered"), energy)


if __name__ == "__main__":
    unittest.main()
