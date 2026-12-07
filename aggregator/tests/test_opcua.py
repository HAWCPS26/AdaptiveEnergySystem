"""End-to-end aggregation from two live deferrable-load servers."""

import asyncio
import socket
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tickgen"))
sys.path.insert(0, str(REPO_ROOT / "load" / "dl"))
sys.path.insert(0, str(REPO_ROOT / "discovery"))

from asyncua import Client, ua
from deferrable_load import DeferrableLoadServer, LoadConfig
from local_discovery import DiscoveryServer
from power_aggregator import NAMESPACE_URI, AggregatorConfig, PowerAggregatorServer

from tickgen import ServerConfig as TickGenConfig
from tickgen import TickGenServer

START_TIME = datetime(2026, 1, 1, 8, 0, tzinfo=timezone.utc)


def available_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def endpoint(port: int, name: str) -> str:
    return f"opc.tcp://127.0.0.1:{port}/AdaptiveEnergySystem/{name}"


async def call_load_method(
    client: Client,
    ns: int,
    name: str,
    *arguments: ua.Variant,
) -> ua.CallMethodResult:
    request = ua.CallMethodRequest()
    request.ObjectId = ua.NodeId("DeferrableLoad", ns, ua.NodeIdType.String)
    request.MethodId = ua.NodeId(
        f"DeferrableLoad.{name}",
        ns,
        ua.NodeIdType.String,
    )
    request.InputArguments = list(arguments)
    results = await client.uaclient.call([request])
    return results[0]


class PowerAggregatorOpcUaTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        discovery_port = available_port()
        self.discovery_url = endpoint(discovery_port, "Discovery")
        self.discovery = DiscoveryServer(
            "127.0.0.1",
            discovery_port,
            self.discovery_url,
        )
        await self.discovery.setup()
        await self.discovery.start_server()

        tick_port = available_port()
        self.tick_url = endpoint(tick_port, "TickGen")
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

        self.loads: list[DeferrableLoadServer] = []
        self.load_urls: list[str] = []
        for index in range(2):
            port = available_port()
            url = endpoint(port, "DeferrableLoad")
            load = DeferrableLoadServer(
                LoadConfig(
                    application_uri=f"urn:AdaptiveEnergySystem:Washer{index + 1}",
                    host="127.0.0.1",
                    port=port,
                    discovery_url=url,
                    lds_url=self.discovery_url,
                    tickgen_url=self.tick_url,
                )
            )
            await load.setup()
            await load.start_server()
            load.start_sync()
            self.loads.append(load)
            self.load_urls.append(url)

        aggregate_port = available_port()
        self.aggregate_url = endpoint(aggregate_port, "PowerAggregator")
        self.aggregator = PowerAggregatorServer(
            AggregatorConfig(
                host="127.0.0.1",
                port=aggregate_port,
                discovery_url=self.aggregate_url,
                tickgen_url=self.tick_url,
                lds_url=self.discovery_url,
                source_urls=(),
            )
        )
        await self.aggregator.setup()
        await self.aggregator.start_server()
        self.aggregator.start_sync()

        self.aggregate_client = Client(self.aggregate_url)
        await self.aggregate_client.connect()
        self.aggregate_ns = await self.aggregate_client.get_namespace_index(
            NAMESPACE_URI
        )
        self.load_clients = [Client(url) for url in self.load_urls]
        self.load_ns: list[int] = []
        for client in self.load_clients:
            await client.connect()
            self.load_ns.append(await client.get_namespace_index(NAMESPACE_URI))
        self.tick_client: Client | None = None
        await self.wait_for_value("SourceCount", 2)
        await self.wait_for_value("TickGenConnected", True)

    async def asyncTearDown(self) -> None:
        if self.tick_client is not None:
            await self.tick_client.disconnect()
        for client in self.load_clients:
            await client.disconnect()
        await self.aggregate_client.disconnect()
        await self.aggregator.stop()
        for load in self.loads:
            await load.stop()
        await self.tickgen.stop()
        await self.discovery.stop()

    async def read(self, name: str) -> object:
        node_id = ua.NodeId(
            f"PowerAggregator.{name}",
            self.aggregate_ns,
            ua.NodeIdType.String,
        )
        return await self.aggregate_client.get_node(node_id).read_value()

    async def wait_for_value(
        self,
        name: str,
        expected: object,
        timeout: float = 10.0,
    ) -> None:
        async def check() -> None:
            while True:
                value = await self.read(name)
                if isinstance(expected, float):
                    if abs(value - expected) < 1e-4:
                        return
                elif value == expected:
                    return
                await asyncio.sleep(0.02)

        await asyncio.wait_for(check(), timeout)

    async def test_subscribes_and_sums_power_from_all_sources(self) -> None:
        expected_types = {
            "Power": ua.ObjectIds.Double,
            "ExpectedPower": ua.ObjectIds.Double,
            "SourceCount": ua.ObjectIds.Int32,
            "TickGenConnected": ua.ObjectIds.Boolean,
        }
        for name, data_type in expected_types.items():
            with self.subTest(node=name):
                node_id = ua.NodeId(
                    f"PowerAggregator.{name}",
                    self.aggregate_ns,
                    ua.NodeIdType.String,
                )
                node = self.aggregate_client.get_node(node_id)
                self.assertEqual(await node.read_data_type(), ua.NodeId(data_type))

        deadline = START_TIME + timedelta(hours=2)
        for client, ns in zip(self.load_clients, self.load_ns, strict=True):
            result = await call_load_method(
                client,
                ns,
                "SetDeadline",
                ua.Variant(deadline, ua.VariantType.DateTime),
            )
            self.assertTrue(result.StatusCode.is_good())
            result = await call_load_method(client, ns, "Start")
            self.assertTrue(result.StatusCode.is_good())

        second_scale = self.load_clients[1].get_node(
            ua.NodeId("DeferrableLoad.Scale", self.load_ns[1], ua.NodeIdType.String)
        )
        await second_scale.write_value(100, ua.VariantType.Int32)
        await self.wait_for_value("Power", 0.0)
        await self.wait_for_value("ExpectedPower", 0.73333332 * 101)

        self.tick_client = Client(self.tick_url)
        await self.tick_client.connect()
        tick_ns = await self.tick_client.get_namespace_index(NAMESPACE_URI)
        request = ua.CallMethodRequest()
        request.ObjectId = ua.NodeId("TickGenerator", tick_ns, ua.NodeIdType.String)
        request.MethodId = ua.NodeId(
            "TickGenerator.Start",
            tick_ns,
            ua.NodeIdType.String,
        )
        request.InputArguments = [ua.Variant(1, ua.VariantType.UInt64)]
        result = (await self.tick_client.uaclient.call([request]))[0]
        self.assertTrue(result.StatusCode.is_good())

        await self.wait_for_value("Power", 0.73333332 * 101)
        await self.wait_for_value("ExpectedPower", 202.0)
        self.assertEqual(await self.read("SourceCount"), 2)


if __name__ == "__main__":
    unittest.main()
