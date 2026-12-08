"""Integration tests for the example server's imported shared DataType."""

import socket
import unittest

from asyncua import Client, ua
from example_server import ExampleServer, ServerConfig
from meta_server import MetaServer, ServerConfig as MetaServerConfig

NAMESPACE_URI = "urn:AdaptiveEnergySystem"
KILOWATT_DATA_TYPE_ID = 2001
EXAMPLE_POWER_PLANT_TYPE_ID = 3001
CURRENT_POWER_OUTPUT_ID = 3002
EXAMPLE_POWER_PLANT_ID = 3003


def unused_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class ExampleServerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.meta_port = unused_port()
        self.example_port = unused_port()
        self.meta_url = (
            f"opc.tcp://127.0.0.1:{self.meta_port}/AdaptiveEnergySystem/MetaServer"
        )
        self.example_url = (
            f"opc.tcp://127.0.0.1:{self.example_port}/AdaptiveEnergySystem/ExampleServer"
        )
        self.meta_server = MetaServer(
            MetaServerConfig(
                host="127.0.0.1",
                port=self.meta_port,
                discovery_url=self.meta_url,
            )
        )
        await self.meta_server.setup()
        await self.meta_server.start_server()

        self.example_server = ExampleServer(
            ServerConfig(
                host="127.0.0.1",
                port=self.example_port,
                discovery_url=self.example_url,
                meta_server_url=self.meta_url,
            )
        )
        await self.example_server.setup()
        await self.example_server.start_server()
        self.client = Client(self.example_url)
        await self.client.connect()
        self.ns = await self.client.get_namespace_index(NAMESPACE_URI)

    async def asyncTearDown(self) -> None:
        await self.client.disconnect()
        await self.example_server.stop()
        await self.meta_server.stop()

    async def test_example_object_type_uses_imported_kilowatt(self) -> None:
        kilowatt = self.client.get_node(ua.NodeId(KILOWATT_DATA_TYPE_ID, self.ns))
        self.assertEqual(await kilowatt.read_node_class(), ua.NodeClass.DataType)
        self.assertEqual(await kilowatt.read_browse_name(), ua.QualifiedName("Kilowatt", self.ns))

        object_type = self.client.get_node(ua.NodeId(EXAMPLE_POWER_PLANT_TYPE_ID, self.ns))
        self.assertEqual(await object_type.read_node_class(), ua.NodeClass.ObjectType)
        current_power = self.client.get_node(ua.NodeId(CURRENT_POWER_OUTPUT_ID, self.ns))
        self.assertEqual(await current_power.read_browse_name(), ua.QualifiedName("CurrentPowerOutput", self.ns))
        self.assertEqual(await current_power.read_data_type(), kilowatt.nodeid)
        modelling_rules = await current_power.get_references(
            ua.ObjectIds.HasModellingRule,
            ua.BrowseDirection.Forward,
        )
        self.assertEqual(
            [reference.NodeId for reference in modelling_rules],
            [ua.NodeId(ua.ObjectIds.ModellingRule_Mandatory)],
        )

        example_plant = self.client.get_node(ua.NodeId(EXAMPLE_POWER_PLANT_ID, self.ns))
        self.assertEqual(await example_plant.read_browse_name(), ua.QualifiedName("ExamplePowerPlant", self.ns))
        instance_variables = [
            node
            for node in await example_plant.get_children()
            if await node.read_browse_name() == ua.QualifiedName("CurrentPowerOutput", self.ns)
        ]
        self.assertEqual(len(instance_variables), 1)
        self.assertEqual(await instance_variables[0].read_data_type(), kilowatt.nodeid)
        self.assertEqual(await instance_variables[0].read_value(), 0.0)


if __name__ == "__main__":
    unittest.main()