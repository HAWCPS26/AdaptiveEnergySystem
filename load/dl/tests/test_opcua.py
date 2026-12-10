"""End-to-end OPC UA compatibility with an independently controlled TickGen."""

import asyncio
import socket
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "tickgen"))
sys.path.insert(0, str(REPO_ROOT / "discovery"))

from aes_opcua import EndpointConfig
from asyncua import Client, ua
from deferrable_load import NAMESPACE_URI, DeferrableLoadServer, LoadConfig
from local_discovery import DiscoveryServer

from tickgen import ServerConfig as TickGenConfig
from tickgen import TickGenServer

START_TIME = datetime(2026, 1, 1, 8, 0, tzinfo=timezone.utc)


def available_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def call_method(
    client: Client,
    object_id: ua.NodeId,
    method_id: ua.NodeId,
    *arguments: ua.Variant,
) -> ua.CallMethodResult:
    request = ua.CallMethodRequest()
    request.ObjectId = object_id
    request.MethodId = method_id
    request.InputArguments = list(arguments)
    results = await client.uaclient.call([request])
    return results[0]


class OpcUaCompatibilityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        discovery_port = available_port()
        self.discovery_url = (
            f"opc.tcp://127.0.0.1:{discovery_port}/AdaptiveEnergySystem/Discovery"
        )
        self.discovery = DiscoveryServer(
            EndpointConfig(
                host="127.0.0.1",
                port=discovery_port,
                discovery_url=self.discovery_url,
            )
        )
        await self.discovery.setup()
        await self.discovery.start_server()

        tick_port = available_port()
        load_port = available_port()
        self.tick_url = f"opc.tcp://127.0.0.1:{tick_port}/AdaptiveEnergySystem/TickGen"
        self.load_url = (
            f"opc.tcp://127.0.0.1:{load_port}/AdaptiveEnergySystem/DeferrableLoad"
        )
        self.tickgen = TickGenServer(
            TickGenConfig(
                host="127.0.0.1",
                port=tick_port,
                discovery_url=self.tick_url,
                lds_url=self.discovery_url,
                tick_interval=0.05,
                start_time=START_TIME,
            )
        )
        await self.tickgen.setup()
        await self.tickgen.start_server()

        self.load = DeferrableLoadServer(
            LoadConfig(
                host="127.0.0.1",
                port=load_port,
                discovery_url=self.load_url,
                lds_url=self.discovery_url,
            )
        )
        await self.load.setup()
        await self.load.start_server()
        self.load.start_sync()

        self.client = Client(self.load_url)
        await self.client.connect()
        self.ns = await self.client.get_namespace_index(NAMESPACE_URI)
        self.object_id = ua.NodeId("DeferrableLoad", self.ns, ua.NodeIdType.String)
        self.tick_client: Client | None = None
        await self.wait_for_bool("TickGenConnected", True)

    async def asyncTearDown(self) -> None:
        if self.tick_client is not None:
            await self.tick_client.disconnect()
        await self.client.disconnect()
        await self.load.stop()
        await self.tickgen.stop()
        await self.discovery.stop()

    def node_id(self, name: str) -> ua.NodeId:
        return ua.NodeId(f"DeferrableLoad.{name}", self.ns, ua.NodeIdType.String)

    async def call(self, name: str, *arguments: ua.Variant) -> ua.CallMethodResult:
        return await call_method(
            self.client,
            self.object_id,
            self.node_id(name),
            *arguments,
        )

    async def read(self, name: str) -> object:
        return await self.client.get_node(self.node_id(name)).read_value()

    async def wait_for_bool(
        self,
        name: str,
        expected: bool,
        timeout: float = 10.0,
    ) -> None:
        async def check() -> None:
            while await self.read(name) != expected:
                await asyncio.sleep(0.02)

        await asyncio.wait_for(check(), timeout)

    async def wait_for_state(self, expected: str, timeout: float = 10.0) -> None:
        async def check() -> None:
            while await self.read("State") != expected:
                await asyncio.sleep(0.02)

        await asyncio.wait_for(check(), timeout)

    async def test_external_controller_can_drive_the_washing_machine(self) -> None:
        endpoints = await self.client.get_endpoints()
        self.assertEqual(len(endpoints), 1)
        self.assertEqual(endpoints[0].EndpointUrl, self.load_url)
        self.assertEqual(endpoints[0].UserIdentityTokens[0].PolicyId, "ANONYMOUS")
        self.assertEqual(
            endpoints[0].Server.ApplicationUri,
            "urn:AdaptiveEnergySystem:DeferrableLoad",
        )

        expected_types = {
            "State": ua.ObjectIds.String,
            "Phase": ua.ObjectIds.String,
            "DeadlineSet": ua.ObjectIds.Boolean,
            "Deadline": ua.ObjectIds.DateTime,
            "LatestStart": ua.ObjectIds.DateTime,
            "DeadlineMet": ua.ObjectIds.Boolean,
            "CycleDurationMinutes": ua.ObjectIds.UInt32,
            "CycleElapsedMinutes": ua.ObjectIds.Double,
            "CycleRemainingMinutes": ua.ObjectIds.Double,
            "ProgressPercent": ua.ObjectIds.Double,
            "Power": ua.ObjectIds.Double,
            "ExpectedPower": ua.ObjectIds.Double,
            "Scale": ua.ObjectIds.Int32,
            "EnergyDeliveredKwh": ua.ObjectIds.Double,
            "CycleEnergyKwh": ua.ObjectIds.Double,
            "SimulationTime": ua.ObjectIds.DateTime,
            "TickGenConnected": ua.ObjectIds.Boolean,
        }
        for name, data_type in expected_types.items():
            with self.subTest(node=name):
                node = self.client.get_node(self.node_id(name))
                self.assertEqual(
                    await node.read_browse_name(),
                    ua.QualifiedName(name, self.ns),
                )
                self.assertEqual(await node.read_data_type(), ua.NodeId(data_type))

        deadline_arguments = await self.client.get_node(
            self.node_id("SetDeadline.InputArguments")
        ).read_value()
        self.assertEqual(len(deadline_arguments), 1)
        self.assertEqual(deadline_arguments[0].Name, "Deadline")
        self.assertEqual(
            deadline_arguments[0].DataType,
            ua.NodeId(ua.ObjectIds.DateTime),
        )

        self.assertEqual(await self.read("State"), "Idle")
        self.assertFalse(await self.read("DeadlineSet"))
        self.assertEqual(
            (await self.call("Start")).StatusCode,
            ua.StatusCode(ua.StatusCodes.BadInvalidState),
        )

        deadline = START_TIME + timedelta(hours=2)
        result = await self.call(
            "SetDeadline",
            ua.Variant(deadline, ua.VariantType.DateTime),
        )
        self.assertTrue(result.StatusCode.is_good())
        self.assertTrue(await self.read("DeadlineSet"))
        self.assertEqual(await self.read("Deadline"), deadline)
        self.assertEqual(
            await self.read("LatestStart"),
            deadline - timedelta(minutes=90),
        )
        self.assertTrue((await self.call("Start")).StatusCode.is_good())
        self.assertEqual(await self.read("State"), "Running")
        self.assertEqual(await self.read("Power"), 0.0)
        self.assertAlmostEqual(await self.read("ExpectedPower"), -0.733333, 6)
        self.assertEqual(await self.read("Scale"), 1)

        scale_node = self.client.get_node(self.node_id("Scale"))
        await scale_node.write_value(100, ua.VariantType.Int32)
        self.assertEqual(await self.read("Scale"), 100)
        self.assertAlmostEqual(await self.read("ExpectedPower"), -73.333332, 5)
        await scale_node.write_value(1, ua.VariantType.Int32)
        self.assertAlmostEqual(await self.read("ExpectedPower"), -0.733333, 6)
        self.assertEqual(
            (await self.call("Start")).StatusCode,
            ua.StatusCode(ua.StatusCodes.BadInvalidState),
        )

        self.tick_client = Client(self.tick_url)
        await self.tick_client.connect()
        tick_ns = await self.tick_client.get_namespace_index(NAMESPACE_URI)
        result = await call_method(
            self.tick_client,
            ua.NodeId("TickGenerator", tick_ns, ua.NodeIdType.String),
            ua.NodeId("TickGenerator.Start", tick_ns, ua.NodeIdType.String),
            ua.Variant(6, ua.VariantType.UInt64),
        )
        self.assertTrue(result.StatusCode.is_good())
        await self.wait_for_state("Done")

        self.assertAlmostEqual(await self.read("EnergyDeliveredKwh"), 0.9875, 6)
        self.assertTrue(await self.read("DeadlineMet"))
        self.assertAlmostEqual(await self.read("ProgressPercent"), 100.0)
        self.assertEqual(await self.read("CycleElapsedMinutes"), 90.0)
        self.assertEqual(await self.read("CycleRemainingMinutes"), 0.0)
        self.assertEqual(await self.read("Power"), 0.0)
        self.assertEqual(await self.read("ExpectedPower"), 0.0)
        self.assertEqual(
            await self.read("SimulationTime"), START_TIME + timedelta(minutes=75)
        )

        self.assertTrue((await self.call("Start")).StatusCode.is_good())
        self.assertTrue((await self.call("Pause")).StatusCode.is_good())
        self.assertEqual(await self.read("State"), "Paused")
        self.assertEqual(await self.read("ExpectedPower"), 0.0)
        self.assertTrue((await self.call("Resume")).StatusCode.is_good())
        self.assertEqual(await self.read("State"), "Running")
        self.assertAlmostEqual(await self.read("ExpectedPower"), -0.733333, 6)
        self.assertTrue((await self.call("Stop")).StatusCode.is_good())
        self.assertEqual(await self.read("State"), "Stopped")
        self.assertEqual(await self.read("CycleElapsedMinutes"), 0.0)
        self.assertEqual(
            (await self.call("Pause", ua.Variant(1, ua.VariantType.UInt64))).StatusCode,
            ua.StatusCode(ua.StatusCodes.BadInvalidArgument),
        )


if __name__ == "__main__":
    unittest.main()
