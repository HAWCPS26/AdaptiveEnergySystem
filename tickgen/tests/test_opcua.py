"""External OPC UA compatibility tests using an independent client session."""

import asyncio
import math
import socket
import unittest
from datetime import datetime, timedelta, timezone

from asyncua import Client, ua
from tickgen import NAMESPACE_URI, ServerConfig, TickGenServer

START_TIME = datetime(2026, 1, 1, tzinfo=timezone.utc)


class DataChangeHandler:
    def __init__(self) -> None:
        self.values: asyncio.Queue[int | float] = asyncio.Queue()

    def datachange_notification(
        self,
        node: object,
        value: int | float,
        data: object,
    ) -> None:
        self.values.put_nowait(value)


async def next_value(handler: DataChangeHandler) -> int | float:
    return await asyncio.wait_for(handler.values.get(), timeout=3.0)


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
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self.url = f"opc.tcp://127.0.0.1:{port}/AdaptiveEnergySystem/TickGen"
        self.tickgen = TickGenServer(
            ServerConfig(
                host="127.0.0.1",
                port=port,
                discovery_url=self.url,
                tick_interval=0.2,
                start_time=START_TIME,
            )
        )
        await self.tickgen.setup()
        await self.tickgen.start_server()
        self.client = Client(self.url)
        await self.client.connect()
        self.ns = await self.client.get_namespace_index(NAMESPACE_URI)
        self.object_id = ua.NodeId("TickGenerator", self.ns, ua.NodeIdType.String)

    async def asyncTearDown(self) -> None:
        await self.client.disconnect()
        await self.tickgen.stop()

    def node_id(self, name: str) -> ua.NodeId:
        return ua.NodeId(f"TickGenerator.{name}", self.ns, ua.NodeIdType.String)

    async def call(self, name: str, *arguments: ua.Variant) -> ua.CallMethodResult:
        return await call_method(
            self.client,
            self.object_id,
            self.node_id(name),
            *arguments,
        )

    async def test_elapsed_time_is_refreshed_for_monitored_items(self) -> None:
        handler = DataChangeHandler()
        subscription = await self.client.create_subscription(25, handler)
        await subscription.subscribe_data_change(
            self.client.get_node(self.node_id("TimeSinceLastTick"))
        )
        self.assertEqual(await next_value(handler), 0.0)

        result = await self.call("Start", ua.Variant(1, ua.VariantType.UInt64))
        self.assertTrue(result.StatusCode.is_good())
        first = await next_value(handler)
        second = await next_value(handler)
        self.assertGreater(first, 0.0)
        self.assertGreater(second, first)

        await asyncio.sleep(0.25)
        self.assertFalse(
            await self.client.get_node(self.node_id("Running")).read_value()
        )
        later = await next_value(handler)
        self.assertGreater(later, second)
        await subscription.delete()

    async def test_external_model_methods_and_subscriptions(self) -> None:
        endpoints = await self.client.get_endpoints()
        self.assertEqual(len(endpoints), 1)
        self.assertEqual(endpoints[0].EndpointUrl, self.url)
        self.assertEqual(endpoints[0].SecurityMode, ua.MessageSecurityMode.None_)
        self.assertEqual(
            endpoints[0].SecurityPolicyUri,
            "http://opcfoundation.org/UA/SecurityPolicy#None",
        )
        self.assertEqual(len(endpoints[0].UserIdentityTokens), 1)
        self.assertEqual(endpoints[0].UserIdentityTokens[0].PolicyId, "ANONYMOUS")
        self.assertEqual(
            endpoints[0].UserIdentityTokens[0].TokenType,
            ua.UserTokenType.Anonymous,
        )
        self.assertEqual(
            endpoints[0].Server.ApplicationUri,
            "urn:AdaptiveEnergySystem:TickGen",
        )

        expected_types = {
            "CurrentTick": ua.ObjectIds.UInt64,
            "SimulationTime": ua.ObjectIds.DateTime,
            "Running": ua.ObjectIds.Boolean,
            "RemainingTicks": ua.ObjectIds.UInt64,
            "StartTime": ua.ObjectIds.DateTime,
            "TickIntervalSeconds": ua.ObjectIds.Double,
            "TimeSinceLastTick": ua.ObjectIds.Duration,
            "SimulatedTickMinutes": ua.ObjectIds.UInt32,
        }
        for name, data_type in expected_types.items():
            with self.subTest(node=name):
                node = self.client.get_node(self.node_id(name))
                self.assertEqual(
                    await node.read_browse_name(),
                    ua.QualifiedName(name, self.ns),
                )
                self.assertEqual(await node.read_data_type(), ua.NodeId(data_type))
        self.assertEqual(
            await self.client.get_node(
                self.node_id("SimulatedTickMinutes")
            ).read_value(),
            15,
        )

        start_arguments = await self.client.get_node(
            self.node_id("Start.InputArguments")
        ).read_value()
        self.assertEqual(len(start_arguments), 1)
        self.assertEqual(start_arguments[0].Name, "TicksToRun")
        self.assertEqual(start_arguments[0].DataType, ua.NodeId(ua.ObjectIds.UInt64))
        reset_arguments = await self.client.get_node(
            self.node_id("Reset.InputArguments")
        ).read_value()
        self.assertEqual(reset_arguments[0].Name, "StartTime")
        self.assertEqual(reset_arguments[0].DataType, ua.NodeId(ua.ObjectIds.DateTime))
        interval_arguments = await self.client.get_node(
            self.node_id("SetTickInterval.InputArguments")
        ).read_value()
        self.assertEqual(interval_arguments[0].Name, "Seconds")
        self.assertEqual(interval_arguments[0].DataType, ua.NodeId(ua.ObjectIds.Double))

        tick_handler = DataChangeHandler()
        subscription = await self.client.create_subscription(25, tick_handler)
        await subscription.subscribe_data_change(
            self.client.get_node(self.node_id("CurrentTick"))
        )
        self.assertEqual(await next_value(tick_handler), 0)

        self.assertEqual(
            (await self.call("Start", ua.Variant(0, ua.VariantType.UInt64))).StatusCode,
            ua.StatusCode(ua.StatusCodes.BadInvalidArgument),
        )
        self.assertEqual(
            (
                await self.call("Start", ua.Variant("2", ua.VariantType.String))
            ).StatusCode,
            ua.StatusCode(ua.StatusCodes.BadInvalidArgument),
        )
        self.assertEqual(
            (await self.call("Resume")).StatusCode,
            ua.StatusCode(ua.StatusCodes.BadInvalidState),
        )
        self.assertEqual(
            (await self.call("Pause")).StatusCode,
            ua.StatusCode(ua.StatusCodes.BadInvalidState),
        )

        result = await self.call("Start", ua.Variant(2, ua.VariantType.UInt64))
        self.assertTrue(result.StatusCode.is_good())
        self.assertEqual(
            (await self.call("Start", ua.Variant(1, ua.VariantType.UInt64))).StatusCode,
            ua.StatusCode(ua.StatusCodes.BadInvalidState),
        )
        self.assertEqual(await next_value(tick_handler), 1)
        self.assertEqual(await next_value(tick_handler), 2)

        elapsed_node = self.client.get_node(self.node_id("TimeSinceLastTick"))
        first_elapsed = await elapsed_node.read_value()
        await asyncio.sleep(0.06)
        second_elapsed = await elapsed_node.read_value()
        self.assertGreater(first_elapsed, 0.0)
        self.assertGreater(second_elapsed, first_elapsed)

        await asyncio.sleep(0.25)
        self.assertFalse(
            await self.client.get_node(self.node_id("Running")).read_value()
        )
        self.assertEqual(
            await self.client.get_node(self.node_id("RemainingTicks")).read_value(),
            0,
        )
        self.assertEqual(
            await self.client.get_node(self.node_id("SimulationTime")).read_value(),
            START_TIME + timedelta(minutes=15),
        )

        self.assertTrue(
            (
                await self.call(
                    "SetTickInterval",
                    ua.Variant(10.0, ua.VariantType.Double),
                )
            ).StatusCode.is_good()
        )
        self.assertEqual(
            await self.client.get_node(
                self.node_id("TickIntervalSeconds")
            ).read_value(),
            10.0,
        )
        self.assertTrue(
            (
                await self.call("Start", ua.Variant(1, ua.VariantType.UInt64))
            ).StatusCode.is_good()
        )
        self.assertEqual(await next_value(tick_handler), 3)
        self.assertTrue((await self.call("Pause")).StatusCode.is_good())
        self.assertFalse(
            await self.client.get_node(self.node_id("Running")).read_value()
        )
        self.assertEqual(
            await self.client.get_node(self.node_id("RemainingTicks")).read_value(),
            1,
        )
        self.assertEqual(
            (await self.call("Start", ua.Variant(1, ua.VariantType.UInt64))).StatusCode,
            ua.StatusCode(ua.StatusCodes.BadInvalidState),
        )
        self.assertTrue((await self.call("Resume")).StatusCode.is_good())
        self.assertTrue(
            await self.client.get_node(self.node_id("Running")).read_value()
        )

        new_start = datetime(2030, 2, 3, 4, 5, tzinfo=timezone.utc)
        self.assertTrue(
            (
                await self.call("Reset", ua.Variant(new_start, ua.VariantType.DateTime))
            ).StatusCode.is_good()
        )
        self.assertEqual(await next_value(tick_handler), 0)
        self.assertEqual(
            await self.client.get_node(self.node_id("StartTime")).read_value(),
            new_start,
        )
        self.assertEqual(
            await self.client.get_node(self.node_id("SimulationTime")).read_value(),
            new_start,
        )
        self.assertEqual(await elapsed_node.read_value(), 0.0)
        self.assertFalse(
            await self.client.get_node(self.node_id("Running")).read_value()
        )
        self.assertEqual(
            (await self.call("Resume")).StatusCode,
            ua.StatusCode(ua.StatusCodes.BadInvalidState),
        )

        for invalid_interval in (0.0, -1.0, math.inf, math.nan):
            self.assertEqual(
                (
                    await self.call(
                        "SetTickInterval",
                        ua.Variant(invalid_interval, ua.VariantType.Double),
                    )
                ).StatusCode,
                ua.StatusCode(ua.StatusCodes.BadInvalidArgument),
            )
        self.assertEqual(
            (await self.call("Pause", ua.Variant(1, ua.VariantType.UInt64))).StatusCode,
            ua.StatusCode(ua.StatusCodes.BadInvalidArgument),
        )
        await subscription.delete()


if __name__ == "__main__":
    unittest.main()
