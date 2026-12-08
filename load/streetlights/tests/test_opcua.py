"""End-to-end OPC UA and LDS integration for the streetlights server."""

from __future__ import annotations

import asyncio
import logging
import socket
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "discovery"))

from aes_opcua import NAMESPACE_URI, EndpointConfig, find_server_url
from asyncua import Client, ua
from local_discovery import DiscoveryServer

from src.config import StreetlightsConfig
from src.digital_twin import StreetlightsDigitalTwin
from src.simulation import Season, StreetlightsSimulation

START_TIME = datetime(2026, 1, 1, 18, 0, tzinfo=timezone.utc)
APPLICATION_URI = "urn:AdaptiveEnergySystem:StreetlightsTest"


def available_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def endpoint(port: int, name: str) -> str:
    return f"opc.tcp://127.0.0.1:{port}/AdaptiveEnergySystem/{name}"


class StreetlightsOpcUaTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        discovery_port = available_port()
        self.discovery_url = endpoint(discovery_port, "Discovery")
        self.discovery = DiscoveryServer(
            EndpointConfig(
                host="127.0.0.1",
                port=discovery_port,
                discovery_url=self.discovery_url,
            )
        )
        await self.discovery.setup()
        await self.discovery.start_server()

        port = available_port()
        self.url = endpoint(port, "Streetlights")
        self.twin = StreetlightsDigitalTwin(
            StreetlightsConfig(
                host="127.0.0.1",
                port=port,
                discovery_url=self.url,
                lds_url=self.discovery_url,
                application_uri=APPLICATION_URI,
                nominal_power_kw=-0.2,
            ),
            StreetlightsSimulation(nominal_power_kw=-0.2),
        )
        await self.twin.setup()
        await self.twin.start_server()

        self.client = Client(self.url)
        await self.client.connect()
        self.ns = await self.client.get_namespace_index(NAMESPACE_URI)
        self.device = await self.client.nodes.objects.get_child(
            [f"{self.ns}:Streetlights_01"]
        )

    async def asyncTearDown(self) -> None:
        await self.client.disconnect()
        await self.twin.stop()
        await self.discovery.stop()

    async def node(self, name: str) -> ua.Node:
        return await self.device.get_child([f"{self.ns}:{name}"])

    async def read(self, name: str) -> object:
        return await (await self.node(name)).read_value()

    async def call(self, name: str, *arguments: ua.Variant) -> ua.CallMethodResult:
        request = ua.CallMethodRequest()
        request.ObjectId = self.device.nodeid
        request.MethodId = (await self.node(name)).nodeid
        request.InputArguments = list(arguments)
        return (await self.client.uaclient.call([request]))[0]

    async def find_streetlights(self) -> str:
        for _ in range(50):
            try:
                return await find_server_url(self.discovery_url, APPLICATION_URI)
            except LookupError:
                await asyncio.sleep(0.1)
        self.fail("streetlights did not register with the LDS")

    async def test_registers_and_exposes_aggregator_power(self) -> None:
        self.assertEqual(await self.find_streetlights(), self.url)

        endpoints = await self.client.get_endpoints()
        self.assertEqual(len(endpoints), 1)
        self.assertEqual(endpoints[0].EndpointUrl, self.url)
        self.assertEqual(
            endpoints[0].Server.ApplicationUri,
            APPLICATION_URI,
        )
        self.assertEqual(endpoints[0].UserIdentityTokens[0].PolicyId, "ANONYMOUS")

        expected_types = {
            "Power": ua.ObjectIds.Double,
            "ExpectedPower": ua.ObjectIds.Double,
            "IsActive": ua.ObjectIds.Boolean,
            "StartTime": ua.ObjectIds.DateTime,
            "StopTime": ua.ObjectIds.DateTime,
            "SimulationTime": ua.ObjectIds.DateTime,
            "Tick": ua.ObjectIds.UInt64,
            "TickGenConnected": ua.ObjectIds.Boolean,
        }
        for name, data_type in expected_types.items():
            with self.subTest(node=name):
                node = await self.node(name)
                self.assertEqual(
                    await node.read_browse_name(),
                    ua.QualifiedName(name, self.ns),
                )
                self.assertEqual(await node.read_data_type(), ua.NodeId(data_type))

        description = await (await self.node("Power")).read_attribute(
            ua.AttributeIds.Description
        )
        self.assertEqual(
            description.Value.Value.Text,
            "Power consumed during the current tick (kW); "
            "negative values denote consumption",
        )
        child_names = {
            (await child.read_browse_name()).Name
            for child in await self.device.get_children()
        }
        self.assertNotIn("CurrentPowerConsumption", child_names)

        self.assertEqual(await self.read("CurrentSeason"), -1)
        self.assertAlmostEqual(await self.read("Power"), 0.0)

        result = await self.call(
            "Step",
            ua.Variant(1, ua.VariantType.UInt64),
            ua.Variant(START_TIME, ua.VariantType.DateTime),
            ua.Variant(15, ua.VariantType.UInt32),
        )
        self.assertTrue(result.StatusCode.is_good())
        self.assertAlmostEqual(await self.read("Power"), -0.2)
        self.assertAlmostEqual(await self.read("ExpectedPower"), -0.2)
        self.assertAlmostEqual(await self.read("TotalEnergy"), 0.05)

        result = await self.call("SetScale", ua.Variant(0.5, ua.VariantType.Double))
        self.assertTrue(result.StatusCode.is_good())
        self.assertAlmostEqual(await self.read("Power"), -0.2)
        self.assertAlmostEqual(await self.read("ExpectedPower"), -0.1)

    async def test_configured_application_uri_is_used(self) -> None:
        self.assertEqual(self.twin.APPLICATION_URI, APPLICATION_URI)
        self.assertEqual(await self.find_streetlights(), self.url)

    async def test_replayed_step_does_not_add_energy(self) -> None:
        arguments = (
            ua.Variant(7, ua.VariantType.UInt64),
            ua.Variant(START_TIME, ua.VariantType.DateTime),
            ua.Variant(15, ua.VariantType.UInt32),
        )
        await self.call("Step", *arguments)
        total_energy = await self.read("TotalEnergy")

        await self.call("Step", *arguments)

        self.assertAlmostEqual(await self.read("TotalEnergy"), total_energy)

    async def test_invalid_step_arguments_are_rejected(self) -> None:
        invalid_arguments = (
            (
                ua.Variant(1, ua.VariantType.UInt64),
                ua.Variant(15, ua.VariantType.UInt32),  # not a DateTime
                ua.Variant(15, ua.VariantType.UInt32),
            ),
            (
                ua.Variant(1, ua.VariantType.UInt64),
                ua.Variant(START_TIME, ua.VariantType.DateTime),
                ua.Variant(float("nan"), ua.VariantType.Double),
            ),
            (
                ua.Variant(-1, ua.VariantType.Int64),
                ua.Variant(START_TIME, ua.VariantType.DateTime),
                ua.Variant(15, ua.VariantType.UInt32),
            ),
        )
        for arguments in invalid_arguments:
            with self.subTest(arguments=arguments):
                result = await self.call("Step", *arguments)
                self.assertTrue(result.StatusCode.is_good())
                self.assertFalse(result.OutputArguments[0].Value)

    async def test_invalid_schedule_arguments_are_rejected(self) -> None:
        result = await self.call(
            "ConfigureSchedule",
            ua.Variant(int(Season.WINTER), ua.VariantType.Int32),
            ua.Variant(23, ua.VariantType.UInt32),  # not a DateTime
            ua.Variant(
                datetime(2000, 1, 1, 2, tzinfo=timezone.utc),
                ua.VariantType.DateTime,
            ),
        )

        self.assertTrue(result.StatusCode.is_good())
        self.assertFalse(result.OutputArguments[0].Value)

    async def test_configure_schedule_uses_datetime_time_of_day(self) -> None:
        result = await self.call(
            "Step",
            ua.Variant(1, ua.VariantType.UInt64),
            ua.Variant(START_TIME, ua.VariantType.DateTime),
            ua.Variant(15, ua.VariantType.UInt32),
        )
        self.assertTrue(result.StatusCode.is_good())

        placeholder_date = datetime(2000, 1, 1, tzinfo=timezone.utc)
        result = await self.call(
            "ConfigureSchedule",
            ua.Variant(int(Season.WINTER), ua.VariantType.Int32),
            ua.Variant(
                placeholder_date.replace(hour=23), ua.VariantType.DateTime
            ),
            ua.Variant(
                placeholder_date.replace(hour=2), ua.VariantType.DateTime
            ),
        )
        self.assertTrue(result.StatusCode.is_good())

        start = await self.read("StartTime")
        stop = await self.read("StopTime")
        self.assertEqual((start.hour, start.minute), (23, 0))
        self.assertEqual((stop.hour, stop.minute), (2, 0))

    async def test_season_comes_from_the_tickgen_timestamp(self) -> None:
        result = await self.call(
            "Step",
            ua.Variant(1, ua.VariantType.UInt64),
            ua.Variant(
                datetime(2026, 7, 1, 22, 0, tzinfo=timezone.utc),
                ua.VariantType.DateTime,
            ),
            ua.Variant(15, ua.VariantType.UInt32),
        )
        self.assertTrue(result.StatusCode.is_good())
        self.assertEqual(await self.read("CurrentSeason"), int(Season.SUMMER))
        self.assertAlmostEqual(await self.read("Power"), -0.2)

    async def test_tick_log_levels_and_content(self) -> None:
        with self.assertLogs("streetlights.digital_twin", level=logging.INFO) as info:
            result = await self.call(
                "Step",
                ua.Variant(2, ua.VariantType.UInt64),
                ua.Variant(START_TIME, ua.VariantType.DateTime),
                ua.Variant(15, ua.VariantType.UInt32),
            )
        self.assertTrue(result.StatusCode.is_good())
        self.assertEqual(len(info.output), 1)
        self.assertRegex(
            info.output[0],
            r"INFO:streetlights.digital_twin:"
            r"tick=2, simulation_time="
            r"2026-01-01T18:00:00\+00:00 -> 2026-01-01T18:15:00\+00:00, "
            r"power=-0\.200 kW, expected_power=-0\.200 kW$",
        )

        micro_start = START_TIME.replace(minute=30, microsecond=123456)
        with self.assertLogs("streetlights.digital_twin", level=logging.INFO) as info:
            await self.call(
                "Step",
                ua.Variant(4, ua.VariantType.UInt64),
                ua.Variant(micro_start, ua.VariantType.DateTime),
                ua.Variant(15, ua.VariantType.UInt32),
            )
        self.assertIn(
            "2026-01-01T18:30:00+00:00 -> 2026-01-01T18:45:00+00:00",
            info.output[0],
        )
        self.assertNotIn(".123456", info.output[0])

        with self.assertLogs("streetlights.digital_twin", level=logging.DEBUG) as debug:
            await self.call(
                "Step",
                ua.Variant(3, ua.VariantType.UInt64),
                ua.Variant(START_TIME, ua.VariantType.DateTime),
                ua.Variant(15, ua.VariantType.UInt32),
            )
        server_lines = [line for line in debug.output if "[server]" in line]
        self.assertTrue(any("season=WINTER" in line for line in server_lines))
        self.assertTrue(any("state=on" in line for line in server_lines))


if __name__ == "__main__":
    unittest.main()
